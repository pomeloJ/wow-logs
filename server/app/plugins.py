"""The other addons each computer has in the game (Questie, Z-Perl …), as the sync program last told them.

The sync program's 插件 tab (BETA) sends what it found in the game's AddOns folders: the addons it looks after,
with their versions, and the names of the other folders. They are kept per token ("owner" for the server's own)
and per computer (its device name), so each computer can be shown what the others with the same token have, and
the same set kept on all of them. Nothing here installs anything: the sync program does that, from GitHub.
"""
import json
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import Depends
from pydantic import BaseModel, Field

SCHEMA = """CREATE TABLE IF NOT EXISTS client_addons (token TEXT NOT NULL, device_id TEXT NOT NULL, games TEXT NOT NULL,
            program TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (token, device_id))"""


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


def register(app, db, can_write) -> None:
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
