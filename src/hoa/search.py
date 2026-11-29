"""Local multilingual embeddings + Qdrant. No generative fallback."""

from __future__ import annotations

import hashlib
import json
import uuid

from fastembed import TextEmbedding
from qdrant_client import QdrantClient, models

from hoa.config import EMBEDDING_MODEL, Settings
from hoa.store import Store


def chunks(text: str, size=900) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size - 120)]


class Search:
    def __init__(self, settings: Settings, store: Store, client: QdrantClient | None = None):
        self.settings, self.store = settings, store
        self.client = client or QdrantClient(url=settings.qdrant_url, timeout=30, check_compatibility=False)
        self.encoder = None
        self.collection = ""

    def prepare(self):
        self.encoder = TextEmbedding(
            model_name=EMBEDDING_MODEL, cache_dir=str(self.settings.runtime / "model-cache"), threads=2
        )
        docs = [json.loads(r["payload"]) for r in self.store.all("SELECT payload FROM documents ORDER BY id")]
        fingerprint = hashlib.sha256(
            json.dumps(docs, sort_keys=True).encode() + EMBEDDING_MODEL.encode()
        ).hexdigest()
        self.collection = "hoa_" + fingerprint[:20]
        expected = sum(len(chunks(d["text"])) for d in docs)
        if self.client.collection_exists(self.collection):
            if self.client.count(self.collection, exact=True).count == expected:
                return
        else:
            self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE),
                wal_config=models.WalConfigDiff(wal_capacity_mb=1, wal_segments_ahead=0),
            )
        fragments = [(d, i, t) for d in docs for i, t in enumerate(chunks(d["text"]))]
        vectors = self.encoder.embed([t for _, _, t in fragments], batch_size=16)
        points = [
            models.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{fingerprint}:{d['id']}:{i}")),
                vector=v.tolist(),
                payload={"house": d["house_id"], "doc": d["id"], "chunk": i},
            )
            for (d, i, _), v in zip(fragments, vectors)
        ]
        self.client.upsert(self.collection, points=points, wait=True)

    def query(self, house: str, query: str, limit=5, allowed_sources: list[str] | None = None) -> dict:
        if not self.encoder or not self.collection:
            raise ValueError("Семантический индекс ещё не готов")
        if allowed_sources == []:
            return {"results": []}
        conditions = [models.FieldCondition(key="house", match=models.MatchValue(value=house))]
        if allowed_sources is not None:
            conditions.append(models.FieldCondition(key="doc", match=models.MatchAny(any=allowed_sources)))
        vector = next(self.encoder.query_embed(query)).tolist()
        result = self.client.query_points(
            self.collection,
            query=vector,
            limit=max(1, min(limit, 8)),
            query_filter=models.Filter(must=conditions),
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
                }
            )
        return {"results": found, "note": "Сходство не подтверждает достоверность или применимость документа"}
