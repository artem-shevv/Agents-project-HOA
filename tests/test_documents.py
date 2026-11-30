import io
import json

import numpy as np
import pytest
from docx import Document
from qdrant_client import QdrantClient, models

from hoa.agent import Tools
from hoa.config import Settings
from hoa.documents import Documents, document_path, extract_text
from hoa.search import EMBEDDING_VERSION, Search, chunks
from hoa.store import Store


@pytest.fixture
def uploads(store, tmp_path):
    cfg = Settings(runtime=tmp_path, workspace="uploads-test")
    return Documents(store, cfg)


def test_upload_extracts_real_docx_and_preserves_original_bytes(uploads):
    document = Document()
    document.add_paragraph("Мусорные баки опрокинуты ветром. Нужна уборка площадки.")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "Подъезд 1"
    data = io.BytesIO()
    document.save(data)
    blob = data.getvalue()
    doc, duplicate = uploads.add(
        {"id": "manager", "house": "H1"}, "Акт осмотра двора", "../../осмотр.docx", blob, "incidents", True
    )
    assert not duplicate and "Подъезд 1" in doc["text"]
    assert doc["status"] == "uploaded_unverified" and doc["index_status"] == "pending"
    assert document_path(uploads.settings, doc).read_bytes() == blob
    assert document_path(uploads.settings, doc).is_relative_to(uploads.settings.workspace_dir)
    same, duplicate = uploads.add(
        {"id": "manager", "house": "H1"}, "Повтор", "осмотр.docx", blob, "incidents", True
    )
    assert duplicate and same["id"] == doc["id"]


@pytest.mark.parametrize(
    "filename,content",
    [("scan.pdf", b"pdf"), ("empty.txt", b""), ("broken.docx", b"not zip"), ("zero.txt", b"abc\x00")],
)
def test_invalid_or_empty_uploads_have_readable_errors(filename, content):
    with pytest.raises(ValueError):
        extract_text(filename, content)


def test_uploaded_financial_document_cannot_be_exposed_to_resident(uploads):
    with pytest.raises(ValueError, match="жильцов"):
        uploads.add({"id": "manager", "house": "H1"}, "Бюджет", "budget.txt", b"Finance", "budget", True)


def test_resident_tool_scope_only_includes_explicitly_shared_uploads(uploads, store):
    user = {"id": "manager", "house": "H1"}
    public, _ = uploads.add(user, "Акт двора", "a.txt", "Уборка после ветра".encode(), "incidents", True)
    private, _ = uploads.add(user, "Договор", "b.txt", "Внутренний документ".encode(), "incidents", False)
    for doc in [public, private]:
        uploads.set_index_status(doc, "ready")
    tools = Tools(store, None, {"id": "unused", "mode": "notice"}, {"id": "resident", "house": "H1"})
    assert public["id"] in tools.allowed_sources and private["id"] not in tools.allowed_sources


class FixedEncoder:
    """Vector-index permission test, not a substitute for semantic acceptance."""

    def __init__(self, **kwargs):
        pass

    def embed(self, texts, **kwargs):
        for _ in texts:
            yield np.ones(384, dtype=np.float32)

    query_embed = embed


def test_upload_indexes_incrementally_and_does_not_leak_between_workspaces(
    uploads, store, tmp_path, dataset, monkeypatch
):
    from hoa.importer import import_dataset

    monkeypatch.setattr("hoa.search.TextEmbedding", FixedEncoder)
    client = QdrantClient(":memory:")
    search = Search(uploads.settings, store, client)
    search.prepare()
    collection = search.collection
    doc, _ = uploads.add(
        {"id": "manager", "house": "H1"},
        "Акт о баках",
        "act.txt",
        "Баки упали от ветра".encode(),
        "incidents",
        True,
    )
    search.index_document(doc)
    uploads.set_index_status(doc, "ready")
    assert search.query("H1", "баки", allowed_sources=[doc["id"]])["results"][0]["source_id"] == doc["id"]
    search.prepare()
    assert search.collection == collection
    other_store = Store(tmp_path / "other.sqlite")
    other_store.init()
    import_dataset(other_store, dataset)
    other = Search(uploads.settings, other_store, client)
    other.prepare()
    assert other.collection == collection
    assert not other.query("H1", "баки", allowed_sources=[doc["id"]])["results"]
    assert not search.query("H2", "баки", allowed_sources=[doc["id"]])["results"]
    client.close()


def test_existing_index_is_upgraded_in_place_and_every_fragment_gets_its_title(uploads, store, monkeypatch):
    class RecordingEncoder(FixedEncoder):
        texts = []

        def embed(self, texts, **kwargs):
            self.texts.extend(texts)
            yield from super().embed(texts, **kwargs)

    monkeypatch.setattr("hoa.search.TextEmbedding", RecordingEncoder)
    client = QdrantClient(":memory:")
    search = Search(uploads.settings, store, client)
    search.prepare()
    doc, _ = uploads.add(
        {"id": "manager", "house": "H1"},
        "акт осмотра мусорных баков",
        "act.txt",
        ("упали от ветра, убирали всем селом\n" * 40).encode(),
        "incidents",
        True,
    )
    search.index_document(doc)
    uploads.set_index_status(doc, "ready")
    for part in chunks(doc["text"]):
        assert f"{doc['title']}\n\n{part}" in RecordingEncoder.texts
    collection = search.collection
    before = client.scroll(collection, limit=1000)[0]
    # Simulate the previous body-only index, including a ready upload. Point counts
    # alone must not cause the old vectors to be reused after a code update.
    client.delete_payload(
        collection,
        keys=["embedding_version"],
        points=[p.id for p in before],
        wait=True,
    )
    RecordingEncoder.texts.clear()
    search.prepare()
    after = client.scroll(collection, limit=1000)[0]
    assert search.collection == collection
    assert {p.id for p in before} == {p.id for p in after}
    assert all(p.payload["embedding_version"] == EMBEDDING_VERSION for p in after)
    for row in store.all("SELECT payload FROM documents"):
        source = json.loads(row["payload"])
        assert all(
            f"{source['title']}\n\n{part}" in RecordingEncoder.texts for part in chunks(source["text"])
        )
    RecordingEncoder.texts.clear()
    search.prepare()
    assert not RecordingEncoder.texts, "A normal restart must reuse the upgraded index"
    hits = search.query("H1", "мусор", allowed_sources=[doc["id"]])["results"]
    assert hits and hits[0]["text"] in chunks(doc["text"])
    # Source text must remain the original text, not the prefixed indexing input.
    assert doc["title"] not in hits[0]["text"]
    assert client.count(
        collection,
        count_filter=models.Filter(
            must=[models.FieldCondition(key="doc", match=models.MatchValue(value=doc["id"]))]
        ),
    ).count == len(chunks(doc["text"]))
    client.close()
