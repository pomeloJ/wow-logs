import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "tests"))

def _load_pg_env():
    """The test PostgreSQL's address (AH_TEST_PG_URL) from pg.env beside the repo's README, a file
    that is never committed; what the environment already sets wins. Its value is never printed."""
    import os
    path = ROOT / "pg.env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_pg_env()

TOKEN = "test-write-token"
READ_TOKEN = "test-read-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def make_client(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app

    def _make(db_name="server.db"):
        return TestClient(create_app(str(tmp_path / db_name), TOKEN, READ_TOKEN))
    return _make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def pg_url():
    """The address of an empty PostgreSQL schema of this test's own (dropped afterwards); the test
    is skipped where no test PostgreSQL is set (AH_TEST_PG_URL)."""
    import os
    import secrets
    from app import dbconn
    base = os.environ.get("AH_TEST_PG_URL", "")
    if not base:
        pytest.skip("AH_TEST_PG_URL is not set")
    schema = "t_" + secrets.token_hex(6)
    admin = dbconn.connect(base)
    with admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    try:
        yield f"{base}{'&' if '?' in base else '?'}options=-csearch_path%3D{schema}"
    finally:
        with admin:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()
