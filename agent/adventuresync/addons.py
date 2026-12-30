"""Other people's addons, kept up to date from where their authors put them out (GitHub).

A catalog says, for each addon this program knows: its folders under Interface/AddOns, the
GitHub repository it comes from, and which file of a release is it (or the source of the release
when the author attaches none). The newest release is asked of GitHub's public API (no sign-in:
60 questions an hour, a handful are asked now and then); only the addon's own folders are taken
from the download (from a large one, only those parts of it are fetched), each must say it is
made for this game (a .toc for its flavour, or the game's interface number in its own), and they
are written beside the old ones and swapped in whole, so a failure leaves the old addon as it was.

What was installed from which release is kept in ~/.adventuresync/addons.json: some addons say
the same version in their .toc release after release (Offhand's betas), so the release's tag is
what tells new from old once one has been installed here; before that, the .toc's version.
"""
import io
import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from .update import USER_AGENT

log = logging.getLogger("adventuresync")

API = "https://api.github.com"
DOWNLOAD_MAX = 200 * 1024 * 1024          # bytes: no addon's download is bigger (Questie's bundle is ~90 MB)
FOLDER_MAX = 120 * 1024 * 1024            # bytes unpacked, all of one addon's folders together
NOT_TAKEN = (".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".scr", ".com", ".msi", ".sh")    # never written

# The addons known. `asset`: the file of a release (a pattern), else the release's source is taken;
# `inside`: where the folders sit in the download (a source archive's own top folder is left out
# first). Questie's releases bundle Questie, QuestieDB (every game's data, ~190 MB unpacked) and
# QuestieTrace: only the Questie folder is taken from it; the others come from their own releases
# (QuestieDB's has one file a game: this game's is a tenth of the size).
CATALOG: List[Dict[str, Any]] = [
    {"id": "questie", "name": "Questie", "repo": "Questie/Questie", "asset": r"^Questie-v.+\.zip$",
     "folders": ["Questie"], "about": "任務助手：地圖上標出任務目標"},
    {"id": "questiedb", "name": "QuestieDB", "repo": "Questie/QuestieDB", "asset": r"-{flavor}\.zip$",
     "folders": ["QuestieDB"], "about": "Questie 的任務資料"},
    {"id": "questietrace", "name": "QuestieTrace", "repo": "Questie/QuestieTrace", "asset": r"^QuestieTrace-v.+\.zip$",
     "folders": ["QuestieTrace"], "about": "Questie 的回報工具"},
    {"id": "zperl", "name": "Z-Perl", "repo": "Resike/Z-Perl",
     "folders": ["ZPerl", "ZPerl_Options", "ZPerl_RaidAdmin", "ZPerl_RaidHelper", "ZPerl_RaidMonitor"],
     "about": "頭像框架"},
    {"id": "offhand", "name": "Offhand", "repo": "N4UX-GIT/Offhand-DualMonitor", "asset": r"^Offhand-v.+\.zip$",
     "folders": ["Offhand"], "about": "雙螢幕／多螢幕介面"},
    {"id": "waypointtracker", "name": "WaypointTracker", "repo": "sanjaygbhat/wowforever-waypoint-tracker",
     "asset": r"^WaypointTracker-v.+\.zip$", "folders": ["WaypointTracker", "WaypointTracker_Data"],
     "about": "3D 導航箭頭、任務／NPC／物品搜尋"},
    {"id": "shortestpath", "name": "Shortest Path Forever", "repo": "cjber/shortest-path-forever",
     "asset": r"^ShortestPathForever-v.+-forever\.zip$", "folders": ["ShortestPathForever"],
     "about": "最短路線規劃（含飛行點、船、傳送）"},
    # Released on GitHub with a zip of Forever's own. DBM-Vanilla's are the boss timers of this game's dungeons and
    # raids (DBM-Raids-Forever among them); they need DBM-Core, from its own repo. Decursive's -nolib zips leave out
    # the libraries it uses: the whole one is taken.
    # DBM-Core's one zip is for every game: of its folders only these list Forever's interface (16001); the others
    # in it (DBM-Midnight, DBM-Brawlers …) are the newest expansion's and are left where they are.
    {"id": "dbmcore", "name": "DBM-Core", "repo": "DeadlyBossMods/DeadlyBossMods", "asset": r"^DBM-Core-.+\.zip$",
     "folders": ["DBM-Core", "DBM-GUI", "DBM-StatusBarTimers", "DBM-VPVEM"], "about": "DBM 首領計時的主程式（DBM-Vanilla 要用）"},
    {"id": "dbmvanilla", "name": "DBM-Vanilla", "repo": "DeadlyBossMods/DBM-Vanilla", "asset": r"^DBM-Vanilla_Forever-.+\.zip$",
     "folders": ["DBM-Raids-Vanilla", "DBM-Raids-Forever", "DBM-Azeroth"], "about": "DBM 首領計時：永恆的團隊副本與野外首領"},
    {"id": "decursive", "name": "Decursive", "repo": "2072/Decursive", "asset": r"^Decursive-(?!.*nolib).+-forever\.zip$",
     "folders": ["Decursive"], "about": "驅散助手：隊友的詛咒、毒、疾病一鍵解"},
    {"id": "threatclassic2", "name": "ThreatClassic2", "repo": "dfherr/ThreatClassic2", "asset": r"^ThreatClassic2-.+-forever\.zip$",
     "folders": ["ThreatClassic2"], "about": "仇恨表"},
]

# The game's folder -> the word its addons' .toc files are named with (Questie_Forever.toc, QuestieTrace-Forever.toc)
FLAVORS = {"_forever_": "Forever", "_classic_era_": "Vanilla", "_classic_": "Mists", "_anniversary_": "Vanilla",
           "_retail_": "Mainline", "_ptr_": "Mainline", "_beta_": "Mainline"}


def flavor_of(addons_dir: Path) -> Optional[str]:
    """The flavour word of the game an AddOns folder belongs to (…/_forever_/Interface/AddOns -> Forever)."""
    try:
        return FLAVORS.get(addons_dir.parent.parent.name.lower())
    except (AttributeError, IndexError):
        return None


def game_interface(addons_dir: Path) -> Optional[int]:
    """The game's interface number, as the program's own addon there says it (made for it); None when not known."""
    try:
        text = (addons_dir / "AdventureCollector" / "AdventureCollector.toc").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"^##\s*Interface:\s*(\d+)", text, re.M)
    return int(m.group(1)) if m else None


def _toc_text(folder: Path, name: str, flavor: Optional[str]) -> Optional[str]:
    for toc in ([f"{name}_{flavor}.toc", f"{name}-{flavor}.toc"] if flavor else []) + [f"{name}.toc"]:
        try:
            return (folder / toc).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return None


def toc_field(text: Optional[str], field: str) -> Optional[str]:
    if not text:
        return None
    m = re.search(rf"^##\s*{field}:\s*(.+?)\s*$", text, re.M)
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", m.group(1)).strip() if m else None


def made_for(files: Dict[str, bytes], folder: str, flavor: Optional[str], interface: Optional[int]) -> bool:
    """Whether a folder's files say they are for this game: a .toc of its flavour, or its own .toc listing the
    game's interface number (when neither is known, any .toc will do)."""
    if flavor and any(f"{folder}/{folder}{sep}{flavor}.toc".lower() == k.lower() for k in files for sep in ("_", "-")):
        return True
    main = next((v for k, v in files.items() if k.lower() == f"{folder}/{folder}.toc".lower()), None)
    if main is None:
        return False
    if interface is None:
        return flavor is None
    listed = toc_field(main.decode("utf-8", "replace"), "Interface") or ""
    return str(interface) in re.findall(r"\d+", listed)


# ------------------------------------------------------------------ what is here, what was installed
def state_path(home: Path) -> Path:
    return home / "addons.json"


def read_state(home: Path) -> Dict[str, Any]:
    try:
        got = json.loads(state_path(home).read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(home: Path, state: Dict[str, Any]) -> None:
    try:
        home.mkdir(parents=True, exist_ok=True)
        state_path(home).write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as e:
        log.warning("could not keep which addons were installed: %s", e)


def installed(addons_dir: Path, entry: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """An addon as it is in one AddOns folder: whether all its folders are there, the version its .toc says, and
    the release installed by this program (None when installed otherwise)."""
    flavor = flavor_of(addons_dir)
    first = addons_dir / entry["folders"][0]
    here = all((addons_dir / f).is_dir() for f in entry["folders"])
    text = _toc_text(first, entry["folders"][0], flavor) if first.is_dir() else None
    kept = (state.get(str(addons_dir)) or {}).get(entry["id"]) or {}
    return {"present": here, "partly": first.is_dir() and not here, "version": toc_version(text),
            "tag": kept.get("tag") if here else None, "installed_at": kept.get("at") if here else None,
            "pinned": bool(kept.get("pinned")) if here else False, "locked": bool(kept.get("locked")) if here else False}


def lock(addons_dir: Path, home: Path, addon_id: str, on: bool) -> bool:
    """Lock an installed addon at the version it has (on), or unlock it: a locked one is never updated, not by
    更新全部, not by its own button, not to a version chosen in 版本, until unlocked. -> whether it changed."""
    entry = entry_of(home, addon_id)
    if entry is None or not installed(addons_dir, entry, {})["present"]:
        return False
    state = read_state(home)
    kept = state.setdefault(str(addons_dir), {}).setdefault(addon_id, {})
    if bool(kept.get("locked")) == on:
        return False
    if on:
        kept["locked"] = True
    else:
        kept.pop("locked", None)
    write_state(home, state)
    return True


def toc_version(text: Optional[str]) -> Optional[str]:
    """The version a .toc says, with the pre-release some keep on a line of their own (Offhand:
    ## Version: 2.1.5 and ## X-Offhand-Release: beta.28 -> 2.1.5-beta.28)."""
    version = toc_field(text, "Version")
    pre = re.search(r"^##\s*X-[\w-]*Release:\s*(\S+)", text or "", re.M | re.I)
    if version and pre and pre.group(1) not in version:
        return f"{version}-{pre.group(1)}"
    return version


def numbers(text: Any) -> Tuple[int, ...]:
    """The numbers of a version however it is written: '12.14.0' -> (12, 14, 0); 'v2.1.5-beta.49' -> (2, 1, 5, 49)."""
    return tuple(int(n) for n in re.findall(r"\d+", str(text or "")))[:6]


def release_version(tag: str) -> Tuple[int, ...]:
    """A release's version from its tag: bundle/v12.19.1+v1.1.13 -> 12.19.1 (the addon's own, not its data's)."""
    return numbers(tag.split("/")[-1].split("+")[0])


def release_name(tag: str) -> str:
    """The tag as shown to people: bundle/v12.19.1+v1.1.13 -> 12.19.1, v2.1.5-beta.49 -> 2.1.5-beta.49."""
    return re.sub(r"^v(?=\d)", "", tag.split("/")[-1].split("+")[0])


def behind(have: Dict[str, Any], latest: Optional[Dict[str, Any]]) -> bool:
    """Whether the release out is newer than what is installed: by tag when this program installed it, else by
    the .toc's version against the tag's (an addon installed by hand and no version to tell: taken as behind)."""
    if not latest or not have["present"]:
        return False
    if have["tag"]:
        return have["tag"] != latest["tag"]
    mine = numbers(have["version"])
    return not mine or mine < release_version(latest["tag"])


def others(addons_dir: Path) -> List[str]:
    """The folders in AddOns this program does not look after (the program's own addon is updated its own way)."""
    known = {f for e in CATALOG for f in e["folders"]} | {"AdventureCollector"}
    try:
        return sorted(d.name for d in addons_dir.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name not in known)
    except OSError:
        return []


# ------------------------------------------------------------------ GitHub
def _client(client: Optional[httpx.Client]) -> httpx.Client:
    return client or httpx.Client(timeout=30, follow_redirects=True,
                                  headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})


RECENT_FOR = 600                                     # seconds an answer from GitHub is used again (it allows 60 an hour)
REMEMBERED = "github.json"                           # in the program's home: GitHub's answers, kept across restarts
_recent: Dict[str, Dict[str, Any]] = {}              # "repo|flavor" -> {"at": time, "etag": ..., "out": answer}
_loaded: set = set()


def _remembered(home: Optional[Path]) -> None:
    if home is None or str(home) in _loaded:
        return
    _loaded.add(str(home))
    try:
        for k, v in json.loads((home / REMEMBERED).read_text(encoding="utf-8")).items():
            if isinstance(v, dict) and isinstance(v.get("out"), dict):
                _recent.setdefault(k, v)
    except (OSError, ValueError):
        pass


def _remember(home: Optional[Path]) -> None:
    if home is None:
        return
    try:
        home.mkdir(parents=True, exist_ok=True)
        (home / REMEMBERED).write_text(json.dumps(_recent, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def latest(entry: Dict[str, Any], flavor: Optional[str], client: Optional[httpx.Client] = None,
           home: Optional[Path] = None) -> Dict[str, Any]:
    """The newest release of an addon (not a pre-release): {"tag", "url" (what to download), "size", "page",
    "published"}. Raises RuntimeError when it cannot be told (no release, no file for this game, GitHub refusing).
    Asked of the real GitHub (no client given), an answer is used again for RECENT_FOR seconds and kept in `home`
    across restarts; after that GitHub is asked whether it changed (an unchanged answer does not count against
    its 60 an hour), and while GitHub refuses, the last answer it gave stands."""
    if client is not None:
        return _latest(entry, flavor, client)[0]
    _remembered(home)
    key = f"{entry['repo']}|{flavor or ''}"
    held = _recent.get(key)
    if held and 0 <= time.time() - held.get("at", 0) < RECENT_FOR:
        return dict(held["out"])
    try:
        out, etag = _latest(entry, flavor, _client(None), held.get("etag") if held else None)
    except RuntimeError as e:
        if held and "60" in str(e):                  # refused for now: what it said last time is still the best known
            return dict(held["out"])
        raise
    if out is None:                                  # not changed since
        out, etag = held["out"], held.get("etag")
    _recent[key] = {"at": time.time(), "etag": etag, "out": dict(out)}
    _remember(home)
    return dict(out)


def _latest(entry: Dict[str, Any], flavor: Optional[str], c: httpx.Client,
            etag: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(the answer, its ETag), or (None, the ETag) when `etag` is given and GitHub says nothing changed."""
    r = c.get(f"{API}/repos/{entry['repo']}/releases/latest", headers={"If-None-Match": etag} if etag else None)
    if r.status_code == 304 and etag:
        return None, etag
    if r.status_code in (403, 429) and ("rate limit" in r.text.lower() or r.headers.get("x-ratelimit-remaining") == "0"):
        raise RuntimeError("GitHub 暫時不讓再問（每小時 60 次），等一下再試")
    if r.status_code != 200:
        raise RuntimeError(f"GitHub 回 HTTP {r.status_code}")
    out = _release_out(r.json(), entry, flavor)
    if out is None:
        raise RuntimeError("最新版沒有這個遊戲版本的檔案")
    if not out["tag"]:
        raise RuntimeError("GitHub 的回答裡沒有版本")
    return out, r.headers.get("etag")


def _release_out(rel: Dict[str, Any], entry: Dict[str, Any], flavor: Optional[str]) -> Optional[Dict[str, Any]]:
    """A GitHub release as installed from: {"tag", "page", "published", "prerelease", "url", "size", "source"};
    None when it has no file for this game."""
    out = {"tag": rel.get("tag_name") or "", "page": rel.get("html_url"), "published": rel.get("published_at"),
           "prerelease": bool(rel.get("prerelease"))}
    if entry.get("asset"):
        pattern = re.compile(entry["asset"].replace("{flavor}", re.escape(flavor or "")), re.I)
        asset = next((a for a in rel.get("assets") or [] if pattern.search(a.get("name") or "")), None)
        if not asset:
            return None
        out.update(url=asset["browser_download_url"], size=asset.get("size"), source=False)
    else:
        out.update(url=rel.get("zipball_url"), size=None, source=True)
    return out if out["url"] else None


RELEASES_SHOWN = 30                                  # the newest releases offered to choose from (one ask of GitHub)


def releases(entry: Dict[str, Any], flavor: Optional[str], client: Optional[httpx.Client] = None,
             home: Optional[Path] = None) -> Dict[str, Any]:
    """The addon's recent releases, newest first, to choose a version from (going back to one, say):
    {"releases": [... as _release_out, with "name"], "skipped": how many had no file for this game}, and "old":
    the answer's age in seconds when GitHub refuses for now and an earlier answer is shown instead.
    Drafts are left out; pre-releases are in, marked. Raises RuntimeError when GitHub does not answer.
    Asked of the real GitHub (no client given), kept like latest(): used again for RECENT_FOR seconds and in `home`
    across restarts; after that GitHub is asked whether it changed (unchanged does not count against its 60 an hour)."""
    if client is not None:
        return _releases(entry, flavor, client)[0]
    _remembered(home)
    key = f"releases|{entry['repo']}|{flavor or ''}"
    held = _recent.get(key)
    if held and 0 <= time.time() - held.get("at", 0) < RECENT_FOR:
        return dict(held["out"])
    try:
        out, etag = _releases(entry, flavor, _client(None), held.get("etag") if held else None)
    except RuntimeError as e:
        if held and "60" in str(e):                  # refused for now: the last list it gave, with how old it is
            return {**held["out"], "old": max(0, int(time.time() - held.get("at", 0)))}
        raise
    if out is None:                                  # not changed since
        out, etag = held["out"], held.get("etag")
    _recent[key] = {"at": time.time(), "etag": etag, "out": dict(out)}
    _remember(home)
    return dict(out)


def _releases(entry: Dict[str, Any], flavor: Optional[str], c: httpx.Client,
              etag: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(the answer, its ETag), or (None, the ETag) when `etag` is given and GitHub says nothing changed."""
    r = c.get(f"{API}/repos/{entry['repo']}/releases", params={"per_page": RELEASES_SHOWN},
              headers={"If-None-Match": etag} if etag else None)
    if r.status_code == 304 and etag:
        return None, etag
    if r.status_code in (403, 429) and ("rate limit" in r.text.lower() or r.headers.get("x-ratelimit-remaining") == "0"):
        raise RuntimeError("GitHub 暫時不讓再問（每小時 60 次），等一下再試")
    if r.status_code != 200:
        raise RuntimeError(f"GitHub 回 HTTP {r.status_code}")
    got, skipped = [], 0
    for rel in r.json() if isinstance(r.json(), list) else []:
        if rel.get("draft"):
            continue
        out = _release_out(rel, entry, flavor)
        if out is None or not out["tag"]:
            skipped += 1
            continue
        got.append({**out, "name": release_name(out["tag"])})
    return {"releases": got, "skipped": skipped}, r.headers.get("etag")


def entry_of(home: Path, addon_id: str) -> Optional[Dict[str, Any]]:
    load_found(home)
    return next((e for e in CATALOG if e["id"] == addon_id), None)


def install_release(addons_dir: Path, home: Path, addon_id: str, release: Dict[str, Any], newest: Optional[str] = None,
                    client: Optional[httpx.Client] = None) -> str:
    """Put in one chosen release of an addon (from releases()), in place of what is there. One that is not the
    newest (`newest`: its tag) is kept at that version: 更新全部 leaves it, until it is updated by its own button.
    -> the addon's name. Raises as install() does."""
    entry = entry_of(home, addon_id)
    if entry is None:
        raise RuntimeError("清單裡沒有這個插件")
    if installed(addons_dir, entry, read_state(home))["locked"]:
        raise RuntimeError(f"{entry['name']} 鎖定了版本，先解除鎖定")
    install(addons_dir, entry, release, _client(client))
    state = read_state(home)
    state.setdefault(str(addons_dir), {})[addon_id] = {"tag": release["tag"], "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                       **({"pinned": True} if release["tag"] != newest else {})}
    write_state(home, state)
    return entry["name"]


class _Remote(io.RawIOBase):
    """A file on the web read in pieces (HTTP Range), so only the parts of a zip wanted are fetched. Pieces are
    fetched in blocks and kept, as zip members next to each other are read one after another."""
    BLOCK = 512 * 1024

    def __init__(self, client: httpx.Client, url: str, size: int):
        self.c, self.url, self.size, self.pos, self.blocks = client, url, size, 0, {}

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        return self.pos

    def _block(self, i: int) -> bytes:
        if i not in self.blocks:
            start = i * self.BLOCK
            end = min(start + self.BLOCK, self.size) - 1
            r = self.c.get(self.url, headers={"Range": f"bytes={start}-{end}"})
            if r.status_code != 206:
                raise RuntimeError(f"HTTP {r.status_code}")
            self.blocks[i] = r.content
        return self.blocks[i]

    def readinto(self, b: Any) -> int:
        n = min(len(b), self.size - self.pos)
        if n <= 0:
            return 0
        got = bytearray()
        while len(got) < n:
            at = self.pos + len(got)
            block = self._block(at // self.BLOCK)
            got += block[at % self.BLOCK:][: n - len(got)]
        b[:n] = got
        self.pos += n
        return n


def _open_zip(c: httpx.Client, url: str, whole: bool) -> zipfile.ZipFile:
    """The download as a zip: read in pieces when the server allows it (and the file is large), else whole."""
    if not whole:
        try:
            head = c.head(url)
            size = int(head.headers.get("content-length") or 0)
            if head.status_code == 200 and head.headers.get("accept-ranges", "").lower() == "bytes" and size > 16 * 1024 * 1024:
                if size > DOWNLOAD_MAX:
                    raise RuntimeError("下載的檔案太大，不像插件")
                return zipfile.ZipFile(io.BufferedReader(_Remote(c, str(head.url), size), 256 * 1024))
        except (httpx.HTTPError, ValueError):
            pass
    r = c.get(url)
    if r.status_code != 200:
        raise RuntimeError(f"下載失敗：HTTP {r.status_code}")
    if len(r.content) > DOWNLOAD_MAX:
        raise RuntimeError("下載的檔案太大，不像插件")
    return zipfile.ZipFile(io.BytesIO(r.content))


def addon_files(z: zipfile.ZipFile, entry: Dict[str, Any], source: bool) -> Dict[str, bytes]:
    """The files of the addon's folders in a download, by their path from AddOns (Folder/…). A source archive's
    top folder and `inside` are left out of the paths; nothing outside the folders, nothing that would land
    elsewhere and no programs are taken."""
    folders = set(entry["folders"])
    files: Dict[str, bytes] = {}
    total = 0
    for info in z.infolist():
        name = info.filename
        if name.endswith("/") or "\\" in name:
            continue
        parts = name.split("/")
        if source:
            parts = parts[1:]                                   # the archive's own top folder (Owner-Repo-sha)
        if entry.get("inside"):
            if not parts or parts[0] != entry["inside"]:
                continue
            parts = parts[1:]
        if len(parts) < 2 or parts[0] not in folders:
            continue
        if any(p in ("", ".", "..") or ":" in p for p in parts) or name.lower().endswith(NOT_TAKEN):
            continue
        total += info.file_size
        if total > FOLDER_MAX:
            raise RuntimeError("插件解開後太大")
        files["/".join(parts)] = z.read(info)
    return files


def install(addons_dir: Path, entry: Dict[str, Any], release: Dict[str, Any], client: Optional[httpx.Client] = None,
            whole: bool = False) -> List[str]:
    """Download a release and put the addon's folders in AddOns in place of the old ones. Every folder is written
    beside first (.Folder.new); only when all are there and made for this game are they swapped in."""
    c = _client(client)
    flavor, interface = flavor_of(addons_dir), game_interface(addons_dir)
    with _open_zip(c, release["url"], whole) as z:
        files = addon_files(z, entry, release.get("source", False))
    by_folder: Dict[str, Dict[str, bytes]] = {f: {} for f in entry["folders"]}
    for path, data in files.items():
        by_folder[path.split("/")[0]][path] = data
    missing = [f for f, got in by_folder.items() if not got]
    if missing:
        raise RuntimeError("下載裡沒有 " + "、".join(missing))
    wrong = [f for f, got in by_folder.items() if not made_for(got, f, flavor, interface)]
    if wrong:
        raise RuntimeError("下載的 " + "、".join(wrong) + " 不是這個遊戲版本用的")
    fresh = {f: addons_dir / f".{f}.new" for f in entry["folders"]}
    try:
        for folder, got in by_folder.items():
            if fresh[folder].exists():
                shutil.rmtree(fresh[folder])
            for path, data in got.items():
                dest = addons_dir.joinpath(f".{folder}.new", *path.split("/")[1:])
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
        for folder in entry["folders"]:                          # all written: swapped in, one folder after another
            dest, old = addons_dir / folder, addons_dir / f".{folder}.old"
            if old.exists():
                shutil.rmtree(old)
            if dest.exists():
                dest.rename(old)
            fresh[folder].rename(dest)
            shutil.rmtree(old, ignore_errors=True)
    finally:
        for path in fresh.values():
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
    return entry["folders"]


# ------------------------------------------------------------------ all of it, for the window
def look(addons_dirs: List[Path], home: Path, client: Optional[httpx.Client] = None,
         ask: bool = True) -> List[Dict[str, Any]]:
    """Each AddOns folder with each addon of the catalog: what is installed, the newest release (asked of GitHub
    when `ask`), whether it is behind, and any problem; and the folders not looked after here."""
    load_found(home)
    state = read_state(home)
    asked: Dict[Tuple[str, Optional[str]], Any] = {}
    out = []
    for d in addons_dirs:
        flavor = flavor_of(d)
        rows = []
        for e in CATALOG:
            have = installed(d, e, state)
            rel, problem = None, None
            if ask:
                key = (e["id"], flavor)
                if key not in asked:
                    try:
                        asked[key] = latest(e, flavor, client, home)
                    except (RuntimeError, httpx.HTTPError, ValueError) as err:
                        asked[key] = err
                got = asked[key]
                rel, problem = (None, str(got)) if isinstance(got, Exception) else (got, None)
            rows.append({"id": e["id"], "name": e["name"], "about": e["about"], "repo": e["repo"], "found": bool(e.get("found")),
                         "folders": e["folders"], **({"asset": e["asset"]} if e.get("asset") else {}),
                         "page": f"https://github.com/{e['repo']}", **have, "latest": rel, "problem": problem,
                         "behind": behind(have, rel)})
        out.append({"folder": str(d), "game": d.parent.parent.name, "flavor": flavor, "addons": rows, "others": others(d),
                    "details": details(d)})
    return out


# What an addon's .toc says of itself, told to the server for the folders not looked after here, so where each comes
# from can be found there (and added to the catalog) without the computer at hand. Only the .toc's own words: no
# file is read beyond it, no path, nothing of the player's.
DETAIL_FIELDS = {"title": "Title", "version": "Version", "author": "Author", "website": "X-Website",
                 "curse": "X-Curse-Project-ID", "wago": "X-Wago-ID", "wowi": "X-WoWI-ID", "category": "X-Category"}
DETAILS_MAX = 400


def detail(addons_dir: Path, folder: str, flavor: Optional[str], interface: Optional[int]) -> Dict[str, Any]:
    """One folder not looked after, as its .toc tells it: {"folder", "toc" (which .toc the game reads, None when
    there is none: a folder left behind), "loads" (made for this game: a .toc of its flavour or its interface listed),
    "interface" (the numbers listed), title, version, author, notes, website, curse / wago / wowi (the ids of those
    sites), category, "github" (owner/repo, from any ## line), "deps" (the addons it needs), "lod" (loaded on
    demand, as a part of another), "modified" (the folder's newest file, YYYY-MM-DD)}."""
    d = addons_dir / folder
    out: Dict[str, Any] = {"folder": folder[:80]}
    names = ([f"{folder}_{flavor}.toc", f"{folder}-{flavor}.toc"] if flavor else []) + [f"{folder}.toc"]
    toc = next((n for n in names if (d / n).is_file()), None)
    out["toc"] = toc
    try:
        newest = max((p.stat().st_mtime for p in d.iterdir()), default=None)
        out["modified"] = time.strftime("%Y-%m-%d", time.localtime(newest)) if newest else None
    except OSError:
        out["modified"] = None
    if not toc:
        out["loads"] = False
        return out
    text = _toc_text(d, folder, flavor) or ""
    listed = [int(n) for n in re.findall(r"\d+", toc_field(text, "Interface") or "")][:12]
    out["interface"] = listed
    out["loads"] = toc != f"{folder}.toc" or interface is None or interface in listed
    for key, field in DETAIL_FIELDS.items():
        v = toc_field(text, field)
        if v and not v.startswith("@"):                  # @project-version@: a packager's word never filled in
            out[key] = v[:200]
    notes = toc_field(text, "Notes-zhTW") or toc_field(text, "Notes")
    if notes:
        out["notes"] = notes[:200]
    out["github"] = toc_home(addons_dir, folder, flavor)
    deps = toc_field(text, "RequiredDeps") or toc_field(text, "Dependencies") or toc_field(text, "Dep")
    out["deps"] = [x.strip()[:80] for x in (deps or "").split(",") if x.strip()][:10]
    out["lod"] = (toc_field(text, "LoadOnDemand") or "").strip() == "1"
    return {k: v for k, v in out.items() if v not in (None, [], "") or k in ("toc", "loads")}


def details(addons_dir: Path) -> List[Dict[str, Any]]:
    """Every folder not looked after, as detail() tells it."""
    flavor, interface = flavor_of(addons_dir), game_interface(addons_dir)
    out = []
    for folder in others(addons_dir)[:DETAILS_MAX]:
        try:
            out.append(detail(addons_dir, folder, flavor, interface))
        except (OSError, ValueError) as e:
            out.append({"folder": folder[:80], "toc": None, "loads": False, "error": str(e)[:120]})
    return out


def for_cloud(games: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What look() found, as the server keeps it for this computer: per game, the catalog's addons installed
    (version and the release put in), the other folders' names and what each one's .toc says (details);
    not where the game is."""
    return [{"flavor": g["flavor"], "others": g["others"], "details": g.get("details") or [],
             "addons": [{"id": a["id"], "name": a["name"], "version": a["version"], "tag": a["tag"],
                         **({"repo": a["repo"], "folders": a["folders"], "asset": a.get("asset")} if a.get("found") else {})}
                        for a in g["addons"] if a["present"]]} for g in games]


def update(addons_dirs: List[Path], home: Path, ids: Optional[List[str]] = None, client: Optional[httpx.Client] = None,
           progress: Optional[Callable[[str], None]] = None, install_missing: bool = False) -> Dict[str, Any]:
    """Bring addons up to date: those named in `ids` (installed or not), or every installed one that is behind.
    An addon kept at a chosen version (install_release) is left alone unless named in `ids`; named, it is brought to the
    newest and no longer kept. A locked one (lock()) is never touched, named or not.
    -> {"done": [names], "failed": [(name, why)], "same": [names], "pinned": [names], "locked": [names]}."""
    load_found(home)
    c = _client(client)
    state = read_state(home)
    done, failed, same, pinned, locked = [], [], [], [], []
    for d in addons_dirs:
        flavor = flavor_of(d)
        for e in CATALOG:
            if ids is not None and e["id"] not in ids:
                continue
            have = installed(d, e, state)
            if not have["present"] and not (install_missing or ids is not None):
                continue
            if have["locked"]:
                locked.append(e["name"])
                continue
            if have["pinned"] and ids is None:
                pinned.append(e["name"])
                continue
            try:
                rel = latest(e, flavor, client, home)
                if have["present"] and not behind(have, rel) and ids is None:
                    same.append(e["name"])
                    continue
                if progress:
                    progress(f"{e['name']} {release_name(rel['tag'])} 下載中…")
                install(d, e, rel, c)
                state.setdefault(str(d), {})[e["id"]] = {"tag": rel["tag"], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                write_state(home, state)
                done.append(e["name"])
            except (RuntimeError, httpx.HTTPError, OSError, zipfile.BadZipFile) as err:
                log.warning("could not update %s: %s", e["name"], err)
                failed.append((e["name"], str(err)))
    return {"done": done, "failed": failed, "same": same, "pinned": pinned, "locked": locked}


# ------------------------------------------------------------------ taking addons out (跨電腦同步 · 自訂)
REMOVED = "removed-addons"                  # under the program's home: what was taken out, a folder each time


def remove(addons_dir: Path, home: Path, names: List[str]) -> Dict[str, Any]:
    """Take addons out of one AddOns folder: each name a catalog addon's id (all its folders) or another folder's
    name. Nothing is deleted: the folders are moved to <home>/removed-addons/<time>/<game>/, to be put back by
    hand. Never the program's own addon, nothing hidden, nothing that is not a folder right in AddOns.
    -> {"done": [names], "failed": [(name, why)], "kept_in": the folder they went to, or None}."""
    load_found(home)
    by_id = {e["id"]: e for e in CATALOG}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    where = home / REMOVED / stamp / (addons_dir.parent.parent.name or "game")
    state = read_state(home)
    done, failed = [], []
    for name in names:
        entry = by_id.get(name)
        folders = entry["folders"] if entry else [name]
        shown = entry["name"] if entry else name
        bad = [f for f in folders if not f or f.startswith(".") or "/" in f or "\\" in f or f in ("..", "AdventureCollector")]
        if bad:
            failed.append((shown, "不能刪這個"))
            continue
        there = [f for f in folders if (addons_dir / f).is_dir() and not (addons_dir / f).is_symlink()]
        if not there:
            failed.append((shown, "找不到"))
            continue
        try:
            where.mkdir(parents=True, exist_ok=True)
            for f in there:
                shutil.move(str(addons_dir / f), str(where / f))
            if entry:
                state.get(str(addons_dir), {}).pop(entry["id"], None)
            done.append(shown)
        except OSError as err:
            log.warning("could not take out %s: %s", shown, err)
            failed.append((shown, str(err)))
    if done:
        write_state(home, state)
    return {"done": done, "failed": failed, "kept_in": str(where) if done else None}


# ------------------------------------------------------------------ finding where other addons come from
# An addon's .toc often names its home (## X-Website: https://github.com/owner/repo). For the addons not in the
# catalog, that home is asked for its newest release; a release whose zip holds the addon's own folders, made for
# this game, is offered (never added by itself). Added ones are kept in <home>/found-addons.json and join CATALOG.
FOUND = "found-addons.json"
GITHUB_URL = re.compile(r"github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?(?=$|[/#?\s\"'])", re.I)
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
OTHER_GAMES = ("classic", "vanilla", "era", "retail", "mainline", "wrath", "wotlk", "cata", "mists", "mop", "bcc", "tbc", "sod")
_found_loaded: set = set()


def found_id(repo: str) -> str:
    return "gh-" + re.sub(r"[^a-z0-9]+", "-", repo.lower()).strip("-")[:37]


def good_entry(e: Any) -> bool:
    """A found addon as kept or as told by another computer: a GitHub repo, folders right in AddOns, not the catalog's."""
    if not isinstance(e, dict) or not REPO.match(str(e.get("repo") or "")) or e.get("id") != found_id(e["repo"]):
        return False
    folders = e.get("folders")
    taken = {f for x in CATALOG if not x.get("found") for f in x["folders"]} | {"AdventureCollector"}
    return (isinstance(folders, list) and 0 < len(folders) <= 10 and isinstance(e.get("name"), str) and
            all(isinstance(f, str) and re.match(r"^[A-Za-z0-9_.-]{1,80}$", f) and not f.startswith(".") and f not in taken
                for f in folders) and (e.get("asset") is None or isinstance(e.get("asset"), str)))


def _join(e: Dict[str, Any]) -> bool:
    if not good_entry(e) or any(x["id"] == e["id"] for x in CATALOG):
        return False
    CATALOG.append({"id": e["id"], "name": e["name"][:80], "repo": e["repo"], "folders": list(e["folders"]),
                    **({"asset": e["asset"]} if e.get("asset") else {}), "about": (e.get("about") or "從 GitHub 找到")[:80],
                    "found": True})
    return True


def load_found(home: Path) -> None:
    """The addons added from 尋找下載來源, joined to CATALOG (once a home)."""
    if str(home) in _found_loaded:
        return
    _found_loaded.add(str(home))
    try:
        for e in json.loads((home / FOUND).read_text(encoding="utf-8")):
            _join(e)
    except (OSError, ValueError, TypeError):
        pass


def _save_found(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    keep = [{k: e[k] for k in ("id", "name", "repo", "folders", "asset", "about") if k in e} for e in CATALOG if e.get("found")]
    (home / FOUND).write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")


def add_found(home: Path, entry: Dict[str, Any]) -> bool:
    """Look after an addon found (or told by another of this player's computers) from now on."""
    load_found(home)
    if not _join(entry):
        return False
    _save_found(home)
    return True


def forget_found(home: Path, addon_id: str) -> bool:
    """No longer look after a found addon (its folders stay where they are)."""
    load_found(home)
    before = len(CATALOG)
    CATALOG[:] = [e for e in CATALOG if not (e.get("found") and e["id"] == addon_id)]
    if len(CATALOG) == before:
        return False
    _save_found(home)
    return True


def adopt(home: Path, devices: List[Dict[str, Any]], ids: Optional[List[str]]) -> List[str]:
    """Found addons another computer looks after, to be put in here too (asked for by id): joined to CATALOG."""
    load_found(home)
    added = []
    for pc in devices or []:
        for g in pc.get("games") or []:
            for a in g.get("addons") or []:
                if ids is not None and a.get("id") in ids and a.get("repo") and add_found(home, a):
                    added.append(a["name"])
    return added


def asset_pattern(name: str, tag: str) -> str:
    """A release file's name as a pattern for the next releases: its version left open (WaypointTracker-v1.6.0.zip
    -> ^WaypointTracker\\-v.+\\.zip$)."""
    ver = release_name(tag)
    if ver and ver in name:
        head, tail = name.split(ver, 1)
        return "^" + re.escape(head) + ".+" + re.escape(tail) + "$"
    return "^" + re.escape(name) + "$"


def toc_home(addons_dir: Path, folder: str, flavor: Optional[str]) -> Optional[str]:
    """The GitHub repo an addon's .toc names (any ## field), or None."""
    text = _toc_text(addons_dir / folder, folder, flavor) or ""
    for line in text.splitlines():
        if line.startswith("##"):
            m = GITHUB_URL.search(line)
            if m and m.group(2).lower() not in ("sponsors",) and m.group(1).lower() != "sponsors":
                return f"{m.group(1)}/{m.group(2)}"
    return None


SEARCH_MAX = 4                                       # addons looked for by name in one 尋找下載來源 (up to two searches each;
                                                     # GitHub allows 10 a minute)


def search_words(name: str, flavor: Optional[str] = None) -> List[str]:
    """What to search GitHub for, for a folder, a version left off (Foo-v1.2 -> Foo): its words and the game's
    flavour anywhere in a repo (WaypointTracker -> "Waypoint Tracker Forever", as wowforever-waypoint-tracker is
    found by), then its name in a repo's name."""
    name = re.sub(r"[-_ ]v?\d+(\.\d+)+.*$", "", name)
    words = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|[_\-.]+", " ", name).split())
    out = [f"{words} {flavor}"] if flavor and flavor.lower() not in words.lower().split() else [words] if flavor else []
    return out + [f"{name} in:name"]


def _title(files: Dict[str, bytes], folder: str, flavor: Optional[str]) -> Optional[str]:
    """The ## Title of a folder's .toc among a zip's files (its flavour's first)."""
    names = ([f"{folder}/{folder}_{flavor}.toc", f"{folder}/{folder}-{flavor}.toc"] if flavor else []) + [f"{folder}/{folder}.toc"]
    for n in names:
        v = next((v for k, v in files.items() if k.lower() == n.lower()), None)
        if v:
            return toc_field(v.decode("utf-8", "replace"), "Title")
    return None


def _check(c: httpx.Client, repo: str, here: List[str], flavor: Optional[str], interface: Optional[int],
           title: Optional[str] = None) -> Dict[str, Any]:
    """Whether a repo's newest release holds the addon folders `here` for this game. With `title` (an addon looked
    for by name) only the first of `here` must be in it, and its .toc's title must be the same as the one here,
    so another addon of the same name is not taken; the others of `here` count when in it too."""
    row: Dict[str, Any] = {"folders": list(here), "repo": repo, "ok": False}
    try:
        r = c.get(f"{API}/repos/{repo}/releases/latest")
        if r.status_code in (403, 429):
            raise RuntimeError("GitHub 暫時不讓再問，等一下再試")
        if r.status_code != 200:
            raise RuntimeError("GitHub 上沒有發布的版本" if r.status_code == 404 else f"GitHub 回 HTTP {r.status_code}")
        rel = r.json()
        tag = rel.get("tag_name") or ""
        zips = [a for a in rel.get("assets") or [] if str(a.get("name", "")).lower().endswith(".zip")]

        def rank(a: Dict[str, Any]) -> int:
            n = a["name"].lower()
            return (2 if flavor and flavor.lower() in n else 0) - (1 if any(w in re.split(r"[^a-z]+", n) for w in OTHER_GAMES) else 0)
        zips.sort(key=rank, reverse=True)
        why = "最新版沒有附 zip 檔" if not zips else "壓縮檔裡沒有這個插件的資料夾"
        need = here[:1] if title is not None else here
        for a in zips[:3]:
            z = _open_zip(c, a["browser_download_url"], whole=False)
            tops: Dict[str, Dict[str, bytes]] = {}
            for info in z.infolist():
                parts = info.filename.replace("\\", "/").split("/")
                if len(parts) == 2 and parts[1].lower().endswith(".toc"):
                    tops.setdefault(parts[0], {})[info.filename] = z.read(info) if info.file_size < 64 * 1024 else b""
            if not all(f in tops for f in need):
                continue
            if not made_for(tops[here[0]], here[0], flavor, interface):
                why = "最新版不是這個遊戲版本用的"
                continue
            if title and (_title(tops[here[0]], here[0], flavor) or "").strip().lower() != title.strip().lower():
                why = "同名的別的插件（標題不一樣）"
                continue
            folders = sorted(tops)
            entry = {"id": found_id(repo), "name": here[0], "repo": repo, "folders": folders,
                     "asset": asset_pattern(a["name"], tag), "about": "從 GitHub 找到"}
            if not good_entry(entry):
                why = "壓縮檔裡有這裡已經管理的資料夾"
                continue
            row.update(ok=True, entry=entry, tag=tag, asset=a["name"], folders=[f for f in here if f in tops])
            break
        else:
            row["why"] = why
    except (RuntimeError, httpx.HTTPError, zipfile.BadZipFile, ValueError, OSError) as e:
        row["why"] = str(e)
    return row


def discover(addons_dir: Path, home: Path, client: Optional[httpx.Client] = None) -> List[Dict[str, Any]]:
    """For the addons here not looked after: where each comes from, checked against the newest release.
    -> [{"folders": [the ones here], "repo", "ok": bool, "entry" (when ok), "tag", "why" (when not), "searched"}].
    Where its .toc names its GitHub home, that; else (at most SEARCH_MAX addons a time) GitHub is searched for a
    repo of its folder's name, and one whose release holds a folder of that name and .toc title is taken
    ("searched": True; "repo" None when none was)."""
    load_found(home)
    flavor, interface = flavor_of(addons_dir), game_interface(addons_dir)
    by_repo: Dict[str, List[str]] = {}
    plain: List[str] = []
    for folder in others(addons_dir):
        repo = toc_home(addons_dir, folder, flavor)
        if repo:
            by_repo.setdefault(repo, []).append(folder)
        else:
            plain.append(folder)
    c = _client(client)
    out = [_check(c, repo, here, flavor, interface) for repo, here in by_repo.items()]
    # the ones naming no home, by name: an addon with its parts (Foo, Foo_Options) as one
    mains = [f for f in plain if not any(f != m and f.lower().startswith((m + "_").lower()) or
                                         f != m and f.lower().startswith((m + "-").lower()) for m in plain)]
    refused = False
    for main in mains[:SEARCH_MAX]:
        here = [main] + [f for f in plain if f != main and f.lower().startswith((main.lower() + "_", main.lower() + "-"))]
        row: Dict[str, Any] = {"folders": here, "repo": None, "ok": False, "searched": True}
        title = toc_field(_toc_text(addons_dir / main, main, flavor), "Title") or main
        if refused:
            row["why"] = "GitHub 暫時不讓再搜尋，等一下再試"
            out.append(row)
            continue
        try:
            repos: List[str] = []
            for q in search_words(main, flavor):
                r = c.get(f"{API}/search/repositories", params={"q": f"{q} fork:false", "per_page": 5})
                if r.status_code in (403, 429):
                    refused = True
                    raise RuntimeError("GitHub 暫時不讓再搜尋，等一下再試")
                items = r.json().get("items") if r.status_code == 200 else None
                repos += [i["full_name"] for i in items or [] if isinstance(i, dict) and REPO.match(str(i.get("full_name") or ""))
                          and i["full_name"] not in repos]
            row["why"] = "插件的檔案沒寫 GitHub，用名字也搜不到"
            for repo in repos[:6]:
                got = _check(c, repo, here, flavor, interface, title=title)
                if got["ok"]:
                    row = {**got, "searched": True}
                    break
                row.update(repo=repo, why=got.get("why"))
        except (RuntimeError, httpx.HTTPError, ValueError) as e:
            row["why"] = str(e)
        out.append(row)
    if len(mains) > SEARCH_MAX:
        out.append({"folders": mains[SEARCH_MAX:], "repo": None, "ok": False, "searched": True,
                    "why": f"一次只用名字找 {SEARCH_MAX} 個，等一分鐘再按一次「尋找下載來源」找其餘的"})
    return out
