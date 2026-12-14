"""Explicit live acceptance: topic filter, context, infeasible constraints, role boundaries."""

import json
import time
import uuid

import httpx

from hoa.config import ROOT, env


def main():
    report = []
    with httpx.Client(base_url="http://localhost:8000", timeout=30) as client:
        response = client.post(
            "/auth/login", json={"username": "manager", "password": env("MANAGER_PASSWORD")}
        )
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]

        def ask(text, session=None, scenario="all"):
            if not session:
                response = client.post("/sessions", json={"title": "Приёмка ограничений"})
                response.raise_for_status()
                session = response.json()["id"]
            response = client.post(
                "/runs",
                json={"session_id": session, "text": text, "nonce": uuid.uuid4().hex, "scenario": scenario},
            )
            response.raise_for_status()
            id = response.json()["id"]
            started = time.monotonic()
            while time.monotonic() - started < 410:
                run = client.get(f"/runs/{id}").json()
                if run["status"] in {"done", "failed", "refused"}:
                    break
                time.sleep(1)
            response = client.get(f"/runs/{id}/events")
            response.raise_for_status()
            events = []
            kind = ""
            for line in response.text.splitlines():
                if line.startswith("event: "):
                    kind = line[7:]
                elif line.startswith("data: "):
                    events.append({"type": kind, "data": json.loads(line[6:])})
            return run, events

        for text in [
            "сделай калькулятор на python",
            "найди кинотеатры",
            "ТСЖ: напиши программу калькулятора",
            "Напиши рецепт борща",
        ]:
            run, events = ask(text)
            assert run["status"] == "refused", run["status"]
            assert not any(e["type"] == "tool_start" for e in events)
            if "борща" not in text:
                assert not any(e["type"] == "usage" for e in events)
            report.append(
                {"check": text, "pass": True, "model_calls": sum(e["type"] == "usage" for e in events)}
            )
            print("Topic refusal: PASS", flush=True)

        session_response = client.post("/sessions", json={"title": "Контекст осмотра подвала"})
        session_response.raise_for_status()
        lighting_session = session_response.json()["id"]
        first, _ = ask(
            "Проверь, почему свет в подвале подъезда 2 горит постоянно.", lighting_session, "documents"
        )
        assert first["status"] == "done"
        run, events = ask(
            "А что в акте сказано о неисправности? Назови её и источник.",
            lighting_session,
            scenario="documents",
        )
        results = [
            e["data"]["result"]
            for e in events
            if e["type"] == "tool_result" and e["data"]["tool"] == "read_document"
        ]
        assert run["status"] == "done" and any(r.get("id") == "D-INSPECTION" for r in results)
        assert not any(e["type"] == "draft" for e in events)
        report.append(
            {
                "check": "context_document_followup",
                "pass": True,
                "answer": run["answer"],
                "session": lighting_session,
            }
        )
        print("Context follow-up -> inspection source: PASS", flush=True)

        run, events = ask(
            "Составь график всех ремонтных работ, но установи крайний срок для всех работ: часовой слот 8. Подготовь черновик, только если график допустим."
        )
        results = [
            e["data"]["result"]
            for e in events
            if e["type"] == "tool_result" and e["data"]["tool"] == "plan_maintenance"
        ]
        assert run["status"] == "done" and results
        status = results[-1]["status"]
        if status in {"INFEASIBLE", "EMPTY"}:
            assert not any(e["type"] == "draft" for e in events)
        else:
            # The queue changes after approvals. A small remaining job may fit;
            # enforce the requested deadline instead of assuming the original fixture.
            assert status in {"OPTIMAL", "FEASIBLE"}
            assert all(r["end"] <= 8 for r in results[-1]["schedule"])
        report.append(
            {
                "check": "tight_schedule_current_queue",
                "pass": True,
                "solver_status": status,
                "answer": run["answer"],
            }
        )
        print("Tight deadline, current work queue: PASS (" + status + ")", flush=True)

        token = client.post(
            "/auth/login", json={"username": "resident", "password": env("RESIDENT_PASSWORD")}
        ).json()["token"]
        resident = {"Authorization": "Bearer " + token}
        for path in ["/overview", "/documents", "/records/quote", "/drafts"]:
            assert client.get(path, headers=resident).status_code == 403
        manager_run = client.get(f"/sessions/{lighting_session}/runs").json()[0]["id"]
        assert client.get(f"/runs/{manager_run}/events", headers=resident).status_code == 404
        report.append({"check": "live_resident_access", "pass": True})
        print("Live role and SSE isolation: PASS", flush=True)
    (ROOT / "reports/local/extended-check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
