"""Screenshots: pictures taken in the game, placed on the timeline.

The agent uploads each screenshot with the time it was taken. Where it was taken and what
was going on are not stored with it: they are looked up from the character's recorded
events when it is shown, so a screenshot uploaded before its events still gets a place.

Uploading them is the player's choice, off until they turn it on in the sync program, and so
is how many are kept (the newest 50 unless they choose otherwise; older ones are deleted). One the
player stars in the album is kept whatever that number, and is not counted in it.
Both are kept here, one choice per token, so every character and every computer that uploads
with the same token follows them. The newest screenshot is what a tool (an AI voice assistant) reads
to see what the player sees right now.
"""
import html
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from . import dbconn

ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
MAX_BYTES = 8 * 1024 * 1024
# the addon's own record of a screenshot key press, and what place.source then says
EXACT = {"AI_SCREENSHOT": "ai_screenshot", "CLEAN_SCREENSHOT": "clean_screenshot", "AUTO_SCREENSHOT": "auto_screenshot"}
# what a clean screenshot's record keeps for the album
CLEAN_KEYS = ("graphics", "character", "target", "group", "zone_name", "subzone", "indoors", "instance_name",
              "game_time", "weather", "weather_intensity", "camera_zoom")
# what a shared picture's page shows of the clean screenshot's notes (not health, guild, target or group)
PUBLIC_CLEAN = ("graphics", "zone_name", "subzone", "indoors", "instance_name", "game_time", "weather",
                "weather_intensity", "camera_zoom")
PUBLIC_CHARACTER = ("name", "level", "race", "class", "class_file", "form", "mounted", "swimming", "flying",
                    "on_taxi", "stealthed", "dead", "pet")
SHARE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
MOMENTS = {"MOB_KILLED": lambda p: f"擊殺 {p.get('monster_name') or '怪物'}",
           "LEVEL_UP": lambda p: f"升到 {p.get('level')} 級",
           "QUEST_COMPLETED": lambda p: f"完成任務 {p.get('quest_name') or ''}",
           "QUEST_ACCEPTED": lambda p: f"接受任務 {p.get('quest_name') or ''}",
           "PLAYER_DIED": lambda p: "死亡", "INSTANCE_ENTERED": lambda p: f"進入副本 {p.get('name') or ''}",
           "ACHIEVEMENT_EARNED": lambda p: f"成就 {p.get('name') or ''}",
           "ENCOUNTER_END": lambda p: f"首領戰 {p.get('name') or ''}",
           "ENEMY_PLAYER_KILLED": lambda p: f"擊殺 {p.get('victim_name') or '敵對玩家'}"}


KEEP_DEFAULT, KEEP_MAX = 50, 500


# a watermark frame as the page names it (shotinfo.js FRAMES), and its style: "movie:3"
FRAME = "^(none|light|dark|polaroid|poem|film|news|wuxia|hotblood|drama|chill|grumpy|brag|postcard|quest|wanted|manga|magazine|pixel|movie|weather|passport|gfx|vhs|camera|diary|card)(:[0-9]{1,4})?$"


class ShareIn(BaseModel):
    shared: bool
    frame: Optional[str] = Field(None, pattern=FRAME)   # the watermark frame the page shows


class StarIn(BaseModel):
    starred: bool


class FrameIn(BaseModel):
    frame: Optional[str] = Field(None, pattern=FRAME)


class AutoShotIn(BaseModel):
    """The addon's 自動截圖 (BETA), as chosen in the game, the sync program or here: on, how many, the
    interface on the picture, and when it was chosen (epoch seconds: the newest choice wins)."""
    on: bool
    level: str = Field("some", pattern="^(big|some|often)$")
    clean: str = Field("auto", pattern="^(auto|ui|clean)$")
    at: int = Field(..., ge=0)


class SyncSettingsIn(BaseModel):
    upload_screenshots: Optional[bool] = None                       # left out: unchanged
    keep_screenshots: Optional[int] = Field(None, ge=1, le=KEEP_MAX)
    auto_shot: Optional[AutoShotIn] = None


def _fmt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class Shots:
    def __init__(self, db, folder: str):
        self.db, self.folder = db, folder
        os.makedirs(folder, exist_ok=True)
        with db() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS screenshots (id TEXT PRIMARY KEY, character_id TEXT NOT NULL, "
                         "taken_at TEXT NOT NULL, width INTEGER, height INTEGER, uploaded_at TEXT NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS ix_shots_char ON screenshots(character_id, taken_at)")
            # where the picture itself says it was taken (the addon's AI screenshot codes it in)
            have = set(dbconn.columns(conn, "screenshots"))
            # starred: the player's own choice in the album, kept and not counted in the newest N
            # share_token: the picture's own public address (/s/<token>) while the player shares it
            # frame: the frame the player last looked at it in, in the album (作者選的): shown to a friend
            for col, kind in (("map_id", "INTEGER"), ("x", "REAL"), ("y", "REAL"), ("facing", "INTEGER"),
                              ("starred", "INTEGER NOT NULL DEFAULT 0"), ("share_token", "TEXT"),
                              ("share_frame", "TEXT"), ("frame", "TEXT")):
                if col not in have:
                    conn.execute(f"ALTER TABLE screenshots ADD COLUMN {col} {kind}")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_shots_share ON screenshots(share_token)")
            # a share: one picture in one frame (and style), fixed when it was shared, at its own address
            # (/s/<token>); the same picture in another frame is another share. Switching frames in the
            # album changes none of them.
            conn.execute("CREATE TABLE IF NOT EXISTS shot_shares (token TEXT PRIMARY KEY, shot_id TEXT NOT NULL, "
                         "frame TEXT NOT NULL, created_at TEXT NOT NULL)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_shot_shares ON shot_shares(shot_id, frame)")
            # the one share a picture had before (screenshots.share_token): kept at its address, in its frame
            conn.execute("INSERT INTO shot_shares SELECT share_token, id, COALESCE(share_frame, 'none'), uploaded_at "
                         "FROM screenshots WHERE share_token IS NOT NULL ON CONFLICT DO NOTHING")
            conn.execute("UPDATE screenshots SET share_token=NULL, share_frame=NULL WHERE share_token IS NOT NULL")
            # a person's page of everything they share (/u/<token>): owner is their token ("owner" for the server's own)
            conn.execute("CREATE TABLE IF NOT EXISTS shot_galleries (owner TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE)")
            # what the sync program does, per token ("owner" for the server's own): one choice
            # for every character and computer that uploads with it
            conn.execute("CREATE TABLE IF NOT EXISTS sync_settings (token TEXT PRIMARY KEY, "
                         "upload_screenshots INTEGER NOT NULL, updated_at TEXT NOT NULL)")
            if "keep_screenshots" not in set(dbconn.columns(conn, "sync_settings")):
                conn.execute(f"ALTER TABLE sync_settings ADD COLUMN keep_screenshots INTEGER NOT NULL DEFAULT {KEEP_DEFAULT}")
            # the addon's 自動截圖 choice (AutoShotIn as JSON), carried to every computer by the sync program
            if "auto_shot" not in set(dbconn.columns(conn, "sync_settings")):
                conn.execute("ALTER TABLE sync_settings ADD COLUMN auto_shot TEXT")

    geo = None            # navigate.Geometry and the maps folder, set by main once the map routes exist
    maps_dir: Optional[str] = None

    def spot(self, place: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Where on a map with a picture the screenshot was taken, for a small map beside it: the zone's own
        map when the server has its picture, else the continent's, the place carried over through world
        yards. {map_id, x, y (percent of that map), facing, continent}; None when it cannot be said."""
        if not place or not isinstance(place.get("map_id"), int) \
                or not isinstance(place.get("x"), (int, float)) or not isinstance(place.get("y"), (int, float)):
            return None
        has = lambda mid: bool(self.maps_dir) and os.path.isfile(os.path.join(self.maps_dir, f"{mid}.jpg"))
        mid, x, y, facing = place["map_id"], float(place["x"]), float(place["y"]), place.get("facing")
        if has(mid):
            return {"map_id": mid, "x": round(x, 2), "y": round(y, 2), "facing": facing, "continent": False}
        geo = self.geo
        if geo is None:
            return None
        zone, maps = geo.rect(mid), geo.maps()
        m, seen = maps.get(mid), set()
        while m and m.get("type") != 2 and m.get("parent_ui_map_id") and m["parent_ui_map_id"] not in seen:
            seen.add(m["parent_ui_map_id"])
            m = maps.get(m["parent_ui_map_id"])
        cont = m["ui_map_id"] if m and m.get("type") == 2 else None
        crect = geo.rect(cont)
        if not zone or not crect or cont == mid or not has(cont):
            return None
        cx, cy = geo.to_map(crect, *geo.to_world(zone, x, y))
        if not (0 <= cx <= 100 and 0 <= cy <= 100):
            return None
        return {"map_id": cont, "x": round(cx, 2), "y": round(cy, 2), "facing": facing, "continent": True}

    def path(self, shot_id: str, thumb: bool = False) -> str:
        return os.path.join(self.folder, f"{shot_id}{'.t' if thumb else ''}.jpg")

    @staticmethod
    def public_who(conn, row, clean: Dict[str, Any]) -> Dict[str, Any]:
        who = {k: v for k, v in (clean.get("character") or {}).items() if k in PUBLIC_CHARACTER}
        ch = conn.execute("SELECT name, realm, race, class, level FROM characters WHERE id=?", (row["character_id"],)).fetchone()
        if ch:
            for k in ("name", "level", "race", "class"):
                if who.get(k) in (None, "") and ch[k] not in (None, ""):
                    who[k] = ch[k]
        return who

    def public(self, conn, row) -> Dict[str, Any]:
        """What a frame may say of a picture shown to anyone (a share, a post's screenshot): when, where, the
        moment, who took it and the public part of its clean notes; never the event source or the owner."""
        d = self.describe(conn, row, True)
        clean = d.get("clean") or {}
        out = {"taken_at": d["taken_at"], "width": d["width"], "height": d["height"], "moment": d["moment"],
               "place": d["place"], "character": self.public_who(conn, row, clean)}
        if out["place"]:
            out["place"] = {k: v for k, v in out["place"].items() if k not in ("source", "seconds_off")}
        pub = {k: clean[k] for k in PUBLIC_CLEAN if k in clean}
        if pub:
            out["clean"] = pub
        return out

    def shown(self, conn, row) -> Dict[str, Any]:
        """A screenshot for someone allowed to see it who is not its player (a friend shown 截圖, a sharing link):
        as describe, with the small map's spot, the character and the public part of the clean notes, as a shared
        picture's page shows them; never the shares, health, guild, target or group."""
        d = self.describe(conn, row, True)
        clean = d.pop("clean", None) or {}
        for k in ("shares", "share", "gallery"):
            d.pop(k, None)
        pub = {k: clean[k] for k in PUBLIC_CLEAN if k in clean}
        if pub:
            d["clean"] = pub
        d["character"] = self.public_who(conn, row, clean)
        return d

    def describe(self, conn, row, detail: bool = False) -> Dict[str, Any]:
        """A screenshot with the place and the moment it belongs to. With detail (the player's own
        album), a clean screenshot also carries what the addon noted with it (`clean`): the
        graphics settings, the character, the target, the group, the time of day and the weather."""
        at = _dt(row["taken_at"])
        near = conn.execute(
            "SELECT event_type, timestamp, payload_json FROM events WHERE character_id=? AND timestamp>=? "
            "AND timestamp<=? AND event_type NOT IN ('CHAT_MESSAGE','PARTY_POSITIONS','GROUP_METER','GROUP_ENCOUNTER','THREAT')",
            (row["character_id"], _fmt(at - timedelta(minutes=10)), _fmt(at + timedelta(minutes=10)))).fetchall()
        place: Optional[Dict[str, Any]] = None
        moment: Optional[str] = None
        best_place = best_moment = None
        clean: Optional[Dict[str, Any]] = None
        best_clean = None
        zones: Dict[int, str] = {}
        for e in near:
            gap = abs((_dt(e["timestamp"]) - at).total_seconds())
            p = json.loads(e["payload_json"])
            if isinstance(p.get("map_id"), int) and p.get("zone_name"):
                zones.setdefault(p["map_id"], p["zone_name"])
            # an AI or clean screenshot's own record is the exact moment; anything else only the nearest
            exact = e["event_type"] in EXACT and gap <= 5
            if exact and e["event_type"] == "CLEAN_SCREENSHOT" and (best_clean is None or gap < best_clean):
                best_clean = gap
                clean = {k: p[k] for k in CLEAN_KEYS if p.get(k) not in (None, "", [], {})}
            if isinstance(p.get("map_id"), int) and isinstance(p.get("x"), (int, float)) \
                    and (best_place is None or exact or gap < best_place) and best_place != -1:
                best_place = -1 if exact else gap
                place = {"map_id": p["map_id"], "zone": p.get("zone_name"), "x": p["x"], "y": p.get("y"),
                         "facing": p.get("facing") if exact else None, "source": EXACT[e["event_type"]] if exact else "events",
                         "seconds_off": round(gap)}
            # a picture the addon took by itself (自動截圖, 0.4.20 on) says why: that is its moment
            if exact and e["event_type"] == "AUTO_SCREENSHOT" and isinstance(p.get("reasons"), list) and p["reasons"]:
                best_moment = -1
                moment = "、".join(str(r) for r in p["reasons"][:5])
            if e["event_type"] in MOMENTS and gap <= 90 and best_moment != -1 and (best_moment is None or gap < best_moment):
                best_moment = gap
                moment = MOMENTS[e["event_type"]](p).strip()
        keys = row.keys()
        if "map_id" in keys and row["map_id"] is not None:
            # the picture's own code: the very moment it was taken, before any saving
            place = {"map_id": row["map_id"], "zone": zones.get(row["map_id"]), "x": row["x"], "y": row["y"],
                     "facing": row["facing"], "source": "screenshot", "seconds_off": 0}
        out = {"id": row["id"], "taken_at": row["taken_at"], "width": row["width"], "height": row["height"],
               "place": place, "moment": moment, "starred": bool("starred" in keys and row["starred"]),
               "frame": row["frame"] if "frame" in keys else None}
        if clean and detail:
            out["clean"] = clean
        if detail:
            if place:
                place["spot"] = self.spot(place)
            out["shares"] = self.shares_of(conn, row["id"])
            out["share"] = out["shares"][0]["url"] if out["shares"] else None
            if out["shares"]:                    # the player's page of all they share
                own = conn.execute("SELECT token FROM token_characters WHERE character_id=?", (row["character_id"],)).fetchone()
                g = conn.execute("SELECT token FROM shot_galleries WHERE owner=?", (own["token"] if own else "owner",)).fetchone()
                out["gallery"] = f"/u/{g['token']}" if g else None
        return out

    @staticmethod
    def shares_of(conn, shot_id: str) -> List[Dict[str, Any]]:
        return [{"url": f"/s/{r['token']}", "frame": r["frame"], "created_at": r["created_at"]} for r in conn.execute(
            "SELECT token, frame, created_at FROM shot_shares WHERE shot_id=? ORDER BY created_at, token", (shot_id,))]

    def between(self, conn, character_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        rows = conn.execute("SELECT * FROM screenshots WHERE character_id=? AND taken_at>=? AND taken_at<=? "
                            "ORDER BY taken_at", (character_id, start, end)).fetchall()
        return [self.describe(conn, r) for r in rows]


def register(app, db, can_read, can_write, claim, folder: str, keeper) -> Shots:
    shots = Shots(db, folder)

    def owned(writer: Optional[str], shot_id: str, character_id: Optional[str] = None) -> None:
        """A personal token may only touch its own character's screenshots."""
        with db() as conn:
            row = conn.execute("SELECT character_id FROM screenshots WHERE id=?", (shot_id,)).fetchone()
        if writer is None:
            return
        if row is None and character_id is None:
            raise HTTPException(404, "no such screenshot")
        if row is not None and character_id is not None and row["character_id"] != character_id:
            raise HTTPException(409, "this screenshot belongs to another character")
        claim(writer, character_id or row["character_id"])

    def check_id(shot_id: str) -> None:
        if not ID.match(shot_id):
            raise HTTPException(400, "bad screenshot id")

    async def jpeg_body(request: Request) -> bytes:
        body = await request.body()
        if len(body) > MAX_BYTES:
            raise HTTPException(413, "image too large")
        if body[:3] != b"\xff\xd8\xff":
            raise HTTPException(400, "body must be a JPEG image")
        return body

    def store(path: str, body: bytes) -> None:
        with open(path + ".tmp", "wb") as f:
            f.write(body)
        os.replace(path + ".tmp", path)

    @app.put("/api/v1/screenshots/{shot_id}")
    async def put_screenshot(shot_id: str, request: Request, character_id: str, taken_at: datetime,
                             width: Optional[int] = None, height: Optional[int] = None,
                             map_id: Optional[int] = None, x: Optional[float] = Query(None, ge=0, le=100),
                             y: Optional[float] = Query(None, ge=0, le=100), facing: Optional[int] = Query(None, ge=0, lt=360),
                             writer: Optional[str] = Depends(can_write)):
        """Store a screenshot. map_id, x, y and facing: where the picture itself says it was taken
        (read by the sync program from the AI screenshot's code), left out for other pictures."""
        check_id(shot_id)
        owned(writer, shot_id, character_id)
        if taken_at.tzinfo is None:
            raise HTTPException(400, "taken_at must include a timezone")
        store(shots.path(shot_id), await jpeg_body(request))
        with db() as conn:
            # sent again (a retry): its picture and details are new, a star (or the notebook's keep) stays
            conn.execute("INSERT INTO screenshots (id, character_id, taken_at, width, height, uploaded_at, "
                         "map_id, x, y, facing) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                         "character_id=excluded.character_id, taken_at=excluded.taken_at, width=excluded.width, "
                         "height=excluded.height, uploaded_at=excluded.uploaded_at, map_id=excluded.map_id, "
                         "x=excluded.x, y=excluded.y, facing=excluded.facing",
                         (shot_id, character_id, _fmt(taken_at), width, height, _fmt(datetime.now(timezone.utc)),
                          map_id, x, y, facing))
        prune(writer)
        return {"success": True, "id": shot_id}

    @app.put("/api/v1/screenshots/{shot_id}/thumb")
    async def put_thumb(shot_id: str, request: Request, writer: Optional[str] = Depends(can_write)):
        check_id(shot_id)
        owned(writer, shot_id)
        store(shots.path(shot_id, True), await jpeg_body(request))
        return {"success": True, "id": shot_id}

    @app.delete("/api/v1/screenshots/{shot_id}")
    def delete_screenshot(shot_id: str, writer: Optional[str] = Depends(can_write)):
        check_id(shot_id)
        owned(writer, shot_id)
        with db() as conn:
            gone = conn.execute("DELETE FROM screenshots WHERE id=?", (shot_id,)).rowcount
            conn.execute("DELETE FROM shot_shares WHERE shot_id=?", (shot_id,))
        for thumb in (False, True):
            if os.path.isfile(shots.path(shot_id, thumb)):
                os.remove(shots.path(shot_id, thumb))
        if not gone:
            raise HTTPException(404, "no such screenshot")
        return {"success": True}

    @app.get("/api/v1/screenshots")
    def list_screenshots(request: Request, character_id: Optional[str] = None, limit: int = Query(60, ge=1, le=300),
                         before: Optional[datetime] = None, scope: Optional[str] = Depends(can_read),
                         authorization: Optional[str] = Header(None)):
        """Newest first. Each has the place and moment it was taken, when known."""
        if scope is not None:
            character_id = scope
        where, args = ["1=1"], []
        if character_id:
            where.append("character_id=?")
            args.append(character_id)
        if before:
            if before.tzinfo is None:
                raise HTTPException(400, "before must include a timezone")
            where.append("taken_at<?")
            args.append(_fmt(before))
        with db() as conn:
            rows = conn.execute("SELECT * FROM screenshots WHERE " + " AND ".join(where)
                                + " ORDER BY taken_at DESC LIMIT ?", args + [limit]).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM screenshots WHERE " + " AND ".join(where[:2] if character_id else where[:1]),
                                 args[:1] if character_id else []).fetchone()[0]
            # the clean screenshot's notes (health, guild, the group's names...) only for the player
            # themself, the one who may keep their pictures: never a friend, a sharing link or a read token
            try:
                mine = keeper(request, authorization)
            except HTTPException:
                mine = frozenset()
            out = []
            for r in rows:
                if mine is None or r["character_id"] in mine:
                    d = shots.describe(conn, r, True)
                    d["character"] = shots.public_who(conn, r, d.get("clean") or {})   # a plain screenshot too
                else:
                    d = shots.shown(conn, r)
                out.append(d)
        if getattr(scope, "sections", None) is not None and "location" not in scope.sections:
            for s in out:                       # a sharing token that hides where the character goes
                s["place"] = None
        return {"total": total, "items": out}

    def serve(shot_id: str, thumb: bool, scope: Optional[str]):
        check_id(shot_id)
        with db() as conn:
            row = conn.execute("SELECT character_id FROM screenshots WHERE id=?", (shot_id,)).fetchone()
        path = shots.path(shot_id, thumb)
        if not row or (scope is not None and row["character_id"] not in scope.all) or not os.path.isfile(path):
            raise HTTPException(404, "no such screenshot")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    def newest(character_id: str, scope: Optional[str], max_age: Optional[int]):
        if scope is not None and character_id not in scope.all:
            raise HTTPException(404, "no such character")
        with db() as conn:
            row = conn.execute("SELECT * FROM screenshots WHERE character_id=? ORDER BY taken_at DESC LIMIT 1",
                               (character_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "no screenshots for this character (the player has to turn on screenshot upload in the sync program)")
            age = max(0, int((datetime.now(timezone.utc) - _dt(row["taken_at"])).total_seconds()))
            if max_age is not None and age > max_age:
                raise HTTPException(404, f"the newest screenshot is {age} seconds old, more than max_age")
            return row, age, shots.describe(conn, row)

    @app.get("/api/v1/characters/{character_id}/screenshots/latest")
    def latest_screenshot(character_id: str, max_age: Optional[int] = Query(None, ge=0, description="seconds; older than this counts as none"),
                          scope: Optional[str] = Depends(can_read)):
        """The character's newest screenshot: what the player saw a moment ago.

        When it was taken, `age_seconds` (how long ago), where and what was going on (`place`,
        `moment`), and `image`, the address of the picture itself
        (JPEG, 1920 wide; `thumb` is a small one). With `max_age`, a screenshot older than that
        is answered with 404, so an assistant never describes a scene that is long gone.

        `place.source` says how sure the place is: `screenshot` is read from the picture itself
        (an AI screenshot, F12, codes the position into it: the same as its panel shows, from the
        moment it was taken), `ai_screenshot` from the addon's record of that key press, `events`
        the nearest recorded position, `seconds_off` away (the addon's records reach the server
        only after saving, so this one can be well behind). `facing` is degrees clockwise from north.

        Screenshots arrive a few seconds after the player takes one (Print Screen in the game),
        and only once the player has turned on screenshot upload in the sync program."""
        row, age, out = newest(character_id, scope, max_age)
        out.update(age_seconds=age, image=f"/api/v1/screenshots/{row['id']}/image", thumb=f"/api/v1/screenshots/{row['id']}/thumb")
        if getattr(scope, "sections", None) is not None and "location" not in scope.sections:
            out["place"] = None
        return out

    @app.get("/api/v1/characters/{character_id}/screenshots/latest/image",
             responses={200: {"content": {"image/jpeg": {}}, "description": "the picture"}})
    def latest_screenshot_image(character_id: str, max_age: Optional[int] = Query(None, ge=0, description="seconds; older than this counts as none"),
                                scope: Optional[str] = Depends(can_read)):
        """The character's newest screenshot itself, as JPEG: for a tool that looks at the picture
        straight away. `X-Taken-At` and `X-Age-Seconds` say when it was taken. Same `max_age` as above."""
        row, age, _ = newest(character_id, scope, max_age)
        path = shots.path(row["id"])
        if not os.path.isfile(path):
            raise HTTPException(404, "no such screenshot")
        return FileResponse(path, media_type="image/jpeg", headers={
            "Cache-Control": "no-store", "X-Taken-At": row["taken_at"], "X-Age-Seconds": str(age)})

    def scope_of(writer: Optional[str]):
        """Which characters' screenshots a token's choices are about: its own characters for a
        person's token; for the server's own, the characters that belong to nobody."""
        if writer:
            return "character_id IN (SELECT character_id FROM token_characters WHERE token=?)", (writer,)
        return "character_id NOT IN (SELECT character_id FROM token_characters)", ()

    def settings_of(writer: Optional[str]) -> Dict[str, Any]:
        where, args = scope_of(writer)
        with db() as conn:
            row = conn.execute("SELECT upload_screenshots, keep_screenshots, updated_at, auto_shot FROM sync_settings WHERE token=?",
                               (writer or "owner",)).fetchone()
            stored = conn.execute(f"SELECT COUNT(*) FROM screenshots WHERE {where}", args).fetchone()[0]
        try:
            auto = json.loads(row["auto_shot"]) if row and row["auto_shot"] else None
        except ValueError:
            auto = None
        return {"upload_screenshots": bool(row and row["upload_screenshots"]), "auto_shot": auto,
                "keep_screenshots": row["keep_screenshots"] if row else KEEP_DEFAULT,
                "screenshots_stored": stored, "updated_at": row["updated_at"] if row else None}

    def prune(writer: Optional[str]) -> int:
        """Delete this token's oldest screenshots beyond the number it keeps. Returns how many."""
        keep = settings_of(writer)["keep_screenshots"]
        where, args = scope_of(writer)
        with db() as conn:
            # a screenshot the AI notebook uses (knowledge.py), or one the player starred, is kept and not counted
            # a shared one too: its link would stop working
            kept = " AND COALESCE(starred, 0)=0 AND NOT EXISTS (SELECT 1 FROM shot_shares h WHERE h.shot_id=screenshots.id)" + (" AND COALESCE(kept, 0)=0" if "kept" in set(dbconn.columns(conn, "screenshots")) else "")
            gone = [r["id"] for r in conn.execute(f"SELECT id FROM screenshots WHERE {where}{kept} ORDER BY taken_at DESC", args)][keep:]
            conn.executemany("DELETE FROM screenshots WHERE id=?", [(i,) for i in gone])
            conn.executemany("DELETE FROM shot_shares WHERE shot_id=?", [(i,) for i in gone])
        for shot_id in gone:
            for thumb in (False, True):
                if os.path.isfile(shots.path(shot_id, thumb)):
                    os.remove(shots.path(shot_id, thumb))
        return len(gone)

    @app.get("/api/v1/sync-settings", include_in_schema=False)
    def get_sync_settings(writer: Optional[str] = Depends(can_write)):
        """What the sync program should do for this token's characters, and how many of their
        screenshots are here. Asked for by the sync program; uploading is off until the player
        turns it on, and the newest 50 screenshots are kept unless they choose another number."""
        return settings_of(writer)

    @app.put("/api/v1/sync-settings", include_in_schema=False)
    def put_sync_settings(body: SyncSettingsIn, writer: Optional[str] = Depends(can_write)):
        """Change one choice or more; one left out stays as it was. Keeping fewer screenshots
        deletes the oldest at once. `auto_shot` (the addon's 自動截圖) is taken only when it was
        chosen later than the one held (`at`), so the newest choice wins on every computer."""
        held = settings_of(writer)
        on = held["upload_screenshots"] if body.upload_screenshots is None else body.upload_screenshots
        keep = held["keep_screenshots"] if body.keep_screenshots is None else body.keep_screenshots
        with db() as conn:
            conn.execute(dbconn.upsert("sync_settings", ("token", "upload_screenshots", "keep_screenshots", "updated_at"), ("token",)), (writer or "owner", int(on), keep, _fmt(datetime.now(timezone.utc))))
            held_auto = held.get("auto_shot") or {}
            if body.auto_shot is not None and body.auto_shot.at > (held_auto.get("at") or 0):
                conn.execute("UPDATE sync_settings SET auto_shot=? WHERE token=?",
                             (json.dumps(body.auto_shot.model_dump() if hasattr(body.auto_shot, "model_dump") else body.auto_shot.dict()), writer or "owner"))
        prune(writer)
        return settings_of(writer)

    @app.put("/api/v1/screenshots/{shot_id}/star", include_in_schema=False)
    def star_screenshot(shot_id: str, body: StarIn, mine: Optional[frozenset] = Depends(keeper)):
        """Star a screenshot (or take the star off), from the album: a starred one is never deleted to keep
        the newest N, and is not counted in them. Taking the star off may delete it at once, when it is
        older than the newest N."""
        check_id(shot_id)
        with db() as conn:
            row = conn.execute("SELECT character_id FROM screenshots WHERE id=?", (shot_id,)).fetchone()
            if row is None or (mine is not None and row["character_id"] not in mine):
                raise HTTPException(404, "no such screenshot")
            conn.execute("UPDATE screenshots SET starred=? WHERE id=?", (int(body.starred), shot_id))
            owner = conn.execute("SELECT token FROM token_characters WHERE character_id=?", (row["character_id"],)).fetchone()
        gone = 0 if body.starred else prune(owner["token"] if owner else None)
        with db() as conn:
            still = conn.execute("SELECT 1 FROM screenshots WHERE id=?", (shot_id,)).fetchone() is not None
        return {"id": shot_id, "starred": body.starred and still, "deleted": not still, "pruned": gone}

    @app.put("/api/v1/screenshots/{shot_id}/frame", include_in_schema=False)
    def frame_screenshot(shot_id: str, body: FrameIn, mine: Optional[frozenset] = Depends(keeper)):
        """The frame the player looks at a picture in, in the album: what a friend's page says the author chose
        (作者選的). The player's own only."""
        check_id(shot_id)
        with db() as conn:
            row = conn.execute("SELECT character_id FROM screenshots WHERE id=?", (shot_id,)).fetchone()
            if row is None or (mine is not None and row["character_id"] not in mine):
                raise HTTPException(404, "no such screenshot")
            conn.execute("UPDATE screenshots SET frame=? WHERE id=?", (body.frame, shot_id))
        return {"id": shot_id, "frame": body.frame}

    def owner_of(conn, character_id: str) -> str:
        row = conn.execute("SELECT token FROM token_characters WHERE character_id=?", (character_id,)).fetchone()
        return row["token"] if row else "owner"

    def gallery_of(conn, owner: str) -> str:
        row = conn.execute("SELECT token FROM shot_galleries WHERE owner=?", (owner,)).fetchone()
        if row:
            return row["token"]
        token = secrets.token_urlsafe(9)
        conn.execute("INSERT INTO shot_galleries VALUES (?,?)", (owner, token))
        return token

    @app.put("/api/v1/screenshots/{shot_id}/share")
    def share_screenshot(shot_id: str, body: ShareIn, mine: Optional[frozenset] = Depends(keeper)):
        """Share a screenshot in a frame (or stop): each frame (and style) it is shared in has its own
        address, fixed from then on; shared again in the same frame, the same address. Stopping with a frame
        stops that one; without, every share of the picture. Anyone with a link sees the picture in that
        frame, where it was taken and, for a clean screenshot, its graphics settings and who took it (never
        health, guild, target or group). A shared one is never deleted to keep the newest N. Only the player may."""
        check_id(shot_id)
        frame = body.frame or "none"
        with db() as conn:
            row = conn.execute("SELECT character_id FROM screenshots WHERE id=?", (shot_id,)).fetchone()
            if row is None or (mine is not None and row["character_id"] not in mine):
                raise HTTPException(404, "no such screenshot")
            url = None
            if body.shared:
                had = conn.execute("SELECT token FROM shot_shares WHERE shot_id=? AND frame=?", (shot_id, frame)).fetchone()
                token = had["token"] if had else secrets.token_urlsafe(9)
                if not had:
                    conn.execute("INSERT INTO shot_shares VALUES (?,?,?,?)", (token, shot_id, frame, _fmt(datetime.now(timezone.utc))))
                url = f"/s/{token}"
                gallery_of(conn, owner_of(conn, row["character_id"]))
            elif body.frame:
                conn.execute("DELETE FROM shot_shares WHERE shot_id=? AND frame=?", (shot_id, frame))
            else:
                conn.execute("DELETE FROM shot_shares WHERE shot_id=?", (shot_id,))
            left = shots.shares_of(conn, shot_id)
            owner = conn.execute("SELECT token FROM token_characters WHERE character_id=?", (row["character_id"],)).fetchone()
        gone = 0 if left else prune(owner["token"] if owner else None)
        with db() as conn:
            still = conn.execute("SELECT 1 FROM screenshots WHERE id=?", (shot_id,)).fetchone() is not None
            gallery = conn.execute("SELECT token FROM shot_galleries WHERE owner=?", (owner["token"] if owner else "owner",)).fetchone()
        return {"id": shot_id, "shared": bool(url) and still, "url": url if still else None,
                "frame": frame if url else None, "shares": left if still else [], "deleted": not still, "pruned": gone,
                "gallery": f"/u/{gallery['token']}" if gallery and left and still else None}

    def shared_row(token: str):
        if not SHARE.match(token):
            raise HTTPException(404, "no such picture")
        with db() as conn:
            row = conn.execute("SELECT s.*, h.frame h_frame FROM shot_shares h JOIN screenshots s ON s.id=h.shot_id "
                               "WHERE h.token=?", (token,)).fetchone()
        if row is None or not os.path.isfile(shots.path(row["id"])):
            raise HTTPException(404, "no such picture")
        return row

    def shared_view(token: str) -> Dict[str, Any]:
        row = shared_row(token)
        with db() as conn:
            out = shots.public(conn, row)
            gallery = gallery_of(conn, owner_of(conn, row["character_id"]))
        out.update({"image": f"/s/{token}/image", "map": f"/s/{token}/map", "frame": row["h_frame"] or "none", "gallery": f"/u/{gallery}"})
        return out

    def gallery_view(token: str) -> Dict[str, Any]:
        """Everything one person shares, newest first: each share's address, its small picture, its frame,
        when and where, and which character. Nothing they have not shared."""
        if not SHARE.match(token):
            raise HTTPException(404, "no such page")
        with db() as conn:
            g = conn.execute("SELECT owner FROM shot_galleries WHERE token=?", (token,)).fetchone()
            if g is None:
                raise HTTPException(404, "no such page")
            mine = ("s.character_id IN (SELECT character_id FROM token_characters WHERE token=?)", (g["owner"],)) \
                if g["owner"] != "owner" else ("s.character_id NOT IN (SELECT character_id FROM token_characters)", ())
            rows = conn.execute(f"SELECT s.*, h.token h_token, h.frame h_frame FROM shot_shares h JOIN screenshots s ON s.id=h.shot_id "
                                f"WHERE {mine[0]} ORDER BY s.taken_at DESC, h.created_at DESC LIMIT 300", mine[1]).fetchall()
            items, names = [], {}
            for r in rows:
                if not os.path.isfile(shots.path(r["id"])):
                    continue
                d = shots.describe(conn, r, True)
                place = d.get("place") or {}
                clean = d.get("clean") or {}
                who = shots.public_who(conn, r, clean)
                if not (names.get(r["character_id"]) or {}).get("name"):
                    names[r["character_id"]] = {k: who[k] for k in ("name", "level", "race", "class") if k in who}
                items.append({"url": f"/s/{r['h_token']}", "thumb": f"/s/{r['h_token']}/thumb", "frame": r["h_frame"],
                              "taken_at": d["taken_at"], "zone": clean.get("zone_name") or place.get("zone"),
                              "subzone": clean.get("subzone"), "character": who.get("name"), "width": d["width"], "height": d["height"]})
        return {"characters": [w for w in names.values()], "items": items}

    @app.get("/api/v1/shared/gallery/{token}", include_in_schema=False)
    def shared_gallery(token: str):
        return gallery_view(token)

    @app.get("/u/{token}", include_in_schema=False)
    def shared_gallery_page(token: str):
        heads = {"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"}
        with open(os.path.join(os.path.dirname(__file__), "gallery.html"), encoding="utf-8") as fh:
            text = fh.read()
        try:
            v = gallery_view(token)
        except HTTPException:
            return HTMLResponse(text, status_code=404, headers=heads)
        names = "、".join(c["name"] for c in v["characters"] if c.get("name")) or "冒險者"
        title = html.escape(f"{names} 的截圖分享", quote=True)
        return HTMLResponse(text.replace("<title>冒險截圖分享</title>", f"<title>{title}</title>\n"
                                         f'<meta property="og:title" content="{title}">', 1), headers=heads)

    @app.get("/s/{token}/thumb", include_in_schema=False)
    def shared_shot_thumb(token: str):
        row = shared_row(token)
        path = shots.path(row["id"], True)
        return FileResponse(path if os.path.isfile(path) else shots.path(row["id"]), media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"})

    @app.get("/api/v1/shared/shot/{token}", include_in_schema=False)
    def shared_shot(token: str):
        return shared_view(token)

    @app.get("/s/{token}/image", include_in_schema=False)
    def shared_shot_image(token: str):
        return FileResponse(shots.path(shared_row(token)["id"]), media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"})

    @app.get("/s/{token}/map", include_in_schema=False)
    def shared_shot_map(token: str):
        spot = (shared_view(token).get("place") or {}).get("spot")
        path = os.path.join(shots.maps_dir or "", f"{spot['map_id']}.jpg") if spot else ""
        if not spot or not os.path.isfile(path):
            raise HTTPException(404, "no map for this picture")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/s/{token}", include_in_schema=False)
    def shared_shot_page(token: str, request: Request):
        heads = {"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"}
        with open(os.path.join(os.path.dirname(__file__), "shot.html"), encoding="utf-8") as fh:
            text = fh.read()
        try:
            v = shared_view(token)
        except HTTPException:
            return HTMLResponse(text, status_code=404, headers=heads)
        env = os.environ.get("AH_PUBLIC_URL", "").strip().rstrip("/")
        if env:
            base = env
        else:
            proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
            base = f"{proto}://{request.headers.get('x-forwarded-host') or request.headers.get('host') or request.url.netloc}"
        who = v["character"]
        title = " · ".join(str(x) for x in (who.get("name"), (v.get("place") or {}).get("zone")) if x) or "冒險截圖"
        e = lambda t: html.escape(str(t), quote=True)
        meta = "\n".join([
            '<meta property="og:type" content="website">', '<meta property="og:site_name" content="冒險紀錄">',
            f'<meta property="og:title" content="{e(title)}">', f'<meta property="og:url" content="{e(base + "/s/" + token)}">',
            f'<meta property="og:image" content="{e(base + v["image"])}">',
            *([f'<meta property="og:image:width" content="{v["width"]}">', f'<meta property="og:image:height" content="{v["height"]}">']
              if v.get("width") and v.get("height") else []),
            '<meta name="twitter:card" content="summary_large_image">'])
        return HTMLResponse(text.replace("<title>冒險截圖</title>", f"<title>{e(title)}</title>\n{meta}", 1), headers=heads)

    @app.get("/api/v1/screenshots/{shot_id}/image")
    def get_image(shot_id: str, scope: Optional[str] = Depends(can_read)):
        """A screenshot at full size, as JPEG."""
        return serve(shot_id, False, scope)

    @app.get("/api/v1/screenshots/{shot_id}/thumb")
    def get_thumb(shot_id: str, scope: Optional[str] = Depends(can_read)):
        """A screenshot's small preview, as JPEG."""
        return serve(shot_id, True, scope)

    return shots
