"""One way to open the server's main database, whichever it is kept in: SQLite (a file) or PostgreSQL.

`connect(url)` gives a connection that the rest of the server uses the same way for both:
`execute`, `executemany`, `executescript`, `commit`, `rollback`, `close`, `with conn:` (one
transaction: commit on success, roll back on an error, the connection stays open), and rows that
are read by name or by position. SQL is written with `?` for its parameters, as SQLite takes it;
for PostgreSQL they are turned into `%s` here.

`conn.dialect` is "sqlite" or "postgres" where the two must be told apart. What the two write
differently is asked of this file, so that no other file holds SQL only one of them takes:
`columns(conn, table)`, `tables(conn)` and `has_table(conn, table)` (in place of `PRAGMA table_info`
and `sqlite_master`), `upsert(...)` (in place of `INSERT OR REPLACE`), `add_seq(conn, table)` (the
order rows were put in, in place of SQLite's hidden row number), and the word `AUTO_ID` in a
`CREATE TABLE` (a key the database numbers by itself).

For PostgreSQL the SQL is also read as SQLite means it: `INTEGER` is 64 bits and `REAL` a double
(so they become BIGINT and DOUBLE PRECISION: a time in milliseconds does not fit PostgreSQL's
INTEGER), and `LIKE` takes either case of a letter (ILIKE).

The game data (world.db) is not opened here: it stays a SQLite file of its own (world.py).
"""
import functools
import re
import sqlite3

SQLITE = "sqlite"
POSTGRES = "postgres"


# For the tests only (tests/conftest.py, --db=postgres): given a SQLite file's path, the PostgreSQL address
# and schema to open in its place, so that the tests written for a file of their own run on PostgreSQL.
REDIRECT = None


def is_postgres(url: str) -> bool:
    return url.startswith(("postgresql://", "postgres://"))


def connect(url: str, schema: str = None):
    """A connection to `url`: a PostgreSQL address (postgresql://...), or else a SQLite file's path
    (as it is, or after sqlite:///). `schema` (PostgreSQL only) is where its tables are looked for
    and made, in place of the account's usual one: each test has one of its own."""
    if REDIRECT is not None and not is_postgres(url):
        url, schema = REDIRECT(url)
    if is_postgres(url):
        return _connect_postgres(url, schema)
    if url.startswith("sqlite:///"):
        url = url[len("sqlite:///"):]
    conn = sqlite3.connect(url, timeout=10, factory=SqliteConn)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def prepare(conn) -> None:
    """Set once what the database file keeps set: for SQLite, that readers and the one writer do not
    wait for each other (WAL)."""
    if not _is_postgres(conn):
        conn.execute("PRAGMA journal_mode=WAL")


def _is_postgres(conn) -> bool:
    """Whether a connection is PostgreSQL's; one that does not say (sqlite3's own, in tests) is SQLite's."""
    return getattr(conn, "dialect", SQLITE) == POSTGRES


def _named(conn, table: str) -> str:
    """The table's name as this connection has it: one that keeps its tables under other names
    (mira.py's) says so with `table_name`."""
    return getattr(conn, "table_name", lambda t: t)(table)


def columns(conn, table: str) -> list:
    """The names of a table's columns, in their order; none for a table that is not there."""
    table = _named(conn, table)
    if _is_postgres(conn):
        return [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position",
            (table.lower(),))]
    if not re.fullmatch(r"\w+", table):
        raise ValueError(f"not a table name: {table!r}")
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]


def tables(conn) -> set:
    """The names of the tables there are."""
    if _is_postgres(conn):
        return {r[0] for r in conn.execute("SELECT table_name FROM information_schema.tables "
                                           "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'")}
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def has_table(conn, table: str) -> bool:
    """Whether a table is there. Asked before reading a table another part of the server makes:
    PostgreSQL ends the whole transaction on a statement that fails, so trying and catching will not do."""
    table = _named(conn, table)
    if _is_postgres(conn):
        return bool(conn.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() "
                                 "AND table_name = ?", (table.lower(),)).fetchone())
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def upsert(table: str, cols, keys, values: str = None, clear=()) -> str:
    """The SQL that puts a row in, or writes it over the row with the same key (in place of INSERT
    OR REPLACE). `cols`: the columns given, one `?` each in this order (or `values`, the text between
    the brackets of VALUES, where some are written out). `keys`: the columns of the table's primary
    key, or of the unique rule the row may meet. `clear`: columns not given, emptied in a row written
    over, as INSERT OR REPLACE did to every column it was not given; any other column not in `cols`
    keeps what the old row had."""
    if isinstance(cols, str) or isinstance(keys, str) or isinstance(clear, str):
        raise TypeError("cols, keys and clear are lists of column names, not one text")
    cols, keys = list(cols), list(keys)
    sets = [f"{c}=excluded.{c}" for c in cols if c not in keys] + [f"{c}=NULL" for c in clear]
    return (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({values or ','.join('?' * len(cols))}) "
            f"ON CONFLICT ({', '.join(keys)}) DO {'UPDATE SET ' + ', '.join(sets) if sets else 'NOTHING'}")


def show_only(conn, table: str, where: str) -> None:
    """For the rest of this connection, only the table's rows that `where` holds for are there:
    a temporary view of the same name stands in front of the table (both databases look among the
    temporary ones first), so every question asked on the connection sees those rows alone. The
    view goes when the connection is closed: a connection so narrowed must not be handed to
    another request."""
    table = _named(conn, table)
    if not re.fullmatch(r"\w+", table):
        raise ValueError(f"not a table name: {table!r}")
    behind = "main"
    if _is_postgres(conn):
        behind = '"%s"' % conn.execute("SELECT current_schema()").fetchone()[0]
    conn.execute(f"CREATE TEMP VIEW {table} AS SELECT * FROM {behind}.{table} WHERE {where}")


def show_all(conn, table: str) -> None:
    """Take away what show_only put in front of a table, if anything: all of its rows are there again."""
    table = _named(conn, table)
    if not re.fullmatch(r"\w+", table):
        raise ValueError(f"not a table name: {table!r}")
    conn.execute(f"DROP VIEW IF EXISTS {'pg_temp' if _is_postgres(conn) else 'temp'}.{table}")


def one_at_a_time(conn, what: str) -> None:
    """From here to the end of this transaction, nobody else does `what`: another who asks waits
    until this one is committed. SQLite lets one writer in at a time anyway, so only PostgreSQL is
    asked. For rows that are numbered as they come (seq) and then read "from where the last reading
    ended": without it, two writers at once could be committed in the other order than they were
    numbered, and the later-numbered one's reading would pass over the earlier one's rows."""
    if _is_postgres(conn):
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema() || ?))", ("." + what,))


def epoch_ms(conn, column: str) -> str:
    """The SQL that turns a column holding a time as text (2026-12-29T02:12:36Z) into milliseconds
    since 1970, a whole number."""
    if _is_postgres(conn):
        return f"CAST(ROUND(EXTRACT(EPOCH FROM CAST({column} AS TIMESTAMPTZ)) * 1000) AS BIGINT)"
    return f"CAST(ROUND((julianday({column}) - 2440587.5) * 86400000) AS INTEGER)"


def add_seq(conn, table: str) -> None:
    """Give a table the column `seq`: a number that grows with each row put in, for the order they
    came in (what SQLite's hidden row number was read for). The database fills it by itself, so
    the statements that put rows in do not name it; a row written over keeps its number. Safe to
    call again."""
    table = _named(conn, table)
    if not re.fullmatch(r"\w+", table):
        raise ValueError(f"not a table name: {table!r}")
    if _is_postgres(conn):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS seq BIGINT GENERATED BY DEFAULT AS IDENTITY")
    else:
        if "seq" not in columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN seq INTEGER")
            conn.execute(f"UPDATE {table} SET seq=rowid")               # the rows already there: in the order they came
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_seq AFTER INSERT ON {table} WHEN NEW.seq IS NULL BEGIN "
                     f"UPDATE {table} SET seq=(SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}) WHERE rowid=NEW.rowid; END")
    conn.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_seq ON {table}(seq)")


# --- SQLite ---------------------------------------------------------------------------------

class SqliteConn(sqlite3.Connection):
    """sqlite3's own connection, with nothing changed but the name of what it is, and AUTO_ID."""
    dialect = SQLITE

    def executescript(self, script):
        return super().executescript(script.replace("AUTO_ID", "INTEGER PRIMARY KEY"))


# --- PostgreSQL -----------------------------------------------------------------------------

class Row:
    """A row read by name (`r["name"]`, whatever its case) or by position (`r[0]`), like
    sqlite3.Row: `keys()`, `len()`, going through its values, `dict(r)`, `tuple(r)`."""
    __slots__ = ("_names", "_index", "_values")

    def __init__(self, names, index, values):
        self._names = names
        self._index = index
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, str):
            i = self._index.get(key)
            if i is None:
                i = self._index.get(key.lower())
                if i is None:
                    raise IndexError(f"No item with that key: {key!r}")
            return self._values[i]
        return self._values[key]

    def keys(self):
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def __eq__(self, other):
        if isinstance(other, Row):
            return self._names == other._names and tuple(self._values) == tuple(other._values)
        return isinstance(other, tuple) and tuple(self._values) == other

    def __hash__(self):
        return hash(tuple(self._values))

    def __repr__(self):
        return f"Row({dict(zip(self._names, self._values))!r})"


def _row_factory(cursor):
    names = [c.name for c in cursor.description or ()]
    index = {}
    for i, name in enumerate(names):
        index.setdefault(name, i)             # the first of two columns of one name, as sqlite3.Row
        index.setdefault(name.lower(), i)
    return lambda values: Row(names, index, values)


_WORDS = re.compile(r"\b(AUTO_ID|INTEGER|REAL|LIKE)\b|\?")
_AS_POSTGRES = {"?": "%s", "AUTO_ID": "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
                "INTEGER": "BIGINT", "REAL": "DOUBLE PRECISION", "LIKE": "ILIKE"}
_QUOTED = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|--[^\n]*|/\*.*?\*/""", re.S)


@functools.lru_cache(maxsize=4096)
def to_postgres(sql: str, with_params: bool) -> str:
    """SQL written for SQLite, as PostgreSQL (through psycopg) takes it. Outside of quotes and
    comments: each `?` becomes `%s`, and the words SQLite and PostgreSQL mean differently are put
    as PostgreSQL says them (see the top of this file). When parameters are sent, psycopg reads
    every `%` in the text as the start of one, quoted or not, so each is doubled."""
    pct = (lambda t: t.replace("%", "%%")) if with_params else (lambda t: t)
    out, at = [], 0
    for m in list(_QUOTED.finditer(sql)) + [None]:
        code = sql[at:m.start() if m else len(sql)]
        out.append(_WORDS.sub(lambda w: _AS_POSTGRES[w.group(0)], pct(code)))
        if m:
            out.append(pct(m.group(0)))
            at = m.end()
    return "".join(out)


class PgConn:
    """A psycopg connection, used the way the server uses sqlite3's."""
    dialect = POSTGRES

    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=None):
        return self.raw.execute(to_postgres(sql, params is not None), params)

    def executemany(self, sql, rows):
        cur = self.raw.cursor()
        cur.executemany(to_postgres(sql, True), rows)
        return cur

    def executescript(self, script):
        """Several statements in one text, without parameters."""
        return self.raw.execute(to_postgres(script, False))

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.raw.commit()
        else:
            self.raw.rollback()
        return False


def _connect_postgres(url, schema):
    import psycopg        # only a server that is told to use PostgreSQL needs it installed
    from psycopg.adapt import Loader

    class Number(Loader):
        """PostgreSQL's NUMERIC (what SUM of whole numbers and AVG give) as SQLite gives a sum: a
        whole number, or a float; never a Decimal, which the server's JSON cannot carry."""
        def load(self, data):
            text = bytes(data).decode()
            try:
                return int(text)
            except ValueError:
                return float(text)

    options = {}
    if schema is not None:
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            raise ValueError(f"not a schema name: {schema!r}")
        options["options"] = f"-c search_path={schema}"
    raw = psycopg.connect(url, row_factory=_row_factory, connect_timeout=10, **options)
    raw.adapters.register_loader("numeric", Number)
    return PgConn(raw)
