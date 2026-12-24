from datetime import datetime, timezone

from conftest import AUTH, READ_TOKEN

READ = {"Authorization": f"Bearer {READ_TOKEN}"}


def snapshot(client, cid="c1", **extra):
    data = {"name": "小德", "level": 22, "class": "DRUID", "money": 30908, "equipment": [
        {"slot": 5, "item_id": 2041, "name": "西部荒野外套", "quality": 2, "item_level": 20, "req_level": 15,
         "item_type": "護甲", "item_subtype": "皮甲", "equip_loc": "INVTYPE_CHEST", "sell_price": 300,
         "stats": {"armor": 70, "stamina": 3, "spirit": 5}, "durability": 90, "durability_max": 90},
        {"slot": 11, "item_id": 50, "name": "舊戒指", "item_level": 10, "equip_loc": "INVTYPE_FINGER",
         "stats": {"stamina": 1}}],
        "bags": {"slots": 16, "free": 9, "items": [
            {"item_id": 3000, "name": "流浪者外衣", "count": 1, "quality": 2, "item_level": 24, "req_level": 19,
             "item_type": "護甲", "item_subtype": "皮甲", "equip_loc": "INVTYPE_CHEST", "sell_price": 410,
             "stats": {"armor": 88, "stamina": 5, "agility": 2}},
            {"item_id": 3001, "name": "鎖甲胸鎧", "count": 1, "quality": 2, "item_level": 26, "req_level": 20,
             "item_subtype": "鎖甲", "equip_loc": "INVTYPE_CHEST", "sell_price": 500, "stats": {"armor": 160}},
            {"item_id": 3002, "name": "高等手套", "count": 1, "item_level": 30, "req_level": 25,
             "item_subtype": "皮甲", "equip_loc": "INVTYPE_HAND", "stats": {"armor": 50}},
            {"item_id": 3003, "name": "新戒指", "count": 1, "item_level": 18, "equip_loc": "INVTYPE_FINGER",
             "stats": {"stamina": 3}},
            {"item_id": 3004, "name": "木盾", "count": 1, "item_subtype": "盾牌", "equip_loc": "INVTYPE_SHIELD"},
            {"item_id": 3005, "name": "短劍", "count": 1, "item_level": 20, "equip_loc": "INVTYPE_WEAPON",
             "stats": {"damage_per_second": 9.5}},
            {"item_id": 1, "name": "破牙", "count": 4, "quality": 0, "sell_price": 25},
            {"item_id": 2, "name": "輕皮", "count": 10, "quality": 1, "sell_price": 15}]}}
    data.update(extra)
    r = client.put(f"/api/v1/characters/{cid}/snapshot", headers=AUTH,
                   json={"captured_at": datetime.now(timezone.utc).isoformat(), "device_id": "mac", "data": data})
    assert r.status_code == 200


def test_items_endpoint_has_stats_values_and_comparisons(client):
    snapshot(client)
    r = client.get("/api/v1/characters/c1/items", headers=READ).json()
    assert (r["level"], r["class"], r["bag_free"], r["has_stats"]) == (22, "DRUID", 9, True)
    assert r["bag_value"] == 410 + 500 + 100 + 150 and r["junk_value"] == 100
    chest = r["equipment"][0]
    assert (chest["slot_name"], chest["name"], chest["item_level"], chest["subtype"], chest["sell_price"]) == \
        ("胸部", "西部荒野外套", 20, "皮甲", 300)
    assert chest["stats"] == {"armor": 70, "stamina": 3, "spirit": 5}
    assert [b["name"] for b in r["bags"]][:2] == ["鎖甲胸鎧", "流浪者外衣"]            # most valuable first
    by = {c["item"]["name"]: c for c in r["comparisons"]}
    up = by["流浪者外衣"]
    assert up["usable"] is True and up["slot_name"] == "胸部" and up["equipped"]["name"] == "西部荒野外套"
    assert up["stat_diff"] == {"armor": 18, "stamina": 2, "agility": 2, "spirit": -5} and up["item_level_diff"] == 4
    assert by["鎖甲胸鎧"]["usable"] is False and "鎖甲" in by["鎖甲胸鎧"]["note"]          # druids wear leather
    assert by["高等手套"]["usable"] is False and by["高等手套"]["note"] == "需要 25 級"
    assert by["新戒指"]["slot_name"] == "戒指二" and by["新戒指"]["equipped"] is None      # the empty ring slot
    assert by["木盾"]["usable"] is False
    assert by["短劍"]["usable"] is None and by["短劍"]["equipped"] is None                 # weapon skill unknown
    assert "破牙" not in by and "輕皮" not in by                                          # not wearable


def test_items_without_stats_from_an_old_addon(client):
    data_eq = [{"slot": 5, "item_id": 2041, "durability": 90, "durability_max": 90}]
    snapshot(client, "old", equipment=data_eq, bags={"slots": 16, "free": 15, "items": [
        {"item_id": 2, "name": "輕皮", "count": 10, "quality": 1}]})
    r = client.get("/api/v1/characters/old/items", headers=READ).json()
    assert r["has_stats"] is False and r["bag_value"] is None and r["comparisons"] == []
    assert r["equipment"][0]["stats"] is None and r["equipment"][0]["name"] is None


def test_items_endpoint_access(client):
    snapshot(client, "c1")
    snapshot(client, "c2")
    assert client.get("/api/v1/characters/c1/items").status_code == 401
    assert client.get("/api/v1/characters/nobody/items", headers=READ).status_code == 404
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    S = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/v1/characters/c1/items", headers=S).status_code == 200
    assert client.get("/api/v1/characters/c2/items", headers=S).status_code == 403


def test_voice_gear_and_compare(client):
    snapshot(client)
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    text = client.get(f"/voice?t={tok}&show=gear,compare").text
    assert "胸部：西部荒野外套，物品等級 20，皮甲，護甲 70、耐力 3、精神 5，耐久 90/90，賣店 3銀" in text
    assert "流浪者外衣（胸部，物品等級 24，皮甲）：換掉身上的 西部荒野外套 會變成：護甲 +18、敏捷 +2、耐力 +2、精神 -5" in text
    assert "鎖甲胸鎧（胸部，物品等級 26，鎖甲）：不能裝備，這個職業現在不能穿鎖甲" in text
    assert "新戒指（戒指二，物品等級 18）：這個部位目前是空的，屬性：耐力 3" in text
    assert "短劍" in text and "武器能不能用要看是否學過該武器技能" in text
    only = client.get(f"/voice?t={tok}&show=compare&q=戒指").text
    assert "新戒指" in only and "流浪者外衣" not in only


def test_two_handed_main_hand_blocks_the_off_hand(client):
    snapshot(client, "th", equipment=[
        {"slot": 16, "item_id": 9, "name": "橡木槌", "item_level": 21, "equip_loc": "INVTYPE_2HWEAPON",
         "stats": {"damage_per_second": 13.71, "strength": 5}}],
        bags={"slots": 16, "free": 10, "items": [
            {"item_id": 20, "name": "粉塵包", "count": 1, "equip_loc": "INVTYPE_HOLDABLE", "stats": {"spirit": 1}},
            {"item_id": 21, "name": "短劍", "count": 1, "item_level": 20, "equip_loc": "INVTYPE_WEAPON",
             "stats": {"damage_per_second": 9.5}}]})
    by = {c["item"]["name"]: c for c in client.get("/api/v1/characters/th/items", headers=READ).json()["comparisons"]}
    assert by["粉塵包"]["slot_name"] == "副手" and "雙手武器" in by["粉塵包"]["note"]
    sword = by["短劍"]                              # a one-hander is compared with the main hand
    assert sword["slot_name"] == "主手" and sword["equipped"]["name"] == "橡木槌"
    assert sword["stat_diff"] == {"damage_per_second": -4.21, "strength": -5}


def test_the_bank_as_it_was_last_seen(client):
    snapshot(client, "c2")
    assert client.get("/api/v1/characters/c2/bank", headers=READ).json()["bank"] is None      # never opened
    assert client.get("/api/v1/characters/c2/items", headers=READ).json()["bank"] is None
    snapshot(client, bank={"slots": 30, "free": 27, "seen_at": 1795000000, "items": [
        {"item_id": 2, "name": "輕皮", "count": 40, "quality": 1, "sell_price": 15},
        {"item_id": 3000, "name": "流浪者外衣", "count": 1, "quality": 2, "item_level": 24, "sell_price": 410,
         "stats": {"armor": 88}},
        {"item_id": 9, "name": "任務信件", "count": 1, "quality": 1}]})
    r = client.get("/api/v1/characters/c1/bank", headers=READ).json()
    bank = r["bank"]
    assert (bank["slots"], bank["free"], bank["value"], bank["seen_at"]) == (30, 27, 1010, "2026-11-18T11:06:40Z")
    assert [(i["name"], i["count"], i["value"]) for i in bank["items"]] == [
        ("流浪者外衣", 1, 410), ("輕皮", 40, 600), ("任務信件", 1, 0)]                      # best quality first
    assert client.get("/api/v1/characters/c1/items", headers=READ).json()["bank"] == bank
    # limited to the character a token is for, like everything else about a character
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    S = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/v1/characters/c1/bank", headers=S).status_code == 200
    assert client.get("/api/v1/characters/c2/bank", headers=S).status_code == 403
    assert client.get("/api/v1/characters/c1/bank").status_code == 401
    assert "/api/v1/characters/{character_id}/bank" in client.get("/openapi.json").json()["paths"]


def test_trades_are_listed_with_both_sides(client):
    snapshot(client)
    snapshot(client, "c2")
    def trade(n, minute, who, gave, got):
        return {"event_id": f"c1:t{n}", "character_id": "c1", "event_type": "TRADE_COMPLETED",
                "timestamp": f"2026-11-20T12:{minute:02d}:00Z",
                "payload": {"with": who, "with_class": "WARRIOR", "with_level": 24, "gave": gave, "got": got, "zone_name": "赤脊山"}}
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": [
        trade(1, 0, "波波", {"money": 150, "items": [{"item_id": 2589, "name": "亞麻布", "count": 20}]}, {"money": 0, "items": []}),
        trade(2, 5, "艾莉", {"money": 0, "items": []}, {"money": 500, "items": [{"item_id": 2770, "name": "銅礦石", "count": 5}]})]})
    r = client.get("/api/v1/characters/c1/trades", headers=READ).json()["trades"]
    assert [t["with"] for t in r] == ["艾莉", "波波"] and r[1]["gave"]["items"][0]["name"] == "亞麻布"
    assert [t["with"] for t in client.get("/api/v1/characters/c1/trades?with=波波", headers=READ).json()["trades"]] == ["波波"]
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    assert client.get("/api/v1/characters/c2/trades", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
    from app.voice import describe
    assert describe("TRADE_COMPLETED", r[0]).startswith("和 艾莉 交易：給出 沒有東西，收到 銅礦石 x5、5銀")


def test_an_enchanting_trade_is_said_as_such():
    from app.voice import describe
    p = {"with": "白河", "gave": {"money": 0, "items": [], "not_traded": {"name": "臂環", "enchantment": "附魔護腕 - 初級耐力"}},
         "got": {"money": 0, "items": []}}
    assert describe("TRADE_COMPLETED", p) == "和 白河 交易：請對方附魔我的 臂環（附魔護腕 - 初級耐力）"
    p["got"]["money"] = 50
    assert describe("TRADE_COMPLETED", p) == "和 白河 交易：給出 沒有東西，收到 50銅；請對方附魔我的 臂環（附魔護腕 - 初級耐力）"


def test_voice_and_shares_tell_the_spells(client):
    snapshot(client, spells=[{"id": 5176, "name": "憤怒", "line": "平衡", "rank": "等級 3"},
                             {"id": 5177, "name": "憤怒", "line": "平衡", "rank": "等級 2"},
                             {"id": 8921, "name": "月火術", "line": "平衡", "rank": "等級1"},
                             {"id": 8924, "name": "月火術", "line": "平衡", "rank": "等級10"},
                             {"id": 2382, "name": "閃避", "line": "一般", "passive": True}])
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    text = client.get(f"/voice?t={tok}&show=skills").text
    assert "會的技能（法術書）" in text and "- 平衡：憤怒（等級 3）、月火術（等級10）" in text and "- 一般：閃避［被動］" in text
    from app import sections
    assert "spells" not in sections.trim_snapshot({"spells": [], "name": "x"}, frozenset({"items"}))
    assert "SPELL_LEARNED" in sections.hidden_events(frozenset({"items"}))


def test_voice_tells_the_equipment_sets_enchants_and_a_set_put_on(client):
    snapshot(client, equipment=[
        {"slot": 7, "item_id": 273647, "name": "座狼皮護腿", "item_level": 26, "enchant_id": 15, "enchant": "附魔：+8 敏捷"},
        {"slot": 16, "item_id": 2140, "name": "雕花匕首", "enchant_id": 1897}],
        equipment_sets=[{"set_id": 3, "name": "坦克裝", "equipped": True, "pieces": 2, "worn": 2,
                         "slots": [{"slot": 7, "item_id": 273647, "name": "座狼皮護腿"}, {"slot": 16, "item_id": 2140, "name": "雕花匕首"}]},
                        {"set_id": 5, "name": "採集裝", "equipped": False, "pieces": 3, "worn": 1, "in_bags": 1, "lost": 1,
                         "slots": [{"slot": 16, "item_id": 2140, "name": "雕花匕首"}]}])
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    text = client.get(f"/voice?t={tok}&show=gear").text
    assert "- 腿部：座狼皮護腿，物品等級 26，附魔：+8 敏捷" in text
    assert "有附魔（編號 1897）" in text                                   # an enchant whose words were not read
    assert "裝備管理員的套裝（2 套）" in text and "- 坦克裝（穿著中）：腿部 座狼皮護腿、主手 雕花匕首" in text
    assert "- 採集裝（身上 1/3 件，背包裡 1 件、找不到 1 件）" in text
    from app import sections, voice
    assert voice.describe("EQUIPMENT_SET_SWAPPED", {"set_id": 5, "name": "採集裝"}) == "換上裝備套裝「採集裝」"
    assert "equipment_sets" not in sections.trim_snapshot({"equipment_sets": [], "name": "x"}, frozenset({"quests"}))
    assert "EQUIPMENT_SET_SWAPPED" in sections.hidden_events(frozenset({"quests"}))


def test_voice_tells_an_enchanted_piece_in_the_bags_apart(client):
    snapshot(client, bags={"slots": 16, "free": 14, "items": [
        {"item_id": 273647, "name": "座狼皮護腿", "count": 1},
        {"item_id": 273647, "name": "座狼皮護腿", "count": 1, "enchant_id": 15, "enchant": "附魔：+8 敏捷"}]})
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    text = client.get(f"/voice?t={tok}&show=bags").text
    assert "- 座狼皮護腿（+8 敏捷） x1" in text and "- 座狼皮護腿 x1" in text


def test_items_and_bank_carry_enchants_and_the_equipment_sets(client):
    snapshot(client, equipment=[
        {"slot": 5, "item_id": 2041, "name": "西部荒野外套", "item_level": 24, "equip_loc": "INVTYPE_CHEST",
         "stats": {"armor": 92}, "enchant_id": 8481, "enchant": "附魔：耐力+2點，護甲+16點"},
        {"slot": 16, "item_id": 2140, "name": "雕花匕首", "enchant_id": 1897}],
        bags={"slots": 16, "free": 14, "items": [
            {"item_id": 3000, "name": "流浪者外衣", "count": 1, "item_level": 24, "equip_loc": "INVTYPE_CHEST", "stats": {"armor": 88}},
            {"item_id": 273647, "name": "座狼皮護腿", "count": 1, "enchant_id": 15, "enchant": "附魔：+8 敏捷"}]},
        bank={"slots": 24, "free": 23, "items": [{"item_id": 9, "name": "舊斗篷", "count": 1, "enchant_id": 7, "enchant": "附魔：護甲+10點"}]},
        equipment_sets=[{"set_id": 3, "name": "貓裝", "equipped": True, "pieces": 2, "worn": 2,
                         "slots": [{"slot": 16, "item_id": 2140, "name": "雕花匕首"}, {"slot": 5, "item_id": 2041, "name": "西部荒野外套"}]},
                        {"set_id": 5, "name": "熊裝", "equipped": False, "pieces": 3, "worn": 1, "in_bags": 1, "lost": 1, "slots": []}])
    r = client.get("/api/v1/characters/c1/items", headers=READ).json()
    chest, dagger = r["equipment"]
    assert (chest["enchant_id"], chest["enchant"]) == (8481, "附魔：耐力+2點，護甲+16點")
    assert (dagger["enchant_id"], dagger["enchant"]) == (1897, None)          # the words were not read
    bags = {b["name"]: b for b in r["bags"]}
    assert bags["座狼皮護腿"]["enchant"] == "附魔：+8 敏捷" and bags["流浪者外衣"]["enchant_id"] is None
    cmp = next(c for c in r["comparisons"] if c["item"]["item_id"] == 3000)
    assert cmp["equipped"]["enchant"] == "附魔：耐力+2點，護甲+16點" and cmp["item"]["enchant"] is None
    cat, bear = r["equipment_sets"]
    assert cat == {"set_id": 3, "name": "貓裝", "equipped": True, "pieces": 2, "worn": 2, "in_bags": 0, "lost": 0, "slots": [
        {"slot": 5, "slot_name": "胸部", "item_id": 2041, "name": "西部荒野外套"},
        {"slot": 16, "slot_name": "主手", "item_id": 2140, "name": "雕花匕首"}]}
    assert (bear["equipped"], bear["worn"], bear["in_bags"], bear["lost"]) == (False, 1, 1, 1)
    assert r["bank"]["items"][0]["enchant"] == "附魔：護甲+10點"
    b = client.get("/api/v1/characters/c1/bank", headers=READ).json()["bank"]
    assert (b["items"][0]["enchant_id"], b["items"][0]["enchant"]) == (7, "附魔：護甲+10點")


def test_items_from_an_addon_before_enchants_and_sets(client):
    snapshot(client)
    r = client.get("/api/v1/characters/c1/items", headers=READ).json()
    assert r["equipment_sets"] is None
    assert all(e["enchant_id"] is None and e["enchant"] is None for e in r["equipment"] + r["bags"])


def test_the_equipment_manager_endpoint_says_where_each_piece_is_and_the_sets_put_on(client):
    snapshot(client, equipment=[
        {"slot": 5, "item_id": 2041, "name": "西部荒野外套", "quality": 3, "item_level": 24, "enchant_id": 8481, "enchant": "附魔：耐力+2點，護甲+16點"},
        {"slot": 12, "item_id": 50, "name": "舊戒指"}],
        bags={"slots": 16, "free": 15, "items": [{"item_id": 273647, "name": "座狼皮護腿", "count": 1, "item_level": 26}]},
        bank={"slots": 24, "free": 23, "items": [{"item_id": 9, "name": "舊斗篷", "count": 1}]},
        equipment_sets=[
            {"set_id": 3, "name": "貓裝", "equipped": True, "pieces": 2, "worn": 2,
             "slots": [{"slot": 5, "item_id": 2041, "name": "西部荒野外套"}, {"slot": 11, "item_id": 50, "name": "舊戒指"}]},
            {"set_id": 5, "name": "熊裝", "equipped": False, "pieces": 3, "worn": 0, "in_bags": 1, "lost": 2,
             "slots": [{"slot": 7, "item_id": 273647, "name": "座狼皮護腿"}, {"slot": 15, "item_id": 9, "name": "舊斗篷"},
                       {"slot": 1, "item_id": 77, "name": "熊頭盔"}]}])
    evs = [{"event_id": f"inst-s:{i:010d}", "character_id": "c1", "event_type": "EQUIPMENT_SET_SWAPPED",
            "timestamp": f"2026-12-12T1{i}:00:00Z", "payload": {"set_id": sid, "name": n}}
           for i, (sid, n) in enumerate([(5, "熊裝"), (3, "貓裝")])]
    assert client.post("/api/v1/events/batch", headers=AUTH,
                       json={"schema_version": 1, "device_id": "mac", "events": evs}).status_code == 200
    r = client.get("/api/v1/characters/c1/equipment-sets", headers=READ).json()
    assert r["equipped_set"] == "貓裝"
    cat, bear = r["sets"]
    chest, ring = cat["slots"]
    assert (chest["where"], chest["enchant"], chest["item_level"]) == ("worn", "附魔：耐力+2點，護甲+16點", 24)
    assert (ring["where"], ring["worn_slot"], ring["slot_name"]) == ("worn", 12, "戒指一")    # on the other finger
    assert [x["where"] for x in bear["slots"]] == ["missing", "bags", "bank"]              # by slot: 頭部, 腿部, 背部
    assert bear["missing"] == ["熊頭盔"] and cat["missing"] == []
    assert [(s["name"], s["timestamp"]) for s in r["swaps"]] == [("貓裝", "2026-12-12T11:00:00Z"), ("熊裝", "2026-12-12T10:00:00Z")]
    assert client.get("/api/v1/characters/c1/equipment-sets?swaps=0", headers=READ).json()["swaps"] == []
    from app import sections
    assert sections.ROUTES["/api/v1/characters/{character_id}/equipment-sets"] == "items"


def test_the_equipment_manager_endpoint_before_addon_0_4_13(client):
    snapshot(client)
    r = client.get("/api/v1/characters/c1/equipment-sets", headers=READ).json()
    assert (r["equipped_set"], r["sets"], r["swaps"]) == (None, None, [])


def test_an_items_tooltip_and_its_green_effects_other_than_the_enchant():
    from app.items import build
    tip = [{"l": "黑暗威脅", "c": "0070de"}, {"l": "單手", "r": "匕首", "c": "ffffff"},
           {"l": "附魔：+8 敏捷", "c": "1eff00"},
           {"l": "擊中時可能： 對敵人射出一支暗影箭，並造成77點暗影傷害。", "c": "1fff00"}]
    d = {"equipment": [{"slot": 16, "item_id": 2140, "name": "黑暗威脅", "enchant_id": 15, "enchant": "附魔：+8 敏捷", "tip": tip}],
         "bags": {"items": [{"item_id": 5, "count": 1}]}}
    got = build(d)
    dagger = got["equipment"][0]
    assert dagger["tooltip"][1] == {"text": "單手", "right": "匕首", "color": "ffffff"}
    assert dagger["effects"] == ["擊中時可能： 對敵人射出一支暗影箭，並造成77點暗影傷害。"]
    assert got["bags"][0]["tooltip"] is None and got["bags"][0]["effects"] is None      # an older addon


def test_how_a_piece_binds_and_whether_it_is_bound_are_given(client):
    """Addon 0.4.16 on: bind_type and bound on each piece, named in `bind`; an unbound 裝備後綁定 copy is told
    apart in the voice's bag list (it can still be sold or given); an older addon's pieces give nulls."""
    snapshot(client, equipment=[
        {"slot": 16, "item_id": 2140, "name": "雕花匕首", "bind_type": 2, "bound": True},
        {"slot": 11, "item_id": 50, "name": "舊戒指"}],
        bags={"slots": 16, "free": 13, "items": [
            {"item_id": 2140, "name": "雕花匕首", "count": 2, "bind_type": 2, "bound": False},
            {"item_id": 2140, "name": "雕花匕首", "count": 1, "bind_type": 2, "bound": True},
            {"item_id": 2589, "name": "亞麻布", "count": 5, "bind_type": 0, "bound": False}]})
    got = client.get("/api/v1/characters/c1/items", headers=READ).json()
    worn = {e["slot"]: e for e in got["equipment"]}
    assert (worn[16]["bind_type"], worn[16]["bind"], worn[16]["bound"]) == (2, "裝備後綁定", True)
    assert (worn[11]["bind_type"], worn[11]["bind"], worn[11]["bound"]) == (None, None, None)
    bags = sorted((b["item_id"], b["bound"], b["count"], b["bind"]) for b in got["bags"])
    assert bags == [(2140, False, 2, "裝備後綁定"), (2140, True, 1, "裝備後綁定"), (2589, False, 5, "不綁定")]
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    text = client.get(f"/voice?t={tok}&show=bags").text
    assert "- 雕花匕首（裝備後綁定，還沒綁定） x2" in text and "- 雕花匕首 x1" in text and "- 亞麻布 x5" in text
