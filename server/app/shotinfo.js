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
// What the viewer shows (畫質, 人物) is remembered in this browser.

const KEY = "adventure-hub-shot-info";
const GFX = [["graphicsShadowQuality", "陰影"], ["graphicsTextureResolution", "材質"], ["graphicsViewDistance", "視距"],
  ["graphicsEnvironmentDetail", "環境"], ["graphicsGroundClutter", "地面雜物"], ["graphicsLiquidDetail", "液體"],
  ["graphicsParticleDensity", "粒子"], ["graphicsSpellDensity", "法術"], ["graphicsSSAO", "SSAO"],
  ["graphicsDepthEffects", "景深"], ["graphicsComputeEffects", "運算效果"], ["graphicsOutlineMode", "外框"],
  ["graphicsProjectedTextures", "投射材質"]];
const POWER = { 0: "法力", 1: "怒氣", 2: "集中值", 3: "能量", 6: "符文能量" };
const WEATHER = { clear: "晴", rain: "雨", snow: "雪", sandstorm: "沙塵暴" };
const CLASS = { WARRIOR: "戰士", PALADIN: "聖騎士", HUNTER: "獵人", ROGUE: "盜賊", PRIEST: "牧師", SHAMAN: "薩滿", MAGE: "法師",
  WARLOCK: "術士", DRUID: "德魯伊", DEATHKNIGHT: "死亡騎士", MONK: "武僧" };
const CLASS_COLOR = { WARRIOR: "#C69B6D", PALADIN: "#F48CBA", HUNTER: "#AAD372", ROGUE: "#E6D94C", PRIEST: "#C9CED6",
  SHAMAN: "#2E8BE6", MAGE: "#3FC7EB", WARLOCK: "#8788EE", DRUID: "#FF7C0A", DEATHKNIGHT: "#C41E3A", MONK: "#00FF98" };
export const FRAMES = [["none", "無"], ["light", "白框"], ["dark", "黑框"]];
const FRAME_KEY = "adventure-hub-shot-frame";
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
      el("div", { class: "si-tiles" }, tile(has(g.graphicsQuality) ? g.graphicsQuality : null, "整體 /10"),
        tile(g.screen_w && g.screen_h ? `${g.screen_w}×${g.screen_h}` : null, "解析度"),
        tile(pct(g.renderScale), "渲染"), tile(mode, "顯示")),
      el("div", { class: "si-grid" },
        GFX.filter(([k]) => has(g[k])).map(([k, n]) => el("div", null, el("span", { text: n }), el("b", { text: g[k] }))),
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
    foot.append(el("span", { class: "si-lab", text: "顯示" }), gfx ? toggle("graphics", "畫質") : null, people ? toggle("character", "人物") : null);
  }
  if (opts.frame) {
    const row = el("div", { class: "si-frames" }, el("span", { class: "si-lab", text: "框架" }));
    for (const [m, t] of FRAMES) {
      const b = el("button", { type: "button", class: "si-tog", text: t, "aria-pressed": String(opts.frame.mode === m) });
      b.addEventListener("click", () => {
        if (opts.frame.mode === m) return;
        opts.frame.mode = m;
        for (const x of row.querySelectorAll(".si-tog")) x.setAttribute("aria-pressed", String(x === b));
        opts.frame.set(m);
      });
      row.append(b);
    }
    const dl = el("button", { type: "button", class: "si-btn", text: "下載" });
    dl.addEventListener("click", async () => { dl.disabled = true; try { await opts.frame.download(); } finally { dl.disabled = false; } });
    row.append(el("span", { class: "si-gap" }), dl);
    foot.append(row);
  }
  if (opts.share) foot.append(el("span", { class: "si-gap" }), opts.share);
  if (foot.children.length) panel.append(foot);
  return panel;
}

// The album's share control: off -> 分享 (makes the link and copies it); on -> the link, 複製 and 停止分享.
// toggle(on) -> a promise of the new address (or null).
export function shareControl(sh, toggle) {
  style();
  const wrap = el("span", { style: "display:contents" });
  const draw = (note) => {
    const btn = el("button", { type: "button", class: "si-btn" + (sh.share ? " on" : ""), text: sh.share ? "已分享" : "分享" });
    const parts = [btn];
    if (sh.share) {
      const url = location.origin + sh.share;
      const input = el("input", { type: "text", readonly: true, value: url, "aria-label": "分享連結" });
      input.addEventListener("focus", () => input.select());
      const copy = el("button", { type: "button", class: "si-btn", text: "複製" });
      copy.addEventListener("click", async () => { try { await navigator.clipboard.writeText(url); copy.textContent = "已複製"; } catch (e) { input.select(); } });
      const open = el("a", { href: url, target: "_blank", rel: "noopener", class: "si-btn", style: "text-decoration:none;font-size:12px;padding:3px 11px;border-radius:99px;background:#2b3440;color:#e6e9ed", text: "開啟" });
      parts.push(el("div", { class: "si-share" }, input, copy, open));
      parts.push(el("div", { class: "si-note", text: (note ? note + " " : "") + "公開圖、地點與畫質；分享中不會被自動刪除。" }));
    }
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const url = await toggle(!sh.share);
        sh.share = url || null;
        let msg = null;
        if (url) { try { await navigator.clipboard.writeText(location.origin + url); msg = "已複製連結。"; } catch (e) { /* shown to copy by hand */ } }
        draw(msg);
      } catch (e) {
        btn.disabled = false;
        alert("分享沒有成功：" + (e.message === "HTTP 403" ? "只有角色的主人可以分享截圖" : e.message));
      }
    });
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
  const gfx = [has(g.graphicsQuality) ? `畫質 ${g.graphicsQuality}/10` : null, g.screen_w && g.screen_h ? `${g.screen_w}×${g.screen_h}` : null,
    has(g.renderScale) && !isNaN(+g.renderScale) ? `渲染 ${Math.round(+g.renderScale * 100)}%` : null].filter(Boolean);
  return {
    name: w.name || "冒險者", level: has(w.level) ? "Lv " + w.level : "",
    sub: [w.race, cls].filter(has).join(" "),
    color: CLASS_COLOR[w.class_file] || CLASS_COLOR[w.class] || "#9aa3ad", mark: (cls || w.name || "冒")[0],
    top: gfx.length ? gfx.join("   ") : (zone || "地點未知"),
    bottom: [gfx.length ? zone : null, xy, date].filter(has).join("   ·   "),
  };
}

// The picture with a bar under it, as a camera app prints its watermark: the character on the left,
// the graphics, place and time on the right, a mark in the class colour between. Everything is sized
// from the picture's width, so a frame looks the same at any resolution. Returns an object address.
export async function framed(sh, src, mode, who) {
  const img = await loadImage(src);
  const W = img.naturalWidth, H0 = img.naturalHeight, bar = Math.round(W * 0.078), pad = Math.round(W * 0.028);
  const light = mode !== "dark";
  const ink = light ? "#1b1d20" : "#f2f3f5", sub = light ? "#8b9097" : "#8f969f", line = light ? "#d9dcdf" : "#3a3f46";
  const cv = document.createElement("canvas");
  cv.width = W; cv.height = H0 + bar;
  const x = cv.getContext("2d");
  x.fillStyle = light ? "#ffffff" : "#121416";
  x.fillRect(0, 0, W, cv.height);
  x.drawImage(img, 0, 0, W, H0);
  const t = frameText(sh, who);
  const mid = H0 + bar / 2;
  x.textBaseline = "alphabetic";
  // left: the character
  const big = Math.round(bar * 0.27), small = Math.round(bar * 0.18);
  x.font = `700 ${big}px ${FONT}`; x.fillStyle = ink; x.textAlign = "left";
  x.fillText(t.name, pad, mid - bar * 0.04);
  const nameW = x.measureText(t.name).width;
  if (t.level) { x.font = `500 ${small}px ${FONT}`; x.fillStyle = sub; x.fillText(t.level, pad + nameW + bar * 0.12, mid - bar * 0.04); }
  x.font = `400 ${small}px ${FONT}`; x.fillStyle = sub;
  if (t.sub) x.fillText(t.sub, pad, mid + bar * 0.26);
  x.font = `700 ${big}px ${FONT}`;
  const leftW = Math.max(nameW + (t.level ? bar * 0.9 : 0), (x.font = `400 ${small}px ${FONT}`, x.measureText(t.sub || "").width));
  // right: graphics or place on top, then place, spot and time; smaller when it would meet the left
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
  // the mark and a thin rule before the right block
  const ruleX = W - pad - rightW - bar * 0.28, r = bar * 0.2, cx = ruleX - bar * 0.28 - r;
  x.strokeStyle = line; x.lineWidth = Math.max(1, W / 1200);
  x.beginPath(); x.moveTo(ruleX, mid - bar * 0.25); x.lineTo(ruleX, mid + bar * 0.25); x.stroke();
  if (cx - r > pad + leftW + bar * 0.3) {
    x.fillStyle = t.color; x.beginPath(); x.arc(cx, mid, r, 0, Math.PI * 2); x.fill();
    x.fillStyle = "#fff"; x.textAlign = "center"; x.textBaseline = "middle"; x.font = `700 ${Math.round(r * 1.05)}px ${FONT}`;
    x.fillText(t.mark, cx, mid + r * 0.05);
  }
  const blob = await new Promise(ok => cv.toBlob(ok, "image/jpeg", 0.92));
  return URL.createObjectURL(blob);
}

// Saves the picture (framed or not) as a JPEG named after who, where and when.
export async function download(sh, src, mode, who) {
  const url = mode && mode !== "none" ? await framed(sh, src, mode, who) : src;
  const t = frameText(sh, who), when = new Date(sh.taken_at), pad = n => String(n).padStart(2, "0");
  const zone = (sh.clean && sh.clean.zone_name) || (sh.place && sh.place.zone) || "";
  const name = [t.name, zone, `${when.getFullYear()}${pad(when.getMonth() + 1)}${pad(when.getDate())}-${pad(when.getHours())}${pad(when.getMinutes())}`]
    .filter(Boolean).join("-").replace(/[\\/:*?"<>|\s]+/g, "_") + (mode && mode !== "none" ? "-" + mode : "") + ".jpg";
  const a = el("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
}
