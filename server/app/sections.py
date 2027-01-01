"""What a sharing token shows: the parts of a person's record its maker chose.

A sharing token (see auth.py) may be limited to some of these parts. Its maker picks them in
the dashboard; a token with no choice stored shows everything, which is what every token made
before this existed has. The limit is enforced here, on the server, not just by the page:

* each read route belongs to one part (ROUTES), and is refused outright when that part is not
  shown; a few routes are always open (ALWAYS: who the characters are, and static game data),
  and any route not listed here is refused, so a new one never shows something by accident;
* the answers that mix parts are trimmed: the character snapshot loses the fields of a hidden
  part (FIELDS), the list of events loses the kinds of a hidden part (EVENTS), and positions
  are taken out of what remains when where the character goes is hidden.
"""
from typing import Any, Dict, FrozenSet, Iterable, Optional

# (key, what the dashboard calls it), in the order it lists them
PARTS = [
    ("location", "位置與移動路線"),
    ("activity", "最近動態與統計"),
    ("items", "裝備、背包與金錢"),
    ("bank", "銀行"),
    ("trades", "交易紀錄"),
    ("quests", "任務"),
    ("character", "屬性、專業與聲望"),
    ("groups", "組隊與戰鬥紀錄"),
    ("screenshots", "遊戲截圖"),
    ("feed", "冒險動態（貼文）"),         # for friends only: the posts in their 冒險動態 (feed.py); a sharing link has no feed
]
KEYS = frozenset(k for k, _ in PARTS)
# what a new sharing token shows until its maker changes it: not the bank, trades (they name
# other players), group sessions or screenshots
SHARE_DEFAULT = [k for k, _ in PARTS if k not in ("bank", "trades", "groups", "screenshots", "feed")]
VIEW_PARTS = [(k, n) for k, n in PARTS if k != "feed"]      # what a sharing link can show

P = "/api/v1"
ALWAYS = {
    f"{P}/characters", f"{P}/characters/default", f"{P}/characters/{{character_id}}", f"{P}/characters/{{character_id}}/snapshot",
    f"{P}/maps", f"{P}/maps/{{map_id}}/image", f"{P}/voice/mcp",
    f"{P}/world/sources", f"{P}/world/maps", f"{P}/world/quests", f"{P}/world/quests/{{quest_id}}", f"{P}/world/npcs",
    f"{P}/world/npcs/{{npc_id}}", f"{P}/world/names", f"{P}/world/items", f"{P}/world/items/{{item_id}}",
    f"{P}/world/spawns", f"{P}/world/nearby", f"{P}/world/map", f"{P}/world/map/marked",
    f"{P}/replay/sounds", f"{P}/replay/sounds/{{name}}",                      # the replay's sounds: the same for everyone
    f"{P}/lore/pages", f"{P}/lore/pages/{{page_id}}", f"{P}/lore/notes",      # about the game, not about a player
    f"{P}/lore/notes/{{note_id}}/history",                                  # the server's own token only
    f"{P}/lore/notes/{{note_id}}/checks",                                   # what fact-checkers found
    f"{P}/entities", f"{P}/entities/{{entity_id}}",                          # the world's frame: about the game, not a player
    f"{P}/gametext", f"{P}/gametext/summary",                               # 遊戲內文字: the game's own words, no player's name in them
    f"{P}/residents", f"{P}/residents/{{rid}}",                              # 虛擬居民: the game's people, no player in them
}
ROUTES = {
    f"{P}/locations": "location", f"{P}/world/route": "location", f"{P}/world/route/image": "location",
    f"{P}/events": "activity", f"{P}/stats/activity": "activity", f"{P}/stats/summary": "activity",
    f"{P}/characters/{{character_id}}/items": "items", f"{P}/characters/{{character_id}}/bank": "bank",
    f"{P}/characters/{{character_id}}/equipment-sets": "items",
    f"{P}/characters/{{character_id}}/trades": "trades",
    f"{P}/characters/{{character_id}}/quests": "quests", f"{P}/world/quest-pins": "quests",
    f"{P}/world/quest-zones": "quests", f"{P}/world/zone-quests": "quests",
    f"{P}/groups": "groups", f"{P}/characters/{{character_id}}/groups": "groups", f"{P}/characters/{{character_id}}/solo": "groups",
    f"{P}/characters/{{character_id}}/groups/{{group_id}}": "groups", f"{P}/characters/{{character_id}}/groups/{{group_id}}/fight": "groups",
    f"{P}/characters/{{character_id}}/groups/{{group_id}}/skills": "groups",
    f"{P}/characters/{{character_id}}/groups/{{group_id}}/analysis": "groups",
    f"{P}/characters/{{character_id}}/combat/skills": "groups", f"{P}/characters/{{character_id}}/combat/analysis": "groups",
    f"{P}/characters/{{character_id}}/combat/auras": "groups", f"{P}/characters/{{character_id}}/pvp": "groups",
    f"{P}/characters/{{character_id}}/pvp/fights/{{fight_id}}": "groups",
    f"{P}/combat/npcs": "groups", f"{P}/characters/{{character_id}}/threat": "groups",
    f"{P}/screenshots": "screenshots", f"{P}/screenshots/{{shot_id}}/image": "screenshots",
    f"{P}/screenshots/{{shot_id}}/thumb": "screenshots", f"{P}/characters/{{character_id}}/screenshots/latest": "screenshots",
    f"{P}/characters/{{character_id}}/screenshots/latest/image": "screenshots",
}
# the character snapshot's fields that belong to a part; the rest (name, class, level, ...) always show
FIELDS = {
    "location": {"map_id", "x", "y", "zone_name", "sub_zone", "bind_location", "resting", "mounted", "flight_points",
                 "weather", "weather_intensity", "swimming"},
    "items": {"equipment", "equipment_sets", "bags", "money"},
    "bank": {"bank"},
    "quests": {"quests", "quests_done"},
    "character": {"stats", "professions", "reputations", "spells", "mounts"},
    "activity": {"played_total", "played_level", "played_at"},
}
# the kinds of event that belong to a part other than "activity"
EVENTS = {
    "location": {"LOCATION_SAMPLE", "ZONE_CHANGED", "FLIGHT_STARTED", "FLIGHT_ENDED", "PARTY_POSITIONS", "WEATHER_CHANGED",
                 "TERRAIN"},
    "items": {"ITEM_LOOTED", "MONEY_CHANGED", "PARTY_LOOT", "LOOT_ROLL", "EQUIPMENT_SET_SWAPPED"},
    "trades": {"TRADE_COMPLETED"},
    "quests": {"QUEST_ACCEPTED", "QUEST_COMPLETED", "QUEST_REMOVED", "QUEST_PROGRESS"},
    "groups": {"GROUP_JOINED", "GROUP_LEFT", "GROUP_MEMBER_JOINED", "GROUP_MEMBER_LEFT", "PARTY_MEMBER_DIED",
               "PARTY_MEMBER_RELEASED", "PARTY_MEMBER_REVIVED",
               "GROUP_MEMBER_LEVEL_UP", "GROUP_METER", "GROUP_ENCOUNTER", "ENCOUNTER_END", "PARTY_LOOT", "PARTY_POSITIONS",
               "THREAT", "LOOT_ROLL", "ENEMY_PLAYER_SEEN", "ENEMY_PLAYER_KILLED"},
    "character": {"SPELL_LEARNED"},
    "screenshots": {"MAP_SCREENSHOT", "CLEAN_SCREENSHOT", "AUTO_SCREENSHOT"},
}
PLACE = ("map_id", "x", "y", "zone_name", "sub_zone")      # taken out of event payloads when location is hidden


def split_items(conn, table: str) -> None:
    """Trades and then the bank used to come with "items"; now each is a part of its own. A
    choice stored before keeps showing them wherever it showed items, done once per part and
    table (a marker remembers it), so taking one off afterwards stays off."""
    conn.execute("CREATE TABLE IF NOT EXISTS section_upgrades (name TEXT PRIMARY KEY)")
    for part in ("trades", "bank"):
        name = part + ":" + table
        if conn.execute("SELECT 1 FROM section_upgrades WHERE name=?", (name,)).fetchone():
            continue
        conn.execute(f"UPDATE {table} SET sections = sections || ',{part}' "
                     "WHERE sections IS NOT NULL AND (',' || sections || ',') LIKE '%,items,%' "
                     f"AND (',' || sections || ',') NOT LIKE '%,{part},%'")
        conn.execute("INSERT INTO section_upgrades (name) VALUES (?)", (name,))


def add_part(conn, table: str, part: str) -> None:
    """A part added later is shown wherever a choice was stored before it (once per part and table: taking it off
    afterwards stays off). A choice of every part (NULL) shows it already; one of no part (only the name and level)
    stays so."""
    conn.execute("CREATE TABLE IF NOT EXISTS section_upgrades (name TEXT PRIMARY KEY)")
    name = part + ":" + table
    if conn.execute("SELECT 1 FROM section_upgrades WHERE name=?", (name,)).fetchone():
        return
    conn.execute(f"UPDATE {table} SET sections = sections || ',{part}' "
                 f"WHERE sections IS NOT NULL AND sections != '' AND (',' || sections || ',') NOT LIKE '%,{part},%'")
    conn.execute("INSERT INTO section_upgrades (name) VALUES (?)", (name,))


def parse(text: Optional[str]) -> Optional[FrozenSet[str]]:
    """The stored choice: None (everything) or the parts shown."""
    if text is None:
        return None
    return frozenset(p for p in text.split(",") if p in KEYS)


def dump(parts: Optional[Iterable[str]]) -> Optional[str]:
    """For storing: None when every part is shown, so it reads like a token with no choice."""
    if parts is None:
        return None
    chosen = [k for k, _ in PARTS if k in set(parts)]
    return None if len(chosen) == len(PARTS) else ",".join(chosen)


def route_part(path: str) -> Optional[str]:
    """'always', a part's key, or None for a route this module does not know (refused)."""
    return "always" if path in ALWAYS else ROUTES.get(path)


def shows(sections: Optional[FrozenSet[str]], part: str) -> bool:
    return sections is None or part in sections


def hidden_events(sections: Optional[FrozenSet[str]]) -> set:
    if sections is None:
        return set()
    return set().union(*(kinds for part, kinds in EVENTS.items() if part not in sections))


def trim_snapshot(data: Dict[str, Any], sections: Optional[FrozenSet[str]]) -> Dict[str, Any]:
    if sections is None:
        return data
    gone = set().union(*(f for part, f in FIELDS.items() if part not in sections))
    return {k: v for k, v in data.items() if k not in gone}


def trim_payload(payload: Dict[str, Any], sections: Optional[FrozenSet[str]]) -> Dict[str, Any]:
    if shows(sections, "location") or not isinstance(payload, dict):
        return payload
    return {k: v for k, v in payload.items() if k not in PLACE}
