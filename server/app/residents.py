"""虛擬居民: a card for each of the world's people who would live as a resident — who they are as the game has them
(an NPC by game ID: name, what they do, where they live, their side, the quests they give and so their own words),
and what is written about them to play them by: what they are like, how they talk, what they say often, their day,
who they get on with or not, what weighs on them, what they would talk about. That second part is a draft until a
checker (on the platform's 居民卡, as with 背景知識) or the owner confirms it, once the server's own look at it (lint:
what has one answer, such as words recited from its quests) finds nothing; changing it makes it a draft again, and so
does a checker who finds it wrong after it passed. What let a card pass is kept with its checks.

The game's part is filled from the world database when a card is written, never by hand, so a card's name is the
game's. What the NPC says in its quests (and, as an aid, what players' addons saw it say: 遊戲內文字) is shown with
the card for whoever writes or checks it, as the surest source for how it talks; residents are not to recite it."""
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field

from . import gametext, lore
from . import dbconn

SCHEMA = """
CREATE TABLE IF NOT EXISTS residents (
    id TEXT PRIMARY KEY, npc_id INTEGER UNIQUE, name TEXT NOT NULL, name_en TEXT, town TEXT, faction TEXT, role TEXT,
    role_en TEXT, level INTEGER, quests TEXT, personality TEXT, speech TEXT, phrases TEXT, routine TEXT, people TEXT,
    worries TEXT, topics TEXT, sources TEXT, status TEXT NOT NULL DEFAULT 'draft', version INTEGER NOT NULL DEFAULT 1,
    written_by TEXT, confirmed_by TEXT, confirmed_at TEXT, check_flag TEXT, check_note TEXT, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resident_versions (
    resident_id TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL, saved_at TEXT NOT NULL,
    PRIMARY KEY (resident_id, version));
CREATE TABLE IF NOT EXISTS resident_checks (
    id AUTO_ID, resident_id TEXT NOT NULL, version INTEGER NOT NULL, result TEXT NOT NULL, note TEXT,
    suggestion TEXT, basis TEXT, checker TEXT, checked_at TEXT NOT NULL, via TEXT);
"""
# what is written to play a resident by: a change of any of these is a new version, a draft again
WRITTEN = ("personality", "speech", "phrases", "routine", "people", "worries", "topics", "guesses", "relations")
LISTS = ("phrases", "topics", "quests", "sources", "confirmed_by")
SIDES = {"A": "聯盟", "H": "部落", "AH": "中立"}
# what the game data calls what an NPC does (in English only), as residents would say it
ROLES = {
    "Innkeeper": "旅店老闆", "Assistant Innkeeper": "旅店幫手", "Bartender": "酒保", "Stable Master": "馬廄管理員",
    "Banker": "銀行員", "General Supplies": "雜貨商", "General Goods": "雜貨商", "Trade Supplies": "商業用品商",
    "Weaponsmith": "武器匠", "Armorer & Shieldcrafter": "盔甲匠", "Cloth & Leather Armor Merchant": "布甲和皮甲商",
    "Leather & Mail Armor Merchant": "皮甲和鎖甲商", "Journeyman Blacksmith": "鐵匠", "Blacksmithing Supplier": "鍛造材料商",
    "Expert Blacksmith": "鐵匠", "Bowyer & Gunsmith": "弓匠與槍匠", "Butcher": "肉販", "Baker": "麵包師", "Cook": "廚師",
    "Physician": "醫生", "Journeyman Tailor": "裁縫", "Tailoring Supplies": "裁縫材料商", "Clothier": "布商",
    "Bags & Sacks": "背包商", "Reagents and Herbs": "施法材料和草藥商", "Beverage Merchant": "飲料商",
    "Wind Rider Master": "雙足飛龍管理員", "Gryphon Master": "獅鷲管理員", "Traveling Baker": "流動麵包師",
    "Warrior Trainer": "戰士訓練師", "Paladin Trainer": "聖騎士訓練師", "Hunter Trainer": "獵人訓練師",
    "Rogue Trainer": "盜賊訓練師", "Priest Trainer": "牧師訓練師", "Shaman Trainer": "薩滿訓練師", "Mage Trainer": "法師訓練師",
    "Warlock Trainer": "術士訓練師", "Druid Trainer": "德魯伊訓練師", "Demon Trainer": "惡魔訓練師", "Pet Trainer": "寵物訓練師",
}
# a resident's race and class: the game data has no race for an NPC, and a class only in what a trainer is; filled
# from that where it can be, else by a collaborator on the platform (read back, kept on the card, not a new version)
CLASS_OF = {"Warrior Trainer": "戰士", "Paladin Trainer": "聖騎士", "Hunter Trainer": "獵人", "Rogue Trainer": "盜賊",
            "Priest Trainer": "牧師", "Shaman Trainer": "薩滿", "Mage Trainer": "法師", "Warlock Trainer": "術士",
            "Druid Trainer": "德魯伊", "Demon Trainer": "術士", "Pet Trainer": "獵人"}
CLASSES = ("戰士", "聖騎士", "獵人", "盜賊", "牧師", "薩滿", "法師", "術士", "德魯伊", "沒有職業")
GENDERS = ("男", "女", "不明")
# 人際關係: one line for each person, 「對象｜關係｜依據」, the kind of tie from a fixed list and what shows it
TIES = ("家人", "伴侶", "朋友", "同事", "上司", "部下", "師徒", "鄰居", "客人", "對手", "仇人", "認識")
BASES = ("任務", "遊戲內文字", "推想")
# what a card's 推想 is, said to whoever plays the resident by it: a guess, not a fact of the world
GUESS_VOICE = "「推想」是寫卡的人猜的，遊戲裡看不出來。居民講到這些時要用「我猜」「聽說」「大概」的口氣，不要當成事實講。"
# what the server tells by itself is wrong in a card (lint): no fact checked, only what has one answer
SAME_RUN = 15                                           # this many characters in a row as in its quests: recited
SELF = ("personality", "speech", "routine", "worries")  # about the resident itself: no 他 or 她 when its gender is 不明
LABELS = {"personality": "個性", "speech": "說話方式", "phrases": "口頭禪", "routine": "作息", "people": "人際",
          "worries": "心事", "guesses": "推想", "relations": "人際關係"}
EDITORIAL = ("譯名未確認", "wowhead")
RACES = ("人類", "矮人", "地精", "夜精靈", "獸人", "牛頭人", "不死族", "食人妖", "天裔精靈", "哥布林", "高等精靈", "其他")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure(conn) -> None:
    conn.executescript(SCHEMA)
    have = set(dbconn.columns(conn, "residents"))
    for col in ("race", "class_name", "gender", "guesses", "relations"):
        if col not in have:
            conn.execute(f"ALTER TABLE residents ADD COLUMN {col} TEXT")
    if "auto" not in set(dbconn.columns(conn, "resident_checks")):
        conn.execute("ALTER TABLE resident_checks ADD COLUMN auto TEXT")      # what the server's own look found
    for en, cls in CLASS_OF.items():                    # a trainer's class, where nobody has said one
        conn.execute("UPDATE residents SET class_name=? WHERE role_en=? AND COALESCE(class_name,'')=''", (cls, en))


def set_kin(conn, rid: str, race: Optional[str] = None, cls: Optional[str] = None, gender: Optional[str] = None) -> bool:
    """A resident's race, class or gender as someone filled it (a name, or '' to clear): kept on the card as it is, no
    new version, since it is who the NPC is in the game, not what was written to play it by. True when it changed."""
    r = conn.execute("SELECT race, class_name, gender FROM residents WHERE id=?", (rid,)).fetchone()
    if not r:
        return False
    given = {"race": race, "class_name": cls, "gender": gender}
    new = {k: r[k] if v is None else (v.strip()[:20] or None) for k, v in given.items()}
    if new == {k: r[k] for k in given}:
        return False
    conn.execute("UPDATE residents SET race=?, class_name=?, gender=? WHERE id=?", (*new.values(), rid))
    return True


def tie_problems(text: str) -> List[str]:
    """What is wrong with the lines of 人際關係 (「對象｜關係｜依據」), said so a collaborator can put it right."""
    bad = []
    for line in (x.strip() for x in (text or "").splitlines()):
        if not line:
            continue
        parts = [x.strip() for x in re.split(r"[｜|]", line)]
        if len(parts) != 3 or not all(parts):
            bad.append(f"「{line}」要寫成「對象｜關係｜依據」三段")
        elif parts[1] not in TIES:
            bad.append(f"「{line}」的關係要是 {'、'.join(TIES)} 其中一個")
        elif not any(parts[2].startswith(b) for b in BASES):
            bad.append(f"「{line}」的依據要以 {'、'.join(BASES)} 開頭（例如「任務 quest:10」）")
    return bad


def _plain(text: str) -> str:
    return re.sub(r"[\s，。！？、「」『』《》〈〉：；…—,.!?:;'\"（）()]+", "", text or "")


def lint(conn, world, card: Dict[str, Any]) -> Dict[str, List[str]]:
    """What the server can tell by itself about a card as it is now (out()), with no fact checked: {passed, problems},
    each said so the writer can put it right. Its words are not its quests' (SAME_RUN in a row); no $N, no editor's
    words; who 人際關係 names on the strength of a quest or the game's text is someone the game or a card has, and a
    quest:N it gives is one this NPC or that person gives or ends; no 他 or 她 about itself when its gender is 不明."""
    fields = {k: ("\n".join(card.get(k) or []) if k == "phrases" else card.get(k) or "") for k in LABELS}
    problems, passed = [], []

    bad = [LABELS[k] for k, v in fields.items() if re.search(r"\$[A-Za-z]", v)]
    bad += [f"{LABELS[k]}有「{w}」" for k, v in fields.items() for w in EDITORIAL if w in v.lower()]
    if bad:
        problems.append("不要寫 $N 這類代號（寫「冒險者」）、也不要寫編輯用的字（譯名未確認、Wowhead）：" + "、".join(bad))
    else:
        passed.append("沒有代號和編輯用字")

    texts = []
    if world is not None and world.available() and card.get("quests"):
        with world.conn() as c:
            for q in card["quests"]:
                r = c.execute("SELECT name_zh, text_zh FROM world_quests WHERE quest_id=?", (q,)).fetchone()
                t = json.loads(r["text_zh"]) if r and r["text_zh"] else {}
                texts += [(r["name_zh"], _plain(v)) for v in t.values() if isinstance(v, str)]
    said = []
    for k, v in fields.items():
        if k == "relations":
            continue
        mine = _plain(v)
        for quest, text in texts:
            runs = {text[i:i + SAME_RUN] for i in range(len(text) - SAME_RUN + 1)}
            if any(mine[i:i + SAME_RUN] in runs for i in range(len(mine) - SAME_RUN + 1)):
                said.append(f"{LABELS[k]}跟〈{quest}〉的原文")
                break
    if said:
        problems.append(f"有連續 {SAME_RUN} 個字以上跟任務原文一樣，請用自己的話寫：" + "、".join(said))
    else:
        passed.append("沒有照抄任務原文")

    bad = []
    lines = [x.strip() for x in (card.get("relations") or "").splitlines() if x.strip()]
    if lines and world is not None and world.available():
        known = {r[0] for r in conn.execute("SELECT name FROM residents")}
        with world.conn() as c:
            def npc(name):
                return c.execute("SELECT quest_starts, quest_ends FROM world_npcs WHERE name_zh=?", (name,)).fetchall()
            own = c.execute("SELECT quest_starts, quest_ends FROM world_npcs WHERE npc_id=?", (card["npc_id"],)).fetchall()
            for line in lines:
                parts = [x.strip() for x in re.split(r"[｜|]", line)]
                if len(parts) != 3 or parts[2].startswith("推想") or parts[0] == "冒險者":
                    continue
                theirs = npc(parts[0])
                if not theirs and parts[0] not in known:
                    bad.append(f"「{line}」的對象在遊戲資料和居民卡裡都找不到這個名字（要用遊戲的譯名；是推想的話依據寫「推想」）")
                    continue
                gives = {q for r in own + theirs for col in ("quest_starts", "quest_ends") for q in json.loads(r[col] or "[]")}
                for q in re.findall(r"quest[:：]\s*(\d+)", parts[2]):
                    if int(q) not in gives:
                        bad.append(f"「{line}」的 quest:{q} 不是這個 NPC 或{parts[0]}給的、收的任務")
    if bad:
        problems.append("人際關係：" + "；".join(bad))
    else:
        passed.append("人際關係的對象和任務對得上")

    if (card.get("gender") or "") == "不明":
        bad = [LABELS[k] for k in SELF if re.search("[他她]", re.sub("他們|她們|其他|他人|其它", "", fields.get(k) or card.get(k) or ""))]
        if bad:
            problems.append("性別是「不明」，" + "、".join(bad) + "裡不要用「他」「她」，用名字或職稱")
        else:
            passed.append("性別不明時沒有用他／她")
    return {"passed": passed, "problems": problems}


def out(r) -> Dict[str, Any]:
    d = dict(r)
    for k in LISTS:
        d[k] = json.loads(d[k]) if d.get(k) else []
    d["check"] = d.pop("check_flag")
    return d


def quotes(world, npc_id: int, quests: List[int], limit: int = 8, cut: int = 400) -> List[Dict[str, Any]]:
    """What the NPC says in the quests it gives (the game's own words): [{quest_id, quest, text}], zh only."""
    if not quests or world is None or not world.available():
        return []
    got = []
    with world.conn() as c:
        for q in quests:
            r = c.execute("SELECT name_zh, text_zh FROM world_quests WHERE quest_id=?", (q,)).fetchone()
            t = json.loads(r["text_zh"]) if r and r["text_zh"] else {}
            text = re.sub(r"\$[Bb]", "\n", t.get("description") or "").strip()
            if text and not re.search(r"[A-Za-z]{5,}\s+[A-Za-z]{3,}\s+[A-Za-z]{3,}", text):     # an English text: not the game's zh
                got.append({"quest_id": q, "quest": r["name_zh"], "text": text[:cut]})
            if len(got) >= limit:
                break
    return got


class ResidentIn(BaseModel):
    npc_id: int = Field(description="the NPC by game ID: its name, side, level and quests come from the game data")
    town: Optional[str] = Field(None, max_length=80, description="where it lives: a 地區 row (region:12) or its name (閃金鎮)")
    role: Optional[str] = Field(None, max_length=60, description="what it does, as residents would say it (旅店老闆); "
                                "left out: from the game's own words for it")
    race: Optional[str] = Field(None, max_length=20, description="its race (人類); left out: as the card has it")
    class_name: Optional[str] = Field(None, max_length=20, description="its class (牧師); left out: as the card has it, or a trainer's own")
    gender: Optional[str] = Field(None, max_length=20, description="男, 女 or 不明; left out: as the card has it")
    personality: str = Field("", max_length=1000, description="what it is like")
    speech: str = Field("", max_length=1000, description="how it talks: its words, its tone, what it never says")
    phrases: List[str] = Field(default_factory=list, max_length=10, description="what it says often, in its own words (not quoted from quests)")
    routine: str = Field("", max_length=800, description="its day")
    people: str = Field("", max_length=1000, description="who it gets on with, or not, as the game shows it")
    worries: str = Field("", max_length=800, description="what weighs on it now")
    guesses: str = Field("", max_length=1000, description="what is guessed, not shown by the game (kept apart from the rest)")
    relations: str = Field("", max_length=2000, description="one line for each person: 對象｜關係｜依據 (TIES, BASES)")
    topics: List[str] = Field(default_factory=list, max_length=30, description="what it would talk about (names, as 背景知識's 關於)")
    sources: List[str] = Field(default_factory=list, max_length=10, description="what the card rests on, said as it is")
    by: Optional[str] = Field(None, max_length=80, description="who wrote it")


def check(conn, rid: str, result: str, note: str = "", suggestion: str = "", basis: str = "", checker: str = "",
          via: str = "", world=None) -> Optional[Dict[str, Any]]:
    """A checker's answer about a card as it is now, kept and acted on as for 背景知識 (lore.check). 正確 lets it pass
    only with what the check rests on (basis; the owner's needs none) and once the server's own look (lint) finds
    nothing wrong; what that look found is kept with the check, so what let a card pass can be seen later. 需要修改
    and 有疑問 hold it back, and a card that had passed is a draft again (its checks kept). 無法查證 is only kept."""
    r = conn.execute("SELECT * FROM residents WHERE id=?", (rid,)).fetchone()
    if not r or result not in lore.RESULTS:
        return None
    checker = " ".join((checker or "查核者").split())[:80]
    stamp = _now()
    kind = lore.RESULTS[result]
    auto = lint(conn, world, out(r)) if kind == "right" else None
    conn.execute("INSERT INTO resident_checks (resident_id, version, result, note, suggestion, basis, checker, checked_at, via, auto) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?)", (rid, r["version"], result, note[:4000], suggestion[:4000], basis[:2000], checker,
                                                 stamp, via, json.dumps(auto, ensure_ascii=False) if auto else None))
    said = f"第 {r['version']} 版：{result}（{checker}，{stamp[:10]}）" + (f"：{note[:200]}" if note else "")
    if kind == "right" and auto["problems"]:
        conn.execute("UPDATE residents SET check_flag='fix', check_note=? WHERE id=?",
                     (said + "\n沒有通過，自動檢查找到：" + "；".join(auto["problems"]), rid))
    elif kind == "right" and not basis.strip() and via != "owner":
        conn.execute("UPDATE residents SET check_note=? WHERE id=?", (said + "\n沒有通過：標「正確」要寫查核依據（看了什麼）", rid))
    elif kind == "right":
        who = json.loads(r["confirmed_by"] or "[]")
        if checker not in who:
            who.append(checker)
        conn.execute("UPDATE residents SET status='confirmed', confirmed_at=COALESCE(confirmed_at, ?), confirmed_by=?, check_flag=NULL, "
                     "check_note=? WHERE id=?", (stamp, json.dumps(who, ensure_ascii=False),
                                                said + f"\n通過自動檢查：{'、'.join(auto['passed'])}", rid))
    elif kind in ("fix", "doubt"):
        conn.execute("UPDATE residents SET status='draft', confirmed_at=NULL, confirmed_by=NULL, check_flag=?, check_note=? WHERE id=?",
                     (kind, said + ("（原本已確認，改回草稿）" if r["status"] == "confirmed" else ""), rid))
    else:
        conn.execute("UPDATE residents SET check_note=? WHERE id=?", (said, rid))
    return out(conn.execute("SELECT * FROM residents WHERE id=?", (rid,)).fetchone())


def register(app, db, can_read, owner_only, world=None) -> Dict[str, Any]:
    """GET /api/v1/residents, GET /api/v1/residents/{id} (any token that reads: the game's people, no player in them);
    PUT /api/v1/residents and POST /api/v1/residents/{id}/confirm (the server's own token)."""
    with db() as conn:
        ensure(conn)
    dep = [Depends(can_read)]

    def town_of(conn, town: Optional[str]) -> Optional[str]:
        if not town:
            return None
        r = conn.execute("SELECT id FROM entities WHERE kind='region' AND (id=? OR name=?) ORDER BY origin='notion' DESC LIMIT 1",
                         (town, town)).fetchone()
        if not r:
            raise HTTPException(422, f"{town}: no such 地區")
        return r["id"]

    def game(npc_id: int) -> Dict[str, Any]:
        if world is None or not world.available():
            raise HTTPException(503, "world database has not been imported")
        with world.conn() as c:
            n = c.execute("SELECT * FROM world_npcs WHERE npc_id=?", (npc_id,)).fetchone()
        if not n or not n["name_zh"]:
            raise HTTPException(422, f"npc:{npc_id}: not in the game data with a name")
        return {"name": n["name_zh"], "name_en": n["name"], "role_en": n["sub_name"], "level": n["max_level"] or n["min_level"],
                "faction": SIDES.get(n["reaction"] or "", "敵對"), "quests": json.loads(n["quest_starts"] or "[]")}

    @app.get("/api/v1/residents", dependencies=dep)
    def residents(town: Optional[str] = Query(None, max_length=80), q: Optional[str] = Query(None, max_length=60),
                  status: Optional[str] = Query(None, pattern="^(draft|confirmed)$")):
        """The cards: by `town` (a 地區 row or its name), `q` in a name, `status`."""
        with db() as conn:
            tid = town_of(conn, town) if town else None
            rows = [out(r) for r in conn.execute("SELECT * FROM residents ORDER BY town, name")]
        rows = [r for r in rows if (not tid or r["town"] == tid) and (not status or r["status"] == status)
                and (not q or q in r["name"] or q.lower() in (r["name_en"] or "").lower())]
        return {"total": len(rows), "items": rows}

    @app.get("/api/v1/residents/{rid}", dependencies=dep)
    def resident(rid: str):
        """A card, with what it rests on: what the NPC says in its quests (quotes), what players saw it say (said, an
        aid), and the 背景知識 notes about it (notes: id, title, status)."""
        with db() as conn:
            r = conn.execute("SELECT * FROM residents WHERE id=?", (rid,)).fetchone()
            if not r:
                raise HTTPException(404, "no such resident")
            card = out(r)
            card["said"] = gametext.for_npc(conn, card["npc_id"], 20)["said"]
            card["notes"] = [{"id": n["id"], "title": n["title"], "status": n["status"]}
                             for n in lore.about(conn, [card["name"]])["notes"]][:30]
            card["checks"] = [dict(c) for c in conn.execute("SELECT * FROM resident_checks WHERE resident_id=? ORDER BY id DESC", (rid,))]
        card["quotes"] = quotes(world, card["npc_id"], card["quests"])
        card["guess_voice"] = GUESS_VOICE
        return card

    def write(body: ResidentIn, by: str = "站長") -> Dict[str, Any]:
        bad = tie_problems(body.relations)
        if bad:
            raise HTTPException(422, "人際關係：" + "；".join(bad))
        g = game(body.npc_id)
        now = _now()
        with db() as conn:
            old = conn.execute("SELECT * FROM residents WHERE npc_id=?", (body.npc_id,)).fetchone()
            town = town_of(conn, body.town) if body.town else (old["town"] if old else None)
            vals = {"personality": body.personality.strip(), "speech": body.speech.strip(),
                    "phrases": json.dumps([p.strip() for p in body.phrases if p.strip()], ensure_ascii=False),
                    "routine": body.routine.strip(), "people": body.people.strip(), "worries": body.worries.strip(),
                    "guesses": body.guesses.strip(), "relations": "\n".join(x.strip() for x in body.relations.splitlines() if x.strip()),
                    "topics": json.dumps([t.strip() for t in body.topics if t.strip()], ensure_ascii=False)}
            frame = {"name": g["name"], "name_en": g["name_en"], "town": town, "faction": g["faction"],
                     "role": (body.role or "").strip() or ROLES.get(g["role_en"] or "") or (old["role"] if old else None),
                     "role_en": g["role_en"], "level": g["level"], "quests": json.dumps(g["quests"]),
                     "sources": json.dumps(body.sources, ensure_ascii=False), "updated_at": now,
                     "race": (body.race or "").strip() or (old["race"] if old else None),
                     "class_name": (body.class_name or "").strip() or (old["class_name"] if old else None)
                     or CLASS_OF.get(g["role_en"] or ""),
                     "gender": (body.gender or "").strip() or (old["gender"] if old else None)}
            if old and all((old[k] or "") == (v or "") for k, v in vals.items()):
                conn.execute("UPDATE residents SET " + ", ".join(f"{k}=?" for k in frame) + " WHERE id=?", (*frame.values(), old["id"]))
                return out(conn.execute("SELECT * FROM residents WHERE id=?", (old["id"],)).fetchone())
            who = (body.by or by)[:80]
            if old:
                conn.execute(dbconn.upsert("resident_versions", ("resident_id", "version", "data", "saved_at"), ("resident_id", "version")),
                             (old["id"], old["version"], json.dumps(dict(old), ensure_ascii=False), now))
                conn.execute("UPDATE residents SET " + ", ".join(f"{k}=?" for k in (*frame, *vals)) +
                             ", written_by=?, status='draft', version=version+1, confirmed_by=NULL, confirmed_at=NULL, check_flag=NULL, "
                             "check_note=NULL WHERE id=?", (*frame.values(), *vals.values(), who, old["id"]))
                rid = old["id"]
            else:
                rid = f"npc:{body.npc_id}"
                cols = {"id": rid, "npc_id": body.npc_id, **frame, **vals, "written_by": who, "created_at": now}
                conn.execute(f"INSERT INTO residents ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values()))
            card = out(conn.execute("SELECT * FROM residents WHERE id=?", (rid,)).fetchone())
            found = lint(conn, world, card)["problems"]
            if found:                                    # a draft that cannot pass as it is: why, for its writer
                conn.execute("UPDATE residents SET check_flag='fix', check_note=? WHERE id=?",
                             (f"第 {card['version']} 版：自動檢查找到：" + "；".join(found), rid))
                card = out(conn.execute("SELECT * FROM residents WHERE id=?", (rid,)).fetchone())
            return card

    @app.put("/api/v1/residents", dependencies=[Depends(owner_only)])
    def write_route(body: ResidentIn):
        """Write a card or change one (by its NPC). The game's part (name, side, level, quests) comes from the game data.
        Changing what it is written to be like makes it a new version and a draft again, its checks started over."""
        return write(body)

    @app.post("/api/v1/residents/{rid}/confirm", dependencies=[Depends(owner_only)])
    def confirm(rid: str):
        with db() as conn:
            got = check(conn, rid, "正確", checker="站長", via="owner", world=world)
        if not got:
            raise HTTPException(404, "no such resident")
        return got

    return {"write": write, "game": game, "quotes": lambda npc_id, quests: quotes(world, npc_id, quests),
            "check": lambda conn, *a, **k: check(conn, *a, world=world, **k), "lint": lambda conn, card: lint(conn, world, card)}

