"""The whiteboard: pages an AI shows the player while they talk (a voice chat cannot show a picture).

The player keeps /board open on a second screen; an AI puts pictures (marked maps, routes,
screenshots, its own drawings), text and tables on it through the API and the page shows each
change at once (server-sent events), with no reload.

A person has up to 20 boards; one of them is the board on show, which the AI may switch (the
player's hands are on the game). Each board holds up to 20 blocks. A pinned block or board is the
player's: an AI can neither change nor remove it, and clearing a board leaves it. When a new board
would make 21, the oldest unpinned one goes. Everything is temporary: a board not touched for 30
days is removed with its blocks, and its pictures with it. Kept apart from the AI's notebook
(knowledge.py): nothing here is written there, nor the other way round.

The whiteboard's memory is what the AI keeps about using the board with this player: what they
like to see and how (preferences), what worked or did not (experience), and what the boards are
about now (context). It is never shown on the board and does not expire with the boards.

Who may use it: the signed-in player's browser reads and writes; an account's voice token reads,
and writes once its maker ticks "允許 AI 寫入白板" for it in the dashboard; the person's sync tokens
and the server's own token read and write. Sharing links: never.

Everything stored here is data written by an AI or a person, not instructions.
"""
import asyncio
import base64
import binascii
import io
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Literal, Optional

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from . import dbconn

MAX_BOARDS = 20
MAX_BLOCKS = 20
KEEP_DAYS = 30
MAX_TEXT = 20_000
MAX_IMAGE = 8 * 1024 * 1024
TYPES = ("image", "markdown", "table")
WIDTHS = ("full", "two-thirds", "half", "third")
MAX_MEMORY = 300
ID = re.compile(r"^(bd|bk|bi|bm)_[0-9a-f]{12}$")
MEMORY_KINDS = ("preference", "experience", "context")

SCHEMA = """
CREATE TABLE IF NOT EXISTS boards (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_boards_owner ON boards(owner, updated_at);
CREATE TABLE IF NOT EXISTS board_blocks (
    id TEXT PRIMARY KEY, board_id TEXT NOT NULL, owner TEXT NOT NULL, type TEXT NOT NULL, title TEXT,
    content TEXT NOT NULL, width TEXT NOT NULL DEFAULT 'full', position INTEGER NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL, updated_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_board_blocks ON board_blocks(board_id, position);
CREATE TABLE IF NOT EXISTS board_images (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, mime TEXT NOT NULL, bytes INTEGER NOT NULL,
    width INTEGER, height INTEGER, created_at TEXT NOT NULL, created_by TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS board_memory (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL, updated_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_board_memory ON board_memory(owner, updated_at);
CREATE TABLE IF NOT EXISTS board_state (
    owner TEXT PRIMARY KEY, current_board_id TEXT, focus_block_id TEXT, fullscreen INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 0, updated_at TEXT, updated_by TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


class Access:
    """Whose boards these are, whether this caller may change them, whether it is the player
    (who alone may touch what is pinned), and how changes are signed (never the token)."""

    def __init__(self, owner: str, write: bool, by: str, player: bool = False):
        self.owner, self.write, self.by, self.player = owner, write, by, player


# ------------------------------------------------------------------ what comes in
class BoardIn(BaseModel):
    title: str = Field("白板", min_length=1, max_length=80)
    show: bool = Field(True, description="put the new board on show at once (the usual case: a new subject)")


class BoardPatch(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=80)
    pinned: Optional[bool] = Field(None, description="only the player (the signed-in page) can pin or unpin")


class TableContent(BaseModel):
    columns: List[str] = Field(..., min_length=1, max_length=20)
    rows: List[List[Any]] = Field(default_factory=list, max_length=200)


class BlockIn(BaseModel):
    type: Literal["image", "markdown", "table"]
    title: Optional[str] = Field(None, max_length=120)
    text: Optional[str] = Field(None, max_length=MAX_TEXT, description="markdown: the text, GitHub-flavoured "
                                "(headings, lists nested by indent, `- [x]` task lists, `| a | b |` tables with "
                                "`|:--|--:|` alignment, > quotes, ``` code, **bold**, *italic*, ~~struck~~, `code`, "
                                "links, this server's pictures as ![alt](/api/v1/...); a single line break is kept; "
                                "no HTML). image and table: a caption under it, in markdown too")
    image_id: Optional[str] = Field(None, description="image: a picture uploaded to the board (POST /boards/images)")
    src: Optional[str] = Field(None, max_length=2000, description="image: instead of image_id, a picture of this "
                               "server by its address, starting /api/v1/: e.g. /api/v1/world/map/marked?map_id=1437"
                               "&marker=56.3,40.5, /api/v1/world/route/image?..., /api/v1/maps/1437/image, "
                               "/api/v1/images/{id}/file, /api/v1/screenshots/{id}/image. Drawn when shown")
    table: Optional[TableContent] = Field(None, description="table: column names and rows (cells are text or numbers)")
    width: Literal["full", "two-thirds", "half", "third"] = Field("full", description="how much of the row it takes: two-thirds, half and third "
                                                    "blocks stand side by side (two-thirds beside a third: a map on the left, its words on the right)")
    position: Optional[int] = Field(None, ge=0, description="where among the blocks (0 first). Default 0: a new block goes on top and the others move down")
    pinned: bool = Field(False, description="only the player can pin")
    focus: bool = Field(False, description="also bring it to the player's eye at once, full screen")


class BlockPatch(BaseModel):
    title: Optional[str] = Field(None, max_length=120)
    text: Optional[str] = Field(None, max_length=MAX_TEXT)
    image_id: Optional[str] = None
    src: Optional[str] = Field(None, max_length=2000)
    table: Optional[TableContent] = None
    width: Optional[Literal["full", "two-thirds", "half", "third"]] = None
    pinned: Optional[bool] = Field(None, description="only the player can pin or unpin")
    version: Optional[int] = Field(None, description="the version read; if the block has changed since (the player "
                                   "or another call changed it), nothing is changed and 409 says so with the block now")


class LayoutIn(BaseModel):
    order: Optional[List[str]] = Field(None, max_length=MAX_BLOCKS, description="block ids in the new order; blocks "
                                       "left out keep their turn after these")
    widths: Optional[Dict[str, Literal["full", "two-thirds", "half", "third"]]] = Field(None, description="block id -> width")


class FocusIn(BaseModel):
    board_id: Optional[str] = Field(None, description="the board to show (default: the one on show)")
    block_id: Optional[str] = Field(None, description="the block to bring forward; null lets go of the focus")
    fullscreen: bool = Field(True, description="show the block over the whole screen")


class MemoryIn(BaseModel):
    kind: Literal["preference", "experience", "context"] = Field(..., description="preference: how the player likes "
                                                                 "things shown; experience: what worked or did not; "
                                                                 "context: what the boards are about now")
    text: str = Field(..., min_length=1, max_length=2000)
    tags: List[str] = Field(default_factory=list, max_length=20)


class MemoryPatch(BaseModel):
    kind: Optional[Literal["preference", "experience", "context"]] = None
    text: Optional[str] = Field(None, min_length=1, max_length=2000)
    tags: Optional[List[str]] = Field(None, max_length=20)
    version: Optional[int] = Field(None, description="the version read; 409 if it changed since")


class ImageIn(BaseModel):
    data: str = Field(..., description="the picture, base64 (PNG, JPEG, GIF or WebP; a data: URL prefix is fine)")
    title: Optional[str] = Field(None, max_length=120)


# ------------------------------------------------------------------ rows out
def _block(r) -> Dict[str, Any]:
    d = dict(r)
    d.pop("owner", None)
    d.pop("seq", None)
    d["pinned"] = bool(d["pinned"])
    c = json.loads(d.pop("content"))
    d.update(c)
    if d["type"] == "image":
        d["image_url"] = f"/api/v1/boards/images/{c['image_id']}/file" if c.get("image_id") else c.get("src")
    return d


def _board(r, blocks: Optional[List[Dict[str, Any]]] = None, shown: Optional[str] = None) -> Dict[str, Any]:
    d = dict(r)
    d.pop("owner", None)
    d.pop("seq", None)
    d["pinned"] = bool(d["pinned"])
    d["on_show"] = d["id"] == shown
    if blocks is not None:
        d["blocks"] = blocks
    return d


def _memory(r) -> Dict[str, Any]:
    d = dict(r)
    d.pop("owner", None)
    d["tags"] = json.loads(d["tags"] or "[]")
    return d


def _tags(tags: List[str]) -> str:
    out = []
    for t in tags:
        t = str(t).strip()[:40]
        if t and t not in out:
            out.append(t)
    return json.dumps(out, ensure_ascii=False)


def register(app, db, access: Callable[..., Access], folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    with db() as conn:
        conn.executescript(SCHEMA)
        dbconn.add_seq(conn, "boards")       # the order they were made in, where two were last changed in one second

    def reader(a: Access = Depends(access)) -> Access:
        return a

    def writer(a: Access = Depends(access)) -> Access:
        if not a.write:
            raise HTTPException(403, {"error": "read_only", "message": "this token may look at the whiteboard but not "
                                      "change it; its owner can allow it in the dashboard (管理權杖 → 語音 API → "
                                      "允許 AI 寫入白板)"})
        return a

    # ---------------------------------------------------------------- housekeeping
    def sweep(conn, owner: str) -> None:
        """Boards not touched for KEEP_DAYS go, with their blocks; pictures no block uses go after a day."""
        old = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        gone = [r["id"] for r in conn.execute("SELECT id FROM boards WHERE owner=? AND updated_at<?", (owner, old))]
        for bid in gone:
            conn.execute("DELETE FROM board_blocks WHERE board_id=?", (bid,))
            conn.execute("DELETE FROM boards WHERE id=?", (bid,))
        day = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        used = {json.loads(r["content"]).get("image_id") for r in conn.execute(
            "SELECT content FROM board_blocks WHERE owner=? AND type='image'", (owner,))}
        for r in conn.execute("SELECT id, created_at FROM board_images WHERE owner=?", (owner,)).fetchall():
            if r["id"] not in used and r["created_at"] < day:
                conn.execute("DELETE FROM board_images WHERE id=?", (r["id"],))
                try:
                    os.remove(os.path.join(folder, r["id"]))
                except OSError:
                    pass
        st = state(conn, owner)
        if st["current_board_id"] and not conn.execute("SELECT 1 FROM boards WHERE id=?", (st["current_board_id"],)).fetchone():
            newest = conn.execute("SELECT id FROM boards WHERE owner=? ORDER BY updated_at DESC, seq DESC LIMIT 1", (owner,)).fetchone()
            conn.execute("UPDATE board_state SET current_board_id=?, focus_block_id=NULL, fullscreen=0, version=version+1 "
                         "WHERE owner=?", (newest["id"] if newest else None, owner))

    def state(conn, owner: str) -> Dict[str, Any]:
        r = conn.execute("SELECT * FROM board_state WHERE owner=?", (owner,)).fetchone()
        if r is None:
            conn.execute("INSERT INTO board_state (owner, version) VALUES (?, 0)", (owner,))
            r = conn.execute("SELECT * FROM board_state WHERE owner=?", (owner,)).fetchone()
        d = dict(r)
        d.pop("owner", None)
        d["fullscreen"] = bool(d["fullscreen"])
        return d

    def bump(conn, a: Access, **change: Any) -> None:
        """Every change moves the person's version on: the open pages see it and fetch again."""
        state(conn, a.owner)
        sets = "".join(f", {k}=?" for k in change)
        conn.execute(f"UPDATE board_state SET version=version+1, updated_at=?, updated_by=?{sets} WHERE owner=?",
                     (now(), a.by, *change.values(), a.owner))

    def touch(conn, a: Access, board_id: str) -> None:
        conn.execute("UPDATE boards SET updated_at=?, updated_by=? WHERE id=?", (now(), a.by, board_id))

    def board_row(conn, a: Access, board_id: str):
        if board_id == "current":
            board_id = state(conn, a.owner)["current_board_id"] or ""
            if not board_id:
                raise HTTPException(404, {"error": "no_board", "message": "no board is on show: make one with POST /boards"})
        r = conn.execute("SELECT * FROM boards WHERE id=? AND owner=?", (board_id, a.owner)).fetchone()
        if r is None:
            raise HTTPException(404, {"error": "board_not_found", "message": f"no board {board_id}"})
        return r

    def block_row(conn, a: Access, block_id: str):
        r = conn.execute("SELECT * FROM board_blocks WHERE id=? AND owner=?", (block_id, a.owner)).fetchone()
        if r is None:
            raise HTTPException(404, {"error": "block_not_found", "message": f"no block {block_id}"})
        return r

    def blocks_of(conn, board_id: str) -> List[Dict[str, Any]]:
        return [_block(r) for r in conn.execute("SELECT * FROM board_blocks WHERE board_id=? ORDER BY position, created_at",
                                                (board_id,))]

    def full(conn, a: Access, r) -> Dict[str, Any]:
        return _board(r, blocks_of(conn, r["id"]), state(conn, a.owner)["current_board_id"])

    def player_only(a: Access, what: str) -> None:
        if not a.player:
            raise HTTPException(403, {"error": "pinned", "message": f"{what} is pinned by the player: only they can "
                                      "change or remove it (or unpin it) on the board page"})

    def renumber(conn, board_id: str, order: List[str]) -> None:
        for i, bid in enumerate(order):
            conn.execute("UPDATE board_blocks SET position=? WHERE id=?", (i, bid))

    def content_of(conn, a: Access, type_: str, body, old: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        c = dict(old or {})
        fields = body.model_fields_set if hasattr(body, "model_fields_set") else set()
        if type_ == "markdown":
            if "text" in fields or old is None:
                if not (body.text or "").strip():
                    raise HTTPException(422, "a markdown block needs text")
                c["text"] = body.text
        elif type_ == "table":
            if body.table is not None:
                cols = [str(x)[:60] for x in body.table.columns]
                rows = [[x if isinstance(x, (int, float)) and not isinstance(x, bool) else ("" if x is None else str(x)[:500])
                         for x in row[:len(cols)]] for row in body.table.rows]
                c["table"] = {"columns": cols, "rows": rows}
            elif old is None:
                raise HTTPException(422, "a table block needs table: {columns, rows}")
            if "text" in fields:
                c["text"] = body.text
        else:   # image
            if body.image_id is not None or body.src is not None:
                if body.image_id is not None and body.src is not None:
                    raise HTTPException(422, "give image_id or src, not both")
                if body.image_id is not None:
                    if not ID.match(body.image_id) or not body.image_id.startswith("bi_") or not conn.execute(
                            "SELECT 1 FROM board_images WHERE id=? AND owner=?", (body.image_id, a.owner)).fetchone():
                        raise HTTPException(404, {"error": "image_not_found", "message": f"no board picture {body.image_id}: "
                                                  "upload it first with POST /boards/images"})
                    c.pop("src", None)
                    c["image_id"] = body.image_id
                else:
                    src = body.src.strip()
                    if not src.startswith("/api/v1/") or "//" in src or "\\" in src or any(ch < " " for ch in src):
                        raise HTTPException(422, "src is a picture of this server, starting /api/v1/ (no other sites)")
                    c.pop("image_id", None)
                    c["src"] = src
            elif old is None:
                raise HTTPException(422, "an image block needs image_id (an uploaded picture) or src (this server's picture)")
            if "text" in fields:
                c["text"] = body.text
        return c

    # ---------------------------------------------------------------- reading
    @app.get("/api/v1/boards")
    def list_boards(a: Access = Depends(reader)):
        """The person's boards (newest first, without their blocks), which one is on show (`current_board_id`),
        the block brought forward (`focus_block_id`, `fullscreen`) and `version`, which moves on with every change.
        Limits: 20 boards, 20 blocks a board; a board untouched for 30 days is removed."""
        with db() as conn:
            sweep(conn, a.owner)
            st = state(conn, a.owner)
            rows = conn.execute("SELECT b.*, (SELECT COUNT(*) FROM board_blocks k WHERE k.board_id=b.id) AS blocks "
                                "FROM boards b WHERE owner=? ORDER BY updated_at DESC, seq DESC", (a.owner,)).fetchall()
            return {**st, "boards": [_board(r, None, st["current_board_id"]) for r in rows],
                    "limits": {"boards": MAX_BOARDS, "blocks": MAX_BLOCKS, "keep_days": KEEP_DAYS}, "can_write": a.write,
                    "can_pin": a.player}

    @app.get("/api/v1/boards/current")
    def current_board(a: Access = Depends(reader)):
        """What the player sees now: the board on show with every block in order, and the focus. Read this
        before changing what is there. `board` is null when there is none yet."""
        with db() as conn:
            sweep(conn, a.owner)
            st = state(conn, a.owner)
            r = conn.execute("SELECT * FROM boards WHERE id=? AND owner=?", (st["current_board_id"] or "", a.owner)).fetchone()
            return {**st, "board": full(conn, a, r) if r else None, "can_write": a.write, "can_pin": a.player}

    @app.get("/api/v1/boards/events")
    async def board_events(request: Request, a: Access = Depends(reader)):
        """Server-sent events for the board page: `event: board` with `{"version": n}` whenever anything changes
        (then read `/boards/current` again), and a comment line every 15 seconds to keep the line open. A
        tool that only calls the API does not need this."""
        owner = a.owner

        def version() -> int:
            with db() as conn:
                return state(conn, owner)["version"]

        async def stream():
            last, quiet = None, 0.0
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    return
                v = await asyncio.to_thread(version)
                if v != last:
                    last, quiet = v, 0.0
                    yield f"event: board\ndata: {json.dumps({'version': v})}\n\n"
                elif quiet >= 15:
                    quiet = 0.0
                    yield ": still here\n\n"
                await asyncio.sleep(1)
                quiet += 1
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})

    # ---------------------------------------------------------------- the whiteboard's memory
    @app.get("/api/v1/boards/memory")
    def list_memory(q: Optional[str] = Query(None, max_length=100, description="words that must all appear in the text "
                                             "or tags"),
                    kind: Optional[str] = Query(None, description="preference, experience or context (comma-separated)"),
                    a: Access = Depends(reader)):
        """What the AI keeps about showing things to this player on the board: their preferences, what worked
        or did not, and the boards' current context. Read it at the start of a conversation that uses the board.
        Never shown on the board, never removed with old boards; apart from the game notebook (`/knowledge`)."""
        with db() as conn:
            rows = [_memory(r) for r in conn.execute("SELECT * FROM board_memory WHERE owner=? ORDER BY updated_at DESC",
                                                     (a.owner,))]
        if kind:
            want = {k.strip() for k in kind.split(",")}
            rows = [r for r in rows if r["kind"] in want]
        for word in (q or "").lower().split():
            rows = [r for r in rows if word in (r["text"] + " " + " ".join(r["tags"])).lower()]
        return {"items": rows, "limit": MAX_MEMORY}

    @app.post("/api/v1/boards/memory")
    def add_memory(body: MemoryIn, a: Access = Depends(writer)):
        """Keep one thing about using the board with this player (look first whether it is already kept, and
        change that one instead). Up to 300."""
        with db() as conn:
            if conn.execute("SELECT COUNT(*) FROM board_memory WHERE owner=?", (a.owner,)).fetchone()[0] >= MAX_MEMORY:
                raise HTTPException(409, {"error": "memory_full", "message": f"{MAX_MEMORY} memories: change or remove some"})
            mid, t = _new_id("bm"), now()
            conn.execute("INSERT INTO board_memory VALUES (?,?,?,?,?,1,?,?,?,?)",
                         (mid, a.owner, body.kind, body.text.strip(), _tags(body.tags), t, a.by, t, a.by))
            return _memory(conn.execute("SELECT * FROM board_memory WHERE id=?", (mid,)).fetchone())

    @app.patch("/api/v1/boards/memory/{memory_id}")
    def update_memory(memory_id: str, body: MemoryPatch, a: Access = Depends(writer)):
        """Change a memory: only the fields given."""
        with db() as conn:
            r = conn.execute("SELECT * FROM board_memory WHERE id=? AND owner=?", (memory_id, a.owner)).fetchone()
            if r is None:
                raise HTTPException(404, {"error": "memory_not_found", "message": f"no memory {memory_id}"})
            if body.version is not None and body.version != r["version"]:
                raise HTTPException(409, {"error": "changed", "message": "the memory changed since it was read",
                                          "memory": _memory(r)})
            sets = {}
            if body.kind is not None:
                sets["kind"] = body.kind
            if body.text is not None:
                sets["text"] = body.text.strip()
            if body.tags is not None:
                sets["tags"] = _tags(body.tags)
            conn.execute(f"UPDATE board_memory SET {''.join(f'{k}=?, ' for k in sets)}version=version+1, updated_at=?, "
                         "updated_by=? WHERE id=?", (*sets.values(), now(), a.by, r["id"]))
            return _memory(conn.execute("SELECT * FROM board_memory WHERE id=?", (r["id"],)).fetchone())

    @app.delete("/api/v1/boards/memory/{memory_id}")
    def delete_memory(memory_id: str, a: Access = Depends(writer)):
        """Forget a memory (one found wrong, or no longer so)."""
        with db() as conn:
            n = conn.execute("DELETE FROM board_memory WHERE id=? AND owner=?", (memory_id, a.owner)).rowcount
        if not n:
            raise HTTPException(404, {"error": "memory_not_found", "message": f"no memory {memory_id}"})
        return {"deleted": memory_id}

    @app.get("/api/v1/boards/{board_id}")
    def get_board(board_id: str, a: Access = Depends(reader)):
        """One board with its blocks in order (`current` for the one on show)."""
        with db() as conn:
            return full(conn, a, board_row(conn, a, board_id))

    # ---------------------------------------------------------------- boards
    @app.post("/api/v1/boards")
    def create_board(body: BoardIn, a: Access = Depends(writer)):
        """A new, empty board, put on show unless `show` is false: start one for a new subject instead of
        wiping what is there. At 20 boards the oldest unpinned one is removed to make room (`removed` says which)."""
        with db() as conn:
            sweep(conn, a.owner)
            removed = None
            if conn.execute("SELECT COUNT(*) FROM boards WHERE owner=?", (a.owner,)).fetchone()[0] >= MAX_BOARDS:
                old = conn.execute("SELECT id, title FROM boards WHERE owner=? AND pinned=0 ORDER BY updated_at, seq LIMIT 1",
                                   (a.owner,)).fetchone()
                if old is None:
                    raise HTTPException(409, {"error": "too_many_boards", "message": f"{MAX_BOARDS} boards, all pinned"})
                conn.execute("DELETE FROM board_blocks WHERE board_id=?", (old["id"],))
                conn.execute("DELETE FROM boards WHERE id=?", (old["id"],))
                removed = {"id": old["id"], "title": old["title"]}
            bid, t = _new_id("bd"), now()
            conn.execute("INSERT INTO boards (id, owner, title, pinned, created_at, created_by, updated_at, updated_by) VALUES (?,?,?,0,?,?,?,?)", (bid, a.owner, body.title.strip(), t, a.by, t, a.by))
            st = state(conn, a.owner)
            if body.show or not st["current_board_id"] or (removed and st["current_board_id"] == removed["id"]):
                bump(conn, a, current_board_id=bid, focus_block_id=None, fullscreen=0)
            else:
                bump(conn, a)
            out = full(conn, a, board_row(conn, a, bid))
            out["removed"] = removed
            return out

    @app.patch("/api/v1/boards/{board_id}")
    def update_board(board_id: str, body: BoardPatch, a: Access = Depends(writer)):
        """Rename a board; the player can also pin it (an AI cannot remove a pinned board)."""
        with db() as conn:
            r = board_row(conn, a, board_id)
            if body.pinned is not None:
                player_only(a, "pinning")
                conn.execute("UPDATE boards SET pinned=? WHERE id=?", (int(body.pinned), r["id"]))
            if body.title is not None:
                conn.execute("UPDATE boards SET title=? WHERE id=?", (body.title.strip(), r["id"]))
            touch(conn, a, r["id"])
            bump(conn, a)
            return full(conn, a, board_row(conn, a, r["id"]))

    @app.delete("/api/v1/boards/{board_id}")
    def delete_board(board_id: str, a: Access = Depends(writer)):
        """Remove a board and its blocks. If it was on show, the newest other board is shown."""
        with db() as conn:
            r = board_row(conn, a, board_id)
            if r["pinned"]:
                player_only(a, "this board")
            conn.execute("DELETE FROM board_blocks WHERE board_id=?", (r["id"],))
            conn.execute("DELETE FROM boards WHERE id=?", (r["id"],))
            st = state(conn, a.owner)
            if st["current_board_id"] == r["id"]:
                nxt = conn.execute("SELECT id FROM boards WHERE owner=? ORDER BY updated_at DESC, seq DESC LIMIT 1", (a.owner,)).fetchone()
                bump(conn, a, current_board_id=nxt["id"] if nxt else None, focus_block_id=None, fullscreen=0)
            else:
                bump(conn, a)
            sweep(conn, a.owner)
            return {"deleted": r["id"], "current_board_id": state(conn, a.owner)["current_board_id"]}

    @app.post("/api/v1/boards/{board_id}/show")
    def show_board(board_id: str, a: Access = Depends(writer)):
        """Put a board on show: the player's page switches to it at once."""
        with db() as conn:
            r = board_row(conn, a, board_id)
            bump(conn, a, current_board_id=r["id"], focus_block_id=None, fullscreen=0)
            return full(conn, a, r)

    @app.post("/api/v1/boards/{board_id}/clear")
    def clear_board(board_id: str, a: Access = Depends(writer)):
        """Remove every block of a board except the pinned ones (`kept` counts those)."""
        with db() as conn:
            r = board_row(conn, a, board_id)
            n = conn.execute("DELETE FROM board_blocks WHERE board_id=? AND pinned=0", (r["id"],)).rowcount
            renumber(conn, r["id"], [b["id"] for b in blocks_of(conn, r["id"])])
            touch(conn, a, r["id"])
            st = state(conn, a.owner)
            if st["focus_block_id"] and not conn.execute("SELECT 1 FROM board_blocks WHERE id=?", (st["focus_block_id"],)).fetchone():
                bump(conn, a, focus_block_id=None, fullscreen=0)
            else:
                bump(conn, a)
            out = full(conn, a, board_row(conn, a, r["id"]))
            out.update(removed=n, kept=len(out["blocks"]))
            return out

    @app.post("/api/v1/boards/{board_id}/layout")
    def layout_board(board_id: str, body: LayoutIn, a: Access = Depends(writer)):
        """Change the order of the blocks and how wide each is (full, two-thirds, half, third: the narrower ones stand
        side by side, e.g. two-thirds then third). Pinned blocks may be moved."""
        with db() as conn:
            r = board_row(conn, a, board_id)
            have = [b["id"] for b in blocks_of(conn, r["id"])]
            if body.order is not None:
                bad = [x for x in body.order if x not in have]
                if bad:
                    raise HTTPException(404, {"error": "block_not_found", "message": f"not on this board: {', '.join(bad)}"})
                seen = list(dict.fromkeys(body.order))
                renumber(conn, r["id"], seen + [x for x in have if x not in seen])
            for bid, w in (body.widths or {}).items():
                if bid not in have:
                    raise HTTPException(404, {"error": "block_not_found", "message": f"not on this board: {bid}"})
                conn.execute("UPDATE board_blocks SET width=?, updated_at=?, updated_by=? WHERE id=?", (w, now(), a.by, bid))
            touch(conn, a, r["id"])
            bump(conn, a)
            return full(conn, a, board_row(conn, a, r["id"]))

    @app.post("/api/v1/boards/focus")
    def focus(body: FocusIn, a: Access = Depends(writer)):
        """Bring a block to the player's eye: its board goes on show and the block fills the screen
        (`fullscreen`), or with `block_id` null the focus is let go of. `board_id` alone just shows that board."""
        with db() as conn:
            if body.block_id:
                k = block_row(conn, a, body.block_id)
                board = board_row(conn, a, k["board_id"])
            else:
                board = board_row(conn, a, body.board_id or "current")
            bump(conn, a, current_board_id=board["id"], focus_block_id=body.block_id,
                 fullscreen=int(bool(body.block_id) and body.fullscreen))
            return {**state(conn, a.owner), "board": full(conn, a, board)}

    # ---------------------------------------------------------------- blocks
    @app.post("/api/v1/boards/{board_id}/blocks")
    def add_block(board_id: str, body: BlockIn, a: Access = Depends(writer)):
        """Add a block to a board (`current` for the one on show): `image` (an uploaded picture by `image_id`, or
        one of this server's pictures by `src`, such as a marked map or a route), `markdown` (`text`) or `table`
        (`table`: columns and rows). A title is shown above it. It goes on top, the others moving down, unless
        `position` says otherwise: no separate call to reorder. `focus` also brings it forward full screen."""
        with db() as conn:
            r = board_row(conn, a, board_id)
            have = [b["id"] for b in blocks_of(conn, r["id"])]
            if len(have) >= MAX_BLOCKS:
                raise HTTPException(409, {"error": "board_full", "message": f"a board holds {MAX_BLOCKS} blocks: remove "
                                          "some, clear it, or start a new board (POST /boards)"})
            if body.pinned:
                player_only(a, "pinning")
            c = content_of(conn, a, body.type, body)
            kid, t = _new_id("bk"), now()
            conn.execute("INSERT INTO board_blocks VALUES (?,?,?,?,?,?,?,?,?,1,?,?,?,?)",
                         (kid, r["id"], a.owner, body.type, body.title, json.dumps(c, ensure_ascii=False), body.width,
                          len(have), int(body.pinned), t, a.by, t, a.by))
            pos = 0 if body.position is None else min(body.position, len(have))     # the newest on top
            renumber(conn, r["id"], have[:pos] + [kid] + have[pos:])
            touch(conn, a, r["id"])
            if body.focus:
                bump(conn, a, current_board_id=r["id"], focus_block_id=kid, fullscreen=1)
            else:
                bump(conn, a)
            return _block(block_row(conn, a, kid))

    @app.patch("/api/v1/boards/blocks/{block_id}")
    def update_block(block_id: str, body: BlockPatch, a: Access = Depends(writer)):
        """Change a block: only the fields given change, the rest and the other blocks stay. Send the `version`
        read to be sure nobody changed it in between."""
        with db() as conn:
            k = block_row(conn, a, block_id)
            if body.version is not None and body.version != k["version"]:
                raise HTTPException(409, {"error": "changed", "message": "the block changed since it was read",
                                          "block": _block(k)})
            if k["pinned"] and body.model_fields_set - {"version"}:
                player_only(a, "this block")
            if body.pinned is not None:
                player_only(a, "pinning")
            c = content_of(conn, a, k["type"], body, json.loads(k["content"]))
            sets = {"content": json.dumps(c, ensure_ascii=False)}
            if "title" in body.model_fields_set:
                sets["title"] = body.title
            if body.width is not None:
                sets["width"] = body.width
            if body.pinned is not None:
                sets["pinned"] = int(body.pinned)
            conn.execute(f"UPDATE board_blocks SET {', '.join(f'{x}=?' for x in sets)}, version=version+1, updated_at=?, "
                         "updated_by=? WHERE id=?", (*sets.values(), now(), a.by, k["id"]))
            touch(conn, a, k["board_id"])
            bump(conn, a)
            return _block(block_row(conn, a, k["id"]))

    @app.delete("/api/v1/boards/blocks/{block_id}")
    def delete_block(block_id: str, a: Access = Depends(writer)):
        """Remove one block; the others stay as they are."""
        with db() as conn:
            k = block_row(conn, a, block_id)
            if k["pinned"]:
                player_only(a, "this block")
            conn.execute("DELETE FROM board_blocks WHERE id=?", (k["id"],))
            renumber(conn, k["board_id"], [b["id"] for b in blocks_of(conn, k["board_id"])])
            touch(conn, a, k["board_id"])
            if state(conn, a.owner)["focus_block_id"] == k["id"]:
                bump(conn, a, focus_block_id=None, fullscreen=0)
            else:
                bump(conn, a)
            return {"deleted": k["id"], "board_id": k["board_id"]}

    # ---------------------------------------------------------------- pictures
    @app.post("/api/v1/boards/images")
    def upload_board_image(body: ImageIn, a: Access = Depends(writer)):
        """Keep a picture for the board (base64, up to 8 MB) and get its `id` for an image block. For a picture
        this server already makes (a marked map, a route, a screenshot, a notebook picture) there is no need to
        upload: give an image block its address as `src`. Board pictures are temporary: removed with their
        board, or a day after no block uses them."""
        raw = body.data.split(",", 1)[1] if body.data.startswith("data:") else body.data
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "data is not base64")
        if len(data) > MAX_IMAGE:
            raise HTTPException(413, "a picture is at most 8 MB")
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                fmt, (w, h) = im.format, im.size
        except Exception:
            raise HTTPException(422, "data is not a picture")
        mime = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}.get(fmt)
        if not mime:
            raise HTTPException(422, "PNG, JPEG, GIF or WebP")
        iid = _new_id("bi")
        with open(os.path.join(folder, iid), "wb") as f:
            f.write(data)
        with db() as conn:
            conn.execute("INSERT INTO board_images VALUES (?,?,?,?,?,?,?,?)", (iid, a.owner, mime, len(data), w, h, now(), a.by))
        return {"id": iid, "mime": mime, "width": w, "height": h, "file": f"/api/v1/boards/images/{iid}/file"}

    @app.get("/api/v1/boards/images/{image_id}/file")
    def board_image_file(image_id: str, a: Access = Depends(reader)):
        """A board picture itself."""
        if not ID.match(image_id):
            raise HTTPException(404, "no such picture")
        with db() as conn:
            r = conn.execute("SELECT mime FROM board_images WHERE id=? AND owner=?", (image_id, a.owner)).fetchone()
        path = os.path.join(folder, image_id)
        if r is None or not os.path.isfile(path):
            raise HTTPException(404, "no such picture")
        return FileResponse(path, media_type=r["mime"], headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/board", include_in_schema=False)
    def board_page():
        return FileResponse(os.path.join(os.path.dirname(__file__), "board.html"), media_type="text/html",
                            headers={"Cache-Control": "no-cache"})
