"""Notion: a one-way copy of what the server keeps, for the owner to read and as a backup.

The server is the original. Nothing is ever read back from Notion into the server: a change made
in Notion is written over by the next sync (each part says so where it starts).

Where it goes: under one page the owner names (AH_NOTION_PAGE, its link or its ID), shared with an
integration of theirs (AH_NOTION_TOKEN, in /etc/adventure-hub/notion.env). Under that page, one page
per part (SECTIONS), so later copies of other things get a page of their own beside these:

    說明與同步狀態     what this is, and what the last sync that changed anything did
    世界知識           ├─ 背景知識 (a database: one row per lore note)
    虛擬居民           (kept for later: character cards, their memories)
    虛擬玩家           (kept for later)

What is sent: each lore note (title, kind, day, status, what it is about, its sources, who wrote it,
version, times, its text as the page's body). Not sent: the wiki pages' own text, the player's token
that wrote a note, anyone's personal notebook. A note removed on the server stays in Notion, marked
已移除 (it is a backup).

Slowly: the same Notion holds other people's work, so one request at a time, GAP seconds apart; a
"too many" answer is waited out as Notion asks. Only what changed since the last sync is sent
(notion_sync keeps a hash of what each row was sent as). A sync runs a minute after the server
starts and every EVERY seconds after that, or when the owner asks (POST /api/v1/notion/sync).
"""
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends

VERSION = "2022-06-28"
API = "https://api.notion.com/v1"
GAP = 3.0                      # seconds between two requests
EVERY = 30 * 60                # seconds between two syncs
FIRST = 60                     # seconds after the server starts
CHUNK = 2000                   # Notion's limit for one piece of text
TAIPEI = timezone(timedelta(hours=8))

SCHEMA = """
CREATE TABLE IF NOT EXISTS notion_sync (
    kind TEXT NOT NULL, local_id TEXT NOT NULL, notion_id TEXT NOT NULL, props_hash TEXT, body_hash TEXT,
    synced_at TEXT NOT NULL, PRIMARY KEY (kind, local_id));
CREATE TABLE IF NOT EXISTS notion_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

FOOT = "這裡是伺服器自動同步過來的副本，當作瀏覽介面和備份。伺服器才是正本：在這裡改的內容，下一次同步會被蓋掉；要修改請到伺服器後台。"

# key, title, icon, what its page says when it is made
SECTIONS = [
    ("status", "說明與同步狀態", "📖", None),
    ("world", "世界知識", "📚", ["遊戲世界的知識：首領、副本、區域、陣營、活動。", FOOT]),
    ("residents", "虛擬居民", "🏘️", ["之後放虛擬居民的角色卡和他們的記憶。目前還是空的。"]),
    ("players", "虛擬玩家", "🎮", ["預留位置，之後再做。"]),
]
LORE_DB = "背景知識"
LORE_PROPS = {
    "標題": {"title": {}},
    "狀態": {"select": {"options": [{"name": "已確認", "color": "green"}, {"name": "草稿", "color": "yellow"},
                                     {"name": "已移除", "color": "gray"}]}},
    "種類": {"select": {"options": [{"name": "基本", "color": "blue"}, {"name": "活動", "color": "purple"}]}},
    "日期": {"rich_text": {}},
    "關於": {"multi_select": {}},
    "來源": {"rich_text": {}},
    "寫的人": {"rich_text": {}},
    "版本": {"number": {}},
    "建立時間": {"date": {}},
    "更新時間": {"date": {}},
    "確認時間": {"date": {}},
    "伺服器ID": {"rich_text": {}},
}
LORE_ABOUT = ("伺服器上的背景知識，一則一列。草稿是還沒確認的內容，旁白會把它當成傳聞來講；已確認是對照過來源的。"
              "種類「基本」是不會變的事，「活動」是有日期的事。" + FOOT)


class NotionError(Exception):
    def __init__(self, status: int, code: str = "", message: str = ""):
        super().__init__(f"{status} {code}: {message}".strip())
        self.status, self.code, self.message = status, code, message


def page_id(text: str) -> Optional[str]:
    """The 32-character ID in a page's link or ID, with or without dashes; None when there is none."""
    m = re.findall(r"[0-9a-fA-F]{32}", (text or "").replace("-", ""))
    return m[-1].lower() if m else None


def bare(nid: str) -> str:
    return (nid or "").replace("-", "").lower()


def settings() -> Tuple[str, Optional[str]]:
    return os.environ.get("AH_NOTION_TOKEN", "").strip(), page_id(os.environ.get("AH_NOTION_PAGE", ""))


class Client:
    """Notion's API, one request at a time, at least `gap` seconds apart. `send(method, url, headers, body)`
    gives (status, headers, json); left out, it is httpx."""

    def __init__(self, token: str, gap: float = GAP, send: Optional[Callable] = None,
                 sleep: Callable = time.sleep, clock: Callable = time.monotonic):
        self.token, self.gap, self.sleep, self.clock = token, gap, sleep, clock
        self.send = send or self._httpx
        self.last = None
        self.lock = threading.Lock()
        self.calls = 0

    @staticmethod
    def _httpx(method, url, headers, body):
        import httpx
        r = httpx.request(method, url, headers=headers, json=body, timeout=30)
        try:
            data = r.json()
        except ValueError:
            data = {}
        return r.status_code, r.headers, data

    def __call__(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}", "Notion-Version": VERSION, "Content-Type": "application/json"}
        busy = trouble = 0
        with self.lock:
            while True:
                if self.last is not None:
                    wait = self.gap - (self.clock() - self.last)
                    if wait > 0:
                        self.sleep(wait)
                self.last = self.clock()
                self.calls += 1
                try:
                    status, head, data = self.send(method, API + path, headers, body)
                except Exception as e:               # the network: tried again a little later, then given up
                    trouble += 1
                    if trouble > 3:
                        raise NotionError(0, "network", type(e).__name__)
                    self.sleep(30)
                    continue
                if status == 429 and busy < 6:       # too many: as long as Notion asks
                    busy += 1
                    try:
                        self.sleep(max(1.0, float((head or {}).get("Retry-After", 30))))
                    except (TypeError, ValueError):
                        self.sleep(30)
                    continue
                if status >= 500 and trouble < 3:
                    trouble += 1
                    self.sleep(30)
                    continue
                if status >= 400:
                    raise NotionError(status, (data or {}).get("code", ""), (data or {}).get("message", ""))
                return data or {}


def _text(s: str, link: Optional[str] = None) -> List[dict]:
    s = s or ""
    out = []
    for i in range(0, len(s), CHUNK):
        t = {"content": s[i:i + CHUNK]}
        if link:
            t["link"] = {"url": link}
        out.append({"type": "text", "text": t})
    return out[:100]


def _para(s: str) -> dict:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": _text(s)}}


def _heading(s: str) -> dict:
    return {"object": "block", "type": "heading_2", "heading_2": {"rich_text": _text(s)}}


def _bullet(s: str, link: Optional[str] = None, rest: str = "") -> dict:
    rich = _text(s, link) + (_text(rest) if rest else [])
    return {"object": "block", "type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rich}}


def _hash(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def _date(iso: Optional[str]) -> dict:
    return {"date": {"start": iso} if iso else None}


def _rich(s: str) -> dict:
    return {"rich_text": _text(s or "")}


def _option(name: str) -> str:
    return " ".join(name.replace(",", "，").split())[:100]


class Sync:
    def __init__(self, db: Callable, api: Callable, root: str):
        self.db, self.api, self.root = db, api, bare(root)
        with db() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ state kept on the server
    def get(self, key: str) -> Optional[str]:
        with self.db() as conn:
            r = conn.execute("SELECT value FROM notion_state WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None

    def put(self, key: str, value: str) -> None:
        with self.db() as conn:
            conn.execute("INSERT OR REPLACE INTO notion_state VALUES (?,?)", (key, value))

    # ------------------------------------------------------------------ pages and blocks
    def children(self, block: str) -> List[dict]:
        out, cursor = [], None
        while True:
            q = f"/blocks/{block}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            r = self.api("GET", q)
            out += r.get("results", [])
            if not r.get("has_more"):
                return out
            cursor = r.get("next_cursor")

    def replace_body(self, block: str, blocks: List[dict]) -> None:
        for b in self.children(block):
            if b.get("type") in ("child_page", "child_database"):
                continue                             # never a part's own pages
            try:
                self.api("DELETE", f"/blocks/{b['id']}")
            except NotionError as e:
                if e.status != 404:
                    raise
        for i in range(0, len(blocks), 100):
            self.api("PATCH", f"/blocks/{block}/children", {"children": blocks[i:i + 100]})

    def find(self, kids: List[dict], key: str, title: str, kind: str) -> Optional[str]:
        """The part's page (or database) under its parent: the one made before, else one with its title."""
        here = {bare(k["id"]): k for k in kids if k.get("type") == kind}
        was = self.get(key)
        if was and bare(was) in here:
            return bare(was)
        for nid, k in here.items():
            if (k.get(kind) or {}).get("title") == title:
                return nid
        return None

    def structure(self) -> Dict[str, str]:
        kids = self.children(self.root)
        ids = {}
        for key, title, icon, intro in SECTIONS:
            nid = self.find(kids, f"page:{key}", title, "child_page")
            if not nid:
                body = {"parent": {"page_id": self.root}, "icon": {"type": "emoji", "emoji": icon},
                        "properties": {"title": {"title": _text(title)}}}
                if intro:
                    body["children"] = [_para(s) for s in intro]
                nid = bare(self.api("POST", "/pages", body)["id"])
                if key == "status":
                    self.put("status_hash", "")      # a new page: written again whatever changed
            self.put(f"page:{key}", nid)
            ids[key] = nid
        kids = self.children(ids["world"])
        dbid = self.find(kids, "db:lore", LORE_DB, "child_database")
        if not dbid:
            dbid = bare(self.api("POST", "/databases", {
                "parent": {"type": "page_id", "page_id": ids["world"]}, "icon": {"type": "emoji", "emoji": "📜"},
                "title": _text(LORE_DB), "description": _text(LORE_ABOUT), "properties": LORE_PROPS})["id"])
            self.drop("lore")                        # a new database: every row goes in again
        else:
            have = self.api("GET", f"/databases/{dbid}").get("properties", {})
            missing = {k: v for k, v in LORE_PROPS.items() if k not in have and "title" not in v}
            if missing:                              # a column taken away in Notion is put back
                self.api("PATCH", f"/databases/{dbid}", {"properties": missing})
        self.put("db:lore", dbid)
        ids["lore"] = dbid
        return ids

    def drop(self, kind: str) -> None:
        with self.db() as conn:
            conn.execute("DELETE FROM notion_sync WHERE kind=?", (kind,))

    # ------------------------------------------------------------------ lore notes
    def lore_rows(self) -> Tuple[List[dict], Dict[int, dict]]:
        with self.db() as conn:
            notes = [dict(r) for r in conn.execute("SELECT * FROM lore_notes ORDER BY created_at")]
            pages = {r["id"]: dict(r) for r in conn.execute("SELECT id, site, title, url FROM lore_pages")}
        return notes, pages

    @staticmethod
    def lore_props(n: dict, pages: Dict[int, dict]) -> dict:
        sources = []
        for s in json.loads(n["sources"] or "[]"):
            p = pages.get(int(s[5:])) if s.startswith("page:") and s[5:].isdigit() else None
            sources.append(f"Warcraft Wiki：{p['title']}" if p else s)
        about = []
        for a in json.loads(n["about"] or "[]"):
            a = _option(a)
            if a and a not in about:
                about.append(a)
        return {
            "標題": {"title": _text(n["title"])},
            "狀態": {"select": {"name": "已確認" if n["status"] == "confirmed" else "草稿"}},
            "種類": {"select": {"name": "活動" if n.get("kind") == "event" else "基本"}},
            "日期": _rich(n.get("on_date") or ""),
            "關於": {"multi_select": [{"name": a} for a in about]},
            "來源": _rich("、".join(sources)),
            "寫的人": _rich(n.get("written_by") or ""),
            "版本": {"number": n["version"]},
            "建立時間": _date(n["created_at"]),
            "更新時間": _date(n["updated_at"]),
            "確認時間": _date(n.get("confirmed_at")),
            "伺服器ID": _rich(n["id"]),
        }

    @staticmethod
    def lore_body(n: dict, pages: Dict[int, dict]) -> List[dict]:
        blocks = [_para(p) for p in re.split(r"\n\s*\n", n["text"].strip()) if p.strip()]
        sources = json.loads(n["sources"] or "[]")
        if sources:
            blocks.append(_heading("來源"))
            for s in sources:
                p = pages.get(int(s[5:])) if s.startswith("page:") and s[5:].isdigit() else None
                if p:
                    blocks.append(_bullet(f"Warcraft Wiki：{p['title']}", p.get("url") or None, "（CC BY-SA 4.0）"))
                else:
                    blocks.append(_bullet(s))
        return blocks

    def sync_lore(self, dbid: str, report: dict) -> None:
        notes, pages = self.lore_rows()
        with self.db() as conn:
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='lore'")}
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def save(local, nid, ph, bh):
            with self.db() as conn:
                conn.execute("INSERT OR REPLACE INTO notion_sync VALUES ('lore',?,?,?,?,?)", (local, bare(nid), ph, bh, now))

        def create(n, props, body, ph, bh):
            r = self.api("POST", "/pages", {"parent": {"database_id": dbid}, "properties": props, "children": body[:100]})
            if len(body) > 100:
                self.replace_body(bare(r["id"]), body)
            save(n["id"], r["id"], ph, bh)
            report["created"] += 1

        for n in notes:
            props, body = self.lore_props(n, pages), self.lore_body(n, pages)
            ph, bh = _hash(props), _hash(body)
            was = kept.pop(n["id"], None)
            try:
                if not was:
                    create(n, props, body, ph, bh)
                    continue
                if was["props_hash"] == ph and was["body_hash"] == bh:
                    continue
                try:
                    if was["props_hash"] != ph:
                        self.api("PATCH", f"/pages/{was['notion_id']}", {"properties": props})
                    if was["body_hash"] != bh:
                        self.replace_body(was["notion_id"], body)
                except NotionError as e:
                    if e.status == 404 or (e.status == 400 and "archived" in e.message.lower()):
                        create(n, props, body, ph, bh)   # taken away in Notion: made again
                        continue
                    raise
                save(n["id"], was["notion_id"], ph, bh)
                report["updated"] += 1
            except NotionError as e:
                if e.status in (401, 403):
                    raise
                report["errors"].append(f"{n['title']}：{e}")
        for local, was in kept.items():              # removed on the server: kept in Notion, marked so
            if was["props_hash"] == "removed":
                continue
            try:
                self.api("PATCH", f"/pages/{was['notion_id']}", {"properties": {"狀態": {"select": {"name": "已移除"}}}})
                report["removed"] += 1
            except NotionError as e:
                if e.status in (401, 403):
                    raise
                if e.status != 404 and not (e.status == 400 and "archived" in e.message.lower()):
                    report["errors"].append(f"{local}：{e}")
                    continue
            save(local, was["notion_id"], "removed", "removed")
        with self.db() as conn:
            rows = conn.execute("SELECT props_hash FROM notion_sync WHERE kind='lore'").fetchall()
        report["lore"] = {"total": len(rows), "removed": sum(r["props_hash"] == "removed" for r in rows),
                          "confirmed": sum(n["status"] == "confirmed" for n in notes),
                          "draft": sum(n["status"] != "confirmed" for n in notes)}

    # ------------------------------------------------------------------ the status page
    def status_page(self, nid: str, report: dict) -> None:
        lore = report["lore"]
        counts = f"背景知識：共 {lore['total']} 筆（已確認 {lore['confirmed']}、草稿 {lore['draft']}、已移除 {lore['removed']}）"
        if self.get("status_hash") == _hash(counts) and not (report["created"] or report["updated"] or report["removed"]):
            return
        when = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
        blocks = [
            _para(FOOT),
            _para("同步大約每 30 分鐘一輪，只送有變動的資料，而且送得很慢（每次間隔幾秒），不會搶到同一個 Notion 裡其他程式的額度。"
                  "伺服器上刪掉的資料，這裡不會刪，只會標成「已移除」。"),
            _heading("分類"),
            _bullet("世界知識", rest="：背景知識（首領、副本、區域、陣營、活動），之後會加時間線。"),
            _bullet("虛擬居民", rest="：之後放角色卡和居民的記憶。"),
            _bullet("虛擬玩家", rest="：預留，之後再做。"),
            _heading("最近一次有變動的同步"),
            _para(f"時間：{when}（台灣時間）"),
            _para(f"這次：新增 {report['created']}、更新 {report['updated']}、標成已移除 {report['removed']}"),
            _para(counts),
        ]
        if report["errors"]:
            blocks.append(_para(f"有 {len(report['errors'])} 筆沒送成功，下一輪會再試。"))
        self.replace_body(nid, blocks)
        self.put("status_hash", _hash(counts))

    def run(self) -> dict:
        report = {"created": 0, "updated": 0, "removed": 0, "errors": [], "lore": {}}
        ids = self.structure()
        self.sync_lore(ids["lore"], report)
        self.status_page(ids["status"], report)
        return report


def register(app, db, owner_only, client: Optional[Callable] = None, root: Optional[str] = None) -> Dict[str, Any]:
    """GET /api/v1/notion: how syncing goes; POST /api/v1/notion/sync: a sync now (both the server's own token only).
    Syncs by itself only in a server that is really started, and only when AH_NOTION_TOKEN and AH_NOTION_PAGE are set."""
    token, page = settings()
    root = page_id(root) if root else page
    api = client or (Client(token) if token else None)
    sync = Sync(db, api, root) if api and root else None
    state = {"running": False, "last_run": None, "last_report": None, "last_error": None}
    lock = threading.Lock()

    def once() -> Optional[dict]:
        if not sync or not lock.acquire(blocking=False):
            return None
        state["running"] = True
        try:
            report = sync.run()
            state["last_report"], state["last_error"] = report, None
            return report
        except Exception as e:                       # said in GET /notion; the next round tries again
            state["last_error"] = str(e)[:500]
            return None
        finally:
            state["running"] = False
            state["last_run"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            lock.release()

    @app.get("/api/v1/notion", dependencies=[Depends(owner_only)])
    def status():
        """How the one-way copy to Notion goes: whether it is set up, the page it goes under, the last sync's time,
        what it sent (created, updated, marked removed, errors) and its error if it failed. The server's own token only."""
        why = None if sync else ("AH_NOTION_TOKEN is not set" if not token and not client else "AH_NOTION_PAGE is not set")
        return {"enabled": bool(sync), "why_not": why, "page": root, "every_minutes": EVERY // 60, **state}

    @app.post("/api/v1/notion/sync", dependencies=[Depends(owner_only)])
    def sync_now():
        if not sync:
            return {"started": False, "why_not": "Notion is not set up"}
        if state["running"]:
            return {"started": False, "why_not": "a sync is running"}
        threading.Thread(target=once, daemon=True).start()
        return {"started": True}

    def watch() -> None:
        if not sync:
            return

        def loop() -> None:
            time.sleep(FIRST)
            while True:
                once()
                time.sleep(EVERY)
        threading.Thread(target=loop, name="notion-sync", daemon=True).start()
    app.router.on_startup.append(watch)
    return {"once": once, "state": state, "sync": sync}
