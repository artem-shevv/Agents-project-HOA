from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from google.adk.sessions import DatabaseSessionService
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from hoa.agent import execute_run
from hoa.config import Settings
from hoa.domain import Domain
from hoa.importer import import_dataset
from hoa.search import Search
from hoa.store import Store, uid, verify_password


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class NewSession(BaseModel):
    title: str = Field(default="Новое исследование", min_length=1, max_length=100)


class Question(BaseModel):
    session_id: str
    text: str = Field(min_length=3, max_length=4000)
    nonce: str = Field(min_length=8, max_length=80)


class Notice(BaseModel):
    text: str = Field(min_length=10, max_length=2000)
    nonce: str = Field(min_length=8, max_length=80)


class Decision(BaseModel):
    approve: bool


def create_app(settings: Settings | None = None, search_override=None, run_executor=execute_run) -> FastAPI:
    cfg = settings or Settings()
    store = Store(cfg.db)
    state = {"ready": False, "index_error": None, "worker_seen": 0.0}
    jobs = set()
    search = search_override or Search(cfg, store)
    signing = URLSafeTimedSerializer(cfg.secret, salt="hoa-session-v1")

    @asynccontextmanager
    async def lifespan(app):
        if len(cfg.secret) < 32 or len(cfg.worker_secret) < 32:
            raise RuntimeError("Сначала выполните настройку локальных секретов")
        store.init()
        store.bootstrap_users()
        await asyncio.to_thread(import_dataset, store, cfg.dataset)
        sessions = DatabaseSessionService(
            db_url="sqlite+aiosqlite:///" + str((cfg.runtime / "adk.sqlite").resolve()).replace("\\", "/")
        )
        app.state.adk_sessions = sessions

        async def index():
            try:
                await asyncio.to_thread(search.prepare)
                state["ready"] = True
            except Exception as exc:
                state["index_error"] = type(exc).__name__

        indexing = asyncio.create_task(index())
        yield
        indexing.cancel()
        for task in jobs.copy():
            task.cancel()
        await asyncio.gather(indexing, *jobs, return_exceptions=True)
        await sessions.close()
        if hasattr(search, "client"):
            search.client.close()

    app = FastAPI(
        title="ТСЖ · Ассистент правления", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.store, app.state.runtime_state = store, state

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def current(authorization: str = Header(default="")) -> dict:
        if not authorization.startswith("Bearer "):
            raise HTTPException(401, "Требуется вход")
        try:
            claim = signing.loads(authorization[7:], max_age=8 * 3600)
        except (BadSignature, SignatureExpired):
            raise HTTPException(401, "Сессия завершена. Войдите снова") from None
        user = store.one("SELECT id,role,house FROM users WHERE id=?", (claim.get("sub"),))
        if not user:
            raise HTTPException(401, "Пользователь не найден")
        return user

    def manager(user=Depends(current)):
        if user["role"] != "manager":
            raise HTTPException(403, "Доступно правлению")
        return user

    def worker(x_worker_secret: str = Header(default="")):
        if not hmac.compare_digest(x_worker_secret, cfg.worker_secret):
            raise HTTPException(403, "Нет доступа")

    def own_session(id, user):
        row = store.one("SELECT * FROM sessions WHERE id=? AND owner=?", (id, user["id"]))
        if not row:
            raise HTTPException(404, "Исследование не найдено")
        return row

    def own_run(id, user):
        row = store.one("SELECT * FROM runs WHERE id=? AND owner=?", (id, user["id"]))
        if not row:
            raise HTTPException(404, "Запрос не найден")
        return row

    @app.get("/health")
    def health():
        return {**state, "worker_online": time.time() - state["worker_seen"] < 15}

    @app.post("/auth/login")
    async def login(body: Login, request: Request):
        ip = request.client.host if request.client else "local"
        now = time.time()
        with store.connection() as db:
            attempt = db.execute("SELECT * FROM login_attempts WHERE ip=?", (ip,)).fetchone()
            if attempt and attempt["until"] > now and attempt["count"] >= 20:
                raise HTTPException(429, "Слишком много попыток; повторите через 15 минут")
            count = attempt["count"] + 1 if attempt and attempt["until"] > now else 1
            db.execute("INSERT OR REPLACE INTO login_attempts VALUES(?,?,?)", (ip, count, now + 900))
        user = store.one("SELECT * FROM users WHERE id=?", (body.username,))
        valid = await asyncio.to_thread(verify_password, body.password, user["password"]) if user else False
        if not valid:
            raise HTTPException(401, "Неверное имя пользователя или пароль")
        with store.connection() as db:
            db.execute("DELETE FROM login_attempts WHERE ip=?", (ip,))
        return {
            "token": signing.dumps({"sub": user["id"]}),
            "user": {k: user[k] for k in ["id", "role", "house"]},
        }

    @app.get("/auth/me")
    def me(user=Depends(current)):
        return user

    @app.post("/sessions")
    def new_session(body: NewSession, user=Depends(manager)):
        id = uid()
        with store.connection() as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (id, user["id"], body.title, time.time()))
        return {"id": id}

    @app.get("/sessions")
    def list_sessions(user=Depends(manager)):
        return store.all("SELECT * FROM sessions WHERE owner=? ORDER BY created DESC", (user["id"],))

    @app.get("/sessions/{id}/runs")
    def history(id: str, user=Depends(manager)):
        own_session(id, user)
        return store.all(
            "SELECT id,prompt,answer,status,error,created FROM runs WHERE session=? ORDER BY created", (id,)
        )

    @app.post("/runs", status_code=202)
    def new_run(body: Question, user=Depends(manager)):
        own_session(body.session_id, user)
        if not state["ready"]:
            raise HTTPException(503, "Готовится семантический индекс. Подождите или проверьте статус системы")
        try:
            id = store.enqueue(user["id"], body.session_id, body.text, body.nonce)
        except ValueError as exc:
            raise HTTPException(429, str(exc)) from None
        return {"id": id, "status": "queued"}

    @app.get("/runs/{id}")
    def get_run(id: str, user=Depends(current)):
        return own_run(id, user)

    @app.get("/runs/{id}/events")
    async def events(
        id: str,
        request: Request,
        after: int = 0,
        last_event_id: str = Header(default=""),
        user=Depends(current),
    ):
        own_run(id, user)
        try:
            cursor = max(after, int(last_event_id or "0"))
        except ValueError:
            raise HTTPException(400, "Некорректный Last-Event-ID") from None

        async def stream():
            nonlocal cursor
            heartbeat = time.monotonic()
            while not await request.is_disconnected():
                rows = await asyncio.to_thread(
                    store.all, "SELECT * FROM events WHERE run=? AND id>? ORDER BY id LIMIT 100", (id, cursor)
                )
                for row in rows:
                    cursor = row["id"]
                    yield f"id: {cursor}\nevent: {row['type']}\ndata: {row['data']}\n\n"
                run = store.one("SELECT status,error,answer FROM runs WHERE id=?", (id,))
                if run["status"] in {"done", "failed", "refused"}:
                    # Also terminates a stream for a lease-expired run without a terminal event.
                    if not rows:
                        yield "event: end\ndata: " + json.dumps(run, ensure_ascii=False) + "\n\n"
                        break
                if time.monotonic() - heartbeat > 5:
                    heartbeat = time.monotonic()
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.35)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    @app.post("/notices", status_code=202)
    def notice(body: Notice, user=Depends(current)):
        old = store.one("SELECT id FROM runs WHERE owner=? AND nonce=?", (user["id"], body.nonce))
        if old:
            return {"id": old["id"]}
        if not state["ready"]:
            raise HTTPException(503, "Готовится индекс")
        session = uid()
        with store.connection() as db:
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?)", (session, user["id"], "Обращение жильца", time.time())
            )
        try:
            return {"id": store.enqueue(user["id"], session, body.text, body.nonce, mode="notice")}
        except ValueError as exc:
            raise HTTPException(429, str(exc)) from None

    @app.get("/notices")
    def notices(user=Depends(current)):
        if user["role"] == "manager":
            return store.all(
                "SELECT r.id,r.prompt,r.answer,r.status,r.error,r.created,r.owner FROM runs r JOIN users u ON u.id=r.owner WHERE r.mode='notice' AND u.house=? ORDER BY r.created DESC",
                (user["house"],),
            )
        return store.all(
            "SELECT id,prompt,answer,status,error,created FROM runs WHERE owner=? AND mode='notice' ORDER BY created DESC",
            (user["id"],),
        )

    @app.get("/overview")
    def overview(user=Depends(manager)):
        domain = Domain(store, user["house"])
        return {
            **domain.overview(),
            "consumption": domain.consumption(),
            "decisions": domain.decisions(),
            "pending_drafts": store.one(
                "SELECT count(*) AS n FROM drafts WHERE house=? AND status='pending'", (user["house"],)
            )["n"],
            "incidents": domain.incidents(),
            "system": state,
        }

    @app.get("/records/{kind}")
    def records(
        kind: Literal["reading", "quote", "crew", "job", "budget", "regulation", "decision", "incident"],
        user=Depends(manager),
    ):
        return store.records(user["house"], kind)

    @app.get("/documents")
    def documents(user=Depends(manager)):
        return [
            json.loads(r["payload"])
            for r in store.all("SELECT payload FROM documents WHERE house=? ORDER BY id", (user["house"],))
        ]

    @app.get("/documents/{id}/download")
    def download(id: str, user=Depends(manager)):
        row = store.one("SELECT payload FROM documents WHERE id=? AND house=?", (id, user["house"]))
        if not row:
            raise HTTPException(404, "Источник не найден")
        doc = json.loads(row["payload"])
        path = (cfg.dataset / doc["file"]).resolve()
        if not path.is_relative_to(cfg.dataset.resolve()) or not path.is_file():
            raise HTTPException(404, "Файл отсутствует")
        if hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha256"]:
            raise HTTPException(409, "Документ изменён после импорта")
        return FileResponse(path, filename=path.name)

    @app.get("/drafts")
    def drafts(user=Depends(manager)):
        return [
            {**r, "payload": json.loads(r["payload"])}
            for r in store.all("SELECT * FROM drafts WHERE house=? ORDER BY created DESC", (user["house"],))
        ]

    @app.post("/drafts/{id}/decision")
    def confirm(id: str, body: Decision, user=Depends(manager)):
        try:
            return store.decide(id, user["house"], user["id"], body.approve)
        except KeyError:
            raise HTTPException(404, "Черновик не найден") from None

    @app.get("/publications")
    def publications(user=Depends(current)):
        rows = [
            {**r, "payload": json.loads(r["payload"])}
            for r in store.all("SELECT * FROM publications WHERE house=?", (user["house"],))
        ]
        return (
            rows
            if user["role"] == "manager"
            else [r for r in rows if r["payload"].get("action_kind") == "notice"]
        )

    @app.get("/tickets")
    def tickets(user=Depends(manager)):
        return [
            {**r, "payload": json.loads(r["payload"])}
            for r in store.all("SELECT * FROM tickets WHERE house=?", (user["house"],))
        ]

    @app.post("/internal/tick", dependencies=[Depends(worker)])
    async def tick():
        state["worker_seen"] = time.time()
        if not state["ready"] or len(jobs) >= 4:
            return {"started": None}
        run = await asyncio.to_thread(store.claim)
        if run:
            task = asyncio.create_task(run_executor(store, search, app.state.adk_sessions, run))
            jobs.add(task)
            task.add_done_callback(jobs.discard)
        return {"started": run["id"] if run else None}

    return app


app = create_app()
