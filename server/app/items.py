"""A character's gear and bags as structured data, with stats, value and gear comparisons.

The stats, item level, slot and vendor price come from the game client through the addon,
so they are the real values for this game version. Meant for tools (voice, MCP, scripts)
that need to answer "what am I wearing", "what is it worth" and "which one is better".
"""
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query

from . import sections as parts

SLOT_NAMES = {1: "頭部", 2: "頸部", 3: "肩部", 4: "襯衣", 5: "胸部", 6: "腰部", 7: "腿部", 8: "腳部", 9: "手腕",
              10: "手部", 11: "戒指一", 12: "戒指二", 13: "飾品一", 14: "飾品二", 15: "背部", 16: "主手",
              17: "副手", 18: "遠程", 19: "外袍"}
# Where an item can go, by the client's equip location. Two slots = either of them.
EQUIP_SLOTS = {
    "INVTYPE_HEAD": [1], "INVTYPE_NECK": [2], "INVTYPE_SHOULDER": [3], "INVTYPE_BODY": [4],
    "INVTYPE_CHEST": [5], "INVTYPE_ROBE": [5], "INVTYPE_WAIST": [6], "INVTYPE_LEGS": [7], "INVTYPE_FEET": [8],
    "INVTYPE_WRIST": [9], "INVTYPE_HAND": [10], "INVTYPE_FINGER": [11, 12], "INVTYPE_TRINKET": [13, 14],
    "INVTYPE_CLOAK": [15], "INVTYPE_WEAPON": [16], "INVTYPE_2HWEAPON": [16], "INVTYPE_WEAPONMAINHAND": [16],
    "INVTYPE_WEAPONOFFHAND": [17], "INVTYPE_SHIELD": [17], "INVTYPE_HOLDABLE": [17], "INVTYPE_RANGED": [18],
    "INVTYPE_RANGEDRIGHT": [18], "INVTYPE_THROWN": [18], "INVTYPE_RELIC": [18], "INVTYPE_TABARD": [19],
}
STAT_NAMES = {"armor": "護甲", "strength": "力量", "agility": "敏捷", "stamina": "耐力", "intellect": "智力",
              "spirit": "精神", "damage_per_second": "每秒傷害", "attack_power": "攻擊強度",
              "spell_power": "法術強度", "spell_damage_done": "法術傷害", "spell_healing_done": "治療效果",
              "crit_rating": "致命一擊", "hit_rating": "命中", "dodge_rating": "閃躲", "parry_rating": "招架",
              "block_rating": "格擋", "defense_skill_rating": "防禦", "mana_regeneration": "法力回復",
              "health_regeneration": "生命回復", "ranged_attack_power": "遠程攻擊強度",
              "feral_attack_power": "野性攻擊強度", "block_value": "格擋值"}
# Armor each class can wear (40+ unlocks the heavier kind for some). Names as the client
# reports them, in zhTW and enUS.
ARMOR_RANK = {"布甲": 1, "Cloth": 1, "皮甲": 2, "Leather": 2, "鎖甲": 3, "Mail": 3, "鎧甲": 4, "Plate": 4}
CLASS_ARMOR = {"MAGE": (1, 1), "PRIEST": (1, 1), "WARLOCK": (1, 1), "DRUID": (2, 2), "ROGUE": (2, 2),
               "HUNTER": (2, 3), "SHAMAN": (2, 3), "WARRIOR": (3, 4), "PALADIN": (3, 4)}
SHIELD_CLASSES = {"WARRIOR", "PALADIN", "SHAMAN"}


def stat_text(stats: Optional[Dict[str, Any]]) -> str:
    """'護甲 88、耐力 5' for a stats table."""
    order = list(STAT_NAMES)
    keys = sorted(stats or {}, key=lambda k: (order.index(k) if k in order else 99, k))
    return "、".join(f"{STAT_NAMES.get(k, k)} {stats[k]:g}" for k in keys)


def diff_text(diff: Dict[str, float]) -> str:
    order = list(STAT_NAMES)
    keys = sorted(diff, key=lambda k: (order.index(k) if k in order else 99, k))
    return "、".join(f"{STAT_NAMES.get(k, k)} {diff[k]:+g}" for k in keys)


def enchant_of(e: Dict[str, Any]) -> Dict[str, Any]:
    """The enchant on a piece (addon 0.4.13 on): its id from the item link and the words its tooltip
    shows. Both None when it has none (or the addon is older); `enchant` None with an id when the
    words could not be read."""
    eid = e.get("enchant_id")
    words = e.get("enchant")
    return {"enchant_id": eid if isinstance(eid, int) else None,
            "enchant": words if isinstance(words, str) and words else None}


BIND_NAMES = {0: "不綁定", 1: "拾取後綁定", 2: "裝備後綁定", 3: "使用後綁定", 4: "任務物品"}


def bind_of(e: Dict[str, Any]) -> Dict[str, Any]:
    """How the item binds and whether this copy is bound (addon 0.4.17 on): `bind_type` as the game gives it
    (0 none, 1 拾取後綁定, 2 裝備後綁定, 3 使用後綁定, 4 任務物品), `bind` its name, `bound` true / false;
    each None from an older addon or where the game did not say."""
    t, b = e.get("bind_type"), e.get("bound")
    t = t if isinstance(t, int) and not isinstance(t, bool) else None
    return {"bind_type": t, "bind": BIND_NAMES.get(t), "bound": b if isinstance(b, bool) else None}


def tooltip_of(e: Dict[str, Any]) -> Dict[str, Any]:
    """What the item's tooltip says (addon 0.4.14 on), line by line: {"text", "right" (the words on the right,
    as 匕首 beside 單手), "color" ("rrggbb")}, the name first; and `effects`, its green lines (擊中時可能：…,
    裝備：…, 使用：…) other than the enchant. Both None from an older addon or an item the client had not loaded."""
    tip = e.get("tip")
    if not isinstance(tip, list):
        return {"tooltip": None, "effects": None}
    lines = []
    for x in tip:
        if isinstance(x, dict) and isinstance(x.get("l"), str) and x["l"]:
            lines.append({"text": x["l"], "right": x.get("r") if isinstance(x.get("r"), str) else None,
                          "color": x.get("c") if isinstance(x.get("c"), str) else None})
    if not lines:
        return {"tooltip": None, "effects": None}

    def green(c: Optional[str]) -> bool:
        try:
            r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        except (TypeError, ValueError):
            return False
        return g > 0xd0 and r < 0x60 and b < 0x60
    enchant = e.get("enchant") if isinstance(e.get("enchant"), str) else None
    effects = [x["text"] for x in lines[1:] if green(x["color"]) and not (enchant and x["text"] in enchant.split("；"))]
    return {"tooltip": lines, "effects": effects}


# Lines of a tooltip that belong to one copy of an item, not to the item: wear, who made it, its binding to
# a character, an enchant put on it (green, matched against the piece's own enchant)
OWN_LINE = re.compile(r"^(耐久度|Durability)\b|^<.*(製造|Made by).*>$|^(靈魂綁定|已綁定|Soulbound|帳號綁定)$|^(賣價|Sell Price)")


def _flavour(text: str) -> bool:
    return text[:1] in ('"', "“", "「")


def seen_tooltip(conn, item_id: int) -> Dict[str, Any]:
    """What an item's tooltip says, as some character's game last showed it (addon 0.4.14 on: gear worn, bags
    and bank carry it): {"tooltip": lines as tooltip_of gives them, without what belongs to one copy (wear,
    maker, binding, enchant), "effects": its green lines, "description": the quoted words some items carry,
    "tooltip_seen_at"}; all None when no character has carried it since. A copy without an enchant is
    preferred, then the newest."""
    best = None
    for row in conn.execute("SELECT payload_json, received_at FROM character_snapshots WHERE payload_json LIKE ? "
                            "ORDER BY received_at DESC", ('%"tip"%',)):
        try:
            d = json.loads(row["payload_json"])
        except ValueError:
            continue
        d = d.get("data", d) if isinstance(d, dict) else {}
        if not isinstance(d, dict):
            continue
        pieces = [*(d.get("equipment") or [])]
        for part in ("bags", "bank"):
            if isinstance(d.get(part), dict):
                pieces += d[part].get("items") or []
        for e in pieces:
            if not isinstance(e, dict) or e.get("item_id") != item_id or not isinstance(e.get("tip"), list):
                continue
            got = tooltip_of(e)
            if not got["tooltip"]:
                continue
            bare = not e.get("enchant_id")
            if best is None or (bare and not best[0]):
                best = (bare, e, got, row["received_at"])
        if best and best[0]:
            break
    if best is None:
        return {"tooltip": None, "effects": None, "description": None, "tooltip_seen_at": None}
    _, e, got, at = best
    enchant = e.get("enchant").split("；") if isinstance(e.get("enchant"), str) else []
    lines = [x for k, x in enumerate(got["tooltip"]) if k == 0 or not (OWN_LINE.search(x["text"]) or x["text"] in enchant)]
    words = [x["text"] for x in lines[1:] if _flavour(x["text"])]
    return {"tooltip": lines, "effects": [t for t in got["effects"] if not OWN_LINE.search(t)], "description": "\n".join(words) or None, "tooltip_seen_at": at}


def equipment_sets(d: Dict[str, Any], names: Optional[Dict[int, str]] = None) -> Optional[List[Dict[str, Any]]]:
    """The equipment manager's sets (addon 0.4.13 on), or None from an older addon."""
    sets = d.get("equipment_sets")
    if not isinstance(sets, list):
        return None
    names = names or {}
    out = []
    for s in sets:
        if not isinstance(s, dict):
            continue
        slots = [{"slot": x.get("slot"), "slot_name": SLOT_NAMES.get(x.get("slot")), "item_id": x.get("item_id"),
                  "name": x.get("name") or names.get(x.get("item_id"))}
                 for x in sorted((x for x in s.get("slots") or [] if isinstance(x, dict)), key=lambda x: x.get("slot") or 0)]
        out.append({"set_id": s.get("set_id"), "name": s.get("name"), "equipped": bool(s.get("equipped")),
                    "pieces": s.get("pieces"), "worn": s.get("worn"), "in_bags": s.get("in_bags") or 0,
                    "lost": s.get("lost") or 0, "slots": slots})
    return out


def build(d: Dict[str, Any], names: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    """Structured gear, bags and comparisons from a character snapshot."""
    names = names or {}
    level, cls = d.get("level"), d.get("class")

    def gear(e: Dict[str, Any]) -> Dict[str, Any]:
        return {"item_id": e.get("item_id"), "name": e.get("name") or names.get(e.get("item_id")),
                "quality": e.get("quality"), "item_level": e.get("item_level"), "req_level": e.get("req_level"),
                "type": e.get("item_type"), "subtype": e.get("item_subtype"),
                "stats": e.get("stats") if isinstance(e.get("stats"), dict) else None,
                "sell_price": e.get("sell_price"), **enchant_of(e), **bind_of(e), **tooltip_of(e)}

    equipment = []
    worn: Dict[int, Dict[str, Any]] = {}
    for e in sorted(d.get("equipment") or [], key=lambda e: e.get("slot") or 0):
        g = {"slot": e.get("slot"), "slot_name": SLOT_NAMES.get(e.get("slot")), **gear(e),
             "durability": e.get("durability"), "durability_max": e.get("durability_max")}
        equipment.append(g)
        worn[e.get("slot")] = g
    two_hander = any(e.get("slot") == 16 and e.get("equip_loc") == "INVTYPE_2HWEAPON" for e in d.get("equipment") or [])

    def usable(e: Dict[str, Any]) -> (Optional[bool], Optional[str]):
        if isinstance(e.get("req_level"), int) and isinstance(level, int) and e["req_level"] > level:
            return False, f"需要 {e['req_level']} 級"
        sub = e.get("item_subtype")
        if e.get("equip_loc") == "INVTYPE_SHIELD":
            return (True, None) if cls in SHIELD_CLASSES else (False, "這個職業不能用盾牌")
        if sub in ARMOR_RANK and cls in CLASS_ARMOR and e.get("equip_loc") != "INVTYPE_CLOAK":
            low, high = CLASS_ARMOR[cls]
            can = high if isinstance(level, int) and level >= 40 else low
            if ARMOR_RANK[sub] > can:
                return False, f"這個職業現在不能穿{sub}"
            return True, None
        if (e.get("equip_loc") or "").startswith(("INVTYPE_WEAPON", "INVTYPE_2HWEAPON", "INVTYPE_RANGED",
                                                    "INVTYPE_THROWN")):
            return None, "武器能不能用要看是否學過該武器技能"
        return True, None

    bags, comparisons = [], []
    bag_items = (d.get("bags") or {}).get("items") or []
    total = junk = 0
    priced = False
    for it in bag_items:
        n = it.get("count") or 1
        price = it.get("sell_price")
        priced = priced or isinstance(price, (int, float))
        value = (price or 0) * n
        total += value
        junk += value if it.get("quality") == 0 else 0
        slots = EQUIP_SLOTS.get(it.get("equip_loc") or "")
        row = {**gear(it), "count": n, "value": value, "equip_slots": [SLOT_NAMES[s] for s in slots] if slots else None}
        row["name"] = it.get("name") or names.get(it.get("item_id"))
        bags.append(row)
        if not slots:
            continue
        ok, note = usable(it)
        # Compare with what is worn there; with two possible slots, an empty one or the weaker piece.
        current = None
        slot = slots[0]
        for s in slots:
            if s not in worn:
                current, slot = None, s
                break
            if current is None or (worn[s].get("item_level") or 0) < (current.get("item_level") or 0):
                current, slot = worn[s], s
        if slot == 17 and two_hander and not note:
            note = "主手現在是雙手武器，要換成單手武器才能用副手"
        elif it.get("equip_loc") == "INVTYPE_2HWEAPON" and 17 in worn:
            note = (note + "；" if note else "") + "這是雙手武器，換上會卸下副手"
        new, old = row["stats"] or {}, (current or {}).get("stats") or {}
        diff = {k: round(new.get(k, 0) - old.get(k, 0), 2) for k in set(new) | set(old)
                if round(new.get(k, 0) - old.get(k, 0), 2) != 0}
        comparisons.append({
            "item": {k: row[k] for k in ("item_id", "name", "quality", "item_level", "req_level", "subtype", "stats",
                                         "sell_price", "enchant_id", "enchant", "bind_type", "bind", "bound")},
            "slot": slot, "slot_name": SLOT_NAMES.get(slot),
            "equipped": {k: current[k] for k in ("item_id", "name", "quality", "item_level", "subtype", "stats",
                                                 "sell_price", "enchant_id", "enchant")} if current else None,
            "usable": ok, "note": note,
            "stat_diff": diff if (row["stats"] is not None or current is None) else None,
            "item_level_diff": (row["item_level"] - current["item_level"])
            if current and isinstance(row["item_level"], (int, float))
            and isinstance(current.get("item_level"), (int, float)) else None,
        })
    has_stats = any(g["stats"] for g in equipment) or any(b["stats"] for b in bags)
    return {
        "bank": bank(d, names),
        "level": level, "class": cls, "money": d.get("money"),
        "bag_slots": (d.get("bags") or {}).get("slots"), "bag_free": (d.get("bags") or {}).get("free"),
        "bag_value": total if priced else None, "junk_value": junk if priced else None,
        "has_stats": has_stats, "equipment": equipment, "equipment_sets": equipment_sets(d, names),
        "bags": sorted(bags, key=lambda b: -b["value"]), "comparisons": comparisons,
    }


def bank(d: Dict[str, Any], names: Optional[Dict[int, str]] = None) -> Optional[Dict[str, Any]]:
    """What is in the bank, as it was the last time its window was open. None when never seen."""
    b = d.get("bank")
    if not isinstance(b, dict):
        return None
    names = names or {}
    rows, total, priced = [], 0, False
    for it in b.get("items") or []:
        n = it.get("count") or 1
        price = it.get("sell_price")
        priced = priced or isinstance(price, (int, float))
        value = (price or 0) * n
        total += value
        rows.append({"item_id": it.get("item_id"), "name": it.get("name") or names.get(it.get("item_id")),
                     "quality": it.get("quality"), "count": n, "item_level": it.get("item_level"),
                     "req_level": it.get("req_level"), "type": it.get("item_type"), "subtype": it.get("item_subtype"),
                     "stats": it.get("stats") if isinstance(it.get("stats"), dict) else None,
                     "sell_price": price, "value": value, **enchant_of(it), **bind_of(it), **tooltip_of(it)})
    seen = b.get("seen_at")
    return {"seen_at": datetime.fromtimestamp(seen, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if isinstance(seen, (int, float)) else None,
            "slots": b.get("slots"), "free": b.get("free"), "value": total if priced else None,
            "items": sorted(rows, key=lambda r: (-(r["quality"] or 0), -r["value"], -r["count"]))}


def register(app, db, can_read, world=None) -> None:
    def snapshot(character_id: str, scope: Optional[str]):
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this link only covers one character")
        with db() as conn:
            snap = conn.execute("SELECT captured_at, payload_json FROM character_snapshots "
                                "WHERE character_id=?", (character_id,)).fetchone()
        if not snap:
            raise HTTPException(404, {"error": "character_not_synced", "message": "this character has no data on the server yet: it shows up once it is played with the sync program running", "character_id": character_id})
        return snap["captured_at"], json.loads(snap["payload_json"])

    @app.get("/api/v1/characters/{character_id}/bank")
    def character_bank(character_id: str, scope: Optional[str] = Depends(can_read)):
        """What the character keeps in the bank: every item with its count and vendor value.
        The game only shows the bank while its window is open, so this is the bank as it was at
        `seen_at`, not now. `bank` is null when the character has not opened the bank since the
        addon learned to record it. Each item carries `enchant_id` and `enchant` (see `/items`)."""
        captured, d = snapshot(character_id, scope)
        ids: List[int] = [e["item_id"] for e in (d.get("bank") or {}).get("items") or []
                          if not e.get("name") and isinstance(e.get("item_id"), int)]
        return {"character_id": character_id, "captured_at": captured,
                "bank": bank(d, world.item_names(ids) if world and ids else {})}

    @app.get("/api/v1/characters/{character_id}/trades")
    def character_trades(character_id: str, limit: int = Query(50, ge=1, le=500), with_name: Optional[str] = Query(None, alias="with"),
                         scope: Optional[str] = Depends(can_read)):
        """Trades with other players that went through, newest first (addon 0.3.6 and later).

        Each: `with` (the other player, with `with_class` and `with_level`), `gave` and `got`
        (`money` in copper and `items` with item id, name, count and quality), and `not_traded`
        on a side when an item was handed over only to be enchanted (it comes back), with the
        `enchantment`. `with` narrows to one player. Cancelled trades are not recorded."""
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this link only covers one character")
        where, args = "character_id=? AND event_type='TRADE_COMPLETED'", [character_id]
        with db() as conn:
            rows = conn.execute(f"SELECT event_id, timestamp, payload_json FROM events WHERE {where} "
                                "ORDER BY timestamp DESC, event_id DESC", args).fetchall()
        out = []
        for r in rows:
            p = json.loads(r["payload_json"])
            if not isinstance(p, dict) or (with_name and p.get("with") != with_name):
                continue
            out.append({"event_id": r["event_id"], "timestamp": r["timestamp"],
                        **{k: p.get(k) for k in ("with", "with_class", "with_level", "zone_name", "gave", "got")}})
            if len(out) >= limit:
                break
        return {"character_id": character_id, "trades": out}

    @app.get("/api/v1/characters/{character_id}/equipment-sets")
    def character_equipment_sets(character_id: str, swaps: int = Query(20, ge=0, le=200),
                                 scope: Optional[str] = Depends(can_read)):
        """The equipment manager's sets (the character pane's 裝備管理員, addon 0.4.13 on), each piece
        with where it is now, and the sets lately put on.

        `equipped_set` is the name of the set worn now, or null. `sets` (null from an older addon):
        `set_id`, `name`, `equipped`, `pieces`, `worn`, `in_bags`, `lost` as the game counts them, and
        `slots`, each `slot`, `slot_name`, `item_id`, `name` and `where`: `worn` (on now, with `worn_slot`
        when in another slot, e.g. the other ring), `bags`, `bank` (as last seen, when the bank is shown)
        or `missing`; with the piece found, its `quality`, `item_level` and `enchant_id` / `enchant`
        (see `/items`). The game counts banked pieces as lost. `missing` lists, per set, the pieces in
        none of those places. `swaps`: the last sets put on, newest first (`timestamp`, `set_id`, `name`;
        the event is `EQUIPMENT_SET_SWAPPED`), as many as `swaps` asks (0 for none)."""
        captured, d = snapshot(character_id, scope)
        ids = [x.get("item_id") for s in d.get("equipment_sets") or [] if isinstance(s, dict)
               for x in s.get("slots") or [] if isinstance(x, dict) and not x.get("name") and isinstance(x.get("item_id"), int)]
        names = world.item_names(ids) if world and ids else {}
        sets = equipment_sets(d, names)
        show_bank = parts.shows(getattr(scope, "sections", None), "bank")
        worn = {e.get("item_id"): e for e in sorted(d.get("equipment") or [], key=lambda e: e.get("slot") or 0)}
        worn_at = {(e.get("slot"), e.get("item_id")) for e in d.get("equipment") or []}
        in_bags = {}
        for it in (d.get("bags") or {}).get("items") or []:
            in_bags.setdefault(it.get("item_id"), it)
        in_bank = {}
        if show_bank and isinstance(d.get("bank"), dict):
            for it in d["bank"].get("items") or []:
                in_bank.setdefault(it.get("item_id"), it)
        for s in sets or []:
            for x in s["slots"]:
                iid = x["item_id"]
                found, where = None, "missing"
                if (x["slot"], iid) in worn_at or iid in worn:
                    found, where = worn.get(iid), "worn"
                    if (x["slot"], iid) not in worn_at:
                        x["worn_slot"] = found.get("slot")
                elif iid in in_bags:
                    found, where = in_bags[iid], "bags"
                elif iid in in_bank:
                    found, where = in_bank[iid], "bank"
                x["where"] = where
                if found:
                    x.update({"quality": found.get("quality"), "item_level": found.get("item_level"), **enchant_of(found)})
            s["missing"] = [x["name"] or x["item_id"] for x in s["slots"] if x["where"] == "missing"]
        recent = []
        if swaps:
            with db() as conn:
                rows = conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND "
                                    "event_type='EQUIPMENT_SET_SWAPPED' ORDER BY timestamp DESC, event_id DESC LIMIT ?",
                                    (character_id, swaps)).fetchall()
            for r in rows:
                p = json.loads(r["payload_json"]) or {}
                recent.append({"timestamp": r["timestamp"], "set_id": p.get("set_id"), "name": p.get("name")})
        return {"character_id": character_id, "captured_at": captured,
                "equipped_set": next((s["name"] for s in sets or [] if s["equipped"]), None),
                "sets": sets, "swaps": recent}

    @app.get("/api/v1/characters/{character_id}/items")
    def character_items(character_id: str, scope: Optional[str] = Depends(can_read)):
        """Gear and bags with stats, vendor value, and how each wearable bag item compares
        with what is worn in its slot. `has_stats` is false until a recent addon has run.
        `bank` is the bank as last seen (see `/bank`), or null.

        Enchants (addon 0.4.13 on): every piece worn, in the bags (and in `comparisons`, both sides)
        carries `enchant_id` (from the item link) and `enchant`, the words its tooltip shows
        ("附魔：耐力+2點，護甲+16點"); both null when it has none, `enchant` null with an id when the
        words could not be read. `stats` are what the game gives for the item and may leave the enchant
        out: its effect is in `enchant`. Swapping a piece for one in the bags leaves the old one's
        enchant on it. An enchanted piece in the bags is its own row, apart from bare ones of the same item.

        Binding (addon 0.4.17 on): each piece worn, in the bags or the bank (and the bag side of
        `comparisons`) carries `bind_type` (0 none, 1 拾取後綁定, 2 裝備後綁定, 3 使用後綁定, 4 任務物品),
        `bind` its name, and `bound`: whether this copy is bound to the character. A 裝備後綁定 piece with
        `bound` false can still be sold or given. A bound copy in the bags is its own row, apart from
        unbound ones of the same item. All null from an older addon.

        Tooltips (addon 0.4.14 on): each piece worn, in the bags or the bank carries `tooltip`, the lines
        its tooltip shows (`text`, `right`, `color` "rrggbb"; the name first), and `effects`, its green lines
        other than the enchant ("擊中時可能： 對敵人射出一支暗影箭，並造成77點暗影傷害。", "裝備：…", "使用：…");
        both null from an older addon or for an item the game had not loaded yet.

        `equipment_sets`: the equipment manager's sets (the character pane's 裝備管理員), null from an
        older addon: `set_id`, `name`, `equipped` (the set worn now), `pieces` (in the set), `worn`
        (of them on now), `in_bags`, `lost` (in neither: banked, sold or gone), and `slots`, each
        `slot`, `slot_name`, `item_id`, `name`. Putting one on is the `EQUIPMENT_SET_SWAPPED` event.
        `/equipment-sets` has the same sets with where each piece is now, and the sets lately put on."""
        captured, d = snapshot(character_id, scope)
        ids: List[int] = [e["item_id"] for e in d.get("equipment") or []
                          if not e.get("name") and isinstance(e.get("item_id"), int)]
        names = world.item_names(ids) if world and ids else {}
        out = {"character_id": character_id, "captured_at": captured, **build(d, names)}
        if not parts.shows(getattr(scope, "sections", None), "bank"):
            out["bank"] = None      # a sharing token or friend that does not show the bank
        return out
