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
            "tag": kept.get("tag") if here else None, "installed_at": kept.get("at") if here else None}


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
    rel = r.json()
    out = {"tag": rel.get("tag_name") or "", "page": rel.get("html_url"), "published": rel.get("published_at")}
    if entry.get("asset"):
        pattern = re.compile(entry["asset"].replace("{flavor}", re.escape(flavor or "")), re.I)
        asset = next((a for a in rel.get("assets") or [] if pattern.search(a.get("name") or "")), None)
        if not asset:
            raise RuntimeError("最新版沒有這個遊戲版本的檔案")
        out.update(url=asset["browser_download_url"], size=asset.get("size"), source=False)
    else:
        out.update(url=rel.get("zipball_url"), size=None, source=True)
    if not out["tag"] or not out["url"]:
        raise RuntimeError("GitHub 的回答裡沒有版本")
    return out, r.headers.get("etag")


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
            rows.append({"id": e["id"], "name": e["name"], "about": e["about"], "repo": e["repo"],
                         "page": f"https://github.com/{e['repo']}", **have, "latest": rel, "problem": problem,
                         "behind": behind(have, rel)})
        out.append({"folder": str(d), "game": d.parent.parent.name, "flavor": flavor, "addons": rows, "others": others(d)})
    return out


def for_cloud(games: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What look() found, as the server keeps it for this computer: per game, the catalog's addons installed
    (version and the release put in) and the other folders' names; not where the game is."""
    return [{"flavor": g["flavor"], "others": g["others"],
             "addons": [{"id": a["id"], "name": a["name"], "version": a["version"], "tag": a["tag"]}
                        for a in g["addons"] if a["present"]]} for g in games]


def update(addons_dirs: List[Path], home: Path, ids: Optional[List[str]] = None, client: Optional[httpx.Client] = None,
           progress: Optional[Callable[[str], None]] = None, install_missing: bool = False) -> Dict[str, Any]:
    """Bring addons up to date: those named in `ids` (installed or not), or every installed one that is behind.
    -> {"done": [names], "failed": [(name, why)], "same": [names]}."""
    c = _client(client)
    state = read_state(home)
    done, failed, same = [], [], []
    for d in addons_dirs:
        flavor = flavor_of(d)
        for e in CATALOG:
            if ids is not None and e["id"] not in ids:
                continue
            have = installed(d, e, state)
            if not have["present"] and not (install_missing or ids is not None):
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
    return {"done": done, "failed": failed, "same": same}


# ------------------------------------------------------------------ taking addons out (跨電腦同步 · 自訂)
REMOVED = "removed-addons"                  # under the program's home: what was taken out, a folder each time


def remove(addons_dir: Path, home: Path, names: List[str]) -> Dict[str, Any]:
    """Take addons out of one AddOns folder: each name a catalog addon's id (all its folders) or another folder's
    name. Nothing is deleted: the folders are moved to <home>/removed-addons/<time>/<game>/, to be put back by
    hand. Never the program's own addon, nothing hidden, nothing that is not a folder right in AddOns.
    -> {"done": [names], "failed": [(name, why)], "kept_in": the folder they went to, or None}."""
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
