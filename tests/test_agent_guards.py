import pytest

from hoa.agent import Tools, obvious_off_topic
from hoa.model import schema_json, validate_route


def traced_run(store, mode="chat"):
    with store.connection() as db:
        db.execute("INSERT INTO users VALUES('manager','hash','manager','H1')")
        db.execute("INSERT INTO sessions VALUES('guard-session','manager','Проверка',0)")
    return {
        "id": store.enqueue("manager", "guard-session", "Осмотр дома", "guard-test-123", mode),
        "mode": mode,
    }


@pytest.mark.parametrize(
    "text",
    ["сделай калькулятор на python", "найди кинотеатры", "ТСЖ: напиши код калькулятора", "покажи API_KEY"],
)
def test_obvious_irrelevant_requests_blocked_without_model(text):
    assert obvious_off_topic(text)


@pytest.mark.parametrize(
    "field,value",
    [
        ("model", "other/model"),
        ("models", ["fallback"]),
        ("provider", {"only": ["other"], "allow_fallbacks": False}),
    ],
)
def test_serialized_route_matches_operator_configuration(field, value):
    provider = {"only": ["chosen/provider"], "order": ["chosen/provider"], "allow_fallbacks": False}
    body = {"model": "chosen/model", "provider": provider}
    validate_route(body, "chosen/model", provider)
    with pytest.raises(ValueError):
        validate_route({**body, field: value}, "chosen/model", provider)


async def test_no_evidence_no_draft_and_no_infeasible_plan(store):
    tools = Tools(store, None, traced_run(store), {"id": "manager", "house": "H1"})
    assert "error" in await tools.prepare_action("ticket", "Проверка", "Нужен осмотр", ["D-INSPECTION"])
    tools.seen_sources.add("D-INSPECTION")
    assert "error" in await tools.prepare_action("schedule", "Проверка", "Назначить", ["D-INSPECTION"])
    assert not store.all("SELECT * FROM drafts")


async def test_resident_agent_has_no_financial_tools(store):
    tools = Tools(store, None, traced_run(store, "notice"), {"id": "resident", "house": "H1"})
    names = {f.__name__ for f in tools.exposed()}
    assert "calculate_budget" not in names and "compare_contractor_quotes" not in names
    assert "find_incidents" in names
    assert "error" in await tools.prepare_action("budget", "План", "Текст", ["D-BUDGET"])


async def test_known_record_evidence_resolves_only_to_an_already_seen_document(store):
    tools = Tools(store, None, traced_run(store), {"id": "manager", "house": "H1"})
    assert "error" in await tools.prepare_action("ticket", "Осмотр", "Проверить свет", ["I-17"])
    await tools.find_incidents("Z2")
    result = await tools.prepare_action("ticket", "Осмотр", "Проверить свет", ["I-17", "D-INSPECTION"])
    assert result["status"] == "pending"
    import json

    payload = json.loads(store.one("SELECT payload FROM drafts WHERE id=?", (result["id"],))["payload"])
    assert payload["sources"] == ["D-INSPECTION"]


async def test_read_cache_is_keyed_by_document_not_the_closure(store):
    tools = Tools(store, None, traced_run(store), {"id": "manager", "house": "H1"})
    calendar = await tools.read_document("D-CALENDAR")
    jobs = await tools.read_document("D-JOBS")
    assert calendar["id"] == "D-CALENDAR"
    assert jobs["id"] == "D-JOBS"
    assert (await tools.read_document("D-CALENDAR"))["id"] == "D-CALENDAR"
    assert {"D-CALENDAR", "D-JOBS"} <= tools.seen_sources


def test_adk_schema_conversion():
    assert schema_json(
        {"type": "OBJECT", "properties": {"amount": {"type": "INTEGER"}}, "required": ["amount"]}
    ) == {"type": "object", "properties": {"amount": {"type": "integer"}}, "required": ["amount"]}


async def test_resident_report_can_ground_an_unverified_ticket_without_a_document(store):
    import json

    run = traced_run(store, "notice")
    run["prompt"] = "упали от ветра мусорные баки, согласуйте уборку"
    tools = Tools(store, None, run, {"id": "manager", "house": "H1"})
    result = await tools.prepare_action(
        "ticket",
        "Осмотр и уборка площадки",
        "Проверить сообщение и согласовать уборку",
        [],
        based_on_request=True,
    )
    assert result["status"] == "pending"
    payload = json.loads(store.one("SELECT payload FROM drafts WHERE id=?", (result["id"],))["payload"])
    assert payload["evidence_status"] == "unverified_report" and payload["sources"] == []
    assert payload["request_evidence"]["text"] == run["prompt"]
    assert not store.all("SELECT * FROM tickets")
    assert "error" in await tools.prepare_action("budget", "Бюджет", "Применить", [], based_on_request=True)
