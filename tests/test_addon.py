from wowmock import Game


def types(game):
    return [e["event_type"] for e in game.events()]


def test_login_creates_snapshot_and_first_events():
    g = Game()
    g.login()
    assert types(g) == ["SESSION_START", "LOCATION_SAMPLE"]
    snap = g.db.characters["Player-1234-00ABCDEF"]
    assert snap.captured_at == 1795000000
    assert snap.data.name == "測試德魯伊"
    assert snap.data["class"] == "DRUID" and snap.data.level == 24
    loc = g.events()[1]
    assert dict(loc["payload"])["map_id"] == 1439
    assert dict(loc["payload"])["x"] == 53.8 and dict(loc["payload"])["y"] == 75.1


def test_location_sampling_rules():
    g = Game()
    g.login()
    g.tick(15)                      # no movement, under heartbeat
    assert types(g).count("LOCATION_SAMPLE") == 1
    g.mock.x = 0.560                # moved 2.2 points
    g.tick(15)
    assert types(g).count("LOCATION_SAMPLE") == 2
    g.mock.x = 0.561                # 0.1 points: ignored
    g.tick(15)
    assert types(g).count("LOCATION_SAMPLE") == 2
    g.tick(60)                      # heartbeat
    assert types(g).count("LOCATION_SAMPLE") == 3
    g.mock.map = 1440               # same x/y on a different map is a new place
    g.tick(15)
    assert types(g).count("LOCATION_SAMPLE") == 4


def test_zone_change_and_level_up():
    g = Game()
    g.login()
    g.mock.map, g.mock.zone = 1440, "梣谷"
    g.fire("ZONE_CHANGED_NEW_AREA")
    g.fire("PLAYER_LEVEL_UP", 25)
    assert types(g)[2:] == ["ZONE_CHANGED", "LOCATION_SAMPLE", "LEVEL_UP"]
    assert g.db.characters["Player-1234-00ABCDEF"].data.level == 25


def test_event_ids_unique_and_continue_after_reload():
    g = Game()
    g.login()
    g.tick(60)
    first = [e["event_id"] for e in g.events()]
    g.login()                       # /reload keeps AdventureCollectorDB
    ids = [e["event_id"] for e in g.events()]
    assert ids[:len(first)] == first            # old ids never change
    assert len(set(ids)) == len(ids)
    assert len({i.split(":")[0] for i in ids}) == 1


def test_lost_saved_variables_get_a_new_id_namespace():
    g = Game()
    g.login()
    old = g.db.installationId
    g.lua.globals().AdventureCollectorDB = None  # cold start that failed to load data
    g.mock.time += 100
    g.login()
    assert g.db.installationId != old
    assert g.events()[0]["event_id"].startswith(g.db.installationId + ":")


def test_no_position_and_secret_values_do_not_break_or_leak():
    g = Game()
    g.mock.nopos = True
    g.mock.secret = 123456          # pretend money is a secret value
    g.login()
    assert types(g) == ["SESSION_START"]
    data = g.db.characters["Player-1234-00ABCDEF"].data
    assert data.money is None and data.x is None and data.map_id == 1439


def test_trim_keeps_newest_events():
    g = Game()
    g.login()
    g.db.settings.maxEvents = 50
    for _ in range(400):
        g.ns.addEvent("TEST", None)
    ev = g.events()
    assert 50 <= len(ev) <= 250
    assert ev[-1]["event_id"].endswith(f"{g.db.nextSequence - 1:010d}")


def test_slash_commands_and_pause():
    g = Game()
    g.login()
    out = g.slash("status")
    assert any("測試德魯伊" in line for line in out)
    g.slash("off")
    n = len(g.events())
    g.mock.x = 0.9
    g.tick(15)
    assert len(g.events()) == n
    g.slash("on")
    g.tick(15)
    assert len(g.events()) == n + 1


def test_empty_realm_falls_back_and_logout_keeps_position(tmp_path):
    g = Game()
    g.mock.realm = ""               # seen in the real client
    g.login()
    g.logout(tmp_path / "sv.lua")
    data = g.db.characters["Player-1234-00ABCDEF"].data
    assert data.realm == "NormalizedRealm"
    assert data.map_id == 1439 and data.x == 53.8


def test_save_now_button_and_command():
    g = Game()
    g.login()
    b = g.mock.button
    assert b.text == f"存檔 ({len(g.events())})"      # shows events since last save
    g.tick(60)
    assert b.text == f"存檔 ({len(g.events())})"
    b.scripts.OnClick(b)
    assert g.mock.reloads == 1
    g.slash("save")
    assert g.mock.reloads == 2
    g.mock.combat = True                              # never reload mid-combat
    g.slash("save")
    assert g.mock.reloads == 2
    g.slash("button")
    assert b.shown is False and g.db.settings.showButton is False
    g.slash("button")
    assert b.shown is True


CHAR = "Player-1234-00ABCDEF"
LOOT = "你獲得了物品：|cffffffff|Hitem:2589::::::::22:::::|h[亞麻布]|h|rx2。"


def lua_list(t):
    return [t[i] for i in range(1, len(t) + 1)]


def test_snapshot_has_extended_data_and_rescans_only_when_dirty():
    g = Game()
    g.login()
    d = g.db.characters[CHAR].data
    assert (d.xp, d.xp_max, d.rested_xp, d.bind_location) == (4200, 21000, 1500, "暴風城")
    eq = lua_list(d.equipment)
    assert (eq[0].slot, eq[0].item_id, eq[0].name, eq[0].quality, eq[0].durability) == (16, 2140, "雕花匕首", 2, 30)
    assert (d.bags.slots, d.bags.free) == (4, 1)
    items = {i.item_id: (i.name, i.count) for i in lua_list(d.bags["items"])}
    assert items == {2589: ("亞麻布", 20), 6948: ("爐石", 1)}       # stacks are merged
    prices = {i.item_id: i.sell_price for i in lua_list(d.bags["items"])}
    assert prices == {2589: 13, 6948: 0} and eq[0].sell_price == 250   # vendor value per item, copper
    q = lua_list(d.quests)
    assert len(q) == 1 and (q[0].quest_id, q[0].title, q[0].category) == (12, "人民軍", "西部荒野")
    assert lua_list(q[0].objectives)[0].text == "迪菲亞盜賊 3/15"
    assert [(p.name, p.rank, p.max_rank) for p in lua_list(d.professions)] == [("草藥學", 75, 150), ("釣魚", 20, 75)]

    g.lua.execute("MOCK.bags[0][1].stackCount = 1")
    g.mock.x = 0.60
    g.tick(15)                                   # new snapshot, but bags not flagged dirty
    assert lua_list(g.db.characters[CHAR].data.bags["items"])[0].count == 20
    g.fire("BAG_UPDATE_DELAYED")
    g.mock.x = 0.62
    g.tick(15)
    assert lua_list(g.db.characters[CHAR].data.bags["items"])[0].count == 9


def test_failed_scan_keeps_previous_data_and_collection_continues():
    g = Game()
    g.login()
    g.mock.bagsBroken = True
    g.fire("BAG_UPDATE_DELAYED")
    g.mock.x = 0.60
    g.tick(15)
    d = g.db.characters[CHAR].data
    assert d.bags.slots == 4 and d.x == 60.0


def test_quest_death_loot_and_kill_events():
    g = Game()
    g.login()
    n = len(g.events())
    g.fire("QUEST_ACCEPTED", 12)
    g.fire("QUEST_TURNED_IN", 12, 900, 250)
    g.fire("QUEST_REMOVED", 12)                  # part of the turn-in: not a separate event
    g.fire("QUEST_REMOVED", 34)                  # no turn-in: abandoned or failed
    g.fire("PLAYER_DEAD")
    g.fire("CHAT_MSG_LOOT", LOOT, "", "", "", "", "", 0, 0, "", 0, 0, CHAR)
    g.fire("CHAT_MSG_LOOT", LOOT, "", "", "", "", "", 0, 0, "", 0, 0, "Player-1-OTHER")
    g.fire("CHAT_MSG_LOOT", "你得到了一些錢")
    mob = "Creature-0-3783-0-12-589-0000123ABC"
    g.lua.execute(f'UnitGUID = function(u) if u == "target" then return "{mob}" end return MOCK.guid end')
    g.lua.execute('UnitName = function(u) if u == "target" then return "迪菲亞盜賊" end return "測試德魯伊" end')
    g.fire("PLAYER_TARGET_CHANGED")
    g.fire("PARTY_KILL", CHAR, mob)
    g.fire("PARTY_KILL", "Player-1-OTHER", mob)                    # someone else's kill
    g.fire("PARTY_KILL", CHAR, "Player-1-ENEMY")                   # a player: its own kind of event
    ev = [(e["event_type"], dict(e["payload"])) for e in g.events()[n:]]
    assert [t for t, _ in ev] == ["QUEST_ACCEPTED", "QUEST_COMPLETED", "QUEST_REMOVED",
                                  "PLAYER_DIED", "ITEM_LOOTED", "MOB_KILLED", "ENEMY_PLAYER_KILLED"]
    assert ev[6][1]["victim_guid"] == "Player-1-ENEMY" and "killed_by" not in ev[6][1]
    assert ev[0][1]["quest_name"] == "人民軍" and ev[0][1]["map_id"] == 1439
    assert (ev[1][1]["xp_reward"], ev[1][1]["money_reward"]) == (900, 250)
    assert ev[2][1]["quest_id"] == 34
    assert (ev[4][1]["item_id"], ev[4][1]["item_name"], ev[4][1]["count"]) == (2589, "亞麻布", 2)
    assert (ev[5][1]["monster_id"], ev[5][1]["monster_name"]) == (589, "迪菲亞盜賊")


def test_map_screenshot_records_map_rect():
    g = Game()
    g.login()
    g.slash("mapshot")
    assert g.lua.globals().WorldMapFrame.shown and g.mock.shots == 1
    e = g.events()[-1]
    p = dict(e["payload"])
    assert e["event_type"] == "MAP_SCREENSHOT" and p["map_id"] == 1436 and p["map_name"] == "西部荒野"
    assert [p[k] for k in ("left_u", "right_u", "top_u", "bottom_u", "screen_w_u")] == [200, 800, 450, 50, 1000]
    assert p["local_ts"] == g.mock.time
    g.lua.execute("MOCK.canvas = { -900, 1900, 450, 50 }")    # map zoomed in: off screen
    g.slash("mapshot")
    assert g.mock.shots == 1 and g.events()[-1]["event_id"] == e["event_id"]
    g.fire("SCREENSHOT_SUCCEEDED")                            # the player's own screenshot
    assert g.events()[-1]["event_id"] == e["event_id"]


def test_reminds_once_about_maps_without_background():
    g = Game()
    g.login()                                    # map 1439 is covered by the wiki set
    assert not any("底圖" in line for line in g.mock.out.values())
    g.mock.map, g.mock.zone = 2501, "河原地"
    g.tick(15)
    g.mock.x = 0.7
    g.tick(15)
    assert sum("還沒有底圖" in line for line in g.mock.out.values()) == 1
    g.lua.execute("WorldMapFrame.GetMapID = function() return 2501 end")
    g.slash("mapshot")
    g.login()                                    # next session: already has a screenshot
    g.tick(15)
    assert sum("還沒有底圖" in line for line in g.mock.out.values()) == 1


def new_events(g, n):
    return [(e["event_type"], dict(e["payload"])) for e in g.events()[n:]]


def test_reputation_stats_played_and_flight_points_in_snapshot():
    g = Game()
    g.login()
    assert g.mock.playedRequests == 1
    g.fire("TIME_PLAYED_MSG", 360000, 7200)
    g.fire("TAXIMAP_OPENED")
    g.mock.x = 0.6
    g.tick(15)
    d = g.db.characters[CHAR].data
    reps = [(r.name, r.standing, r.value, r.ceiling) for r in lua_list(d.reputations)]
    assert reps == [("暴風城", 5, 4200, 9000), ("藏寶海灣", 4, 500, 3000)]      # header skipped
    assert (d.stats.strength, d.stats.spirit, d.stats.armor, d.stats.health_max) == (15, 55, 420, 980)
    assert (d.played_total, d.played_level) == (360000, 7200)
    assert dict(d.flight_points) == {"哨兵嶺": True, "暴風城": True, "夜色鎮": False}
    g.login()                                   # values learned from events survive a reload
    assert g.db.characters[CHAR].data.played_total == 360000


def test_money_xp_combat_instance_and_misc_events():
    g = Game()
    g.login()
    n = len(g.events())
    g.lua.execute("GetMoney = function() return 123456 + 250 end")
    g.fire("PLAYER_MONEY")
    g.fire("PLAYER_MONEY")                      # no change: nothing stored
    g.lua.execute("UnitXP = function() return 4500 end")
    g.fire("PLAYER_XP_UPDATE", "player")
    g.lua.execute("UnitXP = function() return 100 end")     # level-up wrap: gain unknown
    g.fire("PLAYER_XP_UPDATE", "player")
    g.fire("CHAT_MSG_SKILL", "你的剝皮技能提升到了76。")
    g.fire("PLAYER_REGEN_DISABLED")
    g.mock.time += 12
    g.fire("PLAYER_REGEN_ENABLED")
    g.mock.instance = "死亡礦坑"
    g.fire("PLAYER_ENTERING_WORLD")
    g.fire("PLAYER_ENTERING_WORLD")             # still inside: no duplicate
    g.fire("ENCOUNTER_END", 1144, "拉克佐", 1, 5, 1)
    g.mock.instance = None
    g.fire("ZONE_CHANGED_NEW_AREA")
    g.fire("MERCHANT_SHOW")
    g.fire("MERCHANT_SHOW")                     # same NPC within a minute
    g.fire("ACHIEVEMENT_EARNED", 6)
    g.tick(15)                                  # first tick only learns the current state
    g.mock.taxi = True
    g.tick(15)
    g.mock.taxi = False
    g.tick(15)
    ev = [e for e in new_events(g, n) if e[0] not in ("LOCATION_SAMPLE", "ZONE_CHANGED")]
    assert [t for t, _ in ev] == ["MONEY_CHANGED", "XP_GAINED", "SKILL_UP", "COMBAT", "INSTANCE_ENTERED",
                                  "ENCOUNTER_END", "INSTANCE_LEFT", "NPC_INTERACTION",
                                  "ACHIEVEMENT_EARNED", "FLIGHT_STARTED", "FLIGHT_ENDED"]
    p = dict(ev)
    assert (p["MONEY_CHANGED"]["delta"], p["MONEY_CHANGED"]["total"]) == (250, 123706)
    assert p["XP_GAINED"]["amount"] == 300 and p["SKILL_UP"]["value"] == 76
    assert p["COMBAT"]["duration"] == 12
    assert (p["INSTANCE_ENTERED"]["name"], p["INSTANCE_ENTERED"]["instance_id"]) == ("死亡礦坑", 36)
    assert p["ENCOUNTER_END"]["success"] is True and p["ENCOUNTER_END"]["name"] == "拉克佐"
    assert p["NPC_INTERACTION"]["kind"] == "merchant" and p["ACHIEVEMENT_EARNED"]["name"] == "成就名稱"


def test_chat_is_off_by_default_and_per_channel():
    g = Game()
    g.login()
    n = len(g.events())
    say = ("大家好", "路人甲", "", "", "", "", 0, 0, "")
    g.fire("CHAT_MSG_SAY", *say)
    g.fire("CHAT_MSG_WHISPER", "私下說", "朋友", "", "", "", "", 0, 0, "")
    assert new_events(g, n) == []
    g.slash("chat say on")
    g.slash("chat trade on")
    g.fire("CHAT_MSG_SAY", *say)
    g.fire("CHAT_MSG_WHISPER", "私下說", "朋友", "", "", "", "", 0, 0, "")     # still off
    g.fire("CHAT_MSG_CHANNEL", "賣東西", "商人", "", "", "", "", 2, 2, "交易")
    g.fire("CHAT_MSG_CHANNEL", "閒聊", "路人", "", "", "", "", 1, 1, "綜合")    # general is off
    ev = new_events(g, n)
    assert [(t, p["channel_type"], p["sender"], p["message"]) for t, p in ev] == [
        ("CHAT_MESSAGE", "say", "路人甲", "大家好"), ("CHAT_MESSAGE", "trade", "商人", "賣東西")]
    assert ev[1][1]["channel_name"] == "交易"
    g.slash("chat all off")
    g.fire("CHAT_MSG_SAY", *say)
    assert len(new_events(g, n)) == 2
    g.login()                                    # setting persists
    g.slash("chat say on")
    assert g.db.settings.chat.say is True and not g.db.settings.chat.whisper


def test_sell_price_is_optional():
    g = Game()
    g.mock.itemInfoBroken = True                 # the client refuses GetItemInfo: record the rest anyway
    g.login()
    items = lua_list(g.db.characters[CHAR].data.bags["items"])
    assert [i.item_id for i in items] == [2589, 6948] and all(i.sell_price is None for i in items)


def test_refused_events_are_recorded_for_diagnosis():
    g = Game()
    g.lua.execute('MOCK.refuse = { CHAT_MSG_SAY = true, CHAT_MSG_CHANNEL = true }')
    g.login()                                     # the addon still loads and works
    assert list(g.db.debug.unregistered_events.values()) == ["CHAT_MSG_CHANNEL", "CHAT_MSG_SAY"]
    assert g.db.characters[CHAR].data.level is not None
    ok = Game()
    ok.login()
    assert len(ok.db.debug.unregistered_events) == 0


def test_completed_quests_are_recorded_and_refreshed_on_turn_in():
    g = Game()
    g.login()
    d = g.db.characters[CHAR].data
    assert lua_list(d.quests_done) == [7, 15, 783] and d.race_id == 4       # sorted ids
    g.lua.execute("MOCK.done = { 783, 7, 15, 12 }")
    g.mock.x = 0.61
    g.tick(15)                                   # nothing was turned in: not rescanned
    assert lua_list(g.db.characters[CHAR].data.quests_done) == [7, 15, 783]
    g.fire("QUEST_TURNED_IN", 12, 500, 0)
    g.mock.x = 0.63
    g.tick(15)
    assert lua_list(g.db.characters[CHAR].data.quests_done) == [7, 12, 15, 783]


def test_completed_quests_fall_back_to_the_older_api_or_stay_absent():
    g = Game()
    g.lua.execute("C_QuestLog.GetAllCompletedQuestIDs = nil; function GetQuestsCompleted() return { [40] = true, [9] = true } end")
    g.login()
    assert lua_list(g.db.characters[CHAR].data.quests_done) == [9, 40]
    none = Game()
    none.mock.doneBroken = True                  # neither works: everything else is still recorded
    none.login()
    d = none.db.characters[CHAR].data
    assert d.quests_done is None and len(lua_list(d.quests)) == 1


class Ev:
    def __init__(self, e):
        self.type, self.payload = e["event_type"], e["payload"]


def group_events(g):
    return [Ev(e) for e in g.events() if e["event_type"].startswith("GROUP_") or e["event_type"] == "MOB_KILLED"]


def test_group_session_from_join_to_leave():
    g = Game()
    g.login()
    assert not group_events(g)
    g.lua.execute('MOCK.grouped = true; MOCK.leader = true; '
                  'MOCK.party = { { name = "艾莉", class = "PRIEST", level = 23, guid = "Player-1-A" } }')
    g.fire("GROUP_ROSTER_UPDATE")
    g.fire("GROUP_ROSTER_UPDATE")                                  # repeated updates add nothing
    ev = group_events(g)
    assert [e.type for e in ev] == ["GROUP_JOINED"]
    joined = ev[0].payload
    gid = joined.group_id
    assert joined.size == 2 and joined.leader is True and joined.raid is False and joined.map_id == 1439
    m = lua_list(joined.members)
    assert (m[0].name, m[0]["class"], m[0].level) == ("艾莉", "PRIEST", 23)

    g.lua.execute('MOCK.party[2] = { name = "波波", class = "MAGE", level = 21, guid = "Player-1-B" }')
    g.fire("GROUP_ROSTER_UPDATE")
    mob = "Creature-0-1-0-1-547-000ABC"
    g.fire("PARTY_KILL", "Player-1-B", mob)                        # a group member's kill counts, with their name
    g.fire("PARTY_KILL", "Player-1-STRANGER", mob)                 # an outsider's does not
    g.mock.time += 600
    g.lua.execute('table.remove(MOCK.party, 1)')
    g.fire("GROUP_ROSTER_UPDATE")
    g.lua.execute('MOCK.grouped = false; MOCK.party = {}')
    g.fire("GROUP_ROSTER_UPDATE")
    ev = group_events(g)
    assert [e.type for e in ev] == ["GROUP_JOINED", "GROUP_MEMBER_JOINED", "MOB_KILLED", "GROUP_MEMBER_LEFT", "GROUP_LEFT"]
    assert ev[1].payload.name == "波波" and ev[1].payload.group_id == gid
    assert ev[2].payload.killed_by == "波波" and ev[2].payload.monster_id == 547
    assert ev[3].payload.name == "艾莉"
    assert ev[4].payload.group_id == gid and ev[4].payload.duration == 600
    g.fire("PARTY_KILL", "Player-1-B", mob)                        # no longer a group member
    assert len(group_events(g)) == 5


def test_group_survives_reload_and_names_still_loading():
    g = Game()
    g.login()
    g.lua.execute('MOCK.grouped = true; MOCK.party = { { name = "艾莉", class = "PRIEST", level = 23, guid = "Player-1-A" }, '
                  '{ name = "波波", class = "MAGE", level = 21, guid = "Player-1-B" } }')
    g.fire("GROUP_ROSTER_UPDATE")
    gid = group_events(g)[0].payload.group_id
    # right after a reload the client knows the group size but not every name yet
    g.lua.execute('MOCK.groupSize = 3; MOCK.party = { { name = "艾莉", class = "PRIEST", level = 23, guid = "Player-1-A" } }')
    g.load_addon()
    g.fire("PLAYER_LOGIN")
    assert [e.type for e in group_events(g)] == ["GROUP_JOINED"]   # same session, nobody "left"
    g.lua.execute('MOCK.party[2] = { name = "波波", class = "MAGE", level = 21, guid = "Player-1-B" }')
    g.fire("GROUP_ROSTER_UPDATE")
    assert [e.type for e in group_events(g)] == ["GROUP_JOINED"]
    # the group ended while logged out: closed at the next login
    g.lua.execute('MOCK.grouped = false; MOCK.party = {}; MOCK.groupSize = nil')
    g.load_addon()
    g.fire("PLAYER_LOGIN")
    ev = group_events(g)
    assert [e.type for e in ev] == ["GROUP_JOINED", "GROUP_LEFT"] and ev[1].payload.group_id == gid


def test_gear_details_and_stats():
    g = Game()
    g.lua.execute('MOCK.prices[3000] = 410; MOCK.bags[0][3] = { itemID = 3000, stackCount = 1, quality = 2, '
                  'hyperlink = "|Hitem:3000::::::::22|h[流浪者外衣]|h" }')
    g.login()
    d = g.db.characters[CHAR].data
    w = lua_list(d.equipment)[0]
    assert (w.slot, w.item_level, w.req_level, w.equip_loc, w.item_subtype, w.sell_price) == \
        (16, 21, 16, "INVTYPE_WEAPON", "匕首", 250)
    assert dict(w.stats) == {"agility": 3, "damage_per_second": 12.5}
    bag = {i.item_id: i for i in lua_list(d.bags["items"])}
    chest = bag[3000]
    assert (chest.name, chest.equip_loc, chest.item_level, chest.sell_price) == ("流浪者外衣", "INVTYPE_CHEST", 24, 410)
    assert dict(chest.stats) == {"armor": 88, "stamina": 5, "spirit": 4}
    assert bag[2589].equip_loc is None and bag[2589].stats is None and bag[2589].sell_price == 13   # not gear


def test_item_data_that_loads_late_is_picked_up():
    g = Game()
    g.lua.execute("MOCK.notLoaded = { [2140] = true }")
    g.login()
    w = lua_list(g.db.characters[CHAR].data.equipment)[0]
    assert w.item_id == 2140 and w.sell_price is None and w.stats is None      # recorded, details still missing
    g.lua.execute("MOCK.notLoaded = {}")
    g.fire("GET_ITEM_INFO_RECEIVED", 2140, True)
    g.mock.x = 0.61
    g.tick(15)
    w = lua_list(g.db.characters[CHAR].data.equipment)[0]
    assert w.sell_price == 250 and dict(w.stats)["agility"] == 3


def test_far_away_member_level_is_filled_in_later():
    g = Game()
    g.login()
    g.lua.execute('MOCK.grouped = true; MOCK.party = { { name = "鈴", class = "HUNTER", level = 0, guid = "Player-1-A" } }')
    g.fire("GROUP_ROSTER_UPDATE")
    g.lua.execute("MOCK.party[1].level = 24")
    g.fire("GROUP_ROSTER_UPDATE")
    g.fire("GROUP_ROSTER_UPDATE")                 # once is enough
    ev = [e for e in group_events(g) if e.type != "MOB_KILLED"]
    assert [e.type for e in ev] == ["GROUP_JOINED", "GROUP_MEMBER_JOINED"]
    assert (ev[1].payload.name, ev[1].payload.level, ev[1].payload.update) == ("鈴", 24, True)


def in_group(g, extra=""):
    g.login()
    g.lua.execute('MOCK.grouped = true; MOCK.party = { '
                  '{ name = "鈴", class = "HUNTER", level = 24, guid = "Player-1-A", pet = "Pet-0-1-A", x = 0.40, y = 0.50 }, '
                  '{ name = "波波", class = "MAGE", level = 21, guid = "Player-1-B" } }; MOCK.myPet = "Pet-0-1-ME"; ' + extra)
    g.fire("GROUP_ROSTER_UPDATE")
    return [e["payload"] for e in g.events() if e["event_type"] == "GROUP_JOINED"][0].group_id


def of(g, kind):
    return [e["payload"] for e in g.events() if e["event_type"] == kind]


def test_party_loot_deaths_and_level_ups():
    g = Game()
    gid = in_group(g)
    loot = "鈴獲得了物品: |cffffffff|Hitem:2589::::::::22:::::|h[亞麻布]|h|rx3。"
    g.fire("CHAT_MSG_LOOT", loot, "", "", "", "", "", 0, 0, "", 0, 0, "Player-1-A")
    g.fire("CHAT_MSG_LOOT", loot, "", "", "", "", "", 0, 0, "", 0, 0, "Player-1-STRANGER")     # not in the group
    pl = of(g, "PARTY_LOOT")
    assert len(pl) == 1 and (pl[0].looter, pl[0].item_id, pl[0].item_name, pl[0].count, pl[0].sell_price) == \
        ("鈴", 2589, "亞麻布", 3, 13)
    assert not of(g, "ITEM_LOOTED")                      # never mixed into the player's own loot

    g.lua.execute("MOCK.party[2].dead = true")
    g.fire("UNIT_HEALTH", "party2")
    g.fire("UNIT_HEALTH", "party2")                      # still dead: one event
    g.fire("UNIT_HEALTH", "target")                      # not a group unit
    died = of(g, "PARTY_MEMBER_DIED")
    assert [(d.name, d.group_id, d.map_id) for d in died] == [("波波", gid, 1439)]
    g.lua.execute("MOCK.party[2].dead = false")
    g.fire("UNIT_HEALTH", "party2")
    g.lua.execute("MOCK.party[2].dead = true")
    g.fire("UNIT_HEALTH", "party2")                      # died again after being revived
    assert len(of(g, "PARTY_MEMBER_DIED")) == 2

    g.lua.execute("MOCK.party[1].level = 25")
    g.fire("UNIT_LEVEL", "party1")
    g.fire("UNIT_LEVEL", "party1")
    up = of(g, "GROUP_MEMBER_LEVEL_UP")
    assert [(u.name, u.level) for u in up] == [("鈴", 25)]


def test_member_positions_only_when_they_move():
    g = Game()
    gid = in_group(g)
    g.tick(15)
    pos = of(g, "PARTY_POSITIONS")
    assert len(pos) == 1 and (pos[0].group_id, pos[0].map_id) == (gid, 1439)
    assert dict(pos[0].members["鈴"]) == {"x": 40.0, "y": 50.0} and pos[0].members["波波"] is None   # no position known
    g.tick(15)                                           # nobody moved
    assert len(of(g, "PARTY_POSITIONS")) == 1
    g.lua.execute("MOCK.party[1].x = 0.42")
    g.tick(15)
    assert len(of(g, "PARTY_POSITIONS")) == 2 and of(g, "PARTY_POSITIONS")[1].members["鈴"].x == 42.0
    g.lua.execute("MOCK.grouped = false; MOCK.party = {}")
    g.fire("GROUP_ROSTER_UPDATE")
    g.tick(15)
    assert len(of(g, "PARTY_POSITIONS")) == 2            # not while alone


def test_combat_log_is_not_used_and_pet_kills_count():
    g = Game()
    in_group(g)
    assert not g.lua.eval("MOCK.registered.COMBAT_LOG_EVENT_UNFILTERED")   # never registered: the client forbids it
    assert g.lua.eval("MOCK.registered.GROUP_ROSTER_UPDATE")
    g.fire("PLAYER_REGEN_DISABLED")
    g.fire("PLAYER_REGEN_ENABLED")
    assert not of(g, "GROUP_METER")
    mob = "Creature-0-1-0-1-547-000ABC"
    g.fire("PARTY_KILL", "Pet-0-1-A", mob)
    g.fire("PARTY_KILL", "Pet-0-1-ME", mob)
    assert [k.killed_by for k in of(g, "MOB_KILLED")] == ["鈴", None]


# someone who switched the automatic combat log off with the command
NO_AUTO = "AdventureCollectorDB = { settings = { combatLogAuto = false, combatLogAutoChosen = true } } "


def test_says_when_the_combat_log_is_off_on_coming_into_the_game_and_only_then():
    said = lambda g: [line for line in g.mock.out.values() if "戰鬥紀錄" in line]   # noqa: E731
    box = NO_AUTO + "StaticPopupDialogs = {} SHOWN = {} function StaticPopup_Show(which) SHOWN[#SHOWN + 1] = which end "
    g = Game()
    g.lua.execute(box)
    g.login()
    dialog = g.lua.eval("StaticPopupDialogs.ADVENTURECOLLECTOR_COMBATLOG")
    assert len(said(g)) == 1 and "請確認" in said(g)[0] and "沒有開" not in said(g)[0]   # asked, not asserted
    assert g.lua.eval("#SHOWN") == 1 and "請確認" in dialog.text         # and a dialog that asks too
    # Seen in the game: a while after the log is on the client answers "off" all the same.
    # So nothing asks again during play, whatever happens.
    g.mock.time += 3600
    g.fire("GROUP_JOINED")
    g.tick(60)
    assert len(said(g)) == 1 and g.lua.eval("#SHOWN") == 1 and g.mock.button.text.startswith("存檔")
    # saving reloads the interface: that is not coming into the game
    g = Game()
    g.lua.execute(box)
    g.load_addon()
    g.fire("PLAYER_ENTERING_WORLD", False, True)
    g.fire("PLAYER_LOGIN")
    assert not said(g) and g.lua.eval("#SHOWN") == 0
    assert "請確認" in g.slash("combatlog")[-1]                           # asked for: answered all the same
    # on already, told to keep quiet, or a client that will not say: nothing is said
    for prepare in ("MOCK.logging = true", "AdventureCollectorDB.settings.combatLogRemind = false", "MOCK.nologging = true"):
        g = Game()
        g.lua.execute(box + prepare)
        g.login()
        assert not said(g) and g.lua.eval("#SHOWN") == 0, prepare


def test_the_dialogs_button_switches_the_combat_log_on_and_never_off():
    box = NO_AUTO + "StaticPopupDialogs = {} function StaticPopup_Show() end function ChatFrame_OpenChat(t) TYPED = t end "
    last = lambda g: list(g.mock.out.values())[-1]                       # noqa: E731
    g = Game()
    g.lua.execute(box)
    g.login()
    dialog = g.lua.eval("StaticPopupDialogs.ADVENTURECOLLECTOR_COMBATLOG")
    dialog.OnAccept()
    assert g.mock.logging is True and "不用再輸入" in last(g) and g.lua.eval("TYPED") is None
    assert g.db.debug.combat_log_switch.answer == "true"
    # Seen in the game: the switch worked, the game still answered "off", the command was put in
    # the chat box, and pressing Enter switched the log off again. A switch the game took is on.
    g = Game()
    g.lua.execute(box + "LoggingCombat = function(on) if on then SWITCHED = true end return false end")
    g.login()
    g.lua.eval("StaticPopupDialogs.ADVENTURECOLLECTOR_COMBATLOG").OnAccept()
    assert g.lua.eval("SWITCHED") is True and g.lua.eval("TYPED") is None and "不用再輸入" in last(g)
    # only a client that refuses gets the command typed in for it
    g = Game()
    g.lua.execute(box + "LoggingCombat = function(on) if on ~= nil then error('refused') end return false end")
    g.login()
    dialog = g.lua.eval("StaticPopupDialogs.ADVENTURECOLLECTOR_COMBATLOG")
    dialog.OnAccept()
    assert g.lua.eval("TYPED") == "/combatlog" and "Enter" in last(g)
    dialog.OnAlt()                                                       # "do not remind me again"
    assert g.db.settings.combatLogRemind is False


def test_the_combat_log_is_switched_on_at_every_login():
    said = lambda g: [line for line in g.mock.out.values() if "戰鬥紀錄" in line]   # noqa: E731
    g = Game()                                                           # a new installation
    g.login()
    assert g.mock.logging is True and g.db.settings.combatLogAuto is True and "已開啟" in said(g)[-1]
    # Seen in the game: logged out for being idle, and back in without the log. 0.3.0 stored its
    # "off" default like a choice: that becomes on.
    g = Game()
    g.lua.execute("AdventureCollectorDB = { settings = { combatLogAuto = false } }")
    g.login()
    assert g.mock.logging is True and g.db.settings.combatLogAuto is True
    # The game may answer "on" while it is not, or "off" while it is: switched on all the same,
    # which changes nothing when it already was (only /combatlog toggles).
    g = Game()
    g.lua.execute("MOCK.logging = true")
    g.login()
    assert g.mock.logging is True
    # saving reloads the interface: switched on again, without a word
    g = Game()
    g.load_addon()
    g.fire("PLAYER_ENTERING_WORLD", False, True)
    g.fire("PLAYER_LOGIN")
    assert g.mock.logging is True and not said(g)
    # switched off with the command: kept off, and "on" brings it back whatever the state was
    g = Game()
    g.lua.execute(NO_AUTO)
    g.login()
    assert not g.mock.logging                                         # never switched
    g.slash("combatlog auto")
    assert g.mock.logging is True and g.db.settings.combatLogAuto is True
    g.slash("combatlog auto")
    assert g.db.settings.combatLogAuto is False and "combatlog on" in said(g)[-1]
    g.lua.execute("MOCK.logging = true")
    g.slash("combatlog on")
    g.slash("combatlog on")                                              # typed twice: still on
    assert g.mock.logging is True and g.db.settings.combatLogAuto is True


def test_the_name_probe_shows_every_value_the_name_calls_return():
    g = Game()
    g.login()
    g.lua.execute('UnitFullName = function(u) return "起承", "轉虫合", nil end '
                  'GetUnitName = function(u, full) if full then error("nope") end return "起承" end '
                  'GetPlayerInfoByGUID = nil')
    out = g.slash("names")
    lines = list(g.db.debug.names.lines.values())
    assert any(line.startswith("[player] UnitGUID = ") for line in lines)
    assert '  UnitFullName = "起承", "轉虫合", nil:nil' in lines            # every value, the trailing nil too
    assert any(line.startswith("  GetUnitName(true) = （錯誤：") for line in lines)
    assert '  GetUnitName(false) = "起承"' in lines
    assert "  GetPlayerInfoByGUID = （沒有這個函式）" in lines
    assert not any(line.startswith("[party1]") for line in lines)        # no group: no members asked about
    assert len(out) >= len(lines)                                         # and all of it in the chat


def test_blocked_calls_are_recorded_even_before_login():
    g = Game()
    g.load_addon()
    g.fire("ADDON_ACTION_FORBIDDEN", "AdventureCollector", "Frame:RegisterEvent()")    # during loading
    g.fire("ADDON_ACTION_FORBIDDEN", "SomeOtherAddon", "Whatever()")                   # not ours
    g.fire("PLAYER_LOGIN")
    assert dict(g.db.debug.blocked) == {"forbidden:Frame:RegisterEvent()": 1}
    assert g.db.settings.matePositions is not False      # an unrelated call switches nothing off
    g.lua.execute('MOCK.grouped = true; MOCK.party = { { name = "鈴", class = "HUNTER", level = 24, '
                  'guid = "Player-1-A", x = 0.40, y = 0.50 } }')
    g.fire("GROUP_ROSTER_UPDATE")
    g.tick(15)
    assert len(of(g, "PARTY_POSITIONS")) == 1
    g.fire("ADDON_ACTION_BLOCKED", "AdventureCollector", "C_Map.GetPlayerMapPosition()")
    g.lua.execute("MOCK.party[1].x = 0.45")
    g.tick(15)
    assert g.db.settings.matePositions is False and len(of(g, "PARTY_POSITIONS")) == 1
    assert len(dict(g.db.debug.blocked)) == 2


def test_loot_messages_say_how_the_item_arrived():
    g = Game()
    in_group(g)
    link = "|cffffffff|Hitem:2589::::::::22:::::|h[亞麻布]|h|rx5。"
    g.fire("CHAT_MSG_LOOT", "你拾取了物品：" + link, "", "", "", "", "", 0, 0, "", 0, 0, CHAR)
    g.fire("CHAT_MSG_LOOT", "你製造了：" + link, "", "", "", "", "", 0, 0, "", 0, 0, CHAR)
    g.fire("CHAT_MSG_LOOT", "你收到了物品：" + link, "", "", "", "", "", 0, 0, "", 0, 0, CHAR)
    assert [e.how for e in of(g, "ITEM_LOOTED")] == [None, "created", "received"]
    g.fire("CHAT_MSG_LOOT", "鈴收到了物品：" + link, "", "", "", "", "", 0, 0, "", 0, 0, "Player-1-A")
    g.fire("CHAT_MSG_LOOT", "鈴拾取了物品：" + link, "", "", "", "", "", 0, 0, "", 0, 0, "Player-1-A")
    assert [e.how for e in of(g, "PARTY_LOOT")] == ["received", None]
    # a roll for group loot is a choice, not a pick-up, whoever makes it
    roll = "|HlootHistory:3|h[戰利品]|h: 你選擇了貪婪：" + link
    g.fire("CHAT_MSG_LOOT", roll, "", "", "", "", "", 0, 0, "", 0, 0, CHAR)
    g.fire("CHAT_MSG_LOOT", roll, "", "", "", "", "", 0, 0, "", 0, 0, "Player-1-A")
    g.fire("CHAT_MSG_LOOT", roll)
    assert len(of(g, "ITEM_LOOTED")) == 3 and len(of(g, "PARTY_LOOT")) == 2


def test_the_bank_is_read_while_its_window_is_open_and_kept_afterwards():
    g = Game()
    g.login()
    assert g.db.characters[CHAR].data.bank is None                       # never stood at a banker
    g.lua.execute('MOCK.bags[-1] = { { itemID = 2589, stackCount = 20, quality = 1, itemName = "亞麻布" }, false } '
                  'MOCK.bags[5] = { { itemID = 2589, stackCount = 5, quality = 1, itemName = "亞麻布" }, '
                  '{ itemID = 4306, stackCount = 3, quality = 1, itemName = "絲綢" } }')
    g.tick(15)
    assert g.db.characters[CHAR].data.bank is None                       # in the game, but the window is shut
    g.fire("BANKFRAME_OPENED")
    assert "已記錄銀行：2 種物品" in list(g.mock.out.values())[-1]
    g.tick(60)
    bank = g.db.characters[CHAR].data.bank
    assert bank.slots == 4 and bank.seen_at == g.mock.time - 60
    assert {i.item_id: i.count for i in lua_list(bank["items"])} == {2589: 25, 4306: 3}
    assert {i.item_id for i in lua_list(g.db.characters[CHAR].data.bags["items"])} == {2589, 6948}   # bags untouched
    g.lua.execute("MOCK.bags[5][2].stackCount = 9")                      # something put in while it is open
    said = len(g.mock.out)
    g.fire("BAG_UPDATE_DELAYED")
    assert {i.item_id: i.count for i in lua_list(g.db.extra[CHAR].bank["items"])}[4306] == 9 and len(g.mock.out) == said
    # shut: the game no longer says what is in it, and what was seen stays, also after a reload
    g.fire("BANKFRAME_CLOSED")
    g.lua.execute("MOCK.bags[-1] = nil MOCK.bags[5] = nil")
    g.fire("BAG_UPDATE_DELAYED")
    g.tick(60)
    assert g.db.characters[CHAR].data.bank.slots == 4
    g.fire("BANKFRAME_OPENED")                                           # open, yet nothing readable: kept too
    assert g.db.extra[CHAR].bank.slots == 4 and "no slots" in g.db.debug.bank


THREAT_MOCK = r"""
local guid, name, exists = UnitGUID, UnitName, UnitExists
function UnitGUID(u) if u == "target" then return MOCK.targetGuid end return guid(u) end
function UnitName(u) if u == "target" then return MOCK.targetName end return name(u) end
function UnitExists(u)
    if u == "target" then return MOCK.targetGuid ~= nil end
    if u == "party1" then return MOCK.grouped end
    return exists(u)
end
function GetTime() return MOCK.clock end
-- isTanking, status, scaledPercent, rawPercent, threatValue, as the game answers
function UnitDetailedThreatSituation(u, t)
    local r = t == "target" and MOCK.threat[u]
    if not r then return nil end
    return r[1], r[2], r[3], r[4], r[5]
end
MOCK.clock, MOCK.threat = 1000, {}
"""


def threat_events(g):
    return [dict(e["payload"]) for e in g.events() if e["event_type"] == "THREAT"]


def test_threat_is_read_from_the_game_during_a_fight_and_kept_per_enemy():
    g = Game()
    g.login()
    g.lua.execute(THREAT_MOCK)
    g.mock.party[1] = g.lua.table_from({"name": "波波", "class": "WARRIOR", "level": 24, "guid": "Player-1-0000B0B0"})
    g.mock.grouped = True
    g.lua.execute('MOCK.targetGuid = "Creature-0-1-1-1-1234-00000A" MOCK.targetName = "灰霧戰士"')
    g.fire("PLAYER_TARGET_CHANGED")
    g.fire("PLAYER_REGEN_DISABLED")
    g.lua.execute('MOCK.threat.player = { true, 3, 100, 255, 120 } MOCK.threat.party1 = { false, 0, 50, 45, 60 }')
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")
    g.lua.execute('MOCK.clock = 1000.2 MOCK.threat.player = { true, 3, 100, 100, 150 }')
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")        # too soon after the last reading: held back
    g.fire("UNIT_THREAT_LIST_UPDATE", "nameplate3")    # another enemy's list: not the target
    g.lua.execute('MOCK.clock = 1003 MOCK.threat.player = { false, 1, 95, 105, 300 } '
                  'MOCK.threat.party1 = { true, 3, 100, 100, 310 }')
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")        # 波波 takes it over
    g.lua.execute('MOCK.clock = 1003.1 MOCK.threat.party1 = { true, 3, 100, 100, 330 }')
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")        # held back, written at the end
    g.fire("PLAYER_REGEN_ENABLED")
    [t] = threat_events(g)
    assert (t["mob_guid"], t["mob_name"]) == ("Creature-0-1-1-1-1234-00000A", "灰霧戰士")
    units = [dict(u) for u in t["units"].values()]
    assert [u["name"] for u in units] == ["", "波波"] and units[1]["guid"] == "Player-1-0000B0B0"
    assert t["samples"].split(";") == ["0.0,1,120,100,100,3", "0.0,2,60,50,45,0", "3.0,1,300,95,105,1",
                                       "3.0,2,310,100,100,3", "3.1,2,330,100,100,3"]
    assert t.get("cut") is None
    assert g.db.debug.threat["values"] == 8 and g.db.debug.threat.fights == 1 and g.db.debug.threat.api is True
    # out of combat nothing is read, and a fight without readings leaves no THREAT event
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")
    g.lua.execute("MOCK.threat = {}")
    g.fire("PLAYER_REGEN_DISABLED")
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")
    g.fire("PLAYER_REGEN_ENABLED")
    assert len(threat_events(g)) == 1
    assert "仇恨讀取" in g.slash("threat")[-2]


def test_secret_threat_values_are_left_out_and_counted():
    g = Game()
    g.login()
    g.lua.execute(THREAT_MOCK)
    g.lua.execute('MOCK.secret = "S" MOCK.targetGuid = "S" MOCK.targetName = "S"')
    g.fire("PLAYER_TARGET_CHANGED")
    g.fire("PLAYER_REGEN_DISABLED")
    g.lua.execute('MOCK.threat.player = { true, 3, 100, 100, 80 }')    # the target hidden, the figures not
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")
    g.lua.execute('MOCK.clock = 1002 MOCK.threat.player = { true, 3, 100, 100, "S" }')
    g.fire("UNIT_THREAT_LIST_UPDATE", "target")
    g.fire("PLAYER_REGEN_ENABLED")
    [t] = threat_events(g)
    assert t.get("mob_guid") is None and t.get("mob_name") is None and t["samples"] == "0.0,1,80,100,100,3"
    d = g.db.debug.threat
    assert d.secret == 1 and d.secret_mob == 3 and d["values"] == 1


TRADE_MOCK = r"""
MOCK.mine, MOCK.theirs, MOCK.myMoney, MOCK.theirMoney = {}, {}, 0, 0
local name, guid, class = UnitName, UnitGUID, UnitClass
function UnitName(u) if u == "NPC" then return "波波" end return name(u) end
function UnitGUID(u) if u == "NPC" then return "Player-1-0000B0B0" end return guid(u) end
function UnitClass(u) if u == "NPC" then return "戰士", "WARRIOR", 1 end return class(u) end
MAX_TRADE_ITEMS = 7
ERR_TRADE_COMPLETE, ERR_TRADE_CANCELLED = "交易完成。", "交易取消。"
local function info(t) return function(i) local e = t[i] if not e then return nil end return e[1], 1, e[2], e[3], e[4], e[5] end end
local function link(t) return function(i) local e = t[i] return e and ("|Hitem:" .. e[6] .. "::|h[" .. e[1] .. "]|h") or nil end end
GetTradePlayerItemInfo = function(i) return info(MOCK.mine)(i) end
GetTradeTargetItemInfo = function(i) return info(MOCK.theirs)(i) end
GetTradePlayerItemLink = function(i) return link(MOCK.mine)(i) end
GetTradeTargetItemLink = function(i) return link(MOCK.theirs)(i) end
function GetPlayerTradeMoney() return MOCK.myMoney end
function GetTargetTradeMoney() return MOCK.theirMoney end
"""


def trades(g):
    return [dict(e["payload"]) for e in g.events() if e["event_type"] == "TRADE_COMPLETED"]


def test_a_completed_trade_is_recorded_with_both_sides():
    g = Game()
    g.login()
    g.lua.execute(TRADE_MOCK)
    g.fire("TRADE_SHOW")
    # name, count, quality, 5th, 6th (the enchantment is 5th on the player's side, 6th on theirs), item id
    g.lua.execute('MOCK.mine[1] = { "亞麻布", 20, 1, nil, nil, 2589 } MOCK.myMoney = 150 '
                  'MOCK.theirs[2] = { "銅礦石", 5, 1, true, nil, 2770 } '
                  'MOCK.theirs[7] = { "皮甲護手", 1, 2, true, "附魔手套 - 敏捷", 3000 }')
    g.fire("TRADE_PLAYER_ITEM_CHANGED", 1)
    g.fire("TRADE_TARGET_ITEM_CHANGED", 2)
    g.fire("TRADE_ACCEPT_UPDATE", 1, 0)
    # as the trade goes through the window empties before the game says it is done
    g.lua.execute("MOCK.mine, MOCK.theirs, MOCK.myMoney = {}, {}, 0")
    g.fire("TRADE_PLAYER_ITEM_CHANGED", 1)
    g.fire("TRADE_CLOSED")
    g.fire("UI_INFO_MESSAGE", 0, "交易完成。")
    [t] = trades(g)
    assert (t["with"], t["with_guid"], t["with_class"]) == ("波波", "Player-1-0000B0B0", "WARRIOR")
    gave, got = dict(t["gave"]), dict(t["got"])
    assert gave["money"] == 150 and [dict(i) for i in gave["items"].values()] == [
        {"item_id": 2589, "name": "亞麻布", "count": 20, "quality": 1}]
    assert got["money"] == 0 and [dict(i)["name"] for i in got["items"].values()] == ["銅礦石"]
    assert dict(got["not_traded"])["enchantment"] == "附魔手套 - 敏捷"
    assert g.db.debug.trade.done == 1 and "已記錄和 波波 的交易" in list(g.mock.out.values())[-1]


def test_cancelled_or_changed_trades():
    g = Game()
    g.login()
    g.lua.execute(TRADE_MOCK)
    g.fire("TRADE_SHOW")
    g.lua.execute('MOCK.mine[1] = { "亞麻布", 20, 1, nil, nil, 2589 }')
    g.fire("TRADE_PLAYER_ITEM_CHANGED", 1)
    g.fire("UI_INFO_MESSAGE", 0, "交易取消。")
    g.fire("TRADE_CLOSED")
    assert trades(g) == [] and g.db.debug.trade.cancelled == 1
    # both offer money and both press Trade: the game refuses it with an error, nothing is recorded
    g.fire("TRADE_SHOW")
    g.lua.execute('MOCK.myMoney, MOCK.theirMoney = 17, 15')
    g.fire("TRADE_MONEY_CHANGED")
    g.fire("TRADE_ACCEPT_UPDATE", 1, 0)
    g.fire("TRADE_ACCEPT_UPDATE", 1, 1)
    g.fire("UI_ERROR_MESSAGE", 0, "只有一方可以交易金錢。")
    g.fire("TRADE_CLOSED")
    assert trades(g) == [] and g.db.debug.trade.failed == 1
    # pressed, then the other side changed their offer (the press is undone), then both pressed;
    # the window shuts first and "trade complete" comes a moment after
    g.lua.execute('MOCK.myMoney, MOCK.theirMoney = 0, 0')
    g.fire("TRADE_SHOW")
    g.fire("TRADE_ACCEPT_UPDATE", 1, 0)
    g.lua.execute('MOCK.theirMoney = 500')
    g.fire("TRADE_MONEY_CHANGED")
    g.fire("TRADE_ACCEPT_UPDATE", 0, 0)
    g.fire("TRADE_ACCEPT_UPDATE", 1, 1)
    g.fire("TRADE_CLOSED")
    g.fire("UI_INFO_MESSAGE", 0, "交易完成。")
    g.fire("UI_INFO_MESSAGE", 0, "交易完成。")             # said twice: still one trade
    [t] = trades(g)
    assert dict(t["got"])["money"] == 500 and g.db.debug.trade.done == 1


def test_weather_is_kept_when_it_turns_and_in_the_snapshot():
    g = Game()
    g.lua.execute('MOCK.weather = { type = 1, intensity = 0.4321 }'
                  ' C_Weather = { GetCurrentWeather = function() return MOCK.weather end }')
    g.login()
    weather = [e for e in g.events() if e["event_type"] == "WEATHER_CHANGED"]
    assert len(weather) == 1                                   # found at login
    p = dict(weather[0]["payload"])
    assert p["weather"] == "rain" and p["weather_type"] == 1 and p["intensity"] == 0.43
    assert p["map_id"] == 1439 and p["zone_name"] == "黑海岸"
    snap = g.db.characters["Player-1234-00ABCDEF"].data
    assert snap.weather == "rain" and snap.weather_intensity == 0.43

    g.mock.weather.intensity = 0.5                             # a small change: not an event
    g.fire("WEATHER_CHANGED")
    g.mock.time += 30
    g.mock.weather.intensity = 0.9                             # a big one, but too soon
    g.fire("WEATHER_CHANGED")
    assert types(g).count("WEATHER_CHANGED") == 1
    assert g.db.characters["Player-1234-00ABCDEF"].data.weather_intensity == 0.9   # the snapshot follows
    g.mock.time += 60
    g.fire("WEATHER_CHANGED")                                  # big and a minute on: kept
    assert types(g).count("WEATHER_CHANGED") == 2

    g.lua.execute('MOCK.weather = { type = 2, intensity = 0.2 }')
    g.fire("WEATHER_CHANGED")                                  # it turns: kept at once
    last = dict([e for e in g.events() if e["event_type"] == "WEATHER_CHANGED"][-1]["payload"])
    assert last["weather"] == "snow" and last["previous"] == "rain"
    assert any("天氣: 雪" in line for line in g.slash(""))


def test_no_weather_on_a_client_without_it():
    g = Game()
    g.login()
    g.fire("WEATHER_CHANGED")
    assert "WEATHER_CHANGED" not in types(g)
    assert g.db.characters["Player-1234-00ABCDEF"].data.weather is None


def test_weather_told_before_the_zone_is_known_waits_for_it():
    g = Game()
    g.login()
    g.lua.execute('MOCK.later = {} C_Timer.After = function(_, f) MOCK.later[#MOCK.later + 1] = f end'
                  ' C_Weather = { GetCurrentWeather = function() return { type = 0, intensity = 0 } end }'
                  ' MOCK.zone = ""')
    g.fire("WEATHER_CHANGED")
    g.fire("WEATHER_CHANGED")                                  # asked twice: one retry only
    assert "WEATHER_CHANGED" not in types(g) and len(g.mock.later) == 1
    g.mock.zone = "暴風城"
    g.mock.later[1]()
    p = dict([e for e in g.events() if e["event_type"] == "WEATHER_CHANGED"][0]["payload"])
    assert p["weather"] == "clear" and p["zone_name"] == "暴風城"


def test_the_spirit_let_go_and_living_again_are_written_down():
    g = Game()
    in_group(g)
    kinds = ("PLAYER_DIED", "SPIRIT_RELEASED", "PLAYER_REVIVED")
    mine = lambda: [(e["event_type"], e["payload"].ghost) for e in g.events() if e["event_type"] in kinds]
    g.fire("PLAYER_ALIVE")                               # at login the game says this too: nobody died
    assert mine() == []
    # died, let the spirit go, ran back to the body
    g.fire("PLAYER_DEAD")
    g.lua.execute("MOCK.ghost = true")
    g.fire("PLAYER_ALIVE")
    g.fire("PLAYER_ALIVE")                               # said twice: written once
    g.lua.execute("MOCK.ghost = false")
    g.fire("PLAYER_UNGHOST")
    assert mine() == [("PLAYER_DIED", None), ("SPIRIT_RELEASED", None), ("PLAYER_REVIVED", True)]
    assert of(g, "SPIRIT_RELEASED")[0].map_id == 1439    # with the place, like the death
    # died and was raised where the body lay
    g.fire("PLAYER_DEAD")
    g.fire("PLAYER_ALIVE")
    g.fire("PLAYER_ALIVE")                               # alive already: nothing more
    assert mine()[3:] == [("PLAYER_DIED", None), ("PLAYER_REVIVED", False)]

    # the others of the party: seen on their unit
    mates = lambda: [(e["event_type"][13:], e["payload"].name, e["payload"].ghost) for e in g.events() if e["event_type"].startswith("PARTY_MEMBER_")]
    g.lua.execute("MOCK.party[2].dead = true")
    g.fire("UNIT_HEALTH", "party2")
    g.lua.execute("MOCK.party[2].ghost = true")
    g.fire("UNIT_HEALTH", "party2")
    g.fire("UNIT_HEALTH", "party2")
    g.lua.execute("MOCK.party[2].dead = false; MOCK.party[2].ghost = false")
    g.fire("UNIT_HEALTH", "party2")
    assert mates() == [("DIED", "波波", None), ("RELEASED", "波波", None), ("REVIVED", "波波", True)]
    g.lua.execute("MOCK.party[1].dead = true")
    g.fire("UNIT_HEALTH", "party1")
    g.lua.execute("MOCK.party[1].dead = false")
    g.fire("UNIT_HEALTH", "party1")                      # raised on the spot
    assert mates()[3:] == [("DIED", "鈴", None), ("REVIVED", "鈴", False)]


def test_members_carry_race_sex_and_pet_and_pets_are_written_when_called():
    g = Game()
    g.lua.execute('function UnitSex(unit) return unit == "party2" and 3 or 2 end'
                  ' function UnitRace(unit) if unit == "party1" then return "牛頭人", "Tauren", 6 end'
                  ' return "夜精靈", "NightElf", 4 end'
                  ' local un = UnitName function UnitName(unit)'
                  '   if unit == "partypet1" then return "灰牙" end if unit == "pet" then return MOCK.petName end'
                  '   return un(unit) end'
                  ' function UnitCreatureFamily(unit) if unit == "partypet1" then return "狼" end'
                  '   if unit == "pet" and MOCK.petName then return "豹" end end')
    in_group(g)
    members = {m.name: dict(m) for m in of(g, "GROUP_JOINED")[0].members.values()}
    assert members["鈴"]["race"] == "Tauren" and members["鈴"]["sex"] == "male"
    assert dict(members["鈴"]["pet"]) == {"name": "灰牙", "family": "狼"}
    assert members["波波"]["sex"] == "female" and members["波波"].get("pet") is None
    assert g.db.characters["Player-1234-00ABCDEF"].data.sex == "male"
    g.tick()
    pets = [dict(p) for p in of(g, "PET_SUMMONED")]
    assert [(p["owner"], p["pet_name"], p["family"]) for p in pets] == [("鈴", "灰牙", "狼")]
    g.mock.petName = "小黑"
    g.fire("UNIT_PET", "player")
    g.tick()                                                   # seen once, not again every tick
    mine = [dict(p) for p in of(g, "PET_SUMMONED")][1:]
    assert len(mine) == 1 and mine[0]["owner"] == "測試德魯伊" and mine[0]["family"] == "豹" and mine[0]["mine"]


def test_samples_say_how_the_player_gets_about_and_events_the_game_time():
    g = Game()
    g.lua.execute('function GetGameTime() return 21, 5 end MOCK.swim = false'
                  ' function IsSwimming() return MOCK.swim end function IsFlying() return false end')
    g.login()
    first = [dict(e["payload"]) for e in g.events() if e["event_type"] == "LOCATION_SAMPLE"][0]
    assert "swimming" not in first and "mounted" not in first           # on foot: nothing more
    g.mock.swim = True
    g.tick()                                                   # standing still, but now in the water
    samples = [dict(e["payload"]) for e in g.events() if e["event_type"] == "LOCATION_SAMPLE"]
    assert len(samples) == 2 and samples[1]["swimming"] is True
    g.fire("PLAYER_LEVEL_UP", 25)
    g.fire("QUEST_ACCEPTED", 12)
    assert dict(of(g, "QUEST_ACCEPTED")[0])["game_time"] == "21:05"
    assert g.db.characters["Player-1234-00ABCDEF"].data.game_time == "21:05"


def test_boss_lines_are_kept_in_instances_and_groups_only():
    g = Game()
    g.login()
    guid = "Creature-0-1-2-3-639-0000AB"
    g.fire("CHAT_MSG_MONSTER_YELL", "你們會死在這裡！", "范克里夫", "", "", "", "", 0, 0, "", 0, 1, guid)
    assert "NPC_SPEECH" not in types(g)                        # out in the world, alone: not kept
    g.mock.instance = "死亡礦坑"
    g.fire("CHAT_MSG_MONSTER_YELL", "你們會死在這裡！", "范克里夫", "", "", "", "", 0, 0, "", 0, 1, guid)
    g.fire("CHAT_MSG_MONSTER_YELL", "你們會死在這裡！", "范克里夫", "", "", "", "", 0, 0, "", 0, 2, guid)
    g.fire("CHAT_MSG_MONSTER_EMOTE", "%s變得狂暴了！", "范克里夫", "", "", "", "", 0, 0, "", 0, 3, guid)
    g.fire("RAID_BOSS_EMOTE", "|TInterface\\Icons\\x:20|t |cffff0000小心|r火焰！", "范克里夫")
    lines = [dict(p) for p in of(g, "NPC_SPEECH")]
    assert [(p["kind"], p["text"]) for p in lines] == [("yell", "你們會死在這裡！"), ("emote", "范克里夫變得狂暴了！"),
                                                       ("boss_emote", "小心火焰！")]
    assert lines[0]["speaker"] == "范克里夫" and lines[0]["npc_id"] == 639
    g.slash("npc off")
    g.mock.time += 60
    g.fire("CHAT_MSG_MONSTER_SAY", "別的話", "范克里夫")
    assert len(of(g, "NPC_SPEECH")) == 3


NPC_WINDOW = """
local guid, name = UnitGUID, UnitName
UnitGUID = function(u) if u == "npc" then return MOCK.npcGuid end return guid(u) end
UnitName = function(u) if u == "npc" then return MOCK.npcName end return name(u) end
GetSubZoneText = function() return MOCK.subzone or "" end
C_TooltipInfo = { GetUnit = function(u) return { lines = { { leftText = MOCK.npcName }, { leftText = MOCK.npcTitle } } } end }
C_GossipInfo = { GetText = function() return MOCK.said end }
function GetQuestID() return 9 end
function GetTitleText() return "第一步" end
function GetQuestText() return "去找雕像，測試德魯伊。" end
function GetObjectiveText() return "找到雕像。" end
function GetProgressText() return "找到了嗎？" end
function GetRewardText() return "做得好！" end
function GetGreetingText() return "需要幫忙嗎？" end
function ItemTextGetItem() return "西部荒野的歷史" end
function ItemTextGetText() return MOCK.page end
function ItemTextGetPage() return MOCK.pageNo end
MOCK.npcGuid, MOCK.npcName, MOCK.npcTitle = "Creature-0-1-2-3-235-0000AB", "薩爾瑪·薩丁", "<廚師>"
MOCK.subzone = "薩丁農場"
"""


def test_the_game_s_own_texts_are_kept_once_a_session():
    g = Game()
    g.login()
    g.lua.execute(NPC_WINDOW)
    g.lua.execute('MOCK.said = "你好，旅行者。"')
    g.fire("GOSSIP_SHOW")
    g.fire("GOSSIP_SHOW")                                     # the same window again: written once
    g.fire("QUEST_GREETING")
    g.fire("QUEST_DETAIL")
    g.fire("QUEST_PROGRESS")
    g.fire("QUEST_COMPLETE")
    g.lua.execute('MOCK.page, MOCK.pageNo = "第一頁。", 1')
    g.fire("ITEM_TEXT_READY")
    g.lua.execute('MOCK.page, MOCK.pageNo = "第二頁。", 2')
    g.fire("ITEM_TEXT_READY")
    g.fire("MERCHANT_SHOW")
    guid = "Creature-0-1-2-3-547-0000AB"
    g.fire("CHAT_MSG_MONSTER_SAY", "滾開！", "巨型血牙野豬", "", "", "", "", 0, 0, "", 0, 1, guid)   # out in the world, alone
    texts = [dict(p) for p in of(g, "GAME_TEXT")]
    assert [(p["kind"], p["text"]) for p in texts] == [
        ("gossip", "你好，旅行者。"), ("greeting", "需要幫忙嗎？"), ("quest_detail", "去找雕像，測試德魯伊。\n\n找到雕像。"),
        ("quest_progress", "找到了嗎？"), ("quest_reward", "做得好！"), ("book", "第一頁。"), ("book", "第二頁。"), ("say", "滾開！")]
    assert texts[0]["npc_id"] == 235 and texts[0]["npc_name"] == "薩爾瑪·薩丁" and texts[0]["sub_name"] == "廚師"
    assert texts[0]["subzone"] == "薩丁農場" and texts[0]["zone_name"] == "黑海岸"
    assert texts[2]["quest_id"] == 9 and texts[2]["quest_name"] == "第一步"
    assert texts[6]["item"] == "西部荒野的歷史" and texts[6]["page"] == 2 and "npc_id" not in texts[6]
    assert texts[7]["npc_id"] == 547 and texts[7]["npc_name"] == "巨型血牙野豬"
    assert "NPC_SPEECH" not in types(g)
    shop = dict(of(g, "NPC_INTERACTION")[0])
    assert shop["sub_name"] == "廚師" and shop["subzone"] == "薩丁農場"
    g.lua.execute('MOCK.npcTitle = "等級 10"')                 # no title: the line under the name is its level
    g.mock.time += 120
    g.fire("MERCHANT_SHOW")
    assert "sub_name" not in dict(of(g, "NPC_INTERACTION")[1])
    g.slash("npc off")
    g.lua.execute('MOCK.said = "別的話"')
    g.fire("GOSSIP_SHOW")
    assert len(of(g, "GAME_TEXT")) == 8


def test_loot_rolls_are_written_once_when_over():
    g = Game()
    in_group(g)
    g.lua.execute('''MOCK.drop = { lootListKey = 4, itemHyperlink = "|cff1eff00|Hitem:2169::::|h[蜘蛛之劍]|h|r", startTime = 77,
        rollInfos = { { playerName = "波波", playerClass = "MAGE", state = 0, roll = 98, isWinner = true },
                      { playerName = "測試德魯伊", playerClass = "DRUID", state = 3, roll = 41, isSelf = true },
                      { playerName = "鈴", playerClass = "HUNTER", state = 5 } } }
        C_LootHistory = { GetSortedInfoForDrop = function() return MOCK.drop end }''')
    g.fire("LOOT_HISTORY_UPDATE_DROP", 1, 4)                   # nobody has won yet: not written
    assert "LOOT_ROLL" not in types(g)
    g.lua.execute('MOCK.drop.winner = MOCK.drop.rollInfos[1]')
    g.fire("LOOT_HISTORY_UPDATE_DROP", 1, 4)
    g.load_addon()                                             # a /reload asks the history again
    g.fire("PLAYER_LOGIN")
    g.fire("LOOT_HISTORY_UPDATE_DROP", 1, 4)
    rolls = of(g, "LOOT_ROLL")
    assert len(rolls) == 1
    r = dict(rolls[0])
    assert r["item_id"] == 2169 and r["item_name"] == "蜘蛛之劍" and r["winner"] == "波波" and r["winner_roll"] == 98
    each = [dict(x) for x in r["rolls"].values()]
    assert [(x["name"], x["choice"], x.get("roll")) for x in each] == [("波波", "need", 98), ("測試德魯伊", "greed", 41),
                                                                       ("鈴", "pass", None)]


def test_money_changes_say_why():
    g = Game()
    g.lua.execute('MOCK.money = 10000 function GetMoney() return MOCK.money end MOCK.repair = 0'
                  ' function GetRepairAllCost() return MOCK.repair, MOCK.repair > 0 end'
                  ' local t = 0 function GetTime() return MOCK.time end')
    g.login()

    def spend(delta):
        g.mock.money += delta
        g.fire("PLAYER_MONEY")
        return dict(of(g, "MONEY_CHANGED")[-1]).get("reason")

    g.mock.repair = 400
    g.fire("MERCHANT_SHOW")
    g.mock.repair = 0
    assert spend(-400) == "repair"
    assert spend(-50) == "buy" and spend(30) == "sell"
    g.fire("MERCHANT_CLOSED")
    g.mock.time += 10
    g.fire("TAXIMAP_OPENED")
    g.fire("TAXIMAP_CLOSED")
    assert spend(-120) == "flight"                             # told just after the window closed
    g.mock.time += 10
    g.fire("CHAT_MSG_MONEY", "你拾取了 3 銀")
    assert spend(300) == "loot"
    g.mock.time += 10
    g.fire("QUEST_TURNED_IN", 12, 100, 500)
    assert spend(500) == "quest"
    g.mock.time += 10
    assert spend(-7) is None                                   # nothing says why


def test_quests_keep_their_text_and_their_goals_moving_on():
    g = Game()
    g.lua.execute('''MOCK.have = 3
        C_QuestLog.GetLogIndexForQuestID = function() return 2 end
        C_QuestLog.GetSelectedQuest = function() return MOCK.sel end
        C_QuestLog.SetSelectedQuest = function(id) MOCK.sel = id end
        function GetQuestLogQuestText() if MOCK.sel == 12 then return "迪菲亞兄弟會在搗亂。", "殺死 15 個迪菲亞盜賊。" end end
        C_QuestLog.GetQuestObjectives = function() return { { text = "迪菲亞盜賊：" .. MOCK.have .. "/15",
            numFulfilled = MOCK.have, numRequired = 15, finished = false } } end''')
    g.login()
    g.mock.sel = 99
    g.fire("QUEST_ACCEPTED", 12)
    q = dict(of(g, "QUEST_ACCEPTED")[0])
    assert q["description"] == "迪菲亞兄弟會在搗亂。" and q["objectives_text"] == "殺死 15 個迪菲亞盜賊。"
    assert dict(q["objectives"][1])["need"] == 15
    assert g.mock.sel == 99                                    # the player's own choice is put back
    g.fire("QUEST_LOG_UPDATE")                                 # first look: remembered, not written
    assert "QUEST_PROGRESS" not in types(g)
    g.mock.have = 4
    g.fire("QUEST_LOG_UPDATE")
    g.fire("QUEST_LOG_UPDATE")
    p = [dict(x) for x in of(g, "QUEST_PROGRESS")]
    assert len(p) == 1 and p[0]["have"] == 4 and p[0]["need"] == 15 and p[0]["quest_name"] == "人民軍"


def test_inside_an_inn_the_zone_is_the_map_not_the_inn():
    g = Game()
    g.login()
    g.lua.execute("""
        C_Map.GetMapInfo = function(id)
            if id == 1429 then return { name = "艾爾文森林", mapType = 3 } end
            return { name = "黑澗深淵", mapType = 4 }
        end
    """)
    g.mock.map, g.mock.zone = 1429, "獅王之傲旅店"          # the game's zone text inside the inn
    g.fire("ZONE_CHANGED_NEW_AREA")
    [z] = [e for e in g.events() if e["event_type"] == "ZONE_CHANGED"]
    assert z["payload"]["zone_name"] == "艾爾文森林"
    g.mock.map, g.mock.zone, g.mock.instance = 221, "黑澗深淵", True    # an instance keeps the game's word
    g.fire("ZONE_CHANGED_NEW_AREA")
    assert [e for e in g.events() if e["event_type"] == "ZONE_CHANGED"][-1]["payload"]["zone_name"] == "黑澗深淵"


BOOK = r"""
Enum = Enum or {}
Enum.SpellBookSpellBank = { Player = 0, Pet = 1 }
local LINES = {
    { name = "一般", itemIndexOffset = 0, numSpellBookItems = 3, isGuild = false, shouldHide = false },
    { name = "平衡", itemIndexOffset = 3, numSpellBookItems = 2, isGuild = false, shouldHide = false },
    { name = "公會", itemIndexOffset = 5, numSpellBookItems = 1, isGuild = true, shouldHide = false },
}
local ITEMS = {
    { itemType = 1, actionID = 6603, spellID = 6603, name = "自動攻擊", subName = "", isPassive = false },
    { itemType = 1, actionID = 2382, spellID = 2382, name = "閃避", subName = "", isPassive = true },
    { itemType = 4, actionID = 9, name = "傳送門", subName = "" },                        -- a flyout
    { itemType = 1, actionID = 5176, spellID = 5176, name = "憤怒", subName = "等級 3", isPassive = false },
    { itemType = 2, actionID = 8921, spellID = 8921, name = "月火術", subName = "等級 1" },  -- not learned yet
    { itemType = 1, actionID = 1, spellID = 1, name = "公會技能", subName = "" },
}
C_SpellBook = {
    GetNumSpellBookSkillLines = function() return #LINES end,
    GetSpellBookSkillLineInfo = function(i) return LINES[i] end,
    GetSpellBookItemInfo = function(i, bank) return bank == 0 and ITEMS[i] or nil end,
}
C_Spell = C_Spell or {}
C_Spell.GetSpellName = function(id) return id == 8921 and "月火術" or nil end
C_Spell.GetSpellSubtext = function(id) return id == 8921 and "等級 1" or nil end
"""


def test_the_spell_book_and_spells_learned():
    g = Game()
    g.lua.execute(BOOK)
    g.login()
    d = g.db.characters[CHAR].data
    assert [(s.name, s.line, s.rank, s.passive) for s in lua_list(d.spells)] == [
        ("自動攻擊", "一般", None, None), ("閃避", "一般", None, True), ("憤怒", "平衡", "等級 3", None)]
    g.fire("LEARNED_SPELL_IN_SKILL_LINE", 8921, 2, False)
    [e] = [e for e in g.events() if e["event_type"] == "SPELL_LEARNED"]
    assert (e["payload"]["spell_id"], e["payload"]["name"], e["payload"]["rank"]) == (8921, "月火術", "等級 1")


def test_a_position_carries_how_far_was_gone_since_the_one_before_and_where_the_way_turned():
    # the map is 2000 yards across and 3000 down here (wowmock's world); looked at twice a second, 3.5 yards a look
    g = Game(world=True)
    g.login()
    walk = lambda dx, dy, looks: [(setattr(g.mock, "x", g.mock.x + dx / 2000), setattr(g.mock, "y", g.mock.y + dy / 3000),
                                   g.mock.fast(), g.mock.fast()) for _ in range(looks)]
    walk(0, 0, 2)                                   # where the way begins
    walk(3.5, 0, 30)                                # 105 yards east
    walk(0, 3.5, 30)                                # then 105 yards south
    g.tick(10)
    loc = dict(g.events()[-1]["payload"])
    assert g.events()[-1]["event_type"] == "LOCATION_SAMPLE" and g.db.settings.locationInterval == 10
    moved, path = dict(loc["moved"]), list(loc["path"].values())
    assert abs(moved["walk"] - 210) < 3 and set(moved) == {"walk"}
    corner = (round((0.538 + 105 / 2000) * 100, 2), 75.1)
    assert len(path) == 2 and abs(path[0] - corner[0]) < 0.3 and abs(path[1] - corner[1]) < 0.3     # the turn, once
    # taken: the next one starts again; a flight is counted as taxi and its way not kept
    g.mock.taxi = True
    walk(15, 0, 20)
    g.mock.taxi = False
    g.tick(10)
    loc = dict(g.events()[-1]["payload"])
    assert set(dict(loc["moved"])) == {"taxi"} and abs(dict(loc["moved"])["taxi"] - 300) < 3 and loc.get("path") is None
    # a jump (a portal) is no way at all
    g.mock.x += 0.4
    walk(0, 0, 2)
    g.tick(10)
    assert dict(g.events()[-1]["payload"]).get("moved") is None


def test_the_way_gone_faster_than_running_is_also_counted_as_walk_fast():
    # 7 yards a second is running; a cat or travel form (or a ghost wolf) goes about 10: that part is walk_fast too
    g = Game(world=True)
    g.login()
    walk = lambda yards, looks: [(setattr(g.mock, "x", g.mock.x + yards / 2000), g.mock.fast(), g.mock.fast()) for _ in range(looks)]
    walk(0, 2)
    g.mock.speed = 7
    walk(3.5, 20)                                   # 70 yards running
    g.mock.speed = 9.8
    walk(4.9, 20)                                   # 98 yards in travel form
    g.mock.speed = None                             # the game not saying: told by the steps themselves
    walk(5, 10)                                     # 50 yards at 10 a second
    walk(3.5, 10)                                   # 35 at 7
    g.tick(10)
    moved = dict(dict(g.events()[-1]["payload"])["moved"])
    assert abs(moved["walk"] - 253) < 3                 # all of it, as before
    assert abs(moved["walk_fast"] - 148) < 3            # the travel form's and the fast steps'


def test_the_15_second_default_of_older_versions_becomes_10():
    g = Game()
    g.lua.execute('AdventureCollectorDB = { settings = { locationInterval = 15, minMove = 0.5 } }')
    g.login()
    assert g.db.settings.locationInterval == 10


GEAR = """
MOCK.equip[7] = { 273647, "|cff1eff00|Hitem:273647:15::::::::22:::::|h[座狼皮護腿]|h|r" }   -- enchanted
local SETS = {
    [3] = { "坦克裝", 134400, 3, true, 2, 2, 0, 0, 0, { [7] = 273647, [16] = 2140 } },
    [5] = { "採集裝", 134401, 5, false, 3, 1, 1, 1, 0, { [16] = 2140, [17] = 0 } },
}
C_EquipmentSet = {
    GetEquipmentSetIDs = function() return { 3, 5 } end,
    GetEquipmentSetInfo = function(id) local s = SETS[id] return s[1], s[2], s[3], s[4], s[5], s[6], s[7], s[8], s[9] end,
    GetItemIDs = function(id) return SETS[id][10] end,
}
C_Item = C_Item or {}
C_Item.GetItemNameByID = function(id) return ({ [273647] = "座狼皮護腿", [2140] = "雕花匕首" })[id] end
"""
TIP = """
C_TooltipInfo = { GetInventoryItem = function(unit, slot)
    if slot ~= 7 then return { lines = {} } end
    return { lines = { { type = 0, leftText = "座狼皮護腿" }, { type = 15, leftText = "附魔：+8 敏捷" } } }
end }
"""


def test_equipment_sets_a_set_put_on_and_an_enchant_on_worn_gear():
    g = Game()
    g.lua.execute(GEAR + TIP)
    g.login()
    d = g.db.characters[CHAR].data
    sets = lua_list(d.equipment_sets)
    assert [(s.set_id, s.name, s.equipped, s.pieces, s.worn, s.in_bags, s.lost) for s in sets] == [
        (3, "坦克裝", True, 2, 2, 0, 0), (5, "採集裝", False, 3, 1, 1, 1)]
    assert [(x.slot, x.item_id, x.name) for x in lua_list(sets[0].slots)] == [(7, 273647, "座狼皮護腿"), (16, 2140, "雕花匕首")]
    assert [x.slot for x in lua_list(sets[1].slots)] == [16]                         # an empty slot (0) left out
    legs = next(e for e in lua_list(d.equipment) if e.slot == 7)
    dagger = next(e for e in lua_list(d.equipment) if e.slot == 16)
    assert (legs.enchant_id, legs.enchant) == (15, "附魔：+8 敏捷")
    assert dagger.enchant_id is None and dagger.enchant is None                      # not enchanted
    g.fire("EQUIPMENT_SWAP_FINISHED", True, 5)
    g.fire("EQUIPMENT_SWAP_FINISHED", False, 3)                                      # failed: not noted
    [e] = [e for e in g.events() if e["event_type"] == "EQUIPMENT_SET_SWAPPED"]
    assert (e["payload"]["set_id"], e["payload"]["name"]) == (5, "採集裝")


def test_an_enchant_without_tooltip_data_still_says_there_is_one():
    g = Game()
    g.lua.execute(GEAR)                                  # no C_TooltipInfo: the hidden tooltip is tried, and may say nothing
    g.login()
    legs = next(e for e in lua_list(g.db.characters[CHAR].data.equipment) if e.slot == 7)
    assert legs.enchant_id == 15


def test_an_enchant_on_gear_in_the_bags_and_enchanted_pieces_kept_apart():
    g = Game()
    g.lua.execute(GEAR + """
local bare = { itemID = 273647, stackCount = 1, quality = 2, itemName = "座狼皮護腿",
               hyperlink = "|cff1eff00|Hitem:273647::::::::22:::::|h[座狼皮護腿]|h|r" }
local enchanted = { itemID = 273647, stackCount = 1, quality = 2, itemName = "座狼皮護腿",
                    hyperlink = "|cff1eff00|Hitem:273647:15::::::::22:::::|h[座狼皮護腿]|h|r" }
table.insert(MOCK.bags[0], bare); table.insert(MOCK.bags[0], enchanted)
local slotOf = #MOCK.bags[0]
C_TooltipInfo = { GetBagItem = function(bag, slot)
    if bag == 0 and slot == slotOf then return { lines = { { type = 15, leftText = "附魔：+8 敏捷" } } } end
    return { lines = {} }
end, GetInventoryItem = function() return { lines = {} } end }
""")
    g.login()
    legs = [i for i in lua_list(g.db.characters[CHAR].data.bags["items"]) if i.item_id == 273647]
    assert sorted(((i.enchant_id or 0), i.enchant, i.count) for i in legs) == [(0, None, 1), (15, "附魔：+8 敏捷", 1)]


def test_an_items_tooltip_words_are_kept_with_its_entry_and_read_once():
    """擊中時可能：… and the rest of what an item's tooltip says, line by line with the right-hand words and colour,
    on the worn piece and on what is in the bags; each item is read once, not at every scan."""
    g = Game()
    g.lua.execute(GEAR + """
ASKED, WORN = 0, 0
local function c(r, g, b) return { r = r, g = g, b = b } end
C_TooltipInfo = { GetInventoryItem = function() WORN = WORN + 1 return { lines = {} } end, GetBagItem = function() return { lines = {} } end,
  GetHyperlink = function(link)
    ASKED = ASKED + 1
    if not link:find("item:2140") then return { lines = { { leftText = "座狼皮護腿", leftColor = c(0.12, 1, 0) } } } end
    return { lines = {
        { leftText = "黑暗威脅", leftColor = c(0, 0.44, 0.87) },
        { leftText = "單手", rightText = "匕首", leftColor = c(1, 1, 1) },
        { leftText = "擊中時可能： 對敵人射出一支暗影箭，並造成77點暗影傷害。", leftColor = c(0.12, 1, 0) },
    } }
  end }
C_Item.GetItemInfo = function(ref) return "x" end
""")
    g.login()
    dagger = next(e for e in lua_list(g.db.characters[CHAR].data.equipment) if e.slot == 16)
    lines = [(x.l, x.r, x.c) for x in lua_list(dagger.tip)]
    assert lines == [("黑暗威脅", None, "0070de"), ("單手", "匕首", "ffffff"),
                     ("擊中時可能： 對敵人射出一支暗影箭，並造成77點暗影傷害。", None, "1fff00")]
    asked, worn = g.lua.eval("ASKED"), g.lua.eval("WORN")
    g.fire("PLAYER_EQUIPMENT_CHANGED", 1, False)
    g.tick(60)
    assert g.lua.eval("WORN") > worn                        # the gear was looked at again
    assert g.lua.eval("ASKED") == asked                     # but each tooltip read once

def test_a_set_saved_while_standing_still_is_in_the_snapshot_at_once():
    """A set saved again (another piece in it) was only read at the next position sample: standing still, a minute
    on, so /reload within the minute saved the set as it was before. Now the snapshot is taken again straight away."""
    g = Game()
    g.lua.execute(GEAR)
    g.login()
    first = lua_list(g.db.characters[CHAR].data.equipment_sets)
    assert [x.item_id for x in lua_list(first[1].slots)] == [2140]
    g.lua.execute(
        "local f = C_EquipmentSet.GetItemIDs; C_EquipmentSet.GetItemIDs = function(id) "
        "if id == 5 then return { [3] = 5964, [16] = 2140 } end return f(id) end")
    g.fire("EQUIPMENT_SETS_CHANGED")                    # no moving, no tick: only the set saved
    again = lua_list(g.db.characters[CHAR].data.equipment_sets)
    assert [x.item_id for x in lua_list(again[1].slots)] == [5964, 2140]

def test_how_an_item_binds_and_whether_this_copy_is_bound_are_kept():
    """bind_type from the item's info (2 = 裝備後綁定) on every entry; `bound` on what is worn and on each bag entry,
    a bound copy kept apart from an unbound one of the same item (that one can still be sold or given)."""
    g = Game()
    g.lua.execute(GEAR + """
MOCK.binds = { [2140] = 2, [2589] = 0 }
MOCK.boundSlots = { [16] = true }
MOCK.bags[0] = { { itemID = 2140, stackCount = 1, quality = 2, hyperlink = "|Hitem:2140|h[匕首]|h", isBound = true },
                 { itemID = 2140, stackCount = 1, quality = 2, hyperlink = "|Hitem:2140|h[匕首]|h", isBound = false },
                 { itemID = 2140, stackCount = 1, quality = 2, hyperlink = "|Hitem:2140|h[匕首]|h", isBound = false },
                 { itemID = 2589, stackCount = 5, quality = 1, itemName = "亞麻布", isBound = false } }
""")
    g.login()
    data = g.db.characters[CHAR].data
    dagger = next(e for e in lua_list(data.equipment) if e.slot == 16)
    assert (dagger.bind_type, dagger.bound) == (2, True)
    bags = sorted(((e.item_id, e.bound, e.count, e.bind_type) for e in lua_list(data.bags["items"])), key=str)
    assert bags == [(2140, False, 2, 2), (2140, True, 1, 2), (2589, False, 5, 0)]


def test_the_mount_ridden_is_named_from_its_buff_and_its_reins_in_the_bags_and_kept():
    """On a mount the samples say which one (the buff without an end whose name the reins in the bags carry);
    a sprint (a buff with an end, not mounted) names nothing; each mount ridden is kept on the snapshot."""
    g = Game()
    g.lua.execute("""
BUFFS = {}
function UnitBuff(unit, i) local b = BUFFS[i] if b then return b[1], nil, 0, nil, b[2], 0, "player", nil, nil, b[3] end end
table.insert(MOCK.bags[0], { itemID = 2411, stackCount = 1, quality = 1, itemName = "黑色戰馬的韁繩" })
MOUNTED = false
function IsMounted() return MOUNTED end
""")
    g.login()
    g.lua.execute('BUFFS = { { "疾奔", 15, 1850 } }')        # sprinting: fast, but on foot
    g.mock.x = 0.56
    g.tick(15)
    assert "mount" not in dict(g.events()[-1]["payload"]) and not dict(g.events()[-1]["payload"]).get("mounted")
    g.lua.execute('BUFFS = { { "印記", 1800, 1126 }, { "黑色戰馬", 0, 470 } } MOUNTED = true')
    g.mock.x = 0.58
    g.tick(15)
    p = dict(g.events()[-1]["payload"])
    assert (p["mounted"], p["mount"], p["mount_spell"]) == (True, "黑色戰馬", 470)
    d = g.db.characters[CHAR].data
    assert d.mount == "黑色戰馬" and [(m.name, m.spell) for m in lua_list(d.mounts)] == [("黑色戰馬", 470)]
    g.lua.execute("MOUNTED = false BUFFS = {}")
    g.mock.x = 0.60
    g.tick(15)
    d = g.db.characters[CHAR].data
    assert d.mount is None and [m.name for m in lua_list(d.mounts)] == ["黑色戰馬"]       # kept after getting off


def test_the_mount_journal_names_the_active_mount_where_the_client_has_one():
    g = Game()
    g.lua.execute("""
function IsMounted() return true end
C_MountJournal = { GetMountIDs = function() return { 7, 9 } end,
  GetMountInfoByID = function(id) if id == 9 then return "雷霆蜥蜴", 458, 1, true end return "棕色馬", 457, 1, false end }
""")
    g.login()
    p = dict(next(e for e in g.events() if e["event_type"] == "LOCATION_SAMPLE")["payload"])
    assert (p["mount"], p["mount_spell"]) == ("雷霆蜥蜴", 458)


def test_the_fast_part_says_what_made_it_fast_travel_form_cat_or_dash():
    """Of walk_fast (addon 0.4.19): walk_travel in 旅行形態, walk_cat in 獵豹形態, walk_dash under 疾奔; a cat
    dashing counts in both; the sample names the form."""
    g = Game(world=True)
    g.lua.execute("""
FORM, BUFFS = 0, {}
function GetShapeshiftForm() return FORM end
function GetShapeshiftFormInfo(i) local f = ({ [2] = { "旅行形態", 783 }, [3] = { "獵豹形態", 768 } })[i] return nil, f[1], nil, f[2] end
function UnitBuff(unit, i) local b = BUFFS[i] if b then return b[1], nil, 0, nil, 15, 0, "player", nil, nil, b[2] end end
""")
    g.login()
    walk = lambda yards, looks: [(setattr(g.mock, "x", g.mock.x + yards / 2000), g.mock.fast(), g.mock.fast()) for _ in range(looks)]
    walk(0, 2)
    g.mock.speed = 9.8
    g.lua.execute("FORM = 2")
    walk(4.9, 20)                                   # 98 yards in travel form
    g.lua.execute('FORM = 3 BUFFS = { { "疾奔", 1850 } }')
    g.mock.speed = 10.5
    walk(5.25, 20)                                  # 105 yards a cat dashing
    g.lua.execute("FORM, BUFFS = 0, {}")
    g.mock.speed = 7
    walk(3.5, 10)                                   # 35 yards running
    g.lua.execute("FORM = 3")
    g.tick(10)
    p = dict(g.events()[-1]["payload"])
    moved = dict(p["moved"])
    assert abs(moved["walk_fast"] - 203) < 6
    assert abs(moved["walk_travel"] - 98) < 6 and abs(moved["walk_cat"] - 105) < 6 and abs(moved["walk_dash"] - 105) < 6
    assert p["form"] == "獵豹形態"


def _auto(g):
    return [dict(e["payload"]) for e in g.events() if e["event_type"] == "AUTO_SCREENSHOT"]


def test_auto_screenshots_are_off_by_default_and_take_the_moments_of_their_level():
    """自動截圖 (BETA): off unless turned on; 偶爾 by default. A big moment is always taken; a smaller one only
    with the gap since the last picture; moments of a lower level not at all."""
    g = Game()
    g.login()
    g.fire("PLAYER_LEVEL_UP", 25)
    assert _auto(g) == [] and not g.lua.eval("MOCK.shots")
    assert g.db.settings.autoShotLevel == "some"
    g.lua.eval("SlashCmdList.ADVENTURECOLLECTOR")("autoshot on")
    g.fire("PLAYER_LEVEL_UP", 26)
    shots = _auto(g)
    assert [list(s["reasons"].values()) for s in shots] == [["升到 26 級"]] and g.lua.eval("MOCK.shots") == 1
    g.fire("QUEST_TURNED_IN", 12, 900, 250)            # 經常 only
    g.mock.map, g.mock.zone = 1440, "梣谷"
    g.fire("ZONE_CHANGED_NEW_AREA")                     # 偶爾, but within 5 minutes of the last picture
    assert len(_auto(g)) == 1
    g.tick(300)
    g.mock.map, g.mock.zone = 1441, "石爪山脈"
    g.fire("ZONE_CHANGED_NEW_AREA")
    assert list(_auto(g)[-1]["reasons"].values()) == ["第一次來到 石爪山脈"]
    g.tick(300)
    g.mock.map, g.mock.zone = 1440, "梣谷"              # seen already (while held back by the gap)
    g.fire("ZONE_CHANGED_NEW_AREA")
    assert len(_auto(g)) == 2


def test_auto_screenshots_wait_out_a_fight_and_keep_to_the_days_cap():
    g = Game()
    g.login()
    g.lua.eval("SlashCmdList.ADVENTURECOLLECTOR")("autoshot often")
    g.lua.eval("SlashCmdList.ADVENTURECOLLECTOR")("autoshot clean ui")        # the timers are held here: no hiding
    assert g.db.settings.autoShot and g.db.settings.autoShotLevel == "often"
    g.lua.execute("MOCK.combat = true; LATER = {}; NOW_AFTER = C_Timer.After; "
                  "C_Timer.After = function(s, f) LATER[#LATER + 1] = f end")
    run = "local f = table.remove(LATER, 1); if f then MOCK.time = MOCK.time + 1; f() end"
    g.fire("PLAYER_LEVEL_UP", 25)
    for _ in range(5):
        g.lua.execute(run)
    assert _auto(g) == []                                # still fighting: held
    g.lua.execute("MOCK.combat = false")
    g.lua.execute(run)
    assert list(_auto(g)[0]["reasons"].values()) == ["升到 25 級"]   # taken once the fight is over
    extra = g.lua.eval("AdventureCollectorDB.extra")
    cid = next(iter(dict(extra)))
    extra[cid].autoShots = g.lua.table(day=g.lua.eval('date("%Y-%m-%d")'), n=100)
    g.lua.execute("C_Timer.After = function(s, f) f() end")
    g.tick(120)
    g.fire("QUEST_TURNED_IN", 12, 900, 250)            # over the cap: only big ones now
    assert len(_auto(g)) == 1
    g.fire("PLAYER_LEVEL_UP", 26)
    assert len(_auto(g)) == 2


def test_auto_screenshots_hide_the_interface_as_chosen():
    """自動判斷: a level up (about the character) is taken clean, loot (about what happened) with the interface;
    保留介面 keeps it always; 乾淨截圖 hides it always. A clean one says its own line, not 乾淨截圖完成."""
    g = Game()
    g.login()
    slash = g.lua.eval("SlashCmdList.ADVENTURECOLLECTOR")
    slash("autoshot big")
    assert g.db.settings.autoShotClean == "auto"
    g.fire("PLAYER_LEVEL_UP", 25)
    assert _auto(g)[-1].get("clean") is True and types(g)[-1] == "CLEAN_SCREENSHOT"
    slash("autoshot clean ui")
    g.fire("PLAYER_LEVEL_UP", 26)
    assert _auto(g)[-1].get("clean") is None and types(g)[-1] == "AUTO_SCREENSHOT"
    slash("autoshot clean clean")
    g.fire("PLAYER_LEVEL_UP", 27)
    assert _auto(g)[-1].get("clean") is True


def test_auto_screenshot_choices_written_by_the_sync_program_are_taken_when_newer():
    """Settings.lua (written by the sync program) carries 自動截圖 chosen there or on another computer: taken at
    login when chosen later than here; a choice made here since stays."""
    g = Game()
    g.lua.execute('AdventureCollectorRemote = { autoShot = { on = true, level = "often", clean = "ui", at = 1700000000 } }')
    g.login()
    s = g.db.settings
    assert (s.autoShot, s.autoShotLevel, s.autoShotClean, s.autoShotAt) == (True, "often", "ui", 1700000000)
    g.lua.eval("SlashCmdList.ADVENTURECOLLECTOR")("autoshot big")       # chosen here afterwards
    assert s.autoShotAt == g.lua.eval("MOCK.time")
    g.login()                                                            # /reload: the older remote is not taken again
    assert g.db.settings.autoShotLevel == "big"


def test_a_player_of_the_other_faction_is_written_down_once_with_race_and_class():
    g = Game()
    g.login()
    n = len(g.events())
    foe = "Player-4-00F0E"
    g.lua.execute(f"""
        local guid, name, faction, player = UnitGUID, UnitName, UnitFactionGroup, UnitIsPlayer
        MOCK.foe = {{ guid = "{foe}", name = "兇狠獸人", faction = "Horde" }}
        local function it(u) return (u == "target" or u == "mouseover") and MOCK.foe or nil end
        UnitGUID = function(u) local f = it(u) if f then return f.guid end return guid(u) end
        UnitName = function(u) local f = it(u) if f then return f.name, f.realm end return name(u) end
        UnitFactionGroup = function(u) local f = it(u) if f then return f.faction, "部落" end return faction(u) end
        UnitIsPlayer = function(u) return it(u) ~= nil or u == "player" end
        UnitIsEnemy = function(_, u) return it(u) ~= nil end
        UnitRace = function(u) if it(u) then return "獸人", "Orc", 2 end return "夜精靈", "NightElf", 4 end
        UnitClass = function(u) if it(u) then return "盜賊", "ROGUE", 4 end return "德魯伊", "DRUID", 11 end
        UnitLevel = function(u) if it(u) then return MOCK.foe.level or 30 end return MOCK.level end
        UnitSex = function() return 2 end
    """)
    g.fire("PLAYER_TARGET_CHANGED")
    g.fire("UPDATE_MOUSEOVER_UNIT")                                # the same player again: not written twice
    g.lua.execute("MOCK.foe.level = 31")
    g.fire("UPDATE_MOUSEOVER_UNIT")                                # but a new level is
    g.lua.execute('MOCK.foe = { guid = "Player-4-00A11", name = "同盟友", faction = "Alliance" }')
    g.fire("PLAYER_TARGET_CHANGED")                                # one's own faction: nothing
    g.lua.execute('MOCK.foe = { guid = "Player-4-00F0E", name = "兇狠獸人", faction = "Horde", level = 31 }')
    g.fire("PARTY_KILL", CHAR, foe)
    ev = [(e["event_type"], dict(e["payload"])) for e in g.events()[n:]]
    assert [t for t, _ in ev] == ["ENEMY_PLAYER_SEEN", "ENEMY_PLAYER_SEEN", "ENEMY_PLAYER_KILLED"]
    seen = ev[0][1]
    assert (seen["name"], seen["faction"], seen["race_file"], seen["class_file"], seen["level"], seen["sex"]) == \
        ("兇狠獸人", "Horde", "Orc", "ROGUE", 30, "male")
    assert seen["hostile"] is True and seen["map_id"] == 1439 and ev[1][1]["level"] == 31
    kill = ev[2][1]
    assert (kill["victim_name"], kill["class"], kill["race"], kill["level"], kill["faction"]) == ("兇狠獸人", "盜賊", "獸人", 31, "Horde")


def test_pvptest_reads_the_target_of_any_faction_and_writes_nothing():
    """/adventure pvptest: the other faction's reading tried on the target, one's own faction too; printed only."""
    g = Game()
    g.login()
    n = len(g.events())
    g.lua.execute("""
        MOCK.said = {}
        print = function(s) MOCK.said[#MOCK.said + 1] = s end
        local guid, name, player = UnitGUID, UnitName, UnitIsPlayer
        local function it(u) return u == "target" and MOCK.foe or nil end
        UnitGUID = function(u) local f = it(u) if f then return f.guid end return guid(u) end
        UnitName = function(u) local f = it(u) if f then return f.name end return name(u) end
        UnitFactionGroup = function(u) return "Alliance", "聯盟" end
        UnitIsPlayer = function(u) return it(u) ~= nil or u == "player" end
        UnitRace = function() return "人類", "Human", 1 end
        UnitClass = function() return "法師", "MAGE", 8 end
        UnitLevel = function() return 25 end
    """)
    slash = g.lua.eval("SlashCmdList.ADVENTURECOLLECTOR")
    slash("pvptest")                                                 # no target
    g.lua.execute('MOCK.foe = { guid = "Player-4-00B22", name = "同盟友" }')
    g.fire("PLAYER_TARGET_CHANGED")                                  # one's own faction: still not written
    slash("pvptest")
    said = [str(s) for s in g.lua.eval("MOCK.said").values()]
    assert "不是玩家" in said[0]
    line = next(s for s in said if "同盟友" in s)
    assert "人類" in line and "法師" in line and "等級 25" in line and "同陣營" in line
    assert "已記下 0 個" in said[-1]
    assert len(g.events()) == n
