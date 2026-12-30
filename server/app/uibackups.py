"""UI 設定備份 in the cloud: each computer's newest few backups of the game's settings (the WTF folder), so one
computer can put back what another had.

The sync program makes the backups (agent/adventuresync/uibackup.py: a zip with a manifest.json inside saying
when, why and what) and sends each new one here, under the name of the computer it was made on and the game
folder it is of (_forever_). Only the newest KEEP of each computer and game are kept; older ones are deleted
as a new one arrives. They are kept as files beside the database (ui-backups/<id>.zip), one row each, and only
the token that sent them may list them or fetch them back (the owner's own token sees those sent with it).

Not kept by the transition spool (spool.py): a backup is a file of its own here, several megabytes, and the
computer that made it still has it.
"""
import io
import json
import os
import re
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

KEEP = 3                                   # per computer and game
SIZE_MAX = 60 * 1024 * 1024                # bytes of one zip: a game's settings are a few megabytes
ID = re.compile(r"^[A-Za-z0-9_-]{6,80}$")
NAME = re.compile(r"^[\w .#()\-]{1,60}$", re.UNICODE)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def register(app, db, can_write, folder: str) -> None:
    # the folder is made when the first backup arrives: one the server's account cannot make refuses uploads (503),
    # never the server's start
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS ui_backups (id TEXT PRIMARY KEY, token TEXT NOT NULL, "
                     "device TEXT NOT NULL, game TEXT NOT NULL, taken_at TEXT NOT NULL, size INTEGER NOT NULL, "
                     "manifest_json TEXT NOT NULL, uploaded_at TEXT NOT NULL)")

    def path(backup_id: str) -> str:
        return os.path.join(folder, f"{backup_id}.zip")

    def row_out(r) -> Dict[str, Any]:
        try:
            m = json.loads(r["manifest_json"])
        except ValueError:
            m = {}
        # the manifest whole: when, why, the program, and its index of files (names, sizes, digests), which the
        # sync program shows and compares as it does a backup of its own
        return {"id": r["id"], "device": r["device"], "game": r["game"], "taken_at": r["taken_at"], "size": r["size"],
                "uploaded_at": r["uploaded_at"], "manifest": m}

    @app.put("/api/v1/client/ui-backups/{backup_id}", include_in_schema=False)
    async def put_ui_backup(backup_id: str, request: Request, device: str = Query(...), game: str = Query(...),
                            writer: Optional[str] = Depends(can_write)):
        """One backup made by the sync program on `device`, of the game folder `game`: the zip as the body. Sent
        again with the same id, it replaces the one sent before. The oldest beyond the newest KEEP of that
        computer and game are deleted."""
        if not ID.match(backup_id) or not NAME.match(device) or not NAME.match(game):
            raise HTTPException(422, "bad backup id, computer name or game folder")
        body = await request.body()
        if not body or len(body) > SIZE_MAX:
            raise HTTPException(413, "the backup is empty or too large")
        try:
            z = zipfile.ZipFile(io.BytesIO(body))
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            bad = [n for n in z.namelist() if n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/")]
        except (zipfile.BadZipFile, KeyError, ValueError, UnicodeDecodeError):
            raise HTTPException(422, "not a UI backup: a zip with a manifest.json is wanted")
        if bad or not isinstance(manifest, dict):
            raise HTTPException(422, "not a UI backup")
        taken = manifest.get("made_at")
        if isinstance(taken, (int, float)):
            taken = datetime.fromtimestamp(taken, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not isinstance(taken, str) or not taken:
            taken = _now()
        token = writer or "owner"
        with db() as conn:
            held = conn.execute("SELECT token FROM ui_backups WHERE id=?", (backup_id,)).fetchone()
            if held and held["token"] != token:
                raise HTTPException(409, "this id is another token's backup")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            raise HTTPException(503, "the server cannot keep UI backups: its folder cannot be made")
        tmp = path(backup_id) + ".part"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, path(backup_id))
        with db() as conn:
            conn.execute("DELETE FROM ui_backups WHERE id=?", (backup_id,))
            conn.execute("INSERT INTO ui_backups (id, token, device, game, taken_at, size, manifest_json, uploaded_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (backup_id, token, device, game, taken, len(body), json.dumps(manifest, ensure_ascii=False), _now()))
            gone = [r["id"] for r in conn.execute(
                "SELECT id FROM ui_backups WHERE token=? AND device=? AND game=? ORDER BY taken_at DESC, uploaded_at DESC",
                (token, device, game))][KEEP:]
            conn.executemany("DELETE FROM ui_backups WHERE id=?", [(i,) for i in gone])
        for i in gone:
            if os.path.isfile(path(i)):
                os.remove(path(i))
        return {"id": backup_id, "kept": KEEP, "removed": gone}

    @app.get("/api/v1/client/ui-backups", include_in_schema=False)
    def list_ui_backups(writer: Optional[str] = Depends(can_write)):
        """This token's backups in the cloud, every computer's, newest first."""
        with db() as conn:
            rows = conn.execute("SELECT * FROM ui_backups WHERE token=? ORDER BY device, game, taken_at DESC",
                                (writer or "owner",)).fetchall()
        return {"backups": [row_out(r) for r in rows], "kept": KEEP}

    @app.get("/api/v1/client/ui-backups/{backup_id}", include_in_schema=False)
    def get_ui_backup(backup_id: str, writer: Optional[str] = Depends(can_write)):
        """The zip itself, to put back on this computer."""
        with db() as conn:
            r = conn.execute("SELECT token FROM ui_backups WHERE id=?", (backup_id,)).fetchone()
        if not r or r["token"] != (writer or "owner") or not os.path.isfile(path(backup_id)):
            raise HTTPException(404, "no such backup")
        return FileResponse(path(backup_id), media_type="application/zip", filename=f"{backup_id}.zip")
