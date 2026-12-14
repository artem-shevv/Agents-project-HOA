import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from hoa.api import create_app
from hoa.config import Settings
from hoa.domain import Domain
from hoa.store import hash_password, uid


class OfflineSearch:
    """Test double only for HTTP permissions/queue; never substituted in deployment."""

    def prepare(self):
        pass

    def index_document(self, doc):
        if getattr(self, "fail_index", False):
            raise ConnectionError("offline index")


async def queue_probe(store, search, sessions, run):
    store.event(run["id"], "status", {"message": "test"})
    await asyncio.sleep(0)
    store.finish(run["id"], "HTTP queue test, not a model response")
    store.event(run["id"], "final", {"text": "HTTP queue test, not a model response"})


@pytest.fixture
def client(tmp_path, dataset):
    cfg = Settings(runtime=tmp_path / "runtime", dataset=dataset, secret="s" * 40, worker_secret="w" * 40)
    app = create_app(cfg, OfflineSearch(), queue_probe)
    store = app.state.store
    store.init()
    with store.connection() as db:
        for id, role, house in [
            ("manager", "manager", "H1"),
            ("resident", "resident", "H1"),
            ("manager2", "manager", "H2"),
            ("resident2", "resident", "H1"),
        ]:
            db.execute(
                "INSERT INTO users VALUES(?,?,?,?)", (id, hash_password("test-password-123"), role, house)
            )
    with TestClient(app) as result:
        for _ in range(100):
            if result.get("/health").json()["ready"]:
                break
            time.sleep(0.01)
        yield result, store


def auth(client, username="manager"):
    result = client.post("/auth/login", json={"username": username, "password": "test-password-123"})
    assert result.status_code == 200
    return {"Authorization": "Bearer " + result.json()["token"]}


def test_crew_resources_and_run_outcomes_are_role_and_house_scoped(client):
    from datetime import datetime, timedelta

    http, store = client
    manager, resident, other_house = auth(http), auth(http, "resident"), auth(http, "manager2")
    start = datetime.fromisoformat(http.get("/calendar", headers=manager).json()["planning_origin"])
    body = {
        "name": "Бригада уборки двора",
        "skill": "cleaner",
        "shifts": [{"starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=8)).isoformat()}],
    }
    assert http.post("/crews", headers=resident, json=body).status_code == 403
    created = http.post("/crews", headers=manager, json=body)
    assert created.status_code == 201
    crew = created.json()
    assert any(c["id"] == crew["id"] for c in http.get("/calendar", headers=manager).json()["crews"])
    assert not any(c["id"] == crew["id"] for c in http.get("/calendar", headers=other_house).json()["crews"])
    body["shifts"].append(body["shifts"][0])
    assert http.post("/crews", headers=manager, json=body).status_code == 409
    session = http.post("/sessions", headers=manager, json={"title": "Проверка этапа"}).json()
    run = http.post(
        "/runs", headers=manager, json={"session_id": session["id"], "text": "Проверь план", "nonce": uid()}
    ).json()
    assert http.get(f"/runs/{run['id']}/outcome", headers=other_house).status_code == 404
    assert http.get(f"/runs/{run['id']}/outcome", headers=resident).status_code == 404
    assert http.get(f"/runs/{run['id']}/outcome", headers=manager).json()["status"] == "running"
    assert len(store.all("SELECT * FROM crew_resources")) == 1


def test_removed_scenarios_cannot_be_requested_through_manager_api(client):
    http, store = client
    manager = auth(http)
    session = http.post("/sessions", headers=manager, json={"title": "Проверка"}).json()["id"]
    for scenario in ("tariffs", "budget", "decisions"):
        response = http.post(
            "/runs",
            headers=manager,
            json={
                "session_id": session,
                "scenario": scenario,
                "text": "Выполни сценарий",
                "nonce": uid(),
            },
        )
        assert response.status_code == 422
    legacy = store.draft("H1", "manager", "legacy", "budget", {"title": "Бюджет", "body": "Архив"})
    assert not http.get("/drafts", headers=manager).json()
    assert (
        http.post(f"/drafts/{legacy['id']}/decision", headers=manager, json={"approve": True}).status_code
        == 404
    )
    assert any(d["id"] == "D-ACT-OLD" for d in http.get("/documents", headers=manager).json())
    assert http.get("/ledger", headers=manager).json()


def test_cp_sat_preview_uses_real_solver_without_saving_actions(client):
    http, store = client
    manager = auth(http)
    path = "/planning/preview"
    assert http.post(path, headers=auth(http, "resident"), json={}).status_code == 403
    valid = http.post(path, headers=manager, json={"example": True, "job_ids": ["J2"]}).json()
    slots = {r["job"]: (r["start"], r["end"]) for r in valid["schedule"]}
    assert set(slots) == {"J1", "J2"} and slots["J1"][1] <= slots["J2"][0]
    invalid = http.post(path, headers=manager, json={"example": True, "deadline_slot": 1}).json()
    assert invalid["status"] == "INFEASIBLE" and not invalid["schedule"]
    for table in ["drafts", "assignments", "runs"]:
        assert not store.all("SELECT * FROM " + table)


def test_login_and_role_boundary(client):
    http, _ = client
    assert http.get("/overview").status_code == 401
    assert http.post("/auth/login", json={"username": "manager", "password": "wrong"}).status_code == 401
    resident = auth(http, "resident")
    assert http.get("/overview", headers=resident).status_code == 403
    assert http.get("/documents", headers=resident).status_code == 403
    assert http.get("/records/quote", headers=resident).status_code == 403
    assert http.post("/sessions", headers=resident, json={}).status_code == 403


def test_upload_index_retry_permissions_and_original_download(client):
    http, store = client
    manager = auth(http)
    resident = auth(http, "resident")
    fields = {
        "title": "Акт осмотра контейнерной площадки",
        "scenario": "incidents",
        "resident_visible": "true",
    }
    blob = "После ветра упали мусорные баки. Требуется уборка.".encode()
    assert (
        http.post(
            "/documents/upload", headers=resident, data=fields, files={"file": ("act.txt", blob)}
        ).status_code
        == 403
    )
    http.app.state.search.fail_index = True
    response = http.post("/documents/upload", headers=manager, data=fields, files={"file": ("act.txt", blob)})
    assert response.status_code == 201 and response.json()["indexed"] is False
    doc = response.json()["document"]
    assert doc["index_status"] == "failed"
    http.app.state.search.fail_index = False
    assert http.post(f"/documents/{doc['id']}/index", headers=manager).json()["indexed"] is True
    assert http.get(f"/documents/{doc['id']}/download", headers=manager).content == blob
    assert http.get(f"/documents/{doc['id']}/download", headers=auth(http, "manager2")).status_code == 404
    assert doc["id"] in http.get("/catalog", headers=resident).json()
    assert http.post(f"/documents/{doc['id']}/index", headers=resident).status_code == 403


def test_retry_case_is_explicit_idempotent_and_survives_reconciliation(client):
    from hoa.workflow import Workflow

    http, store = client
    resident = auth(http, "resident")
    run = http.post(
        "/notices",
        headers=resident,
        json={"text": "Упали от ветра мусорные баки, согласуйте уборку", "nonce": uid()},
    ).json()["id"]
    store.finish(run, "", "failed", "old missing evidence")
    case = http.get("/cases", headers=resident).json()[0]
    assert http.post(f"/cases/{case['id']}/retry", headers=auth(http, "resident2")).status_code == 404
    retried = http.post(f"/cases/{case['id']}/retry", headers=resident).json()["id"]
    assert retried != run
    assert http.post(f"/cases/{case['id']}/retry", headers=resident).json()["id"] == retried
    Workflow(store).reconcile()
    assert len(http.get("/cases", headers=resident).json()) == 1
    assert http.get(f"/cases/{case['id']}/trace", headers=auth(http)).status_code == 200
    assert http.get(f"/cases/{case['id']}/trace", headers=auth(http, "resident2")).status_code == 404


def test_tenant_document_and_data_boundary(client):
    http, _ = client
    other = auth(http, "manager2")
    assert http.get("/records/quote", headers=other).json() == []
    assert http.get("/documents/D-ACT-NEW/download", headers=other).status_code == 404
    owner = auth(http)
    assert http.get("/documents/D-ACT-NEW/download", headers=owner).status_code == 200


def test_owned_sessions_queue_nonce_and_sse_replay(client):
    http, _ = client
    manager = auth(http)
    other = auth(http, "manager2")
    session = http.post("/sessions", headers=manager, json={"title": "Test"}).json()["id"]
    body = {"session_id": session, "text": "Проверь общедомовой бюджет", "nonce": uid()}
    first = http.post("/runs", headers=manager, json=body)
    assert first.status_code == 202
    run = first.json()["id"]
    assert http.post("/runs", headers=manager, json=body).json()["id"] == run
    assert http.post("/runs", headers=other, json={**body, "nonce": uid()}).status_code == 404
    assert http.get(f"/runs/{run}", headers=other).status_code == 404
    assert http.get(f"/runs/{run}/events", headers=other).status_code == 404
    assert http.post("/internal/tick").status_code == 403
    assert http.post("/internal/tick", headers={"X-Worker-Secret": "w" * 40}).json()["started"] == run
    replay = http.get(f"/runs/{run}/events", headers=manager)
    assert replay.status_code == 200
    assert "text/event-stream" in replay.headers["content-type"]
    assert "event: final" in replay.text and "event: end" in replay.text
    ids = [int(line[4:]) for line in replay.text.splitlines() if line.startswith("id: ")]
    replay_after = http.get(f"/runs/{run}/events", headers={**manager, "Last-Event-ID": str(ids[-1])})
    assert "event: final" not in replay_after.text
    assert "event: end" in replay_after.text


def test_resident_notice_is_automatic_and_private(client):
    http, _ = client
    resident, other = auth(http, "resident"), auth(http, "resident2")
    body = {"text": "В подвале подъезда 2 постоянно горит свет", "nonce": uid()}
    first = http.post("/notices", headers=resident, json=body)
    assert first.status_code == 202
    assert http.post("/notices", headers=resident, json=body).json() == first.json()
    assert len(http.get("/notices", headers=resident).json()) == 1
    assert http.get("/notices", headers=other).json() == []
    assert len(http.get("/notices", headers=auth(http)).json()) == 1
    tick = http.post("/internal/tick", headers={"X-Worker-Secret": "w" * 40})
    assert tick.json()["started"] == first.json()["id"]


def test_draft_confirmation_is_role_checked_and_idempotent(client):
    http, store = client
    draft = store.draft(
        "H1",
        "manager",
        "run-test",
        "ticket",
        {"title": "Тестовая заявка", "body": "Осмотр", "sources": ["D-INSPECTION"]},
    )
    assert store.all("SELECT * FROM tickets") == []
    path = f"/drafts/{draft['id']}/decision"
    assert http.post(path, headers=auth(http, "resident"), json={"approve": True}).status_code == 403
    assert http.post(path, headers=auth(http, "manager2"), json={"approve": True}).status_code == 404
    owner = auth(http)
    assert http.post(path, headers=owner, json={"approve": True}).json()["status"] == "approved"
    assert http.post(path, headers=owner, json={"approve": True}).json()["status"] == "approved"
    assert len(store.all("SELECT * FROM tickets")) == 1
    assert len(store.all("SELECT * FROM audit")) == 1


def test_queue_serializes_same_session_and_stale_runs_fail(client):
    http, store = client
    headers = auth(http)
    session = http.post("/sessions", headers=headers, json={}).json()["id"]
    ids = [store.enqueue("manager", session, "Проверь бюджет", uid()) for _ in range(2)]
    assert store.claim()["id"] == ids[0]
    assert store.claim() is None
    with store.connection() as db:
        db.execute("UPDATE runs SET lease=0 WHERE id=?", (ids[0],))
    assert store.claim()["id"] == ids[1]
    assert store.one("SELECT status FROM runs WHERE id=?", (ids[0],))["status"] == "failed"


def test_demo_buttons_only_when_enabled_and_keep_role_permissions(client, monkeypatch):
    http, _ = client
    monkeypatch.setenv("DEMO_MODE", "false")
    assert http.post("/auth/demo", json={"role": "manager"}).status_code == 404
    monkeypatch.setenv("DEMO_MODE", "true")
    result = http.post("/auth/demo", json={"role": "resident"})
    assert result.status_code == 200
    headers = {"Authorization": "Bearer " + result.json()["token"]}
    assert http.get("/calendar", headers=headers).status_code == 403
    assert any("вод" in n["title"].lower() for n in http.get("/notifications", headers=headers).json())


def test_http_end_to_end_case_work_and_resident_calendar_updates(client):
    http, store = client
    resident = auth(http, "resident")
    manager = auth(http)
    response = http.post(
        "/notices",
        headers=resident,
        json={"text": "В подвале второго подъезда не гаснет свет", "zone_id": "Z2", "nonce": uid()},
    )
    assert response.status_code == 202
    case = http.get("/cases", headers=resident).json()[0]
    assert http.get("/cases", headers=auth(http, "resident2")).json() == []
    draft = http.post(f"/cases/{case['id']}/prepare-ticket", headers=manager).json()["id"]
    assert http.post(f"/drafts/{draft}/decision", headers=resident, json={"approve": True}).status_code == 403
    assert (
        http.post(
            f"/drafts/{draft}/decision",
            headers=manager,
            json={"approve": True, "work_spec": {"skill": "electrician", "duration": 1, "zone_id": "Z2"}},
        ).status_code
        == 200
    )
    plan = Domain(store, "H1").schedule()
    scheduled = store.draft(
        "H1",
        "manager",
        "schedule-http",
        "schedule",
        {"title": "График заявок", "body": "График", "validated_plan": plan},
    )
    assert (
        http.post(f"/drafts/{scheduled['id']}/decision", headers=manager, json={"approve": True}).status_code
        == 409
    )
    assert store.one("SELECT count(*) AS n FROM assignments")["n"] == 0
    assert (
        http.post(
            f"/drafts/{scheduled['id']}/decision",
            headers=manager,
            json={"approve": True, "selected_items": [r["job"] for r in plan["schedule"]]},
        ).status_code
        == 200
    )
    case = http.get("/cases", headers=resident).json()[0]
    assert case["status"] == "scheduled" and case["work"]["crew_name"]
    assert any("назначен" in n["title"].lower() for n in http.get("/notifications", headers=resident).json())
    work = case["work"]["id"]
    assert (
        http.post(f"/work-orders/{work}/status", headers=resident, json={"status": "in_progress"}).status_code
        == 403
    )
    assert (
        http.post(f"/work-orders/{work}/status", headers=manager, json={"status": "in_progress"}).status_code
        == 200
    )
    assert (
        http.post(
            f"/work-orders/{work}/status",
            headers=manager,
            json={"status": "completed", "note": "Таймер проверен, неисправность устранена"},
        ).status_code
        == 200
    )
    assert http.get("/cases", headers=resident).json()[0]["status"] == "completed"
