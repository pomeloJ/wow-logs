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
