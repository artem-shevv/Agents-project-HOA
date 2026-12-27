"""Isolated acceptance: real semantic upload and optional pinned-model complaint checks."""

import argparse
import json
import time
import uuid

from fastapi.testclient import TestClient
from qdrant_client import models

from hoa.api import create_app
from hoa.config import Settings, provider_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live-model", action="store_true", help="Two paid requests, isolated from the active demonstration"
    )
    args = parser.parse_args()
    cfg = Settings(workspace="verify-docs-" + uuid.uuid4().hex[:10])
    app = create_app(cfg, automatic_dispatch=True)
    report = {"workspace": cfg.workspace, "active_demo_unchanged": True}
    uploaded = None
    with TestClient(app) as client:
        for _ in range(120):
            if client.get("/health").json()["ready"]:
                break
            time.sleep(0.5)
        assert client.get("/health").json()["ready"]
        manager = {
            "Authorization": "Bearer " + client.post("/auth/demo", json={"role": "manager"}).json()["token"]
        }
        resident = {
            "Authorization": "Bearer " + client.post("/auth/demo", json={"role": "resident"}).json()["token"]
        }
        complaint = "упали от ветра мусорные баки, согласуйте уборку"
        query = "куча мусора, кто ответственный???"

        def ask(text):
            result = client.post("/notices", headers=resident, json={"text": text, "nonce": uuid.uuid4().hex})
            result.raise_for_status()
            id = result.json()["id"]
            started = time.monotonic()
            while time.monotonic() - started < 410:
                run = client.get("/runs/" + id, headers=resident).json()
                if run["status"] in {"done", "failed", "refused"}:
                    break
                time.sleep(0.5)
            assert run["status"] == "done", run.get("error")
            events = client.get(f"/runs/{id}/trace", headers=resident).json()
            route = provider_config()
            usage = [e["data"] for e in events if e["type"] == "usage"]
            assert usage and all(
                (u["requested_provider"], u["model"]) in {(r.provider, r.model) for r in route.routes}
                and u["allow_fallbacks"] is False
                for u in usage
            )
            return run, events

        try:
            before = client.post(
                "/documents/search", headers=manager, json={"text": query, "scenario": "incidents"}
            ).json()
            assert not before["results"]
            report["before_matches"] = 0
            print("No relevant act before upload: PASS", flush=True)
            if args.live_model:
                run, events = ask(complaint)
                drafts = client.get("/drafts", headers=manager).json()
                draft = next(d for d in drafts if d["run"] == run["id"])
                assert (
                    draft["payload"].get("evidence_status") == "unverified_report"
                    and not draft["payload"]["sources"]
                )
                assert not client.get("/tickets", headers=manager).json()
                report["complaint_without_act"] = {
                    "status": run["status"],
                    "evidence_status": "unverified_report",
                    "model_calls": sum(e["type"] == "model" for e in events),
                }
                print("Real resident agent, no act -> unverified draft, no approval: PASS", flush=True)
            # Exact regression: the subject occurs only in the title. The body
            # contains neither "мусор" nor "баки" and names no responsible person.
            content = "упали от ветра, убирали всем селом"
            result = client.post(
                "/documents/upload",
                headers=manager,
                data={
                    "title": "акт осмотра мусорных баков",
                    "scenario": "incidents",
                    "resident_visible": "true",
                    "document_date": "2026-11-29",
                    "work_id": "J3",
                },
                files={"file": ("act.txt", content.encode(), "text/plain")},
            )
            result.raise_for_status()
            uploaded = result.json()["document"]
            assert result.json()["indexed"]
            report["paraphrases"] = []
            for phrase in [
                query,
                complaint,
                "мусор уборка ответственный территория контейнеры",
                "мусор на площадке",
                "контейнеры опрокинуло, двор завален отходами",
                "кто следит за состоянием чистоты двора дома",
            ]:
                after = client.post(
                    "/documents/search", headers=manager, json={"text": phrase, "scenario": "incidents"}
                ).json()
                hit = next((h for h in after["results"] if h["source_id"] == uploaded["id"]), None)
                assert hit, {"query": phrase, "results": after}
                report["paraphrases"].append({"query": phrase, "score": hit["score"]})
            for phrase, expected in [
                ("свет не гаснет в техническом помещении", "D-INSPECTION"),
                ("завтра отключение холодной воды", "D-OUTAGE"),
                ("хочу заказать пиццу", None),
            ]:
                hits = client.post(
                    "/documents/search", headers=manager, json={"text": phrase, "scenario": "incidents"}
                ).json()["results"]
                assert not any(h["source_id"] == uploaded["id"] for h in hits)
                assert hits[0]["source_id"] == expected if expected else not hits
            assert (
                client.get(f"/documents/{uploaded['id']}/download", headers=manager).content
                == content.encode()
            )
            report["after_matches"] = len(after["results"])
            report["uploaded_source_found"] = True
            filtered = client.post(
                "/documents/search",
                headers=manager,
                json={
                    "text": query,
                    "scenario": "incidents",
                    "work_id": "J3",
                    "date_from": "2026-11-29",
                    "date_to": "2026-11-29",
                },
            )
            filtered.raise_for_status()
            assert [r["source_id"] for r in filtered.json()["results"]] == [uploaded["id"]]
            for params in [
                {"work_id": "J2"},
                {"work_id": "J3", "date_to": "2026-11-28"},
                {"work_id": "J3", "date_from": "2026-11-30"},
            ]:
                result = client.post(
                    "/documents/search", headers=manager, json={"scenario": "incidents", **params}
                )
                result.raise_for_status()
                assert not result.json()["results"], params
            result = client.post("/documents/search", headers=manager, json={"work_id": "J1"})
            result.raise_for_status()
            assert [r["source_id"] for r in result.json()["results"]] == ["D-JOBS"]
            report["work_and_date_filters"] = "passed"
            print(
                "Real FastEmbed/Qdrant: upload -> same index -> semantic retrieval -> original download: PASS",
                flush=True,
            )
            if args.live_model:
                run, events = ask(query)
                assert any(
                    e["type"] == "tool_result"
                    and e["data"].get("tool") == "read_document"
                    and e["data"]["result"].get("id") == uploaded["id"]
                    for e in events
                )
                report["resident_reads_uploaded_act"] = {
                    "status": run["status"],
                    "model_calls": sum(e["type"] == "model" for e in events),
                    "answer": run["answer"],
                }
                print(
                    "Real resident agent searches and reads explicitly shared uploaded act: PASS", flush=True
                )
            report["pass"] = True
        finally:
            if uploaded:
                app.state.search.client.delete(
                    app.state.search.collection,
                    points_selector=models.Filter(
                        must=[models.FieldCondition(key="doc", match=models.MatchValue(value=uploaded["id"]))]
                    ),
                    wait=True,
                )
    out = cfg.runtime / "verification" / "document-flow.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Isolated verification complete; no documents or runs added to the active demo.")


if __name__ == "__main__":
    main()
