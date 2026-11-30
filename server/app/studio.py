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

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import narration
from .admin import local_only

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = {"llm_base": "https://api.poe.com/v1", "llm_model": "", "tts_provider": "browser",
            "edge_voice": "zh-TW-HsiaoChenNeural", "eleven_voice": "", "eleven_model": "eleven_multilingual_v2"}
SECRETS = ("llm_key", "eleven_key")
EDGE_VOICES = [{"id": "zh-TW-HsiaoChenNeural", "name": "曉臻（女）"}, {"id": "zh-TW-YunJheNeural", "name": "雲哲（男）"},
               {"id": "zh-TW-HsiaoYuNeural", "name": "曉雨（女）"}]
PROVIDERS = [{"id": "browser", "name": "瀏覽器內建語音", "cost": "免費", "note": "不產生聲音檔，由看回放的人的瀏覽器唸；好不好聽看對方的瀏覽器"},
             {"id": "edge", "name": "Microsoft Edge 線上語音", "cost": "免費", "note": "接近真人；不是正式服務，哪天可能失效"},
             {"id": "elevenlabs", "name": "ElevenLabs", "cost": "付費", "note": "需要 API 金鑰和聲音 ID"}]
SYSTEM = "你是替一場遊戲冒險寫旁白稿的人。照使用者給的資料和規則寫。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。"
HASH = re.compile(r"^[0-9a-f]{20}\.mp3$")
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


class StyleIn(BaseModel):
    label: str = Field(min_length=1, max_length=20)
    prompt: str = Field(min_length=1, max_length=4000)
    enabled: bool = True
    position: int = 0


class RulesIn(BaseModel):
    rules: str = Field("", max_length=20000, description="empty: back to the server's own rules")


class LinesIn(BaseModel):
    lines: List[Dict[str, Any]]
    overview: Optional[str] = Field(None, max_length=2000)


class SampleIn(BaseModel):
    text: str = Field("晚上十一點，五個人在旅店集合，目的地只有一個。", min_length=1, max_length=200)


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
        r = httpx.post(f"https://api.elevenlabs.io/v1/text-to-speech/{cfg['eleven_voice']}", timeout=120,
                       params={"output_format": "mp3_44100_128"}, headers={"xi-api-key": cfg["eleven_key"]},
                       json={"text": text, "model_id": cfg["eleven_model"]})
        if r.status_code != 200:
            raise RuntimeError(f"ElevenLabs 回了 {r.status_code}：{r.text[:300]}")
        return r.content
    raise RuntimeError("目前選的是瀏覽器內建語音，不需要產生聲音檔")


def parse(answer: str) -> Dict[str, Any]:
    """The JSON object in a model's answer, whatever it wrapped it in."""
    a, b = answer.find("{"), answer.rfind("}")
    if a < 0 or b <= a:
        raise RuntimeError("模型沒有回傳 JSON：" + answer[:200])
    try:
        got = json.loads(answer[a:b + 1])
    except ValueError as e:
        raise RuntimeError(f"模型回傳的 JSON 讀不懂（{e}）：" + answer[a:a + 200])
    if not isinstance(got, dict) or not isinstance(got.get("lines"), list):
        raise RuntimeError("模型回傳的 JSON 裡沒有 lines")
    return got


def register(app, db, groups: Dict[str, Callable], world, folder: str, llm: Optional[Callable] = None,
             tts: Optional[Callable] = None) -> None:
    """`groups`: the session helpers of groups.py (sessions, brief, by_token, detail)."""
    llm, tts = llm or chat, tts or speak
    only = [Depends(local_only)]
    by_token, detail = groups["by_token"], groups["detail"]
    jobs: Dict[str, Dict[str, Any]] = {}
    lock = threading.Lock()
    now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")       # noqa: E731

    def config(conn) -> Dict[str, str]:
        return {k: narration.setting(conn, k, DEFAULTS.get(k, "")) or "" for k in (*DEFAULTS, *SECRETS)}

    def voice_tag(cfg: Dict[str, str]) -> Optional[str]:
        return {"edge": f"edge|{cfg['edge_voice']}", "elevenlabs": f"elevenlabs|{cfg['eleven_voice']}|{cfg['eleven_model']}"}.get(cfg["tts_provider"])

    def place(s: Dict[str, Any]) -> str:
        return os.path.join(folder, hashlib.sha256(f"{s['character_id']}|{s['group_id']}".encode()).hexdigest()[:24])

    def name_of(cfg: Dict[str, str], text: str) -> Optional[str]:
        tag = voice_tag(cfg)
        return hashlib.sha1(f"{tag}|{text}".encode()).hexdigest()[:20] + ".mp3" if tag else None

    def voiced(cfg: Dict[str, str], s: Dict[str, Any], token: str, lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """The lines, each pointing at its spoken file when there is one in the voice now chosen."""
        for line in lines:
            line.pop("audio", None)
            name = name_of(cfg, line["text"])
            if name and os.path.isfile(os.path.join(place(s), name)):
                line["audio"] = f"/api/v1/shared/party/{token}/narration/audio/{name}"
        return lines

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

    # ------------------------------------------------------------------ the page and the sessions
    @app.get("/admin/narration", include_in_schema=False, dependencies=only)
    def page():
        return FileResponse(os.path.join(HERE, "studio.html"), media_type="text/html", headers={"Cache-Control": "no-store"})

    def summary(conn, cfg: Dict[str, str], s: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        tales = narration.told(conn, s, True)
        return {**row, "character_id": s["character_id"],
                "told": [{"style": t["style"], "label": t["label"], "lines": len(t["lines"]), "author": t["author"], "updated_at": t["updated_at"],
                          "spoken": sum(1 for x in voiced(cfg, s, row["token"], t["lines"]) if x.get("audio"))} for t in tales]}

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
            tales = narration.told(conn, s, True)
            for t in tales:
                voiced(cfg, s, token, t["lines"])
        return {"token": token, "started_at": s["started_at"], "ended_at": s["ended_at"],
                "owner": d["owner"], "members": d["members"], "zones": d["zones"], "instances": d["instances"],
                "encounters": [{"name": e.get("name"), "success": e.get("success"), "timestamp": e.get("timestamp")} for e in d.get("encounters") or []],
                "duration": d.get("duration"), "has_log": bool((d.get("meter") or {}).get("members") or d.get("skills")),
                "narrations": tales, "jobs": {k.split("|", 1)[1]: v for k, v in jobs.items() if k.startswith(token + "|")}}

    @app.get("/api/v1/admin/narration/sessions/{token}/brief", include_in_schema=False, dependencies=only, response_class=PlainTextResponse)
    def brief(token: str, style: str = "story"):
        """Exactly what the language model is given for this session in this style."""
        with db() as conn:
            s = by_token(conn, token)
            return PlainTextResponse(narration.brief_for(conn, s, detail(conn, s), style, world), media_type="text/plain; charset=utf-8")

    @app.post("/api/v1/admin/narration/sessions/{token}/generate", include_in_schema=False, dependencies=only)
    def generate(token: str, style: str = "story"):
        """Have the language model write this session in this style (replacing what was kept in that style)."""
        with db() as conn:
            s = by_token(conn, token)
            narration.style_of(conn, style)
            cfg = config(conn)
        if not cfg["llm_key"] or not cfg["llm_model"]:
            raise HTTPException(409, "還沒設定語言模型的金鑰或模型名稱（設定分頁）")

        def work() -> str:
            with db() as conn:
                text = narration.brief_for(conn, s, detail(conn, s), style, world)
            job(f"{token}|write|{style}", message="等語言模型寫稿…")
            got = parse(llm(cfg, SYSTEM, text))
            lines = narration.checked(s, got["lines"])
            with db() as conn:
                narration.keep(conn, s, style, lines, str(got.get("overview") or "")[:2000], cfg["llm_model"])
            return f"寫好了，{len(lines)} 句"
        return start(f"{token}|write|{style}", work)

    @app.put("/api/v1/admin/narration/sessions/{token}/lines", include_in_schema=False, dependencies=only)
    def save_lines(token: str, body: LinesIn, style: str = "story"):
        """Keep lines edited by hand (replacing that style's)."""
        with db() as conn:
            s = by_token(conn, token)
            narration.style_of(conn, style)
            lines = narration.checked(s, body.lines)
            old = conn.execute("SELECT overview FROM group_narrations WHERE character_id=? AND group_id=? AND style=?",
                               (s["character_id"], s["group_id"], style)).fetchone()
            narration.keep(conn, s, style, voiced(config(conn), s, token, lines),
                           body.overview if body.overview is not None else (old["overview"] if old else None), "後台")
        return {"lines": len(lines)}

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
            tale = next((t for t in narration.told(conn, s, True) if t["style"] == style), None)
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
            for n, line in enumerate(tale["lines"], 1):
                path = os.path.join(place(s), name_of(cfg, line["text"]))
                if not os.path.isfile(path):
                    job(key, message=f"第 {n}／{len(tale['lines'])} 句")
                    data = tts(cfg, line["text"])
                    with open(path + ".part", "wb") as f:
                        f.write(data)
                    os.replace(path + ".part", path)
                    made += 1
            with db() as conn:                       # the lines as they are now, should they have been edited meanwhile
                now_ = next((t for t in narration.told(conn, s, True) if t["style"] == style), None)
                if now_:
                    narration.keep(conn, s, style, voiced(cfg, s, token, now_["lines"]), now_["overview"], now_["author"])
            return f"語音好了，新唸了 {made} 句，共 {len(tale['lines'])} 句"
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

    # ------------------------------------------------------------------ styles and rules
    @app.get("/api/v1/admin/narration/styles", include_in_schema=False, dependencies=only)
    def styles():
        with db() as conn:
            return {"styles": narration.styles(conn, True), "rules": narration.rules(conn), "rules_changed": narration.rules(conn) != narration.RULES,
                    "defaults": {k: {"label": v[0], "prompt": v[1]} for k, v in narration.STYLES.items()}}

    @app.put("/api/v1/admin/narration/styles/{style}", include_in_schema=False, dependencies=only)
    def save_style(style: str, body: StyleIn):
        """Change a style's name, prompt, order or whether it is on; a new key makes a new style."""
        if not STYLE_KEY.match(style):
            raise HTTPException(422, "風格代號用小寫英文字母開頭，只含小寫英數、- 和 _，2 到 24 個字")
        with db() as conn:
            conn.execute("INSERT INTO narration_styles (style, label, prompt, enabled, position, updated_at) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT(style) DO UPDATE SET label=excluded.label, prompt=excluded.prompt, enabled=excluded.enabled, "
                         "position=excluded.position, updated_at=excluded.updated_at",
                         (style, body.label.strip(), body.prompt.strip(), int(body.enabled), body.position, now()))
        return {"success": True}

    @app.delete("/api/v1/admin/narration/styles/{style}", include_in_schema=False, dependencies=only)
    def drop_style(style: str):
        """Remove a style and everything written in it. The three the server starts with can only be switched off."""
        if style in narration.STYLES:
            raise HTTPException(409, "內建的風格不能刪，可以關掉")
        with db() as conn:
            n = conn.execute("DELETE FROM narration_styles WHERE style=?", (style,)).rowcount
            conn.execute("DELETE FROM group_narrations WHERE style=?", (style,))
        return {"removed": bool(n)}

    @app.put("/api/v1/admin/narration/rules", include_in_schema=False, dependencies=only)
    def save_rules(body: RulesIn):
        with db() as conn:
            conn.execute("INSERT OR REPLACE INTO narration_settings VALUES ('rules', ?)", (body.rules.strip() or None,))
        return {"success": True}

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
            return {"settings": shown(config(conn)), "providers": PROVIDERS, "edge_voices": EDGE_VOICES}

    @app.put("/api/v1/admin/narration/settings", include_in_schema=False, dependencies=only)
    def save_settings(body: SettingsIn):
        given = body.model_dump(exclude_unset=True)
        if given.get("tts_provider") not in (None, *(p["id"] for p in PROVIDERS)):
            raise HTTPException(422, "沒有這種語音來源")
        if given.get("llm_base") and not re.match(r"^https?://[^\s]+$", given["llm_base"]):
            raise HTTPException(422, "語言模型的網址要以 http:// 或 https:// 開頭")
        with db() as conn:
            for k, v in given.items():
                conn.execute("INSERT OR REPLACE INTO narration_settings VALUES (?, ?)", (k, (v or "").strip() or None))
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

    @app.get("/api/v1/admin/narration/voices", include_in_schema=False, dependencies=only)
    def voices():
        """The voices of the ElevenLabs account whose key is set."""
        import httpx
        with db() as conn:
            cfg = config(conn)
        if not cfg["eleven_key"]:
            raise HTTPException(409, "還沒設定 ElevenLabs 的金鑰")
        try:
            r = httpx.get("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": cfg["eleven_key"]}, timeout=30)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"連不上 ElevenLabs：{type(e).__name__}")
        if r.status_code != 200:
            raise HTTPException(502, f"ElevenLabs 回了 {r.status_code}：{r.text[:200]}")
        return {"voices": [{"id": v.get("voice_id"), "name": v.get("name")} for v in r.json().get("voices") or []]}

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
        try:
            return Response(tts(cfg, body.text), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}"[:400])
