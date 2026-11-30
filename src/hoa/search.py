"""Local multilingual embeddings + Qdrant. No generative fallback."""

from __future__ import annotations

import hashlib
import json
import threading
import uuid

from fastembed import TextEmbedding
from qdrant_client import QdrantClient, models

from hoa.config import EMBEDDING_MODEL, Settings
from hoa.store import Store

EMBEDDING_VERSION = 2
MIN_SCORE = 0.45


def embedding_text(doc: dict, part: str) -> str:
    # A short body may omit the subject entirely ("упали от ветра").
    # Every fragment needs the document title, including fragments after the first.
    return f"{doc['title']}\n\n{part}"


def chunks(text: str, size=900) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size - 120)]


class Search:
    def __init__(self, settings: Settings, store: Store, client: QdrantClient | None = None):
        self.settings, self.store = settings, store
        self.client = client or QdrantClient(url=settings.qdrant_url, timeout=30, check_compatibility=False)
        self.encoder = None
        self.collection = ""
        self.lock = threading.RLock()

    def prepare(self):
        if self.encoder is None:
            self.encoder = TextEmbedding(
                model_name=EMBEDDING_MODEL, cache_dir=str(self.settings.runtime / "model-cache"), threads=2
            )
        all_docs = [
            json.loads(r["payload"]) for r in self.store.all("SELECT payload FROM documents ORDER BY id")
        ]
        docs = [d for d in all_docs if d.get("origin") != "upload"]
        fingerprint = hashlib.sha256(
            json.dumps(docs, sort_keys=True).encode() + EMBEDDING_MODEL.encode()
        ).hexdigest()
        self.collection = "hoa_" + fingerprint[:20]
        expected = sum(len(chunks(d["text"])) for d in docs)
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE),
                wal_config=models.WalConfigDiff(wal_capacity_mb=1, wal_segments_ahead=0),
            )
        seed_filter = models.Filter(
            must=[
                models.FieldCondition(key="doc", match=models.MatchAny(any=[d["id"] for d in docs])),
                models.FieldCondition(
                    key="embedding_version", match=models.MatchValue(value=EMBEDDING_VERSION)
                ),
            ]
        )
        if self.client.count(self.collection, count_filter=seed_filter, exact=True).count != expected:
            fragments = [(d, i, t) for d in docs for i, t in enumerate(chunks(d["text"]))]
            vectors = self.encoder.embed([embedding_text(d, t) for d, _, t in fragments], batch_size=16)
            points = [
                models.PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{fingerprint}:{d['id']}:{i}")),
                    vector=v.tolist(),
                    payload={
                        "house": d["house_id"],
                        "doc": d["id"],
                        "chunk": i,
                        "embedding_version": EMBEDDING_VERSION,
                    },
                )
                for (d, i, _), v in zip(fragments, vectors)
            ]
            self.client.upsert(self.collection, points=points, wait=True)
        from hoa.documents import Documents

        documents = Documents(self.store, self.settings)
        for doc in all_docs:
            if doc.get("origin") == "upload":
                try:
                    match = models.Filter(
                        must=[
                            models.FieldCondition(key="doc", match=models.MatchValue(value=doc["id"])),
                            models.FieldCondition(
                                key="embedding_version", match=models.MatchValue(value=EMBEDDING_VERSION)
                            ),
                        ]
                    )
                    if doc.get("index_status") == "ready" and self.client.count(
                        self.collection, count_filter=match, exact=True
                    ).count == len(chunks(doc["text"])):
                        continue
                    self.index_document(doc)
                    documents.set_index_status(doc, "ready")
                except Exception as exc:
                    documents.set_index_status(doc, "failed", type(exc).__name__)

    def index_document(self, doc):
        if not self.encoder or not self.collection:
            raise ValueError("Семантический индекс ещё не готов")
        with self.lock:
            parts = chunks(doc["text"])
            vectors = self.encoder.embed([embedding_text(doc, p) for p in parts], batch_size=16)
            points = [
                models.PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.collection}:{doc['id']}:{i}")),
                    vector=v.tolist(),
                    payload={
                        "house": doc["house_id"],
                        "doc": doc["id"],
                        "chunk": i,
                        "embedding_version": EMBEDDING_VERSION,
                    },
                )
                for i, v in enumerate(vectors)
            ]
            self.client.upsert(self.collection, points=points, wait=True)

    def query(self, house: str, query: str, limit=5, allowed_sources: list[str] | None = None) -> dict:
        if not self.encoder or not self.collection:
            raise ValueError("Семантический индекс ещё не готов")
        available = []
        for row in self.store.all("SELECT id,payload FROM documents WHERE house=?", (house,)):
            doc = json.loads(row["payload"])
            if doc.get("origin") != "upload" or doc.get("index_status") == "ready":
                if allowed_sources is None or row["id"] in allowed_sources:
                    available.append(row["id"])
        if not available:
            return {
                "results": [],
                "status": "no_matches",
                "message": "В этой области пока нет доступных документов",
            }
        conditions = [models.FieldCondition(key="house", match=models.MatchValue(value=house))]
        conditions.append(models.FieldCondition(key="doc", match=models.MatchAny(any=available)))
        conditions.append(
            models.FieldCondition(key="embedding_version", match=models.MatchValue(value=EMBEDDING_VERSION))
        )
        with self.lock:
            vector = next(self.encoder.query_embed(query)).tolist()
            result = self.client.query_points(
                self.collection,
                query=vector,
                limit=max(1, min(limit, 8)),
                query_filter=models.Filter(must=conditions),
                score_threshold=MIN_SCORE,
            )
        found = []
        for hit in result.points:
            payload = hit.payload or {}
            if allowed_sources is not None and payload.get("doc") not in allowed_sources:
                continue
            # Qdrant payload is an index, never the authorization authority.
            row = self.store.one(
                "SELECT payload FROM documents WHERE id=? AND house=?", (payload.get("doc"), house)
            )
            if not row:
                continue
            doc = json.loads(row["payload"])
            parts = chunks(doc["text"])
            i = payload.get("chunk")
            if not isinstance(i, int) or not 0 <= i < len(parts):
                continue
            found.append(
                {
                    "source_id": doc["id"],
                    "title": doc["title"],
                    "status": doc["status"],
                    "text": parts[i],
                    "score": round(hit.score, 4),
                    "origin": doc.get("origin", "dataset"),
                    "verification": "Загружен пользователем; подлинность не подтверждена"
                    if doc.get("origin") == "upload"
                    else "Источник набора данных",
                }
            )
        return {
            "results": found,
            "status": "candidates" if found else "no_matches",
            "message": "Найдены кандидаты; проверьте соответствие вопросу"
            if found
            else "По этой формулировке подходящих фрагментов не найдено. Это не доказывает отсутствие документа: попробуйте другую формулировку или уточните область поиска.",
            "min_score": MIN_SCORE,
            "note": "Сходство заголовка и текста с вопросом не подтверждает достоверность документа и не гарантирует, что в нём есть ответ. Прочитайте источник.",
        }
