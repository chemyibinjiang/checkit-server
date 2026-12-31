"""Integration tests with a loopback provider and synthetic data only."""

from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import time
import zipfile

from fastapi.testclient import TestClient
from filelock import Timeout
from PIL import Image
import pytest

from checkit_server.provider import Provider
from checkit_server.settings import Settings
from checkit_server.server import create_app
from checkit_server.storage import Problem, Store
from checkit_server import storage

CSV = b"group,electrode,reading\nA,A1,2.1\nA,A2,3.9\nA,A3,11.8\nA,A3,12.0\nA,A3,12.2\nB,B1,6\nB,B2,7\nB,B3,8\n"
HEADERS = {"X-CheckIt": "1"}
DEMO_KEY = "synthetic-test-credential"


@pytest.fixture
def upstream():
    records = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            packet = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            records.append((self.path, packet, self.headers.get("Authorization")))
            text = "## Check the weighting\nA 8.4 → 6.0. B 7.0."
            if self.path == "/v1/responses":
                reply = {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": text}],
                        }
                    ],
                }
            elif self.path == "/v1/chat/completions":
                reply = {
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": text},
                            "finish_reason": "stop",
                        }
                    ]
                }
            else:
                self.send_error(404)
                return
            raw = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", records
        finally:
            server.shutdown()
            worker.join()


@pytest.fixture
def setup(tmp_path, upstream):
    url, records = upstream
    cfg = Settings(Provider(url, "mock", DEMO_KEY, timeout=4), tmp_path, workers=1)
    db = Store(tmp_path)
    return cfg, db, records


@contextmanager
def browser(cfg):
    with TestClient(
        create_app(cfg), base_url=cfg.origin, headers={**HEADERS, "Origin": cfg.origin}
    ) as client:
        yield client


def login(client, code):
    r = client.post("/api/login", json={"code": code})
    assert r.status_code == 200
    assert (
        "HttpOnly" in r.headers["set-cookie"]
        and "SameSite=strict" in r.headers["set-cookie"]
    )
    cfg = client.get("/api/config")
    assert cfg.json()["authenticated"]
    assert DEMO_KEY not in cfg.text
    return cfg.json()["config_id"]


def post(c, cid, uploads=None, **fields):
    fields = {
        "consent": "1",
        "language": "en",
        "question": "Which group?",
        "config_id": cid,
        **fields,
    }
    form = [(k, (None, v)) for k, v in fields.items()]
    if uploads is None:
        uploads = [] if "parent_id" in fields else [("review.csv", CSV)]
    form.extend(("files", (name, raw)) for name, raw in uploads)
    return c.post("/api/jobs", files=form)


def wait(c, jid):
    end = time.monotonic() + 15
    while time.monotonic() < end:
        r = c.get("/api/jobs/" + jid)
        assert r.status_code == 200
        if r.json()["status"] not in {"queued", "running"}:
            return r.json()
        time.sleep(0.05)
    raise AssertionError("Review did not finish")


def payload(record):
    path, body, auth = record
    assert (
        auth == "Bearer " + DEMO_KEY
        and body["store"] is False
        and body["model"] == "mock"
    )
    assert DEMO_KEY not in json.dumps(body)
    if path == "/v1/responses":
        assert "CheckIt" in body["instructions"]
        return body["input"]
    assert (
        path == "/v1/chat/completions" and "CheckIt" in body["messages"][0]["content"]
    )
    return body["messages"][1]["content"]


@pytest.mark.parametrize("style", ["responses", "chat_completions"])
def test_review_followup_recheck_and_erase(setup, style):
    cfg, db, calls = setup
    cfg = replace(cfg, provider=replace(cfg.provider, api_style=style))
    first = db.issue("first")
    second = db.issue("second")
    with browser(cfg) as c:
        assert c.get("/health").json()["ok"]
        assert "CheckIt" in c.get("/").text
        assert not c.get("/api/config").json()["destination"]
        cid = login(c, first)
        request = post(c, cid)
        assert request.status_code == 202, request.text
        job = wait(c, request.json()["id"])
        assert job["status"] == "done" and "8.4" in job["answer"]
        assert calls[0][0] == (
            "/v1/responses" if style == "responses" else "/v1/chat/completions"
        )
        evidence = json.loads(payload(calls[0]))["evidence"]
        assert "A3" in evidence["text"]
        report = evidence["checks"][0]
        assert report["duplicate_screen"]["exact_excess"] == 0
        a, b = report["weighting"]["groups"]
        assert (a["mean_per_reading"], a["mean_equal_weight_per_unit"]) == (8.4, 6)
        assert b["mean_per_reading"] == b["mean_equal_weight_per_unit"] == 7
        follow = wait(c, post(c, cid, parent_id=job["id"], recheck="0").json()["id"])
        summary = json.loads(payload(calls[1]))
        assert (
            summary["scope"] == "previous_turn_only"
            and summary["previous"]["answer"] == job["answer"]
        )
        assert summary["evidence"] == {} and "review.csv" not in payload(calls[1])
        again = wait(c, post(c, cid, parent_id=follow["id"], recheck="1").json()["id"])
        assert json.loads(payload(calls[2]))["evidence"] == evidence
        assert again["expires"] == job["expires"] and again["root"] == job["id"]
        assert len(c.get("/api/jobs").json()) == 3 and len(calls) == 3
        assert c.post("/api/logout").json() == {"ok": True}
        assert c.get("/api/jobs").status_code == 401
        login(c, second)
        assert c.get("/api/jobs").json() == []
        assert c.get("/api/jobs/" + job["id"]).status_code == 404
        assert c.delete("/api/jobs/" + job["id"]).status_code == 404
        assert post(c, cid, parent_id=again["id"], recheck="1").status_code == 404
        c.post("/api/logout")
        login(c, first)
        assert c.delete("/api/jobs/" + again["id"]).status_code == 200
        assert c.get("/api/jobs").json() == []
        with db.connect() as conn:
            assert conn.execute("select count(*) from materials").fetchone()[0] == 0
        db.revoke("first")
        assert c.get("/api/jobs").status_code == 401
        assert c.post("/api/login", json={"code": first}).status_code == 401


@pytest.mark.parametrize("style", ["responses", "chat_completions"])
def test_images(setup, style):
    cfg, db, calls = setup
    cfg = replace(cfg, vision=True, provider=replace(cfg.provider, api_style=style))
    buf = io.BytesIO()
    Image.new("RGB", (16, 32), "blue").save(buf, "PNG")
    with browser(cfg) as c:
        cid = login(c, db.issue("vision"))
        result = post(c, cid, [("panel.png", buf.getvalue())])
        assert wait(c, result.json()["id"])["status"] == "done"
        parts = payload(calls[0])
        if style == "responses":
            parts = parts[0]["content"]
            data = parts[1]["image_url"]
        else:
            data = parts[1]["image_url"]["url"]
        assert data.startswith("data:image/jpeg;base64,")
        assert "panel.png" in parts[0]["text"]


def test_boundaries(setup):
    cfg, db, calls = setup
    with browser(cfg) as c:
        assert c.get("/.env").status_code == 404
        assert c.get("/data/checkit.sqlite3").status_code == 404
        assert "frame-ancestors 'none'" in c.get("/").headers["content-security-policy"]
        assert c.get("/api/jobs", headers={"host": "other.invalid"}).status_code == 403
        assert (
            c.post(
                "/api/login", json={}, headers={"origin": "https://other.invalid"}
            ).status_code
            == 403
        )
        assert (
            c.post("/api/login", json={}, headers={"x-checkit": "0"}).status_code == 403
        )
        assert c.post("/api/login", content=b"x" * 1025).status_code == 413
        assert post(c, "").status_code == 401
        cid = login(c, db.issue("security"))
        assert post(c, cid, consent="0").status_code == 403
        assert post(c, "stale").status_code == 409
        assert post(c, cid, model="different").status_code == 422
        assert post(c, cid, question=" ").status_code == 422
        assert post(c, cid, []).status_code == 422
        assert post(c, cid, [("../demo.csv", CSV)]).status_code == 422
        assert post(c, cid, [("demo.csv", CSV), ("DEMO.csv", CSV)]).status_code == 422
        assert post(c, cid, [("demo.exe", CSV)]).status_code == 422
        assert post(c, cid, [("demo.csv", b"")]).status_code == 422
        assert post(c, cid, [("demo.csv", CSV)], recheck="1").status_code == 422
        assert post(c, cid, [("demo.csv", CSV)] * 21).status_code == 422
        invalid = post(c, cid, [("archive.zip", b"bad data")])
        assert wait(c, invalid.json()["id"])["error"] == "invalid_files"
        assert not calls


def test_restart_pending_and_interrupted(setup):
    cfg, db, calls = setup
    code = db.issue("resume")
    owner = db.identify(db.login(code))

    def submit():
        return db.enqueue(
            cfg, owner, "Verify", "zh", [("readings.csv", CSV)], None, False
        )

    running = submit()
    db.claim()
    pending = submit()
    with pytest.raises(Problem, match="busy"):
        submit()
    with pytest.raises(Problem, match="busy"):
        db.delete(owner, pending["id"])
    with browser(cfg) as c:
        login(c, code)
        assert wait(c, running["id"])["error"] == "interrupted"
        assert wait(c, pending["id"])["status"] == "done"
        assert len(calls) == 1
        with pytest.raises(Timeout):
            with browser(cfg):
                pass
    stale = submit()
    with browser(replace(cfg, vision=True)) as c:
        login(c, code)
        assert wait(c, stale["id"])["error"] == "configuration_changed"
        assert wait(c, pending["id"])["status"] == "done"
        assert len(calls) == 1


def test_quota_expiry(setup, monkeypatch):
    cfg, db, calls = setup
    cfg = replace(cfg, daily_limit=1, retention_hours=1)
    start = 86400
    monkeypatch.setattr(storage, "now", lambda: start)
    code = db.issue("quota")
    owner = db.identify(db.login(code))

    def send():
        return db.enqueue(cfg, owner, "Verify", "en", [("table.csv", CSV)], None, False)

    assert send()["status"] == "queued"
    with pytest.raises(Problem, match="limit"):
        send()
    start += 3600
    assert db.history(owner) == [] and db.claim() is None
    assert db.purge() == 1
    with db.connect() as conn:
        assert not conn.execute("select * from materials").fetchall()
    with pytest.raises(Problem, match="limit"):
        send()
    start += 86400
    assert send()["status"] == "queued"
    assert db.identify(db.login(code)) == owner
    assert not calls


def test_config_load(tmp_path, monkeypatch):
    import os

    for key in list(os.environ):
        if key.startswith(("CHECKIT_", "OPENAI_")):
            monkeypatch.delenv(key)
    with pytest.raises(ValueError):
        Settings.load()
    key = tmp_path / "key"
    key.write_text(DEMO_KEY, encoding="utf-8")
    monkeypatch.setenv("CHECKIT_API_KEY_FILE", str(key))
    monkeypatch.setenv("CHECKIT_MODEL", "local-test")
    monkeypatch.setenv("CHECKIT_BASE_URL", "https://gateway.example.org/v1")
    with pytest.raises(ValueError):
        Settings.load()
    monkeypatch.setenv("CHECKIT_BASE_URL", "https://example.org/v1")
    cfg = Settings.load()
    assert cfg.provider.api_key == DEMO_KEY and DEMO_KEY not in repr(cfg)
    assert cfg.daily_limit == 30 and cfg.retention_hours == 24
    monkeypatch.setenv("CHECKIT_API_KEY", DEMO_KEY)
    with pytest.raises(ValueError):
        Settings.load()
    monkeypatch.delenv("CHECKIT_API_KEY")
    monkeypatch.setenv("CHECKIT_ORIGIN", "http://unsafe.invalid")
    with pytest.raises(ValueError):
        Settings.load()


def test_only_distributed_assets_are_served(setup, monkeypatch, tmp_path):
    from checkit_server import server

    cfg, _, calls = setup
    folder = tmp_path / "static"
    folder.mkdir()
    monkeypatch.setattr(server, "__file__", str(tmp_path / "server.py"))
    for filename in (
        "index.html",
        "app.js",
        "style.css",
        "local.js",
        ".env",
        "draft.pdf",
    ):
        (folder / filename).write_text(filename, encoding="utf-8")
    with browser(cfg) as c:
        assert c.get("/").text == "index.html"
        for filename in ("index.html", "app.js", "style.css"):
            assert c.get("/" + filename).text == filename
        for filename in ("local.js", ".env", "draft.pdf"):
            assert c.get("/" + filename).status_code == 404
    assert not calls


def test_archived_spreadsheets_and_images_off(setup):
    cfg, db, calls = setup
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("batch/journal.txt", "Use an independent unit average.")
        zf.writestr("batch/summary.csv", CSV.decode().encode("utf-16"))
        zf.writestr("batch/tmp.tsv", b"lot\treading\nx1\t1\nx1\t1\n")
    with browser(cfg) as c:
        cid = login(c, db.issue("archive"))
        assert ".png" not in c.get("/api/config").json()["extensions"]
        assert post(c, cid, [("panel.png", b"ignored")]).status_code == 422
        res = post(c, cid, [("data.zip", archive.getvalue())])
        assert wait(c, res.json()["id"])["status"] == "done"
        a, b = json.loads(payload(calls[0]))["evidence"]["checks"]
        assert a["file"] == "data.zip/batch/summary.csv"
        assert a["weighting"]["groups"][0]["mean_equal_weight_per_unit"] == 6
        assert b["duplicate_screen"]["exact_excess"] == 1


@pytest.mark.parametrize("archive", [False, True])
def test_python_source_is_only_text(setup, archive):
    cfg, db, calls = setup
    source = b"# model inputs\nraise AssertionError('This script must never run')\n"
    name = "summary.py"
    raw = source
    if archive:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("code/summary.py", source)
        name, raw = "paper.zip", buf.getvalue()
    with browser(cfg) as c:
        cid = login(c, db.issue("source"))
        assert ".py" in c.get("/api/config").json()["extensions"]
        reply = post(c, cid, [(name, raw)])
        assert reply.status_code == 202
        result = wait(c, reply.json()["id"])
        assert result["status"] == "done"
        evidence = json.loads(payload(calls[0]))["evidence"]
        assert "L2\traise AssertionError" in evidence["text"]
        assert "summary.py" in evidence["text"]
        assert any("not executed" in warning for warning in result["warnings"])
        assert post(c, cid, [("compiled.pyc", source)]).status_code == 422
        assert len(calls) == 1


@pytest.mark.parametrize("interrupted", [False, True])
def test_job_progress_is_temporary_and_owner_only(setup, monkeypatch, interrupted):
    from checkit_server.provider import ProviderError

    cfg, db, _ = setup
    ready, release = threading.Event(), threading.Event()

    def generate(self, *args, on_progress):
        on_progress(27)
        ready.set()
        if not release.wait(12) or interrupted:
            raise ProviderError("incomplete")
        return "This report has finished."

    monkeypatch.setattr(Provider, "complete", generate)
    code = db.issue("owner")
    with browser(cfg) as c:
        cid = login(c, code)
        jid = post(c, cid).json()["id"]
        endpoint = "/api/jobs/" + jid
        try:
            assert ready.wait(10)
            for row in (c.get(endpoint).json(), c.get("/api/jobs").json()[0]):
                assert row["status"] == "running" and row["generated_chars"] == 27
                assert row["answer"] is None
            c.post("/api/logout")
            login(c, db.issue("other"))
            assert (
                c.get(endpoint).status_code == 404 and c.get("/api/jobs").json() == []
            )
            c.post("/api/logout")
            login(c, code)
        finally:
            release.set()
        job = wait(c, jid)
        assert "generated_chars" not in job
        if interrupted:
            assert job["error"] == "incomplete" and job["answer"] is None
        else:
            assert job["status"] == "done" and job["answer"]


def test_https_session(setup):
    cfg, db, calls = setup
    cfg = replace(cfg, origin="https://review.example.org")
    with browser(cfg) as c:
        r = c.post("/api/login", json={"code": db.issue("https")})
        assert "__Host-checkit_session=" in r.headers["set-cookie"]
        assert "Secure" in r.headers["set-cookie"]
        assert c.get("/api/config").json()["authenticated"]
        assert c.post("/api/logout").status_code == 200
        assert not c.get("/api/config").json()["authenticated"]
    assert not calls
