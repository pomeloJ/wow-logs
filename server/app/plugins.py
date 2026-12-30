"""The other addons each computer has in the game (Questie, Z-Perl …), as the sync program last told them.

The sync program's 插件 tab sends what it found in the game's AddOns folders: the addons it looks after,
with their versions, and the names of the other folders. They are kept per token ("owner" for the server's own)
and per computer (its device name), so each computer can be shown what the others with the same token have, and
the same set kept on all of them. Nothing here installs anything: the sync program does that, from GitHub.

Keeping computers the same (the setup page): each computer may be told to follow another's list, or the merged list of
all of them (same game), or its own (nothing asked). What it then lacks is its plan: the catalog's addons it will put in
itself (they come from GitHub), and the other folders, which must be put in by hand (only their names are known here).
What it has more is shown, never removed.
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field
from . import dbconn

SCHEMA = """CREATE TABLE IF NOT EXISTS client_addons (token TEXT NOT NULL, device_id TEXT NOT NULL, games TEXT NOT NULL,
            program TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (token, device_id))"""
# which list a computer is to have: another computer's device id, "merge" (all of them) or "self" (its own); no row: the
# default, kept as the row of device "*" (no such row: each its own)
PLANS = """CREATE TABLE IF NOT EXISTS client_addon_plans (token TEXT NOT NULL, device_id TEXT NOT NULL, follow TEXT NOT NULL,
           updated_at TEXT NOT NULL, PRIMARY KEY (token, device_id))"""


# The addons the sync program looks after (its addons.CATALOG), for the website's list: names, where they come from, and
# the newest release on GitHub, asked of its public API now and then (an hour kept; a failure ten minutes).
CATALOG = [
    {"id": "questie", "name": "Questie", "repo": "Questie/Questie", "about": "任務助手：地圖上標出任務目標"},
    {"id": "questiedb", "name": "QuestieDB", "repo": "Questie/QuestieDB", "about": "Questie 的任務資料"},
    {"id": "questietrace", "name": "QuestieTrace", "repo": "Questie/QuestieTrace", "about": "Questie 的回報工具"},
    {"id": "zperl", "name": "Z-Perl", "repo": "Resike/Z-Perl", "about": "頭像框架"},
    {"id": "offhand", "name": "Offhand", "repo": "N4UX-GIT/Offhand-DualMonitor", "about": "雙螢幕／多螢幕介面"},
    {"id": "waypointtracker", "name": "WaypointTracker", "repo": "sanjaygbhat/wowforever-waypoint-tracker",
     "about": "3D 導航箭頭、任務／NPC／物品搜尋"},
    {"id": "shortestpath", "name": "Shortest Path Forever", "repo": "cjber/shortest-path-forever",
     "about": "最短路線規劃（含飛行點、船、傳送）"},
    {"id": "dbmcore", "name": "DBM-Core", "repo": "DeadlyBossMods/DeadlyBossMods", "about": "DBM 首領計時的主程式（DBM-Vanilla 要用）"},
    {"id": "dbmvanilla", "name": "DBM-Vanilla", "repo": "DeadlyBossMods/DBM-Vanilla", "about": "DBM 首領計時：永恆的團隊副本與野外首領"},
    {"id": "decursive", "name": "Decursive", "repo": "2072/Decursive", "about": "驅散助手：隊友的詛咒、毒、疾病一鍵解"},
    {"id": "threatclassic2", "name": "ThreatClassic2", "repo": "dfherr/ThreatClassic2", "about": "仇恨表"},
]
KEEP_FOR, KEEP_FAILED = 3600, 600
_latest: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
_asking: set = set()                                    # repos being asked of GitHub now (behind an answer already given)
_asking_lock = threading.Lock()


def release_name(tag: str) -> str:
    """A release's tag as shown (the sync program's own reading): bundle/v12.19.1+v1.1.13 -> 12.19.1, v2.1.5-beta.49 -> 2.1.5-beta.49."""
    return re.sub(r"^v(?=\d)", "", (tag or "").split("/")[-1].split("+")[0])


def github_latest(repo: str) -> Optional[Dict[str, Any]]:
    import httpx
    r = httpx.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=6, follow_redirects=True,
                  headers={"User-Agent": "AdventureHub", "Accept": "application/vnd.github+json"})
    if r.status_code != 200:
        return None
    rel = r.json()
    tag = rel.get("tag_name") or ""
    return {"tag": tag, "name": release_name(tag), "published": rel.get("published_at"), "page": rel.get("html_url")} if tag else None


REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")


def found_id(repo: str) -> str:
    """The id the sync program gives an addon it found on GitHub (its addons.found_id)."""
    return "gh-" + re.sub(r"[^a-z0-9]+", "-", repo.lower()).strip("-")[:37]


def catalog_for(devices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The catalog, and the addons a player's computers found on GitHub themselves (尋找下載來源): those can be
    put in by the sync program too, as their .toc named a GitHub repo checked there."""
    out, ids = list(CATALOG), {e["id"] for e in CATALOG}
    for d in devices:
        for g in d.get("games") or []:
            for a in g.get("addons") or []:
                repo = a.get("repo")
                if repo and REPO.match(repo) and a.get("id") == found_id(repo) and a["id"] not in ids:
                    ids.add(a["id"])
                    out.append({"id": a["id"], "name": a["name"], "repo": repo, "about": "從 GitHub 找到", "found": True})
    return out


def latest_all(fetch: Callable[[str], Optional[Dict[str, Any]]],
               entries: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Optional[Dict[str, Any]]]:
    """The newest release of each addon, kept a while; asked together when some are due."""
    entries = CATALOG if entries is None else entries
    now = time.monotonic()
    due = [e["repo"] for e in entries if e["repo"] not in _latest
           or now - _latest[e["repo"]][0] > (KEEP_FOR if _latest[e["repo"]][1] else KEEP_FAILED)]

    def ask(repo: str):
        try:
            return repo, fetch(repo)
        except Exception:                               # GitHub away or refusing: shown as not known, asked again later
            return repo, None
    def refresh(repos):
        try:
            with ThreadPoolExecutor(max_workers=len(repos)) as pool:
                for repo, got in pool.map(ask, repos):
                    held = _latest.get(repo, (0, None))[1]
                    _latest[repo] = (time.monotonic(), got or held) if got or not held else (time.monotonic() - KEEP_FOR + KEEP_FAILED, held)
        finally:
            with _asking_lock:
                _asking.difference_update(repos)
    # never asked: asked now, waited for (once, after the server starts); known but due: the answer held is
    # given at once and GitHub asked behind it, so the main page never waits on GitHub (it loads this with the rest)
    first = [r for r in due if r not in _latest]
    if first:
        with _asking_lock:
            _asking.update(first)
        refresh(first)
    with _asking_lock:
        later = [r for r in due if r not in first and r not in _asking]
        _asking.update(later)
    if later:
        threading.Thread(target=refresh, args=(later,), daemon=True).start()
    return {e["id"]: _latest[e["repo"]][1] for e in entries}


def plan_for(devices: List[Dict[str, Any]], device_id: str, follow: Optional[str]) -> Optional[Dict[str, Any]]:
    """What a computer lacks of the list it is to have (another computer's, or all of them merged, game by game, the
    same flavour) and what it has more. None when it keeps its own, or the computer it follows is not known."""
    if not follow or follow == "self" or follow == device_id:       # following itself (the default's own computer): its own
        return None
    me = next((d for d in devices if d["device_id"] == device_id), None)
    if me is None:
        return None
    if follow == "merge":
        sources = devices
    else:
        sources = [d for d in devices if d["device_id"] == follow]
        if not sources:
            return None
    names = {e["id"]: e["name"] for e in catalog_for(devices)}
    games = []
    for g in me["games"]:
        theirs = [x for d in sources for x in d["games"] if x.get("flavor") == g.get("flavor")]
        if not theirs:
            continue
        want_ids = {a["id"] for x in theirs for a in x.get("addons") or [] if a.get("id") in names}
        want_others = {o for x in theirs for o in x.get("others") or []} - OWN       # never this project's own addon
        have_ids = {a["id"] for a in g.get("addons") or []}
        have_others = set(g.get("others") or []) - OWN
        games.append({"flavor": g.get("flavor"),
                      "install": [{"id": i, "name": names[i]} for i in names if i in want_ids - have_ids],
                      "manual": sorted(want_others - have_others),
                      "extra": [names[i] for i in names if i in have_ids - want_ids] + sorted(have_others - want_others)})
    return {"follow": follow, "games": games,
            "in_step": all(not g["install"] and not g["manual"] for g in games)}


class AddonIn(BaseModel):
    id: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=80)
    version: Optional[str] = Field(None, max_length=60)          # as the addon's .toc says
    tag: Optional[str] = Field(None, max_length=120)             # the GitHub release the sync program put in
    repo: Optional[str] = Field(None, max_length=140)            # found on GitHub by the sync program: where, its folders
    folders: Optional[List[str]] = Field(None, max_length=10)    # and the release file's pattern, for another computer
    asset: Optional[str] = Field(None, max_length=200)


class DetailIn(BaseModel):
    """What a folder not looked after says of itself in its .toc (sync program 0.2.39 on), to find where it comes from."""
    folder: str = Field(..., min_length=1, max_length=80)
    toc: Optional[str] = Field(None, max_length=120)             # the .toc the game reads; none: a folder left behind
    loads: Optional[bool] = None                                 # made for this game
    interface: Optional[List[int]] = Field(None, max_length=12)
    title: Optional[str] = Field(None, max_length=200)
    version: Optional[str] = Field(None, max_length=200)
    author: Optional[str] = Field(None, max_length=200)
    notes: Optional[str] = Field(None, max_length=200)
    website: Optional[str] = Field(None, max_length=200)
    curse: Optional[str] = Field(None, max_length=200)           # CurseForge's project id
    wago: Optional[str] = Field(None, max_length=200)            # Wago's id
    wowi: Optional[str] = Field(None, max_length=200)            # WoWInterface's id
    category: Optional[str] = Field(None, max_length=200)
    github: Optional[str] = Field(None, max_length=140)          # owner/repo, named in the .toc
    deps: Optional[List[str]] = Field(None, max_length=10)       # the addons it needs
    lod: Optional[bool] = None                                   # loaded on demand: a part of another
    modified: Optional[str] = Field(None, max_length=10)         # its newest file, YYYY-MM-DD
    error: Optional[str] = Field(None, max_length=120)


class GameIn(BaseModel):
    flavor: Optional[str] = Field(None, max_length=20)           # Forever, Classic …
    addons: List[AddonIn] = Field(default_factory=list, max_length=60)
    others: List[str] = Field(default_factory=list, max_length=400)
    details: List[DetailIn] = Field(default_factory=list, max_length=400)


OWN = {"AdventureCollector"}                                      # updated its own way, never in a plan
DEFAULT = "*"                                                     # the default's row: for every computer without its own


class PlanIn(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=80)     # a computer, or "*" for the default
    follow: str = Field(..., min_length=1, max_length=80)        # "default", "self", "merge" or another computer's device id


class DeviceAddonsIn(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=80)
    program: Optional[str] = Field(None, max_length=20)          # the sync program's version
    games: List[GameIn] = Field(default_factory=list, max_length=8)


def register(app, db, can_write, owner_of=None, fetch: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
             changer_of=None, read_only: Optional[Callable[[Any], bool]] = None) -> None:
    """owner_of: for the website, whose list a request may see (from its token or its signed-in Google account).
    changer_of: whose list a request may change (the read-only token may look, not change; defaults to owner_of).
    read_only(request): whether the asker may only look, told to the page so it shows no controls."""
    changer_of = changer_of or owner_of
    with db() as conn:
        conn.execute(SCHEMA)
        conn.execute(PLANS)

    def held(writer: Optional[str]):
        """Every computer's addons for this token, each with the list it is to follow and what it lacks of it."""
        with db() as conn:
            rows = conn.execute("SELECT device_id, games, program, updated_at FROM client_addons WHERE token=? "
                                "ORDER BY updated_at DESC", (writer or "owner",)).fetchall()
            plans = {r["device_id"]: r["follow"] for r in conn.execute(
                "SELECT device_id, follow FROM client_addon_plans WHERE token=?", (writer or "owner",))}
        devices = [{"device_id": r["device_id"], "program": r["program"], "updated_at": r["updated_at"],
                    "games": json.loads(r["games"])} for r in rows]
        default = plans.get(DEFAULT, "self")
        for d in devices:
            d["choice"] = plans.get(d["device_id"], "default")          # as set for it; "default": as the default says
            d["follow"] = default if d["choice"] == "default" else d["choice"]
            if d["follow"] == d["device_id"]:
                d["follow"] = "self"                                     # the default's own computer keeps its own list
            d["plan"] = plan_for(devices, d["device_id"], d["follow"])
        return {"devices": devices, "default": default, "elsewhere": elsewhere(writer)}

    def elsewhere(writer: Optional[str]) -> Dict[str, Dict[str, int]]:
        """How many of other people's computers (other tokens) have each addon, by game: {flavor: {addon id: n}}.
        Counts only: never whose, nor the computers' names."""
        out: Dict[str, Dict[str, int]] = {}
        with db() as conn:
            rows = conn.execute("SELECT games FROM client_addons WHERE token<>?", (writer or "owner",)).fetchall()
        for r in rows:
            try:
                games = json.loads(r["games"])
            except (TypeError, ValueError):
                continue
            for g in games if isinstance(games, list) else []:
                ids = {a.get("id") for a in g.get("addons") or [] if isinstance(a, dict) and isinstance(a.get("id"), str)}
                per = out.setdefault(str(g.get("flavor") or ""), {})
                for i in ids:
                    per[i] = per.get(i, 0) + 1
        return out

    @app.get("/api/v1/client/addons", include_in_schema=False)
    def get_client_addons(writer: Optional[str] = Depends(can_write)):
        """Every computer's addons for this token, the one told last first."""
        return held(writer)

    @app.put("/api/v1/client/addons", include_in_schema=False)
    def put_client_addons(body: DeviceAddonsIn, writer: Optional[str] = Depends(can_write)):
        """One computer's addons as they are now, in place of what it told before. -> every computer's."""
        if body.device_id == DEFAULT:
            raise HTTPException(422, "這個名稱留給預設設定")
        games = [{"flavor": g.flavor, "addons": [{k: v for k, v in a.model_dump().items() if v is not None or k in ("version", "tag")} for a in g.addons],
                  "others": [o[:80] for o in g.others],
                  "details": [{k: v for k, v in x.model_dump().items() if v is not None} for x in g.details]} for g in body.games]
        with db() as conn:
            conn.execute(dbconn.upsert("client_addons", ("token", "device_id", "games", "program", "updated_at"), ("token", "device_id")),
                         (writer or "owner", body.device_id, json.dumps(games, ensure_ascii=False), body.program,
                          datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        out = held(writer)
        me = next((d for d in out["devices"] if d["device_id"] == body.device_id), None)
        out["plan"] = me["plan"] if me else None              # what this computer is to put in, for its 插件 tab
        return out

    if owner_of is not None:
        @app.get("/api/v1/client/addons/mine", include_in_schema=False)
        def my_client_addons(request: Request, owner: str = Depends(owner_of)):
            """For the website (the setup page): every computer's addons for the one asking, the catalog with
            each addon's newest release on GitHub. Only looked at here; installing is the sync program's."""
            state = held(owner)
            entries = catalog_for(state["devices"])
            newest = latest_all(fetch or github_latest, entries)  # looked up now, so a test can stand in for GitHub
            return {**state, "can_change": not (read_only and read_only(request)),
                    "catalog": [{"id": e["id"], "name": e["name"], "about": e["about"], "found": bool(e.get("found")),
                                 "page": f"https://github.com/{e['repo']}", "latest": newest[e["id"]]} for e in entries]}

        @app.put("/api/v1/client/addons/mine/plan", include_in_schema=False)
        def set_plan(body: PlanIn, owner: str = Depends(changer_of)):
            """Which list a computer is to have: the default ("default"), its own ("self"), another computer's (its
            device id) or all of them merged ("merge"); device "*" sets the default, for every computer without its
            own choice (new ones too). Its sync program puts in the catalog's addons it then lacks; the rest it lists."""
            known = {d["device_id"] for d in held(owner)["devices"]}
            if body.device_id != DEFAULT and body.device_id not in known:
                raise HTTPException(404, "沒有這台電腦的紀錄")
            if body.device_id == DEFAULT and body.follow == "default":
                raise HTTPException(400, "預設不能跟預設")
            if body.follow not in ("default", "self", "merge") and (body.follow not in known or body.follow == body.device_id):
                raise HTTPException(400, "要跟的電腦不對")
            with db() as conn:
                if body.follow == "default" or (body.device_id == DEFAULT and body.follow == "self"):
                    conn.execute("DELETE FROM client_addon_plans WHERE token=? AND device_id=?", (owner, body.device_id))
                else:
                    conn.execute(dbconn.upsert("client_addon_plans", ("token", "device_id", "follow", "updated_at"), ("token", "device_id")),
                                 (owner, body.device_id, body.follow, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            state = held(owner)
            return {**state, "can_change": True, "catalog": [{"id": e["id"], "name": e["name"], "about": e["about"],
                                              "found": bool(e.get("found")), "page": f"https://github.com/{e['repo']}",
                                              "latest": _latest.get(e["repo"], (0, None))[1]} for e in catalog_for(state["devices"])]}

        @app.delete("/api/v1/client/addons/mine/{device_id}", include_in_schema=False)
        def forget_device(device_id: str, owner: str = Depends(changer_of)):
            """Forget a computer no longer used (it is listed again once its sync program tells its addons), and
            any plan of it or following it."""
            with db() as conn:
                gone = conn.execute("DELETE FROM client_addons WHERE token=? AND device_id=?", (owner, device_id)).rowcount
                conn.execute("DELETE FROM client_addon_plans WHERE token=? AND (device_id=? OR follow=?)", (owner, device_id, device_id))
            if not gone:
                raise HTTPException(404, "沒有這台電腦的紀錄")
            return {"ok": True}
