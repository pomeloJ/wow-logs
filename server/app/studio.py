"""旁白後台 (BETA): the owner's page for narrations — every session, which of them is told and how,
the lines themselves, the styles and their prompts, and the services that write and speak them.

Like the rest of /admin it asks for no password and answers only to computers on the server's own
network (admin.local_only). From here, and only from here, the server calls outside services:

* a language model that writes the lines from a session's brief (narration.py): any service that
  speaks the OpenAI chat-completions protocol; Poe by default (https://api.poe.com/v1);
* a voice that speaks them: none (the viewer's browser speaks, free), Microsoft Edge's online
  voices (free, through the `edge-tts` package; not an official service, it may stop working),
  or ElevenLabs (paid, with the owner's key).

What is sent out is the session's brief (names of characters, what they did) or a line's text.
The keys are kept in the server's database and never sent back to a page: a page only learns
whether one is set. Spoken lines are kept as files beside the database, named by what was said
and in which voice, so a line is spoken once and a changed line is spoken again.

A session is written in one go (the model is given the brief and answers with every line) or in
steps (drafting.py: the session understood, its topics planned, its lines written a stretch at a
time, then checked against the data); what every step left is kept (narration_work) and shown,
and a run can start again from any step. A style can be given a template: a session told well in
it, whose lines the writer of every other session is shown as the tone to keep.

音效: a few short sounds the replay plays at its moments (a level gained, a boss pulled or
felled, somebody down or raised, a quest done, a dungeon entered, a thing looted): the same for
every session, made once by ElevenLabs from a description (SOUNDS, which the owner may change),
kept beside the spoken lines and given to anyone (they say nothing about anybody).

補背景: what a session's dungeons, bosses and zones are, when nothing is kept about them yet (lore.py):
the model names the wiki page of each (the game shows their names in Chinese, the wiki is in
English), the page is fetched from the one wiki lore.py knows and kept, and the model writes a
short note from it, a draft like any other until the owner confirms it. A page that turns out to
be about something else gives no note. A name that led nowhere is remembered (lore_misses) and
not tried again unless asked to. Done before a session is written in steps, or on its own.

背景音樂: tracks the owner puts here (MP3 files, made wherever), each for one or more moods of a
replay (MOODS), with tags and a few words about what it sounds like. A replay plays them, quieter
under a spoken line, in the sessions the owner switched music on for, or in every session. The
files are given with a session's link, like its spoken lines. Which track plays when: by the mood
of the moment as the replay sees it (a boss, somebody down, a dungeon, the road), or, once a
session has been 配樂 (scored), by its cues: the model reads the session and the library (moods,
tags, descriptions) and says from which moment which track plays. Cues name tracks by number; a
cue whose track is gone is left out.

Writing and speaking take a while, so each runs in the background as a job the page asks about.
"""
import asyncio
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import drafting, film, lore, narration
from .admin import local_only
from . import dbconn

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = {"llm_base": "https://api.poe.com/v1", "llm_model": "", "tts_provider": "browser",
            "edge_voice": "zh-TW-HsiaoChenNeural", "eleven_voice": "", "eleven_model": "eleven_v4_turbo",
            "eleven_stability": "0.5", "eleven_similarity": "0.75", "eleven_language": "zh", "voice_tags": "0"}
TAGGED = ("eleven_v3", "eleven_v4")              # the ElevenLabs models that take delivery tags in the text
ELEVEN = "https://api.elevenlabs.io"
SECRETS = ("llm_key", "eleven_key")
EDGE_VOICES = [{"id": "zh-TW-HsiaoChenNeural", "name": "曉臻（女）"}, {"id": "zh-TW-YunJheNeural", "name": "雲哲（男）"},
               {"id": "zh-TW-HsiaoYuNeural", "name": "曉雨（女）"}]
PROVIDERS = [{"id": "browser", "name": "瀏覽器內建語音", "cost": "免費", "note": "不產生聲音檔，由看回放的人的瀏覽器唸；好不好聽看對方的瀏覽器"},
             {"id": "edge", "name": "Microsoft Edge 線上語音", "cost": "免費", "note": "接近真人；不是正式服務，哪天可能失效"},
             {"id": "elevenlabs", "name": "ElevenLabs", "cost": "付費", "note": "需要 API 金鑰和聲音 ID"}]
FIND = ("你熟悉《魔獸世界》的中文（臺灣）和英文名稱。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。",
        """下面是遊戲裡顯示的中文名字。給每一個在 Warcraft Wiki（warcraft.wiki.gg，英文）上那個條目的標題。
回傳：{"pages": [{"n": 下面的編號, "title": "英文條目標題"}]}
- 標題要是條目的正式英文名稱（例如 黑澗深淵 是 Blackfathom Deeps，阿庫麥爾 是 Aku'mai）。
- 不確定是哪一個條目的，`title` 給 null，不要猜。

""")
NOTE = ("你替遊戲回放的旁白整理背景筆記：讀一頁英文維基，用繁體中文寫幾句。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。",
        """## 要做的事
上面是 Warcraft Wiki 的一頁。替「{name}」（{kind}）寫一則背景筆記，回傳：
{{"match": true, "title": "筆記的標題（十個字以內，例如 {name}的來歷）", "text": "筆記"}}
- 繁體中文、臺灣用語，三到五句，80 到 220 個字。講它是什麼、有什麼來歷、有什麼值得在旁白裡提的趣事。
- 只寫這一頁裡有的事，不要加自己知道的。只寫事實，不要寫「旁白可以怎麼講」這種給寫稿的人的建議。
- 這一頁可能寫到好幾個資料片的事。玩家玩的是最早那個時期（等級上限 60）的版本：只取那個時期的事，後來的改版、資料片裡的變化都不要寫。
- 專有名詞用遊戲裡的中文名字；這個東西本身就叫「{name}」。不知道中文名字的人名、地名，保留英文。
- 這一頁如果講的不是「{name}」，回傳 {{"match": false}}。
""")
SYSTEM = "你是替一場遊戲冒險寫旁白稿的人。照使用者給的資料和規則寫。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。"
HASH = re.compile(r"^[0-9a-f]{20}\.mp3$")
SOUND_FILE = re.compile(r"^[a-z]{2,12}-[0-9a-f]{12}\.mp3$")
MUSIC_FILE = re.compile(r"^[0-9a-f]{16}\.mp3$")
MUSIC_MAX = 25 * 1024 * 1024
MOODS = {"calm": "趕路、野外、飛行", "town": "城鎮、休息、交任務", "drive": "副本裡清怪", "boss": "首領戰",
         "danger": "危機（有人倒下、被圍）", "victory": "勝利、收尾"}
SCORE = ("你是替一場遊戲冒險的回放選背景音樂的人。照使用者給的資料和曲庫選。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。",
         """## 這一步要做的事：替這一場的回放排背景音樂
上面是這一場的資料，和可以用的曲子（曲庫）。決定從哪個時刻起播哪一首，回傳：
{"cues": [{"t": "從這個時刻起（UTC，抄時間軸上 Z 結尾的時間）", "track": 曲子的編號, "why": "為什麼是這首，十個字以內"}]}
- 第一個 `t` 是這一場開始的時間；一首播到下一個 `t` 為止。照時間先後排。
- 照場面選：看每首的「用在」「標籤」「描述」，挑最貼那一段氣氛的。趕路和飛行、進城和休息補給、副本裡清怪、首領戰、
  有人倒下或被圍的危機、打完之後和回程，曲庫裡各有曲子時就換。
- 首領戰：在開打的時刻換成首領戰的曲子，首領倒下之後換回清怪的；幾分鐘內連著的首領戰可以不換回來。
- 危機：有人接連倒下、被圍的地方換成危機的曲子，人救起來、隊伍重整好之後換回來。平順的首領戰不算危機。
- 收尾：最後一場首領戰打完、出副本、回城交任務的那一段，用勝利或城鎮的曲子，不要一路緊張到結束。
- 同一種場面有好幾首時輪著用，不要整場只用一兩首；也不要換得太碎：整場 6 到 24 段，除了首領戰和危機，一段至少三分鐘。
- 只能用曲庫裡的編號。
""")
SOUNDS = {            # key: (name, when the replay plays it, what ElevenLabs is asked for, seconds)
    "level": ("升級", "有人升級、拿到成就", "Bright magical level-up chime, a rising shimmer ending in a short triumphant sparkle, fantasy game sound effect", 2.0),
    "pull": ("首領開打", "首領戰開始", "One deep war horn blast with a single heavy drum hit, the start of a boss battle, fantasy game sound effect", 2.0),
    "boss": ("首領倒下", "打倒首領", "A warm, noble victory fanfare: a timpani hit, then French horns and low strings play a short rising major chord that rings out and fades, full and mellow, clearly audible, no piercing trumpets, no cymbal crash, fantasy game boss defeated sound effect", 3.0),
    "death": ("隊友倒下", "隊伍裡有人倒下、首領戰失敗", "A low muffled thud and a short dark descending tone, a hero falls in battle, fantasy game sound effect", 1.5),
    "revive": ("復活", "有人被救起來", "A soft swell of holy light with gentle bells, a resurrection spell, fantasy game sound effect", 2.0),
    "quest": ("完成任務", "完成一個任務", "A short cheerful quest complete jingle, a parchment scroll flourish with one small bell, fantasy game sound effect", 1.5),
    "enter": ("進副本", "進入副本", "A heavy stone dungeon door grinding open with a deep echo, fantasy game sound effect", 2.5),
    "loot": ("拾取", "撿到東西（很小聲，幾秒內只響一次）", "A small pouch of coins picked up, one short soft clink, fantasy game sound effect", 0.8),
}
STYLE_KEY = re.compile(r"^[a-z][a-z0-9_-]{1,23}$")


class SettingsIn(BaseModel):
    llm_base: Optional[str] = Field(None, max_length=200)
    llm_key: Optional[str] = Field(None, max_length=400, description="left out: kept as it is; empty: removed")
    llm_model: Optional[str] = Field(None, max_length=120)
    tts_provider: Optional[str] = None
    edge_voice: Optional[str] = Field(None, max_length=80)
    eleven_key: Optional[str] = Field(None, max_length=400)
    eleven_voice: Optional[str] = Field(None, max_length=80)
    eleven_model: Optional[str] = Field(None, max_length=80)
    eleven_stability: Optional[float] = Field(None, ge=0, le=1)
    eleven_similarity: Optional[float] = Field(None, ge=0, le=1)
    eleven_language: Optional[str] = Field(None, max_length=8)
    voice_tags: Optional[bool] = None


class StyleIn(BaseModel):
    label: str = Field(min_length=1, max_length=20)
    prompt: str = Field(min_length=1, max_length=4000)
    enabled: bool = True
    position: int = 0
    delivery: Optional[str] = Field(None, max_length=200, description="a direction put before every line for a voice that takes one")
    stability: Optional[float] = Field(None, ge=0, le=1, description="how steady the voice stays in this style; none: the setting's")


class RulesIn(BaseModel):
    rules: str = Field("", max_length=20000, description="empty: back to the server's own rules")


class LinesIn(BaseModel):
    lines: List[Dict[str, Any]]
    overview: Optional[str] = Field(None, max_length=2000)


class FilmIn(BaseModel):
    total: float = Field(..., gt=0, le=36000, description="seconds the replay lasts")
    points: List[List[float]] = Field(..., min_length=2, max_length=20000, description="[moment in ms, second of the film]")


class TemplateIn(BaseModel):
    token: str = Field(min_length=1, max_length=1500, description="the session (or a part of it, token~part) whose narration in this style is the one to write after")


class Unreadable(RuntimeError):
    """A model's answer that is not what was asked for: worth asking once more."""


class TrackIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    moods: List[str] = Field(default_factory=list, max_length=12)
    volume: float = Field(0.3, ge=0, le=1)
    tags: List[str] = Field(default_factory=list, max_length=12, description="a few words each: what it sounds like, where it fits")
    about: str = Field("", max_length=300, description="what the track is like, for whoever chooses the music of a session")


class CueIn(BaseModel):
    t: str
    track: int
    why: Optional[str] = Field(None, max_length=80)


class CuesIn(BaseModel):
    cues: List[CueIn] = Field(max_length=60)


class SoundIn(BaseModel):
    prompt: Optional[str] = Field(None, max_length=450, description="what it should sound like, in English; none or empty: the server's own")
    seconds: Optional[float] = Field(None, ge=0.5, le=10)


class SampleIn(BaseModel):
    text: str = Field("晚上十一點，五個人在旅店集合，目的地只有一個。", min_length=1, max_length=300)
    voice: Optional[str] = Field(None, max_length=80, description="an ElevenLabs voice to try instead of the chosen one")
    style: Optional[str] = Field(None, description="speak it the way this narration style is spoken")


class AddVoiceIn(BaseModel):
    owner: str = Field(min_length=1, max_length=120)
    voice: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)


def tagged(cfg: Dict[str, str]) -> bool:
    return cfg["tts_provider"] == "elevenlabs" and cfg["eleven_model"].startswith(TAGGED)


def said(cfg: Dict[str, str], style: Optional[Dict[str, Any]], line: Dict[str, Any]) -> str:
    """What the voice is given for a line: the line itself, or, for a voice that takes direction, the
    style's direction and the line as it was marked for speaking."""
    if not tagged(cfg):
        return line["text"]
    lead = ((style or {}).get("delivery") or "").strip()
    return (lead + " " if lead else "") + (line.get("say") or line["text"])


def tuned(cfg: Dict[str, str], style: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """The settings with this style's own steadiness, when it has one."""
    if style and style.get("stability") is not None:
        return {**cfg, "eleven_stability": str(style["stability"])}
    return cfg


def chat(cfg: Dict[str, str], system: str, user: str) -> str:
    """One answer from a service that speaks the OpenAI chat-completions protocol."""
    import httpx
    r = httpx.post(cfg["llm_base"].rstrip("/") + "/chat/completions", timeout=300,
                   headers={"Authorization": f"Bearer {cfg['llm_key']}"},
                   json={"model": cfg["llm_model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    if r.status_code != 200:
        raise RuntimeError(f"語言模型服務回了 {r.status_code}：{r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


def speak(cfg: Dict[str, str], text: str) -> bytes:
    """One line as an MP3, by the voice the settings name."""
    if cfg["tts_provider"] == "edge":
        try:
            import edge_tts
        except ImportError:
            raise RuntimeError("伺服器沒有安裝 edge-tts（pip install edge-tts）")

        async def run() -> bytes:
            out = b""
            async for part in edge_tts.Communicate(text, cfg["edge_voice"]).stream():
                if part["type"] == "audio":
                    out += part["data"]
            return out
        data = asyncio.run(run())
        if not data:
            raise RuntimeError("Edge 語音沒有回傳聲音")
        return data
    if cfg["tts_provider"] == "elevenlabs":
        import httpx
        body: Dict[str, Any] = {"text": text, "model_id": cfg["eleven_model"],
                                "voice_settings": {"stability": float(cfg["eleven_stability"] or 0.5),
                                                   "similarity_boost": float(cfg["eleven_similarity"] or 0.75)}}
        if cfg.get("eleven_language") and not cfg["eleven_model"].startswith("eleven_multilingual_v2"):
            body["language_code"] = cfg["eleven_language"]
        r = httpx.post(f"{ELEVEN}/v1/text-to-speech/{cfg['eleven_voice']}", timeout=120,
                       params={"output_format": "mp3_44100_128"}, headers={"xi-api-key": cfg["eleven_key"]}, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"ElevenLabs 回了 {r.status_code}：{r.text[:300]}")
        return r.content
    raise RuntimeError("目前選的是瀏覽器內建語音，不需要產生聲音檔")


def effect(cfg: Dict[str, str], text: str, seconds: float) -> bytes:
    """A short sound as an MP3, made by ElevenLabs from a description."""
    import httpx
    r = httpx.post(f"{ELEVEN}/v1/sound-generation", timeout=120, params={"output_format": "mp3_44100_128"},
                   headers={"xi-api-key": cfg["eleven_key"]}, json={"text": text, "duration_seconds": seconds, "prompt_influence": 0.4})
    if r.status_code != 200:
        raise RuntimeError(f"ElevenLabs 回了 {r.status_code}：{r.text[:300]}")
    return r.content


def parse(answer: str, need: Optional[str] = "lines") -> Dict[str, Any]:
    """The JSON object in a model's answer, whatever it wrapped it in; `need`: a list it must have."""
    a, b = answer.find("{"), answer.rfind("}")
    if a < 0 or b <= a:
        raise Unreadable("模型沒有回傳 JSON：" + answer[:200])
    try:
        got = json.loads(answer[a:b + 1])
    except ValueError as e:
        raise Unreadable(f"模型回傳的 JSON 讀不懂（{e}）：" + answer[a:a + 200])
    if not isinstance(got, dict) or (need and not isinstance(got.get(need), list)):
        raise Unreadable(f"模型回傳的 JSON 裡沒有 {need}")
    return got


def register(app, db, groups: Dict[str, Callable], world, folder: str, llm: Optional[Callable] = None,
             tts: Optional[Callable] = None, kept: Optional[Dict[str, Callable]] = None, sfx: Optional[Callable] = None) -> None:
    """`groups`: the session helpers of groups.py (sessions, brief, by_token, detail); `kept`: the deeds of
    lore.py (the background shared by the whole server), done from here as the owner."""
    llm, tts, sfx = llm or chat, tts or speak, sfx or effect
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS narration_sounds (key TEXT PRIMARY KEY, prompt TEXT, seconds REAL, file TEXT, updated_at TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS lore_misses (name TEXT PRIMARY KEY, why TEXT, tried_at TEXT)")
        conn.executescript("CREATE TABLE IF NOT EXISTS narration_music (id AUTO_ID, name TEXT NOT NULL, file TEXT NOT NULL, moods TEXT NOT NULL, "
                     "volume REAL NOT NULL, size INTEGER, updated_at TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS narration_music_on (character_id TEXT NOT NULL, group_id TEXT NOT NULL, PRIMARY KEY (character_id, group_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS narration_cues (character_id TEXT NOT NULL, group_id TEXT NOT NULL, cues TEXT NOT NULL, author TEXT, "
                     "updated_at TEXT, PRIMARY KEY (character_id, group_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS narration_film (character_id TEXT NOT NULL, group_id TEXT NOT NULL, total REAL NOT NULL, "
                     "points TEXT NOT NULL, updated_at TEXT, PRIMARY KEY (character_id, group_id))")
        have = set(dbconn.columns(conn, "narration_music"))
        for col in ("tags", "about"):                # added after the first servers had the table
            if col not in have:
                conn.execute(f"ALTER TABLE narration_music ADD COLUMN {col} TEXT")
    only = [Depends(local_only)]
    by_token, detail = groups["by_token"], groups["detail"]
    jobs: Dict[str, Dict[str, Any]] = {}
    lock = threading.Lock()
    now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")       # noqa: E731

    def config(conn) -> Dict[str, str]:
        return {k: narration.setting(conn, k, DEFAULTS.get(k, "")) or "" for k in (*DEFAULTS, *SECRETS)}

    def voice_tag(cfg: Dict[str, str]) -> Optional[str]:
        return {"edge": f"edge|{cfg['edge_voice']}",
                "elevenlabs": f"elevenlabs|{cfg['eleven_voice']}|{cfg['eleven_model']}|{cfg['eleven_stability']}|{cfg['eleven_similarity']}|{cfg['eleven_language']}",
                }.get(cfg["tts_provider"])

    def place(s: Dict[str, Any]) -> str:
        return os.path.join(folder, hashlib.sha256(f"{s['character_id']}|{s['group_id']}".encode()).hexdigest()[:24])

    def name_of(cfg: Dict[str, str], text: str) -> Optional[str]:
        tag = voice_tag(cfg)
        return hashlib.sha1(f"{tag}|{text}".encode()).hexdigest()[:20] + ".mp3" if tag else None

    def voiced(cfg: Dict[str, str], s: Dict[str, Any], token: str, lines: List[Dict[str, Any]],
               style: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """The lines, each pointing at its spoken file when there is one in the voice now chosen
        (and, for a voice that takes direction, said the way this style is said now)."""
        for line in lines:
            line.pop("audio", None)
            name = name_of(tuned(cfg, style), said(cfg, style, line))
            if name and os.path.isfile(os.path.join(place(s), name)):
                line["audio"] = f"/api/v1/shared/party/{s.get('token') or token}/narration/audio/{name}"
        return lines

    def film_of(conn, s: Dict[str, Any]) -> Optional[film.Film]:
        """Where the session's moments fall in its replay, when the back office's page has said (film.py)."""
        row = conn.execute("SELECT total, points FROM narration_film WHERE character_id=? AND group_id=?", (s["character_id"], s["group_id"])).fetchone()
        try:
            return film.Film(json.loads(row["points"]), row["total"]) if row else None
        except (ValueError, TypeError):
            return None

    def job(key: str, **more: Any) -> None:
        with lock:
            jobs[key] = {**jobs.get(key, {}), **more, "at": now()}

    def start(key: str, work: Callable[[], str]) -> Dict[str, Any]:
        with lock:
            if jobs.get(key, {}).get("state") == "running":
                raise HTTPException(409, "這一場的這件事還在做")
            jobs[key] = {"state": "running", "message": "開始", "at": now()}

        def run() -> None:
            try:
                job(key, state="done", message=work())
            except HTTPException as e:
                job(key, state="error", message=str(e.detail))
            except Exception as e:                   # told to the page: a job must never die silently
                job(key, state="error", message=f"{type(e).__name__}: {e}"[:600])
        threading.Thread(target=run, daemon=True).start()
        return jobs[key]

    # ------------------------------------------------------------------ background a session lacks
    def lacking(conn, d: Dict[str, Any], again: bool = False) -> List[Dict[str, Any]]:
        """The dungeons, bosses and zones of a session nothing is written about yet: [{name, kind, page}], `page` a
        kept page about it that no note was written from. Without `again`, not the ones that led nowhere before."""
        inst = (d.get("instances") or [None])[0]
        names: Dict[str, str] = {}
        for n in d.get("instances") or []:
            names.setdefault(n, "副本")
        for e in d.get("encounters") or []:
            if e.get("name"):
                names.setdefault(e["name"], f"首領，在副本{inst}裡" if inst else "首領")
        spent: Dict[str, float] = {}                 # the zones the party stayed in, not the ones flown over or passed through
        at, zone, flying = None, None, False
        for e in [*(d.get("timeline") or []), {"type": "END", "timestamp": d.get("ended_at")}]:
            try:
                t = datetime.fromisoformat(str(e.get("timestamp")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if zone and at and not flying:
                spent[zone] = spent.get(zone, 0) + (t - at).total_seconds()
            at = t
            if e["type"] in ("FLIGHT_STARTED", "FLIGHT_ENDED"):
                flying = e["type"] == "FLIGHT_STARTED"
            if e["type"] == "ZONE_CHANGED" and e.get("zone_name"):
                zone = e["zone_name"]
        for n in sorted((z for z in spent if spent[z] >= 300), key=lambda z: -spent[z])[:4]:
            names.setdefault(n, "地區")
        names.pop(None, None)
        got = lore.about(conn, list(names))
        noted = {a for n in got["notes"] for a in n["about"]}
        missed = set() if again else {r["name"] for r in conn.execute("SELECT name FROM lore_misses")}
        paged = {a: p for p in got["pages"] for a in p["about"]}
        return [{"name": n, "kind": k, "page": paged.get(n)} for n, k in names.items() if n and n not in noted and n not in missed][:8]

    def fill(s: Dict[str, Any], cfg: Dict[str, str], tell: Callable[[str], None], again: bool = False) -> Dict[str, Any]:
        """Write a draft note about everything the session lacks background on. {made: [names], missed: [names], asked}."""
        with db() as conn:
            want = lacking(conn, detail(conn, s), again)
        made, missed, asked = [], [], 0
        if not want or not kept:
            return {"made": made, "missed": missed, "asked": asked}

        def miss(name: str, why: str, remember: bool = True) -> None:
            missed.append(name)
            if remember:                             # not tried again by itself; an answer that could not be read is
                with db() as conn:
                    conn.execute(dbconn.upsert("lore_misses", ("name", "why", "tried_at"), ("name",)), (name, why[:200], now()))
        look = [x for x in want if not x["page"]]
        titles: Dict[str, str] = {}
        got: Optional[Dict[str, Any]] = None
        if look:
            tell(f"補背景：找 {len(look)} 個名字的維基條目…")
            asked += 1
            try:
                got = parse(llm(cfg, FIND[0], FIND[1] + "\n".join(f"{n}. {x['name']}（{x['kind']}）" for n, x in enumerate(look, 1))), "pages")
            except Unreadable:
                got = None
            for p in got["pages"] if got else []:
                if (isinstance(p, dict) and isinstance(p.get("title"), str) and lore.TITLE.match(" ".join(p["title"].split()))
                        and isinstance(p.get("n"), int) and 1 <= p["n"] <= len(look)):
                    titles[look[p["n"] - 1]["name"]] = " ".join(p["title"].split())
        for x in want:
            name, page = x["name"], x["page"]
            if not page:
                if name not in titles:
                    miss(name, "模型不確定是哪個條目", got is not None)
                    continue
                tell(f"補背景：抓「{name}」的維基頁面（{titles[name]}）…")
                try:
                    page = kept["fetch"](lore.FetchIn(title=titles[name], about=[name]), "自動")
                except HTTPException as e:
                    miss(name, f"{titles[name]}：{e.detail}")
                    continue
            tell(f"補背景：寫「{name}」的筆記…")
            asked += 1
            try:
                note = parse(llm(cfg, NOTE[0], f"# {page['title']}\n\n{page['text'][:7000]}\n\n" + NOTE[1].format(name=name, kind=x["kind"])), None)
            except Unreadable as e:
                miss(name, str(e), False)
                continue
            text = " ".join(str(note.get("text") or "").split())
            if note.get("match") is False or len(text) < 20:
                miss(name, f"{page['title']} 這一頁講的不是它")
                with db() as conn:                   # the page is not about this name after all; kept only if it is about another
                    left = [a for a in page["about"] if a != name]
                    if left:
                        conn.execute("UPDATE lore_pages SET about=? WHERE id=?", (json.dumps(left, ensure_ascii=False), page["id"]))
                    else:
                        conn.execute("DELETE FROM lore_pages WHERE id=?", (page["id"],))
                continue
            kept["write"](lore.NoteIn(title=" ".join(str(note.get("title") or f"{name}的來歷").split())[:120], text=text[:4000], about=[name],
                                      sources=[f"page:{page['id']}"], by=cfg["llm_model"] + "（自動）"), "自動")
            with db() as conn:
                conn.execute("DELETE FROM lore_misses WHERE name=?", (name,))
            made.append(name)
        return {"made": made, "missed": missed, "asked": asked}

    @app.post("/api/v1/admin/narration/sessions/{token}/lore", include_in_schema=False, dependencies=only)
    def fill_lore(token: str, again: bool = False):
        """Have the model find and write the background this session lacks (`again`: also what led nowhere before)."""
        with db() as conn:
            s = by_token(conn, token)
            cfg = config(conn)
        if not cfg["llm_key"] or not cfg["llm_model"]:
            raise HTTPException(409, "還沒設定語言模型的金鑰或模型名稱（設定分頁）")
        key = f"{token}|lore|all"

        def work() -> str:
            got = fill(s, cfg, lambda m: job(key, message=m), again)
            if not got["made"] and not got["missed"]:
                return "這一場的副本、首領和地區都已經有背景了"
            return ("、".join(filter(None, [f"寫了 {len(got['made'])} 則草稿（{'、'.join(got['made'])}）" if got["made"] else "",
                                            f"{len(got['missed'])} 個找不到（{'、'.join(got['missed'])}）" if got["missed"] else ""]))
                    + "。草稿在「背景知識」分頁，對過再按確認")
        return start(key, work)

    # ------------------------------------------------------------------ the page and the sessions
    @app.get("/admin/narration", include_in_schema=False, dependencies=only)
    def page():
        return FileResponse(os.path.join(HERE, "studio.html"), media_type="text/html", headers={"Cache-Control": "no-store"})

    def summary(conn, cfg: Dict[str, str], s: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        tales, ways = narration.told(conn, s, True), {x["style"]: x for x in narration.styles(conn, True)}
        parts = conn.execute("SELECT COUNT(DISTINCT group_id) FROM group_narrations WHERE character_id=? AND group_id LIKE ?",
                             (s["character_id"], s["group_id"].replace("%", "") + "~%")).fetchone()[0]
        return {**row, "character_id": s["character_id"], "parts_told": parts,
                "told": [{"style": t["style"], "label": t["label"], "lines": len(t["lines"]), "author": t["author"], "updated_at": t["updated_at"],
                          "spoken": sum(1 for x in voiced(cfg, s, row["token"], t["lines"], ways.get(t["style"])) if x.get("audio"))} for t in tales]}

    @app.get("/api/v1/admin/narration/sessions", include_in_schema=False, dependencies=only)
    def sessions(limit: int = Query(200, ge=1, le=1000)):
        """Every group session on the server, newest first, with what has been written and spoken for it."""
        with db() as conn:
            cfg = config(conn)
            names = {r["id"]: r["full_name"] or r["name"] or r["id"] for r in conn.execute("SELECT id, name, full_name FROM characters")}
            found = [s for cid in names for s in groups["sessions"](conn, cid)]
            found.sort(key=lambda s: s["started_at"], reverse=True)
            items = [{**summary(conn, cfg, s, groups["brief"](conn, s)), "character": names[s["character_id"]]} for s in found[:limit]]
        return {"total": len(found), "items": items}

    @app.get("/api/v1/admin/narration/sessions/{token}", include_in_schema=False, dependencies=only)
    def session(token: str):
        """One session: what it was, and its narrations in full (every style, switched on or not)."""
        with db() as conn:
            s = by_token(conn, token)
            cfg = config(conn)
            d = detail(conn, s)
            tales, ways = narration.told(conn, s, True), {x["style"]: x for x in narration.styles(conn, True)}
            model = {r["style"]: (r["character_id"], r["group_id"]) for r in conn.execute("SELECT * FROM narration_templates")}
            steps = {r["style"] for r in conn.execute("SELECT DISTINCT style FROM narration_work WHERE character_id=? AND group_id=?",
                                                      (s["character_id"], s["group_id"]))}
            for t in tales:
                voiced(cfg, s, token, t["lines"], ways.get(t["style"]))
                t["template"] = model.get(t["style"]) == (s["character_id"], s["group_id"])
            lacks = [x["name"] for x in lacking(conn, d)]
            told_all = narration.told_parts(conn, s)
            noted = conn.execute("SELECT note FROM narration_notes WHERE character_id=? AND group_id=?",
                                 (s["character_id"], s.get("whole_group_id") or s["group_id"])).fetchone()
            base, whole = s["token"].partition("~")[0], s["whole_group_id"]
            told_parts: Dict[str, int] = {}
            for r in conn.execute("SELECT group_id, COUNT(*) AS n FROM group_narrations WHERE character_id=? AND group_id LIKE ? GROUP BY group_id",
                                  (s["character_id"], whole.replace("%", "") + "~%")):
                told_parts[r["group_id"].split("~", 1)[1]] = r["n"]
            info = groups["parts"](conn, s["whole"] if "whole" in s else s)
            parts = [{"id": p["id"], "kind": p["kind"], "name": p.get("name"), "run": p.get("run"), "within": p.get("within"),
                      "started_at": p["started_at"], "ended_at": p["ended_at"], "duration": p["duration"], "told": told_parts.pop(p["id"], 0)}
                     for p in info["items"]]
            parts += [{"id": k, "kind": "picked", "name": None, "started_at": None, "ended_at": None, "duration": None, "told": n}
                      for k, n in told_parts.items()]          # several parts taken together, told as one
            music = bool(conn.execute("SELECT 1 FROM narration_music_on WHERE character_id=? AND group_id=?", (s["character_id"], s["group_id"])).fetchone())
            music_all = narration.setting(conn, "music_all") == "1"
            movie = film_of(conn, s)
            for t in tales:                          # what its replay has no room to tell, and what it would wait for
                fitted = film.fit(t["lines"], movie) if movie else None
                t["film"] = {"cut": fitted["cut"], "tight": len(fitted["tight"])} if fitted else None
        return {"token": s["token"], "base": base, "part": s.get("part"), "parts": parts, "default_part": info["default"],
                "told": told_all, "note": noted["note"] if noted else "",
                "film": round(movie.total, 1) if movie else None, "worked": sorted(steps - {""}), "music": music, "music_all": music_all, "lacking": lacks,
                "started_at": s["started_at"], "ended_at": s["ended_at"],
                "owner": d["owner"], "members": d["members"], "zones": d["zones"], "instances": d["instances"],
                "encounters": [{"name": e.get("name"), "success": e.get("success"), "timestamp": e.get("timestamp")} for e in d.get("encounters") or []],
                "duration": d.get("duration"), "has_log": bool((d.get("meter") or {}).get("members") or d.get("skills")),
                "narrations": tales, "jobs": {k.split("|", 1)[1]: v for k, v in jobs.items() if k.startswith(token + "|")}}

    @app.get("/api/v1/admin/narration/sessions/{token}/brief", include_in_schema=False, dependencies=only, response_class=PlainTextResponse)
    def brief(token: str, style: str = "story"):
        """Exactly what the language model is given for this session in this style."""
        with db() as conn:
            s = by_token(conn, token)
            return PlainTextResponse(narration.brief_for(conn, s, detail(conn, s), style, world, templated=True, film=film_of(conn, s)),
                                     media_type="text/plain; charset=utf-8")

    @app.put("/api/v1/admin/narration/sessions/{token}/film", include_in_schema=False, dependencies=only)
    def save_film(token: str, body: FilmIn):
        """Where this session's moments fall in its replay, as the replay's own code places them (the page
        works it out with replay.js and sends it before a session is written or spoken): `points`, pairs of a
        moment (ms) and its second of the film."""
        try:
            movie = film.Film([(p[0], p[1]) for p in body.points if len(p) == 2], body.total)
        except ValueError as e:
            raise HTTPException(422, str(e))
        with db() as conn:
            s = by_token(conn, token)
            conn.execute(dbconn.upsert("narration_film", ("character_id", "group_id", "total", "points", "updated_at"), ("character_id", "group_id")),
                         (s["character_id"], s["group_id"], movie.total, json.dumps(movie.points()), now()))
        return {"total": round(movie.total, 1), "points": len(movie.ms)}

    def worked(conn, s: Dict[str, Any], style: str) -> Dict[str, Any]:
        """The steps kept for a session in a style (the understanding is the session's, whatever the style)."""
        rows = conn.execute("SELECT step, body, updated_at FROM narration_work WHERE character_id=? AND group_id=? AND "
                            "((style=? AND step!='understand') OR (style='' AND step='understand'))", (s["character_id"], s["group_id"], style))
        return {r["step"]: {"body": json.loads(r["body"]), "updated_at": r["updated_at"]} for r in rows}

    @app.get("/api/v1/admin/narration/sessions/{token}/work", include_in_schema=False, dependencies=only)
    def work_of(token: str, style: str = "story"):
        """What every step of the last stepwise writing left: `steps` by name (understand, plan, write, review)."""
        with db() as conn:
            s = by_token(conn, token)
            narration.style_of(conn, style)
            return {"steps": worked(conn, s, style), "order": [{"step": k, "name": drafting.NAMES[k]} for k in drafting.STEPS]}

    @app.post("/api/v1/admin/narration/sessions/{token}/generate", include_in_schema=False, dependencies=only)
    def generate(token: str, style: str = "story", steps: bool = False, start_at: str = Query("understand", alias="from")):
        """Have the language model write this session in this style (replacing what was kept in that style):
        in one go, or with `steps` in several (understand, plan, write, review), `from` being the step to
        start at, the ones before it used as the last run left them."""
        if start_at not in drafting.STEPS:
            raise HTTPException(422, f"the steps are: {', '.join(drafting.STEPS)}")
        with db() as conn:
            s = by_token(conn, token)
            narration.style_of(conn, style)
            cfg = config(conn)
        if not cfg["llm_key"] or not cfg["llm_model"]:
            raise HTTPException(409, "還沒設定語言模型的金鑰或模型名稱（設定分頁）")
        key = f"{token}|write|{style}"

        def work() -> str:
            with db() as conn:
                movie = film_of(conn, s)
                text = narration.brief_for(conn, s, detail(conn, s), style, world, templated=True, film=movie)
            job(key, message="等語言模型寫稿…")
            got = parse(llm(cfg, SYSTEM, text))
            lines = narration.checked(s, got["lines"])
            fitted = film.fit(film.settle(lines, movie), movie) if movie else {"lines": lines, "cut": 0, "tight": []}
            lines = fitted["lines"]
            with db() as conn:
                narration.keep(conn, s, style, lines, str(got.get("overview") or "")[:2000], cfg["llm_model"])
            return (f"寫好了，{len(lines)} 句" + (f"（{fitted['cut']} 句閒聊句在影片裡放不下，拿掉了）" if fitted["cut"] else "")
                    + (f"，有 {len(fitted['tight'])} 句比它在影片裡的位子長" if fitted["tight"] else ""))

        def stepwise() -> str:
            filled = {"made": [], "asked": 0}
            if start_at == "understand":             # background first, so the lines can use it; the writing goes on without it
                try:
                    filled = fill(s, cfg, lambda m: job(key, message=m))
                except Exception:
                    pass
            with db() as conn:
                d = detail(conn, s)
                st = narration.style_of(conn, style)
                f = film.filmed(narration.facts(conn, s, d, narration.recorder(conn, s, d), 8, world), film_of(conn, s))
                how, like = narration.rules(conn), narration.example(conn, style, s)
                kept = {k: v["body"] for k, v in worked(conn, s, style).items()}
            asked = [filled["asked"]]

            def ask(step: str, system: str, user: str, need: Optional[str]) -> Dict[str, Any]:
                for again in (False, True):          # an answer that cannot be read is asked for once more
                    asked[0] += 1
                    try:
                        return parse(llm(cfg, system, user), need)
                    except Unreadable as e:
                        if again:
                            raise RuntimeError(f"{drafting.NAMES[step]}：{e}")
                raise AssertionError

            def save(step: str, body: Any) -> None:
                with db() as conn:
                    conn.execute(dbconn.upsert("narration_work", ("character_id", "group_id", "style", "step", "body", "updated_at"), ("character_id", "group_id", "style", "step")),
                                 (s["character_id"], s["group_id"], "" if step == "understand" else style, step,
                                  json.dumps(body, ensure_ascii=False), now()))
            if start_at != "understand" and drafting.STEPS[drafting.STEPS.index(start_at) - 1] not in kept:
                raise RuntimeError(f"還沒有「{drafting.NAMES[drafting.STEPS[drafting.STEPS.index(start_at) - 1]]}」的結果，請從前面的步驟開始")
            got = drafting.run(ask, f, (st["label"], st["prompt"]), how, like, kept, save, lambda m: job(key, message=m), start_at)
            lines = narration.checked(s, got["lines"])
            with db() as conn:
                narration.keep(conn, s, style, lines, got["overview"], cfg["llm_model"] + "・分步")
            return (f"寫好了，{len(lines)} 句（分 {got['sections']} 段，問了模型 {asked[0]} 次；檢查改了 {got['fixed']} 句、"
                    f"刪 {got['dropped']} 句、補 {got['added']} 句" + (f"、影片裡放不下拿掉 {got['cut']} 句" if got["cut"] else "")
                    + (f"，還有 {got['left']} 個地方要人看" if got["left"] else "") + "）"
                    + (f"。先補了 {len(filled['made'])} 則背景草稿（{'、'.join(filled['made'])}）" if filled["made"] else ""))
        return start(key, stepwise if steps else work)

    @app.put("/api/v1/admin/narration/sessions/{token}/lines", include_in_schema=False, dependencies=only)
    def save_lines(token: str, body: LinesIn, style: str = "story"):
        """Keep lines edited by hand (replacing that style's)."""
        with db() as conn:
            s = by_token(conn, token)
            way = narration.style_of(conn, style)
            lines = narration.checked(s, body.lines)
            old = conn.execute("SELECT overview FROM group_narrations WHERE character_id=? AND group_id=? AND style=?",
                               (s["character_id"], s["group_id"], style)).fetchone()
            narration.keep(conn, s, style, voiced(config(conn), s, token, lines, way),
                           body.overview if body.overview is not None else (old["overview"] if old else None), "後台")
        return {"lines": len(lines)}

    def model_of(conn, style: str) -> Optional[Dict[str, Any]]:
        """The session that is a style's template, as a page names it."""
        row = conn.execute("SELECT * FROM narration_templates WHERE style=?", (style,)).fetchone()
        if not row:
            return None
        gid, _, part = row["group_id"].partition("~")
        s = next((x for x in groups["sessions"](conn, row["character_id"]) if x["group_id"] == gid), None)
        kept_ = conn.execute("SELECT lines_json FROM group_narrations WHERE character_id=? AND group_id=? AND style=?",
                             (row["character_id"], row["group_id"], style)).fetchone()
        if not s or not kept_:
            return {"gone": True, "updated_at": row["updated_at"]}
        about = groups["brief"](conn, s)
        start = datetime.fromtimestamp(int(part.split("-")[0]), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if part else s["started_at"]
        return {"token": about["token"] + (f"~{part}" if part else ""), "part": part or None, "zone_name": about.get("zone_name"), "started_at": start,
                "lines": len(json.loads(kept_["lines_json"])), "updated_at": row["updated_at"]}

    @app.put("/api/v1/admin/narration/styles/{style}/template", include_in_schema=False, dependencies=only)
    def save_template(style: str, body: TemplateIn):
        """This session's narration in this style is the one to write the others after."""
        with db() as conn:
            narration.style_of(conn, style)
            s = by_token(conn, body.token)
            if not conn.execute("SELECT 1 FROM group_narrations WHERE character_id=? AND group_id=? AND style=?",
                                (s["character_id"], s["group_id"], style)).fetchone():
                raise HTTPException(409, "這一場在這個風格還沒有旁白稿")
            conn.execute(dbconn.upsert("narration_templates", ("style", "character_id", "group_id", "updated_at"), ("style",)), (style, s["character_id"], s["group_id"], now()))
            return {"template": model_of(conn, style)}

    @app.delete("/api/v1/admin/narration/styles/{style}/template", include_in_schema=False, dependencies=only)
    def drop_template(style: str):
        with db() as conn:
            return {"removed": bool(conn.execute("DELETE FROM narration_templates WHERE style=?", (style,)).rowcount)}

    @app.delete("/api/v1/admin/narration/sessions/{token}/lines", include_in_schema=False, dependencies=only)
    def drop_lines(token: str, style: str = "story"):
        with db() as conn:
            s = by_token(conn, token)
            n = conn.execute("DELETE FROM group_narrations WHERE character_id=? AND group_id=? AND style=?",
                             (s["character_id"], s["group_id"], style)).rowcount
        return {"removed": bool(n)}

    @app.post("/api/v1/admin/narration/sessions/{token}/voice", include_in_schema=False, dependencies=only)
    def voice(token: str, style: str = "story"):
        """Speak this style's lines in the voice now chosen: one file per line, lines already spoken are kept."""
        with db() as conn:
            s = by_token(conn, token)
            cfg = config(conn)
            way = narration.style_of(conn, style)
            tale = next((t for t in narration.told(conn, s, True) if t["style"] == style), None)
            movie = film_of(conn, s)
        if not tale:
            raise HTTPException(404, "這個風格還沒有旁白稿")
        if not voice_tag(cfg):
            raise HTTPException(409, "目前選的是瀏覽器內建語音，不需要產生聲音檔（設定分頁可以換）")
        if cfg["tts_provider"] == "elevenlabs" and not (cfg["eleven_key"] and cfg["eleven_voice"]):
            raise HTTPException(409, "還沒設定 ElevenLabs 的金鑰或聲音 ID（設定分頁）")
        key = f"{token}|voice|{style}"

        def work() -> str:
            os.makedirs(place(s), exist_ok=True)
            made = 0
            told = {x["i"] for x in film.spread(tale["lines"], movie)} if movie else None      # the replay leaves the others out
            for n, line in enumerate(tale["lines"], 1):
                if told is not None and n - 1 not in told:
                    continue
                text = said(cfg, way, line)
                path = os.path.join(place(s), name_of(tuned(cfg, way), text))
                if not os.path.isfile(path):
                    job(key, message=f"第 {n}／{len(tale['lines'])} 句")
                    data = tts(tuned(cfg, way), text)
                    with open(path + ".part", "wb") as f:
                        f.write(data)
                    os.replace(path + ".part", path)
                    made += 1
            with db() as conn:                       # the lines as they are now, should they have been edited meanwhile
                now_ = next((t for t in narration.told(conn, s, True) if t["style"] == style), None)
                if now_:
                    narration.keep(conn, s, style, voiced(cfg, s, token, now_["lines"], way), now_["overview"], now_["author"])
            skipped = len(tale["lines"]) - len(told) if told is not None else 0
            return f"語音好了，新唸了 {made} 句，共 {len(tale['lines'])} 句" + (f"（{skipped} 句閒聊句在影片裡放不下，沒有唸）" if skipped else "")
        return start(key, work)

    @app.get("/api/v1/shared/party/{token}/narration/audio/{name}", include_in_schema=False)
    def audio(token: str, name: str):
        """A spoken line, for anyone with the session's link (as with the rest of its page)."""
        if not HASH.match(name):
            raise HTTPException(404, "no such file")
        with db() as conn:
            s = by_token(conn, token)
        path = os.path.join(place(s), name)
        if not os.path.isfile(path):
            raise HTTPException(404, "no such file")
        return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    # ------------------------------------------------------------------ the replay's music
    def tagged_as(given: List[str]) -> str:
        """A track's tags as they are kept: a few short words, none twice."""
        out: List[str] = []
        for x in re.split(r"[,，、]", ",".join(str(x) for x in given)):
            x = " ".join(x.split())[:24]
            if x and x not in out:
                out.append(x)
        return ",".join(out[:12])

    def tracks(conn, token: Optional[str] = None) -> List[Dict[str, Any]]:
        """The tracks kept (whose file is there); with a session's token, each with the address its replay plays it from."""
        out = []
        for r in conn.execute("SELECT * FROM narration_music ORDER BY id"):
            if os.path.isfile(os.path.join(folder, "music", r["file"])):
                out.append({"id": r["id"], "name": r["name"], "moods": [m for m in r["moods"].split(",") if m in MOODS], "volume": r["volume"],
                            "tags": [x for x in (r["tags"] or "").split(",") if x], "about": r["about"] or "",
                            "size": r["size"], "updated_at": r["updated_at"],
                            "url": f"/api/v1/shared/party/{token}/music/{r['file']}" if token else f"/api/v1/admin/narration/music/{r['id']}/file"})
        return out

    @app.get("/api/v1/shared/party/{token}/music")
    def session_music(token: str):
        """The background music of a session's replay: `tracks`, each `{id, name, url, moods, volume}` (`moods`: calm
        for the road, town, drive for a dungeon, boss, danger, victory), and `cues` when the session was scored:
        `[{t, track}]`, from the moment `t` the track of that id. Only `tracks`, empty, when the session has none."""
        with db() as conn:
            s = by_token(conn, token)
            whole = {**s, "group_id": s["whole_group_id"]}
            on = narration.setting(conn, "music_all") == "1" or any(conn.execute(
                "SELECT 1 FROM narration_music_on WHERE character_id=? AND group_id=?", (x["character_id"], x["group_id"])).fetchone() for x in (s, whole))
            if not on:
                return {"tracks": []}
            cues = cued(conn, s)["cues"] or (cued(conn, whole)["cues"] if whole["group_id"] != s["group_id"] else [])
            return {"tracks": [{k: t[k] for k in ("id", "name", "url", "moods", "volume")} for t in tracks(conn, s["token"])],
                    "cues": [{"t": c["t"], "track": c["track"]} for c in cues]}

    # ------------------------------------------------------------------ 配樂: which track from which moment of a session
    def cues_of(given: List[Any], have: Dict[int, Dict[str, Any]], lo: datetime, hi: datetime) -> List[Dict[str, Any]]:
        """Cues as they are kept: each a moment of the session and a track there is, in order, the first at the
        session's start, none that changes nothing."""
        out: List[Dict[str, Any]] = []
        for c in given:
            c = c if isinstance(c, dict) else c.model_dump()
            try:
                t = datetime.fromisoformat(str(c.get("t")).strip().replace("Z", "+00:00"))
                track = int(c.get("track"))
            except (TypeError, ValueError):
                continue
            if track not in have:
                continue
            t = (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
            out.append({"t": min(max(t, lo), hi), "track": track, "why": " ".join(str(c.get("why") or "").split())[:80]})
        out.sort(key=lambda c: c["t"])
        kept_: List[Dict[str, Any]] = []
        for c in out[:60]:
            if kept_ and kept_[-1]["track"] == c["track"]:
                continue
            if kept_ and kept_[-1]["t"] == c["t"]:
                kept_.pop()
            kept_.append(c)
        if kept_:
            kept_[0]["t"] = lo
        return [{**c, "t": c["t"].strftime("%Y-%m-%dT%H:%M:%SZ")} for c in kept_]

    def cued(conn, s: Dict[str, Any]) -> Dict[str, Any]:
        """A session's cues, without the ones whose track is no longer there."""
        row = conn.execute("SELECT cues, author, updated_at FROM narration_cues WHERE character_id=? AND group_id=?",
                           (s["character_id"], s["group_id"])).fetchone()
        if not row:
            return {"cues": [], "author": None, "updated_at": None}
        have = {t["id"]: t for t in tracks(conn)}
        return {"cues": [{**c, "name": have[c["track"]]["name"]} for c in json.loads(row["cues"]) if c["track"] in have],
                "author": row["author"], "updated_at": row["updated_at"]}

    def span_of(s: Dict[str, Any]):
        at = lambda v: datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(timezone.utc)      # noqa: E731
        return at(s["started_at"]), at(s["ended_at"])

    def keep_cues(conn, s: Dict[str, Any], cues: List[Dict[str, Any]], author: str) -> None:
        conn.execute(dbconn.upsert("narration_cues", ("character_id", "group_id", "cues", "author", "updated_at"), ("character_id", "group_id")),
                     (s["character_id"], s["group_id"], json.dumps(cues, ensure_ascii=False), author, now()))

    @app.get("/api/v1/admin/narration/sessions/{token}/score", include_in_schema=False, dependencies=only)
    def score_of(token: str):
        """Which track plays from which moment of this session: `cues` [{t, track, name, why}], who chose them."""
        with db() as conn:
            return cued(conn, by_token(conn, token))

    @app.put("/api/v1/admin/narration/sessions/{token}/score", include_in_schema=False, dependencies=only)
    def save_score(token: str, body: CuesIn):
        """Keep cues set by hand (replacing the session's)."""
        with db() as conn:
            s = by_token(conn, token)
            cues = cues_of(body.cues, {t["id"]: t for t in tracks(conn)}, *span_of(s))
            keep_cues(conn, s, cues, "後台")
            return cued(conn, s)

    @app.delete("/api/v1/admin/narration/sessions/{token}/score", include_in_schema=False, dependencies=only)
    def drop_score(token: str):
        """Back to the track of the moment's mood, as the replay sees it."""
        with db() as conn:
            s = by_token(conn, token)
            return {"removed": bool(conn.execute("DELETE FROM narration_cues WHERE character_id=? AND group_id=?",
                                                 (s["character_id"], s["group_id"])).rowcount)}

    @app.post("/api/v1/admin/narration/sessions/{token}/score", include_in_schema=False, dependencies=only)
    def score(token: str):
        """Have the language model choose this session's music from the library (replacing the cues kept)."""
        with db() as conn:
            s = by_token(conn, token)
            cfg = config(conn)
            have = {t["id"]: t for t in tracks(conn)}
        if not cfg["llm_key"] or not cfg["llm_model"]:
            raise HTTPException(409, "還沒設定語言模型的金鑰或模型名稱（設定分頁）")
        if not have:
            raise HTTPException(409, "曲庫是空的，先在「寫稿與語音服務」上傳曲子")
        key = f"{token}|score|all"

        def work() -> str:
            with db() as conn:
                d = detail(conn, s)
                f = narration.facts(conn, s, d, narration.recorder(conn, s, d), 8, world)
            shelf = ["", "## 曲庫（編號｜曲名｜用在｜標籤｜描述）"] + [
                f"- {t['id']}｜{t['name']}｜{'、'.join(MOODS[m] for m in t['moods']) or '沒指定'}｜{'、'.join(t['tags']) or '沒有'}｜{t['about'] or '沒有'}"
                for t in have.values()]
            job(key, message="等語言模型排配樂…")
            last: Optional[Exception] = None
            for _ in (1, 2):                         # an answer that cannot be read is asked for once more
                try:
                    got = parse(llm(cfg, SCORE[0], narration.facts_text(f) + "\n" + "\n".join(shelf) + "\n\n" + SCORE[1]), "cues")
                    break
                except Unreadable as e:
                    last = e
            else:
                raise RuntimeError(str(last))
            cues = cues_of(got["cues"], have, f["start"], f["end"])
            if not cues:
                raise RuntimeError("模型排的配樂裡沒有一段用得上")
            with db() as conn:
                keep_cues(conn, s, cues, cfg["llm_model"])
            return f"配樂排好了，{len(cues)} 段，用了 {len({c['track'] for c in cues})} 首"
        return start(key, work)

    @app.get("/api/v1/shared/party/{token}/music/{name}", include_in_schema=False)
    def session_track(token: str, name: str):
        with db() as conn:
            by_token(conn, token)
        path = os.path.join(folder, "music", name)
        if not MUSIC_FILE.match(name) or not os.path.isfile(path):
            raise HTTPException(404, "no such file")
        return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/api/v1/admin/narration/music", include_in_schema=False, dependencies=only)
    def music():
        with db() as conn:
            return {"tracks": tracks(conn), "all": narration.setting(conn, "music_all") == "1", "moods": [{"id": k, "name": v} for k, v in MOODS.items()]}

    @app.post("/api/v1/admin/narration/music", include_in_schema=False, dependencies=only)
    async def add_track(request: Request, name: str = Query(min_length=1, max_length=80), moods: str = "calm",
                        volume: float = Query(0.3, ge=0, le=1), tags: str = Query("", max_length=300), about: str = Query("", max_length=300)):
        """Keep a track: the request's body is the MP3 file itself."""
        body = await request.body()
        if len(body) > MUSIC_MAX:
            raise HTTPException(413, "檔案太大（最多 25 MB）")
        if not (body[:3] == b"ID3" or (len(body) > 2 and body[0] == 0xFF and body[1] & 0xE0 == 0xE0)):
            raise HTTPException(400, "要 MP3 檔")
        wanted = [m for m in moods.split(",") if m in MOODS]
        file = hashlib.sha1(body).hexdigest()[:16] + ".mp3"
        os.makedirs(os.path.join(folder, "music"), exist_ok=True)
        path = os.path.join(folder, "music", file)
        with open(path + ".part", "wb") as f:
            f.write(body)
        os.replace(path + ".part", path)
        with db() as conn:
            conn.execute("DELETE FROM narration_music WHERE file=?", (file,))        # the same file again: as it is told now
            made = conn.execute("INSERT INTO narration_music (name, file, moods, volume, size, updated_at, tags, about) VALUES (?,?,?,?,?,?,?,?) "
                                "RETURNING id",
                                (" ".join(name.split()), file, ",".join(wanted), volume, len(body), now(), tagged_as(tags.split(",")),
                                 " ".join(about.split()))).fetchone()[0]
            return next(t for t in tracks(conn) if t["id"] == made)

    @app.put("/api/v1/admin/narration/music/scope", include_in_schema=False, dependencies=only)
    def music_scope(every: bool = Query(alias="all")):
        """Music in every session's replay, or only in the ones it was switched on for."""
        with db() as conn:
            conn.execute(dbconn.upsert("narration_settings", ("key", "value"), ("key",), values="'music_all', ?"), ("1" if every else "0",))
        return {"all": every}

    @app.get("/api/v1/admin/narration/music/{track_id}/file", include_in_schema=False, dependencies=only)
    def track_file(track_id: int):
        with db() as conn:
            r = conn.execute("SELECT file FROM narration_music WHERE id=?", (track_id,)).fetchone()
        if not r or not os.path.isfile(os.path.join(folder, "music", r["file"])):
            raise HTTPException(404, "no such track")
        return FileResponse(os.path.join(folder, "music", r["file"]), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    @app.put("/api/v1/admin/narration/music/{track_id}", include_in_schema=False, dependencies=only)
    def save_track(track_id: int, body: TrackIn):
        with db() as conn:
            n = conn.execute("UPDATE narration_music SET name=?, moods=?, volume=?, updated_at=?, tags=?, about=? WHERE id=?",
                             (" ".join(body.name.split()), ",".join(m for m in body.moods if m in MOODS), body.volume, now(),
                              tagged_as(body.tags), " ".join(body.about.split()), track_id)).rowcount
            if not n:
                raise HTTPException(404, "no such track")
            return next(t for t in tracks(conn) if t["id"] == track_id)

    @app.delete("/api/v1/admin/narration/music/{track_id}", include_in_schema=False, dependencies=only)
    def drop_track(track_id: int):
        with db() as conn:
            r = conn.execute("SELECT file FROM narration_music WHERE id=?", (track_id,)).fetchone()
            conn.execute("DELETE FROM narration_music WHERE id=?", (track_id,))
        if r and MUSIC_FILE.match(r["file"]):
            try:
                os.remove(os.path.join(folder, "music", r["file"]))
            except OSError:
                pass
        return {"removed": bool(r)}

    class NoteIn(BaseModel):
        note: str = Field("", max_length=4000)

    @app.put("/api/v1/admin/narration/sessions/{token}/note", include_in_schema=False, dependencies=only)
    def session_note(token: str, body: NoteIn):
        """What the recorder adds about the session that its records do not show (one for the whole session and
        all its parts), handed to the writer before the timeline. Empty removes it."""
        with db() as conn:
            s = by_token(conn, token)
            key = (s["character_id"], s.get("whole_group_id") or s["group_id"])
            if body.note.strip():
                conn.execute(dbconn.upsert("narration_notes", ("character_id", "group_id", "note", "updated_at"), ("character_id", "group_id")), (*key, body.note.strip(), narration._z(datetime.now(timezone.utc))))
            else:
                conn.execute("DELETE FROM narration_notes WHERE character_id=? AND group_id=?", key)
        return {"note": body.note.strip()}

    @app.put("/api/v1/admin/narration/sessions/{token}/music", include_in_schema=False, dependencies=only)
    def session_music_on(token: str, on: bool = True):
        """This session's replay has the background music (or no longer has it)."""
        with db() as conn:
            s = by_token(conn, token)
            if on:
                conn.execute("INSERT INTO narration_music_on VALUES (?,?) ON CONFLICT DO NOTHING", (s["character_id"], s["group_id"]))
            else:
                conn.execute("DELETE FROM narration_music_on WHERE character_id=? AND group_id=?", (s["character_id"], s["group_id"]))
        return {"music": on}

    # ------------------------------------------------------------------ the replay's sounds
    def sounds_now(conn) -> List[Dict[str, Any]]:
        rows = {r["key"]: r for r in conn.execute("SELECT * FROM narration_sounds")}
        out = []
        for key, (name, when, prompt, seconds) in SOUNDS.items():
            r = rows.get(key)
            there = bool(r and r["file"] and os.path.isfile(os.path.join(folder, "sounds", r["file"])))
            out.append({"key": key, "name": name, "when": when, "prompt": (r["prompt"] if r else None) or prompt, "default_prompt": prompt,
                        "seconds": (r["seconds"] if r else None) or seconds, "url": f"/api/v1/replay/sounds/{r['file']}" if there else None,
                        "updated_at": r["updated_at"] if there else None})
        return out

    @app.get("/api/v1/replay/sounds")
    def replay_sounds():
        """The short sounds a replay plays at its moments: `sounds` by moment (level, pull, boss, death, revive,
        quest, enter, loot), each the address of an MP3. Only the ones that have been made. The same for every session."""
        with db() as conn:
            return {"sounds": {x["key"]: x["url"] for x in sounds_now(conn) if x["url"]}}

    @app.get("/api/v1/replay/sounds/{name}", include_in_schema=False)
    def replay_sound(name: str):
        path = os.path.join(folder, "sounds", name)
        if not SOUND_FILE.match(name) or not os.path.isfile(path):
            raise HTTPException(404, "no such file")
        return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/api/v1/admin/narration/sounds", include_in_schema=False, dependencies=only)
    def sounds():
        with db() as conn:
            return {"sounds": sounds_now(conn), "key_set": bool(config(conn)["eleven_key"])}

    @app.post("/api/v1/admin/narration/sounds/{key}/generate", include_in_schema=False, dependencies=only)
    def make_sound(key: str, body: SoundIn):
        """Have ElevenLabs make this sound (again), from the description given or the one kept."""
        if key not in SOUNDS:
            raise HTTPException(404, "no such sound")
        with db() as conn:
            cfg = config(conn)
            was = next(x for x in sounds_now(conn) if x["key"] == key)
            old = conn.execute("SELECT file FROM narration_sounds WHERE key=?", (key,)).fetchone()
        if not cfg["eleven_key"]:
            raise HTTPException(409, "還沒設定 ElevenLabs 的金鑰（上面的語音設定）")
        prompt = " ".join((body.prompt or "").split()) or (was["prompt"] if body.prompt is None else SOUNDS[key][2])
        seconds = body.seconds or was["seconds"]
        try:
            data = sfx(cfg, prompt, seconds)
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}"[:400])
        if not data:
            raise HTTPException(502, "ElevenLabs 沒有回傳聲音")
        os.makedirs(os.path.join(folder, "sounds"), exist_ok=True)
        name = f"{key}-{hashlib.sha1(data).hexdigest()[:12]}.mp3"
        with open(os.path.join(folder, "sounds", name + ".part"), "wb") as f:
            f.write(data)
        os.replace(os.path.join(folder, "sounds", name + ".part"), os.path.join(folder, "sounds", name))
        with db() as conn:
            conn.execute(dbconn.upsert("narration_sounds", ("key", "prompt", "seconds", "file", "updated_at"), ("key",)), (key, prompt, seconds, name, now()))
            if old and old["file"] and old["file"] != name and SOUND_FILE.match(old["file"]):
                try:
                    os.remove(os.path.join(folder, "sounds", old["file"]))
                except OSError:
                    pass
            return next(x for x in sounds_now(conn) if x["key"] == key)

    @app.delete("/api/v1/admin/narration/sounds/{key}", include_in_schema=False, dependencies=only)
    def drop_sound(key: str):
        """Remove a sound: the replay is silent at that moment (its description is kept)."""
        with db() as conn:
            old = conn.execute("SELECT file FROM narration_sounds WHERE key=?", (key,)).fetchone()
            conn.execute("UPDATE narration_sounds SET file=NULL WHERE key=?", (key,))
        if old and old["file"] and SOUND_FILE.match(old["file"]):
            try:
                os.remove(os.path.join(folder, "sounds", old["file"]))
            except OSError:
                pass
        return {"removed": bool(old and old["file"])}

    # ------------------------------------------------------------------ styles and rules
    @app.get("/api/v1/admin/narration/styles", include_in_schema=False, dependencies=only)
    def styles():
        with db() as conn:
            return {"styles": [{**x, "template": model_of(conn, x["style"])} for x in narration.styles(conn, True)],
                    "rules": narration.rules(conn), "rules_changed": narration.rules(conn) != narration.RULES,
                    "defaults": {k: {"label": v[0], "prompt": v[1], "delivery": narration.DELIVERY[k][0], "stability": narration.DELIVERY[k][1]}
                                 for k, v in narration.STYLES.items()}}

    @app.put("/api/v1/admin/narration/styles/{style}", include_in_schema=False, dependencies=only)
    def save_style(style: str, body: StyleIn):
        """Change a style's name, prompt, order or whether it is on; a new key makes a new style."""
        if not STYLE_KEY.match(style):
            raise HTTPException(422, "風格代號用小寫英文字母開頭，只含小寫英數、- 和 _，2 到 24 個字")
        with db() as conn:
            conn.execute("INSERT INTO narration_styles (style, label, prompt, enabled, position, updated_at, delivery, stability) "
                         "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(style) DO UPDATE SET label=excluded.label, prompt=excluded.prompt, "
                         "enabled=excluded.enabled, position=excluded.position, updated_at=excluded.updated_at, delivery=excluded.delivery, "
                         "stability=excluded.stability",
                         (style, body.label.strip(), body.prompt.strip(), int(body.enabled), body.position, now(),
                          (body.delivery or "").strip(), body.stability))
        return {"success": True}

    @app.delete("/api/v1/admin/narration/styles/{style}", include_in_schema=False, dependencies=only)
    def drop_style(style: str):
        """Remove a style and everything written in it. The three the server starts with can only be switched off."""
        if style in narration.STYLES:
            raise HTTPException(409, "內建的風格不能刪，可以關掉")
        with db() as conn:
            n = conn.execute("DELETE FROM narration_styles WHERE style=?", (style,)).rowcount
            conn.execute("DELETE FROM group_narrations WHERE style=?", (style,))
            conn.execute("DELETE FROM narration_templates WHERE style=?", (style,))
            conn.execute("DELETE FROM narration_work WHERE style=?", (style,))
        return {"removed": bool(n)}

    @app.put("/api/v1/admin/narration/rules", include_in_schema=False, dependencies=only)
    def save_rules(body: RulesIn):
        with db() as conn:
            conn.execute(dbconn.upsert("narration_settings", ("key", "value"), ("key",), values="'rules', ?"), (body.rules.strip() or None,))
        return {"success": True}

    # ------------------------------------------------------------------ background: what every narration may talk about
    if kept:
        @app.get("/api/v1/admin/narration/lore", include_in_schema=False, dependencies=only)
        def lore_all():
            """Every note and every kept source page (without its text), and the name notes about the game itself go under."""
            return {"notes": kept["notes"](None, None, None, 500)["items"], "pages": kept["pages"](None, None, 500)["items"],
                    "game": narration.GAME, "classes": list(narration.CLASSES.values())}

        @app.get("/api/v1/admin/narration/lore/pages/{page_id}", include_in_schema=False, dependencies=only)
        def lore_page(page_id: int):
            return kept["page"](page_id)

        @app.post("/api/v1/admin/narration/lore/fetch", include_in_schema=False, dependencies=only)
        def lore_fetch(body: lore.FetchIn):
            return kept["fetch"](body, "後台")

        @app.put("/api/v1/admin/narration/lore/notes", include_in_schema=False, dependencies=only)
        def lore_write(body: lore.NoteIn):
            return kept["write"](body, "後台")

        @app.post("/api/v1/admin/narration/lore/notes/{note_id}/confirm", include_in_schema=False, dependencies=only)
        def lore_confirm(note_id: str, confirmed: bool = True):
            return kept["confirm"](note_id, confirmed)

        @app.delete("/api/v1/admin/narration/lore/notes/{note_id}", include_in_schema=False, dependencies=only)
        def lore_drop_note(note_id: str):
            return kept["drop_note"](note_id)

        @app.delete("/api/v1/admin/narration/lore/pages/{page_id}", include_in_schema=False, dependencies=only)
        def lore_drop_page(page_id: int):
            return kept["drop_page"](page_id)

    # ------------------------------------------------------------------ the services
    def shown(cfg: Dict[str, str]) -> Dict[str, Any]:
        out: Dict[str, Any] = {k: cfg[k] for k in DEFAULTS}
        for k in SECRETS:                            # a key is never sent back: only whether there is one, and its tail
            out[k + "_set"] = bool(cfg[k])
            out[k + "_tail"] = cfg[k][-4:] if len(cfg[k]) >= 12 else ""
        return out

    @app.get("/api/v1/admin/narration/settings", include_in_schema=False, dependencies=only)
    def settings():
        with db() as conn:
            cfg = config(conn)
        return {"settings": shown(cfg), "providers": PROVIDERS, "edge_voices": EDGE_VOICES, "tagged": tagged(cfg)}

    @app.put("/api/v1/admin/narration/settings", include_in_schema=False, dependencies=only)
    def save_settings(body: SettingsIn):
        given = body.model_dump(exclude_unset=True)
        if given.get("tts_provider") not in (None, *(p["id"] for p in PROVIDERS)):
            raise HTTPException(422, "沒有這種語音來源")
        if given.get("llm_base") and not re.match(r"^https?://[^\s]+$", given["llm_base"]):
            raise HTTPException(422, "語言模型的網址要以 http:// 或 https:// 開頭")
        with db() as conn:
            for k, v in given.items():
                v = ("1" if v else "0") if isinstance(v, bool) else str(v) if isinstance(v, (int, float)) else (v or "").strip()
                conn.execute(dbconn.upsert("narration_settings", ("key", "value"), ("key",)), (k, v or None))
            return {"settings": shown(config(conn))}

    @app.get("/api/v1/admin/narration/models", include_in_schema=False, dependencies=only)
    def models():
        """The models the language service offers (its own list)."""
        import httpx
        with db() as conn:
            cfg = config(conn)
        if not cfg["llm_key"]:
            raise HTTPException(409, "還沒設定語言模型的金鑰")
        try:
            r = httpx.get(cfg["llm_base"].rstrip("/") + "/models", headers={"Authorization": f"Bearer {cfg['llm_key']}"}, timeout=30)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"連不上語言模型服務：{type(e).__name__}")
        if r.status_code != 200:
            raise HTTPException(502, f"語言模型服務回了 {r.status_code}：{r.text[:200]}")
        return {"models": sorted(str(m.get("id")) for m in r.json().get("data") or [] if m.get("id"))}

    def eleven(method: str, path: str, **more: Any) -> Any:
        """One call to ElevenLabs with the owner's key; its answer as JSON, its refusal as an error for the page."""
        import httpx
        with db() as conn:
            cfg = config(conn)
        if not cfg["eleven_key"]:
            raise HTTPException(409, "還沒設定 ElevenLabs 的金鑰")
        try:
            r = httpx.request(method, ELEVEN + path, headers={"xi-api-key": cfg["eleven_key"]}, timeout=30, **more)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"連不上 ElevenLabs：{type(e).__name__}")
        if r.status_code != 200:
            raise HTTPException(502, f"ElevenLabs 回了 {r.status_code}：{r.text[:300]}")
        return r.json()

    @app.get("/api/v1/admin/narration/voices", include_in_schema=False, dependencies=only)
    def voices(source: str = "mine", search: Optional[str] = None, language: Optional[str] = None,
               limit: int = Query(40, ge=1, le=100)):
        """ElevenLabs voices to choose from: `mine` (the ones in the account whose key is set) or `library`
        (the shared voice library, by `language` such as zh and words to `search` for, such as taiwan).
        Each: id, name, accent, language, locale, what it is described as, and a recording to listen to."""
        params: Dict[str, Any] = {"page_size": limit}
        if search:
            params["search"] = search
        if source == "library":
            if language:
                params["language"] = language
            got = eleven("GET", "/v1/shared-voices", params=params).get("voices") or []
            return {"voices": [{"id": v.get("voice_id"), "name": v.get("name"), "owner": v.get("public_owner_id"), "accent": v.get("accent"),
                                "language": v.get("language"), "locale": v.get("locale"), "gender": v.get("gender"), "age": v.get("age"),
                                "about": v.get("descriptive") or v.get("description"), "use": v.get("use_case"), "preview": v.get("preview_url"),
                                "added": bool(v.get("is_added_by_user")), "library": True} for v in got]}
        got = eleven("GET", "/v2/voices", params=params).get("voices") or []
        out = []
        for v in got:
            labels = v.get("labels") or {}
            zh = next((x for x in v.get("verified_languages") or [] if str(x.get("language", "")).startswith(language or "\0")), None)
            out.append({"id": v.get("voice_id"), "name": v.get("name"), "accent": (zh or {}).get("accent") or labels.get("accent"),
                        "language": (zh or {}).get("language") or labels.get("language"), "locale": (zh or {}).get("locale"),
                        "gender": labels.get("gender"), "age": labels.get("age"), "about": labels.get("descriptive") or v.get("description"),
                        "use": labels.get("use_case"), "preview": (zh or {}).get("preview_url") or v.get("preview_url"),
                        "added": True, "library": False, "category": v.get("category")})
        return {"voices": out}

    @app.post("/api/v1/admin/narration/voices/add", include_in_schema=False, dependencies=only)
    def add_voice(body: AddVoiceIn):
        """Take a voice of the shared library into the account, so that it can speak."""
        got = eleven("POST", f"/v1/voices/add/{body.owner}/{body.voice}", json={"new_name": body.name})
        return {"id": got.get("voice_id") or body.voice}

    @app.get("/api/v1/admin/narration/voice-models", include_in_schema=False, dependencies=only)
    def voice_models():
        """The ElevenLabs models the account can speak with."""
        got = eleven("GET", "/v1/models")
        return {"models": [{"id": m.get("model_id"), "name": m.get("name")} for m in got if m.get("can_do_text_to_speech", True)]}

    @app.post("/api/v1/admin/narration/test/llm", include_in_schema=False, dependencies=only)
    def test_llm():
        with db() as conn:
            cfg = config(conn)
        if not cfg["llm_key"] or not cfg["llm_model"]:
            raise HTTPException(409, "還沒設定語言模型的金鑰或模型名稱")
        try:
            return {"answer": llm(cfg, "用一句話回答。", "用繁體中文說一句：連線成功。")[:200]}
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}"[:400])

    @app.post("/api/v1/admin/narration/test/voice", include_in_schema=False, dependencies=only)
    def test_voice(body: SampleIn):
        """A sentence in the voice now chosen, to listen to before speaking a whole session."""
        with db() as conn:
            cfg = config(conn)
            way = narration.style_of(conn, body.style) if body.style else None
        if body.voice:
            cfg = {**cfg, "eleven_voice": body.voice}
        try:
            return Response(tts(tuned(cfg, way), said(cfg, way, {"text": body.text})), media_type="audio/mpeg",
                            headers={"Cache-Control": "no-store"})
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}"[:400])
