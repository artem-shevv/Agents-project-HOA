"""Opt-in live checks. Uses only the pinned Polza route, no fake model replies."""

from __future__ import annotations

import argparse
import asyncio
import json
import time

import httpx
from google.adk.agents import LlmAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from hoa.config import ROOT, env
from hoa.model import PolzaLlm


async def provider_probe():
    calls, usages = [], []

    async def observe(kind, data):
        if kind == "usage":
            usages.append(data)

    async def check_house() -> dict:
        """Return the verified house code from the HOA database."""
        calls.append("check_house")
        return {"house_code": "H1-PROBE-OK"}

    model = PolzaLlm(observe)
    try:
        agent = LlmAgent(
            name="provider_probe",
            model=model,
            instruction="Call check_house to learn the house code. Return the exact code.",
            tools=[check_house],
        )
        runner = InMemoryRunner(agent=agent, app_name="probe")
        await runner.session_service.create_session(app_name="probe", user_id="probe", session_id="probe")
        final = ""
        async for event in runner.run_async(
            user_id="probe",
            session_id="probe",
            new_message=types.Content(role="user", parts=[types.Part(text="Какой код дома?")]),
        ):
            if event.is_final_response() and event.content:
                final = " ".join(p.text for p in event.content.parts or [] if p.text)
        assert calls and "H1-PROBE-OK" in final and len(usages) >= 2, "Неполный цикл tools/usage"
        print(
            json.dumps(
                {"provider_probe": "PASS", "tools": calls, "usage": usages, "answer": final},
                ensure_ascii=False,
            )
        )
    finally:
        await model.close()


CASES = [
    (
        "consumption",
        "Почему выросло общедомовое потребление в подъезде 2? Проверь осмотры и обозначь, что ещё нужно проверить.",
        {"analyze_consumption", "find_incidents"},
        ["D-READINGS", "D-INSPECTION"],
    ),
    (
        "tariffs",
        "Как изменится стоимость общедомовой электроэнергии в следующем месяце? Сравни с текущим тарифом и проверь применимость документов.",
        {"check_tariffs"},
        ["D-ACT-NEW"],
    ),
    (
        "quotes",
        "Сравни предложения подрядчиков на замену крана с ТЗ. Укажи неизвестные расходы и гарантию.",
        {"compare_contractor_quotes"},
        ["D-Q1", "D-Q2"],
    ),
    (
        "schedule",
        "Составь график всех ремонтных работ и сохрани черновик графика для согласования.",
        {"plan_maintenance"},
        ["D-CALENDAR", "D-JOBS"],
    ),
    (
        "budget",
        "Подготовь и сохрани черновик общедомового бюджета с лимитом 155000 рублей, сохрани обязательные статьи и резерв.",
        {"calculate_budget"},
        ["D-BUDGET"],
    ),
    (
        "decisions",
        "Проверь исполнение решений собрания. Какая закрытая задача не подтверждена актом?",
        {"check_meeting_decisions"},
        ["D-MINUTES"],
    ),
    (
        "notice",
        "В подвале подъезда 2 свет не выключается уже неделю. Проверь известные события и подготовь заявку на осмотр.",
        {"find_incidents"},
        ["D-INSPECTION"],
    ),
]


def live(base: str, scenario: str):
    report = []
    with httpx.Client(base_url=base, timeout=30) as client:
        result = client.post("/auth/login", json={"username": "manager", "password": env("MANAGER_PASSWORD")})
        result.raise_for_status()
        client.headers["Authorization"] = "Bearer " + result.json()["token"]
        for name, prompt, expected_tools, sources in CASES:
            if scenario not in {"all", name}:
                continue
            if name == "notice":
                response = client.post(
                    "/notices", json={"text": prompt, "nonce": __import__("uuid").uuid4().hex}
                )
            else:
                s = client.post("/sessions", json={"title": "Проверка · " + name})
                s.raise_for_status()
                response = client.post(
                    "/runs",
                    json={
                        "session_id": s.json()["id"],
                        "text": prompt,
                        "nonce": __import__("uuid").uuid4().hex,
                    },
                )
            response.raise_for_status()
            id = response.json()["id"]
            started = time.monotonic()
            while time.monotonic() - started < 410:
                response = client.get("/runs/" + id)
                response.raise_for_status()
                run = response.json()
                if run["status"] in {"done", "failed", "refused"}:
                    break
                time.sleep(1)
            trace = client.get(f"/runs/{id}/events", timeout=30)
            trace.raise_for_status()
            events = []
            kind = ""
            for line in trace.text.splitlines():
                if line.startswith("event: "):
                    kind = line[7:]
                elif line.startswith("data: "):
                    events.append({"type": kind, "data": json.loads(line[6:])})
            used = {e["data"].get("tool") for e in events if e["type"] == "tool_result"}
            passed = (
                run["status"] == "done"
                and expected_tools <= used
                and all(s in run["answer"] for s in sources)
            )
            draft = [e["data"] for e in events if e["type"] == "draft"]
            if name in {"schedule", "budget", "notice"}:
                passed = passed and bool(draft)
            report.append(
                {
                    "scenario": name,
                    "pass": passed,
                    "status": run["status"],
                    "tools": sorted(used),
                    "answer": run["answer"],
                    "error": run.get("error"),
                    "events": events,
                }
            )
            print(f"{name}: {'PASS' if passed else 'FAIL'} ({time.monotonic() - started:.1f}s)", flush=True)
        out = ROOT / "reports" / "local"
        out.mkdir(parents=True, exist_ok=True)
        (out / "live-check.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if not all(r["pass"] for r in report):
        raise SystemExit("Часть реальных сценариев не прошла. См. reports/local/live-check.json")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--provider", action="store_true")
    p.add_argument("--live", action="store_true")
    p.add_argument("--scenario", default="all", choices=["all"] + [r[0] for r in CASES])
    p.add_argument("--base-url", default="http://localhost:8000")
    args = p.parse_args()
    if args.provider:
        asyncio.run(provider_probe())
    elif args.live:
        live(args.base_url, args.scenario)
    else:
        p.error("Укажите --provider или --live: запросы платные")


if __name__ == "__main__":
    main()
