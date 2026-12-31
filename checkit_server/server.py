"""Same-origin, single-process HTTP API for the institutional edition."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import re
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException

from .ingest import SUPPORTED
from .review import Workers
from .settings import Settings
from .storage import Problem, Store

COOKIE = "checkit_session"
FIELDS = {"question", "language", "config_id", "consent", "parent_id", "recheck"}
MIB = 1024**2


def failure(status, code):
    return JSONResponse({"detail": code}, status_code=status)


async def submission(form, cfg):
    for name in form:
        if name == "files":
            continue
        if (
            name not in FIELDS
            or len(form.getlist(name)) != 1
            or not isinstance(form[name], str)
        ):
            raise Problem(422, "invalid_request")
    if form.get("consent") != "1":
        raise Problem(403, "forbidden")
    if form.get("config_id") != cfg.config_id:
        raise Problem(409, "config_changed")
    question = form.get("question", "").strip()
    language = form.get("language")
    parent = form.get("parent_id") or None
    recheck = form.get("recheck", "0")
    if (
        not 0 < len(question) <= 2000
        or "\x00" in question
        or language not in {"zh", "en"}
        or recheck not in {"0", "1"}
        or parent
        and not re.fullmatch("[0-9a-f]{32}", parent)
    ):
        raise Problem(422, "invalid_request")
    names, files = set(), []
    budget = cfg.max_mb * MIB
    for upload in form.getlist("files"):
        if not isinstance(upload, UploadFile):
            raise Problem(422, "invalid_files")
        name = upload.filename or ""
        if (
            not 1 <= len(name) <= 180
            or name != name.strip()
            or not name.isprintable()
            or any(c in name for c in "/\\:")
            or name.casefold() in names
            or Path(name).suffix.lower() not in SUPPORTED
            or (
                not cfg.vision
                and Path(name).suffix.lower() in {".jpg", ".jpeg", ".png"}
            )
        ):
            raise Problem(422, "invalid_files")
        names.add(name.casefold())
        body = await upload.read(budget + 1)
        budget -= len(body)
        if budget < 0:
            raise Problem(413, "too_large")
        if not body:
            raise Problem(422, "invalid_files")
        files.append((name, body))
    return question, language, files, parent, recheck == "1"


def create_app(cfg=None):
    cfg = cfg or Settings.load()
    db = Store(cfg.data)
    slots = asyncio.Semaphore(4)
    host = urlsplit(cfg.origin).netloc.lower()
    secure = cfg.origin.startswith("https://")
    cookie = "__Host-" + COOKIE if secure else COOKIE
    extensions = tuple(
        ext for ext in SUPPORTED if cfg.vision or ext not in {".jpg", ".jpeg", ".png"}
    )

    @asynccontextmanager
    async def lifespan(app):
        with FileLock(str(cfg.data / "server.lock"), timeout=0):
            workers = Workers(db, cfg)
            app.state.workers = workers
            workers.start()
            try:
                yield
            finally:
                await asyncio.to_thread(workers.close)

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )

    @app.exception_handler(Problem)
    async def problem(request, exc):
        return failure(exc.status, exc.code)

    @app.middleware("http")
    async def boundary(request, call_next):
        h = request.headers
        if request.url.path != "/health" and h.get("host", "").lower() != host:
            return failure(403, "forbidden")
        if request.method not in {"GET", "HEAD"}:
            if h.get("x-checkit") != "1" or h.get("origin", cfg.origin) != cfg.origin:
                return failure(403, "forbidden")
        if request.method == "POST":
            size = h.get("content-length", "")
            limit = 1024 if request.url.path == "/api/login" else (cfg.max_mb + 1) * MIB
            if "transfer-encoding" in h or not re.fullmatch(r"[0-9]{1,10}", size):
                return failure(411, "invalid_request")
            if int(size) > limit:
                return failure(413, "too_large")
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    def member(request):
        owner = db.identify(request.cookies.get(cookie))
        if not owner:
            raise Problem(401, "unauthorized")
        return owner

    @app.get("/health")
    def health():
        if not all(t.is_alive() for t in app.state.workers.threads):
            return failure(503, "busy")
        return {"ok": True}

    @app.get("/api/config")
    def config(request: Request):
        logged = bool(db.identify(request.cookies.get(cookie)))
        return dict(
            site=cfg.site,
            language=cfg.language,
            authenticated=logged,
            model=cfg.provider.model if logged else "",
            destination=cfg.destination if logged else "",
            api_style=cfg.provider.api_style if logged else "",
            vision=cfg.vision,
            retention_hours=cfg.retention_hours,
            max_files=cfg.max_files,
            max_mb=cfg.max_mb,
            extensions=extensions,
            config_id=cfg.config_id if logged else "",
        )

    @app.post("/api/login")
    async def login(request: Request):
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            raise Problem(400, "invalid_request") from None
        if (
            not isinstance(body, dict)
            or set(body) != {"code"}
            or not isinstance(body["code"], str)
        ):
            raise Problem(400, "invalid_request")
        code = body["code"].strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", code):
            raise Problem(401, "unauthorized")
        token = await run_in_threadpool(db.login, code)
        response = JSONResponse({"ok": True})
        response.set_cookie(
            cookie,
            token,
            httponly=True,
            secure=secure,
            samesite="strict",
            max_age=43200,
            path="/",
        )
        return response

    @app.post("/api/logout")
    def logout(request: Request):
        db.logout(request.cookies.get(cookie, ""))
        response = JSONResponse({"ok": True})
        response.delete_cookie(
            cookie, path="/", secure=secure, httponly=True, samesite="strict"
        )
        return response

    @app.get("/api/jobs")
    def history(request: Request):
        return [
            app.state.workers.with_progress(row) for row in db.history(member(request))
        ]

    @app.get("/api/jobs/{job_id}")
    def detail(job_id: str, request: Request):
        return app.state.workers.with_progress(db.get(member(request), job_id))

    @app.delete("/api/jobs/{job_id}")
    def remove(job_id: str, request: Request):
        db.delete(member(request), job_id)
        return {"ok": True}

    @app.post("/api/jobs", status_code=202)
    async def submit(request: Request):
        owner = await run_in_threadpool(member, request)
        if (
            not request.headers.get("content-type", "")
            .lower()
            .startswith("multipart/form-data;")
        ):
            raise Problem(415, "invalid_request")
        if slots.locked():
            raise Problem(429, "busy")
        async with slots:
            try:
                async with request.form(
                    max_files=cfg.max_files, max_fields=len(FIELDS), max_part_size=8192
                ) as form:
                    args = await submission(form, cfg)
            except (HTTPException, ValueError, UnicodeError):
                raise Problem(422, "invalid_files") from None
            job = await run_in_threadpool(db.enqueue, cfg, owner, *args)
        app.state.workers.wake.set()
        return job

    # Keep any local files outside the three distributed assets inaccessible.
    assets = StaticFiles(directory=Path(__file__).parent / "static")

    @app.api_route("/", methods=["GET", "HEAD"])
    @app.api_route("/{asset}", methods=["GET", "HEAD"])
    async def public_asset(request: Request):
        asset = request.path_params.get("asset", "index.html")
        if asset not in {"index.html", "app.js", "style.css"}:
            raise HTTPException(404)
        return await assets.get_response(asset, request.scope)

    return app
