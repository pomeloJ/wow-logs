"""Routes over public ground data: NPC paths as roads, water and mountains read off the zone pictures."""
import gzip
import io
import sys
from pathlib import Path

from conftest import AUTH
from test_navigate import READ, nav  # noqa: F401  (the fixture)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from world_importer.__main__ import main as importer_main  # noqa: E402

# Westfall (1436) in the world, as the test UiMapAssignment puts it
X_MIN, X_MAX, Y_MIN, Y_MAX = -11733.333007812, -9400.0, -483.33331298828, 3016.6665039062


def world(x, y):
    return X_MAX - y / 100 * (X_MAX - X_MIN), Y_MAX - x / 100 * (Y_MAX - Y_MIN)


def line(points, n=30):
    """World points along map-percent corners, n to a side (steps under 120 yards: longer is a flight)."""
    out = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        out += [world(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(n)]
    return out + [world(*points[-1])]


def cmangos_dump(path, road):
    rows = ",".join(f"(9001,{i + 1},{x:.2f},{y:.2f},50,0,0,0,NULL)" for i, (x, y) in enumerate(road))
    flyer = ",".join(f"(9002,{i + 1},{x:.2f},{y + 30:.2f},90,0,0,0,NULL)" for i, (x, y) in enumerate(road))
    camp = ",".join(f"(9003,{i + 1},{x:.2f},{y:.2f},50,0,0,0,NULL)" for i, (x, y) in
                    enumerate([world(60, 60), world(61, 60), world(61, 61), world(60, 60)]))
    sql = f"""
CREATE TABLE `creature` (
  `guid` int unsigned NOT NULL,
  `id` mediumint unsigned NOT NULL,
  `map` smallint unsigned NOT NULL,
  `position_x` float NOT NULL
);
INSERT INTO `creature` VALUES (9001,100,0,0),(9002,200,0,0),(9003,100,0,0);
CREATE TABLE `creature_template` (
  `Entry` mediumint unsigned NOT NULL,
  `Name` char(100) NOT NULL,
  `InhabitType` tinyint unsigned NOT NULL
);
INSERT INTO `creature_template` VALUES (100,'Stormwind Guard',3),(200,'Vulture\\'s kin',4);
CREATE TABLE `creature_movement` (
  `Id` int unsigned NOT NULL,
  `Point` mediumint unsigned NOT NULL,
  `PositionX` float NOT NULL,
  `PositionY` float NOT NULL,
  `PositionZ` float NOT NULL,
  `Orientation` float NOT NULL,
  `WaitTime` int unsigned NOT NULL,
  `ScriptId` mediumint unsigned NOT NULL,
  `Comment` text
);
INSERT INTO `creature_movement` VALUES {rows},{flyer},{camp};
"""
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(sql)


def azerothcore_dir(folder, road):
    folder.mkdir()
    (folder / "creature.sql").write_text("""
CREATE TABLE `creature` (
  `guid` int unsigned NOT NULL,
  `id1` mediumint unsigned NOT NULL,
  `map` smallint unsigned NOT NULL
) ENGINE=InnoDB;
INSERT INTO `creature` VALUES
(77,300,0);
""", encoding="utf-8")
    (folder / "creature_addon.sql").write_text("""
CREATE TABLE `creature_addon` (
  `guid` int unsigned NOT NULL,
  `path_id` int unsigned NOT NULL
) ENGINE=InnoDB;
INSERT INTO `creature_addon` VALUES
(77,770);
""", encoding="utf-8")
    rows = ",\n".join(f"(770,{i + 1},{x:.2f},{y:.2f},50,NULL,0,0,0,0,0,100,0)" for i, (x, y) in enumerate(road))
    (folder / "waypoint_data.sql").write_text(f"""
CREATE TABLE `waypoint_data` (
  `id` int unsigned NOT NULL,
  `point` int unsigned NOT NULL,
  `position_x` float NOT NULL,
  `position_y` float NOT NULL,
  `position_z` float NOT NULL,
  `orientation` float DEFAULT NULL,
  `velocity` float NOT NULL,
  `delay` int unsigned NOT NULL,
  `smoothTransition` tinyint NOT NULL,
  `move_type` int NOT NULL,
  `action` int NOT NULL,
  `action_chance` smallint NOT NULL,
  `wpguid` int unsigned NOT NULL
) ENGINE=InnoDB;
INSERT INTO `waypoint_data` VALUES
{rows};
""", encoding="utf-8")


def test_npc_paths_are_imported_and_routes_keep_to_them(nav, tmp_path):
    road = line([(30, 70), (30, 40), (79, 40)])                 # a road with a bend, like the walk test
    cmangos_dump(tmp_path / "classic.sql.gz", road)
    azerothcore_dir(tmp_path / "ac", line([(20, 90), (20, 75), (60, 75)]))
    out = str(tmp_path / "world.db")
    assert importer_main(["npcpaths", "--cmangos", str(tmp_path / "classic.sql.gz"), "--azerothcore",
                          str(tmp_path / "ac"), "--out", out]) == 0
    import sqlite3
    with sqlite3.connect(out) as c:
        got = sorted((r[0], r[1]) for r in c.execute("SELECT source, npc_id FROM world_npc_paths"))
    # the flyer and the mob pacing round its camp are left out
    assert got == [("azerothcore", 300), ("cmangos", 100)]
    r = nav.get("/api/v1/world/route?from_map=1436&from_x=30&from_y=70&to_map=1436&to_x=79&to_y=40", headers=READ).json()
    assert r["walked_share"] > 0.8 and r["confidence"] == "high" and r["ground_yards"]["road"] > 1000
    assert any(abs(w["x"] - 30) < 3 and abs(w["y"] - 40) < 3 for w in r["waypoints"])     # round the bend
    assert {w.get("ground") for w in r["waypoints"][1:]} <= {"road", "open"}
    assert "trail" in r["ground_legend"] and "不保證" in r["note"]
    # nothing given: an error, the database left alone
    assert importer_main(["npcpaths", "--out", out]) == 2


def picture(draw):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (600, 400), (70, 130, 40))          # green ground
    draw(ImageDraw.Draw(img))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    return buf.getvalue()


def test_routes_go_round_painted_water(nav):
    # a wide grey-blue river down the middle of Westfall, with a ford at 30-36 % down
    def river(d):
        d.rectangle((240, 0, 360, 400), fill=(150, 155, 140))
        d.rectangle((240, 120, 360, 144), fill=(70, 130, 40))
    assert nav.put("/api/v1/maps/1436/image?name=Westfall", headers=AUTH, content=picture(river)).status_code == 200
    r = nav.get("/api/v1/world/route?from_map=1436&from_x=30&from_y=50&to_map=1436&to_x=70&to_y=50", headers=READ).json()
    assert "water" not in r["ground_yards"]
    inside = [w for w in r["waypoints"] if 40 < w["x"] < 60]
    assert inside and all(28 < w["y"] < 38 for w in inside)                    # through the ford
    # a start out in the river swims, and says so
    r = nav.get("/api/v1/world/route?from_map=1436&from_x=50&from_y=80&to_map=1436&to_x=80&to_y=80", headers=READ).json()
    assert r["ground_yards"].get("water", 0) > 30 and any("游泳" in w for w in r["warnings"])
    img = nav.get(r["image"], headers=READ)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"


def test_painted_mountains_are_found_and_roads_through_them_are_not(tmp_path):
    from PIL import Image, ImageDraw
    from app.terrain import masks
    img = Image.new("RGB", (600, 400), (70, 130, 40))
    d = ImageDraw.Draw(img)
    d.rectangle((300, 0, 600, 400), fill=(170, 120, 40))         # brown hills on the right half
    for i in range(-400, 600, 6):                               # dense dark strokes
        d.line((300 + i, 0, 300 + i + 120, 400), fill=(70, 45, 10), width=2)
    d.line((0, 200, 600, 200), fill=(150, 110, 50), width=4)     # a road: a thin line, also across the green
    path = tmp_path / "1436.jpg"
    img.save(path, quality=95)
    w, h, px = masks(str(path))
    at = lambda x, y: px[int(y / 400 * h) * w + int(x / 600 * w)]          # noqa: E731
    assert at(450, 80) == 2 and at(450, 320) == 2               # the hills
    assert at(100, 80) == 0 and at(100, 200) == 0               # the green, and the road across it
