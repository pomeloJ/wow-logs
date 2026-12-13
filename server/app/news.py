"""號外 (a party's tabloid): a front page about one session or part of it, put together from its record.

No model writes it: each story is a sentence pattern filled with the record's own numbers, and which stories
a page carries depends on what happened (no one fell: the obituaries are off; no nemesis: no wanted poster).
Where a story has more than one way of saying it, the session picks one, the same one every time it is opened.
Nothing is made up: no quotes, no figures the record does not hold."""
import hashlib
import random
from datetime import timedelta
from typing import Any, Dict, List, Optional

from .cover import _at, _inside, runs_of, roles_of, span

DIGITS = "零一二三四五六七八九"
WEEK = "一二三四五六日"
WEATHER = {"snow": "雪", "rain": "雨", "sandstorm": "沙塵", "storm": "暴風雨", "clear": "晴", "fog": "霧"}


def cnum(n: int) -> str:
    """35 → 三十五, 10 → 十, 2 → 二 (numbers in a headline)."""
    n = int(n)
    if n < 10:
        return DIGITS[n]
    if n < 20:
        return "十" + (DIGITS[n - 10] if n > 10 else "")
    if n < 100:
        return DIGITS[n // 10] + "十" + (DIGITS[n % 10] if n % 10 else "")
    return str(n)


def two(n: int) -> str:
    """How many, said: 兩 for two (兩人, 兩度), else cnum."""
    return "兩" if n == 2 else cnum(n)


def long(sec: float) -> str:
    """How long, said: 三十五分鐘, 兩小時十二分."""
    h, m = divmod(int(round(sec / 60)), 60)
    return (f"{two(h)}小時" + (f"{cnum(m)}分" if m else "")) if h else f"{cnum(m)}分鐘"


def num(n: float) -> str:
    return f"{int(round(n)):,}"


def money(c: int) -> str:
    g, s = divmod(int(c) // 100, 100)
    return (f"{g} 金 {s} 銀" if s else f"{g} 金") if g else f"{s} 銀" if s else f"{c} 銅"


def paper(d: Dict[str, Any], parts: List[Dict[str, Any]], f: Dict[str, Any], seed: str, link: str,
          photo: Optional[Dict[str, Any]] = None, tz: float = 8) -> Dict[str, Any]:
    """The front page's stories. `f` is the cover's facts (its title, highlight, party with roles)."""
    rng = random.Random(int(hashlib.sha1(seed.encode()).hexdigest()[:8], 16))
    pick_one = lambda *ways: rng.choice(ways)
    local = lambda ts: _at(ts) + timedelta(hours=tz)
    hm = lambda ts: f"{local(ts):%H:%M}"

    def said(ts: str) -> str:                       # 00:11 → 凌晨零點十一分
        t = local(ts)
        part = "凌晨" if t.hour < 5 else "清晨" if t.hour < 8 else "上午" if t.hour < 12 else \
            "中午" if t.hour < 13 else "下午" if t.hour < 18 else "晚間"
        h = t.hour if t.hour <= 12 else t.hour - 12
        return f"{part}{'零' if h == 0 else cnum(h)}點" + (f"{cnum(t.minute)}分" if t.minute else "整")

    full = d.get("full_names") or {}
    me = (d.get("owner") or {}).get("name") or "我"
    names = [me] + [m["name"] for m in d.get("members") or []]
    fn = lambda n: full.get(n) or n
    meter = (d.get("meter") or {}).get("members") or []
    roles = roles_of(meter)
    stats = d.get("stats") or {}
    name, runs = runs_of(parts)
    wins = [(r["started_at"], r["ended_at"]) for r in runs]
    place = name or f["title"]
    start = local(d["started_at"])

    # bosses in order, each with its first fall; tries before it
    falls, wipes = [], 0
    for e in sorted(d.get("encounters") or [], key=lambda e: e["timestamp"]):
        if wins and not _inside(e["timestamp"], wins):
            continue
        if e.get("success"):
            if e["name"] not in [b["name"] for b in falls]:
                falls.append({"name": e["name"], "at": e["timestamp"]})
        else:
            wipes += 1
    total = len({b["name"] for r in runs for b in r.get("bosses") or []}) or len(falls)
    dead = {x["name"]: x["deaths"] for x in d.get("deaths_by") or [] if x.get("deaths")}
    deaths = sum(dead.values()) or d.get("deaths") or 0
    ups = [(h.get("name") or me, h["level"]) for h in d.get("highlights") or []
           if h.get("type") in ("LEVEL_UP", "GROUP_MEMBER_LEVEL_UP") and h.get("level")]
    kills = stats.get("kills") or 0
    pick = f.get("pick") or {}

    # ------------------------------------------------ the headline: from the cover's highlight
    kind = pick.get("kind")
    if kind == "faster":
        mins = max(1, round((pick["runs"][0]["seconds"] - min(r["seconds"] for r in pick["runs"])) / 60))
        head = pick_one([pick["label"].replace("快了", ""), f"快了{cnum(mins)}分鐘"], [place, f"快{cnum(mins)}分破紀錄"])
    elif kind == "oneshot" and pick.get("label", "").startswith("滅了"):
        head = [f"滅{two(wipes or 1)}次", f"終斬{pick['big']}"]
    elif kind == "oneshot":
        mins = round(d.get("duration", 0) / 60)
        head = pick_one([f"{cnum(mins)}分鐘", f"血洗{place}"] if mins < 100 else [place, "一夜血洗"],
                        ["一次不滅", f"橫掃{place}"], [place, f"{two(len(falls))}首領全倒"])
    elif kind == "nemesis":
        count = next((m["count"] for m in d.get("top_monsters") or [] if m["name"] == pick["big"]), 0)
        head = pick_one([pick["big"], f"{cnum(count)}隻落網" if count else "肆虐" + place], [pick["big"], "肆虐" + place])
    elif kind == "levelup":
        head = pick_one([f"{two(len({n for n, _ in ups}))}人升級" if len({n for n, _ in ups}) > 1 else f"{me}升級",
                         f"{place}之夜"], [place, "喜迎升級"])
    else:
        hours = d.get("duration", 0) / 3600
        head = [place, f"漫遊{cnum(round(hours))}小時" if hours >= 1 else f"{cnum(round(hours * 60))}分鐘巡禮"]

    # the line under it
    if name:
        deck = (f"{two(len(falls))}首領全數一次過" if falls and not wipes and len(falls) >= total else
                f"拿下 {len(falls)} / {total} 首領" + (f"　滅團 {wipes} 次" if wipes else "")) if falls else f"{len(runs)} 趟{place}"
        deck += "　全隊無人倒地" if not deaths else f"　陣亡 {deaths} 次"
    else:
        bits = [f"擊殺 {kills} 名敵人" if kills else "", f"交了 {d.get('quests_completed')} 個任務" if d.get("quests_completed") else "",
                f"{two(len({n for n, _ in ups}))}人升級" if ups else ""]
        deck = "　".join(b for b in bits if b) or f"共 {span(d.get('duration') or 0)}"

    # ------------------------------------------------ the lead story
    who = "、".join(names)
    party = f"{who}一行{two(len(names))}人" if len(names) > 1 else f"{me}獨自"
    began = (runs[0]["started_at"] if runs else d["started_at"])
    paras = []
    if name:
        p1 = f"【本報訊】{cnum(local(began).day)}日{said(began)}，{party}踏入{place}" + \
             (f"，前後共跑了{two(len(runs))}趟。" if len(runs) > 1 else "。")
        if falls:
            after = (_at(falls[0]["at"]) - _at(began)).total_seconds()
            when = "不到兩分鐘" if after < 120 else f"僅 {round(after / 60)} 分鐘" if after < 600 else f" {round(after / 60)} 分鐘後"
            p1 += pick_one(f"進門{when}，{falls[0]['name']}即告倒下。", f"進門{when}，{falls[0]['name']}便應聲倒地。")
        paras.append(p1)
        rest = falls[1:]
        p2 = ""
        if len(rest) >= 2:
            p2 = "隨後" + "、".join(f"{b['name']}（{hm(b['at'])}）" for b in rest) + pick_one("相繼落敗。", "接連倒下。")
        elif rest:
            p2 = f"隨後{rest[0]['name']}（{hm(rest[0]['at'])}）也應聲倒地。"
        if len(runs) > 1:
            p2 += "各趟用時：" + "、".join(f"第{cnum(i + 1)}趟 {round(r['duration'] / 60)} 分" for i, r in enumerate(runs[:4])) + "。"
        p2 += f"全程{long(d.get('duration') or 0)}，擊殺 {kills} 名敵人，"
        if falls and not wipes and not deaths:
            p2 += pick_one(f"{two(len(falls))}名首領全數一次拿下，全隊無一人倒地。", "沒有滅團，也沒有人倒下，乾淨俐落。")
        elif wipes:
            p2 += f"途中滅團 {wipes} 次，最終拿下 {len(falls)} 名首領。"
        else:
            p2 += "、".join(dead) + "曾經倒下，所幸無礙大局。"
        paras.append(p2)
    else:
        zones = (d.get("zones") or [])[:3]
        paras.append(f"【本報訊】{cnum(start.day)}日{said(d['started_at'])}起，{party}在{'、'.join(zones) or place}一帶活動。")
        bits = [f"擊殺 {kills} 名敵人" if kills else "", f"交了 {d['quests_completed']} 個任務" if d.get("quests_completed") else "",
                f"{me}進帳 {num(stats['xp'])} 點經驗" if stats.get("xp") else ""]
        paras.append(f"全程{long(d.get('duration') or 0)}" + "".join("，" + b for b in bits if b) + "。")

    # ------------------------------------------------ the stories beside it: what this night had
    stories = []
    taken = sum(m.get("taken") or 0 for m in meter)
    dmg_total = sum(m.get("damage") or 0 for m in meter)
    last_hits = {k["name"]: k["kills"] for k in d.get("kills_by") or []}
    for m in meter:
        role = roles.get(m["name"])
        dmg, heal = m.get("damage") or 0, m.get("healing") or 0
        if role == "補" and heal:
            if heal >= 5 * max(1, dmg):
                none = not last_hits.get(m["name"])
                stories.append({"score": 3, "tag": "獨家", "red": True,
                                "title": [f"{m['name']}", "一刀未補　只顧補血" if none else "專心補血　無暇他顧"],
                                "body": f"本報記者翻查紀錄發現，{m['name']}整場只打出 {num(dmg)} 點傷害" +
                                        ("，補刀數掛零" if none else "") + f"，卻補了 {num(heal)} 點血，是自身傷害的 {round(heal / max(1, dmg))} 倍。"})
            else:
                stories.append({"score": 1.6, "tag": "後勤", "title": [f"補師{m['name']}", f"補了{cnum(round(heal / 10000))}萬點血" if heal >= 10000 else "默默補血"],
                                "body": f"{m['name']}整場治療 {num(heal)} 點，同時也打出 {num(dmg)} 點傷害，兩頭兼顧。"})
        if role == "坦" and taken and (m.get("taken") or 0) >= 0.6 * taken:
            share = (m.get("taken") or 0) / taken
            stories.append({"score": 2.5, "tag": "前線", "title": [f"{m['name']}一人", f"扛下{cnum(round(share * 10))}成傷害"],
                            "body": f"全隊共承受 {num(taken)} 點傷害，坦克{m['name']}獨自吃下 {num(m['taken'])} 點，佔 {round(share * 100)}%。"
                                    f"其餘{two(len(meter) - 1)}人加起來只有 {num(taken - m['taken'])} 點。"})
    hitters = sorted(meter, key=lambda m: -(m.get("damage") or 0))
    if len(hitters) >= 2 and dmg_total:
        a, b = hitters[0], hitters[1]
        close = (a["damage"] - b["damage"]) / max(1, a["damage"]) < 0.12
        stories.append({"score": 2.8 if close else 1.8, "tag": "戰力",
                        "title": ["火力之爭", f"{a['name']}險勝"] if close else ["火力第一", a["name"]],
                        "body": f"{a['name']}打出 {num(a['damage'])} 點傷害，佔全隊 {round(a['damage'] / dmg_total * 100)}%" +
                                (f"，與{b['name']}只差 {num(a['damage'] - b['damage'])} 點。" if close else "，遙遙領先。")})
    if last_hits:
        top, n = max(last_hits.items(), key=lambda kv: kv[1])
        if n >= 10:
            stories.append({"score": 1.7, "tag": "排行", "title": ["補刀王", f"{top}{cnum(n) if n < 100 else n}刀"],
                            "body": f"全場 {sum(last_hits.values())} 次最後一擊，{top}一人拿下 {n} 次，"
                                    + pick_one("搶怪手速無人能及。", "專挑殘血的下手。")})
    if stats.get("xp") and not name:
        stories.append({"score": 1.2, "tag": "財經", "title": [me, f"進帳{num(stats['xp'])}經驗"],
                        "body": f"{me}全程獲得 {num(stats['xp'])} 點經驗" +
                                (f"，換算每小時約 {num(stats['xp'] / (d['duration'] / 3600))} 點。" if d.get("duration", 0) >= 600 else "。")})
    # the wanted poster: what was felled most, or hit hardest
    hurt: Dict[str, int] = {}
    for t in (d.get("meter") or {}).get("threats") or []:
        hurt[t["enemy"]] = hurt.get(t["enemy"], 0) + (t.get("amount") or 0)
    worst = max(hurt, key=hurt.get) if hurt else None
    most = (d.get("top_monsters") or [None])[0]
    wanted = None
    if most and most.get("count", 0) >= 5:
        crimes = []
        if hurt.get(most["name"]):
            crimes.append(f"罪狀：重擊本報隊伍 {num(hurt[most['name']])} 點" + ("，今晚下手最重" if most["name"] == worst else ""))
        else:
            crimes.append(f"罪狀：成群出沒於{place}")
        crimes.append(f"下場：{most['count']} 名同夥全數落網")
        wanted = {"name": most["name"], "lines": crimes}
    elif worst:
        wanted = {"name": worst, "lines": [f"罪狀：重擊本報隊伍 {num(hurt[worst])} 點", "下場：在逃，本報持續追蹤"]}
    stories.sort(key=lambda s: -s["score"])
    stories = stories[:2 if wanted else 3]

    # ------------------------------------------------ the odd story (怪談 / 八卦)
    odd = []
    if name:
        entries = [h["timestamp"] for h in d.get("highlights") or []
                   if h.get("type") == "INSTANCE_ENTERED" and h.get("timestamp") and (not wins or _inside(h["timestamp"], wins))]
        extra = entries[len(runs):] if len(entries) > len(runs) else []
        if extra:
            before = sum(1 for b in falls if b["at"] < extra[0])
            mins = max(1, round((_at(extra[-1]) - _at(extra[0])).total_seconds() / 60))
            odd.append({"score": 2, "tag": "怪談", "title": f"{said(extra[0])[2:]}　{two(len(extra))}度進出{place}大門",
                        "body": "紀錄顯示，" + ("一行人" if len(names) > 1 else me) + (f"在擊敗第{cnum(before)}名首領後，" if before else "進門後不久，") +
                                f"於{cnum(mins)}分鐘內{two(len(extra))}度重新踏入{place}。" +
                                pick_one("究竟是走錯門還是忘了東西，本報仍在追查。", "是迷路還是回頭撿東西，眾說紛紜。")})
    for m in d.get("members") or []:
        end = next((s[1] for s in m.get("spans") or [] if s[1]), None)
        if m.get("left") and end and d["started_at"] <= end <= d["ended_at"]:
            odd.append({"score": 1.8, "tag": "八卦", "title": f"{m['name']}　{hm(end)} 悄悄離隊",
                        "body": f"{m['name']}於 {hm(end)} 離開隊伍，" + pick_one("去向不明，本報記者正在追蹤。", "臨走前沒有留下隻字片語。")})
    if d.get("duration", 0) >= 1200 and stats.get("combat_seconds") is not None:
        share = stats["combat_seconds"] / d["duration"]
        if share < 0.2:
            odd.append({"score": 1.2, "tag": "八卦", "title": f"{cnum(round((1 - share) * 10))}成時間不在戰鬥",
                        "body": f"全程{span(d['duration'])}，真正在戰鬥的只有{span(stats['combat_seconds'])}（{round(share * 100)}%）。"
                                "其餘時間在做什麼，本報不便多問。"})
    odd.sort(key=lambda s: -s["score"])

    # ------------------------------------------------ the small boxes: good news, the market, the dead
    joy = [f"賀　{fn(n)}　榮升 {lv} 級" for n, lv in ups]
    joy += [f"賀　{fn(me)}　達成成就「{h['name']}」" for h in d.get("highlights") or []
            if h.get("type") == "ACHIEVEMENT_EARNED" and h.get("name")]
    if not joy and d.get("quests"):
        joy = [f"賀　完成任務「{q['name']}」" for q in d["quests"][:3]]
    loot = [(i, me) for i in d.get("my_loot") or []] + [(i, m["name"]) for m in d.get("member_loot") or [] for i in m.get("items") or []]
    gear = [x for x in loot if x[0].get("count", 1) == 1 and x[0].get("value")]
    market = None
    if gear:
        item, finder = max(gear, key=lambda x: x[0]["value"])
        market = f"今晚最值錢拾獲物：「{item['name']}」，店價 {money(item['value'])}，落入{finder}手中。" + \
                 (f"全隊拾獲物合計值 {money(stats['loot_value'])}。" if stats.get("loot_value") else "")
    if dead:
        obit = {"empty": False, "lines": [f"沉痛哀悼　{fn(n)}" + (f"　倒下 {k} 次" if k > 1 else "") for n, k in dead.items()],
                "note": pick_one("願其早日跑回屍體。", "靈魂醫者已在路上。")}
    else:
        obit = {"empty": True, "lines": [], "note": pick_one("本期無人倒下，本欄停刊一日。", "全員健在，本欄無稿可登。")}

    # ------------------------------------------------ the strip of news flashes and the top of the page
    flash = []
    if falls:
        flash.append(f"{two(len(falls))}首領全數一次過" if not wipes and len(falls) >= total else f"拿下 {len(falls)} 名首領")
    flash.append("全隊零陣亡" if not deaths else f"陣亡 {deaths} 次")
    if ups:
        flash.append(f"{two(len({n for n, _ in ups}))}人當場升級" if len({n for n, _ in ups}) > 1 else f"{ups[0][0]}升上 {ups[-1][1]} 級")
    if last_hits:
        top, n = max(last_hits.items(), key=lambda kv: kv[1])
        flash.append(f"補刀王{top} {n} 刀")
    if d.get("quests_completed") and not name:
        flash.append(f"交了 {d['quests_completed']} 個任務")
    weather = [e for e in d.get("timeline") or [] if e.get("type") == "WEATHER_CHANGED" and e.get("weather") in WEATHER]
    edition = "凌晨版" if start.hour < 5 else "早報" if start.hour < 11 else "午後版" if start.hour < 17 else "晚報"
    caption = None
    if photo:
        caption = (f"▲ 一行人於{place}" + (f"內{photo['moment'].replace('擊殺 ', '擊殺')}" if photo.get("moment") else "") +
                   f"。（圖／{me} 攝於 {hm(photo['taken_at'])}）") if photo.get("kind") == "shot" else f"▲ {f['place']['zone'] if f.get('place') else place}一帶。（地圖）"
    end = local(d["ended_at"])
    return {
        "date": f"{start:%Y}年{start.month}月{start.day}日　星期{WEEK[start.weekday()]}　{edition}",
        "weather": f"天氣：{weather[-1].get('zone_name') or ''} {WEATHER[weather[-1]['weather']]}" if weather else None,
        "topic": f"{place}專題", "window": f"{start:%H:%M} – {'現在' if d.get('ongoing') else f'{end:%H:%M}'} 現場直擊",
        "flash": flash[:5], "head": head, "deck": deck, "paras": paras,
        "photo": {"url": photo["url"], "kind": photo["kind"], "caption": caption} if photo else None,
        "stories": stories, "wanted": wanted, "odd": odd[0] if odd else None,
        "table": [{"name": m["name"], "role": roles.get(m["name"]) or "", "damage": num(m.get("damage") or 0),
                   "healing": num(m.get("healing") or 0), "taken": num(m.get("taken") or 0),
                   "hits": str(last_hits.get(m["name"], 0))}
                  for m in sorted(meter, key=lambda m: ({"坦": 0, "補": 1}.get(roles.get(m["name"]), 2), -(m.get("damage") or 0)))]
        if len(meter) >= 2 else [],
        "joy": joy[:4], "market": market, "obit": obit, "link": link.split("://", 1)[-1],
    }
