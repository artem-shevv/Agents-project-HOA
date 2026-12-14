"""SQLite transactions are short; no connection is held during an LLM/embedding call."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from hoa.async_sqlite import AsyncSQLite
from hoa.config import env


def uid() -> str:
    return uuid.uuid4().hex


def dump(data) -> str:
    return json.dumps(data, ensure_ascii=False)


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 310000).hex()
    return salt + "$" + digest


def verify_password(password: str, expected: str) -> bool:
    return hmac.compare_digest(hash_password(password, expected.split("$")[0]), expected)


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.async_db = AsyncSQLite(path)
        path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def init(self):
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS records (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS records_kind ON records(house,kind);
            CREATE TABLE IF NOT EXISTS documents (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS users (
              id TEXT PRIMARY KEY, password TEXT NOT NULL, role TEXT NOT NULL, house TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), title TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS runs (
              id TEXT PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id), owner TEXT NOT NULL,
              prompt TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
              lease REAL, answer TEXT NOT NULL DEFAULT '', error TEXT, nonce TEXT NOT NULL,
              UNIQUE(owner,nonce));
            CREATE INDEX IF NOT EXISTS runs_queue ON runs(status,created);
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL REFERENCES runs(id),
              type TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS events_run ON events(run,id);
            CREATE TABLE IF NOT EXISTS drafts (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, owner TEXT NOT NULL, run TEXT NOT NULL,
              kind TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
              UNIQUE(run,kind));
            CREATE TABLE IF NOT EXISTS tickets (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, payload TEXT NOT NULL, draft TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS publications (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, payload TEXT NOT NULL, draft TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS audit (
              id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
              entity TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS login_attempts (ip TEXT PRIMARY KEY, count INTEGER, until REAL);
            """)
            if "scenario" not in {r[1] for r in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN scenario TEXT NOT NULL DEFAULT 'all'")
        from hoa.workflow import Workflow

        Workflow(self).init()

    def bootstrap_users(self):
        with self.connection() as db:
            for name, role, setting in [
                ("manager", "manager", "MANAGER_PASSWORD"),
                ("resident", "resident", "RESIDENT_PASSWORD"),
            ]:
                if db.execute("SELECT 1 FROM users WHERE id=?", (name,)).fetchone():
                    continue
                password = env(setting)
                if len(password) < 12:
                    raise ValueError(f"Запустите настройку: {setting} должен содержать минимум 12 символов")
                db.execute("INSERT INTO users VALUES(?,?,?,?)", (name, hash_password(password), role, "H1"))

    def all(self, sql: str, args=()) -> list[dict]:
        with self.connection() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def records(self, house: str, kind: str) -> list[dict]:
        return [
            json.loads(r["payload"])
            for r in self.all(
                "SELECT payload FROM records WHERE house=? AND kind=? ORDER BY id", (house, kind)
            )
        ]

    def record(self, house: str, id: str) -> dict | None:
        r = self.one("SELECT payload FROM records WHERE house=? AND id=?", (house, id))
        return json.loads(r["payload"]) if r else None

    def meta(self, key: str):
        r = self.one("SELECT value FROM metadata WHERE key=?", (key,))
        return json.loads(r["value"]) if r else None

    def event(self, run: str, type: str, data: dict):
        with self.connection() as db:
            db.execute(
                "INSERT INTO events(run,type,data,created) VALUES(?,?,?,?)",
                (run, type, dump(data), time.time()),
            )

    async def record_event(self, run: str, type: str, data: dict):
        await self.async_db.write(
            "INSERT INTO events(run,type,data,created) VALUES(?,?,?,?)", (run, type, dump(data), time.time())
        )

    def enqueue(self, owner: str, session: str, prompt: str, nonce: str, mode="chat", scenario="all") -> str:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT id FROM runs WHERE owner=? AND nonce=?", (owner, nonce)).fetchone()
            if old:
                return old["id"]
            if (
                db.execute(
                    "SELECT count(*) FROM runs WHERE owner=? AND status IN ('queued','running')", (owner,)
                ).fetchone()[0]
                >= 3
            ):
                raise ValueError("Уже выполняются три запроса; дождитесь завершения")
            id = uid()
            db.execute(
                "INSERT INTO runs(id,session,owner,prompt,mode,status,created,nonce,scenario) VALUES(?,?,?,?,?,'queued',?,?,?)",
                (id, session, owner, prompt, mode, time.time(), nonce, scenario),
            )
            return id

    def claim(self) -> dict | None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            # A lost worker never silently repeats a billable call. User can explicitly retry.
            db.execute(
                "UPDATE runs SET status='failed', error='Процесс прерван. Повторите запрос.' WHERE status='running' AND lease<?",
                (time.time(),),
            )
            row = db.execute("""SELECT * FROM runs r WHERE status='queued' AND NOT EXISTS
              (SELECT 1 FROM runs active WHERE active.session=r.session AND active.status='running')
              ORDER BY created LIMIT 1""").fetchone()
            if row is None:
                return None
            db.execute("UPDATE runs SET status='running',lease=? WHERE id=?", (time.time() + 420, row["id"]))
            return dict(row)

    def finish(self, run: str, answer: str, status="done", error=None):
        with self.connection() as db:
            db.execute("UPDATE runs SET status=?,answer=?,error=? WHERE id=?", (status, answer, error, run))

    async def finish_run(self, run: str, answer: str, status="done", error=None):
        await self.async_db.write(
            "UPDATE runs SET status=?,answer=?,error=? WHERE id=?", (status, answer, error, run)
        )

    def draft(self, house: str, owner: str, run: str, kind: str, payload: dict) -> dict:
        with self.connection() as db:
            old = db.execute("SELECT * FROM drafts WHERE run=? AND kind=?", (run, kind)).fetchone()
            if old:
                return dict(old)
            id = uid()
            db.execute(
                "INSERT INTO drafts VALUES(?,?,?,?,?,?,'pending',?)",
                (id, house, owner, run, kind, dump(payload), time.time()),
            )
            from hoa.workflow import Workflow

            Workflow(self).attach_draft(
                db,
                {"id": id, "house": house, "run": run, "kind": kind, "payload": payload, "status": "pending"},
            )
        return {"id": id, "status": "pending", "kind": kind, "payload": payload}

    def decide(self, id: str, house: str, actor: str, approve: bool) -> dict:
        from hoa.workflow import Workflow

        return Workflow(self).decide(id, house, actor, approve)
