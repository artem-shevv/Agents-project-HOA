from __future__ import annotations

import asyncio
import hmac
import json
import time
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from google.adk.sessions import DatabaseSessionService
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from hoa.agent import execute_run
from hoa.config import Settings, env
from hoa.documents import MAX_BYTES, Documents, document_path, uploaded_sources
from hoa.domain import Domain
from hoa.importer import import_dataset
from hoa.lifecycle import run_outcome
from hoa.presentation import catalog
from hoa.scenarios import SCENARIOS
from hoa.search import Search
from hoa.store import Store, uid, verify_password
from hoa.workflow import Workflow


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class NewSession(BaseModel):
    title: str = Field(default="Новое исследование", min_length=1, max_length=100)


class Question(BaseModel):
    session_id: str
    text: str = Field(min_length=3, max_length=4000)
    nonce: str = Field(min_length=8, max_length=80)
    scenario: str = "all"


class Notice(BaseModel):
    text: str = Field(min_length=10, max_length=2000)
    nonce: str = Field(min_length=8, max_length=80)
    zone_id: str = "all"


class Decision(BaseModel):
    approve: bool
    reason: str = Field(default="", max_length=2000)
    due_date: str | None = None
    work_spec: dict | None = None
    selected_items: list[str] | None = Field(default=None, max_length=100)


class DemoLogin(BaseModel):
    role: Literal["manager", "resident"]


class SearchQuery(BaseModel):
    text: str = Field(default="", max_length=400)
    scenario: str | None = None
    work_id: str | None = Field(default=None, max_length=100)
    date_from: date | None = None
    date_to: date | None = None


class WorkDetails(BaseModel):
    skill: Literal["electrician", "plumber", "cleaner", "inspector"]
    duration: int = Field(ge=1, le=8)
    zone_id: str = "all"


class WorkStatus(BaseModel):
    status: Literal["in_progress", "completed"]
    note: str = Field(default="", max_length=3000)


class SchedulePreview(BaseModel):
    deadline_slot: int = Field(default=0, ge=0, le=168)
    job_ids: list[str] | None = Field(default=None, max_length=100)
    example: bool = False


class CrewInput(BaseModel):
    name: str = Field(min_length=3, max_length=160)
    skill: Literal["electrician", "plumber", "cleaner", "inspector"]
    shifts: list[dict[str, str]] = Field(min_length=1, max_length=14)


def create_app(
    settings: Settings | None = None,
    search_override=None,
    run_executor=execute_run,
    *,
    automatic_dispatch=False,
) -> FastAPI:
    cfg = settings or Settings()
    store = Store(cfg.db)
    flow = Workflow(store)
    document_store = Documents(store, cfg)
    state = {"ready": False, "index_error": None, "worker_seen": 0.0}
    jobs = set()
    search = search_override or Search(cfg, store)
    signing = URLSafeTimedSerializer(cfg.secret, salt="hoa-session-v1")

    @asynccontextmanager
    async def lifespan(app):
        if len(cfg.secret) < 32 or len(cfg.worker_secret) < 32:
            raise RuntimeError("Сначала выполните настройку локальных секретов")
        await asyncio.to_thread(store.init)
        await asyncio.to_thread(store.bootstrap_users)
        await asyncio.to_thread(import_dataset, store, cfg.dataset)
        await asyncio.to_thread(flow.reconcile)
        sessions = DatabaseSessionService(
            db_url="sqlite+aiosqlite:///" + str(cfg.adk_db.resolve()).replace("\\", "/")
        )
        app.state.adk_sessions = sessions

        async def index():
            try:
                await asyncio.to_thread(search.prepare)
                state["ready"] = True
            except Exception as exc:
                state["index_error"] = type(exc).__name__

        async def dispatch():
            while True:
                await dispatch_once()
                await asyncio.sleep(1)

        indexing = asyncio.create_task(index())
        dispatcher = asyncio.create_task(dispatch()) if automatic_dispatch else None
        yield
        indexing.cancel()
        if dispatcher:
            dispatcher.cancel()
        for task in jobs.copy():
            task.cancel()
        await asyncio.gather(indexing, *([dispatcher] if dispatcher else []), *jobs, return_exceptions=True)
        await sessions.close()
        if hasattr(search, "client"):
            search.client.close()

    app = FastAPI(
        title="ТСЖ · Ассистент правления", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.store, app.state.runtime_state = store, state
    app.state.search = search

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

    @app.get("/public-config")
    def public_config():
        return {"demo_login": env("DEMO_MODE", "false").lower() == "true", "workspace_id": cfg.workspace}

    @app.post("/auth/demo")
    def demo(body: DemoLogin):
        if not public_config()["demo_login"]:
            raise HTTPException(404, "Быстрый вход отключён")
        user = store.one("SELECT id,role,house FROM users WHERE id=?", (body.role,))
        if not user:
            raise HTTPException(503, "Сервис ещё запускается")
        return {"token": signing.dumps({"sub": user["id"]}), "user": user}

    @app.post("/auth/login")
    def login(body: Login, request: Request):
        ip = request.client.host if request.client else "local"
        now = time.time()
        with store.connection() as db:
            attempt = db.execute("SELECT * FROM login_attempts WHERE ip=?", (ip,)).fetchone()
            if attempt and attempt["until"] > now and attempt["count"] >= 20:
                raise HTTPException(429, "Слишком много попыток; повторите через 15 минут")
            count = attempt["count"] + 1 if attempt and attempt["until"] > now else 1
            db.execute("INSERT OR REPLACE INTO login_attempts VALUES(?,?,?)", (ip, count, now + 900))
        user = store.one("SELECT * FROM users WHERE id=?", (body.username,))
        valid = bool(user and verify_password(body.password, user["password"]))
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
        if body.scenario != "all" and body.scenario not in SCENARIOS:
            raise HTTPException(422, "Неизвестный сценарий")
        if not state["ready"]:
            raise HTTPException(503, "Готовится семантический индекс. Подождите или проверьте статус системы")
        try:
            id = store.enqueue(user["id"], body.session_id, body.text, body.nonce, scenario=body.scenario)
        except ValueError as exc:
            raise HTTPException(429, str(exc)) from None
        return {"id": id, "status": "queued"}

    @app.get("/runs/{id}")
    def get_run(id: str, user=Depends(current)):
        return own_run(id, user)

    @app.get("/runs/{id}/trace")
    def trace(id: str, user=Depends(current)):
        own_run(id, user)
        return [
            {"type": r["type"], "data": json.loads(r["data"])}
            for r in store.all("SELECT type,data FROM events WHERE run=? ORDER BY id", (id,))
        ]

    @app.get("/runs/{id}/outcome")
    def outcome(id: str, user=Depends(current)):
        return run_outcome(store, own_run(id, user))

    @app.get("/runs/{id}/events")
    async def events(
        id: str,
        request: Request,
        after: int = 0,
        last_event_id: str = Header(default=""),
        user=Depends(current),
    ):
        if not await store.async_db.one("SELECT id FROM runs WHERE id=? AND owner=?", (id, user["id"])):
            raise HTTPException(404, "Запрос не найден")
        try:
            cursor = max(after, int(last_event_id or "0"))
        except ValueError:
            raise HTTPException(400, "Некорректный Last-Event-ID") from None

        async def stream():
            nonlocal cursor
            heartbeat = time.monotonic()
            while not await request.is_disconnected():
                rows = await store.async_db.all(
                    "SELECT * FROM events WHERE run=? AND id>? ORDER BY id LIMIT 100", (id, cursor)
                )
                for row in rows:
                    cursor = row["id"]
                    yield f"id: {cursor}\nevent: {row['type']}\ndata: {row['data']}\n\n"
                run = await store.async_db.one("SELECT status,error,answer FROM runs WHERE id=?", (id,))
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
            if body.zone_id not in {"all"} | {z["id"] for z in store.records(user["house"], "zone")}:
                raise ValueError("Подъезд не найден")
            id = store.enqueue(user["id"], session, body.text, body.nonce, mode="notice")
            flow.create_case(user["house"], user["id"], id, body.text, body.zone_id)
            return {"id": id}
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
            "pending_drafts": store.one(
                "SELECT count(*) AS n FROM drafts WHERE house=? AND kind<>'budget' AND status IN ('pending','partial')",
                (user["house"],),
            )["n"],
            "incidents": domain.incidents(),
            "system": state,
            "obligations": [r for r in flow.obligations(user["house"]) if r["kind"] != "budget"],
        }

    @app.get("/records/{kind}")
    def records(
        kind: Literal["reading", "quote", "scope", "crew", "job", "incident"],
        user=Depends(manager),
    ):
        return store.records(user["house"], kind)

    @app.get("/ledger")
    def ledger(user=Depends(manager)):
        return Domain(store, user["house"]).cost_ledger()

    @app.get("/documents")
    def documents(user=Depends(manager)):
        return [
            json.loads(r["payload"])
            for r in store.all("SELECT payload FROM documents WHERE house=? ORDER BY id", (user["house"],))
        ]

    @app.get("/catalog")
    def names(user=Depends(current)):
        names = catalog(store, user["house"])
        if user["role"] == "manager":
            return names
        allowed = {z["id"] for z in store.records(user["house"], "zone")}
        for i in store.records(user["house"], "incident"):
            allowed.update({i["id"], i["source_id"]})
        allowed.update(uploaded_sources(store, user["house"], "incidents", resident=True))
        return {k: v for k, v in names.items() if k in allowed}

    @app.post("/documents/search")
    def semantic_search(body: SearchQuery, user=Depends(manager)):
        if not state["ready"]:
            raise HTTPException(503, "Поиск ещё подготавливается")
        allowed = None
        if body.scenario:
            from hoa.scenarios import SOURCES

            if body.scenario not in SCENARIOS:
                raise HTTPException(422, "Неизвестная область поиска")
            base = SOURCES.get(body.scenario)
            allowed = (
                base + uploaded_sources(store, user["house"], body.scenario) if base is not None else None
            )
        try:
            return search.query(
                user["house"],
                body.text,
                8,
                allowed,
                body.work_id,
                body.date_from.isoformat() if body.date_from else None,
                body.date_to.isoformat() if body.date_to else None,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/cases/{id}/trace")
    def case_trace(id: str, user=Depends(current)):
        case = store.one("SELECT run,resident FROM cases WHERE id=? AND house=?", (id, user["house"]))
        if not case or (user["role"] != "manager" and case["resident"] != user["id"]):
            raise HTTPException(404, "Обращение не найдено")
        return [
            {"type": r["type"], "data": json.loads(r["data"])}
            for r in store.all("SELECT type,data FROM events WHERE run=? ORDER BY id", (case["run"],))
        ]

    async def index_upload(doc):
        try:
            await asyncio.to_thread(search.index_document, doc)
        except Exception as exc:
            return await asyncio.to_thread(document_store.set_index_status, doc, "failed", type(exc).__name__)
        return await asyncio.to_thread(document_store.set_index_status, doc, "ready")

    @app.post("/documents/upload", status_code=201)
    async def upload_document(
        title: str = Form(...),
        scenario: str = Form("incidents"),
        resident_visible: bool = Form(False),
        text: str = Form(""),
        document_date: date | None = Form(None),
        work_id: str | None = Form(None, max_length=100),
        file: UploadFile | None = File(None),
        user=Depends(manager),
    ):
        if file and text.strip():
            raise HTTPException(422, "Выберите файл или вставьте текст, а не оба варианта сразу")
        if file:
            try:
                content = await file.read(MAX_BYTES + 1)
                filename = file.filename or "document.txt"
            finally:
                await file.close()
        else:
            content, filename = text.encode("utf-8"), "document.txt"
        try:
            doc, duplicate = await asyncio.to_thread(
                document_store.add,
                user,
                title,
                filename,
                content,
                scenario,
                resident_visible,
                document_date.isoformat() if document_date else None,
                work_id or None,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if doc.get("index_status") != "ready":
            doc = await index_upload(doc)
        indexed = doc["index_status"] == "ready"
        return {
            "document": doc,
            "indexed": indexed,
            "duplicate": duplicate,
            "message": "Документ доступен для поиска и чтения агентом"
            if indexed
            else "Файл сохранён, индекс пока недоступен. Повторите индексацию; повторная загрузка не нужна.",
        }

    @app.post("/documents/{id}/index")
    async def retry_document_index(id: str, user=Depends(manager)):
        row = await store.async_db.one(
            "SELECT payload FROM documents WHERE id=? AND house=?", (id, user["house"])
        )
        if not row:
            raise HTTPException(404, "Документ не найден")
        doc = json.loads(row["payload"])
        if doc.get("origin") != "upload":
            raise HTTPException(409, "Исходные документы индексируются при запуске")
        doc = await index_upload(doc)
        return {"document": doc, "indexed": doc["index_status"] == "ready"}

    @app.post("/cases/{id}/retry")
    def retry_case(id: str, user=Depends(current)):
        case = store.one("SELECT id,resident FROM cases WHERE id=? AND house=?", (id, user["house"]))
        if not case or (user["role"] != "manager" and case["resident"] != user["id"]):
            raise HTTPException(404, "Обращение не найдено")
        try:
            return flow.retry_case(id, user["house"])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/cases")
    def cases(user=Depends(current)):
        return flow.cases(user["house"], None if user["role"] == "manager" else user["id"])

    @app.get("/notifications")
    def notifications(user=Depends(current)):
        return flow.notifications(user["house"], user["id"])

    @app.post("/cases/{id}/prepare-ticket")
    def prepare_case(id: str, user=Depends(manager)):
        try:
            return flow.prepare_case(id, user["house"], user["id"])
        except KeyError:
            raise HTTPException(404, "Обращение не найдено") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/calendar")
    def calendar(user=Depends(manager)):
        return flow.calendar(user["house"])

    @app.post("/planning/preview")
    def planning_preview(body: SchedulePreview, user=Depends(manager)):
        try:
            return Domain(store, user["house"]).schedule(
                body.deadline_slot, body.job_ids, example=body.example
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/obligations")
    def obligations(user=Depends(manager)):
        return [r for r in flow.obligations(user["house"]) if r["kind"] != "budget"]

    @app.post("/drafts/{id}/reopen")
    def reopen(id: str, user=Depends(manager)):
        if store.one("SELECT id FROM drafts WHERE id=? AND house=? AND kind='budget'", (id, user["house"])):
            raise HTTPException(404, "Документ не найден")
        try:
            return flow.reopen(id, user["house"])
        except KeyError:
            raise HTTPException(404, "Документ не найден") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/work-orders")
    def work_orders(user=Depends(manager)):
        return flow.work_orders(user["house"])

    @app.post("/crews", status_code=201)
    def add_crew(body: CrewInput, user=Depends(manager)):
        try:
            return flow.add_crew(user["house"], user["id"], body.name, body.skill, body.shifts)
        except (ValueError, KeyError) as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/work-orders/{id}/details")
    def work_details(id: str, body: WorkDetails, user=Depends(manager)):
        try:
            return flow.specify_work(id, user["house"], body.model_dump())
        except KeyError:
            raise HTTPException(404, "Работа не найдена") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.post("/work-orders/{id}/status")
    def work_status(id: str, body: WorkStatus, user=Depends(manager)):
        try:
            return flow.advance(id, user["house"], user["id"], body.status, body.note)
        except KeyError:
            raise HTTPException(404, "Работа не найдена") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/documents/{id}/download")
    def download(id: str, user=Depends(manager)):
        row = store.one("SELECT payload FROM documents WHERE id=? AND house=?", (id, user["house"]))
        if not row:
            raise HTTPException(404, "Источник не найден")
        doc = json.loads(row["payload"])
        try:
            path = document_path(cfg, doc)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return FileResponse(path, filename=path.name)

    @app.get("/drafts")
    def drafts(user=Depends(manager)):
        return [
            {**r, "payload": json.loads(r["payload"])}
            for r in store.all(
                "SELECT * FROM drafts WHERE house=? AND kind<>'budget' ORDER BY created DESC",
                (user["house"],),
            )
        ]

    @app.post("/drafts/{id}/decision")
    def confirm(id: str, body: Decision, user=Depends(manager)):
        draft = store.one("SELECT kind,payload FROM drafts WHERE id=? AND house=?", (id, user["house"]))
        if draft and draft["kind"] == "budget":
            raise HTTPException(404, "Черновик не найден")
        if draft and draft["kind"] == "schedule":
            plan = json.loads(draft["payload"]).get("validated_plan", {})
            if (plan.get("schedule") or plan.get("selected")) and body.selected_items is None:
                raise HTTPException(
                    409, "Явно выберите пункты для решения; весь план не подтверждается автоматически"
                )
        try:
            return flow.decide(
                id,
                user["house"],
                user["id"],
                body.approve,
                reason=body.reason,
                due_date=body.due_date,
                work_spec=body.work_spec,
                selected_items=body.selected_items,
            )
        except KeyError:
            raise HTTPException(404, "Черновик не найден") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/publications")
    def publications(user=Depends(current)):
        rows = [
            {**r, "payload": json.loads(r["payload"])}
            for r in store.all("SELECT * FROM publications WHERE house=?", (user["house"],))
        ]
        return (
            [r for r in rows if r["payload"].get("action_kind") != "budget"]
            if user["role"] == "manager"
            else [r for r in rows if r["payload"].get("action_kind") == "notice"]
        )

    @app.get("/tickets")
    def tickets(user=Depends(manager)):
        return [
            {**r, "payload": json.loads(r["payload"])}
            for r in store.all("SELECT * FROM tickets WHERE house=?", (user["house"],))
        ]

    async def dispatch_once():
        state["worker_seen"] = time.time()
        if not state["ready"] or len(jobs) >= 4:
            return {"started": None}
        run = await asyncio.to_thread(store.claim)
        if run:
            task = asyncio.create_task(run_executor(store, search, app.state.adk_sessions, run))
            jobs.add(task)
            task.add_done_callback(jobs.discard)
        return {"started": run["id"] if run else None}

    @app.post("/internal/tick", dependencies=[Depends(worker)])
    async def tick():
        return await dispatch_once()

    return app


app = create_app(automatic_dispatch=True)
