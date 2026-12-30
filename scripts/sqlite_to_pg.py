#!/usr/bin/env python3
"""Move the server's main database from its SQLite file to PostgreSQL, in three steps that can
each be looked at and done again (docs/postgres-migration-plan.md, step 5), and a fourth for
going back (step 6):

  export   read the SQLite file (a snapshot of it, taken with SQLite's own backup) and write each
           table to a file of its own, <table>.jsonl.gz, with manifest.json: rows, columns, what
           kinds of value each column holds, and each file's SHA-256.
  load     read those files, never the SQLite file, and put them into PostgreSQL: the tables are
           made the way the server makes them at its first start, then each table is filled in a
           transaction of its own, so one that fails is left as it was and the others stand.
  verify   compare PostgreSQL with the files: every table's number of rows, and the content of
           100 rows taken at random plus the rows with the smallest and the largest key.

  replay   send again, to a running server, what the server kept in files while it was being
           moved (AH_SPOOL_DIR): after going back to SQLite, what came in since the move.

Nothing here writes to the SQLite file, and a load that fails leaves the files as they are: put
right what was wrong and load again (all of it, or `--table` for the ones that failed).

    cd /opt/adventure-hub
    .venv/bin/python sqlite_to_pg.py export --db data/adventure.db
    .venv/bin/python sqlite_to_pg.py load   --dir /root/pg-migrate/<time>
    .venv/bin/python sqlite_to_pg.py verify --dir /root/pg-migrate/<time>

Every step takes --dry-run: it says what it would do and writes nothing. PostgreSQL's address is
read from AH_PG_URL, or from the file --env-file names (/etc/adventure-hub/pg.env); it is never
printed. `--schema` puts the tables somewhere else than the account's usual place (a rehearsal).
"""
import argparse
import base64
import gzip
import hashlib
import json
import math
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

MANIFEST = "manifest.json"
SAMPLE = 100
KINDS = {int: "integer", float: "real", str: "text", bytes: "blob", type(None): "null"}
# What a PostgreSQL column takes of what SQLite kept, without anything being turned into something else.
TAKES = {"bigint": {"integer"}, "double precision": {"integer", "real"}, "text": {"text"}}


class Stop(Exception):
    """Something is not as it must be: said in a line, and the step ends."""


def say(*words):
    print(*words, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024


def q(name):
    """A table's or column's name as PostgreSQL is asked for it (the server's are all lower case there)."""
    if not re.fullmatch(r"\w+", name):
        raise Stop(f"not a name this tool moves: {name!r}")
    return '"%s"' % name.lower()


# --- export -----------------------------------------------------------------------------------

def sqlite_tables(conn):
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def sqlite_columns(conn, table):
    """[{name, type, key}]: `key` is the column's place in the primary key (0: not in it)."""
    return [{"name": r[1], "type": (r[2] or "").upper(), "key": r[5]} for r in conn.execute(f'PRAGMA table_info("{table}")')]


def room_needed(db_path):
    """Bytes the export may take: the snapshot (as large as the database and what is waiting to be
    written into it), the files (smaller, counted as large again), and 1GB left over."""
    held = sum(os.path.getsize(p) for p in (db_path, db_path + "-wal") if os.path.exists(p))
    return 2 * held + (1 << 30)


def export(db_path, out_dir, dry_run=False, room=None):
    if not os.path.isfile(db_path):
        raise Stop(f"no SQLite file at {db_path}")
    source = sqlite3.connect(f"file:{os.path.abspath(db_path)}?mode=ro", uri=True, timeout=30)
    try:
        tables = sqlite_tables(source)
        parent = out_dir
        while not os.path.isdir(parent):
            parent = os.path.dirname(os.path.abspath(parent))
        free, need = shutil.disk_usage(parent).free, room_needed(db_path) if room is None else room
        say(f"SQLite file: {db_path} ({size(os.path.getsize(db_path))}), {len(tables)} tables")
        say(f"to: {out_dir}   free there: {size(free)}, needed at most: {size(need)}")
        if free < need:
            raise Stop("not enough room on the disk for the snapshot and the files: nothing was written")
        if os.path.exists(os.path.join(out_dir, MANIFEST)):
            raise Stop(f"{out_dir} already holds an export: name another folder")
        if dry_run:
            for t in tables:
                say(f"  would write {t}.jsonl.gz: {source.execute(f'SELECT COUNT(*) FROM {q(t)}').fetchone()[0]} rows")
            say("dry run: nothing was written")
            return None
        os.makedirs(out_dir, exist_ok=True)
        snapshot = os.path.join(out_dir, "snapshot.db")
        copy = sqlite3.connect(snapshot)
        try:
            source.backup(copy)                       # the file as it is at one moment, whatever is being written meanwhile
        finally:
            copy.close()
    finally:
        source.close()

    snap = sqlite3.connect(snapshot)
    manifest = {"version": 1, "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source": os.path.abspath(db_path), "sqlite": sqlite3.sqlite_version, "tables": {}}
    try:
        for t in sqlite_tables(snap):
            cols = sqlite_columns(snap, t)
            kinds = [dict() for _ in cols]
            nul = [0] * len(cols)
            try:
                rows = snap.execute(f"SELECT * FROM {q(t)} ORDER BY rowid")      # the order they were put in
            except sqlite3.OperationalError:
                rows = snap.execute(f"SELECT * FROM {q(t)}")
            name = f"{t}.jsonl.gz"
            count = 0
            with open(os.path.join(out_dir, name), "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as z:
                for row in rows:
                    for i, v in enumerate(row):
                        k = KINDS[type(v)]
                        kinds[i][k] = kinds[i].get(k, 0) + 1
                        if k == "text" and "\x00" in v:
                            nul[i] += 1
                    line = [{"$bytes": base64.b64encode(v).decode()} if isinstance(v, bytes) else v for v in row]
                    z.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
                    count += 1
            path = os.path.join(out_dir, name)
            manifest["tables"][t] = {"rows": count, "file": name, "bytes": os.path.getsize(path), "sha256": sha256(path),
                                     "columns": cols, "kinds": {c["name"]: k for c, k in zip(cols, kinds)},
                                     "nul": {c["name"]: n for c, n in zip(cols, nul) if n}}
            say(f"  {t}: {count} rows, {size(os.path.getsize(path))}")
    finally:
        snap.close()
        os.remove(snapshot)
    tmp = os.path.join(out_dir, MANIFEST + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(out_dir, MANIFEST))          # written last: a folder without it is not a whole export
    total = sum(t["bytes"] for t in manifest["tables"].values())
    say(f"exported {len(manifest['tables'])} tables, {sum(t['rows'] for t in manifest['tables'].values())} rows, {size(total)} in {out_dir}")
    return manifest


# --- the files --------------------------------------------------------------------------------

def read_manifest(folder):
    path = os.path.join(folder, MANIFEST)
    if not os.path.isfile(path):
        raise Stop(f"no {MANIFEST} in {folder}: not an export, or one that did not finish")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def chosen(manifest, only):
    unknown = sorted(set(only or ()) - set(manifest["tables"]))
    if unknown:
        raise Stop(f"not in the export: {', '.join(unknown)}")
    return [t for t in sorted(manifest["tables"]) if not only or t in only]


def check_files(folder, manifest, tables):
    """Every file is there and is what was exported; anything else stops the step before it starts."""
    for t in tables:
        path = os.path.join(folder, manifest["tables"][t]["file"])
        if not os.path.isfile(path):
            raise Stop(f"{t}: its file is missing ({path})")
        if sha256(path) != manifest["tables"][t]["sha256"]:
            raise Stop(f"{t}: its file is not what was exported (SHA-256 differs): {path}")
    say(f"files: {len(tables)} checked against their SHA-256")


def rows_of(folder, entry):
    with gzip.open(os.path.join(folder, entry["file"]), "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


# --- PostgreSQL -------------------------------------------------------------------------------

def pg_address(env_file=None, env=None):
    """PostgreSQL's address: AH_PG_URL as the environment has it, or as the file sets it."""
    env = os.environ if env is None else env
    url = env.get("AH_PG_URL", "")
    if not url and env_file and os.path.isfile(env_file):
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                if key.strip() == "AH_PG_URL":
                    url = value.strip()
    if not url:
        raise Stop("PostgreSQL's address is not set: AH_PG_URL, or --env-file")
    return url


def in_schema(url, schema):
    if not schema:
        return url
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
        raise Stop(f"not a schema name: {schema!r}")
    return f"{url}{'&' if '?' in url else '?'}options={quote('-csearch_path=' + schema)}"


def where(url):
    """The address as it may be shown: no account, no password."""
    u = urlsplit(url)
    schema = re.search(r"search_path(?:%3D|=)(\w+)", u.query or "")
    return f"{u.hostname}:{u.port or 5432}{u.path}" + (f" (schema {schema.group(1)})" if schema else "")


def server_dir(given=None):
    """Where the server's code is (the folder that holds `app`)."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (given, os.path.join(here, "..", "server"), here, os.getcwd(), "/opt/adventure-hub"):
        if d and os.path.isfile(os.path.join(d, "app", "dbconn.py")):
            return os.path.abspath(d)
    raise Stop("the server's code is not found: --server-dir (the folder that holds app/)")


def open_pg(url, code):
    if code not in sys.path:
        sys.path.insert(0, code)
    from app import dbconn
    return dbconn.connect(url)


def make_tables(url, code):
    """The server's tables, made by the server's own code as at its first start, with those it
    makes only once something is set (the two places 背景知識 is synced to, the names it checks).
    Nothing the server is set up with on this machine is used: no syncing starts from here."""
    if code not in sys.path:
        sys.path.insert(0, code)
    kept = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("AH_")}
    try:
        from app import dbconn, names
        from app.main import create_app
        nothing = lambda *a, **k: {}                                            # noqa: E731
        with tempfile.TemporaryDirectory() as folder:
            create_app(os.path.join(folder, "none.db"), "-", "-", db_url=url, notion_client=nothing, notion_page="0" * 32,
                       mira_client=nothing, mira_workspace="-")
        conn = dbconn.connect(url)
        try:
            with conn:
                conn.executescript(names.SCHEMA)
        finally:
            conn.close()
    finally:
        os.environ.update(kept)


def pg_tables(raw):
    return {r[0] for r in raw.execute("SELECT table_name FROM information_schema.tables "
                                      "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'")}


def pg_columns(raw, table):
    """{column: (type, numbered by the database)}"""
    return {r[0]: (r[1], r[2] == "YES") for r in raw.execute(
        "SELECT column_name, data_type, is_identity FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s", (table.lower(),))}


def fits(table, entry, have):
    """Why a table's rows cannot go into PostgreSQL's table as they are; nothing when they can."""
    wrong = []
    for c in entry["columns"]:
        name = c["name"]
        if name.lower() not in have:
            wrong.append(f"column {name} is not in PostgreSQL's table (the server's code does not make it)")
            continue
        kind = have[name.lower()][0]
        odd = {k: n for k, n in entry["kinds"][name].items() if k != "null" and k not in TAKES.get(kind, set())}
        if odd:
            wrong.append(f"column {name} is {kind} in PostgreSQL but holds " + ", ".join(f"{n} {k}" for k, n in sorted(odd.items())))
        if entry["nul"].get(name):
            wrong.append(f"column {name} holds {entry['nul'][name]} texts with a zero byte, which PostgreSQL does not keep")
    return wrong


def load(folder, url, code=None, only=None, replace=False, dry_run=False):
    """True when every table asked for is in PostgreSQL."""
    manifest = read_manifest(folder)
    tables = chosen(manifest, only)
    say(f"export of {manifest['exported_at']} from {manifest['source']}; into PostgreSQL at {where(url)}")
    check_files(folder, manifest, tables)
    code = server_dir(code)
    conn = open_pg(url, code)
    raw = conn.raw
    try:
        fresh = not pg_tables(raw)                 # nothing there yet: what is found after the tables are made is the server's own first rows
        raw.rollback()
        if dry_run:
            for t in tables:
                say(f"  would load {t}: {manifest['tables'][t]['rows']} rows")
            say("the server's tables would be made first" if fresh else "tables are already there: one that holds rows is filled only with --replace")
            say("dry run: nothing was written")
            return True
        make_tables(url, code)
        there = pg_tables(raw)
        raw.rollback()
        failed = {}
        for t in tables:
            entry = manifest["tables"][t]
            began = time.time()
            try:
                if t.lower() not in there:
                    raise Stop("PostgreSQL has no such table (the server's code does not make it)")
                have = pg_columns(raw, t)
                wrong = fits(t, entry, have)
                if wrong:
                    raise Stop("; ".join(wrong))
                held = raw.execute(f"SELECT COUNT(*) FROM {q(t)}").fetchone()[0]
                if held and not (fresh or replace):
                    raise Stop(f"PostgreSQL's table already holds {held} rows: --replace empties it first")
                names = [c["name"] for c in entry["columns"]]
                raw.execute(f"TRUNCATE {q(t)}")
                with raw.cursor() as cur:
                    with cur.copy(f"COPY {q(t)} ({', '.join(q(n) for n in names)}) FROM STDIN") as copy:
                        for row in rows_of(folder, entry):
                            copy.write_row(row)
                for name, (_, numbered) in have.items():
                    if numbered:                   # the next number the database gives comes after the largest one moved
                        raw.execute(f"SELECT setval(pg_get_serial_sequence(%s, %s), GREATEST((SELECT MAX({q(name)}) FROM {q(t)}), 1), "
                                    f"(SELECT COUNT(*) FROM {q(t)}) > 0)", (t.lower(), name))
                count = raw.execute(f"SELECT COUNT(*) FROM {q(t)}").fetchone()[0]
                if count != entry["rows"]:
                    raise Stop(f"{count} rows arrived, {entry['rows']} were exported")
                raw.commit()
                say(f"  {t}: {count} rows in {time.time() - began:.1f}s")
            except Exception as e:                 # this table is left as it was; the others go on
                raw.rollback()
                failed[t] = str(e).strip().splitlines()[0] if not isinstance(e, Stop) else str(e)
                say(f"  {t}: NOT LOADED: {failed[t]}")
        not_moved = sorted(there - {t.lower() for t in manifest["tables"]})
        if not_moved and not only:
            say(f"tables the export does not have, left as the server made them: {', '.join(not_moved)}")
    finally:
        conn.close()
    if failed:
        say(f"{len(failed)} of {len(tables)} tables were not loaded: {', '.join(sorted(failed))}")
        say("put right what is said above, then load them again: --table " + " --table ".join(sorted(failed)))
        return False
    say(f"loaded {len(tables)} tables, {sum(manifest['tables'][t]['rows'] for t in tables)} rows")
    return True


# --- verify -----------------------------------------------------------------------------------

def same(a, b):
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b                              # a whole number kept in a column of doubles comes back as a double
    return type(a) is type(b) and a == b


def sample(folder, entry, rng):
    """Rows to compare: SAMPLE taken at random, and the ones with the smallest and the largest key."""
    key_at = [i for _, i in sorted((c["key"], i) for i, c in enumerate(entry["columns"]) if c["key"])]
    key = lambda row: tuple((KINDS[type(row[i])], row[i]) for i in key_at)       # noqa: E731
    taken, low, high = [], None, None
    for n, row in enumerate(rows_of(folder, entry)):
        if key_at:
            if low is None or key(row) < key(low):
                low = row
            if high is None or key(row) > key(high):
                high = row
        if len(taken) < SAMPLE:
            taken.append(row)
        else:
            at = rng.randint(0, n)
            if at < SAMPLE:
                taken[at] = row
    return taken + [r for r in (low, high) if r is not None], key_at


def verify(folder, url, code=None, only=None, dry_run=False, rng=None):
    """True when PostgreSQL holds what the files hold, as far as is compared."""
    manifest = read_manifest(folder)
    tables = chosen(manifest, only)
    say(f"export of {manifest['exported_at']}; PostgreSQL at {where(url)}")
    if dry_run:
        for t in tables:
            n = manifest["tables"][t]["rows"]
            say(f"  would compare {t}: {n} rows counted, {min(n, SAMPLE + 2)} read")
        say("dry run: nothing was compared")
        return True
    check_files(folder, manifest, tables)
    rng = rng or random.Random()
    conn = open_pg(url, server_dir(code))
    raw = conn.raw
    wrong = {}
    try:
        there = pg_tables(raw)
        for t in tables:
            entry = manifest["tables"][t]
            names = [c["name"] for c in entry["columns"]]
            try:
                if t.lower() not in there:
                    raise Stop("PostgreSQL has no such table")
                count = raw.execute(f"SELECT COUNT(*) FROM {q(t)}").fetchone()[0]
                if count != entry["rows"]:
                    raise Stop(f"PostgreSQL holds {count} rows, {entry['rows']} were exported")
                rows, key_at = sample(folder, entry, rng)
                look_at = key_at or list(range(len(names)))         # a table without a key: the row is looked for by all it holds
                for row in rows:
                    tests = " AND ".join(f"{q(names[i])} IS NULL" if row[i] is None else f"{q(names[i])} = %s" for i in look_at)
                    found = raw.execute(f"SELECT {', '.join(q(n) for n in names)} FROM {q(t)} WHERE {tests}",
                                        [row[i] for i in look_at if row[i] is not None]).fetchall()
                    label = ", ".join(f"{names[i]}={row[i]!r}" for i in key_at) or "a row"
                    if not found:
                        raise Stop(f"{label} is not in PostgreSQL")
                    if key_at and len(found) > 1:
                        raise Stop(f"{label} is in PostgreSQL {len(found)} times")
                    differ = [names[i] for i, v in enumerate(row) if not same(v, found[0][i])]
                    if differ:
                        raise Stop(f"{label} differs in {', '.join(differ)}")
                for name, (_, numbered) in pg_columns(raw, t).items():
                    if numbered and count:
                        seq = raw.execute("SELECT pg_get_serial_sequence(%s, %s)", (t.lower(), name)).fetchone()[0]
                        last, given = raw.execute(f"SELECT last_value, is_called FROM {seq}").fetchone()
                        coming = last + 1 if given else last
                        top = raw.execute(f"SELECT MAX({q(name)}) FROM {q(t)}").fetchone()[0]
                        if top is not None and coming <= top:
                            raise Stop(f"the next {name} the database would give ({coming}) is not past the largest one there ({top})")
                say(f"  {t}: {count} rows, {len(rows)} compared")
            except Stop as e:
                wrong[t] = str(e)
                say(f"  {t}: DIFFERS: {e}")
            finally:
                raw.rollback()
    finally:
        conn.close()
    if wrong:
        say(f"{len(wrong)} of {len(tables)} tables differ: {', '.join(sorted(wrong))}")
        return False
    say(f"all {len(tables)} tables are the same: rows counted, {SAMPLE} at random and both ends compared")
    return True


# --- replay -----------------------------------------------------------------------------------

def http_sender(base):
    """Sends a kept request to a running server at `base` (http://127.0.0.1:8080) -> the answer's status."""
    import urllib.error
    import urllib.request

    def send(line, body):
        url = base.rstrip("/") + line["path"] + ("?" + line["query"] if line.get("query") else "")
        request = urllib.request.Request(url, data=body, method=line["method"], headers={**line.get("headers", {}), "X-AH-Replay": "1"})
        try:
            with urllib.request.urlopen(request, timeout=300) as answer:
                return answer.status
        except urllib.error.HTTPError as e:
            return e.code
        except OSError as e:
            raise Stop(f"the server at {base} cannot be reached: {e}")
    return send


def replay(folder, send, code=None, since=None, dry_run=False):
    """Send again, in the order they came, the requests the server kept while its database was being
    moved (AH_SPOOL_DIR; app/spool.py): only those that may be sent twice without harm. True when
    every one of them was taken."""
    if not os.path.isdir(folder):
        raise Stop(f"no such folder: {folder}")
    code = server_dir(code)
    if code not in sys.path:
        sys.path.insert(0, code)
    from app import spool
    sent, refused, left = {}, [], {}
    shape = lambda line: spool.shape(line["method"], line["path"])       # noqa: E731
    for path, n, line in spool.lines(folder):
        if since and line["at"] < since:
            continue
        if not spool.replayed(line["method"], line["path"]):
            left[shape(line)] = left.get(shape(line), 0) + 1
            continue
        if not dry_run:
            status = send(line, spool.body_of(line))
            if status >= 500:
                raise Stop(f"{os.path.basename(path)} line {n} ({line['at']} {line['method']} {line['path']}): the server answered {status}. "
                           f"Stopped there; those before it were sent. Once it is put right, go on with --since {line['at']}")
            if status >= 400:
                refused.append(f"{os.path.basename(path)} line {n}: {line['at']} {line['method']} {line['path']} -> {status}")
                continue
        sent[shape(line)] = sent.get(shape(line), 0) + 1
    for what, n in sorted(sent.items()):
        say(f"  {'would send' if dry_run else 'sent'} {n}: {what}")
    if refused:
        say(f"{len(refused)} were refused by the server (not taken):")
        for r in refused[:20]:
            say(f"  {r}")
        if len(refused) > 20:
            say(f"  ... and {len(refused) - 20} more")
    if left:
        say("kept in the files but never sent again (each would make something new, or was a person's deed on the website):")
        for what, n in sorted(left.items()):
            say(f"  {n}: {what}")
    say(("dry run: nothing was sent; " if dry_run else "") + f"{sum(sent.values())} requests {'to send' if dry_run else 'sent again'}, "
        f"{len(refused)} refused, {sum(left.values())} left in the files")
    return not refused


# --- the command ------------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description="Move the server's main database from SQLite to PostgreSQL: export, load, verify.")
    sub = p.add_subparsers(dest="step", required=True)
    e = sub.add_parser("export", help="write each table of the SQLite file to a file")
    e.add_argument("--db", default=os.environ.get("AH_DB_PATH", "data/adventure.db"), help="the SQLite file (only read)")
    e.add_argument("--out", help="the folder to write to (default: /root/pg-migrate/<time>)")
    for name, text in (("load", "put the exported files into PostgreSQL"), ("verify", "compare PostgreSQL with the exported files")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--dir", required=True, help="the folder export wrote")
        s.add_argument("--table", action="append", help="only this table (may be given more than once)")
        s.add_argument("--schema", help="a schema to use in place of the account's usual one (made if not there)")
        s.add_argument("--env-file", default="/etc/adventure-hub/pg.env", help="where AH_PG_URL is set, if not in the environment")
        s.add_argument("--server-dir", help="the folder that holds the server's app/")
        if name == "load":
            s.add_argument("--replace", action="store_true", help="empty a table that already holds rows before filling it")
    r = sub.add_parser("replay", help="send again what the server kept in files while its database was being moved")
    r.add_argument("--spool", required=True, help="the folder the server kept requests in (AH_SPOOL_DIR)")
    r.add_argument("--to", default="http://127.0.0.1:8080", help="the running server to send them to")
    r.add_argument("--since", help="only requests from this time on (2026-12-30T05:00:00Z)")
    r.add_argument("--server-dir", help="the folder that holds the server's app/")
    for s in sub.choices.values():
        s.add_argument("--dry-run", action="store_true", help="say what would be done; write nothing")
    a = p.parse_args(argv)
    try:
        if a.step == "export":
            out = a.out or os.path.join("/root/pg-migrate", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
            export(a.db, out, a.dry_run)
            return 0
        if a.step == "replay":
            return 0 if replay(a.spool, http_sender(a.to), a.server_dir, a.since, a.dry_run) else 1
        url = in_schema(pg_address(a.env_file), a.schema)
        if a.schema and not a.dry_run:
            conn = open_pg(pg_address(a.env_file), server_dir(a.server_dir))
            try:
                with conn:
                    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {a.schema}")
            finally:
                conn.close()
        if a.step == "load":
            return 0 if load(a.dir, url, a.server_dir, a.table, a.replace, a.dry_run) else 1
        return 0 if verify(a.dir, url, a.server_dir, a.table, a.dry_run) else 1
    except Stop as e:
        say(f"stopped: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
