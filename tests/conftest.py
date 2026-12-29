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


# --- the same tests on PostgreSQL --------------------------------------------------------------
# `pytest --db=postgres` (or AH_TEST_DB=postgres) runs every test with the server's main database in
# PostgreSQL (AH_TEST_PG_URL, pg.env) in place of a SQLite file: each file a test would have made
# (tmp_path / "x.db") is a schema of its own there, dropped when the test ends. The game data
# (world.db) stays a SQLite file either way.

def pytest_addoption(parser):
    parser.addoption("--db", choices=("sqlite", "postgres"), default=None,
                     help="where the server's main database is kept for the tests (default: sqlite, or AH_TEST_DB)")


def _on_postgres(config) -> bool:
    import os
    return (config.getoption("--db") or os.environ.get("AH_TEST_DB") or "sqlite") == "postgres"


def pytest_report_header(config):
    return "main database: " + ("PostgreSQL (a schema per test)" if _on_postgres(config) else "SQLite")


POSTGRES = False            # set for the run by the fixture below


@pytest.fixture(autouse=True)
def _database(request):
    """On PostgreSQL: every SQLite path the server or a test opens through dbconn stands for a schema."""
    global POSTGRES
    if not _on_postgres(request.config):
        yield
        return
    import hashlib
    import os
    import secrets
    from app import dbconn
    base = os.environ.get("AH_TEST_PG_URL", "")
    if not base:
        pytest.fail("--db=postgres needs AH_TEST_PG_URL (pg.env)")
    admin = dbconn.connect(base)
    made = {}

    def redirect(path):
        memory = path == ":memory:" or "mode=memory" in path
        key = secrets.token_hex(8) if memory else os.path.normcase(os.path.abspath(path))
        if key not in made:
            made[key] = "t_" + hashlib.sha1((key + secrets.token_hex(4)).encode()).hexdigest()[:20]
            with admin:
                admin.execute(f"CREATE SCHEMA {made[key]}")
        return base, made[key]

    dbconn.REDIRECT, POSTGRES = redirect, True
    try:
        yield
    finally:
        dbconn.REDIRECT, POSTGRES = None, False
        with admin:
            for schema in made.values():
                admin.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        admin.close()


def open_db(path, **options):
    """The main database a test looks into or writes to behind the server's back: the SQLite file
    as sqlite3 opens it, or on PostgreSQL the schema that stands for it."""
    if POSTGRES:
        from app import dbconn
        return dbconn.connect(str(path))
    import sqlite3
    return sqlite3.connect(path, **options)


class _Address(str):
    """A database address that a failing test does not show: pytest prints what a test was given,
    and the address holds the password."""
    def __repr__(self):
        return "<the test PostgreSQL's address>"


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
        yield _Address(f"{base}{'&' if '?' in base else '?'}options=-csearch_path%3D{schema}")
    finally:
        with admin:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()
