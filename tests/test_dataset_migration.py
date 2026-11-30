import hashlib
import json
import shutil
from datetime import date

import pytest

from hoa.generator import generate
from hoa.importer import import_dataset
from hoa.store import Store


@pytest.fixture
def dataset(tmp_path):
    return generate(42, date(2026, 11, 29), tmp_path / "legacy-dataset", revision=2) / "public"


def update_json(path, data):
    (path / "dataset.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    manifest["dataset.json"] = hashlib.sha256((path / "dataset.json").read_bytes()).hexdigest()
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def old_store(tmp_path, dataset):
    path = tmp_path / "old"
    shutil.copytree(dataset, path)
    data = json.loads((path / "dataset.json").read_text(encoding="utf-8"))
    data["dataset_id"] = data.pop("presentation_of")
    update_json(path, data)
    store = Store(tmp_path / "old.sqlite")
    store.init()
    import_dataset(store, path)
    return store


def test_presentation_migration_preserves_rejected_document(tmp_path, dataset):
    store = old_store(tmp_path, dataset)
    draft = store.draft(
        "H1", "manager", "existing-budget", "budget", {"title": "Бюджет", "body": "На доработку"}
    )
    store.decide(draft["id"], "H1", "manager", False)
    import_dataset(store, dataset)
    assert store.one("SELECT status FROM drafts WHERE id=?", (draft["id"],))["status"] == "rejected"
    assert store.one("SELECT count(*) AS n FROM audit")["n"] == 1
    assert store.meta("dataset_id").startswith("demo-v2-")


def test_presentation_migration_rejects_changed_business_facts(tmp_path, dataset):
    store = old_store(tmp_path, dataset)
    path = tmp_path / "tampered"
    shutil.copytree(dataset, path)
    data = json.loads((path / "dataset.json").read_text(encoding="utf-8"))
    reading = next(r for r in data["records"] if r["kind"] == "reading" and r["quantity"])
    reading["quantity"] += 999
    update_json(path, data)
    with pytest.raises(ValueError, match="не должна менять факты"):
        import_dataset(store, path)
    assert store.meta("dataset_id").startswith("demo-v1-")
