"""UI 設定備份 in the cloud: this computer's newest few backups sent to the server, and other computers' fetched back
to put back here.

Each local backup (uibackup.py) is sent once, under this computer's name (device_id) and its game folder (_forever_);
the server keeps the newest KEEP of each computer and game. What is sent is a copy with the lines of Config.wtf
that name the Battle.net account left out (SET accountName …), and the manifest's local path left out; a restore
from the cloud keeps those lines as this computer has them.

What was sent is remembered in ~/.adventuresync/ui-cloud.json ({"sent": {id: when}, "daily": {game: day}}), so a
backup is not sent twice. A fetched backup is kept under ui-backups/~cloud/<id>/backup.zip: inside the folder a
restore may read from, and too deep for the list of this computer's own backups.
"""
import hashlib
import io
import json
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import uibackup

KEEP = 3                                       # per computer and game, as the server keeps them
STATE = "ui-cloud.json"
CLOUD = "~cloud"
PRIVATE = re.compile(rb"^\s*SET\s+(accountName|accountList|lastAccountName|lastSelectedAccount)\b.*$\n?", re.I | re.M)


def _state(home: Path) -> Dict[str, Any]:
    try:
        got = json.loads((Path(home) / STATE).read_text("utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(home: Path, state: Dict[str, Any]) -> None:
    p = Path(home) / STATE
    tmp = p.with_suffix(".part")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(p)


def device_name(device_id: str) -> str:
    """The computer's name as the server takes it (letters, digits, spaces, . # ( ) - _; at most 60)."""
    return (re.sub(r"[^\w .#()\-]+", "_", device_id or "").strip()[:60]) or "device"


def backup_id(device: str, b: Dict[str, Any]) -> str:
    """One id per local backup, the same every time it is asked for."""
    h = hashlib.sha1(f"{device}\0{b['key']}\0{Path(b['path']).name}".encode("utf-8")).hexdigest()
    return "u" + h[:31]


def is_config(rel: str) -> bool:
    return rel.lower() == "config.wtf"


def shared_copy(path: str) -> bytes:
    """A backup as it is sent: Config.wtf without the account's lines, the manifest without this computer's path."""
    out = io.BytesIO()
    with zipfile.ZipFile(path) as z, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as w:
        m = json.loads(z.read(uibackup.MANIFEST).decode("utf-8"))
        for i in z.infolist():
            if i.filename == uibackup.MANIFEST or i.is_dir():
                continue
            data = z.read(i)
            if is_config(i.filename[4:]):
                data = PRIVATE.sub(b"", data)
                if isinstance(m.get("index"), dict) and i.filename[4:] in m["index"]:
                    m["index"][i.filename[4:]] = [len(data), hashlib.sha1(data).hexdigest()[:16]]
            w.writestr(i.filename, data)
        m.pop("game", None)
        w.writestr(uibackup.MANIFEST, json.dumps(m, ensure_ascii=False, indent=1))
    return out.getvalue()


def keep_private(new: bytes, old: Optional[bytes]) -> bytes:
    """Config.wtf put back from the cloud, with the account's lines this computer had."""
    if not old:
        return new
    mine = [m.group(0) if m.group(0).endswith(b"\n") else m.group(0) + b"\n" for m in PRIVATE.finditer(old)]
    body = PRIVATE.sub(b"", new)
    if mine and body and not body.endswith(b"\n"):
        body += b"\n"
    return body + b"".join(mine)


def send_new(uploader: Any, home: Path, keys: Optional[List[str]] = None) -> Dict[str, Any]:
    """Send this computer's newest KEEP backups of each game that were not sent yet, oldest of them first.
    -> {"sent": how many, "problems": [...]}. Raises RuntimeError when the server cannot take any (not updated)."""
    device = device_name(uploader.cfg.device_id)
    state = _state(home)
    sent = state.setdefault("sent", {})
    held = uibackup.backups(home)
    count, problems = 0, []
    for key in sorted({b["key"] for b in held} if keys is None else set(keys)):
        for b in reversed([b for b in held if b["key"] == key][:KEEP]):
            bid = backup_id(device, b)
            if bid in sent:
                continue
            try:
                uploader.ui_backup_put(bid, key, shared_copy(b["path"]))
            except RuntimeError as e:
                if "不支援" in str(e):
                    raise
                problems.append(str(e))
                continue
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
                problems.append(f"{Path(b['path']).name}：{e}")
                continue
            sent[bid] = int(time.time())
            count += 1
            _save(home, state)
    return {"sent": count, "problems": problems}


def _epoch(taken: Any) -> float:
    if isinstance(taken, (int, float)):
        return float(taken)
    try:
        return time.mktime(time.strptime(str(taken), "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except ValueError:
        return 0.0


def listed(uploader: Any) -> List[Dict[str, Any]]:
    """Every computer's backups in the cloud, as uibackup.backups() gives a local one (no path: fetch() makes
    one), with "id", "device" and "mine" (made on this computer); newest first."""
    me = device_name(uploader.cfg.device_id)
    out = []
    for c in uploader.ui_backups_cloud():
        m = c.get("manifest") if isinstance(c.get("manifest"), dict) else {}
        index, macros = m.get("index"), m.get("macros")
        if not isinstance(index, dict):
            index = {}
        if not isinstance(macros, dict):
            macros = {}
        reason = m.get("reason") or "manual"
        out.append({"id": c.get("id"), "device": c.get("device") or "?", "mine": c.get("device") == me,
                    "path": None, "key": c.get("game") or "", "made_at": m.get("made_at") or _epoch(c.get("taken_at")),
                    "reason": reason, "words": uibackup.REASONS.get(reason, reason), "note": m.get("note") or "",
                    "files": m.get("files") or len(index), "size": c.get("size") or 0, "manual": reason == "manual",
                    "digest": m.get("digest"), "game": None, "index": index,
                    "summary": uibackup.summary(index, macros)})
    return sorted(out, key=lambda b: b["made_at"], reverse=True)


def fetch(uploader: Any, home: Path, bid: str) -> str:
    """A cloud backup fetched to this computer (the ones fetched before removed). -> its path, for uibackup.restore."""
    if not re.match(r"^[A-Za-z0-9_-]{6,80}$", bid or ""):
        raise RuntimeError("不對的備份")
    data = uploader.ui_backup_get(bid)
    try:
        zipfile.ZipFile(io.BytesIO(data)).read(uibackup.MANIFEST)
    except (zipfile.BadZipFile, KeyError):
        raise RuntimeError("雲端的這份備份壞了")
    root = Path(home) / uibackup.FOLDER / CLOUD
    shutil.rmtree(root, ignore_errors=True)
    dest = root / bid / "backup.zip"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(data)
    return str(dest)


def daily_due(home: Path, key: str, today: Optional[str] = None) -> bool:
    return _state(home).get("daily", {}).get(key) != (today or time.strftime("%Y-%m-%d"))


def daily_done(home: Path, key: str, today: Optional[str] = None) -> None:
    state = _state(home)
    state.setdefault("daily", {})[key] = today or time.strftime("%Y-%m-%d")
    _save(home, state)
