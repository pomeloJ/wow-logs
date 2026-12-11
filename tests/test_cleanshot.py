"""The clean screenshot: the interface hidden, the picture taken, the interface back, and the
graphics settings it was taken with kept as data (nothing drawn on the picture)."""
from wowmock import Game

CVARS = {"graphicsQuality": "7", "graphicsShadowQuality": "4", "renderScale": "1",
         "uiScale": "0.8", "useUiScale": "1", "gxMaximize": "1", "screenshotFormat": "jpg"}


def setup():
    g = Game(world=True)
    g.login()
    table = ", ".join('["%s"] = "%s"' % kv for kv in CVARS.items())
    g.lua.execute("local v = { %s }\n"
                  "C_CVar = { GetCVar = function(n) return v[n] end }\n"
                  "GetPhysicalScreenSize = function() return 2560, 1440 end\n"
                  "MOCK.uiSeen = nil\n"
                  "Screenshot = function() MOCK.shots = (MOCK.shots or 0) + 1 "
                  "MOCK.uiSeen = UIParent:IsShown() fire('SCREENSHOT_SUCCEEDED') end" % table)
    return g


def clean_events(g):
    return [e for e in g.events() if e["event_type"] == "CLEAN_SCREENSHOT"]


def test_interface_hidden_for_the_picture_and_back_after():
    g = setup()
    shots = g.mock.shots or 0
    g.slash("cleanshot")
    assert (g.mock.shots or 0) == shots + 1
    assert g.mock.uiSeen is False                     # the picture was taken without the interface
    assert g.lua.eval("UIParent:IsShown()") is True
    assert g.ns.clean.busy is False
    ev = clean_events(g)
    assert len(ev) == 1
    p = dict(ev[0]["payload"])
    gr = dict(p["graphics"])
    assert gr["graphicsQuality"] == "7" and gr["uiScale"] == "0.8" and gr["screenshotFormat"] == "jpg"
    assert gr["screen_w"] == 2560 and gr["screen_h"] == 1440
    assert "graphicsViewDistance" not in gr           # not answered: left out, not guessed
    assert p["map_id"] == 1439 and p["x"] == 53.8 and p["y"] == 75.1


def test_no_ai_panel_or_code_event():
    g = setup()
    g.slash("cleanshot")
    assert not [e for e in g.events() if e["event_type"] == "AI_SCREENSHOT"]


def test_refused_in_combat():
    g = setup()
    g.mock.combat = True
    shots = g.mock.shots or 0
    out = g.slash("cleanshot")
    assert any("脫戰後再截" in str(line) for line in out)
    assert (g.mock.shots or 0) == shots
    assert g.lua.eval("UIParent:IsShown()") is True
    assert not clean_events(g)


def test_failure_brings_the_interface_back():
    g = setup()
    g.lua.execute("Screenshot = function() MOCK.shots = (MOCK.shots or 0) + 1 fire('SCREENSHOT_FAILED') end")
    out = g.slash("cleanshot")
    assert any("介面已還原" in str(line) for line in out)
    assert g.lua.eval("UIParent:IsShown()") is True
    assert not clean_events(g)


def test_no_answer_brings_the_interface_back_after_a_while():
    g = setup()
    # timers held back; the screenshot never answers
    g.lua.execute("MOCK.timers = {} C_Timer.After = function(s, f) table.insert(MOCK.timers, {s, f}) end\n"
                  "Screenshot = function() MOCK.shots = (MOCK.shots or 0) + 1 end")
    g.slash("cleanshot")
    assert g.lua.eval("UIParent:IsShown()") is False
    out = g.lua.eval("(function() local n = 0 for _, t in ipairs(MOCK.timers) do if t[1] == 4 then t[2]() n = n + 1 end end return n end)()")
    assert out == 1
    assert g.lua.eval("UIParent:IsShown()") is True and g.ns.clean.busy is False


def test_fight_starting_calls_it_off():
    g = setup()
    g.lua.execute("MOCK.timers = {} C_Timer.After = function(s, f) table.insert(MOCK.timers, {s, f}) end")
    g.slash("cleanshot")
    assert g.lua.eval("UIParent:IsShown()") is False
    g.fire("PLAYER_REGEN_DISABLED")
    assert g.lua.eval("UIParent:IsShown()") is True and g.ns.clean.busy is False


def test_an_interface_already_hidden_stays_hidden():
    g = setup()
    g.lua.execute("UIParent:Hide()")
    g.slash("cleanshot")
    assert g.lua.eval("UIParent:IsShown()") is False
    assert len(clean_events(g)) == 1


def test_info_lists_and_saves_settings():
    g = setup()
    out = g.slash("cleanshot info")
    assert any("graphicsQuality = 7" in str(line) for line in out)
    assert any("讀不到" in str(line) and "graphicsViewDistance" in str(line) for line in out)
    saved = g.lua.eval("AdventureCollectorDB.debug.graphics")
    assert saved["graphicsQuality"] == "7"


def test_help_mentions_cleanshot():
    g = setup()
    out = g.slash("help")
    assert any("cleanshot" in str(line) for line in out)


def test_character_and_moment_are_kept_with_the_picture():
    g = setup()
    g.mock.target = True
    g.lua.execute("GetCameraZoom = function() return 12.5 end GetSubZoneText = function() return '哨兵嶺' end\n"
                  "GetGameTime = function() return 21, 5 end IsInGroup = function() return true end\n"
                  "IsInRaid = function() return false end GetNumGroupMembers = function() return 2 end\n"
                  "local name = UnitName UnitName = function(u) if u == 'party1' then return '隊友甲' end return name(u) end")
    g.slash("cleanshot")
    p = dict(clean_events(g)[-1]["payload"])
    c = dict(p["character"])
    assert c["level"] == 24 and c["name"] and c["form"] == "一般"
    assert c["health"] == 900 and c["in_combat"] is False
    assert p["subzone"] == "哨兵嶺" and p["camera_zoom"] == 12.5
    assert p["indoors"] is False
    assert dict(p["target"])["name"]
    assert p["game_time"] == "21:05"
    members = [dict(m) for m in dict(p["group"])["members"].values()]
    assert [m["name"] for m in members] == ["隊友甲"]


def test_the_button_on_top_of_the_gear_menu_takes_one():
    g = setup()
    menu = g.ns.gearMenu
    menu.shown = True
    menu.shot.scripts.OnClick(menu.shot)
    assert menu.shown is False
    assert len(clean_events(g)) == 1
    assert g.lua.eval("UIParent:IsShown()") is True


def test_an_on_screen_button_of_its_own_shown_or_hidden_from_the_gear_menu():
    g = setup()
    b, menu = g.ns.cleanButton, g.ns.gearMenu
    assert b is not None and b.shown is False and g.db.settings.showCleanButton is False     # hidden at first
    menu.cleanOff.scripts.OnClick(menu.cleanOff)                       # already hidden: nothing changes
    assert b.shown is False
    menu.cleanOn.scripts.OnClick(menu.cleanOn)                         # 畫面上的快捷按鈕：顯示
    assert b.shown is True and g.db.settings.showCleanButton is True
    # dragged somewhere: kept there
    b.GetPoint = g.lua.eval("function() return 'BOTTOMRIGHT', nil, 'BOTTOMRIGHT', -120, 80 end")
    b.scripts.OnDragStop(b)
    pos = dict(g.db.settings.cleanButtonPos)
    assert (pos["point"], pos["x"], pos["y"]) == ("BOTTOMRIGHT", -120, 80)
    # clicked: a clean screenshot, the interface back after
    b.scripts.OnClick(b)
    assert len(clean_events(g)) == 1 and g.lua.eval("UIParent:IsShown()") is True
    # the menu's own 乾淨截圖 is still there and still takes one
    menu.shown = True
    menu.shot.scripts.OnClick(menu.shot)
    assert len(clean_events(g)) == 2
    # hidden again by the command, and the menu says so
    g.slash("cleanbutton")
    assert b.shown is False and g.db.settings.showCleanButton is False
    assert any("乾淨截圖按鈕已隱藏" in str(line) for line in g.mock.out.values())


def test_help_mentions_cleanbutton():
    g = setup()
    g.slash("help")
    assert any("cleanbutton" in str(line) for line in g.mock.out.values())
