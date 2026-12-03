import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402
from app.db import connect  # noqa: E402

# The SAMPLE data is anchored to a fixed month so expected values never drift.
SAMPLE_END = "2026-11"


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "test.db")


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def conn(app):
    c = connect(app.config["DB_PATH"])
    yield c
    c.close()


@pytest.fixture
def sample_conn(conn):
    from app.sample_data import load_sample
    load_sample(conn, SAMPLE_END)
    return conn


@pytest.fixture
def samples_dir():
    return ROOT / "samples"
