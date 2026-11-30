"""Explicit live acceptance of resident -> ADK -> approval -> crew schedule -> completion."""

import json
import time
import uuid

import httpx

from hoa.config import ROOT


def main():
    report = {}
    with httpx.Client(base_url="http://localhost:8000", timeout=30) as c:

        def demo(role):
            r = c.post("/auth/demo", json={"role": role})
            r.raise_for_status()
            return {"Authorization": "Bearer " + r.json()["token"]}

        resident, manager = demo("resident"), demo("manager")

        def wait(id, headers):
            start = time.monotonic()
            while time.monotonic() - start < 410:
                r = c.get("/runs/" + id, headers=headers)
                r.raise_for_status()
                result = r.json()
                if result["status"] in {"done", "failed", "refused"}:
                    assert result["status"] == "done", result.get("error") or result["status"]
                    return result
                time.sleep(1)
            raise TimeoutError("Run did not finish")

        r = c.post(
            "/notices",
            headers=resident,
            json={
                "text": "В подвале подъезда 2 мигает свет и не выключается. Проверь известные осмотры и подготовь заявку на проверку таймера освещения.",
                "zone_id": "Z2",
                "nonce": uuid.uuid4().hex,
            },
        )
        r.raise_for_status()
        run = wait(r.json()["id"], resident)
        case = next(x for x in c.get("/cases", headers=resident).json() if x["run"] == run["id"])
        assert case["status"] == "awaiting_approval"
        draft = next(
            x
            for x in c.get("/drafts", headers=manager).json()
            if x["run"] == run["id"] and x["kind"] == "ticket"
        )
        r = c.post(
            f"/drafts/{draft['id']}/decision",
            headers=manager,
            json={"approve": True, "work_spec": {"skill": "electrician", "duration": 1, "zone_id": "Z2"}},
        )
        r.raise_for_status()
        print("Resident -> real ADK -> ticket -> manager approval: PASS", flush=True)
        s = c.post("/sessions", headers=manager, json={"title": "Проверка процесса: назначение работы"})
        s.raise_for_status()
        r = c.post(
            "/runs",
            headers=manager,
            json={
                "session_id": s.json()["id"],
                "text": "Подбери график всех неназначенных одобренных работ по обращениям жильцов. Учти уже занятые интервалы бригад. Сохрани черновик графика для согласования.",
                "nonce": uuid.uuid4().hex,
            },
        )
        r.raise_for_status()
        schedule_run = wait(r.json()["id"], manager)
        draft = next(
            x
            for x in c.get("/drafts", headers=manager).json()
            if x["run"] == schedule_run["id"] and x["kind"] == "schedule"
        )
        r = c.post(
            f"/drafts/{draft['id']}/decision",
            headers=manager,
            json={
                "approve": True,
                "selected_items": [r["job"] for r in draft["payload"]["validated_plan"]["schedule"]],
            },
        )
        r.raise_for_status()
        case = next(x for x in c.get("/cases", headers=resident).json() if x["id"] == case["id"])
        assert case["status"] == "scheduled" and case["work"]["crew_name"] and case["work"]["starts_at"]
        report["assignment"] = {k: case["work"][k] for k in ["title", "crew_name", "starts_at", "ends_at"]}
        assert any("назначен" in n["title"].lower() for n in c.get("/notifications", headers=resident).json())
        print("Real ADK schedule -> approval -> resident appointment: PASS", flush=True)
        work = case["work"]["id"]
        for status, note in [
            ("in_progress", ""),
            (
                "completed",
                "Таймер освещения проверен, режим работы восстановлен. Результат подтверждён менеджером.",
            ),
        ]:
            r = c.post(f"/work-orders/{work}/status", headers=manager, json={"status": status, "note": note})
            r.raise_for_status()
        case = next(x for x in c.get("/cases", headers=resident).json() if x["id"] == case["id"])
        assert case["status"] == "completed"
        assert any("заверш" in n["title"].lower() for n in c.get("/notifications", headers=resident).json())
        assert any("вод" in n["title"].lower() for n in c.get("/notifications", headers=resident).json())
        report.update(pass_all=True, final_status=case["status"], resident_water_notification=True)
        path = ROOT / "reports/local/workflow-v2.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Start -> completion -> resident notification: PASS", flush=True)


if __name__ == "__main__":
    main()
