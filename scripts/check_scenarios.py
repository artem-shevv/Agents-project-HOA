"""Opt-in paid checks of the real eight evaluation workspaces; never approves drafts."""

import argparse
import json
import time
import uuid

import httpx

from hoa.config import MODEL, PROVIDER, ROOT
from hoa.scenarios import SCENARIOS

REQUIRED = {
    "consumption": {"analyze_consumption", "find_incidents"},
    "tariffs": {"check_tariffs"},
    "incidents": {"find_incidents", "prepare_action"},
    "quotes": {"compare_contractor_quotes"},
    "schedule": {"plan_maintenance"},
    "budget": {"calculate_budget", "prepare_action"},
    "decisions": {"check_meeting_decisions", "read_document"},
    "documents": {"get_house_context", "search_documents", "read_document"},
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=["all", *SCENARIOS], default="all")
    args = parser.parse_args()
    report = []
    out = ROOT / "reports/local/scenarios.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url="http://localhost:8000", timeout=30) as client:
        login = client.post("/auth/demo", json={"role": "manager"})
        login.raise_for_status()
        client.headers["Authorization"] = "Bearer " + login.json()["token"]
        for name, spec in SCENARIOS.items():
            if args.scenario not in {"all", name}:
                continue
            session = client.post("/sessions", json={"title": "Проверка · " + spec["title"]})
            session.raise_for_status()
            response = client.post(
                "/runs",
                json={
                    "session_id": session.json()["id"],
                    "scenario": name,
                    "text": spec["prompt"],
                    "nonce": uuid.uuid4().hex,
                },
            )
            response.raise_for_status()
            run_id = response.json()["id"]
            started = time.monotonic()
            while time.monotonic() - started < 420:
                response = client.get("/runs/" + run_id)
                response.raise_for_status()
                run = response.json()
                if run["status"] in {"done", "failed", "refused"}:
                    break
                time.sleep(1)
            trace = client.get(f"/runs/{run_id}/trace")
            trace.raise_for_status()
            events = trace.json()
            results = [e["data"] for e in events if e["type"] == "tool_result"]
            used = {r["tool"] for r in results}
            latest = {r["tool"]: r["result"] for r in results}
            errors = [tool for tool, result in latest.items() if result.get("error")]
            recovered = sorted({r["tool"] for r in results if r["result"].get("error")} - set(errors))
            passed = run["status"] == "done" and REQUIRED[name] <= used and not errors
            if name == "schedule":
                plans = [r["result"] for r in results if r["tool"] == "plan_maintenance"]
                if plans and plans[-1].get("status") in {"OPTIMAL", "FEASIBLE"}:
                    passed = passed and "prepare_action" in used
            usage = [e["data"] for e in events if e["type"] == "usage"]
            route_ok = bool(usage) and all(
                u["model"] == MODEL
                and u["requested_provider"] == PROVIDER
                and u["actual_provider"] in {None, PROVIDER}
                and u["allow_fallbacks"] is False
                for u in usage
            )
            report.append(
                {
                    "scenario": name,
                    "pass": passed and route_ok,
                    "status": run["status"],
                    "seconds": round(time.monotonic() - started, 1),
                    "tools": sorted(used),
                    "recovered_tool_errors": recovered,
                    "route_ok": route_ok,
                    "model_calls": sum(e["type"] == "model" for e in events),
                    "run_id": run_id,
                    "answer": run["answer"],
                    "error": run.get("error"),
                    "events": events,
                }
            )
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"{name}: {'PASS' if report[-1]['pass'] else 'FAIL'}; tools={','.join(sorted(used))}; {report[-1]['seconds']}s",
                flush=True,
            )
    if not all(r["pass"] for r in report):
        raise SystemExit("Some real scenarios did not pass. See reports/local/scenarios.json")


if __name__ == "__main__":
    main()
