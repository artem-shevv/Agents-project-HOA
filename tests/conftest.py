from datetime import date

import pytest

from hoa.generator import generate
from hoa.importer import import_dataset
from hoa.store import Store


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    return generate(42, date(2026, 11, 29), tmp_path_factory.mktemp("datasets")) / "public"


@pytest.fixture
def store(tmp_path, dataset):
    result = Store(tmp_path / "hoa.sqlite")
    result.init()
    import_dataset(result, dataset)
    return result
