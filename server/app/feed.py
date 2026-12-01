"""冒險動態: a character's own feed, written by itself. What a character did is cut into stretches of play,
and each stretch worth telling becomes a post: a picture a model paints, a few lines a model writes
as the character, and the numbers of the stretch as the game recorded them.

When a post is made (nobody presses anything):

* a stretch of play ends where nothing was recorded for GAP (45 minutes); a stretch is told once it
  has ended, and only if something happened in it (worth): a level, a boss, an achievement, two
  quests or ten kills. That post is its 日記 (diary);
* a long stretch (LONG, two hours) is also looked into: every dungeon run in it with a boss fought
  is a 副本戰報 of its own (runs of the same dungeon one after another are one post), and the
  levels gained in it are one 里程碑.

Only the characters the owner switched on are told (settings, kept with the narration's:
feed_characters), and only stretches of the last few days, so switching a character on does not
tell its whole past. What a post needs from outside is asked for with the narration's own
language-model settings (studio.py): the words from its model, the picture from `feed_image_model`
through the same chat-completions address (Poe answers with the picture's address). What is sent
out: the character's name, race and class, the names of the party's members, and what they did.
Never chat. A post that could not be made is tried again a few times, then left as failed.

Who reads the feed: the person whose characters they are (their sync tokens, their signed-in
browser) and the server's own tokens. Not sharing links, voice tokens or friends.
"""
import io
import json
import os
import re
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import narration
from .admin import local_only

HERE = os.path.dirname(os.path.abspath(__file__))
GAP = 45 * 60                 # seconds with nothing recorded that end a stretch of play
LONG = 2 * 3600               # a stretch this long is also looked into for posts of its own
DAYS = 3                      # how far back stretches are told by themselves
TRIES = 3
EVERY = 300                   # seconds between two looks for stretches that ended
IDLE = ("WEATHER_CHANGED", "CHAT_MESSAGE", "SESSION_START", "MAP_RECT", "MAP_SCREENSHOT", "AI_SCREENSHOT")   # not play
KINDS = {"diary": "日記", "dungeon": "副本戰報", "level": "里程碑"}
DEFAULTS = {"feed_characters": "[]", "feed_auto": "1", "feed_image_model": "nano-banana-2",
            "feed_image_style": "Square 1:1 painterly fantasy MMORPG illustration, cinematic lighting, like a snapshot posted "
                                "to a social feed. No text, no letters, no UI, no watermark."}
CLASSES = {"DRUID": "德魯伊", "HUNTER": "獵人", "PALADIN": "聖騎士", "PRIEST": "牧師", "WARRIOR": "戰士", "MAGE": "法師",
           "ROGUE": "盜賊", "WARLOCK": "術士", "SHAMAN": "薩滿"}
FILE = re.compile(r"^[0-9a-f]{32}\.jpg$")
SYSTEM = "你替一個《魔獸世界》角色經營他自己的社群動態。照使用者給的資料寫。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。"
RULES = """## 要做的事
上面是這個角色一段遊戲時間裡實際發生的事。替他寫一則貼文，回傳：
{"caption": "貼文的文字", "tags": ["標籤", "標籤"], "image": "an English description of the picture"}
- `caption`：用這個角色自己的口吻（第一人稱「我」），像玩家發在 IG 的近況，繁體中文、臺灣用語，口語、可以自嘲，
  80 到 180 個字，可以分兩段（用 \\n\\n）。不要用表情符號，不要用「——」。
- 只寫資料裡有的事。數字、名字、地名照資料寫，不要自己加；資料沒說的（誰補血、誰拉怪、心情以外的細節）不要編。
- 挑這一段最值得說的一兩件事寫，不要把資料從頭念一遍；底下的數字頁面會另外列出來。
- `tags`：3 到 5 個，不要加 #，每個八個字以內。
- `image`：一張圖的英文描述，60 到 110 個英文字，只畫這一段裡最有畫面的一個場景：在哪裡（地方的樣子）、角色在做什麼、
  對手是什麼、身邊有誰（幾個人、什麼職業）、天氣和光線。角色的種族和職業照資料；德魯伊戰鬥時畫成熊或豹的形態。
  不要寫畫風，不要要求任何文字出現在圖裡，不要寫角色或玩家的名字。
"""


class SettingsIn(BaseModel):
    characters: Optional[List[str]] = Field(None, max_length=50, description="the characters told, by id")
    auto: Optional[bool] = None
    image_model: Optional[str] = Field(None, min_length=1, max_length=120)
    image_style: Optional[str] = Field(None, min_length=1, max_length=600)


def _at(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _z(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def coins(copper: int) -> str:
    """Money as the game says it: 23612 -> 2 金 36 銀."""
    n = abs(int(copper))
    g, s, c = n // 10000, n // 100 % 100, n % 100
    return " ".join(x for x in (f"{g} 金" if g else "", f"{s} 銀" if s else "", f"{c} 銅" if c and not g else "") if x) or "0"


def stretches(events: List[Tuple[datetime, str, Dict[str, Any]]], gap: int = GAP) -> List[List[Tuple[datetime, str, Dict[str, Any]]]]:
    """The events (in order of time) cut where nothing was played for `gap` seconds. What is not play
    (IDLE) neither starts nor continues a stretch, but stays in the one it falls in."""
    out: List[List[Tuple[datetime, str, Dict[str, Any]]]] = []
    last: Optional[datetime] = None
    for e in events:
        played = e[1] not in IDLE
        if last is None or (e[0] - last).total_seconds() > gap:
            if not played:
                continue
            out.append([])
        out[-1].append(e)
        if played:
            last = e[0]
    return out


def runs(part: List[Tuple[datetime, str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """The dungeon visits of a stretch in which a boss was fought: [{name, start, end, bosses}], visits to
    the same dungeon one after another as one (a reset, a walk back in after a wipe)."""
    out: List[Dict[str, Any]] = []
    now: Optional[Dict[str, Any]] = None

    def close(t: datetime) -> None:
        nonlocal now
        if now and now["bosses"]:
            now["end"] = t
            if out and out[-1]["name"] == now["name"]:
                out[-1]["end"], out[-1]["bosses"], out[-1]["times"] = t, out[-1]["bosses"] + now["bosses"], out[-1]["times"] + 1
            else:
                out.append(now)
        now = None
    for t, kind, p in part:
        if kind == "INSTANCE_ENTERED":
            close(t)
            now = {"name": p.get("name") or "副本", "start": t, "end": t, "bosses": 0, "times": 1}
        elif kind == "GROUP_ENCOUNTER" and now:
            now["bosses"] += 1
        elif kind == "INSTANCE_LEFT":
            close(t)
    if part:
        close(part[-1][0])
    return out


def facts(part: List[Tuple[datetime, str, Dict[str, Any]]], who: Dict[str, Any]) -> Dict[str, Any]:
    """What happened in these events, counted: the numbers a post shows and a writer is told."""
    me = who.get("name") or "我"
    kills: Counter = Counter()
    zones: Counter = Counter()
    order: List[str] = []
    f: Dict[str, Any] = {"started_at": _z(part[0][0]), "ended_at": _z(part[-1][0]), "levels": [], "quests": [], "deaths": [],
                         "fights": [], "dungeons": [], "party": [], "loot": [], "trades": [], "achievements": [], "weather": None}
    money: List[int] = []
    party: Dict[str, Dict[str, Any]] = {}
    skies: List[Tuple[Optional[str], str]] = []
    level, flying = None, False
    for t, kind, p in part:
        zone = p.get("zone_name")
        if kind in ("FLIGHT_STARTED", "FLIGHT_ENDED"):
            flying = kind == "FLIGHT_STARTED"
        # where the stretch was spent: something done there counts for more than standing there, flown over for nothing
        if zone and (kind in ("MOB_KILLED", "QUEST_COMPLETED", "PLAYER_DIED") or (kind == "LOCATION_SAMPLE" and not flying)):
            zones[zone] += 1 if kind == "LOCATION_SAMPLE" else 3
            if zone not in order:
                order.append(zone)
        if kind == "MOB_KILLED":
            kills[p.get("monster_name") or "?"] += 1
            level = level or p.get("player_level")
        elif kind == "LEVEL_UP" and p.get("level"):
            f["levels"].append({"level": p["level"], "at": _z(t)})
        elif kind == "QUEST_COMPLETED" and p.get("quest_name"):
            f["quests"].append(p["quest_name"])
        elif kind == "PLAYER_DIED":
            f["deaths"].append({"at": _z(t), "zone": zone})
        elif kind == "MONEY_CHANGED" and isinstance(p.get("total"), int):
            if not money:
                money.append(p["total"] - (p.get("delta") or 0))        # what there was before the first change
            money.append(p["total"])
        elif kind == "GROUP_ENCOUNTER" and p.get("name"):
            def named(d: Any) -> Dict[str, int]:
                return {(k or me): int(v) for k, v in (d or {}).items() if isinstance(v, (int, float))}
            f["fights"].append({"name": p["name"], "won": bool(p.get("success")), "seconds": p.get("duration"), "at": _z(t),
                                "damage": named(p.get("damage")), "healing": named(p.get("healing")), "taken": named(p.get("taken"))})
        elif kind in ("GROUP_JOINED", "GROUP_MEMBER_JOINED"):
            for m in (p.get("members") or [p]):
                if m.get("name"):
                    old = party.get(m["name"], {})
                    party[m["name"]] = {"name": m["name"], "class": m.get("class") or old.get("class"), "level": m.get("level") or old.get("level")}
        elif kind == "ITEM_LOOTED" and p.get("item_name") and ((p.get("quality") or 0) >= 2 or (p.get("sell_price") or 0) >= 1000):
            f["loot"].append({"name": p["item_name"], "price": p.get("sell_price") or 0})
        elif kind == "TRADE_COMPLETED" and p.get("with"):
            got = [i.get("name") for i in (p.get("got") or {}).get("items") or [] if i.get("name")]
            gave = [i.get("name") for i in (p.get("gave") or {}).get("items") or [] if i.get("name")]
            f["trades"].append({"with": p["with"], "got": got, "gave": gave})
        elif kind == "ACHIEVEMENT_EARNED" and p.get("name"):
            f["achievements"].append(p["name"])
        elif kind == "WEATHER_CHANGED" and p.get("weather") and p["weather"] != "clear" and not flying:
            skies.append((zone, p["weather"]))
    seen = {x["name"]: x for x in sorted(f["loot"], key=lambda x: x["price"])}          # one of each, the dearest first
    f["loot"] = sorted(seen.values(), key=lambda x: -x["price"])[:6]
    f["dungeons"] = [{"name": r["name"], "bosses": r["bosses"], "times": r["times"],
                      "minutes": round((r["end"] - r["start"]).total_seconds() / 60)} for r in runs(part)]
    f["minutes"] = round((part[-1][0] - part[0][0]).total_seconds() / 60)
    f["kills"], f["top_kills"] = sum(kills.values()), [[n, c] for n, c in kills.most_common(5)]
    f["zones"] = [z for z in order if zones[z] >= 3][:8] or order[:3]
    f["main_zones"] = [z for z, _ in zones.most_common(2)]
    f["weather"] = next((w for z, w in skies if z is None or z in f["zones"]), None)       # the weather where it was played
    f["money"] = money[-1] - money[0] if len(money) > 1 else 0
    f["party"] = list(party.values())[:9]
    up = [x["level"] for x in f["levels"]]
    f["level_to"] = max(up) if up else (level or who.get("level"))
    f["level_from"] = min(up) - 1 if up else f["level_to"]
    return f


def company(part: List[Tuple[datetime, str, Dict[str, Any]]], a: datetime, b: datetime) -> set:
    """The names of the party's members who were in it at some time between `a` and `b`."""
    came: Dict[str, datetime] = {}
    there: set = set()
    for t, kind, p in part:
        if t > b:
            break
        if kind in ("GROUP_JOINED", "GROUP_MEMBER_JOINED"):
            for m in (p.get("members") or [p]):
                if m.get("name"):
                    came.setdefault(m["name"], t)
        elif kind == "GROUP_MEMBER_LEFT" and p.get("name") in came:
            if t >= a:
                there.add(p["name"])
            del came[p["name"]]
        elif kind == "GROUP_LEFT":
            if t >= a:
                there |= set(came)
            came.clear()
    return there | set(came)


def worth(f: Dict[str, Any]) -> bool:
    """Whether a stretch has anything to tell."""
    return bool(f["levels"] or f["fights"] or f["achievements"] or len(f["quests"]) >= 2 or f["kills"] >= 10)


def planned(part: List[Tuple[datetime, str, Dict[str, Any]]], who: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The posts a finished stretch gives: [{kind, started_at, ended_at, title, facts}], its diary first; none
    for a stretch with nothing to tell."""
    f = facts(part, who)
    if not worth(f):
        return []
    out = [{"kind": "diary", "started_at": f["started_at"], "ended_at": f["ended_at"], "title": "、".join(f["main_zones"]) or "冒險", "facts": f}]
    if (part[-1][0] - part[0][0]).total_seconds() < LONG:
        return out
    for r in runs(part):
        inside = [e for e in part if r["start"] <= e[0] <= r["end"]]
        before = [x["level"] for x in f["levels"] if _at(x["at"]) < r["start"]]
        g = facts(inside, {**who, "level": max(before) if before else f["level_from"]})
        there = company(part, r["start"], r["end"])     # they joined before the door, so the visit itself does not name them
        g["party"] = [m for m in f["party"] if m["name"] in there]
        out.append({"kind": "dungeon", "started_at": _z(r["start"]), "ended_at": _z(r["end"]), "title": r["name"], "facts": g})
    if f["levels"]:
        out.append({"kind": "level", "started_at": f["levels"][0]["at"], "ended_at": f["levels"][-1]["at"],
                    "title": f"升到 {f['level_to']} 級", "facts": f})
    return out


def brief(post: Dict[str, Any], who: Dict[str, Any], tz: float = 8) -> str:
    """What the writer of a post is told: who the character is and what happened, as text."""
    f = post["facts"]

    def hm(ts: str) -> str:
        return (_at(ts) + timedelta(hours=tz)).strftime("%H:%M")

    def rank(d: Dict[str, int]) -> str:
        return "、".join(f"{n} {v}" for n, v in sorted(d.items(), key=lambda x: -x[1])[:6])
    day = (_at(f["started_at"]) + timedelta(hours=tz)).strftime("%m 月 %d 日")
    lines = [f"## 角色\n{who.get('name')}，{who.get('race') or ''} {CLASSES.get(who.get('class') or '', who.get('class') or '')}，現在 {f['level_to']} 級。",
             f"## 這則貼文\n種類：{KINDS[post['kind']]}（{post['title']}）。"
             + {"diary": "寫這一整段遊戲時間。", "dungeon": "只寫這個副本裡的事。",
                "level": f"主題是升級：從 {f['level_from']} 級到 {f['level_to']} 級，寫升級的那一刻和怎麼升上來的。"}[post["kind"]],
             f"## 發生的事（{day} {hm(f['started_at'])} 到 {hm(f['ended_at'])}，共 {f['minutes']} 分鐘）"]
    if f["zones"]:
        lines.append("到過（照順序）：" + " → ".join(f["zones"]))
    if f["weather"]:
        lines.append(f"天氣：{ {'rain': '下雨', 'snow': '下雪', 'storm': '沙暴'}.get(f['weather'], f['weather']) }")
    if f["party"]:
        lines.append("同行：" + "、".join(f"{m['name']}（{m.get('level') or '?'} 級{CLASSES.get(m.get('class') or '', '')}）" for m in f["party"]))
    for d in f["dungeons"]:
        lines.append(f"副本：{d['name']}，進去 {d['times']} 趟，打了 {d['bosses']} 場首領戰，共 {d['minutes']} 分鐘")
    for x in f["fights"][:12]:
        lines.append(f"- {hm(x['at'])} 首領 {x['name']}：{'打倒' if x['won'] else '失敗'}，{x['seconds']} 秒；傷害 {rank(x['damage'])}"
                     + (f"；治療 {rank(x['healing'])}" if x["healing"] else "") + (f"；承受傷害 {rank(x['taken'])}" if x["taken"] else ""))
    for x in f["levels"]:
        lines.append(f"- {hm(x['at'])} 升到 {x['level']} 級")
    for x in f["deaths"]:
        lines.append(f"- {hm(x['at'])} 陣亡（{x['zone'] or '不明'}）")
    if f["kills"]:
        lines.append(f"擊殺 {f['kills']} 隻，最多的是：" + "、".join(f"{n} {c}" for n, c in f["top_kills"]))
    if f["quests"]:
        lines.append(f"完成任務 {len(f['quests'])} 個：" + "、".join(f["quests"][:14]))
    if f["loot"]:
        lines.append("拿到：" + "、".join(x["name"] for x in f["loot"]))
    for x in f["trades"][:4]:
        lines.append(f"和 {x['with']} 交易" + (f"，拿到 {'、'.join(x['got'])}" if x["got"] else "") + (f"，給了 {'、'.join(x['gave'])}" if x["gave"] else ""))
    if f["achievements"]:
        lines.append("成就：" + "、".join(f["achievements"]))
    if f["money"]:
        lines.append(f"身上的錢{'多' if f['money'] > 0 else '少'}了 {coins(f['money'])}")
    return "\n".join(lines) + "\n\n" + RULES


def paint(cfg: Dict[str, str], prompt: str) -> bytes:
    """A picture from a service that paints through the chat-completions protocol and answers with the
    picture's address (Poe's image models)."""
    import httpx
    r = httpx.post(cfg["llm_base"].rstrip("/") + "/chat/completions", timeout=600, headers={"Authorization": f"Bearer {cfg['llm_key']}"},
                   json={"model": cfg["feed_image_model"], "messages": [{"role": "user", "content": prompt}]})
    if r.status_code != 200:
        raise RuntimeError(f"出圖服務回了 {r.status_code}：{r.text[:300]}")
    found = re.search(r"https://[^\s)\"']+", str(r.json()["choices"][0]["message"].get("content") or ""))
    if not found:
        raise RuntimeError("出圖服務沒有回傳圖片的網址")
    got = httpx.get(found.group(0), timeout=120, follow_redirects=True)
    if got.status_code != 200 or not got.content:
        raise RuntimeError(f"圖片抓不下來（{got.status_code}）")
    return got.content


def as_jpeg(data: bytes, side: int = 1080) -> bytes:
    """The picture as a JPEG no larger than `side`: what a model gives is a few megabytes of PNG."""
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((side, side))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=86)
    return out.getvalue()


def register(app, db, reader: Callable, folder: str, llm: Optional[Callable] = None, painter: Optional[Callable] = None) -> Callable:
    """`reader`: a dependency giving the characters a request may read the feed of (None: every one).
    Returns `tick`, one look for stretches to tell (the server takes it by itself every few minutes)."""
    from .studio import chat, parse
    llm, painter = llm or chat, painter or paint
    only = [Depends(local_only)]
    busy = threading.Lock()
    state: Dict[str, Any] = {"last": None, "error": None}
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS feed_posts (id TEXT PRIMARY KEY, character_id TEXT NOT NULL, kind TEXT NOT NULL, "
                     "started_at TEXT NOT NULL, ended_at TEXT NOT NULL, title TEXT, facts TEXT NOT NULL, caption TEXT, tags TEXT, "
                     "image_prompt TEXT, image TEXT, state TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, error TEXT, "
                     "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE (character_id, kind, started_at))")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_feed_char_time ON feed_posts(character_id, ended_at)")

    def config(conn) -> Dict[str, str]:
        keys = ("llm_base", "llm_key", "llm_model", *DEFAULTS)
        return {k: narration.setting(conn, k, DEFAULTS.get(k, "https://api.poe.com/v1" if k == "llm_base" else "")) or "" for k in keys}

    def told(cfg: Dict[str, str]) -> List[str]:
        try:
            return [c for c in json.loads(cfg["feed_characters"]) if isinstance(c, str)]
        except ValueError:
            return []

    def who_is(conn, cid: str) -> Dict[str, Any]:
        r = conn.execute("SELECT name, full_name, race, class, level FROM characters WHERE id=?", (cid,)).fetchone()
        return dict(r) if r else {"name": None}

    def look(conn, cid: str, now: datetime, days: float) -> int:
        """Note the posts of the character's stretches that ended and are not noted yet. How many."""
        since = now - timedelta(days=days)
        rows = conn.execute("SELECT timestamp, event_type, payload_json FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? "
                            "ORDER BY timestamp, event_id", (cid, _z(since - timedelta(days=1)), _z(now))).fetchall()
        events = [(_at(r["timestamp"]), r["event_type"], json.loads(r["payload_json"])) for r in rows]
        who, made = who_is(conn, cid), 0
        for part in stretches(events):
            if part[0][0] < since or (now - max(e[0] for e in part if e[1] not in IDLE)).total_seconds() <= GAP:
                continue                             # began before what is looked at (maybe cut), or still being played
            a, b = _z(part[0][0]), _z(part[-1][0])
            if conn.execute("SELECT 1 FROM feed_posts WHERE character_id=? AND kind='diary' AND started_at<=? AND ended_at>=?", (cid, b, a)).fetchone():
                continue                             # told already (also when late events moved its ends a little)
            for p in planned(part, who):
                made += conn.execute("INSERT OR IGNORE INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, state, created_at, updated_at) "
                                     "VALUES (?,?,?,?,?,?,?,'pending',?,?)", (uuid.uuid4().hex, cid, p["kind"], p["started_at"], p["ended_at"], p["title"],
                                                                              json.dumps(p["facts"], ensure_ascii=False), _z(now), _z(now))).rowcount
        return made

    def make(post_id: str) -> None:
        """Write and paint one noted post."""
        with db() as conn:
            row = conn.execute("SELECT * FROM feed_posts WHERE id=?", (post_id,)).fetchone()
            if row is None:
                return
            cfg, who = config(conn), who_is(conn, row["character_id"])
            conn.execute("UPDATE feed_posts SET tries=tries+1 WHERE id=?", (post_id,))
        try:
            if not cfg["llm_key"] or not cfg["llm_model"]:
                raise RuntimeError("旁白後台還沒有設定語言模型的金鑰和模型")
            post = {"kind": row["kind"], "title": row["title"], "facts": json.loads(row["facts"])}
            got = parse(llm(cfg, SYSTEM, brief(post, who)), None)
            caption, scene = str(got.get("caption") or "").strip()[:1200], str(got.get("image") or "").strip()[:1500]
            if not caption or not scene:
                raise RuntimeError("模型的回答裡沒有 caption 或 image")
            tags = [str(t).lstrip("#＃").strip()[:16] for t in (got.get("tags") or []) if str(t).strip()][:5]
            name = uuid.uuid4().hex + ".jpg"
            data = as_jpeg(painter(cfg, cfg["feed_image_style"].strip() + " " + scene))
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, name), "wb") as fh:
                fh.write(data)
            with db() as conn:
                old = conn.execute("SELECT image FROM feed_posts WHERE id=?", (post_id,)).fetchone()
                conn.execute("UPDATE feed_posts SET caption=?, tags=?, image_prompt=?, image=?, state='ready', error=NULL, updated_at=? WHERE id=?",
                             (caption, json.dumps(tags, ensure_ascii=False), scene, name, _z(datetime.now(timezone.utc)), post_id))
            if old and old["image"] and old["image"] != name:
                try:
                    os.remove(os.path.join(folder, old["image"]))
                except OSError:
                    pass
        except Exception as e:                       # kept with the post: the next look tries it again
            with db() as conn:
                conn.execute("UPDATE feed_posts SET state='failed', error=?, updated_at=? WHERE id=?",
                             (f"{type(e).__name__}: {e}"[:600], _z(datetime.now(timezone.utc)), post_id))

    def tick(now: Optional[datetime] = None, days: float = DAYS) -> Dict[str, int]:
        """One look: note the posts of every told character's finished stretches, then make what is noted."""
        if not busy.acquire(blocking=False):
            return {"noted": 0, "made": 0, "busy": 1}
        try:
            now = now or datetime.now(timezone.utc)
            with db() as conn:
                noted = sum(look(conn, cid, now, days) for cid in told(config(conn)))
                todo = [r["id"] for r in conn.execute("SELECT id FROM feed_posts WHERE state='pending' OR (state='failed' AND tries<?) "
                                                      "ORDER BY started_at", (TRIES,))]
            for post_id in todo:
                make(post_id)
            with db() as conn:
                made = conn.execute(f"SELECT COUNT(*) FROM feed_posts WHERE state='ready' AND id IN ({','.join('?' * len(todo))})", todo).fetchone()[0] if todo else 0
            state.update(last=_z(datetime.now(timezone.utc)), error=None)
            return {"noted": noted, "made": made}
        except Exception as e:
            state.update(last=_z(datetime.now(timezone.utc)), error=f"{type(e).__name__}: {e}"[:300])
            raise
        finally:
            busy.release()

    def watch() -> None:
        def loop() -> None:
            import time
            while True:
                time.sleep(EVERY)
                try:
                    with db() as conn:
                        cfg = config(conn)
                    if cfg["feed_auto"] == "1" and told(cfg):
                        tick()
                except Exception:                    # the next look tries again; what went wrong is in the back office's answer
                    pass
        threading.Thread(target=loop, daemon=True).start()
    app.router.on_startup.append(watch)              # only a server that is really started looks by itself

    def shown(r) -> Dict[str, Any]:
        return {"id": r["id"], "character_id": r["character_id"], "name": r["full_name"] or r["name"], "class": r["class"], "kind": r["kind"],
                "kind_name": KINDS.get(r["kind"], r["kind"]), "title": r["title"], "started_at": r["started_at"], "ended_at": r["ended_at"],
                "caption": r["caption"], "tags": json.loads(r["tags"] or "[]"), "image": f"/api/v1/feed/images/{r['image']}" if r["image"] else None,
                "facts": json.loads(r["facts"])}

    @app.get("/api/v1/feed")
    def feed(mine: Optional[List[str]] = Depends(reader), character_id: Optional[str] = None,
             before: Optional[str] = Query(None, description="`ended_at` of the last post of the page before"), limit: int = Query(20, ge=1, le=50)):
        """冒險動態: the posts of the reader's characters, newest first. A post is `caption` (written as the
        character), `tags`, `image` (painted; fetch it with the same token) and `facts` (the numbers of that
        stretch of play). `kind`: diary (a stretch of play), dungeon (a dungeon in a long one), level."""
        where, args = ["p.state='ready'"], []
        if mine is not None:
            if not mine:
                return {"posts": [], "next": None}
            where.append(f"p.character_id IN ({','.join('?' * len(mine))})")
            args += list(mine)
        if character_id:
            where.append("p.character_id=?")
            args.append(character_id)
        if before:
            where.append("p.ended_at<?")
            args.append(before)
        with db() as conn:
            rows = conn.execute("SELECT p.*, c.name, c.full_name, c.class FROM feed_posts p LEFT JOIN characters c ON c.id=p.character_id WHERE "
                                + " AND ".join(where) + " ORDER BY p.ended_at DESC, p.kind LIMIT ?", (*args, limit + 1)).fetchall()
        posts = [shown(r) for r in rows[:limit]]
        return {"posts": posts, "next": posts[-1]["ended_at"] if len(rows) > limit else None}

    @app.get("/api/v1/feed/images/{name}")
    def picture(name: str, mine: Optional[List[str]] = Depends(reader)):
        """A post's picture (JPEG), for whoever may read the post."""
        if not FILE.match(name):
            raise HTTPException(404, "no such picture")
        with db() as conn:
            row = conn.execute("SELECT character_id FROM feed_posts WHERE image=?", (name,)).fetchone()
        path = os.path.join(folder, name)
        if row is None or (mine is not None and row["character_id"] not in mine) or not os.path.isfile(path):
            raise HTTPException(404, "no such picture")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/feed", include_in_schema=False)
    def page():
        return FileResponse(os.path.join(HERE, "feed.html"), media_type="text/html", headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------ the owner's side (local network only)
    @app.get("/api/v1/admin/feed", include_in_schema=False, dependencies=only)
    def overview():
        with db() as conn:
            cfg = config(conn)
            on = set(told(cfg))
            chars = [{"id": r["id"], "name": r["full_name"] or r["name"], "level": r["level"], "on": r["id"] in on}
                     for r in conn.execute("SELECT id, name, full_name, level FROM characters ORDER BY updated_at DESC")]
            posts = [{k: r[k] for k in ("id", "character_id", "kind", "title", "started_at", "ended_at", "state", "tries", "error")}
                     for r in conn.execute("SELECT * FROM feed_posts ORDER BY ended_at DESC LIMIT 100")]
        return {"auto": cfg["feed_auto"] == "1", "image_model": cfg["feed_image_model"], "image_style": cfg["feed_image_style"],
                "writer": {"model": cfg["llm_model"], "key": bool(cfg["llm_key"])}, "characters": chars, "posts": posts,
                "running": busy.locked(), **state}

    @app.put("/api/v1/admin/feed", include_in_schema=False, dependencies=only)
    def settings(body: SettingsIn):
        with db() as conn:
            def keep(key: str, value: str) -> None:
                conn.execute("INSERT INTO narration_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            if body.characters is not None:
                known = {r["id"] for r in conn.execute("SELECT id FROM characters")}
                if set(body.characters) - known:
                    raise HTTPException(404, "no such character")
                keep("feed_characters", json.dumps(sorted(set(body.characters))))
            if body.auto is not None:
                keep("feed_auto", "1" if body.auto else "0")
            if body.image_model is not None:
                keep("feed_image_model", body.image_model.strip())
            if body.image_style is not None:
                keep("feed_image_style", body.image_style.strip())
        return overview()

    @app.post("/api/v1/admin/feed/run", include_in_schema=False, dependencies=only)
    def run(days: float = Query(DAYS, gt=0, le=60), wait: bool = False):
        """Look now, `days` back (the way to tell older stretches). Answers at once unless `wait`."""
        if busy.locked():
            raise HTTPException(409, "還在產生上一批貼文")
        if wait:
            return tick(days=days)
        threading.Thread(target=lambda: tick(days=days), daemon=True).start()
        return {"started": True}

    @app.post("/api/v1/admin/feed/posts/{post_id}/redo", include_in_schema=False, dependencies=only)
    def redo(post_id: str):
        """Write and paint a post again from the same facts (made at the next look, or by `run`)."""
        with db() as conn:
            if not conn.execute("UPDATE feed_posts SET state='pending', tries=0, error=NULL WHERE id=?", (post_id,)).rowcount:
                raise HTTPException(404, "no such post")
        return {"state": "pending"}

    @app.delete("/api/v1/admin/feed/posts/{post_id}", include_in_schema=False, dependencies=only)
    def hide(post_id: str):
        """Take a post off the feed. Its stretch stays noted, so it is not told again."""
        with db() as conn:
            row = conn.execute("SELECT image FROM feed_posts WHERE id=?", (post_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "no such post")
            conn.execute("UPDATE feed_posts SET state='hidden', image=NULL WHERE id=?", (post_id,))
        if row["image"]:
            try:
                os.remove(os.path.join(folder, row["image"]))
            except OSError:
                pass
        return {"state": "hidden"}

    return tick
