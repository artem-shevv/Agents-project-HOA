import pytest

from hoa.domain import Domain
from hoa.workflow import Workflow


def test_every_approved_plan_job_can_be_started_and_completed(store):
    flow = Workflow(store)
    plan = Domain(store, "H1").schedule()
    draft = store.draft(
        "H1",
        "manager",
        "base-lifecycle",
        "schedule",
        {"title": "Плановые работы", "body": "График", "validated_plan": plan},
    )
    flow.decide(draft["id"], "H1", "manager", True, selected_items=[r["job"] for r in plan["schedule"]])
    works = {w["job_id"]: w for w in flow.work_orders("H1")}
    assert set(works) == {r["job"] for r in plan["schedule"]}
    for work in sorted(works.values(), key=lambda w: w["starts_at"]):
        assert work["status"] == "scheduled"
        flow.advance(work["id"], "H1", "manager", "in_progress")
        flow.advance(
            work["id"], "H1", "manager", "completed", "Работа выполнена, результат проверен менеджером"
        )
    assert all(w["status"] == "completed" for w in flow.work_orders("H1"))
    flow.reconcile()
    assert all(w["status"] == "completed" for w in flow.work_orders("H1"))


def test_targeted_schedule_includes_required_predecessors_only(store):
    plan = Domain(store, "H1").schedule(job_ids=["J2"])
    assert plan["status"] in {"OPTIMAL", "FEASIBLE"}
    assert {r["job"] for r in plan["schedule"]} == {"J1", "J2"}
    with pytest.raises(ValueError, match="не найдена|не готова"):
        Domain(store, "H1").schedule(job_ids=["missing-work"])


def test_partial_schedule_outcome_preserves_the_existing_assignment(store):
    from hoa.lifecycle import run_outcome

    flow = Workflow(store)
    plan = Domain(store, "H1").schedule()
    draft = store.draft(
        "H1",
        "manager",
        "partial-outcome",
        "schedule",
        {"title": "График", "body": "Работы", "validated_plan": plan},
    )
    first = min(plan["schedule"], key=lambda r: r["start"])["job"]
    flow.decide(draft["id"], "H1", "manager", True, selected_items=[first])
    outcome = run_outcome(store, {"id": "partial-outcome", "status": "done"})
    assert outcome["status"] == "awaiting_approval" and "Часть" in outcome["message"]
    assert len(flow.calendar("H1")["assignments"]) == 1


def test_cleanup_case_survives_rejection_then_reaches_assignment_and_completion(store):
    from datetime import datetime, timedelta

    from hoa.lifecycle import run_outcome

    flow = Workflow(store)
    case = flow.create_case(
        "H1", "resident", "cleanup-run", "Упали от ветра мусорные баки, согласуйте уборку"
    )
    draft = flow.prepare_case(case["id"], "H1", "manager")
    flow.decide(draft["id"], "H1", "manager", False, reason="Уточнить место", due_date="2026-12-02")
    assert flow.cases("H1")[0]["status"] == "revision_required"
    assert run_outcome(store, {"id": "cleanup-run", "status": "done"})["status"] == "needs_revision"
    flow.reopen(draft["id"], "H1")
    result = flow.decide(draft["id"], "H1", "manager", True)
    work = flow.work_orders("H1")[0]
    assert result["work_id"] == work["id"] and work["status"] == "needs_details"
    start = datetime.fromisoformat(flow.calendar("H1")["planning_origin"])
    crew = flow.add_crew(
        "H1",
        "manager",
        "Бригада уборки",
        "cleaner",
        [{"starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=8)).isoformat()}],
    )
    assert crew not in flow.crews("H2")
    flow.specify_work(work["id"], "H1", {"skill": "cleaner", "duration": 2, "zone_id": "all"})
    assert run_outcome(store, {"id": "cleanup-run", "status": "done"})["status"] == "ready_for_planning"
    plan = Domain(store, "H1").schedule(job_ids=[work["job_id"]])
    assert len(plan["schedule"]) == 1 and plan["schedule"][0]["crew"] == crew["id"]
    schedule = store.draft(
        "H1",
        "manager",
        "cleanup-schedule",
        "schedule",
        {"title": "Уборка двора", "body": "График", "validated_plan": plan},
    )
    flow.decide(
        schedule["id"],
        "H1",
        "manager",
        False,
        selected_items=[work["job_id"]],
        reason="Повторно проверить смены",
    )
    assert not flow.calendar("H1")["assignments"] and flow.jobs("H1")
    flow.reopen(schedule["id"], "H1")
    flow.decide(schedule["id"], "H1", "manager", True, selected_items=[work["job_id"]])
    assert flow.cases("H1", "resident")[0]["status"] == "scheduled"
    assert run_outcome(store, {"id": "cleanup-schedule", "status": "done"})["status"] == "scheduled"
    flow.advance(work["id"], "H1", "manager", "in_progress")
    with pytest.raises(ValueError):
        flow.advance(work["id"], "H1", "manager", "completed", "")
    flow.advance(
        work["id"], "H1", "manager", "completed", "Мусор собран, баки установлены, площадка проверена"
    )
    assert flow.cases("H1", "resident")[0]["status"] == "completed"
    assert run_outcome(store, {"id": "cleanup-run", "status": "done"})["status"] == "completed"
    visible = Domain(store, "H1", "resident").incidents()["cases"]
    assert visible[0]["work"]["completion_note"] and visible[0]["status"] == "completed"
    assert not Domain(store, "H1", "other-resident").incidents()["cases"]
    assert any("заверш" in n["title"].lower() for n in flow.notifications("H1", "resident"))


def test_outcomes_for_absent_source_infeasible_budget_and_published_notice(store):
    from hoa.lifecycle import run_outcome

    with store.connection() as db:
        db.execute("INSERT INTO users VALUES('manager','hash','manager','H1')")
        db.execute("INSERT INTO sessions VALUES('outcomes','manager','Проверка',0)")
    run = store.enqueue("manager", "outcomes", "Проверь документы", "outcomes-check", scenario="documents")
    store.finish(run, "По этим запросам источники не найдены")
    store.event(run, "tool_result", {"tool": "search_documents", "result": {"results": []}})
    assert run_outcome(store, store.one("SELECT * FROM runs WHERE id=?", (run,)))["status"] == "not_found"
    store.event(run, "tool_result", {"tool": "calculate_budget", "result": {"status": "INFEASIBLE"}})
    assert (
        run_outcome(store, store.one("SELECT * FROM runs WHERE id=?", (run,)))["status"]
        == "conditions_not_met"
    )
    draft = store.draft(
        "H1", "manager", run, "notice", {"title": "Отключение воды", "body": "Завтра с 10 до 12"}
    )
    Workflow(store).decide(draft["id"], "H1", "manager", True)
    assert run_outcome(store, store.one("SELECT * FROM runs WHERE id=?", (run,)))["status"] == "published"
    assert any(n["title"] == "Отключение воды" for n in Workflow(store).notifications("H1", "resident"))
