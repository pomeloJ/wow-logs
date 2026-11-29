from pathlib import Path

from wowmock import Game


PANEL = Path(__file__).resolve().parents[1] / "addon/AdventureCollector/ThreatPanel.lua"


def game(saved_settings=None):
    g = Game()
    g.login()
    if saved_settings is not None:
        g.db.settings.threatPanel = g.lua.table_from(saved_settings)
    g.lua.execute('''
        MOCK.threat = {
            player = {false, 0, 88, 96, 8200},
            pet = {true, 3, 255, 255, 8500},
            party1 = {false, 0, 40, 49, 4200}
        }
        function UnitCanAttack() return true end
        function UnitExists(u) return MOCK.target and (u == "target" or MOCK.threat[u] ~= nil) end
        function UnitGUID(u) return u == "raid1" and "player" or u end
        function UnitName(u) return u end
        function UnitDetailedThreatSituation(u) return unpack(MOCK.threat[u] or {}) end
        MOCK.target = true
        MOCK.grouped = true
    ''')
    chunk = g.lua.eval("loadstring")(PANEL.read_text(encoding="utf-8"), "ThreatPanel.lua")
    chunk("AdventureCollector", g.ns)
    g.ns.initThreatPanel()
    return g


def test_live_ranking_and_player_warning():
    g = game()
    d = g.ns.collectLiveThreat()
    assert [r.value for r in d.rows.values()] == [8500, 8200, 4200]
    assert d.me.percent == 88 and d.me.rank == 2
    assert d.message == "! 接近拉怪門檻"
    assert d.rows[1].holding and d.rows[1].percent == 100


def test_target_change_and_restricted_values_never_show_stale_safety():
    g = game()
    g.mock.secret = 8200
    assert g.ns.collectLiveThreat().message == "無自身仇恨資料"
    g.mock.secret = None
    g.lua.execute('MOCK.threat.player = {false, 0, 232, 255, 0}')
    assert g.ns.collectLiveThreat().me.percent is None
    g.mock.target = False
    d = g.ns.collectLiveThreat()
    assert len(d.rows) == 0 and d.me is None
    assert d.message == "請選取敵對目標"
    g.mock.target = True
    g.lua.execute('UnitDetailedThreatSituation = nil')
    assert g.ns.collectLiveThreat().message == "此版本無仇恨 API"


def test_combat_visibility_settings_and_warning_threshold():
    g = game()
    p = g.ns.threatPanel
    assert not p.shown
    g.mock.combat = True
    g.ns.refreshThreatPanel()
    assert p.shown
    command = g.lua.globals().SlashCmdList.ADVENTURETHREAT
    command("warn 95")
    assert g.ns.collectLiveThreat().message == "寵物正在坦怪"
    command("off")
    assert not p.shown
    command("show")
    g.mock.combat = False
    g.ns.refreshThreatPanel()
    assert p.shown
    command("scale 100")
    assert g.db.settings.threatPanel.scale == 2
    command("lock")
    assert g.db.settings.threatPanel.locked
    command("reset")
    assert g.db.settings.threatPanel.scale == 1
    command("auto")
    assert not p.shown
    # The separate driver's update must work while the panel is hidden.
    g.mock.combat = True
    g.mock.frame.scripts.OnUpdate(g.mock.frame, 0.2)
    assert p.shown


def test_raid_deduplicates_player_and_keeps_own_row_visible():
    g = game()
    g.lua.execute('''
        function IsInRaid() return true end
        function GetNumGroupMembers() return 10 end
        for i = 1, 10 do MOCK.threat["raid" .. i] = {false, 0, 80, 80, 20000 - i} end
    ''')
    d = g.ns.collectLiveThreat()
    assert len(d.rows) == 11  # self, pet, nine other raiders; raid1 is self
    assert sum(1 for r in d.rows.values() if r.key == "player") == 1
    g.mock.combat = True
    g.ns.threatPanelSet("expand")  # exercises overflow and own-row substitution
    assert g.ns.threatPanel.rows[8].shown
    assert d.me.rank > 8


def test_toc_module_loads_before_login_and_core_initializes_panel():
    g = Game()
    g.load_addon()
    chunk = g.lua.eval("loadstring")(PANEL.read_text(encoding="utf-8"), "ThreatPanel.lua")
    chunk("AdventureCollector", g.ns)
    g.fire("PLAYER_LOGIN")
    assert g.ns.threatPanel is not None


def test_the_gear_by_the_save_button_sets_the_panel():
    g = game()
    assert g.ns.threatPanelMode() == ("auto", False)               # by default: shown in combat
    g.ns.threatPanelSet("off")
    assert g.ns.threatPanelMode()[0] == "off" and g.db.settings.threatPanel.enabled is False
    g.ns.threatPanelSet("show")
    assert g.ns.threatPanelMode()[0] == "show" and g.db.settings.threatPanel.combatOnly is False
    g.ns.threatPanelSet("lock")
    assert g.ns.threatPanelMode()[1] is True
    assert g.ns.threatPanelSet("nonsense") is False
    assert g.ns.gear is not None and g.ns.gearMenu is not None     # made with the save button
def test_options_preview_sliders_and_restore_hidden_mode():
    g = game()
    command = g.lua.globals().SlashCmdList.ADVENTURETHREAT
    command("off")
    command("")
    p, options = g.ns.threatPanel, g.ns.threatOptions
    assert p.shown and options.shown
    assert not g.db.settings.threatPanel.enabled
    calls = {}
    p.SetScale = lambda _, value: calls.update(scale=value)
    p.SetAlpha = lambda _, value: calls.update(alpha=value)
    for key, value in [("scale", 150), ("alpha", 40), ("backgroundAlpha", 0)]:
        slider = options.sliders[key]
        slider.scripts.OnValueChanged(slider, value)
    assert calls == {"scale": 1.5, "alpha": 0.4}
    assert g.db.settings.threatPanel.backgroundAlpha == 0
    restored = game(dict(g.db.settings.threatPanel.items()))
    assert restored.db.settings.threatPanel.scale == 1.5
    assert restored.db.settings.threatPanel.alpha == 0.4
    assert restored.db.settings.threatPanel.backgroundAlpha == 0
    options.scripts.OnHide(options)
    assert not p.shown
    command("alpha 0")
    assert g.db.settings.threatPanel.alpha == 0.2
    command("bg 2")
    assert g.db.settings.threatPanel.backgroundAlpha == 1
    command("reset")
    assert g.db.settings.threatPanel.alpha == 1
    assert g.db.settings.threatPanel.backgroundAlpha == 0.9


def test_summary_collapse_idle_and_saved_expansion():
    g = game()
    p = g.ns.threatPanel
    heights = []
    p.SetHeight = lambda _, height: heights.append(height)
    g.ns.threatPanelSet("show")
    assert heights[-1] == 190
    assert all(not row.shown for row in p.rows.values())
    p.toggle.scripts.OnClick()
    assert g.db.settings.threatPanel.expanded
    assert heights[-1] == 422
    assert sum(bool(row.shown) for row in p.rows.values()) == 3
    g.mock.target = False
    g.ns.refreshThreatPanel()
    assert heights[-1] == 82 and not p.toggle.shown
    assert all(not row.shown for row in p.rows.values())
    g.mock.target = True
    g.ns.refreshThreatPanel()
    assert heights[-1] == 422 and p.toggle.shown
    restored = game(dict(g.db.settings.threatPanel.items()))
    assert restored.db.settings.threatPanel.expanded
    assert restored.ns.threatPanel.rows[1].shown
    g.ns.threatPanelSet("collapse")
    assert heights[-1] == 190


def test_pet_holding_does_not_hide_player_danger_or_missing_data():
    g = game()
    g.lua.execute('MOCK.threat.player = {false, 0, 40, 50, 4000}')
    assert g.ns.collectLiveThreat().message == "寵物正在坦怪"
    g.lua.execute('MOCK.threat.player = {false, 0, 90, 99, 8000}')
    assert g.ns.collectLiveThreat().message == "! 接近拉怪門檻"
    g.lua.execute('MOCK.threat.player = {true, 3, 255, 255, 10000}')
    assert g.ns.collectLiveThreat().message == "! 你正在坦怪"
    assert g.ns.collectLiveThreat().me.percent == 100
    g.mock.secret = 10000
    assert g.ns.collectLiveThreat().message == "無自身仇恨資料"
    g.lua.execute('function UnitCanAttack() return false end')
    assert g.ns.collectLiveThreat().idle
