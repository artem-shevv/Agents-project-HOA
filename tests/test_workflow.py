import pytest

from hoa.domain import Domain
from hoa.workflow import Workflow


def notice_case(store):
    with store.connection() as db:
        db.execute("INSERT INTO users VALUES('resident','hash','resident','H1')")
        db.execute("INSERT INTO sessions VALUES('session','resident','Свет в подвале',0)")
    run = store.enqueue(
        "resident", "session", "Не гаснет свет в подвале второго подъезда", "notice-test-123", "notice"
    )
    flow = Workflow(store)
    case = flow.create_case("H1", "resident", run, "Не гаснет свет в подвале", "Z2")
    return flow, case, run


def test_rejected_budget_remains_due_and_can_be_revised(store):
    draft = store.draft(
        "H1",
        "manager",
        "budget-run",
        "budget",
        {"title": "Бюджет декабря", "body": "План", "sources": ["D-BUDGET"]},
    )
    flow = Workflow(store)
    flow.decide(draft["id"], "H1", "manager", False, reason="Уменьшить лимит", due_date="2026-12-05")
    tasks = flow.obligations("H1")
    assert len(tasks) == 1 and tasks[0]["status"] == "needs_revision"
    assert tasks[0]["due_date"] == "2026-12-05" and "бюджет" in tasks[0]["title"].lower()
    assert flow.reopen(draft["id"], "H1")["status"] == "pending"
    assert flow.obligations("H1")[0]["status"] == "awaiting_approval"


def test_full_notice_approval_schedule_completion_path(store):
    flow, case, run = notice_case(store)
    draft = store.draft(
        "H1",
        "resident",
        run,
        "ticket",
        {
            "title": "Проверить таймер освещения",
            "body": "Осмотр подвала",
            "case_id": case["id"],
            "sources": ["D-INSPECTION"],
        },
    )
    assert flow.cases("H1", "resident")[0]["status"] == "awaiting_approval"
    flow.decide(
        draft["id"], "H1", "manager", True, work_spec={"skill": "electrician", "duration": 1, "zone_id": "Z2"}
    )
    work = flow.work_orders("H1")[0]
    assert work["status"] == "approved"
    plan = Domain(store, "H1").schedule()
    assert any(r["job"] == work["job_id"] for r in plan["schedule"])
    schedule = store.draft(
        "H1",
        "manager",
        "schedule-run",
        "schedule",
        {"title": "График работ", "body": "График", "sources": ["D-CALENDAR"], "validated_plan": plan},
    )
    flow.decide(schedule["id"], "H1", "manager", True)
    updated = flow.cases("H1", "resident")[0]
    assert updated["status"] == "scheduled" and updated["work"]["starts_at"]
    assert flow.cases("H1", "someone-else") == []
    assert flow.calendar("H1")["assignments"]
    flow.advance(work["id"], "H1", "manager", "in_progress")
    with pytest.raises(ValueError):
        flow.advance(work["id"], "H1", "manager", "completed", "")
    flow.advance(work["id"], "H1", "manager", "completed", "Таймер заменён, освещение проверено")
    assert flow.cases("H1", "resident")[0]["status"] == "completed"
    assert any("заверш" in n["title"].lower() for n in flow.notifications("H1", "resident"))


def test_schedule_approval_rechecks_collisions_and_is_idempotent(store):
    flow = Workflow(store)
    plan = Domain(store, "H1").schedule()
    draft = store.draft(
        "H1",
        "manager",
        "schedule-one",
        "schedule",
        {"title": "График", "body": "Работы", "validated_plan": plan},
    )
    flow.decide(draft["id"], "H1", "manager", True)
    flow.decide(draft["id"], "H1", "manager", True)
    assert len(flow.calendar("H1")["assignments"]) == len(plan["schedule"])
    bad = store.draft(
        "H1",
        "manager",
        "schedule-two",
        "schedule",
        {"title": "Устаревший график", "body": "Работы", "validated_plan": plan},
    )
    with pytest.raises(ValueError):
        flow.decide(bad["id"], "H1", "manager", True)


def test_outages_visible_to_resident_without_financial_documents(store):
    notifications = Workflow(store).notifications("H1", "resident")
    assert any("вод" in n["title"].lower() for n in notifications)
    assert not Workflow(store).notifications("H2", "resident")


def test_approve_one_schedule_item_leaves_others_pending(store):
    flow = Workflow(store)
    plan = Domain(store, "H1").schedule()
    draft = store.draft(
        "H1", "manager", "one-item", "schedule", {"title": "График", "body": "Работы", "validated_plan": plan}
    )
    first = min(plan["schedule"], key=lambda r: r["start"])["job"]
    result = flow.decide(draft["id"], "H1", "manager", True, selected_items=[first])
    assert result["status"] == "partial"
    assert [a["job_id"] for a in flow.calendar("H1")["assignments"]] == [first]
    assert flow.obligations("H1")[0]["status"] == "awaiting_approval"
    flow.decide(draft["id"], "H1", "manager", True, selected_items=[first])
    assert len(flow.calendar("H1")["assignments"]) == 1
    remaining = [r["job"] for r in plan["schedule"] if r["job"] != first]
    assert flow.decide(draft["id"], "H1", "manager", True, selected_items=remaining)["status"] == "approved"
    assert len(flow.calendar("H1")["assignments"]) == len(plan["schedule"])


def test_approve_one_budget_item_does_not_approve_other_drafts(store):
    plan = Domain(store, "H1").budget(155000)
    draft = store.draft(
        "H1", "manager", "budget-items", "budget", {"title": "Бюджет", "body": "План", "validated_plan": plan}
    )
    other = store.draft("H1", "manager", "other-ticket", "ticket", {"title": "Осмотр", "body": "Проверить"})
    item = plan["selected"][0]["id"]
    flow = Workflow(store)
    with pytest.raises(ValueError):
        flow.decide(draft["id"], "H1", "manager", True, selected_items=[])
    flow.decide(draft["id"], "H1", "manager", True, selected_items=[item])
    assert store.one("SELECT status FROM drafts WHERE id=?", (other["id"],))["status"] == "pending"
    import json

    published = json.loads(
        store.one("SELECT payload FROM publications WHERE draft=?", (draft["id"],))["payload"]
    )
    assert [r["id"] for r in published["validated_plan"]["selected"]] == [item]
    assert published["partial_approval"] is True


def test_partial_rejection_keeps_reminder_and_reopen_preserves_approved_items(store):
    plan = Domain(store, "H1").budget(155000)
    draft = store.draft(
        "H1", "manager", "mixed-budget", "budget", {"title": "Бюджет", "body": "План", "validated_plan": plan}
    )
    ids = [r["id"] for r in plan["selected"]]
    flow = Workflow(store)
    flow.decide(draft["id"], "H1", "manager", True, selected_items=[ids[0]])
    flow.decide(
        draft["id"],
        "H1",
        "manager",
        False,
        selected_items=[ids[1]],
        reason="Уточнить сумму",
        due_date="2026-12-05",
    )
    task = flow.obligations("H1")[0]
    assert task["status"] == "needs_revision" and task["reason"] == "Уточнить сумму"
    assert task["due_date"] == "2026-12-05"
    assert flow.decide(draft["id"], "H1", "manager", True, selected_items=ids[2:])["status"] == "rejected"
    flow.reopen(draft["id"], "H1")
    assert flow.decide(draft["id"], "H1", "manager", True, selected_items=[ids[1]])["status"] == "approved"
    assert not flow.obligations("H1")
