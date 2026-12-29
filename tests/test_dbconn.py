"""app/dbconn.py: one connection for SQLite and PostgreSQL. The PostgreSQL half runs only where
AH_TEST_PG_URL is set (pg.env), each test in a schema of its own that is dropped afterwards."""
import os
import secrets

import pytest

from app import dbconn
from app.dbconn import to_postgres

PG_URL = os.environ.get("AH_TEST_PG_URL", "")


# --- ? to %s --------------------------------------------------------------------------------

def test_question_marks_become_placeholders():
    assert to_postgres("SELECT a FROM t WHERE b=? AND c=?", True) == "SELECT a FROM t WHERE b=%s AND c=%s"


def test_question_marks_in_quotes_and_comments_stay():
    assert to_postgres("SELECT '?' , \"a?\" FROM t WHERE b=?", True) == "SELECT '?' , \"a?\" FROM t WHERE b=%s"
    assert to_postgres("SELECT 'it''s ?' WHERE b=?", True) == "SELECT 'it''s ?' WHERE b=%s"
    assert to_postgres("SELECT 1 -- why?\nWHERE b=?", True) == "SELECT 1 -- why?\nWHERE b=%s"
    assert to_postgres("SELECT 1 /* why? */ WHERE b=?", True) == "SELECT 1 /* why? */ WHERE b=%s"


def test_percent_is_doubled_only_when_parameters_are_sent():
    assert to_postgres("SELECT a FROM t WHERE a LIKE '%x%' AND b=?", True) == "SELECT a FROM t WHERE a LIKE '%%x%%' AND b=%s"
    assert to_postgres("SELECT a FROM t WHERE a LIKE '%x%'", False) == "SELECT a FROM t WHERE a LIKE '%x%'"


# --- the same use of both -------------------------------------------------------------------

@pytest.fixture
def sqlite_conn(tmp_path):
    conn = dbconn.connect(str(tmp_path / "t.db"))
    yield conn
    conn.close()


@pytest.fixture
def pg_conn():
    if not PG_URL:
        pytest.skip("AH_TEST_PG_URL is not set")
    schema = "t_" + secrets.token_hex(6)
    admin = dbconn.connect(PG_URL)
    with admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    conn = dbconn.connect(PG_URL, schema=schema)
    try:
        yield conn
    finally:
        conn.close()
        with admin:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()


@pytest.fixture(params=["sqlite", "pg"])
def conn(request):
    return request.getfixturevalue(request.param + "_conn")


def test_dialect(sqlite_conn):
    assert sqlite_conn.dialect == "sqlite"


def test_dialect_postgres(pg_conn):
    assert pg_conn.dialect == "postgres"


def test_rows_by_name_and_position(conn):
    with conn:
        conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, note TEXT); CREATE TABLE u (id INTEGER);")
        conn.execute("INSERT INTO t (id, name, note) VALUES (?, ?, ?)", (1, "亞克", "50% of it?"))
        conn.executemany("INSERT INTO t (id, name) VALUES (?, ?)", [(2, "b"), (3, "c")])
    row = conn.execute("SELECT id, name, note FROM t WHERE id=?", (1,)).fetchone()
    assert (row["id"], row["name"], row[2]) == (1, "亞克", "50% of it?")
    assert row["NAME"] == "亞克"
    assert row.keys() == ["id", "name", "note"]
    assert dict(row) == {"id": 1, "name": "亞克", "note": "50% of it?"}
    assert tuple(row) == (1, "亞克", "50% of it?") and len(row) == 3
    with pytest.raises(IndexError):
        row["nothing"]
    assert [r["name"] for r in conn.execute("SELECT name FROM t ORDER BY id")] == ["亞克", "b", "c"]
    assert conn.execute("SELECT COUNT(*) AS n FROM t WHERE name LIKE '%b%' OR name=?", ("c",)).fetchone()["n"] == 2
    assert conn.execute("SELECT id FROM t WHERE id=?", (99,)).fetchone() is None
    assert len(conn.execute("SELECT id FROM t").fetchall()) == 3
    assert conn.execute("UPDATE t SET note=? WHERE id>?", ("x", 1)).rowcount == 2


def test_with_commits_and_rolls_back(conn):
    with conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    with conn:
        conn.execute("INSERT INTO t (id) VALUES (?)", (1,))
    with pytest.raises(RuntimeError):
        with conn:
            conn.execute("INSERT INTO t (id) VALUES (?)", (2,))
            raise RuntimeError("stop")
    # the connection is still open, and only the first row is there
    assert [r[0] for r in conn.execute("SELECT id FROM t")] == [1]


def test_columns(conn):
    with conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    assert dbconn.columns(conn, "t") == ["id", "name"]
    with conn:
        conn.execute("ALTER TABLE t ADD COLUMN full_name TEXT")
    assert dbconn.columns(conn, "t") == ["id", "name", "full_name"]
    assert dbconn.columns(conn, "not_there") == []


def test_sqlite_url_form(tmp_path):
    conn = dbconn.connect("sqlite:///" + str(tmp_path / "u.db"))
    assert conn.execute("SELECT 1 AS one").fetchone()["one"] == 1
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_schema_name_is_checked():
    with pytest.raises(ValueError):
        dbconn.connect("postgresql://nobody@127.0.0.1:1/x", schema="t; DROP")


def test_server_stays_on_sqlite_when_only_the_address_is_set(make_client, monkeypatch):
    """AH_PG_URL alone (pg.env on the server) switches nothing: only AH_DB=postgres does."""
    monkeypatch.setenv("AH_PG_URL", "postgresql://nobody@127.0.0.1:1/x")
    monkeypatch.delenv("AH_DB", raising=False)
    assert make_client().get("/api/v1/health").status_code == 200
