"""UI 設定備份: the game's settings (the WTF folder) kept as zips on this computer, to go back to.

What the game keeps of the UI is plain files under <game>/_x_/WTF: every addon's settings (SavedVariables/*.lua,
for the account and for each character), key bindings, macros, Edit Mode layouts, window positions
(layout-local.txt), which addons each character has on (AddOns.txt), and the game's own Config.wtf. A backup is
all of them in one zip, in ~/.adventuresync/ui-backups/<game folder>/, with a manifest.json inside saying when,
why, and what. Left out: the game's own one-step copies (*.bak, *.old), cache.md5, and this project's
AdventureCollector.lua (the recorded data, big and kept on the server already).

The game reads these at start and writes them at logout, /reload and quitting: a backup taken while it runs holds
what was last written, and a restore is refused while it runs (the game would write over it). A restore puts back
every file the backup holds, in place of what is there, and leaves files it does not hold (an addon's settings
from after it, say); before it, what is there now is backed up too (還原前), so a restore can be undone.

Backups taken by themselves (before an addon is updated or changed) are kept to the newest AUTO_KEPT per game; one
taken by hand is kept until deleted. A backup with the same contents as the newest one is not made again.
"""
import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("adventuresync")

FOLDER = "ui-backups"
MANIFEST = "manifest.json"
AUTO_KEPT = 20
LEFT_OUT = re.compile(r"(\.bak|\.old|(^|/)cache\.md5|(^|/)AdventureCollector\.lua)$", re.I)
SIZE_MAX = 300 * 1024 * 1024                  # bytes, all files together: no game's settings come near it
REASONS = {"manual": "手動", "update": "更新插件前", "version": "換版本前", "custom": "自訂前", "restore": "還原前",
           "daily": "每天自動"}


def wtf_of(addons_dir: Path) -> Path:
    """<game>/_x_/Interface/AddOns -> <game>/_x_/WTF."""
    return Path(addons_dir).parent.parent / "WTF"


def game_key(wtf: Path) -> str:
    """The folder backups of one game are kept in: its _x_ folder's name (_forever_)."""
    return re.sub(r"[^\w.-]+", "_", Path(wtf).parent.name) or "game"


def game_running() -> bool:
    """Whether the game is running on this computer: Wow.exe, WowClassic.exe … on Windows; on macOS the program
    inside World of Warcraft.app, World of Warcraft Classic.app … (or one called Wow…)."""
    if sys.platform.startswith("win"):
        try:
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        names = {line.split('","')[0].strip('"').lower() for line in out.splitlines() if line}
        return any(re.match(r"^wow[\w-]*\.exe$", n) for n in names)
    try:
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return running_in(out.splitlines())


def running_in(commands: List[str]) -> bool:
    """Whether one of these programs (as `ps -o comm` gives them: a path, or a name) is the game on macOS."""
    for c in commands:
        name = c.strip().rsplit("/", 1)[-1].lower()
        if name.startswith("world of warcraft") or re.match(r"^wow(classic|b|t)?(-64)?$", name):
            return True
    return False


def _files(wtf: Path) -> List[Path]:
    got = []
    for p in sorted(wtf.rglob("*")):
        if p.is_file() and not LEFT_OUT.search(p.relative_to(wtf).as_posix()):
            got.append(p)
    return got


def _digest(wtf: Path, files: List[Path]) -> Tuple[str, Dict[str, List[Any]]]:
    """(one digest of everything, and each file's [size, digest]: what tells two backups apart, file by file)."""
    h = hashlib.sha1()
    index: Dict[str, List[Any]] = {}
    for p in files:
        rel, data = p.relative_to(wtf).as_posix(), p.read_bytes()
        h.update(rel.encode("utf-8") + b"\0")
        h.update(data)
        index[rel] = [len(data), hashlib.sha1(data).hexdigest()[:16]]
    return h.hexdigest(), index


# ------------------------------------------------------------------ what a backup holds, in words
KINDS = {"bindings-cache.wtf": "按鍵", "macros-cache.txt": "巨集", "edit-mode-cache-account.txt": "編輯模式配置",
         "edit-mode-cache-character.txt": "編輯模式配置", "config-cache.wtf": "介面選項", "layout-local.txt": "視窗位置",
         "addons.txt": "開啟的插件", "chat-cache.txt": "聊天視窗", "chat-frontend-cache.txt": "聊天視窗",
         "click-bindings-cache.txt": "點擊施法", "character-list-order.txt": "角色排序", "tts-cache-account.txt": "文字轉語音",
         "tts-cache-character.txt": "文字轉語音", "config.wtf": "畫面與聲音設定"}
ORDER = ("按鍵", "巨集", "編輯模式配置", "介面選項", "視窗位置", "開啟的插件", "聊天視窗", "點擊施法", "角色排序", "文字轉語音",
         "畫面與聲音設定")


def label(rel: str) -> Tuple[str, str, bool]:
    """A file of WTF as said to a player: (whose: 帳號 / a character's folder name / 系統, what: an addon's name or a kind
    of setting, whether it is an addon's settings). Account/A#1/94/亞克-斯迪/SavedVariables/Questie.lua ->
    ("亞克-斯迪", "Questie", True)."""
    parts = rel.split("/")
    name = parts[-1]
    if len(parts) >= 2 and parts[-2] == "SavedVariables" and name.lower().endswith(".lua"):
        addon = name[:-4]
        if parts[0] != "Account" or len(parts) <= 4:
            return ("帳號" if parts[0] == "Account" else "系統"), addon, True
        return parts[-3], addon, True
    kind = KINDS.get(name.lower(), "其他")
    if parts[0] != "Account":
        return "系統", kind, False
    return ("帳號" if len(parts) <= 3 else parts[-2]), kind, False


def _macros(data: bytes) -> int:
    return len(re.findall(rb"^MACRO\s", data, re.M))


def summary(index: Dict[str, Any], macros: Dict[str, int]) -> Dict[str, Any]:
    """What a backup holds, sorted for saying: {whose: {"addons": [...], "builtin": [...], "kinds": [...], "macros": n}},
    帳號 first, 系統 last."""
    out: Dict[str, Dict[str, Any]] = {}
    for rel in index:
        whose, what, addon = label(rel)
        held = out.setdefault(whose, {"addons": [], "builtin": [], "kinds": [], "macros": 0})
        if addon:
            held["builtin" if what.startswith("Blizzard_") else "addons"].append(what)
        elif what not in held["kinds"] and what != "其他":
            held["kinds"].append(what)
        if what == "巨集":
            held["macros"] += macros.get(rel, 0)
    for held in out.values():
        held["addons"].sort(key=str.lower)
        held["kinds"].sort(key=lambda k: ORDER.index(k) if k in ORDER else len(ORDER))
    return dict(sorted(out.items(), key=lambda kv: (kv[0] != "帳號", kv[0] == "系統", kv[0])))


MAIN_KINDS = ("按鍵", "巨集", "編輯模式配置", "視窗位置", "開啟的插件", "畫面與聲音設定")   # said; the rest only counted


def addon_names(names: List[str]) -> List[str]:
    """Addons' names as said: one's parts (ZPerl_RaidAdmin beside ZPerl) folded into it."""
    have = set(names)
    return [n for n in names if not ("_" in n and n.split("_")[0] in have)]


def details(b: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A backup's contents for laying out: [{"whose": 帳號 / a character / 系統, "addons": [names], "kinds": [words]}]."""
    out = []
    for whose, held in b["summary"].items():
        kinds = []
        for kind in held["kinds"]:
            if kind == "巨集":                           # an empty macro file is no macros
                if held["macros"]:
                    kinds.append(f"巨集{held['macros']}個")
            elif kind in MAIN_KINDS:
                kinds.append(kind)
        if not kinds and not held["addons"] and held["builtin"]:
            kinds.append("遊戲內建設定")
        out.append({"whose": whose, "addons": addon_names(held["addons"]), "kinds": kinds})
    return out


def describe(b: Dict[str, Any]) -> List[str]:
    """A backup's contents in lines: one for the account, one per character, one for the game's own settings."""
    lines = []
    for d in details(b):
        bits = ([f"{len(d['addons'])}個插件（" + "、".join(d["addons"][:6]) + ("…" if len(d["addons"]) > 6 else "") + "）"]
                if d["addons"] else []) + d["kinds"]
        lines.append(f"{d['whose']}：" + ("、".join(bits) if bits else "沒有設定"))
    return lines


def compare(older: Optional[Dict[str, Any]], newer: Dict[str, Any]) -> Dict[str, List[str]]:
    """What changed from one backup to the next, said: {"changed", "added", "gone"}, each '帳號：Questie、按鍵'
    lines; None-ish (all empty) when nothing did. Without an older one, everything is empty too."""
    by = compare_by(older, newer)
    return {k: [f"{whose}：" + "、".join(whats) for whose, whats in v.items()] for k, v in by.items()}


def compare_by(older: Optional[Dict[str, Any]], newer: Dict[str, Any]) -> Dict[str, Dict[str, List[str]]]:
    """As compare(), for laying out: {"changed" / "added" / "gone": {whose: [what, ...]}}, 帳號 first, 系統 last."""
    if not older:
        return {"changed": {}, "added": {}, "gone": {}}
    a, b = older["index"], newer["index"]
    rels = {"changed": [r for r in b if r in a and a[r][1] and b[r][1] and a[r][1] != b[r][1]
                        or r in a and (not a[r][1] or not b[r][1]) and a[r][0] != b[r][0]],
            "added": [r for r in b if r not in a], "gone": [r for r in a if r not in b]}
    out = {}
    for k, files in rels.items():
        by: Dict[str, List[str]] = {}
        for r in files:
            whose, what, _ = label(r)
            what = "遊戲內建設定" if what.startswith("Blizzard_") else what
            if what not in by.setdefault(whose, []):
                by[whose].append(what)
        out[k] = {whose: sorted(whats, key=str.lower) for whose, whats in
                  sorted(by.items(), key=lambda kv: (kv[0] != "帳號", kv[0] == "系統", kv[0]))}
    return out


def changes_text(c: Dict[str, List[str]]) -> List[str]:
    out = []
    for k, words in (("changed", "改了"), ("added", "新增"), ("gone", "少了")):
        if c[k]:
            out.append(f"{words}　" + "；".join(c[k]))
    return out


def backups(home: Path, key: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every backup there is (of one game, when `key`), newest first: {path, key, made_at (epoch), reason, words,
    note, files, size (of the zip), manual, digest}."""
    root = Path(home) / FOLDER
    out = []
    for z in root.glob(f"{key}/*.zip" if key else "*/*.zip"):
        try:
            with zipfile.ZipFile(z) as f:
                m = json.loads(f.read(MANIFEST).decode("utf-8"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            continue
        reason = m.get("reason") or "manual"
        index, macros = m.get("index"), m.get("macros")
        if not isinstance(index, dict) or not isinstance(macros, dict):   # a backup from before these: read from the zip
            index, macros = _read_index(z)
        out.append({"path": str(z), "key": z.parent.name, "made_at": m.get("made_at") or z.stat().st_mtime,
                    "reason": reason, "words": REASONS.get(reason, reason), "note": m.get("note") or "",
                    "files": m.get("files") or 0, "size": z.stat().st_size, "manual": reason == "manual",
                    "digest": m.get("digest"), "game": m.get("game"), "index": index,
                    "summary": summary(index, macros)})
    return sorted(out, key=lambda b: b["made_at"], reverse=True)


def _read_index(z: Path) -> Tuple[Dict[str, List[Any]], Dict[str, int]]:
    index, macros = {}, {}
    try:
        with zipfile.ZipFile(z) as f:
            for i in f.infolist():
                if i.filename.startswith("WTF/") and not i.is_dir():
                    rel = i.filename[4:]
                    index[rel] = [i.file_size, None]
                    if rel.lower().endswith("macros-cache.txt"):
                        macros[rel] = _macros(f.read(i))
    except (OSError, zipfile.BadZipFile):
        pass
    return index, macros


def backup(wtf: Path, home: Path, reason: str = "manual", note: str = "", program: str = "") -> Optional[Dict[str, Any]]:
    """Back up a game's WTF folder. -> the backup (as backups() gives it), the newest one when nothing has changed since
    it (a backup by hand is made anyway, it being asked for), or None when there is no WTF folder."""
    wtf = Path(wtf)
    if not wtf.is_dir():
        return None
    files = _files(wtf)
    if sum(p.stat().st_size for p in files) > SIZE_MAX:
        raise RuntimeError("WTF 資料夾大得不尋常，沒有備份")
    key = game_key(wtf)
    digest, index = _digest(wtf, files)
    held = backups(home, key)
    if reason != "manual" and held and held[0]["digest"] == digest:
        return held[0]
    folder = Path(home) / FOLDER / key
    folder.mkdir(parents=True, exist_ok=True)
    at = time.time()
    name = time.strftime("%Y%m%d-%H%M%S", time.localtime(at)) + f"-{reason}"
    dest = folder / f"{name}.zip"
    n = 1
    while dest.exists():
        n += 1
        dest = folder / f"{name}-{n}.zip"
    part = dest.with_suffix(".part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in files:
                z.write(p, "WTF/" + p.relative_to(wtf).as_posix())
            macros = {p.relative_to(wtf).as_posix(): _macros(p.read_bytes()) for p in files
                      if p.name.lower() == "macros-cache.txt"}
            z.writestr(MANIFEST, json.dumps({"made_at": at, "reason": reason, "note": note[:80], "files": len(files),
                                             "digest": digest, "game": str(wtf.parent), "program": program,
                                             "index": index, "macros": macros}, ensure_ascii=False, indent=1))
        part.replace(dest)
    finally:
        if part.exists():
            part.unlink()
    prune(home, key)
    return next(b for b in backups(home, key) if b["path"] == str(dest))


def prune(home: Path, key: str) -> List[str]:
    """Delete the backups taken by themselves beyond the newest AUTO_KEPT of a game. -> what was deleted."""
    auto = [b for b in backups(home, key) if not b["manual"]]
    gone = []
    for b in auto[AUTO_KEPT:]:
        try:
            Path(b["path"]).unlink()
            gone.append(b["path"])
        except OSError:
            pass
    return gone


def _inside(home: Path, path: Path) -> bool:
    try:
        Path(path).resolve().relative_to((Path(home) / FOLDER).resolve())
        return True
    except ValueError:
        return False


def delete(home: Path, path: str) -> bool:
    p = Path(path)
    if not _inside(home, p) or p.suffix != ".zip" or not p.is_file():
        return False
    p.unlink()
    return True


def rename(home: Path, path: str, note: str) -> bool:
    """A backup's note (its name in the list) changed; one taken by itself and named is kept as one taken by hand."""
    p = Path(path)
    if not _inside(home, p) or not p.is_file():
        return False
    with zipfile.ZipFile(p) as z:
        items = {i.filename: z.read(i.filename) for i in z.infolist()}
    m = json.loads(items[MANIFEST].decode("utf-8"))
    m["note"] = note.strip()[:80]
    if m["note"]:
        m["reason"] = "manual"
    part = p.with_suffix(".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, data in items.items():
            z.writestr(name, json.dumps(m, ensure_ascii=False, indent=1) if name == MANIFEST else data)
    part.replace(p)
    return True


def addon_file(rel: str) -> Optional[str]:
    """The addon a file of WTF holds the settings of (its SavedVariables, for the account or a character), its parts
    folded in (ZPerl_RaidAdmin -> ZPerl); None for the game's own files and its built-in parts (Blizzard_…)."""
    whose, what, addon = label(rel)
    if not addon or what.startswith("Blizzard_") or whose == "系統":
        return None
    return what


def restore_scope(rel: str, only: Any) -> bool:
    """Whether a file is put back: every one (only None), every addon's settings ("addons"), or those of the addons
    named (a list; one named takes its parts too: ZPerl takes ZPerl_RaidAdmin)."""
    if only is None:
        return True
    name = addon_file(rel)
    if name is None:
        return False
    return only == "addons" or name in only or name.split("_")[0] in only


def addons_in(b: Dict[str, Any]) -> List[str]:
    """The addons a backup holds settings of, for choosing which to put back (parts folded into their addon)."""
    names = {addon_file(rel) for rel in b["index"]} - {None}
    return addon_names(sorted(names, key=str.lower))


def restore(home: Path, path: str, wtf: Path, running: Callable[[], bool] = game_running, program: str = "",
            only: Any = None) -> Dict[str, Any]:
    """Put a backup's files back in the game's WTF folder: all of them (only None), or only addons' settings ("addons",
    or a list of addons' names). All of them is refused while the game runs (it writes its own settings back when it
    closes); addons' settings are not: the game reads them on entering the world and writes them on leaving it, so
    put back at the character list they are read next time in (put back while in the world, the game writes over
    them when one logs out). What is there now is backed up first (還原前).
    -> {"files": how many put back, "before": that backup, "addons": the addons whose settings were put back}."""
    p, wtf = Path(path), Path(wtf)
    if not _inside(home, p) or not p.is_file():
        raise RuntimeError("找不到這份備份")
    if only is None and running():
        raise RuntimeError("遊戲還開著：還原全部設定要先完全關掉遊戲（不然遊戲關閉時會把設定寫回去）；只還原插件設定的話，登出到角色選擇畫面就可以")
    with zipfile.ZipFile(p) as z:
        names = [i for i in z.infolist() if i.filename.startswith("WTF/") and not i.is_dir()]
        wanted = {}
        for i in names:
            parts = i.filename[4:].split("/")
            if not parts or any(x in ("", ".", "..") or ":" in x or "\\" in x for x in parts):   # a backslash is a folder on Windows
                raise RuntimeError("備份裡有不對的路徑，沒有還原")
            if restore_scope("/".join(parts), only):
                wanted["/".join(parts)] = i
        if not wanted:
            raise RuntimeError("這份備份是空的" if only is None else "這份備份裡沒有選的插件設定")
        moved = account_moved(list(wanted), wtf)
        if moved:                                         # another computer's account folder: this one's instead
            wanted = {_moved(rel, moved): i for rel, i in wanted.items()}
        before = backup(wtf, home, "restore", program=program) if wtf.is_dir() else None
        temp = wtf.parent / ".WTF.restore"
        if temp.exists():
            shutil.rmtree(temp)
        try:
            for rel, i in wanted.items():                     # everything written aside first
                dest = temp.joinpath(*rel.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                data = z.read(i)
                if rel.lower() == "config.wtf":            # from the cloud, without the account's lines: keep this one's
                    from .uicloud import keep_private
                    here = wtf / "Config.wtf"
                    data = keep_private(data, here.read_bytes() if here.is_file() else None)
                dest.write_bytes(data)
            for rel in wanted:                                # then put in place, one file after another
                src, dest = temp.joinpath(*rel.split("/")), wtf.joinpath(*rel.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                src.replace(dest)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
    put = sorted({addon_file(rel) for rel in wanted} - {None}, key=str.lower)
    return {"files": len(wanted), "before": before, "addons": addon_names(put),
            "account": f"{moved[0]} → {moved[1]}" if moved else None}


def account_moved(rels: List[str], wtf: Path) -> Optional[Tuple[str, str]]:
    """(the backup's account folder, this computer's), when a backup holds one account folder (WTF/Account/<name>)
    that this computer does not have and this computer has exactly one: another computer, logged in to the same
    Battle.net account, may name it otherwise. None when nothing is to be moved."""
    theirs = {r.split("/")[1] for r in rels if r.startswith("Account/") and r.count("/") >= 2}
    here = [d.name for d in (Path(wtf) / "Account").iterdir() if d.is_dir() and d.name != "SavedVariables"] \
        if (Path(wtf) / "Account").is_dir() else []
    if len(theirs) != 1 or len(here) != 1:
        return None
    (t,) = theirs
    return None if t in here else (t, here[0])


def _moved(rel: str, moved: Tuple[str, str]) -> str:
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0] == "Account" and parts[1] == moved[0]:
        parts[1] = moved[1]
    return "/".join(parts)


def size_text(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, n // 1024)} KB"
