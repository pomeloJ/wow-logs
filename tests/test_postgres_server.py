"""The whole server on PostgreSQL: it starts (every table is made) and takes what the sync program
sends. Skipped where no test PostgreSQL is set (AH_TEST_PG_URL, pg.env)."""
from conftest import AUTH, READ_TOKEN, TOKEN
from test_server import batch, ev


def _client(tmp_path, pg_url):
    from fastapi.testclient import TestClient
    from app.main import create_app
    return TestClient(create_app(str(tmp_path / "server.db"), TOKEN, READ_TOKEN, db_url=pg_url))


def test_server_starts_twice_on_postgres(tmp_path, pg_url):
    assert _client(tmp_path, pg_url).get("/api/v1/health").status_code == 200
    # again on the tables already there: nothing is made twice, no column added twice
    assert _client(tmp_path, pg_url).get("/api/v1/health").status_code == 200


def test_events_are_kept_once_on_postgres(tmp_path, pg_url):
    client = _client(tmp_path, pg_url)
    first = client.post("/api/v1/events/batch", json=batch([ev(1), ev(2)]), headers=AUTH)
    assert first.status_code == 200 and first.json()["accepted"] == 2, first.text
    again = client.post("/api/v1/events/batch", json=batch([ev(2), ev(3)]), headers=AUTH)
    assert again.json()["accepted"] == 1 and again.json()["duplicates"] == 1, again.text
    items = client.get("/api/v1/events", headers=AUTH).json()["items"]
    assert len(items) == 3 and items[0]["timestamp"] == "2026-11-21T02:00:00Z" and items[0]["payload"]["x"] == 53.8


def test_numbers_keep_all_of_their_size_on_postgres(tmp_path, pg_url):
    """Every whole-number column is 64 bits and every other number a double, as SQLite keeps them: a time
    in milliseconds fits, a coordinate or an amount of damage is not rounded. None is made any smaller."""
    from app import dbconn
    _client(tmp_path, pg_url)
    conn = dbconn.connect(pg_url)
    kinds = {}
    for r in conn.execute("SELECT table_name, column_name, data_type FROM information_schema.columns "
                          "WHERE table_schema = current_schema()"):
        kinds.setdefault(r["data_type"], []).append(f"{r['table_name']}.{r['column_name']}")
    conn.close()
    assert set(kinds) == {"text", "bigint", "double precision"}, {k: v[:5] for k, v in kinds.items()
                                                                  if k not in ("text", "bigint", "double precision")}
    assert "combat_hits.ts" in kinds["bigint"] and "combat_hits.x" in kinds["double precision"]


def test_event_batches_are_taken_one_at_a_time_on_postgres(tmp_path, pg_url):
    """Two batches at once: the second waits for the first to be committed, so the order events are
    numbered in (events.seq) is the order they can be read in, and no reading passes over a row."""
    import threading
    from app import dbconn
    _client(tmp_path, pg_url)
    insert = ("INSERT INTO events (event_id, character_id, event_type, timestamp, payload_json, received_at) "
              "VALUES (?, 'c', 'T', '2026-12-29T00:00:00Z', '{}', '2026-12-29T00:00:00Z')")
    first, second = dbconn.connect(pg_url), dbconn.connect(pg_url)
    done = threading.Event()

    def later():
        with second:
            dbconn.one_at_a_time(second, "events")
            second.execute(insert, ("b",))
        done.set()

    dbconn.one_at_a_time(first, "events")
    first.execute(insert, ("a",))
    thread = threading.Thread(target=later)
    thread.start()
    assert not done.wait(1.0)                    # still waiting: the first is not committed yet
    first.commit()
    assert done.wait(10.0)
    thread.join()
    assert [r["event_id"] for r in first.execute("SELECT event_id FROM events ORDER BY seq")] == ["a", "b"]
    first.close()
    second.close()
