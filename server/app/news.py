"""號外 (a party's tabloid): a front page about one session or part of it, put together from its record.

No model writes it: each story is a sentence pattern filled with the record's own numbers, and which stories
a page carries depends on what happened (no one fell: the obituaries are off; no nemesis: no wanted poster).
Where a story has more than one way of saying it, the session picks one, the same one every time it is opened.
Nothing is made up: no quotes, no figures the record does not hold."""
import hashlib
import random
import re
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
          photo: Optional[Dict[str, Any]] = None, tz: float = 8, crew: Optional[List[str]] = None) -> Dict[str, Any]:
    """The front page's stories. `f` is the cover's facts (its title, highlight, party with roles)."""
    rng = random.Random(int(hashlib.sha1(seed.encode()).hexdigest()[:8], 16))
    look = random.Random(int(hashlib.sha1((seed + "/look").encode()).hexdigest()[:8], 16))   # the page's dress, apart from its words
    pick_one = lambda *ways: rng.choice(ways)
    # some nights the paper is in a joking mood: then it adds a wisecrack here and there, and some lines are said the funny way.
    # A joke is the paper's own aside, never something someone said and never a figure the record does not hold.
    joke = random.Random(int(hashlib.sha1((seed + "/joke").encode()).hexdigest()[:8], 16))
    funny = joke.random() < 0.6
    aside = lambda *jokes: joke.choice(jokes) if funny else ""
    wit = lambda plain, *jokes: joke.choice(jokes) if funny else plain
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
    solo = len(names) == 1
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
        head = pick_one([pick["label"].replace("快了", ""), f"快了{cnum(mins)}分鐘"], [place, f"快{cnum(mins)}分破紀錄"],
                        ["刷新紀錄", f"{place}快{cnum(mins)}分"], [f"{place}", "再創新猷"])
    elif kind == "oneshot" and pick.get("label", "").startswith("滅了"):
        head = pick_one([f"滅{two(wipes or 1)}次", f"終斬{pick['big']}"], [pick["big"], f"{two(wipes or 1)}度滅團後伏誅"],
                        ["屢敗屢戰", f"拿下{pick['big']}"])
    elif kind == "oneshot":
        mins = round(d.get("duration", 0) / 60)
        ways = [[f"{cnum(mins)}分鐘", f"血洗{place}"] if mins < 100 else [place, "一夜血洗"],
                ["一次不滅", f"橫掃{place}"], [place, f"{two(len(falls))}首領全倒"]]
        if not deaths:
            ways += [[place, "零失誤"], [f"{me}毫髮無傷" if solo else "全員健在", f"拿下{place}"]]
        head = pick_one(*ways)
    elif kind == "nemesis":
        count = next((m["count"] for m in d.get("top_monsters") or [] if m["name"] == pick["big"]), 0)
        ways = [[pick["big"], "肆虐" + place]]
        if count:
            ways += [[pick["big"], f"{cnum(count)}隻落網"], [f"{cnum(count)}隻{pick['big']}", "全數伏法"]]
        head = pick_one(*ways)
    elif kind == "levelup":
        who_up = list(dict.fromkeys(n for n, _ in ups))
        ways = [[f"{two(len(who_up))}人升級" if len(who_up) > 1 else f"{who_up[0] if who_up else me}升級", f"{place}之夜"],
                [place, "喜迎升級"]]
        if len(who_up) == 1:
            ways.append([who_up[0], f"升上{cnum(max(lv for _, lv in ups))}級"])
        head = pick_one(*ways)
    elif name and falls:
        head = pick_one([place, f"{two(len(falls))}首領倒下"], [f"夜探{place}", f"{two(len(falls))}首領伏誅"])
    else:
        hours = d.get("duration", 0) / 3600
        zones = d.get("zones") or []
        ways = [[place, f"漫遊{cnum(round(hours))}小時" if hours >= 1 else f"{cnum(round(hours * 60))}分鐘巡禮"]]
        if len(zones) >= 3:
            ways += [[f"走過{two(len(zones))}區域", "一路漫遊"], [f"{zones[0]}出發", f"橫越{two(len(zones))}區域"]]
        head = pick_one(*ways)

    if funny:                                       # in a joking mood the headline jokes too
        big = pick.get("big") or place
        zones = d.get("zones") or []
        if kind == "faster":
            mins = max(1, round((pick["runs"][0]["seconds"] - min(r["seconds"] for r in pick["runs"])) / 60))
            ways = [["上次那個紀錄", "已經不算數了"], [place, "越打越熟"], [f"快了{cnum(mins)}分鐘", "首領來不及反應"]]
        elif kind == "oneshot" and pick.get("label", "").startswith("滅了"):
            ways = [[f"滅{two(wipes or 1)}次後", f"{big}終於累了"], [big, "被耐心磨死"]]
        elif kind == "oneshot" and not deaths:
            ways = [[place, "淪為觀光景點"], [f"{place}首領", "集體請假"]]
        elif kind == "oneshot":
            ways = [[place, "打完收工"]] + ([[f"倒了{two(deaths)}次", "但首領倒更多"]] if len(falls) > deaths else [])
        elif kind == "nemesis":
            count = next((m["count"] for m in d.get("top_monsters") or [] if m["name"] == big), 0)
            ways = [[big, "今晚很忙"]] + ([[f"{cnum(count)}隻{big}", "排隊領便當"]] if count else [])
        elif kind == "levelup":
            n_up = len({n for n, _ in ups})
            ways = [[place, "升級畢業典禮"], ["經驗條", "又滿了"], [place, "升級吃到飽"]] + \
                ([[f"{two(n_up)}人升級", "隊伍等級通膨"]] if n_up > 1 else [])
        elif name and falls:
            ways = [[place, f"{two(len(falls))}首領下班"]]
        elif name and len(zones) >= 3:
            ways = [["說好的副本", "變成旅遊團"]]
        elif len(zones) >= 3:
            ways = [[f"{two(len(zones))}區域", "一日遊"], ["地圖", "快被走完了"]]
        else:
            ways = [[place, "散步順便打怪"]]
        head = joke.choice(ways)

    # the line under it
    if name and falls:
        deck = (f"{two(len(falls))}首領全數一次過" if not wipes and len(falls) >= total else
                f"拿下 {len(falls)} / {total} 首領" + (f"　滅團 {wipes} 次" if wipes else ""))
        deck += ("　一次也沒倒下" if solo else "　全隊無人倒地") if not deaths else f"　陣亡 {deaths} 次"
    else:
        zones = d.get("zones") or []
        bits = [f"走過 {len(zones)} 個區域" if len(zones) >= 3 else "",
                f"擊殺 {kills} 名敵人" if kills > 1 else "", f"交了 {d.get('quests_completed')} 個任務" if d.get("quests_completed") else "",
                f"{two(len({n for n, _ in ups}))}人升級" if ups else "",
                f"進帳 {num(stats['xp'])} 經驗" if stats.get("xp") else ""]
        deck = "　".join([b for b in bits if b][:3]) or f"共 {span(d.get('duration') or 0)}"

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
            if after < 600:
                p1 += aside("本報推測，對方連開場台詞都沒唸完。", "對方的出場時間，比廣告還短。", "")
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
            p2 += pick_one(f"{two(len(falls))}名首領全數一次拿下，" + ("自己一次也沒倒下。" if solo else "全隊無一人倒地。"), "沒有滅團，也沒有人倒下，乾淨俐落。")
        elif wipes:
            p2 += f"途中滅團 {wipes} 次，最終拿下 {len(falls)} 名首領。" + aside("修裝備的錢，本報就不幫忙算了。", "過程曲折，結局圓滿。")
        elif dead:
            p2 += "、".join(dead) + "曾經倒下，所幸無礙大局。" + aside("地板的觸感如何，本報改天再做專訪。", "")
        else:
            p2 += pick_one("平安歸來。", "一路沒有倒下。") if solo else pick_one("全隊平安歸來。", "一路無人倒下。")
        if falls and not deaths:
            p2 += aside("靈魂醫者今晚想必很閒。", "")
        paras.append(p2)
        tail = [f"{me}進帳 {num(stats['xp'])} 點經驗" if stats.get("xp") else "",
                f"拾獲物合計值 {money(stats['loot_value'])}" if stats.get("loot_value") else "",
                f"{two(len({n for n, _ in ups}))}人在途中升級" if len({n for n, _ in ups}) > 1 else
                f"{ups[0][0]}在途中升上 {ups[-1][1]} 級" if ups else ""]
        if any(tail):
            paras.append(pick_one("此行", "清點戰果：", "盤點此役，") + "，".join(t for t in tail if t) + "。")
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
                                        ("，補刀數掛零" if none else "") + f"，卻補了 {num(heal)} 點血，是自身傷害的 {round(heal / max(1, dmg))} 倍。" +
                                        aside("其武器據信仍保持全新狀態。", "打怪這種事，就交給別人吧。", "")})
            else:
                stories.append({"score": 1.6, "tag": "後勤", "title": [f"補師{m['name']}", f"補了{cnum(round(heal / 10000))}萬點血" if heal >= 10000 else "默默補血"],
                                "body": f"{m['name']}整場治療 {num(heal)} 點，同時也打出 {num(dmg)} 點傷害，兩頭兼顧。"})
        if role == "坦" and taken and (m.get("taken") or 0) >= 0.6 * taken:
            share = (m.get("taken") or 0) / taken
            stories.append({"score": 2.5, "tag": "前線", "title": [f"{m['name']}一人", f"扛下{cnum(round(share * 10))}成傷害"],
                            "body": f"全隊共承受 {num(taken)} 點傷害，坦克{m['name']}獨自吃下 {num(m['taken'])} 點，佔 {round(share * 100)}%。"
                                    f"其餘{two(len(meter) - 1)}人加起來只有 {num(taken - m['taken'])} 點。" + aside("盾牌上的凹痕，就是最好的證明。", "隊友們請記得說聲謝謝。", "")})
    hitters = sorted(meter, key=lambda m: -(m.get("damage") or 0))
    if len(hitters) >= 2 and dmg_total:
        a, b = hitters[0], hitters[1]
        close = (a["damage"] - b["damage"]) / max(1, a["damage"]) < 0.12
        stories.append({"score": 2.8 if close else 1.8, "tag": "戰力",
                        "title": ["火力之爭", f"{a['name']}險勝"] if close else ["火力第一", a["name"]],
                        "body": f"{a['name']}打出 {num(a['damage'])} 點傷害，佔全隊 {round(a['damage'] / dmg_total * 100)}%" +
                                (f"，與{b['name']}只差 {num(a['damage'] - b['damage'])} 點。" + aside("兩人私下是否偷看傷害統計，本報不得而知。", "")
                                 if close else "，遙遙領先。" + aside("其餘隊員，請再加把勁。", ""))})
    if last_hits:
        top, n = max(last_hits.items(), key=lambda kv: kv[1])
        if n >= 10:
            stories.append({"score": 1.7, "tag": "排行", "title": ["補刀王", f"{top}{cnum(n) if n < 100 else n}刀"],
                            "body": f"全場 {sum(last_hits.values())} 次最後一擊，{top}一人拿下 {n} 次，"
                                    + wit(pick_one("搶怪手速無人能及。", "專挑殘血的下手。"), "被搶走人頭的隊友心情如何，本報不敢採訪。", "專挑殘血的下手，堪稱撿尾刀藝術家。")})
    if stats.get("xp") and not name:
        stories.append({"score": 1.2, "tag": "財經", "title": [me, f"進帳{num(stats['xp'])}經驗"],
                        "body": f"{me}全程獲得 {num(stats['xp'])} 點經驗" +
                                (f"，換算每小時約 {num(stats['xp'] / (d['duration'] / 3600))} 點。" if d.get("duration", 0) >= 600 else "。")})
    if len(names) == 1:
        stories.append({"score": 1.5, "tag": "人物", "title": ["獨行俠", f"{me}單人上陣"],
                        "body": f"沒有隊友，{me}獨自走完這{long(d.get('duration') or 0)}" +
                                (f"，擊殺 {kills} 名敵人" if kills > 1 else "") + "。" + wit(pick_one("本報向其致敬。", "孤單，但不寂寞。"), "隊伍頻道安靜得出奇。", "不用分裝備，也不用等人上廁所。")})
    zones = d.get("zones") or []
    if not falls and len(zones) >= 3:
        stories.append({"score": 1.4, "tag": "行腳", "title": ["一路走過", f"{two(len(zones))}個區域"],
                        "body": ("一行人" if len(names) > 1 else me) + f"從{zones[0]}出發，足跡遍及" + "、".join(zones[1:]) + "。" + (f"沿途打了 {stats['fights']} 場仗。" if stats.get("fights") else "")})
    if (d.get("duration") or 0) >= 3 * 3600:
        stories.append({"score": 1.9, "tag": "長征", "title": [f"連戰{long(d['duration'])}", "鐵人行程"],
                        "body": f"自{said(d['started_at'])}一路打到{said(d['ended_at'])}，全程{long(d['duration'])}。" +
                                (f"期間共打了 {stats['fights']} 場仗。" if stats.get("fights") else "") + aside("椅子想必已經坐出人形。", "")})
    if deaths >= 3 and dead:
        n, k = max(dead.items(), key=lambda kv: kv[1])
        if k >= 0.6 * deaths and k >= 2:
            stories.append({"score": 2.2, "tag": "社會", "title": [n, f"{two(k)}度倒地"],
                            "body": (f"{n}本場倒下 {k} 次，" if solo else f"全隊陣亡 {deaths} 次，其中 {k} 次是{n}，") +
                                    pick_one("地板似乎對其特別有吸引力。", "靈魂醫者已記住這張臉。", "跑屍體的路，大概比副本的路還熟。")})
    if stats.get("money_in") and stats.get("money_in", 0) >= 10000:
        out_ = stats.get("money_out") or 0
        net = stats["money_in"] - out_
        stories.append({"score": 1.3, "tag": "財經", "title": [f"{me}荷包", "進帳" + money(stats["money_in"]).replace(" ", "") if net >= 0 else "本期赤字"],
                        "body": f"{me}本場進帳 {money(stats['money_in'])}，花出 {money(out_)}，" +
                                (f"淨賺 {money(net)}。" + aside("可以考慮請隊友喝一杯了。", "") if net >= 0 else f"倒貼 {money(-net)}。" + pick_one("錢花在哪，本報不便追問。", "修裝備費想必不少。"))})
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
        crimes.append(f"下場：{most['count']} 名同夥全數落網" + aside(f"，家屬請至{place}認領", ""))
        wanted = {"name": most["name"], "lines": crimes}
    elif worst:
        wanted = {"name": worst, "lines": [f"罪狀：重擊本報隊伍 {num(hurt[worst])} 點", "下場：在逃，本報持續追蹤"]}
    # the recorder's own column: the same night written up by another of the party reads differently
    mine = next((m for m in meter if m["name"] == me), None)
    if mine and len(meter) >= 2:
        rank = 1 + sum(1 for m in meter if (m.get("damage") or 0) > (mine.get("damage") or 0))
        bits = [f"打出 {num(mine.get('damage') or 0)} 點傷害，全隊第{cnum(rank)}"]
        if roles.get(me) == "坦":
            bits.append(f"吃下 {num(mine.get('taken') or 0)} 點傷害")
        if (mine.get("healing") or 0) >= 1000:
            bits.append(f"補了 {num(mine['healing'])} 點血")
        if last_hits.get(me):
            bits.append(f"搶下 {last_hits[me]} 次最後一擊")
        if dead.get(me):
            bits.append(f"自己倒下 {dead[me]} 次")
        found = [i for i in d.get("my_loot") or [] if i.get("value")]
        if found:
            best = max(found, key=lambda i: i["value"] * (i.get("count") or 1))
            bits.append(f"撿到最值錢的是「{best['name']}」")
        stories.append({"score": 2.6, "tag": "記者手記", "title": [f"本報記者{me}", pick_one("現場直擊", "親身經歷", "第一手報導")],
                        "body": f"本期由{me}隨隊採訪。記者此行" + "，".join(bits) + "。" +
                                aside("記者表示：寫稿比打怪累。", "本報記者也有在出力，請讀者明鑑。", "")})
    for st in stories:                              # near scores trade places from page to page
        st["score"] += rng.random() * 0.8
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
            again = "再度" if len(extra) == 1 else f"{two(len(extra))}度"
            odd.append({"score": 2, "tag": "怪談", "title": f"{said(extra[0])[2:]}　{again}踏進{place}大門",
                        "body": "紀錄顯示，" + ("一行人" if len(names) > 1 else me) + (f"在擊敗第{cnum(before)}名首領後，" if before else "進門後不久，") +
                                (f"又走進了{place}一次。" if len(extra) == 1 else f"於{cnum(mins)}分鐘內{again}重新踏入{place}。") +
                                wit(pick_one("究竟是走錯門還是忘了東西，本報仍在追查。", "是迷路還是回頭撿東西，眾說紛紜。"),
                                    "本報懷疑，一行人是在門口練習進場姿勢。", "大門表示壓力很大。不，大門不會說話，是本報替它說的。")})
    for m in d.get("members") or []:
        end = next((s[1] for s in m.get("spans") or [] if s[1]), None)
        if m.get("left") and end and d["started_at"] <= end <= d["ended_at"]:
            odd.append({"score": 1.8, "tag": "八卦", "title": f"{m['name']}　{hm(end)} 悄悄離隊",
                        "body": f"{m['name']}於 {hm(end)} 離開隊伍，" + wit(pick_one("去向不明，本報記者正在追蹤。", "臨走前沒有留下隻字片語。"), "本報合理懷疑：晚餐好了。", "去向不明。本報猜是被家人叫去洗澡。")})
    if d.get("duration", 0) >= 1200 and stats.get("combat_seconds") is not None:
        share = stats["combat_seconds"] / d["duration"]
        if share < 0.2:
            odd.append({"score": 1.2, "tag": "八卦", "title": f"{cnum(round((1 - share) * 10))}成時間不在戰鬥",
                        "body": f"全程{span(d['duration'])}，真正在戰鬥的只有{span(stats['combat_seconds'])}（{round(share * 100)}%）。"
                                + wit("其餘時間在做什麼，本報不便多問。", "其餘時間大概在跑路、整理背包、等人。", "其餘時間在做什麼？本報猜是在聊天。")})
    late = local(d["ended_at"])
    if start.hour < 5 or (late.hour < 5 and late.date() > start.date()):
        odd.append({"score": 1.5, "tag": "夜貓", "title": f"{said(d['ended_at'])}　還沒睡",
                    "body": f"紀錄停在{said(d['ended_at'])}。" + ("一行人" if len(names) > 1 else me) +
                            pick_one("明天的精神狀況，本報不予置評。", "本報提醒：肝也是要顧的。", "明早鬧鐘響的時候，請記得這篇報導。")})
    odd.sort(key=lambda s: -s["score"])

    # ------------------------------------------------ the small boxes: good news, the market, the dead
    joy = [f"賀　{fn(n)}　榮升 {lv} 級" for n, lv in ups]
    joy += [f"賀　{fn(me)}　達成成就「{h['name']}」" for h in d.get("highlights") or []
            if h.get("type") == "ACHIEVEMENT_EARNED" and h.get("name")]
    skills = [m.groups() for m in (re.search(r"你的(.+?)技能提高到了(\d+)", s) for s in d.get("skill_ups") or []) if m]
    if len(joy) < 2 and skills:
        joy.append(f"賀　{fn(me)}　" + "、".join(f"{k} {v}" for k, v in skills[:3]))
    if not joy and d.get("quests"):
        joy = [f"賀　完成任務「{q['name']}」" for q in d["quests"][:3]]
    loot = [(i, me) for i in d.get("my_loot") or []] + [(i, m["name"]) for m in d.get("member_loot") or [] for i in m.get("items") or []]
    gear = [x for x in loot if x[0].get("count", 1) == 1 and x[0].get("value")]
    market = []
    if gear:
        item, finder = max(gear, key=lambda x: x[0]["value"])
        market.append(f"最值錢拾獲物：「{item['name']}」，店價 {money(item['value'])}，落入{finder}手中。")
    bulk = max((i for i in d.get("top_items") or [] if (i.get("count") or 0) >= 5), key=lambda i: i["count"], default=None)
    if bulk:
        market.append(f"大宗商品：「{bulk['name']}」入手 {bulk['count']} 份" + (f"，約值 {money(bulk['value'])}。" if bulk.get("value") else "。"))
    if stats.get("loot_value"):
        market.append(("拾獲物" if solo else "全隊拾獲物") + f"合計值 {money(stats['loot_value'])}。" +
                      (aside("拿去修裝備，大概還得再貼一點。", "") if stats["loot_value"] < 10000 else aside("可喜可賀。", "")))
    if dead:
        # when and where each fell: a death inside a boss fight is told with that boss
        fights = [(_at(e["timestamp"]) - timedelta(seconds=(e.get("duration") or 0) + 5), _at(e["timestamp"]) + timedelta(seconds=5), e)
                  for e in d.get("encounters") or [] if e.get("timestamp")]
        fell: Dict[str, List[Dict[str, Any]]] = {}
        for h in d.get("highlights") or []:
            if h.get("type") not in ("PLAYER_DIED", "PARTY_MEMBER_DIED") or not h.get("timestamp"):
                continue
            who_ = me if h["type"] == "PLAYER_DIED" else h.get("name")
            if who_ not in dead:
                continue
            t = _at(h["timestamp"])
            boss = next((e for a_, b_, e in fights if a_ <= t <= b_), None)
            fell.setdefault(who_, []).append({"at": h["timestamp"], "boss": boss})
        lines = []
        for n, k in dead.items():
            lines.append(f"沉痛哀悼　{fn(n)}" + (f"　倒下 {k} 次" if k > 1 else ""))
            last = (fell.get(n) or [None])[-1]
            if last:
                lines.append(f"　　{hm(last['at'])} " + (f"倒在{last['boss']['name']}戰中" if last["boss"] else "倒於" + place) +
                             ("（最後一次）" if k > 1 else ""))
        # the note under it: what this death had, else one of many; its own draw, so pages don't all end alike
        o = random.Random(int(hashlib.sha1((seed + "/obit").encode()).hexdigest()[:8], 16))
        n0, k0 = max(dead.items(), key=lambda kv: kv[1])
        boss0 = next((x["boss"] for x in fell.get(n0) or [] if x["boss"]), None)
        special = []
        if boss0 and boss0.get("success"):
            special += [f"{n0}以身殉職，{boss0['name']}隨後也倒了，死得其所。", f"{boss0['name']}的最後一擊，選了{n0}。本報認為它眼光不錯。"]
        elif boss0:
            special += [f"{boss0['name']}今晚手下不留情。"]
        if k0 >= 3:
            special += [f"{n0}與靈魂醫者，已是老朋友。", f"{n0}倒下 {k0} 次，墓園管理員已經預留了專屬座位。"]
        if roles.get(n0) == "補":
            special += ["補師倒下的那一刻，隊友才知道血條會自己變短。", "補師倒下了，誰來補補師？本報也想知道。", "補師倒下，隊友只好自求多福。"]
        if roles.get(n0) == "坦":
            special += ["坦克倒下的那一刻，全隊都學會了跑。", "坦克倒下後，怪物開始挑食。"]
        if len(dead) >= 3:
            special += ["一次登這麼多位，本欄版面有點不夠。"]
        plain = ["願其早日跑回屍體。", "靈魂醫者已在路上。", "本報致上最深的哀悼，並提醒：修裝備要錢。", "願其來世血量更厚。"]
        jokes = ["靈魂醫者已經認得路了。", "生前最後一句話，紀錄沒有收錄。", "跑屍體也是一種有氧運動。", "據悉，復活後第一件事是檢查裝備耐久度。",
                 "家屬表示：只是躺一下而已。", "地板很涼，請多保重。", "墓園的天使雕像，又多了一位熟客。", "本報查證：倒下前血條確實是空的。"]
        obit = {"empty": False, "lines": lines, "note": o.choice(special if special and o.random() < 0.8 else jokes if funny else plain)}
    else:
        obit = {"empty": True, "lines": [], "note": pick_one(f"{me}本期一次也沒倒下，本欄停刊一日。", f"{me}安然無恙，本欄無稿可登。", "單人出征、全身而退，本欄只好開天窗。")
                if solo else wit(pick_one("本期無人倒下，本欄停刊一日。", "全員健在，本欄無稿可登。"), "全員健在。訃聞版記者今晚提早下班。", "沒人倒下，本欄只好開天窗。")}

    # ------------------------------------------------ the strip of news flashes and the top of the page
    flash = []
    if falls:
        flash.append(f"{two(len(falls))}首領全數一次過" if not wipes and len(falls) >= total else f"拿下 {len(falls)} 名首領")
    flash.append(("零陣亡" if solo else "全隊零陣亡") if not deaths else f"陣亡 {deaths} 次")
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
        caption = (f"▲ {me if solo else '一行人'}於{place}" + (f"內{photo['moment'].replace('擊殺 ', '擊殺')}" if photo.get("moment") else "") +
                   f"。（圖／{me} 攝於 {hm(photo['taken_at'])}）") if photo.get("kind") == "shot" else f"▲ {f['place']['zone'] if f.get('place') else place}一帶。（地圖）"
    # ------------------------------------------------ the paper's own voice (社論), and the night in numbers
    if name and falls and wipes >= 3:
        editorial = {"title": f"滅團{two(wipes)}次，然後呢", "body": f"本報統計，今晚滅團 {wipes} 次。但最後，{falls[-1]['name']}還是倒了。"
                     "本報認為：滅團不可恥，放棄才可恥。"}
    elif name and falls and not deaths and not wipes and funny:
        editorial = {"title": "太順了，本報不太習慣", "body": "零陣亡、零滅團。本報原本準備好的「滅團特輯」只好撤稿，編輯部一片惋惜。"}
    elif name and falls and not deaths and not wipes:
        editorial = pick_one({"title": "零失誤不是運氣", "body": f"{two(len(falls))}名首領、零陣亡、零滅團。這種場面看多了，會讓人以為很簡單。"
                              "本報要說：不簡單。"},
                             {"title": "乾淨，是一種實力", "body": f"全程{long(d.get('duration') or 0)}，沒有人倒下。本報認為，這比任何戰利品都值得一提。"})
    elif deaths >= 3:
        editorial = {"title": "地板很涼，別躺太久", "body": f"今晚{me if solo else '全隊'}陣亡 {deaths} 次。本報呼籲各位冒險者：該跑就跑，該補就補，命只有一條（其實有很多條）。"}
    elif len(names) == 1 and funny:
        editorial = {"title": "一個人的冒險", "body": "不用分裝、不用等人、也不用聽誰抱怨。本報認為，這是一種自由。"}
    elif len(names) == 1:
        editorial = {"title": "一個人也要好好打", "body": "沒有隊友催，也沒有人等。本報認為，這樣的冒險同樣值得刊登。"}
    elif not name and stats.get("xp") and d.get("duration", 0) >= 1800:
        editorial = {"title": "練功之道", "body": f"每小時 {num(stats['xp'] / (d['duration'] / 3600))} 點經驗。快不快見仁見智，"
                     "但本報認為：有在動，就有在前進。"}
    elif funny and not wipes:
        editorial = {"title": "平凡也是一種幸福", "body": "沒有滅團、沒有奇蹟，就是好好打完一場。本報今晚沒什麼好挖的，只好照實刊登。"}
    else:
        editorial = {"title": "今晚值得一記", "body": f"{who}的這{long(d.get('duration') or 0)}，" +
                     pick_one("本報照實刊登，不加油添醋。", "沒有驚天動地，但都寫在紀錄裡了。")}
    figures = [(len(falls), "名", "首領倒下") if falls else None,
               (wipes, "次", "滅團") if wipes else None,
               (deaths, "次", "陣亡"),
               (kills, "隻", "擊殺") if kills > 1 else None,
               (round((d.get("duration") or 0) / 60), "分", "全程"),
               (len(d.get("zones") or []), "區", "走過") if not falls and len(d.get("zones") or []) >= 2 else None,
               (d.get("quests_completed"), "個", "任務") if d.get("quests_completed") else None,
               (round(stats["loot_value"] / 10000), "金", "拾獲價值") if stats.get("loot_value", 0) >= 10000 else None,
               (num(stats["xp"]), "", "經驗") if stats.get("xp") else None]
    figures = [{"n": str(x[0]), "unit": x[1], "label": x[2]} for x in figures if x][:4]

    # ------------------------------------------------ the page's dress: which layout, which ink, which stamp
    shot = bool(photo and photo.get("kind") == "shot")
    layouts = ["tower", "banner"] + (["photo", "photo"] if shot else []) + (["wanted"] if wanted else [])
    layout = "wanted" if kind == "nemesis" and wanted and look.random() < 0.5 else look.choice(layouts)
    inks = {"nemesis": ["red", "black"], "faster": ["blue", "red"], "levelup": ["green", "red"],
            "oneshot": ["red", "blue", "black"]}.get(kind, ["red", "blue", "green", "black"])
    stamps = {"nemesis": ["通緝", "號外"], "faster": ["破紀錄", "號外"], "levelup": ["喜報", "號外"],
              "oneshot": ["號外", "快報"]}.get(kind, ["號外", "特刊"])
    if kind == "oneshot" and wipes:
        stamps = ["特刊", "號外"]
    ink, mast = look.choice(inks), look.choice(["block", "classic", "bar"])
    crew = sorted(set(crew or [])) if crew and me in crew else []
    if len(crew) > 1:
        # one run kept by several of the party: each of their papers gets its own layout and masthead. All of them
        # deal from the same shuffled deck (seeded by who kept it and where) and each takes the card at its place
        deck_ = random.Random(int(hashlib.sha1(("/".join(crew) + "|" + place).encode()).hexdigest()[:8], 16))
        order = ["tower", "banner", "photo", "wanted"]
        deck_.shuffle(order)
        i = crew.index(me)
        layout = order[i % 4]
        if layout not in layouts:                   # this paper can't take that one: tower or banner by its place
            spare = [x for x in ("tower", "banner") if x not in order[:len(crew)] or order.index(x) == i]
            layout = (spare or ["tower", "banner"])[i % len(spare or [1, 2])]
        masts = ["block", "classic", "bar"]
        deck_.shuffle(masts)
        mast = masts[i % 3]
        ink = ["red", "blue", "black", "green"][(deck_.randrange(4) + i) % 4]
    dress = {"layout": layout, "ink": ink, "tone": look.choice(["cream", "cream", "grey", "salmon"]),
             "mast": mast, "stamp": look.choice(stamps), "flip": look.random() < 0.5,
             "motto": look.choice([["全艾澤拉斯", "最愛管閒事的報紙"], ["不採訪、不杜撰", "只翻戰鬥紀錄"], ["你打的每一刀", "本報都看見了"],
                                   ["艾澤拉斯第一八卦", "專挖冒險者隱私"], ["今日事今日報", "昨夜的事也報"]]),
             "price": look.choice(["每份 1 銅", "每份 5 銅", "免費贈閱", "每份 1 銀（含稅）"])}
    end = local(d["ended_at"])
    return {
        **dress, "editorial": editorial, "figures": figures,
        "date": f"{start:%Y}年{start.month}月{start.day}日　星期{WEEK[start.weekday()]}　{edition}",
        "weather": f"天氣：{weather[-1].get('zone_name') or ''} {WEATHER[weather[-1]['weather']]}" if weather else None,
        "byline": f"本報記者　{me}", "topic": f"{place}專題", "window": f"{start:%H:%M} – {'現在' if d.get('ongoing') else f'{end:%H:%M}'} 現場直擊",
        "flash": flash[:5], "head": head, "deck": deck, "paras": paras,
        "photo": {"url": photo["url"], "kind": photo["kind"], "caption": caption} if photo else None,
        "stories": stories, "wanted": wanted, "odd": odd[0] if odd else None,
        "table": [{"name": m["name"], "role": roles.get(m["name"]) or "", "damage": num(m.get("damage") or 0),
                   "healing": num(m.get("healing") or 0), "taken": num(m.get("taken") or 0),
                   "hits": str(last_hits.get(m["name"], 0))}
                  for m in sorted(meter, key=lambda m: ({"坦": 0, "補": 1}.get(roles.get(m["name"]), 2), -(m.get("damage") or 0)))]
        if len(meter) >= 2 else [],
        "joy": joy[:4], "market": market[:3], "obit": obit, "link": link.split("://", 1)[-1],
    }
