"""Exercise the actual Qdrant filter and query engine with controlled vectors."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from google.adk.sessions import InMemorySessionService
from qdrant_client import QdrantClient

from hoa.agent import execute_run
from hoa.config import Settings
from hoa.documents import Documents
from hoa.model import PolzaLlm
from hoa.search import Search


class SharedTopicEncoder:
    """Make all results equally similar so the test cannot pass on ranking alone."""

    def __init__(self, **kwargs):
        pass

    def embed(self, texts, **kwargs):
        for _ in texts:
            yield np.ones(384, dtype=np.float32)

    query_embed = embed


@pytest.fixture
def indexed(store, tmp_path, monkeypatch):
    monkeypatch.setattr("hoa.search.TextEmbedding", SharedTopicEncoder)
    cfg = Settings(runtime=tmp_path)
    client = QdrantClient(":memory:")
    search = Search(cfg, store, client)
    search.prepare()
    docs = Documents(store, cfg)
    owner = {"house": "H1", "id": "manager"}
    for day, work in [("2026-11-11", "J3"), ("2026-11-12", "J3"), ("2026-11-11", "J2"), (None, "J3")]:
        doc, _ = docs.add(
            owner,
            f"Акт ремонта {day}",
            "repair.txt",
            b"Same text",
            "schedule",
            document_date=day,
            work_id=work,
        )
        search.index_document(doc)
        docs.set_index_status(doc, "ready")
    try:
        yield search
    finally:
        client.close()


def test_qdrant_combines_similarity_exact_work_and_inclusive_dates(indexed):
    hits = indexed.query("H1", "ремонт таймера", work_id="J3", date_from="2026-11-11", date_to="2026-11-12")[
        "results"
    ]
    assert {hit["document_date"] for hit in hits} == {"2026-11-11", "2026-11-12"}
    assert all(hit["work_ids"] == ["J3"] and hit["score"] == 1 for hit in hits)
    assert not indexed.query("H2", "", work_id="J3")["results"]
    assert not indexed.query("H1", "", allowed_sources=["D-JOBS"], work_id="J3", date_to="2026-11-12")[
        "results"
    ]


def test_lighting_term_variant_rescues_a_low_score_with_the_same_filters(indexed, monkeypatch):
    attempted = []

    def query_embed(phrases):
        for phrase in phrases:
            attempted.append(phrase)
            # Indexed vectors are all ones. The original question falls below the threshold.
            yield np.full(384, 1 if phrase.startswith("освещение") else -1, dtype=np.float32)

    monkeypatch.setattr(indexed.encoder, "query_embed", query_embed)
    phrase = "свет горит в подвале"
    source = ["D-INSPECTION"]
    hits = indexed.query("H1", phrase, allowed_sources=source, date_to="2026-11-11")["results"]
    assert attempted == [phrase, "освещение горит в подвале"]
    assert [hit["source_id"] for hit in hits] == source
    assert hits[0]["score"] == 1
    assert not indexed.query("H1", phrase, allowed_sources=source, date_from="2026-11-12")["results"]
    assert not indexed.query("H2", phrase, allowed_sources=source)["results"]


def test_qdrant_searches_by_work_or_date_without_a_phrase(indexed):
    hits = indexed.query("H1", "", work_id="J1")["results"]
    assert [hit["source_id"] for hit in hits] == ["D-JOBS"]
    assert hits[0]["score"] is None
    hits = indexed.query(
        "H1", "", allowed_sources=["D-INSPECTION", "D-OUTAGE"], date_from="2026-11-11", date_to="2026-11-11"
    )["results"]
    assert [hit["source_id"] for hit in hits] == ["D-INSPECTION"]
    assert not indexed.query("H1", "", work_id="J3", date_from="2026-11-13")["results"]


@pytest.mark.parametrize("start,end", [("2026-02-30", None), ("2026-11-12", "2026-11-11")])
def test_qdrant_rejects_invalid_date_ranges(indexed, start, end):
    with pytest.raises(ValueError):
        indexed.query("H1", "", work_id="J3", date_from=start, date_to=end)


async def test_adk_search_tool_passes_work_and_dates_to_qdrant(indexed, store, monkeypatch):
    """Exercise the actual Runner, tool schema, callback and retrieval path without Polza."""
    from hoa.config import ModelConfig

    monkeypatch.setattr("hoa.model.provider_config", lambda: ModelConfig(api_key="test-key", provider="test-route"))
    args = {"query": "ремонт таймера", "work_id": "J3", "date_from": "2026-11-12", "date_to": "2026-11-12"}

    async def completion(self, messages, tools=None, *, max_tokens):
        self._calls += 1
        calls = []
        if self._calls == 1:
            assert not tools and max_tokens == 60
            content = '{"allowed": true}'
        elif self._calls == 2:
            search_tool = next(t["function"] for t in tools if t["function"]["name"] == "search_documents")
            assert set(args) <= set(search_tool["parameters"]["properties"])
            content = None
            calls = [
                SimpleNamespace(
                    id="search-1",
                    function=SimpleNamespace(name="search_documents", arguments=json.dumps(args)),
                )
            ]
        else:
            result = json.loads(next(m["content"] for m in messages if m["role"] == "tool"))
            assert [hit["document_date"] for hit in result["results"]] == ["2026-11-12"]
            content = "Найден акт ремонта за 12 ноября."
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        )

    monkeypatch.setattr(PolzaLlm, "complete", completion)
    with store.connection() as conn:
        conn.execute("INSERT INTO users VALUES('manager','hash','manager','H1')")
        conn.execute("INSERT INTO sessions VALUES('search-check','manager','Проверка',0)")
    run = store.enqueue("manager", "search-check", "Найди акт ремонта", "search-check-123", scenario="all")
    await execute_run(store, indexed, InMemorySessionService(), store.claim())
    assert store.one("SELECT status FROM runs WHERE id=?", (run,))["status"] == "done"
    started = store.one("SELECT data FROM events WHERE run=? AND type='tool_start'", (run,))
    assert json.loads(started["data"])["arguments"] == args
