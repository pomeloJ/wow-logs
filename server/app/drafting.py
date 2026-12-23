"""分步寫稿: a session's narration written in steps instead of in one go, so that a whole evening
is understood before a line is placed, and what is written is checked against what happened.

1. understand — the whole session read once: its thread, what is worth telling, who did what, and
   the session cut into stretches (travel, clearing, a boss, a rest). No lines yet.
2. plan — for every stretch, which moments get a line and what the silences are filled with:
   topics from the background and the numbers, none told twice, a boss's story before his fight.
3. write — the lines, one stretch at a time, each with the plan of its stretch, the style, the
   style's template (narration.example) and the last lines of the stretch before.
4. review — the program looks for what it can see (a line too long, minutes of silence, a boss
   fight without a line, a figure that is nowhere in the data), then the model reads the lines
   against the data and rewrites, drops or adds only where something is wrong.

Nothing here calls a service or touches the database: `ask` is handed in (studio.py: a language
model that answers in JSON), and so is what was kept of earlier runs, so that a run can start at
a later step and use the steps before as they were.

What a model answers is data: times are read, clamped into the stretch they belong to and dropped
when they are not times; texts are cut to length; nothing in an answer is ever done as told.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from . import film, narration

STEPS = ("understand", "plan", "write", "review")
NAMES = {"understand": "理解整場", "plan": "排話題", "write": "寫稿", "review": "檢查"}
JSON_ONLY = "只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。"
SYSTEM = {
    "understand": "你是替一場遊戲冒險的旁白稿做事前功課的人：先把整場讀懂，還不寫台詞。照使用者給的資料做。" + JSON_ONLY,
    "plan": "你是替一場遊戲冒險的旁白稿排大綱的人：決定哪些時刻要講、空檔聊什麼，還不寫台詞。照使用者給的資料做。" + JSON_ONLY,
    "write": "你是替一場遊戲冒險寫旁白稿的人。照使用者給的資料、規則和這一段的計畫寫。" + JSON_ONLY,
    "review": "你是替一場遊戲冒險的旁白稿校稿的人：對照資料挑出寫錯的地方，只改有問題的句子。" + JSON_ONLY,
}

UNDERSTAND = """## 這一步要做的事：讀懂整場（還不要寫台詞）
讀完上面全部資料，回傳：
{"overview": "兩三句：這趟的主線、最值得講的三個看點、每個人在隊裡的角色",
 "thread": "一句話講完這趟在做什麼",
 "highlights": [{"t": "時間軸上的時間（UTC，抄那個 Z 結尾的）", "what": "看點，一句"}],
 "roles": {"隊伍裡的短名": "他在這場做了什麼、有什麼特色"},
 "sections": [{"from": "這一段開始的時間（UTC）", "title": "這一段在做什麼（幾個字）",
               "kind": "travel、clear、boss、rest 或 other", "what": "這一段發生的事和氣氛，一兩句"}]}
- 看點最多六個，照精彩的程度排。
- 分段：照時間把整場切成 4 到 10 段，一段是一件事（趕路、進副本清怪、一場或連著的幾場首領戰、休息補給、交任務）。
  第一段從這一場開始的時間起，每一段到下一段開始為止。很短的事（一兩分鐘）併進前後的段落。
- 只寫資料裡有的事，資料沒寫的不要猜。
"""

PLAN = """## 這一步要做的事：排出每一段要講什麼（還不要寫台詞）
回傳：
{"sections": [{"n": 1,
   "events": [{"t": "時刻（UTC）", "by": "只有首領戰要：首領倒下的時刻", "what": "這一句要講的事"}],
   "asides": [{"topic": "話題的名字（幾個字）", "say": "這一句要講的重點", "bg": "用到「背景」哪一條，就抄那一條開頭方括號裡的編號（沒用到就不寫）"}]}]}
- 每一段都要回，`n` 照上面「分段」的編號。
- 事件句（events）：這一段裡值得講的時刻，`t` 抄時間軸上的時間。一場首領戰兩句：開打一句（`t` 放開打、`by` 放首領倒下，
  `what` 只寫開打時看得到的：誰開怪、誰頂前面、這一戰看什麼，不寫結果），倒下一句（`t` 放首領倒下，`what` 寫結果：
  打了多久、誰傷害第一、誰收尾；沒打贏的也在結束那句講）。有人倒下和被救起、升級、進出副本、遇到敵對玩家、整場最痛的一下也各一句；連著幾件小事可以併成一句。
  第一段的第一句交代這趟要去哪，最後一段的最後一句總結整場（多久、誰傷害最高、誰補最多、拿到什麼）。
- 閒聊句（asides）：每一段照「分段」裡寫的句數給（可以多一兩句）。話題從「背景」和「整場的數字」拿：
  這個地方和首領的來歷、任務在追什麼、這個版本的知識和它跟其他版本不一樣的地方、隊伍的職業和搭配、
  傷害排名、誰控場和打斷最多、寵物、戰利品、和前一場首領戰的比較。
- 聊這個版本時先排「背景」裡標「活動」的（剛開放或快要來的更新）；基本知識一場排一兩條就好，「背景」最後列出最近講過的，不要排。
- 整場同一個話題只講一次，`topic` 不可以重複。一個話題要講兩三句時，分成不同的 `topic`（例如「阿庫麥爾的來歷：上」「阿庫麥爾的來歷：下」），放在同一段裡連著講。
- 話題要跟那一段接得上：首領的來歷放在打他的那一段或前一段，數字的回顧放在打完之後，趕路時聊這個版本和隊伍。
- 同一件事也只講一次：同一件戰利品、同一個數字、同一條版本知識，不要換個話題名字再排一次。
- 只排資料和背景裡有的事。背景沒寫的來歷不要排。資料是哪裡來的、哪些還是草稿，不是給觀眾聽的話題，不要排。
- 有「錄的人的補充」的話，裡面講到的每件事都要排進去：放在它說的時間（或最接近的那件事）的事件句，`what` 照補充的說法寫
  （例如補充說「找不到最後一波怎麼打」，那段沒打怪的空檔就講找不到怎麼打，不要改成含糊的「像是在找路、等人」）。
"""

WRITE = """## 這一步要做的事：只寫這一段
照「這一段要寫的句子」一項一項寫成台詞，回傳：
{"lines": [{"t": "…Z", "by": "…Z", "text": "…"}, {"t": "…Z", "aside": true, "bg": "…", "text": "…"}]}
- 事件句：計畫裡的每一項寫一句，`t` 和 `by` 照計畫抄。寫了「最多幾個字」的，不可以超過：那是它在影片裡講得完的長度。
  一項裡用「；」隔開好幾件事的，是影片裡擠在同一刻的事：併成一句講，字數不夠就只講最要緊的一兩件。
- 閒聊句：計畫裡的每個話題寫一句，加 `"aside": true`；話題後面寫了背景編號的，加上 `"bg": "那個編號"`。`t` 取這一段裡它該出現的時刻（跟它有關的事件之後、下一件事之前）。
- 「怎麼寫」裡談整場安排的地方（第一句和最後一句、每隔幾分鐘配一句、`overview`）已經排進計畫了：這一步只照計畫寫這一段。
- 接著前一段講：不要重複前面講過的事和話題，也不要搶後面幾段的話題。
- 計畫裡的事如果在資料裡找不到根據，那一項就不要寫；「錄的人的補充」也算根據，照它的說法寫，不要寫得比它含糊。
"""

REVIEW = """## 這一步要做的事：校稿
對照上面的資料讀「旁白稿」的每一句，回傳：
{"fix": [{"n": 句子的編號, "text": "改好的整句", "say": "稿子用了語氣標記時：改好的整句加上標記", "why": "哪裡不對"}],
 "drop": [要刪掉的句子的編號],
 "add": [{"t": "…Z", "aside": true, "text": "要補的句子"}],
 "notes": "一兩句：這份稿整體怎麼樣"}
只動有問題的句子，沒問題的不要重寫；都沒問題就回空的 fix、drop、add。要抓的問題：
- 和資料不符：數字、人名、誰做了什麼、順序；沒有人倒下卻講得像有人倒下；資料和背景都沒有的事。
- 「錄的人的補充」講的事要照它的說法出現在對應時間的句子裡；改的時候只能用補充裡寫的內容，不可以自己編原因
  （補充沒說「等副本重置」，就不能寫等副本重置）；句子裡也不要出現「錄的人補充」這種對觀眾說不通的話。
- 同一件事或同一個話題講了兩次（留比較好的那一句）。
- 太長（超過 60 個字）或太短，或者不像這個風格的口氣。
- 「程式先看到的問題」裡寫「影片裡只有幾秒」的句子：改短到它寫的字數以內（`fix`，留最要緊的那件事），
  或者把它的事併進前一句、再把這一句刪掉。
- 「程式先看到的問題」裡列的每一項都要處理：空了太久的地方補閒聊句（`add`，話題用還沒講過的），
  補的句子不可以重複稿裡已經講過的事；
  沒有事件句的首領戰補兩句（`add`，不要 `aside`）：開打一句（`t` 放開打的時間），結束一句（`t` 放結束的時間）；
  只缺結束那句的補結束那句。
- 首領戰開打那句（`t` 在開打的句子）就講出結果（倒下、幾秒收工、誰收尾、誰傷害第一）：把結果改到結束那句講，
  開打那句改成只講開打時看得到的事。找不到的數字先對資料，對得上（例如四捨五入、相加）就不用改。
"""

NUMBER = re.compile(r"\d[\d,]{2,}")
LEAD = re.compile(r"^(?:\[[^\]]{1,40}\]\s*)+")      # the tone a spoken line starts with


def _when(v: Any) -> Optional[datetime]:
    """A moment a model wrote, or None when it is not one."""
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _z(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(v: Any, most: int) -> str:
    return " ".join(str(v or "").split())[:most]


def understood(got: Dict[str, Any], f: Dict[str, Any]) -> Dict[str, Any]:
    """What the first step answered, as it is kept: the stretches in order, end to end from the session's
    start to its end, at most twelve of them, each with how many asides it should have."""
    start, end = f["start"], f["end"]
    secs: List[Dict[str, Any]] = []
    for x in got.get("sections") or []:
        a = _when(x.get("from")) if isinstance(x, dict) else None
        if a is not None:
            secs.append({"at": min(max(a, start), end), "title": _text(x.get("title"), 60) or "這一段",
                         "kind": _text(x.get("kind"), 12), "what": _text(x.get("what"), 300)})
    secs.sort(key=lambda x: x["at"])
    kept: List[Dict[str, Any]] = []
    for x in secs:
        if not kept or (x["at"] - kept[-1]["at"]).total_seconds() >= 60:
            kept.append(x)
    if not kept:
        kept = [{"at": start, "title": "整場", "kind": "other", "what": ""}]
    kept[0]["at"] = start
    while len(kept) > 12:                            # the shortest stretch joins the one before it
        spans = [((kept[i + 1]["at"] if i + 1 < len(kept) else end) - kept[i]["at"]).total_seconds() for i in range(len(kept))]
        i = max(1, spans.index(min(spans)))
        kept[i - 1]["what"] = (kept[i - 1]["what"] + " " + kept[i]["what"]).strip()[:300]
        del kept[i]
    whole = max(1.0, (end - start).total_seconds())
    out = []
    for i, x in enumerate(kept):
        to = kept[i + 1]["at"] if i + 1 < len(kept) else end
        out.append({"n": i + 1, "from": _z(x["at"]), "to": _z(to), "title": x["title"], "kind": x["kind"], "what": x["what"],
                    "asides": round(f["asides"] * (to - x["at"]).total_seconds() / whole)})
    roles = got.get("roles") if isinstance(got.get("roles"), dict) else {}
    return {"overview": _text(got.get("overview"), 2000), "thread": _text(got.get("thread"), 300),
            "highlights": [{"t": _z(t), "what": _text(h.get("what"), 200)} for h in (got.get("highlights") or [])[:6]
                           if isinstance(h, dict) and (t := _when(h.get("t"))) is not None],
            "roles": {_text(k, 40): _text(v, 200) for k, v in list(roles.items())[:12]}, "sections": out}


def planned(got: Dict[str, Any], know: Dict[str, Any], f: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What the second step answered, as it is kept: per stretch its moments (within it) and its topics
    (none twice in the session, a few more than asked for at most)."""
    given = {}
    for x in got.get("sections") or []:
        if isinstance(x, dict) and str(x.get("n")).isdigit():
            given[int(x["n"])] = x
    seen, out = set(), []
    for sec in know["sections"]:
        x, lo, hi = given.get(sec["n"], {}), _when(sec["from"]), _when(sec["to"])
        events, asides = [], []
        for e in x.get("events") or []:
            t = _when(e.get("t")) if isinstance(e, dict) else None
            if t is None or not _text(e.get("what"), 200):
                continue
            t = min(max(t, lo), hi)
            item = {"t": _z(t), "what": _text(e.get("what"), 200)}
            by = _when(e.get("by"))
            if by is not None and by > t:
                item["by"] = _z(min(by, f["end"]))
            events.append(item)
        for a in x.get("asides") or []:
            topic = _text(a.get("topic"), 40) if isinstance(a, dict) else ""
            if topic and topic not in seen:
                seen.add(topic)
                asides.append({"topic": topic, "say": _text(a.get("say"), 200)}
                              | ({"bg": a["bg"]} if isinstance(a.get("bg"), str) and narration.NOTE_ID.fullmatch(a["bg"]) else {}))
        out.append({"n": sec["n"], "events": sorted(events, key=lambda e: e["t"]), "asides": asides[:sec["asides"] + 2]})
    return roomed(out, know, f) if f.get("film") else out


def roomed(plan: List[Dict[str, Any]], know: Dict[str, Any], f: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A plan as the film has room for it: the moments that fall together on the film told together, each
    with the characters it can be said in, and a stretch left only the asides its silence holds."""
    movie, secs = f["film"], know["sections"]
    home = lambda t: next((s["n"] for s in reversed(secs) if _when(s["from"]) <= t), secs[0]["n"])     # noqa: E731
    items = film.slots([{k: v for k, v in e.items() if k != "by" or fought(_when(e["t"]), f)} for p in plan for e in p["events"]], movie)
    free: Dict[int, int] = {}
    for t in film.quiet(items, movie):
        free[home(t)] = free.get(home(t), 0) + 1
    spare = 0                                        # room a stretch has no topic for goes to the next one that has
    out = []
    for p in plan:
        can = free.get(p["n"], 0) + spare
        asides = p["asides"][:can]
        spare = can - len(asides)
        out.append({"n": p["n"], "events": [e for e in items if home(_when(e["t"])) == p["n"]], "asides": asides})
    return out


def written(got: Dict[str, Any], sec: Dict[str, Any], f: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The lines a model wrote for one stretch, each within it."""
    lo, hi, out = _when(sec["from"]), _when(sec["to"]), []
    for x in got.get("lines") or []:
        line = line_of(x, lo, hi, f)
        if line:
            out.append(line)
    return out


def fought(t: datetime, f: Dict[str, Any]) -> bool:
    """Whether a moment is in one of the session's boss fights (or half a minute either side)."""
    return any(t0 - timedelta(seconds=30) <= t <= t1 + timedelta(seconds=30) for t0, t1, _ in f["fights"])


def line_of(x: Any, lo: datetime, hi: datetime, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    t = _when(x.get("t")) if isinstance(x, dict) else None
    text = _text(x.get("text"), narration.MAX_TEXT + 1) if isinstance(x, dict) else ""
    if t is None or not text or len(text) > narration.MAX_TEXT:
        return None
    t = min(max(t, lo), hi)
    line: Dict[str, Any] = {"t": _z(t), "text": text}
    if x.get("aside"):
        line["aside"] = True
        if isinstance(x.get("bg"), str) and narration.NOTE_ID.fullmatch(x["bg"]):
            line["bg"] = x["bg"]
    else:
        by = _when(x.get("by"))
        if by is not None and by > t and (not f.get("film") or fought(t, f)):      # on the film a `by` keeps the silence after its line empty: a fight's only
            line["by"] = _z(min(by, f["end"]))
    say = _text(x.get("say"), narration.MAX_TEXT + 200)
    if say and say != text:
        line["say"] = say
    return line


def flags(lines: List[Dict[str, Any]], f: Dict[str, Any], data: str) -> List[str]:
    """What a program can see is wrong with the lines (numbered from 1, in the order given)."""
    out, seen = [], {}
    digits = set(NUMBER.findall(data.replace(",", "")))
    for n, x in enumerate(lines, 1):
        size = len(x["text"])
        if size < 12 or size > 70:
            out.append(f"第 {n} 句{'太短' if size < 12 else '太長'}（{size} 個字）")
        if x["text"] in seen:
            out.append(f"第 {n} 句和第 {seen[x['text']]} 句一模一樣")
        seen.setdefault(x["text"], n)
        for num in NUMBER.findall(x["text"]):
            if num.replace(",", "") not in digits:
                out.append(f"第 {n} 句的數字 {num} 在資料裡找不到")
    times = [_when(x["t"]) for x in lines]
    movie = f.get("film")
    if movie:                                        # what there is room for is known: by the film, not by the clock
        for x in sorted(film.spread(lines, movie), key=lambda x: x["i"]):
            if not x["aside"] and film.tight(lines[x["i"]]["text"], x["room"]):
                out.append(f"第 {x['i'] + 1} 句在影片裡只有 {x['room']:.0f} 秒，最多 {film.room_for(x['room'])} 個字，現在 {len(lines[x['i']]['text'])} 個字")
        for a, b in film.silences(lines, movie):
            out.append(f"影片第 {a:.0f} 到 {b:.0f} 秒（{narration.stamp(movie.real(a), f['tz'])} 到 {narration.stamp(movie.real(b), f['tz'])}）"
                       f"沒有話：補 {max(1, int((b - a - 8) // film.ASIDE))} 句閒聊句")
    marks = [(f["start"], "這一場開始")] + [(t, f"第 {n} 句") for n, t in enumerate(times, 1)] + [(f["end"], "這一場結束")]
    for (a, na), (b, nb) in zip(marks, marks[1:]):
        if not movie and (b - a).total_seconds() > 360:
            out.append(f"{na}（{narration.stamp(a, f['tz'])}）到{nb}（{narration.stamp(b, f['tz'])}）之間 {round((b - a).total_seconds() / 60)} 分鐘沒有話")
    for t0, t1, name in f["fights"]:
        if not any(not x.get("aside") and t0 - timedelta(seconds=30) <= t <= t1 + timedelta(seconds=30) for x, t in zip(lines, times)):
            out.append(f"首領戰「{name}」（{narration.stamp(t0, f['tz'])} 開打）沒有事件句")
        elif not any(not x.get("aside") and abs((t - t1).total_seconds()) <= 20 for x, t in zip(lines, times)):
            out.append(f"首領戰「{name}」結束時（{narration.stamp(t1, f['tz'])}）沒有句子講結果")
    if len(lines) > narration.MAX_LINES:
        out.append(f"共 {len(lines)} 句，最多只能 {narration.MAX_LINES} 句：刪掉最不重要的閒聊句")
    return out


def reviewed(lines: List[Dict[str, Any]], got: Dict[str, Any], f: Dict[str, Any]) -> Dict[str, Any]:
    """The lines after a review: its rewrites, its removals (ignored when it would remove more than a
    third: a review mends, it does not start over) and what it adds. With how much of each was done."""
    out = [dict(x) for x in lines]
    fixed = 0
    for x in got.get("fix") or []:
        n, text = (x.get("n"), _text(x.get("text"), narration.MAX_TEXT + 1)) if isinstance(x, dict) else (None, "")
        if isinstance(n, int) and 1 <= n <= len(out) and text and len(text) <= narration.MAX_TEXT and text != out[n - 1]["text"]:
            out[n - 1]["text"] = text
            was = LEAD.match(out[n - 1].pop("say", None) or "")   # the line as it was to be spoken is no longer this line
            say = _text(x.get("say"), narration.MAX_TEXT + 200) or (was.group(0) + text if was else "")
            if say and say != text:                  # without one of its own it keeps the tone it was to be said in
                out[n - 1]["say"] = say
            fixed += 1
    drop = {n for n in got.get("drop") or [] if isinstance(n, int) and 1 <= n <= len(out)}
    if len(drop) > len(out) // 3:
        drop = set()
    out = [x for n, x in enumerate(out, 1) if n not in drop]
    told = {x["t"] for x in out if not x.get("aside")}      # a moment that has its line is not told a second time
    added = [line for x in (got.get("add") or [])[:40] if (line := line_of(x, f["start"], f["end"], f))
             and (line.get("aside") or line["t"] not in told)]
    out += added
    out.sort(key=lambda x: x["t"])
    spare = [i for i, x in enumerate(out) if x.get("aside")]
    while len(out) > narration.MAX_LINES and spare:  # too many: asides go, evenly over the session
        over = min(len(spare), len(out) - narration.MAX_LINES)
        gone = {spare[int(i * len(spare) / over)] for i in range(over)}
        out = [x for i, x in enumerate(out) if i not in gone]
        spare = [i for i, x in enumerate(out) if x.get("aside")]
    return {"lines": out[:narration.MAX_LINES], "fixed": fixed, "dropped": len(drop), "added": len(added)}


def section_brief(f: Dict[str, Any], style, how: str, like: Optional[str], know: Dict[str, Any], plan: List[Dict[str, Any]],
                  n: int, before: List[Dict[str, Any]]) -> str:
    """What the writer of one stretch is given."""
    secs = know["sections"]
    sec, todo = secs[n - 1], plan[n - 1]
    lo, hi = _when(sec["from"]), _when(sec["to"])
    say = lambda t: narration.stamp(_when(t), f["tz"])                                         # noqa: E731
    out = f["head"] + ["", f"## 風格：{style[0]}", style[1], "", how] + f.get("note", [])
    if like:
        out += [like, ""]
    out += ["## 整場的概況", know["overview"] or know["thread"]]
    out += [f"- {k}：{v}" for k, v in know["roles"].items()]
    out += ["", "## 分段（整場）"] + [f"{'→ ' if x['n'] == n else '- '}第 {x['n']} 段 {say(x['from'])} 起：{x['title']}" for x in secs]
    out += ["", f"## 這一段：第 {n} 段，共 {len(secs)} 段。{say(sec['from'])} 到 {say(sec['to'])}", f"{sec['title']}。{sec['what']}", "",
            "## 這一段的時間軸"] + narration.told_events(f, lo, hi)
    out += ["", "## 整場的數字"] + f["numbers"] + f["background"]
    out += ["", "## 這一段要寫的句子", "事件句："]
    out += [f"- {say(e['t'])}" + (f"，最晚講完 {say(e['by'])}" if e.get("by") else "") + (f"，最多 {e['chars']} 個字" if e.get("chars") else "")
            + f"：{e['what']}" for e in todo["events"]] or ["- （沒有）"]
    out += ["閒聊句" + ("（每句 30 到 48 個字，只寫下面列的這幾句）" if f.get("film") else "") + "："]
    out += [f"- 話題「{a['topic']}」：{a['say']}" + (f"（背景編號 {a['bg']}）" if a.get("bg") else "") for a in todo["asides"]] or ["- （沒有）"]
    if before:
        out += ["", "## 前一段最後講的（接著講，不要重複）"] + [f"- {x['text']}" for x in before[-6:]]
    told = [a["topic"] for p in plan[:n - 1] for a in p["asides"]]
    later = [a["topic"] for p in plan[n:] for a in p["asides"]]
    if told:
        out += ["", "## 前面已經講過的話題", "、".join(told)]
    if later:
        out += ["", "## 後面幾段會講的話題（這一段不要講）", "、".join(later)]
    return "\n".join(out + ["", WRITE])


def run(ask: Callable[[str, str, str, Optional[str]], Dict[str, Any]], f: Dict[str, Any], style, how: str, like: Optional[str],
        kept: Dict[str, Any], save: Callable[[str, Any], None], tell: Callable[[str], None], start_at: str = "understand") -> Dict[str, Any]:
    """Write a session in steps. `ask(step, system, user, need)`: a model's answer as a dict that has the
    key `need`; `kept`: the steps as an earlier run left them (used for the steps before `start_at`);
    `save(step, body)`: keep a step; `tell`: say where the work is. Returns {lines, overview, counts}."""
    first = STEPS.index(start_at)
    data = narration.facts_text(f)
    todo = lambda step: STEPS.index(step) >= first or kept.get(step) is None                    # noqa: E731

    if todo("understand"):
        tell("第 1 步：讀懂整場…")
        know = understood(ask("understand", SYSTEM["understand"], data + "\n" + UNDERSTAND, "sections"), f)
        save("understand", know)
    else:
        know = kept["understand"]
    secs = know["sections"]
    if f.get("film"):                                # how many asides a stretch is asked for: what its share of the film holds
        movie = f["film"]
        secs = know["sections"] = [{**x, "asides": int((movie.at(x["to"]) - movie.at(x["from"])) * 0.6 // film.ASIDE)} for x in secs]

    if todo("plan") or len(kept["plan"]) != len(secs):
        tell(f"第 2 步：排話題（{len(secs)} 段）…")
        told = ["## 整場的概況", know["overview"] or know["thread"]] + [f"- 看點：{h['what']}" for h in know["highlights"]]
        told += ["", "## 分段"] + [f"- 第 {x['n']} 段 {narration.stamp(_when(x['from']), f['tz'])} 到 {narration.stamp(_when(x['to']), f['tz'])}："
                                   f"{x['title']}。{x['what']}（閒聊句 {x['asides']} 句）" for x in secs]
        plan = planned(ask("plan", SYSTEM["plan"], data + "\n" + "\n".join(told) + f"\n\n## 風格：{style[0]}\n{style[1]}\n\n" + PLAN, "sections"), know, f)
        save("plan", plan)
    else:
        plan = kept["plan"]

    if todo("write"):
        lines: List[Dict[str, Any]] = []
        for sec in secs:
            if not plan[sec["n"] - 1]["events"] and not plan[sec["n"] - 1]["asides"]:
                continue
            tell(f"第 3 步：寫第 {sec['n']}／{len(secs)} 段（{sec['title']}）…")
            lines += written(ask("write", SYSTEM["write"], section_brief(f, style, how, like, know, plan, sec["n"], lines), "lines"), sec, f)
        lines.sort(key=lambda x: x["t"])
        save("write", lines)
    else:
        lines = kept["write"]
    if not lines:
        raise RuntimeError("模型一句也沒寫出來")

    tell(f"第 4 步：檢查 {len(lines)} 句…")
    if f.get("film"):                                # every aside into a silence of the film that has room for it
        lines = film.settle([{k: v for k, v in x.items() if k != "by" or fought(_when(x["t"]), f)} for x in lines], f["film"])
    found = flags(lines, f, data)
    numbered = [f"{n}｜{narration.stamp(_when(x['t']), f['tz'])}｜{'閒聊' if x.get('aside') else '事件'}｜{x['text']}" for n, x in enumerate(lines, 1)]
    user = "\n".join([data, f"## 風格：{style[0]}", style[1], "", "## 旁白稿（編號｜時刻｜種類｜台詞）", *numbered, "",
                      "## 程式先看到的問題", *([f"- {x}" for x in found] or ["- （沒有）"]), "", REVIEW])
    answer = ask("review", SYSTEM["review"], user, None)
    done = reviewed(lines, answer, f)
    cut = 0
    if f.get("film"):                                # what the replay has no room to tell is not kept, nor spoken
        fitted = film.fit(film.settle(done["lines"], f["film"]), f["film"])
        done["lines"], cut = fitted["lines"], fitted["cut"]
    left = flags(done["lines"], f, data)
    save("review", {"found": found, "fix": answer.get("fix") or [], "drop": answer.get("drop") or [], "add": answer.get("add") or [],
                    "notes": _text(answer.get("notes"), 600), "left": left})
    return {"lines": done["lines"], "overview": know["overview"], "sections": len(secs), "found": len(found), "left": len(left), "cut": cut,
            "fixed": done["fixed"], "dropped": done["dropped"], "added": done["added"]}
