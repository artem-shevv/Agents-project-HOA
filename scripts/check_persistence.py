"""Run after restarting API: verify stored chat context with the real pinned model."""

import json
import time
import uuid

import httpx

from hoa.config import ROOT, env


def main():
    report = json.loads((ROOT / "reports/local/extended-check.json").read_text(encoding="utf-8"))
    session = next(r["session"] for r in report if r["check"] == "context_document_followup")
    with httpx.Client(base_url="http://localhost:8000", timeout=30) as client:
        response = client.post(
            "/auth/login", json={"username": "manager", "password": env("MANAGER_PASSWORD")}
        )
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        history = client.get(f"/sessions/{session}/runs").json()
        assert len(history) >= 2
        response = client.post(
            "/runs",
            json={
                "session_id": session,
                "nonce": uuid.uuid4().hex,
                "scenario": "documents",
                "text": "Какой подъезд обсуждался в самом первом вопросе этого диалога? Назови номер.",
            },
        )
        response.raise_for_status()
        id = response.json()["id"]
        started = time.monotonic()
        while time.monotonic() - started < 410:
            run = client.get(f"/runs/{id}").json()
            if run["status"] in {"done", "failed", "refused"}:
                break
            time.sleep(1)
        digits = "".join(c for c in run["answer"] if c.isdigit())
        assert run["status"] == "done" and "2" in digits, run["status"]
        result = {
            "pass": True,
            "stored_prior_turns": len(history),
            "answer": run["answer"],
        }
        (ROOT / "reports/local/persistence-check.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("Persistent chat context after API restart: PASS")


if __name__ == "__main__":
    main()
