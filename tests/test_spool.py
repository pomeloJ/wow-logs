"""What the server is sent is kept in files while its database is moved (AH_SPOOL_DIR, app/spool.py),
and `scripts/sqlite_to_pg.py replay` sends it again after going back
(docs/postgres-migration-plan.md, step 6)."""
import importlib.util
import json
import os
import re

import pytest

from app import spool
from conftest import AUTH, READ_TOKEN, ROOT, TOKEN
from test_server import batch, ev, snap
from test_shots import JPEG, THUMB

spec = importlib.util.spec_from_file_location("sqlite_to_pg", ROOT / "scripts" / "sqlite_to_pg.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

SERVER = str(ROOT / "server")
SHOT = {"character_id": "char-1", "taken_at": "2026-12-30T04:00:00+00:00", "width": 1920, "height": 1080}
SNAP = "/api/v1/characters/char-1/snapshot"


def _server(path, folder=None):
    from fastapi.testclient import TestClient
    from app.main import create_app
    return TestClient(create_app(str(path), TOKEN, READ_TOKEN, spool_dir=str(folder) if folder else None))


def _kept(folder):
    return [line for _, _, line in spool.lines(str(folder))]


def _to(client):
    """Sends kept requests to a server of the test's, as `replay` sends them over HTTP."""
    def send(line, body):
        return client.request(line["method"], line["path"] + ("?" + line["query"] if line["query"] else ""), content=body,
                              headers={**line["headers"], "X-AH-Replay": "1"}).status_code
    return send


def test_nothing_is_kept_unless_asked(tmp_path, monkeypatch):
    monkeypatch.delenv("AH_SPOOL_DIR", raising=False)
    client = _server(tmp_path / "a.db")
    assert client.post("/api/v1/events/batch", json=batch([ev(1)]), headers=AUTH).status_code == 200
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("uploads")] == []
    monkeypatch.setenv("AH_SPOOL_DIR", str(tmp_path / "by-env"))                    # the server's own setting
    from fastapi.testclient import TestClient
    from app.main import create_app
    client = TestClient(create_app(str(tmp_path / "b.db"), TOKEN, READ_TOKEN))
    assert client.post("/api/v1/events/batch", json=batch([ev(1)]), headers=AUTH).status_code == 200
    assert len(_kept(tmp_path / "by-env")) == 1


def test_what_writes_is_kept_whole_before_it_is_handled(tmp_path):
    folder = tmp_path / "spool"
    client = _server(tmp_path / "a.db", folder)
    sent = batch([ev(1), ev(2)])
    r = client.post("/api/v1/events/batch", json=sent, headers=AUTH)
    assert r.status_code == 200 and r.json()["accepted"] == 2                       # the server still reads all of it
    assert client.put(SNAP, json=snap("2026-12-30T04:00:00+00:00", 31), headers=AUTH).status_code == 200
    assert client.put("/api/v1/screenshots/shot-1", content=JPEG, params=SHOT, headers=AUTH).status_code == 200
    assert client.post("/api/v1/events/batch", json={"events": "not a list"}, headers=AUTH).status_code == 422
    assert client.post("/api/v1/events/batch", json=batch([ev(3)]), headers={"Authorization": "Bearer nope"}).status_code == 403
    assert client.get("/api/v1/events", headers=AUTH).status_code == 200           # reading: not kept
    assert client.post("/api/v1/admin/tokens", json={"label": "x"}).status_code < 500     # the back office: not kept
    assert client.post("/auth/logout").status_code < 500                           # not the API: not kept

    lines = _kept(folder)
    assert [(line["method"], line["path"]) for line in lines] == [
        ("POST", "/api/v1/events/batch"), ("PUT", SNAP), ("PUT", "/api/v1/screenshots/shot-1"),
        ("POST", "/api/v1/events/batch"), ("POST", "/api/v1/events/batch")]        # also what was refused: kept before it is judged
    first = lines[0]
    assert json.loads(first["body"]) == sent and first["headers"]["authorization"] == AUTH["Authorization"]
    assert first["headers"]["content-type"] == "application/json" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", first["at"])
    assert spool.body_of(lines[2]) == JPEG and "body" not in lines[2]              # a picture, byte for byte
    assert "character_id=char-1" in lines[2]["query"] and "width=1920" in lines[2]["query"]
    name, = os.listdir(folder)
    assert re.fullmatch(r"uploads-\d{8}\.jsonl", name)


def test_a_request_that_cannot_be_kept_is_refused(tmp_path, monkeypatch):
    client = _server(tmp_path / "a.db", tmp_path / "spool")

    def full(self, line):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(spool.Spool, "write", full)
    r = client.post("/api/v1/events/batch", json=batch([ev(1)]), headers=AUTH)
    assert r.status_code == 503 and "try again later" in r.json()["detail"]        # the sync program keeps it and sends it later
    assert client.get("/api/v1/events", headers=AUTH).json()["items"] == []        # and nothing was taken in without its copy
    assert client.get("/api/v1/health").status_code == 200


def test_every_route_sent_again_is_one_the_server_has(tmp_path):
    """REPLAYED names real routes; one renamed or removed shows here."""
    client = _server(tmp_path / "a.db")
    routes = {(m, re.sub(r"\{[^}]+\}", "x", r.path)) for r in client.app.routes for m in getattr(r, "methods", ())}
    for method, pattern in spool.REPLAYED:
        assert any(m == method and re.fullmatch(pattern, path) for m, path in routes), (method, pattern)
        assert spool.kept(method, pattern.replace("[^/]+", "x"))
    assert spool.replayed("PUT", "/api/v1/screenshots/a-b_1") and spool.replayed("PUT", "/api/v1/screenshots/a/thumb")
    assert not spool.replayed("PUT", "/api/v1/screenshots/a/star") and not spool.replayed("POST", "/api/v1/boards")
    assert not spool.kept("POST", "/api/v1/admin/tokens") and not spool.kept("POST", "/api/v1/me/tokens")
    assert not spool.kept("GET", "/api/v1/events") and spool.kept("POST", "/api/v1/boards")


def test_going_back_what_came_in_since_is_sent_again(tmp_path, capsys):
    """The move, then back: the database from before the move gets what the server took in after it."""
    first = batch([ev(1), ev(2), ev(3)])
    old = _server(tmp_path / "old.db")                       # the database as it was at the move (SQLite, left as it is)
    moved = _server(tmp_path / "new.db", tmp_path / "spool")             # where the server went, keeping what it is sent
    for client in (old, moved):
        assert client.post("/api/v1/events/batch", json=first, headers=AUTH).status_code == 200
        assert client.put(SNAP, json=snap("2026-12-30T03:00:00+00:00", 30), headers=AUTH).status_code == 200
    for line_file in (tmp_path / "spool").iterdir():
        line_file.unlink()                                   # the test's own setting up is not part of "since the move"

    assert moved.post("/api/v1/events/batch", json=batch([ev(3), ev(4), ev(5)]), headers=AUTH).json()["accepted"] == 2
    assert moved.put(SNAP, json=snap("2026-12-30T05:00:00+00:00", 31), headers=AUTH).json()["applied"]
    assert moved.put("/api/v1/screenshots/kept-shot", content=JPEG, params=SHOT, headers=AUTH).status_code == 200
    assert moved.put("/api/v1/screenshots/kept-shot/thumb", content=THUMB, headers=AUTH).status_code == 200
    assert moved.put("/api/v1/screenshots/gone-shot", content=JPEG, params=SHOT, headers=AUTH).status_code == 200
    assert moved.delete("/api/v1/screenshots/gone-shot", headers=AUTH).status_code == 200
    assert moved.post("/api/v1/boards", json={"title": "一塊白板"}, headers=AUTH).status_code == 200
    assert moved.post("/api/v1/events/batch", json=batch([ev(6)]), headers={"Authorization": "Bearer nope"}).status_code == 403

    assert tool.replay(str(tmp_path / "spool"), _to(old), SERVER, dry_run=True)
    assert len(old.get("/api/v1/events?limit=100", headers=AUTH).json()["items"]) == 3          # a dry run sends nothing
    assert "would send 2: POST /api/v1/events/batch" in capsys.readouterr().out

    assert not tool.replay(str(tmp_path / "spool"), _to(old), SERVER)             # one was refused then, and is refused again
    said = capsys.readouterr().out
    assert "sent 1: POST /api/v1/events/batch" in said and "sent 2: PUT /api/v1/screenshots/{…}" in said
    assert "sent 1: PUT /api/v1/screenshots/{…}/thumb" in said and "sent 1: DELETE /api/v1/screenshots/{…}" in said
    assert "1 were refused by the server" in said and "POST /api/v1/events/batch -> 403" in said
    assert "1: POST /api/v1/boards" in said and "6 requests sent again, 1 refused, 1 left in the files" in said
    assert "Bearer" not in said and TOKEN not in said

    def state(client):
        events = sorted(e["event_id"] for e in client.get("/api/v1/events?limit=100", headers=AUTH).json()["items"])
        level = client.get(SNAP, headers=AUTH).json()["data"]["level"]
        shots = [s["id"] for s in client.get("/api/v1/screenshots?character_id=char-1", headers=AUTH).json()["items"]]
        return events, level, shots
    assert state(old) == state(moved) == ([f"inst-a:{i:010d}" for i in range(1, 6)], 31, ["kept-shot"])
    assert old.get("/api/v1/screenshots/kept-shot/thumb", headers=AUTH).content == THUMB
    assert old.get("/api/v1/boards", headers=AUTH).json() != moved.get("/api/v1/boards", headers=AUTH).json()   # not sent again: said above

    tool.replay(str(tmp_path / "spool"), _to(old), SERVER)                        # a second time changes nothing
    assert state(old) == state(moved)
    # sent to a server that keeps what it is sent: what is sent again is not kept a second time
    before = len(_kept(tmp_path / "spool"))
    tool.replay(str(tmp_path / "spool"), _to(moved), SERVER)
    assert len(_kept(tmp_path / "spool")) == before


def test_replay_stops_at_a_server_that_fails_and_goes_on_from_there(tmp_path, capsys):
    folder = tmp_path / "spool"
    writer = spool.Spool(None, str(folder))
    from datetime import datetime, timezone
    for hour in (1, 2, 3):
        writer.write(spool.line_of("POST", "/api/v1/events/batch", "", {"authorization": "Bearer t", "content-type": "application/json"},
                                   json.dumps(batch([ev(hour)])).encode(), datetime(2026, 12, 29 + hour // 3, hour, tzinfo=timezone.utc)))
    assert [os.path.basename(f) for f in spool.files(str(folder))] == ["uploads-20261229.jsonl", "uploads-20261230.jsonl"]
    got = []

    def failing(line, body):
        got.append(line["at"])
        return 500 if len(got) == 2 else 200
    with pytest.raises(tool.Stop, match=r"uploads-20261229.jsonl line 2 .*answered 500.*--since 2026-12-29T02:00:00.000Z"):
        tool.replay(str(folder), failing, SERVER)
    assert len(got) == 2                                                          # the third was not tried
    got.clear()
    assert tool.replay(str(folder), lambda line, body: got.append(line["at"]) or 200, SERVER, since="2026-12-29T02:00:00.000Z")
    assert got == ["2026-12-29T02:00:00.000Z", "2026-12-30T03:00:00.000Z"]
    with pytest.raises(tool.Stop, match="no such folder"):
        tool.replay(str(tmp_path / "none"), failing, SERVER)


def test_replay_over_http(tmp_path, capsys):
    """The command as it is given: requests go out over HTTP with their token, body and the mark of a replay."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_PUT(self):
            seen.append((self.command, self.path, self.headers.get("Authorization"), self.headers.get("X-AH-Replay"),
                         self.headers.get("Content-Type"), self.rfile.read(int(self.headers.get("Content-Length", 0)))))
            self.send_response(200 if "kept" in self.path else 404)
            self.end_headers()

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        writer = spool.Spool(None, str(tmp_path / "spool"))
        for shot in ("kept", "lost"):
            writer.write(spool.line_of("PUT", f"/api/v1/screenshots/{shot}", "character_id=c%201", {"authorization": "Bearer t", "content-type": "image/jpeg"}, JPEG))
        base = f"http://127.0.0.1:{server.server_port}"
        assert tool.main(["replay", "--spool", str(tmp_path / "spool"), "--to", base, "--server-dir", SERVER]) == 1     # one was refused
    finally:
        server.shutdown()
    assert seen == [("PUT", f"/api/v1/screenshots/{s}?character_id=c%201", "Bearer t", "1", "image/jpeg", JPEG) for s in ("kept", "lost")]
    assert "/api/v1/screenshots/lost -> 404" in capsys.readouterr().out
    assert tool.main(["replay", "--spool", str(tmp_path / "spool"), "--to", "http://127.0.0.1:9", "--server-dir", SERVER]) == 2
    assert "cannot be reached" in capsys.readouterr().out
