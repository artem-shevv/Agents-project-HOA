import io

import numpy as np
import pytest
from docx import Document
from qdrant_client import QdrantClient

from hoa.agent import Tools
from hoa.config import Settings
from hoa.documents import Documents, document_path, extract_text
from hoa.search import Search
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
