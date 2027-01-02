"""The self-hosted platform (Mira, its working name): where the collaborator (another AI, or a person) works with the
server's knowledge, as Notion was, without Notion's limit of a few requests a second. Notion stays a one-way copy.

Where it goes: the workspace AH_MIRA_WORKSPACE on the platform at AH_MIRA_URL, with the server's own key AH_MIRA_KEY
(all three in /etc/adventure-hub/mira.env, never in the code). The same parts as in Notion (notion.SECTIONS), the
same tables with the same columns (notion.DBS), each column under a fixed key (KEY), so a column renamed on the
platform is still found.

What is the same as in Notion, done by notion.Sync's own code: who writes which column, a check read back and acted on
(against the version it was written on), what a note is filed under read back, a submission ticked 送出 taken in
as a draft, a row a collaborator added to the five tables taken in. What differs:
* What someone else did is told by the platform: each round reads, table by table, the rows changed since the last
  look (GET /tables/{id}/changes) with who changed them; a row changed only by this key is the server's own.
  The look moves on once the round is done, so a round that fails reads the same rows again.
* Rows go many at a time (POST /tables/{id}/records/batch): 背景知識, 遊戲內文字 and 居民卡 by their 伺服器ID, the
  platform's unique key there; the other tables, where a collaborator adds rows and leaves 伺服器ID empty, by the
  row's own ID on the platform, kept here (mira_sync), and 伺服器ID filled in by the server once it reads the row.
* A choice the platform does not have yet (a new place in 關於) is added to its column before a row uses it.
* 知識投稿's 關於 is words split by 「、」, which a collaborator may write without making choices.
* Kept apart from Notion's: the same tables, named mira_* (mira_sync, mira_rows, mira_state); lore_submissions is shared.

The first round moves what Notion holds that the server does not make itself: 工作單, 資料來源 and 知識投稿, from the
copy the server keeps of them (notion_rows), each with its Notion ID (舊 Notion ID).
"""
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends

from . import entities as _ent
from . import gametext as _gt
from . import lore as _lore
from . import names as _names
from . import notion as N
from . import dbconn
from . import residents as _res
from .notion import (CHECK_EMPTY, CHECK_PROPS, GAMETEXT_PROPS, GUIDE, RESIDENT_PROPS, SECTIONS, SHARED, SHARED_PROPS, TAIPEI,
                     _blank, _hash, bare, entity_columns, entity_specs, props)

EVERY = 2 * 60                 # seconds between two rounds: the platform is our own, on the LAN, with no limit to keep under; a round with nothing changed is a few seconds
FIRST = 90                     # seconds after the server starts
BATCH = 200                    # rows in one batch write

# every column's fixed key on the platform, by its name (the same in every table it is in)
KEY = {
    "標題": "title", "狀態": "status", "類型": "topic", "派給": "assignee", "發起者": "opened_by", "優先": "priority", "說明": "detail",
    "範圍": "scope", "結果": "result", "驗收備註": "review_note", "相關連結": "link", "名稱": "name", "網址": "url",
    "涵蓋內容": "covers", "永恆專屬": "forever_only", "授權": "license", "取得方式": "access", "可信度": "trust",
    "驗證說明": "verify_note", "驗證者": "verified_by", "內容": "text", "關於": "about", "種類": "kind", "日期": "on_date",
    "時代": "era", "誰會知道": "known_by", "永恆": "forever", "年份": "year_from", "結束年份": "year_to", "年份確定性": "year_sure",
    "資料來源": "sources_rel", "相關地區": "rel_region", "相關陣營": "rel_faction", "相關種族": "rel_race", "相關職業": "rel_class",
    "相關專業技能": "rel_profession", "遊戲ID": "game_id", "來源網址": "source_url", "來源說明": "source_note", "投稿者": "submitted_by",
    "送出": "send", "處理狀態": "handled", "伺服器筆記ID": "note_id", "處理說明": "handled_note", "英文名": "name_en", "出處": "origin",
    "伺服器ID": "server_id", "層級": "level", "上層": "parent", "陣營控制": "control", "等級範圍": "levels", "氣候地形": "terrain",
    "描述": "about_text", "別名": "aliases", "填寫者": "filled_by", "類別": "category", "家鄉地區": "home", "陣營": "faction",
    "家鄉": "homeland", "出生地": "start_zone", "可選職業": "classes", "可選種族": "races", "陣營限制": "faction_limit",
    "相關專業": "related", "來源": "sources", "寫的人": "written_by", "確認者": "confirmed_by", "查核紀錄": "check_log",
    "版本": "version", "更新時間": "updated", "確認時間": "confirmed_at", "分類狀態": "filed", "分類者": "filed_by",
    "查核結果": "check_result", "查核說明": "check_note", "建議改法": "check_fix", "查核依據": "check_basis", "查核者": "checker",
    "文字": "text", "說法": "how", "誰說的": "speaker", "NPC ID": "npc_id", "任務": "quest", "任務ID": "quest_id", "書名": "book",
    "頁": "page", "區域": "zone", "小地區": "subzone", "看到次數": "times", "第一次看到": "first_seen", "最後看到": "last_seen",
    "名字": "name", "城鎮": "town", "身分": "role", "等級": "level_n", "個性": "personality", "說話方式": "speech",
    "口頭禪": "phrases", "作息": "routine", "人際": "people", "心事": "worries", "會聊的話題": "topics", "給的任務": "quests",
    "建立時間": "created", "種族": "race", "職業": "class_name", "性別": "gender", "推想": "guesses", "人際關係": "relations",
}
SHORT = {"名稱", "名字", "英文名", "伺服器ID", "伺服器筆記ID", "遊戲ID", "寫的人", "確認者", "分類者", "查核者", "驗證者", "填寫者",
         "投稿者", "誰說的", "任務", "書名", "區域", "小地區", "日期", "別名", "等級範圍", "身分", "標題", "文字"}
TIMES = {"建立時間", "更新時間", "確認時間"}           # the server's own times: a date and a time
UNIQUE = {"lore", "gametext", "residents"}             # rows only the server adds: known by 伺服器ID
MOVED = ("sources", "tasks", "submissions")             # Notion's own, moved once

# 交辦與回報: the platform's own table (none in Notion), where the owner, Claude and a collaborator leave word for each
# other: an instruction or an answer to a report one way, a round's report the other. The server makes it and reads
# nothing in it: what is said there is for the people who read it.
MESSAGES = ("messages", "交辦與回報", "📨",
            "傳話用：站長和 Claude 給協作者的確認、指示、提醒，協作者每一輪跑完的報告。協作者每一輪開始前先讀「給＝協作者、"
            "狀態＝待讀」的列。要做的一件工作開工作單，這裡只傳話。")
MESSAGE_FIELDS = [
    {"name": "標題", "key": "title", "type": "text", "role": "title"},
    {"name": "給", "key": "to", "type": "select", "options": [{"name": n} for n in ("協作者", "站長", "Claude")]},
    {"name": "發起者", "key": "opened_by", "type": "select", "options": [{"name": n} for n in ("站長", "Claude", "協作者")]},
    {"name": "狀態", "key": "status", "type": "select", "role": "status",
     "options": [{"name": n} for n in ("待讀", "已收到", "已處理")]},
    {"name": "內容", "key": "detail", "type": "long_text"},
    {"name": "回覆", "key": "reply", "type": "long_text", "description": "收到的一方寫：理解了什麼、做了什麼、還有什麼問題"},
    {"name": "備註", "key": "notes", "type": "notes"},
]
MESSAGES_GUIDE = [
    "## 交辦與回報：每一輪先讀、跑完回報",
    "- 每一輪開始前，先讀「交辦與回報」裡「給＝協作者」而且「狀態＝待讀」的列，從舊到新。",
    "- 讀完一列就把狀態改成「已收到」，在「回覆」寫一兩句你理解的指示；照著做完再改「已處理」，回覆補上結果。",
    "- 指示和說明頁或工作單不一樣時，以較新的那一列為準；看不懂或做不到就在回覆說，不要猜。",
    "- 每一輪跑完，新增一列：給＝站長、發起者＝協作者、狀態＝待讀，「內容」寫這一輪的報告（查了幾列、各結果幾列、"
    "主要問題、全表現況、下一輪打算）。站長或 Claude 讀過會改「已收到」並回覆。",
    "- 要做的一件工作（例如查證一批譯名）還是開工作單；這裡只傳話，可以在內容寫工作單的標題。",
]

# 居民卡's race and class, on the platform only: the server fills a trainer's class; what a collaborator fills is read
# back and kept on the card (residents.set_kin), sent again only when the card's own value changed
RESIDENT_KIN = {"種族": N._sel(*_res.RACES), "職業": N._sel(*_res.CLASSES), "性別": N._sel(*_res.GENDERS)}
# and two written parts, on the platform only: what is guessed, kept apart; who it knows, one line each with its tie
RESIDENT_MORE = {"推想": {"rich_text": {}}, "人際關係": {"rich_text": {}}}
RESIDENT_WRITTEN = {"個性": "personality", "說話方式": "speech", "口頭禪": "phrases", "作息": "routine", "人際": "people",
                    "心事": "worries", "會聊的話題": "topics", "推想": "guesses", "人際關係": "relations"}
RESIDENT_GUIDE = [
    "## 居民卡的種族、職業和性別",
    "- 「種族」「職業」「性別」三欄可以填，伺服器會讀回去存在居民卡上，不算新版本，查核欄不會被清掉。",
    "- 訓練師的職業伺服器已經照身分填好；其他人請照遊戲裡看到的填（模型、任務文字、資料站）。不是戰鬥職業的一般商人、旅店老闆選「沒有職業」。",
    "- 查不到就留空，不要猜；選項裡沒有的種族選「其他」，在查核說明寫是什麼。性別看不出來選「不明」。",
    "",
    "## 居民卡：新增一張、改草稿",
    "- 新增：在居民卡新增一列，填「NPC ID」（遊戲裡的 ID，必填）和「個性」（必填），再填說話方式、口頭禪、作息、人際、心事、"
    "會聊的話題、推想、人際關係，城鎮、身分、種族、職業、性別有就填，「寫的人」寫你的名字。"
    "「伺服器ID」這張表不能空白：填 npc:<NPC ID>，例如 NPC ID 913 就填 npc:913（其他表新增時才留空）。",
    "- 伺服器讀到之後會照遊戲資料補上名字、英文名、陣營、等級、給的任務，伺服器ID 填錯的話會改成對的，這張卡就是一份草稿。"
    "名字一律用遊戲的，你填的名字會被換掉。",
    "- 收不下的時候（沒有 NPC ID、遊戲資料裡找不到、這個 NPC 已經有卡、沒寫個性、人際關係格式不對、城鎮不是地區表裡的名字），"
    "伺服器會在「查核紀錄」寫原因，改好之後伺服器會再讀一次。",
    "- 草稿（狀態＝草稿）可以直接改個性、說話方式、口頭禪、作息、人際、心事、會聊的話題、推想、人際關係、身分、城鎮："
    "改了就是新的一版，查核欄會清空，要重新查核。已確認的卡不能直接改，改了會被改回來，請照舊用查核欄的「建議改法」。",
    "- 口頭禪用「／」分開，會聊的話題用「、」分開。",
    "- 「推想」放遊戲裡看不出來、是你推想的部分（例如他私底下怎麼想），跟其他欄分開，居民說話時會知道這些是推想。"
    "其他欄只寫任務或遊戲內文字看得出來的。",
    "- 「人際關係」一行一個人，寫成「對象｜關係｜依據」，例如「法雷｜同事｜任務 quest:10」。"
    "關係選一個：" + "、".join(_res.TIES) + "。依據以" + "、".join(_res.BASES) + "開頭，後面可以寫是哪個任務或哪段文字。"
    "對象要用遊戲裡的譯名，跟「關於」一樣。舊的「人際」欄照舊可以寫一段說明。",
    "",
    "## 居民卡怎麼算通過",
    "- 伺服器會先自己檢查每一版，只查有標準答案的：有沒有連續 " + str(_res.SAME_RUN) + " 個字以上跟任務原文一樣；"
    "有沒有 $N 這類代號或「譯名未確認」「Wowhead」這類編輯用字；人際關係依據寫「任務」或「遊戲內文字」的，對象要是遊戲資料或居民卡裡的名字，"
    "寫了 quest:N 的話要是這個 NPC 或對象給的、收的任務（依據是「推想」的不查）；性別是「不明」的，個性、說話方式、作息、心事不要用「他」「她」。"
    "沒過的話原因寫在「查核紀錄」，卡留在草稿，改好就是新的一版。",
    "- 查核標「正確」時一定要寫「查核依據」（看了什麼：哪個任務、哪段遊戲內文字、哪個資料站）。沒寫依據或自動檢查沒過，就不算通過，查核紀錄會寫原因。",
    "- 通過的卡狀態是「已確認」。查核紀錄會寫是哪一版、誰查的、過了哪幾項檢查；之後回頭看得到當初為什麼通過。",
    "- 已確認的卡，只要有人在查核欄標「需要修改」或「有疑問」，就會改回草稿，可以直接在列上改。居民只用已確認的卡。",
    "- " + _res.GUESS_VOICE + "所以推想可以寫得生動一點，不用查證，但要放在「推想」欄。",
    "- 站長每週會抽 5 張已確認的卡看讀起來像不像這個人（工作單〈居民卡抽查〉），標了需要修改的就照上面改回草稿。",
]

# 譯名查證: the platform's own table of names not known yet (names.py). The server adds a row for each and says where
# it is used and what in the game looks like it; a collaborator answers 確認 with its source, or 改用 with the name to
# use. Read back each round before submissions are taken in, so a name confirmed lets its submission in the same round.
NAMES = ("names", "譯名查證", "🔤",
         "伺服器在遊戲資料、遊戲文字和世界的骨架裡都找不到的名字。協作者查證後把狀態改成「確認」（出處必填）或「改用」"
         "（填正確的名字）。投稿的「關於」有待查或要改用的名字時，伺服器不收，會在處理說明寫是哪些名字。")
NAME_FIELDS = [
    {"name": "名稱", "key": "name", "type": "text", "role": "title"},
    {"name": "狀態", "key": "status", "type": "select", "role": "status", "options": [{"name": n} for n in _names.STATES]},
    {"name": "改用", "key": "use", "type": "text", "description": "選「改用」時填遊戲裡正確的名字"},
    {"name": "出處", "key": "origin", "type": "long_text", "description": "選「確認」時必填：在哪裡看到這個名字（任務、NPC、資料站的哪一頁）"},
    {"name": "說明", "key": "note", "type": "long_text", "description": "協作者寫：這個名字是什麼、為什麼這樣判斷"},
    {"name": "用到的地方", "key": "uses", "type": "long_text", "description": "伺服器填的：哪些背景知識、投稿用了這個名字"},
    {"name": "遊戲資料裡相近的", "key": "near", "type": "text", "description": "伺服器填的：遊戲資料裡看起來像的名字，不一定對"},
    {"name": "伺服器說明", "key": "server_note", "type": "long_text", "description": "伺服器填的：答案沒有收下時寫原因"},
    {"name": "伺服器ID", "key": "server_id", "type": "text", "description": "伺服器填的，就是名稱本身"},
    {"name": "備註", "key": "notes", "type": "notes"},
]
NAMES_GUIDE = [
    "## 譯名查證：名字對不上遊戲資料時",
    "- 背景知識和投稿的「關於」裡，遊戲資料、遊戲文字、世界的骨架、居民卡都找不到的名字，伺服器會列在「譯名查證」，狀態是「待查」。",
    "- 內文出現的人名、地名、物品名都要列進「關於」（用「、」分開），伺服器才檢查得到。",
    "- 投稿的「關於」有待查或要改用的名字時，伺服器不收這則，「處理說明」會寫是哪些名字、遊戲資料裡相近的名字。",
    "- 查到了：狀態改「確認」，「出處」寫在哪裡看到（遊戲裡的任務或 NPC、資料站的哪一頁），沒寫出處不算數。",
    "- 名字錯了：狀態改「改用」，「改用」填遊戲裡正確的名字；用到它的背景知識列在「用到的地方」，請用查核欄提出改法。",
    "- 查不到：不要自己翻譯。內文改用職務稱呼（例如「幽暗城的藥劑師」），把名字從「關於」拿掉再送出；名單上的這一列留著「待查」就好。",
    "- 投稿被退回後，名字查證好或改好，把投稿的處理狀態改回「待處理」，伺服器下一輪會再收一次。",
]

# 遊戲任務: the game data's quests (world.db), on the platform only and read only, one row a quest: who gives it and who
# takes it back, the quests before and after, what it says (in Chinese where the game data has it, else in English),
# whether a player here has taken it and how many notes are about it — for a collaborator to find what to write and what
# ties the world's people together without waiting for someone to copy it out. The server writes it; what is changed
# there is overwritten the next time the quest's row changes.
QUESTS = ("quests", "遊戲任務", "📖",
          "遊戲資料裡的任務，一個任務一列：誰給、誰收、前後是哪個任務、任務說明和目標（有中文就是中文，沒有就是英文）、"
          "玩家有沒有接過、已經有幾則背景知識寫到它。這張表是唯讀的，伺服器是正本，在這裡改的會被蓋掉。引用時寫 quest:任務ID。")
QUEST_FIELDS = [
    {"name": "名稱", "key": "name", "type": "text", "role": "title"},
    {"name": "英文名", "key": "name_en", "type": "text"},
    {"name": "任務ID", "key": "quest_id", "type": "number", "precision": 0},
    {"name": "陣營", "key": "faction", "type": "select", "options": [{"name": n} for n in ("聯盟", "部落", "共用")]},
    {"name": "等級", "key": "level_n", "type": "number", "precision": 0},
    {"name": "區域", "key": "zone", "type": "text"},
    {"name": "給任務的", "key": "starters", "type": "long_text", "description": "名字（NPC ID，頭銜）；物件給的寫「物件」"},
    {"name": "收任務的", "key": "finishers", "type": "long_text", "description": "名字（NPC ID，頭銜）"},
    {"name": "前一個任務", "key": "prev", "type": "text"},
    {"name": "下一個任務", "key": "next", "type": "text"},
    {"name": "任務說明", "key": "description", "type": "long_text"},
    {"name": "任務目標", "key": "objectives", "type": "long_text"},
    {"name": "文字", "key": "lang", "type": "select", "options": [{"name": n} for n in ("中文", "只有英文", "沒有")]},
    {"name": "玩家接過", "key": "accepted", "type": "checkbox", "description": "這個伺服器的玩家接過這個任務"},
    {"name": "背景知識", "key": "lore_count", "type": "number", "precision": 0,
     "description": "寫到這個任務的背景知識有幾則（遊戲ID 有 quest:任務ID，或「關於」有任務名稱）"},
    {"name": "伺服器ID", "key": "server_id", "type": "text", "description": "quest:任務ID"},
    {"name": "備註", "key": "notes", "type": "notes"},
]
QUEST_ROUND = 1000             # 遊戲任務 rows sent, at most, in one round (the first fill takes a few rounds)
ALLIANCE, HORDE = 1 | 4 | 8 | 64, 2 | 16 | 32 | 128      # the races' bits (人類、矮人、夜精靈、地精 / 獸人、不死族、牛頭人、食人妖)
QUESTS_GUIDE = [
    "## 遊戲任務：任務原文和誰給誰收",
    "- 「世界知識 → 遊戲任務」是遊戲資料裡的任務，一個任務一列，唯讀。寫任務傳聞或居民卡時，可以在這裡找任務說明、"
    "誰給任務（給任務的）、誰收任務（收任務的）、前後任務。",
    "- 「陣營」看的是能接的種族：聯盟、部落，兩邊都能接或沒寫的是「共用」。「文字」是「只有英文」的，遊戲資料沒有中文內文，"
    "人名地名請照「給任務的」「區域」這些中文欄位寫，欄位也沒中文的就用職務稱呼，不要自己翻譯。",
    "- 「背景知識」是 0 的就是還沒人寫過；「玩家接過」打勾的是這裡的玩家真的接過的任務。",
    "- 居民卡的「人際關係」可以用這裡當依據：同一個任務一個人給、另一個人收，或任務說明提到另一個人，依據寫「任務 quest:任務ID」。",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS mira_sync (
    kind TEXT NOT NULL, local_id TEXT NOT NULL, notion_id TEXT NOT NULL, props_hash TEXT, body_hash TEXT,
    synced_at TEXT NOT NULL, check_hash TEXT, check_version INTEGER, shared TEXT, PRIMARY KEY (kind, local_id));
"""


def dashed(nid: str) -> str:
    b = bare(nid)
    return f"{b[:8]}-{b[8:12]}-{b[12:16]}-{b[16:20]}-{b[20:]}" if len(b) == 32 else nid


def split_about(text: Any) -> List[str]:
    """關於 as a collaborator writes it on the platform (「、」 between, or a comma), as a list."""
    if isinstance(text, list):
        return [x for x in text if x]
    return [x.strip() for x in re.split(r"[、,，;；\n]", text or "") if x.strip()]


def _list(raw: Any) -> set:
    """A JSON list kept as text (a note's 關於, its game IDs), as a set of strings; nothing where it is not one."""
    try:
        got = json.loads(raw or "[]") if isinstance(raw, str) else raw
    except ValueError:
        return set()
    return {str(x) for x in got if x} if isinstance(got, list) else set()


def _ids(raw: Any) -> List[int]:
    """The quest IDs in an NPC's or object's quest_starts / quest_ends (a JSON list)."""
    try:
        got = json.loads(raw or "[]") if isinstance(raw, str) else raw
    except ValueError:
        return []
    return [int(x) for x in got if isinstance(x, int) or (isinstance(x, str) and x.isdigit())] if isinstance(got, list) else []


def _cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def _quest_text(raw: Any) -> Dict[str, str]:
    """A quest's text as the game data keeps it ({description, objectives}, as JSON text or not) as two plain texts,
    the game's line breaks ($B) made line breaks."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {"description": raw}
    if not isinstance(raw, dict):
        return {}

    def plain(t: Any) -> str:
        if isinstance(t, list):
            t = "\n".join(str(x) for x in t if x)
        return re.sub(r"\n{3,}", "\n\n", re.sub(r"\$[Bb]", "\n", t if isinstance(t, str) else "")).strip()
    return {"description": plain(raw.get("description")), "objectives": plain(raw.get("objectives"))}


def columns(key: str) -> Dict[str, dict]:
    """A table's columns as notion.DBS has them (Notion's specs), without the times the platform keeps itself."""
    cols = next(d[5] for d in N.DBS if d[0] == key)
    cols = {c: s for c, s in cols.items() if next(iter(s)) not in ("created_time", "last_edited_time")}
    if key == "submissions":
        cols = {**cols, "關於": {"rich_text": {}}}
    if key == "residents":                              # the platform's only: who the NPC is, filled by either side
        cols = {**cols, **RESIDENT_KIN, **RESIDENT_MORE}
    return cols


def field_of(name: str, spec: dict) -> dict:
    """A column as the platform makes it."""
    t = next(iter(spec))
    f: Dict[str, Any] = {"name": name, "key": KEY[name]}
    if t == "title":
        f.update(type="text", role="title")
    elif t == "rich_text":
        f["type"] = "text" if name in SHORT else "long_text"
    elif t == "number":
        f.update(type="number", precision=0)
    elif t in ("select", "multi_select"):
        f["type"] = t
        f["options"] = [{"name": o["name"]} for o in ((spec[t] or {}).get("options") or [])]
    elif t == "date":
        f["type"] = "datetime" if name in TIMES else "date"
    else:
        f["type"] = t                                    # url, checkbox
    if name == "狀態" and t == "select":
        f["role"] = "status"
    return f


def md(blocks: List[dict]) -> str:
    """Notion's blocks (notion._para, _heading, _bullet) as Markdown."""
    out = []
    for b in blocks:
        t = b.get("type")
        text = ""
        for r in (b.get(t) or {}).get("rich_text") or []:
            s, link = r["text"]["content"], (r["text"].get("link") or {}).get("url")
            text += f"[{s}]({link})" if link else s
        out.append({"heading_2": "## ", "bulleted_list_item": "- "}.get(t, "") + text)
    return "\n\n".join(out)


def guide_md() -> str:
    """給協作者的說明, as notion.GUIDE says it, said for this platform."""
    words = [("只在 Notion 裡填資料；伺服器每 30 分鐘來讀一次", "只在這個平台上填資料；伺服器每 2 分鐘來讀一次"),
             ("或用 Notion 的搜尋找一段字", "或用搜尋找一段字"), ("可以填好幾個。", "可以填好幾個，用「、」分開，例如：閃金鎮、旅店老闆法雷。"),
             ("Notion", "這個平台")]
    lines = ["> 用 API 金鑰的協作者：先帶著自己的金鑰讀 `GET /api/v1/guide`，再讀每張表的 `GET /tables/{表ID}/guide`。"
             "新增一列時「伺服器ID」請留空，伺服器讀到之後會補上（居民卡例外，填 npc:<NPC ID>）。", ""]
    for kind, text in GUIDE:
        for a, b in words:
            text = text.replace(a, b)
        lines += [{"h": f"## {text}", "b": f"- {text}"}.get(kind, text), ""]
    for text in MESSAGES_GUIDE + RESIDENT_GUIDE + NAMES_GUIDE + QUESTS_GUIDE:
        lines += [text, ""]
    return "\n".join(lines).strip() + "\n"


class MiraError(Exception):
    def __init__(self, status: int, code: str = "", message: str = ""):
        super().__init__(f"{status} {code}: {message}".strip())
        self.status, self.code, self.message = status, code, message


def settings() -> Tuple[str, str, str]:
    return (os.environ.get("AH_MIRA_URL", "").strip().rstrip("/"), os.environ.get("AH_MIRA_KEY", "").strip(),
            os.environ.get("AH_MIRA_WORKSPACE", "").strip())


class Client:
    """The platform's API with the server's key: JSON in and out, a 503 (nothing was kept) tried again a little later."""

    def __init__(self, base: str, key: str, sleep: Callable = time.sleep):
        self.base, self.key, self.sleep = base, key, sleep

    def __call__(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        for tries in range(3):
            req = urllib.request.Request(self.base + path, method=method,
                                         data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                                         headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    data = r.read()
                    return json.loads(data) if data else {}
            except urllib.error.HTTPError as e:
                try:
                    err = (json.loads(e.read() or b"{}") or {}).get("error") or {}
                except ValueError:
                    err = {}
                if e.code == 503 and tries < 2:
                    self.sleep(10)
                    continue
                raise MiraError(e.code, err.get("code", ""), err.get("message", ""))
            except (urllib.error.URLError, TimeoutError) as e:
                if tries < 2:
                    self.sleep(10)
                    continue
                raise MiraError(0, "network", type(e).__name__)
        raise MiraError(0, "network", "gave up")


class _Conn:
    """A connection whose SQL names Notion's own tables as this platform's (notion_sync → mira_sync, …)."""
    NAMES = re.compile(r"\bnotion_(sync|rows|state)\b")

    def __init__(self, conn):
        self._c = conn

    def execute(self, sql, *a):
        return self._c.execute(self.NAMES.sub(r"mira_\1", sql), *a)

    def executescript(self, sql):
        return self._c.executescript(self.NAMES.sub(r"mira_\1", sql))

    def table_name(self, table):
        return self.NAMES.sub(r"mira_\1", table)

    def __getattr__(self, name):
        return getattr(self._c, name)


class MiraSync(N.Sync):
    VIA = "mira"

    def __init__(self, db: Callable, api: Callable, ws: str, kept=None, ents=None, people=None):
        self.raw_db = db

        @contextmanager
        def mine():
            with db() as conn:
                yield _Conn(conn)
        with db() as conn:
            conn.executescript(SCHEMA)
        super().__init__(mine, api, ws, kept, ents, people)
        self.ws = ws
        self.fields: Dict[str, Dict[str, dict]] = {}      # table key -> field key -> the field as the platform has it
        self.ids: Dict[str, str] = {}
        self.cursors: Dict[str, str] = {}                 # where each table's look ends, kept once the round is done
        self.names = _names.Names((ents or {}).get("world"))

    def me(self) -> str:
        return "me"

    # ------------------------------------------------------------------ the platform's parts
    def structure(self) -> Dict[str, str]:
        tree = self.api("GET", f"/workspaces/{self.ws}/tree")

        def walk(pages):
            for p in pages:
                yield p
                yield from walk(p.get("children") or [])
        pages = list(walk(tree.get("pages") or []))
        by_id = {p["id"]: p for p in pages}
        ids: Dict[str, str] = {}

        def page(key, title, icon, content, parent=None):
            was = self.get(f"page:{key}")
            if was and was in by_id:
                return was
            hit = next((p["id"] for p in pages if p.get("title") == title and (parent is None or p.get("parent_id") in (parent, None))), None)
            if not hit:
                body = {"title": title, "icon": icon, "content": content}
                if parent:
                    body["parent_id"] = parent
                hit = self.api("POST", f"/workspaces/{self.ws}/pages", body)["id"]
                if key == "status":
                    self.put("status_hash", "")
            self.put(f"page:{key}", hit)
            return hit
        for key, title, icon, intro in SECTIONS:
            ids[key] = page(key, title, icon, "\n\n".join(intro or []))
        ids["guide"] = page("guide", "給協作者的說明", "📘", "", ids["collab"])
        text = guide_md()
        if self.get("guide_hash") != _hash(text):
            p = self.api("GET", f"/pages/{ids['guide']}")
            self.api("PATCH", f"/pages/{ids['guide']}", {"version": p["version"], "content": text})
            self.put("guide_hash", _hash(text))
        tables = {t.get("key"): t["id"] for t in tree.get("tables") or []}
        for key, parent, title, icon, about, cols, _ in N.DBS:
            if key not in tables:
                own = [field_of(c, s) for c, s in columns(key).items() if "relation" not in s]
                keys = {f["key"] for f in own}
                if "server_id" not in keys:
                    own.append({"name": "伺服器ID", "key": "server_id", "type": "text",
                                "description": "伺服器填的，新增列時請留空；伺服器讀到這一列後會補上"})
                own += [{"name": "舊 Notion ID", "key": "notion_id", "type": "text", "hidden": True,
                         "description": "搬家用：這一列在 Notion 的頁面 ID"},
                        {"name": "備註", "key": "notes", "type": "notes"}]
                about = about if isinstance(about, str) else "".join(about or [])
                tables[key] = self.api("POST", f"/workspaces/{self.ws}/tables", {
                    "name": title, "key": key, "description": about[:1000], "page_id": ids[parent], "fields": own,
                    "unique_fields": ["server_id"] if key in UNIQUE else []})["id"]
            ids[key] = tables[key]
        key, title, icon, about = MESSAGES
        if key not in tables:
            tables[key] = self.api("POST", f"/workspaces/{self.ws}/tables", {
                "name": title, "key": key, "description": about, "page_id": ids["collab"], "fields": MESSAGE_FIELDS,
                "unique_fields": []})["id"]
        ids[key] = tables[key]
        have = {f["key"] for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
        for f in MESSAGE_FIELDS:                       # a column taken away put back
            if f["key"] not in have:
                self.api("POST", f"/tables/{ids[key]}/fields", f)
        if "rel_task" not in have:
            self.api("POST", f"/tables/{ids[key]}/fields", {"name": "相關工作單", "key": "rel_task", "type": "relation",
                                                            "target_table_id": ids["tasks"]})
        key, title, icon, about = NAMES
        if key not in tables:
            tables[key] = self.api("POST", f"/workspaces/{self.ws}/tables", {
                "name": title, "key": key, "description": about, "page_id": ids["collab"], "fields": NAME_FIELDS,
                "unique_fields": ["server_id"]})["id"]
        ids[key] = tables[key]
        have = {f["key"]: f for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
        for f in NAME_FIELDS:                          # a column taken away put back
            if f["key"] not in have:
                self.api("POST", f"/tables/{ids[key]}/fields", f)
                have = {f["key"]: f for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
        self.fields[key] = have
        key, title, icon, about = QUESTS
        if key not in tables:
            tables[key] = self.api("POST", f"/workspaces/{self.ws}/tables", {
                "name": title, "key": key, "description": about, "page_id": ids["world"], "fields": QUEST_FIELDS,
                "unique_fields": ["server_id"]})["id"]
        ids[key] = tables[key]
        have = {f["key"]: f for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
        for f in QUEST_FIELDS:                         # a column taken away put back
            if f["key"] not in have:
                self.api("POST", f"/tables/{ids[key]}/fields", f)
                have = {f["key"]: f for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
        self.fields[key] = have
        for key, *_ in N.DBS:                          # the links, once every table is there; a column taken away put back
            have = {f["key"]: f for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
            for c, s in columns(key).items():
                if KEY[c] in have:
                    continue
                f = ({"name": c, "key": KEY[c], "type": "relation", "target_table_id": ids[s["relation"]]}
                     if "relation" in s else field_of(c, s))
                self.api("POST", f"/tables/{ids[key]}/fields", f)
                have = {f["key"]: f for f in self.api("GET", f"/tables/{ids[key]}").get("fields") or []}
            self.fields[key] = have
        self.ids = ids
        return ids

    def options(self, key: str, values: Dict[str, Any]) -> None:
        """Choices a row is about to use, added to their column where it has none by that name yet."""
        for name, v in values.items():
            f = self.fields.get(key, {}).get(KEY.get(name, ""))
            if not f or f["type"] not in ("select", "multi_select") or v in (None, "", []):
                continue
            have = {o["name"] for o in f.get("options") or []}
            for x in ([v] if isinstance(v, str) else v):
                if x and x not in have:
                    o = self.api("POST", f"/fields/{f['id']}/options", {"name": x})
                    f.setdefault("options", []).append({"name": x, "key": o.get("key"), "id": o.get("id")})
                    have.add(x)

    def to_fields(self, key: str, values: Dict[str, Any]) -> Dict[str, Any]:
        """Plain values by column name (as notion.Sync makes them) as the platform's fields by key."""
        cols = columns(key)
        out = {}
        for name, v in values.items():
            if name not in cols:
                continue
            t = next(iter(cols[name]))
            if t == "relation":
                v = [dashed(x) for x in (v or [])]
            elif t == "multi_select":
                v = list(dict.fromkeys(x for x in (v or []) if x))
            elif key == "submissions" and name == "關於":
                v = "、".join(v) if isinstance(v, list) else v
            elif t == "checkbox":
                v = bool(v)
            elif t == "date":
                v = (v or None) if name in TIMES else ((v or "")[:10] or None)
            elif t == "number":
                v = None if v in (None, "") else v
            elif v == "":
                v = None
            out[KEY[name]] = v
        return out

    def from_record(self, key: str, rec: dict) -> Dict[str, Any]:
        """A row as the platform gives it, as plain values by column name."""
        cols = columns(key)
        f = rec.get("fields") or {}
        out = {}
        for name, spec in cols.items():
            t, k = next(iter(spec)), KEY[name]
            if k not in f:
                continue
            v = f[k]
            if t in ("select", "multi_select"):
                opts = {o.get("key"): o["name"] for o in (self.fields.get(key, {}).get(k) or {}).get("options") or []}
                v = [opts.get(x, x) for x in (v or [])] if t == "multi_select" else (opts.get(v, v) if v else "")
            elif t == "relation":
                v = [bare(x["id"] if isinstance(x, dict) else x) for x in (v or [])]
            elif t == "number" and isinstance(v, str):
                try:
                    v = int(v) if re.fullmatch(r"-?\d+", v) else float(v)
                except ValueError:
                    v = None
            elif t == "checkbox":
                v = bool(v)
            elif key == "submissions" and name == "關於":
                v = split_about(v)
            elif t in ("title", "rich_text"):
                v = v or ""
            out[name] = v
        return out

    def row(self, key: str, rec: dict, others: bool) -> dict:
        """A row as notion.Sync reads one: Notion's form, its last editor this key ("me") or someone else."""
        cols = columns(key)
        if key == "submissions":
            cols = {**cols, "關於": {"multi_select": {}}}
        v = self.from_record(key, rec)
        return {"id": bare(rec["id"]), "properties": props(cols, v), "last_edited_time": rec.get("updated_at"),
                "last_edited_by": {"id": "other" if others else "me"}, "record": rec}

    def records(self, tid: str) -> List[dict]:
        out, cursor = [], None
        while True:
            r = self.api("GET", f"/tables/{tid}/records?limit=1000&include_total=false" + (f"&cursor={cursor}" if cursor else ""))
            out += r.get("items") or []
            cursor = r.get("next_cursor")
            if not cursor:
                return out

    def read(self, key: str, tid: str) -> List[dict]:
        """The rows changed since the last look (every row the first time), each with whether someone else changed it."""
        got = self.changed(key, tid)
        return self.kept_rows(key, got)

    def changed(self, key: str, tid: str) -> Dict[str, Tuple[dict, bool]]:
        """The records changed since the last look (every one the first time), each with whether someone else changed it;
        where the look ends is kept once the round is done."""
        cur = self.get(f"cursor:{key}")
        got: Dict[str, Tuple[dict, bool]] = {}
        if not cur:
            start = self.api("GET", f"/tables/{tid}/changes").get("next_cursor")
            for rec in self.records(tid):
                got[rec["id"]] = (rec, False)
            self.cursors[key] = start
        else:
            while True:
                r = self.api("GET", f"/tables/{tid}/changes?cursor={cur}&limit=500")
                for it in r.get("items") or []:
                    rec = it.get("record")
                    others = any(not w.get("me") for w in it.get("changed_by") or [])
                    if not rec or rec.get("deleted_at"):
                        got.pop(it.get("record_id"), None)
                        continue
                    was = got.get(rec["id"])
                    got[rec["id"]] = (rec, others or bool(was and was[1]))
                cur = r.get("next_cursor") or cur
                if not r.get("has_more"):
                    break
            self.cursors[key] = cur
        return got

    def kept_rows(self, key: str, got: Dict[str, Tuple[dict, bool]]) -> List[dict]:
        rows = [self.row(key, rec, others) for rec, others in got.values()]
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            for r in rows:
                if key == "sources":
                    self.renamed(conn, r["id"], N.row_values(r).get("名稱") or "")
                if key in MOVED:
                    conn.execute(dbconn.upsert("notion_rows", ("db", "notion_id", "data", "edited_at", "read_at"), ("db", "notion_id")),
                                 (key, r["id"], json.dumps(N.row_values(r), ensure_ascii=False), r["last_edited_time"], stamp))
        if key in MOVED:                                # a row a collaborator added: its 伺服器ID filled in
            for r in rows:
                if not (r["record"].get("fields") or {}).get("server_id"):
                    try:
                        self.patch(key, r["id"], {"server_id": r["id"]})
                    except MiraError:
                        pass
        return rows

    def patch(self, key: str, nid: str, fields: Dict[str, Any]) -> dict:
        """One row's fields changed, on the version it is at now (read again once if someone changed it meanwhile)."""
        for tries in range(2):
            rec = self.api("GET", f"/records/{dashed(nid)}")
            if rec.get("deleted_at"):
                raise MiraError(404, "trashed", "")
            try:
                return self.api("PATCH", f"/records/{dashed(nid)}", {"version": rec["version"], "fields": fields})
            except MiraError as e:
                if e.status != 409 or tries:
                    raise
        return {}

    def batch(self, key: str, rows: List[Tuple[Dict[str, Any], Optional[str]]]) -> List[dict]:
        """Rows written many at a time: by 伺服器ID where it is the table's key (a row there changed, else made), else made.
        Each answer in order: {status, id} or {status: failed, error}."""
        out = []
        for i in range(0, len(rows), BATCH):
            part = rows[i:i + BATCH]
            body = {"on_conflict": "update", "records": [{"fields": f, **({"content": c} if c is not None else {})} for f, c in part]}
            out += self.api("POST", f"/tables/{self.ids[key]}/records/batch", body).get("results") or []
        return out

    def told(self, nid: str, v: dict, said: dict) -> None:
        try:
            self.patch("submissions", nid, self.to_fields("submissions", said))
        except MiraError as x:
            if x.status != 404:
                raise
            said = {**said, "刪除": True}
        with self.db() as conn:
            conn.execute("UPDATE notion_rows SET data=? WHERE db='submissions' AND notion_id=?",
                         (json.dumps({**v, **said}, ensure_ascii=False), nid))

    def repair_ids(self) -> List[str]:
        return []                                       # a mend of Notion's past, nothing of this platform's

    def repair_notes(self, report: dict) -> None:
        return None

    # ------------------------------------------------------------------ what Notion held, moved once
    def move(self, report: dict, keys: Tuple[str, ...]) -> None:
        """工作單, 資料來源 and 知識投稿 from the copy kept of Notion's rows, once each, with its Notion ID; a submission's
        draft (lore_submissions) kept under its new ID too, so it is never taken in twice. 知識投稿 after the five tables
        are here, so its links reach their rows."""
        keys = tuple(k for k in keys if self.get(f"moved:{k}") != "1")
        if not keys:
            return
        with self.db() as conn:
            kept = {k: [dict(r) for r in self.raw_rows(conn, k)] for k in keys}
        links = {r["notion_id"]: r["local_id"] for r in self.raw_db_rows("SELECT notion_id, local_id FROM notion_sync WHERE kind='entity'")}
        # a Notion row's ID -> its row here: 資料來源 as moved before
        mapped: Dict[str, str] = {bare(r["fields"]["notion_id"]): bare(r["id"]) for r in self.records(self.ids["sources"])
                                  if (r.get("fields") or {}).get("notion_id")}
        for key in keys:
            ctx = self.context()
            todo = []
            for r in kept[key]:
                v = json.loads(r["data"])
                for col, spec in columns(key).items():
                    if "relation" in spec and v.get(col):   # links to Notion rows: to the same rows here
                        target = spec["relation"]
                        v[col] = [mapped[x] if target == "sources" else ctx["out"].get(target, {}).get(links.get(x, ""))
                                  for x in v[col] if (mapped.get(x) if target == "sources" else links.get(x))]
                        v[col] = [x for x in v[col] if x]
                if key == "submissions" and isinstance(v.get("時代"), str) and v["時代"].startswith("永恆第一年"):
                    v["時代"] = "永恆第一年"                  # Notion had made 「永恆第一年（25年）」 of a word written so
                for col in ("時代", "類型", "誰會知道", "永恆", "年份確定性"):
                    choices = {o["name"] for o in (SHARED_PROPS.get(col, {}).get("select") or {}).get("options") or []}
                    if key == "submissions" and v.get(col) and choices and v[col] not in choices:
                        v[col] = None                     # not a choice of the list: left for the collaborator to choose
                fields = self.to_fields(key, v)
                fields.update(server_id=r["notion_id"], notion_id=r["notion_id"])
                self.options(key, {c: x for c, x in v.items() if c in columns(key)})
                todo.append((r["notion_id"], fields))
            res = self.batch(key, [(f, None) for _, f in todo])
            with self.db() as conn:
                for (nid, _), got in zip(todo, res):
                    if not got.get("id"):
                        report["errors"].append(f"搬移 {key} {nid}：{got.get('error') or got.get('status')}")
                        continue
                    new = bare(got["id"])
                    mapped[nid] = new
                    if key == "submissions":
                        conn._c.execute("INSERT INTO lore_submissions SELECT ?, note_id, data, taken_at FROM lore_submissions "
                                        "WHERE notion_id=? ON CONFLICT DO NOTHING", (new, nid))
                    report["moved"] = report.get("moved", 0) + 1
            self.put(f"moved:{key}", "1")

    def raw_rows(self, conn, key):
        """Notion's own copy of a table's rows (notion_rows itself, not this platform's); none where Notion never was."""
        if not dbconn.has_table(conn._c, "notion_rows"):
            return []
        return conn._c.execute("SELECT notion_id, data, edited_at FROM notion_rows WHERE db=? ORDER BY edited_at, notion_id", (key,)).fetchall()

    def raw_db_rows(self, sql, *a):
        with self.raw_db() as conn:
            if not dbconn.has_table(conn, "notion_sync"):
                return []
            return [dict(r) for r in conn.execute(sql, *a)]

    # ------------------------------------------------------------------ the five tables
    def sync_entities(self, ids: Dict[str, str], report: dict) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for _ in range(2):                              # twice: a link to a row made in the first goes in the second
            ctx = self.context()
            races = _ent.races_of(ctx["entities"])
            with self.db() as conn:
                kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='entity'")}
            new: Dict[str, List[Tuple[dict, str, dict, dict]]] = {}
            for e in ctx["entities"]:
                mine, shared = self.entity_values(e, ctx, races)
                ph = _hash(mine)
                was = kept.get(e["id"])
                try:
                    if was:
                        sent = json.loads(was.get("shared") or "{}")
                        specs = entity_specs(e["kind"], e["origin"])
                        moved = {c: x for c, x in shared.items() if sent.get(c, _blank(specs[c][1])) != x}
                        if was["props_hash"] == ph and not moved:
                            continue
                        values = {**mine, **moved}
                        self.options(e["kind"], values)
                        try:
                            self.patch(e["kind"], was["notion_id"], self.to_fields(e["kind"], values))
                            self.save_entity(e["id"], was["notion_id"], ph, shared, stamp, ctx)
                            report["entities_updated"] += 1
                            continue
                        except MiraError as x:
                            if x.status != 404:
                                raise
                    values = {**mine, **shared}
                    self.options(e["kind"], values)
                    new.setdefault(e["kind"], []).append((e, ph, shared, self.to_fields(e["kind"], values)))
                except MiraError as x:
                    report["errors"].append(f"{e['name']}：{x}")
            for kind, rows in new.items():
                try:
                    res = self.batch(kind, [(f, None) for *_, f in rows])
                except MiraError as x:
                    report["errors"].append(f"{N._ent.NAMES.get(kind, kind)}：{x}")
                    continue
                for (e, ph, shared, _), got in zip(rows, res):
                    if got.get("id"):
                        self.save_entity(e["id"], got["id"], ph, shared, stamp, ctx)
                        report["entities_created"] += 1
                    else:
                        report["errors"].append(f"{e['name']}：{got.get('error') or got.get('status')}")
        with self.db() as conn:
            report["entities"] = {k: conn.execute("SELECT COUNT(*) FROM entities WHERE kind=?", (k,)).fetchone()[0] for k in _ent.NAMES}
            report["entities"]["added"] = conn.execute("SELECT COUNT(*) FROM entities WHERE origin='notion'").fetchone()[0]

    def save_entity(self, eid, nid, ph, shared, stamp, ctx) -> None:
        with self.db() as conn:
            conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at", "shared"), ("kind", "local_id"), values="'entity',?,?,?,'',?,?", clear=("check_hash", "check_version")), (eid, bare(nid), ph, stamp, json.dumps(shared, ensure_ascii=False)))
        ctx["out"][_ent.kind_of(eid)][eid] = bare(nid)
        ctx["back"][_ent.kind_of(eid)][bare(nid)] = eid

    # ------------------------------------------------------------------ 背景知識
    def last_check(self, n: dict) -> Dict[str, str]:
        """The check columns as a row new here starts with: the last check of the note's version, if it has one (what the
        checker sees they did), else empty."""
        with self.db() as conn:
            c = conn.execute("SELECT * FROM lore_checks WHERE note_id=? AND note_version=? ORDER BY id DESC LIMIT 1",
                             (n["id"], n["version"])).fetchone()
        if not c:
            return dict(CHECK_EMPTY)
        return {"查核結果": c["result"], "查核說明": c["note"] or "", "建議改法": c["suggestion"] or "", "查核依據": c["basis"] or "",
                "查核者": c["checker"] or ""}

    def owner_check(self, n: dict) -> Optional[Dict[str, str]]:
        """The check columns for the owner's check of the note's version, when the last check of that version is theirs."""
        with self.db() as conn:
            c = conn.execute("SELECT * FROM lore_checks WHERE note_id=? AND note_version=? ORDER BY id DESC LIMIT 1",
                             (n["id"], n["version"])).fetchone()
        if not c or (c["via"] or "") != "owner":
            return None
        return {"查核結果": c["result"], "查核說明": c["note"] or "", "建議改法": c["suggestion"] or "", "查核依據": c["basis"] or "",
                "查核者": c["checker"] or ""}

    def sync_lore(self, dbid: str, report: dict) -> None:
        with self.db() as conn:
            notes = [dict(r) for r in conn.execute("SELECT * FROM lore_notes ORDER BY created_at")]
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='lore'")}
        ctx = self.context()
        self.guess_sources(notes, ctx)
        self.guess_refs(notes, ctx)
        ctx = self.context()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        todo = []                                       # (note ID, fields, content, saved as)
        for n in notes:
            values, shared, body = self.lore_values(n, ctx), self.shared_values(n, ctx), md(self.lore_body(n, ctx["pages"]))
            ph, bh = _hash(values), _hash(body)
            was = kept.pop(n["id"], None)
            if not was:
                check = self.last_check(n)
                sent = {**values, **shared, **check}
                done = (_hash(check), n["version"] if check["查核結果"] != "未查核" else None)
                todo.append((n["id"], sent, body, (ph, bh, done, shared), "created"))
                continue
            stale = was["check_version"] is not None and n["version"] > was["check_version"]
            sent_shared = json.loads(was["shared"]) if was.get("shared") else {}
            moved = {c: x for c, x in shared.items() if sent_shared.get(c, N._norm(c, None)) != x}
            # the owner's word on the version as it is (lore.check via='owner') goes into the check columns, so the
            # checker sees it there and not the check it answered; a checker's own check is theirs and stays as they left it
            owner = None if stale else self.owner_check(n)
            if owner is not None and _hash(owner) == was["check_hash"]:
                owner = None
            if was["props_hash"] == ph and was["body_hash"] == bh and not stale and not moved and owner is None:
                continue
            fields = {**values, **moved, **(CHECK_EMPTY if stale else owner or {})}
            done = (_hash(CHECK_EMPTY), None) if stale else (_hash(owner), n["version"]) if owner else ("keep",)
            todo.append((n["id"], fields, body if was["body_hash"] != bh else None, (ph, bh, done, {**sent_shared, **moved}), "updated"))
            report["checks_reset"] += int(stale)
        for local, was in kept.items():                 # removed on the server: kept here, marked so
            if was["props_hash"] != "removed":
                todo.append((local, {"伺服器ID": local, "狀態": "已移除"}, None, ("removed", "removed", ("keep",), None), "removed"))
        for n_id, values, *_ in todo:
            self.options("lore", values)
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            try:
                res = self.batch("lore", [(self.to_fields("lore", v), c) for _, v, c, _, _ in part])
            except MiraError as x:
                report["errors"].append(f"背景知識：{x}")
                continue
            with self.db() as conn:
                for (local, _, _, (ph, bh, done, shared), what), got in zip(part, res):
                    if not got.get("id"):
                        report["errors"].append(f"{local}：{got.get('error') or got.get('status')}")
                        continue
                    conn.execute("INSERT INTO notion_sync (kind, local_id, notion_id, props_hash, body_hash, synced_at) VALUES ('lore',?,?,?,?,?) "
                                 "ON CONFLICT(kind, local_id) DO UPDATE SET notion_id=excluded.notion_id, props_hash=excluded.props_hash, "
                                 "body_hash=excluded.body_hash, synced_at=excluded.synced_at", (local, bare(got["id"]), ph, bh, now))
                    if shared is not None:
                        conn.execute("UPDATE notion_sync SET shared=? WHERE kind='lore' AND local_id=?", (json.dumps(shared, ensure_ascii=False), local))
                    if done != ("keep",):
                        conn.execute("UPDATE notion_sync SET check_hash=?, check_version=? WHERE kind='lore' AND local_id=?", (*done, local))
                    report[what] += 1
        with self.db() as conn:
            rows = conn.execute("SELECT props_hash FROM notion_sync WHERE kind='lore'").fetchall()
        report["lore"] = {"total": len(rows), "removed": sum(r["props_hash"] == "removed" for r in rows),
                          "confirmed": sum(n["status"] == "confirmed" for n in notes),
                          "draft": sum(n["status"] != "confirmed" for n in notes),
                          "held_back": sum(bool(n.get("check_flag")) for n in notes),
                          "filed": {k: sum(_lore.filed(n) == k for n in notes) for k in ("已分類", "部分分類", "未分類")}}

    # ------------------------------------------------------------------ 居民卡
    @staticmethod
    def resident_values(r: dict, ctx: Dict[str, Any]) -> Dict[str, Any]:
        return {**N.Sync.resident_values(r, ctx), "種族": r.get("race") or "", "職業": r.get("class_name") or "",
                "性別": r.get("gender") or "", "推想": r.get("guesses") or "", "人際關係": r.get("relations") or ""}

    @staticmethod
    def resident_in(v: Dict[str, Any], npc_id: int, town: Optional[str], by: str):
        """A row's written part as a card to write (residents.ResidentIn): lists split as resident_values joins them."""
        return _res.ResidentIn(
            npc_id=npc_id, town=town, role=(v.get("身分") or "").strip() or None, race=v.get("種族") or None,
            class_name=v.get("職業") or None, gender=v.get("性別") or None,
            personality=v.get("個性") or "", speech=v.get("說話方式") or "",
            phrases=[x.strip() for x in re.split(r"[／/\n]", v.get("口頭禪") or "") if x.strip()],
            routine=v.get("作息") or "", people=v.get("人際") or "", worries=v.get("心事") or "",
            topics=[x.strip() for x in re.split(r"[、\n]", v.get("會聊的話題") or "") if x.strip()],
            guesses=v.get("推想") or "", relations=v.get("人際關係") or "", by=by,
            sources=[f"{by}在協作平台寫的居民卡"])

    def take_card(self, v: Dict[str, Any], ctx: Dict[str, Any], card: Optional[dict]) -> Tuple[Optional[dict], str]:
        """A collaborator's card from a row: a new one (card None) or their change of a draft. (the card, '') once
        written, else (None, why not), said so they can put it right."""
        from fastapi import HTTPException
        from pydantic import ValidationError
        write = self.people.get("write")
        if not write:
            return None, "伺服器現在不能寫居民卡"
        npc = v.get("NPC ID")
        if card:
            npc = card["npc_id"]
        elif not isinstance(npc, (int, float)) or int(npc) != npc or npc <= 0:
            return None, "沒有填 NPC ID（遊戲裡的 ID，一個數字）"
        towns = [ctx["back"]["region"].get(x) for x in v.get("城鎮") or []]
        if any(t is None for t in towns):
            return None, "城鎮要連到「地區」表裡的一列"
        if not (v.get("個性") or "").strip():
            return None, "沒有寫個性"
        bad = _res.tie_problems(v.get("人際關係") or "")
        if bad:
            return None, "人際關係：" + "；".join(bad)
        with self.db() as conn:
            if not card:
                have = conn.execute("SELECT id, name FROM residents WHERE npc_id=?", (int(npc),)).fetchone()
                if have:
                    return None, f"這個 NPC 已經有居民卡：{have['name']}（伺服器ID {have['id']}），請改那一張"
        by = " ".join((v.get("寫的人") or "").split())[:80]
        if card and by == (card.get("written_by") or ""):
            by = ""
        by = by or (card.get("written_by") if card and card.get("written_by") not in (None, "", "站長") else "") or "協作者"
        try:
            body = self.resident_in(v, int(npc), towns[0] if towns else (card or {}).get("town"), by)
            return write(body, by=by), ""
        except ValidationError as x:
            return None, "有欄位太長或格式不對：" + "；".join(f"{'.'.join(map(str, e['loc']))} {e['msg']}" for e in x.errors())[:300]
        except HTTPException as x:
            if "not in the game data" in str(x.detail):
                return None, f"遊戲資料裡沒有 NPC ID {int(npc)}（或它沒有中文名字）"
            return None, str(x.detail)[:300]

    @staticmethod
    def card_edited(v: Dict[str, Any], r: dict, ctx: Dict[str, Any]) -> bool:
        """Whether a row's written part (or its 身分, 城鎮) is not what the card has: someone changed it there."""
        now = MiraSync.resident_values(r, ctx)
        def norm(name, x):
            if name == "口頭禪":
                return [y.strip() for y in re.split(r"[／/\n]", x or "") if y.strip()]
            if name == "會聊的話題":
                return [y.strip() for y in re.split(r"[、\n]", x or "") if y.strip()]
            if name == "城鎮":
                return sorted(x or [])
            return "\n".join(y.strip() for y in (x or "").strip().splitlines() if y.strip())
        return any(norm(c, v.get(c)) != norm(c, now.get(c)) for c in (*RESIDENT_WRITTEN, "身分", "城鎮"))

    def sync_residents(self, dbid: str, report: dict) -> None:
        rows = self.read("residents", dbid)
        ctx = self.context()
        new, edits, said = [], [], []                  # a collaborator's: a card added, a draft changed; why one was not taken
        with self.db() as conn:
            _res.ensure(conn)
            kept = {r["notion_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='resident'")}
            for row in rows:
                was = kept.get(row["id"])
                if row["last_edited_by"]["id"] == "me":
                    continue
                v = N.row_values(row)
                if not was:
                    new.append((row["id"], v))
                    continue
                r = conn.execute("SELECT * FROM residents WHERE id=?", (was["local_id"],)).fetchone()
                if r and self.card_edited(v, _res.out(r), ctx):
                    if r["status"] != "confirmed" and not (isinstance(v.get("版本"), (int, float)) and v["版本"] < r["version"]):
                        edits.append((row["id"], v, _res.out(r)))
                        continue                         # a new version: its checks start over, what was checked is no more
                    # a confirmed card is changed only through its checks: sent back as it is
                got = {k: v.get(k) or "" for k in CHECK_EMPTY}
                got["查核結果"] = got["查核結果"] or "未查核"
                h = _hash(got)
                card = conn.execute("SELECT version FROM residents WHERE id=?", (was["local_id"],)).fetchone()
                seen = v.get("版本")
                if card and isinstance(seen, (int, float)) and seen < card["version"]:
                    continue
                if h != (was["check_hash"] or _hash(CHECK_EMPTY)):
                    if got["查核結果"] != "未查核":
                        (self.people.get("check") or _res.check)(conn, was["local_id"], got["查核結果"], got["查核說明"], got["建議改法"], got["查核依據"],
                                   got["查核者"], via=self.VIA)
                        report["resident_checks"] += 1
                    conn.execute("UPDATE notion_sync SET check_hash=? WHERE kind='resident' AND local_id=?", (h, was["local_id"]))
                sent = json.loads(was["shared"] or "{}")
                race, cls = (v.get("種族") or ""), (v.get("職業") or "")      # filled by someone else: kept on the card
                sex = v.get("性別") or ""
                if _res.set_kin(conn, was["local_id"], race if race != sent.get("race", "") else None,
                                cls if cls != sent.get("class", "") else None, sex if sex != sent.get("gender", "") else None):
                    report["resident_kin"] = report.get("resident_kin", 0) + 1
                conn.execute("UPDATE notion_sync SET props_hash='' WHERE kind='resident' AND local_id=?", (was["local_id"],))
        for nid, v in new:
            card, why = self.take_card(v, ctx, None)
            if not card:
                said.append((nid, why))
                continue
            try:                                         # her row is the card's: sent to by its 伺服器ID from now on
                self.patch("residents", nid, {"server_id": card["id"]})
            except MiraError as x:
                report["errors"].append(f"居民卡 {card['name']}：{x}")
                continue
            report["residents_taken"] = report.get("residents_taken", 0) + 1
        for nid, v, r in edits:
            card, why = self.take_card(v, ctx, r)
            if not card:
                said.append((nid, why))
                continue
            report["residents_changed"] = report.get("residents_changed", 0) + 1
            with self.db() as conn:
                conn.execute("UPDATE notion_sync SET props_hash='' WHERE kind='resident' AND local_id=?", (r["id"],))
        for nid, why in said:                           # left as written, so it can be put right; read again once it is
            try:
                self.patch("residents", nid, {"check_log": f"伺服器沒有收下：{why}"})
            except MiraError as x:
                report["errors"].append(f"居民卡：{x}")
        report["residents_refused"] = report.get("residents_refused", 0) + len(said)
        with self.db() as conn:
            cards = [_res.out(r) for r in conn.execute("SELECT * FROM residents ORDER BY id")]
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='resident'")}
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        todo = []
        for r in cards:
            values, body = self.resident_values(r, ctx), md(self.resident_body(r))
            ph, bh = _hash(values), _hash(body)
            was = kept.get(r["id"])
            sent = json.loads(was["shared"] or "{}") if was else {}
            reset = not was or sent.get("v") != r["version"]
            if was and was["props_hash"] == ph and was["body_hash"] == bh and not reset:
                continue
            todo.append((r, {**values, **(CHECK_EMPTY if reset else {})}, body if not was or was["body_hash"] != bh else None,
                         ph, bh, reset, was))
        for _, values, *_ in todo:
            self.options("residents", values)
        if not todo:
            return
        try:
            res = self.batch("residents", [(self.to_fields("residents", v), c) for _, v, c, *_ in todo])
        except MiraError as x:
            report["errors"].append(f"居民卡：{x}")
            return
        with self.db() as conn:
            for (r, _, _, ph, bh, reset, was), got in zip(todo, res):
                if not got.get("id"):
                    report["errors"].append(f"居民卡 {r['name']}：{got.get('error') or got.get('status')}")
                    continue
                conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at", "check_hash", "shared"), ("kind", "local_id"), values="'resident',?,?,?,?,?,?,?", clear=("check_version",)), (r["id"], bare(got["id"]), ph, bh, stamp,
                                                                     _hash(CHECK_EMPTY) if reset else was["check_hash"],
                                                                     json.dumps({"v": r["version"], "race": r.get("race") or "",
                                                                                 "class": r.get("class_name") or "",
                                                                                 "gender": r.get("gender") or ""})))
                report["residents_created" if not was else "residents_updated"] += 1

    SAMPLE_DAYS, SAMPLE_SIZE = 7, 5

    def sample_residents(self, report: dict) -> None:
        """Once a week, a 工作單 for the owner: a few cards that passed, picked at random (those that passed since the
        last one first), to read for whether each sounds like who it is; one marked 需要修改 is a draft again."""
        import random
        from datetime import timedelta
        last = self.get("resident_sample")
        now = datetime.now(timezone.utc)
        if last and now - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) < timedelta(days=self.SAMPLE_DAYS):
            return
        with self.db() as conn:
            cards = [dict(r) for r in conn.execute("SELECT id, name, role, town, confirmed_at FROM residents WHERE status='confirmed'")]
            towns = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM entities WHERE kind='region'")}
        if not cards:
            return
        fresh = [c for c in cards if (c["confirmed_at"] or "") > (last or "")]
        pick = random.sample(fresh, min(self.SAMPLE_SIZE, len(fresh)))
        rest = [c for c in cards if c not in pick]
        pick += random.sample(rest, min(self.SAMPLE_SIZE - len(pick), len(rest)))
        day = datetime.now(TAIPEI).strftime("%Y-%m-%d")
        values = {"標題": f"居民卡抽查（{day}）", "狀態": "待處理", "類型": "查核", "派給": "站長", "發起者": "Claude", "優先": "低",
                  "範圍": f"{len(pick)} 張已確認的居民卡",
                  "說明": "這幾張已經通過（伺服器自動檢查加協作者查核）。不用查事實，只看讀起來順不順、像不像這個人。\n"
                          + "\n".join(f"- {c['name']}（{towns.get(c['town'], '')}{'、' + c['role'] if c['role'] else ''}，伺服器ID {c['id']}）"
                                      for c in pick)
                          + "\n覺得哪張不對：在「居民卡」那一列的查核欄標「需要修改」，查核者寫「站長」，說明寫哪裡怪，那張會改回草稿讓協作者改。"
                          "看完把這張工作單改成「完成」。"}
        try:
            self.options("tasks", values)
            got = self.batch("tasks", [(self.to_fields("tasks", values), None)])
        except MiraError as x:
            report["errors"].append(f"居民卡抽查：{x}")
            return
        if got and got[0].get("id"):
            self.put("resident_sample", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
            report["resident_sample"] = len(pick)

    # ------------------------------------------------------------------ 遊戲內文字, the server's alone
    def sync_gametext(self, dbid: str, report: dict) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            _gt.ensure(conn)
            names = set(_gt._names(conn))
            rows = [dict(r) for r in conn.execute("SELECT * FROM game_texts ORDER BY id")]
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='gametext'")}
        rows = [r for r in rows if (r["speaker"] or "") not in names]
        report["gametext"] = {"total": len(rows), "sent": 0}
        todo = []
        for r in rows:
            v = self.gametext_values(r)
            ph = self.gametext_hash(v)
            was = kept.get(str(r["id"]))
            if not was or was["props_hash"] != ph:
                todo.append((r, v, ph, was))
        for _, v, *_ in todo:
            self.options("gametext", v)
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            try:
                res = self.batch("gametext", [(self.to_fields("gametext", v), None) for _, v, *_ in part])
            except MiraError as x:
                report["errors"].append(f"遊戲內文字：{x}")
                continue
            with self.db() as conn:
                for (r, v, ph, was), got in zip(part, res):
                    if not got.get("id"):
                        report["errors"].append(f"遊戲內文字 #{r['id']}：{got.get('error') or got.get('status')}")
                        continue
                    conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at"), ("kind", "local_id"), values="'gametext',?,?,?,'',?", clear=("check_hash", "check_version", "shared")), (str(r["id"]), bare(got["id"]), ph, stamp))
                    report["gametext_updated" if was else "gametext_created"] += 1
        with self.db() as conn:
            report["gametext"]["sent"] = conn.execute("SELECT COUNT(*) FROM notion_sync WHERE kind='gametext'").fetchone()[0]

    # ------------------------------------------------------------------ 遊戲任務, the game data's, read only there
    def quest_rows(self) -> List[Dict[str, Any]]:
        """Every quest the game data shows (not its hidden ones) as 遊戲任務's fields by key; none without the game data."""
        world = (self.ents or {}).get("world")          # the game data's connection (world.conn), None without it
        if not world:
            return []
        with self.db() as conn:
            taken = set()
            for r in conn.execute("SELECT payload_json FROM events WHERE event_type=?", ("QUEST_ACCEPTED",)):
                try:
                    q = (json.loads(r["payload_json"] or "{}") or {}).get("quest_id")
                except (ValueError, AttributeError):
                    continue
                if isinstance(q, int) or (isinstance(q, str) and q.isdigit()):
                    taken.add(int(q))
            notes = [({int(x[6:]) for x in _list(r["game_ids"]) if x.startswith("quest:") and x[6:].isdigit()}, _list(r["about"]))
                     for r in conn.execute("SELECT about, game_ids FROM lore_notes WHERE status <> 'removed'")]
        try:
            with world() as w:
                zone = {r["area_id"]: r["name_zh"] or r["name"] for r in w.execute("SELECT area_id, name, name_zh FROM world_maps")}
                who: Dict[Tuple[int, str], List[str]] = {}
                for r in w.execute("SELECT npc_id, name, name_zh, sub_name, sub_name_zh, quest_starts, quest_ends FROM world_npcs "
                                   "WHERE quest_starts IS NOT NULL OR quest_ends IS NOT NULL ORDER BY npc_id"):
                    title = r["sub_name_zh"] or r["sub_name"]
                    said = f"{r['name_zh'] or r['name']}（NPC {r['npc_id']}" + (f"，{title}" if title else "") + "）"
                    for col, side in (("quest_starts", "start"), ("quest_ends", "end")):
                        for q in _ids(r[col]):
                            who.setdefault((q, side), []).append(said)
                for r in w.execute("SELECT object_id, name, name_zh, quest_starts, quest_ends FROM world_objects "
                                   "WHERE quest_starts IS NOT NULL OR quest_ends IS NOT NULL ORDER BY object_id"):
                    said = f"物件：{r['name_zh'] or r['name']}"
                    for col, side in (("quest_starts", "start"), ("quest_ends", "end")):
                        for q in _ids(r[col]):
                            who.setdefault((q, side), []).append(said)
                quests = [dict(r) for r in w.execute("SELECT quest_id, name, name_zh, level, area_id, hidden, next_quest, data, text_zh "
                                                     "FROM world_quests ORDER BY quest_id")]
        except sqlite3.Error:                           # game data without these tables or columns: nothing to show
            return []
        named = {q["quest_id"]: q["name_zh"] or q["name"] for q in quests}
        by_name: Dict[str, List[int]] = {}
        for i, n in named.items():
            if n:
                by_name.setdefault(n, []).append(i)
        lore: Dict[int, int] = {}                       # notes about each quest: by its ID or its name in 關於, once a note
        for ids, about in notes:
            for i in ids.union(*(by_name.get(n, []) for n in about)):
                lore[i] = lore.get(i, 0) + 1
        before: Dict[int, List[int]] = {}
        for q in quests:
            if q["next_quest"]:
                before.setdefault(q["next_quest"], []).append(q["quest_id"])

        def said(ids):
            return "、".join(f"{named[i]}（quest:{i}）" for i in ids if i in named)
        out = []
        for q in quests:
            if q["hidden"]:
                continue
            try:
                data = json.loads(q["data"] or "{}") or {}
            except ValueError:
                data = {}
            text, lang = _quest_text(q["text_zh"]), "中文"
            if not _cjk(text.get("description", "") + text.get("objectives", "")):
                text, lang = _quest_text(data.get("text")), "只有英文"
            if not (text.get("description") or text.get("objectives")):
                lang = "沒有"
            races = data.get("races")
            races = int(races) & 0xFF if isinstance(races, (int, str)) and str(races).isdigit() else 0
            side = "聯盟" if races & ALLIANCE and not races & HORDE else "部落" if races & HORDE and not races & ALLIANCE else "共用"
            i, name = q["quest_id"], q["name_zh"] or q["name"] or ""
            out.append({"name": name, "name_en": q["name"] or "", "quest_id": i, "faction": side, "level_n": q["level"],
                        "zone": zone.get(q["area_id"]) or "", "starters": "、".join(who.get((i, "start"), [])),
                        "finishers": "、".join(who.get((i, "end"), [])), "prev": said(before.get(i, [])),
                        "next": said([q["next_quest"]] if q["next_quest"] else []), "description": text.get("description", ""),
                        "objectives": text.get("objectives", ""), "lang": lang, "accepted": i in taken,
                        "lore_count": lore.get(i, 0), "server_id": f"quest:{i}"})
        return out

    def sync_quests(self, report: dict) -> None:
        """遊戲任務: each quest's row sent where it changed, the players' own quests first, QUEST_ROUND a round at most."""
        rows = self.quest_rows()
        report["quests"] = {"total": len(rows), "sent": 0}
        if not rows or "quests" not in self.ids:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            kept = {r["local_id"]: r["props_hash"] for r in conn.execute("SELECT local_id, props_hash FROM notion_sync WHERE kind='quest'")}
        todo = [(v, _hash(v)) for v in rows]
        todo = [(v, ph) for v, ph in todo if kept.get(v["server_id"]) != ph]
        todo.sort(key=lambda x: (not x[0]["accepted"], x[0]["quest_id"]))
        for i in range(0, min(len(todo), QUEST_ROUND), BATCH):
            part = todo[i:min(i + BATCH, QUEST_ROUND)]
            body = {"on_conflict": "update", "records": [{"fields": {k: (None if x == "" else x) for k, x in v.items()}} for v, _ in part]}
            try:
                res = self.api("POST", f"/tables/{self.ids['quests']}/records/batch", body).get("results") or []
            except MiraError as x:
                report["errors"].append(f"遊戲任務：{x}")
                break
            with self.db() as conn:
                for (v, ph), got in zip(part, res):
                    if not got.get("id"):
                        report["errors"].append(f"遊戲任務 {v['server_id']}：{got.get('error') or got.get('status')}")
                        continue
                    conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at"),
                                               ("kind", "local_id"), values="'quest',?,?,?,'',?", clear=("check_hash", "check_version", "shared")),
                                 (v["server_id"], bare(got["id"]), ph, stamp))
                    report["quests_sent"] += 1
        with self.db() as conn:
            report["quests"]["sent"] = conn.execute("SELECT COUNT(*) FROM notion_sync WHERE kind='quest'").fetchone()[0]

    # ------------------------------------------------------------------ 譯名查證
    def name_problem(self, about: List[str], title: str) -> Optional[str]:
        """A submission whose 關於 holds a name not known (or one to be said otherwise) is turned back saying which."""
        if not self.names.available:
            return None
        with self.db() as conn:
            self.names.ensure(conn)
            return self.names.problem(conn, about, f"投稿〈{title}〉")

    def read_names(self, report: dict) -> None:
        """A collaborator's answers (確認 with its source, 改用 with the name to use), kept before submissions are taken in,
        so a name confirmed lets its submission in the same round. A row a collaborator added is a name to look up."""
        got = self.changed("names", self.ids["names"])
        if not self.names.available:
            return
        opts = {o.get("key"): o["name"] for o in (self.fields.get("names", {}).get("status") or {}).get("options") or []}
        with self.db() as conn:
            self.names.ensure(conn)
            for rec, others in got.values():
                if not others:
                    continue
                v = rec.get("fields") or {}
                name = _names.norm(v.get("server_id") or v.get("name"))
                if not name:
                    continue
                self.names.waiting(conn, name)
                status = opts.get(v.get("status"), v.get("status")) or "待查"
                self.names.answer(conn, name, status, v.get("use") or "", v.get("origin") or "", v.get("note") or "", "協作者")
                report["names_read"] += 1

    def send_names(self, report: dict) -> None:
        """Every note's 關於 looked over, and each name listed sent where it changed: where it is used, what in the game
        looks like it, and why an answer was not kept (then its 狀態 set back to what the server holds)."""
        if not self.names.available:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            self.names.ensure(conn)
            report["names_waiting"] = self.names.scan(conn)
            rows = [dict(r) for r in conn.execute("SELECT * FROM lore_names ORDER BY name")]
            kept = {r["local_id"]: r["props_hash"] for r in conn.execute("SELECT local_id, props_hash FROM notion_sync WHERE kind='name'")}
        todo = []
        for r in rows:
            uses = [f"背景知識 {x}" for x in json.loads(r["notes"])] + json.loads(r["subs"])
            fields = {"name": r["name"], "server_id": r["name"], "uses": "\n".join(uses) or None,
                      "near": "、".join(json.loads(r["near"])) or None, "server_note": r["server_note"] or None}
            ph = _hash([fields, r["status"]])
            if kept.get(r["name"]) == ph:
                continue
            if r["name"] not in kept or r["server_note"]:
                fields["status"] = r["status"]
            todo.append((r["name"], fields, ph))
        if not todo:
            return
        try:
            res = self.batch("names", [(f, None) for _, f, _ in todo])
        except MiraError as x:
            report["errors"].append(f"譯名查證：{x}")
            return
        with self.db() as conn:
            for (name, _, ph), got in zip(todo, res):
                if not got.get("id"):
                    report["errors"].append(f"譯名查證 {name}：{got.get('error') or got.get('status')}")
                    continue
                conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at"), ("kind", "local_id"), values="'name',?,?,?,'',?", clear=("check_hash", "check_version", "shared")), (name, bare(got["id"]), ph, stamp))
                report["names_sent"] += 1

    # ------------------------------------------------------------------ the status page
    def status_page(self, nid: str, report: dict) -> None:
        lore = report["lore"]
        ents = report.get("entities") or {}
        gt = report.get("gametext") or {}
        counts = (f"背景知識：共 {lore['total']} 筆（已確認 {lore['confirmed']}、草稿 {lore['draft']}、已移除 {lore['removed']}；"
                  f"查核後先不用的 {lore['held_back']}）。分類：已分類 {lore['filed']['已分類']}、部分分類 {lore['filed']['部分分類']}、"
                  f"未分類 {lore['filed']['未分類']}\n\n世界的骨架：" + "、".join(f"{t} {ents.get(k, 0)}" for k, t in _ent.NAMES.items())
                  + f"（其中協作者新增 {ents.get('added', 0)}）" + (f"\n\n遊戲內文字：共 {gt.get('total', 0)} 段" if gt else "")
                  + (f"\n\n譯名查證：待查 {report['names_waiting']} 個名字" if report.get("names_waiting") else "")
                  + (f"\n\n遊戲任務：共 {report['quests']['total']} 個" if (report.get("quests") or {}).get("total") else ""))
        did = any(report.get(k) for k in ("created", "updated", "removed", "checks", "submissions", "filings", "entities_created",
                                          "entity_changes", "entities_added", "gametext_created", "gametext_updated",
                                          "residents_created", "residents_updated", "resident_checks", "moved",
                                          "names_read", "names_sent", "quests_sent"))
        if self.get("status_hash") == _hash([1, counts]) and not did:
            return
        when = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
        text = "\n\n".join([
            N.FOOT.replace("下一次同步會被蓋掉", "下一次同步會被蓋掉（查核欄、分類欄和協作區的表除外）"),
            "同步大約每 2 分鐘一輪，只送有變動的資料，也只讀上一輪之後有人改過的列。Notion 那邊還留著一份單向的副本，在那裡改的不會讀回伺服器。",
            "## 最近一次有變動的同步",
            f"時間：{when}（台灣時間）",
            f"這次：背景知識新增 {report['created']}、更新 {report['updated']}、標成已移除 {report['removed']}；讀到查核 {report['checks']}、"
            f"讀到分類 {report['filings']}、收下投稿 {report['submissions']}、退回投稿 {report['turned_back']}；世界的骨架新增 "
            f"{report['entities_created']}、更新 {report['entities_updated']}、讀到協作者新增 {report['entities_added']}、讀到修改 "
            f"{report['entity_changes']}；遊戲內文字新增 {report.get('gametext_created', 0)}、更新 {report.get('gametext_updated', 0)}；"
            f"居民卡新增 {report.get('residents_created', 0)}、更新 {report.get('residents_updated', 0)}、讀到查核 {report.get('resident_checks', 0)}",
            counts] + ([f"有 {len(report['errors'])} 筆沒送成功，下一輪會再試。"] if report["errors"] else []))
        p = self.api("GET", f"/pages/{nid}")
        self.api("PATCH", f"/pages/{nid}", {"version": p["version"], "content": text})
        self.put("status_hash", _hash([1, counts]))

    def run(self) -> dict:
        report = {"created": 0, "updated": 0, "removed": 0, "checks": 0, "checks_reset": 0, "filings": 0, "submissions": 0,
                  "entities_created": 0, "entities_updated": 0, "entities_added": 0, "entity_changes": 0, "entities": {},
                  "repaired": 0, "turned_back": 0, "errors": [], "lore": {}, "gametext": {}, "gametext_created": 0,
                  "gametext_updated": 0, "residents_created": 0, "residents_updated": 0, "resident_checks": 0, "moved": 0,
                  "names_read": 0, "names_sent": 0, "names_waiting": 0, "quests": {}, "quests_sent": 0}
        self.cursors = {}
        ids = self.structure()
        self.move(report, ("sources", "tasks"))
        for key in ("tasks", "sources"):
            self.read(key, ids[key])
        if self.ents.get("seed"):
            with self.db() as conn:
                self.ents["seed"](conn)
        self.read_entities(ids, report)
        self.sync_entities(ids, report)
        self.move(report, ("submissions",))
        self.read("submissions", ids["submissions"])
        self.read_names(report)
        self.read_submissions(report)
        self.read_checks(self.read("lore", ids["lore"]), report)
        self.sync_residents(ids["residents"], report)
        self.sample_residents(report)
        self.sync_lore(ids["lore"], report)
        self.sync_gametext(ids["gametext"], report)
        self.sync_quests(report)
        self.send_names(report)
        self.status_page(ids["status"], report)
        for key, cur in self.cursors.items():            # the looks move on only now the round is done
            if cur:
                self.put(f"cursor:{key}", cur)
        return report


def register(app, db, owner_only, client: Optional[Callable] = None, workspace: Optional[str] = None,
             kept=None, ents=None, people=None) -> Dict[str, Any]:
    """GET /api/v1/mira: how syncing goes; POST /api/v1/mira/sync: a round now (the server's own token only). Syncs by
    itself only in a server that is really started, and only when AH_MIRA_URL, AH_MIRA_KEY and AH_MIRA_WORKSPACE are set."""
    base, key, ws = settings()
    ws = workspace or ws
    api = client or (Client(base, key) if base and key else None)
    sync = MiraSync(db, api, ws, kept, ents, people) if api and ws else None
    state = {"running": False, "last_run": None, "last_report": None, "last_error": None}
    lock = threading.Lock()

    def once() -> Optional[dict]:
        if not sync or not lock.acquire(blocking=False):
            return None
        state["running"] = True
        try:
            report = sync.run()
            state["last_report"], state["last_error"] = report, None
            return report
        except Exception as e:                       # said in GET /mira; the next round tries again
            state["last_error"] = str(e)[:500]
            return None
        finally:
            state["running"] = False
            state["last_run"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            lock.release()

    @app.get("/api/v1/mira", dependencies=[Depends(owner_only)])
    def status():
        """How the sync with the self-hosted platform goes: whether it is set up, its workspace, the last round's time,
        what it did and its error if it failed. The server's own token only."""
        why = None if sync else ("AH_MIRA_URL / AH_MIRA_KEY is not set" if not api else "AH_MIRA_WORKSPACE is not set")
        return {"enabled": bool(sync), "why_not": why, "workspace": ws, "every_minutes": EVERY // 60, **state}

    @app.post("/api/v1/mira/sync", dependencies=[Depends(owner_only)])
    def sync_now():
        if not sync:
            return {"started": False, "why_not": "the platform is not set up"}
        if state["running"]:
            return {"started": False, "why_not": "a sync is running"}
        threading.Thread(target=once, daemon=True).start()
        return {"started": True}

    def watch() -> None:
        if not sync or client is not None:
            return

        def loop() -> None:
            time.sleep(FIRST)
            while True:
                once()
                time.sleep(EVERY)
        threading.Thread(target=loop, name="mira-sync", daemon=True).start()
    app.router.on_startup.append(watch)
    return {"once": once, "state": state, "sync": sync, "enabled": bool(sync)}
