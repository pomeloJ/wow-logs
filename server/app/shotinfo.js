// The info card beside a screenshot, like a camera's: a small map with where it was taken (and which
// way the camera looked), when and where, and for a clean screenshot (/adventure cleanshot) the
// graphics settings and the character. Used by the album's big picture (dashboard.html) and a shared
// picture's own page (shot.html).
//
// infoPanel(sh, { mapSrc, share, frame }) -> <aside>
//   sh: a screenshot as the API gives it ({taken_at, place: {zone, x, y, facing, spot}, moment, clean, character})
//   mapSrc(map_id): a promise of the map picture's address
//   share: optional, the album's share control (a node put at the foot)
//   frame: optional, { mode, set(mode), download() }: the watermark frame chosen, and saving the picture
// framed(sh, src, mode, who) draws the picture with a camera-style watermark bar under it (FRAMES).
// What the viewer shows (畫質, 人物) is remembered in this browser. What the frames say beyond the place,
// the hour and the weather (the event, the day, the class and pet) is shotwords.js's.

import * as SW from "./shotwords.js";

const KEY = "adventure-hub-shot-info";
const GFX = [["graphicsShadowQuality", "陰影"], ["graphicsTextureResolution", "材質"], ["graphicsViewDistance", "視距"],
  ["graphicsEnvironmentDetail", "環境"], ["graphicsGroundClutter", "地面雜物"], ["graphicsLiquidDetail", "液體"],
  ["graphicsParticleDensity", "粒子"], ["graphicsSpellDensity", "法術"], ["graphicsSSAO", "SSAO"],
  ["graphicsDepthEffects", "景深"], ["graphicsComputeEffects", "運算效果"], ["graphicsOutlineMode", "外框"],
  ["graphicsProjectedTextures", "投射材質"]];
// the game keeps its 1–10 sliders (整體畫質, 視距, 環境, 地面雜物) as 0–9: shown as the settings panel says them
const FROM_ZERO = new Set(["graphicsQuality", "graphicsViewDistance", "graphicsEnvironmentDetail", "graphicsGroundClutter"]);
const gfxVal = (g, k) => FROM_ZERO.has(k) && g[k] != null && g[k] !== "" && !isNaN(+g[k]) ? String(+g[k] + 1) : g[k];
const POWER = { 0: "法力", 1: "怒氣", 2: "集中值", 3: "能量", 6: "符文能量" };
const WEATHER = { clear: "晴", rain: "雨", snow: "雪", sandstorm: "沙塵暴" };
const CLASS = { WARRIOR: "戰士", PALADIN: "聖騎士", HUNTER: "獵人", ROGUE: "盜賊", PRIEST: "牧師", SHAMAN: "薩滿", MAGE: "法師",
  WARLOCK: "術士", DRUID: "德魯伊", DEATHKNIGHT: "死亡騎士", MONK: "武僧" };
const CLASS_COLOR = { WARRIOR: "#C69B6D", PALADIN: "#F48CBA", HUNTER: "#AAD372", ROGUE: "#E6D94C", PRIEST: "#C9CED6",
  SHAMAN: "#2E8BE6", MAGE: "#3FC7EB", WARLOCK: "#8788EE", DRUID: "#FF7C0A", DEATHKNIGHT: "#C41E3A", MONK: "#00FF98" };
// the frames: two camera watermarks, and some after the feed's tones (文青日記, 新月詩情 / 武俠說書, 新聞快報)
export const FRAMES = [["none", "無"], ["light", "白框"], ["dark", "黑框"], ["polaroid", "文青"], ["poem", "詩意"], ["wuxia", "武俠"],
  ["hotblood", "熱血"], ["film", "底片"], ["news", "快報"], ["drama", "八點檔"], ["chill", "碎念"], ["grumpy", "厭世"], ["brag", "吹牛"],
  ["postcard", "明信片"], ["quest", "任務"], ["wanted", "懸賞"], ["manga", "漫畫"], ["magazine", "雜誌"], ["pixel", "像素"], ["movie", "電影"], ["weather", "氣象"], ["passport", "護照"],
  ["gfx", "畫質"], ["vhs", "錄影帶"], ["camera", "攝影機"], ["diary", "日記"], ["card", "卡牌"]];
const FRAME_KEY = "adventure-hub-shot-frame";
// the styles each frame comes in: a picture gets one of them (and its own words) by itself, 換一款 steps on
export const STYLES = { polaroid: ["拍立得", "牛皮紙", "極簡白"], poem: ["直書宣紙", "水墨橫幅"], wuxia: ["章回書頁", "卷軸"],
  hotblood: ["集中線", "必殺技"], film: ["底片條", "幻燈片"], news: ["電視快報", "報紙頭版", "號外"], drama: ["八點檔", "回憶殺"],
  chill: ["貼文", "聊天"], grumpy: ["便利貼", "出勤卡"], brag: ["獎狀", "MVP"],
  postcard: ["明信片", "車票"], quest: ["任務完成", "成就解鎖"], wanted: ["通緝令", "尋人啟事"],
  manga: ["對話泡泡", "旁白格"], magazine: ["封面", "旅遊誌"], pixel: ["RPG 對話", "存檔點"],
  movie: ["字幕", "海報"], weather: ["氣象播報", "天氣卡片"], passport: ["入境章", "簽證頁"],
  gfx: ["設定面板", "畫質對比", "跑分"], vhs: ["VHS", "老電視"], camera: ["觀景窗", "監視器"], diary: ["日記本", "手帳"], card: ["收藏卡", "閃卡"] };
const VARIANT_KEY = "adventure-hub-shot-variant";
const STATES = [["mounted", "騎乘"], ["on_taxi", "搭乘飛行"], ["flying", "飛行"], ["swimming", "游泳"], ["resting", "休息"],
  ["stealthed", "潛行"], ["dead", "死亡"], ["in_combat", "戰鬥中"]];

const CSS = `
.si { box-sizing: border-box; width: 300px; flex: none; display: flex; flex-direction: column; background: #16191d;
  border: 1px solid #2a2f36; border-radius: 10px; color: #d8dce2; font-size: 13px; line-height: 1.45; overflow: hidden; text-align: left; }
.si * { box-sizing: border-box; }
.si-map { position: relative; flex: none; aspect-ratio: 3 / 2; overflow: hidden; background: #0d0f12; }
.si-map img { position: absolute; display: block; max-width: none; max-height: none; border-radius: 0; opacity: 0; transition: opacity .2s; }
.si-map svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; overflow: visible; }
.si-map .si-none { position: absolute; inset: 0; display: grid; place-items: center; color: #6b7480; font-size: 12px; }
.si-place { flex: none; padding: 10px 14px 8px; border-bottom: 1px solid #252a31; }
.si-place b { display: block; font-size: 15px; font-weight: 600; color: #f2f4f7; }
.si-place span { color: #8a94a1; font-size: 12px; font-variant-numeric: tabular-nums; }
.si-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 2px 14px 10px; scrollbar-width: thin; }
.si-sec { padding: 10px 0 2px; border-top: 1px solid #252a31; } .si-sec:first-child { border-top: 0; }
.si-sec > h4 { margin: 0 0 7px; font-size: 11px; font-weight: 600; letter-spacing: .12em; color: #6fc3d2; }
.si-tiles { display: grid; grid-template-columns: .8fr 1.45fr 1fr 1fr; gap: 5px; }
.si-tile { background: #1f242a; border-radius: 6px; padding: 6px 4px 5px; text-align: center; min-width: 0; }
.si-tile b { display: block; font-size: 15px; font-weight: 600; color: #fff; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.si-tile b.s { font-size: 12px; line-height: 21px; letter-spacing: -.02em; }
.si-tile small { display: block; font-size: 10px; color: #7d8794; }
.si-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 3px 8px; margin-top: 8px; font-size: 12px; }
.si-grid div { display: flex; justify-content: space-between; gap: 4px; color: #8a94a1; min-width: 0; }
.si-grid div b { color: #e6e9ed; font-weight: 600; font-variant-numeric: tabular-nums; }
.si-who { font-size: 15px; font-weight: 600; color: #f2f4f7; } .si-who small { font-size: 12px; color: #8a94a1; font-weight: 400; margin-left: 6px; }
.si-rows { display: grid; grid-template-columns: 4.2em 1fr; gap: 2px 10px; margin: 6px 0 0; font-size: 12.5px; }
.si-rows dt { color: #7d8794; } .si-rows dd { margin: 0; color: #e6e9ed; overflow-wrap: anywhere; }
.si-chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
.si-chips span { background: #1f242a; border-radius: 99px; padding: 1px 8px; font-size: 11.5px; color: #c6ccd4; }
.si-foot { flex: none; display: flex; align-items: center; gap: 6px; padding: 8px 12px; border-top: 1px solid #252a31; background: #13161a; flex-wrap: wrap; }
.si-foot .si-lab { color: #6b7480; font-size: 12px; }
.si button.si-tog, .si button.si-btn { font: inherit; font-size: 12px; border: 0; border-radius: 99px; padding: 3px 11px; cursor: pointer;
  background: #232830; color: #8a94a1; margin: 0; width: auto; }
.si button.si-tog[aria-pressed="true"] { background: #23505a; color: #fff; }
.si button.si-btn { background: #2b3440; color: #e6e9ed; } .si button.si-btn.on { background: #1f5c3a; color: #fff; }
.si .si-gap { flex: 1; }
.si-frames { flex-basis: 100%; display: flex; align-items: center; gap: 6px; padding-top: 6px; margin-top: 2px; border-top: 1px solid #22272e; order: 1; }
.si-author { flex-basis: 100%; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding-top: 6px; margin-top: 2px; border-top: 1px solid #22272e; order: 1; font-size: 12px; }
.si-author small { color: #8b949e; } .si-author .si-hint { flex-basis: 100%; }
.si-frames { flex-wrap: wrap; } .si-frames button { white-space: nowrap; flex: none; }
.si select.si-pick { font: inherit; font-size: 12px; min-width: 96px; width: auto; margin: 0; padding: 3px 26px 3px 10px; border-radius: 99px; cursor: pointer;
  border: 1px solid #2f3640; background: #232830 url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%238a94a1' stroke-width='1.5'/%3E%3C/svg%3E") no-repeat right 10px center;
  color: #e6e9ed; appearance: none; -webkit-appearance: none; }
.si select.si-pick option { background: #1a1e23; color: #e6e9ed; }
.si-foot .si-share, .si-foot .si-note { order: 2; }   /* toggles and 分享, then the frame row, then the link */
.si-share { flex-basis: 100%; display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; margin-top: 6px; }
.si-share input { flex: 1 1 100%; min-width: 0; width: 100%; text-overflow: ellipsis; font: inherit; font-size: 12px; padding: 4px 8px; border-radius: 6px;
  border: 1px solid #2f3640; background: #0f1215; color: #d8dce2; margin: 0; }
.si-note { flex-basis: 100%; font-size: 11.5px; color: #7d8794; }
@media (max-width: 820px) { .si { width: 100%; max-width: 560px; } .si-map { max-height: 170px; } }
`;
let styled = false;
function style() {
  if (styled) return;
  styled = true;
  const s = document.createElement("style");
  s.textContent = CSS;
  document.head.append(s);
}

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "text") n.textContent = v; else if (k === "class") n.className = v; else n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) n.append(c);
  return n;
}
const has = v => v !== undefined && v !== null && v !== "";

function prefs() {
  try { return { graphics: true, character: true, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; }
  catch (e) { return { graphics: true, character: true }; }
}

// The small map: the zone's whole map, or a stretch of the continent around the spot; a dot, and the
// camera's view as a pale wedge when the way it looked is known.
function mapBox(sh, mapSrc) {
  const spot = sh.place && sh.place.spot;
  const box = el("div", { class: "si-map" });
  if (!spot || !mapSrc) {
    box.append(el("div", { class: "si-none", text: sh.place ? "這張地圖還沒有底圖" : "沒有拍攝位置" }));
    return box;
  }
  const img = el("img", { alt: "" });
  box.append(img);
  let svg = null;
  const place = () => {
    if (!img.naturalWidth || !box.clientWidth) return;
    const ratio = img.naturalWidth / img.naturalHeight || 1.5;
    box.style.aspectRatio = spot.continent ? "3 / 2" : `${img.naturalWidth} / ${img.naturalHeight}`;
    const W = box.clientWidth, H = box.clientHeight;
    // the map's drawn size: the whole zone fitted to the box, or the continent three times the box's width
    let w = spot.continent ? W * 3 : W, h = w / ratio;
    if (!spot.continent && h > H) { h = H; w = h * ratio; }
    const px = spot.x / 100 * w, py = spot.y / 100 * h;
    let left = spot.continent ? W / 2 - px : (W - w) / 2, top = spot.continent ? H / 2 - py : (H - h) / 2;
    if (spot.continent) { left = Math.min(0, Math.max(W - w, left)); top = Math.min(0, Math.max(H - h, top)); }
    Object.assign(img.style, { width: w + "px", height: h + "px", left: left + "px", top: top + "px", opacity: "1" });
    const x = left + px, y = top + py, NS = "http://www.w3.org/2000/svg";
    if (svg) svg.remove();
    svg = document.createElementNS(NS, "svg");
    const add = (tag, a) => { const n = document.createElementNS(NS, tag); for (const k in a) n.setAttribute(k, a[k]); svg.append(n); return n; };
    if (typeof spot.facing === "number") {
      // facing: degrees clockwise from north; north is up on every map here
      const r = 34, half = 28 * Math.PI / 180, a = spot.facing * Math.PI / 180;
      const p = t => `${x + r * Math.sin(t)},${y - r * Math.cos(t)}`;
      add("path", { d: `M${x},${y} L${p(a - half)} A${r},${r} 0 0 1 ${p(a + half)} Z`, fill: "rgba(255,214,102,.35)", stroke: "rgba(255,214,102,.8)", "stroke-width": "1" });
    }
    add("circle", { cx: x, cy: y, r: 9, fill: "rgba(255,59,48,.25)" });
    add("circle", { cx: x, cy: y, r: 4.5, fill: "#ff3b30", stroke: "#fff", "stroke-width": "1.6" });
    box.append(svg);
  };
  img.addEventListener("load", place, { once: true });
  // drawn again when the box changes size (the panel laid out, a window turned or resized)
  let last = 0;
  if (typeof ResizeObserver === "function") new ResizeObserver(() => { if (box.clientWidth !== last) { last = box.clientWidth; place(); } }).observe(box);
  img.addEventListener("error", () => box.replaceChildren(el("div", { class: "si-none", text: "地圖載入失敗" })), { once: true });
  Promise.resolve(mapSrc(spot.map_id)).then(src => { if (src) img.src = src; }).catch(() => {});
  return box;
}

export function infoPanel(sh, opts = {}) {
  style();
  const on = prefs(), c = sh.clean || {}, g = c.graphics || {};
  const who = { ...(sh.character || {}), ...(c.character || {}) };
  const panel = el("aside", { class: "si", "aria-label": "截圖資訊" });
  panel.addEventListener("click", e => e.stopPropagation());
  const p = sh.place || {};
  const when = new Date(sh.taken_at);
  const day = when.toLocaleString("zh-TW", { month: "numeric", day: "numeric", weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false });
  const zone = [c.zone_name || p.zone, c.subzone].filter(has).join(" · ") + (c.instance_name && c.instance_name !== (c.zone_name || p.zone) ? `（${c.instance_name}）` : "");
  panel.append(mapBox(sh, opts.mapSrc),
    el("div", { class: "si-place" }, el("b", { text: zone || "地點未知" }),
      el("span", { text: [day, typeof p.x === "number" ? `${p.x.toFixed(1)}, ${(p.y ?? 0).toFixed(1)}` : null].filter(has).join("　") })));

  const body = el("div", { class: "si-body" });
  const sec = (title, ...kids) => { const k = kids.flat().filter(Boolean); if (k.length) body.append(el("div", { class: "si-sec" }, el("h4", { text: title }), ...k)); };
  const rows = pairs => { const s = pairs.filter(([, v]) => has(v)); return s.length ? el("dl", { class: "si-rows" }, ...s.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: String(v) })])) : null; };

  // the moment: the game's time, the weather, the camera
  const scene = [c.game_time ? "遊戲 " + c.game_time : null,
    c.weather ? (WEATHER[c.weather] || "其他天氣") + (c.weather_intensity ? " " + Math.round(c.weather_intensity * 100) + "%" : "") : null,
    c.indoors === true ? "室內" : c.indoors === false ? "戶外" : null,
    typeof c.camera_zoom === "number" ? "鏡頭 " + c.camera_zoom.toFixed(1) : null, sh.moment].filter(has);
  if (scene.length) sec("當下", el("div", { class: "si-chips" }, scene.map(t => el("span", { text: t }))));

  const gfx = Object.keys(g).length > 0, people = Object.keys(who).length > 0;
  if (on.graphics && gfx) {
    const mode = g.gxWindow === "0" ? "全螢幕" : g.gxMaximize === "1" ? "最大化" : g.gxWindow === "1" ? "視窗" : "—";
    const tile = (v, label) => el("div", { class: "si-tile" }, el("b", { class: has(v) && String(v).length > 6 ? "s" : null, text: has(v) ? String(v) : "—" }), el("small", { text: label }));
    const pct = v => has(v) && !isNaN(+v) ? Math.round(+v * 100) + "%" : null;
    sec("畫質",
      el("div", { class: "si-tiles" }, tile(has(g.graphicsQuality) ? gfxVal(g, "graphicsQuality") : null, "整體 /10"),
        tile(g.screen_w && g.screen_h ? `${g.screen_w}×${g.screen_h}` : null, "解析度"),
        tile(pct(g.renderScale), "渲染"), tile(mode, "顯示")),
      el("div", { class: "si-grid" },
        GFX.filter(([k]) => has(g[k])).map(([k, n]) => el("div", null, el("span", { text: n }), el("b", { text: gfxVal(g, k) }))),
        has(g.uiScale) || has(g.useUiScale) ? el("div", null, el("span", { text: "介面" }), el("b", { text: g.useUiScale === "0" ? "自動" : (g.uiScale ?? "—") })) : null,
        has(g.screenshotFormat) ? el("div", null, el("span", { text: "格式" }), el("b", { text: String(g.screenshotFormat).toUpperCase().replace("JPEG", "JPG") })) : null));
  }
  if (on.character && people) {
    const bar = (cur, max) => typeof cur === "number" ? (typeof max === "number" && max > 0 ? `${cur} / ${max}` : String(cur)) : null;
    const form = typeof who.form === "string" ? who.form.replace(/\s*\(spell \d+\)$/, "") : null;
    const states = STATES.filter(([k]) => who[k] === true).map(([, t]) => t);
    const members = c.group ? Object.values(c.group.members || {}) : [];
    sec("人物",
      el("div", { class: "si-who", text: who.name || "" }, has(who.level) ? el("small", { text: "Lv " + who.level }) : null,
        [who.race, who.class].some(has) ? el("small", { text: [who.race, who.class].filter(has).join(" ") }) : null),
      states.length || (form && form !== "一般") ? el("div", { class: "si-chips" }, [form && form !== "一般" ? form : null, ...states].filter(has).map(t => el("span", { text: t }))) : null,
      rows([["公會", who.guild], ["生命", bar(who.health, who.health_max)], [POWER[who.power_type] || "能量", bar(who.power, who.power_max)],
        ["法力", who.power_type !== 0 ? bar(who.mana, who.mana_max) : null],
        ["寵物", who.pet ? who.pet.name + (who.pet.family ? "（" + who.pet.family + "）" : "") : null],
        ["目標", c.target ? c.target.text || c.target.name : null],
        ["隊伍", c.group ? (c.group.raid ? "團隊" : "小隊") + (c.group.size ? ` ${c.group.size} 人` : "") + (members.length ? "：" + members.map(m => m.name).join("、") : "") : null]]));
  }
  if (!body.children.length) body.append(el("div", { class: "si-sec" }, el("div", { class: "si-note", text: gfx || people ? "資訊都關掉了，按下方的開關打開。" : "這張是一般截圖，沒有畫質與人物資訊（用乾淨截圖拍的才有）。" })));
  panel.append(body);

  const foot = el("div", { class: "si-foot" });
  if (gfx || people) {
    const toggle = (key, text) => {
      const b = el("button", { type: "button", class: "si-tog", text, "aria-pressed": String(!!on[key]) });
      b.addEventListener("click", () => {
        on[key] = !on[key];
        try { localStorage.setItem(KEY, JSON.stringify(on)); } catch (e) { /* this visit only */ }
        const next = infoPanel(sh, opts);
        next.style.height = panel.style.height;          // the same height as the picture beside it
        panel.replaceWith(next);
      });
      return b;
    };
    foot.append(...[el("span", { class: "si-lab", text: "顯示" }), gfx ? toggle("graphics", "畫質") : null, people ? toggle("character", "人物") : null].filter(Boolean));
  }
  if (opts.frame) {
    const row = el("div", { class: "si-frames" }, el("span", { class: "si-lab", text: "框架" }));
    const pickFrame = el("select", { class: "si-pick", "aria-label": "框架" });
    for (const [m, t] of FRAMES) pickFrame.append(el("option", { value: m, text: t }));
    pickFrame.value = FRAMES.some(([m]) => m === opts.frame.mode) ? opts.frame.mode : "none";
    pickFrame.addEventListener("change", () => {
      if (opts.frame.mode === pickFrame.value) return;
      opts.frame.mode = pickFrame.value;
      opts.frame.set(pickFrame.value);
    });
    row.append(pickFrame);
    if (STYLES[opts.frame.mode]) {
      const kind = opts.frame.mode, n = opts.frame.variant ?? variantOf(sh, kind);
      const again = el("button", { type: "button", class: "si-tog", text: `${styleName(kind, n)} ↻`, title: "換一款：同一種框架的另一種樣式和文字" });
      // opts.frame.again: someone else's picture, the next style kept for this look only (not in this browser)
      again.addEventListener("click", () => { if (opts.frame.again) opts.frame.again(kind, n + 1); else { setVariant(sh, kind, n + 1); opts.frame.set(kind); } });
      row.append(again);
    }
    const dl = el("button", { type: "button", class: "si-btn", text: "下載" });
    dl.addEventListener("click", async () => { dl.disabled = true; try { await opts.frame.download(); } finally { dl.disabled = false; } });
    row.append(el("span", { class: "si-gap" }), dl);
    // someone else's picture: the frame its author chose, and a button to see it so; one's own pick lasts
    // while the big picture is open, and is gone once it is closed
    if ("author" in opts.frame) {
      const mine = opts.frame.current, theirs = opts.frame.author;
      const line = el("div", { class: "si-author" }, el("span", { class: "si-lab", text: "作者選的" }),
        el("b", { text: theirs ? frameLabel(theirs) : "沒有選框架" }));
      if (theirs && mine !== theirs) {
        const look = el("button", { type: "button", class: "si-tog", text: "看作者選的" });
        look.addEventListener("click", () => opts.frame.useAuthor());
        line.append(look);
      } else if (theirs) line.append(el("small", { text: "（現在就是）" }));
      line.append(el("small", { class: "si-hint", text: "你換的框架只在這次看圖有效，關掉就恢復。" }));
      foot.append(line);
    }
    foot.append(row);
  }
  if (opts.share) foot.append(el("span", { class: "si-gap" }), opts.share);
  if (foot.children.length) panel.append(foot);
  return panel;
}

// A frame as people read it: "快報 · 報紙頭版", "無框".
export function frameLabel(v) {
  const [k, n] = parseFrame(v), name = (FRAMES.find(([m]) => m === k) || [, "無"])[1];
  return k === "none" ? "無框" : STYLES[k] && n != null ? `${name} · ${styleName(k, n)}` : name;
}

// The album's share control. Each frame (and style) a picture is shared in has its own address, fixed
// from then on: switching frames here changes none of them, and sharing the frame shown now either
// gives its address again or makes a new one. current(): the frame shown now; act(on, frame) -> a
// promise of the server's answer ({shares, gallery}); on false without a frame stops them all.
export function shareControl(sh, current, act) {
  style();
  const wrap = el("span", { style: "display:contents" });
  const copyBtn = url => {
    const b = el("button", { type: "button", class: "si-btn", text: "複製" });
    b.addEventListener("click", async () => { try { await navigator.clipboard.writeText(url); b.textContent = "已複製"; } catch (e) { prompt("複製這個連結", url); } });
    return b;
  };
  const openLink = (url, text = "開啟") => el("a", { href: url, target: "_blank", rel: "noopener", class: "si-btn", style: "text-decoration:none;font-size:12px;padding:3px 11px;border-radius:99px;background:#2b3440;color:#e6e9ed", text });
  const run = async (btn, on, frame) => {
    btn.disabled = true;
    try {
      const j = await act(on, frame);
      sh.shares = j.shares || []; sh.share = sh.shares.length ? sh.shares[0].url : null;
      if (j.gallery !== undefined) sh.gallery = j.gallery;
      let msg = null;
      if (on && j.url) { try { await navigator.clipboard.writeText(location.origin + j.url); msg = "已複製連結。"; } catch (e) { /* copy by hand */ } }
      draw(msg);
    } catch (e) {
      btn.disabled = false;
      alert("分享沒有成功：" + (e.message === "HTTP 403" ? "只有角色的主人可以分享截圖" : e.message));
    }
  };
  const draw = (note) => {
    const now = current(), shares = sh.shares || [], mine = shares.find(x => x.frame === now), rest = shares.filter(x => x !== mine);
    const btn = el("button", { type: "button", class: "si-btn" + (mine ? " on" : ""), text: mine ? "已分享這款" : "分享這款",
      title: mine ? "這個框架已經有固定連結" : `用「${frameLabel(now)}」分享，產生一條固定連結` });
    const parts = [btn];
    if (!mine) btn.addEventListener("click", () => run(btn, true, now));
    else {
      const url = location.origin + mine.url;
      const input = el("input", { type: "text", readonly: true, value: url, "aria-label": "分享連結" });
      input.addEventListener("focus", () => input.select());
      const stop = el("button", { type: "button", class: "si-btn", text: "停止" });
      stop.addEventListener("click", () => run(stop, false, now));
      parts.push(el("div", { class: "si-share" }, input, copyBtn(url), openLink(url), stop));
    }
    if (rest.length) {
      parts.push(el("div", { class: "si-note", text: `這張還有 ${rest.length} 個其他框架的分享：` }));
      for (const x of rest) {
        const url = location.origin + x.url, stop = el("button", { type: "button", class: "si-btn", text: "停止" });
        stop.addEventListener("click", () => run(stop, false, x.frame));
        parts.push(el("div", { class: "si-share" }, el("span", { class: "si-lab", style: "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", text: frameLabel(x.frame) }),
          copyBtn(url), openLink(url), stop));
      }
    }
    if (shares.length) {
      parts.push(el("div", { class: "si-note" }, (note ? note + " " : "") + "每個框架各有一條固定連結，切換框架不會改到已分享的。公開圖、地點與畫質；分享中不會被自動刪除。",
        sh.gallery ? el("span", null, " ", el("a", { href: sh.gallery, target: "_blank", rel: "noopener", style: "color:#8cc4ff", text: "我的分享頁 ↗" })) : null));
    }
    wrap.replaceChildren(...parts);
  };
  draw();
  return wrap;
}

// ------------------------------------------------------------------ the watermark frame
export function frameMode() {
  try { const m = localStorage.getItem(FRAME_KEY); return FRAMES.some(f => f[0] === m) ? m : "none"; } catch (e) { return "none"; }
}
export function setFrameMode(m) { try { localStorage.setItem(FRAME_KEY, m); } catch (e) { /* this visit only */ } }

const FONT = `system-ui, -apple-system, "Segoe UI", "Microsoft JhengHei", "PingFang TC", sans-serif`;
const loadImage = src => new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = src; });

// Who and what the bar says. who: the character as known elsewhere (the album's own), used where the
// picture's notes say nothing.
function frameText(sh, who) {
  const c = sh.clean || {}, g = c.graphics || {}, p = sh.place || {};
  const w = { ...(who || {}), ...(sh.character || {}), ...(c.character || {}) };
  const cls = CLASS[w.class_file] || CLASS[w.class] || w.class;
  const when = new Date(sh.taken_at);
  const pad = n => String(n).padStart(2, "0");
  const date = `${when.getFullYear()}.${pad(when.getMonth() + 1)}.${pad(when.getDate())} ${pad(when.getHours())}:${pad(when.getMinutes())}`;
  const zone = [c.zone_name || p.zone, c.subzone].filter(has).join(" · ");
  const xy = typeof p.x === "number" ? `${p.x.toFixed(1)}, ${(p.y ?? 0).toFixed(1)}` : null;
  const gfx = [has(g.graphicsQuality) ? `畫質 ${gfxVal(g, "graphicsQuality")}/10` : null, g.screen_w && g.screen_h ? `${g.screen_w}×${g.screen_h}` : null,
    has(g.renderScale) && !isNaN(+g.renderScale) ? `渲染 ${Math.round(+g.renderScale * 100)}%` : null].filter(Boolean);
  return {
    name: w.name || "冒險者", level: has(w.level) ? "Lv " + w.level : "",
    sub: [w.race, cls].filter(has).join(" "),
    color: CLASS_COLOR[w.class_file] || CLASS_COLOR[w.class] || "#9aa3ad", mark: (cls || w.name || "冒")[0],
    top: gfx.length ? gfx.join("   ") : (zone || "地點未知"),
    bottom: [gfx.length ? zone : null, xy, date].filter(has).join("   ·   "),
  };
}

// A frame as kept and shared: "news:4" is 快報 in its style 4 % 3 with the words of 4. The kind alone means
// the picture's own choice.
export function parseFrame(v) {
  const [k, n] = String(v || "none").split(":");
  return [FRAMES.some(([m]) => m === k) ? k : "none", n != null && /^\d{1,4}$/.test(n) ? +n : null];
}
function variants() { try { return JSON.parse(localStorage.getItem(VARIANT_KEY) || "{}") || {}; } catch (e) { return {}; } }
export function variantOf(sh, kind) {
  const own = variants()[`${sh.id || sh.taken_at}:${kind}`];
  if (Number.isInteger(own)) return own;
  for (const f of [sh.share_frame, sh.frame]) { const [k, n] = parseFrame(f); if (k === kind && n != null) return n; }
  return baseSeed(sh) % 1000;
}
export function setVariant(sh, kind, n) {
  const all = variants(), keys = Object.keys(all);
  all[`${sh.id || sh.taken_at}:${kind}`] = n % 10000;
  if (keys.length > 400) delete all[keys[0]];
  try { localStorage.setItem(VARIANT_KEY, JSON.stringify(all)); } catch (e) { /* this visit only */ }
}
export function frameValue(sh, kind) { return STYLES[kind] ? `${kind}:${variantOf(sh, kind)}` : kind; }
export const styleName = (kind, n) => STYLES[kind] ? STYLES[kind][n % STYLES[kind].length] : "";

// ---- words for the frames that say something: chosen from the place, the hour and the weather, the
// same each time for the same picture (picked by its id), so a frame does not change from one look to the next
const SERIF = `"Noto Serif TC", "Source Han Serif TC", "Songti TC", "PMingLiU", "MingLiU", serif`;
const KAI = `"BiauKai", "DFKai-SB", "標楷體", "Kaiti TC", "STKaiti", "KaiTi", serif`;
function baseSeed(sh) { let h = 2166136261; for (const ch of String(sh.taken_at || sh.id || "")) h = Math.imul(h ^ ch.charCodeAt(0), 16777619); return h >>> 0; }
function seedOf(sh) { return (baseSeed(sh) + (sh._k || 0) * 2654435761) >>> 0; }
const pick = (list, seed, salt = 0) => list[(seed + salt * 7919) % list.length];
function moment(sh) {
  const c = sh.clean || {}, p = sh.place || {};
  const hour = typeof c.game_time === "string" && /^\d+:/.test(c.game_time) ? +c.game_time.split(":")[0] : new Date(sh.taken_at).getHours();
  const tod = hour < 5 ? "夜" : hour < 8 ? "晨" : hour < 12 ? "午前" : hour < 17 ? "午後" : hour < 19 ? "暮" : "夜";
  const night = tod === "夜";
  const zone = c.zone_name || p.zone || "", place = c.subzone || zone || "這裡";
  return { tod, night, zone, place, weather: c.weather || null, sub: c.subzone || "" };
}
// the name a picture's notes give, for the words of a frame that is not told who
const nameOf = sh => ((sh.clean || {}).character || {}).name || (sh.character || {}).name || "冒險者";
const more = (kind, sh, name) => SW.words(kind, sh, { m: moment(sh), seed: seedOf(sh), name: name || nameOf(sh) });
function literaryLine(sh) {
  const said = more("polaroid", sh);
  if (said) return said;
  const m = moment(sh), seed = seedOf(sh);
  const todWord = { 夜: "夜裡", 晨: "清晨", 午前: "上午", 午後: "午後", 暮: "黃昏" }[m.tod];
  const w = m.weather === "rain" ? pick(["雨下得很輕", "雨一直沒有停", "雨打在葉子上"], seed)
    : m.weather === "snow" ? pick(["雪落得很安靜", "雪一片一片地下"], seed)
    : m.weather === "sandstorm" ? pick(["風沙很大", "沙子打在臉上"], seed)
    : m.night ? pick(["天很清", "風很涼", "四周很安靜"], seed) : pick(["光線很好", "風很輕", "影子拉得很長"], seed);
  return pick([`${m.zone || m.place}的${todWord}，${w}。`, `${todWord}走到${m.place}，停下來看了一會兒。`,
    `那天在${m.place}，${w}，我沒有急著離開。`, `記得${m.place}的${todWord}，${w}。`], seed, 1);
}
function poemLines(sh) {
  const m = moment(sh), seed = seedOf(sh);
  const sky = m.weather === "rain" ? "雨" : m.weather === "snow" ? "雪" : m.weather === "sandstorm" ? "沙" : m.night ? "月" : "晴";
  const head = (m.zone || "江湖").slice(0, 4) + ({ 夜: "夜", 晨: "晨", 午前: "晝", 午後: "晝", 暮: "暮" }[m.tod]) + sky;
  const said = more("poem", sh);
  if (said) return [head, said];
  const tail = m.weather === "rain" ? ["一燈聽雨聲", "細雨濕青衫", "簷前雨未休"]
    : m.weather === "snow" ? ["雪落無聲處", "寒枝映雪明"]
    : m.weather === "sandstorm" ? ["黃沙沒馬蹄", "風起滿天沙"]
    : m.night ? ["月照獨行人", "星垂四野平", "清輝滿衣襟"] : ["風過萬重林", "雲淡遠山青", "日暖照征衣"];
  return [head, pick(tail, seed)];
}
function headline(sh, name) {
  const said = more("news", sh, name);
  if (said) return said;
  const m = moment(sh), seed = seedOf(sh), at = m.sub || m.zone || "神秘地點";
  const w = m.weather === "rain" ? "冒雨" : m.weather === "snow" ? "頂著風雪" : m.weather === "sandstorm" ? "在風沙中" : m.night ? "深夜" : "";
  return pick([`獨家直擊！${name}${w}現身${at}`, `${name}出沒${at}　目擊畫面曝光`, `${m.zone || at}${m.night ? "夜間" : ""}驚見${name}　當地居民：很正常`,
    `${name}${w}深入${at}　記者最新回報`], seed);
}

// the five kinds of sky the words are chosen by
const skyOf = m => m.weather === "rain" ? "rain" : m.weather === "snow" ? "snow" : m.weather === "sandstorm" ? "sand" : m.night ? "night" : "day";
function cnum(n) {
  const d = "〇一二三四五六七八九";
  return n < 10 ? d[n] : (n >= 20 ? d[Math.floor(n / 10)] : "") + "十" + (n % 10 ? d[n % 10] : "");
}
function wuxiaTitle(sh, name) {
  const m = moment(sh), seed = seedOf(sh), sky = skyOf(m);
  const go = { night: "夜闖", rain: "夜闖", snow: "孤身", sand: "獨行", day: m.tod === "晨" ? "晨訪" : m.tod === "暮" ? "暮入" : "獨上" }[sky];
  const tail = { rain: ["細雨中拔劍問天", "雨幕下一戰成名"], snow: ["風雪裡獨守孤城", "雪夜中初露鋒芒"], sand: ["黃沙中斬敵三千", "狂沙裡誰與爭鋒"],
    night: ["月下偶遇神秘高人", "星光下立誓江湖"], day: ["烈日下技驚四座", "林間巧得神兵"] }[sky];
  const said = more("wuxia", sh, name);
  if (said) return [`第${cnum(1 + seed % 60)}回`, ...said];
  return [`第${cnum(1 + seed % 60)}回`, `${name}${go}${m.place}`, pick(tail, seed, 1)];
}
function hotblood(sh) {
  const m = moment(sh), seed = seedOf(sh), sky = skyOf(m);
  const word = { rain: ["驟雨", "雨夜"], snow: ["霜雪", "寒冰"], sand: ["狂沙", "沙暴"], night: ["月影", "星落"], day: ["烈日", "蒼天"] }[sky];
  const cm = (seed >>> 5) % 2 ? SW.moveOf(sh, { seed }, 3) : null;     // the class's own move, half the time
  const move = cm ? `${(m.zone || m.place).slice(0, 2)}流・${cm}・${pick(word, seed)}` : `${(m.zone || m.place).slice(0, 2)}流・${pick(word, seed)}${pick(["斬", "破", "一閃", "無雙", "煌刃", "天翔"], seed, 1)}`;
  const said = more("hotblood", sh);
  if (said) return [`「${move}」！`, said];
  return [`「${move}」！`, pick(["（這股力量……難道是——）", "（我還……沒有倒下！）", "（大家……再等我一下！）",
    "（這就是我的極限？不，還沒！）", "（封印……正在鬆動……！）"], seed, 2)];
}
function dramaLines(sh, name) {
  const m = moment(sh), seed = seedOf(sh), at = m.place, zone = m.zone || at;
  const sky = { rain: "雨", snow: "雪", sand: "風沙", night: "夜", day: "天空" }[skyOf(m)];
  const fest = SW.festivalOf(sh), title = fest && (seed >>> 7) % 2 ? `${fest.name}的眼淚` : pick([`艾澤拉斯的眼淚`, `愛在${zone}`, `${zone}風雲`, `命運的${zone}`, `${zone}之戀`, `再見${zone}`], seed);
  const said = more("drama", sh, name);
  if (said) return [title, said];
  return [title,
    pick([`${name}……你到底還瞞了我多少事！`, `${at}的${sky}，就跟我的心一樣冷！`, `原來這一切，都是${zone}的陰謀！`,
      `今天不說清楚，誰都別想離開${at}！`, `你走！${at}再也沒有我的位置了！`], seed, 1)];
}
function chillLine(sh) {
  const m = moment(sh), seed = seedOf(sh), at = m.place, pet = SW.petOf(sh);
  const tail = pick(["", " 嗯", " 先這樣", " 明天再說", " 晚安", " 哈", " 好累"], seed, 1);
  if (pet && (seed >>> 6) % 4 === 0) return pick([`${pet}今天也很乖`, `跟${pet}在${at}發呆`, `${pet}又跑去追蝴蝶了`, `幫${pet}拍一張`], seed, 2) + tail;
  const said = more("chill", sh);
  if (said) return said + tail;
  const base = { rain: [`${at}又在下雨 窩著不想動`, `聽著${at}的雨聲 背包又滿了`], snow: [`${at}好冷 手好冰`, `${at}下雪了 看一下就回來`],
    sand: [`${at}風沙好大 眼睛睜不開`, `${at}沙子好多 鞋子裡都是`], night: [`半夜還在${at}晃`, `${at}好安靜 腳好痠`],
    day: [`${at}天氣不錯 發呆一下`, `今天在${at}走了好多路 肚子餓`] }[skyOf(m)];
  return pick(base, seed) + pick(["", " 嗯", " 先這樣", " 明天再說", " 晚安"], seed, 1);
}
function grumpyLines(sh) {
  const m = moment(sh), seed = seedOf(sh);
  const said = more("grumpy", sh);
  return [`${m.place}。`, said || { rain: "雨，又在下。", snow: "雪。冷死。", sand: "沙，吃了滿嘴。", night: "半夜了，還在這。", day: "太陽很大。很煩。" }[skyOf(m)],
    pick(["好喔。", "下班了沒。", "做完再說。", "誰設計的。", "我就站著。", "算了。", "不想說話。", "回家。", "累。", "今天到這。"], seed, 1)];
}
function bragLine(sh, name) {
  const m = moment(sh), seed = seedOf(sh), at = m.place, zone = m.zone || at;
  const when = { rain: "冒雨", snow: "頂著風雪", sand: "在漫天風沙中", night: "深夜時分", day: "光天化日之下" }[skyOf(m)];
  const cb = (seed >>> 6) % 4 === 0 ? SW.classBrag(sh) : null;
  const feat = cb || more("brag", sh, name) || pick([`一個眼神讓整片${at}安靜了三秒`, `單手撐住了${zone}的天空`, "讓怪物自動排隊等著被打", "被路過的守衛要了簽名",
    "讓天氣主動繞道而行", "走路帶風，連飛行管理員都想搭便車"], seed);
  return `於${zone}${when}，${feat}，特頒此證。`;
}

// ---- drawing: everything is sized from the picture's width (u = a thousandth of it), so a frame looks
// the same at any resolution
function canvas(w, h) { const cv = document.createElement("canvas"); cv.width = Math.round(w); cv.height = Math.round(h); return [cv, cv.getContext("2d")]; }
function fitFont(x, text, weight, size, family, room) {
  for (let i = 0; i < 12; i++) { x.font = `${weight} ${size}px ${family}`; if (x.measureText(text).width <= room) break; size *= 0.92; }
  return size;
}

// paper with a little unevenness in it, as paper has
function paper(x, cv, color, seed, u) {
  x.fillStyle = color; x.fillRect(0, 0, cv.width, cv.height);
  for (let i = 0; i < 260; i++) {
    const r = ((seed + i * 2654435761) >>> 0) / 4294967296, q = ((seed ^ (i * 40503)) >>> 0) % 1000 / 1000;
    x.fillStyle = `rgba(120,95,60,${0.025 + q * 0.03})`;
    x.fillRect(r * cv.width, q * cv.height, (1 + q * 3) * u, (1 + r * 3) * u);
  }
}
const ymd = (sh, sep = ".") => { const d = new Date(sh.taken_at), p = n => String(n).padStart(2, "0"); return [d.getFullYear(), p(d.getMonth() + 1), p(d.getDate())].join(sep); };

// A camera app's watermark: a bar under the picture, the character on the left, the graphics, place and
// time on the right, a mark in the class colour between.
function drawWatermark(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, bar = Math.round(W * 0.078), pad = Math.round(W * 0.028);
  const light = mode !== "dark";
  const ink = light ? "#1b1d20" : "#f2f3f5", sub = light ? "#8b9097" : "#8f969f", line = light ? "#d9dcdf" : "#3a3f46";
  const [cv, x] = canvas(W, H0 + bar);
  x.fillStyle = light ? "#ffffff" : "#121416";
  x.fillRect(0, 0, W, cv.height);
  x.drawImage(img, 0, 0, W, H0);
  const t = frameText(sh, who);
  const mid = H0 + bar / 2;
  x.textBaseline = "alphabetic";
  const big = Math.round(bar * 0.27), small = Math.round(bar * 0.18);
  x.font = `700 ${big}px ${FONT}`; x.fillStyle = ink; x.textAlign = "left";
  x.fillText(t.name, pad, mid - bar * 0.04);
  const nameW = x.measureText(t.name).width;
  if (t.level) { x.font = `500 ${small}px ${FONT}`; x.fillStyle = sub; x.fillText(t.level, pad + nameW + bar * 0.12, mid - bar * 0.04); }
  x.font = `400 ${small}px ${FONT}`; x.fillStyle = sub;
  if (t.sub) x.fillText(t.sub, pad, mid + bar * 0.26);
  const leftW = Math.max(nameW + (t.level ? bar * 0.9 : 0), x.measureText(t.sub || "").width);
  x.textAlign = "right";
  let top = Math.round(bar * 0.22), bot = Math.round(bar * 0.16);
  const room = W - pad * 2 - leftW - bar * 1.6;
  for (let i = 0; i < 6; i++) {
    x.font = `600 ${top}px ${FONT}`; const a = x.measureText(t.top).width;
    x.font = `400 ${bot}px ${FONT}`; const b = x.measureText(t.bottom).width;
    if (Math.max(a, b) <= room) break;
    top = Math.round(top * 0.9); bot = Math.round(bot * 0.9);
  }
  x.font = `600 ${top}px ${FONT}`; x.fillStyle = ink; x.fillText(t.top, W - pad, mid - bar * 0.04);
  const topW = x.measureText(t.top).width;
  x.font = `400 ${bot}px ${FONT}`; x.fillStyle = sub; x.fillText(t.bottom, W - pad, mid + bar * 0.26);
  const rightW = Math.max(topW, x.measureText(t.bottom).width);
  const ruleX = W - pad - rightW - bar * 0.28, r = bar * 0.2, cx = ruleX - bar * 0.28 - r;
  x.strokeStyle = line; x.lineWidth = Math.max(1, W / 1200);
  x.beginPath(); x.moveTo(ruleX, mid - bar * 0.25); x.lineTo(ruleX, mid + bar * 0.25); x.stroke();
  if (cx - r > pad + leftW + bar * 0.3) {
    x.fillStyle = t.color; x.beginPath(); x.arc(cx, mid, r, 0, Math.PI * 2); x.fill();
    x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `700 ${Math.round(r * 1.05)}px ${FONT}`;
    x.fillText(t.mark, cx, mid + r * 0.05);
  }
  return cv;
}

// 文青: an instant photo, cream paper with a wide foot, a line of prose in a book face, who and when small.
function drawPolaroid(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const side = 34 * u, top = 34 * u, foot = 150 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  x.fillStyle = "#f5f1e8"; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, side, top, W, H0);
  x.strokeStyle = "rgba(0,0,0,.08)"; x.lineWidth = Math.max(1, u); x.strokeRect(side, top, W, H0);
  const t = frameText(sh, who), line = literaryLine(sh), base = top + H0;
  x.textBaseline = "alphabetic"; x.textAlign = "left"; x.fillStyle = "#3b3631";
  fitFont(x, line, 500, 38 * u, SERIF, W - 20 * u);
  x.fillText(line, side + 6 * u, base + foot * 0.46);
  x.font = `400 ${19 * u}px ${SERIF}`; x.fillStyle = "#8d867b";
  x.fillText([t.name, t.sub].filter(Boolean).join("　"), side + 6 * u, base + foot * 0.78);
  const when = new Date(sh.taken_at), pad = n => String(n).padStart(2, "0");
  x.textAlign = "right"; x.font = `italic 400 ${19 * u}px ${SERIF}`;
  x.fillText(`${when.getFullYear()}.${pad(when.getMonth() + 1)}.${pad(when.getDate())}`, side + W - 6 * u, base + foot * 0.78);
  return cv;
}

// 詩意: rice paper and a thin rule round the picture, two lines of verse written down the right margin,
// signed, and the name cut in a red seal.
function drawPoem(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [l1, l2] = poemLines(sh), t = frameText(sh, who);
  const m = 44 * u, size = Math.min(54 * u, (H0 - 40 * u) / (Math.max(l1.length, l2.length) * 1.18));
  // the right margin holds two lines of verse, the signature and the seal, clear of the picture's rule
  const margin = size * 3.3 + 64 * u + 60 * u;
  const [cv, x] = canvas(W + m * 2 + margin, H0 + m * 2);
  paper(x, cv, "#efe7d6", seedOf(sh), u);
  x.drawImage(img, m, m, W, H0);
  x.strokeStyle = "#8c7b5e"; x.lineWidth = Math.max(1, 1.2 * u);
  x.strokeRect(m - 8 * u, m - 8 * u, W + 16 * u, H0 + 16 * u);
  const col = (text, cx, top, size, color, family = KAI, weight = 400) => {
    x.font = `${weight} ${size}px ${family}`; x.fillStyle = color; x.textAlign = "center"; x.textBaseline = "top";
    [...text].forEach((ch, i) => x.fillText(ch, cx, top + i * size * 1.18));
    return top + text.length * size * 1.18;
  };
  const right = W + m * 2 + margin - 30 * u - size / 2;
  col(l1, right, m + 6 * u, size, "#2a241c");                       // first line on the right, as written down
  col(l2, right - size * 1.45, m + 6 * u + size * 1.2, size, "#2a241c");
  const signX = right - size * 2.75, signTop = m + 6 * u + size * 2.4;
  const after = col(t.name.slice(0, 6) + "題", signX, signTop, size * 0.5, "#5b5144");
  // the seal: up to four characters of the name, white on red, right column first
  const chars = [...t.name].slice(0, 4), s = 64 * u, sx = signX - s / 2, sy = Math.min(after + 12 * u, m + H0 - s);
  x.fillStyle = "#b8332a"; x.fillRect(sx, sy, s, s);
  x.strokeStyle = "#f3e9df"; x.lineWidth = 2 * u; x.strokeRect(sx + 4 * u, sy + 4 * u, s - 8 * u, s - 8 * u);
  x.fillStyle = "#f8efe6"; x.textAlign = "center"; x.textBaseline = "middle";
  const cells = chars.length <= 1 ? [[0.5, 0.5]] : chars.length === 2 ? [[0.5, 0.3], [0.5, 0.7]] : [[0.72, 0.3], [0.72, 0.7], [0.28, 0.3], [0.28, 0.7]];
  const fs = chars.length <= 1 ? s * 0.55 : chars.length === 2 ? s * 0.36 : s * 0.34;
  x.font = `700 ${fs}px ${KAI}`;
  chars.forEach((ch, i) => x.fillText(ch, sx + s * cells[i][0], sy + s * cells[i][1]));
  return cv;
}

// 底片: a strip of film with its sprocket holes and edge print, and the date burnt into the corner in orange.
function drawFilm(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const edge = 62 * u, side = 18 * u;
  const [cv, x] = canvas(W + side * 2, H0 + edge * 2);
  x.fillStyle = "#151311"; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, side, edge, W, H0);
  const hole = (cx, cy) => { x.beginPath(); x.roundRect(cx, cy, 22 * u, 15 * u, 3 * u); x.fill(); };
  x.fillStyle = "#e8e1d3";
  for (let px = 14 * u; px < cv.width - 22 * u; px += 44 * u) { hole(px, 12 * u); hole(px, cv.height - 27 * u); }
  const seed = seedOf(sh), n = 1 + seed % 36;
  x.fillStyle = "#e0912e"; x.textBaseline = "middle"; x.font = `600 ${14 * u}px ui-monospace, Consolas, monospace`;
  x.textAlign = "left"; x.fillText(`AZEROTH 400   ${n}`, 30 * u, edge - 17 * u);
  x.textAlign = "right"; x.fillText(`▸ ${n}A`, cv.width - 30 * u, cv.height - edge + 17 * u);
  x.textAlign = "left"; x.fillText(`${frameText(sh, who).name}`, 30 * u, cv.height - edge + 17 * u);
  const when = new Date(sh.taken_at), pad = v => String(v).padStart(2, "0");
  const stamp = `'${String(when.getFullYear()).slice(2)} ${pad(when.getMonth() + 1)} ${pad(when.getDate())}`;
  x.font = `700 ${40 * u}px ui-monospace, Consolas, monospace`; x.textAlign = "right"; x.textBaseline = "alphabetic";
  x.shadowColor = "rgba(255,120,20,.9)"; x.shadowBlur = 10 * u; x.fillStyle = "#ff8f2a";
  x.fillText(stamp, side + W - 34 * u, edge + H0 - 30 * u);
  x.shadowBlur = 0;
  return cv;
}

// 快報: a television news caption over the foot of the picture: a red 快報 tag, a headline, and a line of
// where, when and the weather under it; LIVE in the corner.
function drawNews(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const t = frameText(sh, who), m = moment(sh), head = headline(sh, t.name);
  const left = 40 * u, y0 = H0 - 150 * u, hH = 62 * u, tH = 34 * u, tag = 120 * u;
  x.fillStyle = "#d32f2f"; x.fillRect(left, y0, tag, hH);
  x.fillStyle = "rgba(255,255,255,.95)"; x.fillRect(left + tag, y0, W - left * 2 - tag, hH);
  x.fillStyle = "rgba(20,24,30,.88)"; x.fillRect(left, y0 + hH, W - left * 2, tH);
  x.textBaseline = "middle"; x.textAlign = "center"; x.fillStyle = "#fff"; x.font = `900 ${32 * u}px ${FONT}`;
  x.fillText("快報", left + tag / 2, y0 + hH / 2);
  x.textAlign = "left"; x.fillStyle = "#111";
  fitFont(x, head, 800, 32 * u, FONT, W - left * 2 - tag - 40 * u);
  x.fillText(head, left + tag + 20 * u, y0 + hH / 2);
  const c = sh.clean || {}, when = new Date(sh.taken_at), pad = v => String(v).padStart(2, "0");
  const wx = { clear: "晴", rain: "雨", snow: "雪", sandstorm: "沙塵暴" }[m.weather];
  const ticker = [[m.zone, m.sub].filter(Boolean).join(" "), c.game_time ? "遊戲時間 " + c.game_time : null, wx ? "天氣 " + wx : null,
    `${when.getFullYear()}/${pad(when.getMonth() + 1)}/${pad(when.getDate())} ${pad(when.getHours())}:${pad(when.getMinutes())}`].filter(Boolean).join("　｜　");
  x.fillStyle = "#e9edf2"; x.font = `500 ${17 * u}px ${FONT}`; x.fillText(ticker, left + 20 * u, y0 + hH + tH / 2);
  // LIVE in the top corner
  x.fillStyle = "rgba(0,0,0,.55)"; x.beginPath(); x.roundRect(left, 34 * u, 230 * u, 44 * u, 6 * u); x.fill();
  x.fillStyle = "#ff3b30"; x.beginPath(); x.arc(left + 26 * u, 56 * u, 9 * u, 0, Math.PI * 2); x.fill();
  x.fillStyle = "#fff"; x.font = `800 ${20 * u}px ${FONT}`; x.fillText("LIVE  艾澤拉斯台", left + 46 * u, 57 * u);
  return cv;
}

// 武俠: an old storybook page, the picture in a double brown rule, a chapter heading and a two-part
// chapter title under it, and the storyteller's 且聽下回分解.
function drawWuxia(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 50 * u, top = 50 * u, foot = 200 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  paper(x, cv, "#e8dcc2", seedOf(sh), u);
  x.drawImage(img, side, top, W, H0);
  x.strokeStyle = "#5a3a22"; x.lineWidth = 5 * u; x.strokeRect(side - 10 * u, top - 10 * u, W + 20 * u, H0 + 20 * u);
  x.lineWidth = 1.5 * u; x.strokeRect(side - 20 * u, top - 20 * u, W + 40 * u, H0 + 40 * u);
  const [head, a, b] = wuxiaTitle(sh, frameText(sh, who).name), base = top + H0 + 10 * u, cx = cv.width / 2;
  x.textAlign = "center"; x.textBaseline = "middle";
  x.font = `700 ${28 * u}px ${KAI}`; x.fillStyle = "#9a2b1f"; x.fillText(head, cx, base + foot * 0.24);
  const hw = x.measureText(head).width / 2;
  x.strokeStyle = "#9a2b1f"; x.lineWidth = 1.5 * u;
  for (const k of [-1, 1]) { x.beginPath(); x.moveTo(cx + k * (hw + 24 * u), base + foot * 0.24); x.lineTo(cx + k * (hw + 190 * u), base + foot * 0.24); x.stroke(); }
  const title = `${a}　${b}`;
  fitFont(x, title, 700, 48 * u, KAI, W - 60 * u); x.fillStyle = "#2b1d12"; x.fillText(title, cx, base + foot * 0.52);
  x.font = `400 ${21 * u}px ${KAI}`; x.fillStyle = "#7b6a55"; x.fillText("欲知後事如何，且聽下回分解", cx, base + foot * 0.78);
  return cv;
}

// 熱血: a manga panel: a white page and a thick black border, focus lines rushing in at the picture,
// the move's name shouted across the foot and the inner voice in a bubble.
function drawHotblood(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, g = 30 * u, foot = 46 * u;
  const [cv, x] = canvas(W + g * 2, H0 + g * 2 + foot);
  x.fillStyle = "#fff"; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, g, g, W, H0);
  x.save(); x.beginPath(); x.rect(g, g, W, H0); x.clip();
  const cx = g + W / 2, cy = g + H0 / 2, R = Math.hypot(W, H0), seed = seedOf(sh);
  for (let i = 0; i < 140; i++) {
    const r = ((seed + i * 2654435761) >>> 0) / 4294967296, a = i / 140 * Math.PI * 2 + r * 0.04, w = 0.003 + r * 0.009;
    const inner = Math.min(W, H0) * (0.4 + r * 0.22);
    x.fillStyle = i % 3 ? "rgba(255,255,255,.5)" : "rgba(0,0,0,.45)";
    x.beginPath(); x.moveTo(cx + Math.cos(a) * inner, cy + Math.sin(a) * inner);
    x.lineTo(cx + Math.cos(a - w) * R, cy + Math.sin(a - w) * R); x.lineTo(cx + Math.cos(a + w) * R, cy + Math.sin(a + w) * R); x.fill();
  }
  x.restore();
  x.strokeStyle = "#111"; x.lineWidth = 8 * u; x.strokeRect(g, g, W, H0);
  const t = frameText(sh, who), [shout, voice] = hotblood(sh);
  x.save(); x.translate(g + 50 * u, g + H0 - 70 * u); x.rotate(-0.07);
  const size = fitFont(x, shout, 900, 100 * u, FONT, W * 0.78);
  x.font = `italic 900 ${size}px ${FONT}`; x.textAlign = "left"; x.textBaseline = "alphabetic"; x.lineJoin = "round";
  x.strokeStyle = "#111"; x.lineWidth = size * 0.18; x.strokeText(shout, 0, 0);
  const gr = x.createLinearGradient(0, -size, 0, 0); gr.addColorStop(0, "#fff36b"); gr.addColorStop(1, "#ff6a13");
  x.fillStyle = gr; x.fillText(shout, 0, 0);
  x.restore();
  x.font = `700 ${30 * u}px ${FONT}`;
  const bw = x.measureText(voice).width + 50 * u, bh = 66 * u, bx = g + W - bw - 34 * u, by = g + 34 * u;
  x.fillStyle = "#fff"; x.strokeStyle = "#111"; x.lineWidth = 4 * u;
  x.beginPath(); x.roundRect(bx, by, bw, bh, bh / 2); x.fill(); x.stroke();
  x.fillStyle = "#111"; x.textAlign = "center"; x.textBaseline = "middle"; x.fillText(voice, bx + bw / 2, by + bh / 2);
  x.font = `800 ${22 * u}px ${FONT}`; x.textBaseline = "middle";
  x.textAlign = "left"; x.fillText(`— ${t.name}`, g, g * 2 + H0 + foot / 2 - 8 * u);
  x.textAlign = "right"; x.fillText(`第 ${1 + seed % 99} 話`, g + W, g * 2 + H0 + foot / 2 - 8 * u);
  return cv;
}

// 八點檔: a soap's still: the edges darkened, the show and episode in the corner, a line of dialogue in
// big yellow subtitles, and 下集預告.
function drawDrama(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const gr = x.createRadialGradient(W / 2, H0 / 2, Math.min(W, H0) * 0.3, W / 2, H0 / 2, Math.hypot(W, H0) / 2);
  gr.addColorStop(0, "rgba(0,0,0,0)"); gr.addColorStop(1, "rgba(40,0,12,.62)");
  x.fillStyle = gr; x.fillRect(0, 0, W, H0);
  const t = frameText(sh, who), [show, line] = dramaLines(sh, t.name), n = 1 + seedOf(sh) % 300;
  const left = 36 * u, tag = 70 * u, h = 44 * u, title = `《${show}》 第 ${n} 集`;
  x.font = `800 ${22 * u}px ${FONT}`;
  const tw = x.measureText(title).width + 30 * u;
  x.fillStyle = "#c62828"; x.fillRect(left, 32 * u, tag, h);
  x.fillStyle = "rgba(0,0,0,.55)"; x.fillRect(left + tag, 32 * u, tw, h);
  x.textBaseline = "middle"; x.textAlign = "center"; x.fillStyle = "#fff"; x.fillText("首播", left + tag / 2, 32 * u + h / 2);
  x.textAlign = "left"; x.fillText(title, left + tag + 15 * u, 32 * u + h / 2);
  x.font = `800 ${20 * u}px ${FONT}`; x.textAlign = "right"; x.fillStyle = "rgba(255,255,255,.9)";
  x.fillText("下集預告 ▶", W - left, 32 * u + h / 2);
  const say = `「${line}」`, size = fitFont(x, say, 900, 48 * u, FONT, W - 120 * u);
  x.font = `900 ${size}px ${FONT}`; x.textAlign = "center"; x.textBaseline = "alphabetic"; x.lineJoin = "round";
  x.strokeStyle = "#000"; x.lineWidth = size * 0.2; x.strokeText(say, W / 2, H0 - 64 * u);
  x.fillStyle = "#ffe14d"; x.fillText(say, W / 2, H0 - 64 * u);
  return cv;
}

// 碎念: a post on a phone: who and where above the picture, a heart, a word bubble and a paper plane under
// it, and a lazy line or two.
function drawChill(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 24 * u, head = 100 * u, foot = 200 * u;
  const [cv, x] = canvas(W + o * 2, H0 + head + foot + o * 2);
  x.fillStyle = "#eceff3"; x.fillRect(0, 0, cv.width, cv.height);
  x.fillStyle = "#fff"; x.beginPath(); x.roundRect(o, o, W, head + H0 + foot, 18 * u); x.fill();
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), my = o + head / 2;
  x.fillStyle = t.color; x.beginPath(); x.arc(o + 52 * u, my, 32 * u, 0, Math.PI * 2); x.fill();
  x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `700 ${30 * u}px ${FONT}`; x.fillText(t.mark, o + 52 * u, my + u);
  x.textAlign = "left"; x.fillStyle = "#111"; x.font = `700 ${26 * u}px ${FONT}`; x.fillText(t.name, o + 100 * u, my - 14 * u);
  x.fillStyle = "#777"; x.font = `400 ${20 * u}px ${FONT}`; x.fillText([m.zone, m.sub].filter(Boolean).join(" · ") || "某個地方", o + 100 * u, my + 18 * u);
  x.fillStyle = "#333"; x.textAlign = "right"; x.font = `700 ${32 * u}px ${FONT}`; x.fillText("⋯", o + W - 30 * u, my);
  x.drawImage(img, o, o + head, W, H0);
  const base = o + head + H0, iy = base + 46 * u, s = 36 * u;
  x.fillStyle = "#ed4956"; x.beginPath();                                  // a heart, already given
  const hx = o + 40 * u;
  x.moveTo(hx, iy + s * 0.38); x.bezierCurveTo(hx - s * 0.7, iy - s * 0.05, hx - s * 0.35, iy - s * 0.6, hx, iy - s * 0.2);
  x.bezierCurveTo(hx + s * 0.35, iy - s * 0.6, hx + s * 0.7, iy - s * 0.05, hx, iy + s * 0.38); x.fill();
  x.strokeStyle = "#222"; x.lineWidth = 3 * u; x.lineJoin = "round";
  const bx = o + 104 * u;                                                    // a word bubble
  x.beginPath(); x.arc(bx, iy, s * 0.42, Math.PI * 0.75, Math.PI * 2.6); x.lineTo(bx - s * 0.42, iy + s * 0.42); x.closePath(); x.stroke();
  const px = o + 160 * u;                                                    // a paper plane
  x.beginPath(); x.moveTo(px - s * 0.4, iy - s * 0.05); x.lineTo(px + s * 0.45, iy - s * 0.42); x.lineTo(px + s * 0.1, iy + s * 0.42);
  x.lineTo(px - s * 0.02, iy + s * 0.05); x.closePath(); x.stroke();
  x.textAlign = "left"; x.fillStyle = "#111"; x.font = `700 ${22 * u}px ${FONT}`; x.fillText(`${12 + seed % 300} 個讚`, o + 24 * u, base + 98 * u);
  const name = t.name + "  ", line = chillLine(sh);
  x.font = `700 ${23 * u}px ${FONT}`; const nw = x.measureText(name).width;
  x.fillText(name, o + 24 * u, base + 138 * u);
  fitFont(x, line, 400, 23 * u, FONT, W - 48 * u - nw); x.fillText(line, o + 24 * u + nw, base + 138 * u);
  const d = new Date(sh.taken_at);
  x.fillStyle = "#999"; x.font = `400 ${18 * u}px ${FONT}`; x.fillText(`${d.getMonth() + 1}月${d.getDate()}日`, o + 24 * u, base + 174 * u);
  return cv;
}

// 厭世: the colour drained a little, and a sticky note slapped on the corner with three flat lines on it.
function drawGrumpy(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.filter = "saturate(.55) contrast(.95)"; x.drawImage(img, 0, 0, W, H0); x.filter = "none";
  const s = Math.min(300 * u, H0 * 0.6), lines = grumpyLines(sh), t = frameText(sh, who);
  x.save(); x.translate(W - s / 2 - 60 * u, H0 - s / 2 - 50 * u); x.rotate(0.05);
  x.shadowColor = "rgba(0,0,0,.35)"; x.shadowBlur = 18 * u; x.shadowOffsetY = 6 * u;
  x.fillStyle = "#fff27a"; x.fillRect(-s / 2, -s / 2, s, s);
  x.shadowColor = "transparent";
  x.save(); x.rotate(-0.08); x.fillStyle = "rgba(255,255,255,.55)"; x.fillRect(-60 * u, -s / 2 - 16 * u, 120 * u, 34 * u); x.restore();
  x.fillStyle = "#33302a"; x.textAlign = "left"; x.textBaseline = "alphabetic";
  lines.forEach((l, i) => { fitFont(x, l, 600, s * 0.12, FONT, s - 50 * u); x.fillText(l, -s / 2 + 25 * u, -s / 2 + s * (0.27 + i * 0.2)); });
  x.font = `400 ${s * 0.075}px ${FONT}`; x.fillStyle = "#6b6450"; x.textAlign = "right";
  x.fillText(`— ${t.name}`, s / 2 - 22 * u, s / 2 - 22 * u);
  x.restore();
  return cv;
}

// 吹牛: a certificate: cream paper, a double gold border, 艾澤拉斯最強認證 across the top, the citation
// under the picture and a seal.
function drawBrag(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 70 * u, top = 175 * u, foot = 230 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  x.fillStyle = "#fbf5e4"; x.fillRect(0, 0, cv.width, cv.height);
  const gold = "#b8912f";
  x.strokeStyle = gold; x.lineWidth = 10 * u; x.strokeRect(20 * u, 20 * u, cv.width - 40 * u, cv.height - 40 * u);
  x.lineWidth = 2 * u; x.strokeRect(38 * u, 38 * u, cv.width - 76 * u, cv.height - 76 * u);
  x.fillStyle = gold;
  for (const [px, py] of [[38, 38], [cv.width / u - 38, 38], [38, cv.height / u - 38], [cv.width / u - 38, cv.height / u - 38]]) {
    x.save(); x.translate(px * u, py * u); x.rotate(Math.PI / 4); x.fillRect(-9 * u, -9 * u, 18 * u, 18 * u); x.restore();
  }
  const cx = cv.width / 2, t = frameText(sh, who);
  x.textAlign = "center"; x.textBaseline = "middle";
  const tg = x.createLinearGradient(cx - 300 * u, 0, cx + 300 * u, 0);
  tg.addColorStop(0, "#8a6414"); tg.addColorStop(0.5, "#d9b44a"); tg.addColorStop(1, "#8a6414");
  x.fillStyle = tg; x.font = `900 ${56 * u}px ${SERIF}`; x.fillText("艾澤拉斯最強認證", cx, top * 0.5);
  x.fillStyle = "#a08a5a"; x.font = `600 ${16 * u}px ${SERIF}`; x.fillText("C E R T I F I E D   L E G E N D   O F   A Z E R O T H", cx, top * 0.8);
  x.drawImage(img, side, top, W, H0);
  x.strokeStyle = gold; x.lineWidth = 2 * u; x.strokeRect(side - 8 * u, top - 8 * u, W + 16 * u, H0 + 16 * u);
  const base = top + H0, sealX = side + W - 80 * u, room = W - 360 * u;
  x.fillStyle = "#3a2c14"; fitFont(x, `茲證明　${t.name}`, 800, 42 * u, SERIF, room); x.fillText(`茲證明　${t.name}`, cx, base + foot * 0.3);
  const line = bragLine(sh, t.name);
  x.fillStyle = "#5b4a2c"; fitFont(x, line, 500, 26 * u, SERIF, room); x.fillText(line, cx, base + foot * 0.55);
  x.fillStyle = "#8c7a55"; x.font = `400 ${18 * u}px ${SERIF}`; x.fillText(ymd(sh, " . "), cx, base + foot * 0.72);
  const r = 62 * u, sy = base + foot * 0.45;
  x.fillStyle = "#b3261e"; x.beginPath(); x.arc(sealX, sy, r, 0, Math.PI * 2); x.fill();
  x.strokeStyle = "#f5d77a"; x.lineWidth = 3 * u; x.beginPath(); x.arc(sealX, sy, r * 0.82, 0, Math.PI * 2); x.stroke();
  x.fillStyle = "#f9e6b0"; x.font = `700 ${27 * u}px ${KAI}`; x.fillText("冒險", sealX, sy - 15 * u); x.fillText("公會", sealX, sy + 17 * u);
  return cv;
}

// ---- the other styles of each frame (STYLES): the first of each is drawn above

// 文青 · 牛皮紙: the print taped to brown paper, the line written under it.
function drawKraft(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, top = 70 * u, foot = 160 * u, b = 14 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  paper(x, cv, "#c9a878", seedOf(sh), u);
  x.shadowColor = "rgba(60,40,10,.35)"; x.shadowBlur = 14 * u; x.shadowOffsetY = 4 * u;
  x.fillStyle = "#fbf8f1"; x.fillRect(side - b, top - b, W + b * 2, H0 + b * 2);
  x.shadowColor = "transparent";
  x.drawImage(img, side, top, W, H0);
  const tape = (cx, cy, a) => { x.save(); x.translate(cx, cy); x.rotate(a); x.fillStyle = "rgba(240,232,205,.78)"; x.fillRect(-70 * u, -18 * u, 140 * u, 36 * u); x.restore(); };
  tape(side + 30 * u, top - 4 * u, -0.6); tape(side + W - 30 * u, top - 4 * u, 0.6);
  const t = frameText(sh, who), line = literaryLine(sh), base = top + H0 + b;
  x.textAlign = "left"; x.textBaseline = "alphabetic"; x.fillStyle = "#3a2a17";
  fitFont(x, line, 600, 36 * u, KAI, W - 260 * u); x.fillText(line, side, base + foot * 0.5);
  x.textAlign = "right"; x.fillStyle = "#5e4728"; x.font = `400 ${22 * u}px ${KAI}`;
  x.fillText(`${t.name}　${ymd(sh, ".")}`, side + W, base + foot * 0.5);
  return cv;
}

// 文青 · 極簡白: white all round, the line centred under it, a short rule, who and when spaced out.
function drawPlain(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, top = 60 * u, foot = 190 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  x.fillStyle = "#fff"; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, side, top, W, H0);
  const t = frameText(sh, who), line = literaryLine(sh), base = top + H0, cx = cv.width / 2;
  x.textAlign = "center"; x.textBaseline = "middle"; x.fillStyle = "#2b2b2b";
  fitFont(x, line, 400, 34 * u, SERIF, W - 80 * u); x.fillText(line, cx, base + foot * 0.36);
  x.fillStyle = "#c9c9c9"; x.fillRect(cx - 30 * u, base + foot * 0.58, 60 * u, Math.max(1, 1.5 * u));
  x.fillStyle = "#9a9a9a"; x.font = `400 ${17 * u}px ${SERIF}`;
  x.fillText([t.name, ymd(sh, ".")].join("   ·   ").split("").join(" "), cx, base + foot * 0.76);
  return cv;
}

// 詩意 · 水墨橫幅: ink-dark paper, the verse in gold across the foot, signed and sealed.
function drawInk(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, m = 50 * u, foot = 170 * u;
  const [cv, x] = canvas(W + m * 2, H0 + m + foot);
  x.fillStyle = "#1c1d21"; x.fillRect(0, 0, cv.width, cv.height);
  const g = x.createRadialGradient(cv.width / 2, cv.height, 0, cv.width / 2, cv.height, cv.width * 0.7);
  g.addColorStop(0, "rgba(90,80,60,.35)"); g.addColorStop(1, "rgba(0,0,0,0)"); x.fillStyle = g; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, m, m, W, H0);
  x.strokeStyle = "rgba(216,192,138,.6)"; x.lineWidth = 1.2 * u; x.strokeRect(m - 10 * u, m - 10 * u, W + 20 * u, H0 + 20 * u);
  const [l1, l2] = poemLines(sh), t = frameText(sh, who), base = m + H0, cy = base + foot * 0.52;
  const verse = `${l1}，${l2}。`;
  x.textAlign = "center"; x.textBaseline = "middle"; x.fillStyle = "#d8c08a";
  const size = fitFont(x, verse, 400, 50 * u, KAI, W - 360 * u);
  x.font = `400 ${size}px ${KAI}`; x.fillText(verse, cv.width / 2, cy);
  const s = 58 * u, sx = m + W - s, sy = cy - s / 2;
  x.fillStyle = "#b8332a"; x.fillRect(sx, sy, s, s);
  x.fillStyle = "#f8efe6"; x.font = `700 ${s * 0.36}px ${KAI}`;
  const ch = [...t.name].slice(0, 2);
  ch.forEach((c, i) => x.fillText(c, sx + s / 2, sy + s * (ch.length === 1 ? 0.5 : 0.3 + i * 0.4)));
  x.textAlign = "right"; x.fillStyle = "#9c8f74"; x.font = `400 ${22 * u}px ${KAI}`; x.fillText(`${t.name}題`, sx - 14 * u, cy);
  return cv;
}

// 武俠 · 卷軸: a hanging scroll held between two wooden rollers, the chapter across its foot.
function drawScroll(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, rod = 44 * u, pad = 46 * u, top = 70 * u, foot = 140 * u;
  const [cv, x] = canvas(W + (rod + pad) * 2, H0 + top + foot);
  x.fillStyle = "#2a1c12"; x.fillRect(0, 0, cv.width, cv.height);
  const px = rod, pw = cv.width - rod * 2;
  const pc = canvas(pw, cv.height); paper(pc[1], pc[0], "#eadfc6", seedOf(sh), u); x.drawImage(pc[0], px, 0);
  for (const rx of [0, cv.width - rod]) {
    const g = x.createLinearGradient(rx, 0, rx + rod, 0);
    g.addColorStop(0, "#3b2414"); g.addColorStop(0.45, "#8a5a32"); g.addColorStop(1, "#2e1b0e");
    x.fillStyle = g; x.fillRect(rx, 0, rod, cv.height);
    x.fillStyle = "#c9a24a"; x.fillRect(rx - 4 * u, 0, rod + 8 * u, 16 * u); x.fillRect(rx - 4 * u, cv.height - 16 * u, rod + 8 * u, 16 * u);
  }
  const ix = rod + pad;
  x.drawImage(img, ix, top, W, H0);
  x.strokeStyle = "#6b4a2a"; x.lineWidth = 2 * u; x.strokeRect(ix - 8 * u, top - 8 * u, W + 16 * u, H0 + 16 * u);
  const [head, a, b] = wuxiaTitle(sh, frameText(sh, who).name), cx = cv.width / 2;
  x.textAlign = "center"; x.textBaseline = "middle";
  x.fillStyle = "#9a2b1f"; x.font = `700 ${24 * u}px ${KAI}`; x.fillText(head, cx, top / 2);
  const title = `${a}，${b}`;
  x.fillStyle = "#2b1d12"; fitFont(x, title, 700, 44 * u, KAI, W - 80 * u); x.fillText(title, cx, top + H0 + foot * 0.5);
  return cv;
}

// 熱血 · 必殺技: the picture full, a red streak torn across it with the move on it, 必殺技 above, the inner voice on top.
function drawFinisher(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const vg = x.createRadialGradient(W / 2, H0 / 2, Math.min(W, H0) * 0.3, W / 2, H0 / 2, Math.hypot(W, H0) / 2);
  vg.addColorStop(0, "rgba(0,0,0,0)"); vg.addColorStop(1, "rgba(120,0,0,.55)"); x.fillStyle = vg; x.fillRect(0, 0, W, H0);
  const [shout, voice] = hotblood(sh), t = frameText(sh, who), y = H0 * 0.68, bh = 130 * u;
  x.save(); x.translate(0, y); x.rotate(-0.06);
  x.fillStyle = "#111"; x.fillRect(-20 * u, -bh / 2 - 8 * u, W + 80 * u, bh + 16 * u);
  x.fillStyle = "#d62828"; x.fillRect(-20 * u, -bh / 2, W + 80 * u, bh);
  const size = fitFont(x, shout, 900, 96 * u, FONT, W * 0.86);
  x.font = `italic 900 ${size}px ${FONT}`; x.textAlign = "center"; x.textBaseline = "middle"; x.lineJoin = "round";
  x.strokeStyle = "#111"; x.lineWidth = size * 0.16; x.strokeText(shout, W / 2, 4 * u);
  x.fillStyle = "#fff"; x.fillText(shout, W / 2, 4 * u);
  x.fillStyle = "#ffd60a"; x.fillRect(60 * u, -bh / 2 - 52 * u, 150 * u, 44 * u);
  x.fillStyle = "#111"; x.font = `900 ${28 * u}px ${FONT}`; x.fillText("必殺技", 135 * u, -bh / 2 - 30 * u);
  x.restore();
  x.textAlign = "center"; x.textBaseline = "middle"; x.lineJoin = "round";
  const vs = fitFont(x, voice, 800, 34 * u, FONT, W - 120 * u);
  x.font = `800 ${vs}px ${FONT}`; x.strokeStyle = "#000"; x.lineWidth = vs * 0.22; x.strokeText(voice, W / 2, 70 * u);
  x.fillStyle = "#fff"; x.fillText(voice, W / 2, 70 * u);
  x.textAlign = "right"; x.font = `800 ${22 * u}px ${FONT}`; x.lineWidth = 5 * u; x.strokeText(t.name, W - 34 * u, H0 - 34 * u); x.fillText(t.name, W - 34 * u, H0 - 34 * u);
  return cv;
}

// 底片 · 幻燈片: a slide in its white card mount, the round-cornered window, the lab's print on the card.
function drawSlide(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, m = 110 * u;
  const [cv, x] = canvas(W + m * 2, H0 + m * 2);
  x.fillStyle = "#e9e5dc"; x.fillRect(0, 0, cv.width, cv.height);
  x.fillStyle = "#f6f3ec"; x.beginPath(); x.roundRect(14 * u, 14 * u, cv.width - 28 * u, cv.height - 28 * u, 30 * u); x.fill();
  x.save(); x.beginPath(); x.roundRect(m, m, W, H0, 22 * u); x.clip(); x.drawImage(img, m, m, W, H0); x.restore();
  x.strokeStyle = "rgba(0,0,0,.25)"; x.lineWidth = 3 * u; x.beginPath(); x.roundRect(m, m, W, H0, 22 * u); x.stroke();
  const t = frameText(sh, who), n = 1 + seedOf(sh) % 36;
  x.fillStyle = "#3a3a3a"; x.textBaseline = "middle"; x.textAlign = "left"; x.font = `800 ${26 * u}px ui-monospace, Consolas, monospace`;
  x.fillText("AZEROTH CHROME", m, m / 2);
  x.textAlign = "right"; x.font = `600 ${22 * u}px ui-monospace, Consolas, monospace`; x.fillStyle = "#c0392b"; x.fillText(`No. ${n}`, m + W, m / 2);
  x.textAlign = "left"; x.fillStyle = "#444"; x.font = `500 ${26 * u}px ${FONT}`;
  x.fillText([t.name, moment(sh).place].filter(Boolean).join("　·　"), m, m + H0 + m / 2);
  x.textAlign = "right"; x.font = `600 ${24 * u}px ui-monospace, Consolas, monospace`; x.fillText(ymd(sh, "."), m + W, m + H0 + m / 2);
  return cv;
}

// 快報 · 報紙頭版: newsprint, the masthead and the date line, the headline in a heavy serif, the picture and its caption.
function drawPaper(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, head = 300 * u, foot = 110 * u;
  const [cv, x] = canvas(W + side * 2, H0 + head + foot);
  paper(x, cv, "#f1ede3", seedOf(sh), u);
  const t = frameText(sh, who), m = moment(sh), cx = cv.width / 2, seed = seedOf(sh);
  x.textAlign = "center"; x.textBaseline = "middle"; x.fillStyle = "#151515";
  x.font = `900 ${84 * u}px ${SERIF}`; x.fillText("艾澤拉斯日報", cx, 80 * u);
  x.fillRect(side, 140 * u, W, 3 * u); x.fillRect(side, 147 * u, W, 1 * u);
  const d = new Date(sh.taken_at), wk = "日一二三四五六"[d.getDay()];
  x.font = `500 ${18 * u}px ${SERIF}`; x.fillStyle = "#333";
  x.textAlign = "left"; x.fillText(`${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日　星期${wk}`, side, 166 * u);
  x.textAlign = "center"; x.fillText(`第 ${1000 + seed % 9000} 號`, cx, 166 * u);
  x.textAlign = "right"; x.fillText("每份 一銀幣", side + W, 166 * u);
  x.fillStyle = "#151515"; x.fillRect(side, 184 * u, W, 1 * u);
  const h = headline(sh, t.name);
  x.textAlign = "center"; fitFont(x, h, 900, 64 * u, SERIF, W); x.fillText(h, cx, 240 * u);
  x.drawImage(img, side, head, W, H0);
  const wx = { rain: "雨中", snow: "雪中", sandstorm: "風沙中" }[m.weather] || "";
  const cap = `▲ ${[m.zone, m.sub].filter(Boolean).join("")}${wx}，${t.name}的身影被拍下。（本報記者攝）`;
  x.textAlign = "left"; x.fillStyle = "#444"; fitFont(x, cap, 400, 22 * u, SERIF, W); x.fillText(cap, side, head + H0 + foot * 0.45);
  return cv;
}

// 快報 · 號外: a red 號外 burst in the corner, the headline on a yellow band across the foot.
function drawExtra(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const t = frameText(sh, who), h = headline(sh, t.name), cx = 130 * u, cy = 130 * u, r = 96 * u;
  x.fillStyle = "#d50000"; x.beginPath();
  for (let i = 0; i < 32; i++) { const a = i / 32 * Math.PI * 2, rr = i % 2 ? r * 0.8 : r; x.lineTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr); }
  x.closePath(); x.fill();
  x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `900 ${50 * u}px ${KAI}`;
  x.fillText("號", cx, cy - 26 * u); x.fillText("外", cx, cy + 28 * u);
  const bh = 100 * u, by = H0 - bh - 40 * u;
  x.save(); x.translate(0, by + bh / 2); x.rotate(-0.025);
  x.fillStyle = "#111"; x.fillRect(-10 * u, -bh / 2 - 6 * u, W + 20 * u, bh + 12 * u);
  x.fillStyle = "#ffd600"; x.fillRect(-10 * u, -bh / 2, W + 20 * u, bh);
  x.fillStyle = "#111"; fitFont(x, h + "！", 900, 52 * u, FONT, W - 100 * u); x.fillText(h + "！", W / 2, 2 * u);
  x.restore();
  return cv;
}

// 八點檔 · 回憶殺: faded to sepia, the edges washed white, 回憶 in the corner and the line said softly.
function drawFlashback(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.filter = "sepia(.8) brightness(1.2) contrast(.9)"; x.drawImage(img, 0, 0, W, H0); x.filter = "none";
  const g = x.createRadialGradient(W / 2, H0 / 2, Math.min(W, H0) * 0.35, W / 2, H0 / 2, Math.hypot(W, H0) / 2);
  g.addColorStop(0, "rgba(255,248,235,0)"); g.addColorStop(1, "rgba(255,248,235,.85)"); x.fillStyle = g; x.fillRect(0, 0, W, H0);
  const t = frameText(sh, who), [, line] = dramaLines(sh, t.name), m = moment(sh);
  x.fillStyle = "#5b4630"; x.textAlign = "left"; x.textBaseline = "middle"; x.font = `italic 600 ${30 * u}px ${SERIF}`;
  x.fillText("— 回憶 —", 50 * u, 60 * u);
  x.font = `400 ${22 * u}px ${SERIF}`; x.fillText(`那一年，${m.zone || m.place}。`, 50 * u, 100 * u);
  const say = `「${line}」`;
  x.textAlign = "center"; x.shadowColor = "rgba(0,0,0,.6)"; x.shadowBlur = 8 * u; x.fillStyle = "#fffaf0";
  fitFont(x, say, 500, 40 * u, SERIF, W - 160 * u); x.font = x.font.replace("500", "italic 500"); x.fillText(say, W / 2, H0 - 70 * u);
  x.shadowBlur = 0;
  return cv;
}

// 碎念 · 聊天: a chat: the picture sent as a message, a friend asking, the answer in a green bubble.
function drawChat(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 30 * u, head = 90 * u, foot = 260 * u;
  const [cv, x] = canvas(W + o * 2, H0 + head + foot + o);
  x.fillStyle = "#b8cde0"; x.fillRect(0, 0, cv.width, cv.height);
  x.fillStyle = "#2d3a4a"; x.fillRect(0, 0, cv.width, head);
  const t = frameText(sh, who), seed = seedOf(sh);
  x.fillStyle = "#fff"; x.textBaseline = "middle"; x.textAlign = "left"; x.font = `400 ${44 * u}px ${FONT}`; x.fillText("‹", o, head / 2);
  x.font = `700 ${28 * u}px ${FONT}`; x.fillText(t.name, o + 50 * u, head / 2 - 2 * u);
  x.save(); x.beginPath(); x.roundRect(o, head + o, W, H0, 24 * u); x.clip(); x.drawImage(img, o, head + o, W, H0); x.restore();
  const base = head + o + H0, ask = pick(["你在哪？", "現在在幹嘛", "還在線上喔？", "今天打到哪了"], seed, 3), say = chillLine(sh);
  const bubble = (text, right, y, fill, ink) => {
    x.font = `400 ${26 * u}px ${FONT}`;
    const w = Math.min(x.measureText(text).width + 44 * u, W * 0.8), h = 62 * u, bx = right ? o + W - w : o;
    x.fillStyle = fill; x.beginPath(); x.roundRect(bx, y, w, h, 28 * u); x.fill();
    x.fillStyle = ink; x.textAlign = "left"; fitFont(x, text, 400, 26 * u, FONT, w - 44 * u); x.fillText(text, bx + 22 * u, y + h / 2);
    return [bx, w, h];
  };
  bubble(ask, false, base + 36 * u, "#fff", "#222");
  const [bx, , bh] = bubble(say, true, base + 124 * u, "#8de07a", "#14240f");
  const d = new Date(sh.taken_at), pad = v => String(v).padStart(2, "0");
  x.fillStyle = "#4f6276"; x.font = `400 ${17 * u}px ${FONT}`; x.textAlign = "right";
  x.fillText(`已讀　${pad(d.getHours())}:${pad(d.getMinutes())}`, bx - 12 * u, base + 124 * u + bh - 12 * u);
  return cv;
}

// 厭世 · 出勤卡: the colour drained, a time card clipped on the side with a red stamp across it.
function drawTimecard(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.filter = "saturate(.5) contrast(.95)"; x.drawImage(img, 0, 0, W, H0); x.filter = "none";
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), c = sh.clean || {};
  const cw = Math.min(300 * u, W * 0.3), ch = Math.min(400 * u, H0 * 0.8), cx = 60 * u, cy = H0 - ch - 50 * u;
  x.save(); x.translate(cx + cw / 2, cy + ch / 2); x.rotate(-0.04);
  x.shadowColor = "rgba(0,0,0,.4)"; x.shadowBlur = 16 * u; x.shadowOffsetY = 5 * u;
  x.fillStyle = "#f3eedf"; x.fillRect(-cw / 2, -ch / 2, cw, ch); x.shadowColor = "transparent";
  x.fillStyle = "#2f2f2f"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `800 ${ch * 0.07}px ${FONT}`; x.fillText("出 勤 卡", 0, -ch / 2 + ch * 0.09);
  x.fillRect(-cw / 2 + 18 * u, -ch / 2 + ch * 0.16, cw - 36 * u, 2 * u);
  const rows = [["姓名", t.name], ["地點", m.place], ["上班", "09:00"], ["下班", c.game_time || "——"], ["加班", "∞"]];
  x.font = `500 ${ch * 0.05}px ${FONT}`;
  rows.forEach(([k, v], i) => {
    const ry = -ch / 2 + ch * (0.25 + i * 0.12);
    x.textAlign = "left"; x.fillStyle = "#777"; x.fillText(k, -cw / 2 + 22 * u, ry);
    x.textAlign = "right"; x.fillStyle = "#222"; fitFont(x, String(v), 600, ch * 0.05, FONT, cw * 0.62); x.fillText(String(v), cw / 2 - 22 * u, ry);
    x.font = `500 ${ch * 0.05}px ${FONT}`;
    x.fillStyle = "#ddd6c4"; x.fillRect(-cw / 2 + 18 * u, ry + ch * 0.05, cw - 36 * u, 1 * u);
  });
  const stamp = pick(["不想上班", "已讀不回", "人在心不在", "準時下班"], seed, 4);
  x.save(); x.translate(0, ch * 0.4); x.rotate(-0.2);
  x.strokeStyle = "rgba(200,30,30,.85)"; x.lineWidth = 4 * u; x.font = `900 ${ch * 0.075}px ${FONT}`;
  const sw = x.measureText(stamp).width + 30 * u; x.strokeRect(-sw / 2, -ch * 0.06, sw, ch * 0.12);
  x.fillStyle = "rgba(200,30,30,.85)"; x.textAlign = "center"; x.fillText(stamp, 0, 2 * u);
  x.restore(); x.restore();
  return cv;
}

// 吹牛 · MVP: the foot darkened, MVP in huge gold, the name and the deed under it, five stars.
function drawMvp(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const g = x.createLinearGradient(0, H0 * 0.45, 0, H0); g.addColorStop(0, "rgba(0,0,0,0)"); g.addColorStop(1, "rgba(0,0,0,.82)");
  x.fillStyle = g; x.fillRect(0, 0, W, H0);
  const t = frameText(sh, who), m = moment(sh), left = 60 * u;
  const gold = x.createLinearGradient(0, H0 - 330 * u, 0, H0 - 180 * u);
  gold.addColorStop(0, "#fff3b0"); gold.addColorStop(0.5, "#e2b23c"); gold.addColorStop(1, "#9c6b12");
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  x.font = `italic 900 ${190 * u}px ${FONT}`; x.shadowColor = "rgba(255,200,60,.7)"; x.shadowBlur = 30 * u;
  x.fillStyle = gold; x.fillText("MVP", left, H0 - 180 * u); x.shadowBlur = 0;
  x.fillStyle = "#ffd34d"; x.font = `400 ${36 * u}px ${FONT}`; x.fillText("★★★★★", left + 8 * u, H0 - 400 * u);
  x.fillStyle = "#fff"; x.font = `900 ${56 * u}px ${FONT}`; x.fillText(t.name, left + 8 * u, H0 - 110 * u);
  const line = bragLine(sh, t.name).replace(/，特頒此證。$/, "。");
  x.fillStyle = "rgba(255,255,255,.85)"; fitFont(x, line, 500, 26 * u, FONT, W - left * 2); x.fillText(line, left + 8 * u, H0 - 60 * u);
  x.textAlign = "right"; x.fillStyle = "rgba(255,255,255,.7)"; x.font = `700 ${22 * u}px ${FONT}`;
  x.fillText(`本場最佳　${m.zone || ""}　${ymd(sh, ".")}`, W - left, 70 * u);
  return cv;
}

// ---- 明信片, 任務 and 懸賞: the words
function postcardNote(sh) {
  const m = moment(sh), seed = seedOf(sh);
  const sky = { rain: "這裡在下雨", snow: "這裡下雪了", sand: "這裡風沙很大", night: "這裡的夜很安靜", day: "這裡天氣很好" }[skyOf(m)];
  const fest = SW.festivalOf(sh);
  return [fest && (seed >>> 7) % 2 ? `${fest.wish}！` : pick(["給你：", "嗨，", "見字如面，", "親愛的你："], seed), more("postcard", sh) || `我在${m.place}，${sky}。`,
    pick(["想起你也許會喜歡。", "下次一起來吧。", "我很好，別擔心。", "風景替我說了想說的話。"], seed, 1)];
}
function questText(sh) {
  const m = moment(sh), seed = seedOf(sh), at = m.place, zone = m.zone || at;
  const sky = { rain: "在雨裡多站一會兒", snow: "在雪地裡留下腳印", sand: "穿過一場風沙", night: "等到天黑", day: "曬一下太陽" }[skyOf(m)];
  const said = more("quest", sh);
  if (said && said.title) return { ...said, reward: `${10 + seed % 90} 金　·　一張好看的截圖` };
  return { title: pick([`${zone}的風景`, `${at}的一刻`, `走訪${at}`, `${zone}觀光指南`], seed),
    goals: [`抵達${at}`, sky, "拍下這一刻"], reward: `${10 + seed % 90} 金　·　一張好看的截圖` };
}
function achievement(sh) {
  const m = moment(sh), seed = seedOf(sh), at = m.place, zone = m.zone || at;
  const own = { rain: ["雨中漫步", `在下雨的${at}拍下一張截圖。`], snow: ["雪地留影", `在下雪的${at}拍下一張截圖。`],
    sand: ["沙中望遠", `在風沙裡的${at}拍下一張截圖。`], night: ["夜貓子", `深夜還在${at}閒晃。`], day: [`${at}觀光客`, `在${at}停下來看風景。`] }[skyOf(m)];
  return more("achievement", sh) || pick([own, [`${zone}攝影師`, `在${zone}拍下一張截圖。`], ["說走就走", `一時興起跑到了${at}。`], own], seed);
}
function wantedText(sh) {
  const m = moment(sh), seed = seedOf(sh), at = m.place, zone = m.zone || at;
  const e = SW.eventOf(sh), lv = e && e.type === "level" ? e.level : null;
  return { bounty: ((lv || 5 + seed % 95) * 1000).toLocaleString("en-US"),
    crime: more("wanted", sh) || pick([`在${at}長時間站著發呆`, `擅自欣賞${zone}的風景`, `在${at}拍照不打招呼`, `讓${zone}的怪物排隊等候`,
      `把${at}的天空看得太久`, `在${at}走路太帥`], seed, 1) };
}

// 明信片: the picture on a card, the back of it under: a note, an address, a stamp and a postmark.
function drawPostcard(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 40 * u, foot = 300 * u;
  const [cv, x] = canvas(W + o * 2, H0 + o * 2 + foot);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), top = o * 2 + H0, mid = o + W * 0.58, ink = "#2b3a55";
  paper(x, cv, "#f6f0e2", seed, u);
  x.drawImage(img, o, o, W, H0);
  x.strokeStyle = "#cdbf9f"; x.lineWidth = 2 * u; x.beginPath(); x.moveTo(mid, top + 16 * u); x.lineTo(mid, cv.height - o); x.stroke();
  x.fillStyle = ink; x.textAlign = "left"; x.textBaseline = "alphabetic";
  postcardNote(sh).forEach((l, i) => { fitFont(x, l, 400, 34 * u, KAI, mid - o - 50 * u); x.fillText(l, o + 20 * u, top + 60 * u + i * 58 * u); });
  x.font = `400 ${26 * u}px ${KAI}`; x.textAlign = "right"; x.fillText(`— ${t.name}`, mid - 30 * u, top + foot - 46 * u);
  const ax = mid + 40 * u, aend = o + W - 10 * u;
  x.strokeStyle = "#bfb39a"; x.lineWidth = 1.5 * u;
  [top + 190 * u, top + 248 * u].forEach(y => { x.beginPath(); x.moveTo(ax, y); x.lineTo(aend, y); x.stroke(); });
  x.textAlign = "left"; x.fillStyle = ink;
  const to = pick(["寄給：未來的自己", "寄給：一起冒險的你", "寄給：還沒來過這裡的人"], seed, 2);
  fitFont(x, to, 400, 28 * u, KAI, aend - ax); x.fillText(to, ax + 6 * u, top + 182 * u);
  x.font = `400 ${28 * u}px ${KAI}`; x.fillText(m.zone || "艾澤拉斯", ax + 6 * u, top + 240 * u);
  const sw = 104 * u, shh = 128 * u, sx = o + W - sw - 6 * u, sy = top + 6 * u;          // the stamp, its edge perforated
  x.fillStyle = "#fff"; x.fillRect(sx, sy, sw, shh);
  x.fillStyle = "#f6f0e2";
  for (let i = 0; i <= 8; i++) { for (const [px, py] of [[sx + sw * i / 8, sy], [sx + sw * i / 8, sy + shh], [sx, sy + shh * i / 8], [sx + sw, sy + shh * i / 8]]) {
    x.beginPath(); x.arc(px, py, 5 * u, 0, Math.PI * 2); x.fill(); } }
  const sg = x.createLinearGradient(0, sy, 0, sy + shh); sg.addColorStop(0, t.color); sg.addColorStop(1, "#2a2f3a");
  x.fillStyle = sg; x.fillRect(sx + 12 * u, sy + 12 * u, sw - 24 * u, shh - 24 * u);
  x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `700 ${48 * u}px ${SERIF}`; x.fillText(t.mark, sx + sw / 2, sy + shh / 2 - 6 * u);
  x.font = `700 ${16 * u}px ${FONT}`; x.fillText(`${(1 + seed % 9) * 5}`, sx + sw / 2, sy + shh - 26 * u);
  const px = sx - 10 * u, py = sy + 78 * u, r = 56 * u;                                      // the postmark over its corner
  x.strokeStyle = "rgba(40,40,60,.6)"; x.fillStyle = "rgba(40,40,60,.6)"; x.lineWidth = 3 * u;
  x.beginPath(); x.arc(px, py, r, 0, Math.PI * 2); x.stroke();
  x.lineWidth = 1.5 * u; x.beginPath(); x.arc(px, py, r - 8 * u, 0, Math.PI * 2); x.stroke();
  x.font = `700 ${15 * u}px ${FONT}`; x.fillText(ymd(sh, "."), px, py);
  fitFont(x, m.zone || "艾澤拉斯", 700, 15 * u, FONT, r * 1.3); x.fillText(m.zone || "艾澤拉斯", px, py - 22 * u);
  x.font = `700 ${15 * u}px ${FONT}`; x.fillText(m.tod, px, py + 22 * u);
  x.lineWidth = 3 * u;
  for (let i = 0; i < 4; i++) {
    x.beginPath();
    for (let k = 0; k <= 40; k++) { const wx = px - r - 190 * u + k * 4.5 * u, wy = py - 30 * u + i * 20 * u + Math.sin(k / 3) * 5 * u; k ? x.lineTo(wx, wy) : x.moveTo(wx, wy); }
    x.stroke();
  }
  return cv;
}

// 明信片 · 車票: the picture on a ticket, torn along a dotted line, from here to somewhere, a seat and a bar code.
function drawTicket(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 34 * u, foot = 270 * u;
  const [cv, x] = canvas(W + o * 2, H0 + foot + o * 2);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), ink = "#3b2f22", red = "#b23a2e";
  x.fillStyle = "#2a2d33"; x.fillRect(0, 0, cv.width, cv.height);
  x.save(); x.beginPath(); x.roundRect(o, o, W, H0 + foot, 18 * u); x.clip();
  x.fillStyle = "#f1e6c8"; x.fillRect(o, o, W, H0 + foot);
  x.drawImage(img, o, o, W, H0);
  x.fillStyle = red; x.fillRect(o, o + H0, W, 12 * u);
  x.restore();
  const top = o + H0 + 12 * u, stub = o + W * 0.78;
  x.fillStyle = "#2a2d33";
  for (const cx of [o, o + W]) { x.beginPath(); x.arc(cx, top + foot / 2, 22 * u, 0, Math.PI * 2); x.fill(); }
  x.strokeStyle = "#a8997a"; x.lineWidth = 2 * u; x.setLineDash([8 * u, 8 * u]);
  x.beginPath(); x.moveTo(stub, top + 20 * u); x.lineTo(stub, o + H0 + foot - 20 * u); x.stroke(); x.setLineDash([]);
  const L = o + 50 * u;
  x.fillStyle = red; x.textAlign = "left"; x.textBaseline = "alphabetic"; x.font = `800 ${22 * u}px ${FONT}`;
  x.fillText(pick(["冒險號　單程", "觀光號　單程", "夜行號　單程", "冒險號　來回"], seed, 2), L, top + 46 * u);
  const from = m.place, dest = pick(["下一站", "遠方", "回家", "任何地方"], seed, 3), room = (stub - L - 120 * u) / 2;
  x.fillStyle = ink; x.textBaseline = "middle";
  fitFont(x, from, 900, 64 * u, SERIF, room); x.fillText(from, L, top + 108 * u);
  const fw = x.measureText(from).width;
  x.font = `700 ${44 * u}px ${FONT}`; x.fillText("→", L + fw + 24 * u, top + 108 * u);
  fitFont(x, dest, 900, 64 * u, SERIF, room); x.fillText(dest, L + fw + 90 * u, top + 108 * u);
  const fields = [["日期", ymd(sh, ".")], ["車次", String(100 + seed % 900)], ["車廂", `${1 + seed % 12}`], ["座位", `${1 + (seed >>> 4) % 20}${"ABCD"[seed % 4]}`],
    ["票價", `${5 + seed % 60} 金`]];
  const fx = (stub - L - 30 * u) / fields.length;
  fields.forEach(([k, v], i) => {
    x.fillStyle = "#8a7b5e"; x.font = `500 ${18 * u}px ${FONT}`; x.fillText(k, L + i * fx, top + 172 * u);
    x.fillStyle = ink; fitFont(x, v, 700, 28 * u, FONT, fx - 12 * u); x.fillText(v, L + i * fx, top + 210 * u);
  });
  const bx = stub + 34 * u, bw = o + W - 40 * u - bx;                                         // the stub: a bar code and who
  x.fillStyle = ink; x.font = `700 ${22 * u}px ${FONT}`; fitFont(x, t.name, 700, 24 * u, FONT, bw); x.fillText(t.name, bx, top + 46 * u);
  let at = bx;
  for (let i = 0; at < bx + bw; i++) {
    const w = (1 + (((seed >>> (i % 24)) ^ i * 7) >>> 0) % 3) * 3 * u;
    if (i % 2 === 0) x.fillRect(at, top + 80 * u, w, 120 * u);
    at += w;
  }
  x.font = `500 ${16 * u}px ${FONT}`; x.fillText(String(seed).padStart(10, "0"), bx, top + 222 * u);
  return cv;
}

// 任務: the picture over parchment, written up as a finished quest: what was asked, all ticked, and the reward.
function drawQuest(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 44 * u, foot = 330 * u;
  const [cv, x] = canvas(W + o * 2, H0 + o * 2 + foot);
  const t = frameText(sh, who), seed = seedOf(sh), q = questText(sh), brown = "#5a3a16", gold = "#a87a24";
  paper(x, cv, "#eadbb4", seed, u);
  const vg = x.createRadialGradient(cv.width / 2, cv.height / 2, cv.height * 0.3, cv.width / 2, cv.height / 2, cv.width * 0.75);
  vg.addColorStop(0, "rgba(120,80,30,0)"); vg.addColorStop(1, "rgba(120,80,30,.35)"); x.fillStyle = vg; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, o, o, W, H0);
  x.strokeStyle = brown; x.lineWidth = 4 * u; x.strokeRect(o - 6 * u, o - 6 * u, W + 12 * u, H0 + 12 * u);
  x.strokeStyle = gold; x.lineWidth = 1.5 * u; x.strokeRect(o - 14 * u, o - 14 * u, W + 28 * u, H0 + 28 * u);
  const top = o * 2 + H0, L = o + 10 * u, right = o + W * 0.62;
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  x.fillStyle = gold; x.font = `800 ${24 * u}px ${FONT}`; x.fillText("✦ 任務完成", L, top + 40 * u);
  x.fillStyle = brown; fitFont(x, q.title, 900, 50 * u, SERIF, right - L - 30 * u); x.fillText(q.title, L, top + 104 * u);
  x.font = `500 ${27 * u}px ${SERIF}`;
  q.goals.forEach((g, i) => {
    const y = top + 160 * u + i * 50 * u;
    x.strokeStyle = brown; x.lineWidth = 2.5 * u; x.strokeRect(L, y - 24 * u, 26 * u, 26 * u);
    x.strokeStyle = "#2f7a2a"; x.lineWidth = 5 * u; x.beginPath(); x.moveTo(L + 4 * u, y - 12 * u); x.lineTo(L + 12 * u, y - 2 * u); x.lineTo(L + 30 * u, y - 30 * u); x.stroke();
    x.fillStyle = brown; x.fillText(`${g}　1/1`, L + 46 * u, y);
  });
  x.strokeStyle = "rgba(90,58,22,.35)"; x.lineWidth = 2 * u; x.beginPath(); x.moveTo(right, top + 20 * u); x.lineTo(right, top + foot - 30 * u); x.stroke();
  const R = right + 40 * u, rw = o + W - R;
  x.fillStyle = gold; x.font = `800 ${24 * u}px ${FONT}`; x.fillText("獎勵", R, top + 40 * u);
  const cy = top + 112 * u, cr = 34 * u;
  const cg = x.createRadialGradient(R + cr * 0.7, cy - cr * 0.3, 2 * u, R + cr, cy, cr); cg.addColorStop(0, "#fff1a8"); cg.addColorStop(1, "#c08a1c");
  x.fillStyle = cg; x.beginPath(); x.arc(R + cr, cy, cr, 0, Math.PI * 2); x.fill();
  x.strokeStyle = "#8a5f10"; x.lineWidth = 2 * u; x.stroke();
  x.fillStyle = brown; fitFont(x, q.reward, 600, 26 * u, SERIF, rw - cr * 2 - 24 * u); x.fillText(q.reward, R + cr * 2 + 18 * u, cy + 9 * u);
  x.font = `500 ${22 * u}px ${SERIF}`; x.fillStyle = "#7a5a30";
  fitFont(x, `完成者　${t.name}`, 500, 24 * u, SERIF, rw); x.fillText(`完成者　${t.name}`, R, top + 200 * u);
  x.font = `500 ${22 * u}px ${SERIF}`; x.fillText(ymd(sh, " . "), R, top + 244 * u);
  return cv;
}

// 任務 · 成就解鎖: the picture as it is, an achievement popping up over the foot of it.
function drawAchievement(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const t = frameText(sh, who), seed = seedOf(sh), [title, desc] = achievement(sh);
  const bw = Math.min(700 * u, W * 0.9), bh = 132 * u, bx = (W - bw) / 2, by = H0 - bh - 56 * u;
  x.shadowColor = "rgba(0,0,0,.6)"; x.shadowBlur = 24 * u;
  const bg = x.createLinearGradient(0, by, 0, by + bh); bg.addColorStop(0, "rgba(38,30,18,.94)"); bg.addColorStop(1, "rgba(14,11,7,.94)");
  x.fillStyle = bg; x.beginPath(); x.roundRect(bx, by, bw, bh, 18 * u); x.fill(); x.shadowColor = "transparent";
  const gold = x.createLinearGradient(bx, 0, bx + bw, 0); gold.addColorStop(0, "#8a6414"); gold.addColorStop(0.5, "#f0cf6a"); gold.addColorStop(1, "#8a6414");
  x.strokeStyle = gold; x.lineWidth = 3 * u; x.stroke();
  const is = 96 * u, ix = bx + 18 * u, iy = by + (bh - is) / 2;                               // the icon: the class colour and its mark
  const ig = x.createLinearGradient(0, iy, 0, iy + is); ig.addColorStop(0, t.color); ig.addColorStop(1, "#1d1a14");
  x.fillStyle = ig; x.beginPath(); x.roundRect(ix, iy, is, is, 12 * u); x.fill();
  x.strokeStyle = "#d9b44a"; x.lineWidth = 3 * u; x.stroke();
  x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `800 ${50 * u}px ${SERIF}`; x.fillText(t.mark, ix + is / 2, iy + is / 2 + 2 * u);
  const sx = bx + bw - 64 * u, sy = by + bh / 2, ss = 40 * u, pts = pick([5, 10, 10, 15, 25], seed, 2);  // the points, on a shield
  x.fillStyle = "#3b2f1a"; x.beginPath(); x.moveTo(sx - ss * 0.8, sy - ss); x.lineTo(sx + ss * 0.8, sy - ss); x.lineTo(sx + ss * 0.8, sy);
  x.quadraticCurveTo(sx + ss * 0.7, sy + ss * 0.7, sx, sy + ss * 1.05); x.quadraticCurveTo(sx - ss * 0.7, sy + ss * 0.7, sx - ss * 0.8, sy); x.closePath(); x.fill();
  x.strokeStyle = "#d9b44a"; x.lineWidth = 2.5 * u; x.stroke();
  x.fillStyle = "#f6e7b0"; x.font = `800 ${30 * u}px ${FONT}`; x.fillText(String(pts), sx, sy - 2 * u);
  const tx = ix + is + 26 * u, room = sx - ss - tx - 16 * u;
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  x.fillStyle = "#e9c25a"; x.font = `700 ${21 * u}px ${FONT}`; x.fillText("成就解鎖", tx, by + 38 * u);
  x.fillStyle = "#fff"; fitFont(x, title, 800, 38 * u, FONT, room); x.fillText(title, tx, by + 82 * u);
  x.fillStyle = "rgba(255,255,255,.72)"; fitFont(x, desc, 400, 21 * u, FONT, room); x.fillText(desc, tx, by + 114 * u);
  return cv;
}

// 懸賞: a wanted poster: old paper burnt at the edges, the picture gone brown, a bounty and what was done.
function drawWanted(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 80 * u, top = 250 * u, foot = 320 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  const t = frameText(sh, who), seed = seedOf(sh), w = wantedText(sh), ink = "#3a2410", cx = cv.width / 2;
  paper(x, cv, "#e6cf9c", seed, u);
  const vg = x.createRadialGradient(cx, cv.height / 2, cv.height * 0.25, cx, cv.height / 2, Math.hypot(cx, cv.height / 2));
  vg.addColorStop(0, "rgba(110,60,15,0)"); vg.addColorStop(0.8, "rgba(110,60,15,.25)"); vg.addColorStop(1, "rgba(70,35,8,.7)");
  x.fillStyle = vg; x.fillRect(0, 0, cv.width, cv.height);
  x.textAlign = "center"; x.textBaseline = "middle"; x.fillStyle = ink;
  x.font = `900 ${130 * u}px ${SERIF}`; x.fillText("WANTED", cx, top * 0.42);
  x.fillRect(side, top * 0.74, W, 3 * u); x.fillRect(side, top * 0.74 + 8 * u, W, 1.5 * u);
  x.font = `800 ${34 * u}px ${SERIF}`; x.fillText("懸　賞　通　緝", cx, top * 0.88);
  x.filter = "sepia(.7) contrast(1.08) brightness(.95)"; x.drawImage(img, side, top, W, H0); x.filter = "none";
  x.strokeStyle = ink; x.lineWidth = 6 * u; x.strokeRect(side, top, W, H0);
  const base = top + H0;
  fitFont(x, t.name, 900, 76 * u, SERIF, W - 40 * u); x.fillText(t.name, cx, base + 72 * u);
  x.fillStyle = "#7a1d10"; x.font = `900 ${58 * u}px ${SERIF}`; x.fillText(`賞金　${w.bounty} 金`, cx, base + 158 * u);
  x.fillStyle = ink; const crime = `罪名：${w.crime}`;
  fitFont(x, crime, 600, 30 * u, SERIF, W - 40 * u); x.fillText(crime, cx, base + 228 * u);
  x.fillStyle = "#6b4a24"; x.font = `500 ${20 * u}px ${SERIF}`; x.fillText(`活捉優先　·　見者請報冒險公會　·　${ymd(sh, ".")}`, cx, base + 276 * u);
  for (const [px, py] of [[side / 2, side / 2], [cv.width - side / 2, side / 2], [side / 2, cv.height - side / 2], [cv.width - side / 2, cv.height - side / 2]]) {
    const ng = x.createRadialGradient(px - 3 * u, py - 3 * u, 1 * u, px, py, 11 * u); ng.addColorStop(0, "#d8d8d8"); ng.addColorStop(1, "#4a4a4a");
    x.fillStyle = ng; x.beginPath(); x.arc(px, py, 11 * u, 0, Math.PI * 2); x.fill();
  }
  return cv;
}

// 懸賞 · 尋人啟事: a flyer on a wall: 尋人啟事 in red, the picture, where they were last seen, and tabs to
// tear off along the foot, one already gone.
function drawMissing(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, mg = 30 * u, side = 60 * u, top = 190 * u, info = 290 * u, tabs = 190 * u;
  const pw = W + side * 2, ph = top + H0 + info;
  const [cv, x] = canvas(pw + mg * 2, ph + tabs + mg * 2);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), cx = cv.width / 2;
  x.fillStyle = "#7d848c"; x.fillRect(0, 0, cv.width, cv.height);
  x.shadowColor = "rgba(0,0,0,.35)"; x.shadowBlur = 14 * u; x.shadowOffsetY = 4 * u;
  x.fillStyle = "#fbfaf6"; x.fillRect(mg, mg, pw, ph);
  const n = 8, tw = pw / n, gone = 2 + seed % 5;
  for (let i = 0; i < n; i++) if (i !== gone) x.fillRect(mg + i * tw, mg + ph - 1, tw, tabs);
  x.shadowColor = "transparent";
  x.textAlign = "center"; x.textBaseline = "middle"; x.fillStyle = "#c62828"; x.font = `900 ${104 * u}px ${FONT}`; x.fillText("尋 人 啟 事", cx, mg + top * 0.5);
  x.drawImage(img, mg + side, mg + top, W, H0);
  x.strokeStyle = "#222"; x.lineWidth = 2 * u; x.strokeRect(mg + side, mg + top, W, H0);
  const sky = { rain: "，當時在下雨", snow: "，當時在下雪", sand: "，當時風沙很大", night: "，深夜", day: "" }[skyOf(m)];
  const lines = [`姓名：${t.name}${[t.sub, t.level].filter(Boolean).length ? "　（" + [t.sub, t.level].filter(Boolean).join(" ") + "）" : ""}`,
    `最後出現：${ymd(sh, ".")}　${m.place}${sky}`,
    pick(["他說只是去看一下風景。", "看到請告訴他：該回家吃飯了。", "如有消息請通知公會，必有薄酬。", "他走的時候，背包還是滿的。"], seed, 1)];
  x.textAlign = "left"; x.fillStyle = "#222";
  lines.forEach((l, i) => { fitFont(x, l, i === 2 ? 700 : 500, 32 * u, FONT, W); x.fillText(l, mg + side, mg + top + H0 + 62 * u + i * 66 * u); });
  x.strokeStyle = "#aaa"; x.lineWidth = 1.5 * u; x.setLineDash([6 * u, 6 * u]);
  x.beginPath(); x.moveTo(mg, mg + ph); x.lineTo(mg + pw, mg + ph); x.stroke();
  for (let i = 1; i < n; i++) { x.beginPath(); x.moveTo(mg + i * tw, mg + ph); x.lineTo(mg + i * tw, mg + ph + tabs); x.stroke(); }
  x.setLineDash([]);
  const tel = `冒險公會 ${String(1000 + seed % 9000)}`;
  x.fillStyle = "#333"; x.textAlign = "center";
  for (let i = 0; i < n; i++) {
    if (i === gone) continue;
    x.save(); x.translate(mg + i * tw + tw / 2, mg + ph + tabs / 2); x.rotate(Math.PI / 2);
    fitFont(x, tel, 600, 22 * u, FONT, tabs - 24 * u); x.fillText(tel, 0, 0); x.restore();
  }
  return cv;
}

// ---- 漫畫, 雜誌 and 像素: the words
function mangaText(sh, name) {
  const m = moment(sh), seed = seedOf(sh), sky = skyOf(m), at = m.place, said = more("manga", sh, name) || {};
  const own = mangaOwn(sh, name, m, seed, sky, at);
  return { say: said.say || own.say, sfx: said.sfx || own.sfx, narrate: [own.narrate[0], said.end || own.narrate[1]] };
}
function mangaOwn(sh, name, m, seed, sky, at) {
  return { say: pick([`這裡就是……${at}嗎？`, "終於……到了！", "等等，剛剛那是什麼聲音？", `${name}，別回頭！`, "不會吧……又迷路了？"], seed),
    sfx: { rain: "嘩啦", snow: "簌簌", sand: "呼——", night: "唰——", day: "鏘！" }[sky],
    narrate: [pick([`與此同時——${m.zone || at}。`, `${m.tod === "夜" ? "深夜" : "這天"}，${at}。`, `${at}，風很安靜。`], seed, 1),
      pick([`${name}並不知道，這只是故事的開始。`, "有人正在遠處看著這一切。", `${name}還不知道，背包已經滿了。`, "誰也沒想到，接下來會發生那件事。"], seed, 2)] };
}
function magazineText(sh, name, cls) {
  const m = moment(sh), seed = seedOf(sh), zone = m.zone || m.place;
  return [`專訪｜${name}：「${more("magazine", sh, name) || pick(["我只是路過。", "風景會自己說話。", "下一站還沒想好。", "背包永遠不夠大。"], seed)}」`,
    `${zone}必去的 ${3 + seed % 5} 個角落`, `${cls || "冒險者"}的${pick(["本季穿搭", "旅行裝備", "一日行程"], seed, 1)}特輯`];
}
function travelTip(sh) {
  const said = more("travel", sh);
  if (said) return said;
  const m = moment(sh), seed = seedOf(sh);
  return { rain: ["記得帶傘，雨天的這裡更好看。", "雨停之後，空氣特別乾淨。"], snow: ["多穿一件，手會凍僵。", "雪地很滑，慢慢走。"],
    sand: ["戴上面罩，沙子無孔不入。", "風沙大的時候，先找地方躲。"], night: ["晚上很安靜，適合發呆。", "天黑後怪會變多，結伴同行。"],
    day: ["白天光線好，適合拍照。", "走累了就找塊石頭坐一下。"] }[skyOf(m)][seed % 2];
}
function rpgLine(sh) {
  const said = more("rpg", sh);
  if (said) return said;
  const m = moment(sh), seed = seedOf(sh), at = m.place;
  return pick([`這裡是${at}。……好像什麼事都沒發生。`, `${at}的風吹過來了。你感到很平靜。`, `你在${at}四處張望。沒有找到寶箱。`,
    `${at}${m.weather === "rain" ? "下著雨" : m.night ? "夜深了" : "陽光正好"}。HP 和 MP 都回滿了！`], seed);
}

// a picture drawn chunky, as an old game draws one
function pixelate(x, img, W, H0, k) {
  const [s, sx] = canvas(Math.max(1, W / k), Math.max(1, H0 / k));
  sx.drawImage(img, 0, 0, s.width, s.height);
  x.imageSmoothingEnabled = false; x.drawImage(s, 0, 0, W, H0); x.imageSmoothingEnabled = true;
}

// 漫畫: a manga panel: the picture in black and white, a white gutter, a word bubble and a sound written big.
function drawManga(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 36 * u;
  const [cv, x] = canvas(W + o * 2, H0 + o * 2);
  const t = frameText(sh, who), seed = seedOf(sh), mt = mangaText(sh, t.name);
  x.fillStyle = "#fff"; x.fillRect(0, 0, cv.width, cv.height);
  x.filter = "grayscale(1) contrast(1.25)"; x.drawImage(img, o, o, W, H0); x.filter = "none";
  x.save(); x.beginPath(); x.rect(o, o, W, H0); x.clip();
  x.fillStyle = "rgba(0,0,0,.55)";                                                   // a screen of dots in a corner
  for (let r = 0; r < 18; r++) for (let c = 0; c < 18; c++) {
    const d = (18 - Math.hypot(r, c)) / 18; if (d <= 0) continue;
    x.beginPath(); x.arc(o + W - c * 16 * u, o + H0 - r * 16 * u, d * 6 * u, 0, Math.PI * 2); x.fill();
  }
  x.restore();
  x.strokeStyle = "#000"; x.lineWidth = 8 * u; x.strokeRect(o, o, W, H0);
  x.font = `800 ${34 * u}px ${FONT}`;
  const bw = Math.min(x.measureText(mt.say).width + 110 * u, W * 0.55), bh = 150 * u, bx = o + 60 * u + bw / 2, by = o + 50 * u + bh / 2;
  x.fillStyle = "#fff"; x.strokeStyle = "#000"; x.lineWidth = 4 * u;
  x.beginPath(); x.moveTo(bx - 20 * u, by + bh * 0.4); x.lineTo(bx + 30 * u, by + bh * 0.95); x.lineTo(bx + 40 * u, by + bh * 0.38); x.closePath(); x.fill(); x.stroke();
  x.beginPath(); x.ellipse(bx, by, bw / 2, bh / 2, 0, 0, Math.PI * 2); x.fill(); x.stroke();
  x.fillStyle = "#fff"; x.beginPath(); x.ellipse(bx, by, bw / 2 - 2 * u, bh / 2 - 2 * u, 0, 0, Math.PI * 2); x.fill();
  x.fillStyle = "#000"; x.textAlign = "center"; x.textBaseline = "middle";
  fitFont(x, mt.say, 800, 34 * u, FONT, bw - 90 * u); x.fillText(mt.say, bx, by);
  x.save(); x.translate(o + W - 200 * u, o + H0 * 0.42); x.rotate(-0.18);
  x.font = `900 ${130 * u}px ${FONT}`; x.lineJoin = "round";
  x.strokeStyle = "#000"; x.lineWidth = 18 * u; x.strokeText(mt.sfx, 0, 0);
  x.fillStyle = "#fff"; x.fillText(mt.sfx, 0, 0);
  x.restore();
  return cv;
}

// 漫畫 · 旁白格: the picture in colour, yellow narration boxes at two corners, as a comic tells a story.
function drawNarration(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 30 * u;
  const [cv, x] = canvas(W + o * 2, H0 + o * 2);
  const t = frameText(sh, who), [a, b] = mangaText(sh, t.name).narrate;
  x.fillStyle = "#fff"; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, o, o, W, H0);
  x.strokeStyle = "#111"; x.lineWidth = 7 * u; x.strokeRect(o, o, W, H0);
  const box = (text, left, top) => {
    x.font = `italic 700 ${30 * u}px ${FONT}`;
    const w = Math.min(x.measureText(text).width + 50 * u, W * 0.7), h = 64 * u, bx = left ? o + 30 * u : o + W - 30 * u - w, by = top ? o + 30 * u : o + H0 - 30 * u - h;
    x.shadowColor = "rgba(0,0,0,.6)"; x.shadowOffsetX = 6 * u; x.shadowOffsetY = 6 * u;
    x.fillStyle = "#ffe14d"; x.fillRect(bx, by, w, h); x.shadowColor = "transparent";
    x.strokeStyle = "#111"; x.lineWidth = 4 * u; x.strokeRect(bx, by, w, h);
    x.fillStyle = "#111"; x.textAlign = "left"; x.textBaseline = "middle";
    fitFont(x, text, "italic 700", 30 * u, FONT, w - 50 * u); x.fillText(text, bx + 25 * u, by + h / 2 + u);
  };
  box(a, true, true); box(b, false, false);
  return cv;
}

// 雜誌: a magazine cover: the masthead over the sky, the lines down the left, the issue and a bar code.
function drawMagazine(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const g = x.createLinearGradient(0, 0, 0, H0);
  g.addColorStop(0, "rgba(0,0,0,.5)"); g.addColorStop(0.3, "rgba(0,0,0,0)"); g.addColorStop(0.65, "rgba(0,0,0,0)"); g.addColorStop(1, "rgba(0,0,0,.6)");
  x.fillStyle = g; x.fillRect(0, 0, W, H0);
  const t = frameText(sh, who), seed = seedOf(sh), d = new Date(sh.taken_at), L = 50 * u;
  const cls = t.sub.split(" ").pop();
  x.textAlign = "left"; x.textBaseline = "alphabetic"; x.fillStyle = "#fff";
  x.font = `900 ${150 * u}px ${SERIF}`; x.shadowColor = "rgba(0,0,0,.35)"; x.shadowBlur = 12 * u;
  x.fillText("冒險生活", L, 175 * u); x.shadowBlur = 0;
  x.fillStyle = "#ff4d5e"; x.font = `800 ${24 * u}px ${FONT}`; x.fillText("A D V E N T U R E   L I F E", L + 6 * u, 218 * u);
  x.textAlign = "right"; x.fillStyle = "#fff"; x.font = `700 ${22 * u}px ${FONT}`;
  x.fillText(`${d.getFullYear()} · ${["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"][d.getMonth()]}`, W - L, 70 * u);
  x.fillText(`VOL. ${100 + seed % 400}`, W - L, 100 * u);
  const lines = magazineText(sh, t.name, cls);
  x.textAlign = "left";
  lines.forEach((l, i) => {
    const y = H0 - 250 * u + i * 70 * u;
    x.fillStyle = i === 0 ? "#ffd84d" : "#fff"; fitFont(x, l, i === 0 ? 900 : 700, (i === 0 ? 40 : 30) * u, FONT, W * 0.62);
    x.shadowColor = "rgba(0,0,0,.6)"; x.shadowBlur = 8 * u; x.fillText(l, L, y); x.shadowBlur = 0;
  });
  const bw = 150 * u, bh = 90 * u, bx = W - L - bw, by = H0 - L - bh;
  x.fillStyle = "#fff"; x.fillRect(bx, by, bw, bh); x.fillStyle = "#111";
  for (let at = bx + 12 * u, i = 0; at < bx + bw - 14 * u; i++) { const w = (1 + (((seed >>> (i % 24)) ^ i * 7) >>> 0) % 3) * 2 * u; if (i % 2 === 0) x.fillRect(at, by + 10 * u, w, bh - 34 * u); at += w; }
  x.font = `500 ${13 * u}px ${FONT}`; x.textAlign = "center"; x.fillText(`NT$ ${99 + seed % 200}`, bx + bw / 2, by + bh - 9 * u);
  return cv;
}

// 雜誌 · 旅遊誌: a page of a travel guide: the zone as a heading, the picture, then stars, the best hour and a tip.
function drawTravel(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, top = 190 * u, foot = 250 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), green = "#2f6b4f";
  x.fillStyle = "#fdfcf8"; x.fillRect(0, 0, cv.width, cv.height);
  x.fillStyle = green; x.fillRect(0, 0, 18 * u, cv.height);
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  x.fillStyle = green; x.font = `800 ${22 * u}px ${FONT}`; x.fillText(`TRAVEL GUIDE　·　${m.zone || "AZEROTH"}`, side, 64 * u);
  const head = `${m.place}　${pick(["一日小旅行", "散步地圖", "私房景點", "慢遊提案"], seed)}`;
  x.fillStyle = "#1d2a24"; fitFont(x, head, 900, 66 * u, SERIF, W); x.fillText(head, side, 150 * u);
  x.drawImage(img, side, top, W, H0);
  const base = top + H0, col = W / 3;
  const cells = [["推薦指數", "★★★★★".slice(0, 3 + seed % 3) + "☆☆".slice(0, 2 - seed % 3)], ["最佳時段", { 夜: "深夜", 晨: "清晨", 午前: "上午", 午後: "午後", 暮: "黃昏" }[m.tod]],
    ["旅人小提醒", travelTip(sh)]];
  cells.forEach(([k, v], i) => {
    const cx = side + i * col;
    x.fillStyle = green; x.font = `800 ${20 * u}px ${FONT}`; x.fillText(k, cx, base + 62 * u);
    x.fillStyle = i === 0 ? "#e0a020" : "#222"; fitFont(x, v, 700, (i === 2 ? 24 : 34) * u, i === 0 ? FONT : SERIF, (i === 2 ? col * 1 : col) - 30 * u);
    x.fillText(v, cx, base + 112 * u);
  });
  x.strokeStyle = "#d8d4c6"; x.lineWidth = 1.5 * u; x.beginPath(); x.moveTo(side, base + 150 * u); x.lineTo(side + W, base + 150 * u); x.stroke();
  x.fillStyle = "#777"; x.font = `400 ${20 * u}px ${SERIF}`; x.fillText(`文・攝影　${t.name}　${ymd(sh, ".")}`, side, base + 200 * u);
  x.textAlign = "right"; x.fillStyle = green; x.font = `800 ${26 * u}px ${FONT}`; x.fillText(String(10 + seed % 180), side + W, base + 200 * u);
  return cv;
}

// 像素: the picture chunky as an old game, an RPG's box of words at the foot with who speaks and ▼.
function drawRpg(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  pixelate(x, img, W, H0, Math.max(4, Math.round(W / 320)));
  const t = frameText(sh, who), line = rpgLine(sh), PIX = `"Courier New", ${FONT}`;
  const bx = 40 * u, bh = 210 * u, by = H0 - bh - 36 * u, bw = W - 80 * u;
  x.fillStyle = "rgba(8,10,40,.92)"; x.fillRect(bx, by, bw, bh);
  x.strokeStyle = "#fff"; x.lineWidth = 6 * u; x.strokeRect(bx + 8 * u, by + 8 * u, bw - 16 * u, bh - 16 * u);
  x.strokeStyle = "#8890b8"; x.lineWidth = 2 * u; x.strokeRect(bx + 16 * u, by + 16 * u, bw - 32 * u, bh - 32 * u);
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  x.fillStyle = "#ffe066"; x.font = `700 ${34 * u}px ${PIX}`; x.fillText(`${t.name}`, bx + 46 * u, by + 70 * u);
  x.fillStyle = "#fff"; fitFont(x, line, 700, 36 * u, PIX, bw - 120 * u); x.fillText(line, bx + 46 * u, by + 130 * u);
  x.font = `700 ${30 * u}px ${PIX}`; x.textAlign = "right"; x.fillText("▼", bx + bw - 40 * u, by + bh - 34 * u);
  return cv;
}

// 像素 · 存檔點: the picture chunky, where you are in a box at the top, asked in the middle whether to save here.
function drawSave(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  pixelate(x, img, W, H0, Math.max(5, Math.round(W / 240)));
  x.fillStyle = "rgba(0,0,0,.25)"; x.fillRect(0, 0, W, H0);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), PIX = `"Courier New", ${FONT}`;
  const win = (bx, by, bw, bh) => {
    x.fillStyle = "rgba(8,10,40,.94)"; x.fillRect(bx, by, bw, bh);
    x.strokeStyle = "#fff"; x.lineWidth = 6 * u; x.strokeRect(bx + 7 * u, by + 7 * u, bw - 14 * u, bh - 14 * u);
  };
  x.font = `700 ${30 * u}px ${PIX}`;
  const where = m.zone ? `${m.zone}${m.sub && m.sub !== m.zone ? " · " + m.sub : ""}` : m.place, ww = x.measureText(where).width + 70 * u;
  win(40 * u, 40 * u, ww, 80 * u);
  x.fillStyle = "#fff"; x.textAlign = "left"; x.textBaseline = "middle"; x.fillText(where, 75 * u, 81 * u);
  const bw = Math.min(620 * u, W * 0.8), bh = 300 * u, bx = (W - bw) / 2, by = (H0 - bh) / 2;
  win(bx, by, bw, bh);
  const ask = `要在${m.place}存檔嗎？`;
  x.fillStyle = "#fff"; x.textAlign = "center"; fitFont(x, ask, 700, 36 * u, PIX, bw - 80 * u); x.fillText(ask, W / 2, by + 70 * u);
  x.font = `700 ${34 * u}px ${PIX}`; x.textAlign = "left";
  x.fillStyle = "#ffe066"; x.fillText("▶ 是", W / 2 - 120 * u, by + 140 * u);
  x.fillStyle = "#fff"; x.fillText("　 否", W / 2 + 20 * u, by + 140 * u);
  const play = `${String(10 + seed % 290).padStart(3, "0")}:${String(seed % 60).padStart(2, "0")}`;
  x.fillStyle = "#aab0d8"; x.font = `700 ${24 * u}px ${PIX}`; x.textAlign = "center";
  const info = `${t.name}　${t.level || ""}　遊玩時間 ${play}`;
  fitFont(x, info, 700, 24 * u, PIX, bw - 80 * u); x.fillText(info, W / 2, by + 215 * u);
  x.font = `700 ${20 * u}px ${PIX}`; x.fillText(ymd(sh, "/"), W / 2, by + 252 * u);
  return cv;
}

// ---- 電影, 氣象 and 護照: the words
function movieLine(sh, name) {
  const said = more("movie", sh, name);
  if (said) return said;
  const m = moment(sh), seed = seedOf(sh), at = m.place;
  return pick([`有些路，只能一個人走。`, `${at}……我回來了。`, `如果那天沒有來${at}，現在會不會不一樣？`, `${name}，你還記得${at}的${m.night ? "夜" : "天空"}嗎？`,
    `走吧，天${m.night ? "快亮" : "快黑"}了。`, `我們，終究會在${m.zone || at}再見。`], seed);
}
function tagline(sh) {
  const said = more("tagline", sh);
  if (said) return said;
  const m = moment(sh), seed = seedOf(sh);
  return pick(["這一次，沒有人能回頭。", `${m.zone || m.place}，從來不只是一個地方。`, "所有的冒險，都從一張截圖開始。", "有些相遇，注定改變一切。"], seed, 1);
}
const SKY_WORD = { rain: "雨", snow: "雪", sand: "沙塵暴", night: "晴朗夜空", day: "晴" };
function temperature(m, seed) { return { rain: 14, snow: -3, sand: 36, night: 12, day: 24 }[skyOf(m)] + seed % 7 - 3; }
// a weather mark: sun, moon, cloud with rain or snow, a swirl of sand
function weatherIcon(x, sky, cx, cy, s) {
  x.save(); x.lineCap = "round";
  const cloud = (fill) => { x.fillStyle = fill; x.beginPath(); x.arc(cx - s * 0.25, cy, s * 0.28, 0, Math.PI * 2); x.arc(cx + s * 0.05, cy - s * 0.15, s * 0.36, 0, Math.PI * 2);
    x.arc(cx + s * 0.35, cy + s * 0.02, s * 0.26, 0, Math.PI * 2); x.rect(cx - s * 0.25, cy, s * 0.6, s * 0.28); x.fill(); };
  if (sky === "day") {
    x.fillStyle = "#ffcc33"; x.beginPath(); x.arc(cx, cy, s * 0.3, 0, Math.PI * 2); x.fill();
    x.strokeStyle = "#ffcc33"; x.lineWidth = s * 0.07;
    for (let i = 0; i < 8; i++) { const a = i * Math.PI / 4; x.beginPath(); x.moveTo(cx + Math.cos(a) * s * 0.42, cy + Math.sin(a) * s * 0.42); x.lineTo(cx + Math.cos(a) * s * 0.56, cy + Math.sin(a) * s * 0.56); x.stroke(); }
  } else if (sky === "night") {
    x.fillStyle = "#f3e7b0"; x.beginPath(); x.arc(cx, cy, s * 0.36, 0, Math.PI * 2); x.fill();
    x.globalCompositeOperation = "destination-out"; x.beginPath(); x.arc(cx + s * 0.18, cy - s * 0.12, s * 0.32, 0, Math.PI * 2); x.fill();
  } else if (sky === "sand") {
    x.strokeStyle = "#e0b060"; x.lineWidth = s * 0.08;
    for (let i = 0; i < 3; i++) { x.beginPath(); x.moveTo(cx - s * 0.45, cy - s * 0.25 + i * s * 0.25); x.bezierCurveTo(cx - s * 0.1, cy - s * 0.4 + i * s * 0.25, cx + s * 0.15, cy - s * 0.1 + i * s * 0.25, cx + s * 0.45 - i * s * 0.1, cy - s * 0.25 + i * s * 0.25); x.stroke(); }
  } else {
    cloud("#e8eef5");
    x.strokeStyle = sky === "rain" ? "#6ab0ff" : "#fff"; x.fillStyle = "#fff"; x.lineWidth = s * 0.07;
    for (let i = 0; i < 3; i++) {
      const dx = cx - s * 0.2 + i * s * 0.22, dy = cy + s * 0.48;
      if (sky === "rain") { x.beginPath(); x.moveTo(dx, dy - s * 0.06); x.lineTo(dx - s * 0.06, dy + s * 0.14); x.stroke(); }
      else { x.beginPath(); x.arc(dx, dy + s * 0.04, s * 0.06, 0, Math.PI * 2); x.fill(); }
    }
  }
  x.restore();
}
const SKY_GROUND = { rain: ["#3f5d7d", "#22344a"], snow: ["#8aa4c0", "#4b6280"], sand: ["#c48a3a", "#7a4a1a"], night: ["#24306a", "#0e1430"], day: ["#3d8fe0", "#1c5aa8"] };

// 電影 · 字幕: the picture between two black bars, as a film is shown, a line of it written under in white.
function drawSubtitle(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, bar = Math.round(H0 * 0.12);
  const [cv, x] = canvas(W, H0 + bar * 2);
  const t = frameText(sh, who), m = moment(sh);
  x.fillStyle = "#000"; x.fillRect(0, 0, cv.width, cv.height);
  x.filter = "contrast(1.08) saturate(1.1)"; x.drawImage(img, 0, bar, W, H0); x.filter = "none";
  const line = movieLine(sh, t.name);
  x.textAlign = "center"; x.textBaseline = "alphabetic"; x.lineJoin = "round";
  fitFont(x, line, 600, 40 * u, FONT, W - 160 * u);
  x.strokeStyle = "rgba(0,0,0,.85)"; x.lineWidth = 6 * u; x.strokeText(line, W / 2, bar + H0 - 46 * u);
  x.fillStyle = "#fff8d8"; x.fillText(line, W / 2, bar + H0 - 46 * u);
  x.fillStyle = "rgba(255,255,255,.55)"; x.font = `500 ${18 * u}px ${FONT}`; x.textBaseline = "middle";
  x.textAlign = "left"; x.fillText(`${m.zone || m.place}　·　${ymd(sh, ".")}`, 40 * u, bar + H0 + bar / 2);
  x.textAlign = "right"; x.fillText(`${t.name}　主演`, W - 40 * u, bar + H0 + bar / 2);
  return cv;
}

// 電影 · 海報: a film poster: a line to draw one in above, the place as the title under, the credits small, the day it opens.
function drawPoster(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, top = 150 * u, foot = 380 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), cx = cv.width / 2, d = new Date(sh.taken_at);
  x.fillStyle = "#0d0d10"; x.fillRect(0, 0, cv.width, cv.height);
  x.textAlign = "center"; x.textBaseline = "middle";
  x.fillStyle = "#d8c9a0"; x.font = `500 ${30 * u}px ${SERIF}`; x.fillText(tagline(sh), cx, top * 0.5);
  x.drawImage(img, side, top, W, H0);
  const fade = x.createLinearGradient(0, top + H0 * 0.7, 0, top + H0); fade.addColorStop(0, "rgba(13,13,16,0)"); fade.addColorStop(1, "rgba(13,13,16,1)");
  x.fillStyle = fade; x.fillRect(side, top + H0 * 0.7, W, H0 * 0.3 + 1);
  const base = top + H0, title = m.place;
  x.fillStyle = "#f5efe0"; fitFont(x, title, 900, 110 * u, SERIF, W - 80 * u);
  x.shadowColor = "rgba(255,220,150,.35)"; x.shadowBlur = 24 * u; x.fillText(title, cx, base + 40 * u); x.shadowBlur = 0;
  x.fillStyle = "#b9a676"; x.font = `600 ${22 * u}px ${FONT}`; x.fillText(`${t.name}　主演`, cx, base + 130 * u);
  const credits = `導演 ${t.name}　攝影 ${t.name}　剪輯 ${t.name}　音樂 ${m.zone || "艾澤拉斯"}的風　出品 冒險公會`;
  x.fillStyle = "#77736a"; fitFont(x, credits, 400, 17 * u, FONT, W - 60 * u); x.fillText(credits, cx, base + 190 * u);
  x.fillStyle = "#c8323c"; x.font = `800 ${40 * u}px ${FONT}`; x.fillText(`${d.getMonth() + 1}.${d.getDate()}　冒險上映`, cx, base + 270 * u);
  x.fillStyle = "#55524c"; x.font = `500 ${15 * u}px ${FONT}`;
  x.fillText(`普遍級　·　片長 ${90 + seed % 60} 分鐘　·　${pick(["IMAX", "4DX", "數位"], seed, 3)}同步`, cx, base + 330 * u);
  return cv;
}

// 氣象: the evening weather: LIVE in the corner, the zone's weather on a blue strip at the foot, three days ahead.
function drawForecast(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const m = moment(sh), seed = seedOf(sh), sky = skyOf(m), temp = temperature(m, seed), c = sh.clean || {};
  const d = new Date(sh.taken_at), hm = typeof c.game_time === "string" ? c.game_time : `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  x.fillStyle = "#d4202c"; x.fillRect(W - 210 * u, 40 * u, 90 * u, 40 * u);
  x.fillStyle = "rgba(0,0,0,.6)"; x.fillRect(W - 120 * u, 40 * u, 80 * u, 40 * u);
  x.fillStyle = "#fff"; x.font = `800 ${22 * u}px ${FONT}`; x.textAlign = "center"; x.textBaseline = "middle";
  x.fillText("LIVE", W - 165 * u, 61 * u); x.font = `600 ${20 * u}px ${FONT}`; x.fillText(hm, W - 80 * u, 61 * u);
  const sh2 = 190 * u, sy = H0 - sh2 - 40 * u, sx = 40 * u, sw = W - 80 * u, [g1, g2] = SKY_GROUND[sky];
  const g = x.createLinearGradient(0, sy, 0, sy + sh2); g.addColorStop(0, g1); g.addColorStop(1, g2);
  x.globalAlpha = 0.93; x.fillStyle = g; x.beginPath(); x.roundRect(sx, sy, sw, sh2, 14 * u); x.fill(); x.globalAlpha = 1;
  x.fillStyle = "#ffd23f"; x.fillRect(sx, sy, 10 * u, sh2);
  weatherIcon(x, sky, sx + 110 * u, sy + sh2 / 2, 130 * u);
  x.textAlign = "left"; x.textBaseline = "alphabetic"; x.fillStyle = "#fff";
  const zone = `${m.zone || m.place}　天氣`;
  fitFont(x, zone, 800, 34 * u, FONT, sw * 0.4); x.fillText(zone, sx + 200 * u, sy + 66 * u);
  x.font = `900 ${84 * u}px ${FONT}`; x.fillText(`${temp}°`, sx + 196 * u, sy + 160 * u);
  x.font = `600 ${26 * u}px ${FONT}`; x.fillStyle = "rgba(255,255,255,.85)"; x.fillText(SKY_WORD[sky], sx + 360 * u, sy + 150 * u);
  const days = ["明天", "後天", "大後天"], skies = ["day", "rain", "night", "snow", "sand", "day"];
  days.forEach((name, i) => {
    const cx = sx + sw - 390 * u + i * 130 * u, k = skies[(seed >>> (i * 3)) % skies.length];
    x.fillStyle = "rgba(255,255,255,.12)"; x.beginPath(); x.roundRect(cx - 55 * u, sy + 22 * u, 110 * u, sh2 - 44 * u, 10 * u); x.fill();
    x.fillStyle = "#fff"; x.textAlign = "center"; x.font = `700 ${20 * u}px ${FONT}`; x.fillText(name, cx, sy + 55 * u);
    weatherIcon(x, k, cx, sy + 100 * u, 52 * u);
    x.font = `700 ${22 * u}px ${FONT}`; x.fillText(`${temperature({ ...m, weather: k === "day" || k === "night" ? null : { sand: "sandstorm" }[k] || k, night: k === "night" }, seed >>> i)}°`, cx, sy + 152 * u);
  });
  return cv;
}

// 氣象 · 天氣卡片: a phone's weather card on the corner: where, how warm, the sky, the high and the low.
function drawWeatherCard(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const m = moment(sh), seed = seedOf(sh), sky = skyOf(m), temp = temperature(m, seed), [g1, g2] = SKY_GROUND[sky];
  const cw = Math.min(380 * u, W * 0.45), ch = Math.min(230 * u, H0 * 0.5), cx = 44 * u, cy = 44 * u;
  x.shadowColor = "rgba(0,0,0,.35)"; x.shadowBlur = 24 * u; x.shadowOffsetY = 6 * u;
  const g = x.createLinearGradient(cx, cy, cx + cw, cy + ch); g.addColorStop(0, g1); g.addColorStop(1, g2);
  x.fillStyle = g; x.beginPath(); x.roundRect(cx, cy, cw, ch, 32 * u); x.fill(); x.shadowColor = "transparent";
  x.fillStyle = "#fff"; x.textAlign = "left"; x.textBaseline = "alphabetic";
  const where = m.place;
  fitFont(x, where, 700, 28 * u, FONT, cw - 150 * u); x.fillText(where, cx + 28 * u, cy + 50 * u);
  x.font = `300 ${88 * u}px ${FONT}`; x.fillText(`${temp}°`, cx + 22 * u, cy + 140 * u);
  weatherIcon(x, sky, cx + cw - 70 * u, cy + 70 * u, 80 * u);
  x.font = `600 ${22 * u}px ${FONT}`; x.fillText(SKY_WORD[sky], cx + 28 * u, cy + ch - 52 * u);
  x.font = `500 ${20 * u}px ${FONT}`; x.fillStyle = "rgba(255,255,255,.85)";
  x.fillText(`高 ${temp + 2 + seed % 4}°　低 ${temp - 4 - seed % 5}°`, cx + 28 * u, cy + ch - 22 * u);
  return cv;
}

// a page of a passport: pale paper with fine waves across it, as a passport's pages have
function passportPaper(x, cv, seed, u) {
  paper(x, cv, "#eef1e6", seed, u);
  x.strokeStyle = "rgba(90,130,120,.13)"; x.lineWidth = 1.2 * u;
  for (let y = -40 * u; y < cv.height + 40 * u; y += 18 * u) {
    x.beginPath();
    for (let k = 0; k <= 60; k++) { const px = k * cv.width / 60, py = y + Math.sin(k / 4 + y / (60 * u)) * 9 * u; k ? x.lineTo(px, py) : x.moveTo(px, py); }
    x.stroke();
  }
}
function stamp(x, kind, cx, cy, r, rot, color, lines, u) {
  x.save(); x.translate(cx, cy); x.rotate(rot); x.strokeStyle = color; x.fillStyle = color; x.globalAlpha = 0.82;
  x.textAlign = "center"; x.textBaseline = "middle";
  if (kind === "circle") {
    x.lineWidth = 5 * u; x.beginPath(); x.arc(0, 0, r, 0, Math.PI * 2); x.stroke();
    x.lineWidth = 2 * u; x.beginPath(); x.arc(0, 0, r - 10 * u, 0, Math.PI * 2); x.stroke();
  } else {
    x.lineWidth = 5 * u; x.beginPath(); x.roundRect(-r * 1.3, -r * 0.7, r * 2.6, r * 1.4, 8 * u); x.stroke();
    x.lineWidth = 2 * u; x.strokeRect(-r * 1.3 + 9 * u, -r * 0.7 + 9 * u, r * 2.6 - 18 * u, r * 1.4 - 18 * u);
  }
  const room = (kind === "circle" ? r * 1.4 : r * 2.3);
  lines.forEach((l, i) => { fitFont(x, l, i === 1 ? 900 : 700, (i === 1 ? 30 : 17) * u, FONT, room); x.fillText(l, 0, (i - 1) * r * 0.42); });
  x.restore();
}

// 護照: a page of a passport with the picture on it, stamped where it was taken: arrived at the zone, the place, the day.
function drawPassport(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, top = 110 * u, foot = 130 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh);
  passportPaper(x, cv, seed, u);
  x.fillStyle = "#3d6b62"; x.textAlign = "left"; x.textBaseline = "middle"; x.font = `700 ${22 * u}px ${FONT}`;
  x.fillText("簽證 VISAS　·　艾澤拉斯護照 PASSPORT", side, top / 2);
  x.textAlign = "right"; x.fillText(String(2 + seed % 30), side + W, top / 2);
  x.drawImage(img, side, top, W, H0);
  x.strokeStyle = "rgba(40,60,55,.4)"; x.lineWidth = 2 * u; x.strokeRect(side, top, W, H0);
  const inks = ["#b3262e", "#1f4f9a", "#2d7a3e", "#6a2d8a"], k = seed % inks.length, d = ymd(sh, ".");
  stamp(x, "circle", side + W - 170 * u, top + H0 - 130 * u, 120 * u, -0.25 + (seed % 10) / 40, inks[k],
    ["入境 ARRIVED", m.zone || "艾澤拉斯", d], u);
  stamp(x, "rect", side + 230 * u, top + H0 + 10 * u, 80 * u, 0.12 - (seed % 7) / 40, inks[(k + 1) % inks.length],
    [m.tod === "夜" ? "夜間通關" : "已通關", m.place, t.name], u);
  x.fillStyle = "#6f8a83"; x.textAlign = "right"; x.font = `500 ${18 * u}px ${FONT}`;
  x.fillText(`持照人　${t.name}`, side + W, top + H0 + foot * 0.6);
  return cv;
}

// 護照 · 簽證頁: the page with who one is: a photo (the picture), the fields, and the two lines a machine reads.
function drawVisa(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, side = 60 * u, top = 110 * u, foot = 360 * u;
  const [cv, x] = canvas(W + side * 2, H0 + top + foot);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), c = sh.clean || {};
  passportPaper(x, cv, seed, u);
  x.fillStyle = "#3d6b62"; x.textAlign = "left"; x.textBaseline = "middle"; x.font = `800 ${26 * u}px ${FONT}`;
  x.fillText("艾澤拉斯　護照　PASSPORT", side, top / 2);
  x.textAlign = "right"; x.font = `700 ${22 * u}px ${FONT}`; x.fillText(`No. AZ${String(seed % 10000000).padStart(7, "0")}`, side + W, top / 2);
  x.drawImage(img, side, top, W, H0);
  x.strokeStyle = "rgba(40,60,55,.4)"; x.lineWidth = 2 * u; x.strokeRect(side, top, W, H0);
  const base = top + H0, w = { ...(who || {}), ...(sh.character || {}), ...(c.character || {}) };
  const parts = t.sub.split(" ").filter(Boolean);
  const fields = [["姓名 Name", t.name], ["種族 Race", parts[0] || "——"], ["職業 Class", parts[1] || parts[0] || "——"], ["等級 Level", t.level || "——"],
    ["簽發地 Place of issue", m.zone || m.place], ["簽發日 Date of issue", ymd(sh, ".")], ["有效期 Valid until", "下次改版"], ["備註 Notes", "可自由飛行"]];
  const colW = W / 4;
  fields.forEach(([k, v], i) => {
    const fx = side + (i % 4) * colW, fy = base + 50 * u + Math.floor(i / 4) * 95 * u;
    x.textAlign = "left"; x.fillStyle = "#6f8a83"; x.font = `500 ${16 * u}px ${FONT}`; x.fillText(k, fx, fy);
    x.fillStyle = "#1f2a27"; fitFont(x, String(v), 700, 28 * u, FONT, colW - 20 * u); x.fillText(String(v), fx, fy + 38 * u);
  });
  const name = (w.name || "ADVENTURER").toUpperCase().replace(/[^A-Z]/g, "") || "ADVENTURER";
  const mrz1 = `P<AZE${name}<<${"<".repeat(40)}`.slice(0, 44);
  const mrz2 = `AZ${String(seed % 10000000).padStart(7, "0")}<${ymd(sh, "").slice(2)}<${String(seed % 100000).padStart(5, "0")}${"<".repeat(40)}`.slice(0, 44);
  x.fillStyle = "#1f2a27"; x.textAlign = "left";
  [mrz1, mrz2].forEach((l, i) => { fitFont(x, l, 700, 30 * u, `"OCR B", "Courier New", monospace`, W); x.fillText(l, side, base + 265 * u + i * 44 * u); });
  return cv;
}

// ---- 畫質, 錄影帶 and 攝影機: the picture as a screen shows it
// the graphics settings the picture was taken with (the addon's notes), made up from its id when it has none
const GFX_MAX = { graphicsShadowQuality: 5, graphicsTextureResolution: 2, graphicsViewDistance: 10, graphicsEnvironmentDetail: 10,
  graphicsGroundClutter: 10, graphicsLiquidDetail: 3, graphicsParticleDensity: 5, graphicsSpellDensity: 5, graphicsSSAO: 4,
  graphicsDepthEffects: 3, graphicsComputeEffects: 4, graphicsOutlineMode: 2, graphicsProjectedTextures: 1 };
const QUALITY_WORD = ["最低", "低", "低", "中", "中", "良好", "良好", "高", "高", "極致"];
function gfxOf(sh) {
  const g = (sh.clean || {}).graphics || {}, seed = seedOf(sh), num = v => has(v) && !isNaN(+v) ? +v : null;
  const real = num(g.graphicsQuality) != null;
  const q = Math.min(10, Math.max(1, Math.round(real ? +gfxVal(g, "graphicsQuality") : 6 + seed % 5)));
  const w = num(g.screen_w) || 2560, h = num(g.screen_h) || 1440, scale = num(g.renderScale) ?? 1;
  const rows = GFX.filter(([k]) => GFX_MAX[k]).map(([k, n]) => {
    const max = GFX_MAX[k], v = num(gfxVal(g, k)) ?? Math.round(max * q / 10);
    return [n, Math.min(max, Math.max(0, v)), max];
  });
  return { real, q, w, h, scale, rows, word: QUALITY_WORD[q - 1] };
}
const resName = h => h >= 2160 ? "4K" : h >= 1440 ? "2K" : h >= 1080 ? "1080p" : h >= 720 ? "720p" : `${h}p`;
// numbers that look random but are the same for the same picture
function rng(seed) { let s = seed >>> 0 || 1; return () => { s = (s + 0x6D2B79F5) >>> 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t ^= t + Math.imul(t ^ (t >>> 7), 61 | t); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
const clock = (sh, secs) => { const d = new Date(sh.taken_at), p = n => String(n).padStart(2, "0"); return `${p(d.getHours())}:${p(d.getMinutes())}${secs ? ":" + p(d.getSeconds()) : ""}`; };
const MONO = `"Consolas", "Courier New", monospace`;
function scanlines(x, x0, y0, w, h, gap, alpha) { x.fillStyle = `rgba(0,0,0,${alpha})`; for (let y = y0; y < y0 + h; y += gap) x.fillRect(x0, y, w, gap / 2); }
function osd(x, text, px, py, size, align, color = "#fff") {
  x.font = `700 ${size}px ${MONO}`; x.textAlign = align; x.lineJoin = "round";
  x.strokeStyle = "rgba(0,0,0,.7)"; x.lineWidth = size / 6; x.strokeText(text, px, py); x.fillStyle = color; x.fillText(text, px, py);
}

// 畫質 · 設定面板: the game's graphics settings opened over the picture, the real ones it was taken with.
function drawGfxPanel(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const t = frameText(sh, who), G = gfxOf(sh), gold = "#f8d058";
  const pw = Math.min(360 * u, W * 0.42), px = W - pw - 30 * u, py = 30 * u, ph = H0 - 60 * u;
  x.fillStyle = "rgba(10,12,18,.86)"; x.beginPath(); x.roundRect(px, py, pw, ph, 10 * u); x.fill();
  x.strokeStyle = "rgba(248,208,88,.55)"; x.lineWidth = 2 * u; x.stroke();
  const L = px + 24 * u, R = px + pw - 24 * u;
  x.textAlign = "left"; x.textBaseline = "middle";
  x.fillStyle = gold; x.font = `800 ${22 * u}px ${FONT}`; x.fillText("系統 › 圖形", L, py + 34 * u);
  x.fillStyle = "#fff"; x.font = `600 ${18 * u}px ${FONT}`; x.fillText("整體畫質", L, py + 76 * u);
  x.textAlign = "right"; x.fillStyle = gold; x.fillText(`${G.q}　${G.word}`, R, py + 76 * u);
  const sy = py + 106 * u;
  x.fillStyle = "rgba(255,255,255,.18)"; x.fillRect(L, sy - 3 * u, R - L, 6 * u);
  x.fillStyle = gold; x.fillRect(L, sy - 3 * u, (R - L) * (G.q - 1) / 9, 6 * u);
  for (let i = 0; i < 10; i++) { x.fillStyle = "rgba(255,255,255,.5)"; x.fillRect(L + (R - L) * i / 9 - u, sy + 8 * u, 2 * u, 6 * u); }
  x.fillStyle = "#fff"; x.beginPath(); x.arc(L + (R - L) * (G.q - 1) / 9, sy, 10 * u, 0, Math.PI * 2); x.fill();
  const info = [["解析度", `${G.w}×${G.h}`], ["渲染比例", `${Math.round(G.scale * 100)}%`]];
  let y = sy + 46 * u;
  info.forEach(([k, v]) => {
    x.textAlign = "left"; x.fillStyle = "#c9ccd6"; x.font = `500 ${17 * u}px ${FONT}`; x.fillText(k, L, y);
    x.textAlign = "right"; x.fillStyle = "#fff"; x.font = `700 ${17 * u}px ${FONT}`; x.fillText(v, R, y); y += 32 * u;
  });
  y += 6 * u;
  const foot = 56 * u, n = Math.max(0, Math.min(G.rows.length, Math.floor((py + ph - foot - y) / (30 * u))));
  G.rows.slice(0, n).forEach(([k, v, max]) => {
    x.textAlign = "left"; x.fillStyle = "#c9ccd6"; x.font = `500 ${16 * u}px ${FONT}`; x.fillText(k, L, y);
    const bx = L + 110 * u, bw = R - bx, seg = bw / max;
    for (let i = 0; i < max; i++) { x.fillStyle = i < v ? gold : "rgba(255,255,255,.15)"; x.fillRect(bx + i * seg + u, y - 5 * u, seg - 3 * u, 10 * u); }
    y += 30 * u;
  });
  const by = py + ph - foot / 2 - 8 * u, bw2 = (R - L - 16 * u) / 2;
  [["套用", true], ["取消", false]].forEach(([s, on], i) => {
    const bx = L + i * (bw2 + 16 * u);
    x.fillStyle = on ? "#8a1c1c" : "rgba(255,255,255,.1)"; x.beginPath(); x.roundRect(bx, by - 17 * u, bw2, 34 * u, 6 * u); x.fill();
    x.strokeStyle = on ? gold : "rgba(255,255,255,.3)"; x.lineWidth = 1.5 * u; x.stroke();
    x.fillStyle = on ? gold : "#ddd"; x.textAlign = "center"; x.font = `700 ${17 * u}px ${FONT}`; x.fillText(s, bx + bw2 / 2, by);
  });
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  osd(x, `${t.name}　${ymd(sh, ".")}`, 34 * u, H0 - 34 * u, 20 * u, "left");
  return cv;
}

// 畫質 · 畫質對比: half the picture at the lowest setting, half as it was taken, a handle between.
function drawGfxCompare(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  const G = gfxOf(sh), seed = seedOf(sh), mid = Math.round(W * (0.42 + (seed % 17) / 100));
  x.filter = "saturate(.55) contrast(.85) brightness(.95)"; pixelate(x, img, W, H0, Math.max(10, Math.round(W / 110))); x.filter = "none";
  x.save(); x.beginPath(); x.rect(mid, 0, W - mid, H0); x.clip(); x.drawImage(img, 0, 0, W, H0); x.restore();
  x.fillStyle = "#fff"; x.fillRect(mid - 2 * u, 0, 4 * u, H0);
  x.shadowColor = "rgba(0,0,0,.4)"; x.shadowBlur = 12 * u;
  x.beginPath(); x.arc(mid, H0 / 2, 34 * u, 0, Math.PI * 2); x.fill(); x.shadowColor = "transparent";
  x.fillStyle = "#333"; x.font = `900 ${22 * u}px ${FONT}`; x.textAlign = "center"; x.textBaseline = "middle"; x.fillText("◀ ▶", mid, H0 / 2 + u);
  const pill = (text, px, align, bg) => {
    x.font = `800 ${22 * u}px ${FONT}`; const w = x.measureText(text).width + 36 * u, bx = align === "left" ? px : px - w;
    x.fillStyle = bg; x.beginPath(); x.roundRect(bx, 30 * u, w, 46 * u, 23 * u); x.fill();
    x.fillStyle = "#fff"; x.textAlign = "center"; x.fillText(text, bx + w / 2, 54 * u);
  };
  pill("畫質 1　最低　·　240p", 30 * u, "left", "rgba(0,0,0,.6)");
  pill(`畫質 ${G.q}　${G.word}　·　${resName(G.h)}`, W - 30 * u, "right", "rgba(200,50,60,.85)");
  x.textBaseline = "alphabetic";
  osd(x, pick(["同一個地方，不同的世界。", "這就是升級顯卡的理由。", "左邊是記憶，右邊是現場。", "畫質開滿，風景才算數。"], seed), W / 2, H0 - 36 * u, 26 * u, "center");
  return cv;
}

// 畫質 · 跑分: a benchmark's result under the picture: a score, the frames a second drawn as a line, the settings.
function drawBench(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, foot = 250 * u;
  const [cv, x] = canvas(W, H0 + foot);
  const t = frameText(sh, who), G = gfxOf(sh), seed = seedOf(sh), r = rng(seed);
  x.fillStyle = "#0b0d14"; x.fillRect(0, 0, cv.width, cv.height);
  x.drawImage(img, 0, 0, W, H0);
  const g = x.createLinearGradient(0, H0, W, H0); g.addColorStop(0, "#21d4fd"); g.addColorStop(1, "#b721ff");
  x.fillStyle = g; x.fillRect(0, H0, W, 5 * u);
  const fps = Math.round(600 / (G.q + 2) * Math.sqrt(2560 * 1440 / (G.w * G.h * G.scale * G.scale)) * (0.8 + r() * 0.4));
  const score = Math.round(G.q * 1180 + G.w * G.h * G.scale / 2200 + fps * 9 + (seed % 900));
  const beat = Math.min(99, 40 + G.q * 5 + seed % 9);
  const base = H0 + 5 * u, L = 40 * u;
  x.textAlign = "left"; x.textBaseline = "alphabetic";
  x.fillStyle = "#8a90a8"; x.font = `700 ${18 * u}px ${FONT}`; x.fillText("冒險跑分　ADVENTURE MARK", L, base + 48 * u);
  x.fillStyle = g; x.font = `900 ${92 * u}px ${FONT}`; x.fillText(score.toLocaleString("en-US"), L - 4 * u, base + 140 * u);
  x.fillStyle = "#e8ebf5"; x.font = `600 ${20 * u}px ${FONT}`; x.fillText(`超越 ${beat}% 的冒險者`, L, base + 185 * u);
  x.fillStyle = "#5c6278"; x.font = `500 ${15 * u}px ${FONT}`; x.fillText(`${t.name}　·　${ymd(sh, ".")}`, L, base + 222 * u);
  const gx = 400 * u, gw = 300 * u, gy = base + 40 * u, gh = 150 * u, pts = 40;
  x.strokeStyle = "rgba(255,255,255,.08)"; x.lineWidth = u;
  for (let i = 0; i <= 3; i++) { x.beginPath(); x.moveTo(gx, gy + gh * i / 3); x.lineTo(gx + gw, gy + gh * i / 3); x.stroke(); }
  const vals = []; let v = fps;
  for (let i = 0; i < pts; i++) { v = Math.max(fps * 0.5, Math.min(fps * 1.4, v + (r() - 0.5) * fps * 0.25)); vals.push(v); }
  const top = fps * 1.5, at = i => [gx + gw * i / (pts - 1), gy + gh - gh * vals[i] / top];
  const fill = x.createLinearGradient(0, gy, 0, gy + gh); fill.addColorStop(0, "rgba(33,212,253,.35)"); fill.addColorStop(1, "rgba(33,212,253,0)");
  x.beginPath(); x.moveTo(gx, gy + gh); vals.forEach((_, i) => x.lineTo(...at(i))); x.lineTo(gx + gw, gy + gh); x.closePath(); x.fillStyle = fill; x.fill();
  x.beginPath(); vals.forEach((_, i) => i ? x.lineTo(...at(i)) : x.moveTo(...at(i))); x.strokeStyle = "#21d4fd"; x.lineWidth = 3 * u; x.stroke();
  x.fillStyle = "#8a90a8"; x.font = `600 ${15 * u}px ${FONT}`; x.fillText(`平均 ${fps} FPS`, gx, gy - 12 * u);
  const specs = [["畫質", `${G.q}/10　${G.word}`], ["解析度", `${G.w}×${G.h}`], ["渲染", `${Math.round(G.scale * 100)}%`], ["地點", moment(sh).place]];
  specs.forEach(([k, val], i) => {
    const sy = base + 62 * u + i * 44 * u, sx = 750 * u;
    x.textAlign = "left"; x.fillStyle = "#5c6278"; x.font = `600 ${15 * u}px ${FONT}`; x.fillText(k, sx, sy);
    x.fillStyle = "#e8ebf5"; fitFont(x, val, 700, 19 * u, FONT, W - sx - 70 * u - L); x.fillText(val, sx + 70 * u, sy);
  });
  return cv;
}

// 錄影帶 · VHS: the picture as an old tape plays it: soft, the red slipped aside, lines, snow, a torn band, PLAY.
function drawVhs(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, seed = seedOf(sh), r = rng(seed);
  const [cv, x] = canvas(W, H0);
  const [soft, s] = canvas(W, H0), [lo, l] = canvas(Math.max(1, W / 3), H0);
  l.filter = "saturate(1.35) contrast(1.1) brightness(1.05)"; l.drawImage(img, 0, 0, lo.width, lo.height);
  s.drawImage(lo, 0, 0, W, H0);
  const chan = (color, dx) => { const [c, cx] = canvas(W, H0); cx.drawImage(soft, 0, 0); cx.globalCompositeOperation = "multiply"; cx.fillStyle = color; cx.fillRect(0, 0, W, H0); x.drawImage(c, dx, 0); };
  x.fillStyle = "#000"; x.fillRect(0, 0, W, H0); x.globalCompositeOperation = "lighter";
  chan("#00ffff", 0); chan("#ff0000", 7 * u); x.globalCompositeOperation = "source-over";
  const band = H0 * (0.3 + r() * 0.3), bh = 26 * u;
  for (let y = band; y < band + bh; y += 3 * u) { const dx = (r() - 0.3) * 40 * u; x.drawImage(cv, 0, y, W, 3 * u, dx, y, W, 3 * u); }
  x.fillStyle = "rgba(255,255,255,.35)"; for (let i = 0; i < 70; i++) x.fillRect(r() * W, band + r() * bh, (10 + r() * 60) * u, 1.5 * u);
  scanlines(x, 0, 0, W, H0, 4 * u, 0.16);
  x.fillStyle = "rgba(255,255,255,.08)"; for (let i = 0; i < 1600; i++) x.fillRect(r() * W, r() * H0, 2 * u, 1.5 * u);
  const vg = x.createRadialGradient(W / 2, H0 / 2, H0 * 0.4, W / 2, H0 / 2, W * 0.7); vg.addColorStop(0, "rgba(0,0,0,0)"); vg.addColorStop(1, "rgba(0,0,0,.45)");
  x.fillStyle = vg; x.fillRect(0, 0, W, H0);
  const d = new Date(sh.taken_at), mon = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"][d.getMonth()];
  const hr = d.getHours(), p = n => String(n).padStart(2, "0");
  x.textBaseline = "alphabetic";
  osd(x, "PLAY ▶", 50 * u, 80 * u, 40 * u, "left");
  osd(x, "SP", W - 50 * u, 80 * u, 40 * u, "right");
  osd(x, `${hr < 12 ? "AM" : "PM"} ${p(hr % 12 || 12)}:${p(d.getMinutes())}`, 50 * u, H0 - 96 * u, 34 * u, "left");
  osd(x, `${mon}. ${d.getDate()} ${d.getFullYear()}`, 50 * u, H0 - 50 * u, 34 * u, "left");
  osd(x, `0:${p(seed % 60)}:${p((seed >>> 6) % 60)}`, W - 50 * u, H0 - 50 * u, 34 * u, "right");
  return cv;
}

// 錄影帶 · 老電視: the picture on the round screen of an old television, the set around it, knobs and a grille.
function drawTv(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 70 * u, panel = 230 * u, legs = 50 * u;
  const [cv, x] = canvas(W + o * 2 + panel, H0 + o * 2 + legs);
  const t = frameText(sh, who), seed = seedOf(sh), bw = cv.width, bh = H0 + o * 2;
  x.fillStyle = "#e6dfd0"; x.fillRect(0, 0, bw, cv.height);
  x.fillStyle = "#3a2516";
  [[bw * 0.12, bw * 0.16], [bw * 0.84, bw * 0.88]].forEach(([a, b]) => { x.beginPath(); x.moveTo(a, bh - 5 * u); x.lineTo(b, bh - 5 * u); x.lineTo(b + (a < bw / 2 ? -30 : 30) * u, cv.height); x.lineTo(a + (a < bw / 2 ? -10 : 10) * u, cv.height); x.closePath(); x.fill(); });
  const wood = x.createLinearGradient(0, 0, 0, bh); wood.addColorStop(0, "#8a5a34"); wood.addColorStop(1, "#5a3820");
  x.fillStyle = wood; x.beginPath(); x.roundRect(0, 0, bw, bh, 36 * u); x.fill();
  x.strokeStyle = "rgba(0,0,0,.18)"; x.lineWidth = 2 * u;
  for (let y = 14 * u; y < bh; y += 22 * u) { x.beginPath(); x.moveTo(0, y); x.bezierCurveTo(bw * 0.3, y + 6 * u, bw * 0.6, y - 6 * u, bw, y + 3 * u); x.stroke(); }
  x.fillStyle = "#1a1a1a"; x.beginPath(); x.roundRect(o - 22 * u, o - 22 * u, W + 44 * u, H0 + 44 * u, 70 * u); x.fill();
  x.save(); x.beginPath(); x.roundRect(o, o, W, H0, 60 * u); x.clip();
  x.filter = "saturate(1.25) contrast(1.1)"; x.drawImage(img, o, o, W, H0); x.filter = "none";
  scanlines(x, o, o, W, H0, 4 * u, 0.2);
  const vg = x.createRadialGradient(o + W / 2, o + H0 / 2, H0 * 0.3, o + W / 2, o + H0 / 2, W * 0.62); vg.addColorStop(0, "rgba(0,0,0,0)"); vg.addColorStop(1, "rgba(0,0,0,.65)");
  x.fillStyle = vg; x.fillRect(o, o, W, H0);
  const gl = x.createLinearGradient(o, o, o + W * 0.5, o + H0 * 0.6); gl.addColorStop(0, "rgba(255,255,255,.16)"); gl.addColorStop(1, "rgba(255,255,255,0)");
  x.fillStyle = gl; x.beginPath(); x.ellipse(o + W * 0.3, o + H0 * 0.2, W * 0.35, H0 * 0.22, -0.3, 0, Math.PI * 2); x.fill();
  x.textBaseline = "alphabetic";
  osd(x, `CH ${String(2 + seed % 11).padStart(2, "0")}`, o + W - 60 * u, o + 80 * u, 44 * u, "right", "#7dff7a");
  x.restore();
  const px = o * 2 + W - 22 * u + 10 * u, pc = px + (bw - px) / 2 - 10 * u;
  x.fillStyle = "#d8c49a"; x.font = `800 ${22 * u}px ${SERIF}`; x.textAlign = "center"; x.fillText("冒險牌", pc, o + 30 * u);
  [o + 110 * u, o + 250 * u].forEach((ky, i) => {
    x.fillStyle = "#222"; x.beginPath(); x.arc(pc, ky, 48 * u, 0, Math.PI * 2); x.fill();
    x.fillStyle = "#555"; x.beginPath(); x.arc(pc, ky, 38 * u, 0, Math.PI * 2); x.fill();
    const a = -Math.PI / 2 + (((seed >>> (i * 5)) % 12) / 12) * Math.PI * 2;
    x.strokeStyle = "#ddd"; x.lineWidth = 6 * u; x.lineCap = "round"; x.beginPath(); x.moveTo(pc, ky); x.lineTo(pc + Math.cos(a) * 30 * u, ky + Math.sin(a) * 30 * u); x.stroke();
  });
  x.fillStyle = "rgba(0,0,0,.45)";
  for (let gy = o + 330 * u; gy < bh - o + 10 * u; gy += 16 * u) x.fillRect(pc - 70 * u, gy, 140 * u, 7 * u);
  x.fillStyle = "#e9d9b4"; x.font = `500 ${16 * u}px ${FONT}`; x.fillText(`${t.name}　${ymd(sh, ".")}`, o + W / 2, bh - 22 * u);
  return cv;
}

// 攝影機 · 觀景窗: the picture as a camera's viewfinder shows it: REC, the time code, brackets, the focus, the numbers.
function drawViewfinder(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  x.drawImage(img, 0, 0, W, H0);
  const G = gfxOf(sh), seed = seedOf(sh), m = moment(sh), p = n => String(n).padStart(2, "0");
  x.strokeStyle = "rgba(255,255,255,.22)"; x.lineWidth = 1.2 * u;
  for (let i = 1; i < 3; i++) { x.beginPath(); x.moveTo(W * i / 3, 0); x.lineTo(W * i / 3, H0); x.moveTo(0, H0 * i / 3); x.lineTo(W, H0 * i / 3); x.stroke(); }
  const c = 40 * u, k = 60 * u;
  x.strokeStyle = "#fff"; x.lineWidth = 4 * u;
  [[c, c, 1, 1], [W - c, c, -1, 1], [c, H0 - c, 1, -1], [W - c, H0 - c, -1, -1]].forEach(([a, b, sx, sy]) => { x.beginPath(); x.moveTo(a + sx * k, b); x.lineTo(a, b); x.lineTo(a, b + sy * k); x.stroke(); });
  const fx = W * (0.4 + (seed % 20) / 100), fy = H0 * (0.42 + ((seed >>> 5) % 16) / 100), f = 50 * u;
  x.strokeStyle = "#5dff7a"; x.lineWidth = 3 * u;
  [[-1, -1], [1, -1], [-1, 1], [1, 1]].forEach(([sx, sy]) => { x.beginPath(); x.moveTo(fx + sx * f, fy + sy * f * 0.55); x.lineTo(fx + sx * f, fy + sy * f); x.lineTo(fx + sx * f * 0.55, fy + sy * f); x.stroke(); });
  x.textBaseline = "middle";
  x.fillStyle = "#ff2d2d"; x.beginPath(); x.arc(c + 30 * u, c + 46 * u, 11 * u, 0, Math.PI * 2); x.fill();
  osd(x, "REC", c + 50 * u, c + 47 * u, 28 * u, "left");
  osd(x, `${p((seed >>> 3) % 24)}:${p(seed % 60)}:${p((seed >>> 8) % 60)}:${p(seed % 30)}`, W / 2, c + 47 * u, 28 * u, "center");
  const bx = W - c - 80 * u, by = c + 34 * u;
  x.strokeStyle = "#fff"; x.lineWidth = 3 * u; x.strokeRect(bx, by, 60 * u, 26 * u); x.fillStyle = "#fff"; x.fillRect(bx + 60 * u, by + 8 * u, 6 * u, 10 * u);
  x.fillRect(bx + 5 * u, by + 5 * u, 50 * u * (0.3 + (seed % 7) / 10), 16 * u);
  osd(x, `${resName(G.h)}　${pick([24, 30, 60, 120], seed, 2)}p`, bx - 20 * u, by + 13 * u, 26 * u, "right");
  osd(x, `ISO ${pick([100, 200, 400, 800, 1600], seed, 3)}`, c + 20 * u, H0 / 2, 22 * u, "left");
  osd(x, `畫質 ${G.q}/10`, W - c - 20 * u, H0 / 2, 22 * u, "right");
  const bottom = `F${pick(["1.8", "2.8", "4.0", "5.6"], seed, 4)}　1/${pick([60, 125, 250, 500], seed, 5)}　WB ${m.night ? "3200" : "5600"}K　${m.place}`;
  osd(x, bottom, c + 20 * u, H0 - c - 30 * u, fitFont(x, bottom, 700, 24 * u, MONO, W - 2 * c - 260 * u), "left");
  for (let ch = 0; ch < 2; ch++) for (let i = 0; i < 12; i++) {
    const lit = i < 5 + ((seed >>> (ch * 4 + 2)) % 6);
    x.fillStyle = !lit ? "rgba(255,255,255,.2)" : i > 9 ? "#ff4040" : i > 7 ? "#ffd040" : "#5dff7a";
    x.fillRect(W - c - 210 * u + i * 16 * u, H0 - c - 44 * u + ch * 16 * u, 12 * u, 10 * u);
  }
  return cv;
}

// 攝影機 · 監視器: the picture as a security camera saw it: grey and green, coarse, the camera's name and the second.
function drawCctv(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000;
  const [cv, x] = canvas(W, H0);
  const t = frameText(sh, who), m = moment(sh), seed = seedOf(sh), r = rng(seed);
  x.filter = "grayscale(1) contrast(1.25) brightness(1.1)"; pixelate(x, img, W, H0, Math.max(2, Math.round(W / 480))); x.filter = "none";
  x.fillStyle = "rgba(40,120,60,.18)"; x.fillRect(0, 0, W, H0);
  scanlines(x, 0, 0, W, H0, 3 * u, 0.18);
  x.fillStyle = "rgba(255,255,255,.07)"; for (let i = 0; i < 2200; i++) x.fillRect(r() * W, r() * H0, 2 * u, 2 * u);
  const vg = x.createRadialGradient(W / 2, H0 / 2, H0 * 0.35, W / 2, H0 / 2, W * 0.66); vg.addColorStop(0, "rgba(0,0,0,0)"); vg.addColorStop(1, "rgba(0,0,0,.6)");
  x.fillStyle = vg; x.fillRect(0, 0, W, H0);
  x.textBaseline = "alphabetic";
  const cam = `CAM ${String(1 + seed % 16).padStart(2, "0")}`, where = m.zone && m.place !== m.zone ? `${m.zone} ${m.place}` : m.place;
  osd(x, cam, 40 * u, 70 * u, 34 * u, "left");
  osd(x, where, 40 * u, 110 * u, fitFont(x, where, 700, 24 * u, MONO, W * 0.5), "left");
  osd(x, `${ymd(sh, "-")}  ${clock(sh, true)}`, W - 40 * u, 70 * u, 30 * u, "right");
  x.fillStyle = "#ff3030"; x.beginPath(); x.arc(52 * u, H0 - 58 * u, 10 * u, 0, Math.PI * 2); x.fill();
  osd(x, "REC", 72 * u, H0 - 48 * u, 28 * u, "left");
  osd(x, pick([`偵測到移動：${t.name}`, `可疑人物：${t.name}`, `${t.name} 又出現了`, `目標：${t.name}`], seed), W - 40 * u, H0 - 48 * u, 26 * u, "right", "#ffe066");
  return cv;
}

// ---- 日記: what the day was, written down by hand under the picture
const diaryOf = (sh, who) => SW.diaryText(sh, { m: moment(sh), seed: seedOf(sh), name: frameText(sh, who).name });
function tape(x, cx, cy, w, h, rot, color) {
  x.save(); x.translate(cx, cy); x.rotate(rot); x.fillStyle = color; x.fillRect(-w / 2, -h / 2, w, h);
  x.fillStyle = "rgba(255,255,255,.18)"; for (let i = -w / 2; i < w / 2; i += h / 3) x.fillRect(i, -h / 2, h / 8, h);
  x.restore();
}
// 日記本: a ruled notebook page with its spiral; the picture taped on, the date and the sky at the head, three
// lines of the day in a hand under it.
function drawDiary(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, spine = 70 * u, o = 50 * u, head = 90 * u, gap = 64 * u, foot = gap * 4 + 30 * u;
  const [cv, x] = canvas(W + spine + o * 2, H0 + head + foot + o * 2);
  const seed = seedOf(sh), d = diaryOf(sh, who);
  paper(x, cv, "#fbf8f0", seed, u);
  x.fillStyle = "#e9e3d3"; x.fillRect(0, 0, spine, cv.height);
  for (let y = o; y < cv.height - o / 2; y += 52 * u) {                      // the spiral's rings
    x.fillStyle = "#d4cbb6"; x.beginPath(); x.arc(spine * 0.62, y, 10 * u, 0, Math.PI * 2); x.fill();
    x.strokeStyle = "#8d8d93"; x.lineWidth = 5 * u; x.beginPath(); x.arc(spine * 0.35, y, 16 * u, -Math.PI * 0.5, Math.PI * 0.5); x.stroke();
  }
  x.strokeStyle = "#e7b9b9"; x.lineWidth = 2 * u; x.beginPath(); x.moveTo(spine + 46 * u, 0); x.lineTo(spine + 46 * u, cv.height); x.stroke();
  const L = spine + o, top = o + head;
  x.textBaseline = "alphabetic"; x.fillStyle = "#4a4237"; x.textAlign = "left";
  x.font = `600 ${34 * u}px ${KAI}`; x.fillText(d.date, L + 10 * u, o + head * 0.62);
  x.textAlign = "right"; x.font = `400 ${28 * u}px ${KAI}`; x.fillText(`天氣：${d.sky}`, L + W - 10 * u, o + head * 0.62);
  x.drawImage(img, L, top, W, H0);
  x.strokeStyle = "rgba(0,0,0,.12)"; x.lineWidth = Math.max(1, u); x.strokeRect(L, top, W, H0);
  tape(x, L + 34 * u, top + 34 * u, 140 * u, 40 * u, -0.75, "rgba(236,201,120,.75)");      // on the corners, clear of the date
  tape(x, L + W - 34 * u, top + H0 - 34 * u, 140 * u, 40 * u, -0.75, "rgba(150,196,214,.75)");
  const base = top + H0 + 30 * u;
  x.strokeStyle = "#cfdbe6"; x.lineWidth = 1.5 * u;
  for (let i = 1; i <= 4; i++) { x.beginPath(); x.moveTo(spine + 10 * u, base + i * gap); x.lineTo(cv.width - 20 * u, base + i * gap); x.stroke(); }
  x.textAlign = "left"; x.fillStyle = "#2f3b52";
  d.lines.forEach((l, i) => { fitFont(x, l, 400, 36 * u, KAI, W - 40 * u); x.fillText(l, L + 20 * u + (i % 2) * 6 * u, base + (i + 1) * gap - 12 * u); });
  x.textAlign = "right"; x.fillStyle = "#8a8070"; x.font = `400 ${24 * u}px ${KAI}`;
  x.fillText(`—— ${frameText(sh, who).name}`, L + W - 10 * u, base + 4 * gap - 12 * u);
  return cv;
}
// 手帳: a travel journal on grid paper: the picture with a white edge, coloured tape, the place stamped in a
// round stamp, the day written beside it.
function drawJournal(img, sh, mode, who) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, o = 70 * u, foot = 290 * u, edge = 16 * u;
  const [cv, x] = canvas(W + o * 2, H0 + o * 2 + foot);
  const seed = seedOf(sh), d = diaryOf(sh, who), m = moment(sh), t = frameText(sh, who);
  x.fillStyle = "#f3efe4"; x.fillRect(0, 0, cv.width, cv.height);
  x.strokeStyle = "rgba(120,140,160,.18)"; x.lineWidth = Math.max(1, u);
  for (let gx = 0; gx < cv.width; gx += 28 * u) { x.beginPath(); x.moveTo(gx, 0); x.lineTo(gx, cv.height); x.stroke(); }
  for (let gy = 0; gy < cv.height; gy += 28 * u) { x.beginPath(); x.moveTo(0, gy); x.lineTo(cv.width, gy); x.stroke(); }
  x.fillStyle = "#fff"; x.shadowColor = "rgba(0,0,0,.18)"; x.shadowBlur = 14 * u; x.fillRect(o - edge, o - edge, W + edge * 2, H0 + edge * 2); x.shadowBlur = 0;
  x.drawImage(img, o, o, W, H0);
  const tapes = ["rgba(232,150,150,.8)", "rgba(150,200,170,.8)", "rgba(240,205,120,.8)", "rgba(160,180,230,.8)"];
  tape(x, o + W * 0.5, o - edge, 220 * u, 50 * u, (seed % 7 - 3) / 60, tapes[seed % 4]);
  const top = o * 2 + H0 - 10 * u, r = 100 * u, cx = o + r + 10 * u, cy = top + foot / 2 - 6 * u;
  x.save(); x.translate(cx, cy); x.rotate(-0.18);                      // the stamp
  x.strokeStyle = "rgba(170,50,50,.8)"; x.fillStyle = "rgba(170,50,50,.8)"; x.lineWidth = 5 * u;
  x.beginPath(); x.arc(0, 0, r, 0, Math.PI * 2); x.stroke(); x.lineWidth = 2 * u; x.beginPath(); x.arc(0, 0, r - 12 * u, 0, Math.PI * 2); x.stroke();
  x.textAlign = "center"; x.textBaseline = "middle";
  const place = (m.zone || m.place || "").slice(0, 6);
  fitFont(x, place, 800, 36 * u, SERIF, r * 1.5); x.fillText(place, 0, -12 * u);
  x.font = `600 ${20 * u}px ${FONT}`; x.fillText(ymd(sh), 0, 30 * u);
  x.restore();
  const L = cx + r + 40 * u, room = o + W - L;
  x.textAlign = "left"; x.textBaseline = "alphabetic"; x.fillStyle = "#3d3a35";
  x.font = `700 ${30 * u}px ${KAI}`; x.fillText(`${d.date}　${d.sky}`, L, top + 60 * u);
  d.lines.forEach((l, i) => { fitFont(x, l, 400, 32 * u, KAI, room); x.fillText(l, L, top + 116 * u + i * 52 * u); });
  x.textAlign = "right"; x.fillStyle = "#8a8378"; x.font = `400 ${22 * u}px ${KAI}`; x.fillText(t.name, o + W, top + foot - 24 * u);
  return cv;
}

// ---- 卡牌: the picture as the art of a collectible card: the character, a cost, a skill, attack and defence;
// how rare by what happened (首領 and 成就 傳說, 升級 and 寶物 史詩...)
const cardOf = (sh, who) => SW.cardText(sh, { m: moment(sh), seed: seedOf(sh), name: frameText(sh, who).name });
function cardBase(img, sh, who, holo) {
  const W = img.naturalWidth, H0 = img.naturalHeight, u = W / 1000, CW = 760 * u, CH = 1060 * u, o = 60 * u;
  const [cv, x] = canvas(CW + o * 2, CH + o * 2);
  const t = frameText(sh, who), c = cardOf(sh, who), seed = seedOf(sh);
  const bg = x.createLinearGradient(0, 0, cv.width, cv.height); bg.addColorStop(0, "#23272e"); bg.addColorStop(1, "#14161a");
  x.fillStyle = bg; x.fillRect(0, 0, cv.width, cv.height);
  const X = o, Y = o, R = 34 * u;
  x.shadowColor = "rgba(0,0,0,.5)"; x.shadowBlur = 30 * u;
  const rim = x.createLinearGradient(X, Y, X + CW, Y + CH); rim.addColorStop(0, c.color); rim.addColorStop(0.5, "#f4f1e8"); rim.addColorStop(1, c.color);
  x.fillStyle = rim; x.beginPath(); x.roundRect(X, Y, CW, CH, R); x.fill(); x.shadowBlur = 0;
  const b = 18 * u, IX = X + b, IY = Y + b, IW = CW - b * 2, IH = CH - b * 2;
  x.fillStyle = "#1c1f24"; x.beginPath(); x.roundRect(IX, IY, IW, IH, R * 0.7); x.fill();
  // the name bar and the cost
  const nameH = 74 * u;
  x.fillStyle = "#2c3038"; x.beginPath(); x.roundRect(IX + 14 * u, IY + 14 * u, IW - 28 * u, nameH, 14 * u); x.fill();
  x.fillStyle = "#f2efe6"; x.textAlign = "left"; x.textBaseline = "middle";
  fitFont(x, t.name, 800, 40 * u, FONT, IW - 160 * u); x.fillText(t.name, IX + 34 * u, IY + 14 * u + nameH / 2);
  const ccx = IX + IW - 58 * u, ccy = IY + 14 * u + nameH / 2, cr = 34 * u;
  const cg = x.createRadialGradient(ccx - cr * 0.3, ccy - cr * 0.3, 2 * u, ccx, ccy, cr); cg.addColorStop(0, "#9fd3ff"); cg.addColorStop(1, "#1f5fa8");
  x.fillStyle = cg; x.beginPath(); x.arc(ccx, ccy, cr, 0, Math.PI * 2); x.fill();
  x.fillStyle = "#fff"; x.textAlign = "center"; x.font = `900 ${36 * u}px ${FONT}`; x.fillText(String(c.cost), ccx, ccy + 2 * u);
  // the art: the middle of the picture, cut to the box
  const AX = IX + 14 * u, AY = IY + 14 * u + nameH + 12 * u, AW = IW - 28 * u, AH = 470 * u;
  const scale = Math.max(AW / W, AH / H0), sw = AW / scale, shh = AH / scale;
  x.save(); x.beginPath(); x.roundRect(AX, AY, AW, AH, 10 * u); x.clip();
  x.drawImage(img, (W - sw) / 2, (H0 - shh) / 2, sw, shh, AX, AY, AW, AH);
  if (holo) {                                                          // 閃卡: a rainbow sheen over the art
    const hg = x.createLinearGradient(AX, AY, AX + AW, AY + AH);
    ["#ff5f6d", "#ffc371", "#7cffcb", "#4facfe", "#c471f5", "#ff5f6d"].forEach((col, i) => hg.addColorStop(i / 5, col));
    x.globalCompositeOperation = "overlay"; x.globalAlpha = 0.45; x.fillStyle = hg; x.fillRect(AX, AY, AW, AH);
    x.globalCompositeOperation = "lighter"; x.globalAlpha = 0.9;
    const r = rng(seed);
    for (let i = 0; i < 26; i++) {
      const sx = AX + r() * AW, sy = AY + r() * AH, s = (4 + r() * 10) * u;
      x.fillStyle = "rgba(255,255,255,.8)"; x.beginPath();
      x.moveTo(sx, sy - s); x.lineTo(sx + s * 0.25, sy - s * 0.25); x.lineTo(sx + s, sy); x.lineTo(sx + s * 0.25, sy + s * 0.25);
      x.lineTo(sx, sy + s); x.lineTo(sx - s * 0.25, sy + s * 0.25); x.lineTo(sx - s, sy); x.lineTo(sx - s * 0.25, sy - s * 0.25); x.closePath(); x.fill();
    }
    x.globalCompositeOperation = "source-over"; x.globalAlpha = 1;
  }
  x.restore();
  x.strokeStyle = c.color; x.lineWidth = 4 * u; x.beginPath(); x.roundRect(AX, AY, AW, AH, 10 * u); x.stroke();
  // the type line and the rarity
  const TY = AY + AH + 14 * u, TH = 56 * u;
  x.fillStyle = "#2c3038"; x.beginPath(); x.roundRect(AX, TY, AW, TH, 12 * u); x.fill();
  x.fillStyle = "#d9d5ca"; x.textAlign = "left"; x.font = `600 ${26 * u}px ${FONT}`; x.fillText(c.type, AX + 20 * u, TY + TH / 2);
  x.textAlign = "right"; x.fillStyle = c.color; x.font = `800 ${26 * u}px ${FONT}`; x.fillText(`◆ ${c.rarity}`, AX + AW - 20 * u, TY + TH / 2);
  // the text box: the skill and a line of flavour
  const BY = TY + TH + 12 * u, BH = IY + IH - 100 * u - BY;
  x.fillStyle = "#ece6d6"; x.beginPath(); x.roundRect(AX, BY, AW, BH, 12 * u); x.fill();
  x.textAlign = "left"; x.textBaseline = "alphabetic"; x.fillStyle = "#2a2520";
  const sk = `【${c.skill.name}】`;
  x.font = `800 ${30 * u}px ${FONT}`; x.fillText(sk, AX + 22 * u, BY + 50 * u);
  const skW = x.measureText(sk).width;
  fitFont(x, c.skill.text, 500, 27 * u, FONT, AW - 44 * u - skW); x.fillText(c.skill.text, AX + 22 * u + skW, BY + 50 * u);
  x.strokeStyle = "rgba(42,37,32,.25)"; x.lineWidth = 1.5 * u; x.beginPath(); x.moveTo(AX + 22 * u, BY + 76 * u); x.lineTo(AX + AW - 22 * u, BY + 76 * u); x.stroke();
  const m = moment(sh), facts = [`出沒：${[m.zone, m.sub].filter(Boolean).join(" · ") || "某個地方"}`, `天候：${{ rain: "雨", snow: "雪", sand: "風沙", night: "夜", day: "晴" }[skyOf(m)]}`];
  x.fillStyle = "#3d372f"; x.font = `500 ${25 * u}px ${FONT}`;
  facts.forEach((f, i) => { fitFont(x, f, 500, 25 * u, FONT, AW - 44 * u); x.fillText(f, AX + 22 * u, BY + 118 * u + i * 38 * u); });
  x.fillStyle = "#5a5248"; fitFont(x, c.flavor, 400, 26 * u, SERIF, AW - 44 * u); x.font = `italic ${x.font}`;
  x.fillText(c.flavor, AX + 22 * u, BY + BH - 22 * u);
  // attack and defence, and the card's own number
  const SY = IY + IH - 56 * u;
  const badge = (bx, label, n, col) => {
    x.fillStyle = col; x.beginPath(); x.roundRect(bx, SY - 30 * u, 150 * u, 60 * u, 30 * u); x.fill();
    x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `800 ${30 * u}px ${FONT}`; x.fillText(`${label} ${n}`, bx + 75 * u, SY + 2 * u);
  };
  badge(AX, "攻", c.atk, "#b8432f"); badge(AX + AW - 150 * u, "防", c.def, "#2f6fb8");
  x.fillStyle = "#8f8a80"; x.textAlign = "center"; x.font = `500 ${20 * u}px ${FONT}`;
  x.fillText(`${ymd(sh)}　No.${String(seed % 1000).padStart(3, "0")}`, X + CW / 2, SY + 2 * u);
  if (holo) {                                                          // and over the whole card, faintly
    const hg = x.createLinearGradient(X, Y + CH, X + CW, Y);
    ["rgba(255,95,109,0)", "rgba(255,195,113,.16)", "rgba(124,255,203,.16)", "rgba(79,172,254,.16)", "rgba(196,113,245,0)"].forEach((col, i) => hg.addColorStop(i / 4, col));
    x.globalCompositeOperation = "screen"; x.fillStyle = hg; x.beginPath(); x.roundRect(X, Y, CW, CH, R); x.fill(); x.globalCompositeOperation = "source-over";
  }
  return cv;
}
function drawCard(img, sh, mode, who) { return cardBase(img, sh, who, false); }
function drawHolo(img, sh, mode, who) { return cardBase(img, sh, who, true); }

const DRAW = { light: [drawWatermark], dark: [drawWatermark], polaroid: [drawPolaroid, drawKraft, drawPlain], poem: [drawPoem, drawInk],
  wuxia: [drawWuxia, drawScroll], hotblood: [drawHotblood, drawFinisher], film: [drawFilm, drawSlide], news: [drawNews, drawPaper, drawExtra],
  drama: [drawDrama, drawFlashback], chill: [drawChill, drawChat], grumpy: [drawGrumpy, drawTimecard], brag: [drawBrag, drawMvp],
  postcard: [drawPostcard, drawTicket], quest: [drawQuest, drawAchievement], wanted: [drawWanted, drawMissing],
  manga: [drawManga, drawNarration], magazine: [drawMagazine, drawTravel], pixel: [drawRpg, drawSave],
  movie: [drawSubtitle, drawPoster], weather: [drawForecast, drawWeatherCard], passport: [drawPassport, drawVisa],
  gfx: [drawGfxPanel, drawGfxCompare, drawBench], vhs: [drawVhs, drawTv], camera: [drawViewfinder, drawCctv],
  diary: [drawDiary, drawJournal], card: [drawCard, drawHolo] };

// The picture in a frame (FRAMES), drawn here in the browser: the picture on the server is never
// changed. Returns an object address of the JPEG.
export async function framed(sh, src, mode, who) {
  const img = await loadImage(src);
  if (document.fonts && document.fonts.load) {            // a face the frame names, loaded before it is used
    await Promise.all([`20px ${SERIF}`, `20px ${KAI}`].map(f => document.fonts.load(f).catch(() => null)));
  }
  const [kind, given] = parseFrame(mode), k = given ?? variantOf(sh, kind), list = DRAW[kind] || DRAW.light;
  const cv = list[k % list.length](img, { ...sh, _k: k }, kind, who);
  const blob = await new Promise(ok => cv.toBlob(ok, "image/jpeg", 0.92));
  return URL.createObjectURL(blob);
}

// Saves the picture (framed or not) as a JPEG named after who, where and when.
export async function download(sh, src, mode, who) {
  const kind = parseFrame(mode)[0];
  const url = kind !== "none" ? await framed(sh, src, mode, who) : src;
  const t = frameText(sh, who), when = new Date(sh.taken_at), pad = n => String(n).padStart(2, "0");
  const zone = (sh.clean && sh.clean.zone_name) || (sh.place && sh.place.zone) || "";
  const name = [t.name, zone, `${when.getFullYear()}${pad(when.getMonth() + 1)}${pad(when.getDate())}-${pad(when.getHours())}${pad(when.getMinutes())}`]
    .filter(Boolean).join("-").replace(/[\\/:*?"<>|\s]+/g, "_") + (kind !== "none" ? "-" + kind : "") + ".jpg";
  const a = el("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
}
