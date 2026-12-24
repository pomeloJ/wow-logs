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

from . import lore as _lore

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
    "時代": {"rich_text": {}},
    "誰會知道": _sel(*_lore.KNOWN, colors=["green", "blue", "purple", "red"]),
    "永恆": _sel(*_lore.FOREVER, colors=["gray", "green", "orange", "default"]),
    "年份": {"number": {}},
    "結束年份": {"number": {}},
    "年份確定性": _sel(*_lore.SURE, colors=["green", "blue", "orange", "gray"]),
    "資料來源": {"relation": "sources"},
    "來源網址": {"url": {}},
}
SHARED = {"類型": "topic", "時代": "era", "誰會知道": "known_by", "永恆": "forever", "年份": "year_from", "結束年份": "year_to",
          "年份確定性": "year_sure", "資料來源": "source_names", "來源網址": "source_url"}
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
              "類型、時代、誰會知道、永恆、年份、結束年份、年份確定性、資料來源、來源網址是協作者可以填的，伺服器會讀回去存，不會蓋掉；"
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
    "時代": {"rich_text": {}},
    "誰會知道": SHARED_PROPS["誰會知道"],
    "永恆": SHARED_PROPS["永恆"],
    "年份": {"number": {}},
    "結束年份": {"number": {}},
    "年份確定性": SHARED_PROPS["年份確定性"],
    "資料來源": {"relation": "sources"},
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

GUIDE = [
    ("p", "這一頁寫給一起整理魔獸永恆知識的協作者（另一個 AI 或人）。你不會碰到伺服器，只在 Notion 裡填資料；伺服器每 30 分鐘來讀一次，把你填的東西接進去。"),
    ("h", "你可以做的事"),
    ("b", "查核背景知識：在「世界知識 → 背景知識」填「查核」開頭的五欄。"),
    ("b", "幫背景知識分類：填類型、時代、誰會知道、永恆、年份，連上資料來源。"),
    ("b", "投稿新知識：在「知識投稿」新增一列，寫好之後勾「送出」。"),
    ("b", "驗證資料來源：在「資料來源」確認網站、授權和取得方式。"),
    ("b", "接工作單、開工作單：「工作單」裡派給「協作者」的是你的工作；你想到要做的事也可以開一張。"),
    ("h", "背景知識的欄位：誰可以改"),
    ("b", "查核者填：查核結果、查核說明、建議改法、查核依據、查核者。"),
    ("b", "協作者可以填：類型、時代、誰會知道、永恆、年份、結束年份、年份確定性、資料來源、來源網址。伺服器每一輪讀回去存，"
          "不會被同步蓋掉；只有站長在後台改了同一欄，才會換成站長的版本。"),
    ("b", "伺服器的（改了會被改回來）：標題、內容、狀態、種類、日期、關於、來源、寫的人、確認者、查核紀錄、版本、各種時間、伺服器ID、分類狀態、分類者。"
          "內容有錯請用查核欄位說，不要直接改。"),
    ("h", "補分類"),
    ("p", "每一則的「分類狀態」會顯示未分類、部分分類或已分類（類型、時代、誰會知道、永恆四欄都有填才算已分類）。"
          "篩選「未分類」就是還沒補的；「分類者」是最後補分類的人。伺服器會留下每一次改分類的紀錄：改了哪一欄、從什麼改成什麼、誰改的、什麼時候。"
          "改分類時請在「查核者」寫上你的名字，伺服器用這個名字記是誰改的。"),
    ("b", "年份：以黑暗之門開啟那年當 0 年，之前是負數。持續一段時間的事，結束那年寫在「結束年份」。「年份確定性」選確定、大約、推測或不確定。"),
    ("b", "時代：目前先用文字寫。等「永恆的時間線定位」那張工作單有結論，會改成固定的選項。"),
    ("b", "資料來源：連到「資料來源」裡的一筆或多筆。「來源網址」放最能證明這則內容的那一頁（深層連結），不要放網站首頁。"
          "伺服器會先依網址猜一個資料來源，猜錯了直接改。"),
    ("h", "查核背景知識"),
    ("p", "只填這五欄：查核結果、查核說明、建議改法、查核依據、查核者。"),
    ("b", "正確：內容和來源對得上。伺服器會把這則改成「已確認」，並在「確認者」記下你的名字。"),
    ("b", "需要修改：有錯。在「查核說明」寫哪裡錯，在「建議改法」寫應該怎麼寫。旁白會先不用這則，等站長決定怎麼改。"),
    ("b", "有疑問：不確定對不對。寫下疑問的地方。旁白一樣先不用。"),
    ("b", "無法查證：找不到可以對照的來源。"),
    ("p", "「查核依據」寫你根據哪裡查的（網址、頁面名稱）；「查核者」寫你的名字，例如哪個 AI。內容被修改之後，這五欄會自動清回「未查核」，請再查一次。"
          "每一次查核伺服器都會留紀錄，包括查的是第幾版。"),
    ("h", "投稿新知識"),
    ("b", "標題、內容：用繁體中文、白話寫，幾句話就好，不要整段翻譯原文。"),
    ("b", "關於：遊戲裡顯示的繁中名稱（首領、副本、區域、人物），可以填好幾個。伺服器靠這些名字把知識對到玩家的紀錄。"),
    ("b", "類型、時代、誰會知道、永恆、年份：分類用，和背景知識的同名欄位一樣。「誰會知道」是給虛擬居民用的：常識是大家都知道，在地是住在附近的人才知道，專業是特定職業或陣營才知道，祕密是只有少數人知道。"),
    ("b", "種類、日期：遊戲裡有日期的活動才選「活動」，日期寫 2026-12-09 或只寫月份 2027-03。"),
    ("b", "資料來源、來源網址、來源說明、授權：一定要有來源。資料來源可以連多筆；來源網址放最能證明這則內容的那一頁。沒有來源的投稿會被退回。"),
    ("b", "寫好之後勾「送出」。伺服器收下後，「處理狀態」會變成「已收成草稿」，並填上伺服器筆記ID；之後這則會出現在背景知識，請改用查核欄位修正它。被退回的會在「處理說明」寫原因，改好之後把處理狀態改回「待處理」就會再收一次。"),
    ("h", "規則"),
    ("b", "永恆是獨立的時間線：燃燒的遠征之後的劇情不要寫進來；不確定屬於哪個時代就在「時代」寫不確定。"),
    ("b", "Wowhead 只能一筆一筆人工查，不要整批抓。其他網站也是：看授權和使用條款，不要整站爬。"),
    ("b", "不確定的事寫成不確定，不要猜。猜的內容比沒有內容更糟。"),
    ("b", "你開的工作單請把狀態設成「待核准」，站長同意之後才會開始做。"),
    ("h", "工作單的狀態"),
    ("p", "待核准 → 待處理 → 進行中 → 待驗收 → 完成（或退回）。做完請把結果寫在「結果」，狀態改成「待驗收」。"),
]

DBS = [  # key, the part it is under, title, icon, description, columns, rows it starts with; one a relation leads to comes first
    ("tasks", "collab", "工作單", "📋", "誰要做什麼。派給「協作者」的是協作者的工作；協作者開的單先設成「待核准」。", TASK_PROPS, TASKS),
    ("sources", "collab", "資料來源", "🔗", "知識可以從哪裡來、用什麼條件。「待驗證」的還沒有人查證過。", SOURCE_PROPS, SOURCES),
    ("submissions", "collab", "知識投稿", "✍️", "協作者找到的知識。寫好勾「送出」，伺服器會收成背景知識的草稿。"
     "處理狀態、伺服器筆記ID、處理說明是伺服器填的，其他欄是協作者的。", SUB_PROPS, None),
    ("lore", "world", "背景知識", "📜", LORE_ABOUT, {**LORE_PROPS, **SHARED_PROPS, **CHECK_PROPS}, None),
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


def _norm(col: str, v: Any) -> Any:
    """A shared column's plain value in one form, to tell whether it changed: text "" when empty, a number or None,
    a relation's IDs in order, an address or None."""
    kind = next(iter(SHARED_PROPS[col]))
    if kind == "relation":
        return sorted(bare(x) for x in (v or []))
    if kind == "number":
        return None if v is None else (int(v) if isinstance(v, float) and v.is_integer() else v)
    if kind == "url":
        return v or None
    return v or ""


def _domain(url: str) -> str:
    m = re.match(r"https?://([^/?#\s]+)", url or "")
    return m[1].lower().removeprefix("www.") if m else ""


def row_values(row: dict) -> Dict[str, Any]:
    return {k: plain(p) for k, p in (row.get("properties") or {}).items()}


class Sync:
    def __init__(self, db: Callable, api: Callable, root: str, kept: Optional[Dict[str, Callable]] = None):
        self.db, self.api, self.root, self.kept = db, api, bare(root), kept or {}
        with db() as conn:
            conn.executescript(SCHEMA)
            have = [r[1] for r in conn.execute("PRAGMA table_info(notion_sync)")]
            # what the row's check columns were when last read, and the note's version then; what its shared columns were last sent as
            for col, kind in (("check_hash", "TEXT"), ("check_version", "INTEGER"), ("shared", "TEXT")):
                if col not in have:
                    conn.execute(f"ALTER TABLE notion_sync ADD COLUMN {col} {kind}")
            self.refile(conn)

    @staticmethod
    def filing_of(v: Dict[str, Any], names: Dict[str, str]) -> Dict[str, Any]:
        """What a submission (its columns as plain values) says a note is filed under, what is not right left out.
        names: 資料來源 rows by ID."""
        out = {}
        for col, field in SHARED.items():
            if col not in v:
                continue
            x = v[col]
            if field == "source_names":
                x = [names[i] for i in (x or []) if i in names]
                if not x:
                    continue                         # none named: guessed from its address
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
            got = {f: x for f, x in self.filing_of(v, {}).items() if f not in ("source_names", "source_url")}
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
            conn.execute("INSERT OR REPLACE INTO notion_state VALUES (?,?)", (key, value))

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
        for key, parent, title, icon, about, columns, seed in DBS:
            columns = {k: ({"relation": {"database_id": ids[v["relation"]], "type": "single_property", "single_property": {}}}
                           if isinstance(v.get("relation"), str) else v) for k, v in columns.items()}
            dbid = self.find(under[parent], f"db:{key}", title, "child_database")
            if not dbid:
                dbid = bare(self.api("POST", "/databases", {
                    "parent": {"type": "page_id", "page_id": ids[parent]}, "icon": {"type": "emoji", "emoji": icon},
                    "title": _text(title), "description": _text(about), "properties": columns})["id"])
                if key == "lore":
                    self.drop("lore")                # a new database: every row goes in again
                self.put(f"read:{key}", "")
                for values in seed or []:
                    self.api("POST", "/pages", {"parent": {"database_id": dbid}, "properties": props(columns, values)})
            else:
                have = self.api("GET", f"/databases/{dbid}").get("properties", {})
                missing = {k: v for k, v in columns.items() if k not in have and "title" not in v}
                for k, v in columns.items():         # a choice new here is added to a select column (the ones it had kept)
                    if k in have and "select" in v and "select" in have[k]:
                        old = (have[k]["select"] or {}).get("options") or []
                        new = [o for o in v["select"]["options"] if o["name"] not in {x.get("name") for x in old}]
                        if new:
                            missing[k] = {"select": {"options": old + new}}
                if missing:                          # a column taken away (or new here) is put in
                    self.api("PATCH", f"/databases/{dbid}", {"properties": missing})
            self.put(f"db:{key}", dbid)
            ids[key] = dbid
        return ids

    def drop(self, kind: str) -> None:
        with self.db() as conn:
            conn.execute("DELETE FROM notion_sync WHERE kind=?", (kind,))

    def me(self) -> str:
        """Who this integration is in Notion: rows it edited last were not changed by anyone else."""
        who = self.get("bot")
        if not who:
            who = bare(self.api("GET", "/users/me").get("id", ""))
            self.put("bot", who)
        return who

    # ------------------------------------------------------------------ reading back
    def read(self, key: str, dbid: str) -> List[dict]:
        """Rows edited since the last look (a backup kept of each, but of 背景知識); the look moves on."""
        since = self.get(f"read:{key}") or None
        rows = self.query(dbid, since)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db() as conn:
            for r in rows:
                if key == "sources":
                    self.renamed(conn, bare(r["id"]), row_values(r).get("名稱") or "")
                if key != "lore":
                    conn.execute("INSERT OR REPLACE INTO notion_rows VALUES (?,?,?,?,?)",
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
                if h != (was["check_hash"] or _hash(CHECK_EMPTY)):
                    if got["查核結果"] != "未查核":
                        lore.check(conn, n["id"], got["查核結果"], got["查核說明"], got["建議改法"], got["查核依據"],
                                   got["查核者"], via="notion")
                        report["checks"] += 1
                    conn.execute("UPDATE notion_sync SET check_hash=?, check_version=? WHERE kind='lore' AND local_id=?",
                                 (h, n["version"] if got["查核結果"] != "未查核" else None, n["id"]))
                if bare(((r.get("last_edited_by") or {}).get("id")) or "") != bot:
                    # someone else edited the row: what they changed in the shared columns is kept on the note;
                    # if they changed the server's columns, those go back as they were
                    sent = json.loads(was["shared"]) if was.get("shared") else {}
                    names = {i: name for i, name, _ in self.sources()}
                    who = got["查核者"] or "協作者"
                    back = False
                    for col, field in SHARED.items():
                        now = _norm(col, v.get(col))
                        if col not in v or now == sent.get(col, _norm(col, None)):
                            continue
                        x = [names[i] for i in now if i in names] if field == "source_names" else \
                            ("" if now is None else now) if field == "source_url" else now
                        try:
                            if _lore.set_meta(conn, n["id"], {field: x}, who, "notion"):
                                report["filings"] += 1
                            sent[col] = now
                        except ValueError:            # not a value it may have: put back as the note has it
                            back = True
                    conn.execute("UPDATE notion_sync SET shared=? WHERE kind='lore' AND local_id=?",
                                 (json.dumps(sent, ensure_ascii=False), n["id"]))
                    if back:
                        conn.execute("UPDATE notion_sync SET shared='{}' WHERE kind='lore' AND local_id=?", (n["id"],))
                    n = conn.execute("SELECT * FROM lore_notes WHERE id=?", (n["id"],)).fetchone()
                    mine = self.lore_values(dict(n), self.context())
                    if any(v.get(k) != x for k, x in mine.items() if LORE_PROPS[k] != {"date": {}}):
                        conn.execute("UPDATE notion_sync SET props_hash='' WHERE kind='lore' AND local_id=?", (n["id"],))

    def read_submissions(self, rows: List[dict], report: dict) -> None:
        """Submissions ticked 送出 and not taken in yet: each a draft note, or turned back with why."""
        from fastapi import HTTPException
        from . import lore
        write = self.kept.get("write")
        if not write:
            return
        for r in rows:
            nid, v = bare(r["id"]), row_values(r)
            if not v.get("送出") or (v.get("處理狀態") or "待處理") != "待處理":
                continue
            with self.db() as conn:
                done = conn.execute("SELECT note_id FROM lore_submissions WHERE notion_id=? AND note_id IS NOT NULL", (nid,)).fetchone()
            if done:
                continue
            title, text = " ".join((v.get("標題") or "").split()), (v.get("內容") or "").strip()
            about = [a for a in (v.get("關於") or []) if a] or ([title] if title else [])
            source = " ".join(x for x in ((v.get("來源說明") or "").strip(), (v.get("來源網址") or "").strip(),
                                          f"（{v['授權'].strip()}）" if (v.get("授權") or "").strip() else "") if x)
            why = ("沒有標題" if not title else "沒有內容" if not text else "沒有來源（來源網址或來源說明）" if not source
                   else "標題超過 120 字" if len(title) > 120 else "內容超過 4000 字" if len(text) > 4000 else None)
            note = None
            if not why:
                on = (v.get("日期") or "").strip()
                meta = self.filing_of(v, {i: name for i, name, _ in self.sources()})
                try:
                    note = write(lore.NoteIn(title=title, text=text, about=about[:20], sources=[source[:500]],
                                             by=(v.get("投稿者") or "").strip()[:80] or "協作者",
                                             kind="event" if v.get("種類") == "活動" else "basic",
                                             on=on if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", on) else None, **meta), "協作者")
                except HTTPException as e:
                    why = str(e.detail)
                except ValueError as e:              # the note's own checks (lengths, the day's form)
                    why = str(e)[:300]
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.db() as conn:
                conn.execute("INSERT OR REPLACE INTO lore_submissions VALUES (?,?,?,?)",
                             (nid, note["id"] if note else None, json.dumps(v, ensure_ascii=False), stamp))
            if note:
                self.api("PATCH", f"/pages/{nid}", {"properties": props(SUB_PROPS, {
                    "處理狀態": "已收成草稿", "伺服器筆記ID": note["id"],
                    "處理說明": "已收進背景知識，是一則草稿。之後要修正，請到「世界知識 → 背景知識」用查核欄位。"})})
                report["submissions"] += 1
            else:
                self.api("PATCH", f"/pages/{nid}", {"properties": props(SUB_PROPS, {
                    "處理狀態": "退回", "處理說明": f"沒有收下：{why}。改好之後把處理狀態改回「待處理」。"})})
                report["turned_back"] += 1

    # ------------------------------------------------------------------ lore notes
    def pages(self) -> Dict[int, dict]:
        with self.db() as conn:
            return {r["id"]: dict(r) for r in conn.execute("SELECT id, site, title, url FROM lore_pages")}

    def context(self) -> Dict[str, Any]:
        """What the rows are made from beside the notes: the kept pages, who last filed each note, the sources' rows."""
        with self.db() as conn:
            filers = {r["note_id"]: r["by"] for r in conn.execute(
                "SELECT note_id, by FROM lore_meta_log WHERE field IN (%s) ORDER BY id" % ",".join("?" * len(_lore.FILED)), _lore.FILED)}
        return {"pages": self.pages(), "filers": filers, "sources": self.sources()}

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
        ids = {}
        for i, name, _ in ctx["sources"]:
            ids.setdefault(name, i)
        out = {}
        for col, field in SHARED.items():
            v = n.get(field)
            if field == "source_names":
                v = [ids[x] for x in json.loads(v or "[]") if x in ids]
            elif field == "source_url":
                v = (cls.addresses(n, ctx["pages"]) or [None])[0] if v is None else v
            out[col] = _norm(col, v)
        return out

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
        ctx = self.context()
        self.guess_sources(notes, ctx)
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

    # ------------------------------------------------------------------ the status page
    def status_page(self, nid: str, report: dict) -> None:
        lore = report["lore"]
        counts = (f"背景知識：共 {lore['total']} 筆（已確認 {lore['confirmed']}、草稿 {lore['draft']}、已移除 {lore['removed']}；"
                  f"查核後先不用的 {lore['held_back']}）。分類：已分類 {lore['filed']['已分類']}、部分分類 {lore['filed']['部分分類']}、"
                  f"未分類 {lore['filed']['未分類']}")
        did = report["created"] or report["updated"] or report["removed"] or report["checks"] or report["submissions"] or report["filings"]
        if self.get("status_hash") == _hash([3, counts]) and not did:
            return
        when = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
        blocks = [
            _para(FOOT),
            _para("同步大約每 30 分鐘一輪，只送有變動的資料，而且送得很慢（每次間隔幾秒），不會搶到同一個 Notion 裡其他程式的額度。"
                  "伺服器上刪掉的資料，這裡不會刪，只會標成「已移除」。"),
            _heading("分類"),
            _bullet("世界知識", rest="：背景知識（首領、副本、區域、陣營、活動），之後會加知識條目和時間線。"),
            _bullet("虛擬居民", rest="：之後放角色卡和居民的記憶。"),
            _bullet("虛擬玩家", rest="：預留，之後再做。"),
            _bullet("協作區", rest="：和協作者一起找資料、查核知識。工作單、資料來源、知識投稿是 Notion 這邊的正本，伺服器每一輪讀回來並留一份備份。"),
            _heading("最近一次有變動的同步"),
            _para(f"時間：{when}（台灣時間）"),
            _para(f"這次：新增 {report['created']}、更新 {report['updated']}、標成已移除 {report['removed']}；"
                  f"讀到查核 {report['checks']}、讀到分類 {report['filings']}、收下投稿 {report['submissions']}、退回投稿 {report['turned_back']}"),
            _para(counts),
        ]
        if report["errors"]:
            blocks.append(_para(f"有 {len(report['errors'])} 筆沒送成功，下一輪會再試。"))
        self.replace_body(nid, blocks)
        self.put("status_hash", _hash([3, counts]))

    def run(self) -> dict:
        report = {"created": 0, "updated": 0, "removed": 0, "checks": 0, "checks_reset": 0, "filings": 0, "submissions": 0,
                  "turned_back": 0, "errors": [], "lore": {}}
        ids = self.structure()
        for key in ("tasks", "sources"):
            self.read(key, ids[key])
        self.read_submissions(self.read("submissions", ids["submissions"]), report)
        self.read_checks(self.read("lore", ids["lore"]), report)
        self.sync_lore(ids["lore"], report)
        self.status_page(ids["status"], report)
        return report


def register(app, db, owner_only, client: Optional[Callable] = None, root: Optional[str] = None,
             kept: Optional[Dict[str, Callable]] = None) -> Dict[str, Any]:
    """GET /api/v1/notion: how syncing goes; POST /api/v1/notion/sync: a sync now (both the server's own token only).
    Syncs by itself only in a server that is really started, and only when AH_NOTION_TOKEN and AH_NOTION_PAGE are set.
    `kept`: lore.register's deeds, to take submissions in as drafts."""
    token, page = settings()
    root = page_id(root) if root else page
    api = client or (Client(token) if token else None)
    sync = Sync(db, api, root, kept) if api and root else None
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
