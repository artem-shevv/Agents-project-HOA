"""Uploaded knowledge: immutable originals, explicit visibility and index state."""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from datetime import date
from pathlib import Path

from docx import Document
from openpyxl import load_workbook

from hoa.scenarios import SCENARIOS
from hoa.store import dump, uid

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 100_000
SUFFIXES = {".txt", ".md", ".docx", ".xlsx"}


def extract_text(filename, content):
    suffix = Path(filename).suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError("Поддерживаются TXT, MD, DOCX и XLSX")
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Файл пустой или превышает 5 МБ")
    try:
        if suffix in {".txt", ".md"}:
            text = content.decode("utf-8-sig")
        else:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 20 * 1024 * 1024:
                    raise ValueError("Слишком большой объём распакованного документа")
            if suffix == ".docx":
                doc = Document(io.BytesIO(content))
                text = "\n".join(
                    [p.text for p in doc.paragraphs]
                    + [" | ".join(c.text for c in row.cells) for table in doc.tables for row in table.rows]
                )
            else:
                workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
                try:
                    text = "\n".join(
                        " | ".join(str(c) for c in row if c is not None)
                        for sheet in workbook
                        for row in sheet.values
                    )
                finally:
                    workbook.close()
    except (UnicodeError, zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("Не удалось прочитать документ. Для TXT/MD используйте UTF-8") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Не удалось извлечь текст из документа; проверьте формат файла") from exc
    if not text.strip() or "\x00" in text:
        raise ValueError("В документе нет пригодного для поиска текста")
    if len(text) > MAX_TEXT:
        raise ValueError("В документе больше 100000 символов; разделите его на части")
    return text.strip()


def uploaded_sources(store, house, scenario=None, *, resident=False):
    result = []
    for row in store.all("SELECT id,payload FROM documents WHERE house=?", (house,)):
        doc = json.loads(row["payload"])
        if doc.get("origin") != "upload" or doc.get("index_status") != "ready":
            continue
        if resident and (doc.get("visibility") != "residents" or doc.get("scenario") != "incidents"):
            continue
        if scenario and doc.get("scenario") != scenario:
            continue
        result.append(row["id"])
    return result


def document_path(settings, doc):
    base = settings.workspace_dir if doc.get("origin") == "upload" else settings.dataset
    path = (base / doc["file"]).resolve()
    if not path.is_relative_to(base.resolve()) or not path.is_file():
        raise ValueError("Файл документа отсутствует")
    if hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha256"]:
        raise ValueError("Документ изменён после добавления")
    return path


class Documents:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings

    def add(
        self,
        user,
        title,
        filename,
        content,
        scenario,
        resident_visible=False,
        document_date=None,
        work_id=None,
    ):
        title = title.strip()
        if not 3 <= len(title) <= 160 or scenario not in SCENARIOS:
            raise ValueError("Укажите название от 3 до 160 символов и область применения")
        if resident_visible and scenario != "incidents":
            raise ValueError("Агенту жильцов доступны только явно разрешённые документы области «Обращения»")
        text = extract_text(filename, content)
        checksum = hashlib.sha256(content).hexdigest()
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if document_date:
                document_date = date.fromisoformat(document_date).isoformat()
            if (
                work_id
                and not db.execute(
                    """SELECT 1 FROM records WHERE house=? AND kind='job' AND id=?
                UNION ALL SELECT 1 FROM work_orders WHERE house=? AND job_id=?""",
                    (user["house"], work_id, user["house"], work_id),
                ).fetchone()
            ):
                raise ValueError("Работа не найдена в этом доме")
            for row in db.execute("SELECT payload FROM documents WHERE house=?", (user["house"],)):
                doc = json.loads(row["payload"])
                if (
                    doc.get("origin") == "upload"
                    and doc["sha256"] == checksum
                    and doc.get("scenario") == scenario
                    and doc.get("visibility") == ("residents" if resident_visible else "management")
                    and doc.get("document_date") == document_date
                    and doc.get("work_id") == work_id
                ):
                    return doc, True
            id = "UP-" + uid()
            relative = "uploads/" + id + Path(filename).suffix.lower()
            path = self.settings.workspace_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            doc = {
                "id": id,
                "house_id": user["house"],
                "title": title,
                "text": text,
                "file": relative,
                "sha256": checksum,
                "status": "uploaded_unverified",
                "origin": "upload",
                "owner": user["id"],
                "scenario": scenario,
                "visibility": "residents" if resident_visible else "management",
                "index_status": "pending",
                "uploaded_at": time.time(),
                "record_ids": [],
                "document_date": document_date,
                "work_id": work_id,
            }
            try:
                with path.open("xb") as out:
                    out.write(content)
                db.execute("INSERT INTO documents VALUES(?,?,?)", (id, user["house"], dump(doc)))
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return doc, False

    def set_index_status(self, doc, status, error=None):
        with self.store.connection() as db:
            current = db.execute(
                "SELECT payload FROM documents WHERE id=? AND house=?", (doc["id"], doc["house_id"])
            ).fetchone()
            if not current:
                raise KeyError(doc["id"])
            value = json.loads(current["payload"])
            value.update(index_status=status, index_error=error)
            db.execute(
                "UPDATE documents SET payload=? WHERE id=? AND house=?",
                (dump(value), doc["id"], doc["house_id"]),
            )
        return value
