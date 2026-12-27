"""Local multilingual embeddings + Qdrant. No generative fallback."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from collections import defaultdict
from datetime import date

from fastembed import TextEmbedding
from qdrant_client import QdrantClient, models

from hoa.config import EMBEDDING_MODEL, Settings
from hoa.store import Store

EMBEDDING_VERSION = 3
MIN_SCORE = 0.45
LIGHTING_TERMS = {
    "свет": "освещение",
    "света": "освещения",
    "свету": "освещению",
    "светом": "освещением",
    "свете": "освещении",
}
LIGHTING_WORD = re.compile(r"\b(?:свет|света|свету|светом|свете)\b", re.IGNORECASE)


def query_variants(phrase: str) -> list[str]:
    """Keep the original question and add a variant using the catalog's terminology."""
    alternative = LIGHTING_WORD.sub(lambda match: LIGHTING_TERMS[match.group().casefold()], phrase)
    return [phrase] if alternative == phrase else [phrase, alternative]


def embedding_text(doc: dict, part: str) -> str:
    # A short body may omit the subject entirely ("упали от ветра").
    # Every fragment needs the document title, including fragments after the first.
    return f"{doc['title']}\n\n{part}"


def chunks(text: str, size=900) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size - 120)]


def document_payload(doc: dict, chunk: int, records: list[dict]) -> dict:
    dates = {row["date"] for row in records if row.get("date")}
    document_date = doc.get("document_date") or (next(iter(dates)) if len(dates) == 1 else None)
    work_ids = {row["id"] for row in records if row["kind"] == "job"}
    if doc.get("work_id"):
        work_ids.add(doc["work_id"])
    return {
        "house": doc["house_id"],
        "doc": doc["id"],
        "chunk": chunk,
        "embedding_version": EMBEDDING_VERSION,
        "work_ids": sorted(work_ids),
        **({"document_date": f"{document_date}T00:00:00Z"} if document_date else {}),
    }


def qdrant_filter(house, available, work_id=None, date_from=None, date_to=None):
    start = date.fromisoformat(date_from) if date_from else None
    end = date.fromisoformat(date_to) if date_to else None
    if start and end and start > end:
        raise ValueError("Начало периода не может быть позже окончания")
    conditions = [
        models.FieldCondition(key="house", match=models.MatchValue(value=house)),
        models.FieldCondition(key="doc", match=models.MatchAny(any=available)),
        models.FieldCondition(key="embedding_version", match=models.MatchValue(value=EMBEDDING_VERSION)),
    ]
    if work_id:
        conditions.append(models.FieldCondition(key="work_ids", match=models.MatchValue(value=work_id)))
    if start or end:
        conditions.append(
            models.FieldCondition(
                key="document_date",
                range=models.DatetimeRange(
                    gte=f"{start}T00:00:00Z" if start else None,
                    lte=f"{end}T00:00:00Z" if end else None,
                ),
            )
        )
    return models.Filter(must=conditions)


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
            records = defaultdict(list)
            for row in self.store.all("SELECT payload FROM records"):
                record = json.loads(row["payload"])
                records[record["house_id"], record.get("source_id")].append(record)
            self._upsert(docs, fingerprint, records)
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
            self._upsert([doc], self.collection, {})

    def _upsert(self, docs, namespace, records):
        fragments = [(d, i, part) for d in docs for i, part in enumerate(chunks(d["text"]))]
        vectors = self.encoder.embed([embedding_text(d, part) for d, _, part in fragments], batch_size=16)
        points = [
            models.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{namespace}:{doc['id']}:{i}")),
                vector=vector.tolist(),
                payload=document_payload(doc, i, records.get((doc["house_id"], doc["id"]), [])),
            )
            for (doc, i, _), vector in zip(fragments, vectors, strict=True)
        ]
        if points:
            self.client.upsert(self.collection, points=points, wait=True)

    def retrieve(self, phrase, filter_, limit):
        if not phrase:
            points, _ = self.client.scroll(self.collection, scroll_filter=filter_, limit=limit)
            return points
        best = {}
        for vector in self.encoder.query_embed(query_variants(phrase)):
            points = self.client.query_points(
                self.collection,
                query=vector.tolist(),
                limit=limit,
                query_filter=filter_,
                score_threshold=MIN_SCORE,
            ).points
            for point in points:
                if point.id not in best or point.score > best[point.id].score:
                    best[point.id] = point
        return sorted(best.values(), key=lambda point: point.score, reverse=True)[:limit]

    def query(
        self,
        house: str,
        query: str,
        limit=5,
        allowed_sources: list[str] | None = None,
        work_id: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict:
        if not self.encoder or not self.collection:
            raise ValueError("Семантический индекс ещё не готов")
        query = query.strip()
        if query and not 2 <= len(query) <= 400:
            raise ValueError("Поисковая фраза должна содержать 2–400 символов")
        if not query and not (work_id or date_from or date_to):
            raise ValueError("Введите фразу или задайте фильтр работы или даты")
        available = {}
        for row in self.store.all("SELECT id,payload FROM documents WHERE house=?", (house,)):
            doc = json.loads(row["payload"])
            if doc.get("origin") != "upload" or doc.get("index_status") == "ready":
                if allowed_sources is None or row["id"] in allowed_sources:
                    available[row["id"]] = doc
        filter_ = qdrant_filter(house, list(available), work_id, date_from, date_to)
        if not available:
            return {
                "results": [],
                "status": "no_matches",
                "message": "В этой области пока нет доступных документов",
            }
        with self.lock:
            points = self.retrieve(query, filter_, max(1, min(limit, 8)))
        found = []
        seen = set()
        for hit in points:
            payload = hit.payload or {}
            source_id = payload.get("doc")
            # Only the authorized SQLite snapshot can supply the original text.
            if source_id not in available or source_id in seen:
                continue
            doc = available[source_id]
            parts = chunks(doc["text"])
            i = payload.get("chunk")
            if not isinstance(i, int) or not 0 <= i < len(parts):
                continue
            seen.add(source_id)
            found.append(
                {
                    "source_id": doc["id"],
                    "title": doc["title"],
                    "status": doc["status"],
                    "text": parts[i],
                    "score": round(hit.score, 4) if query else None,
                    "document_date": (payload.get("document_date") or "")[:10] or None,
                    "work_ids": payload.get("work_ids", []),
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
            "min_score": MIN_SCORE if query else None,
            "search": {
                "mode": "vector_and_filters" if query else "filters_only",
                "work_id": work_id,
                "date_from": date_from,
                "date_to": date_to,
                "indexed_text": "title + text fragment",
            },
            "note": "Сходство заголовка и текста с вопросом не подтверждает достоверность документа и не гарантирует, что в нём есть ответ. Прочитайте источник.",
        }
