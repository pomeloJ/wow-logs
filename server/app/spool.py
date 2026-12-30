"""What the server is sent, kept in files as well: for the days the main database is moved from
SQLite to PostgreSQL (docs/postgres-migration-plan.md, step 6).

With AH_SPOOL_DIR set, every request that writes through the API is first added, whole, as one
line of JSON to a file of the day in that folder (uploads-YYYYMMDD.jsonl), and only then handled as
ever. If the move goes wrong and the server is put back on the database it had, what came in
meanwhile is still there, and `scripts/sqlite_to_pg.py replay` sends it again.

Kept: POST, PUT, PATCH and DELETE under /api/v1/, except the owner's back office and people's own
tokens (/api/v1/admin/, /api/v1/me/: what they carry are keys and settings, not data). A line holds
the token the request came with, as the database itself does: the folder is the server's own (made
readable by its account only). A request that cannot be kept is refused (503), so that its sender
tries again later and nothing is taken in without its copy.

`REPLAYED` is what may be sent a second time without harm: what the sync program uploads, each of
which says of itself what it is (an event's id, a row's place in its log, a screenshot's id) and
replaces what was sent before. The other requests are kept for the record and never sent again by
`replay`: most make something new each time they are asked.
"""
import base64
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone

log = logging.getLogger("adventure-hub.spool")

WRITES = {"POST", "PUT", "PATCH", "DELETE"}
NOT_KEPT = ("/api/v1/admin/", "/api/v1/me/",
            "/api/v1/client/ui-backups/")         # UI 設定備份: megabytes each, kept as files, and still on the computer
REPLAY_MARK = "x-ah-replay"                  # a request sent by `replay`: not kept a second time

# (method, the path as a pattern): safe to send again, in the order they came.
REPLAYED = [
    ("POST", r"/api/v1/events/batch"),                          # an event is kept once, by its id
    ("POST", r"/api/v1/combat/hits"),                           # a row replaces the one at the same place of its log
    ("PUT", r"/api/v1/characters/[^/]+/snapshot"),              # the newest save wins, whenever it arrives
    ("PUT", r"/api/v1/maps/[^/]+/image"),
    ("PUT", r"/api/v1/screenshots/[^/]+"),                      # by the screenshot's id; its star stays
    ("PUT", r"/api/v1/screenshots/[^/]+/thumb"),
    ("DELETE", r"/api/v1/screenshots/[^/]+"),
    ("PUT", r"/api/v1/sync-settings"),
    ("PUT", r"/api/v1/client/addons"),                          # one computer's addons as they are, in place of what it told before
]


def kept(method: str, path: str) -> bool:
    return method in WRITES and path.startswith("/api/v1/") and not path.startswith(NOT_KEPT)


def replayed(method: str, path: str) -> bool:
    return any(method == m and re.fullmatch(p, path) for m, p in REPLAYED)


def shape(method: str, path: str) -> str:
    """A request's kind, for counting: its path with the names of single things taken out."""
    for m, p in REPLAYED:
        if method == m and re.fullmatch(p, path):
            return f"{method} " + p.replace("[^/]+", "{…}")
    head, rest = path[:len("/api/v1")], path[len("/api/v1"):]
    return f"{method} {head}" + re.sub(r"/[^/]*\d[^/]*", "/{…}", rest)


def line_of(method: str, path: str, query: str, headers: dict, body: bytes, at: datetime = None) -> dict:
    """One request as it is kept. The body as text where it is text (JSON), else in base64 (a picture)."""
    line = {"at": (at or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "method": method, "path": path, "query": query,
            "headers": {k: headers[k] for k in ("authorization", "content-type", "content-encoding") if headers.get(k)}}
    try:
        if headers.get("content-encoding"):
            raise ValueError("compressed: kept as it came")
        line["body"] = body.decode("utf-8")
    except ValueError:
        line["body_b64"] = base64.b64encode(body).decode("ascii")
    return line


def body_of(line: dict) -> bytes:
    return base64.b64decode(line["body_b64"]) if "body_b64" in line else line.get("body", "").encode("utf-8")


def files(folder: str) -> list:
    """The folder's files, oldest day first."""
    return sorted(os.path.join(folder, name) for name in os.listdir(folder) if re.fullmatch(r"uploads-\d{8}\.jsonl", name))


def lines(folder: str):
    """Every request kept in the folder, in the order they came: (file, line number, the line)."""
    for path in files(folder):
        with open(path, encoding="utf-8") as f:
            for n, text in enumerate(f, 1):
                if text.strip():
                    yield path, n, json.loads(text)


class Spool:
    """The ASGI layer that keeps each writing request before the server sees it."""

    def __init__(self, app, folder: str):
        self.app = app
        self.folder = folder
        self.lock = threading.Lock()
        os.makedirs(folder, mode=0o700, exist_ok=True)

    def write(self, line: dict) -> None:
        path = os.path.join(self.folder, f"uploads-{line['at'][:10].replace('-', '')}.jsonl")
        text = (json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self.lock:
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, text)
                os.fsync(fd)                      # on the disk before the request is answered
            finally:
                os.close(fd)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not kept(scope["method"], scope["path"]):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if headers.get(REPLAY_MARK):
            return await self.app(scope, receive, send)
        body, more = [], True
        while more:
            message = await receive()
            if message["type"] != "http.request":     # the sender went away before it had sent all of it
                return
            body.append(message.get("body", b""))
            more = message.get("more_body", False)
        body = b"".join(body)
        try:
            self.write(line_of(scope["method"], scope["path"], scope.get("query_string", b"").decode("latin-1"), headers, body))
        except Exception:
            log.exception("a request could not be kept in %s: refused, to be sent again", self.folder)
            answer = b'{"detail":"the server cannot keep what it is sent just now; try again later"}'
            await send({"type": "http.response.start", "status": 503,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(answer)).encode())]})
            await send({"type": "http.response.body", "body": answer})
            return
        given = False

        async def again():
            nonlocal given
            if not given:
                given = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()
        await self.app(scope, again, send)
