from hoa.agent import Tools
from hoa.scenarios import COMMON, SCENARIOS


def test_each_tool_has_an_individual_scenario_and_graph():
    from hoa.config import ROOT

    docs = list((ROOT / "scenarios").glob("[0-9][0-9]-*.md"))
    assert len(docs) == 8
    assert all("```mermaid" in p.read_text(encoding="utf-8") for p in docs)


def test_server_tool_scope_is_limited_to_the_chosen_workspace(store):
    for name, spec in SCENARIOS.items():
        tools = Tools(
            store,
            None,
            {"id": "not-executed", "mode": "chat", "scenario": name},
            {"id": "manager", "house": "H1"},
        )
        assert {f.__name__ for f in tools.exposed()} == COMMON | set(spec["tools"])
    general = Tools(
        store, None, {"id": "general", "mode": "chat", "scenario": "all"}, {"id": "manager", "house": "H1"}
    )
    assert {f.__name__ for f in general.exposed()} == COMMON | {
        "analyze_consumption",
        "find_incidents",
        "compare_contractor_quotes",
        "plan_maintenance",
    }


def test_database_upgrade_preserves_existing_runs_and_records_scenario(store):
    with store.connection() as db:
        db.execute("INSERT INTO users VALUES('manager','hash','manager','H1')")
        db.execute("INSERT INTO sessions VALUES('scenario-session','manager','Проверка',0)")
    run = store.enqueue(
        "manager", "scenario-session", "Проверь бюджет", "scenario-test-123", scenario="budget"
    )
    store.init()
    assert store.one("SELECT scenario FROM runs WHERE id=?", (run,))["scenario"] == "budget"
    assert store.records("H1", "budget")


async def test_workspace_document_filter_prevents_unrelated_reading(store):
    tools = Tools(
        store,
        None,
        {"id": "unused", "mode": "chat", "scenario": "schedule"},
        {"id": "manager", "house": "H1"},
    )

    async def no_event(*args):
        pass

    tools.emit = no_event
    assert "D-Q1" not in tools.allowed_sources
    assert "error" in await tools.read_document("D-Q1")
    assert (await tools.read_document("D-CALENDAR"))["id"] == "D-CALENDAR"
