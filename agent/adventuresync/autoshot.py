"""The addon's 自動截圖 (BETA) kept the same on every computer.

The choice (on, how many, the interface on the picture) can be made in three places: in the game (the
gear menu), here in the sync program, or on another computer. Each carries the time it was made, and
the newest wins:

* the game's own (AdventureCollectorDB.settings, read from the SavedVariables file) newer than the
  server's: it is sent to the server (sync-settings, one choice per token);
* the server's newer than the game's: it is written into the addon's Settings.lua, which the addon
  reads at its next login or /reload (an addon cannot read a file while the game runs).
"""
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("adventuresync")

ADDON = "AdventureCollector"
FILE = "Settings.lua"
LEVELS = {"big": "大事件", "some": "偶爾", "often": "經常"}
CLEANS = {"auto": "自動判斷", "ui": "保留介面", "clean": "乾淨截圖"}


def of_game(db: Any) -> Optional[Dict[str, Any]]:
    """The choice as the addon holds it, or None from an addon before 自動截圖 (or one never started)."""
    s = db.get("settings") if isinstance(db, dict) else None
    if not isinstance(s, dict) or "autoShot" not in s:
        return None
    at = s.get("autoShotAt")
    return {"on": bool(s.get("autoShot")),
            "level": s.get("autoShotLevel") if s.get("autoShotLevel") in LEVELS else "some",
            "clean": s.get("autoShotClean") if s.get("autoShotClean") in CLEANS else "auto",
            "at": int(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else 0}


def lua(choice: Dict[str, Any]) -> str:
    return ("-- Written by the AdventureSync program: choices made there or on another computer (自動截圖 for now),\n"
            "-- with the time they were made. Core.lua takes them at login where they are newer than its own.\n"
            "AdventureCollectorRemote = { autoShot = { on = %s, level = \"%s\", clean = \"%s\", at = %d } }\n"
            % ("true" if choice["on"] else "false", choice["level"], choice["clean"], int(choice["at"])))


def write(game_dir: Path, choice: Dict[str, Any]) -> bool:
    """Settings.lua in this game's AdventureCollector folder; True when it changed. Nothing where the
    addon is not installed."""
    folder = game_dir / "Interface" / "AddOns" / ADDON
    if not folder.is_dir():
        return False
    path = folder / FILE
    text = lua(choice)
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return False
        path.write_text(text, encoding="utf-8")
    except OSError as e:
        log.warning("could not write %s: %s", path, e)
        return False
    return True


_read: Dict[Path, Tuple[Tuple[int, int], Any]] = {}


def games_of(wow_path: str) -> List[Tuple[Path, Any]]:
    """Each SavedVariables file of the addon as (its game folder, the saved table), read again only where
    the file changed."""
    from .core import DB_GLOBAL, _last_db, find_saved_variables, read_stable
    out = []
    for sv in find_saved_variables(wow_path):
        try:
            st = sv.stat()
            sig = (st.st_size, st.st_mtime_ns)
            if _read.get(sv, (None,))[0] != sig:
                db = _last_db.get(sv) if sv in _last_db else read_stable(sv).get(DB_GLOBAL)
                _read[sv] = (sig, db)
            out.append((sv.parents[4], _read[sv][1]))       # <flavor>/WTF/Account/X/SavedVariables/file
        except Exception as e:      # a file being written: tried again next time
            log.debug("自動截圖: could not read %s: %s", sv, e)
    return out


def reconcile(uploader: Any, games: List[Tuple[Path, Any]]) -> Optional[Dict[str, Any]]:
    """Make the server's choice and each game's agree, the newest winning. `games`: each game folder
    (<flavor>, holding WTF and Interface) with the addon's saved table last read there. Returns the
    choice now in force, or None when there is none yet (or the server cannot be asked)."""
    held = uploader.settings().get("auto_shot")
    held = held if isinstance(held, dict) and isinstance(held.get("at"), int) else None
    local = [(g, c) for g, c in ((g, of_game(db)) for g, db in games) if c]
    newest = max((c for _, c in local), key=lambda c: c["at"], default=None)
    if newest and newest["at"] > 0 and (held is None or newest["at"] > held["at"]):
        if not uploader.set_settings(auto_shot=newest):
            log.info("自動截圖: the game's choice sent to the server (%s)", LEVELS[newest["level"]] if newest["on"] else "off")
        held = newest
    if held:
        for game, choice in local:
            if choice["at"] < held["at"] and write(game, held):
                log.info("自動截圖: %s written for %s (taken at the next login or /reload)", FILE, game)
    return held


def kept(old: Path) -> Optional[bytes]:
    """The Settings.lua of an addon folder about to be replaced (by an update), to put back into the new one."""
    try:
        return (old / FILE).read_bytes() if (old / FILE).is_file() else None
    except OSError:
        return None


def choose(uploader: Any, games: List[Path], on: bool, level: str, clean: str) -> List[str]:
    """A choice made here in the sync program: sent to the server and written for every game at once.
    Returns the problems (empty: done)."""
    choice = {"on": bool(on), "level": level if level in LEVELS else "some",
              "clean": clean if clean in CLEANS else "auto", "at": int(time.time())}
    problems = uploader.set_settings(auto_shot=choice)
    for game in games:
        write(game, choice)
    return problems
