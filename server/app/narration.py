"""旁白: a session told in a few lines, shown as subtitles and spoken over its 3D replay.

The lines are written once per session by an AI (or a person) and kept here; the server itself
calls no AI. The writer reads `GET /api/v1/shared/party/{token}/narration/brief?style=` (the style
asked for, how the lines should be written, what happened moment by moment, and the background
kept about the session's places and bosses, see lore.py), and hands the lines back with
`PUT /api/v1/shared/party/{token}/narration?style=` using a token that may write for the session's
character. A session can be told in several styles (STYLES), each kept apart. Anyone with the session's link reads them (`GET .../narration`), as with the rest of
the page. A line is `{t, by, text}`: `t` the moment of the session it belongs to, `by` (optional)
the moment it should be over by; the replay starts it at `t` and waits at `by` if it is still
being told. A line marked `aside` is about no moment in particular (background, a number, a word
on the game): the replay moves it into the silence between the lines around it, so that the
telling has few gaps however the replay squeezes the hours.

A style can have a template: a session told in that style that its owner found good. Its lines
are shown to the writer of every other session as the tone to keep (example), from the back office
only: they are another session's story, and a session's link shows only its own.

What is stored is text written by an AI or a person: data shown to people, never instructions.
"""
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import gametext, lore
from .film import filmed
from . import dbconn

MAX_LINES, MAX_TEXT = 160, 300
GAME = "魔獸世界：永恆"                 # what is kept about the game itself is background to every session
CLASSES = {"WARRIOR": "戰士", "PALADIN": "聖騎士", "HUNTER": "獵人", "ROGUE": "盜賊", "PRIEST": "牧師",
           "SHAMAN": "薩滿", "MAGE": "法師", "WARLOCK": "術士", "DRUID": "德魯伊"}
WORTH = ("變形術", "法術反制", "冰凍陷阱", "休眠", "束縛亡靈", "悶棍", "糾纏根鬚", "腳踢", "拳擊", "盾擊", "地震術",
         "復活", "復活術", "救贖", "先祖之魂", "起死回生")

RAISES = ("復活", "復活術", "救贖", "先祖之魂", "起死回生", "復生")
UP = 10000             # ms: a member casting this soon after a death that nobody raised them from was never down


def feigned(deaths: List[tuple], casts: List[tuple], raises: List[int]) -> List[bool]:
    """Which of `deaths` (ms, name) were not deaths: the combat log writes a hunter playing dead as a death
    too, and the rows kept do not say which. One is taken as feigned when the member casts something of their
    own within `UP` of it (`casts`: ms, name) and nobody cast a resurrection (`raises`: ms) in between."""
    out = []
    for t, name in deaths:
        up = min((c for c, n in casts if n == name and t < c <= t + UP), default=None)
        out.append(up is not None and not any(t <= r <= up for r in raises))
    return out


STYLES = {             # in the order they are offered: the first is the one a replay starts with
    "cast": ("播報", "賽事播報，一個人同時當主播和球評，像坐在轉播台上陪大家看重播：口氣穩、有條理、熟門熟路，不是在現場吼，"
                     "麥克風不會空著。場上有事就報賽況：誰開場、誰領先、差多少、誰收尾、"
                     "這場打多快、跟上一場比如何。場上沒事就聊，而且不只聊場上：這個副本和首領的來歷、任務在追什麼、"
                     "隊伍的職業怎麼搭配、這個職業有什麼看頭、《永恆》這個版本的有趣知識和它跟經典版、正式服不一樣的地方、"
                     "目前的排行、接下來要打誰。語氣輕鬆，幽默感要夠：每三四句就有一句讓人會心一笑的，可以吐槽、裝正經、"
                     "拿數字開玩笑（十二秒就倒下的首領、補師打出全場最痛的一下），把首領和怪當成對手調侃；玩笑只開在資料裡"
                     "有的事上，不挖苦隊友，也不要每句都在搞笑。節奏要有高有低：大部分的句子用自然的口氣講，但要有輕重，"
                     "該好奇、該佩服、該好笑的地方聽得出來；首領倒下、"
                     "全場最痛的一下、驚險救場、翻車這種時刻才真的拉高；交任務、升級、換人、趕路這種平常事照實講就好，"
                     "不要每件事都說成「立刻」「直接」「正式開演」「效率爆表」，也不要每句都配一個誇張的比喻。驚嘆號少用。"
                     "偶爾對觀眾說話（「各位觀眾」「我們看到」），不要每句都用。"
                     "數字挑有意思的報。閒聊句要多，比事件句還多。"),
    "story": ("旁白", "紀錄片的旁白：沉穩、有畫面，像在說一個故事。句子可以長一點，重點放在發生了什麼、為什麼驚險；"
                      "空檔多講背景（這個地方是什麼來歷、這個首領是誰、任務在追什麼）。數字少用。"),
    "hype": ("熱血", "熱血實況：情緒高、短句、驚嘆多，像在現場吼。爆擊、最後一擊、驚險救場要喊出來；"
                     "平淡的清怪也要帶動氣氛（點名表現好的人、預告下一個首領）。不要為了熱血而誇大資料沒有的事。"),
}

# What the styles were on earlier servers (position, prompt): a style still exactly so was never changed by the
# owner, and moves on to what it is now.
BEFORE = {"cast": [(1, "賽事播報：節奏快、資訊密，像體育主播在報賽況。多報數字和排名（誰傷害領先、差多少、這場打多快、"
                       "跟上一場比如何），首領戰講誰開場、誰收尾。空檔報目前的排行、控場和打斷的次數、戰利品。"),
                   (0, "賽事播報，一個人同時當主播和球評，麥克風不會空著。場上有事就報賽況：誰開場、誰領先、差多少、誰收尾、"
                       "這場打多快、跟上一場比如何。場上沒事就聊，而且不只聊場上：這個副本和首領的來歷、任務在追什麼、"
                       "隊伍的職業怎麼搭配、這個職業有什麼看頭、《永恆》這個版本的有趣知識和它跟經典版、正式服不一樣的地方、"
                       "目前的排行、接下來要打誰。語氣輕鬆、帶一點幽默，偶爾對觀眾說話（「各位觀眾」「我們看到」），不要每句都用。"
                       "數字挑有意思的報。閒聊句要多，比事件句還多。"),
                   (0, "賽事播報，一個人同時當主播和球評，像坐在轉播台上陪大家看重播：口氣穩、有條理、熟門熟路，不是在現場吼，麥克風不會空著。場上有事就報賽況：誰開場、誰領先、差多少、誰收尾、這場打多快、跟上一場比如何。場上沒事就聊，而且不只聊場上：這個副本和首領的來歷、任務在追什麼、隊伍的職業怎麼搭配、這個職業有什麼看頭、《永恆》這個版本的有趣知識和它跟經典版、正式服不一樣的地方、目前的排行、接下來要打誰。語氣輕鬆，幽默感要夠：每三四句就有一句讓人會心一笑的，可以吐槽、裝正經、拿數字開玩笑（十二秒就倒下的首領、補師打出全場最痛的一下），把首領和怪當成對手調侃；玩笑只開在資料裡有的事上，不挖苦隊友，也不要每句都在搞笑。節奏要有高有低：大部分的句子平平地講，只有首領倒下、全場最痛的一下、驚險救場、翻車這種時刻才拉高；交任務、升級、換人、趕路這種平常事照實講就好，不要每件事都說成「立刻」「直接」「正式開演」「效率爆表」，也不要每句都配一個誇張的比喻。驚嘆號少用。偶爾對觀眾說話（「各位觀眾」「我們看到」），不要每句都用。數字挑有意思的報。閒聊句要多，比事件句還多。"),
                   (0, "賽事播報，一個人同時當主播和球評，麥克風不會空著。場上有事就報賽況：誰開場、誰領先、差多少、誰收尾、這場打多快、跟上一場比如何。場上沒事就聊，而且不只聊場上：這個副本和首領的來歷、任務在追什麼、隊伍的職業怎麼搭配、這個職業有什麼看頭、《永恆》這個版本的有趣知識和它跟經典版、正式服不一樣的地方、目前的排行、接下來要打誰。語氣輕鬆，幽默感要夠：每三四句就有一句讓人會心一笑的，可以吐槽、裝正經、拿數字開玩笑（十二秒就倒下的首領、補師打出全場最痛的一下），把首領和怪當成對手調侃；玩笑只開在資料裡有的事上，不挖苦隊友，也不要每句都在搞笑。偶爾對觀眾說話（「各位觀眾」「我們看到」），不要每句都用。數字挑有意思的報。閒聊句要多，比事件句還多。")],
          "story": [(0, STYLES["story"][1])]}

RULES = """## 怎麼寫
先讀完下面全部資料，在心裡整理好這三件事再動筆（寫進交回的 `overview`，兩三句就好）：這趟的主線是什麼、
最值得講的三個看點、每個人在隊裡是什麼角色。

- 你是這場冒險的旁白。聽的人就是當時在場的隊友，講他們會想回味的事：誰頂在前面、誰補血、誰打出最痛的一下、
  哪裡驚險、哪裡好笑。不要逐條唸紀錄；一句裡最多一兩個數字。
- 口語、臺灣用語，像在跟朋友講昨晚的事。角色用下面「隊伍」裡的短名。
- 句子分兩種：
  - 事件句：講某個時刻發生的事。`t` 抄下面時間軸上的時間（UTC），或取兩個時間之間的時刻。首領戰分兩句：
    開打一句（`t` 放開打，`by` 放首領倒下），講誰開怪、誰頂在前面、這一戰要看什麼，還不能講結果（倒下、幾秒收工、
    誰收尾、誰傷害第一）；倒下一句（`t` 放首領倒下），這時才揭曉結果。打得很快的首領戰，開打那句短一點。
    其他句子可以不寫 `by`。
  - 閒聊句：多寫 `"aside": true`。講的不是某個時刻的事：背景、數字的回顧、這個版本的知識、對隊伍的評語、預告。
    `t` 取它該出現的那段空檔裡的任何時刻就好（在前一件事之後、後一件事之前）；回放會把同一段空檔裡的閒聊句
    平均排開，放不下的自動略過，所以寧可多寫。
- 回放把幾小時壓成幾分鐘，一場首領戰只有十幾秒：每句 20 到 55 個字，一場首領戰兩句事件句（開打、倒下）。
- 不要留空檔：真的播報不會讓麥克風空著。兩句事件句之間，每隔 3 分鐘（真實時間）就配一句閒聊句：隔 9 分鐘配三句，
  隔 20 分鐘配六七句。趕路、飛行、清怪、補給、交任務都是聊天的時間。「隊伍」上面寫了這一場大約要幾句閒聊句。
- 閒聊的話題從「背景」和「整場的數字」拿，輪著講，同一個話題不要講兩次：這個地方和首領的來歷、任務在追什麼、
  這個版本的知識和它跟其他版本不一樣的地方、隊伍的職業和搭配、目前的傷害排名、誰控場和打斷最多、寵物、戰利品、
  和前一輪的比較。要跟前後的事接得上：首領的來歷放在打他之前，數字的回顧放在打完之後；長一點的話題可以拆成
  連續兩三句閒聊句接著講。
- 節奏要有起伏，不要連著三句同一種情緒：激動留給真正的高點（首領倒下、驚險救場、全場最痛的一下、翻車），
  後面接一句平緩的（來歷、數字的回顧）；其他時候平平地講，靠一個有意思的數字、一句玩笑、下一個首領的預告讓人有精神，
  不必硬拉高。長句和短句也交替著用。
- 事實不跟著風格變：誰帶什麼寵物、幾個人、打了幾場、誰拿到什麼、誰倒下幾次，都照「整場的數字」和時間軸上寫的講，
  不要自己歸納或改數（寵物那一行列了幾種就是幾種，不要只挑一種講）。風格只改口氣。
- 第一句交代這趟要去哪，最後一句總結（多久、誰傷害最高、誰補最多、拿到什麼）。
- 只說資料裡有的事。資料沒寫的事不要猜；有人倒下而資料沒寫原因時，只說誰倒下、誰把他拉起來，
  不要說「原因不明」「兇手不明」這類話：聽的人當時在場，他們知道。
- 有「錄的人的補充」的話，它講的事照它的說法講進對應時間的句子，不要改寫成別的原因，也不要自己多編；
  講的時候直接當成發生的事講，不要對觀眾說「錄的人補充」「根據補充」這種話。
- 時間軸上有「翻車的經過」的地方，可以順著講出看起來的原因，用「看起來」「應該是」的口氣，不要怪罪誰。
  原因可以往下多講一層，讓人聽懂「為什麼會這樣」：為什麼一次那麼多（先打的那隻旁邊的怪自己衝上來）、
  為什麼王倒了小怪還在（火力都在王身上、小怪一隻都沒先倒）、為什麼補師撐不住（小怪沒被拉住，跑去打後排）、
  控場來得早還是晚。挑兩三層講，每層一句話、一個數字就好，可以拆成連續兩三句；不要整段照唸，也不要細到每個技能。
  講在哪裡要看空檔：翻車之後到下一件事如果隔得夠久（倒地、放魂、跑屍那段，回放通常會留二三十秒），原因就接在
  翻車後面講，兩三句；空檔不夠，就只講最關鍵的一層，其他的放到後面第一段沒事的空檔，或乾脆不講，不要硬塞讓回放停下來等。
  翻車那一句要貼著第一個人倒下：`t` 用第一個人倒下的時間（最多晚一兩秒），畫面一倒、音樂一變就有人講，不要讓人乾等；
  講的是誰先倒、接著誰倒。它前面那句（例如首領倒下）如果離第一個人倒下很近，就寫短一點，在那之前講完。
  原因放在最後一個人倒下之後的空檔。
- 時間軸上有「被怪逼退的經過」的地方（沒有滅團，可是怪一下疊上來太多，隊伍往回撤或先出副本），照翻車的講法講看起來的原因
  （一次疊上來幾隻、前面的還沒打完、誰的血掉到多低、退了多遠、出去多久又進來），用「看起來」「應該是」的口氣，不要怪罪誰；
  講成撤退、重整，不要講成滅團或有人倒下（除非時間軸寫了誰倒下）。
- 沒有人倒下的戰鬥，不要用聽起來像有人倒下的詞（掛彩、陣亡、躺了）；有人挨打就直說挨了打、掉了多少血。
- 有人倒下時，先對一下「隊伍」和時間軸，確認還有誰站著；不要把話講成只剩一個人（例如「某某撐到最後」），
  除非真的只剩他。
- 背景只用下面「背景」裡給的。標成草稿的用「聽說」「據說」的口氣；來源原文是英文、而且可能寫到別的版本，
  只取和現在這個版本相符的部分，用自己的話講，不要照翻，也不要講這個版本還沒發生的事。
- 這個遊戲是《魔獸世界：永恆》，一個新的版本。講它和經典版、正式服的差別時，只講「背景」裡寫明的；
  背景沒寫的不要憑印象講，印象裡的多半是別的版本。
- 聊這個版本時，先聊「背景」裡標「活動」的（剛開放或快要來的更新），照它離這一場的天數講成剛開放或即將登場；
  基本知識（不會變的規則、系統、便利設計這類）只是補充，一場挑一兩條就好。「背景」最後列了最近幾場旁白講過的基本知識，
  那些這次都不要講，也不要換句話講。
- 閒聊句用到「背景」裡開頭有方括號編號的那一條時，加上 `"bg": "那個編號"`（只抄編號，不含方括號）。
- 交回的格式（JSON）：{"overview": "…", "lines": [{"t": "2026-11-28T15:48:18Z", "by": "2026-11-28T15:48:38Z", "text": "…"},
  {"t": "2026-11-28T15:51:00Z", "aside": true, "bg": "AN8uuO3q", "text": "…"}]}
"""


class Line(BaseModel):
    t: str
    by: Optional[str] = None
    say: Optional[str] = Field(None, max_length=MAX_TEXT + 200, description="the line as a voice should say it, with delivery tags")
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    aside: Optional[bool] = Field(None, description="about no moment in particular: the replay puts it where there is silence around `t`")
    bg: Optional[str] = Field(None, description="the background note (lore.py) the line tells, by its id")


class Lines(BaseModel):
    lines: List[Line] = Field(min_length=1)
    author: Optional[str] = Field(None, max_length=80)
    overview: Optional[str] = Field(None, max_length=2000, description="the session in two or three sentences, as the writer understood it")


def _at(ts: str) -> datetime:
    try:
        d = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, f"not a time: {ts!r} (use 2026-11-28T15:48:18Z)")
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _z(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _n(v: Any) -> str:
    return f"{round(v or 0):,}"


NOTE_ID = re.compile(r"[A-Za-z0-9_-]{4,16}")
LATELY = 3                                      # what the game's basic notes told in these many other videos is not told again
CJK = re.compile(r"[\u4e00-\u9fff]+")


def _grams(text: str) -> set:
    """Three characters running in a row (Chinese), and words of four or more letters: what a line and a note share."""
    return {m[i:i + 3] for m in CJK.findall(text) for i in range(len(m) - 2)} | {w.lower() for w in re.findall(r"[A-Za-z]{4,}", text)}


def told_lately(conn, whole: str, notes: List[Dict[str, Any]], last: int = LATELY) -> Dict[str, str]:
    """Which of these notes the last `last` narrations of other sessions told: {note id: title}. A line marked with
    the note (`bg`) told it; a line not marked told the note it shares three or more pieces with that no other
    of these notes has (two, where the line says 永恆 or 這版): how videos made before lines were marked are read."""
    if not notes:
        return {}
    rows, seen = [], []
    for r in conn.execute("SELECT group_id, lines_json FROM group_narrations ORDER BY updated_at DESC"):
        if r["group_id"].split("~")[0] == whole:
            continue
        if r["group_id"] not in seen:
            if len(seen) == last:
                continue
            seen.append(r["group_id"])
        rows.append(r)
    grams = {n["id"]: _grams(n["title"] + n["text"]) for n in notes}
    many = Counter(g for v in grams.values() for g in v)
    own = {k: {g for g in v if many[g] == 1} for k, v in grams.items()}
    title = {n["id"]: n["title"] for n in notes}
    out: Dict[str, str] = {}
    for r in rows:
        try:
            lines = json.loads(r["lines_json"])
        except ValueError:
            continue
        for x in lines if isinstance(lines, list) else []:
            if not isinstance(x, dict):
                continue
            if x.get("bg") in title:
                out[x["bg"]] = title[x["bg"]]
                continue
            text = str(x.get("text") or "")
            got = _grams(text)
            for k, mine in own.items():
                n = len(got & mine)
                if n >= 3 or (n >= 2 and ("永恆" in text or "這版" in text)):
                    out[k] = title[k]
    return out


def background(conn, d: Dict[str, Any], world, s: Optional[Dict[str, Any]] = None) -> List[str]:
    """What is known about the places, bosses and quests of a session beyond its own numbers: the quests' own
    text (world database), and the shared notes and source pages kept about them (lore.py), each note with its id
    in brackets (a line that tells it says so: `bg`). The game's events come first, nearest the session's day first;
    one more than 30 days before it or 120 after is left out. The game's basic notes that the last videos of
    other sessions told (told_lately, `s` the session) are left out, and named."""
    quests = []
    for e in d.get("timeline") or []:
        if e["type"] in ("QUEST_ACCEPTED", "QUEST_COMPLETED") and e.get("quest_name") and e["quest_name"] not in quests:
            quests.append(e["quest_name"])
    names = []
    jobs = [CLASSES.get(m.get("class")) for m in [d.get("owner") or {}, *(d.get("members") or [])]]
    for n in [*(d.get("instances") or []), *(e.get("name") for e in d.get("encounters") or []), *(d.get("zones") or []), *quests,
              GAME, *jobs]:                          # and the game itself and the party's classes: something to talk about anywhere
        if n and n not in names:
            names.append(n)
    out = ["", "## 背景（空檔可以聊的話題）"]
    if quests and world is not None and world.available():
        flat = lambda v: " ".join(str(x) for x in v) if isinstance(v, list) else str(v or "")       # noqa: E731
        with world.conn() as c:
            for q in quests:
                r = c.execute("SELECT quest_id, level, text_zh FROM world_quests WHERE name_zh=? AND hidden=0 ORDER BY quest_id LIMIT 1",
                              (q,)).fetchone()
                zh = json.loads(r["text_zh"] or "{}") if r else {}
                told = " ".join(x for x in (flat(zh.get("objectives")), flat(zh.get("description"))) if x).strip()
                if r and not told:                   # the game data has none: what players saw of it (遊戲內文字)
                    seen = gametext.for_quest(conn, r["quest_id"])
                    told = (seen.get("quest_log") or seen.get("quest_detail") or "").replace("\n", " ").strip()
                if told:
                    out.append(f"- 任務「{q}」（{r['level']} 級，遊戲裡的任務文字）：{told[:400]}")
    got = lore.about(conn, names)
    covered, vetted = set(), set()
    day = _at(d["started_at"]).date() if d.get("started_at") else None
    plain = [n for n in got["notes"] if n.get("kind") != "event" and GAME in n["about"]]
    told = told_lately(conn, (s.get("whole_group_id") or s["group_id"]).split("~")[0], plain) if s else {}
    events, lines = [], []
    for n in got["notes"]:
        if n.get("check"):                           # a fact-checker found it wrong or doubtful: not told until it is put right
            continue
        mine = [x for x in n["about"] if x in names]
        covered.update(mine)
        if n["status"] == "confirmed":
            vetted.update(mine)
        draft = "" if n["status"] == "confirmed" else "（草稿，還沒確認）"
        if n.get("kind") == "event":
            again = (n.get("on") or "").startswith("每")
            on = lore.next_on(n.get("on"), day)
            gap = (on - day).days if on and day else None
            if gap is not None and not -30 <= gap <= 120:
                continue
            when = (f"｜{n['on']}，" + ("就是這一場那天" if gap == 0 else f"下一次在這一場之後 {gap} 天") if again and gap is not None else
                    f"｜{n['on']}" if again else
                    "" if gap is None or len(n["on"]) < 10 else                    # a month only: for the order, not to be told as a day
                    f"｜{n['on']}，" + (f"這一場之後 {gap} 天" if gap > 0 else "就是這一場那天" if gap == 0 else f"這一場之前 {-gap} 天已經開始"))
            events.append((abs(gap) if gap is not None else 999, f"- [{n['id']}]〔{'、'.join(mine)}｜活動{when}〕{n['title']}：{n['text']}{draft}"))
        elif n["id"] not in told:
            lines.append(f"- [{n['id']}]〔{'、'.join(mine)}〕{n['title']}：{n['text']}{draft}")
    out += [x for _, x in sorted(events, key=lambda e: e[0])] + lines
    for p in got["pages"]:
        mine = [x for x in p["about"] if x in names]
        covered.update(mine)
        if set(mine) <= vetted:                      # a confirmed note already says it
            continue
        out.append(f"- 〔{'、'.join(mine)}〕來源原文（{p['site_name']}「{p['title']}」修訂 {p['revision']}，{p['license']}）："
                   + " ".join(p["text"][:900].split()))
    missing = [n for n in [*(d.get("instances") or []), *(e.get("name") for e in d.get("encounters") or [])]      # not every zone passed through
               if n and n not in covered]
    missing = list(dict.fromkeys(missing))
    if told:
        out.append(f"- 最近 {LATELY} 場其他旁白已經講過、這次不要再講的《永恆》基本知識：{'、'.join(told.values())}")
    if missing:
        out.append(f"- 還沒有背景資料的：{'、'.join(missing)}。（可以先用 POST /api/v1/lore/pages/fetch 把維基頁面存進來，"
                   "再用 PUT /api/v1/lore/notes 寫成筆記；沒有就不要講它們的來歷）")
    return out if len(out) > 2 else []


SCHEMA = """
CREATE TABLE IF NOT EXISTS narration_notes (character_id TEXT NOT NULL, group_id TEXT NOT NULL, note TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (character_id, group_id));
CREATE TABLE IF NOT EXISTS group_narrations (character_id TEXT NOT NULL, group_id TEXT NOT NULL, style TEXT NOT NULL,
    lines_json TEXT NOT NULL, overview TEXT, author TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (character_id, group_id, style));
CREATE TABLE IF NOT EXISTS narration_styles (style TEXT PRIMARY KEY, label TEXT NOT NULL, prompt TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL DEFAULT 0, updated_at TEXT);
CREATE TABLE IF NOT EXISTS narration_settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS narration_templates (style TEXT PRIMARY KEY, character_id TEXT NOT NULL, group_id TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS narration_work (character_id TEXT NOT NULL, group_id TEXT NOT NULL, style TEXT NOT NULL, step TEXT NOT NULL,
    body TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (character_id, group_id, style, step));
"""


# How each style the server starts with is spoken by a voice that takes direction (ElevenLabs v3 and v4):
# a direction put before every line, and how steady the voice stays (lower: more feeling, less even).
DELIVERY = {"story": ("[Calm, measured documentary narration]", 0.6), "cast": ("[Relaxed but engaged sports commentary, conversational and expressive]", 0.45),
            "hype": ("[Shouting with excitement, high energy]", 0.3)}

TAG_RULES = """## 語氣標記（給語音用）
這份稿會交給聽得懂語氣標記的語音去唸。每一句除了 `text`（字幕，照上面的規則寫，不能有標記），可以再給一個 `say`：
同一句話，但在需要的地方加上英文的語氣標記，用方括號。常用的：[excited]、[shouts]、[whispers]、[calm]、[quietly]、
[curious]、[sarcastic]、[mischievously]、[deadpan]、[impressed]、[sighs]、[laughs]、[slowly]、[rushed]、[pause]；
也可以自己組合，例如 [whispering, conspiratorial]、[warm, relaxed]、[building excitement]、[dry amusement]。
- 標記寫英文，放在它要影響的那段話前面（[laughs]、[sighs] 這種聲音可以放在句尾或兩段話之間）；一句最多兩個。
- 底子是自然、有表情的講話口氣，像在旁邊陪大家看重播、看得很投入的人：平常的句子也要有輕重，該好奇就好奇、
  該佩服就佩服、該好笑就好笑，不要一路平平唸過去。大約六成的句子給 `say`，相鄰兩句不要用同一個標記。
- 中等的起伏最常用：[impressed]、[curious]、[amused]、[warm]、[playful]、[dry amusement]；一句裡要強調的詞
  前面用「……」停一下再講。
- 激動的標記（[excited]、[building excitement]、[shouts]）留給真正的高點：首領倒下、全場最痛的一下、驚險救場、
  翻車那一刻。大約每五六句一句，不要連著兩句；[shouts] 整份最多一次，給這趟最大的那個時刻。
  風格本身就要熱血、要喊的，不受這一條限制。
- 平常的進度（交任務、升級、進出副本、換人、趕路）不用激動的：[warm, relaxed]、[matter-of-fact]、[calm]，
  有趣的地方用 [amused]、[dry amusement]、[deadpan]。
- 標記跟著內容走：來歷和傳說用平緩或 [curious]；躲起來的首領、祕密、懸疑用 [whispers]；
  玩笑和吐槽用 [mischievously]、[deadpan]、[sarcastic]，真的好笑才在句尾加 [laughs]；有人倒下用 [sighs] 或壓低的語氣。
- 節奏用標點帶：要停頓用「……」或破折號，重點前面停一下最有效。驚嘆號留給激動的句子，一般的句子用句號。
- `say` 的字句要和 `text` 一樣，只多了標記和標點，不能多講或少講內容。
- 交回的格式變成：{"overview": "…", "lines": [{"t": "…", "by": "…", "text": "…", "say": "[calm] …"}]}
"""


def setup(conn) -> None:
    """The tables, and the styles the server starts with (kept if they were changed since)."""
    conn.executescript(SCHEMA)
    have = set(dbconn.columns(conn, "narration_styles"))
    for col, kind in (("delivery", "TEXT"), ("stability", "REAL")):       # added after the first servers had the table
        if col not in have:
            conn.execute(f"ALTER TABLE narration_styles ADD COLUMN {col} {kind}")
    for n, (key, (label, prompt)) in enumerate(STYLES.items()):
        conn.execute("INSERT INTO narration_styles (style, label, prompt, enabled, position) VALUES (?,?,?,1,?) ON CONFLICT DO NOTHING",
                     (key, label, prompt, n))
        for was in BEFORE.get(key, ()):              # still as an earlier server had it: as this one has it
            conn.execute("UPDATE narration_styles SET prompt=? WHERE style=? AND prompt=?", (prompt, key, was[1]))
            conn.execute("UPDATE narration_styles SET position=? WHERE style=? AND position=? AND updated_at IS NULL", (n, key, was[0]))
        conn.execute("UPDATE narration_styles SET delivery=?, stability=? WHERE style=? AND delivery IS NULL", (*DELIVERY[key], key))


def styles(conn, every: bool = False) -> List[Dict[str, Any]]:
    """The ways a session can be told, in order: the ones switched on, or all of them."""
    return [dict(r) for r in conn.execute("SELECT style, label, prompt, enabled, position, updated_at, delivery, stability FROM narration_styles "
                                          + ("" if every else "WHERE enabled=1 ") + "ORDER BY position, style")]


def style_of(conn, style: str) -> Dict[str, Any]:
    row = conn.execute("SELECT style, label, prompt, enabled, delivery, stability FROM narration_styles WHERE style=?", (style,)).fetchone()
    if not row:
        known = ", ".join(x["style"] for x in styles(conn, True))
        raise HTTPException(422, f"unknown style; the styles are: {known}")
    return dict(row)


def setting(conn, key: str, default: Optional[str] = None) -> Optional[str]:
    row = conn.execute("SELECT value FROM narration_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] not in (None, "") else default


def rules(conn) -> str:
    """How the lines are to be written: the server's own text unless its owner changed it, and how to
    mark delivery when the lines go to a voice that takes direction."""
    return setting(conn, "rules", RULES) + ("\n" + TAG_RULES if setting(conn, "voice_tags") == "1" else "")


def checked(s: Dict[str, Any], given: List[Any]) -> List[Dict[str, Any]]:
    """Lines as they are kept: every `t` within the session, `by` after it, in order. A line may carry
    `audio` (where its spoken file is) only when the server itself put it there."""
    lo, hi = _at(s["started_at"]) - timedelta(minutes=1), _at(s["ended_at"]) + timedelta(minutes=1)
    lines = []
    for n, line in enumerate(given, 1):
        line = line if isinstance(line, dict) else line.model_dump()
        text = " ".join(str(line.get("text") or "").split())
        if not text or len(text) > MAX_TEXT:
            raise HTTPException(422, f"line {n}: text must be 1 to {MAX_TEXT} characters")
        t = _at(str(line.get("t") or ""))
        if not lo <= t <= hi:
            raise HTTPException(422, f"line {n}: {line.get('t')} is outside the session ({s['started_at']} to {s['ended_at']})")
        item = {"t": _z(t), "text": text}
        say = " ".join(str(line.get("say") or "").split())
        if line.get("aside"):
            item["aside"] = True
        if isinstance(line.get("bg"), str) and NOTE_ID.fullmatch(line["bg"]):
            item["bg"] = line["bg"]
        if say and say != text:
            if len(say) > MAX_TEXT + 200:
                raise HTTPException(422, f"line {n}: `say` is too long")
            item["say"] = say
        if line.get("by") and not item.get("aside"):
            by = _at(str(line["by"]))
            if by <= t:
                raise HTTPException(422, f"line {n}: `by` must come after `t`")
            item["by"] = _z(min(by, hi))
        lines.append(item)
    if not 1 <= len(lines) <= MAX_LINES:
        raise HTTPException(422, f"1 to {MAX_LINES} lines")
    lines.sort(key=lambda x: x["t"])
    return lines


def keep(conn, s: Dict[str, Any], style: str, lines: List[Dict[str, Any]], overview: Optional[str], author: Optional[str]) -> str:
    now = _z(datetime.now(timezone.utc))
    conn.execute(dbconn.upsert("group_narrations", ("character_id", "group_id", "style", "lines_json", "overview", "author", "updated_at"), ("character_id", "group_id", "style")),
                 (s["character_id"], s["group_id"], style, json.dumps(lines, ensure_ascii=False),
                  (overview or "").strip() or None, author, now))
    return now


def told(conn, s: Dict[str, Any], every: bool = False) -> List[Dict[str, Any]]:
    """The narrations kept for a session, one per style, in the styles' order."""
    rows = {r["style"]: r for r in conn.execute("SELECT * FROM group_narrations WHERE character_id=? AND group_id=?",
                                                (s["character_id"], s["group_id"]))}
    return [{"style": st["style"], "label": st["label"], "lines": json.loads(rows[st["style"]]["lines_json"]),
             "overview": rows[st["style"]]["overview"], "author": rows[st["style"]]["author"],
             "updated_at": rows[st["style"]]["updated_at"]} for st in styles(conn, every) if st["style"] in rows]


def told_parts(conn, s: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What of a session has a narration: the whole session (part None) and each part told on its own, with the
    labels of its styles, the whole first and the parts in the order they began."""
    whole, label = s["whole_group_id"], {x["style"]: x["label"] for x in styles(conn)}
    found: Dict[Optional[str], List[str]] = {}
    for r in conn.execute("SELECT group_id, style, lines_json FROM group_narrations WHERE character_id=? AND (group_id=? OR substr(group_id, 1, ?)=?)",
                          (s["character_id"], whole, len(whole) + 1, whole + "~")):
        gid, _, part = r["group_id"].partition("~")
        if gid == whole and r["style"] in label and json.loads(r["lines_json"]):
            found.setdefault(part or None, []).append(r["style"])
    order = list(label)
    return [{"part": k, "styles": [label[x] for x in sorted(v, key=order.index)]}
            for k, v in sorted(found.items(), key=lambda kv: (kv[0] is not None, int(re.split(r"[-,]", kv[0] or "0")[0] or 0)))]


def example(conn, style: str, s: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The style's template as the writer of another session is shown it: how many lines it has and of
    which kind, and its opening, a stretch of its middle and its close. None when the style has no
    template, when the template was not kept, or when `s` is the template itself."""
    row = conn.execute("SELECT t.character_id, t.group_id, n.lines_json FROM narration_templates t JOIN group_narrations n "
                       "ON n.character_id=t.character_id AND n.group_id=t.group_id AND n.style=t.style WHERE t.style=?", (style,)).fetchone()
    if not row or (s and (row["character_id"], row["group_id"]) == (s["character_id"], s["group_id"])):
        return None
    lines = json.loads(row["lines_json"])
    if len(lines) < 4:
        return None
    asides, mean = sum(1 for x in lines if x.get("aside")), round(sum(len(x["text"]) for x in lines) / len(lines))
    show = lambda part: [f"- （{'閒聊' if x.get('aside') else '事件'}）{x['text']}" for x in part]       # noqa: E731
    mid = max(5, len(lines) // 2 - 3)
    parts = [("開頭", lines[:5]), ("中段（連著的幾句，看話題怎麼接）", lines[mid:mid + 6]), ("結尾", lines[max(mid + 6, len(lines) - 5):])]
    if len(lines) <= 16:
        parts = [("全部", lines)]
    out = ["## 範本：照這個口氣寫",
           f"這是另一場用同一種風格寫、聽的人覺得好的稿（共 {len(lines)} 句，其中閒聊句 {asides} 句，每句平均 {mean} 個字）。"
           "學它的口氣、句子長短、事件句和閒聊句的比例、話題怎麼接。裡面的人名、地名、數字和事情都是那一場的，一個都不要搬過來。"]
    for name, part in parts:
        if part:
            out += [f"{name}："] + show(part)
    return "\n".join(out)


def brief_for(conn, s: Dict[str, Any], d: Dict[str, Any], style: str, world, tz: float = 8, templated: bool = False, film=None) -> str:
    """The whole brief of a session in one style, with the names and the overview looked up; `templated`:
    with the style's template to write after (the back office only); `film`: where its moments fall in
    its replay (film.Film), when that is known."""
    st = style_of(conn, style)
    seen = conn.execute("SELECT overview FROM group_narrations WHERE character_id=? AND group_id=? AND overview IS NOT NULL "
                        "ORDER BY updated_at DESC LIMIT 1", (s["character_id"], s["group_id"])).fetchone()
    return brief(conn, s, d, recorder(conn, s, d), tz, (st["label"], st["prompt"]),
                 world, seen["overview"] if seen else None, rules(conn), example(conn, style, s) if templated else None, film)


def recorder(conn, s: Dict[str, Any], d: Dict[str, Any]) -> str:
    who = conn.execute("SELECT name FROM characters WHERE id=?", (s["character_id"],)).fetchone()
    return (who["name"] if who else None) or d["owner"]["name"] or "我"


def trouble(rows, fell: List[tuple], healer: Optional[str], me: str, tz: float, fights=()) -> List[tuple]:
    """How each wipe came about, as far as the combat rows show it: [(moment, text)], one for every two or more
    members falling within a minute of each other. `rows` are the session's rows (in and out), `fell` (moment,
    name) the deaths, `healer` who healed most. Told: how many enemies came in together and which, how many were
    on the party at most against how many there usually are, enemies that joined later and whom they went for,
    and whether the healer was hit first and fell, and how little healing came after."""
    import bisect
    who = lambda r: r["who"] or me                                                              # noqa: E731
    first: Dict[str, Any] = {}
    last: Dict[str, int] = {}
    hit: Dict[str, str] = {}                      # whom an enemy went for first
    died: Dict[str, int] = {}                     # when an enemy fell to the party
    for r in rows:
        g = r["guid"] or ""
        if r["way"] not in ("in", "out") or not g.startswith("Creature-"):
            continue
        first.setdefault(g, r)
        last[g] = r["ts"]
        if r["way"] == "in" and not r["pet"]:
            hit.setdefault(g, who(r))
        if r["way"] == "out" and r["overkill"] is not None and r["overkill"] >= 0:
            died.setdefault(g, r["ts"])
    if not first:
        return []
    starts = sorted(r["ts"] for r in first.values())
    ends = sorted(t + 3000 for t in last.values())
    on = lambda t: bisect.bisect_right(starts, t) - bisect.bisect_left(ends, t)                  # noqa: E731
    busy = sorted(n for n in (on(t) for t in range(starts[0], ends[-1], 1000)) if n)
    usual, many = busy[len(busy) // 2], busy[int(len(busy) * 0.9)]
    at = lambda ms: stamp(datetime.fromtimestamp(ms / 1000, timezone.utc), tz)                  # noqa: E731
    heals = [(r["ts"], r["amount"] or 0) for r in rows if r["way"] == "heal"]
    down = sorted((int(t.timestamp() * 1000), n) for t, n in fell)
    groups: List[List[tuple]] = []
    for x in down:
        if groups and x[0] - groups[-1][-1][0] <= 60000:
            groups[-1].append(x)
        else:
            groups.append([x])
    out = []
    for g in groups:
        names = list(dict.fromkeys(n for _, n in g))
        if len(names) < 2:
            continue
        td = g[0][0]
        s = td
        while s > td - 300000 and on(s - 1000):    # back to where this fighting began
            s -= 1000
        came = sorted((r["ts"], k) for k, r in first.items() if s - 1000 <= r["ts"] <= td)
        if not came:
            continue
        burst = max(((i, sum(1 for t, _ in came if came[i][0] <= t <= came[i][0] + 10000)) for i in range(len(came))), key=lambda x: x[1])
        b0 = came[burst[0]][0]
        pack = [k for t, k in came if b0 <= t <= b0 + 10000]
        late = [k for t, k in came if t > b0 + 10000]
        peak = max(on(t) for t in range(s, td + 1, 1000))
        kind = lambda ks: "、".join(f"{n}{'' if c == 1 else f' {c} 隻'}" for n, c in Counter(first[k]["enemy"] or "敵人" for k in ks).most_common())   # noqa: E731
        boss = next((n for t0, _t1, n in fights if b0 - 10000 <= int(t0.timestamp() * 1000) <= b0 + 10000), None)
        text = [f"翻車的經過（從戰鬥紀錄推的）：{at(b0)} 起幾秒內進來 {len(pack)} 隻（{kind(pack)}）"
                + (f"，是開打首領{boss}的時候" if boss else "")
                + f"；最多時同時 {peak} 隻在打隊伍，這一場平常同時 {usual} 隻、多的時候 {many} 隻"]
        text += why_so(rows, pack, first, died, b0, td, boss, kind, who, fights)
        if late:
            went = Counter(hit.get(k) for k in late if hit.get(k))
            text.append(f"之後 {at(first[late[0]]['ts'])} 又來 {len(late)} 隻（{kind(late)}）" + (f"，先打{'、'.join(went)}" if went else ""))
        if healer:
            hurt = [r["ts"] for r in rows if r["way"] == "in" and not r["pet"] and who(r) == healer and b0 <= r["ts"] <= td and (r["amount"] or 0) > 0]
            fallen = next((t for t, n in g if n == healer), None)
            if hurt and len(hurt) >= 3:
                part = f"補最多的{healer}從 {at(hurt[0])} 起就被怪打"
                if fallen is not None:
                    before = sum(a for t, a in heals if fallen - 15000 <= t < fallen)
                    after = sum(a for t, a in heals if fallen <= t < fallen + 15000)
                    part += f"，{at(fallen)} 倒下" + (f"，之後 15 秒的治療只剩 {_n(after)}（之前 15 秒 {_n(before)}）" if before and after < before / 3 else "")
                text.append(part)
        text.append(f"倒下的順序：{'、'.join(names)}。可以講成可能的原因，往下多講一層（為什麼那麼多、為什麼王倒了小怪還在、"
                    "為什麼補師撐不住），口氣用「看起來」「應該是」，不要怪罪誰")
        out.append((datetime.fromtimestamp(g[0][0] / 1000, timezone.utc), "。".join(text)))
    return out


def _val(r, k):
    try:
        return r[k]
    except (KeyError, IndexError):
        return None


def retreats(rows, fell: List[tuple], exits: List[tuple], me: str, tz: float) -> List[tuple]:
    """Being pushed back without a wipe: [(moment, text)], one for each time enemies piled on all at once (three or
    more within ten seconds, so that at most there were at least twice as many on the party as usual, five or more,
    and more than in nine of ten moments of fighting) and the party then fell back while still fighting (stood 60
    yards or more away from where it began, back the way it came) or left the instance by half a minute after the fighting ended, unless two or more members fell then (that is a wipe, told by trouble()). Told: how many
    came and which, how many were still being fought, who struck first, the lowest health, how far back and how
    many fell on the way, the ones left standing, and the time outside before going back in. `exits` are
    (left, back or None) of the instance."""
    import bisect
    import statistics
    who = lambda r: r["who"] or me                                                              # noqa: E731
    first: Dict[str, Any] = {}
    last: Dict[str, int] = {}
    died: Dict[str, int] = {}
    spots: List[tuple] = []                       # where party members stood: (ts, x, y)
    for r in rows:
        g, pg = r["guid"] or "", _val(r, "p_guid") or ""
        if pg.startswith("Player-") and _val(r, "x") is not None:
            spots.append((r["ts"], r["x"], r["y"]))
        if r["way"] not in ("in", "out") or not g.startswith("Creature-"):
            continue
        first.setdefault(g, r)
        last[g] = r["ts"]
        if r["way"] == "out" and r["overkill"] is not None and r["overkill"] >= 0:
            died.setdefault(g, r["ts"])
    if len(first) < 3:
        return []
    came = sorted((r["ts"], k) for k, r in first.items())
    starts = [t for t, _ in came]
    ends = sorted(t + 3000 for t in last.values())
    on = lambda t: bisect.bisect_right(starts, t) - bisect.bisect_left(ends, t)                  # noqa: E731
    busy = sorted(n for n in (on(t) for t in range(starts[0], ends[-1], 1000)) if n)
    usual, many = busy[len(busy) // 2], busy[int(len(busy) * 0.9)]
    at = lambda ms: stamp(datetime.fromtimestamp(ms / 1000, timezone.utc), tz)                  # noqa: E731
    kind = lambda ks: "、".join(f"{n}{'' if c == 1 else f' {c} 隻'}" for n, c in Counter(first[k]["enemy"] or "敵人" for k in ks).most_common())   # noqa: E731
    down = sorted((int(t.timestamp() * 1000), n) for t, n in fell)
    gone = sorted((int(x.timestamp() * 1000), int(y.timestamp() * 1000) if y else None) for x, y in exits)
    spots.sort()
    keys = [t for t, _, _ in spots]

    def near(t0, t1):
        i, j = bisect.bisect_left(keys, t0), bisect.bisect_right(keys, t1)
        if i >= j:
            return None
        return statistics.median(s[1] for s in spots[i:j]), statistics.median(s[2] for s in spots[i:j])
    out, done = [], -1
    for i, (b0, _k) in enumerate(came):
        if b0 <= done:
            continue
        pack = [k for t, k in came[i:] if t <= b0 + 10000]
        if len(pack) < 3:
            continue
        peak = max(on(t) for t in range(b0, b0 + 30001, 1000))
        if peak < max(5, 2 * usual) or peak <= many:                    # no more than the session's big pulls
            continue
        n = lambda j: sum(1 for t, _ in came[j:] if t <= came[j][0] + 10000)                     # noqa: E731
        i = max((j for j in range(i, len(came)) if came[j][0] <= b0 + 30000), key=n)            # the biggest ten seconds
        b0 = came[i][0]
        pack = [k for t, k in came[i:] if t <= b0 + 10000]
        quiet = next((t for t in range(b0 + 5000, b0 + 120001, 1000) if not any(on(t + s) for s in range(0, 5001, 1000))), b0 + 120000)
        left = next(((x, y) for x, y in gone if b0 <= x <= quiet + 30000), None)
        stop = left[0] if left else quiet                                # the fighting over, or out of the instance
        if len({n for t, n in down if b0 - 5000 <= t <= stop + 30000}) >= 2:
            done = stop
            continue                                                     # a wipe: trouble() tells it
        base, prev = near(b0 - 10000, b0 + 5000), near(b0 - 120000, b0 - 30000)     # where it began, and where they came from
        apart = lambda u, v: ((u[0] - v[0]) ** 2 + (u[1] - v[1]) ** 2) ** 0.5              # noqa: E731
        far, back_at = 0.0, None
        if base and prev and apart(base, prev) >= 40:
            for t in range(b0, stop + 1, 5000):
                p = near(t, t + 5000)
                if p and apart(p, prev) <= apart(base, prev) - 0.6 * apart(p, base):       # back the way they came
                    dist = apart(p, base)
                    if dist >= 25 and back_at is None and on(t):
                        back_at = t
                    far = max(far, dist)
        if far < 60 and not left:
            continue
        done = stop
        before = [k for k, r in first.items() if r["ts"] < b0 and last[k] + 3000 >= b0 and died.get(k, b0 + 1) > b0]
        text = [f"被怪逼退的經過（從戰鬥紀錄推的，沒有滅團）：{at(b0)} 起 10 秒內進來 {len(pack)} 隻（{kind(pack)}）"
                + (f"，那時前面的 {len(before)} 隻（{kind(before)}）還沒打完" if before else "")
                + f"；最多時同時 {peak} 隻在打隊伍，這一場平常同時 {usual} 隻"]
        rushed = [k for k in pack if first[k]["way"] == "in"]
        struck = Counter(who(first[k]) for k in pack if first[k]["way"] == "out")
        if rushed and not struck:
            text.append(f"這 {len(pack)} 隻都是自己衝上來先打人的")
        elif struck:
            text.append(f"其中 {len(pack) - len(rushed)} 隻是{'、'.join(struck)}先打到的" + (f"，{len(rushed)} 隻自己衝上來" if rushed else ""))
        low = None
        for r in rows:
            hp, mx = _val(r, "t_hp"), _val(r, "t_maxhp")
            if r["way"] == "in" and not r["pet"] and hp is not None and mx and b0 <= r["ts"] <= stop:
                if low is None or hp / mx < low[0]:
                    low = (hp / mx, who(r), r["ts"])
        if low and low[0] < 0.5:
            text.append(f"{low[1]}的血最低剩 {round(low[0] * 100)}%（{at(low[2])}）")
        fought = pack + before
        fallen = [k for k in fought if died.get(k, stop + 1) <= stop]
        alive = [k for k in fought if k not in fallen]
        if far >= 60 and back_at is not None:
            text.append(f"{at(back_at)} 起往回撤，離原地最遠大約 {round(far)} 碼" + (f"，邊退邊打倒 {len(fallen)} 隻" if fallen else ""))
        elif fallen:
            text.append(f"這段打倒了 {len(fallen)} 隻")
        if alive:
            text.append(f"{len(alive)} 隻（{kind(alive)}）到最後沒倒，{at(max(last[k] for k in alive))} 之後就沒再打到隊伍")
        lone = [n for t, n in down if b0 - 5000 <= t <= stop]
        if lone:
            text.append(f"其間{lone[0]}倒下")
        if left:
            text.append(f"{at(left[0])} 離開副本" + (f"，{round((left[1] - left[0]) / 1000)} 秒後又進來" if left[1] and left[1] - left[0] < 600000 else "")
                        + "：應該是先出去脫離戰鬥、讓怪回原位")
        text.append("可以講成看起來的原因（一次疊上來太多、先撤再重整），口氣用「看起來」「應該是」，不要怪罪誰；"
                    "講成撤退，不要講成滅團" + ("" if lone else "或有人倒下"))
        out.append((datetime.fromtimestamp(b0 / 1000, timezone.utc), "。".join(text)))
    return out


CONTROLS = ("冰凍陷阱", "糾纏根鬚", "休眠", "變形術", "悶棍", "致盲", "恐嚇野獸", "驅逐亡靈", "束縛不死生物", "制裁之錘",
            "心靈尖嘯", "恐懼術", "誘惑", "放逐術", "精神控制", "冰霜新星", "鑿擊", "擾亂射擊", "震盪射擊", "翼龍釘刺", "冰霜陷阱")


def why_so(rows, pack: List[str], first: Dict[str, Any], died: Dict[str, int], b0: int, td: int, boss: Optional[str], kind, who,
           fights=()) -> List[str]:
    """One layer down in a wipe: who struck first and what came along by itself, where the party's damage went and
    how many of the pack fell before the boss (or before the first member), which enemies the one holding them kept
    and which went loose and at whom, and when the first control came. Parts the rows don't show are left out."""
    out: List[str] = []
    ps = set(pack)
    mine = lambda r: r["guid"] in ps and r["way"] == "out"                                     # noqa: E731
    opened = next((r for r in rows if mine(r) and b0 - 2000 <= r["ts"] <= b0 + 10000), None)
    if opened is not None:
        came = [k for k in pack if k != opened["guid"] and first[k]["way"] == "in" and first[k]["ts"] <= opened["ts"] + 8000]
        if came:
            secs = max(1, round((max(first[k]["ts"] for k in came) - opened["ts"]) / 1000))
            out.append(f"先動手的是{who(opened)}，打的是{opened['enemy'] or '敵人'}；{secs} 秒內{kind(came)}沒人去打就自己衝上來"
                       "（應該是站得近，被一起帶到）")
    tb = next((r for r in rows if boss and r["guid"] in ps and r["enemy"] == boss), None)
    fall = died.get(tb["guid"]) if tb is not None else None
    end = fall or td
    dealt: Counter = Counter()
    for r in rows:
        if mine(r) and b0 <= r["ts"] <= end:
            dealt[r["guid"]] += r["amount"] or 0
    adds = [k for k in pack if tb is None or k != tb["guid"]]
    gone = sum(1 for k in adds if died.get(k, end + 1) <= end)
    if tb is not None and fall and sum(dealt.values()):
        pct = round(100 * dealt[tb["guid"]] / sum(dealt.values()))
        out.append(f"從開打到{boss}倒下，隊伍 {pct}% 的傷害打在王身上，一起進來的 {len(adds)} 隻小怪倒了 {gone} 隻，"
                   f"王倒下時還有 {len(adds) - gone} 隻活著")
    elif adds:
        out.append(f"到第一個人倒下前，一起進來的 {len(adds)} 隻倒了 {gone} 隻")
    took: Dict[str, Counter] = {}
    for r in rows:
        if r["guid"] in ps and r["way"] == "in" and not r["pet"] and b0 <= r["ts"] <= td:
            took.setdefault(r["guid"], Counter())[who(r)] += 1
    if took:
        tank = sum(took.values(), Counter()).most_common(1)[0][0]
        held = [k for k in adds if k in took and took[k].most_common(1)[0][0] == tank]
        loose = [k for k in adds if k in took and took[k].most_common(1)[0][0] != tank]
        if loose:
            at_whom = Counter(took[k].most_common(1)[0][0] for k in loose)
            out.append((f"{tank}拉住了{kind(held)}，" if held else f"{tank}挨打最多，可是") + f"{kind(loose)}沒被拉住，"
                       f"主要去打{'、'.join(at_whom)}")
    ctl = [r for r in rows if r["way"] == "cast" and not r["pet"] and r["spell"] in CONTROLS and b0 <= r["ts"] <= td]
    if ctl:
        out.append(f"控場：{'、'.join(f'{n} {c} 次' if c > 1 else n for n, c in Counter(r['spell'] for r in ctl).most_common())}，"
                   f"第一次在開打後 {round((ctl[0]['ts'] - b0) / 1000)} 秒")
    elif len(adds) >= 3:
        out.append("這段沒有看到控場")
    return out


NOISE = re.compile(r"充滿恐懼地想要轉身逃跑|變得憤怒了|進入狂暴|陷入狂亂|發狂了")


def sayings(timeline: List[Dict[str, Any]], me: str, tz: float = 8) -> List[tuple]:
    """What the timeline's NPC talk and quest items tell, as (moment, text): a speaker's lines within three minutes
    of each other told together (an escort's complaints, a gopher sniffing about), the same emote counted, and
    things picked up that sell for nothing (quest items) counted the same way. Fleeing and enraged enemies left out."""
    out: List[tuple] = []
    talk: Dict[str, Dict[str, Any]] = {}
    found: Dict[str, Dict[str, Any]] = {}
    hm = lambda t: t.astimezone(timezone(timedelta(hours=tz))).strftime("%H:%M:%S")             # noqa: E731

    def told(g):
        lines = list(g["lines"].items())
        if g["kind"] == "emote":
            body = "、".join(f"「{x}」" + (f"×{n}" if n > 1 else "") for x, n in lines[:5])
            out.append((g["t0"], f"{g['who']}：{body}" + (f"（到 {hm(g['t1'])}）" if g["t1"] > g["t0"] else "")))
        else:
            body = "".join(f"「{x}」" for x, _ in lines[:5]) + (f"……（共 {len(lines)} 句）" if len(lines) > 5 else "")
            out.append((g["t0"], f"{g['who']}說：{body}"))

    def picked(g):
        out.append((g["t0"], f"{me} 撿到任務物品「{g['item']}」" + (f"×{g['n']}（到 {hm(g['t1'])}）" if g["n"] > 1 else "")))
    for e in timeline:
        t = _at(e["timestamp"])
        if e["type"] == "NPC_SPEECH" and e.get("text") and e.get("speaker") and not NOISE.search(e["text"]):
            g = talk.get(e["speaker"])
            if g and (t - g["t1"]).total_seconds() > 180:
                told(talk.pop(e["speaker"]))
                g = None
            if not g:
                g = talk[e["speaker"]] = {"who": e["speaker"], "kind": e.get("kind") or "say", "t0": t, "t1": t, "lines": Counter()}
            g["lines"][e["text"].strip()] += 1
            g["t1"] = t
        elif e["type"] == "ITEM_LOOTED" and e.get("item_name") and e.get("sell_price") == 0:
            g = found.get(e["item_name"])
            if g and (t - g["t1"]).total_seconds() > 600:
                picked(found.pop(e["item_name"]))
                g = None
            if not g:
                g = found[e["item_name"]] = {"item": e["item_name"], "t0": t, "t1": t, "n": 0}
            g["n"] += e.get("count") or 1
            g["t1"] = t
    for g in talk.values():
        told(g)
    for g in found.values():
        picked(g)
    return out


def lulls(stamps: List[int], inside: List[tuple], least: int = 240) -> List[tuple]:
    """Stretches of `least` seconds or more without a blow while in an instance: (from, to) as datetimes.
    `stamps` the combat rows' moments (ms, sorted), `inside` the (entered, left) datetimes."""
    out = []
    for a, b in inside:
        lo, hi = int(a.timestamp() * 1000), int(b.timestamp() * 1000)
        ts = [lo] + [x for x in stamps if lo < x < hi] + [hi]
        for x, y in zip(ts, ts[1:]):
            if y - x >= least * 1000:
                out.append((datetime.fromtimestamp(x / 1000, timezone.utc), datetime.fromtimestamp(y / 1000, timezone.utc)))
    return out


def stamp(t: datetime, tz: float) -> str:
    return f"{_z(t)}（{t.astimezone(timezone(timedelta(hours=tz))).strftime('%H:%M:%S')}）"


def told_events(f: Dict[str, Any], lo: Optional[datetime] = None, hi: Optional[datetime] = None) -> List[str]:
    """The timeline of facts(), or the part of it between two moments."""
    film = f.get("film")
    on = (lambda t: f"｜影片 {film.at(t):.0f} 秒｜") if film else (lambda t: " ")                # noqa: E731
    return [f"- {stamp(t, f['tz'])}{on(t)}{text}" for t, text in f["events"] if (lo is None or t >= lo) and (hi is None or t <= hi)] \
        or ["- （沒有紀錄到事件）"]


def facts_text(f: Dict[str, Any]) -> str:
    """Everything known about a session, with nothing on how to tell it."""
    return "\n".join(f["head"] + [""] + f.get("note", []) + ["## 時間軸"] + told_events(f) + ["", "## 整場的數字"] + f["numbers"]
                     + f["background"]) + "\n"


def brief(conn, s: Dict[str, Any], d: Dict[str, Any], me: str, tz: float, style=("旁白", STYLES["story"][1]), world=None,
          overview: Optional[str] = None, how: str = RULES, like: Optional[str] = None, film=None) -> str:
    """What happened in a session, as text an AI writes the narration from."""
    f = filmed(facts(conn, s, d, me, tz, world), film)
    out = f["head"] + ["", f"## 風格：{style[0]}", style[1], "", how] + f.get("note", [])
    if like:
        out += [like, ""]
    if overview:
        out += ["## 之前整理過的概況（另一種風格寫稿時留下的，可以沿用）", overview, ""]
    out += ["## 時間軸"] + told_events(f) + ["", "## 整場的數字"] + f["numbers"] + f["background"]
    return "\n".join(out) + "\n"


def facts(conn, s: Dict[str, Any], d: Dict[str, Any], me: str, tz: float, world=None) -> Dict[str, Any]:
    """What happened in a session, in parts: `head` (what it was and who was there), `events` (moment, what),
    `numbers` and `background` as lines, `fights` (from, to, boss), `start`, `end`, `asides` (how many the
    session should have) and `tz`."""
    cid = s["character_id"]
    start, end = _at(d["started_at"]), _at(d["ended_at"])
    a, b = int(start.timestamp() * 1000), int(end.timestamp() * 1000) + 999
    ms = lambda t: datetime.fromtimestamp(t / 1000, timezone.utc)                               # noqa: E731
    who = lambda r: r["who"] or me                                                              # noqa: E731
    hits = lambda where, args=(): conn.execute(                                                 # noqa: E731
        f"SELECT * FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND {where} ORDER BY ts, pos", (cid, a, b, *args)).fetchall()
    party = {d["owner"]["name"], *(m["name"] for m in d["members"])}
    out = [f"# 旁白稿資料：{'、'.join(d.get('instances') or d.get('zones')[:3] or ['冒險'])}",
           f"{stamp(start, tz)} 到 {stamp(end, tz)}，共 {round((d.get('duration') or 0) / 60)} 分鐘。括號裡是當地時間。",
           f"這一場大約要 {max(4, round((d.get('duration') or 0) / 180))} 句閒聊句（全部最多 {MAX_LINES} 句）。", "",
           "## 隊伍"]
    for m in [dict(d["owner"], owner=True), *d["members"]]:
        out.append(f"- {m['name']}：{m.get('level') or '?'} 級{CLASSES.get(m.get('class'), m.get('class') or '')}"
                   + ("（紀錄這場的人）" if m.get("owner") else ""))
    head, out, fights = out, [], []

    events: List[tuple] = []                                             # (when, text)
    add = lambda t, text: events.append((t, text))                       # noqa: E731
    last_zone, flying = None, False
    for e in d.get("timeline") or []:
        t, kind = _at(e["timestamp"]), e["type"]
        if kind in ("FLIGHT_STARTED", "FLIGHT_ENDED"):
            flying = kind == "FLIGHT_STARTED"
        if kind == "ZONE_CHANGED" and e.get("zone_name") and e["zone_name"] != last_zone and not flying:      # not the zones flown over
            if events and events[-1][1].startswith("進入區域") and (t - events[-1][0]).total_seconds() < 90:
                events.pop()                                             # passed through: only where they ended up
            last_zone = e["zone_name"]
            add(t, f"進入區域：{last_zone}")
        elif kind == "QUEST_ACCEPTED" and e.get("quest_name"):
            add(t, f"{me} 接受任務「{e['quest_name']}」")
        elif kind == "QUEST_COMPLETED" and e.get("quest_name"):
            add(t, f"{me} 完成任務「{e['quest_name']}」")
        elif kind in ("FLIGHT_STARTED", "FLIGHT_ENDED"):
            add(t, ("搭上飛行" if kind == "FLIGHT_STARTED" else "飛行抵達") + (f"：{e['zone_name']}" if e.get("zone_name") else ""))
        elif kind in ("INSTANCE_ENTERED", "INSTANCE_LEFT"):
            add(t, ("進入副本：" if kind == "INSTANCE_ENTERED" else "離開副本：") + str(e.get("name") or ""))
        elif kind in ("GROUP_MEMBER_JOINED", "GROUP_MEMBER_LEFT") and e.get("name") and t > start + timedelta(seconds=5):
            add(t, f"{e['name']} " + ("加入隊伍" if kind == "GROUP_MEMBER_JOINED" else "離開隊伍"))
    noted = conn.execute("SELECT note FROM narration_notes WHERE character_id=? AND group_id=?",
                        (cid, s.get("whole_group_id") or s["group_id"])).fetchone()
    note = ["## 錄的人的補充（資料看不出來的事，以這個為準；只講時間落在這一場裡的）", noted["note"], ""] if noted and noted["note"].strip() else []
    for t, text in sayings(d.get("timeline") or [], me, tz):           # NPC talk and quest items: what was being done
        add(t, text)
    inside, went_in = [], None                                           # long stretches with no fighting in an instance
    for e in d.get("timeline") or []:
        if e["type"] == "INSTANCE_ENTERED":
            went_in = _at(e["timestamp"])
        elif e["type"] == "INSTANCE_LEFT" and went_in:
            inside.append((went_in, _at(e["timestamp"])))
            went_in = None
    if went_in:
        inside.append((went_in, end))
    if inside:
        blows = [r["ts"] for r in conn.execute("SELECT ts FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND way IN ('in','out') "
                                               "AND guid LIKE 'Creature-%' ORDER BY ts", (cid, a, b))]       # a fall or the like is no fight
        for x, y in lulls(blows, inside):
            add(x, f"在副本裡 {round((y - x).total_seconds() / 60)} 分鐘沒有打任何怪（到 {stamp(y, tz)}）："
                   + ("「錄的人的補充」有講這段在做什麼，照補充講" if note else
                      "資料看不出在做什麼，可能是找路、等人或處理任務；同一段時間有任務物品、NPC 說話，就照那些講，都沒有就輕輕帶過"))
    for h in d.get("highlights") or []:
        if h.get("timestamp") and h["type"] in ("LEVEL_UP", "GROUP_MEMBER_LEVEL_UP"):
            add(_at(h["timestamp"]), f"{h.get('name') or me} 升到 {h.get('level')} 級")
        elif h.get("timestamp") and h["type"] == "ACHIEVEMENT_EARNED":
            add(_at(h["timestamp"]), f"{me} 獲得成就「{h.get('name')}」")

    # boss fights: who did what, the hardest hit, the last blow
    for e in d.get("encounters") or []:
        if not e.get("timestamp"):
            continue
        t1 = _at(e["timestamp"])
        t0 = t1 - timedelta(seconds=e.get("duration") or 30)
        rows = conn.execute("SELECT * FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND way='out' AND guid NOT LIKE 'Player-%' "
                            "ORDER BY ts, pos", (cid, int(t0.timestamp() * 1000) - 2000, int(t1.timestamp() * 1000) + 1500)).fetchall()
        total: Counter = Counter()                   # the boss: the enemy of that name, else the one hit hardest in the fight
        for r in rows:
            total[r["guid"]] += (r["amount"] or 0) + (1e9 if r["enemy"] == e.get("name") else 0)
        boss = total.most_common(1)[0][0] if total else None
        rows = [r for r in rows if r["guid"] == boss]
        best = max(rows, key=lambda r: r["amount"] or 0, default=None)
        blow = next((r for r in reversed(rows) if r["overkill"] is not None and r["overkill"] >= 0), None)
        share = lambda key, word: (f"{word}：" + "、".join(f"{x['name']} {_n(x['amount'])}" for x in e.get(key) or [])) if e.get(key) else None   # noqa: E731
        fights.append((t0, t1, str(e.get("name") or "")))
        add(t0, f"首領戰開始：{e.get('name')}")
        parts = [f"首領戰結束：{e.get('name')}，{'擊敗' if e.get('success') else '失敗（滅團或脫戰）'}，打了 {e.get('duration')} 秒",
                 share("damage", "傷害"), share("taken", "承受傷害"), share("healing", "治療") or "沒有人需要補血"]
        if best is not None and (best["amount"] or 0) > 0:
            parts.append(f"最痛的一下：{who(best)}{'的寵物' if best['pet'] else ''}的{best['spell']} {_n(best['amount'])}" + ("（爆擊）" if best["crit"] else ""))
        if blow is not None:
            parts.append(f"最後一擊：{who(blow)}{'的寵物' if blow['pet'] else ''}的{blow['spell']}")
        add(t1, "。".join(p for p in parts if p))

    # deaths, with what the member took in the quarter minute before
    rows = hits("way IN ('death','feign') AND pet=0")        # 'feign': already told apart where it was kept
    down = [(r["ts"], who(r)) for r in rows]
    acted = [(r["ts"], who(r)) for r in hits("way='cast' AND pet=0")] if down else []
    raised = [r["ts"] for r in hits(f"way='cast' AND pet=0 AND spell IN ({','.join('?' * len(RAISES))})", RAISES)] if down else []
    sham = [r["way"] == "feign" or f for r, f in zip(rows, feigned(down, acted, raised))]
    played = Counter(n for (_, n), f in zip(down, sham) if f)            # a hunter playing dead: not a death
    fell = [(ms(t), n) for (t, n), f in zip(down, sham) if not f]
    for h in d.get("highlights") or []:
        if h.get("timestamp") and h["type"] in ("PLAYER_DIED", "PARTY_MEMBER_DIED"):
            t, name = _at(h["timestamp"]), (me if h["type"] == "PLAYER_DIED" else h.get("name"))
            if name and not any(n == name and abs((t - x).total_seconds()) < 15 for x, n in fell):
                fell.append((t, name))
    for t, name in fell:
        t_ms = int(t.timestamp() * 1000)
        took = conn.execute("SELECT enemy, spell, kind, guid, amount FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND way='in' "
                            "AND pet=0 AND who=? AND amount>0", (cid, t_ms - 15000, t_ms + 1000, "" if name == me else name)).fetchall()
        if not took and name == me:
            took = conn.execute("SELECT enemy, spell, kind, guid, amount FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND way='in' "
                                "AND pet=0 AND who=? AND amount>0", (cid, t_ms - 15000, t_ms + 1000, me)).fetchall()
        by: Counter = Counter()
        for r in took:
            by["環境：" + r["spell"] if r["kind"] == "env" else f"{r['enemy'] or '敵人'}的{r['spell']}"] += r["amount"]
        if by:
            near = len({r["guid"] for r in took if r["guid"]})
            why = "倒下前 15 秒受到 " + "、".join(f"{k} {_n(v)}" for k, v in by.most_common(3)) + (f"（同時被 {near} 個敵人打）" if near > 1 else "")
        else:
            why = "紀錄裡沒有他倒下前受傷的資料：只說他倒下，不要講原因"
        add(t, f"{name} 倒下。{why}")
    fought = hits("way IN ('in','out','heal','cast')")
    if len({n for _, n in fell}) >= 2:              # a wipe: how it came about
        heal = (d.get("healing") or [{}])[0].get("name")
        for t, text in trouble(fought, fell, heal, me, tz, fights):
            add(t, text)
    exits, went_in = [], None                       # leaving the instance, and when they went back in
    for e in d.get("timeline") or []:
        if e["type"] == "INSTANCE_LEFT":
            exits.append([_at(e["timestamp"]), None])
        elif e["type"] == "INSTANCE_ENTERED" and exits and exits[-1][1] is None:
            exits[-1][1] = _at(e["timestamp"])
    for t, text in retreats(fought, fell, [tuple(x) for x in exits], me, tz):    # pushed back without a wipe
        add(t, text)
    for r in hits("way='cast' AND pet=0 AND spell IN ('復活','復活術','救贖','先祖之魂','起死回生')"):
        add(ms(r["ts"]), f"{who(r)} 施放{r['spell']}" + (f"，救起 {str(r['enemy']).split('-')[0]}" if r["enemy"] and r["enemy"] not in ("未知", "Unknown") else ""))

    # other players fought, and the hardest hit of the session
    pvp: Dict[str, List[Any]] = {}
    for r in hits("way IN ('out','in') AND guid LIKE 'Player-%'"):
        name = str(r["enemy"] or "").split("-")[0]
        if name and name not in party:
            x = pvp.setdefault(name, [r["ts"], set(), 0, 0, False])
            x[1].add(who(r))
            x[2 if r["way"] == "out" else 3] += r["amount"] or 0
            x[4] = x[4] or (r["way"] == "out" and r["overkill"] is not None and r["overkill"] >= 0)
    for name, (t, ours, dealt, got, killed) in pvp.items():
        add(ms(t), f"和敵對玩家 {name} 交手（{'、'.join(sorted(ours))}）" + (f"：打了對方 {_n(dealt)}，被打 {_n(got)}" if dealt or got else "")
            + ("，把對方擊殺" if killed else ""))
    best = conn.execute("SELECT * FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND way='out' AND guid NOT LIKE 'Player-%' "
                        "ORDER BY amount DESC LIMIT 1", (cid, a, b)).fetchone()
    if best is not None and (best["amount"] or 0) > 0:
        add(ms(best["ts"]), f"整場最痛的一下：{who(best)}{'的寵物' if best['pet'] else ''}的{best['spell']}打在{best['enemy']}身上，{_n(best['amount'])}"
            + ("（爆擊）" if best["crit"] else ""))

    events.sort(key=lambda x: x[0])
    for key, word in (("damage", "傷害"), ("healing", "治療")):
        if d.get(key):
            out.append(f"- {word}：" + "、".join(f"{x['name']} {_n(x['amount'])}" for x in d[key]))
    killed = Counter(r["enemy"] for r in hits("way='out' AND overkill>=0 AND guid NOT LIKE 'Player-%' AND enemy IS NOT NULL"))
    if killed:
        out.append(f"- 打倒的怪（共 {sum(killed.values())} 隻）：" + "、".join(f"{k} {v}" for k, v in killed.most_common(8)))
    casts = Counter((who(r), r["spell"]) for r in hits(f"way='cast' AND pet=0 AND spell IN ({','.join('?' * len(WORTH))})", WORTH))
    if casts:
        out.append("- 控場、打斷與復活：" + "、".join(f"{n} {sp} {c} 次" for (n, sp), c in casts.most_common(10)))
    if played:
        out.append("- 假死（獵人裝死騙怪，人沒有倒下，不要講成倒下或陣亡）：" + "、".join(f"{n} {c} 次" for n, c in played.most_common()))
    elif not fell:
        out.append("- 整場沒有人倒下")
    pets = sorted({(who(r), r["unit"]) for r in hits("pet=1 AND way='out'") if r["unit"]})
    if pets:
        out.append("- 寵物：" + "、".join(f"{n} 的{u}" for n, u in pets[:8]))
    st = d.get("stats") or {}
    if st.get("xp"):
        out.append(f"- {me} 獲得經驗 {_n(st['xp'])}")
    loot = [(d["owner"]["name"], d.get("my_loot") or [])] + [(x["name"], x.get("items") or []) for x in d.get("member_loot") or []]
    for name, items in loot:
        gear = sorted((i for i in items if i.get("kind") == "gear"), key=lambda i: -(i.get("value") or 0))[:3]
        if gear:
            out.append(f"- {name} 拿到：" + "、".join(i["name"] for i in gear))
    return {"head": head, "events": events, "numbers": out, "background": background(conn, d, world, s), "fights": fights, "note": note,
            "start": start, "end": end, "asides": max(4, round((d.get("duration") or 0) / 180)), "tz": tz}


def register(app, db, by_token: Callable, detail: Callable, can_write, claim: Callable, world=None) -> None:
    with db() as conn:
        setup(conn)

    @app.get("/api/v1/shared/party/{token}/narration")
    def narration(token: str):
        """The session's narrations, one per style somebody has written: `styles` is a list of
        `{style, label, lines, overview, author, updated_at}` (empty when there is none yet), each line
        `{t, by, text}`, `aside` when it is about no moment in particular and, once it has been spoken, `audio`. `available` names every style that can be written.
        A part has only its own narration: one without lines plays the picture alone. `told` says what of the session
        is told, so the page can show it: `{part, styles}` each, `part` the part ("<start>-<end>", several joined by a
        comma) or null for the whole session, `styles` the labels."""
        with db() as conn:
            s = by_token(conn, token)
            return {"styles": told(conn, s), "available": [{"style": x["style"], "label": x["label"]} for x in styles(conn)],
                    "told": told_parts(conn, s)}

    @app.get("/api/v1/shared/party/{token}/narration/brief", response_class=PlainTextResponse)
    def narration_brief(token: str, style: str = "story", tz: float = Query(8, ge=-12, le=14)):
        """What to write the narration from: the style asked for (`story` 旁白, `cast` 播報, `hype` 熱血, or one
        the server's owner added) and how to write, the session moment by moment (boss fights, deaths and what
        caused them, level-ups, the journey), its totals, and the background kept about its places, bosses
        and quests. Plain text. Hand the lines back with PUT .../narration?style=."""
        with db() as conn:
            s = by_token(conn, token)
            text = brief_for(conn, s, detail(conn, s), style, world, tz)
        return PlainTextResponse(text, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})

    @app.put("/api/v1/shared/party/{token}/narration")
    def write_narration(token: str, body: Lines, style: str = "story", writer: Optional[str] = Depends(can_write)):
        """Keep the narration of a session in one style (replacing the one before in that style). Needs a
        token that may write for the session's character. Every `t` must lie within the session; lines
        are kept in order."""
        with db() as conn:
            style_of(conn, style)
            s = by_token(conn, token)
        claim(writer, s["character_id"])
        lines = checked(s, body.lines)
        with db() as conn:
            now = keep(conn, s, style, lines, body.overview, body.author)
        return {"style": style, "lines": len(lines), "updated_at": now}

    @app.delete("/api/v1/shared/party/{token}/narration")
    def drop_narration(token: str, style: str = "story", writer: Optional[str] = Depends(can_write)):
        """Remove a session's narration in one style."""
        with db() as conn:
            style_of(conn, style)
            s = by_token(conn, token)
        claim(writer, s["character_id"])
        with db() as conn:
            n = conn.execute("DELETE FROM group_narrations WHERE character_id=? AND group_id=? AND style=?",
                             (s["character_id"], s["group_id"], style)).rowcount
        return {"removed": bool(n)}
