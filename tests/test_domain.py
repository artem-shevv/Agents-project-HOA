from datetime import datetime, timedelta

import pytest

from hoa.domain import Domain


def test_consumption_missing_is_not_zero_and_spike_has_source(store):
    result = Domain(store, "H1").consumption()["zones"]
    by_zone = {r["zone"]: r for r in result}
    assert by_zone["Z1"]["flag"] == "normal"
    assert by_zone["Z2"]["change_percent"] > 50
    assert by_zone["Z2"]["source_id"] == "D-READINGS"
    assert by_zone["Z3"]["quantity"] is None
    assert by_zone["Z3"]["change_percent"] is None
    assert by_zone["Z3"]["flag"] == "insufficient_data"


def test_tariff_checks_trust_dates_scope_and_partial_volume(store):
    domain = Domain(store, "H1")
    current = domain.tariffs("2026-11-29")
    future = domain.tariffs()
    assert [r["id"] for r in current["applicable"]] == ["ACT-OLD"]
    assert [r["id"] for r in future["applicable"]] == ["ACT-NEW"]
    assert future["applicable"][0]["kopecks_per_unit"] / current["applicable"][0]["kopecks_per_unit"] == 1.1
    assert future["missing_zones"] == ["Z3"]
    draft = next(r for r in future["excluded"] if r["id"] == "ACT-DRAFT")
    assert len(draft["exclusion_reasons"]) == 2


def test_cheapest_incomplete_quote_is_not_ranked_as_complete(store):
    result = Domain(store, "H1").compare_quotes()
    by_id = {r["id"]: r for r in result["quotes"]}
    assert by_id["Q1"]["total_rub"] is None and not by_id["Q1"]["eligible"]
    assert by_id["Q2"]["total_rub"] == 45000 and by_id["Q2"]["eligible"]


def test_schedule_obeys_all_real_constraints(store):
    domain = Domain(store, "H1")
    result = domain.schedule()
    assert result["status"] in {"OPTIMAL", "FEASIBLE"}
    crews = {c["id"]: c for c in domain.rows("crew")}
    jobs = {j["id"]: j for j in domain.rows("job")}
    plan = {a["job"]: a for a in result["schedule"]}
    assert set(plan) == set(jobs)
    for id, assignment in plan.items():
        job, crew = jobs[id], crews[assignment["crew"]]
        start, end = assignment["start"], assignment["end"]
        origin = datetime.fromisoformat("2026-11-30T08:00+03:00")
        assert datetime.fromisoformat(assignment["starts_at"]) == origin + timedelta(hours=start)
        assert datetime.fromisoformat(assignment["ends_at"]) == origin + timedelta(hours=end)
        assert crew["skill"] == job["skill"]
        assert end - start == job["duration"]
        assert start >= job["ready"] and end <= job["deadline"]
        assert any(lo <= start and end <= hi for lo, hi in crew["available"])
        assert all(end <= lo or start >= hi for lo, hi in crew["busy"])
        assert all(start >= plan[dep]["end"] for dep in job["depends_on"])
        for other_id, other in plan.items():
            if other_id != id and other["crew"] == assignment["crew"]:
                assert end <= other["start"] or start >= other["end"]


def test_impossible_schedule_is_explicitly_infeasible(store):
    result = Domain(store, "H1").schedule(8)
    assert result["status"] == "INFEASIBLE" and result["schedule"] == []


@pytest.mark.parametrize("limit", [125000, 130000, 145000, 155000, 175000])
def test_budget_preserves_mandatory_items_and_limit(store, limit):
    result = Domain(store, "H1").budget(limit)
    ids = {r["id"] for r in result["selected"]}
    assert {"B1", "B2", "B5"} <= ids
    assert result["total_rub"] <= limit
    if limit == 155000:
        assert "B3" in ids and "B4" not in ids


def test_budget_insufficient_funds_not_silently_cut(store):
    result = Domain(store, "H1").budget(100000)
    assert result["status"] == "INFEASIBLE" and result["shortfall_rub"] == 25000


def test_closed_task_requires_a_completion_document(store):
    decisions = {r["id"]: r for r in Domain(store, "H1").decisions()["decisions"]}
    assert decisions["DEC-1"]["evidence_status"] == "closed_without_evidence"
    assert decisions["DEC-2"]["evidence_status"] == "confirmed"
    assert not decisions["DEC-1"]["overdue"]
    assert decisions["DEC-1"]["days_until_due"] == 0
    assert "ещё не просрочено" in decisions["DEC-1"]["due_state"]
    assert decisions["DEC-3"]["days_until_due"] == 2


def test_house_filter_is_enforced(store):
    assert Domain(store, "H2").consumption()["zones"] == []
    assert Domain(store, "H2").incidents()["incidents"] == []


def test_cost_ledger_uses_historical_trusted_rate_and_preserves_gaps(store):
    ledger = Domain(store, "H1").cost_ledger()
    for row in ledger:
        if row["status"] != "verified" or row["quantity"] is None:
            assert row["cost_rub"] is None
        elif row["rate_rub"] is not None:
            assert row["cost_rub"] == round(row["quantity"] * row["rate_rub"], 2)
            assert row["tariff_source"] == "D-ACT-OLD"
