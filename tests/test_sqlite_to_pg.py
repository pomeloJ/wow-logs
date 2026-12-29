"""scripts/sqlite_to_pg.py: the server's SQLite file is exported to files, the files are loaded
into PostgreSQL and compared with it (docs/postgres-migration-plan.md, step 5). The SQLite file
here is one the server itself made and wrote to; PostgreSQL is a schema of this test's own, and
the tests that need it are skipped where none is set (AH_TEST_PG_URL, pg.env)."""
import gzip
import importlib.util
import json
import os
import re
import sqlite3

import pytest

from app import dbconn
from conftest import AUTH, READ_TOKEN, ROOT, TOKEN
from test_server import batch, ev

spec = importlib.util.spec_from_file_location("sqlite_to_pg", ROOT / "scripts" / "sqlite_to_pg.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

SERVER = str(ROOT / "server")
HARD = "它說：「50% 'quoted' \"double\"」\t(tab)\\ back\\slash\nnew line \\N \\. ?"       # what a careless copy would break
BIG = 1767000000123                                                                      # a time in milliseconds


@pytest.fixture(autouse=True)
def _a_sqlite_file_is_a_sqlite_file(monkeypatch):
    """Also under --db=postgres: the file to move is SQLite's, and PostgreSQL is where it goes."""
    monkeypatch.setattr(dbconn, "REDIRECT", None)


def _server(path, **more):
    from fastapi.testclient import TestClient
    from app.main import create_app
    nothing = lambda *a, **k: {}                         # noqa: E731
    return TestClient(create_app(str(path), TOKEN, READ_TOKEN, notion_client=nothing, notion_page="0" * 32,
                                 mira_client=nothing, mira_workspace="w", **more))


@pytest.fixture
def source(tmp_path):
    """A SQLite file as the server keeps it, with rows of every kind of value in it."""
    path = tmp_path / "data" / "adventure.db"
    client = _server(path)
    r = client.post("/api/v1/events/batch", json=batch([ev(i) for i in range(1, 301)]), headers=AUTH)
    assert r.json()["accepted"] == 300, r.text
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("INSERT INTO map_images (map_id, name, captured_at, updated_at) VALUES (1439, ?, NULL, '2026-12-30T00:00:00Z')", (HARD,))
        conn.execute("INSERT INTO map_images (map_id, name, captured_at, updated_at) VALUES (?, '', NULL, '2026-12-30T00:00:00Z')", (2 ** 62,))
        conn.executemany(
            "INSERT INTO combat_hits (source, pos, character_id, ts, way, who, pet, amount, x, y) VALUES ('log', ?, 'char-1', ?, 'out', ?, 0, ?, ?, ?)",
            [(i, BIG + i, HARD if i == 7 else "我", 0.1 + i / 3, 53.812345678901234, -1e-17) for i in range(250)])
        for i in range(1, 6):
            conn.execute("INSERT INTO lore_checks (note_id, note_version, result, checked_at) VALUES ('n', ?, 'ok', '2026-12-30T00:00:00Z')", (i,))
        conn.execute("DELETE FROM lore_checks WHERE id IN (2, 5)")          # numbers with gaps, the largest gone
    conn.close()
    return path


def _export(source, tmp_path, name="out"):
    out = tmp_path / name
    assert tool.export(str(source), str(out), room=0) is not None
    return out


@pytest.fixture
def opened(pg_url):
    """Connections to this test's PostgreSQL, closed when the test ends however it ends: one left
    open in the middle of reading would keep the schema from being dropped."""
    conns = []

    def _open():
        conns.append(dbconn.connect(pg_url))
        return conns[-1]
    yield _open
    for conn in conns:
        try:
            conn.close()
        except Exception:
            pass


# --- export -----------------------------------------------------------------------------------

def test_export_writes_every_table_and_what_it_holds(source, tmp_path):
    before = source.read_bytes()
    out = _export(source, tmp_path)
    assert source.read_bytes() == before                              # the SQLite file is only read
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    conn = sqlite3.connect(source)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    assert set(manifest["tables"]) == tables and len(tables) > 70
    for t, entry in manifest["tables"].items():
        assert entry["rows"] == conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0], t
        assert tool.sha256(str(out / entry["file"])) == entry["sha256"], t
    conn.close()
    assert sorted(os.listdir(out)) == sorted(["manifest.json"] + [f"{t}.jsonl.gz" for t in tables])   # the snapshot is gone
    hits = manifest["tables"]["combat_hits"]
    assert hits["rows"] == 250 and hits["kinds"]["ts"] == {"integer": 250} and hits["kinds"]["x"] == {"real": 250}
    assert hits["kinds"]["unit"] == {"null": 250}
    assert [c["name"] for c in hits["columns"] if c["key"]] == ["source", "pos", "character_id"]
    with gzip.open(out / "combat_hits.jsonl.gz", "rt", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    names = [c["name"] for c in hits["columns"]]
    assert rows[7][names.index("who")] == HARD and rows[7][names.index("ts")] == BIG + 7
    assert rows[7][names.index("x")] == 53.812345678901234 and rows[7][names.index("y")] == -1e-17


def test_export_stops_without_room_or_over_another_export(source, tmp_path, capsys):
    with pytest.raises(tool.Stop, match="not enough room"):
        tool.export(str(source), str(tmp_path / "none"), room=1 << 60)
    assert not (tmp_path / "none").exists()
    out = _export(source, tmp_path)
    with pytest.raises(tool.Stop, match="already holds an export"):
        tool.export(str(source), str(out), room=0)
    assert tool.room_needed(str(source)) > 2 * os.path.getsize(source)


def test_export_dry_run_writes_nothing(source, tmp_path, capsys):
    assert tool.main(["export", "--db", str(source), "--out", str(tmp_path / "dry"), "--dry-run"]) == 0
    assert not (tmp_path / "dry").exists()
    assert "would write events.jsonl.gz: 300 rows" in capsys.readouterr().out


# --- load and verify --------------------------------------------------------------------------

def test_the_whole_move(source, tmp_path, pg_url, opened, capsys):
    out = _export(source, tmp_path)
    assert tool.load(str(out), pg_url, SERVER)
    assert tool.verify(str(out), pg_url, SERVER)
    text = capsys.readouterr().out
    assert "wow-adventure:" not in text and "@" not in text           # the address is shown without account or password

    lite, pg = sqlite3.connect(source), opened()
    for t in ("events", "combat_hits", "map_images", "lore_checks", "entities", "entity_log", "section_upgrades", "narration_styles"):
        cols = dbconn.columns(pg, t)
        want = sorted(lite.execute(f"SELECT {', '.join(cols)} FROM {t}").fetchall(), key=repr)
        got = sorted((tuple(r) for r in pg.execute(f"SELECT {', '.join(cols)} FROM {t}")), key=repr)
        assert got == want and want, t                                # every row, every column, the same
        pg.rollback()
    lite.close()
    hard = pg.execute("SELECT name FROM map_images WHERE map_id=1439").fetchone()[0]
    assert hard == HARD and pg.execute("SELECT 1 FROM map_images WHERE map_id=?", (2 ** 62,)).fetchone()

    # numbers the database gives go on after the largest one moved
    with pg:
        new = pg.execute("INSERT INTO lore_checks (note_id, note_version, result, checked_at) VALUES ('n', 9, 'ok', 'now') RETURNING id").fetchone()[0]
    assert new == 5                                                   # 1, 3, 4 were moved: the next is past 4
    pg.close()

    # and the server runs on what was moved: it reads the old events, takes new ones after them, and none twice
    client = _server(tmp_path / "elsewhere" / "none.db", db_url=pg_url)
    assert len(client.get("/api/v1/events?limit=1000", headers=AUTH).json()["items"]) == 300
    r = client.post("/api/v1/events/batch", json=batch([ev(300), ev(301)]), headers=AUTH).json()
    assert r["accepted"] == 1 and r["duplicates"] == 1
    pg = opened()
    seqs = [r[0] for r in pg.execute("SELECT seq FROM events ORDER BY seq")]
    pg.close()
    # the new one is numbered after all that were moved (PostgreSQL may pass over a number: the one sent twice took one)
    assert seqs[:300] == list(range(1, 301)) and len(seqs) == 301 and seqs[300] > 300


def test_load_makes_every_table_the_server_can_make(tmp_path, pg_url, opened):
    """A table the server makes only later (once a setting is there) is still made before the load;
    a new table that this tool does not make shows here, before the day of the move."""
    tool.make_tables(pg_url, SERVER)
    pg = opened()
    made = dbconn.tables(pg)
    pg.close()
    named = set()
    for path in (ROOT / "server" / "app").glob("*.py"):
        named |= set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", path.read_text(encoding="utf-8")))
    named |= {re.sub(r"^notion_", "mira_", t) for t in named if t in ("notion_sync", "notion_rows", "notion_state")}
    assert named - made == set()


def test_load_stops_at_a_file_that_was_changed(source, tmp_path, pg_url, opened):
    out = _export(source, tmp_path)
    with open(out / "events.jsonl.gz", "ab") as f:
        f.write(b"x")
    with pytest.raises(tool.Stop, match="events: its file is not what was exported"):
        tool.load(str(out), pg_url, SERVER)
    pg = opened()
    assert dbconn.tables(pg) == set()                                 # stopped before anything was made
    pg.close()
    os.remove(out / "events.jsonl.gz")
    with pytest.raises(tool.Stop, match="events: its file is missing"):
        tool.verify(str(out), pg_url, SERVER)
    os.remove(out / "manifest.json")
    with pytest.raises(tool.Stop, match="not an export"):
        tool.load(str(out), pg_url, SERVER)


def test_a_table_that_does_not_fit_is_left_and_the_others_stand(source, tmp_path, pg_url, opened, capsys):
    conn = sqlite3.connect(source)
    with conn:                                     # SQLite keeps a word in a column of whole numbers; PostgreSQL does not
        conn.execute("UPDATE combat_hits SET npc_id='not a number' WHERE pos=3")
        conn.execute("ALTER TABLE map_images ADD COLUMN gone_from_the_code TEXT")
        conn.execute("CREATE TABLE left_behind (a TEXT PRIMARY KEY)")
        conn.execute("UPDATE lore_checks SET note=? WHERE id=1", ("zero\x00byte",))
    conn.close()
    out = _export(source, tmp_path)
    assert not tool.load(str(out), pg_url, SERVER)
    said = capsys.readouterr().out
    assert "combat_hits: NOT LOADED: column npc_id is bigint in PostgreSQL but holds 1 text" in said
    assert "map_images: NOT LOADED: column gone_from_the_code is not in PostgreSQL's table" in said
    assert "left_behind: NOT LOADED: PostgreSQL has no such table" in said
    assert "lore_checks: NOT LOADED: column note holds 1 texts with a zero byte" in said
    assert "4 of " in said and "--table combat_hits --table left_behind --table lore_checks --table map_images" in said
    pg = opened()
    assert pg.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 300
    assert pg.execute("SELECT COUNT(*) FROM combat_hits").fetchone()[0] == 0
    pg.close()
    assert not tool.verify(str(out), pg_url, SERVER)
    assert tool.verify(str(out), pg_url, SERVER, only=["events", "entities"])

    # put right in the SQLite file, exported again, and only those tables loaded
    conn = sqlite3.connect(source)
    with conn:
        conn.execute("UPDATE combat_hits SET npc_id=NULL WHERE pos=3")
        conn.execute("UPDATE lore_checks SET note=NULL WHERE id=1")
    conn.close()
    again = _export(source, tmp_path, "again")
    assert tool.load(str(again), pg_url, SERVER, only=["combat_hits", "lore_checks"])
    assert tool.verify(str(again), pg_url, SERVER, only=["combat_hits", "lore_checks", "events"])
    with pytest.raises(tool.Stop, match="not in the export: nothing_like_it"):
        tool.load(str(again), pg_url, SERVER, only=["nothing_like_it"])


def test_rows_already_there_are_not_written_over_unasked(source, tmp_path, pg_url, opened, capsys):
    out = _export(source, tmp_path)
    assert tool.load(str(out), pg_url, SERVER)
    pg = opened()
    with pg:                                       # PostgreSQL is in use now: an event came in after the move
        pg.execute("INSERT INTO events (event_id, character_id, event_type, timestamp, payload_json, received_at) "
                   "VALUES ('later', 'c', 'T', '2026-12-30T00:00:00Z', '{}', '2026-12-30T00:00:00Z')")
    assert not tool.load(str(out), pg_url, SERVER)                    # a second load by mistake
    assert "events: NOT LOADED: PostgreSQL's table already holds 301 rows: --replace empties it first" in capsys.readouterr().out
    assert pg.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 301
    pg.rollback()
    assert tool.load(str(out), pg_url, SERVER, only=["events"], replace=True)
    assert pg.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 300
    pg.close()


def test_verify_finds_what_differs(source, tmp_path, pg_url, opened, capsys):
    out = _export(source, tmp_path)
    assert tool.load(str(out), pg_url, SERVER)
    pg = opened()
    with pg:
        pg.execute("UPDATE map_images SET name='changed' WHERE map_id=1439")                      # a value
        pg.execute("DELETE FROM events WHERE event_id='inst-a:0000000150'")                         # a row gone
        pg.execute("UPDATE combat_hits SET y=y*2 WHERE pos=249")                                    # the row with the largest key
        pg.execute("ALTER TABLE lore_checks ALTER COLUMN id RESTART WITH 2")                        # numbers that would meet old ones
    pg.close()
    assert not tool.verify(str(out), pg_url, SERVER)
    said = capsys.readouterr().out
    assert "map_images: DIFFERS: map_id=1439 differs in name" in said
    assert "events: DIFFERS: PostgreSQL holds 299 rows, 300 were exported" in said
    assert "combat_hits: DIFFERS: character_id='char-1', source='log', pos=249 differs in y" in said
    assert "lore_checks: DIFFERS: the next id the database would give (2) is not past the largest one there (4)" in said
    assert "4 of " in said


def test_load_and_verify_dry_run_write_nothing(source, tmp_path, pg_url, opened, monkeypatch, capsys):
    out = _export(source, tmp_path)
    monkeypatch.setenv("AH_PG_URL", pg_url)
    assert tool.main(["load", "--dir", str(out), "--server-dir", SERVER, "--dry-run"]) == 0
    assert tool.main(["verify", "--dir", str(out), "--server-dir", SERVER, "--dry-run"]) == 0
    said = capsys.readouterr().out
    assert "would load events: 300 rows" in said and "would compare events: 300 rows counted, 102 read" in said
    pg = opened()
    assert dbconn.tables(pg) == set()
    pg.close()
    # the same two for real, as the command is given
    assert tool.main(["load", "--dir", str(out), "--server-dir", SERVER]) == 0
    assert tool.main(["verify", "--dir", str(out), "--server-dir", SERVER, "--table", "events"]) == 0


def test_the_address_is_read_and_never_shown(tmp_path, capsys):
    env = tmp_path / "pg.env"
    env.write_text("# the server's\nAH_PG_URL=postgresql://someone:secret@db.example:5433/adventure\n", encoding="utf-8")
    url = tool.pg_address(str(env), env={})
    assert url == "postgresql://someone:secret@db.example:5433/adventure"
    assert tool.pg_address(str(env), env={"AH_PG_URL": "postgresql://x/y"}) == "postgresql://x/y"
    assert tool.where(url) == "db.example:5433/adventure"
    assert tool.where(tool.in_schema(url, "rehearsal")) == "db.example:5433/adventure (schema rehearsal)"
    with pytest.raises(tool.Stop):
        tool.pg_address(str(tmp_path / "none.env"), env={})
    with pytest.raises(tool.Stop):
        tool.in_schema(url, "no; drop")
    assert tool.main(["load", "--dir", str(tmp_path), "--env-file", str(tmp_path / "none.env")]) == 2
    assert "secret" not in capsys.readouterr().out
