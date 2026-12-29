"""app/dbconn.py: one connection for SQLite and PostgreSQL. The PostgreSQL half runs only where
AH_TEST_PG_URL is set (pg.env), each test in a schema of its own that is dropped afterwards."""
import os
import secrets

import pytest

from app import dbconn
from app.dbconn import to_postgres

PG_URL = os.environ.get("AH_TEST_PG_URL", "")


@pytest.fixture(autouse=True)
def _both_as_they_are(monkeypatch):
    """This file opens each database itself: a SQLite path is a SQLite file here, also under --db=postgres."""
    monkeypatch.setattr(dbconn, "REDIRECT", None)


# --- ? to %s --------------------------------------------------------------------------------

def test_question_marks_become_placeholders():
    assert to_postgres("SELECT a FROM t WHERE b=? AND c=?", True) == "SELECT a FROM t WHERE b=%s AND c=%s"


def test_question_marks_in_quotes_and_comments_stay():
    assert to_postgres("SELECT '?' , \"a?\" FROM t WHERE b=?", True) == "SELECT '?' , \"a?\" FROM t WHERE b=%s"
    assert to_postgres("SELECT 'it''s ?' WHERE b=?", True) == "SELECT 'it''s ?' WHERE b=%s"
    assert to_postgres("SELECT 1 -- why?\nWHERE b=?", True) == "SELECT 1 -- why?\nWHERE b=%s"
    assert to_postgres("SELECT 1 /* why? */ WHERE b=?", True) == "SELECT 1 /* why? */ WHERE b=%s"


def test_percent_is_doubled_only_when_parameters_are_sent():
    assert to_postgres("SELECT a FROM t WHERE a LIKE '%x%' AND b=?", True) == "SELECT a FROM t WHERE a ILIKE '%%x%%' AND b=%s"
    assert to_postgres("SELECT a FROM t WHERE a LIKE '%x%'", False) == "SELECT a FROM t WHERE a ILIKE '%x%'"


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


def test_tables(conn):
    assert not dbconn.has_table(conn, "t") and "t" not in dbconn.tables(conn)
    with conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    assert dbconn.has_table(conn, "t") and "t" in dbconn.tables(conn)
    # asking about a table that is not there leaves the transaction usable
    assert not dbconn.has_table(conn, "u") and conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0


def test_upsert_writes_over_the_row_with_the_same_key(conn):
    with conn:
        conn.execute("CREATE TABLE t (a TEXT NOT NULL, b TEXT NOT NULL, v TEXT, w TEXT, kept TEXT, PRIMARY KEY (a, b))")
        conn.execute("INSERT INTO t VALUES ('x', 'y', 'old', 'old', 'old')")
        sql = dbconn.upsert("t", ("a", "b", "v"), ("a", "b"), clear=("w",))
        conn.execute(sql, ("x", "y", "new"))
        conn.execute(sql, ("x", "z", "other"))
        conn.execute(dbconn.upsert("t", ("a", "b", "v"), ("a", "b"), values="'lit', ?, ?"), ("q", "said"))
    rows = [tuple(r) for r in conn.execute("SELECT a, b, v, w, kept FROM t ORDER BY a, b")]
    assert rows == [("lit", "q", "said", None, None), ("x", "y", "new", None, "old"), ("x", "z", "other", None, None)]
    with conn:      # nothing but the key: a row already there is left alone
        assert conn.execute(dbconn.upsert("t", ("a", "b"), ("a", "b")), ("x", "y")).rowcount == 0
    with pytest.raises(TypeError):
        dbconn.upsert("t", ("a", "b"), ("a", "b"), clear=("w"))


def test_seq_is_the_order_rows_came_in(conn):
    with conn:
        conn.execute("CREATE TABLE t (id TEXT PRIMARY KEY, v TEXT)")
        conn.executemany("INSERT INTO t (id, v) VALUES (?, ?)", [("c", "1"), ("a", "2")])
        dbconn.add_seq(conn, "t")
        dbconn.add_seq(conn, "t")                     # again: nothing changes
        conn.execute("INSERT INTO t (id, v) VALUES (?, ?)", ("b", "3"))
        conn.executemany("INSERT INTO t (id, v) VALUES (?, ?) ON CONFLICT DO NOTHING", [("d", "4"), ("c", "x")])
        conn.execute(dbconn.upsert("t", ("id", "v"), ("id",)), ("c", "5"))     # written over: keeps its place
    rows = conn.execute("SELECT id, v, seq FROM t ORDER BY seq").fetchall()
    assert [(r["id"], r["v"]) for r in rows] == [("c", "5"), ("a", "2"), ("b", "3"), ("d", "4")]
    assert len({r["seq"] for r in rows}) == 4 and conn.execute("SELECT MAX(seq) FROM t").fetchone()[0] == rows[-1]["seq"]


def test_auto_id_numbers_rows_by_itself(conn):
    with conn:
        conn.executescript("CREATE TABLE IF NOT EXISTS t (id AUTO_ID, name TEXT NOT NULL);")
        first = conn.execute("INSERT INTO t (name) VALUES (?) RETURNING id", ("a",)).fetchone()[0]
        second = conn.execute("INSERT INTO t (name) VALUES (?) RETURNING id", ("b",)).fetchone()[0]
    assert second > first >= 1
    assert conn.execute("SELECT name FROM t WHERE id=?", (second,)).fetchone()["name"] == "b"


def test_numbers_and_letters_as_sqlite_has_them(conn):
    """A time in milliseconds fits INTEGER, REAL keeps a double, a sum is a plain number, LIKE takes either case."""
    with conn:
        conn.execute("CREATE TABLE t (ts INTEGER, x REAL, name TEXT, at TEXT)")
        conn.executemany("INSERT INTO t VALUES (?,?,?,?)", [(1798510356123, 53.812345678901, "Abc", "2026-12-29T02:12:36Z"),
                                                            (1798510356124, 0.1, "xyz", "2026-12-29T02:12:36.500Z")])
    row = conn.execute("SELECT ts, x FROM t WHERE name LIKE ?", ("%aB%",)).fetchone()
    assert (row["ts"], row["x"]) == (1798510356123, 53.812345678901)
    total = conn.execute("SELECT SUM(ts) AS s, COUNT(*) AS n, CAST(ts / 1000 AS INTEGER) AS sec FROM t GROUP BY ts / 1000").fetchone()
    assert total["s"] == 1798510356123 + 1798510356124 and type(total["s"]) is int and total["n"] == 2 and total["sec"] == 1798510356
    ms = dbconn.epoch_ms(conn, "at")
    assert [r[0] for r in conn.execute(f"SELECT {ms} FROM t ORDER BY 1")] == [1798510356000, 1798510356500]


def test_show_only_some_rows_for_the_rest_of_a_connection(conn):
    with conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, at TEXT)")
        conn.executemany("INSERT INTO t VALUES (?, ?)", [(1, "2026-12-01"), (2, "2026-12-02"), (3, "2026-12-03")])
    dbconn.show_all(conn, "t")                                   # nothing in front of it yet: nothing happens
    dbconn.show_only(conn, "t", "(at>='2026-12-02' AND at<='2026-12-03')")
    assert [r["id"] for r in conn.execute("SELECT id FROM t ORDER BY id")] == [2, 3]
    assert dbconn.has_table(conn, "t")
    dbconn.show_all(conn, "t")
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3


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
