"""The game client's own sky and fog, into an existing world database.

Light (a sphere in the world: where, how far it reaches, which set of colours it shows in clear
weather) and LightData (that set at several times of the day: the bands of the sky from the top
down to the horizon, the fog and how far it lets one see, the sun's and the shade's colour) are
read from the CSV exports wago.tools offers for every client build, like the map geometry
(uimaps.py). Two tables, `world_lights` and `world_light_keys`, replaced on every run.

Positions and reaches are world yards (X north, Y west, Z up); a light whose reach is 0 is the
one seen wherever no other is. Time runs 0..2880 over the day (half minutes, 1440 is noon).
Colours are 0xRRGGBB. The fog distance is given in yards (the client keeps it in 1/36 yard) and
is 0 at the times the client has no value for it.

    python -m world_importer lights --build 1.60.1.71139 --out worlddata/world.db
    python -m world_importer lights --dir <folder with Light.csv, LightData.csv> --out ...
"""
import csv
import io
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .uimaps import URL

SCHEMA = """
CREATE TABLE IF NOT EXISTS world_lights (
  light_id INTEGER PRIMARY KEY, instance_id INTEGER NOT NULL, x REAL, y REAL, z REAL,
  falloff_start REAL, falloff_end REAL, params_id INTEGER NOT NULL,
  build TEXT, source TEXT, imported_at TEXT);
CREATE INDEX IF NOT EXISTS world_lights_instance ON world_lights (instance_id);
CREATE TABLE IF NOT EXISTS world_light_keys (
  params_id INTEGER NOT NULL, time INTEGER NOT NULL,
  sky_top INTEGER, sky_middle INTEGER, sky_band1 INTEGER, sky_band2 INTEGER, sky_smog INTEGER, sky_fog INTEGER,
  sun INTEGER, direct INTEGER, ambient INTEGER, fog_end REAL, fog_scaler REAL, cloud REAL,
  PRIMARY KEY (params_id, time)) WITHOUT ROWID;
"""
COLOURS = ("SkyTopColor", "SkyMiddleColor", "SkyBand1Color", "SkyBand2Color", "SkySmogColor", "SkyFogColor",
           "SunColor", "DirectColor", "AmbientColor")


def rows_from(light_csv: str, data_csv: str) -> Tuple[List[Tuple], List[Tuple]]:
    """The lights with their clear-weather set, and the keys of the sets any of them uses."""
    lights, used = [], set()
    for r in csv.DictReader(io.StringIO(light_csv)):
        params = int(r["LightParamsID_0"])
        if not params:
            continue
        used.add(params)
        lights.append((int(r["ID"]), int(r["ContinentID"]), float(r["GameCoords_0"]), float(r["GameCoords_1"]),
                       float(r["GameCoords_2"]), float(r["GameFalloffStart"]), float(r["GameFalloffEnd"]), params))
    keys: Dict[Tuple[int, int], Tuple] = {}
    for r in csv.DictReader(io.StringIO(data_csv)):
        params = int(r["LightParamID"])
        if params not in used:
            continue
        time = int(r["Time"])
        keys[(params, time)] = (params, time, *(int(r[c]) & 0xFFFFFF for c in COLOURS),
                                round(float(r["FogEnd"]) / 36, 1), float(r["FogScaler"]), float(r["CloudDensity"]))
    have = {k[0] for k in keys}
    return [row for row in lights if row[7] in have], [keys[k] for k in sorted(keys)]


def fetch(build: str) -> Tuple[str, str]:
    import httpx
    with httpx.Client(timeout=120, follow_redirects=True, headers={"User-Agent": "world-importer"}) as web:
        got = []
        for table in ("Light", "LightData"):
            r = web.get(URL.format(table=table, build=build))
            r.raise_for_status()
            got.append(r.text)
    return got[0], got[1]


def import_into(path: str, light_csv: str, data_csv: str, build: Optional[str], source: str) -> Dict[str, int]:
    lights, keys = rows_from(light_csv, data_csv)
    if not lights or not keys:
        raise ValueError("no lights in the files")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(path)
    try:
        with conn:
            conn.executescript(SCHEMA)
            conn.execute("DELETE FROM world_lights")
            conn.execute("DELETE FROM world_light_keys")
            conn.executemany("INSERT INTO world_lights VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             [(*r, build, source, now) for r in lights])
            conn.executemany("INSERT INTO world_light_keys VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", keys)
    finally:
        conn.close()
    return {"lights": len(lights), "keys": len(keys)}


def run(out: Path, build: Optional[str], folder: Optional[Path]) -> Dict[str, int]:
    if not out.is_file():
        raise FileNotFoundError(f"no world database at {out}: import one first")
    if folder:
        texts = ((folder / "Light.csv").read_text(encoding="utf-8-sig"),
                 (folder / "LightData.csv").read_text(encoding="utf-8-sig"))
        source = "wago.tools CSV export (local files)"
    else:
        texts = fetch(build)
        source = "wago.tools CSV export"
    return import_into(str(out), *texts, build, source)
