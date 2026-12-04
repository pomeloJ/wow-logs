"""The addon's notes on the ground (TERRAIN events): falls, running into walls, deep water and the
open sea, named places and roofs."""
from wowmock import Game

WORLD = r"""
MOCK.clock, MOCK.speed, MOCK.sub = 100, 0, "金色鎮"
function GetTime() return MOCK.clock end
function IsFalling() return MOCK.falling or false end
function GetUnitSpeed() return MOCK.speed end
function IsIndoors() return MOCK.indoors or false end
function IsSwimming() return MOCK.swim or false end
function IsFlying() return MOCK.flying or false end
function GetSubZoneText() return MOCK.sub end
function UnitHealth() return MOCK.hp or 900 end
"""


def game():
    g = Game()
    g.lua.execute(WORLD)
    g.login()
    return g


def look(g, n=1):
    """n looks at the ground, a quarter second apart."""
    for _ in range(n):
        g.mock.clock += 0.25
        g.mock.fast()


def notes(g, kind=None):
    out = [dict(e["payload"]) for e in g.events() if e["event_type"] == "TERRAIN"]
    return [p for p in out if kind is None or p["kind"] == kind]


def test_a_fall_off_an_edge_is_noted_and_a_jump_is_not():
    g = game()
    g.mock.falling = True                     # a hop: 0.75 s in the air
    look(g, 3)
    g.mock.falling = False
    look(g)
    assert notes(g) == []
    g.mock.falling = True                     # off a cliff, two seconds down, hurt on landing
    look(g)
    g.mock.y = 0.760
    look(g, 7)
    g.mock.falling, g.mock.hp = False, 700
    look(g)
    [f] = notes(g, "fall")
    assert (f["x"], f["y"], f["to_y"]) == (53.8, 75.1, 76.0)
    assert f["seconds"] == 2.0 and 35 <= f["drop_yards"] <= 40 and f["hurt"] == 200 and "water" not in f
    assert f["map_id"] == 1439 and f["zone_name"] == "黑海岸"


def test_a_fall_while_flying_or_on_a_flight_is_not():
    g = game()
    g.mock.falling, g.mock.flying = True, True
    look(g, 10)
    g.mock.falling, g.mock.flying = False, False
    look(g)
    assert notes(g) == []


def test_running_into_a_wall_is_noted_once_a_spot():
    g = game()
    g.mock.speed, g.mock.facing = 7, 1.5708
    look(g, 4)                                # one second: not yet
    assert notes(g) == []
    look(g, 6)
    [b] = notes(g, "blocked")
    assert (b["x"], b["y"], b["facing"]) == (53.8, 75.1, 1.57)
    look(g, 40)                               # still there: no more
    g.mock.speed = 0
    look(g)
    g.mock.time += 60
    g.mock.speed = 7                          # back at the same wall later: the spot is known
    look(g, 12)
    assert len(notes(g, "blocked")) == 1
    g.mock.speed = 7                          # running on: moving, nothing to note
    for i in range(12):
        g.mock.x = 0.60 + i * 0.001
        look(g)
    assert len(notes(g, "blocked")) == 1
    g.mock.combat = True                      # rooted in a fight is not a wall
    g.mock.x = 0.30
    look(g, 12)
    assert len(notes(g, "blocked")) == 1


def test_deep_water_and_the_open_sea():
    g = game()
    g.mock.swim = True
    g.fire("MIRROR_TIMER_START", "BREATH", 60000, 60000, -1, False, "呼吸")
    g.mock.time += 12
    g.fire("MIRROR_TIMER_STOP", "BREATH")
    g.fire("MIRROR_TIMER_START", "EXHAUSTION", 60000, 60000, -1, False, "疲勞")
    g.fire("MIRROR_TIMER_STOP", "EXHAUSTION")
    g.fire("MIRROR_TIMER_START", "FEIGNDEATH", 1, 1, -1, False, "")          # not about the ground
    assert [(n["kind"], n.get("seconds")) for n in notes(g)] == [
        ("breath", None), ("surfaced", 12), ("fatigue", None), ("fatigue_end", None)]
    assert all(n["swimming"] for n in notes(g))
    g.fire("MIRROR_TIMER_START", "BREATH", 60000, 60000, -1, False, "呼吸")  # diving again at once: quiet
    assert len(notes(g, "breath")) == 1


def test_named_places_and_roofs():
    g = game()
    look(g)                                   # outdoors to begin with: the first look tells nothing
    g.mock.sub = "閃金鎮旅店"
    g.fire("ZONE_CHANGED")
    g.mock.indoors = True
    look(g)                                   # a doorway: once is not enough
    g.mock.indoors = False
    look(g)
    g.mock.indoors = True
    look(g, 2)
    g.mock.sub = ""
    g.fire("ZONE_CHANGED")
    g.fire("ZONE_CHANGED")                    # said twice: once noted
    assert [(n["kind"], n.get("from"), n.get("to")) for n in notes(g)] == [
        ("subzone", "金色鎮", "閃金鎮旅店"), ("indoors", None, None), ("subzone", "閃金鎮旅店", None)]


def test_nothing_without_a_position_or_with_location_off():
    g = game()
    g.mock.nopos = True
    g.mock.speed = 7
    look(g, 12)
    g.mock.nopos = False
    g.db.settings.locationEnabled = False
    look(g, 12)
    g.mock.sub = "別處"
    g.fire("ZONE_CHANGED")
    g.fire("MIRROR_TIMER_START", "BREATH", 1, 1, -1, False, "")
    assert notes(g) == []
