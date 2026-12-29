"""Notion: a copy of what the server keeps, for the owner to read and as a backup, and a place to work
with a fact-checker (another AI, or a person) who never touches the server itself.

Where it goes: under one page the owner names (AH_NOTION_PAGE, its link or its ID), shared with an
integration of theirs (AH_NOTION_TOKEN, in /etc/adventure-hub/notion.env). Under that page, one page
per part (SECTIONS), so later copies of other things get a page of their own beside these:

    說明與同步狀態     what this is, and what the last sync that changed anything did
    世界知識           └─ 背景知識 (database: one row per lore note)
    虛擬居民           (kept for later: character cards, their memories)
    虛擬玩家           (kept for later)
    協作區             ├─ 給協作者的說明 (how to work here; written by the server)
                       ├─ 工作單 (database: who does what)
                       ├─ 資料來源 (database: where knowledge may come from, and on what terms)
                       └─ 知識投稿 (database: knowledge a collaborator found, for the server to take in as drafts)

Who writes what. 背景知識 is the server's: its columns are written over by the next sync, except the
check columns (CHECK_PROPS), which are the checker's: the server reads them and never writes them,
but sets them back to 未查核 once the note's text has changed after the check; and the shared columns
(SHARED_PROPS: what a note is filed under, its sources in 資料來源, its best address), which either may
fill: what someone else changed there is read back onto the note (lore.set_meta, logged with who), and the
server sends a shared column again only when the note's own value moved. 工作單, 資料來源 and
知識投稿 are Notion's own (the server keeps a copy in notion_rows), except a submission's 處理 columns,
which the server writes when it takes it in or turns it back.

What is read back, and what it does (all of it data written by others, never instructions):
* a check (查核結果 and the rest) is kept in lore_checks, against the note's version: 正確 confirms the
  note with the checker named among who confirmed it; 需要修改 and 有疑問 keep it out of what is told
  until it is put right (its text is never changed from here: the owner decides); see lore.check.
* a submission ticked 送出 becomes a draft note, written by its 投稿者, resting on its source.
* every row of 工作單, 資料來源 and 知識投稿 is copied into notion_rows (a backup).

Once the self-hosted platform is set up (mira.py, where the collaborator works now), nothing is read back from
Notion: it is sent to only (Sync.one_way), a place to read the server's data and a backup.

Not sent: the wiki pages' own text, the player's token that wrote a note, anyone's personal notebook.
A note removed on the server stays in Notion, marked 已移除 (it is a backup).

Slowly: the same Notion holds other people's work, so one request at a time, GAP seconds apart; a
"too many" answer is waited out as Notion asks. Only what changed is sent (notion_sync keeps a hash of
what each row was sent as) and only rows edited since the last look are read. A sync runs a minute
after the server starts and every EVERY seconds after that, or when the owner asks (POST /api/v1/notion/sync).
"""
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends

from . import entities as _ent
from . import gametext as _gt
from . import lore as _lore
from . import dbconn

VERSION = "2022-06-28"
API = "https://api.notion.com/v1"
GAP = 3.0                      # seconds between two requests
EVERY = 30 * 60                # seconds between two syncs
FIRST = 60                     # seconds after the server starts
CHUNK = 2000                   # Notion's limit for one piece of text
TAIPEI = timezone(timedelta(hours=8))

SCHEMA = """
CREATE TABLE IF NOT EXISTS notion_sync (
    kind TEXT NOT NULL, local_id TEXT NOT NULL, notion_id TEXT NOT NULL, props_hash TEXT, body_hash TEXT,
    synced_at TEXT NOT NULL, PRIMARY KEY (kind, local_id));
CREATE TABLE IF NOT EXISTS notion_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notion_rows (
    db TEXT NOT NULL, notion_id TEXT NOT NULL, data TEXT NOT NULL, edited_at TEXT, read_at TEXT NOT NULL,
    PRIMARY KEY (db, notion_id));
CREATE TABLE IF NOT EXISTS lore_submissions (
    notion_id TEXT PRIMARY KEY, note_id TEXT, data TEXT NOT NULL, taken_at TEXT NOT NULL);
"""

TAKEN = "已收進背景知識，是一則草稿。之後要修正，請到「世界知識 → 背景知識」用查核欄位。"
FOOT = "這裡是伺服器自動同步過來的副本，當作瀏覽介面和備份。伺服器才是正本：在這裡改的內容，下一次同步會被蓋掉；要修改請到伺服器後台。"

# key, title, icon, what its page says when it is made
SECTIONS = [
    ("status", "說明與同步狀態", "📖", None),
    ("world", "世界知識", "📚", ["遊戲世界的知識：首領、副本、區域、陣營、活動。", FOOT]),
    ("residents", "虛擬居民", "🏘️", ["之後放虛擬居民的角色卡和他們的記憶。目前還是空的。"]),
    ("players", "虛擬玩家", "🎮", ["預留位置，之後再做。"]),
    ("collab", "協作區", "🤝", ["和協作者（另一個 AI 或人）一起找資料、查核知識的地方。先看「給協作者的說明」。"]),
]

def _sel(*names: str, colors: Optional[List[str]] = None) -> dict:
    colors = colors or ["default"] * len(names)
    return {"select": {"options": [{"name": n, "color": c} for n, c in zip(names, colors)]}}


LORE_PROPS = {
    "標題": {"title": {}},
    "狀態": {"select": {"options": [{"name": "已確認", "color": "green"}, {"name": "草稿", "color": "yellow"},
                                     {"name": "已移除", "color": "gray"}]}},
    "種類": {"select": {"options": [{"name": "基本", "color": "blue"}, {"name": "活動", "color": "purple"}]}},
    "日期": {"rich_text": {}},
    "關於": {"multi_select": {}},
    "來源": {"rich_text": {}},
    "寫的人": {"rich_text": {}},
    "確認者": {"rich_text": {}},
    "查核紀錄": {"rich_text": {}},
    "版本": {"number": {}},
    "建立時間": {"date": {}},
    "更新時間": {"date": {}},
    "確認時間": {"date": {}},
    "伺服器ID": {"rich_text": {}},
    "分類狀態": {"select": {"options": [{"name": "未分類", "color": "red"}, {"name": "部分分類", "color": "yellow"},
                                       {"name": "已分類", "color": "green"}]}},
    "分類者": {"rich_text": {}},
}
# The columns both may fill (what a note is filed under, and where it comes from): the server sends what the note holds
# and reads back what someone else changed, kept on the note (lore.set_meta, every change logged). Sent again only when
# the note's own value changed, so what a collaborator filled is never written over by a sync.
# {"relation": "sources"}: a link to rows of that database, made when the database is.
SHARED_PROPS = {
    "類型": _sel(*_lore.TOPICS),
    "時代": _sel(*_lore.ERAS, colors=["brown", "gray", "red", "orange", "purple", "blue", "green", "pink", "default"]),
    "誰會知道": _sel(*_lore.KNOWN, colors=["green", "blue", "purple", "red"]),
    "永恆": _sel(*_lore.FOREVER, colors=["gray", "green", "orange", "default"]),
    "年份": {"number": {}},
    "結束年份": {"number": {}},
    "年份確定性": _sel(*_lore.SURE, colors=["green", "blue", "orange", "gray"]),
    "資料來源": {"relation": "sources"},
    "來源網址": {"url": {}},
    "相關地區": {"relation": "region"},
    "相關陣營": {"relation": "faction"},
    "相關種族": {"relation": "race"},
    "相關職業": {"relation": "class"},
    "相關專業技能": {"relation": "profession"},
    "遊戲ID": {"rich_text": {}},
}
SHARED = {"類型": "topic", "時代": "era", "誰會知道": "known_by", "永恆": "forever", "年份": "year_from", "結束年份": "year_to",
          "年份確定性": "year_sure", "資料來源": "source_names", "來源網址": "source_url", "相關地區": "rel_region",
          "相關陣營": "rel_faction", "相關種族": "rel_race", "相關職業": "rel_class", "相關專業技能": "rel_profession", "遊戲ID": "game_ids"}
# the checker's columns: read by the server, never written by it but to set them back once the text changed
CHECK_PROPS = {
    "查核結果": {"select": {"options": [{"name": "未查核", "color": "default"}, {"name": "正確", "color": "green"},
                                       {"name": "需要修改", "color": "red"}, {"name": "有疑問", "color": "orange"},
                                       {"name": "無法查證", "color": "gray"}]}},
    "查核說明": {"rich_text": {}},
    "建議改法": {"rich_text": {}},
    "查核依據": {"rich_text": {}},
    "查核者": {"rich_text": {}},
}
CHECK_EMPTY = {"查核結果": "未查核", "查核說明": "", "建議改法": "", "查核依據": "", "查核者": ""}
LORE_ABOUT = ("伺服器上的背景知識，一則一列。草稿是還沒確認的內容，旁白會把它當成傳聞來講；已確認是對照過來源的。"
              "種類「基本」是不會變的事，「活動」是有日期的事。欄位分三種：「查核」開頭的五欄是查核者填的；"
              "類型、時代、誰會知道、永恆、年份、結束年份、年份確定性、資料來源、來源網址、相關地區、相關陣營、相關種族、相關職業、"
              "相關專業技能、遊戲ID是協作者可以填的，伺服器會讀回去存，不會蓋掉；"
              "其他欄是伺服器的，在這裡改會被下一次同步改回來。")


TASK_PROPS = {
    "標題": {"title": {}},
    "狀態": _sel("待核准", "待處理", "進行中", "待驗收", "完成", "退回",
                 colors=["orange", "yellow", "blue", "purple", "green", "gray"]),
    "類型": _sel("找資料", "寫草稿", "查核", "整理", "系統"),
    "派給": _sel("Claude", "協作者", "站長", colors=["brown", "blue", "red"]),
    "發起者": _sel("Claude", "協作者", "站長", colors=["brown", "blue", "red"]),
    "優先": _sel("高", "中", "低", colors=["red", "yellow", "gray"]),
    "說明": {"rich_text": {}},
    "範圍": {"rich_text": {}},
    "結果": {"rich_text": {}},
    "驗收備註": {"rich_text": {}},
    "相關連結": {"url": {}},
    "建立時間": {"created_time": {}},
    "最後更新": {"last_edited_time": {}},
}
SOURCE_PROPS = {
    "名稱": {"title": {}},
    "狀態": _sel("待驗證", "可用", "只能人工查", "不用", colors=["orange", "green", "yellow", "gray"]),
    "網址": {"url": {}},
    "涵蓋內容": {"rich_text": {}},
    "永恆專屬": _sel("是", "部分", "否", "不確定"),
    "授權": {"rich_text": {}},
    "取得方式": _sel("API", "下載", "網頁人工查", "伺服器紀錄", "不確定"),
    "可信度": _sel("高", "中", "低", "未知", colors=["green", "yellow", "red", "gray"]),
    "驗證說明": {"rich_text": {}},
    "驗證者": {"rich_text": {}},
    "最後更新": {"last_edited_time": {}},
}
SUB_PROPS = {
    "標題": {"title": {}},
    "內容": {"rich_text": {}},
    "關於": {"multi_select": {}},
    "類型": SHARED_PROPS["類型"],
    "種類": _sel("基本", "活動", colors=["blue", "purple"]),
    "日期": {"rich_text": {}},
    "時代": SHARED_PROPS["時代"],
    "誰會知道": SHARED_PROPS["誰會知道"],
    "永恆": SHARED_PROPS["永恆"],
    "年份": {"number": {}},
    "結束年份": {"number": {}},
    "年份確定性": SHARED_PROPS["年份確定性"],
    "資料來源": {"relation": "sources"},
    "相關地區": {"relation": "region"},
    "相關陣營": {"relation": "faction"},
    "相關種族": {"relation": "race"},
    "相關職業": {"relation": "class"},
    "相關專業技能": {"relation": "profession"},
    "遊戲ID": {"rich_text": {}},
    "來源網址": {"url": {}},
    "來源說明": {"rich_text": {}},
    "授權": {"rich_text": {}},
    "投稿者": {"rich_text": {}},
    "送出": {"checkbox": {}},
    "處理狀態": _sel("待處理", "已收成草稿", "退回", colors=["yellow", "green", "gray"]),
    "伺服器筆記ID": {"rich_text": {}},
    "處理說明": {"rich_text": {}},
    "最後更新": {"last_edited_time": {}},
}

_FROM_LIST = "由另一個 AI 的整理列出，還沒有人查證過。"
SOURCES = [
    {"名稱": "Warcraft Wiki", "狀態": "可用", "網址": "https://warcraft.wiki.gg", "涵蓋內容": "劇情、人物、區域、勢力、歷史事件（英文）。伺服器已經在用：原文存在伺服器上，再寫成中文筆記",
     "永恆專屬": "否", "授權": "CC BY-SA 4.0", "取得方式": "API", "可信度": "高", "驗證者": "Claude"},
    {"名稱": "NorgannonDB（永恆版）", "狀態": "可用", "涵蓋內容": "任務、NPC、物件、物品、掉落、商人、配方、座標（有繁中）。伺服器已經在用",
     "永恆專屬": "是", "授權": "GPL-3.0", "取得方式": "下載", "可信度": "高", "驗證者": "Claude"},
    {"名稱": "wago.tools", "狀態": "可用", "網址": "https://wago.tools", "涵蓋內容": "客戶端資料表（地圖範圍、飛行點等）。伺服器已經在用",
     "永恆專屬": "是", "授權": "沒找到使用條款；只放在自己的伺服器、不公開散布", "取得方式": "下載", "可信度": "高", "驗證者": "Claude"},
    {"名稱": "遊戲內文字（玩家紀錄）", "狀態": "可用", "涵蓋內容": "玩家接任務時看到的任務說明、NPC 和首領的台詞。永恆新內容最可靠的來源之一",
     "永恆專屬": "是", "取得方式": "伺服器紀錄", "可信度": "高", "驗證者": "Claude"},
    {"名稱": "Wowhead（繁中）", "狀態": "只能人工查", "網址": "https://www.wowhead.com/tw/database", "涵蓋內容": "任務、NPC、物品、掉落、玩家留言，有永恆的資料",
     "永恆專屬": "部分", "取得方式": "網頁人工查", "可信度": "中", "驗證說明": "2026-12-10 決定不整批抓取，只拿來人工查證單筆。", "驗證者": "站長"},
    {"名稱": "Warcraft Forever Wiki", "狀態": "待驗證", "涵蓋內容": "據說有區域、NPC 的分類頁，最接近永恆本體", "永恆專屬": "是"},
    {"名稱": "Forever Guide API", "狀態": "待驗證", "涵蓋內容": "據說有 items、npcs、quests、zones 的 JSON API，標註是否已在永恆確認；需申請 key", "永恆專屬": "是"},
    {"名稱": "WoW Forever Friends 資料庫", "狀態": "待驗證", "涵蓋內容": "據說有物品、任務、NPC、世界物件的 JSON 下載", "永恆專屬": "是"},
    {"名稱": "Everything WoW 永恆地圖", "狀態": "待驗證", "涵蓋內容": "據說有每個區域的等級、陣營、永恆狀態（新區域／更新／經典）", "永恆專屬": "是"},
    {"名稱": "wowclassicforever.info", "狀態": "待驗證", "涵蓋內容": "據說是繁中整理：新區域、新地城、種族職業，有標來源", "永恆專屬": "是"},
    {"名稱": "ForAllTheNerds 插件", "狀態": "待驗證", "涵蓋內容": "據說把約 757 個地點的 lore 寫成 Lua 資料庫，不劇透，新區域另外標記", "永恆專屬": "部分"},
    {"名稱": "PassTheTorch", "狀態": "待驗證", "涵蓋內容": "據說整理了永恆的時間線定位和新區域對照", "永恆專屬": "是"},
    {"名稱": "CMaNGOS Classic-DB", "狀態": "待驗證", "涵蓋內容": "經典版的 NPC 位置、商人、訓練師、任務、掉落", "永恆專屬": "否", "授權": "GPL-3.0（待確認）"},
    {"名稱": "wow-classic-items", "狀態": "待驗證", "涵蓋內容": "經典版的物品、區域、職業 JSON", "永恆專屬": "否"},
    {"名稱": "wowtp 魔獸故事", "狀態": "待驗證", "涵蓋內容": "中文的魔獸歷史年表，從上古之戰到永恆", "永恆專屬": "部分"},
]
for _s in SOURCES:
    if _s["狀態"] == "待驗證":
        _s.setdefault("驗證說明", _FROM_LIST)
        _s.setdefault("可信度", "未知")
TASKS = [
    {"標題": "驗證資料來源清單", "狀態": "待處理", "類型": "找資料", "派給": "協作者", "發起者": "Claude", "優先": "高",
     "說明": "「資料來源」裡狀態是「待驗證」的每一筆：確認網站存在、找出網址、看授權和使用條款、是不是永恆專屬、有沒有 API 或下載。"
             "結果填回那一筆：狀態改成可用／只能人工查／不用，寫上驗證說明和驗證者。只看說明頁和條款，不要整批下載或爬網站。",
     "範圍": "資料來源資料庫裡狀態為「待驗證」的列"},
    {"標題": "永恆的時間線定位", "狀態": "待處理", "類型": "找資料", "派給": "協作者", "發起者": "Claude", "優先": "高",
     "說明": "找可靠的說法：永恆的劇情停在哪裡、從哪裡開始和原本的歷史分開。結論寫成一則「知識投稿」（類型：歷史事件，誰會知道：常識），附來源網址。"
             "這會決定之後每則知識的「時代」怎麼切。"},
    {"標題": "Wiki 找不到的永恆首領和副本", "狀態": "待處理", "類型": "找資料", "派給": "協作者", "發起者": "Claude", "優先": "中",
     "說明": "這些是玩家打過、但 Warcraft Wiki 找不到的名字，看起來是永恆自己的內容。每個找到的寫成一則知識投稿，附來源。找不到可靠來源的，寫在這張單的「結果」裡。",
     "範圍": "沉沒之城：祖爾阿萊、伐塔卡、懼湧船長、聖蛇米洛斯、原初元素。挖掘場：濕地：不滅的守護者、蔭牙、鹽脊。"
             "達拉然城：『墓地騎士』亞崔希斯、大法師之影、法力元素、法力吞噬者、秘法異象、魔化古樹、不穩定的哨兵。"},
    {"標題": "查核背景知識的草稿", "狀態": "待處理", "類型": "查核", "派給": "協作者", "發起者": "Claude", "優先": "中",
     "說明": "到「世界知識 → 背景知識」，篩選狀態是「草稿」的，一則一則對照來源查核，填「查核」開頭的五欄。查完草稿，有空再查已確認的。",
     "範圍": "背景知識資料庫，狀態＝草稿"},
]

# work orders added once to a 工作單 made before them
TASKS_LATER = [
    {"標題": "核對種族和職業在永恆有沒有改", "狀態": "待處理", "類型": "查核", "派給": "協作者", "發起者": "Claude", "優先": "高",
     "說明": "「種族」的陣營、出生地、可選職業，和「職業」的陣營限制，伺服器先填了經典版的資料。請查永恆有沒有改：有改的直接改欄位，"
             "在「填寫者」寫上名字，在「資料來源」連上依據；沒改的在「永恆」選「經典舊有」。",
     "範圍": "世界知識 → 種族、職業"},
    {"標題": "補地區的描述", "狀態": "待處理", "類型": "找資料", "派給": "協作者", "發起者": "Claude", "優先": "中",
     "說明": "「地區」裡的區域、主城、副本：補描述、等級範圍、陣營控制、氣候地形、別名、永恆。副本和戰場的「上層」請連到它所在的區域。",
     "範圍": "世界知識 → 地區"},
    {"標題": "把永恆自己的副本加進地區", "狀態": "待處理", "類型": "找資料", "派給": "協作者", "發起者": "Claude", "優先": "中",
     "說明": "沉沒之城、挖掘場：濕地、達拉然城這些副本不在遊戲資料裡。請在「地區」新增一列：名稱寫遊戲裡的繁中名稱，層級選副本，"
             "上層連到所在區域，永恆選永恆新增，附資料來源。",
     "範圍": "世界知識 → 地區"},
]

def _years(span) -> str:
    """An age's years as the guide says them: （0 到 6 年）, （25 年）, （26 年以後）; "" for none."""
    if not span:
        return ""
    a, b = span
    return f"（{a} 年以後）" if b is None else f"（{a} 年）" if a == b else f"（{a} 到 {b} 年）"


GUIDE = [
    ("p", "這一頁寫給一起整理魔獸永恆知識的協作者（另一個 AI 或人）。你不會碰到伺服器，只在 Notion 裡填資料；伺服器每 30 分鐘來讀一次，把你填的東西接進去。"),
    ("h", "你可以做的事"),
    ("b", "查核背景知識：在「世界知識 → 背景知識」填「查核」開頭的五欄。"),
    ("b", "幫背景知識分類：填類型、時代、誰會知道、永恆、年份，連上資料來源。"),
    ("b", "投稿新知識：在「知識投稿」新增一列，寫好之後勾「送出」。"),
    ("b", "驗證資料來源：在「資料來源」確認網站、授權和取得方式。"),
    ("b", "接工作單、開工作單：「工作單」裡派給「協作者」的是你的工作；你想到要做的事也可以開一張。"),
    ("h", "世界的骨架：地區、陣營、種族、職業、專業技能"),
    ("p", "在「世界知識」底下有五張表。伺服器先用遊戲資料建好每一列：地區有大陸、區域、主城、副本、戰場和它們的上層；種族有陣營、出生地、"
          "可選職業；職業有陣營限制。種族和職業先填的是經典版的資料，永恆有沒有改還要查。"),
    ("b", "伺服器的（改了會被改回來）：名稱、英文名、遊戲ID、出處、伺服器ID，和職業的「可選種族」（跟著種族的「可選職業」，要改請改種族那邊）。"),
    ("b", "協作者可以填：其他欄位，例如描述、別名、永恆、資料來源、來源網址、層級、上層、陣營控制、等級範圍、氣候地形、家鄉、出生地、可選職業、陣營限制。"
          "伺服器先填的也可以改，改了之後伺服器不會再蓋掉。請在「填寫者」寫上你的名字，伺服器用這個名字記是誰改的。"),
    ("b", "遊戲資料沒有的（例如永恆自己的副本、其他勢力），直接在表裡新增一列。「出處」會變成「協作者新增」，這一列的名稱和英文名也是你的。"),
    ("b", "農夫、旅店老闆、衛兵這類居民的「身分／營生」不是專業技能，之後會在虛擬居民那邊另外做，先不要放進專業技能。"),
    ("h", "背景知識的欄位：誰可以改"),
    ("b", "查核者填：查核結果、查核說明、建議改法、查核依據、查核者。"),
    ("b", "協作者可以填：類型、時代、誰會知道、永恆、年份、結束年份、年份確定性、資料來源、來源網址、相關地區、相關陣營、相關種族、"
          "相關職業、相關專業技能、遊戲ID。伺服器每一輪讀回去存，"
          "不會被同步蓋掉；只有站長在後台改了同一欄，才會換成站長的版本。"),
    ("b", "伺服器的（改了會被改回來）：標題、內容、狀態、種類、日期、關於、來源、寫的人、確認者、查核紀錄、版本、各種時間、伺服器ID、分類狀態、分類者。"
          "內容有錯請用查核欄位說，不要直接改。"),
    ("h", "補分類"),
    ("p", "每一則的「分類狀態」會顯示未分類、部分分類或已分類（類型、時代、誰會知道、永恆四欄都有填才算已分類）。"
          "篩選「未分類」就是還沒補的；「分類者」是最後補分類的人。伺服器會留下每一次改分類的紀錄：改了哪一欄、從什麼改成什麼、誰改的、什麼時候。"
          "改分類時請在「查核者」寫上你的名字，伺服器用這個名字記是誰改的。"),
    ("b", "年份：以黑暗之門開啟那年當 0 年，之前是負數。持續一段時間的事，結束那年寫在「結束年份」。「年份確定性」選確定、大約、推測或不確定。"),
    ("b", "時代：從固定的選項選一個（依「永恆的時間線定位」的結論）。年份以黑暗之門開啟那年當 0 年："
          + "、".join(e + _years(_lore.ERA_YEARS.get(e)) for e in _lore.ERAS)
          + "。永恆停在原版的第一年（約 25 年），從這裡開始是自己的時間線；「原歷史未來」是原本的歷史裡之後才發生、永恆裡還沒發生的事，居民不會知道。"
          "選項不夠用請開工作單說，不要自己加選項：不在清單裡的值伺服器不會收。"),
    ("b", "資料來源：連到「資料來源」裡的一筆或多筆。「來源網址」放最能證明這則內容的那一頁（深層連結），不要放網站首頁。"
          "伺服器會先依網址猜一個資料來源，猜錯了直接改。"),
    ("b", "相關地區、相關陣營、相關種族、相關職業、相關專業技能：連到五張表裡這則知識講到的列。伺服器會先依「關於」的名字猜，猜錯了直接改。"),
    ("b", "遊戲ID：五張表以外的東西（首領和其他 NPC、任務、物品、物件），寫成 npc:4829、quest:10、item:723、object:31，用頓號分開。"
          "伺服器會先依名字到遊戲資料裡找，同名太多的不會填。"),
    ("h", "查核背景知識"),
    ("p", "只填這五欄：查核結果、查核說明、建議改法、查核依據、查核者。"),
    ("b", "正確：內容和來源對得上。伺服器會把這則改成「已確認」，並在「確認者」記下你的名字。"),
    ("b", "需要修改：有錯。在「查核說明」寫哪裡錯，在「建議改法」寫應該怎麼寫。旁白會先不用這則，等站長決定怎麼改。"),
    ("b", "只有來源說明要改、內容本身沒錯的，請標「正確」，在「建議改法」寫來源要怎麼改。伺服器只改來源時，版本、確認和查核都會保留，不用再查一次。"),
    ("b", "有疑問：不確定對不對。寫下疑問的地方。旁白一樣先不用。"),
    ("b", "無法查證：找不到可以對照的來源。"),
    ("p", "「查核依據」寫你根據哪裡查的（網址、頁面名稱）；「查核者」寫你的名字，例如哪個 AI。內容被修改之後，這五欄會自動清回「未查核」，請再查一次。"
          "每一次查核伺服器都會留紀錄，包括查的是第幾版。"),
    ("h", "投稿新知識"),
    ("b", "標題、內容：用繁體中文、白話寫，幾句話就好，不要整段翻譯原文。"),
    ("b", "關於：遊戲裡顯示的繁中名稱（首領、副本、區域、人物），可以填好幾個。伺服器靠這些名字把知識對到玩家的紀錄。"),
    ("b", "類型、時代、誰會知道、永恆、年份、相關地區（等五欄）、遊戲ID：分類用，和背景知識的同名欄位一樣。「誰會知道」是給虛擬居民用的：常識是大家都知道，在地是住在附近的人才知道，專業是特定職業或陣營才知道，祕密是只有少數人知道。"),
    ("b", "種類、日期：遊戲裡有日期的活動才選「活動」，日期寫 2026-12-09 或只寫月份 2027-03；"
          "固定週期的活動寫「每週日」「每週日 14:00」或「每月第1個週日」。"),
    ("b", "資料來源、來源網址、來源說明、授權：一定要有來源。資料來源可以連多筆；來源網址放最能證明這則內容的那一頁。沒有來源的投稿會被退回。"),
    ("b", "寫好之後勾「送出」。伺服器收下後，「處理狀態」會變成「已收成草稿」，並填上伺服器筆記ID；之後這則會出現在背景知識，請改用查核欄位修正它。被退回的會在「處理說明」寫原因，改好之後把處理狀態改回「待處理」就會再收一次。"),
    ("h", "居民卡（虛擬居民）"),
    ("p", "「虛擬居民 → 居民卡」是之後會在遊戲世界裡說話的居民，一位一列，先做閃金鎮和十字路口當試點。名字、陣營、等級、給的任務來自遊戲資料；"
          "個性、說話方式、口頭禪、作息、人際、心事、會聊的話題是照他在任務裡說的話寫的草稿（每列內頁有原文）。"),
    ("b", "查核方式和背景知識一樣，只填「查核」開頭的五欄（草稿也可以直接改，見後面「居民卡：新增一張、改草稿」）。正確：寫得像遊戲裡的他，沒有和遊戲或背景知識矛盾。需要修改：在「建議改法」寫要怎麼改。"),
    ("b", "特別看：人際裡提到的人名是不是遊戲裡的譯名、關係是不是任務裡看得出來的；口頭禪是不是自己的話，不是照抄任務原文。"),
    ("b", "名字、英文名、NPC ID、陣營、等級、給的任務、狀態、版本是伺服器的，改了會被改回來。"),
    ("h", "遊戲內文字（唯讀）"),
    ("p", "「世界知識 → 遊戲內文字」是玩家在遊戲裡實際看到的文字：NPC 說的話、對話視窗、任務說明、交任務時說的話、書本和牌匾、NPC 頭銜，"
          "還有在哪個區域、小地區看到的。這是最可靠的譯名來源：人名、地名、種族名請以這裡的寫法為準。"),
    ("b", "可以篩選種類、區域、NPC ID、任務ID，或用 Notion 的搜尋找一段字。"),
    ("b", "查核或投稿用到它時，在「查核依據」或「來源說明」寫「遊戲內文字 #伺服器ID」，例如「遊戲內文字 #123」。"),
    ("b", "這張表只有伺服器會寫，不要改；改了不會讀回伺服器。表上的文字只有玩家看過的才有，會隨著大家玩慢慢變多。"),
    ("h", "規則"),
    ("b", "永恆是獨立的時間線：燃燒的遠征之後的劇情不要寫進來；不確定屬於哪個時代就在「時代」選不確定。"),
    ("b", "Wowhead 只能一筆一筆人工查，不要整批抓。其他網站也是：看授權和使用條款，不要整站爬。"),
    ("b", "不確定的事寫成不確定，不要猜。猜的內容比沒有內容更糟。"),
    ("b", "你開的工作單請把狀態設成「待核准」，站長同意之後才會開始做。"),
    ("h", "工作單的狀態"),
    ("p", "待核准 → 待處理 → 進行中 → 待驗收 → 完成（或退回）。做完請把結果寫在「結果」，狀態改成「待驗收」。"),
]

ORIGIN = {"game": "遊戲資料", "seed": "固定清單", "notion": "協作者新增"}

# 遊戲內文字: only the server writes it, slowly — at most this many rows made and changed in one round
GT_NEW, GT_CHANGED = 150, 50
# 背景知識 rows changed, at most, in a round (new rows are not counted): a changed row is several requests, and a round
# that ran for hours would read the checkers' answers only that often; the rest go in the next round
LORE_CHANGED = 300
GT_HOW = {"say": "說", "yell": "大喊", "emote": "動作", "whisper": "密語", "party": "隊伍", "boss_emote": "首領動作",
          "boss_whisper": "首領密語"}
GAMETEXT_PROPS = {
    "文字": {"title": {}},
    "種類": _sel(*_gt.KINDS.values(), colors=["blue", "green", "purple", "orange", "yellow", "brown", "pink", "gray", "red"]),
    "說法": _sel(*GT_HOW.values()),
    "誰說的": {"rich_text": {}},
    "NPC ID": {"number": {}},
    "任務": {"rich_text": {}},
    "任務ID": {"number": {}},
    "書名": {"rich_text": {}},
    "頁": {"number": {}},
    "區域": {"rich_text": {}},
    "小地區": {"rich_text": {}},
    "看到次數": {"number": {}},
    "第一次看到": {"date": {}},
    "最後看到": {"date": {}},
    "伺服器ID": {"rich_text": {}},
}
GAMETEXT_ABOUT = ("遊戲裡的人說的話和寫的字，由玩家的插件記下來：NPC 說的話、對話視窗、任務說明和交任務時說的話、書本和牌匾、NPC 頭銜。"
                  "同一段文字只有一列。玩家的角色名都換成了 $N。這張表是唯讀的：伺服器是正本，在這裡改的內容不會讀回伺服器，"
                  "這一列下次更新時會被蓋掉。引用時寫「遊戲內文字 #伺服器ID」。")


def entity_specs(kind: str, origin: str = "game") -> Dict[str, Tuple[str, str, Any]]:
    """The columns of a table of the five that either side may fill: column -> (field, type, the kind a link leads to).
    A row a collaborator added is theirs whole: its name and English name too."""
    out = {col: (f, typ, extra if typ == "link" else "sources" if typ == "sources" else extra)
           for f, (col, typ, extra) in _ent.FIELDS[kind].items()}
    if origin == "notion":
        out = {"名稱": ("name", "text", None), "英文名": ("name_en", "text", None), **out}
    return out


def entity_columns(kind: str) -> Dict[str, dict]:
    cols = {"名稱": {"title": {}}, "英文名": {"rich_text": {}}, "遊戲ID": {"number": {}},
            "出處": _sel(*ORIGIN.values(), colors=["blue", "gray", "purple"]), "伺服器ID": {"rich_text": {}}}
    if kind == "class":
        cols["可選種族"] = {"relation": "race"}            # as the races say: the server's
    for col, (f, typ, extra) in entity_specs(kind).items():
        cols[col] = ({"rich_text": {}} if typ == "text" else _sel(*extra) if typ == "select" else
                     {"relation": extra} if typ in ("link", "sources") else {"url": {}})
    cols["填寫者"] = {"rich_text": {}}                    # who filled the row in: read to say who, never written
    cols["最後更新"] = {"last_edited_time": {}}
    return cols


ENTITY_DBS = [(k, "world", title, icon, about + " 名稱、英文名、遊戲ID、出處、伺服器ID" + ("、可選種族" if k == "class" else "")
               + "是伺服器的（協作者新增的列，名稱和英文名是協作者的）；其他欄協作者可以填，伺服器讀回去存，不會蓋掉。改的時候在「填寫者」寫上名字。",
               entity_columns(k), None) for k, title, icon, about in _ent.KINDS]

RESIDENT_PROPS = {
    "名字": {"title": {}},
    "英文名": {"rich_text": {}},
    "NPC ID": {"number": {}},
    "城鎮": {"relation": "region"},
    "陣營": _sel("聯盟", "部落", "中立", "敵對", colors=["blue", "red", "gray", "default"]),
    "身分": {"rich_text": {}},
    "等級": {"number": {}},
    "個性": {"rich_text": {}},
    "說話方式": {"rich_text": {}},
    "口頭禪": {"rich_text": {}},
    "作息": {"rich_text": {}},
    "人際": {"rich_text": {}},
    "心事": {"rich_text": {}},
    "會聊的話題": {"rich_text": {}},
    "給的任務": {"rich_text": {}},
    "狀態": _sel("已確認", "草稿", colors=["green", "yellow"]),
    "版本": {"number": {}},
    "寫的人": {"rich_text": {}},
    "查核紀錄": {"rich_text": {}},
    "伺服器ID": {"rich_text": {}},
    "更新時間": {"date": {}},
}
RESIDENT_ABOUT = ("虛擬居民的角色卡，一位居民一列。名字、英文名、NPC ID、陣營、等級、給的任務來自遊戲資料；個性、說話方式、口頭禪、作息、人際、"
                  "心事、會聊的話題是照遊戲裡他說的話（每列內頁）寫的草稿。伺服器的欄位改了會被改回來；要修正請用「查核」開頭的五欄，和背景知識一樣。")

DBS = [  # key, the part it is under, title, icon, description, columns, rows it starts with
    ("tasks", "collab", "工作單", "📋", "誰要做什麼。派給「協作者」的是協作者的工作；協作者開的單先設成「待核准」。", TASK_PROPS, TASKS),
    ("sources", "collab", "資料來源", "🔗", "知識可以從哪裡來、用什麼條件。「待驗證」的還沒有人查證過。", SOURCE_PROPS, SOURCES),
    ("submissions", "collab", "知識投稿", "✍️", "協作者找到的知識。寫好勾「送出」，伺服器會收成背景知識的草稿。"
     "處理狀態、伺服器筆記ID、處理說明是伺服器填的，其他欄是協作者的。", SUB_PROPS, None),
    *ENTITY_DBS,
    ("lore", "world", "背景知識", "📜", LORE_ABOUT, {**LORE_PROPS, **SHARED_PROPS, **CHECK_PROPS}, None),
    ("gametext", "world", "遊戲內文字", "💬", GAMETEXT_ABOUT, GAMETEXT_PROPS, None),
    ("residents", "residents", "居民卡", "🧑", RESIDENT_ABOUT, {**RESIDENT_PROPS, **CHECK_PROPS}, None),
]


class NotionError(Exception):
    def __init__(self, status: int, code: str = "", message: str = ""):
        super().__init__(f"{status} {code}: {message}".strip())
        self.status, self.code, self.message = status, code, message


def page_id(text: str) -> Optional[str]:
    """The 32-character ID in a page's link or ID, with or without dashes; None when there is none."""
    m = re.findall(r"[0-9a-fA-F]{32}", (text or "").replace("-", ""))
    return m[-1].lower() if m else None


def bare(nid: str) -> str:
    return (nid or "").replace("-", "").lower()


def settings() -> Tuple[str, Optional[str]]:
    return os.environ.get("AH_NOTION_TOKEN", "").strip(), page_id(os.environ.get("AH_NOTION_PAGE", ""))


class Client:
    """Notion's API, one request at a time, at least `gap` seconds apart. `send(method, url, headers, body)`
    gives (status, headers, json); left out, it is httpx."""

    def __init__(self, token: str, gap: float = GAP, send: Optional[Callable] = None,
                 sleep: Callable = time.sleep, clock: Callable = time.monotonic):
        self.token, self.gap, self.sleep, self.clock = token, gap, sleep, clock
        self.send = send or self._httpx
        self.last = None
        self.lock = threading.Lock()
        self.calls = 0

    @staticmethod
    def _httpx(method, url, headers, body):
        import httpx
        r = httpx.request(method, url, headers=headers, json=body, timeout=30)
        try:
            data = r.json()
        except ValueError:
            data = {}
        return r.status_code, r.headers, data

    def __call__(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}", "Notion-Version": VERSION, "Content-Type": "application/json"}
        busy = trouble = 0
        with self.lock:
            while True:
                if self.last is not None:
                    wait = self.gap - (self.clock() - self.last)
                    if wait > 0:
                        self.sleep(wait)
                self.last = self.clock()
                self.calls += 1
                try:
                    status, head, data = self.send(method, API + path, headers, body)
                except Exception as e:               # the network: tried again a little later, then given up
                    trouble += 1
                    if trouble > 3:
                        raise NotionError(0, "network", type(e).__name__)
                    self.sleep(30)
                    continue
                if status == 429 and busy < 6:       # too many: as long as Notion asks
                    busy += 1
                    try:
                        self.sleep(max(1.0, float((head or {}).get("Retry-After", 30))))
                    except (TypeError, ValueError):
                        self.sleep(30)
                    continue
                if status >= 500 and trouble < 3:
                    trouble += 1
                    self.sleep(30)
                    continue
                if status >= 400:
                    raise NotionError(status, (data or {}).get("code", ""), (data or {}).get("message", ""))
                return data or {}


# ---------------------------------------------------------------------- building and reading what Notion holds
def _text(s: str, link: Optional[str] = None) -> List[dict]:
    s = s or ""
    out = []
    for i in range(0, len(s), CHUNK):
        t = {"content": s[i:i + CHUNK]}
        if link:
            t["link"] = {"url": link}
        out.append({"type": "text", "text": t})
    return out[:100]


def _para(s: str) -> dict:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": _text(s)}}


def _heading(s: str) -> dict:
    return {"object": "block", "type": "heading_2", "heading_2": {"rich_text": _text(s)}}


def _bullet(s: str, link: Optional[str] = None, rest: str = "") -> dict:
    rich = _text(s, link) + (_text(rest) if rest else [])
    return {"object": "block", "type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rich}}


def _blocks(spec: List[Tuple[str, str]]) -> List[dict]:
    return [{"p": _para, "h": _heading, "b": _bullet}[k](s) for k, s in spec]


def _hash(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def _option(name: str) -> str:
    return " ".join(str(name).replace(",", "，").split())[:100]


URL = re.compile(r"https?://\S+")


def props(columns: Dict[str, dict], values: Dict[str, Any]) -> Dict[str, dict]:
    """Plain values ({"狀態": "草稿", "關於": [..], "版本": 3}) as Notion's properties, by the columns' types."""
    out = {}
    for name, v in values.items():
        kind = next(iter(columns[name]))
        if kind == "title":
            out[name] = {"title": _text(str(v or ""))}
        elif kind == "rich_text":
            out[name] = {"rich_text": _text(str(v or ""))}
        elif kind == "select":
            out[name] = {"select": {"name": v} if v else None}
        elif kind == "multi_select":
            out[name] = {"multi_select": [{"name": _option(x)} for x in (v or [])]}
        elif kind == "number":
            out[name] = {"number": v}
        elif kind == "url":
            out[name] = {"url": v or None}
        elif kind == "checkbox":
            out[name] = {"checkbox": bool(v)}
        elif kind == "date":
            out[name] = {"date": {"start": v} if v else None}
        elif kind == "relation":
            out[name] = {"relation": [{"id": x} for x in (v or [])]}
    return out


def plain(p: dict) -> Any:
    """A property as Notion gives it back, as a plain value."""
    kind = p.get("type") or next((k for k in p if k not in ("id", "type")), None)
    v = p.get(kind)
    if kind in ("title", "rich_text"):
        return "".join(t.get("plain_text") or (t.get("text") or {}).get("content", "") for t in (v or []))
    if kind == "select":
        return (v or {}).get("name", "") if v else ""
    if kind == "multi_select":
        return [o.get("name") for o in (v or [])]
    if kind == "date":
        return (v or {}).get("start") if v else None
    if kind == "relation":
        return [bare(o.get("id", "")) for o in (v or [])]
    return v


def _kind(p: dict) -> Optional[str]:
    """A column's kind as Notion gives its schema (rich_text, select, …)."""
    return p.get("type") or next((k for k in p if k not in ("id", "name", "type", "description")), None)


def _norm(col: str, v: Any) -> Any:
    """A shared column's plain value in one form, to tell whether it changed: text "" when empty, a number or None,
    a relation's IDs in order, an address or None."""
    return _norm_spec(SHARED_PROPS[col], v)


def _norm_spec(spec: dict, v: Any) -> Any:
    kind = next(iter(spec))
    if kind == "relation":
        return sorted(bare(x) for x in (v or []))
    if kind == "number":
        return None if v is None else (int(v) if isinstance(v, float) and v.is_integer() else v)
    if kind == "url":
        return v or None
    return v or ""


def _norm_ent(typ: str, v: Any) -> Any:
    """A column of the five tables, in one form (as _norm)."""
    if typ in ("link", "sources"):
        return sorted(bare(x) for x in (v or []))
    if typ == "url":
        return v or None
    return v or ""


def _blank(typ: str) -> Any:
    return [] if typ in ("link", "sources") else None if typ == "url" else ""


def _to_col(spec: dict, field: str, v: Any, ctx: Dict[str, Any]) -> Any:
    """A note's value (lists as lists) as its shared column holds it, in _norm's form: links as the rows' IDs in Notion."""
    if "relation" in spec:
        out = ctx["out"].get(spec["relation"], {})
        return sorted(out[x] for x in (v or []) if x in out)
    if field == "game_ids":
        return "、".join(v or [])
    return _norm_spec(spec, v)


def _from_col(spec: dict, field: str, now: Any, ctx: Dict[str, Any]) -> Any:
    """A shared column's value (in _norm's form) as the note keeps it: links as the server's names or IDs."""
    if "relation" in spec:
        back = ctx["back"].get(spec["relation"], {})
        return [back[i] for i in now if i in back]
    if field == "game_ids":
        return [f"{a}:{b}" for a, b in _ent.GAME_ID.findall(now or "")]
    if field == "source_url":
        return "" if now is None else now
    return now


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return sorted(bare(x) for x in (a or [])) == sorted(bare(x) for x in (b or []))
    return (a if a not in ("", None) else None) == (b if b not in ("", None) else None)


def _domain(url: str) -> str:
    m = re.match(r"https?://([^/?#\s]+)", url or "")
    return m[1].lower().removeprefix("www.") if m else ""


def row_values(row: dict) -> Dict[str, Any]:
    return {k: plain(p) for k, p in (row.get("properties") or {}).items()}


class Sync:
    VIA = "notion"                 # what is read back is logged as come from here

    def __init__(self, db: Callable, api: Callable, root: str, kept: Optional[Dict[str, Callable]] = None,
                 ents: Optional[Dict[str, Any]] = None, people: Optional[Dict[str, Any]] = None, one_way: bool = False):
        self.db, self.api, self.root, self.kept, self.ents, self.people = db, api, bare(root), kept or {}, ents or {}, people or {}
        # one way: sent to, never read back (the collaborator works on the self-hosted platform instead, mira.py)
        self.one_way = one_way
        with db() as conn:
            conn.executescript(SCHEMA)
            have = dbconn.columns(conn, "notion_sync")
            # what the row's check columns were when last read, and the note's version then; what its shared columns were last sent as
            for col, kind in (("check_hash", "TEXT"), ("check_version", "INTEGER"), ("shared", "TEXT")):
                if col not in have:
                    conn.execute(f"ALTER TABLE notion_sync ADD COLUMN {col} {kind}")
            self.refile(conn)

    @staticmethod
    def filing_of(v: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
        """What a submission (its columns as plain values) says a note is filed under, what is not right left out.
        ctx: the rows of the linked databases (Sync.maps)."""
        out = {}
        for col, field in SHARED.items():
            if col not in v:
                continue
            x = v[col]
            if field in _lore.LISTS:
                x = _from_col(SHARED_PROPS[col], field, _norm(col, x), ctx)
                if not x:
                    continue                         # none named: guessed from its names and addresses
            if field == "source_url" and not x:
                continue
            try:
                if _lore.meta_value(field, x) is not None:
                    out[field] = x
            except ValueError:
                pass
        return out

    def refile(self, conn) -> None:
        """Notes taken in from submissions before notes kept what they are filed under: what the submission said, put on
        the note where the note says nothing yet."""
        for r in conn.execute("SELECT s.note_id, s.data FROM lore_submissions s JOIN lore_notes n ON n.id=s.note_id "
                              "WHERE n.topic IS NULL AND n.known_by IS NULL AND n.forever IS NULL AND n.era IS NULL").fetchall():
            v = json.loads(r["data"])
            got = {f: x for f, x in self.filing_of(v, {"out": {}, "back": {}}).items() if f not in _lore.LISTS and f != "source_url"}
            if got:
                try:
                    _lore.set_meta(conn, r["note_id"], got, (v.get("投稿者") or "協作者").strip()[:80], "submission")
                except ValueError:
                    pass

    # ------------------------------------------------------------------ state kept on the server
    def get(self, key: str) -> Optional[str]:
        with self.db() as conn:
            r = conn.execute("SELECT value FROM notion_state WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None

    def put(self, key: str, value: str) -> None:
        with self.db() as conn:
            conn.execute(dbconn.upsert("notion_state", ("key", "value"), ("key",)), (key, value))

    # ------------------------------------------------------------------ pages and blocks
    def children(self, block: str) -> List[dict]:
        out, cursor = [], None
        while True:
            q = f"/blocks/{block}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            r = self.api("GET", q)
            out += r.get("results", [])
            if not r.get("has_more"):
                return out
            cursor = r.get("next_cursor")

    def query(self, dbid: str, since: Optional[str]) -> List[dict]:
        """The rows of a database edited at or after `since` (all of them without it)."""
        out, cursor = [], None
        while True:
            body: Dict[str, Any] = {"page_size": 100}
            if since:
                body["filter"] = {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": since}}
            if cursor:
                body["start_cursor"] = cursor
            r = self.api("POST", f"/databases/{dbid}/query", body)
            out += r.get("results", [])
            if not r.get("has_more"):
                return out
            cursor = r.get("next_cursor")

    def replace_body(self, block: str, blocks: List[dict]) -> None:
        for b in self.children(block):
            if b.get("type") in ("child_page", "child_database"):
                continue                             # never a part's own pages
            try:
                self.api("DELETE", f"/blocks/{b['id']}")
            except NotionError as e:
                if e.status != 404:
                    raise
        for i in range(0, len(blocks), 100):
            self.api("PATCH", f"/blocks/{block}/children", {"children": blocks[i:i + 100]})

    def find(self, kids: List[dict], key: str, title: str, kind: str) -> Optional[str]:
        """The part's page (or database) under its parent: the one made before, else one with its title."""
        here = {bare(k["id"]): k for k in kids if k.get("type") == kind}
        was = self.get(key)
        if was and bare(was) in here:
            return bare(was)
        for nid, k in here.items():
            if (k.get(kind) or {}).get("title") == title:
                return nid
        return None

    def page(self, kids: List[dict], parent: str, key: str, title: str, icon: str, intro: Optional[List[dict]]) -> Tuple[str, bool]:
        nid = self.find(kids, f"page:{key}", title, "child_page")
        made = not nid
        if made:
            body = {"parent": {"page_id": parent}, "icon": {"type": "emoji", "emoji": icon},
                    "properties": {"title": {"title": _text(title)}}}
            if intro:
                body["children"] = intro
            nid = bare(self.api("POST", "/pages", body)["id"])
        self.put(f"page:{key}", nid)
        return nid, made

    def structure(self) -> Dict[str, str]:
        kids = self.children(self.root)
        ids = {}
        for key, title, icon, intro in SECTIONS:
            ids[key], made = self.page(kids, self.root, key, title, icon, [_para(s) for s in intro] if intro else None)
            if made and key == "status":
                self.put("status_hash", "")          # a new page: written again whatever changed
        under = {k: self.children(ids[k]) for k in {d[1] for d in DBS}}
        ids["guide"], made = self.page(under["collab"], ids["collab"], "guide", "給協作者的說明", "📝", None)
        if made or self.get("guide_hash") != _hash(GUIDE):
            self.replace_body(ids["guide"], _blocks(GUIDE))
            self.put("guide_hash", _hash(GUIDE))
        made = set()
        for key, parent, title, icon, about, columns, seed in DBS:
            dbid = self.find(under[parent], f"db:{key}", title, "child_database")
            if not dbid:                             # its links are put in below, once every database is there
                dbid = bare(self.api("POST", "/databases", {
                    "parent": {"type": "page_id", "page_id": ids[parent]}, "icon": {"type": "emoji", "emoji": icon},
                    "title": _text(title), "description": _text(about),
                    "properties": {k: v for k, v in columns.items() if "relation" not in v}})["id"])
                self.drop(key)                       # a new database: every row goes in again
                self.put(f"read:{key}", "")
                for values in (seed or []) + (TASKS_LATER if key == "tasks" else []):
                    self.api("POST", "/pages", {"parent": {"database_id": dbid}, "properties": props(columns, values)})
                if key == "tasks":
                    self.put("seeded:tasks", "2")
                made.add(key)
            self.put(f"db:{key}", dbid)
            ids[key] = dbid
        for key, parent, title, icon, about, columns, seed in DBS:
            dbid = ids[key]
            columns = {k: ({"relation": {"database_id": ids[v["relation"]], "type": "single_property", "single_property": {}}}
                           if isinstance(v.get("relation"), str) else v) for k, v in columns.items()}
            if key == "tasks" and self.get("seeded:tasks") != "2":
                for values in TASKS_LATER:           # work orders newer than the 工作單
                    self.api("POST", "/pages", {"parent": {"database_id": dbid}, "properties": props(columns, values)})
                self.put("seeded:tasks", "2")
            if key in made and not any("relation" in v for v in columns.values()):
                continue                             # just made with every column it has
            have = self.api("GET", f"/databases/{dbid}").get("properties", {})
            missing = {k: v for k, v in columns.items() if k not in have and "title" not in v}
            # a column of another kind than it should be (時代 was words before its choices were fixed): made that kind,
            # and its values sent again, as Notion may not keep them through the change
            turned = [k for k, v in columns.items() if k in have and "title" not in v and _kind(have[k]) != next(iter(v))]
            missing.update({k: columns[k] for k in turned})
            for k, v in columns.items():         # a choice new here is added to a select column (the ones it had kept)
                if k in have and "select" in v and "select" in have[k]:
                    old = (have[k]["select"] or {}).get("options") or []
                    new = [o for o in v["select"]["options"] if o["name"] not in {x.get("name") for x in old}]
                    if new:
                        missing[k] = {"select": {"options": old + new}}
            if missing:                          # a column taken away (or new here) is put in
                self.api("PATCH", f"/databases/{dbid}", {"properties": missing})
            if turned and key == "lore":
                self.resend(turned)
        return ids

    def resend(self, cols: List[str]) -> None:
        """The shared columns named sent again on every row of 背景知識, as if never sent: what was read back from them is
        on the notes already, so each row gets the note's value."""
        with self.db() as conn:
            for r in conn.execute("SELECT local_id, shared FROM notion_sync WHERE kind='lore'").fetchall():
                sent = {c: x for c, x in json.loads(r["shared"] or "{}").items() if c not in cols}
                conn.execute("UPDATE notion_sync SET shared=? WHERE kind='lore' AND local_id=?", (json.dumps(sent, ensure_ascii=False), r["local_id"]))

    def drop(self, key: str) -> None:
        with self.db() as conn:
            if key in _ent.NAMES:
                conn.execute("DELETE FROM notion_sync WHERE kind='entity' AND local_id LIKE ?", (key + ":%",))
            else:
                conn.execute("DELETE FROM notion_sync WHERE kind=?", (key,))

    def me(self) -> str:
        """Who this integration is in Notion: rows it edited last were not changed by anyone else."""
        who = self.get("bot")
        if not who:
            who = bare(self.api("GET", "/users/me").get("id", ""))
            self.put("bot", who)
        return who

    # ------------------------------------------------------------------ reading back
    def read(self, key: str, dbid: str) -> List[dict]:
        """Rows edited since the last look (a backup kept of each of Notion's own databases); the look moves on."""
        since = self.get(f"read:{key}") or None
        rows = self.query(dbid, since)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            for r in rows:
                if key == "sources":
                    self.renamed(conn, bare(r["id"]), row_values(r).get("名稱") or "")
                if key in ("tasks", "sources", "submissions"):
                    conn.execute(dbconn.upsert("notion_rows", ("db", "notion_id", "data", "edited_at", "read_at"), ("db", "notion_id")),
                                 (key, bare(r["id"]), json.dumps(row_values(r), ensure_ascii=False), r.get("last_edited_time"), stamp))
        last = max([r.get("last_edited_time") or "" for r in rows] + [since or ""])
        if last:
            self.put(f"read:{key}", last)
        return rows

    @staticmethod
    def renamed(conn, nid: str, name: str) -> None:
        was = conn.execute("SELECT data FROM notion_rows WHERE db='sources' AND notion_id=?", (nid,)).fetchone()
        old = (json.loads(was["data"]).get("名稱") or "") if was else ""
        if not old or not name or old == name:
            return
        for n in conn.execute("SELECT id, source_names FROM lore_notes WHERE source_names LIKE ?", (f"%{old}%",)).fetchall():
            names = json.loads(n["source_names"])
            if old in names:
                _lore.set_meta(conn, n["id"], {"source_names": [name if x == old else x for x in names]}, "伺服器（來源改名）", "notion")

    def sources(self) -> List[Tuple[str, str, str]]:
        """The rows of 資料來源 as last read: (ID, name, address)."""
        with self.db() as conn:
            rows = conn.execute("SELECT notion_id, data FROM notion_rows WHERE db='sources' ORDER BY read_at, notion_id").fetchall()
        out = []
        for r in rows:
            d = json.loads(r["data"])
            if d.get("名稱"):
                out.append((r["notion_id"], d["名稱"], d.get("網址") or ""))
        return out

    def read_checks(self, rows: List[dict], report: dict) -> None:
        """What checkers wrote in 背景知識: each new answer kept and acted on (lore.check); a server column changed
        by someone else is sent again."""
        from . import lore
        bot = self.me()
        with self.db() as conn:
            kept = {r["notion_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='lore'")}
        for r in rows:
            was = kept.get(bare(r["id"]))
            if not was or was["props_hash"] == "removed":
                continue
            v = row_values(r)
            got = {k: v.get(k) or "" for k in CHECK_EMPTY}
            got["查核結果"] = got["查核結果"] or "未查核"
            h = _hash(got)
            with self.db() as conn:
                n = conn.execute("SELECT * FROM lore_notes WHERE id=?", (was["local_id"],)).fetchone()
                if not n:
                    continue
                seen = v.get("版本")
                if h != (was["check_hash"] or _hash(CHECK_EMPTY)) and isinstance(seen, (int, float)) and seen < n["version"]:
                    # checked on a version the server has since rewritten, before the new one reached Notion: it is not
                    # an answer for the text as it is now; the row's check columns are set back when the new text goes
                    conn.execute("UPDATE notion_sync SET check_version=? WHERE kind='lore' AND local_id=?", (int(seen), n["id"]))
                    report["checks_outdated"] = report.get("checks_outdated", 0) + 1
                elif h != (was["check_hash"] or _hash(CHECK_EMPTY)):
                    if got["查核結果"] != "未查核":
                        lore.check(conn, n["id"], got["查核結果"], got["查核說明"], got["建議改法"], got["查核依據"],
                                   got["查核者"], via=self.VIA)
                        report["checks"] += 1
                    conn.execute("UPDATE notion_sync SET check_hash=?, check_version=? WHERE kind='lore' AND local_id=?",
                                 (h, n["version"] if got["查核結果"] != "未查核" else None, n["id"]))
                if bare(((r.get("last_edited_by") or {}).get("id")) or "") != bot:
                    # someone else edited the row: what they changed in the shared columns is kept on the note;
                    # if they changed the server's columns, those go back as they were
                    sent = json.loads(was["shared"]) if was.get("shared") else {}
                    ctx = self.context()
                    who = got["查核者"] or "協作者"
                    back = False
                    for col, field in SHARED.items():
                        now = _norm(col, v.get(col))
                        if col not in v or now == sent.get(col, _norm(col, None)):
                            continue
                        x = _from_col(SHARED_PROPS[col], field, now, ctx)
                        try:
                            if _lore.set_meta(conn, n["id"], {field: x}, who, self.VIA):
                                report["filings"] += 1
                            sent[col] = now
                        except ValueError:            # not a value it may have: put back as the note has it
                            back = True
                    conn.execute("UPDATE notion_sync SET shared=? WHERE kind='lore' AND local_id=?",
                                 (json.dumps(sent, ensure_ascii=False), n["id"]))
                    if back:
                        conn.execute("UPDATE notion_sync SET shared='{}' WHERE kind='lore' AND local_id=?", (n["id"],))
                    n = conn.execute("SELECT * FROM lore_notes WHERE id=?", (n["id"],)).fetchone()
                    mine = self.lore_values(dict(n), ctx)
                    if any(v.get(k) != x for k, x in mine.items() if LORE_PROPS[k] != {"date": {}}):
                        conn.execute("UPDATE notion_sync SET props_hash='' WHERE kind='lore' AND local_id=?", (n["id"],))

    def read_submissions(self, report: dict) -> None:
        """Submissions ticked 送出 and not taken in yet: each a draft note, or turned back with why. Taken from the copy
        kept of every row (notion_rows), not only from the rows the last look found edited: a round that stopped after
        reading them (the look had moved on) leaves them waiting, and the next one takes them."""
        from fastapi import HTTPException
        from . import lore
        write = self.kept.get("write")
        if not write:
            return
        with self.db() as conn:
            done = {r[0]: r[1] for r in conn.execute("SELECT notion_id, note_id FROM lore_submissions WHERE note_id IS NOT NULL")}
            kept = conn.execute("SELECT notion_id, data FROM notion_rows WHERE db='submissions' ORDER BY edited_at, notion_id").fetchall()
        for nid, data in kept:
            v = json.loads(data)
            if not v.get("送出") or (v.get("處理狀態") or "待處理") != "待處理":
                continue
            if nid in done:                          # taken in by a round that stopped before it said so: said now
                self.told(nid, v, {"處理狀態": "已收成草稿", "伺服器筆記ID": done[nid], "處理說明": TAKEN})
                continue
            title, text = " ".join((v.get("標題") or "").split()), (v.get("內容") or "").strip()
            about = [a for a in (v.get("關於") or []) if a] or ([title] if title else [])
            source = " ".join(x for x in ((v.get("來源說明") or "").strip(), (v.get("來源網址") or "").strip(),
                                          f"（{v['授權'].strip()}）" if (v.get("授權") or "").strip() else "") if x)
            why = ("沒有標題" if not title else "沒有內容" if not text else "沒有來源（來源網址或來源說明）" if not source
                   else "標題超過 120 字" if len(title) > 120 else "內容超過 4000 字" if len(text) > 4000 else None)
            why = why or self.name_problem(about, title)
            note = None
            if not why:
                on = (v.get("日期") or "").strip()
                meta = self.filing_of(v, self.context())
                try:
                    note = write(lore.NoteIn(title=title, text=text, about=about[:20], sources=[source[:500]],
                                             by=(v.get("投稿者") or "").strip()[:80] or "協作者",
                                             kind="event" if v.get("種類") == "活動" else "basic",
                                             on=on if re.fullmatch(_lore.ON, on) else None, **meta), "協作者")
                except HTTPException as e:
                    why = str(e.detail)
                except ValueError as e:              # the note's own checks (lengths, the day's form)
                    why = str(e)[:300]
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.db() as conn:
                conn.execute(dbconn.upsert("lore_submissions", ("notion_id", "note_id", "data", "taken_at"), ("notion_id",)),
                             (nid, note["id"] if note else None, json.dumps(v, ensure_ascii=False), stamp))
            if note:
                report["submissions"] += 1
                self.told(nid, v, {"處理狀態": "已收成草稿", "伺服器筆記ID": note["id"], "處理說明": TAKEN})
            else:
                report["turned_back"] += 1
                self.told(nid, v, {"處理狀態": "退回", "處理說明": f"沒有收下：{why}。改好之後把處理狀態改回「待處理」。"})

    def name_problem(self, about: List[str], title: str) -> Optional[str]:
        """Why a submission's names keep it out, or None (here none: the platform's sync checks them, mira.MiraSync)."""
        return None

    def told(self, nid: str, v: dict, said: dict) -> None:
        """A submission's row says what became of it; the copy says it too, so a row turned back is not taken up again.
        A row deleted in Notion meanwhile is not there to say it: the copy says so (刪除), and the round goes on."""
        try:
            self.api("PATCH", f"/pages/{nid}", {"properties": props(SUB_PROPS, said)})
        except NotionError as x:
            if not (x.status == 404 or (x.status == 400 and "archived" in x.message.lower())):
                raise
            said = {**said, "刪除": True}
        with self.db() as conn:
            conn.execute("UPDATE notion_rows SET data=? WHERE db='submissions' AND notion_id=?",
                         (json.dumps({**v, **said}, ensure_ascii=False), nid))

    # ------------------------------------------------------------------ lore notes
    def pages(self) -> Dict[int, dict]:
        with self.db() as conn:
            return {r["id"]: dict(r) for r in conn.execute("SELECT id, site, title, url FROM lore_pages")}

    def context(self) -> Dict[str, Any]:
        """What the rows are made from beside the notes: the kept pages, who last filed each note, the sources' rows,
        the five tables' rows, and the rows of every linked database by their ID here (out) and in Notion (back)."""
        with self.db() as conn:
            filers = {r["note_id"]: r["by"] for r in conn.execute(
                "SELECT note_id, by FROM lore_meta_log WHERE field IN (%s) ORDER BY id" % ",".join("?" * len(_lore.FILED)), _lore.FILED)}
        with self.db() as conn:
            linked = conn.execute("SELECT local_id, notion_id FROM notion_sync WHERE kind='entity'").fetchall()
            rows = _ent.all_rows(conn) if dbconn.has_table(conn, "entities") else []
        sources = self.sources()
        out: Dict[str, Dict[str, str]] = {"sources": {}, **{k: {} for k in _ent.NAMES}}
        back: Dict[str, Dict[str, str]] = {"sources": {}, **{k: {} for k in _ent.NAMES}}
        for i, name, _ in sources:
            out["sources"].setdefault(name, i)
            back["sources"][i] = name
        for r in linked:
            k = _ent.kind_of(r["local_id"])
            if k in out:
                out[k][r["local_id"]] = r["notion_id"]
                back[k][r["notion_id"]] = r["local_id"]
        return {"pages": self.pages(), "filers": filers, "sources": sources, "out": out, "back": back, "entities": rows}

    @staticmethod
    def addresses(n: dict, pages: Dict[int, dict]) -> List[str]:
        """The addresses a note's sources name, in order: a kept page's, then any written in."""
        out = []
        for s in json.loads(n["sources"] or "[]"):
            p = pages.get(int(s[5:])) if s.startswith("page:") and s[5:].isdigit() else None
            for u in ([p.get("url")] if p else URL.findall(s)):
                if u and u not in out:
                    out.append(u)
        return out

    @classmethod
    def shared_values(cls, n: dict, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """The shared columns as the note has them, each in _norm's form."""
        out = {}
        for col, field in SHARED.items():
            v = n.get(field)
            if field in _lore.LISTS:
                v = json.loads(v) if v else []
            elif field == "source_url":
                v = (cls.addresses(n, ctx["pages"]) or [None])[0] if v is None else v
            out[col] = _to_col(SHARED_PROPS[col], field, v, ctx)
        return out

    def guess_refs(self, notes: List[dict], ctx: Dict[str, Any]) -> None:
        """A note that names none of the five tables' rows yet: those its names (about) are; one that names no game ID yet:
        the NPCs and quests the game data names so."""
        for n in notes:
            about = json.loads(n["about"] or "[]")
            got = {}
            if all(n.get(f) is None for f in _lore.RELS):
                got.update({f"rel_{k}": ids for k, ids in _ent.match(ctx["entities"], about).items()})
            if n.get("game_ids") is None:
                ids = _ent.game_ids(self.ents.get("world"), about)
                if ids:
                    got["game_ids"] = ids
            if got:
                with self.db() as conn:
                    _lore.set_meta(conn, n["id"], got, "伺服器（依名稱比對）", "notion")
                    n.update(dict(conn.execute("SELECT * FROM lore_notes WHERE id=?", (n["id"],)).fetchone()))

    def guess_sources(self, notes: List[dict], ctx: Dict[str, Any]) -> None:
        """A note that names no source of 資料來源 yet: those whose address is on the same site as its sources'."""
        sites = [(name, _domain(url)) for _, name, url in ctx["sources"] if _domain(url)]
        for n in notes:
            if n.get("source_names") is not None:
                continue
            got = []
            for u in self.addresses(n, ctx["pages"]):
                d = _domain(u)
                for name, site in sites:
                    if (d == site or d.endswith("." + site)) and name not in got:
                        got.append(name)
            if got:
                with self.db() as conn:
                    _lore.set_meta(conn, n["id"], {"source_names": got}, "伺服器（依網址比對）", "notion")
                    n.update(dict(conn.execute("SELECT * FROM lore_notes WHERE id=?", (n["id"],)).fetchone()))

    @staticmethod
    def lore_values(n: dict, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """The server's own columns."""
        pages = ctx["pages"]
        sources = []
        for s in json.loads(n["sources"] or "[]"):
            p = pages.get(int(s[5:])) if s.startswith("page:") and s[5:].isdigit() else None
            sources.append(f"Warcraft Wiki：{p['title']}" if p else s)
        about = []
        for a in json.loads(n["about"] or "[]"):
            a = _option(a)
            if a and a not in about:
                about.append(a)
        return {
            "標題": n["title"], "狀態": "已確認" if n["status"] == "confirmed" else "草稿",
            "種類": "活動" if n.get("kind") == "event" else "基本", "日期": n.get("on_date") or "", "關於": about,
            "來源": "、".join(sources), "寫的人": n.get("written_by") or "",
            "確認者": "、".join(json.loads(n.get("confirmed_by") or "[]")) if n["status"] == "confirmed" else "",
            "查核紀錄": n.get("check_note") or "", "版本": n["version"], "建立時間": n["created_at"],
            "更新時間": n["updated_at"], "確認時間": n.get("confirmed_at"), "伺服器ID": n["id"],
            "分類狀態": _lore.filed(n), "分類者": ctx["filers"].get(n["id"]) or "",
        }

    @staticmethod
    def lore_body(n: dict, pages: Dict[int, dict]) -> List[dict]:
        blocks = [_para(p) for p in re.split(r"\n\s*\n", n["text"].strip()) if p.strip()]
        sources = json.loads(n["sources"] or "[]")
        if sources:
            blocks.append(_heading("來源"))
            for s in sources:
                p = pages.get(int(s[5:])) if s.startswith("page:") and s[5:].isdigit() else None
                if p:
                    blocks.append(_bullet(f"Warcraft Wiki：{p['title']}", p.get("url") or None, "（CC BY-SA 4.0）"))
                else:
                    link = URL.search(s)
                    blocks.append(_bullet(s, link.group(0) if link else None))
        return blocks

    def sync_lore(self, dbid: str, report: dict) -> None:
        with self.db() as conn:
            notes = [dict(r) for r in conn.execute("SELECT * FROM lore_notes ORDER BY created_at")]
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='lore'")}
        # notes not in Notion yet go first: a new row is one request, a changed one several, and a round may be cut short
        notes.sort(key=lambda n: n["id"] in kept)
        ctx = self.context()
        self.guess_sources(notes, ctx)
        self.guess_refs(notes, ctx)
        ctx = self.context()
        pages = ctx["pages"]
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        columns = {**LORE_PROPS, **SHARED_PROPS, **CHECK_PROPS}

        def save(local, nid, ph, bh, check=("keep",), shared=None):
            with self.db() as conn:
                conn.execute("INSERT INTO notion_sync (kind, local_id, notion_id, props_hash, body_hash, synced_at) VALUES ('lore',?,?,?,?,?) "
                             "ON CONFLICT(kind, local_id) DO UPDATE SET notion_id=excluded.notion_id, props_hash=excluded.props_hash, "
                             "body_hash=excluded.body_hash, synced_at=excluded.synced_at", (local, bare(nid), ph, bh, now))
                if shared is not None:
                    conn.execute("UPDATE notion_sync SET shared=? WHERE kind='lore' AND local_id=?",
                                 (json.dumps(shared, ensure_ascii=False), local))
                if check != ("keep",):
                    conn.execute("UPDATE notion_sync SET check_hash=?, check_version=? WHERE kind='lore' AND local_id=?", (*check, local))

        def create(n, values, shared, body, ph, bh):
            r = self.api("POST", "/pages", {"parent": {"database_id": dbid},
                                            "properties": props(columns, {**values, **shared, **CHECK_EMPTY}), "children": body[:100]})
            if len(body) > 100:
                self.replace_body(bare(r["id"]), body)
            save(n["id"], r["id"], ph, bh, (_hash(CHECK_EMPTY), None), shared)
            report["created"] += 1

        for n in notes:
            values, shared, body = self.lore_values(n, ctx), self.shared_values(n, ctx), self.lore_body(n, pages)
            ph, bh = _hash(values), _hash(body)
            was = kept.pop(n["id"], None)
            try:
                if not was:
                    create(n, values, shared, body, ph, bh)
                    continue
                stale = was["check_version"] is not None and n["version"] > was["check_version"]
                sent = json.loads(was["shared"]) if was.get("shared") else {}
                # a shared column is sent only when the note's own value is not what was sent last: what someone filled in Notion
                # (and the server has read back) is never written over
                moved = {c: x for c, x in shared.items() if sent.get(c, _norm(c, None)) != x}
                if was["props_hash"] == ph and was["body_hash"] == bh and not stale and not moved:
                    continue
                if report["updated"] >= LORE_CHANGED:
                    report["lore_left"] = report.get("lore_left", 0) + 1
                    continue
                try:
                    if was["props_hash"] != ph or stale or moved:
                        # the text changed since it was checked: the check is for what it was, so it starts again
                        self.api("PATCH", f"/pages/{was['notion_id']}",
                                 {"properties": props(columns, {**values, **moved, **(CHECK_EMPTY if stale else {})})})
                    if was["body_hash"] != bh:
                        self.replace_body(was["notion_id"], body)
                except NotionError as e:
                    if e.status == 404 or (e.status == 400 and "archived" in e.message.lower()):
                        create(n, values, shared, body, ph, bh)   # taken away in Notion: made again
                        continue
                    raise
                save(n["id"], was["notion_id"], ph, bh, (_hash(CHECK_EMPTY), None) if stale else ("keep",), shared)
                report["updated"] += 1
                report["checks_reset"] += int(stale)
            except NotionError as e:
                if e.status in (401, 403):
                    raise
                report["errors"].append(f"{n['title']}：{e}")
        for local, was in kept.items():              # removed on the server: kept in Notion, marked so
            if was["props_hash"] == "removed":
                continue
            try:
                self.api("PATCH", f"/pages/{was['notion_id']}", {"properties": props(LORE_PROPS, {"狀態": "已移除"})})
                report["removed"] += 1
            except NotionError as e:
                if e.status in (401, 403):
                    raise
                if e.status != 404 and not (e.status == 400 and "archived" in e.message.lower()):
                    report["errors"].append(f"{local}：{e}")
                    continue
            save(local, was["notion_id"], "removed", "removed")
        with self.db() as conn:
            rows = conn.execute("SELECT props_hash FROM notion_sync WHERE kind='lore'").fetchall()
        report["lore"] = {"total": len(rows), "removed": sum(r["props_hash"] == "removed" for r in rows),
                          "confirmed": sum(n["status"] == "confirmed" for n in notes),
                          "draft": sum(n["status"] != "confirmed" for n in notes),
                          "held_back": sum(bool(n.get("check_flag")) for n in notes),
                          "filed": {k: sum(_lore.filed(n) == k for n in notes) for k in ("已分類", "部分分類", "未分類")}}

    # ------------------------------------------------------------------ the five tables
    @staticmethod
    def entity_values(e: dict, ctx: Dict[str, Any], races: Dict[str, List[str]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """A row's columns: the server's own, and those either side may fill (in _norm_ent's form)."""
        mine = {"名稱": e["name"], "英文名": e["name_en"] or "", "遊戲ID": e["game_id"], "出處": ORIGIN.get(e["origin"], ""),
                "伺服器ID": e["id"]}
        if e["kind"] == "class":
            out = ctx["out"]["race"]
            mine["可選種族"] = sorted(out[r] for r in races.get(e["id"], []) if r in out)
        if e["origin"] == "notion":
            del mine["名稱"], mine["英文名"]
        shared = {}
        for col, (field, typ, target) in entity_specs(e["kind"], e["origin"]).items():
            v = e.get(field)
            if typ in ("link", "sources"):
                out = ctx["out"].get(target, {})
                v = [out[x] for x in (v or []) if x in out]
            shared[col] = _norm_ent(typ, v)
        return mine, shared

    def read_entities(self, ids: Dict[str, str], report: dict) -> None:
        """What was done in the five tables in Notion: a row added there is taken in (a collaborator's, name and all);
        what someone changed in the columns either side may fill is kept on the row, with who (填寫者); a server column
        changed is sent again."""
        bot = self.me()
        fresh = {k: self.read(k, ids[k]) for k in _ent.NAMES}
        with self.db() as conn:
            kept = {r["notion_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='entity'")}
        now_ = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        others = lambda r: bare(((r.get("last_edited_by") or {}).get("id")) or "") != bot   # noqa: E731
        new = set()
        for kind, rows in fresh.items():         # first every row added there, so links between them can be read
            for r in rows:
                nid = bare(r["id"])
                if nid in kept:
                    continue
                v = row_values(r)
                sid = (v.get("伺服器ID") or "").strip()
                with self.db() as conn:
                    mine = sid and conn.execute("SELECT 1 FROM entities WHERE id=? AND kind=?", (sid, kind)).fetchone()
                    linked = sid and conn.execute("SELECT 1 FROM notion_sync WHERE kind='entity' AND local_id=?", (sid,)).fetchone()
                    if mine and not linked:              # a row the server made, its link here lost: linked again, read whole
                        conn.execute("INSERT INTO notion_sync (kind, local_id, notion_id, props_hash, body_hash, synced_at, shared) "
                                     "VALUES ('entity',?,?,'','',?,'{}')", (sid, nid, now_))
                if mine:
                    if not linked:
                        kept[nid] = {"local_id": sid, "notion_id": nid, "shared": "{}", "props_hash": ""}
                        new.add(nid)
                    continue                             # else a copy of a row that is there: left alone
                eid = f"{kind}:n{nid}"                   # the whole ID: IDs in one workspace begin alike
                try:
                    with self.db() as conn:
                        if _ent.add(conn, kind, eid, v.get("名稱") or "", v.get("英文名"), None, "notion", {},
                                    (v.get("填寫者") or "協作者").strip()[:80]):
                            report["entities_added"] += 1
                        conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at", "shared"), ("kind", "local_id"), values="'entity',?,?,'','',?,'{}'", clear=("check_hash", "check_version")), (eid, nid, now_))
                except ValueError:                   # no name yet: taken in once it has one
                    continue
                kept[nid] = {"local_id": eid, "notion_id": nid, "shared": "{}", "props_hash": ""}
                new.add(nid)
        ctx = self.context()
        races = _ent.races_of(ctx["entities"])
        for kind, rows in fresh.items():
            for r in rows:
                nid = bare(r["id"])
                was = kept.get(nid)
                if not was or (not others(r) and nid not in new):
                    continue
                v = row_values(r)
                with self.db() as conn:
                    e = conn.execute("SELECT * FROM entities WHERE id=?", (was["local_id"],)).fetchone()
                    if not e:
                        continue
                    e = _ent.row(e)
                    sent = json.loads(was.get("shared") or "{}")
                    who = (v.get("填寫者") or "協作者").strip()[:80] or "協作者"
                    back = False
                    for col, (field, typ, target) in entity_specs(kind, e["origin"]).items():
                        if col not in v:
                            continue
                        now = _norm_ent(typ, v[col])
                        if now == sent.get(col, _blank(typ)):
                            continue
                        x = [ctx["back"].get(target, {})[i] for i in now if i in ctx["back"].get(target, {})] \
                            if typ in ("link", "sources") else now
                        try:
                            if _ent.change(conn, e["id"], {field: x}, who, self.VIA):
                                report["entity_changes"] += 1
                            sent[col] = now
                        except ValueError:            # not a value it may have: put back as the row has it
                            back = True
                    conn.execute("UPDATE notion_sync SET shared=? WHERE kind='entity' AND local_id=?",
                                 ("{}" if back else json.dumps(sent, ensure_ascii=False), e["id"]))
                    mine, _ = self.entity_values(e, ctx, races)
                    if any(not _same(v.get(k), x) for k, x in mine.items()):
                        conn.execute("UPDATE notion_sync SET props_hash='' WHERE kind='entity' AND local_id=?", (e["id"],))

    SHORT = re.compile(r"^(region|faction|race|class|profession):n[0-9a-f]{12}$")

    def repair_ids(self) -> List[str]:
        """Once: rows a collaborator added were first kept by the start of their ID alone, which is the same for every row
        of a workspace, so they fell together into one. That one is taken away, and its tables read whole again, so each
        row is taken in by its whole ID. The IDs taken away."""
        if self.get("repair:ids"):
            return []
        with self.db() as conn:
            bad = [r["id"] for r in conn.execute("SELECT id FROM entities WHERE origin='notion'") if self.SHORT.match(r["id"])]
            for eid in bad:
                conn.execute("DELETE FROM entities WHERE id=?", (eid,))
                conn.execute("DELETE FROM entity_log WHERE entity_id=?", (eid,))
                conn.execute("DELETE FROM notion_sync WHERE kind='entity' AND local_id=?", (eid,))
        for k in {_ent.kind_of(b) for b in bad}:
            self.put(f"read:{k}", "")
        self.put("repair:pending", json.dumps(bad))
        self.put("repair:ids", "1")
        return bad

    def repair_notes(self, report: dict) -> None:
        """After repair_ids and the tables read again: a note linked to a row taken away is linked to the rows its
        submission (or, without one, its row in 背景知識) links to."""
        bad = set(json.loads(self.get("repair:pending") or "[]"))
        if not bad:
            return
        ctx = self.context()
        cols = {f: c for c, f in SHARED.items() if f in _lore.RELS}
        with self.db() as conn:
            notes = [dict(r) for r in conn.execute("SELECT * FROM lore_notes")]
        for n in notes:
            hit = {f for f in cols if set(json.loads(n[f] or "[]")) & bad}
            if not hit:
                continue
            with self.db() as conn:
                s = conn.execute("SELECT data FROM lore_submissions WHERE note_id=?", (n["id"],)).fetchone()
                was = conn.execute("SELECT notion_id FROM notion_sync WHERE kind='lore' AND local_id=?", (n["id"],)).fetchone()
            v = json.loads(s["data"]) if s else row_values(self.api("GET", f"/pages/{was['notion_id']}")) if was else {}
            got = {}
            for f in hit:
                now = [x for x in json.loads(n[f] or "[]") if x not in bad]
                for x in _from_col(SHARED_PROPS[cols[f]], f, _norm(cols[f], v.get(cols[f])), ctx):
                    if x not in now:
                        now.append(x)
                got[f] = now
            with self.db() as conn:
                report["repaired"] += len(_lore.set_meta(conn, n["id"], got, "伺服器（修正連結）", "repair"))
        self.put("repair:pending", "[]")

    def sync_entities(self, ids: Dict[str, str], report: dict) -> None:
        """Every row of the five tables to Notion: made where it is not there yet, else only what moved. Twice, so a link
        to a row made in the first round is sent in the second."""
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for _ in range(2):
            ctx = self.context()
            races = _ent.races_of(ctx["entities"])
            with self.db() as conn:
                kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='entity'")}

            def save(eid, nid, ph, shared):
                with self.db() as conn:
                    conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at", "shared"), ("kind", "local_id"), values="'entity',?,?,?,'',?,?", clear=("check_hash", "check_version")), (eid, bare(nid), ph, stamp, json.dumps(shared, ensure_ascii=False)))
                ctx["out"][_ent.kind_of(eid)][eid] = bare(nid)
                ctx["back"][_ent.kind_of(eid)][bare(nid)] = eid

            for e in ctx["entities"]:
                columns = entity_columns(e["kind"])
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
                        try:
                            self.api("PATCH", f"/pages/{was['notion_id']}", {"properties": props(columns, {**mine, **moved})})
                            save(e["id"], was["notion_id"], ph, shared)
                            report["entities_updated"] += 1
                            continue
                        except NotionError as x:
                            if not (x.status == 404 or (x.status == 400 and "archived" in x.message.lower())):
                                raise
                    r = self.api("POST", "/pages", {"parent": {"database_id": ids[e["kind"]]},
                                                    "properties": props(columns, {**mine, **shared})})
                    save(e["id"], r["id"], ph, shared)
                    report["entities_created"] += 1
                except NotionError as x:
                    if x.status in (401, 403):
                        raise
                    report["errors"].append(f"{e['name']}：{x}")
        with self.db() as conn:
            report["entities"] = {k: conn.execute("SELECT COUNT(*) FROM entities WHERE kind=?", (k,)).fetchone()[0] for k in _ent.NAMES}
            report["entities"]["added"] = conn.execute("SELECT COUNT(*) FROM entities WHERE origin='notion'").fetchone()[0]

    # ------------------------------------------------------------------ 居民卡
    @staticmethod
    def resident_values(r: dict, ctx: Dict[str, Any]) -> Dict[str, Any]:
        town = ctx["out"]["region"].get(r["town"]) if r.get("town") else None
        return {"名字": r["name"], "英文名": r["name_en"] or "", "NPC ID": r["npc_id"], "城鎮": [town] if town else [],
                "陣營": r["faction"] or "", "身分": r["role"] or "", "等級": r["level"], "個性": r["personality"] or "",
                "說話方式": r["speech"] or "", "口頭禪": "／".join(r["phrases"]), "作息": r["routine"] or "", "人際": r["people"] or "",
                "心事": r["worries"] or "", "會聊的話題": "、".join(r["topics"]), "給的任務": "、".join(f"quest:{q}" for q in r["quests"][:30]),
                "狀態": "已確認" if r["status"] == "confirmed" else "草稿", "版本": r["version"], "寫的人": r["written_by"] or "",
                "查核紀錄": r["check_note"] or "", "伺服器ID": r["id"], "更新時間": r["updated_at"]}

    def resident_body(self, r: dict) -> List[dict]:
        from . import gametext as gt
        quotes = self.people["quotes"](r["npc_id"], r["quests"]) if self.people.get("quotes") else []
        with self.db() as conn:
            said = gt.for_npc(conn, r["npc_id"], 8)["said"]
        blocks = []
        if quotes:
            blocks.append(_heading("他在任務裡說的話"))
            blocks.append(_para("遊戲的原文，照這些寫他的個性和說話方式；居民講話時要用自己的話，不要照念。"))
            blocks += [_bullet(f"〈{q['quest']}〉", rest=q["text"].replace("\n", " ")) for q in quotes]
        if said:
            blocks.append(_heading("玩家看到他說過的話（遊戲內文字，輔助）"))
            blocks += [_bullet(t["text"][:400]) for t in said]
        if r["sources"]:
            blocks.append(_heading("來源"))
            blocks += [_bullet(x) for x in r["sources"]]
        return blocks

    def sync_residents(self, dbid: str, report: dict) -> None:
        """居民卡 both ways: the checks someone wrote are read and acted on (residents.check); every card is sent where it
        changed, its check columns set back to 未查核 when what it says changed (a new version)."""
        from . import residents as _res
        bot = self.me()
        rows = [] if self.one_way else self.read("residents", dbid)
        with self.db() as conn:
            _res.ensure(conn)
            kept = {r["notion_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='resident'")}
            for row in rows:
                was = kept.get(bare(row["id"]))
                if not was or bare(((row.get("last_edited_by") or {}).get("id")) or "") == bot:
                    continue
                v = row_values(row)
                got = {k: v.get(k) or "" for k in CHECK_EMPTY}
                got["查核結果"] = got["查核結果"] or "未查核"
                h = _hash(got)
                card = conn.execute("SELECT version FROM residents WHERE id=?", (was["local_id"],)).fetchone()
                seen = v.get("版本")
                if card and isinstance(seen, (int, float)) and seen < card["version"]:
                    continue                          # a check of a version since rewritten: set back when the new one goes
                if h != (was["check_hash"] or _hash(CHECK_EMPTY)):
                    if got["查核結果"] != "未查核":
                        (self.people.get("check") or _res.check)(conn, was["local_id"], got["查核結果"], got["查核說明"], got["建議改法"], got["查核依據"],
                                   got["查核者"], via=self.VIA)
                        report["resident_checks"] += 1
                    conn.execute("UPDATE notion_sync SET check_hash=? WHERE kind='resident' AND local_id=?", (h, was["local_id"]))
                conn.execute("UPDATE notion_sync SET props_hash='' WHERE kind='resident' AND local_id=?", (was["local_id"],))
            cards = [_res.out(r) for r in conn.execute("SELECT * FROM residents ORDER BY id")]
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='resident'")}
        if not cards:
            return
        ctx = self.context()
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        columns = {**RESIDENT_PROPS, **CHECK_PROPS}
        for r in cards:
            values, body = self.resident_values(r, ctx), self.resident_body(r)
            ph, bh = _hash(values), _hash(body)
            was = kept.get(r["id"])
            sent = json.loads(was["shared"] or "{}") if was else {}
            reset = bool(was) and sent.get("v") != r["version"]
            try:
                nid = None
                if was:
                    if was["props_hash"] == ph and was["body_hash"] == bh and not reset:
                        continue
                    try:
                        self.api("PATCH", f"/pages/{was['notion_id']}", {"properties": props(columns, {**values, **(CHECK_EMPTY if reset else {})})})
                        if was["body_hash"] != bh:
                            self.replace_body(was["notion_id"], body)
                        nid = was["notion_id"]
                        report["residents_updated"] += 1
                    except NotionError as x:
                        if not (x.status == 404 or (x.status == 400 and "archived" in x.message.lower())):
                            raise
                if not nid:
                    nid = self.api("POST", "/pages", {"parent": {"database_id": dbid}, "properties": props(columns, {**values, **CHECK_EMPTY}),
                                                      "children": body[:100]})["id"]
                    report["residents_created"] += 1
                    reset = True
                with self.db() as conn:
                    conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at", "check_hash", "shared"), ("kind", "local_id"), values="'resident',?,?,?,?,?,?,?", clear=("check_version",)), (r["id"], bare(nid), ph, bh, stamp,
                                                                         _hash(CHECK_EMPTY) if reset else was["check_hash"],
                                                                         json.dumps({"v": r["version"]})))
            except NotionError as x:
                if x.status in (401, 403):
                    raise
                report["errors"].append(f"居民卡 {r['name']}：{x}")

    # ------------------------------------------------------------------ 遊戲內文字, the server's alone
    @staticmethod
    def _day(at: Optional[str]) -> Optional[str]:
        try:
            return datetime.fromisoformat((at or "").replace("Z", "+00:00")).astimezone(TAIPEI).strftime("%Y-%m-%d")
        except ValueError:
            return None

    @classmethod
    def gametext_values(cls, r: dict) -> Dict[str, Any]:
        return {"文字": r["text"], "種類": _gt.KINDS.get(r["kind"], ""), "說法": GT_HOW.get(r["how"] or "", ""),
                "誰說的": r["speaker"] or "", "NPC ID": r["npc_id"], "任務": r["quest_name"] or "", "任務ID": r["quest_id"],
                "書名": r["item"] or "", "頁": r["page"], "區域": r["zone"] or "", "小地區": r["subzone"] or "",
                "看到次數": r["times"], "第一次看到": cls._day(r["first_at"]), "最後看到": cls._day(r["last_at"]),
                "伺服器ID": str(r["id"])}

    @staticmethod
    def gametext_hash(v: Dict[str, Any]) -> str:
        """What a row is sent again for: anything but how often and when last it was seen, which are sent along only as
        the count doubles (so a line heard every day is not sent every round)."""
        return _hash({**{k: x for k, x in v.items() if k not in ("看到次數", "最後看到")}, "看到": int(v["看到次數"] or 0).bit_length()})

    def sync_gametext(self, dbid: str, report: dict) -> None:
        """遊戲內文字 to Notion, slowly: up to GT_NEW rows made and GT_CHANGED changed a round, the rest in the next.
        A text whose speaker is a player's character (never meant to be kept) is left out."""
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            _gt.ensure(conn)
            names = set(_gt._names(conn))
            rows = [dict(r) for r in conn.execute("SELECT * FROM game_texts ORDER BY id")]
            kept = {r["local_id"]: dict(r) for r in conn.execute("SELECT * FROM notion_sync WHERE kind='gametext'")}
        rows = [r for r in rows if (r["speaker"] or "") not in names]
        report["gametext"] = {"total": len(rows), "sent": 0}
        made = changed = 0
        # the changed first, those sent longest ago first, then the new by their ID
        todo = sorted((r for r in rows if str(r["id"]) in kept), key=lambda r: kept[str(r["id"])]["synced_at"]) + \
            [r for r in rows if str(r["id"]) not in kept]
        for r in todo:
            v = self.gametext_values(r)
            ph = self.gametext_hash(v)
            was = kept.get(str(r["id"]))
            if was and was["props_hash"] == ph:
                continue
            if (changed >= GT_CHANGED) if was else (made >= GT_NEW):
                continue
            try:
                nid = None
                if was:
                    try:
                        self.api("PATCH", f"/pages/{was['notion_id']}", {"properties": props(GAMETEXT_PROPS, v)})
                        nid = was["notion_id"]
                        changed += 1
                    except NotionError as x:
                        if not (x.status == 404 or (x.status == 400 and "archived" in x.message.lower())):
                            raise
                if not nid:
                    nid = self.api("POST", "/pages", {"parent": {"database_id": dbid}, "properties": props(GAMETEXT_PROPS, v)})["id"]
                    made += 1
                with self.db() as conn:
                    conn.execute(dbconn.upsert("notion_sync", ("kind", "local_id", "notion_id", "props_hash", "body_hash", "synced_at"), ("kind", "local_id"), values="'gametext',?,?,?,'',?", clear=("check_hash", "check_version", "shared")), (str(r["id"]), bare(nid), ph, stamp))
            except NotionError as x:
                if x.status in (401, 403):
                    raise
                report["errors"].append(f"遊戲內文字 #{r['id']}：{x}")
        report["gametext_created"], report["gametext_updated"] = made, changed
        with self.db() as conn:
            report["gametext"]["sent"] = conn.execute("SELECT COUNT(*) FROM notion_sync WHERE kind='gametext'").fetchone()[0]

    # ------------------------------------------------------------------ the status page
    def status_page(self, nid: str, report: dict) -> None:
        lore = report["lore"]
        counts = (f"背景知識：共 {lore['total']} 筆（已確認 {lore['confirmed']}、草稿 {lore['draft']}、已移除 {lore['removed']}；"
                  f"查核後先不用的 {lore['held_back']}）。分類：已分類 {lore['filed']['已分類']}、部分分類 {lore['filed']['部分分類']}、"
                  f"未分類 {lore['filed']['未分類']}")
        ents = report.get("entities") or {}
        counts += "\n世界的骨架：" + "、".join(f"{t} {ents.get(k, 0)}" for k, t in _ent.NAMES.items()) + f"（其中協作者新增 {ents.get('added', 0)}）"
        gt = report.get("gametext") or {}
        if gt:
            counts += f"\n遊戲內文字：共 {gt['total']} 段，已送到這裡 {gt['sent']} 段" + ("（其餘的之後幾輪慢慢送）" if gt["sent"] < gt["total"] else "")
        did = (report["created"] or report["updated"] or report["removed"] or report["checks"] or report["submissions"] or report["filings"]
               or report["entities_created"] or report["entity_changes"] or report["entities_added"]
               or report.get("gametext_created") or report.get("gametext_updated") or report.get("residents_created")
               or report.get("residents_updated") or report.get("resident_checks"))
        if self.get("status_hash") == _hash([4, counts]) and not did:
            return
        when = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
        blocks = [
            _para(FOOT),
            _para("同步大約每 30 分鐘一輪，只送有變動的資料，而且送得很慢（每次間隔幾秒），不會搶到同一個 Notion 裡其他程式的額度。"
                  "伺服器上刪掉的資料，這裡不會刪，只會標成「已移除」。"),
            _heading("分類"),
            _bullet("世界知識", rest="：背景知識（首領、副本、區域、陣營、活動），世界的骨架：地區、陣營、種族、職業、專業技能，"
                                     "和遊戲內文字（玩家在遊戲裡看到的 NPC 說的話、任務說明、書本，唯讀）。"),
            _bullet("虛擬居民", rest="：居民卡（試點：閃金鎮、十字路口），之後放居民的記憶。"),
            _bullet("虛擬玩家", rest="：預留，之後再做。"),
            _bullet("協作區", rest="：和協作者一起找資料、查核知識。工作單、資料來源、知識投稿是 Notion 這邊的正本，伺服器每一輪讀回來並留一份備份。"),
            _heading("最近一次有變動的同步"),
            _para(f"時間：{when}（台灣時間）"),
            _para(f"這次：新增 {report['created']}、更新 {report['updated']}、標成已移除 {report['removed']}；"
                  f"讀到查核 {report['checks']}、讀到分類 {report['filings']}、收下投稿 {report['submissions']}、退回投稿 {report['turned_back']}；"
                  f"世界的骨架新增 {report['entities_created']}、更新 {report['entities_updated']}、讀到協作者新增 {report['entities_added']}、"
                  f"讀到修改 {report['entity_changes']}；遊戲內文字新增 {report.get('gametext_created', 0)}、"
                  f"更新 {report.get('gametext_updated', 0)}；居民卡新增 {report.get('residents_created', 0)}、"
                  f"更新 {report.get('residents_updated', 0)}、讀到查核 {report.get('resident_checks', 0)}"),
            _para(counts),
        ]
        if report["errors"]:
            blocks.append(_para(f"有 {len(report['errors'])} 筆沒送成功，下一輪會再試。"))
        self.replace_body(nid, blocks)
        self.put("status_hash", _hash([4, counts]))

    def run(self) -> dict:
        report = {"created": 0, "updated": 0, "removed": 0, "checks": 0, "checks_reset": 0, "filings": 0, "submissions": 0,
                  "entities_created": 0, "entities_updated": 0, "entities_added": 0, "entity_changes": 0, "entities": {}, "repaired": 0,
                  "turned_back": 0, "errors": [], "lore": {}, "gametext": {}, "gametext_created": 0, "gametext_updated": 0,
                  "residents_created": 0, "residents_updated": 0, "resident_checks": 0}
        ids = self.structure()
        if not self.one_way:
            for key in ("tasks", "sources"):
                self.read(key, ids[key])
        if self.ents.get("seed"):
            with self.db() as conn:
                self.ents["seed"](conn)               # what the game data has now
        if not self.one_way:
            self.repair_ids()
            self.read_entities(ids, report)
            self.repair_notes(report)
        self.sync_entities(ids, report)
        if not self.one_way:
            self.read("submissions", ids["submissions"])
            self.read_submissions(report)
            self.read_checks(self.read("lore", ids["lore"]), report)
        self.sync_residents(ids["residents"], report)    # a few rows: before 背景知識, which may take a long while
        self.sync_lore(ids["lore"], report)
        self.sync_gametext(ids["gametext"], report)
        self.status_page(ids["status"], report)
        return report


def register(app, db, owner_only, client: Optional[Callable] = None, root: Optional[str] = None,
             kept: Optional[Dict[str, Callable]] = None, ents: Optional[Dict[str, Any]] = None,
             people: Optional[Dict[str, Any]] = None, one_way: bool = False) -> Dict[str, Any]:
    """GET /api/v1/notion: how syncing goes; POST /api/v1/notion/sync: a sync now (both the server's own token only).
    Syncs by itself only in a server that is really started, and only when AH_NOTION_TOKEN and AH_NOTION_PAGE are set.
    `kept`: lore.register's deeds, to take submissions in as drafts; `ents`: entities.register's (the world database, the seeding)."""
    token, page = settings()
    root = page_id(root) if root else page
    api = client or (Client(token) if token else None)
    sync = Sync(db, api, root, kept, ents, people, one_way) if api and root else None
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
        except Exception as e:                       # said in GET /notion; the next round tries again
            state["last_error"] = str(e)[:500]
            return None
        finally:
            state["running"] = False
            state["last_run"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            lock.release()

    @app.get("/api/v1/notion", dependencies=[Depends(owner_only)])
    def status():
        """How the copy to Notion goes: whether it is set up, the page it goes under, the last sync's time,
        what it did (rows created, updated, marked removed; checks read; submissions taken in or turned back;
        errors) and its error if it failed. The server's own token only."""
        why = None if sync else ("AH_NOTION_TOKEN is not set" if not token and not client else "AH_NOTION_PAGE is not set")
        return {"enabled": bool(sync), "why_not": why, "page": root, "every_minutes": EVERY // 60, **state}

    @app.post("/api/v1/notion/sync", dependencies=[Depends(owner_only)])
    def sync_now():
        if not sync:
            return {"started": False, "why_not": "Notion is not set up"}
        if state["running"]:
            return {"started": False, "why_not": "a sync is running"}
        threading.Thread(target=once, daemon=True).start()
        return {"started": True}

    def watch() -> None:
        if not sync:
            return

        def loop() -> None:
            time.sleep(FIRST)
            while True:
                once()
                time.sleep(EVERY)
        threading.Thread(target=loop, name="notion-sync", daemon=True).start()
    app.router.on_startup.append(watch)
    return {"once": once, "state": state, "sync": sync}
