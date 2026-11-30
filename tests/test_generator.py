import hashlib
import json
import time
from datetime import date

import pytest
from docx import Document
from openpyxl import load_workbook

from hoa.generator import generate
from hoa.importer import import_dataset, validate_dataset


def test_repeatable_public_and_private_outputs(tmp_path):
    first = generate(82, date(2026, 11, 29), tmp_path / "a")
    time.sleep(1.1)  # Office metadata must not depend on wall clock seconds.
    second = generate(82, date(2026, 11, 29), tmp_path / "b")
    for path in first.rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (second / path.relative_to(first)).read_bytes(), str(path)
    different = generate(83, date(2026, 11, 29), tmp_path / "c")
    assert (first / "public/dataset.json").read_bytes() != (different / "public/dataset.json").read_bytes()


def test_public_has_no_oracle_and_all_documents_agree(dataset):
    result = validate_dataset(dataset)
    assert len(result["documents"]) >= 15
    assert not list(dataset.rglob("*oracle*"))
    assert "expected" not in json.dumps(result)
    assert all("УЧЕБНЫЕ" not in d["text"] for d in result["documents"])
    assert all(not d["text"].lstrip().startswith("{") for d in result["documents"])
    assert len(json.loads((dataset.parent / "private/oracle.json").read_text(encoding="utf-8"))["cases"]) == 7


def test_actual_office_documents_can_be_opened(dataset):
    doc = Document(dataset / "documents/D-ACT-NEW.docx")
    assert "715" in "\n".join(p.text for p in doc.paragraphs)
    wb = load_workbook(dataset / "documents/D-READINGS.xlsx", data_only=True)
    assert "1665" in "\n".join(str(c) for row in wb.active.values for c in row if c is not None)
    wb.close()


def test_nine_months_have_cost_basis_and_no_preexecuted_agent_results(store):
    from hoa.domain import Domain

    readings = store.records("H1", "reading")
    assert len({r["period"] for r in readings}) == 9
    ledger = Domain(store, "H1").cost_ledger()
    assert all(r["cost_rub"] is not None for r in ledger if r["status"] == "verified")
    for table in ["runs", "drafts", "assignments", "tickets", "publications"]:
        assert not store.all(f"SELECT * FROM {table}")


def test_import_is_idempotent_and_rejects_replacing_live_data(store, dataset, tmp_path):
    count = len(store.records("H1", "reading"))
    import_dataset(store, dataset)
    assert len(store.records("H1", "reading")) == count
    other = generate(5, date(2026, 11, 29), tmp_path / "new") / "public"
    with pytest.raises(ValueError, match="другой набор"):
        import_dataset(store, other)


def test_tampering_is_rejected(dataset, tmp_path):
    import shutil

    path = tmp_path / "copy"
    shutil.copytree(dataset, path)
    (path / "documents/D-ACT-NEW.docx").write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="целостность"):
        validate_dataset(path)


def test_manifest_rejects_traversal(dataset, tmp_path):
    import shutil

    path = tmp_path / "copy"
    shutil.copytree(dataset, path)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    manifest["../outside.txt"] = hashlib.sha256(outside.read_bytes()).hexdigest()
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="путь"):
        validate_dataset(path)
