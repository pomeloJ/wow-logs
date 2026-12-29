"""封面戰報: one picture of a party session, for the preview a chat app shows of its link (og:image) and
for passing round on its own.

The picture is an HTML page (cover.html) with the session's facts in it, photographed by a headless Chrome
on the server; it is kept on disk until the facts change. What it shows, by weight: what the session was
(the dungeon, or where it was spent), how it went (runs, bosses, wipes), who was along (the game's party
frames: class colors and a role, 坦 / 補 / 火力, never a figure), one highlight, and a quiet footer.

The highlight is one of four kinds, picked from what the session has:
  faster   a later run of the same dungeon was quicker than the first (by a minute or more)
  nemesis  今晚的苦主: the monster felled most (8 or more), else the enemy that hit the party hardest
  oneshot  every boss down on the first try (3 or more), or one taken after wipes
  levelup  who went up a level
and taken in turn: a character's covers do not show the same kind twice running when another fits (a part
of a session is not turned against the session itself or its other parts). The
kind a finished session got is kept (cover_picks), so its picture does not change on a later look.
The 3D replay is never on it."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import quote
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from . import dbconn

VERSION = "3"                                 # bump when cover.html changes how a cover looks
SIZES = {"og": (1200, 630), "tall": (1080, 1350)}
NEWS_VERSION = "4"                            # bump when news.html changes how the paper looks
KINDS = ("faster", "nemesis", "oneshot", "levelup")
NUM = "零一兩三四五六七八九十"
WEEK = "一二三四五六日"
TEMPLATE = os.path.join(os.path.dirname(__file__), "cover.html")


def _at(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def cn(n: int) -> str:
    return NUM[n] if 0 <= n <= 10 else str(n)


def nth(n: int) -> str:
    """第二, not 第兩."""
    return "二" if n == 2 else cn(n)


def span(sec: float) -> str:
    h, m = divmod(int(round(sec / 60)), 60)
    return f"{h} 小時 {m} 分" if h else f"{m} 分"


def clock(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def gap(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    return f"{m} 分 {s} 秒" if m and s else f"{m} 分" if m else f"{s} 秒"


def _inside(ts: str, wins: List[Tuple[str, str]]) -> bool:
    return any(a <= ts <= b for a, b in wins)


# ---------------------------------------------------------------- what the session was

def runs_of(parts: List[Dict[str, Any]]) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """The dungeon the session spent most time in, and its runs in order."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for p in parts or []:
        if p.get("kind") == "dungeon" and p.get("name"):
            by.setdefault(p["name"], []).append(p)
    if not by:
        return None, []
    name = max(by, key=lambda n: sum(p.get("duration") or 0 for p in by[n]))
    return name, sorted(by[name], key=lambda p: p["started_at"])


def _point_before(maps: List[Dict[str, Any]], ts: str, skip: str = "") -> Optional[Dict[str, Any]]:
    """Where the recorder last was before a moment: the map and the spot (map percent)."""
    best = None
    for m in maps or []:
        if m.get("name") == skip:
            continue
        for p in m.get("points") or []:
            if p[0] <= ts and (best is None or p[0] > best[0]):
                best = (p[0], m, p[1], p[2])
    return {"map_id": best[1]["map_id"], "zone": best[1]["name"], "x": best[2], "y": best[3],
            "has_image": best[1].get("has_image")} if best else None


def _busiest(maps: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The map with most of the session's way on it, and the middle of that way."""
    ms = [m for m in maps or [] if m.get("points")]
    if not ms:
        return None
    m = max(ms, key=lambda m: len(m["points"]))
    xs, ys = [p[1] for p in m["points"]], [p[2] for p in m["points"]]
    return {"map_id": m["map_id"], "zone": m["name"], "x": sum(xs) / len(xs), "y": sum(ys) / len(ys),
            "has_image": m.get("has_image")}


def roles_of(meter: List[Dict[str, Any]]) -> Dict[str, str]:
    """坦, 補 and 火力 from what each took, healed and dealt; who did little of anything gets none."""
    out: Dict[str, str] = {}
    if len(meter) < 2:
        return out
    taken = sum(m.get("taken") or 0 for m in meter)
    top_dmg = max((m.get("damage") or 0 for m in meter), default=0)
    tank = max(meter, key=lambda m: m.get("taken") or 0)
    if len(meter) >= 3 and taken and (tank.get("taken") or 0) >= 0.35 * taken:
        out[tank["name"]] = "坦"
    healer = max(meter, key=lambda m: m.get("healing") or 0)
    heal = healer.get("healing") or 0
    # a healer heals a good part of what the hardest hitter deals, or heals more than they deal themselves
    # (a party of strong hunters can deal four times what the healer heals)
    if healer["name"] not in out and (heal >= max(1, 0.3 * top_dmg)
                                      or heal >= max(1, 0.1 * top_dmg) and heal > (healer.get("damage") or 0)):
        out[healer["name"]] = "補"
    for m in meter:
        if m["name"] not in out and (m.get("damage") or 0) >= 0.15 * top_dmg:
            out[m["name"]] = "火力"
    return out


def party_of(d: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The recorder and who was along, as party frames: tank, healer, then the rest in the group's order."""
    me = d.get("owner") or {}
    ups = [h.get("level") for h in d.get("highlights") or [] if h.get("type") == "LEVEL_UP" and h.get("level")]
    people = [{"name": me.get("name") or "我", "class": me.get("class"), "level": ups[-1] if ups else me.get("level")}]
    people += [{"name": m["name"], "class": m.get("class"), "level": m.get("level")} for m in d.get("members") or []]
    roles = roles_of((d.get("meter") or {}).get("members") or [])
    rank = {"坦": 0, "補": 1, "火力": 2}
    for p in people:
        p["role"] = roles.get(p["name"])
    return sorted(people, key=lambda p: rank.get(p["role"], 3))


# ---------------------------------------------------------------- the highlights it could show

def candidates(d: Dict[str, Any], parts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every highlight the session has, each with a weight; the best first."""
    out: List[Dict[str, Any]] = []
    name, runs = runs_of(parts)
    wins = [(r["started_at"], r["ended_at"]) for r in runs]

    # faster: the quickest later run against the first, when it got as far
    if len(runs) >= 2:
        first = runs[0]
        done = lambda r: len({b["name"] for b in r.get("bosses") or [] if b.get("success")})
        later = [r for r in runs[1:] if done(r) >= done(first)]
        best = min(later, key=lambda r: r["duration"]) if later else None
        if best and first["duration"] - best["duration"] >= 60:
            saved = first["duration"] - best["duration"]
            n = runs.index(best) + 1
            out.append({"kind": "faster", "score": 3 + min(saved / 300, 3), "label": f"第{nth(n)}趟快了",
                        "big": gap(saved), "runs": [{"label": f"第 {i + 1} 趟", "seconds": r["duration"],
                                                     "time": clock(r["duration"]), "best": r is best}
                                                    for i, r in enumerate(runs[:4])]})

    # oneshot: bosses down at the first try, or the one taken after wipes
    tries: Dict[Tuple[int, str], List[bool]] = {}
    for e in d.get("encounters") or []:
        run = next((i for i, (a, b) in enumerate(wins) if a <= e["timestamp"] <= b), None)
        if wins and run is None:
            continue
        tries.setdefault((run or 0, e["name"]), []).append(bool(e.get("success")))
    if tries:
        fails = {k: v.index(True) for k, v in tries.items() if True in v and v.index(True) > 0}
        kills = len({boss for (_, boss), v in tries.items() if True in v})
        times = len({run for run, _ in tries})
        if fails:
            (run, boss), n = max(fails.items(), key=lambda kv: kv[1])
            out.append({"kind": "oneshot", "score": 3 + 0.3 * n, "label": f"滅了 {n} 次，終於拿下",
                        "big": boss, "note": "再戰成功"})
        elif kills >= 3 and all(v[0] for v in tries.values()):
            out.append({"kind": "oneshot", "score": 2.5 + 0.1 * kills, "label": "全部一次過",
                        "big": f"{kills} 個首領", "note": (f"{cn(times)}趟都" if times > 1 else "每一個都")
                        + "是第一次就拿下，沒有滅團"})

    # nemesis: what was felled most, else what hit hardest
    top = (d.get("top_monsters") or [None])[0]
    if top and top.get("count", 0) >= 8:
        out.append({"kind": "nemesis", "score": 2 + min(top["count"] / 20, 2), "label": "今晚的苦主",
                    "big": top["name"], "note": f"倒下了 {top['count']} 隻"})
    elif d.get("members"):
        hurt: Counter = Counter()
        for t in (d.get("meter") or {}).get("threats") or []:
            hurt[t["enemy"]] += t.get("amount") or 0
        if hurt:
            who, _ = hurt.most_common(1)[0]
            out.append({"kind": "nemesis", "score": 1.5, "label": "今晚打我們最痛的", "big": who,
                        "note": "這種怪加起來，比任何一個首領都打得重" if name else "整晚就屬牠下手最重"})

    # levelup: who went up, and to what
    me = (d.get("owner") or {}).get("name") or "我"
    cls = {m["name"]: m.get("class") for m in d.get("members") or []}
    cls[me] = (d.get("owner") or {}).get("class")
    went: Dict[str, int] = {}
    mine = 0
    for h in d.get("highlights") or []:
        if h.get("type") == "LEVEL_UP" and h.get("level"):
            went[me], mine = h["level"], mine + 1
        elif h.get("type") == "GROUP_MEMBER_LEVEL_UP" and h.get("name") and h.get("level"):
            went[h["name"]] = h["level"]
    if went:
        if mine >= 2:
            big = f"{me} 連升 {mine} 級"
        elif len(went) > 1:
            big = f"{cn(len(went))}人升了一級"
        else:
            (who, lv), = went.items()
            big = f"{who} 升上 {lv} 級"
        out.append({"kind": "levelup", "score": 2 + 0.6 * len(went) + (1 if mine >= 2 else 0), "label": "LEVEL UP",
                    "big": big, "who": [{"name": n, "class": cls.get(n), "level": lv} for n, lv in went.items()]})
    return sorted(out, key=lambda c: -c["score"])


def fallback(d: Dict[str, Any]) -> Dict[str, Any]:
    """When none of the four fits: what the session did most plainly."""
    q = d.get("quests_completed") or 0
    if q:
        names = [x["name"] for x in d.get("quests") or [] if x.get("name")]
        return {"kind": "summary", "label": "任務日誌", "big": f"交了 {q} 個任務",
                "note": "、".join(dict.fromkeys(names[:4])) + ("……" if len(names) > 4 else "")}
    zones = d.get("zones") or []
    if len(zones) >= 2:
        return {"kind": "summary", "label": "一路上", "big": f"走過 {len(zones)} 個區域", "note": "、".join(zones[:4])}
    fights = (d.get("stats") or {}).get("fights") or 0
    if fights:
        return {"kind": "summary", "label": "這一場", "big": f"打了 {fights} 場",
                "note": "其中 " + span((d.get("stats") or {}).get("combat_seconds") or 0) + "在戰鬥裡"}
    return {"kind": "summary", "label": "這一場", "big": "一起冒險", "note": span(d.get("duration") or 0)}


def choose(cands: List[Dict[str, Any]], prev: Optional[str], kept: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The highlight to show: the one kept for this session if it still fits, else the best one whose kind
    is not the one the character's previous cover showed (unless nothing else fits)."""
    if not cands:
        return None
    for c in cands:
        if c["kind"] == kept:
            return c
    return next((c for c in cands if c["kind"] != prev), cands[0])


# ---------------------------------------------------------------- the facts on the picture

def facts(d: Dict[str, Any], parts: List[Dict[str, Any]], pick: Dict[str, Any], link: str, tz: float = 8) -> Dict[str, Any]:
    name, runs = runs_of(parts)
    wins = [(r["started_at"], r["ended_at"]) for r in runs]
    start, end = _at(d["started_at"]) + timedelta(hours=tz), _at(d["ended_at"]) + timedelta(hours=tz)
    when = f"{start:%Y.%m.%d} 週{WEEK[start.weekday()]}"
    ups = sum(1 for h in d.get("highlights") or [] if h.get("type") in ("LEVEL_UP", "GROUP_MEMBER_LEVEL_UP"))
    leveled = len({h.get("name") or "\0me" for h in d.get("highlights") or []
                   if h.get("type") in ("LEVEL_UP", "GROUP_MEMBER_LEVEL_UP")})
    if name:
        killed = total = 0
        for r in runs:
            bs = r.get("bosses") or []
            killed += len({b["name"] for b in bs if b.get("success")})
            total += len({b["name"] for b in bs})
        wipes = sum(1 for e in d.get("encounters") or [] if not e.get("success") and _inside(e["timestamp"], wins))
        # where the run began from; when the part shown starts inside the dungeon, the dungeon's own map, or the
        # map most of the way was on: a cover always has a place behind it
        place = (_point_before(d.get("maps") or [], runs[0]["started_at"], skip=name)
                 or _point_before(d.get("maps") or [], runs[-1]["ended_at"]) or _busiest(d.get("maps") or []))
        title, kicker = name, f"{place['zone']}・地城" if place and place["zone"] != name else "地城"
        result = [f"{cn(len(runs))}趟" if len(runs) > 1 else "一趟"]
        if total:
            result.append(f"{killed} / {total} 首領")
            result.append("零滅團" if not wipes else f"滅團 {wipes} 次")
        dead = sum(1 for h in d.get("highlights") or []
                   if h.get("type") in ("PLAYER_DIED", "PARTY_MEMBER_DIED") and _inside(h["timestamp"], wins))
        if pick.get("kind") == "faster" and total and killed == total and not wipes:
            pick = {**pick, "note": "首領全數一次過" + ("，副本內沒有人倒下。" if not dead else "。")}
    else:
        place = _busiest(d.get("maps") or [])
        zones = d.get("zones") or []
        title = place["zone"] if place else (zones[0] if zones else "冒險")
        kicker = f"野外・{len(zones)} 個區域" if len(zones) > 1 else "野外"
        result = [x for x in (f"{d.get('quests_completed')} 個任務" if d.get("quests_completed") else "",
                              f"升了 {ups} 級" if ups else "",
                              f"{(d.get('stats') or {}).get('fights')} 場戰鬥" if (d.get("stats") or {}).get("fights") else "") if x]
    foot = [span(d.get("duration") or 0)]
    if d.get("quests_completed"):
        foot.append(f"{d['quests_completed']} 個任務")
    if leveled:
        foot.append(f"{leveled} 人升級")
    return {"title": title, "kicker": kicker, "result": result, "when": when,
            "hours": f"{start:%H:%M} – {end:%H:%M}", "party": party_of(d)[:5],
            "more": max(0, len(party_of(d)) - 5), "pick": pick, "foot": "・".join(foot),
            "link": link.split("://", 1)[-1], "place": place}


# ---------------------------------------------------------------- the page and its picture

def page(f: Dict[str, Any], size: str, bg: Optional[str]) -> str:
    """cover.html with the facts in it. `bg`: the picture behind (a URL), or none."""
    w, h = SIZES[size]
    data = json.dumps({**f, "size": size, "w": w, "h": h, "bg": bg}, ensure_ascii=False).replace("</", "<\\/")
    with open(TEMPLATE, encoding="utf-8") as fh:
        return fh.read().replace("/*COVER*/null", data)


def find_chrome() -> Optional[str]:
    if os.environ.get("AH_CHROME"):
        return os.environ["AH_CHROME"]
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def photograph(chrome: str, html_text: str, w: int, h: int, timeout: float = 40) -> bytes:
    """A PNG of an HTML page at exactly w x h, taken by a headless Chrome."""
    with tempfile.TemporaryDirectory(prefix="cover-") as tmp:
        src, out = os.path.join(tmp, "cover.html"), os.path.join(tmp, "cover.png")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        cmd = [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--mute-audio",
               "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-dev-shm-usage",
               "--disable-crash-reporter",
               "--force-device-scale-factor=1", f"--user-data-dir={os.path.join(tmp, 'profile')}",
               f"--window-size={w},{h + 200}", "--virtual-time-budget=4000", f"--screenshot={out}", Path(src).as_uri()]
        # the service's user has no home of its own; without one Chrome dies before it draws
        env = {**os.environ, "HOME": tmp, "XDG_CONFIG_HOME": os.path.join(tmp, ".config"),
               "XDG_CACHE_HOME": os.path.join(tmp, ".cache")}
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False, env=env)
        if not os.path.isfile(out):
            raise RuntimeError("chrome made no picture")
        # Chrome's page is shorter than its window (by 80 px or so on Linux), so the window is made taller
        # and the picture cut back to the cover
        from PIL import Image
        with Image.open(out) as im:
            if im.size != (w, h):
                im = im.crop((0, 0, w, h))
            buf = io.BytesIO()
            im.save(buf, "PNG", optimize=True)
        return buf.getvalue()


def fit_page(png: bytes, ground: Tuple[int, int, int] = (42, 37, 32)) -> bytes:
    """A page photographed in a tall window, cut where the page ends (below it only the ground colour)."""
    from PIL import Image, ImageChops
    with Image.open(io.BytesIO(png)) as im:
        im = im.convert("RGB")
        box = ImageChops.difference(im, Image.new("RGB", im.size, ground)).getbbox()
        if box and box[3] < im.size[1]:
            im = im.crop((0, 0, im.size[0], box[3]))
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        return buf.getvalue()


def register(app, db, told: Dict[str, Callable], maps_dir: str, shots, folder: str, tz: float = 8,
             chrome: Optional[str] = None, photo: Optional[Callable] = None) -> Dict[str, Callable]:
    """GET /party/{token}/cover.png (?size=og|tall), /party/{token}/cover.html (the same page, to look at),
    and the <meta> lines a party page gets for its link's preview."""
    os.makedirs(folder, exist_ok=True)
    chrome = chrome if chrome is not None else find_chrome()
    lock = threading.Lock()
    memo: Dict[str, Tuple[float, Dict[str, Any]]] = {}
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS cover_picks (group_id TEXT PRIMARY KEY, character_id TEXT NOT NULL, "
                     "started_at TEXT NOT NULL, kind TEXT NOT NULL)")

    def base_of(request: Request) -> str:
        env = os.environ.get("AH_PUBLIC_URL", "").strip().rstrip("/")
        if env:
            return env
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        return f"{proto.split(',')[0].strip()}://{host}"

    def chosen(token: str, part: Optional[str]) -> Tuple[str, str]:
        """The link's token and the part of the session it shows ("" for the whole): ?part= as the party page
        takes it (one part, or several joined by commas), or "~<part>" after the token."""
        token, _, inline = token.partition("~")
        part = (part or inline or "").strip()
        return token, "" if part in ("", "all") else part

    def gather(token: str, base: str, part: Optional[str] = None) -> Dict[str, Any]:
        """The cover's facts, the picture behind it and its key; a minute's memory, longer once finished.
        With a part, only that part of the session: its runs, its fights, its time."""
        token, part = chosen(token, part)
        mkey = f"{token}~{part}"
        hit = memo.get(mkey)
        if hit and time.time() - hit[0] < (600 if not hit[1]["ongoing"] else 60) and hit[1]["base"] == base:
            return hit[1]
        with db() as conn:
            s = told["by_token"](conn, f"{token}~{part}" if part else token)
            d = told["detail"](conn, s)
            parts = (s.get("parts_info") or {}).get("items") or []
            if s.get("windows"):                 # only the runs inside the part shown
                parts = [p for p in parts if any(a <= _at(p["started_at"]).timestamp() < b for a, b in s["windows"])]
            cands = candidates(d, parts)
            row = conn.execute("SELECT kind FROM cover_picks WHERE group_id=?", (s["group_id"],)).fetchone()
            whole = s.get("whole_group_id") or s["group_id"]      # the session's own covers (whole, parts) are not "the previous one"
            prev = conn.execute("SELECT kind FROM cover_picks WHERE character_id=? AND started_at<? AND group_id<>? "
                                "AND group_id NOT LIKE ? ORDER BY started_at DESC LIMIT 1",
                                (s["character_id"], s["started_at"], whole, whole.replace("%", "") + "~%")).fetchone()
            pick = choose(cands, prev["kind"] if prev else None, row["kind"] if row else None)
            # who of the party kept their own record of this stretch too (for the 號外: each gets a different page)
            me = (d.get("owner") or {}).get("name")
            crew = [me] if me else []
            for m in d.get("members") or []:
                for c in conn.execute("SELECT id FROM characters WHERE name=? AND id<>?", (m["name"], s["character_id"])).fetchall():
                    if conn.execute("SELECT 1 FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? LIMIT 1",
                                    (c["id"], d["started_at"], d["ended_at"])).fetchone():
                        crew.append(m["name"])
                        break
            if pick and not s.get("ongoing") and (not row or row["kind"] != pick["kind"]):
                conn.execute(dbconn.upsert("cover_picks", ("group_id", "character_id", "started_at", "kind"), ("group_id",)), (s["group_id"], s["character_id"], s["started_at"], pick["kind"]))
        link = f"{base}/party/{token}" + (f"?part={quote(part, safe=',-')}" if part else "")
        f = facts(d, parts, pick or fallback(d), f"{base}/party/{token}", tz)
        shot = backdrop_shot(d, parts)
        if shot:
            bg = {"file": shots.path(shot["id"]), "url": f"/api/v1/shared/party/{token}/shot/{shot['id']}", "kind": "shot"}
        elif f["place"] and f["place"].get("has_image") and os.path.isfile(os.path.join(maps_dir, f"{f['place']['map_id']}.jpg")):
            bg = {"file": os.path.join(maps_dir, f"{f['place']['map_id']}.jpg"),
                  "url": f"/api/v1/shared/party/{token}/map/{f['place']['map_id']}", "kind": "map"}
        else:
            bg = None
        f["bg_kind"] = bg["kind"] if bg else None
        key = hashlib.sha1((VERSION + json.dumps(f, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()[:12]
        out = {"facts": f, "bg": bg, "key": key, "ongoing": bool(s.get("ongoing")), "base": base, "url": link,
               "part": part, "tag": hashlib.sha1(part.encode()).hexdigest()[:8] if part else "all",
               "title": f"{f['title']}・{'・'.join(f['result'])}" if f["result"] else f["title"],
               "description": f"{f['when']} {f['hours']}・" + "、".join(p["name"] for p in f["party"]),
               # for the 號外 (news.py): the record itself, and the photo behind the cover
               "d": d, "parts": parts, "group_id": s["group_id"], "crew": crew,
               "photo": {**bg, "taken_at": shot["taken_at"], "moment": shot.get("moment")} if shot else bg}
        memo[mkey] = (time.time(), out)
        return out

    def backdrop_shot(d: Dict[str, Any], parts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """A screenshot of the session to stand behind the cover: a wide one, from a dungeon run if any."""
        if not shots:
            return None
        ok = [x for x in d.get("screenshots") or [] if os.path.isfile(shots.path(x["id"]))]
        if not ok:
            return None
        _, runs = runs_of(parts)
        wins = [(r["started_at"], r["ended_at"]) for r in runs]
        return max(ok, key=lambda x: (bool(wins) and _inside(x["taken_at"], wins), bool(x.get("moment")),
                                      (x.get("width") or 0) >= (x.get("height") or 0)))

    @app.get("/party/{token}/cover.html", include_in_schema=False)
    def cover_html(token: str, request: Request, size: str = "og", part: Optional[str] = None):
        if size not in SIZES:
            raise HTTPException(404, "no such size")
        g = gather(token, base_of(request), part)
        return HTMLResponse(page(g["facts"], size, g["bg"]["url"] if g["bg"] else None),
                            headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})

    def newspaper(token: str, request: Request, part: Optional[str], local_files: bool = False) -> Tuple[Dict[str, Any], str]:
        """號外: the stories (news.py) and news.html with them in it. For the picture the photo is the file itself."""
        from . import news
        g = gather(token, base_of(request), part)
        photo = g["photo"]
        if photo and local_files:
            photo = {**photo, "url": Path(photo["file"]).as_uri()}
        p = news.paper(g["d"], g["parts"], g["facts"], g["group_id"], g["url"], photo, tz, crew=g.get("crew"))
        data = json.dumps(p, ensure_ascii=False).replace("</", "<\\/")
        with open(os.path.join(os.path.dirname(__file__), "news.html"), encoding="utf-8") as fh:
            return {**p, "_g": g}, fh.read().replace("/*NEWS*/null", data)

    @app.get("/party/{token}/news.html", include_in_schema=False)
    def news_html(token: str, request: Request, part: Optional[str] = None):
        """號外: the session's tabloid front page, drawn by news.html."""
        _, page_html = newspaper(token, request, part)
        # shown inside the party page (its 號外 window): framed by this site only, never elsewhere
        return HTMLResponse(page_html, headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex",
                                                "X-Frame-Options": "SAMEORIGIN",
                                                "Content-Security-Policy": "frame-ancestors 'self'"})

    @app.get("/party/{token}/news.png", include_in_schema=False)
    def news_png(token: str, request: Request, part: Optional[str] = None):
        """號外 as a picture to pass round: the front page 1080 px wide, as tall as its stories make it.
        Drawn on first asking and kept until the stories change."""
        if not chrome:
            raise HTTPException(503, "no browser on the server to draw the paper")
        p, page_html = newspaper(token, request, part, local_files=True)
        g = p.pop("_g")
        key = hashlib.sha1((NEWS_VERSION + json.dumps(p, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()[:12]
        base = f"{chosen(token, part)[0]}-{g['tag']}-news"
        path = os.path.join(folder, f"{base}-{key}.png")
        if not os.path.isfile(path):
            with lock:
                if not os.path.isfile(path):
                    try:
                        png = fit_page((photo or photograph)(chrome, page_html, 1080, 3000))
                    except Exception:
                        raise HTTPException(503, "the paper could not be drawn")
                    for old in os.listdir(folder):
                        if old.startswith(base + "-"):
                            try:
                                os.remove(os.path.join(folder, old))
                            except OSError:
                                pass
                    with open(path + ".tmp", "wb") as fh:
                        fh.write(png)
                    os.replace(path + ".tmp", path)
        with open(path, "rb") as fh:
            return Response(fh.read(), media_type="image/png",
                            headers={"Cache-Control": "private, no-cache", "X-Robots-Tag": "noindex"})

    @app.get("/party/{token}/cover.json", include_in_schema=False)
    def cover_json(token: str, request: Request, part: Optional[str] = None):
        """What the party page's banner shows: the cover's facts and the picture behind them."""
        g = gather(token, base_of(request), part)
        return JSONResponse({**g["facts"], "bg": g["bg"]["url"] if g["bg"] else None, "key": g["key"]},
                            headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})

    @app.get("/party/{token}/cover.png", include_in_schema=False)
    def cover_png(token: str, request: Request, size: str = "og", part: Optional[str] = None):
        if size not in SIZES:
            raise HTTPException(404, "no such size")
        if not chrome:
            raise HTTPException(503, "no browser on the server to draw covers")
        g = gather(token, base_of(request), part)
        base = f"{chosen(token, part)[0]}-{g['tag']}"
        path = os.path.join(folder, f"{base}-{size}-{g['key']}.png")
        if not os.path.isfile(path):
            with lock:
                if not os.path.isfile(path):
                    w, h = SIZES[size]
                    bg = Path(g["bg"]["file"]).as_uri() if g["bg"] else None
                    try:
                        png = (photo or photograph)(chrome, page(g["facts"], size, bg), w, h)
                    except Exception:
                        raise HTTPException(503, "the cover could not be drawn")
                    for old in os.listdir(folder):
                        if old.startswith(f"{base}-{size}-"):
                            try:
                                os.remove(os.path.join(folder, old))
                            except OSError:
                                pass
                    tmp = path + ".tmp"
                    with open(tmp, "wb") as fh:
                        fh.write(png)
                    os.replace(tmp, path)
        with open(path, "rb") as fh:
            return Response(fh.read(), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"})

    def head(token: str, request: Request) -> str:
        """The <meta> lines of a party page: its title, a line of who and when, and the cover."""
        base = base_of(request)
        g = gather(token, base, request.query_params.get("part"))
        t = chosen(token, None)[0]
        img = f"{base}/party/{t}/cover.png?" + (f"part={quote(g['part'], safe=',-')}&" if g["part"] else "") + f"v={g['key']}"
        lines = [f'<meta property="og:type" content="website">',
                 f'<meta property="og:site_name" content="冒險紀錄">',
                 f'<meta property="og:title" content="{escape(g["title"])}">',
                 f'<meta property="og:description" content="{escape(g["description"])}">',
                 f'<meta property="og:url" content="{escape(g["url"])}">']
        if chrome:
            w, h = SIZES["og"]
            lines += [f'<meta property="og:image" content="{escape(img)}">',
                      f'<meta property="og:image:width" content="{w}">', f'<meta property="og:image:height" content="{h}">',
                      '<meta name="twitter:card" content="summary_large_image">']
        return "\n".join(lines)

    return {"head": head, "gather": gather}
