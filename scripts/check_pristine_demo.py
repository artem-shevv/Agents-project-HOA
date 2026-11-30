"""Read-only business-state check. Login and GET requests only; never starts an agent."""

import httpx


def main():
    with httpx.Client(base_url="http://localhost:8000", timeout=30) as client:
        response = client.post("/auth/demo", json={"role": "manager"})
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        for endpoint in ["sessions", "drafts", "cases", "tickets", "publications", "notices"]:
            response = client.get("/" + endpoint)
            response.raise_for_status()
            assert response.json() == [], endpoint + " contains prior activity"
        calendar = client.get("/calendar").json()
        assert not calendar["assignments"] and len(calendar["jobs"]) == 4
        ledger = client.get("/ledger").json()
        assert len({r["period"] for r in ledger}) == 9
        assert all(r["cost_rub"] is not None for r in ledger if r["status"] == "verified")
        print(
            "Pristine demo: PASS; no runs/drafts/assignments/approvals; four unassigned jobs; nine months. No agent requests sent."
        )


if __name__ == "__main__":
    main()
