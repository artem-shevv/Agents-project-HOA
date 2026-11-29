"""Validate and import a public dataset; never runs the generator."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from docx import Document
from openpyxl import load_workbook

from hoa.config import Settings
from hoa.presentation import presentation_records
from hoa.store import Store, dump


def validate_dataset(path: Path) -> dict:
    path = path.resolve()
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if "dataset.json" not in manifest:
        raise ValueError("В manifest отсутствует dataset.json")
    for name, expected in manifest.items():
        file = (path / name).resolve()
        if not file.is_relative_to(path) or not file.is_file():
            raise ValueError("Недопустимый путь в manifest")
        if hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Нарушена целостность: {name}")
    data = json.loads((path / "dataset.json").read_text(encoding="utf-8"))
    if data["schema_version"] != 1:
        raise ValueError("Версия формата не поддерживается")
    ids = [r["id"] for r in data["records"]]
    doc_ids = [d["id"] for d in data["documents"]]
    if len(ids) != len(set(ids)) or len(doc_ids) != len(set(doc_ids)):
        raise ValueError("Повторяющиеся идентификаторы")
    for row in data["records"]:
        if row.get("source_id") and row["source_id"] not in doc_ids:
            raise ValueError("Факт ссылается на отсутствующий документ")
        for ref in row.get("depends_on", []):
            if ref not in ids:
                raise ValueError("Нарушена зависимость работ")
    for doc in data["documents"]:
        file = (path / doc["file"]).resolve()
        if not file.is_relative_to(path) or doc["file"] not in manifest:
            raise ValueError("Документ за пределами публичного набора")
        if manifest[doc["file"]] != doc["sha256"]:
            raise ValueError("Хеш документа не совпадает")
        if file.suffix == ".docx":
            text = "\n".join(p.text for p in Document(file).paragraphs)
        elif file.suffix == ".xlsx":
            workbook = load_workbook(file, read_only=True, data_only=True)
            text = "\n".join(
                str(cell) for sheet in workbook for row in sheet.values for cell in row if cell is not None
            )
            workbook.close()
        else:
            raise ValueError("Неизвестный формат документа")
        if doc["text"] not in text:
            raise ValueError("Текст индекса расходится с исходным документом")
    return data


def import_dataset(store: Store, path: Path) -> dict:
    data = validate_dataset(path)
    fingerprint = hashlib.sha256((path / "dataset.json").read_bytes()).hexdigest()
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT value FROM metadata WHERE key='dataset_id'").fetchone()
        if old:
            if json.loads(old["value"]) != data["dataset_id"]:
                if json.loads(old["value"]) == data.get("presentation_of"):
                    previous_rows = [
                        json.loads(r["payload"])
                        for r in db.execute("SELECT payload FROM records ORDER BY id")
                    ]

                    def normalize(rows):
                        return sorted(presentation_records(rows), key=lambda r: r["id"])

                    if normalize(previous_rows) != normalize(data["records"]):
                        raise ValueError("Миграция оформления не должна менять факты набора")
                    for row in data["records"]:
                        db.execute("UPDATE records SET payload=? WHERE id=?", (dump(row), row["id"]))
                    db.execute("DELETE FROM documents")
                    for doc in data["documents"]:
                        db.execute(
                            "INSERT INTO documents VALUES(?,?,?)", (doc["id"], doc["house_id"], dump(doc))
                        )
                    for key, value in [
                        ("dataset_id", data["dataset_id"]),
                        ("dataset_sha256", fingerprint),
                        ("label", ""),
                    ]:
                        db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, dump(value)))
                    return data
                raise ValueError(
                    "БД содержит другой набор. Используйте отдельный runtime/volume для нового набора."
                )
            previous = db.execute("SELECT value FROM metadata WHERE key='dataset_sha256'").fetchone()
            if previous and json.loads(previous["value"]) != fingerprint:
                raise ValueError("Содержимое набора изменено при прежнем dataset_id. Требуется новый набор.")
            if not previous:
                db.execute("INSERT INTO metadata VALUES('dataset_sha256',?)", (dump(fingerprint),))
            return data
        for row in data["records"]:
            db.execute(
                "INSERT INTO records VALUES(?,?,?,?)", (row["id"], row["house_id"], row["kind"], dump(row))
            )
        for doc in data["documents"]:
            db.execute("INSERT INTO documents VALUES(?,?,?)", (doc["id"], doc["house_id"], dump(doc)))
        for key in ["dataset_id", "as_of", "seed", "label"]:
            db.execute("INSERT INTO metadata VALUES(?,?)", (key, dump(data[key])))
        db.execute("INSERT INTO metadata VALUES('dataset_sha256',?)", (dump(fingerprint),))
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset", type=Path)
    args = p.parse_args()
    settings = Settings()
    store = Store(settings.db)
    store.init()
    result = import_dataset(store, args.dataset or settings.dataset)
    print(
        f"Импортирован {result['dataset_id']}: {len(result['records'])} фактов, {len(result['documents'])} документов"
    )


if __name__ == "__main__":
    main()
