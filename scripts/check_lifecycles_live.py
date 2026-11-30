"""Eight real agent scenarios and persisted closure, in an isolated workspace."""

import argparse
import json
import time
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from hoa.api import create_app
from hoa.config import MODEL, PROVIDER, Settings
from hoa.scenarios import SCENARIOS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live-model", action="store_true", help="Explicitly allow eight paid agent requests"
    )
    if not parser.parse_args().live_model:
        parser.error("Use --live-model to explicitly enable paid isolated checks")
    cfg = Settings(workspace="verify-lifecycle-" + uuid.uuid4().hex[:10])
    report = {"workspace": cfg.workspace, "active_demo_unchanged": True, "scenarios": {}}
    output = cfg.runtime / "verification" / "lifecycles.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(cfg, automatic_dispatch=True)) as client:
        for _ in range(180):
            if client.get("/health").json()["ready"]:
                break
            time.sleep(0.5)
        assert client.get("/health").json()["ready"]
        headers = {
            role: {
                "Authorization": "Bearer " + client.post("/auth/demo", json={"role": role}).json()["token"]
            }
            for role in ["manager", "resident"]
        }

        def request(method, path, role="manager", **kwargs):
            response = client.request(method, path, headers=headers[role], **kwargs)
            assert response.is_success, (path, response.status_code, response.text)
            return response.json()

        def ask(scenario, text, *, resident=False):
            if resident:
                queued = request(
                    "POST",
                    "/notices",
                    "resident",
                    json={"text": text, "zone_id": "all", "nonce": uuid.uuid4().hex},
                )
            else:
                session = request("POST", "/sessions", json={"title": "Приёмка · " + scenario})
                queued = request(
                    "POST",
                    "/runs",
                    json={
                        "session_id": session["id"],
                        "scenario": scenario,
                        "text": text,
                        "nonce": uuid.uuid4().hex,
                    },
                )
            role = "resident" if resident else "manager"
            started = time.monotonic()
            while time.monotonic() - started < 410:
                run = request("GET", "/runs/" + queued["id"], role)
                if run["status"] in {"done", "failed", "refused"}:
                    break
                time.sleep(0.5)
            assert run["status"] == "done", (scenario, run.get("error"), run.get("answer"))
            trace = request("GET", f"/runs/{run['id']}/trace", role)
            usage = [e["data"] for e in trace if e["type"] == "usage"]
            assert usage and all(
                u["model"] == MODEL and u["requested_provider"] == PROVIDER and u["allow_fallbacks"] is False
                for u in usage
            )
            result = {e["data"]["tool"]: e["data"]["result"] for e in trace if e["type"] == "tool_result"}
            report["scenarios"][scenario] = {
                "run_id": run["id"],
                "status": run["status"],
                "tools": sorted(result),
                "answer": run["answer"],
                "outcome": request("GET", f"/runs/{run['id']}/outcome", role),
                "seconds": round(time.monotonic() - started, 1),
            }
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(scenario + ": real ADK tools and pinned Polza route PASS", flush=True)
            return run, result

        def draft_for(run, kind):
            return next(d for d in request("GET", "/drafts") if d["run"] == run["id"] and d["kind"] == kind)

        for scenario, required in [
            ("consumption", {"analyze_consumption", "find_incidents"}),
            ("quotes", {"compare_contractor_quotes"}),
            ("decisions", {"check_meeting_decisions", "read_document"}),
            ("documents", {"search_documents", "read_document"}),
        ]:
            _, observed = ask(scenario, SCENARIOS[scenario]["prompt"])
            assert required <= set(observed), (scenario, observed.keys())

        run, observed = ask(
            "tariffs",
            "Проверь применимые тарифы общего имущества на следующий месяц инструментом. Подготовь короткое уведомление жильцам с источником и оговоркой, что объём известен не для всего дома. Сохрани черновик, ничего не публикуй сам.",
        )
        assert "check_tariffs" in observed
        notice = draft_for(run, "notice")
        request("POST", f"/drafts/{notice['id']}/decision", json={"approve": True})
        assert any(
            n["title"] == notice["payload"]["title"] for n in request("GET", "/notifications", "resident")
        )
        report["scenarios"]["tariffs"]["delivered_to_resident"] = True

        run, observed = ask("budget", SCENARIOS["budget"]["prompt"])
        assert "calculate_budget" in observed
        budget = draft_for(run, "budget")
        items = [r["id"] for r in budget["payload"]["validated_plan"]["selected"]]
        request(
            "POST",
            f"/drafts/{budget['id']}/decision",
            json={
                "approve": False,
                "selected_items": items,
                "reason": "Повторно проверить состав",
                "due_date": "2026-12-05",
            },
        )
        assert any(
            o["draft"] == budget["id"] and o["status"] == "needs_revision"
            for o in request("GET", "/obligations")
        )
        request("POST", f"/drafts/{budget['id']}/reopen")
        request("POST", f"/drafts/{budget['id']}/decision", json={"approve": True, "selected_items": items})
        assert any(p["payload"]["action_kind"] == "budget" for p in request("GET", "/publications"))
        report["scenarios"]["budget"]["rejection_reopen_publication"] = True

        run, _ = ask(
            "incidents",
            "Упали от ветра мусорные баки, согласуйте уборку. Подготовь черновик заявки по сообщению, если подтверждающего акта нет.",
            resident=True,
        )
        case = next(c for c in request("GET", "/cases", "resident") if c["run"] == run["id"])
        ticket = draft_for(run, "ticket")
        work = request("POST", f"/drafts/{ticket['id']}/decision", json={"approve": True})
        start = datetime.fromisoformat(request("GET", "/calendar")["planning_origin"])
        crew = request(
            "POST",
            "/crews",
            json={
                "name": "Бригада уборки двора",
                "skill": "cleaner",
                "shifts": [
                    {"starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=8)).isoformat()}
                ],
            },
        )
        request(
            "POST",
            f"/work-orders/{work['work_id']}/details",
            json={"skill": "cleaner", "duration": 2, "zone_id": "all"},
        )
        order = next(w for w in request("GET", "/work-orders") if w["id"] == work["work_id"])
        scheduled_run, observed = ask(
            "schedule",
            f'Подбери график только работы «{order["title"]}». В plan_maintenance передай job_ids=["{order["job_id"]}"]. Сохрани черновик графика для утверждения.',
        )
        assert "plan_maintenance" in observed
        schedule = draft_for(scheduled_run, "schedule")
        rows = schedule["payload"]["validated_plan"]["schedule"]
        assert len(rows) == 1 and rows[0]["job"] == order["job_id"] and rows[0]["crew"] == crew["id"]
        request(
            "POST",
            f"/drafts/{schedule['id']}/decision",
            json={"approve": True, "selected_items": [order["job_id"]]},
        )
        for status, note in [
            ("in_progress", ""),
            ("completed", "Мусор собран, баки установлены, площадка проверена менеджером"),
        ]:
            request("POST", f"/work-orders/{order['id']}/status", json={"status": status, "note": note})
        updated = next(c for c in request("GET", "/cases", "resident") if c["id"] == case["id"])
        assert updated["status"] == "completed" and updated["work"]["completion_note"]
        assert any(n["title"] == "Работы завершены" for n in request("GET", "/notifications", "resident"))
        assert request("GET", f"/runs/{scheduled_run['id']}/outcome")["status"] == "completed"
        assert any(
            a["job_id"] == order["job_id"] and a["status"] == "completed"
            for a in request("GET", "/calendar")["assignments"]
        )
        report["scenarios"]["incidents"]["case_completed_and_notified"] = True
        report["scenarios"]["schedule"]["assignment_completed"] = True
        for scenario, checked in report["scenarios"].items():
            checked["final_outcome"] = request(
                "GET",
                f"/runs/{checked['run_id']}/outcome",
                "resident" if scenario == "incidents" else "manager",
            )
        report["pass"] = True
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            "All eight scenarios and approval -> assignment -> completion -> notification: PASS", flush=True
        )


if __name__ == "__main__":
    main()
