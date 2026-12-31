"""Single-host SQLite queue. Files and reports share one deletion boundary."""

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time


class Problem(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def now():
    return int(time.time())


def digest(secret):
    return sha256(secret.encode()).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
    id TEXT PRIMARY KEY, label TEXT UNIQUE NOT NULL, code_hash TEXT UNIQUE NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, day INTEGER, used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES members(id), expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES members(id), root TEXT NOT NULL,
    parent_id TEXT, depth INTEGER NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
    question TEXT NOT NULL, language TEXT NOT NULL, files TEXT NOT NULL, recheck INTEGER NOT NULL,
    status TEXT NOT NULL, config_id TEXT NOT NULL, warnings TEXT DEFAULT '[]',
    answer TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS materials (
    root TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, name TEXT NOT NULL,
    body BLOB NOT NULL, PRIMARY KEY(root, name)
);
CREATE INDEX IF NOT EXISTS by_owner ON jobs(owner,created);
CREATE INDEX IF NOT EXISTS by_thread ON jobs(root);
CREATE INDEX IF NOT EXISTS by_status ON jobs(status,created);
CREATE INDEX IF NOT EXISTS by_expiry ON jobs(expires);
"""


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = folder / "checkit.sqlite3"
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def issue(self, label):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,48}", label):
            raise ValueError("Use a short alphanumeric label, dot, dash or underscore")
        secret = secrets.token_urlsafe(32)
        with self.connect(write=True) as db:
            db.execute(
                "INSERT INTO members(id,label,code_hash) VALUES(?,?,?)",
                (secrets.token_hex(16), label, digest(secret)),
            )
        return secret

    def revoke(self, label):
        with self.connect(write=True) as db:
            member = db.execute(
                "SELECT id FROM members WHERE label=?", (label,)
            ).fetchone()
            if not member:
                raise ValueError("Unknown member")
            db.execute("UPDATE members SET enabled=0 WHERE id=?", (member[0],))
            db.execute("DELETE FROM sessions WHERE owner=?", (member[0],))
            db.execute(
                "UPDATE jobs SET status='failed',error='interrupted' WHERE owner=? AND status='queued'",
                (member[0],),
            )

    def login(self, code):
        token = secrets.token_urlsafe(32)
        with self.connect(write=True) as db:
            member = db.execute(
                "SELECT id FROM members WHERE enabled=1 AND code_hash=?",
                (digest(code),),
            ).fetchone()
            if not member:
                raise Problem(401, "unauthorized")
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (digest(token), member[0], now() + 43200),
            )
        return token

    def logout(self, token):
        with self.connect(write=True) as db:
            db.execute("DELETE FROM sessions WHERE token=?", (digest(token),))

    def identify(self, token):
        if not token:
            return None
        with self.connect() as db:
            row = db.execute(
                """SELECT owner FROM sessions JOIN members ON owner=members.id
                              WHERE enabled=1 AND token=? AND expires>?""",
                (digest(token), now()),
            ).fetchone()
            return row[0] if row else None

    def purge(self):
        with self.connect(write=True) as db:
            t = now()
            db.execute("DELETE FROM sessions WHERE expires<=?", (t,))
            return db.execute("DELETE FROM jobs WHERE expires<=?", (t,)).rowcount

    @staticmethod
    def visible(row, detail=True):
        result = {
            k: row[k]
            for k in (
                "id",
                "parent_id",
                "question",
                "created",
                "expires",
                "status",
                "error",
            )
        }
        result["files"] = json.loads(row["files"])
        result["warnings"] = json.loads(row["warnings"]) if detail else []
        result["answer"] = row["answer"] if detail else None
        result["recheck"] = bool(row["recheck"])
        result["root"] = row["root"]
        return result

    @staticmethod
    def find(db, owner, job_id):
        job = db.execute(
            "SELECT * FROM jobs WHERE owner=? AND id=? AND expires>?",
            (owner, job_id, now()),
        ).fetchone()
        if not job:
            raise Problem(404, "not_found")
        return job

    def get(self, owner, job_id):
        with self.connect() as db:
            return self.visible(self.find(db, owner, job_id))

    def history(self, owner):
        with self.connect() as db:
            rows = db.execute(
                """SELECT id,parent_id,question,created,expires,status,error,files,recheck,root
                               FROM jobs WHERE owner=? AND expires>? ORDER BY rowid DESC""",
                (owner, now()),
            )
            return [self.visible(r, False) for r in rows]

    def enqueue(self, cfg, owner, text, language, files, parent_id, recheck):
        t = now()
        jid = secrets.token_hex(16)
        root, depth, expires = jid, 0, t + cfg.retention_hours * 3600
        names = [name for name, _ in files]
        with self.connect(write=True) as db:
            if parent_id:
                parent = self.find(db, owner, parent_id)
                if parent["status"] != "done" or files:
                    raise Problem(409, "invalid_request")
                if parent["depth"] >= 10:
                    raise Problem(409, "context_limit")
                root, depth, expires = (
                    parent["root"],
                    parent["depth"] + 1,
                    parent["expires"],
                )
                names = json.loads(parent["files"])
            elif not files or recheck:
                raise Problem(422, "invalid_files")
            active = db.execute(
                """SELECT COUNT(*),SUM(owner=?) FROM jobs
                                 WHERE status IN ('queued','running') AND expires>?""",
                (owner, t),
            ).fetchone()
            if active[0] >= cfg.capacity or (active[1] or 0) >= 2:
                raise Problem(429, "busy")
            member = db.execute(
                "SELECT day,used FROM members WHERE enabled=1 AND id=?", (owner,)
            ).fetchone()
            if not member:
                raise Problem(401, "unauthorized")
            day = t // 86400
            used = member["used"] if member["day"] == day else 0
            if used >= cfg.daily_limit:
                raise Problem(429, "limit")
            db.execute(
                "UPDATE members SET day=?,used=? WHERE id=?", (day, used + 1, owner)
            )
            db.execute(
                """INSERT INTO jobs(id,owner,root,parent_id,depth,created,expires,question,language,
                       files,recheck,status,config_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,'queued',?)""",
                (
                    jid,
                    owner,
                    root,
                    parent_id,
                    depth,
                    t,
                    expires,
                    text,
                    language,
                    json.dumps(names, ensure_ascii=False),
                    int(recheck),
                    cfg.config_id,
                ),
            )
            db.executemany(
                "INSERT INTO materials VALUES(?,?,?)", ((jid, k, b) for k, b in files)
            )
            return self.visible(self.find(db, owner, jid))

    def delete(self, owner, job_id):
        with self.connect(write=True) as db:
            root = self.find(db, owner, job_id)["root"]
            if db.execute(
                "SELECT 1 FROM jobs WHERE root=? AND status IN ('queued','running')",
                (root,),
            ).fetchone():
                raise Problem(409, "busy")
            db.execute("DELETE FROM jobs WHERE owner=? AND root=?", (owner, root))

    def recover(self):
        # An interrupted request may already have been billed. Never replay it.
        with self.connect(write=True) as db:
            db.execute(
                "UPDATE jobs SET status='failed',error='interrupted' WHERE status='running'"
            )

    def claim(self):
        with self.connect(write=True) as db:
            job = db.execute(
                "SELECT * FROM jobs WHERE status='queued' AND expires>? ORDER BY rowid LIMIT 1",
                (now(),),
            ).fetchone()
            if not job:
                return None
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (job["id"],))
            return dict(job)

    def inputs(self, job):
        with self.connect() as db:
            self.find(db, job["owner"], job["id"])
            previous = None
            if job["parent_id"]:
                parent = self.find(db, job["owner"], job["parent_id"])
                previous = {k: parent[k] for k in ("question", "answer")}
            files = (
                []
                if previous and not job["recheck"]
                else [
                    tuple(r)
                    for r in db.execute(
                        "SELECT name,body FROM materials WHERE root=? ORDER BY rowid",
                        (job["root"],),
                    )
                ]
            )
            return files, previous

    def permitted(self, jid):
        with self.connect() as db:
            return bool(
                db.execute(
                    """SELECT 1 FROM jobs j JOIN members m ON j.owner=m.id
                                    WHERE j.id=? AND j.status='running' AND j.expires>? AND m.enabled=1""",
                    (jid, now()),
                ).fetchone()
            )

    def finish(self, jid, *, answer=None, warnings=(), error=None):
        with self.connect(write=True) as db:
            db.execute(
                """UPDATE jobs SET status=?,answer=?,warnings=?,error=?
                        WHERE id=? AND status='running' AND expires>?""",
                (
                    "failed" if error else "done",
                    answer,
                    json.dumps(warnings),
                    error,
                    jid,
                    now(),
                ),
            )
