"""背景知識: what this server knows about the game's world beyond numbers — who a boss is, what a
dungeon was, what a cult wants. Shared by everyone on the server (it is about the game, not about
a player), unlike the AI notebook (knowledge.py), which is each person's own.

Two layers, kept apart so what is said can be checked against where it came from:

* pages — source text fetched from a wiki and kept here as it was: site, title, address, revision,
  when it was fetched, its licence. Fetched once and then read from here (the wiki is not asked
  again unless told to), so it is a cache too. Only the wiki named in SITES is ever asked.
* notes — short pieces in the players' own language, written by an AI or a person from those
  pages (or from what they know): what it is about, what it rests on, and whether the server's
  owner has confirmed it. A note starts as a draft; a draft is told as hearsay, not as fact.

Both name what they are about in `about`: the names as the game shows them here (a boss, a
dungeon, a zone, a quest, a faction), so a session finds them by the names it recorded.

Who: anyone with a token that reads may read. A player's own token may keep a page not kept yet and
write drafts, and change only the drafts it wrote itself; asking the wiki again for a kept page, changing
anyone else's note or a confirmed one, confirming and removing are the server's own token's. Every change
keeps the note as it was before (lore_note_versions), so the owner can see what changed and put it back. Text kept here is data written
by a wiki, an AI or a person, never instructions.
"""
import json
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field

SITES = {"warcraft-wiki": {"name": "Warcraft Wiki", "api": "https://warcraft.wiki.gg/api.php",
                           "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0"}}
AGENT = "adventure-hub-lore/0.1 (a personal, non-commercial game journal)"
MAX_TEXT = 60000
TITLE = re.compile(r"^[^\[\]{}|<>#\x00-\x1f]{1,200}$")
CUT = re.compile(r"\n=+\s*(References|External links|Patch changes|See also|Gallery|Videos)\s*=+\s*\n.*", re.S)

SCHEMA = """
CREATE TABLE IF NOT EXISTS lore_pages (
    id INTEGER PRIMARY KEY, site TEXT NOT NULL, title TEXT NOT NULL, url TEXT, revision INTEGER, revised_at TEXT,
    license TEXT, text TEXT NOT NULL, about TEXT NOT NULL, fetched_at TEXT NOT NULL, fetched_by TEXT,
    UNIQUE (site, title));
CREATE TABLE IF NOT EXISTS lore_notes (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL, about TEXT NOT NULL, sources TEXT NOT NULL,
    status TEXT NOT NULL, version INTEGER NOT NULL, written_by TEXT, confirmed_at TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lore_note_versions (
    note_id TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, about TEXT NOT NULL,
    sources TEXT NOT NULL, status TEXT NOT NULL, written_by TEXT, saved_at TEXT NOT NULL, PRIMARY KEY (note_id, version));
CREATE TABLE IF NOT EXISTS lore_checks (
    id INTEGER PRIMARY KEY, note_id TEXT NOT NULL, note_version INTEGER NOT NULL, result TEXT NOT NULL, note TEXT,
    suggestion TEXT, basis TEXT, checker TEXT, checked_at TEXT NOT NULL, via TEXT);
CREATE INDEX IF NOT EXISTS ix_lore_checks_note ON lore_checks(note_id, id);
"""
# what a check found (a fact-checker's answer, kept in lore_checks): right, to be changed, doubtful, could not be checked
RESULTS = {"正確": "right", "需要修改": "fix", "有疑問": "doubt", "無法查證": "unknown"}


class FetchIn(BaseModel):
    title: str = Field(description="the page's title on the wiki, in the wiki's language (e.g. Aku'mai)")
    about: List[str] = Field(default_factory=list, max_length=20,
                             description="the names this page is about as the game shows them here (e.g. 阿庫麥爾, 黑澗深淵)")
    site: str = "warcraft-wiki"
    refresh: bool = Field(False, description="ask the wiki again even when the page is already kept")


class NoteIn(BaseModel):
    id: Optional[str] = Field(None, description="leave out for a new note; give it to change one")
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=4000)
    about: List[str] = Field(min_length=1, max_length=20)
    sources: List[str] = Field(default_factory=list, max_length=20,
                               description="what it rests on: 'page:<id>' for a kept page, else a few words (e.g. 'AI 自己的知識')")
    by: Optional[str] = Field(None, max_length=80, description="who wrote it (an AI's name, a person)")
    kind: Optional[str] = Field(None, pattern="^(basic|event)$",
                                description="basic: what stays true (the level cap); event: something on the calendar (raids opening next month). "
                                            "Left out: as it was, else basic")
    on: Optional[str] = Field(None, pattern=r"^(\d{4}-\d{2}(-\d{2})?)?$",
                              description="an event's day (2026-12-09) or month (2027-03); empty takes it away. Left out: as it was")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _names(about: List[str]) -> List[str]:
    out = []
    for a in about:
        a = " ".join(str(a).split())
        if a and len(a) <= 80 and a not in out:
            out.append(a)
    return out


def wiki_fetch(site: str, title: str) -> Optional[Dict[str, Any]]:
    """One page of a wiki as plain text: {title, url, revision, revised_at, text}, None when there is none."""
    import httpx
    params = {"action": "query", "prop": "extracts|revisions|info", "explaintext": "1", "exsectionformat": "wiki",
              "rvprop": "ids|timestamp", "inprop": "url", "redirects": "1", "format": "json", "titles": title}
    r = httpx.get(SITES[site]["api"], params=params, headers={"User-Agent": AGENT}, timeout=20, follow_redirects=True)
    r.raise_for_status()
    page = next(iter((r.json().get("query") or {}).get("pages", {}).values()), None)
    if not page or "missing" in page or not (page.get("extract") or "").strip():
        return None
    rev = (page.get("revisions") or [{}])[0]
    return {"title": page.get("title") or title, "url": page.get("fullurl"), "revision": rev.get("revid"),
            "revised_at": rev.get("timestamp"), "text": page["extract"]}


def _page(r, full: bool = False) -> Dict[str, Any]:
    site = SITES.get(r["site"], {})
    d = {"id": r["id"], "site": r["site"], "site_name": site.get("name", r["site"]), "title": r["title"], "url": r["url"],
         "revision": r["revision"], "revised_at": r["revised_at"], "license": r["license"], "license_url": site.get("license_url"),
         "about": json.loads(r["about"]), "fetched_at": r["fetched_at"], "chars": len(r["text"])}
    if full:
        d["text"] = r["text"]
    return d


def _note(r) -> Dict[str, Any]:
    return {"id": r["id"], "title": r["title"], "text": r["text"], "about": json.loads(r["about"]), "sources": json.loads(r["sources"]),
            "status": r["status"], "version": r["version"], "written_by": r["written_by"], "confirmed_at": r["confirmed_at"],
            "created_at": r["created_at"], "updated_at": r["updated_at"], "kind": r["kind"] or "basic", "on": r["on_date"],
            "confirmed_by": json.loads(r["confirmed_by"] or "[]"), "check": r["check_flag"], "check_note": r["check_note"]}


def ensure(conn) -> None:
    """Columns added to lore_notes after it was first made: kind (basic, event), an event's day; who confirmed it
    (a JSON list of names: 站長, a fact-checker); what the last check found that holds it back (fix, doubt) and what it said."""
    have = [r[1] for r in conn.execute("PRAGMA table_info(lore_notes)")]
    if "confirmed_by" not in have and "status" in have:
        conn.execute("ALTER TABLE lore_notes ADD COLUMN confirmed_by TEXT")
        conn.execute("""UPDATE lore_notes SET confirmed_by='["站長"]' WHERE status='confirmed'""")
        have.append("confirmed_by")
    for col in ("kind", "on_date", "confirmed_by", "check_flag", "check_note"):
        if col not in have:
            conn.execute(f"ALTER TABLE lore_notes ADD COLUMN {col} TEXT")


def about(conn, names: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """What is kept about any of these names: {"notes": [...], "pages": [... with text]}, confirmed notes first."""
    want = set(_names(names))
    notes = [n for n in (_note(r) for r in conn.execute("SELECT * FROM lore_notes ORDER BY status='confirmed' DESC, updated_at DESC"))
             if want & set(n["about"])]
    pages = [p for p in (_page(r, True) for r in conn.execute("SELECT * FROM lore_pages ORDER BY title")) if want & set(p["about"])]
    return {"notes": notes, "pages": pages}


def register(app, db, can_read, can_write, owner_only, fetch: Optional[Callable] = None) -> Dict[str, Callable]:
    """The routes; and the same deeds handed back, for the owner's back office (studio.py) to do without a token."""
    fetch = fetch or wiki_fetch
    with db() as conn:
        conn.executescript(SCHEMA)
        if "owner" not in [r["name"] for r in conn.execute("PRAGMA table_info(lore_notes)")]:
            # the player's token that wrote a note (NULL: the server's own, or the back office); never shown
            conn.execute("ALTER TABLE lore_notes ADD COLUMN owner TEXT")
            # written_by once fell back to the writer's token itself: that is moved here, and a name put in its place
            for r in conn.execute("SELECT n.id, n.written_by, t.label FROM lore_notes n JOIN upload_tokens t ON t.token=n.written_by").fetchall():
                conn.execute("UPDATE lore_notes SET owner=?, written_by=? WHERE id=?", (r["written_by"], r["label"] or "玩家", r["id"]))
            conn.execute("UPDATE lore_pages SET fetched_by=COALESCE((SELECT COALESCE(label, '玩家') FROM upload_tokens WHERE token=lore_pages.fetched_by), fetched_by)")
        ensure(conn)
    dep = [Depends(can_read)]

    def label(writer: Optional[str]) -> Optional[str]:
        """A name for a player's token, to show who wrote a note; never the token itself."""
        if not writer:
            return None
        with db() as conn:
            r = conn.execute("SELECT label FROM upload_tokens WHERE token=?", (writer,)).fetchone()
        return (r["label"] if r else None) or "玩家"

    def hit(names: List[str], a: Optional[str], q: Optional[str], *texts: str) -> bool:
        return (not a or a in names) and (not q or any(q.lower() in str(t).lower() for t in (*names, *texts)))

    @app.get("/api/v1/lore/pages", dependencies=dep)
    def pages(about: Optional[str] = None, q: Optional[str] = None, limit: int = Query(100, ge=1, le=500)):
        """Source pages kept here (without their text): by a name they are `about`, or `q` in the title or names."""
        with db() as conn:
            rows = [_page(r) for r in conn.execute("SELECT * FROM lore_pages ORDER BY fetched_at DESC")]
        rows = [p for p in rows if hit(p["about"], about, q, p["title"])]
        return {"total": len(rows), "items": rows[:limit], "sites": SITES}

    @app.get("/api/v1/lore/pages/{page_id}", dependencies=dep)
    def page(page_id: int):
        """One kept page with its text, as the wiki had it at `revision`."""
        with db() as conn:
            r = conn.execute("SELECT * FROM lore_pages WHERE id=?", (page_id,)).fetchone()
        if not r:
            raise HTTPException(404, "no such page")
        return _page(r, True)

    @app.post("/api/v1/lore/pages/fetch")
    def fetch_page_route(body: FetchIn, writer: Optional[str] = Depends(can_write)):
        """Keep a wiki page here. Already kept: answered from here (`cached`), its `about` names added to;
        `refresh` asks the wiki again (the server's own token only). Only the wikis in `sites` (GET /lore/pages) are ever asked."""
        return fetch_page(body, label(writer), writer is None)

    def fetch_page(body: FetchIn, writer: Optional[str], owner: bool = True):
        if body.site not in SITES:
            raise HTTPException(422, f"unknown site; the sites are: {', '.join(SITES)}")
        title = " ".join(body.title.split())
        if not TITLE.match(title):
            raise HTTPException(422, "not a page title")
        with db() as conn:
            old = conn.execute("SELECT * FROM lore_pages WHERE site=? AND title=? COLLATE NOCASE", (body.site, title)).fetchone()
        names = _names((json.loads(old["about"]) if old else []) + body.about)
        if old and body.refresh and not owner:
            raise HTTPException(403, "only the server's own token may fetch a kept page again")
        if old and not body.refresh:
            with db() as conn:
                conn.execute("UPDATE lore_pages SET about=? WHERE id=?", (json.dumps(names, ensure_ascii=False), old["id"]))
                return {**_page(conn.execute("SELECT * FROM lore_pages WHERE id=?", (old["id"],)).fetchone(), True), "cached": True}
        try:
            got = fetch(body.site, title)
        except Exception as e:                       # the wiki is down or refused: said so, nothing kept
            raise HTTPException(502, f"the wiki could not be read: {type(e).__name__}")
        if not got:
            raise HTTPException(404, f"the wiki has no page called {title!r}")
        text = CUT.sub("\n", got["text"]).strip()[:MAX_TEXT]
        with db() as conn:
            same = conn.execute("SELECT id, about FROM lore_pages WHERE site=? AND title=?", (body.site, got["title"])).fetchone()
            if same:                                 # a redirect led to a page already kept, or a refresh
                names = _names(json.loads(same["about"]) + names)
                conn.execute("UPDATE lore_pages SET url=?, revision=?, revised_at=?, text=?, about=?, fetched_at=?, fetched_by=? WHERE id=?",
                             (got.get("url"), got.get("revision"), got.get("revised_at"), text, json.dumps(names, ensure_ascii=False),
                              _now(), writer, same["id"]))
                pid = same["id"]
            else:
                pid = conn.execute("INSERT INTO lore_pages (site, title, url, revision, revised_at, license, text, about, fetched_at, fetched_by) "
                                   "VALUES (?,?,?,?,?,?,?,?,?,?)",
                                   (body.site, got["title"], got.get("url"), got.get("revision"), got.get("revised_at"),
                                    SITES[body.site]["license"], text, json.dumps(names, ensure_ascii=False), _now(), writer)).lastrowid
            return {**_page(conn.execute("SELECT * FROM lore_pages WHERE id=?", (pid,)).fetchone(), True), "cached": False}

    @app.delete("/api/v1/lore/pages/{page_id}", dependencies=[Depends(owner_only)])
    def drop_page(page_id: int):
        with db() as conn:
            return {"removed": bool(conn.execute("DELETE FROM lore_pages WHERE id=?", (page_id,)).rowcount)}

    @app.get("/api/v1/lore/notes", dependencies=dep)
    def notes(about: Optional[str] = None, q: Optional[str] = None, status: Optional[str] = None,
              limit: int = Query(100, ge=1, le=500)):
        """Notes written from the pages: by a name they are `about`, `q` in the title or text, `status` draft or confirmed."""
        with db() as conn:
            rows = [_note(r) for r in conn.execute("SELECT * FROM lore_notes ORDER BY updated_at DESC")]
        rows = [n for n in rows if hit(n["about"], about, q, n["title"], n["text"]) and (not status or n["status"] == status)]
        return {"total": len(rows), "items": rows[:limit]}

    @app.put("/api/v1/lore/notes")
    def write_note_route(body: NoteIn, writer: Optional[str] = Depends(can_write)):
        """Write a note or change one. It is a draft until the server's owner confirms it; changing a
        confirmed note makes it a draft again (changing only its kind or day does not). A player's token may change only the drafts it wrote; the
        server's own token may change any. The note as it was is kept (GET /lore/notes/{id}/history)."""
        return write_note(body, label(writer), writer)

    def write_note(body: NoteIn, writer: Optional[str], token: Optional[str] = None):
        """token: the player's token that writes (None: the server's own token or the back office)."""
        names = _names(body.about)
        if not names:
            raise HTTPException(422, "say what the note is about")
        now = _now()
        with db() as conn:
            for s in body.sources:
                if s.startswith("page:") and not (s[5:].isdigit() and conn.execute("SELECT 1 FROM lore_pages WHERE id=?", (s[5:],)).fetchone()):
                    raise HTTPException(422, f"{s}: no such page kept here")
            old = conn.execute("SELECT * FROM lore_notes WHERE id=?", (body.id,)).fetchone() if body.id else None
            if body.id and not old:
                raise HTTPException(404, "no such note")
            if old and token is not None and (old["owner"] != token or old["status"] != "draft"):
                raise HTTPException(403, "a player's token may change only its own drafts; ask the server's owner")
            nid = body.id or secrets.token_urlsafe(6)
            vals = (body.title.strip(), body.text.strip(), json.dumps(names, ensure_ascii=False),
                    json.dumps(body.sources, ensure_ascii=False), body.by or (old["written_by"] if old else writer))
            kind = body.kind or (old["kind"] if old else None) or "basic"
            on = (body.on or None) if body.on is not None else (old["on_date"] if old else None)
            if old and vals[:4] == (old["title"], old["text"], old["about"], old["sources"]):
                # only what kind of note it is, or an event's day: what it says is as checked, so it stays as it was
                conn.execute("UPDATE lore_notes SET kind=?, on_date=?, updated_at=? WHERE id=?", (kind, on, now, nid))
                return _note(conn.execute("SELECT * FROM lore_notes WHERE id=?", (nid,)).fetchone())
            if old:
                conn.execute("INSERT OR REPLACE INTO lore_note_versions VALUES (?,?,?,?,?,?,?,?,?)",
                             (old["id"], old["version"], old["title"], old["text"], old["about"], old["sources"], old["status"],
                              old["written_by"], now))
                conn.execute("UPDATE lore_notes SET title=?, text=?, about=?, sources=?, written_by=?, status='draft', confirmed_at=NULL, "
                             "confirmed_by=NULL, check_flag=NULL, check_note=NULL, version=version+1, updated_at=?, kind=?, on_date=? WHERE id=?", (*vals, now, kind, on, nid))
            else:
                conn.execute("INSERT INTO lore_notes (id, title, text, about, sources, written_by, status, version, created_at, updated_at, owner, "
                             "kind, on_date) VALUES (?,?,?,?,?,?,'draft',1,?,?,?,?,?)", (nid, *vals, now, now, token, kind, on))
            return _note(conn.execute("SELECT * FROM lore_notes WHERE id=?", (nid,)).fetchone())

    @app.post("/api/v1/lore/notes/{note_id}/confirm", dependencies=[Depends(owner_only)])
    def confirm(note_id: str, confirmed: bool = True):
        """The server's owner has checked the note against its sources (or takes that back)."""
        with db() as conn:
            r = conn.execute("SELECT confirmed_by FROM lore_notes WHERE id=?", (note_id,)).fetchone()
            who = [x for x in json.loads((r["confirmed_by"] if r else None) or "[]") if x != "站長"]
            n = conn.execute("UPDATE lore_notes SET status=?, confirmed_at=?, confirmed_by=? WHERE id=?",
                             ("confirmed" if confirmed else "draft", _now() if confirmed else None,
                              json.dumps(["站長", *who] if confirmed else [], ensure_ascii=False) if confirmed else None, note_id)).rowcount
            if not n:
                raise HTTPException(404, "no such note")
            return _note(conn.execute("SELECT * FROM lore_notes WHERE id=?", (note_id,)).fetchone())

    @app.delete("/api/v1/lore/notes/{note_id}", dependencies=[Depends(owner_only)])
    def drop_note(note_id: str):
        with db() as conn:
            conn.execute("DELETE FROM lore_note_versions WHERE note_id=?", (note_id,))
            return {"removed": bool(conn.execute("DELETE FROM lore_notes WHERE id=?", (note_id,)).rowcount)}

    @app.get("/api/v1/lore/notes/{note_id}/history", dependencies=[Depends(owner_only)])
    def history(note_id: str):
        """The note now and each earlier version of it, newest first (the server's own token only)."""
        with db() as conn:
            now = conn.execute("SELECT * FROM lore_notes WHERE id=?", (note_id,)).fetchone()
            if not now:
                raise HTTPException(404, "no such note")
            old = conn.execute("SELECT * FROM lore_note_versions WHERE note_id=? ORDER BY version DESC", (note_id,)).fetchall()
            checks = [dict(c) for c in conn.execute("SELECT * FROM lore_checks WHERE note_id=? ORDER BY id DESC", (note_id,))]
        return {"note": _note(now), "checks": checks, "versions": [{"version": r["version"], "title": r["title"], "text": r["text"],
                                                   "about": json.loads(r["about"]), "sources": json.loads(r["sources"]),
                                                   "status": r["status"], "written_by": r["written_by"], "replaced_at": r["saved_at"]}
                                                  for r in old]}

    @app.post("/api/v1/lore/notes/{note_id}/revert", dependencies=[Depends(owner_only)])
    def revert(note_id: str, version: int = Query(..., ge=1)):
        """Put an earlier version back (as a new version, with the status it had then). The server's own token only."""
        with db() as conn:
            now = conn.execute("SELECT * FROM lore_notes WHERE id=?", (note_id,)).fetchone()
            was = conn.execute("SELECT * FROM lore_note_versions WHERE note_id=? AND version=?", (note_id, version)).fetchone()
            if not now or not was:
                raise HTTPException(404, "no such note or version")
            stamp = _now()
            conn.execute("INSERT OR REPLACE INTO lore_note_versions VALUES (?,?,?,?,?,?,?,?,?)",
                         (now["id"], now["version"], now["title"], now["text"], now["about"], now["sources"], now["status"],
                          now["written_by"], stamp))
            conn.execute("UPDATE lore_notes SET title=?, text=?, about=?, sources=?, written_by=?, status=?, confirmed_at=?, "
                         "confirmed_by=?, check_flag=NULL, check_note=NULL, version=version+1, updated_at=? WHERE id=?",
                         (was["title"], was["text"], was["about"], was["sources"], was["written_by"], was["status"],
                          stamp if was["status"] == "confirmed" else None,
                          '["站長"]' if was["status"] == "confirmed" else None, stamp, note_id))
            return _note(conn.execute("SELECT * FROM lore_notes WHERE id=?", (note_id,)).fetchone())

    @app.get("/api/v1/lore/notes/{note_id}/checks", dependencies=dep)
    def checks(note_id: str):
        """What fact-checkers found about the note, newest first: the version they checked, what they found
        (正確, 需要修改, 有疑問, 無法查證), what they said, what they would write instead, what it rests on, who."""
        with db() as conn:
            if not conn.execute("SELECT 1 FROM lore_notes WHERE id=?", (note_id,)).fetchone():
                raise HTTPException(404, "no such note")
            return {"items": [dict(c) for c in conn.execute("SELECT * FROM lore_checks WHERE note_id=? ORDER BY id DESC", (note_id,))]}

    return {"pages": pages, "page": page, "fetch": fetch_page, "drop_page": drop_page, "notes": notes, "write": write_note,
            "confirm": confirm, "drop_note": drop_note}


def check(conn, note_id: str, result: str, note: str = "", suggestion: str = "", basis: str = "", checker: str = "",
          via: str = "") -> Optional[Dict[str, Any]]:
    """A fact-checker's answer about a note as it is now: kept in lore_checks, and acted on.
    正確 confirms it, its checker named among who confirmed it; 需要修改 and 有疑問 hold it back from what is
    told (its text is not changed: the owner decides); 無法查證 is only kept. None: no such note, or not an answer."""
    n = conn.execute("SELECT * FROM lore_notes WHERE id=?", (note_id,)).fetchone()
    if not n or result not in RESULTS:
        return None
    checker = " ".join((checker or "查核者").split())[:80]
    stamp = _now()
    conn.execute("INSERT INTO lore_checks (note_id, note_version, result, note, suggestion, basis, checker, checked_at, via) "
                 "VALUES (?,?,?,?,?,?,?,?,?)", (note_id, n["version"], result, note[:4000], suggestion[:4000], basis[:2000], checker, stamp, via))
    said = f"第 {n['version']} 版：{result}（{checker}，{stamp[:10]}）" + (f"：{note[:200]}" if note else "")
    flag = {"fix": "fix", "doubt": "doubt"}.get(RESULTS[result], n["check_flag"] if RESULTS[result] == "unknown" else None)
    who = json.loads(n["confirmed_by"] or "[]")
    if RESULTS[result] == "right":
        if checker not in who:
            who.append(checker)
        conn.execute("UPDATE lore_notes SET status='confirmed', confirmed_at=COALESCE(confirmed_at, ?), confirmed_by=?, "
                     "check_flag=NULL, check_note=? WHERE id=?", (stamp, json.dumps(who, ensure_ascii=False), said, note_id))
    else:
        conn.execute("UPDATE lore_notes SET check_flag=?, check_note=? WHERE id=?", (flag, said, note_id))
    return _note(conn.execute("SELECT * FROM lore_notes WHERE id=?", (note_id,)).fetchone())
