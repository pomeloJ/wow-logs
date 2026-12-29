"""One way to open the server's main database, whichever it is kept in: SQLite (a file) or PostgreSQL.

`connect(url)` gives a connection that the rest of the server uses the same way for both:
`execute`, `executemany`, `executescript`, `commit`, `rollback`, `close`, `with conn:` (one
transaction: commit on success, roll back on an error, the connection stays open), and rows that
are read by name or by position. SQL is written with `?` for its parameters, as SQLite takes it;
for PostgreSQL they are turned into `%s` here.

`conn.dialect` is "sqlite" or "postgres" where the two must be told apart, and `columns(conn, table)`
lists a table's columns (in place of `PRAGMA table_info`).

The game data (world.db) is not opened here: it stays a SQLite file of its own (world.py).
"""
import functools
import re
import sqlite3

SQLITE = "sqlite"
POSTGRES = "postgres"


def is_postgres(url: str) -> bool:
    return url.startswith(("postgresql://", "postgres://"))


def connect(url: str, schema: str = None):
    """A connection to `url`: a PostgreSQL address (postgresql://...), or else a SQLite file's path
    (as it is, or after sqlite:///). `schema` (PostgreSQL only) is where its tables are looked for
    and made, in place of the account's usual one: each test has one of its own."""
    if is_postgres(url):
        return _connect_postgres(url, schema)
    if url.startswith("sqlite:///"):
        url = url[len("sqlite:///"):]
    conn = sqlite3.connect(url, timeout=10, factory=SqliteConn)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def columns(conn, table: str) -> list:
    """The names of a table's columns, in their order; none for a table that is not there."""
    if conn.dialect == POSTGRES:
        return [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position",
            (table.lower(),))]
    if not re.fullmatch(r"\w+", table):
        raise ValueError(f"not a table name: {table!r}")
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]


# --- SQLite ---------------------------------------------------------------------------------

class SqliteConn(sqlite3.Connection):
    """sqlite3's own connection, with nothing changed but the name of what it is."""
    dialect = SQLITE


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
        return isinstance(other, Row) and self._names == other._names and tuple(self._values) == tuple(other._values)

    def __hash__(self):
        return hash((tuple(self._names), tuple(self._values)))

    def __repr__(self):
        return f"Row({dict(zip(self._names, self._values))!r})"


def _row_factory(cursor):
    names = [c.name for c in cursor.description or ()]
    index = {}
    for i, name in enumerate(names):
        index.setdefault(name, i)             # the first of two columns of one name, as sqlite3.Row
        index.setdefault(name.lower(), i)
    return lambda values: Row(names, index, values)


@functools.lru_cache(maxsize=4096)
def to_postgres(sql: str, with_params: bool) -> str:
    """SQL written for SQLite's parameters, as psycopg takes it: each `?` outside of quotes and
    comments becomes `%s`. When parameters are sent, psycopg reads every `%` in the text as the
    start of one, quoted or not, so each is doubled."""
    out = []
    i, n = 0, len(sql)
    end = None            # what closes the quote or comment we are in; None outside of them
    while i < n:
        ch = sql[i]
        if end is None:
            two = sql[i:i + 2]
            if ch == "?":
                out.append("%s")
                i += 1
                continue
            if ch in "'\"":
                end = ch
            elif two == "--":
                end = "\n"
            elif two == "/*":
                end = "*/"
        elif sql.startswith(end, i):
            if len(end) == 2:
                out.append(end)
                i += 2
                end = None
                continue
            end = None    # a doubled quote ('' inside a string) closes and opens again at once
        out.append("%%" if ch == "%" and with_params else ch)
        i += 1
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
        return self.raw.execute(script)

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
    options = {}
    if schema is not None:
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            raise ValueError(f"not a schema name: {schema!r}")
        options["options"] = f"-c search_path={schema}"
    return PgConn(psycopg.connect(url, row_factory=_row_factory, connect_timeout=10, **options))
