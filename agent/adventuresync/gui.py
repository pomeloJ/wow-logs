"""The sync program with a window: the same on Windows and macOS.

One window to type the server's address and the token, install the addon, and see whether
syncing works. Everything it does goes through the same functions as the command line; the
work runs on a thread of its own so the window never freezes.
"""
import json
import logging
import queue as queues
import shutil
import sys
import threading
import time
import webbrowser          # here, not when 更新 is pressed: a one-file program reads a module from its own
                          # file when it is first imported, and that file may be a newer build by then
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, addons, extras, tray, update
from .core import (DB_GLOBAL, Config, Queue, Uploader, epoch_of, find_saved_variables, load_config, read_stable, save_config, scan_screenshots,
                   scan, wow_roots)

CHECK_EVERY = 6 * 3600                               # seconds between looks for a newer version
HOME = Path("~/.adventuresync").expanduser()
CLASSES = {"WARRIOR": "戰士", "PALADIN": "聖騎士", "HUNTER": "獵人", "ROGUE": "盜賊", "PRIEST": "牧師", "SHAMAN": "薩滿",
           "MAGE": "法師", "WARLOCK": "術士", "DRUID": "德魯伊"}
log = logging.getLogger("adventuresync")


def settings_path() -> Path:
    """A config.toml beside the program wins (a checkout, or a folder someone set up by hand);
    otherwise the one in the user's own folder, which is where the window saves."""
    here = Path.cwd() / "config.toml"
    return here if here.is_file() else HOME / "config.toml"


def remembered(path: Path) -> Dict[str, Any]:
    """What the window keeps between runs (beside the settings file): whether syncing was on."""
    try:
        got = json.loads(path.with_name("window.json").read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(path: Path, **values: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_name("window.json").write_text(json.dumps({**remembered(path), **values}), encoding="utf-8")
    except OSError:
        pass                                          # not remembered: the next run starts stopped, as before


def read_settings(path: Path) -> Config:
    try:
        return load_config(path)
    except (OSError, ValueError):
        return Config(url="", api_token="", device_id="windows-pc" if sys.platform.startswith("win") else "mac")


CARD_FIELDS = ("realm", "race", "faction", "money", "zone_name", "sub_zone", "xp", "xp_max", "rested_xp", "resting", "guild",
               "bags", "bank")
CLOUD_EVERY = 300                                    # seconds between asking the server for its copy of the characters
FEED_EVERY = 300                                     # … for how each character's 冒險動態 posts are made (and how many wait)
NOTICE_EVERY = 60                                    # … for the person's 冒險通知
PLUGINS_EVERY = 6 * 3600                             # seconds between asking GitHub for newer versions of the other addons
SAME_WITHIN = 60                                     # saves this close together count as the same state


def card_of(cid: str, data: Any, at: Any) -> Dict[str, Any]:
    """What a character card shows, from a snapshot's data (the game's file or the server's copy)."""
    data = data if isinstance(data, dict) else {}
    full = data.get("full_name") if isinstance(data.get("full_name"), str) and data.get("full_name").strip() else None
    return {"id": str(cid), "name": full or data.get("name") or str(cid), "short": data.get("name"), "class": data.get("class"), "level": data.get("level"),
            "captured_at": at if isinstance(at, (int, float)) else None, **{k: data.get(k) for k in CARD_FIELDS}}


def merge_cards(local: List[Dict[str, Any]], cloud: List[Dict[str, Any]], chosen: Dict[str, str]) -> List[Dict[str, Any]]:
    """One entry per character, here or on the server: {"id", "local", "cloud", "view", "card"}.

    `view` is "local" or "cloud": the one picked in `chosen`, else the newer of the two (the
    server's when it holds a later save, from another computer say). `card` is that one."""
    here = {c["id"]: c for c in local}
    there = {c["id"]: card_of(c["id"], c.get("data"), c.get("captured_at")) | {"device_id": c.get("device_id")} for c in cloud}
    out = []
    for cid in dict.fromkeys([*here, *there]):
        mine, theirs = here.get(cid), there.get(cid)
        if mine and theirs and mine["name"] == mine.get("short") and theirs["name"] != theirs.get("short")                 and theirs.get("short") == mine.get("short"):
            mine = {**mine, "name": theirs["name"]}            # the server knows the full name the game's file lacks
        if mine and theirs:
            view = chosen.get(cid) or ("cloud" if (theirs["captured_at"] or 0) > (mine["captured_at"] or 0) + SAME_WITHIN else "local")
        else:
            view = "local" if mine else "cloud"
        card = mine if view == "local" else theirs
        # The bank is only read while its window is open, maybe on another computer: the one
        # seen last, whichever copy holds it, not the one of the copy the card shows.
        banks = [(c["bank"], where) for c, where in ((mine, "local"), (theirs, "cloud"))
                 if c and isinstance(c.get("bank"), dict)]
        if banks:
            bank, where = max(banks, key=lambda b: b[0].get("seen_at") if isinstance(b[0].get("seen_at"), (int, float)) else 0)
            card = {**card, "bank": bank, "bank_from": where}
        out.append({"id": cid, "local": mine, "cloud": theirs, "view": view, "card": card})
    return sorted(out, key=lambda e: -(e["card"].get("captured_at") or 0))      # the one played last comes first


def characters(wow_path: str) -> List[Dict[str, Any]]:
    """The characters the addon has recorded on this computer: id, name, class and level, and
    for the window's cards where they are, their gold and experience, and when the game last
    saved them (captured_at, in seconds since 1970)."""
    found: Dict[str, Dict[str, Any]] = {}
    for path in find_saved_variables(wow_path):
        try:
            saved = (read_stable(path, settle=0.1).get(DB_GLOBAL) or {}).get("characters") or {}
        except Exception:                             # a file being written, or not ours: skip it
            continue
        for cid, snap in saved.items() if isinstance(saved, dict) else []:
            data = (snap or {}).get("data") if isinstance(snap, dict) else None
            at = snap.get("captured_at") if isinstance(snap, dict) else None
            at = at if isinstance(at, (int, float)) else None
            if str(cid) in found and (found[str(cid)].get("captured_at") or 0) >= (at or 0):
                continue                              # the same character in two game folders: the newer one
            found[str(cid)] = card_of(str(cid), data, at)
    return sorted(found.values(), key=lambda c: str(c["name"]))


def saves_signature(wow_path: str) -> tuple:
    """Changes whenever the game saves: to read the characters again only then."""
    out = []
    for path in find_saved_variables(wow_path):
        try:
            st = path.stat()
            out.append((str(path), st.st_size, st.st_mtime_ns))
        except OSError:
            pass
    return tuple(out)


def addon_source() -> Optional[Path]:
    """The addon that came with the program: packed inside a built app, or in the repository."""
    packed = Path(getattr(sys, "_MEIPASS", "")) / "addon" / "AdventureCollector"
    here = Path(__file__).resolve().parent
    for folder in (packed, here.parent / "addon" / "AdventureCollector", here.parent.parent / "addon" / "AdventureCollector"):
        if (folder / "AdventureCollector.toc").is_file():
            return folder
    return None


def game_folders(wow_path: str) -> List[Path]:
    """Every <game>/_x_/Interface/AddOns folder there is, for the chosen game folder or the usual places."""
    found = []
    for root in wow_roots(wow_path):
        if not root.is_dir():
            continue
        for base in ([root] if (root / "Interface").is_dir() else [d for d in sorted(root.iterdir()) if d.is_dir()]):
            if (base / "Interface" / "AddOns").is_dir() and base / "Interface" / "AddOns" not in found:
                found.append(base / "Interface" / "AddOns")
    return found


def install_addon(wow_path: str) -> List[Path]:
    """Copy the addon into every game version found. Returns where it went."""
    source = addon_source()
    if source is None:
        raise RuntimeError("the addon files did not come with this program")
    targets = game_folders(wow_path)
    if not targets:
        raise RuntimeError("the game's AddOns folder was not found: choose the game folder first")
    for addons in targets:
        dest = addons / "AdventureCollector"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(source, dest)
    return [t / "AdventureCollector" for t in targets]


class Worker(threading.Thread):
    """Does the talking to the server and the reading of game files. The window sends it
    requests and reads back what it reports; neither waits on the other."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.requests: "queues.Queue[tuple]" = queues.Queue()
        self.reports: "queues.Queue[Dict[str, Any]]" = queues.Queue()
        self.auto = False
        self._cfg: Optional[Config] = None
        self._url = ""                                # the server to ask about newer versions
        self._wow = ""                                # the chosen game folder, to look for the installed addon
        self._saves: Optional[tuple] = None           # the game's saves when the characters were last read
        self._next_saves = 0.0
        self._next_plugins = 0.0                      # when to ask GitHub about the other addons next
        self._plugins_busy = False                    # an update of them under way (on a thread of its own)
        self._up: Optional[Uploader] = None           # the uploader of the settings now, for the plugins' threads
        self.plugins_on = False                       # the 插件 tab (BETA) turned on in 設定: only then is GitHub asked

    def ask(self, what: str, cfg: Any = None) -> None:
        self.requests.put((what, cfg))

    def _say(self, **report: Any) -> None:
        self.reports.put(report)

    def _status(self, store: Queue, cfg: Config) -> None:
        files = find_saved_variables(cfg.wow_path)
        try:
            combat = extras.combat_log_check(store)
        except Exception:                                   # a status line must never stop syncing
            combat = None
        self._say(counts=store.counts(), files=[str(f) for f in files], auto=self.auto, combat=combat)

    def _plugins_look(self, ask: bool) -> None:
        """The other addons as they are (and, asking GitHub, what is out), for the 插件 tab."""
        try:
            games = addons.look(game_folders(self._wow), HOME, ask=ask)
            self._say(plugins=games, plugins_at=time.time() if ask else None)
        except Exception as e:                              # only the tab misses out
            self._say(plugins_error=str(e))
            return
        up = self._up
        if up is None:
            return
        try:                                                # kept on the server too, beside the other computers'
            state = up.client_addons_state(addons.for_cloud(games), __version__)
            self._cloud_devices = state.get("devices") or []
            self._say(plugins_cloud=state.get("devices") or [], plugins_default=state.get("default") or "self",
                      plugins_device=up.cfg.device_id, plugins_cloud_at=time.time())
        except Exception as e:
            self._say(plugins_cloud_error=str(e))

    def _plugins_discover(self) -> None:
        """尋找下載來源: for the addons not looked after, the GitHub home their .toc names, checked (nothing added)."""
        def work() -> None:
            try:
                found = {str(d): addons.discover(d, HOME) for d in game_folders(self._wow)}
                n = sum(1 for rows in found.values() for r in rows if r["ok"])
                self._say(plugins_found=found, message=f"找到 {n} 個可以自動更新的插件，按「加入自動更新」才會加入。" if n else
                          "沒有找到新的下載來源（插件的 .toc 沒寫 GitHub，或 GitHub 上沒有這個遊戲版本用的檔案）。", ok=True)
            except Exception as e:
                self._say(plugins_found={}, message=f"尋找下載來源失敗：{e}", ok=False)
        threading.Thread(target=work, name="plugins-discover", daemon=True).start()

    def _plugins_source(self, todo: Dict[str, Any]) -> None:
        """加入自動更新 ({"add": entry}) or 不再自動更新 ({"forget": id}); then looked at again (and told the server)."""
        if todo.get("add"):
            ok = addons.add_found(HOME, todo["add"])
            self._say(message=f"已加入自動更新：{todo['add']['name']}" if ok else "沒加入（這個來源不對或已經在清單裡）", ok=ok)
        elif todo.get("forget"):
            ok = addons.forget_found(HOME, todo["forget"])
            self._say(message="已不再自動更新（插件本身還在）" if ok else "清單裡沒有這個", ok=ok)
        self._plugins_look(ask=True)

    def _plugins_cloud(self, follow: Optional[str]) -> None:
        """The other computers' lists and the default as the server holds them now (follow None), or this
        computer's choice of list saved there first."""
        up = self._up
        if up is None:
            self._say(plugins_cloud_error="還沒連上伺服器")
            return
        try:
            state = up.client_addon_plan(follow) if follow else up.client_addons_state()
            self._cloud_devices = state.get("devices") or []
            self._say(plugins_cloud=state.get("devices") or [], plugins_default=state.get("default") or "self",
                      plugins_device=up.cfg.device_id, plugins_cloud_at=time.time(),
                      **({"message": "已改好這台要用的清單。", "ok": True} if follow else {}))
        except Exception as e:
            self._say(plugins_cloud_error=str(e), **({"message": f"沒改成：{e}", "ok": False} if follow else {}))

    def _plugins_update(self, ids: Optional[List[str]]) -> None:
        """Download and install, on a thread of its own so syncing goes on; told as it goes and when done."""
        if self._plugins_busy:
            return
        self._plugins_busy = True
        folders = game_folders(self._wow)

        def work() -> None:
            try:
                addons.adopt(HOME, getattr(self, "_cloud_devices", []), ids)     # found on another computer of this player
                res = addons.update(folders, HOME, ids, progress=lambda text: self._say(plugins_progress=text))
                said = []
                if res["done"]:
                    said.append("已更新：" + "、".join(res["done"]))
                if res["failed"]:
                    said.append("沒更新成：" + "、".join(f"{n}（{why}）" for n, why in res["failed"]))
                if not said:
                    said.append("插件都已是最新")
                self._say(message="；".join(said) + ("。遊戲開著的話，輸入 /reload 才會用新版。" if res["done"] else "。"),
                          ok=not res["failed"])
            except Exception as e:
                self._say(message=f"插件更新失敗：{e}", ok=False)
            finally:
                self._plugins_busy = False
                self._say(plugins_progress=None)
                self._plugins_look(ask=True)
        threading.Thread(target=work, name="plugins", daemon=True).start()

    def _plugins_custom(self, todo: Dict[str, Any]) -> None:
        """自訂: the addons ticked to take out (moved aside, never deleted) and to put in, game by game
        ({"remove": {flavor: [names]}, "install": {flavor: [ids]}}); told as it goes and when done."""
        if self._plugins_busy:
            return
        self._plugins_busy = True
        folders = game_folders(self._wow)

        def work() -> None:
            said, ok = [], True
            try:
                for flavor, names in (todo.get("remove") or {}).items():
                    for d in [f for f in folders if addons.flavor_of(f) == flavor]:
                        self._say(plugins_progress="移除中…")
                        res = addons.remove(d, HOME, names)
                        if res["done"]:
                            said.append("已移除：" + "、".join(res["done"]) + f"（移到 {res['kept_in']}，要還原就搬回 AddOns）")
                        if res["failed"]:
                            ok = False
                            said.append("沒移除：" + "、".join(f"{n}（{why}）" for n, why in res["failed"]))
                for flavor, ids in (todo.get("install") or {}).items():
                    addons.adopt(HOME, getattr(self, "_cloud_devices", []), ids)
                    dirs = [f for f in folders if addons.flavor_of(f) == flavor]
                    if not dirs or not ids:
                        continue
                    res = addons.update(dirs, HOME, ids, progress=lambda text: self._say(plugins_progress=text))
                    if res["done"]:
                        said.append("已安裝：" + "、".join(res["done"]))
                    if res["failed"]:
                        ok = False
                        said.append("沒裝成：" + "、".join(f"{n}（{why}）" for n, why in res["failed"]))
                self._say(message="；".join(said or ["沒有要改的"]) + ("。遊戲開著的話，輸入 /reload。" if said else "。"), ok=ok)
            except Exception as e:
                self._say(message=f"自訂沒做完：{e}", ok=False)
            finally:
                self._plugins_busy = False
                self._say(plugins_progress=None)
                self._plugins_look(ask=False)
        threading.Thread(target=work, name="plugins-custom", daemon=True).start()

    def run(self) -> None:
        store: Optional[Queue] = None
        up: Optional[Uploader] = None
        seen: Dict[Path, Any] = {}
        next_scan = next_sync = next_check = next_shots = next_settings = next_cloud = next_feed = next_notices = 0.0
        failures = 0
        while True:
            try:
                what, cfg = self.requests.get(timeout=1)
            except queues.Empty:
                what, cfg = "tick", None
            if what == "quit":
                return
            if isinstance(cfg, Config):
                self._wow = cfg.wow_path
            if isinstance(cfg, Config) and cfg.url.startswith(("http://", "https://")) and cfg.url != self._url:
                self._url, next_check = cfg.url, 0.0            # another server: ask it right away
            manual = what == "update" and cfg == "manual"      # the 更新 button: the answer is told either way
            if manual and not self._url:
                self._say(checked=None, message="還沒設定伺服器網址，到「設定」分頁填好再按「檢查更新」。", ok=False)
            if self._url and (what == "update" or (what == "tick" and time.monotonic() >= next_check)):
                next_check = time.monotonic() + CHECK_EVERY
                try:
                    program = update.check(self._url)
                    addon = update.check_addon(self._url, game_folders(self._wow))
                    self._say(update=program)
                    self._say(addon=addon)
                    if manual:
                        self._say(addons=update.installed_addons(game_folders(self._wow)))
                        self._say(checked={"program": program, "addon": addon})
                except Exception as e:                          # no answer now: nothing to offer, ask again later
                    log.debug("could not ask for a newer version: %s", e)
                    if manual:
                        self._say(checked=None, message=f"檢查更新失敗：{e}", ok=False)
            if what == "plugins" or (what == "tick" and self.plugins_on and time.monotonic() >= self._next_plugins
                                     and not self._plugins_busy):
                self._next_plugins = time.monotonic() + PLUGINS_EVERY
                threading.Thread(target=self._plugins_look, args=(True,), name="plugins-look", daemon=True).start()
                if what == "plugins":
                    continue
            if what == "plugins_discover":
                self._plugins_discover()
                continue
            if what == "plugins_source":                        # cfg: {"add": entry} or {"forget": id}
                threading.Thread(target=self._plugins_source, args=(cfg,), name="plugins-source", daemon=True).start()
                continue
            if what == "plugins_custom":                        # cfg: {"remove": {flavor: [...]}, "install": {flavor: [...]}}
                self._plugins_custom(cfg)
                continue
            if what == "plugins_cloud":                         # cfg: this computer's choice of list, or None only to ask
                threading.Thread(target=self._plugins_cloud, args=(cfg,), name="plugins-cloud", daemon=True).start()
                continue
            if what == "plugins_update":                        # cfg: the addons' ids, or None for every one behind
                self._plugins_update(cfg)
                continue
            if what in ("update", "addon"):
                self._say(addons=update.installed_addons(game_folders(self._wow)))
            if what == "update":
                continue
            if what == "addon":                                 # cfg is what update.check_addon found
                try:
                    done = update.fetch_addon(cfg)
                    self._say(addon_done=cfg["version"], addon=None, addons=update.installed_addons(game_folders(self._wow)),
                              message=f"遊戲插件已更新到 {cfg['version']}（{len(done)} 處）。遊戲開著的話，在遊戲裡輸入 /reload 才會生效。", ok=True)
                except Exception as e:
                    self._say(message=f"插件更新失敗：{e}", ok=False, addon_failed=True)
                continue
            if what == "fetch":                                 # cfg is what update.check found
                try:
                    told = [0.0]

                    def progress(got: int, size: Optional[int]) -> None:
                        if time.monotonic() - told[0] >= 0.3:
                            told[0] = time.monotonic()
                            self._say(fetching=(got, size))
                    self._say(fetched=str(update.fetch(cfg, progress=progress)))
                except Exception as e:
                    self._say(message=f"新版下載失敗：{e}", ok=False, fetch_failed=True)
                continue
            try:
                if what == "chars":                             # needs no server: just the game's files
                    wow = cfg.wow_path if cfg else self._cfg.wow_path if self._cfg else ""
                    self._saves = saves_signature(wow)
                    self._say(characters=characters(wow))
                    continue
                if what == "tick" and time.monotonic() >= self._next_saves:   # the game saved: show the new state
                    self._next_saves = time.monotonic() + 5
                    wow = self._cfg.wow_path if self._cfg else self._wow
                    sig = saves_signature(wow)
                    if self._saves is not None and sig != self._saves:
                        self._saves = sig
                        self._say(characters=characters(wow))
                if isinstance(cfg, Config) and cfg != self._cfg:     # new settings: start afresh with them
                    self._cfg, store, up, seen = cfg, Queue(cfg.db_path), None, {}
                    up = Uploader(cfg, store)
                    self._up = up
                    if self.plugins_on:                                 # tell the server this computer's list soon
                        self._next_plugins = 0.0
                    next_settings = 0.0                                 # and ask the server what it holds for them
                if self._cfg is None or store is None or up is None or not self._cfg.url \
                        or not (self._cfg.api_token or self._cfg.tokens):
                    if what != "tick":
                        self._say(message="請先填入伺服器網址與至少一個權杖並儲存。", ok=False)
                    continue
                if what == "shots":                             # cfg is the box's new state
                    problems = up.set_screenshots(bool(cfg))
                    if problems:
                        self._say(message="截圖上傳設定沒有改成：" + "、".join(dict.fromkeys(problems)), ok=False)
                    else:
                        self._say(message=("已開啟截圖上傳：之後在遊戲裡截的圖會在幾秒內上傳"
                                           + ("。" if self.auto else "（要先按「開始自動同步」）。")) if cfg
                                  else "已關閉截圖上傳。", ok=True)
                    self._say(shots=up.screenshots_on(), shots_info=up.settings())
                    next_settings = time.monotonic() + up.SETTINGS_EVERY
                    continue
                if what == "keep":                              # cfg is how many screenshots to keep
                    problems = up.set_settings(keep_screenshots=int(cfg))
                    if problems:
                        self._say(message="保留張數沒有改成：" + "、".join(dict.fromkeys(problems)), ok=False)
                    else:
                        self._say(message=f"伺服器上的截圖改為最多保留 {int(cfg)} 張，超過時刪掉最舊的。", ok=True)
                    self._say(shots_info=up.settings(fresh=True))
                    next_settings = time.monotonic() + up.SETTINGS_EVERY
                    continue
                if what == "tick" and time.monotonic() >= next_settings:
                    next_settings = time.monotonic() + up.SETTINGS_EVERY
                    held = up.settings()                        # changed on another computer: shown here too
                    self._say(shots=bool(held.get("upload_screenshots")), shots_info=held)
                if what == "cloud" or (what == "tick" and time.monotonic() >= next_cloud):
                    next_cloud = time.monotonic() + CLOUD_EVERY
                    try:                                        # the server's copy, perhaps saved on another computer
                        self._say(cloud=up.cloud_characters([c["id"] for c in characters(self._cfg.wow_path)]))
                    except Exception as e:                      # only the cards miss out: never stops syncing
                        log.debug("could not ask for the server's characters: %s", e)
                    if what == "cloud":
                        continue
                if what in ("feed_mode", "feed_style"):         # cfg: (character, token, mode) / (character, token, tone, look)
                    problem = up.feed_mode(cfg[0], cfg[2], cfg[1]) if what == "feed_mode" else up.feed_style(cfg[0], cfg[1], cfg[2], cfg[3])
                    if problem:
                        self._say(message=f"冒險動態的設定沒有改成：{problem}", ok=False)
                    next_feed = 0.0                             # show what the server holds now, either way
                if what in ("feed", "feed_mode", "feed_style") or (what == "tick" and time.monotonic() >= next_feed):
                    next_feed = time.monotonic() + FEED_EVERY
                    try:
                        self._say(feed=up.feed_studio())
                    except Exception as e:                      # only the 冒險 tab misses out
                        self._say(feed=None, feed_error=str(e))
                if what == "feed" or (what == "tick" and time.monotonic() >= next_notices):
                    next_notices = time.monotonic() + NOTICE_EVERY
                    try:
                        self._say(notices=up.feed_notices())
                    except Exception as e:
                        log.debug("could not ask for the notices: %s", e)
                if what in ("feed", "feed_mode", "feed_style"):
                    continue
                if self.auto and time.monotonic() >= next_shots:
                    next_shots = time.monotonic() + 1           # a new screenshot goes up within seconds
                    if scan_screenshots(store, up):
                        self._say(shots_info=up.settings(fresh=True))     # one more on the server (and perhaps one fewer old)
                if what == "test":
                    info = up.test_connection()
                    names = {c["id"]: c["name"] for c in characters(self._cfg.wow_path)}
                    lines = []
                    for t in info["tokens"]:
                        label = "權杖" if t["character_id"] is None else names.get(t["character_id"], t["character_id"])
                        held = "、".join(c.get("name") or c["id"] for c in t["characters"])
                        if t["ok"]:
                            lines.append(f"{label}：正確" + ("（伺服器主人的權杖）" if t["kind"] == "owner" else
                                                         f"（名下角色：{held}）" if held else "（還沒上傳過角色）"))
                        elif t["kind"] == "read":
                            lines.append(f"{label}：這是只能看的權杖，不能上傳")
                        elif t["status"] == 200:
                            lines.append(f"{label}：這個角色已經屬於別人的權杖，上傳會被拒絕")
                        else:
                            lines.append(f"{label}：被拒絕（HTTP {t['status']}）")
                    self._say(message="連線正常。" + "　".join(lines), ok=info["token_ok"], connected=info["token_ok"])
                elif what in ("start", "stop", "resume"):
                    self.auto = what != "stop"
                    next_scan = next_sync = 0.0
                    self._say(message={"start": "已開始自動同步。", "stop": "已停止自動同步。",
                                       "resume": "已根據上次設定開啟自動同步。"}[what], ok=True)
                due = self.auto and time.monotonic() >= next_scan
                if what == "sync" or due:
                    scan(self._cfg, store, seen if what != "sync" else {}, up)
                    next_scan = time.monotonic() + 5
                    if what == "sync" or time.monotonic() >= next_sync:
                        res = up.sync_once()
                        failures = failures + 1 if res["error"] else 0
                        if res["snapshots"]:
                            next_cloud = 0.0                    # the server's copy just changed: show it

                        next_sync = time.monotonic() + min(self._cfg.sync_interval * (2 ** min(failures, 5)), 600)
                        if res.get("waiting"):
                            names = {c["id"]: c["name"] for c in characters(self._cfg.wow_path)}
                            self._say(waiting="、".join(names.get(c, c) for c in res["waiting"]))
                        else:
                            self._say(waiting="")
                        if res["error"]:
                            self._say(message=f"同步失敗：{res['error']}", ok=False, connected=False)
                        elif what == "sync" or res["uploaded"] or res["snapshots"] or res["rejected"]:
                            self._say(message=f"已同步：事件 {res['uploaded']} 筆、角色快照 {res['snapshots']} 份"
                                      + (f"、被拒絕 {res['rejected']} 筆" if res["rejected"] else ""),
                                      ok=True, connected=True, synced_at=time.time())
                        else:
                            self._say(connected=True, checked_at=time.time())
                if what != "tick" or due:
                    self._status(store, self._cfg)
            except Exception as e:  # report it and keep going: the window must stay usable
                self._say(message=f"發生錯誤：{e}", ok=False)


class _ToWindow(logging.Handler):
    def __init__(self, reports: "queues.Queue[Dict[str, Any]]") -> None:
        super().__init__(logging.INFO)
        self.reports = reports

    def emit(self, record: logging.LogRecord) -> None:
        self.reports.put({"log": self.format(record)})


RACES = {"Human": "人類", "Dwarf": "矮人", "NightElf": "夜精靈", "Gnome": "地精", "Orc": "獸人", "Scourge": "不死族",
         "Tauren": "牛頭人", "Troll": "食人妖", "BloodElf": "血精靈", "Draenei": "德萊尼"}
FACTIONS = {"Alliance": "聯盟", "Horde": "部落"}
CLASS_COLORS = {"WARRIOR": "#C69B6D", "PALADIN": "#F48CBA", "HUNTER": "#AAD372", "ROGUE": "#E6D94C", "PRIEST": "#C9CED6",
                "SHAMAN": "#2E8BE6", "MAGE": "#3FC7EB", "WARLOCK": "#8788EE", "DRUID": "#FF7C0A"}
# The window's colours: one light theme, the same on Windows and macOS.
BG, CARD, INK, MUTED, LINE = "#f3f4f7", "#ffffff", "#1f2430", "#6b7280", "#e2e5ea"
ACCENT, ACCENT_DARK, HEAD, OK, BAD, WARN, XP = "#3b5bdb", "#2f4ac0", "#1d2840", "#2e7d32", "#c62828", "#a15c00", "#8e6cef"


def money_text(copper: Any) -> str:
    if not isinstance(copper, (int, float)):
        return "—"
    c = int(copper)
    return f"{c // 10000:,} 金 {c // 100 % 100} 銀 {c % 100} 銅"


def ago_text(epoch: Any, suffix: str = "存檔") -> str:
    if not isinstance(epoch, (int, float)):
        return "還沒有存檔紀錄"
    s = max(0, time.time() - epoch)
    if s < 90:
        return "剛剛" + suffix
    if s < 3600:
        return f"{round(s / 60)} 分鐘前{suffix}"
    if s < 86400:
        return f"{round(s / 3600)} 小時前{suffix}"
    return f"{round(s / 86400)} 天前{suffix}"


# The game's item quality, its word and its colour, darkened to read on the white window
# (common items are white in the game, which would not show here).
QUALITY_NAMES = {0: "粗糙", 1: "普通", 2: "優秀", 3: "精良", 4: "史詩", 5: "傳說", 6: "神器", 7: "傳家寶"}
QUALITY_COLORS = {0: "#8a8f98", 1: "#1f2430", 2: "#1e8a1e", 3: "#0b62c4", 4: "#8a2be2", 5: "#d46a00",
                  6: "#b08a2e", 7: "#0093b5"}


def _listed(value: Any) -> List[Any]:
    """A list from the saved file (a Lua table may come as a dict keyed 1, 2, ...) or the server."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value[k] for k in sorted(value, key=lambda k: (not isinstance(k, (int, float)), k))]
    return []


def personal_page(url: Any) -> Optional[str]:
    """The website's own page for the server set up here, for the browser: only its address,
    with nothing to sign in by in it (no token). The browser signs in itself (Google)."""
    from urllib.parse import urlsplit
    parts = urlsplit(str(url or "").strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    return f"{parts.scheme}://{host}{parts.path.rstrip('/')}/"


def short_save_path(path: Any, keep: int = 6) -> str:
    """A saved-data file's path to fit one line: its last folders (the game version, the account),
    the start of it (where the game is installed) cut to …"""
    parts = Path(str(path)).parts
    if len(parts) <= keep + 1:
        return str(path)
    return str(Path("…", *parts[-keep:]))


def coins_text(copper: Any) -> str:
    """Money short, for a list: 2 金 30 銀, 45 銀 2 銅, 5 銅 (the units of nothing left out)."""
    if not isinstance(copper, (int, float)):
        return ""
    c = int(copper)
    parts = [(c // 10000, "金"), (c // 100 % 100, "銀"), (c % 100, "銅")]
    shown = [f"{n:,} {unit}" for n, unit in parts if n]
    return " ".join(shown) or "0 銅"


def store_rows(store: Any) -> List[Dict[str, Any]]:
    """What is in the bags or the bank, a row per item as the window lists it: the best quality
    first, then by name. `value` is what the stack sells for at a vendor (None when not known)."""
    rows = []
    for it in _listed(store.get("items") if isinstance(store, dict) else None):
        if not isinstance(it, dict):
            continue
        count = int(it["count"]) if isinstance(it.get("count"), (int, float)) and it["count"] > 0 else 1
        price = it.get("sell_price") if isinstance(it.get("sell_price"), (int, float)) else None
        quality = int(it["quality"]) if isinstance(it.get("quality"), (int, float)) else None
        item_id = it.get("item_id")
        rows.append({"id": item_id, "name": it.get("name") or (f"物品 {item_id}" if item_id else "（不明物品）"),
                     "quality": quality, "count": count,
                     "level": it.get("item_level") if isinstance(it.get("item_level"), (int, float)) else None,
                     "type": "・".join(str(x) for x in (it.get("item_type"), it.get("item_subtype")) if x),
                     "value": price * count if price is not None else None})
    return sorted(rows, key=lambda r: (-(r["quality"] if r["quality"] is not None else -1), str(r["name"])))


def store_summary(store: Any) -> str:
    """One line over the list: slots used, kinds of items, and what it all sells for."""
    if not isinstance(store, dict):
        return ""
    rows = store_rows(store)
    parts = []
    slots, free = store.get("slots"), store.get("free")
    if isinstance(slots, (int, float)) and slots > 0:
        used = slots - free if isinstance(free, (int, float)) else None
        parts.append(f"已用 {int(used)} / {int(slots)} 格（空 {int(free)}）" if used is not None else f"{int(slots)} 格")
    parts.append(f"{len(rows)} 種物品")
    priced = [r["value"] for r in rows if r["value"] is not None]
    if priced:
        parts.append("全部賣給商人約 " + coins_text(sum(priced)))
    return "　·　".join(parts)


def stash_label(store: Any, kind: str) -> str:
    """What the button on a character card says: how full the bags are, how old the bank is."""
    if not isinstance(store, dict):
        return "銀行　還沒記錄" if kind == "bank" else "背包　—"
    if kind == "bank":
        return "銀行　" + ago_text(store.get("seen_at"), "")
    slots, free = store.get("slots"), store.get("free")
    if isinstance(slots, (int, float)) and isinstance(free, (int, float)):
        return f"背包　已用 {int(slots - free)}/{int(slots)}"
    return f"背包　{len(store_rows(store))} 種物品"


def feed_page(url: Any, post: Optional[str] = None, make: Optional[str] = None) -> Optional[str]:
    """The website's 冒險動態, its address only (as personal_page: nothing to sign in by in it); with `post`, opened
    at that post; with `make`, at 製作貼文 on that character."""
    from urllib.parse import urlencode
    home = personal_page(url)
    if not home:
        return None
    asked = {k: v for k, v in (("post", post), ("make", make)) if v}
    return home + "feed" + (f"?{urlencode(asked)}" if asked else "")


FEED_MODES = (("off", "不產生"), ("manual", "手動產生"), ("auto", "自動產生"))


def notice_text(x: Dict[str, Any]) -> str:
    """One 冒險通知 in a line, as the website tells it."""
    who, title = x.get("who") or "旅人", f"「{x.get('title') or '貼文'}」"
    kind = x.get("kind")
    if kind == "post":
        return f"{who}的 {x.get('character') or '角色'} 發了新貼文{title}"
    if kind == "roll":
        return f"{who} 在你的{title}擲出 {x.get('points')} 點"
    if kind == "beat":
        return f"{who} 在{title}擲出 {x.get('points')} 點，超過你的 {x.get('mine')} 點"
    if kind == "buff":
        return f"{who} 給你的{title}加了 {x.get('label') or '增益'}"
    if kind == "comment":
        return f"{who} 在你的{title}留言：{x.get('text') or ''}"
    if kind == "reply":
        return f"{who} 也在{title}留言：{x.get('text') or ''}"
    return f"{who}：{title}"


NOTICE_LOOKS = {"roll": ("⚄", "#e0a326"), "beat": ("⚔", "#d9534f"), "buff": ("✦", "#8b5cf6"), "comment": ("✎", "#10a37f"),
                "reply": ("↩", "#0ea5e9"), "post": ("✉", "#3f5bd8")}           # a mark and a colour per kind
NOTICE_TALK = ("roll", "beat", "buff", "comment", "reply")                      # 互動: done to one's own; the rest are friends' posts


def group_notices(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Notices, newest first, as rows: a friend's character's posts together in one (where its newest is), each
    other notice a row of its own. -> [{"kind", "items"}]."""
    rows: List[Dict[str, Any]] = []
    posts: Dict[tuple, Dict[str, Any]] = {}
    for x in items:
        if x.get("kind") == "post":
            key = (x.get("who"), x.get("character"))
            if key in posts:
                posts[key]["items"].append(x)
                continue
            posts[key] = {"kind": "post", "items": [x]}
            rows.append(posts[key])
        else:
            rows.append({"kind": x.get("kind"), "items": [x]})
    return rows


def notice_parts(row: Dict[str, Any]) -> tuple:
    """A row of notices as (who, what they did, about what): the first in bold, the last in a line under."""
    x, n = row["items"][0], len(row["items"])
    who, title = x.get("who") or "旅人", f"「{x.get('title') or '貼文'}」"
    kind = row["kind"]
    if kind == "post":
        titles = [f"「{i.get('title') or '貼文'}」" for i in row["items"]]
        return (f"{who}的 {x.get('character') or '角色'}", "發了新貼文" if n == 1 else f"發了 {n} 篇新貼文",
                "".join(titles[:3]) + (f" 等 {n} 篇" if n > 3 else ""))
    if kind == "roll":
        return who, f"擲出 {x.get('points')} 點", f"在你的{title}"
    if kind == "beat":
        return who, f"擲出 {x.get('points')} 點，超過你的 {x.get('mine')} 點", f"在{title}"
    if kind == "buff":
        return who, f"給了 {x.get('label') or '增益'}", f"你的{title}"
    if kind == "comment":
        return who, "留言了", f"「{x.get('text') or ''}」　在你的{title}"
    if kind == "reply":
        return who, "也留言了", f"「{x.get('text') or ''}」　在{title}"
    return who, "", title


def fresh_notices(items: List[Dict[str, Any]], mark: Optional[str]) -> List[Dict[str, Any]]:
    """The notices after `mark` (the newest one already told, as the server writes times); all of them with no mark."""
    return [x for x in items if mark is None or (x.get("at") or "") > mark]


def post_button(c: Dict[str, Any]) -> tuple:
    """The way to the website's 製作貼文 for one character, as (words, whether there is something to do there):
    posts are only set up here; written ones are looked at, painted and put up on the website."""
    drafts, waiting = len(c.get("drafts") or []), c.get("waiting") or 0
    if drafts:
        return f"到網站發文（{drafts} 篇草稿）↗", True
    if c.get("mode") == "manual" and waiting:
        return f"到網站製作（{waiting} 則可以做）↗", True
    return "到網站看製作貼文 ↗", False


def style_choices(options: List[Dict[str, Any]], site: str) -> List[tuple]:
    """A style box's choices, (key, words): the site's (""), random, then each the server offers now
    (it adds and drops some, so they are asked for each time, never kept here)."""
    return [("", f"網站預設（{site}）" if site else "網站預設"), ("random", "每篇隨機")] + \
        [(o["id"], o.get("name") or o["id"]) for o in options if o.get("id")]


def combat_text(c: Dict[str, Any]) -> Dict[str, Any]:
    """The 戰鬥紀錄 line, short, and a banner for the top of the window when something is wrong."""
    hm = lambda t: time.strftime("%H:%M", time.localtime(t))      # noqa: E731
    if c["state"] == "ok":
        return {"row": f"✓ 有收到（{hm(c['last_seen'])}）", "color": OK, "banner": None}
    if c["state"] == "missing":
        return {"row": "✗ 沒收到", "color": BAD, "bad": True,
                "banner": f"✗ 戰鬥紀錄沒開：{hm(c['newest_fight'])} 的戰鬥沒記到　遊戲裡輸入 /adventure combatlog on"}
    # Neither is a sign of anything wrong: no banner. The game writes its log file minutes late,
    # and the addon tells of its fights only when it saves; the game itself reminds at login.
    if c["state"] == "checking":
        return {"row": "… 等遊戲寫入（會慢幾分鐘）", "color": MUTED, "bad": False, "banner": None}
    return {"row": "— 還沒有戰鬥可對照", "color": MUTED, "bad": False, "banner": None}


def main(config: Optional[str] = None) -> int:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, messagebox, ttk

    path = Path(config).expanduser() if config else settings_path()
    # one program at a time: opened again, the one already running (maybe by the clock) shows its window instead
    calls: "queues.Queue[str]" = queues.Queue()          # from the tray's and the listener's threads to the window's
    instance = tray.Instance(HOME, __version__)
    instance.on_show, instance.on_quit = (lambda: calls.put("show")), (lambda: calls.put("quit"))
    if not instance.claim():
        return 0
    if update.packed():
        # the name a shortcut points to taken back (opened by an update from 0.2.19 or before), and
        # the old program an update moved aside removed once it has closed
        threading.Thread(target=lambda: (update.settle(), update.tidy()), name="tidy", daemon=True).start()
    cfg = read_settings(path)
    worker = Worker()
    handler = _ToWindow(worker.reports)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logging.getLogger("adventuresync").addHandler(handler)
    logging.getLogger("adventuresync").setLevel(logging.INFO)

    if sys.platform.startswith("win"):
        # Without this Windows draws the window small and stretches it on a scaled display: blurry text.
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            # a name of its own, so the taskbar shows this program's icon, not Python's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AdventureSync")
        except Exception:
            pass
    root = tk.Tk()
    if sys.platform == "darwin":
        # Tk 9 takes a Mac's points at 96 a inch (8.6 at 72), which draws every font a third larger than this
        # window was laid out for: the settings ran off its foot. Kept at 72, it looks as it always has.
        root.tk.call("tk", "scaling", 1.0)
    root.title(f"AdventureSync {__version__}")
    root.configure(bg=BG)
    assets = Path(__file__).resolve().parent / "assets"            # packed beside this file in a build too
    try:
        # every size drawn beforehand, so the title bar's 16 px one is sharp; kept, as Tk forgets
        # an image nothing in Python holds. (Not the .ico: Tk cannot read how Pillow writes it.)
        root._icons = [tk.PhotoImage(file=str(f)) for f in [assets / "icon.png"] + sorted(assets.glob("icon-*.png"))]
        root.iconphoto(True, *root._icons)
    except tk.TclError:                                             # no icon files (an old source copy): Tk's own
        pass
    # closed, the window goes to the icon by the clock and syncing goes on; 結束 there quits (no tray here: closing quits)
    by_clock = tray.Tray(assets / "icon-32.png", lambda: calls.put("show"), lambda: calls.put("quit"))
    # Text follows the display's scaling by itself; lengths given in pixels have to be scaled here.
    zoom = max(root.winfo_fpixels("1i") / 96, 1) if sys.platform.startswith("win") else 1
    px = lambda n: round(n * zoom)                                             # noqa: E731
    root.minsize(px(760), px(700))
    root.geometry(f"{px(780)}x{px(760)}")

    # ---------------------------------------------------------------- look
    families = set(tkfont.families())
    family = next((f for f in ("Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Heiti TC", "Noto Sans CJK TC")
                   if f in families), tkfont.nametofont("TkDefaultFont").actual("family"))
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
        tkfont.nametofont(name).configure(family=family, size=10)
    font = lambda size, weight="normal": (family, size, weight)                # noqa: E731
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=INK, font=font(10), bordercolor=LINE, lightcolor=BG, darkcolor=BG,
                    troughcolor=LINE, focuscolor=ACCENT)
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=INK)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Head.TFrame", background=HEAD)
    style.configure("HeadTitle.TLabel", background=HEAD, foreground="#ffffff", font=font(16, "bold"))
    style.configure("HeadSub.TLabel", background=HEAD, foreground="#8f9bbb", font=font(9))
    style.configure("Pill.TLabel", background="#26324f", foreground="#aab4cf", font=font(10, "bold"), padding=(px(12), px(5)))
    # the header's lesser buttons: outlined on the dark band, so the one main action stands out
    style.configure("Ghost.TButton", background=HEAD, foreground="#dfe5f5", bordercolor="#3a4766", lightcolor=HEAD,
                    darkcolor=HEAD, padding=(px(12), px(5)), font=font(10))
    # a link out of the program (the website), not an action in it: words in light blue, no box
    style.configure("Link.TButton", background=HEAD, foreground="#9db4ff", bordercolor=HEAD, lightcolor=HEAD, darkcolor=HEAD,
                    padding=(px(6), px(4)), font=font(10, "bold"), focuscolor=HEAD)
    style.map("Link.TButton", background=[("active", HEAD)], foreground=[("active", "#ffffff")], bordercolor=[("active", HEAD)])
    style.map("Ghost.TButton", background=[("active", "#26324f"), ("disabled", HEAD)], bordercolor=[("active", "#5b6b92")],
              foreground=[("disabled", "#6b7797")])
    style.configure("Card.TFrame", background=CARD, bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, relief="solid", borderwidth=1)
    style.configure("Inner.TFrame", background=CARD)
    style.configure("Card.TLabel", background=CARD, foreground=INK)
    style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED, font=font(9))
    style.configure("CardTitle.TLabel", background=CARD, foreground=INK, font=font(14, "bold"))
    style.configure("CardKey.TLabel", background=CARD, foreground=MUTED)
    style.configure("Small.TLabel", background=CARD, foreground=MUTED, font=font(8))
    style.configure("FormKey.TLabel", background=CARD, foreground=INK, font=font(10))
    style.configure("Value.TLabel", background=CARD, foreground=INK, font=font(11, "bold"))
    style.configure("Money.TLabel", background=CARD, foreground="#8a6100", font=font(11, "bold"))
    style.configure("Section.TLabel", background=CARD, foreground=INK, font=font(12, "bold"))
    style.configure("StatValue.TLabel", background=CARD, foreground=INK, font=font(20, "bold"))
    style.configure("StatKey.TLabel", background=CARD, foreground=MUTED, font=font(9, "bold"))
    style.configure("Line.TFrame", background=LINE)
    style.configure("Foot.TFrame", background=CARD)
    style.configure("Foot.TLabel", background=CARD, foreground=MUTED)
    style.configure("Level.TLabel", background="#eef1fb", foreground=ACCENT, font=font(10, "bold"), padding=(8, 2))
    style.configure("Banner.TFrame", background="#fff6e0")
    style.configure("Banner.TLabel", background="#fff6e0", foreground=WARN, font=font(10, "bold"))
    style.configure("TButton", padding=(12, 5), background="#ffffff", bordercolor=LINE, lightcolor="#ffffff", darkcolor="#ffffff")
    style.map("TButton", background=[("active", "#eef1fb"), ("disabled", BG)], bordercolor=[("active", ACCENT)])
    style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT, lightcolor=ACCENT,
                    darkcolor=ACCENT, font=font(10, "bold"), padding=(16, 6))
    style.map("Accent.TButton", background=[("active", ACCENT_DARK), ("disabled", "#b9c3e8")],
              foreground=[("disabled", "#ffffff")], bordercolor=[("active", ACCENT_DARK), ("disabled", "#b9c3e8")],
              lightcolor=[("disabled", "#b9c3e8")], darkcolor=[("disabled", "#b9c3e8")])
    # to the website (and nothing waiting there): pale blue, not the white of the bar and the boxes above it
    style.configure("Web.TButton", background="#eef2fd", foreground=ACCENT, bordercolor="#c5d0f4", lightcolor="#eef2fd",
                    darkcolor="#eef2fd", font=font(10, "bold"))
    style.map("Web.TButton", background=[("active", "#dfe6fb")], bordercolor=[("active", ACCENT)],
              foreground=[("active", ACCENT_DARK)])
    style.configure("Stop.TButton", background="#ffffff", foreground=BAD, bordercolor="#f0c4c4", font=font(10, "bold"), padding=(16, 6))
    style.map("Stop.TButton", background=[("active", "#fdecec")])
    style.configure("TEntry", fieldbackground="#ffffff", bordercolor=LINE, lightcolor="#ffffff", darkcolor="#ffffff", padding=5)
    style.configure("TSpinbox", fieldbackground="#ffffff", bordercolor=LINE, lightcolor="#ffffff", darkcolor="#ffffff",
                    arrowcolor=MUTED, background="#ffffff", padding=3)
    style.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)])
    # The theme's own box shows an X when ticked, which reads as "no": a drawn box with a check mark instead.
    def box_image(ticked: bool) -> Any:
        n = px(16)
        img = tk.PhotoImage(width=n, height=n)
        img.put(ACCENT if ticked else "#aeb6c4", to=(0, 0, n, n))
        img.put(ACCENT if ticked else "#ffffff", to=(1, 1, n - 1, n - 1))
        if ticked:
            t = max(2, n // 8)
            for (x0, y0), (x1, y1) in (((0.22, 0.50), (0.42, 0.70)), ((0.42, 0.70), (0.78, 0.28))):
                steps = n * 2
                for i in range(steps + 1):
                    x = round((x0 + (x1 - x0) * i / steps) * n - t / 2)
                    y = round((y0 + (y1 - y0) * i / steps) * n - t / 2)
                    img.put("#ffffff", to=(max(x, 0), max(y, 0), min(x + t, n), min(y + t, n)))
        return img
    root._boxes = (box_image(False), box_image(True))     # kept: Tk forgets an image nothing in Python holds
    style.element_create("Tick.indicator", "image", root._boxes[0], ("selected", root._boxes[1]),
                         width=px(16) + px(9), sticky="w")         # the extra width is the gap before the text
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        ("Tick.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [("Checkbutton.label", {"sticky": "nswe"})]})]})])
    style.configure("TCheckbutton", background=CARD, foreground=INK, font=font(10, "bold"))
    style.map("TCheckbutton", background=[("active", CARD)])
    style.configure("Plain.TCheckbutton", background=CARD, foreground=INK, font=font(9))      # 自訂's lists
    style.map("Plain.TCheckbutton", background=[("active", CARD)])
    style.configure("Drop.TCheckbutton", background=CARD, foreground=BAD, font=font(9))
    style.map("Drop.TCheckbutton", background=[("active", CARD)])
    style.configure("TNotebook", background=BG, borderwidth=0, bordercolor=LINE, lightcolor=BG, darkcolor=BG,
                    tabmargins=(px(18), px(10), px(18), 0))
    style.configure("TNotebook.Tab", padding=(px(20), px(8)), background=BG, foreground=MUTED, borderwidth=1,
                    bordercolor=BG, lightcolor=BG, darkcolor=BG, font=font(11, "bold"))
    style.map("TNotebook.Tab", background=[("selected", CARD), ("active", "#e9ecf3")], foreground=[("selected", ACCENT)],
              lightcolor=[("selected", CARD)], darkcolor=[("selected", CARD)], bordercolor=[("selected", LINE)],
              expand=[("selected", (0, 0, 0, 0))], padding=[("selected", (px(20), px(8)))])
    style.configure("XP.Horizontal.TProgressbar", troughcolor="#eceaf8", background=XP, bordercolor="#eceaf8",
                    lightcolor=XP, darkcolor=XP, thickness=px(8))
    # a slim bar with no arrows or grip, the same in Tk 8.6 and 9 (9 draws clam's arrows and grip its own way)
    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    style.configure("Vertical.TScrollbar", background="#d5d9e1", troughcolor=BG, bordercolor=BG, lightcolor="#d5d9e1",
                    darkcolor="#d5d9e1", arrowcolor=MUTED, gripcount=0, arrowsize=px(9), width=px(9))
    if str(root.tk.call("info", "patchlevel")).startswith("9"):     # 9 adds padding round the arrow size: about as slim
        style.configure("Vertical.TScrollbar", arrowsize=px(5), arrowpadding=0, gripsize=0)
    style.map("Vertical.TScrollbar", background=[("active", "#b9bfcb")])
    # the bags and bank window's list
    style.configure("Items.Treeview", background=CARD, fieldbackground=CARD, foreground=INK, rowheight=px(26),
                    bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, font=font(10))
    style.map("Items.Treeview", background=[("selected", "#e6ebfb")], foreground=[("selected", INK)])
    style.configure("Items.Treeview.Heading", background="#eef0f4", foreground=MUTED, font=font(9, "bold"),
                    bordercolor=LINE, lightcolor="#eef0f4", darkcolor="#eef0f4", padding=(px(6), px(4)))
    style.map("Items.Treeview.Heading", background=[("active", "#e3e6ee")])
    # 冒險: the style boxes, and the count of new notices
    style.configure("TCombobox", fieldbackground="#ffffff", background="#ffffff", bordercolor=LINE, lightcolor="#ffffff",
                    darkcolor="#ffffff", arrowcolor=MUTED, padding=(px(6), px(3)))
    style.map("TCombobox", fieldbackground=[("readonly", "#ffffff"), ("disabled", BG)], foreground=[("disabled", MUTED)],
              bordercolor=[("focus", ACCENT)], selectbackground=[("readonly", "#ffffff")], selectforeground=[("readonly", INK)])
    style.configure("Badge.TLabel", background=BAD, foreground="#ffffff", font=font(9, "bold"), padding=(px(7), px(1)))
    style.configure("Stash.TButton", padding=(px(12), px(4)), font=font(9), background="#f3f5fa", bordercolor="#dfe3eb",
                    lightcolor="#f3f5fa", darkcolor="#f3f5fa")
    style.map("Stash.TButton", background=[("active", "#e8edfb"), ("disabled", "#f7f8fa")], bordercolor=[("active", ACCENT)],
              foreground=[("disabled", "#a3a9b5")])

    def card(parent: Any, title: Optional[str] = None, padding: int = 14) -> Any:
        """A white box with an optional heading; returns the frame to put things in."""
        outer = ttk.Frame(parent, style="Card.TFrame", padding=px(padding))
        if title:
            ttk.Label(outer, text=title, style="Section.TLabel").pack(anchor="w", pady=(0, px(8)))
        return outer

    # ---------------------------------------------------------------- header
    head = ttk.Frame(root, style="Head.TFrame", padding=(px(18), px(12)))
    head.pack(fill="x")
    titles = ttk.Frame(head, style="Head.TFrame")
    titles.pack(side="left")
    ttk.Label(titles, text="AdventureSync", style="HeadTitle.TLabel").pack(anchor="w")
    ttk.Label(titles, text=f"冒險紀錄同步程式　版本 {__version__}", style="HeadSub.TLabel").pack(anchor="w")

    def toggle() -> None:
        want = not worker.auto
        if send("start" if want else "stop"):
            remember(path, auto=want)                    # the next run starts the same way

    auto_button = ttk.Button(head, text="開始自動同步", style="Accent.TButton", command=toggle)
    auto_button.pack(side="right")

    # 更新: asks the server now for both this program and the addon in the game, and brings
    # whichever is behind up to date (the addon in place, the program downloaded and opened)
    def check_now() -> None:
        update_button.configure(text="檢查中…", state="disabled")
        worker.ask("update", "manual")

    update_button = ttk.Button(head, text="檢查更新", style="Ghost.TButton", command=check_now)
    update_button.pack(side="right", padx=(0, px(8)))

    # 開啟個人頁: the website in the browser, which signs in by itself (nothing to sign in by is
    # put in the address)
    def open_site() -> None:
        page = personal_page(current().url)
        if not page:
            note("請先到「設定」分頁填好伺服器網址。", False)
            tabs.select(tab_setup)
            return
        try:
            opened_page = webbrowser.open(page)
        except Exception as e:                           # noqa: BLE001
            log.warning("could not open the browser: %s", e)
            opened_page = False
        if not opened_page:
            note(f"開不了瀏覽器，請自己開這個網址：{page}", False)

    ttk.Button(head, text="開啟個人頁 ↗", style="Link.TButton", command=open_site, cursor="hand2").pack(
        side="left", padx=(px(22), 0), anchor="s")
    pill = ttk.Label(head, text="● 已停止", style="Pill.TLabel")
    pill.pack(side="right", padx=(0, px(14)))

    def show_auto(on: bool) -> None:
        auto_button.configure(text="停止自動同步" if on else "開始自動同步", style="Stop.TButton" if on else "Accent.TButton")
        pill.configure(text="● 自動同步中" if on else "● 已停止", foreground="#7ee2a0" if on else "#aab4cf",
                       background="#1f3b33" if on else "#26324f")
        by_clock.status("自動同步中" if on else "已停止")
        shown["auto"].configure(text="進行中" if on else "未啟動")

    # the message line, at the very bottom whatever tab is open
    foot = ttk.Frame(root, style="Foot.TFrame", padding=(px(18), px(8), px(18), px(9)))
    foot.pack(side="bottom", fill="x")
    ttk.Frame(root, style="Line.TFrame", height=1).pack(side="bottom", fill="x")
    message = ttk.Label(foot, text=f"設定檔：{path}", style="Foot.TLabel", wraplength=px(720), justify="left")
    message.pack(anchor="w")

    # ---------------------------------------------------------------- update banners
    # shown under the header, and only while the server offers a newer version
    bar = ttk.Frame(root, style="Banner.TFrame", padding=(px(18), px(8)))
    bar_text = ttk.Label(bar, style="Banner.TLabel")
    bar_text.pack(side="left")
    newer: Dict[str, Any] = {}

    def offer(found: Optional[Dict[str, Any]]) -> None:
        newer.clear()
        if not found:
            bar.pack_forget()
            return
        newer.update(found)
        bar_text.configure(text=f"有新版本 {found['version']}（這個是 {__version__}）")
        bar_button.configure(text="下載並開啟新版" if update.can_fetch(found) else "下載新版", state="normal")
        bar.pack(fill="x", after=head)

    def get_update() -> None:
        if not newer:
            return
        if update.can_fetch(newer):
            bar_button.configure(text="下載中…", state="disabled")
            worker.ask("fetch", dict(newer))
            return
        try:
            opened_page = webbrowser.open(newer["url"])
        except Exception as e:
            log.warning("could not open the browser: %s", e)
            opened_page = False
        if not opened_page:
            note(f"開不了瀏覽器，請自己用瀏覽器開這個網址下載：{newer['url']}", False)
            return
        note("已用瀏覽器下載新版。" + ("解壓後蓋掉舊的資料夾，" if newer["kind"] == "source" else "下載完成後，") + "關掉這個視窗，改開新的 AdventureSync。", True)

    def opened(path: str) -> None:
        instance.release()                               # the new one opened must not find this one and only show it
        # the new one takes this one's file name, so a shortcut to it opens the new version
        start = update.swap(Path(path)) if update.packed() else Path(path)
        try:
            update.launch(start)
        except OSError as e:
            instance.claim()
            note(f"新版已下載到 {start}，但開不起來（{e}）。請關掉這個視窗後自己點兩下開啟。", False)
            bar_button.configure(text="下載並開啟新版", state="normal")
            return
        if start != Path(path):
            note("已換成新版，正在開啟；這個視窗會自己關掉。檔名沒變，桌面捷徑照常可用。", True)
        else:
            note(f"新版已下載到 {start}，正在開啟；這個視窗會自己關掉。舊的檔案可以刪除。", True)
        root.after(1500, close)

    bar_button = ttk.Button(bar, command=get_update)
    bar_button.pack(side="right")

    # the same for the addon in the game, which can be brought up to date without a new program
    addon_bar = ttk.Frame(root, style="Banner.TFrame", padding=(px(18), px(8)))
    addon_text = ttk.Label(addon_bar, style="Banner.TLabel")
    addon_text.pack(side="left")
    addon_newer: Dict[str, Any] = {}

    def offer_addon(found: Optional[Dict[str, Any]]) -> None:
        addon_newer.clear()
        if not found:
            addon_bar.pack_forget()
            return
        addon_newer.update(found)
        addon_text.configure(text=f"遊戲插件有新版本 {found['version']}（遊戲裡的是 {found['installed']}）")
        addon_button.configure(text="更新插件", state="normal")
        addon_bar.pack(fill="x", after=head)

    def get_addon() -> None:
        if addon_newer:
            addon_button.configure(text="更新中…", state="disabled")
            worker.ask("addon", dict(addon_newer))

    addon_button = ttk.Button(addon_bar, command=get_addon)
    addon_button.pack(side="right")

    # the combat log: a banner that cannot be missed while the player's fights are not coming through
    combat_bar = tk.Frame(root, padx=px(18), pady=px(10))
    combat_label = tk.Label(combat_bar, font=font(12, "bold"), anchor="w", justify="left")
    combat_label.pack(fill="x")

    def show_combat(c: Dict[str, Any]) -> None:
        said = combat_text(c)
        shown["combat"].configure(text=said["row"], foreground=said["color"])
        if not said["banner"]:
            combat_bar.pack_forget()
            return
        back, ink = ("#fde2e1", BAD) if said.get("bad") else ("#ffefc9", WARN)
        combat_bar.configure(background=back)
        combat_label.configure(text=said["banner"], background=back, foreground=ink)
        combat_bar.pack(fill="x", after=head)

    # ---------------------------------------------------------------- tabs
    tabs = ttk.Notebook(root)
    tabs.pack(fill="both", expand=True)
    tab_chars, tab_adv, tab_sync, tab_plugins, tab_setup, tab_log = (ttk.Frame(tabs, padding=(px(18), px(14))) for _ in range(6))
    for tab, text in ((tab_chars, "角色"), (tab_adv, "冒險"), (tab_sync, "同步"), (tab_plugins, "插件 BETA"), (tab_setup, "設定"),
                      (tab_log, "紀錄")):
        tabs.add(tab, text=text)
    tabs.hide(tab_plugins)                               # until turned on in 設定 (實驗功能)

    # ---- 角色: one card per character the addon has recorded on this computer
    top = ttk.Frame(tab_chars)
    top.pack(fill="x", pady=(0, px(10)))
    summary = ttk.Label(top, text="讀取角色中…", style="Muted.TLabel")
    summary.pack(side="left")

    def refresh() -> None:
        now = current()
        worker.ask("chars", now)
        if now.url and (now.api_token or now.tokens):
            worker.ask("settings", now)
            worker.ask("cloud", now)
            worker.ask("feed", now)

    ttk.Button(top, text="重新整理", command=refresh).pack(side="right")
    scroller = tk.Canvas(tab_chars, bg=BG, highlightthickness=0, bd=0)
    scrollbar = ttk.Scrollbar(tab_chars, orient="vertical", command=scroller.yview)
    scroller.configure(yscrollcommand=scrollbar.set)
    scroller.pack(side="left", fill="both", expand=True)
    grid = ttk.Frame(scroller)
    grid_window = scroller.create_window((0, 0), window=grid, anchor="nw")

    def fit(_: Any = None) -> None:
        """The scroll bar only when the cards do not fit."""
        scroller.configure(scrollregion=scroller.bbox("all"))
        if grid.winfo_reqheight() > scroller.winfo_height() + 2:
            if not scrollbar.winfo_ismapped():
                scrollbar.pack(side="right", fill="y", before=scroller)
        elif scrollbar.winfo_ismapped():
            scrollbar.pack_forget()
            scroller.yview_moveto(0)
    grid.bind("<Configure>", fit)
    scroller.bind("<Configure>", lambda e: (scroller.itemconfigure(grid_window, width=e.width), fit()))
    grid.columnconfigure((0, 1), weight=1, uniform="cards")

    def wheel(event: Any) -> None:
        if grid.winfo_height() > scroller.winfo_height():
            scroller.yview_scroll(int(-event.delta / (120 if sys.platform.startswith("win") else 1)), "units")
    scroller.bind("<Enter>", lambda e: scroller.bind_all("<MouseWheel>", wheel))
    scroller.bind("<Leave>", lambda e: scroller.unbind_all("<MouseWheel>"))

    def where_from(cloud: Dict[str, Any]) -> str:
        device = cloud.get("device_id")
        return "這台電腦" if device and device == fields["device"].get().strip() else (device or "另一台電腦")

    def source_row(body: Any, e: Dict[str, Any]) -> None:
        """At the foot of a card, small: which copy it shows and how old, and a link to the other.
        A line under it only when it matters (the copy shown is the older one, or not uploaded yet)."""
        mine, theirs, view = e["local"], e["cloud"], e["view"]
        ttk.Frame(body, style="Line.TFrame", height=1).pack(fill="x", pady=(px(12), px(8)))
        row = ttk.Frame(body, style="Inner.TFrame")
        row.pack(fill="x")
        shown_at = ago_text(e["card"].get("captured_at"))
        label = f"☁ 雲端 · {where_from(theirs)} · {shown_at}" if view == "cloud" else f"本機 · {shown_at}"
        ttk.Label(row, text=label, style="CardMuted.TLabel").pack(side="left")
        if not (mine and theirs):
            if theirs:
                ttk.Label(body, text="這台電腦沒有這個角色的存檔", style="Small.TLabel").pack(anchor="w", pady=(px(2), 0))
            return
        gap = (theirs["captured_at"] or 0) - (mine["captured_at"] or 0)
        if abs(gap) <= SAME_WITHIN:
            ttk.Label(row, text="✓ 和雲端一致", style="CardMuted.TLabel", foreground=OK).pack(side="right")
            return
        other = "local" if view == "cloud" else "cloud"
        link = tk.Label(row, text="改看本機" if other == "local" else "改看雲端", bg=CARD, fg=ACCENT, cursor="hand2",
                        font=font(9, "underline"))
        link.pack(side="right")
        link.bind("<Button-1>", lambda _: (chosen.__setitem__(e["id"], other), draw_cards()))
        hint = None
        if gap > 0 and view == "local":
            hint = f"這是本機的舊資料，雲端有 {ago_text(theirs['captured_at'], '')}的更新"
        elif gap < 0 and view == "local":
            hint = "本機的比雲端新，還沒上傳"
        elif gap < 0 and view == "cloud":
            hint = f"這是雲端的舊資料，本機有 {ago_text(mine['captured_at'], '')}的存檔"
        if hint:
            ttk.Label(body, text=hint, style="Small.TLabel", foreground=WARN if view == "local" and gap > 0 or view == "cloud" else MUTED,
                      wraplength=px(300), justify="left").pack(anchor="w", pady=(px(2), 0))

    def character_card(parent: Any, e: Dict[str, Any]) -> Any:
        c = e["card"]
        outer = ttk.Frame(parent, style="Card.TFrame")
        tk.Frame(outer, bg=CLASS_COLORS.get(c.get("class") or "", "#c3c8d2"), width=px(5)).pack(side="left", fill="y")
        body = ttk.Frame(outer, style="Inner.TFrame", padding=(px(16), px(14)))
        body.pack(side="left", fill="both", expand=True)
        line = ttk.Frame(body, style="Inner.TFrame")
        line.pack(fill="x")
        ttk.Label(line, text=c["name"], style="CardTitle.TLabel").pack(side="left")
        if c.get("level"):
            ttk.Label(line, text=f"Lv {c['level']}", style="Level.TLabel").pack(side="right")
        who = [RACES.get(c.get("race") or "", c.get("race")), CLASSES.get(c.get("class") or "", c.get("class")),
               FACTIONS.get(c.get("faction") or "", c.get("faction")), c.get("realm"), c.get("guild") and f"<{c['guild']}>"]
        ttk.Label(body, text=" · ".join(str(x) for x in who if x) or "—", style="CardMuted.TLabel").pack(anchor="w", pady=(px(2), 0))
        # where and how much, each a small heading over its value
        facts = ttk.Frame(body, style="Inner.TFrame")
        facts.pack(fill="x", pady=(px(12), 0))
        facts.columnconfigure(0, weight=3, uniform="facts")
        facts.columnconfigure(1, weight=2, uniform="facts")
        place = "・".join(str(x) for x in (c.get("zone_name"), c.get("sub_zone")) if x) or "—"
        ttk.Label(facts, text="位置" + ("　休息中" if c.get("resting") else ""), style="Small.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(facts, text=place, style="Card.TLabel", wraplength=px(170), justify="left").grid(row=1, column=0, sticky="nw", padx=(0, px(10)))
        ttk.Label(facts, text="金錢", style="Small.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(facts, text=coins_text(c.get("money")) or "—", style="Money.TLabel").grid(row=1, column=1, sticky="nw")
        xp, top_xp = c.get("xp"), c.get("xp_max")
        if isinstance(xp, (int, float)) and isinstance(top_xp, (int, float)) and top_xp > 0:
            head_xp = ttk.Frame(body, style="Inner.TFrame")
            head_xp.pack(fill="x", pady=(px(12), px(3)))
            ttk.Label(head_xp, text="經驗", style="Small.TLabel").pack(side="left")
            ttk.Label(head_xp, text=f"{xp * 100 / top_xp:.0f}%", style="CardMuted.TLabel", foreground=XP).pack(side="right")
            ttk.Progressbar(body, style="XP.Horizontal.TProgressbar", maximum=top_xp, value=min(xp, top_xp)).pack(fill="x")
            rested = c.get("rested_xp")
            ttk.Label(body, text=f"{int(xp):,} / {int(top_xp):,}"
                      + (f"　休息加成 +{int(rested):,}" if isinstance(rested, (int, float)) and rested > 0 else ""),
                      style="Small.TLabel").pack(anchor="w", pady=(px(3), 0))
        stash = ttk.Frame(body, style="Inner.TFrame")
        stash.pack(fill="x", pady=(px(12), 0))
        for kind in ("bags", "bank"):
            b = ttk.Button(stash, text=stash_label(c.get(kind), kind), style="Stash.TButton",
                           command=lambda kind=kind: open_stash(e, kind))
            b.pack(side="left", padx=(0, px(6)))
            if not isinstance(c.get(kind), dict):
                b.state(["disabled"])
        source_row(body, e)
        return outer

    # the bags and the bank, in this same tab: the cards make way for them, and 返回角色 brings
    # the cards back
    detail = ttk.Frame(tab_chars)

    def show_cards() -> None:
        detail.pack_forget()
        for child in detail.winfo_children():
            child.destroy()
        top.pack(fill="x", pady=(0, px(10)))
        scroller.pack(side="left", fill="both", expand=True)
        root.after(50, fit)

    def open_stash(e: Dict[str, Any], kind: str) -> None:
        """The character's bags and bank in place of the cards, opened on the one clicked. It
        shows what the card shows: its copy's bags, and the bank seen last."""
        c = e["card"]
        top.pack_forget()
        scroller.pack_forget()
        scrollbar.pack_forget()
        for child in detail.winfo_children():
            child.destroy()
        detail.pack(fill="both", expand=True)
        bar_row = ttk.Frame(detail)
        bar_row.pack(fill="x", pady=(0, px(10)))
        ttk.Button(bar_row, text="← 返回角色", command=show_cards).pack(side="left")
        ttk.Label(bar_row, text=c["name"], font=font(14, "bold")).pack(side="left", padx=(px(14), 0))
        if c.get("level"):
            ttk.Label(bar_row, text=f"Lv {c['level']}", style="Level.TLabel").pack(side="left", padx=(px(8), 0))
        source = ("☁ 雲端" if e["view"] == "cloud" else "本機") + " · " + ago_text(c.get("captured_at"))
        ttk.Label(bar_row, text=source, style="Muted.TLabel").pack(side="right")
        # 背包 | 銀行: two buttons side by side, the one shown in blue
        switch = ttk.Frame(detail)
        switch.pack(fill="x", pady=(0, px(10)))
        panel = ttk.Frame(detail, style="Card.TFrame", padding=px(14))
        panel.pack(fill="both", expand=True)
        buttons: Dict[str, Any] = {}

        def pick(which: str) -> None:
            for k, b in buttons.items():
                b.configure(style="Accent.TButton" if k == which else "TButton")
            for child in panel.winfo_children():
                child.destroy()
            came = None
            if which == "bank" and c.get("bank_from"):
                came = f"☁ 雲端（來自 {where_from(e['cloud'])}）" if c["bank_from"] == "cloud" else "本機"
            stash_page(panel, c.get(which), which, came)

        for which in ("bags", "bank"):
            buttons[which] = ttk.Button(switch, text=stash_label(c.get(which), which), command=lambda which=which: pick(which))
            buttons[which].pack(side="left", padx=(0, px(6)))
        pick(kind)

    def stash_page(page: Any, store: Any, kind: str, came: Optional[str] = None) -> None:
        if not isinstance(store, dict):
            ttk.Label(page, text="還沒有記錄：到遊戲裡打開一次銀行，再按「存檔」。" if kind == "bank"
                      else "還沒有背包的資料：進遊戲按一次「存檔」。", style="Card.TLabel").pack(anchor="w")
            return
        ttk.Label(page, text=store_summary(store), style="Card.TLabel").pack(anchor="w")
        if kind == "bank":
            ttk.Label(page, text=f"上次打開銀行：{ago_text(store.get('seen_at'), '')}" + (f"，{came}" if came else "")
                      + "（遊戲只在銀行視窗開著時讀得到內容）",
                      style="CardMuted.TLabel").pack(anchor="w", pady=(px(2), 0))
        search_row = ttk.Frame(page, style="Inner.TFrame")
        search_row.pack(fill="x", pady=(px(10), px(8)))
        ttk.Label(search_row, text="搜尋", style="CardKey.TLabel").pack(side="left", padx=(0, px(8)))
        query = tk.StringVar()
        ttk.Entry(search_row, textvariable=query).pack(side="left", fill="x", expand=True)
        shown = ttk.Label(search_row, text="", style="CardMuted.TLabel")
        shown.pack(side="right", padx=(px(8), 0))
        box = ttk.Frame(page, style="Inner.TFrame")
        box.pack(fill="both", expand=True)
        columns = (("name", "物品", 220, "w"), ("count", "數量", 56, "e"), ("level", "物品等級", 76, "e"),
                   ("type", "類型", 130, "w"), ("value", "售價", 120, "e"))
        tree = ttk.Treeview(box, columns=[k for k, *_ in columns], show="headings", style="Items.Treeview")
        bar_y = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar_y.set)
        bar_y.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        for q, color in QUALITY_COLORS.items():
            tree.tag_configure(f"q{q}", foreground=color)
        rows = store_rows(store)
        order = {"key": None, "down": False}
        sort_keys = {"name": lambda r: str(r["name"]), "count": lambda r: r["count"],
                     "level": lambda r: r["level"] or 0, "type": lambda r: r["type"],
                     "value": lambda r: r["value"] if r["value"] is not None else -1}

        def fill() -> None:
            tree.delete(*tree.get_children())
            words = query.get().strip().lower()
            picked = [r for r in rows if not words or words in str(r["name"]).lower() or words in r["type"].lower()]
            if order["key"]:
                picked.sort(key=sort_keys[order["key"]], reverse=order["down"])
            for r in picked:
                tree.insert("", "end", tags=(f"q{r['quality']}",) if r["quality"] in QUALITY_COLORS else (),
                            values=(r["name"], f"{r['count']:,}", r["level"] if r["level"] is not None else "",
                                    r["type"], "不能賣" if r["value"] == 0 else coins_text(r["value"])))
            shown.configure(text=f"{len(picked)} / {len(rows)}" if words else "")

        def sort_by(key: str) -> None:
            order["down"] = not order["down"] if order["key"] == key else key in ("count", "level", "value")
            order["key"] = key
            fill()

        for key, title, width, anchor in columns:
            tree.heading(key, text=title, command=lambda key=key: sort_by(key))
            tree.column(key, width=px(width), anchor=anchor, stretch=key in ("name", "type"))
        query.trace_add("write", lambda *_: fill())
        fill()

    held: Dict[str, List[Dict[str, Any]]] = {"local": [], "cloud": []}      # the latest of each, to draw again
    chosen: Dict[str, str] = {}                                           # character id -> the copy picked by hand

    def draw_cards(local: Optional[List[Dict[str, Any]]] = None, cloud: Optional[List[Dict[str, Any]]] = None) -> None:
        if local is not None:
            held["local"] = local
        if cloud is not None:
            held["cloud"] = cloud
        entries = merge_cards(held["local"], held["cloud"], chosen)
        for child in grid.winfo_children():
            child.destroy()
        if not entries:
            empty = card(grid, "還沒有找到角色")
            ttk.Label(empty, text="1. 到「設定」分頁按「安裝插件到遊戲」\n2. 進遊戲，按畫面上的「存檔」按鈕（或輸入 /reload）\n3. 回來按右上的「重新整理」",
                      style="Card.TLabel", justify="left").pack(anchor="w")
            empty.grid(row=0, column=0, columnspan=2, sticky="ew")
            summary.configure(text="這台電腦還沒有角色資料")
            return
        newest = max((e["card"].get("captured_at") or 0 for e in entries), default=0)
        fresher = sum(1 for e in entries if e["local"] and e["cloud"]
                      and (e["cloud"]["captured_at"] or 0) > (e["local"]["captured_at"] or 0) + SAME_WITHIN)
        summary.configure(text=f"{len(entries)} 個角色（這台電腦 {len(held['local'])} 個）"
                          + (f"　·　最近一次存檔：{ago_text(newest, '')}" if newest else "")
                          + (f"　·　☁ 雲端有 {fresher} 個較新" if fresher else ""))
        for i, e in enumerate(entries):
            character_card(grid, e).grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else px(6), px(6) if i % 2 == 0 else 0),
                                         pady=(0, px(12)))

    # ---- 冒險: the website's 冒險動態 for these characters: how each one's posts are made, and the person's 通知
    adv_top = ttk.Frame(tab_adv)
    adv_top.pack(fill="x", pady=(0, px(10)))
    adv_summary = ttk.Label(adv_top, text="讀取冒險動態中…", style="Muted.TLabel")
    adv_summary.pack(side="left")

    def open_feed(post: Optional[str] = None, make: Optional[str] = None) -> None:
        page = feed_page(current().url, post, make)
        if not page:
            note("請先到「設定」分頁填好伺服器網址。", False)
            tabs.select(tab_setup)
            return
        try:
            done = webbrowser.open(page)
        except Exception as e:                           # noqa: BLE001
            log.warning("could not open the browser: %s", e)
            done = False
        if not done:
            note(f"開不了瀏覽器，請自己開這個網址：{page}", False)

    ttk.Button(adv_top, text="開啟冒險動態 ↗", style="Accent.TButton", command=lambda: open_feed(), cursor="hand2").pack(side="right")
    ttk.Button(adv_top, text="重新整理", command=lambda: worker.ask("feed")).pack(side="right", padx=(0, px(8)))
    adv_scroller = tk.Canvas(tab_adv, bg=BG, highlightthickness=0, bd=0)
    adv_bar = ttk.Scrollbar(tab_adv, orient="vertical", command=adv_scroller.yview)
    adv_scroller.configure(yscrollcommand=adv_bar.set)
    adv_scroller.pack(side="left", fill="both", expand=True)
    adv = ttk.Frame(adv_scroller)
    adv_window = adv_scroller.create_window((0, 0), window=adv, anchor="nw")

    def adv_fit(_: Any = None) -> None:
        adv_scroller.configure(scrollregion=adv_scroller.bbox("all"))
        if adv.winfo_reqheight() > adv_scroller.winfo_height() + 2:
            if not adv_bar.winfo_ismapped():
                adv_bar.pack(side="right", fill="y", before=adv_scroller)
        elif adv_bar.winfo_ismapped():
            adv_bar.pack_forget()
            adv_scroller.yview_moveto(0)
    adv.bind("<Configure>", adv_fit)
    adv_scroller.bind("<Configure>", lambda e: (adv_scroller.itemconfigure(adv_window, width=e.width), adv_fit()))

    def adv_wheel(event: Any) -> None:
        if adv.winfo_height() > adv_scroller.winfo_height():
            adv_scroller.yview_scroll(int(-event.delta / (120 if sys.platform.startswith("win") else 1)), "units")
    adv_scroller.bind("<Enter>", lambda e: adv_scroller.bind_all("<MouseWheel>", adv_wheel))
    adv_scroller.bind("<Leave>", lambda e: adv_scroller.unbind_all("<MouseWheel>"))

    # 通知: the newest, a friend's posts put together; not looked at yet tinted and counted on the tab; new ones by the clock
    notice_box = card(adv, padding=0)
    notice_box.pack(fill="x", pady=(0, px(18)))
    notice_head = ttk.Frame(notice_box, style="Inner.TFrame", padding=(px(16), px(14), px(16), px(10)))
    notice_head.pack(fill="x")
    ttk.Label(notice_head, text="冒險通知", style="Section.TLabel").pack(side="left")
    notice_badge = ttk.Label(notice_head, style="Badge.TLabel")
    toast_var = tk.BooleanVar(value=remembered(path).get("notice_toast", True))

    def toast_changed() -> None:
        remember(path, notice_toast=bool(toast_var.get()))
        note("新的冒險通知會在右下角跳出來。" if toast_var.get() else "新的冒險通知不再跳出來（這裡還是看得到）。", True)

    ttk.Checkbutton(notice_head, text="右下角跳出", variable=toast_var, command=toast_changed).pack(side="right")
    chips = tk.Frame(notice_box, bg=CARD, padx=px(16))
    chips.pack(fill="x", pady=(0, px(8)))
    notice_list = tk.Frame(notice_box, bg=CARD)
    notice_list.pack(fill="x")
    notice_foot = tk.Frame(notice_box, bg=CARD, padx=px(16), pady=px(10))
    notice_foot.pack(fill="x")
    feed_held: Dict[str, Any] = {"studio": None, "error": None, "notices": None, "busy": set(), "filter": "all"}
    NOTICE_ROWS = 6
    TINT, HOVER = "#f2f5ff", "#f6f7fa"

    def read_mark() -> Optional[str]:
        return remembered(path).get("notice_read")

    def colour(widget: Any, bg: str) -> None:
        """A row and all in it, one background (its tint, or the mouse over it)."""
        try:
            widget.configure(bg=bg)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            colour(child, bg)

    def clickable(widget: Any, base: str, post: Optional[str]) -> None:
        for w_ in [widget, *walk_children(widget)]:
            w_.bind("<Enter>", lambda _: colour(widget, HOVER if base == CARD else "#e9eefe"))
            w_.bind("<Leave>", lambda _: colour(widget, base))
            w_.bind("<Button-1>", lambda _: open_feed(post))
            w_.configure(cursor="hand2")

    def walk_children(widget: Any) -> List[Any]:
        out = []
        for child in widget.winfo_children():
            out += [child, *walk_children(child)]
        return out

    def notice_row(row: Dict[str, Any], fresh: bool) -> None:
        base = TINT if fresh else CARD
        line = tk.Frame(notice_list, bg=base, padx=px(16), pady=px(9))
        line.pack(fill="x")
        mark, tone = NOTICE_LOOKS.get(row["kind"], ("•", MUTED))
        size = px(32)
        icon = tk.Canvas(line, width=size, height=size, bg=base, highlightthickness=0, bd=0)
        icon.create_oval(1, 1, size - 1, size - 1, fill=tone, outline=tone)
        icon.create_text(size / 2, size / 2, text=mark, fill="#ffffff", font=("Segoe UI Symbol", 12, "bold"))
        icon.pack(side="left", anchor="n")
        side = tk.Frame(line, bg=base)
        side.pack(side="right", anchor="n", padx=(px(8), 0))
        tk.Label(side, text=ago_text(epoch_of(row["items"][0].get("at")), ""), bg=base, fg=MUTED, font=font(9)).pack(anchor="e")
        if fresh:
            tk.Label(side, text="新", bg=ACCENT, fg="#ffffff", font=font(8, "bold"), padx=px(5)).pack(anchor="e", pady=(px(3), 0))
        words = tk.Frame(line, bg=base)
        words.pack(side="left", fill="x", expand=True, padx=(px(12), 0))
        who, did, about = notice_parts(row)
        top_ = tk.Frame(words, bg=base)
        top_.pack(anchor="w")
        tk.Label(top_, text=who, bg=base, fg=INK, font=font(10, "bold")).pack(side="left")
        tk.Label(top_, text=" " + did, bg=base, fg=tone if row["kind"] in ("roll", "beat") else INK, font=font(10)).pack(side="left")
        tk.Label(words, text=about, bg=base, fg=MUTED, font=font(9), wraplength=px(520), justify="left", anchor="w").pack(anchor="w", pady=(px(1), 0))
        clickable(line, base, row["items"][0].get("post_id"))        # the post it is about (of several, the newest)

    def chip(label: str, key: str, count: int) -> None:
        on = feed_held["filter"] == key
        c_ = tk.Label(chips, text=f"{label}  {count}" if count else label, bg=ACCENT if on else "#eef0f4", fg="#ffffff" if on else MUTED,
                      font=font(9, "bold"), padx=px(10), pady=px(3), cursor="hand2")
        c_.pack(side="left", padx=(0, px(6)))
        c_.bind("<Button-1>", lambda _: (feed_held.__setitem__("filter", key), show_notices()))

    def show_notices() -> None:
        for box_ in (chips, notice_list, notice_foot):
            for child in box_.winfo_children():
                child.destroy()
        got = feed_held["notices"]
        quiet = lambda text: tk.Label(notice_list, text=text, bg=CARD, fg=MUTED, font=font(9), wraplength=px(660),   # noqa: E731
                                      justify="left", padx=px(16), pady=px(6)).pack(anchor="w")
        if got is None:
            quiet("讀取中…")
            return
        if not got["signed_in"]:
            quiet("還收不到通知：網站上要用 Google 登入，並把帳號綁定這台電腦用的權杖。")
            notice_badge.pack_forget()
            return
        items = got["items"]
        unread = fresh_notices(items, read_mark())
        tabs.tab(tab_adv, text=f"冒險 ({len(unread)})" if unread else "冒險")
        if unread:
            notice_badge.configure(text=f"{len(unread)} 則新的")
            notice_badge.pack(side="left", padx=(px(10), 0))
        else:
            notice_badge.pack_forget()
        if not items:
            quiet("最近沒有通知。朋友擲骰、給增益、留言，或發了新貼文，都會出現在這裡。")
            return
        talk = [x for x in items if x.get("kind") in NOTICE_TALK]
        chip("全部", "all", 0)
        chip("互動", "talk", len(talk))
        chip("好友貼文", "post", len(items) - len(talk))
        picked = {"all": items, "talk": talk, "post": [x for x in items if x.get("kind") not in NOTICE_TALK]}[feed_held["filter"]]
        rows = group_notices(picked)
        if not rows:
            quiet("這一類最近沒有通知。")
        new_ids = {id(x) for x in unread}
        for i, row in enumerate(rows[:NOTICE_ROWS]):
            if i:
                tk.Frame(notice_list, bg=LINE, height=1).pack(fill="x", padx=px(16))
            notice_row(row, any(id(x) in new_ids for x in row["items"]))
        tk.Frame(notice_foot, bg=LINE, height=1).pack(fill="x", pady=(0, px(8)))
        more = sum(len(r["items"]) for r in rows[NOTICE_ROWS:])
        link = tk.Label(notice_foot, text=(f"還有 {more} 則，" if more else "") + "到網站看全部 ↗", bg=CARD, fg=ACCENT,
                        cursor="hand2", font=font(9, "bold"))
        link.pack(side="left")
        link.bind("<Button-1>", lambda _: open_feed())
        tk.Label(notice_foot, text="點一則通知，在網站上打開那篇貼文", bg=CARD, fg="#a0a6b2", font=font(8)).pack(side="right")
        root.after(50, adv_fit)

    def notices_came(got: Dict[str, Any]) -> None:
        """New notices: told by the clock (those after the last told; the very first time none, only marked), then shown."""
        feed_held["notices"] = got
        items = got.get("items") or []
        kept = remembered(path)
        told_mark = kept.get("notice_told")
        if items:
            newest = items[0].get("at")
            if told_mark is None:
                remember(path, notice_told=newest, **({} if "notice_read" in kept else {"notice_read": newest}))
            else:
                new = fresh_notices(items, told_mark)
                if new:
                    remember(path, notice_told=newest)
                    if toast_var.get():
                        by_clock.notify(notice_text(new[0]) if len(new) == 1 else
                                        f"{notice_text(new[0])}\n還有 {len(new) - 1} 則，打開 AdventureSync 的「冒險」看。",
                                        "冒險通知" if len(new) == 1 else f"{len(new)} 則新的冒險通知")
        show_notices()
        if tabs.select() == str(tab_adv) and root.state() != "withdrawn":
            mark_read()                                 # being looked at: shown tinted this once, then read

    def mark_read() -> None:
        got = feed_held["notices"]
        if got and got.get("items"):
            remember(path, notice_read=got["items"][0].get("at"))
        tabs.tab(tab_adv, text="冒險")

    def adv_opened(_: Any = None) -> None:
        if tabs.select() == str(tab_adv):
            show_notices()                              # what is new shows tinted this once
            mark_read()
    tabs.bind("<<NotebookTabChanged>>", adv_opened, add="+")

    # 發文設定: a card a character, two side by side, filled from the server each time (its styles change)
    adv_head = ttk.Frame(adv)
    adv_head.pack(fill="x", pady=(0, px(8)))
    ttk.Label(adv_head, text="冒險貼文設定", style="TLabel", font=font(12, "bold")).pack(side="left")
    ttk.Label(adv_head, text="這裡設定怎麼產生；寫好的草稿要到網站看過、畫圖再發出去", style="Muted.TLabel", font=font(9)).pack(
        side="left", padx=(px(10), 0), pady=(px(3), 0))
    adv_chars = ttk.Frame(adv)
    adv_chars.pack(fill="x")
    adv_chars.columnconfigure((0, 1), weight=1, uniform="feed")
    MODE_HINTS = {"off": "不替這個角色寫貼文；已經發出去的照樣留著。",
                  "manual": "到網站按「開始製作」才寫成草稿，看過、畫圖再發出去。",
                  "auto": "玩完一段就自動寫成草稿，在網站上看過、畫圖再發出去。"}

    def set_mode(c: Dict[str, Any], mode: str) -> None:
        if mode == c.get("mode") or c["id"] in feed_held["busy"]:
            return
        feed_held["busy"].add(c["id"])
        c["mode"] = mode                                # shown at once; the server's answer redraws it
        draw_feed()
        worker.ask("feed_mode", (c["id"], c["token"], mode))

    def set_style(c: Dict[str, Any], which: str, key: str) -> None:
        if (c.get(which) or "") == key:
            return
        c[which] = key
        feed_held["busy"].add(c["id"])
        worker.ask("feed_style", (c["id"], c["token"], key if which == "tone" else None, key if which == "look" else None))

    def modes(parent: Any, c: Dict[str, Any]) -> None:
        """不產生 / 手動產生 / 自動產生 as one bar, the one chosen filled."""
        bar_ = tk.Frame(parent, bg=LINE, padx=1, pady=1)
        bar_.pack(fill="x", pady=(px(12), px(6)))
        bar_.columnconfigure((0, 1, 2), weight=1, uniform="mode")
        for i, (mode, words) in enumerate(FEED_MODES):
            on = c.get("mode") == mode
            b = tk.Label(bar_, text=words, bg=ACCENT if on else "#ffffff", fg="#ffffff" if on else INK,
                         font=font(9, "bold" if on else "normal"), pady=px(5), cursor="arrow" if on else "hand2")
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 1, 0))
            if not on:
                b.bind("<Enter>", lambda _, b=b: b.configure(bg="#eef1fb"))
                b.bind("<Leave>", lambda _, b=b: b.configure(bg="#ffffff"))
                b.bind("<Button-1>", lambda _, m=mode: set_mode(c, m))

    def style_row(parent: Any, row: int, c: Dict[str, Any], which: str, label: str, choices: List[tuple]) -> None:
        ttk.Label(parent, text=label, style="CardMuted.TLabel").grid(row=row, column=0, sticky="w", pady=px(3), padx=(0, px(10)))
        names = [n for _, n in choices]
        now = c.get(which) or ""
        if now and now not in [k for k, _ in choices]:  # one the server no longer offers: still said as it is
            choices = choices + [(now, f"{now}（已下架）")]
            names = [n for _, n in choices]
        box = ttk.Combobox(parent, values=names, state="readonly", width=12, font=font(10))
        box.set(dict(choices).get(now, names[0]))
        box.grid(row=row, column=1, sticky="ew", pady=px(3))
        box.bind("<<ComboboxSelected>>", lambda _: set_style(c, which, choices[names.index(box.get())][0]))

    def feed_tile(parent: Any, column: int, value: int, unit: str, sub: str) -> None:
        t = tk.Frame(parent, bg="#f6f7fb", padx=px(12), pady=px(8))
        t.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else px(4), px(4) if column == 0 else 0))
        top_ = tk.Frame(t, bg="#f6f7fb")
        top_.pack(anchor="w")
        tk.Label(top_, text=str(value), bg="#f6f7fb", fg=ACCENT if value else "#9aa1ad", font=font(18, "bold")).pack(side="left")
        tk.Label(top_, text=" " + unit, bg="#f6f7fb", fg=INK, font=font(9, "bold")).pack(side="left", anchor="s", pady=(0, px(5)))
        tk.Label(t, text=sub, bg="#f6f7fb", fg=MUTED, font=font(8)).pack(anchor="w")

    def feed_card(parent: Any, c: Dict[str, Any], studio: Dict[str, Any], klass: Optional[str]) -> Any:
        off = c.get("mode") == "off"
        outer = ttk.Frame(parent, style="Card.TFrame")
        tk.Frame(outer, bg="#dfe2e8" if off else CLASS_COLORS.get(klass or "", "#c3c8d2"), width=px(5)).pack(side="left", fill="y")
        body = ttk.Frame(outer, style="Inner.TFrame", padding=(px(16), px(14)))
        body.pack(side="left", fill="both", expand=True)
        line = ttk.Frame(body, style="Inner.TFrame")
        line.pack(fill="x")
        ttk.Label(line, text=c.get("name") or c["id"], style="CardTitle.TLabel", font=font(13, "bold"),
                  foreground=MUTED if off else INK).pack(side="left")
        if c.get("level"):
            ttk.Label(line, text=f"Lv {c['level']}", style="Level.TLabel").pack(side="right")
        state_ = "不產生貼文" if off else ("自動產生中" if c.get("mode") == "auto" else "手動產生")
        ttk.Label(body, text=" · ".join(x for x in (c.get("class_name"), state_) if x), style="CardMuted.TLabel").pack(anchor="w", pady=(px(2), 0))
        modes(body, c)
        ttk.Label(body, text=MODE_HINTS.get(c.get("mode") or "", ""), style="Small.TLabel", wraplength=px(300), justify="left").pack(anchor="w")
        if off:
            go_post(body, c)
            return outer
        drafts = len(c.get("drafts") or [])
        tiles_ = tk.Frame(body, bg=CARD)
        tiles_.pack(fill="x", pady=(px(12), px(4)))
        tiles_.columnconfigure((0, 1), weight=1, uniform="tile")
        feed_tile(tiles_, 0, c.get("waiting") or 0, "則可以做", f"一次做 {studio.get('batch') or '幾'} 則")
        feed_tile(tiles_, 1, drafts, "篇草稿", "等你看過再發")
        if c.get("playing"):
            ttk.Label(body, text="還在玩的這一段，玩完才算進去", style="Small.TLabel").pack(anchor="w")
        ttk.Frame(body, style="Line.TFrame", height=1).pack(fill="x", pady=(px(10), px(8)))
        form = ttk.Frame(body, style="Inner.TFrame")
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        site = studio.get("site") or {}
        style_row(form, 0, c, "tone", "文字風格", style_choices(studio.get("tones") or [], site.get("tone") or ""))
        style_row(form, 1, c, "look", "圖片風格", style_choices(studio.get("looks") or [], site.get("look") or ""))
        go_post(body, c)
        return outer

    def go_post(body: Any, c: Dict[str, Any]) -> None:
        """At a card's foot: to the website's 製作貼文 on this character, where posts are made and put up."""
        words, due = post_button(c)
        ttk.Button(body, text=words, style="Accent.TButton" if due else "Web.TButton", cursor="hand2",
                   command=lambda: open_feed(make=c["id"])).pack(fill="x", pady=(px(12), 0))

    def list_open() -> bool:
        """A style box's list is open (being chosen from): drawing now would close it under the mouse."""
        for box in all_children(adv_chars):
            if not isinstance(box, ttk.Combobox):
                continue
            try:
                if int(root.tk.call("winfo", "ismapped", root.tk.call("ttk::combobox::PopdownWindow", box))):
                    return True
            except tk.TclError:
                pass
        return False

    def all_children(w: Any) -> List[Any]:
        out = []
        for child in w.winfo_children():
            out.append(child)
            out.extend(all_children(child))
        return out

    def draw_feed() -> None:
        """The cards drawn again, only when what they show changed: the worker reports often (a save, the
        server's copy every few minutes) and redrawing for nothing closed a style box being chosen from."""
        studio = feed_held["studio"]
        entries = merge_cards(held["local"], held["cloud"], chosen) if studio is not None else []
        sig = json.dumps([studio, feed_held["error"], [(e["id"], e["card"].get("class")) for e in entries]],
                         sort_keys=True, default=str, ensure_ascii=False)
        if sig == feed_held.get("drawn"):
            return
        if list_open():
            if not feed_held.get("later"):              # once the list is closed
                feed_held["later"] = True

                def again() -> None:
                    feed_held["later"] = False
                    draw_feed()
                root.after(1000, again)
            return
        feed_held["drawn"] = sig
        for child in adv_chars.winfo_children():
            child.destroy()
        if studio is None:
            box = card(adv_chars)
            ttk.Label(box, text=("問不到伺服器的冒險動態：" + feed_held["error"]) if feed_held["error"] else "讀取中…",
                      style="CardMuted.TLabel", wraplength=px(640), justify="left").pack(anchor="w")
            box.grid(row=0, column=0, columnspan=2, sticky="ew")
            adv_summary.configure(text="冒險動態")
            return
        klass = {e["id"]: e["card"].get("class") for e in entries}
        chars = [c for c in studio["characters"] if c["id"] in klass]
        if not chars:
            box = card(adv_chars)
            ttk.Label(box, text="這台電腦的角色還沒有在伺服器上。先同步一次，角色就會出現在這裡。" if not klass else "讀取中…",
                      style="CardMuted.TLabel").pack(anchor="w")
            box.grid(row=0, column=0, columnspan=2, sticky="ew")
        for i, c in enumerate(chars):
            feed_card(adv_chars, c, studio, klass.get(c["id"])).grid(
                row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else px(6), px(6) if i % 2 == 0 else 0), pady=(0, px(12)))
        site = studio.get("site") or {}
        on = sum(1 for c in chars if c.get("mode") != "off")
        adv_summary.configure(text=f"{len(chars)} 個角色　·　{on} 個在產生貼文"
                              + (f"　·　網站預設：{site.get('tone')}、{site.get('look')}" if site.get("tone") else ""))
        root.after(50, adv_fit)

    def feed_came(studio: Optional[Dict[str, Any]], error: Optional[str]) -> None:
        feed_held["busy"].clear()
        feed_held["studio"], feed_held["error"] = (studio, None) if studio is not None else (feed_held["studio"], error)
        if studio is None and feed_held["studio"] is not None:
            return                                      # a miss now: what was shown stays
        draw_feed()
    show_notices()
    draw_feed()

    # ---- 同步: where things stand, and what is sent
    # the numbers that matter at a glance, big, a tile each
    tiles = ttk.Frame(tab_sync)
    tiles.pack(fill="x", pady=(0, px(12)))
    tiles.columnconfigure((0, 1, 2, 3), weight=1, uniform="tiles")
    shown = {}
    for i, (key, text) in enumerate((("pending", "等待上傳"), ("uploaded", "已上傳"), ("rejected", "被拒絕"), ("synced", "上次同步"))):
        tile = ttk.Frame(tiles, style="Card.TFrame", padding=(px(14), px(10)))
        tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(5), 0 if i == 3 else px(5)))
        ttk.Label(tile, text=text, style="StatKey.TLabel").pack(anchor="w")
        shown[key] = ttk.Label(tile, text="—", style="StatValue.TLabel")
        shown[key].pack(anchor="w", pady=(px(2), 0))
        shown[key + "_sub"] = ttk.Label(tile, text="", style="Small.TLabel")
        shown[key + "_sub"].pack(anchor="w")
    status = ttk.Frame(tab_sync, style="Card.TFrame", padding=px(14))
    status.pack(fill="x")
    status_head = ttk.Frame(status, style="Inner.TFrame")
    status_head.pack(fill="x", pady=(0, px(10)))
    ttk.Label(status_head, text="同步狀態", style="Section.TLabel").pack(side="left")
    sync_actions = ttk.Frame(status_head, style="Inner.TFrame")
    sync_actions.pack(side="right")
    rows = ttk.Frame(status, style="Inner.TFrame")
    rows.pack(fill="x")
    rows.columnconfigure(1, weight=1)
    for row, (key, text) in enumerate((("connected", "伺服器"), ("auto", "自動同步"), ("addon", "遊戲插件"), ("combat", "戰鬥紀錄"),
                                       ("waiting", "傳不上去的角色"), ("files", "遊戲存檔"))):
        ttk.Label(rows, text=text, style="CardKey.TLabel").grid(row=row, column=0, sticky="nw", padx=(0, px(16)), pady=px(4))
        shown[key] = ttk.Label(rows, text="—", style="Small.TLabel" if key == "files" else "Card.TLabel",
                               wraplength=px(560), justify="left")
        shown[key].grid(row=row, column=1, sticky="w", pady=px(4))
    shown["auto"].configure(text="未啟動")

    sharing = card(tab_sync, "分享")
    sharing.pack(fill="x", pady=(px(12), 0))
    # Kept on the server, one choice per token: every character and computer using the same
    # token follows it. Off until the player turns it on; shown as the server holds it.
    shots_var = tk.BooleanVar(value=False)

    def shots_changed() -> None:
        now = save(quiet=True)
        if now is None:
            shots_var.set(not shots_var.get())
            return
        note("處理中…")
        worker.ask("settings", now)                     # the worker uses these settings from now on
        worker.ask("shots", shots_var.get())

    ttk.Checkbutton(sharing, text="上傳遊戲截圖", variable=shots_var, command=shots_changed).pack(anchor="w")
    ttk.Label(sharing, text="讓 AI 語音看得到你的畫面。只上傳勾選之後截的圖，要開著自動同步；用同一個權杖的角色和電腦都跟著這個設定。",
              style="CardMuted.TLabel", wraplength=px(640), justify="left").pack(anchor="w", padx=(px(25), 0), pady=(px(2), 0))
    # how many are on the server, and how many it keeps: also one choice per token, kept on the server
    keep_row = ttk.Frame(sharing, style="Inner.TFrame")
    keep_row.pack(anchor="w", padx=(px(25), 0), pady=(px(10), 0))
    stored_label = ttk.Label(keep_row, text="伺服器上的截圖：—", style="Card.TLabel")
    stored_label.pack(side="left", padx=(0, px(18)))
    ttk.Label(keep_row, text="最多保留", style="Card.TLabel").pack(side="left")
    keep_var = tk.StringVar(value="50")
    ttk.Spinbox(keep_row, from_=1, to=500, increment=10, width=5, textvariable=keep_var).pack(side="left", padx=px(6))
    ttk.Label(keep_row, text="張", style="Card.TLabel").pack(side="left", padx=(0, px(8)))

    def keep_changed() -> None:
        try:
            n = int(keep_var.get())
        except ValueError:
            n = 0
        if not 1 <= n <= 500:
            note("保留張數請填 1 到 500。", False)
            return
        now = save(quiet=True)
        if now is None:
            return
        note("處理中…")
        worker.ask("settings", now)
        worker.ask("keep", n)

    ttk.Button(keep_row, text="套用", command=keep_changed).pack(side="left")
    ttk.Label(sharing, text="超過時，伺服器會刪掉最舊的截圖（你這個權杖所有角色合計）。", style="CardMuted.TLabel").pack(
        anchor="w", padx=(px(25), 0), pady=(px(4), 0))

    # ---- 插件 BETA: the other addons in the game (Questie, Z-Perl …) kept up to date from their GitHub releases
    plugins_head = ttk.Frame(tab_plugins)
    plugins_head.pack(fill="x", pady=(0, px(10)))
    plugins_titles = ttk.Frame(plugins_head)
    plugins_titles.pack(side="left", fill="x", expand=True)
    plugins_summary = ttk.Label(plugins_titles, text="檢查中…", style="Muted.TLabel")
    plugins_summary.pack(anchor="w")
    plugins_progress = ttk.Label(plugins_titles, text="", style="Muted.TLabel")
    plugins_progress.pack(anchor="w")

    def plugins_update(ids: Optional[List[str]] = None) -> None:
        if game_folders(fields["wow"].get().strip()) == []:
            note("找不到遊戲資料夾：到「設定」填好遊戲資料夾。", False)
            return
        plugins_all.configure(state="disabled")
        plugins_check.configure(state="disabled")
        plugins_progress.configure(text="準備中…")
        worker.ask("plugins_update", ids)

    def plugins_ask() -> None:
        plugins_check.configure(text="檢查中…", state="disabled")
        worker.ask("plugins")

    plugins_all = ttk.Button(plugins_head, text="更新全部", style="Accent.TButton", command=lambda: plugins_update(None))
    plugins_all.pack(side="right")
    plugins_check = ttk.Button(plugins_head, text="檢查更新", command=plugins_ask)
    plugins_check.pack(side="right", padx=(0, px(8)))
    # the list scrolls (a computer's addons and the cloud's plan run past the window's foot), as the 冒險 tab does
    plug_scroller = tk.Canvas(tab_plugins, bg=BG, highlightthickness=0, bd=0)
    plug_bar = ttk.Scrollbar(tab_plugins, orient="vertical", command=plug_scroller.yview)
    plug_scroller.configure(yscrollcommand=plug_bar.set)
    plug_scroller.pack(side="left", fill="both", expand=True)
    plugins_list = tk.Frame(plug_scroller, bg=BG)
    plug_window = plug_scroller.create_window((0, 0), window=plugins_list, anchor="nw")

    def plug_fit(_: Any = None) -> None:
        plug_scroller.configure(scrollregion=plug_scroller.bbox("all"))
        if plugins_list.winfo_reqheight() > plug_scroller.winfo_height() + 2:
            if not plug_bar.winfo_ismapped():
                plug_bar.pack(side="right", fill="y", before=plug_scroller)
        elif plug_bar.winfo_ismapped():
            plug_bar.pack_forget()
            plug_scroller.yview_moveto(0)
    plugins_list.bind("<Configure>", plug_fit)
    plug_scroller.bind("<Configure>", lambda e: (plug_scroller.itemconfigure(plug_window, width=e.width), plug_fit()))

    def plug_wheel(event: Any) -> None:
        if plugins_list.winfo_height() > plug_scroller.winfo_height():
            plug_scroller.yview_scroll(int(-event.delta / (120 if sys.platform.startswith("win") else 1)), "units")
    plug_scroller.bind("<Enter>", lambda e: plug_scroller.bind_all("<MouseWheel>", plug_wheel))
    plug_scroller.bind("<Leave>", lambda e: plug_scroller.unbind_all("<MouseWheel>"))
    PILLS = {"ok": ("最新", "#e6f4ea", OK), "behind": ("有新版", "#fff1d6", WARN), "missing": ("未安裝", "#eef0f4", MUTED),
             "problem": ("無法檢查", "#fde2e1", BAD), "unknown": ("—", "#eef0f4", MUTED)}
    plugins_seen: Dict[str, Any] = {"games": None, "at": None, "busy": False, "cloud": None, "cloud_at": None,
                                    "cloud_error": None, "device": None, "default": "self", "asking": False,
                                    "pick": None, "custom": None}

    def plugin_state(a: Dict[str, Any]) -> str:
        if not a["present"]:
            return "missing"
        if a["problem"]:
            return "problem"
        if a["latest"] is None:
            return "unknown"
        return "behind" if a["behind"] else "ok"

    def draw_plugins() -> None:
        for child in plugins_list.winfo_children():
            child.destroy()
        games = plugins_seen["games"]
        busy = plugins_seen["busy"]
        if games is None:
            return
        if not games:
            plugins_summary.configure(text="找不到遊戲的 AddOns 資料夾：到「設定」填好遊戲資料夾。")
            plugins_all.configure(state="disabled")
            return
        late = sum(1 for g in games for a in g["addons"] if plugin_state(a) == "behind")
        at = plugins_seen["at"]
        cloud_at, cloud_error = plugins_seen["cloud_at"], plugins_seen["cloud_error"]
        plugins_summary.configure(text=(f"{late} 個插件有新版" if late else "裝了的插件都是最新") +
                                  (f" · {time.strftime('%H:%M', time.localtime(at))} 問過 GitHub" if at else "") +
                                  (f" · 雲端：{cloud_error}" if cloud_error else
                                   f" · {time.strftime('%H:%M', time.localtime(cloud_at))} 清單已同步到雲端" if cloud_at else ""))
        others_pcs = plugins_elsewhere()
        plugins_all.configure(state="normal" if late and not busy else "disabled")
        draw_plan(busy)
        for g in games:
            box = card(plugins_list, padding=0)
            box.pack(fill="x", pady=(0, px(12)))
            top_ = tk.Frame(box, bg=CARD, padx=px(16), pady=px(10))
            top_.pack(fill="x")
            tk.Label(top_, text=f"{g['flavor'] or g['game']} 的插件", bg=CARD, fg=INK, font=font(11, "bold")).pack(anchor="w")
            tk.Label(top_, text=g["folder"], bg=CARD, fg="#a0a6b2", font=font(8)).pack(anchor="w")
            for a in g["addons"]:
                tk.Frame(box, bg=LINE, height=1).pack(fill="x")
                row_ = tk.Frame(box, bg=CARD, padx=px(16), pady=px(9))
                row_.pack(fill="x")
                row_.columnconfigure(1, weight=1)
                kind = plugin_state(a)
                words, back, ink = PILLS[kind]
                left_ = tk.Frame(row_, bg=CARD)
                left_.grid(row=0, column=0, sticky="w")
                name_ = tk.Frame(left_, bg=CARD)
                name_.pack(anchor="w")
                tk.Label(name_, text=a["name"], bg=CARD, fg=INK, font=font(10, "bold")).pack(side="left")
                tk.Label(name_, text=words, bg=back, fg=ink, font=font(8, "bold"), padx=px(6)).pack(side="left", padx=(px(8), 0))
                tk.Label(left_, text=a["about"], bg=CARD, fg=MUTED, font=font(9)).pack(anchor="w")
                there = [(pc, plugin_on(pc, g["flavor"], a["id"])) for pc in others_pcs]
                if there:
                    mine_ = plugin_shown(a) if a["present"] else None
                    differs = any(v != mine_ for _, v in there)
                    tk.Label(row_, text=("其他電腦（不一樣）：" if differs else "其他電腦：") +
                             " · ".join(f"{pc['device_id']} {v or '沒裝'}" for pc, v in there),
                             bg=CARD, fg=WARN if differs else "#a0a6b2", font=font(8), wraplength=px(640), justify="left").grid(
                        row=1, column=0, columnspan=3, sticky="w")
                newest = addons.release_name(a["latest"]["tag"]) if a["latest"] else None
                have = a["version"] or ("裝了，版本不明" if a["present"] else "沒有")
                if a["partly"]:
                    have += "（不完整）"
                ver = f"目前 {have}" + (f"　→　最新 {newest}" if newest and kind == "behind" else
                                        f"　·　最新 {newest}" if newest else "")
                tk.Label(row_, text=ver, bg=CARD, fg=WARN if kind == "behind" else INK, font=font(9)).grid(
                    row=0, column=1, sticky="e", padx=px(12))
                right_ = tk.Frame(row_, bg=CARD)
                right_.grid(row=0, column=2, sticky="e")
                if kind in ("behind", "missing") and a["latest"]:
                    b_ = ttk.Button(right_, text="更新" if kind == "behind" else "安裝", width=6,
                                    command=lambda i=a["id"]: plugins_update([i]))
                    b_.pack(side="left")
                    if busy:
                        b_.configure(state="disabled")
                if a.get("found"):
                    stop_ = tk.Label(right_, text="不再自動更新", bg=CARD, fg=MUTED, cursor="hand2", font=font(8))
                    stop_.pack(side="left", padx=(px(10), 0))
                    stop_.bind("<Button-1>", lambda _, i=a["id"], n=a["name"]: messagebox.askyesno(
                        "不再自動更新", f"{n} 不再由同步程式更新（插件本身留著）？") and worker.ask("plugins_source", {"forget": i}))
                link_ = tk.Label(right_, text="GitHub ↗", bg=CARD, fg=ACCENT, cursor="hand2", font=font(9))
                link_.pack(side="left", padx=(px(10), 0))
                link_.bind("<Button-1>", lambda _, u=(a["latest"] or {}).get("page") or a["page"]: webbrowser.open(u))
                if a["problem"]:
                    tk.Label(row_, text=a["problem"], bg=CARD, fg=BAD, font=font(8)).grid(row=2, column=0, columnspan=3, sticky="w")
            extra = []
            for pc in others_pcs:
                theirs = next((x for x in pc["games"] if x.get("flavor") == g["flavor"]), None)
                more = [o for o in (theirs or {}).get("others") or [] if o not in g["others"]]
                if more:
                    extra.append(f"{pc['device_id']} 另外有：" + "、".join(more))
            if extra:
                tk.Frame(box, bg=LINE, height=1).pack(fill="x")
                tk.Label(box, text="\n".join(extra) + "（不在這裡管理，要自己裝）", bg=CARD, fg=WARN, font=font(9),
                         wraplength=px(660), justify="left", padx=px(16), pady=px(9)).pack(anchor="w")
            if g["others"]:
                tk.Frame(box, bg=LINE, height=1).pack(fill="x")
                other_row = tk.Frame(box, bg=CARD, padx=px(16), pady=px(9))
                other_row.pack(fill="x")
                ttk.Button(other_row, text="尋找下載來源", command=plugins_discover,
                           state="disabled" if busy or plugins_seen.get("finding") else "normal").pack(side="right", anchor="n")
                tk.Label(other_row, text="其他插件（不在這裡管理）：" + "、".join(g["others"]), bg=CARD, fg=MUTED, font=font(9),
                         wraplength=px(540), justify="left").pack(side="left", anchor="w")
                for r in (plugins_seen.get("found") or {}).get(g["folder"]) or []:
                    if not any(f in g["others"] for f in r["folders"]):
                        continue                                # added since
                    fr = tk.Frame(box, bg=CARD, padx=px(16))
                    fr.pack(fill="x", pady=(0, px(6)))
                    if r["ok"]:
                        tk.Label(fr, text=f"✓ {'、'.join(r['folders'])}：github.com/{r['repo']}（最新 {addons.release_name(r['tag'])}）",
                                 bg=CARD, fg=OK, font=font(9)).pack(side="left")
                        ttk.Button(fr, text="加入自動更新", style="Accent.TButton",
                                   command=lambda e=r["entry"]: worker.ask("plugins_source", {"add": e})).pack(side="right")
                    else:
                        tk.Label(fr, text=f"✕ {'、'.join(r['folders'])}：github.com/{r['repo']} — {r.get('why') or '不能用'}",
                                 bg=CARD, fg=MUTED, font=font(9), wraplength=px(640), justify="left").pack(side="left")
        tk.Label(plugins_list, text="更新時先下載到旁邊的暫存資料夾，確認是這個遊戲版本用的才換上；遊戲開著的話，換好後輸入 /reload。",
                 bg=BG, fg=MUTED, font=font(8), wraplength=px(700), justify="left").pack(anchor="w")

    def draw_plan(busy: bool) -> None:
        """跨電腦同步: which list this computer is to have (the default, its own, another computer's, or all of them
        merged), chosen here or on the website, and asked of the server again with 重新整理; then what it lacks:
        the catalog's addons put in with one click (from GitHub), the others to put in by hand; what it has more stays."""
        me = next((pc for pc in plugins_seen["cloud"] or [] if pc["device_id"] == plugins_seen["device"]), None)
        box = card(plugins_list, padding=0)
        box.pack(fill="x", pady=(0, px(12)))
        top_ = tk.Frame(box, bg=CARD, padx=px(16), pady=px(10))
        top_.pack(fill="x")
        site = fields["url"].get().strip().rstrip("/") + "/?tab=plugins"
        mode_text = lambda f: "合併所有電腦" if f == "merge" else f"跟「{f}」一樣" if f and f != "self" else "用自己的清單"
        default = plugins_seen.get("default") or "self"
        follow, plan = (me.get("follow") or "self", me.get("plan")) if me else ("self", None)
        choice = (me.get("choice") or "default") if me else "default"
        tk.Label(top_, text="跨電腦同步　·　" + mode_text(follow), bg=CARD, fg=INK, font=font(11, "bold")).pack(side="left")
        link_ = tk.Label(top_, text="到網站管理 ↗", bg=CARD, fg=ACCENT, cursor="hand2", font=font(9))
        link_.pack(side="right")
        link_.bind("<Button-1>", lambda _: webbrowser.open(site))
        again_ = ttk.Button(top_, text="重新整理中…" if plugins_seen["asking"] else "重新整理", command=plugins_cloud_ask)
        again_.pack(side="right", padx=(0, px(12)))
        if plugins_seen["asking"]:
            again_.configure(state="disabled")
        at = plugins_seen["cloud_at"]
        tk.Label(box, text=(f"雲端的清單：{time.strftime('%H:%M', time.localtime(at))} 取得" if at else "還沒取得雲端的清單") +
                 (f"　·　{plugins_seen['cloud_error']}" if plugins_seen["cloud_error"] else ""),
                 bg=CARD, fg=BAD if plugins_seen["cloud_error"] else MUTED, font=font(8), padx=px(16)).pack(anchor="w")
        if me is None:
            tk.Label(box, text="雲端還沒有這台的紀錄：按上面的「檢查更新」，這台的插件清單就會送上去。", bg=CARD, fg=MUTED, font=font(9),
                     wraplength=px(640), justify="left", padx=px(16)).pack(anchor="w", pady=(px(4), px(10)))
            return
        # the choice: a list to pick from and 套用 (nothing is saved by picking alone)
        pick_row = tk.Frame(box, bg=CARD, padx=px(16), pady=px(8))
        pick_row.pack(fill="x")
        tk.Label(pick_row, text="這台要用", bg=CARD, fg=INK, font=font(9)).pack(side="left")
        # 預設 and 用自己的清單 are two choices (the default may change later); 預設 named alone unless it is another's list
        values = ["default", "self"] + [pc["device_id"] for pc in plugins_elsewhere()] + ["merge"]
        names = [("預設" if default == "self" else f"預設（{mode_text(default)}）") if v == "default" else mode_text(v)
                 for v in values]
        chosen = tk.StringVar(value=names[values.index(choice)] if choice in values else names[0])
        combo = ttk.Combobox(pick_row, textvariable=chosen, values=names, state="readonly", width=24)
        combo.pack(side="left", padx=(px(8), px(8)))
        apply_ = ttk.Button(pick_row, text="套用", state="disabled",
                            command=lambda: plugins_cloud_ask(values[names.index(chosen.get())]))
        apply_.pack(side="left")
        cancel_ = ttk.Button(pick_row, text="改回目前", command=lambda: (plugins_seen.update(pick=None),
                             chosen.set(names[values.index(choice)] if choice in values else names[0]), picked()))
        # fixed places, in order: a pick's preview, 自訂's panel, then what this computer has now to do (hidden while
        # a pick is previewed); each place stays packed (empty, it takes no room), so nothing is packed "before" a hidden one
        preview_slot = tk.Frame(box, bg=CARD)
        preview_slot.pack(fill="x")
        custom_slot = tk.Frame(box, bg=CARD)
        custom_slot.pack(fill="x")
        preview = tk.Frame(preview_slot, bg="#f6f8fd", padx=px(12), pady=px(8), highlightthickness=1, highlightbackground="#c5d0f4")
        shown = tk.Frame(box, bg=CARD)

        def picked(_: Any = None) -> None:
            """A pick previewed (nothing saved): what it would put in and what would stay, beside the current list."""
            v = values[names.index(chosen.get())]
            new = v != choice
            apply_.configure(state="normal" if new and not plugins_seen["asking"] else "disabled",
                             style="Accent.TButton" if new else "TButton")
            for child in preview.winfo_children():
                child.destroy()
            follow_ = target_of(v)
            if not new or follow_ == target_of(choice):       # the same list in the end: nothing to preview or undo
                cancel_.pack_forget()
                preview.pack_forget()
                shown.pack(fill="x")
                if new:
                    tk.Label(preview, text="用的清單不變；套用後這台" + ("跟著預設，預設改了就跟著改。" if v == "default" else "不再跟著預設改。"),
                             bg="#f6f8fd", fg=MUTED,
                             font=font(9)).pack(anchor="w")
                    preview.pack(fill="x", padx=px(16), pady=(0, px(6)))
                return
            cancel_.pack(side="left", padx=(px(8), 0))
            shown.pack_forget()
            plan_ = plan_preview(me, follow_)
            if plugins_seen.get("custom"):                  # 自訂 open below: the preview kept to a line
                c_ = {"inst": sum(len(g["install"]) for g in (plan_ or {}).get("games") or []),
                      "hand": sum(len(g["manual"]) for g in (plan_ or {}).get("games") or [])}
                tk.Label(preview, text=f"預覽：改成「{chosen.get()}」" + (f"　·　自動 {c_['inst']}・手動 {c_['hand']}" if plan_ else "　·　不同步") +
                         "（按套用才會存）", bg="#f6f8fd", fg=ACCENT, font=font(9)).pack(anchor="w")
                preview.pack(fill="x", padx=px(16), pady=(0, px(6)))
                return
            tk.Label(preview, text=f"預覽：改成「{chosen.get()}」之後（按套用才會存）", bg="#f6f8fd", fg=ACCENT,
                     font=font(9, "bold")).pack(anchor="w")
            if plan_ is None:
                tk.Label(preview, text="照自己裝的，不跟別台同步；不會裝也不會刪任何插件。", bg="#f6f8fd", fg=MUTED, font=font(9)).pack(anchor="w")
            else:
                plan_rows(preview, plan_, "#f6f8fd")
            preview.pack(fill="x", padx=px(16), pady=(0, px(8)))
        def chose(_: Any = None) -> None:
            plugins_seen["pick"] = values[names.index(chosen.get())]
            if plugins_seen.get("custom"):                  # 自訂 open: it follows the new pick (or closes for 自己的)
                plugins_seen["custom"] = None
                if target_of(plugins_seen["pick"]) != "self":
                    open_custom()
                    return
                draw_plugins()
                return
            picked()
        combo.bind("<<ComboboxSelected>>", chose)

        # 自訂: against the list picked (or the one in use), tick what to put in and what to take out. Only here is
        # anything ever taken out (moved aside, to be put back); 套用 and 照雲端設定安裝 only ever add.
        def target_of(v: str) -> str:
            f = default if v == "default" else v
            return "self" if f == me["device_id"] else f

        def open_custom() -> None:
            t = target_of(values[names.index(chosen.get())])
            if t == "self":
                messagebox.showinfo("自訂", "先在「這台要用」選一台電腦或「合併所有電腦」，自訂才知道要和哪份清單比。")
                return
            plan_ = plan_preview(me, t) or {"games": []}
            plugins_seen["custom"] = {"target": t,
                                      "add": {(g["flavor"], a["id"]) for g in plan_["games"] for a in g["install"]},
                                      "drop": set()}
            draw_plugins()
        custom_ = ttk.Button(pick_row, text="自訂…", command=open_custom)
        custom_.pack(side="right")
        shown.pack(fill="x")
        if plugins_seen.get("pick") in values and plugins_seen["pick"] != choice:      # a pick still being looked at
            chosen.set(names[values.index(plugins_seen["pick"])])
            picked()
        if plugins_seen.get("custom"):
            draw_custom(custom_slot, me, busy)
        if not plan:
            tk.Label(shown, text="照自己裝的，不跟別台同步。", bg=CARD, fg=MUTED, font=font(9), padx=px(16)).pack(anchor="w", pady=(0, px(10)))
            return
        holder = tk.Frame(shown, bg=CARD, padx=px(16))
        holder.pack(fill="x")
        ids = plan_rows(holder, plan, CARD)
        if ids:
            row_ = tk.Frame(shown, bg=CARD, padx=px(16), pady=px(6))
            row_.pack(fill="x")
            b_ = ttk.Button(row_, text="照雲端設定安裝", style="Accent.TButton", command=lambda: plugins_update(list(ids)))
            b_.pack(side="left")
            if busy:
                b_.configure(state="disabled")
        tk.Frame(shown, bg=CARD, height=px(6)).pack(fill="x")

    def draw_custom(box: Any, me: Dict[str, Any], busy: bool) -> None:
        """自訂's panel: per game, what the list has and this computer not (ticked to put in; those without a GitHub
        release only named) and what this computer has more (ticked to take out; none ticked at first)."""
        cu = plugins_seen["custom"]
        plan_ = plan_preview(me, cu["target"]) or {"games": []}
        by_name = {e["name"]: e["id"] for e in addons.CATALOG}
        panel = tk.Frame(box, bg=CARD, padx=px(12), pady=px(10), highlightthickness=1, highlightbackground=WARN)
        panel.pack(fill="x", padx=px(16), pady=(0, px(10)))
        target_name = "合併所有電腦" if cu["target"] == "merge" else f"「{cu['target']}」"
        tk.Label(panel, text=f"自訂：和{target_name}比，勾要做的", bg=CARD, fg=INK, font=font(10, "bold")).pack(anchor="w")
        tk.Label(panel, text="沒勾的不會動。刪除的插件會移到備份資料夾，可以搬回來還原。", bg=CARD, fg=MUTED, font=font(8)).pack(anchor="w")
        run_: Any = None

        def counts() -> None:
            n, m = len(cu["add"]), len(cu["drop"])
            if run_ is None:
                return
            run_.configure(text=f"執行（新增 {n}・刪除 {m}）", state="normal" if (n or m) and not busy else "disabled")

        def tick(group: str, key: Any, var: Any) -> None:
            (cu[group].add if var.get() else cu[group].discard)(key)
            counts()
        anything = False
        for g in plan_["games"]:
            fl = g["flavor"]
            if len(plan_["games"]) > 1 and fl:
                tk.Label(panel, text=fl, bg=CARD, fg=MUTED, font=font(8, "bold")).pack(anchor="w", pady=(px(6), 0))
            if g["install"] or g["manual"]:
                anything = True
                tk.Label(panel, text="預計新增", bg=CARD, fg=OK, font=font(9, "bold")).pack(anchor="w", pady=(px(6), 0))
                row_ = tk.Frame(panel, bg=CARD)
                row_.pack(fill="x")
                for a in g["install"]:
                    var = tk.BooleanVar(value=(fl, a["id"]) in cu["add"])
                    ttk.Checkbutton(row_, text=a["name"], variable=var, style="Plain.TCheckbutton",
                                    command=lambda k=(fl, a["id"]), v=var: tick("add", k, v)).pack(side="left", padx=(0, px(12)))
                if g["manual"]:
                    tk.Label(panel, text="要自己裝（沒有下載來源）：" + "、".join(g["manual"]), bg=CARD, fg=WARN, font=font(9),
                             wraplength=px(560), justify="left").pack(anchor="w")
            if g["extra"]:
                anything = True
                tk.Label(panel, text="預計刪除（這台多的）", bg=CARD, fg=BAD, font=font(9, "bold")).pack(anchor="w", pady=(px(6), 0))
                row_ = tk.Frame(panel, bg=CARD)
                row_.pack(fill="x")
                for i, name in enumerate(g["extra"]):
                    key = (fl, by_name.get(name, name))
                    var = tk.BooleanVar(value=key in cu["drop"])
                    ttk.Checkbutton(row_, text=name, variable=var, style="Drop.TCheckbutton",
                                    command=lambda k=key, v=var: tick("drop", k, v)).grid(row=i // 4, column=i % 4, sticky="w", padx=(0, px(12)))
        if not anything:
            tk.Label(panel, text="和這份清單一樣，沒有要新增或刪除的。", bg=CARD, fg=OK, font=font(9)).pack(anchor="w", pady=(px(6), 0))
        acts = tk.Frame(panel, bg=CARD)
        acts.pack(fill="x", pady=(px(10), 0))
        run_ = ttk.Button(acts, text="", style="Accent.TButton")

        def run() -> None:
            names_ = {e["id"]: e["name"] for e in addons.CATALOG}
            add = sorted(cu["add"], key=str)
            drop = sorted(cu["drop"], key=str)
            lines = []
            if add:
                lines.append("新增：" + "、".join(names_.get(i, i) for _, i in add))
            if drop:
                lines.append("刪除（移到備份資料夾）：" + "、".join(names_.get(n, n) for _, n in drop))
            if not messagebox.askyesno("確定要這樣改嗎？", "\n".join(lines)):
                return
            todo: Dict[str, Dict[str, List[str]]] = {"install": {}, "remove": {}}
            for fl, i in add:
                todo["install"].setdefault(fl, []).append(i)
            for fl, n in drop:
                todo["remove"].setdefault(fl, []).append(n)
            plugins_seen["custom"] = None
            plugins_seen["busy"] = True
            draw_plugins()
            worker.ask("plugins_custom", todo)
        run_.configure(command=run)
        ttk.Button(acts, text="關閉", command=lambda: (plugins_seen.update(custom=None), draw_plugins())).pack(side="right")
        run_.pack(side="right", padx=(0, px(8)))                # 執行 on the left of 關閉
        counts()

    def plan_rows(parent: Any, plan: Dict[str, Any], bg: str) -> List[str]:
        """A plan as three short rows a game (自動裝 / 手動裝 / 保留) and the key under them. -> the ids to put in."""
        if plan.get("in_step"):
            tk.Label(parent, text="✓ 已經一致", bg=bg, fg=OK, font=font(9, "bold")).pack(anchor="w", pady=(0, px(4)))
        ids: List[str] = []
        for g in plan.get("games") or []:
            rows = []
            if g["install"]:
                ids += [a["id"] for a in g["install"] if a["id"] not in ids]
                rows.append(("自動裝", "、".join(a["name"] for a in g["install"]), OK))
            if g["manual"]:
                rows.append(("手動裝", "、".join(g["manual"]), WARN))
            if g["extra"]:
                rows.append(("保留", "、".join(g["extra"]), MUTED))
            if len(plan["games"]) > 1 and g.get("flavor"):
                tk.Label(parent, text=g["flavor"], bg=bg, fg=MUTED, font=font(8, "bold")).pack(anchor="w")
            for label, text, ink in rows:
                line_ = tk.Frame(parent, bg=bg)
                line_.pack(fill="x", pady=(0, px(4)))
                tk.Label(line_, text=label, bg=bg, fg=ink, font=font(9, "bold"), width=6, anchor="w").pack(side="left", anchor="n")
                tk.Label(line_, text=text, bg=bg, fg=INK if ink != MUTED else MUTED, font=font(9), wraplength=px(540),
                         justify="left").pack(side="left", anchor="w")
        for f in plan.get("skipped") or []:
            tk.Label(parent, text=f"{f}：對方沒有，不變", bg=bg, fg=MUTED, font=font(8)).pack(anchor="w")
        tk.Label(parent, text="自動裝：同步程式從 GitHub 裝　手動裝：要自己裝　保留：這台多的，不會刪", bg=bg, fg="#a0a6b2",
                 font=font(8)).pack(anchor="w", pady=(px(2), 0))
        return ids

    def plan_preview(me: Dict[str, Any], follow: str) -> Optional[Dict[str, Any]]:
        """What this computer would lack of a list not chosen yet, worked out as the server does (plugins.plan_for)."""
        if follow == "self":
            return None
        devices = plugins_seen["cloud"] or []
        sources = devices if follow == "merge" else [pc for pc in devices if pc["device_id"] == follow]
        if not sources:
            return None
        names = {e["id"]: e["name"] for e in addons.CATALOG}
        for pc in devices:                                  # found on GitHub by some computer of this player
            for x in pc.get("games") or []:
                for a in x.get("addons") or []:
                    if a.get("repo") and a.get("id") == addons.found_id(a["repo"]):
                        names.setdefault(a["id"], a["name"])
        games, skipped = [], []
        for g in me["games"]:
            theirs = [x for pc in sources for x in pc["games"] if x.get("flavor") == g.get("flavor")]
            if not theirs:
                skipped.append(g.get("flavor") or "這個遊戲")
                continue
            want_ids = {a["id"] for x in theirs for a in x.get("addons") or [] if a.get("id") in names}
            want_others = {o for x in theirs for o in x.get("others") or []} - {"AdventureCollector"}
            have_ids = {a["id"] for a in g.get("addons") or []}
            have_others = set(g.get("others") or []) - {"AdventureCollector"}
            games.append({"flavor": g.get("flavor"),
                          "install": [{"id": i, "name": names[i]} for i in names if i in want_ids - have_ids],
                          "manual": sorted(want_others - have_others),
                          "extra": [names[i] for i in names if i in have_ids - want_ids] + sorted(have_others - want_others)})
        return {"follow": follow, "games": games, "skipped": skipped,
                "in_step": all(not g["install"] and not g["manual"] for g in games)}

    def plugins_discover() -> None:
        plugins_seen["finding"] = True
        plugins_summary.configure(text="尋找下載來源中…")
        draw_plugins()
        worker.ask("plugins_discover", None)

    def plugins_cloud_ask(follow: Optional[str] = None) -> None:
        """重新整理 (the other computers and the default as the server holds them now), or 套用 a choice of list."""
        plugins_seen["asking"] = True
        if follow:
            plugins_seen["pick"] = None
        draw_plugins()
        worker.ask("plugins_cloud", follow)

    def plugin_shown(a: Dict[str, Any]) -> str:
        """An installed addon's version as compared between computers: the release put in, else its .toc's."""
        return addons.release_name(a["tag"]) if a.get("tag") else (a.get("version") or "版本不明")

    def plugins_elsewhere() -> List[Dict[str, Any]]:
        """The other computers with the same token, as the server holds them."""
        return [pc for pc in plugins_seen["cloud"] or [] if pc["device_id"] != plugins_seen["device"]]

    def plugin_on(pc: Dict[str, Any], flavor: Optional[str], addon_id: str) -> Optional[str]:
        theirs = next((x for x in pc["games"] if x.get("flavor") == flavor), None)
        got = next((a for a in (theirs or {}).get("addons") or [] if a["id"] == addon_id), None)
        return plugin_shown(got) if got else None

    def plugins_came(r: Dict[str, Any]) -> None:
        if "plugins_cloud" in r:
            plugins_seen.update(cloud=r["plugins_cloud"], cloud_at=r["plugins_cloud_at"], cloud_error=None,
                                device=r["plugins_device"], default=r.get("plugins_default") or "self", asking=False)
        if "plugins_found" in r:
            plugins_seen.update(found=r["plugins_found"], finding=False)
        if "plugins_cloud_error" in r:
            plugins_seen.update(cloud_error=r["plugins_cloud_error"], asking=False)
        if "plugins" in r:
            plugins_seen["games"] = r["plugins"]
            if r.get("plugins_at"):
                plugins_seen["at"] = r["plugins_at"]
            plugins_check.configure(text="檢查更新", state="normal")
        if "plugins_error" in r:
            plugins_check.configure(text="檢查更新", state="normal")
            plugins_summary.configure(text=f"檢查失敗：{r['plugins_error']}")
        if "plugins_progress" in r:
            plugins_seen["busy"] = r["plugins_progress"] is not None
            plugins_progress.configure(text=r["plugins_progress"] or "")
            plugins_check.configure(state="disabled" if plugins_seen["busy"] else "normal")
        draw_plugins()

    # ---- 設定: the server, the token, the game
    fields = {"url": tk.StringVar(value=cfg.url), "token": tk.StringVar(value=cfg.api_token),
              "wow": tk.StringVar(value=cfg.wow_path), "device": tk.StringVar(value=cfg.device_id)}
    connection = card(tab_setup, "連線")
    connection.pack(fill="x")
    form = ttk.Frame(connection, style="Inner.TFrame")
    form.pack(fill="x")
    form.columnconfigure(1, weight=1)
    labels = (("url", "伺服器網址"), ("token", "權杖（這台電腦的角色都用它）"), ("wow", "遊戲資料夾（留空自動尋找）"),
              ("device", "這台電腦的名稱"))
    entries: Dict[str, Any] = {}
    for row, (key, text) in enumerate(labels):
        ttk.Label(form, text=text, style="FormKey.TLabel").grid(row=row, column=0, sticky="w", pady=px(5), padx=(0, px(14)))
        entries[key] = ttk.Entry(form, textvariable=fields[key], show="•" if key == "token" else "")
        entries[key].grid(row=row, column=1, sticky="ew", pady=px(5))

    def reveal() -> None:
        hidden = entries["token"].cget("show") != ""
        entries["token"].configure(show="" if hidden else "•")
        show_button.configure(text="隱藏" if hidden else "顯示")

    def browse() -> None:
        chosen = filedialog.askdirectory(title="選擇裡面有 _forever_ 的遊戲資料夾")
        if chosen:
            fields["wow"].set(chosen)

    show_button = ttk.Button(form, text="顯示", width=6, command=reveal)
    show_button.grid(row=1, column=2, padx=(px(8), 0))
    ttk.Button(form, text="選擇…", width=6, command=browse).grid(row=2, column=2, padx=(px(8), 0))
    setup_actions = ttk.Frame(connection, style="Inner.TFrame")
    setup_actions.pack(fill="x", pady=(px(12), 0))

    # features still being tried, each off until turned on here (kept in window.json, per computer)
    beta_card = card(tab_setup, "實驗功能")
    beta_var = tk.BooleanVar(value=bool(remembered(path).get("plugins_beta", False)))

    def beta_changed(first: bool = False) -> None:
        on = bool(beta_var.get())
        if not first:
            remember(path, plugins_beta=on)
        worker.plugins_on = on
        if on:
            tabs.add(tab_plugins)                       # back where it was, before 設定
            if not first:
                worker.ask("plugins")
                tabs.select(tab_plugins)
        else:
            tabs.hide(tab_plugins)

    beta_row = ttk.Frame(beta_card, style="Inner.TFrame")
    beta_row.pack(anchor="w")
    ttk.Checkbutton(beta_row, text="插件管理", variable=beta_var, command=beta_changed).pack(side="left")
    tk.Label(beta_row, text="BETA", bg="#fff1d6", fg=WARN, font=font(8, "bold"), padx=px(6)).pack(side="left", padx=(px(6), 0))
    ttk.Label(beta_card, text="多一個「插件 BETA」分頁：列出 Questie、Z-Perl 等插件裝的版本和 GitHub 上的最新版，可以一鍵更新全部；"
              "在網站的設定頁可以讓這台跟另一台電腦（或所有電腦合併）的插件一樣。",
              style="CardMuted.TLabel", wraplength=px(640), justify="left").pack(anchor="w", padx=(px(25), 0), pady=(px(2), 0))
    beta_changed(first=True)

    # one row per character found in the game's saved data, each with a token of its own
    people_card = card(tab_setup, "個別角色的權杖")
    people_card.pack(fill="x", pady=(px(12), 0))
    beta_card.pack(fill="x", pady=(px(12), 0))
    ttk.Label(people_card, text="通常不用填；只有某個角色要用另一個人的權杖時才填。", style="CardMuted.TLabel").pack(anchor="w", pady=(0, px(6)))
    people = ttk.Frame(people_card, style="Inner.TFrame")
    people.pack(fill="x")
    people.columnconfigure(1, weight=1)
    own: Dict[str, Any] = {cid: tk.StringVar(value=token) for cid, token in cfg.tokens.items()}

    def list_people(found: List[Dict[str, Any]]) -> None:
        for child in people.winfo_children():
            child.destroy()
        known = {c["id"] for c in found}
        rows = found + [{"id": cid, "name": cid} for cid in own if cid not in known and own[cid].get().strip()]
        if not rows:
            ttk.Label(people, text="還沒有找到角色：安裝插件、進遊戲按一次「存檔」之後，到「角色」分頁按「重新整理」。",
                      style="CardMuted.TLabel").grid(row=0, column=0, sticky="w")
        for row, c in enumerate(rows):
            own.setdefault(c["id"], tk.StringVar())
            about = " ".join(str(x) for x in (c.get("level") and f"{c['level']} 級", CLASSES.get(c.get("class"), c.get("class"))) if x)
            ttk.Label(people, text=f"{c['name']}" + (f"（{about}）" if about else ""), style="Card.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, px(12)), pady=px(2))
            ttk.Entry(people, textvariable=own[c["id"]], show="•").grid(row=row, column=1, sticky="ew", pady=px(2))

    def current() -> Config:
        return Config(tokens={cid: v.get().strip() for cid, v in own.items() if v.get().strip()},
                      url=fields["url"].get().strip().rstrip("/"), api_token=fields["token"].get().strip(),
                      timeout=cfg.timeout, device_id=fields["device"].get().strip() or "pc", wow_path=fields["wow"].get().strip(),
                      sync_interval=cfg.sync_interval, batch_size=cfg.batch_size, db_path=cfg.db_path, log_level=cfg.log_level)

    def note(text: str, ok: Optional[bool] = None) -> None:
        message.configure(text=text, foreground=OK if ok else BAD if ok is False else MUTED)

    # a button whose work fails would otherwise do nothing at all where it is seen: Tk drops the
    # error. Say it, and what usually causes it (the program's file replaced while it runs).
    def failed(kind: Any, error: BaseException, tb: Any) -> None:
        log.error("a button failed", exc_info=(kind, error, tb))
        note(f"這個動作出錯了（{error}）。如果剛換過新版程式，請關掉這個視窗重新開啟。", False)

    root.report_callback_exception = failed

    def save(quiet: bool = False) -> Optional[Config]:
        now = current()
        if not now.url.startswith(("http://", "https://")):
            note("伺服器網址要以 http:// 或 https:// 開頭。", False)
            return None
        if not now.api_token and not now.tokens:
            note("請填入權杖。", False)
            return None
        save_config(path, now)
        if not quiet:
            note(f"設定已儲存到 {path}", True)
        return now

    def send(what: str) -> bool:
        now = save(quiet=True)
        if now is not None:
            note("處理中…")
            worker.ask(what, now)
        return now is not None

    def addon() -> None:
        try:
            note("插件已安裝到：" + "、".join(str(p) for p in install_addon(fields["wow"].get().strip())), True)
            worker.ask("update", current())
        except (OSError, RuntimeError) as e:
            note(f"插件安裝失敗：{e}", False)

    ttk.Button(setup_actions, text="儲存設定", style="Accent.TButton", command=save).pack(side="left", padx=(0, px(8)))
    ttk.Button(setup_actions, text="測試連線", command=lambda: send("test")).pack(side="left", padx=(0, px(8)))
    ttk.Button(setup_actions, text="安裝插件到遊戲", command=addon).pack(side="left")
    ttk.Button(sync_actions, text="立即同步", style="Accent.TButton", command=lambda: send("sync")).pack(side="left")

    # ---- 紀錄
    log_card = card(tab_log, padding=4)
    log_card.pack(fill="both", expand=True)
    box = tk.Text(log_card, height=8, wrap="word", state="disabled", bg=CARD, fg=INK, relief="flat", bd=0,
                  font=font(10), padx=px(12), pady=px(10), spacing1=px(2), spacing3=px(2),
                  highlightthickness=0)
    box.tag_configure("time", foreground=MUTED, font=("Consolas" if sys.platform.startswith("win") else "Menlo", 9))
    log_scroll = ttk.Scrollbar(log_card, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=log_scroll.set)
    log_scroll.pack(side="right", fill="y")
    box.pack(side="left", fill="both", expand=True)

    def write(line: str) -> None:
        box.configure(state="normal")
        box.insert("end", time.strftime("%H:%M:%S  "), "time")
        box.insert("end", line + "\n")
        box.delete("1.0", "end-300l")
        box.see("end")
        box.configure(state="disabled")

    last_addons: List[Dict[str, Any]] = []

    def poll() -> None:
        try:
            while True:
                what = calls.get_nowait()
                if what == "show":
                    bring_back()
                elif what == "quit":
                    close()
                    return
        except queues.Empty:
            pass
        try:
            while True:
                r = worker.reports.get_nowait()
                if "log" in r:
                    write(r["log"])
                if "message" in r:
                    note(r["message"], r.get("ok"))
                    write(r["message"])
                if "characters" in r:
                    list_people(r["characters"])
                    draw_cards(local=r["characters"])
                if "cloud" in r:
                    draw_cards(cloud=r["cloud"])
                if "characters" in r or "cloud" in r:
                    draw_feed()                         # the 冒險 tab shows the characters the cards do
                if "feed" in r:
                    feed_came(r["feed"], r.get("feed_error"))
                if "notices" in r:
                    notices_came(r["notices"])
                if any(k in r for k in ("plugins", "plugins_error", "plugins_progress", "plugins_cloud", "plugins_cloud_error", "plugins_found")):
                    plugins_came(r)
                if "update" in r:
                    offer(r["update"])
                if "addon" in r:
                    offer_addon(r["addon"])
                if "checked" in r:
                    update_button.configure(text="檢查更新", state="normal")
                    found = r["checked"]
                    if found is not None:
                        said = []
                        if found["addon"]:
                            said.append(f"插件 {found['addon']['installed']} → {found['addon']['version']}，更新中")
                            get_addon()
                        if found["program"]:
                            said.append(f"程式 {__version__} → {found['program']['version']}，" +
                                        ("下載中，好了會自己開新版" if update.can_fetch(found["program"]) else "用瀏覽器下載"))
                            get_update()
                        if not said:
                            have = sorted({a["version"] or "版本不明" for a in last_addons})
                            said.append(f"都已是最新：程式 {__version__}" + (f"、插件 {'、'.join(have)}" if have else "（遊戲裡還沒有插件）"))
                        note("；".join(said) + "。", True)
                        write("；".join(said))
                if r.get("addon_failed"):
                    addon_button.configure(text="再試一次", state="normal")
                if "addons" in r:
                    last_addons[:] = r["addons"]
                    shown["addon"].configure(text="、".join(sorted({a["version"] or "版本不明" for a in r["addons"]}))
                                             if r["addons"] else "還沒安裝（到「設定」分頁按「安裝插件到遊戲」）")
                if "fetching" in r:
                    got, size = r["fetching"]
                    bar_button.configure(text=f"下載中… {got * 100 // size}%" if size else f"下載中… {got / 1048576:.0f} MB")
                if r.get("fetch_failed"):
                    bar_button.configure(text="再試一次", state="normal")
                if "fetched" in r:
                    opened(r["fetched"])
                if "waiting" in r:
                    shown["waiting"].configure(text=(r["waiting"] + "：沒有可用的權杖，資料先留在這台電腦") if r["waiting"] else "沒有")
                if "shots" in r:
                    shots_var.set(bool(r["shots"]))
                if r.get("shots_info"):
                    info = r["shots_info"]
                    if "screenshots_stored" in info:            # a server from before these two existed says neither
                        stored_label.configure(text=f"伺服器上的截圖：{info['screenshots_stored']} 張")
                    try:
                        typing = root.focus_get() is not None and root.focus_get().winfo_class() == "TSpinbox"
                    except (KeyError, tk.TclError):
                        typing = False
                    if "keep_screenshots" in info and not typing:      # never while the player is typing a number
                        keep_var.set(str(info["keep_screenshots"]))
                if "connected" in r:
                    shown["connected"].configure(text="連線正常" if r["connected"] else "連不上或權杖不對",
                                                 foreground=OK if r["connected"] else BAD)
                if "synced_at" in r or "checked_at" in r:
                    shown["synced"].configure(text=time.strftime("%H:%M", time.localtime(r.get("synced_at") or r["checked_at"])))
                    shown["synced_sub"].configure(text="有上傳新資料" if "synced_at" in r else "沒有新資料")
                if "counts" in r:
                    c = r["counts"]
                    shown["pending"].configure(text=f"{c.get('pending', 0):,}")
                    shown["pending_sub"].configure(text=f"筆事件 · {c.get('pending_snapshots', 0)} 份快照")
                    shown["uploaded"].configure(text=f"{c.get('uploaded', 0):,}")
                    shown["uploaded_sub"].configure(text="筆事件")
                    shown["rejected"].configure(text=f"{c.get('rejected', 0):,}", foreground=BAD if c.get("rejected") else INK)
                    shown["rejected_sub"].configure(text="筆事件")
                    shown["files"].configure(text="\n".join(short_save_path(f) for f in r["files"]) if r["files"] else "找不到：請先安裝插件，進遊戲後按一次「存檔」")
                    combat = r.get("combat")
                    if combat is not None:
                        show_combat(combat)
                    show_auto(bool(r["auto"]))
        except queues.Empty:
            pass
        root.after(300, poll)

    def close() -> None:
        worker.ask("quit")
        by_clock.stop()
        instance.release()
        root.destroy()

    def to_tray() -> None:
        if not by_clock.ok:
            close()
            return
        # the first time ever, said in a window of its own, so closing is not taken for quitting
        first = not remembered(path).get("tray_told")
        if first:
            remember(path, tray_told=True)
            messagebox.showinfo("AdventureSync 會縮小到系統匣",
                                "關閉視窗後，AdventureSync 會縮小到系統匣（右下角時鐘旁的圖示），同步會繼續進行。\n\n"
                                "點一下圖示可以叫回視窗；要完全結束，請在圖示上按右鍵選「結束」。\n\n"
                                "這個提示只會出現這一次。", parent=root)
        root.withdraw()
        by_clock.hidden(tell=not first)

    def bring_back() -> None:
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)                # in front of the game or whatever is open, then as usual
        root.after(300, lambda: root.attributes("-topmost", False))
        root.focus_force()
        adv_opened()                                    # back on the 冒險 tab: its new notices are seen now

    root.protocol("WM_DELETE_WINDOW", to_tray)
    worker.start()
    list_people([])
    worker.ask("chars", cfg)
    worker.ask("update", cfg)
    if cfg.url and (cfg.api_token or cfg.tokens):       # settings from last time: show where things stand
        worker.ask("test", cfg)
        if remembered(path).get("auto"):                # it was syncing when last closed: carry on
            worker.ask("resume", cfg)
    else:
        tabs.select(tab_setup)                          # nothing set up yet: start where that is done
    root.after(300, poll)
    hook = getattr(main, "_started", None)              # lets a test drive the window
    if hook:
        hook(root, fields, worker, {"save": save, "send": send, "shown": shown, "message": message, "own": own,
                                    "people": people, "bar": bar, "bar_text": bar_text, "bar_button": bar_button,
                                    "addon_bar": addon_bar, "addon_text": addon_text, "addon_button": addon_button,
                                    "tabs": tabs, "cards": grid})
    root.mainloop()
    return 0
