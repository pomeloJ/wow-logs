"""The other addons each computer has in the game (Questie, Z-Perl …), as the sync program last told them.

The sync program's 插件 tab (BETA) sends what it found in the game's AddOns folders: the addons it looks after,
with their versions, and the names of the other folders. They are kept per token ("owner" for the server's own)
and per computer (its device name), so each computer can be shown what the others with the same token have, and
the same set kept on all of them. Nothing here installs anything: the sync program does that, from GitHub.
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends
from pydantic import BaseModel, Field

SCHEMA = """CREATE TABLE IF NOT EXISTS client_addons (token TEXT NOT NULL, device_id TEXT NOT NULL, games TEXT NOT NULL,
            program TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (token, device_id))"""


# The addons the sync program looks after (its addons.CATALOG), for the website's list: names, where they come from, and
# the newest release on GitHub, asked of its public API now and then (an hour kept; a failure ten minutes).
CATALOG = [
    {"id": "questie", "name": "Questie", "repo": "Questie/Questie", "about": "任務助手：地圖上標出任務目標"},
    {"id": "questiedb", "name": "QuestieDB", "repo": "Questie/QuestieDB", "about": "Questie 的任務資料"},
    {"id": "questietrace", "name": "QuestieTrace", "repo": "Questie/QuestieTrace", "about": "Questie 的回報工具"},
    {"id": "zperl", "name": "Z-Perl", "repo": "Resike/Z-Perl", "about": "頭像框架"},
    {"id": "offhand", "name": "Offhand", "repo": "N4UX-GIT/Offhand-DualMonitor", "about": "雙螢幕／多螢幕介面"},
]
KEEP_FOR, KEEP_FAILED = 3600, 600
_latest: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}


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


def latest_all(fetch: Callable[[str], Optional[Dict[str, Any]]]) -> Dict[str, Optional[Dict[str, Any]]]:
    """The newest release of each addon, kept a while; asked together when some are due."""
    now = time.monotonic()
    due = [e["repo"] for e in CATALOG if e["repo"] not in _latest
           or now - _latest[e["repo"]][0] > (KEEP_FOR if _latest[e["repo"]][1] else KEEP_FAILED)]

    def ask(repo: str):
        try:
            return repo, fetch(repo)
        except Exception:                               # GitHub away or refusing: shown as not known, asked again later
            return repo, None
    if due:
        with ThreadPoolExecutor(max_workers=len(due)) as pool:
            for repo, got in pool.map(ask, due):
                _latest[repo] = (now, got)
    return {e["id"]: _latest[e["repo"]][1] for e in CATALOG}


class AddonIn(BaseModel):
    id: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=80)
    version: Optional[str] = Field(None, max_length=60)          # as the addon's .toc says
    tag: Optional[str] = Field(None, max_length=120)             # the GitHub release the sync program put in


class GameIn(BaseModel):
    flavor: Optional[str] = Field(None, max_length=20)           # Forever, Classic …
    addons: List[AddonIn] = Field(default_factory=list, max_length=60)
    others: List[str] = Field(default_factory=list, max_length=400)


class DeviceAddonsIn(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=80)
    program: Optional[str] = Field(None, max_length=20)          # the sync program's version
    games: List[GameIn] = Field(default_factory=list, max_length=8)


def register(app, db, can_write, owner_of=None, fetch: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None) -> None:
    """owner_of: for the website, whose list a request may see (from its token or its signed-in Google account)."""
    with db() as conn:
        conn.execute(SCHEMA)

    def held(writer: Optional[str]):
        with db() as conn:
            rows = conn.execute("SELECT device_id, games, program, updated_at FROM client_addons WHERE token=? "
                                "ORDER BY updated_at DESC", (writer or "owner",)).fetchall()
        return {"devices": [{"device_id": r["device_id"], "program": r["program"], "updated_at": r["updated_at"],
                             "games": json.loads(r["games"])} for r in rows]}

    @app.get("/api/v1/client/addons", include_in_schema=False)
    def get_client_addons(writer: Optional[str] = Depends(can_write)):
        """Every computer's addons for this token, the one told last first."""
        return held(writer)

    @app.put("/api/v1/client/addons", include_in_schema=False)
    def put_client_addons(body: DeviceAddonsIn, writer: Optional[str] = Depends(can_write)):
        """One computer's addons as they are now, in place of what it told before. -> every computer's."""
        games = [{"flavor": g.flavor, "addons": [a.model_dump() for a in g.addons],
                  "others": [o[:80] for o in g.others]} for g in body.games]
        with db() as conn:
            conn.execute("INSERT OR REPLACE INTO client_addons (token, device_id, games, program, updated_at) VALUES (?,?,?,?,?)",
                         (writer or "owner", body.device_id, json.dumps(games, ensure_ascii=False), body.program,
                          datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        return held(writer)

    if owner_of is not None:
        @app.get("/api/v1/client/addons/mine", include_in_schema=False)
        def my_client_addons(owner: str = Depends(owner_of)):
            """For the website (the setup page): every computer's addons for the one asking, the catalog with
            each addon's newest release on GitHub. Only looked at here; installing is the sync program's."""
            newest = latest_all(fetch or github_latest)           # looked up now, so a test can stand in for GitHub
            return {**held(owner), "catalog": [{"id": e["id"], "name": e["name"], "about": e["about"],
                                               "page": f"https://github.com/{e['repo']}", "latest": newest[e["id"]]}
                                              for e in CATALOG]}
