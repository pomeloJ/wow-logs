"""The server's SQL has to be taken by both SQLite and PostgreSQL (docs/postgres-migration-plan.md,
step 4). This reads every file of server/app and fails on a word only SQLite knows, so that new
code does not bring one back. What the two databases write differently is asked of app/dbconn.py:
the message of each rule says which of its functions to use.

Two places may keep SQLite's own words: dbconn.py, which is where they belong, and the code that
reads the game data (data/world.db), which stays a SQLite file."""
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "server" / "app"

# (what to look for, what to write instead)
RULES = [
    (r"\bINSERT\s+OR\b", "dbconn.upsert(), or INSERT ... ON CONFLICT DO NOTHING"),
    (r"\bREPLACE\s+INTO\b", "dbconn.upsert()"),
    (r"\bPRAGMA\b", "dbconn.columns() / dbconn.prepare()"),
    (r"\bsqlite_(master|schema|sequence)\b", "dbconn.tables() / dbconn.has_table()"),
    (r"\blastrowid\b", "INSERT ... RETURNING id"),
    (r"\b_?rowid_?\b", "a seq column (dbconn.add_seq) or the table's own key"),
    (r"\bCOLLATE\s+NOCASE\b", "lower(a) = lower(?)"),
    (r"\bAUTOINCREMENT\b|\bid\s+INTEGER\s+PRIMARY\s+KEY\b", "id AUTO_ID (a number the database gives)"),
    (r"\bjulianday\s*\(|\bunixepoch\s*\(", "dbconn.epoch_ms()"),
    (r"\b(IFNULL|GROUP_CONCAT|TOTAL)\s*\(", "COALESCE / string_agg is not shared either: do it in Python"),
    (r"\bLIMIT\s+-1\b", "leave the LIMIT out, or cut the list in Python"),
    (r"\bIS\s+(NOT\s+)?\?", "write both cases out: x = ? / x IS NULL"),
    (r"\bsqlite3\.connect\s*\(", "the db() the module was given, or dbconn.connect()"),
    # in capitals only, so that Python's own `main.get(...)` on a line of prose is let through
    (r"(?-i:\b(main|temp)\.[a-z_]+\b(?=[^\n]*\b(SELECT|FROM|VIEW|TABLE|JOIN|INTO)\b))", "dbconn.show_only() / dbconn.show_all()"),
    (r"no such (table|column)", "dbconn.has_table() / dbconn.columns(): an error ends a PostgreSQL transaction"),
]

WHOLE_FILES = {"dbconn.py", "world.py"}          # the wrapper itself; the game data (SQLite, read only)
# Lines that read the game data from another module: (file, text the line holds).
WORLD_LINES = [
    ("names.py", "w.execute("),
]


def findings(name, text):
    """[(line number, the word found, what to write instead)] for one file's text."""
    out = []
    if name in WHOLE_FILES:
        return out
    allowed = [part for file, part in WORLD_LINES if file == name]
    for n, line in enumerate(text.splitlines(), 1):
        if any(part in line for part in allowed):
            continue
        for pattern, instead in RULES:
            found = re.search(pattern, line, re.IGNORECASE)
            if found:
                out.append((n, found.group(0), instead))
    return out


def test_no_sqlite_only_sql_in_the_server():
    bad = []
    for path in sorted(APP.glob("*.py")):
        for n, word, instead in findings(path.name, path.read_text(encoding="utf-8")):
            bad.append(f"server/app/{path.name}:{n}: `{word}` is SQLite only; use {instead}")
    assert not bad, "\n" + "\n".join(bad)


def test_the_check_finds_each_word():
    """The check itself: one line of each kind is found, and the allowed places are let through."""
    lines = [
        'conn.execute("INSERT OR REPLACE INTO t VALUES (?)", (1,))',
        'conn.execute("insert or ignore into t values (?)", (1,))',
        'conn.execute("REPLACE INTO t VALUES (?)", (1,))',
        'cols = conn.execute("PRAGMA table_info(t)")',
        'conn.execute("SELECT name FROM sqlite_master")',
        "new = cur.lastrowid",
        'conn.execute("SELECT rowid, a FROM t ORDER BY rowid")',
        'conn.execute("SELECT a FROM t WHERE a = ? COLLATE NOCASE", (x,))',
        '"CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, a TEXT)"',
        '"CREATE TABLE t (id INTEGER PRIMARY KEY, a TEXT)"',
        'conn.execute("SELECT julianday(at) FROM t")',
        'conn.execute("SELECT IFNULL(a, 0) FROM t")',
        'conn.execute("SELECT group_concat(a) FROM t")',
        'conn.execute("SELECT a FROM t LIMIT -1 OFFSET 3")',
        'conn.execute("SELECT a FROM t WHERE device_id IS ?", (d,))',
        "conn = sqlite3.connect(path)",
        'conn.execute("CREATE TEMP VIEW temp.events AS SELECT * FROM main.events")',
        'if "no such table" in str(e):',
    ]
    for line in lines:
        assert findings("feed.py", line), line

    fine = [
        'conn.execute("INSERT INTO t (a) VALUES (?) ON CONFLICT DO NOTHING", (1,))',
        '"CREATE TABLE t (id AUTO_ID, a TEXT, b INTEGER, PRIMARY KEY (a, b))"',
        '"CREATE TABLE map_images (map_id INTEGER PRIMARY KEY, name TEXT)"',      # a key the caller gives
        'conn.execute("SELECT a FROM t WHERE a IS NULL AND b IS NOT NULL")',
        'main_char = main.get("me") or temp.name',
        "except sqlite3.OperationalError:            # an older world database without the table",
        'total = sum(r["n"] for r in rows)',
        'conn.execute("SELECT seq FROM events ORDER BY seq")',
    ]
    for line in fine:
        assert not findings("feed.py", line), line

    assert not findings("dbconn.py", lines[3])
    assert not findings("world.py", lines[15])
    assert not findings("names.py", 'cols = {r[1] for r in w.execute(f"PRAGMA table_info({t})")}')
    assert findings("names.py", 'cols = conn.execute("PRAGMA table_info(t)")')
