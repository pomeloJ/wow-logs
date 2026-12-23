// 3D replay of a party session, drawn with three.js (served from this server, see /assets/).
//
// The session is cut into scenes:
//   field   — a stretch with recorded positions on one map: the map image is the ground (or a
//             made-up meadow when there is no image) and everyone walks where they really walked;
//   virtual — a stretch without positions (inside an instance, the game gives none): a made-up
//             dungeon corridor (or a forest road outside), the party walks it and stops to fight.
// Time is warped: walking goes by fast, fighting slower, a boss fight slowest, so the fights can
// be followed. When the combat log was recorded, every hit, miss and heal in it is played as it
// happened (who, on whom, with what, for how much); otherwise the party just fights each kill.
// What stands where at a moment follows from the replay time alone, so the slider can jump
// anywhere; attacks, bursts and floating numbers are fired only while playing forward.
// Being in the group is not being there: a member is drawn only around the moments the game
// placed them on the recorder's map or the combat log saw them act.
// The files: replay.js (this: the session as scenes, the player, the camera), scenery.js (ground,
// sky, trees, sights, the dungeon), figures.js (people and beasts), themes.js (how each place and
// boss looks, as data).
import * as THREE from "./three.module.min.js";
import * as S from "./scenery.js";
import * as F from "./figures.js";
import { FORMS, VEILS } from "./figures.js";
import * as TH from "./themes.js";

const GAP = 3 * 60 * 1000;                 // ms between position samples that is a break, not a walk
const MELEE = new Set(["WARRIOR", "ROGUE", "PALADIN", "DRUID", "SHAMAN"]);
const CONTINENT = { 1414: "卡林多", 1415: "東部王國" };
const SCHOOL = { 1: "#f4efe6", 2: "#ffe680", 4: "#ff8a3c", 8: "#7dff6a", 16: "#8fd8ff", 32: "#b98cff", 64: "#ff8ff0" };
const MISS = { MISS: "未擊中", DODGE: "閃躲", PARRY: "招架", BLOCK: "格擋", RESIST: "抵抗", IMMUNE: "免疫", ABSORB: "吸收", EVADE: "閃避", DEFLECT: "偏斜", REFLECT: "反射" };
const WEAPON = { WARRIOR: "sword", PALADIN: "mace", ROGUE: "dagger", SHAMAN: "mace", DRUID: "staff", HUNTER: "bow", MAGE: "staff", WARLOCK: "staff", PRIEST: "staff" };
const ORB = { DRUID: 0x7dff6a, MAGE: 0x8fd8ff, WARLOCK: 0xb98cff, PRIEST: 0xffe680 };
// what the combat log tells besides blows: enemies held (and as what), and casts worth a word
const CC = { "變形術": "sheep", "冰凍陷阱": "ice", "休眠": "ice", "束縛亡靈": "ice", "悶棍": "ice", "冰霜新星": "snare", "糾纏根鬚": "snare" };
const NOTES = [[/^(法術反制|腳踢|拳擊|盾擊|地震術|沉默)$/, "⚡", "stop"], [/^(復活|復活術|救贖|先祖之魂|起死回生)$/, "✚", "res"], [/繃帶$|^急救$/, "🩹", "rest"], [/藥水$/, "🧪", "potion"],
  [/^造水術$/, "💧", "rest"], [/^造食術$/, "🍞", "rest"], [/^(秘法智慧|野性印記|荊棘術|真言術|堅韌禱言|精神禱言|.+祝福|魔甲術|冰甲術)/, "✨", "buff"]];
const DRINK = /^(喝水|飲水|進食|食物|飲料|飲用)/;
const noteOf = spell => NOTES.find(n => n[0].test(spell || ""));
const T = s => new Date(s).getTime();
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const lerp = (a, b, f) => a + (b - a) * f;
const hash = str => { let h = 2166136261; for (const c of String(str)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };
function rng(seed) { let s = seed >>> 0 || 1; return () => { s ^= s << 13; s >>>= 0; s ^= s >> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; }; }
const clock = t => new Date(t).toLocaleTimeString("zh-TW", { hour12: false });
const schoolColor = s => { if (!s) return SCHOOL[1]; for (const b of [4, 16, 32, 8, 2, 64, 1]) if (s & b) return SCHOOL[b]; return SCHOOL[1]; };
const fmt = n => n >= 10000 ? (n / 10000).toFixed(1) + " 萬" : Math.round(n).toLocaleString();
const lowerBound = (list, v, key) => { let lo = 0, hi = list.length; while (lo < hi) { const m = (lo + hi) >> 1; if (key(list[m]) <= v) lo = m + 1; else hi = m; } return lo; };

// ------------------------------------------------------------------ the combat log rows
function parseHits(json, me) {
  if (!json || !Array.isArray(json.columns) || !Array.isArray(json.rows)) return [];
  const ix = Object.fromEntries(json.columns.map((c, i) => [c, i]));
  const out = [];
  for (const r of json.rows) {
    const way = r[ix.way];
    const sp = r[ix.spell];
    if (way === "aura") { if (!FORMS[sp] && !VEILS[sp] && !CC[sp] && !DRINK.test(sp || "")) continue; }      // shapes, stealth, holds, drinking
    else if (way === "cast") { if (!noteOf(sp)) continue; }
    else if (way !== "out" && way !== "in" && way !== "heal" && way !== "death") continue;
    out.push({ t: r[ix.ts], way, who: r[ix.who] || me, pet: !!r[ix.pet], unit: r[ix.unit], enemy: r[ix.enemy], guid: r[ix.guid],
      spell: r[ix.spell], school: r[ix.school], kind: r[ix.kind], amount: +r[ix.amount] || 0, over: r[ix.overkill], crit: !!r[ix.crit], miss: r[ix.miss], inst: ix.inst != null ? r[ix.inst] : null });
  }
  out.sort((a, b) => a.t - b.t);
  return out;
}

// Where the units of a fight stood, from the combat log: on many lines the game says where one unit on the
// line was (world yards, x north and y west, and which way it faced). Whose place it is is told by its id;
// a player's or a pet's id is matched to a name by the lines it mostly comes with (its own hits and casts,
// the hits it takes). Returns { heroes: name -> samples, pets: owner -> samples, mobs: id -> samples,
// anchor: the recorder's own place, smoothed over a quarter of a minute, bouts }, samples being [{ t, x, y, f }].
// A bout is a stretch the recorder's place is known without a break: { a, b, n, w }, n and w being the way
// (north, west) from where the party stood in it to where the monsters stood, for scenes that have no north.
function parsePlaces(json, me, from, to) {
  if (!json || !Array.isArray(json.columns) || !Array.isArray(json.rows)) return null;
  const ix = Object.fromEntries(json.columns.map((c, i) => [c, i]));
  if (ix.p_guid == null || ix.x == null || ix.y == null) return null;
  const units = new Map(), votes = new Map();
  for (const r of json.rows) {
    const id = r[ix.p_guid], t = r[ix.ts], x = r[ix.x], y = r[ix.y];
    if (!id || typeof x !== "number" || typeof y !== "number" || t < from || t > to) continue;
    let list = units.get(id); if (!list) units.set(id, list = []);
    const last = list[list.length - 1];
    if (!last || t - last.t >= 200) list.push({ t, x, y, f: +r[ix.facing] || 0 });
    const kind = id.startsWith("Player-") ? 0 : id.startsWith("Pet-") ? 1 : 2, way = r[ix.way];
    if (kind < 2 && (way === "out" || way === "cast" || way === "in") && !!r[ix.pet] === (kind === 1)) {
      let v = votes.get(id); if (!v) votes.set(id, v = new Map());
      const who = r[ix.who] || me; v.set(who, (v.get(who) || 0) + 1);
    }
  }
  const heroes = new Map(), pets = new Map(), mobs = new Map();
  for (const [id, list] of units) {
    list.sort((a, b) => a.t - b.t);
    const v = votes.get(id);
    if (!v) { if (!id.startsWith("Player-") && !id.startsWith("Pet-")) mobs.set(id, list); continue; }
    const name = [...v].sort((a, b) => b[1] - a[1])[0][0], into = id.startsWith("Pet-") ? pets : heroes;
    into.set(name, into.has(name) ? into.get(name).concat(list).sort((a, b) => a.t - b.t) : list);
  }
  const own = heroes.get(me);
  if (!own || own.length < 2) return null;
  const anchor = []; let lo = 0, hi = 0, sx = 0, sy = 0;              // the mean of the recorder's places within 8 seconds either side
  for (const p of own) {
    while (hi < own.length && own[hi].t <= p.t + 8000) { sx += own[hi].x; sy += own[hi].y; hi++; }
    while (own[lo].t < p.t - 8000) { sx -= own[lo].x; sy -= own[lo].y; lo++; }
    anchor.push({ t: p.t, x: sx / (hi - lo), y: sy / (hi - lo), f: 0 });
  }
  const bouts = [];
  for (const p of own) { const last = bouts[bouts.length - 1]; if (last && p.t - last.b <= 12000) last.b = p.t; else bouts.push({ a: p.t, b: p.t, us: [0, 0, 0], them: [0, 0, 0], face: [0, 0] }); }
  const into = (list, key) => { for (const p of list) { const i = lowerBound(bouts, p.t, q => q.a) - 1, q = bouts[i]; if (q && p.t <= q.b) { q[key][0] += p.x; q[key][1] += p.y; q[key][2]++; } } };
  for (const list of heroes.values()) into(list, "us");
  for (const list of mobs.values()) into(list, "them");
  for (const p of own) { const q = bouts[lowerBound(bouts, p.t, x => x.a) - 1]; if (q) { q.face[0] += Math.cos(p.f); q.face[1] += Math.sin(p.f); } }
  for (const q of bouts) {
    let n = q.them[2] ? q.them[0] / q.them[2] - q.us[0] / q.us[2] : 0, w = q.them[2] ? q.them[1] / q.them[2] - q.us[1] / q.us[2] : 0;
    if (Math.hypot(n, w) < 0.8) { n = q.face[0]; w = q.face[1]; }           // all on one spot: the way the recorder mostly faced
    const l = Math.hypot(n, w); q.n = l > 1e-6 ? n / l : 1; q.w = l > 1e-6 ? w / l : 0; delete q.us; delete q.them; delete q.face;
  }
  return { heroes, pets, mobs, anchor, bouts };
}
// A unit's place at a moment: between two samples no more than `gap` apart, else the nearer one if within `hold`.
function placeAt(list, t, gap, hold) {
  if (!list || !list.length) return null;
  const i = lowerBound(list, t, p => p.t), a = list[i - 1], b = list[i];
  if (a && b && b.t - a.t <= gap) {
    const k = (t - a.t) / Math.max(1, b.t - a.t); let df = (b.f - a.f) % (Math.PI * 2); if (df > Math.PI) df -= Math.PI * 2; if (df < -Math.PI) df += Math.PI * 2;
    return [lerp(a.x, b.x, k), lerp(a.y, b.y, k), a.f + df * k];
  }
  const n = !a ? b : !b ? a : t - a.t <= b.t - t ? a : b;
  return Math.abs(n.t - t) <= hold ? [n.x, n.y, n.f] : null;
}

// ------------------------------------------------------------------ the session as scenes and events
// Narration lines as the replay tells them. An aside (a line about no moment in particular: background, a
// number, a word on the game) is moved into the silence between the lines around it, the asides of one
// silence spread evenly over it. A silence too short for its asides still has them all, closer together: the
// lines are told one after another and the replay waits for each (a narration is told end to end, no line left out).
// Lines are {r, by, text, aside}.
function spread(lines, total) {
  const need = l => 1 + l.text.length / 5.2;                        // seconds a line takes to say, and a breath
  const out = [];
  for (let i = 0; i < lines.length;) {
    if (!lines[i].aside) { out.push(lines[i++]); continue; }
    let j = i; while (j < lines.length && lines[j].aside) j++;
    const prev = out[out.length - 1], run = lines.slice(i, j);
    const lo = prev ? prev.r : 0, hi = j < lines.length ? lines[j].r : total;
    const b = Math.max(lo, hi - 0.5), a = Math.min(prev ? Math.max(prev.r + need(prev), prev.by || 0) : 0.5, b);
    const sum = run.reduce((n, l) => n + need(l), 0);
    if (sum <= b - a + 2) {
      const slack = Math.max(0, b - a - sum) / (run.length + 1); let at = a;
      for (const l of run) { at += slack; l.r = at; l.by = null; at += need(l); out.push(l); }
    } else run.forEach((l, k) => { l.r = a + (b - a) * k / run.length; l.by = null; out.push(l); });   // no room: evenly, each waited for
    i = j;
  }
  return out;
}

function model(d, ctx, hitsJson) {
  const N = ctx.name, me = d.owner.name;
  const S = T(d.started_at), E = d.ended_at ? T(d.ended_at) : Date.now();
  const short = u => typeof u === "string" ? u.split("-")[0] : u;
  // who was in the group when: [from, to] in ms; the recorder throughout
  const seen = new Set(), roster = [];
  for (const m of [{ name: me, class: d.owner.class, owner: true }, ...d.members]) {
    if (!m.name || seen.has(m.name)) continue;
    seen.add(m.name);
    const spans = m.owner || !Array.isArray(m.spans) || !m.spans.length ? [[-Infinity, Infinity]]
      : m.spans.map(([a, b]) => [a ? T(a) : -Infinity, b ? T(b) : Infinity]);
    const pt = m.owner ? d.owner_looks && d.owner_looks.pet : m.pet;                 // the pet they had, when the addon said (0.4.3 on)
    roster.push({ name: m.name, cls: m.class, owner: !!m.owner, color: ctx.color[m.class] || "#cfc6b8", spans, petKind: pt && pt.family || null });
  }
  roster.sort((a, b) => (MELEE.has(b.cls) - MELEE.has(a.cls)) || (b.owner - a.owner));
  const inParty = new Set(roster.map(p => p.name));

  const hits = parseHits(hitsJson, me).filter(h => h.t >= S - 60000 && h.t <= E + 60000);
  const hasHits = hits.some(h => h.way === "out" || h.way === "in");
  // who was shape-shifted (or hidden) when: {name: [[from, to, form], ...]}
  // One shape at a time: the log often has a shape's start with no end, and a new shape ends the one before
  // (stealth and the like are worn over a shape, and kept apart). An end with no start is a shape held from
  // before the session, only while nothing else of that one was seen.
  const forms = {}, open = {}, formSeen = new Set();
  const close = (who, key, t) => { const id = who + "|" + key; if (open[id] == null) return; (forms[who] = forms[who] || []).push([open[id], t, key]); delete open[id]; };
  for (const h of hits) {
    if (h.way !== "aura") continue;
    const key = FORMS[h.spell] || VEILS[h.spell], id = h.who + "|" + key;
    if (!key) continue;
    if (h.kind === "APPLIED") {
      if (FORMS[h.spell]) for (const k of Object.keys(open)) { const [w, other] = k.split("|"); if (w === h.who && other !== key && !Object.values(VEILS).includes(other)) close(w, other, h.t); }
      if (open[id] == null) open[id] = h.t;
    } else if (h.kind === "REMOVED") {
      if (open[id] != null) close(h.who, key, h.t);
      else if (!formSeen.has(id)) (forms[h.who] = forms[h.who] || []).push([S - 60000, h.t, key]);
    }
    formSeen.add(id);
  }
  for (const [id, a] of Object.entries(open)) { const [who, key] = id.split("|"); (forms[who] = forms[who] || []).push([a, E + 60000, key]); }

  // ---- kills recorded by the addon, with the name and the place where it happened
  const queue = list => { const m = new Map(); for (const x of list) { const k = Math.round(x.t / 1000); if (!m.has(k)) m.set(k, []); m.get(k).push(x); }
    return t => { for (const k of [0, -1, 1, -2, 2]) { const q = m.get(Math.round(t / 1000) + k); if (q && q.length) return q.shift(); } return null; }; };
  const named = queue(d.timeline.filter(e => e.type === "MOB_KILLED").map(e => ({ ...e, t: T(e.timestamp) })));
  const placed = queue(d.marks.filter(k => k.type === "MOB_KILLED" && k.t).map(k => ({ ...k, t: T(k.t) })));
  const encounters = (d.encounters || []).filter(e => e.timestamp).map(e => ({ name: e.name || "首領", end: T(e.timestamp), start: T(e.timestamp) - (e.duration || 60) * 1000, success: e.success, raw: e }));

  // ---- monsters: one per enemy in the combat log, then one per kill the log did not cover
  const byGuid = new Map();
  for (const h of hits) {
    // a guid of zeros is no one: harm with no source the game names (a burning patch, a falling log...). Taken as
    // one monster it would stand there from its first hit to its last, across the whole dungeon, and the party would wait on it
    if ((h.way !== "out" && h.way !== "in") || !h.guid || /^0+$/.test(h.guid) || inParty.has(short(h.enemy))) continue;
    let m = byGuid.get(h.guid);
    if (!m) { const pvp = h.guid.startsWith("Player-");            // another player fought: not a monster
      byGuid.set(h.guid, m = { guid: h.guid, name: pvp ? short(h.enemy) : h.enemy, pvp, first: h.t, last: h.t, kill: null, by: null, total: 0, dmg: [], logged: true }); }
    m.last = h.t; h.mob = m;
    if (h.way === "in") { m.ins = (m.ins || 0) + 1; if (h.school > 1) { m.sch = m.sch || {}; m.sch[h.school] = (m.sch[h.school] || 0) + 1; } }
    if (h.way === "out") { m.total += h.amount; m.dmg.push([h.t, m.total]); if (!m.big || h.amount > m.big.amount) m.big = h; if (h.over != null && h.over >= 0 && m.kill == null) { m.kill = h.t; m.by = h.who; } }
  }
  const monsters = [...byGuid.values()];
  const held = {};                                                 // sheeped, frozen, rooted: when
  for (const h of hits) {
    if (h.way !== "aura" || !CC[h.spell]) continue;
    const m = byGuid.get(h.guid), id = h.guid + h.spell; if (!m) continue;
    if (h.kind === "APPLIED") held[id] = h.t; else if (h.kind === "REMOVED" && held[id] != null) { (m.cc = m.cc || []).push([held[id], h.t, CC[h.spell]]); delete held[id]; }
  }
  const kills = (d.kill_times || []).map(T);
  const covered = new Set();
  for (const t of kills) {
    let best = null;
    for (const m of monsters) if (Math.abs((m.kill ?? m.last) - t) < 3500 && (!best || Math.abs((m.kill ?? m.last) - t) < Math.abs((best.kill ?? best.last) - t))) best = m;
    if (best) { covered.add(t); if (best.kill == null) best.kill = t; }
  }
  const fight = clamp((d.pace && d.pace.avg_fight_seconds) || 8, 3, 25) * 1000;
  for (const t of kills) {
    if (covered.has(t) || encounters.some(e => Math.abs(e.end - t) < 4000)) continue;
    monsters.push({ guid: null, name: null, first: t - fight, last: t, kill: t, by: null, total: 0, dmg: [], logged: false });
  }
  for (const m of monsters) {
    if (m.kill != null) { const n = named(m.kill); if (n) { m.name = m.name || n.monster_name; m.by = m.by || n.killed_by; } m.at = placed(m.kill); }
    m.spawn = m.first - 800; m.end = m.kill ?? m.last + 2500;
  }
  for (const e of encounters) {                                   // the boss: the enemy hit hardest in the fight
    const inside = monsters.filter(m => m.logged && m.first < e.end && m.last > e.start);
    let boss = inside.find(m => m.name === e.name) || inside.sort((a, b) => b.total - a.total)[0];
    if (!boss) { boss = { guid: null, name: e.name, first: e.start, last: e.end, kill: e.success ? e.end : null, total: 0, dmg: [], logged: false, spawn: e.start, end: e.end + (e.success ? 0 : 2500) }; monsters.push(boss); }
    boss.boss = true; boss.enc = e; boss.title = e.name;
    boss.spawn = Math.min(boss.spawn, e.start - 1500);              // there from the start of the fight, not from the first blow logged
    const magic = Object.entries(boss.sch || {}).sort((a, b) => b[1] - a[1])[0];          // the damage it dealt most, if not plain blows
    boss.school = magic && magic[1] >= (boss.ins || 1) * 0.2 ? +magic[0] : 0;
    if (e.success && boss.kill == null) { boss.kill = e.end; boss.end = e.end; }
    if (!e.success) boss.fled = true;
  }
  monsters.sort((a, b) => a.spawn - b.spawn);

  // ---- events for the ticker and the bursts
  const events = [];
  for (const m of monsters) {
    if (m.kill != null) events.push({ t: m.kill, kind: m.boss ? "boss" : "kill", m,
      text: m.boss ? `擊敗首領 ${m.title}！` : (m.pvp ? `擊敗玩家 ${m.name}` : `擊殺 ${m.name || "怪物"}`) + (m.by && m.by !== me ? `（${N(m.by)}）` : "") });
    else if (m.boss) events.push({ t: m.end, kind: "wipe", m, text: `首領戰失敗：${m.title}` });
    if (m.pvp) events.push({ t: m.first, kind: "pvp", m, text: `⚔ 遭遇敵對玩家 ${m.name}` });
    if (m.boss) events.push({ t: m.enc.start, kind: "pull", m, text: `首領戰開始：${m.title}` });
  }
  let best = null;                                                 // the hardest hit of the session gets its moment
  for (const h of hits) if (h.way === "out" && h.mob && inParty.has(h.who) && (!best || h.amount > best.amount)) best = h;
  if (best && best.amount > 0) events.push({ t: best.t, kind: "best", who: best.who, m: best.mob, text: `本場最強一擊：${N(best.who)} 的 ${best.spell || "攻擊"} ${fmt(best.amount)}` });
  const said = {};                                                 // casts worth a word: quiet ones only float over the caster
  for (const h of hits) {
    if (h.way !== "cast" || !inParty.has(h.who)) continue;
    const n = noteOf(h.spell), id = h.who + n[2];
    if (said[id] != null && h.t - said[id] < (n[2] === "buff" ? 25000 : 6000)) continue;
    said[id] = h.t;
    events.push({ t: h.t, kind: "note", sub: n[2], who: h.who, m: byGuid.get(h.guid), icon: n[1], spell: h.spell, quiet: n[2] !== "res", text: `${N(h.who)} 施放${h.spell}` });
  }
  for (const h of hits) if (h.way === "death" && !h.pet && inParty.has(h.who)) events.push({ t: h.t, kind: "death", who: h.who, text: `${N(h.who)} 倒下了` });
  for (const h of d.highlights) {
    if (!h.timestamp) continue;
    const t = T(h.timestamp);
    if (h.type === "LEVEL_UP") events.push({ t, kind: "level", who: me, text: `${N(me)} 升到 ${h.level} 級！` });
    else if (h.type === "GROUP_MEMBER_LEVEL_UP") events.push({ t, kind: "level", who: h.name, text: `${N(h.name)} 升到 ${h.level} 級！` });
    else if (h.type === "PLAYER_DIED" || h.type === "PARTY_MEMBER_DIED") {
      const who = h.type === "PLAYER_DIED" ? me : h.name;
      if (!events.some(e => e.kind === "death" && e.who === who && Math.abs(e.t - t) < 10000)) events.push({ t, kind: "death", who, text: `${N(who)} 倒下了` });
    }
    else if (h.type === "INSTANCE_ENTERED") events.push({ t, kind: "enter", text: `進入 ${h.name || "副本"}`, name: h.name });
    else if (h.type === "ACHIEVEMENT_EARNED") events.push({ t, kind: "achieve", who: me, text: `成就：${h.name || ""}` });
  }
  for (const e of d.timeline) {
    const t = T(e.timestamp);
    if (e.type === "SKILL_UP") { const x = /你的(.+?)技能提高到了?\s*(\d+)/.exec(e.text || ""); if (x) events.push({ t, kind: "note", sub: "skill", who: me, icon: "📈", spell: `${x[1]} ${x[2]}`, quiet: true, text: e.text }); }
    else if (e.type === "QUEST_ACCEPTED" && e.quest_name) events.push({ t, kind: "note", sub: "quest", who: me, icon: "❗", spell: e.quest_name, text: `接受任務 ${e.quest_name}` });
    if (e.type === "ITEM_LOOTED" && e.item_name) events.push({ t, kind: "loot", who: me, text: `拾取 ${e.item_name}` + (e.count > 1 ? ` ×${e.count}` : "") });
    else if (e.type === "QUEST_COMPLETED") events.push({ t, kind: "quest", who: me, text: `完成任務 ${e.quest_name || ""}` });
  }
  for (const p of roster) {                                        // comings and goings, from the spans: a part's spans are the
    for (const [a, b] of p.spans) {                                // whole group's, and one outside the part does not stretch its last scene
      if (isFinite(a) && a > S + 1000 && a <= E) events.push({ t: a, kind: "join", who: p.name, text: `${N(p.name)} 加入隊伍` });
      if (isFinite(b) && b >= S && b <= E) events.push({ t: b, kind: "leave", who: p.name, text: `${N(p.name)} 離開隊伍` });
    }
  }
  events.sort((a, b) => a.t - b.t);

  // ---- position runs, one map at a time
  const own = [];
  for (const m of d.maps) for (const p of m.points) own.push({ t: T(p[0]), x: p[1], y: p[2], map: m.map_id });
  own.sort((a, b) => a.t - b.t);
  const flights = []; let flew = null;                             // on a flight path: from the timeline
  for (const e of d.timeline) { if (e.type === "FLIGHT_STARTED") flew = e; else if (e.type === "FLIGHT_ENDED" && flew) { flights.push([T(flew.timestamp), T(e.timestamp), flew.zone_name, e.zone_name]); flew = null; } }
  // ---- the dead: lying where they fell until they rise there; or, the spirit let go, a ghost that is suddenly at the
  // graveyard and runs back. The game's own word for it is taken first (the addon writes it down from 0.4.2). Without
  // it the positions tell: the dead do not move, so the first move after a death is either a walk (risen on the spot)
  // or a leap no one could run (the graveyard).
  const walks = { [me]: own }, fates = [], stays = {};
  for (const m of d.maps) for (const [name, list] of Object.entries(m.members || {})) if (name !== me)
    (walks[name] = walks[name] || []).push(...list.filter(p => typeof p[2] === "number").map(p => ({ t: T(p[0]), x: p[1], y: p[2], map: m.map_id })));
  for (const [name, pts] of Object.entries(walks)) if (name !== me) pts.sort((a, b) => a.t - b.t);
  const apartOf = (a, b) => a.map !== b.map ? 1e9 : Math.hypot(a.x - b.x, (a.y - b.y) * 0.667);
  const told = d.timeline.map(e => ({ t: T(e.timestamp), who: /^PARTY_MEMBER_/.test(e.type) ? e.name : me,
    what: e.type === "SPIRIT_RELEASED" || e.type === "PARTY_MEMBER_RELEASED" ? "gone" : e.type === "PLAYER_REVIVED" || e.type === "PARTY_MEMBER_REVIVED" ? "up" : null })).filter(x => x.what);
  const deaths = events.filter(e => e.kind === "death");
  for (const e of deaths) {
    const till = Math.min(Infinity, ...deaths.filter(x => x.who === e.who && x.t > e.t).map(x => x.t));
    const said = (what, within) => told.find(x => x.what === what && x.who === e.who && x.t > e.t && x.t < till && x.t - e.t <= within) || null;
    const gone = said("gone", 8 * 60000), up = said("up", 40 * 60000);
    const pts = walks[e.who] || [];
    const legs = [];                                               // how fast this one goes on foot, on the map of the death
    const pace = (a, b) => apartOf(a, b) / Math.max(1, (b.t - a.t) / 1000);
    const i = lowerBound(pts, e.t, p => p.t);
    let c = pts[i - 1] && e.t - pts[i - 1].t < 60000 ? i - 1 : -1;
    for (let k = 1; k < pts.length; k++) { const a = pts[k - 1], b = pts[k];
      if (a.map === (pts[Math.max(c, 0)] || a).map && b.map === a.map && b.t - a.t <= 60000 && !flights.some(([f0, f1]) => b.t > f0 && a.t < f1)) { const v = pace(a, b); if (v > 0.03) legs.push(v); } }
    legs.sort((a, b) => a - b);
    const leap = legs.length >= 5 ? Math.max(3 * legs[legs.length >> 1], 0.3) : 1.5;
    if (pts[i] && pts[i].t - e.t < 20000 && (!gone || pts[i].t < gone.t) && (c < 0 || (pts[i].map === pts[c].map && pace(pts[c], pts[i]) < leap))) c = i;   // the sample after the death: where the body lies
    const body = c >= 0 ? pts[c] : null;
    let k = -1;                                                    // the first sample after the spirit left the body
    if (gone) k = Math.max(c + 1, lowerBound(pts, gone.t, p => p.t));
    else if (body) {
      k = c + 1; while (k < pts.length && pts[k].t - e.t < 8 * 60000 && apartOf(pts[k], body) <= 0.5) k++;
      const b = pts[k], prev = pts[k - 1], moved = !!b && b.t - e.t < 8 * 60000 && b.t - prev.t <= 60000;
      if (!moved || (b.map === prev.map && pace(prev, b) < leap)) {                 // lay still, or walked off: risen on the spot
        if (up || moved) fates.push({ who: e.who, t: e.t, up: up ? up.t : Math.max(e.t + 2500, prev.t) });   // neither: as before, up after half a minute
        continue; }
    } else { if (up) fates.push({ who: e.who, t: e.t, up: up.t }); continue; }
    const b = pts[k] || null, left = gone ? gone.t : b.t;
    let end = up && up.t > left ? up.t : null;
    const seen = end == null && !!body;                            // not told: back within reach of the body is alive again
    if (seen) for (let j = k + 1; j < pts.length && pts[j].t - left < 10 * 60000; j++) if (apartOf(pts[j], body) < 4) {
      let last = pts[j]; while (pts[j + 1] && pts[j + 1].t - last.t < 30000 && apartOf(pts[j + 1], body) < apartOf(last, body) - 0.3) last = pts[++j];
      end = last.t; break; }
    if (body) {                                                    // the body does not slide to the graveyard: there until the leap
      const prev = pts[k - 1], add = [{ t: left - 1, x: prev.x, y: prev.y, map: prev.map }];
      if (gone && b && b.t > left && b.t - left <= 60000) add.push({ t: left, x: b.x, y: b.y, map: b.map });   // and the ghost is there at once
      pts.splice(k, 0, ...add);
      if (e.who !== me) for (const h of add) ((stays[h.map] = stays[h.map] || {})[e.who] = stays[h.map][e.who] || []).push([new Date(h.t).toISOString(), h.x, h.y]);
    }
    fates.push({ who: e.who, t: e.t, up: left, ghost: [left, end != null ? end : left + 20000], body: body ? { x: body.x, y: body.y, map: body.map } : null });
    events.push({ t: left, kind: "note", sub: "ghost", who: e.who, icon: "👻", spell: "釋放靈魂", text: body ? `${N(e.who)} 的靈魂從墓地跑回屍體` : `${N(e.who)} 釋放了靈魂` });
    if (end != null) events.push({ t: end, kind: "note", sub: "res", who: e.who, icon: "✨", spell: "復活", text: seen ? `${N(e.who)} 回到屍體旁，復活了` : `${N(e.who)} 復活了` });
  }
  if (fates.some(f => f.ghost)) events.sort((a, b) => a.t - b.t);
  let runs = [];
  for (const p of own) {
    if (flights.some(([a, b]) => p.t > a && p.t < b)) continue;       // the maps flown over are not walked
    let r = runs[runs.length - 1];
    if (!r || r.map !== p.map || p.t - r.pts[r.pts.length - 1].t > GAP) { r = { map: p.map, pts: [] }; runs.push(r); }
    r.pts.push(p);
  }
  if (runs.some(r => r.pts.length > 1)) runs = runs.filter(r => r.pts.length > 1);
  for (const f of flights) runs.push({ flight: f, pts: [{ t: f[0] }, { t: f[1] }] });
  runs.sort((a, b) => a.pts[0].t - b.pts[0].t);

  // ---- scenes: runs, and the stretches between them that had something happen
  const busy = (a, b) => events.some(e => e.t > a && e.t <= b && e.kind !== "join" && e.kind !== "leave") || monsters.some(m => m.end > a && m.spawn < b);
  const instanceAt = (a, b) => {
    const e = events.find(x => x.kind === "enter" && x.t >= a - 120000 && x.t <= b);
    if (e) return e.name;
    if (encounters.some(x => x.end > a && x.end <= b) || !runs.length) return d.instances[0] || (encounters.length ? "副本" : null);
    return null;
  };
  const scenes = [];
  const virtual = (a, b) => {
    const zone = (d.timeline.find(e => e.zone_name && T(e.timestamp) >= a && T(e.timestamp) <= b) || {}).zone_name;
    // the combat log says which of the game's maps a unit stood on: 0, 1 and 530 are the open world, any other is inside
    const inside = hits.some(x => x.inst > 1 && x.inst !== 530 && x.t >= a && x.t <= b);
    const inst = instanceAt(a, b) || (inside ? zone || d.zones[0] || "副本" : null);
    scenes.push({ kind: "virtual", theme: inst ? "dungeon" : "wild", name: inst || zone || d.zones[0] || "野外", t0: a, t1: b });
  };
  let cursor = Math.min(S, own.length ? own[0].t : S, events.length ? events[0].t : S, monsters.length ? monsters[0].spawn : S);
  for (const r of runs) {
    const a = r.pts[0].t, b = r.pts[r.pts.length - 1].t;
    const last = scenes[scenes.length - 1];
    if (a - cursor > 60000 && busy(cursor, a)) virtual(cursor, a);
    else if (last && a - cursor <= 60000) last.t1 = a;
    const prev = scenes[scenes.length - 1];
    if (r.flight) scenes.push({ kind: "virtual", theme: "flight", name: `飛行${r.flight[2] && r.flight[3] ? `：${r.flight[2]} → ${r.flight[3]}` : ""}`, t0: a, t1: b });
    else if (prev && prev.kind === "field" && prev.map === r.map && !busy(prev.t1, a)) { prev.t1 = b; prev.pts.push(...r.pts); }
    else scenes.push({ kind: "field", map: r.map, t0: scenes.length || a - cursor > 60000 ? a : cursor, t1: b, pts: r.pts.slice() });
    cursor = b;
  }
  const end = Math.max(E, events.length ? events[events.length - 1].t : E);
  if (end - cursor > 60000 && busy(cursor, end)) virtual(cursor, end);
  else if (scenes.length) scenes[scenes.length - 1].t1 = Math.max(scenes[scenes.length - 1].t1, Math.min(end, cursor + 60000));
  for (const s of scenes) if (s.t1 - s.t0 < 1000) s.t1 = s.t0 + 1000;
  // the way to an instance's door can be where the game names no zone, only the continent (Gnomeregan's outer halls):
  // a stretch there with fighting, the instance entered at its end, is drawn as that instance and joined to it
  for (let i = 0; i < scenes.length; i++) {
    const s = scenes[i];
    if (s.kind !== "field" || !CONTINENT[s.map]) continue;
    const e = events.find(x => x.kind === "enter" && x.name && x.t >= s.t0 && x.t <= s.t1 + 120000);
    if (!e || !monsters.some(m => m.end > s.t0 && m.spawn < s.t1)) continue;
    const n = scenes[i + 1], joined = n && n.kind === "virtual" && n.theme === "dungeon" && n.name === e.name;
    scenes.splice(i, joined ? 2 : 1, { kind: "virtual", theme: "dungeon", name: e.name, t0: s.t0, t1: joined ? n.t1 : s.t1 });
  }
  for (const s of scenes) {                                        // how the place looks
    if (s.kind === "virtual" && s.theme === "dungeon") { s.look = TH.dungeonTheme(s.name); if (s.look.biome) s.biome = s.look.biome; }   // open to the sky: drawn as land
    else s.biome = TH.biomeOf(s.kind === "field" ? (d.maps.find(m => m.map_id === s.map) || {}).name : s.name, s.theme === "flight" || (s.kind === "field" && !!CONTINENT[s.map]));
  }

  // ---- who was really with the recorder: around the moments the game placed them on the recorder's
  // map (stored only when they moved) or the combat log saw them. With neither kept, everyone, as before.
  const posEv = {}, logEv = {};
  for (const m of d.maps) for (const [name, list] of Object.entries(m.members || {})) for (const p of list) (posEv[name] = posEv[name] || []).push([T(p[0]), m.map_id]);
  for (const h of hits) if (h.who !== me && inParty.has(h.who)) (logEv[h.who] = logEv[h.who] || []).push(h.t);
  const hasPos = Object.keys(posEv).length > 0, hasLog = Object.keys(logEv).length > 0;
  const stretches = (ts, join, before, after) => { const out = []; for (const t of ts) { const l = out[out.length - 1]; if (l && t - l[1] <= join) l[1] = t; else out.push([t, t]); } return out.map(([a, b]) => [a - before, b + after]); };
  for (const s of scenes) {
    s.near = {};
    const field = s.kind === "field";
    for (const p of roster) {
      if (p.owner) continue;
      if (s.theme === "flight") {                                  // fought beside the recorder a minute before is not on the same bird.
        // Everyone rides a bird of their own, along the same line as anyone else taking that route: being on the line is
        // not being alongside. Alongside is where the recorder was at the same moment, give or take a few seconds; one
        // who set off a few seconds sooner or later is out of sight all the way and flies alone.
        const level = q => {                                       // when the recorder passed nearest the place q, and how near
          let best = null;
          for (let j = lowerBound(own, q.t - 60000, o => o.t); j < own.length && own[j].t <= q.t + 60000; j++) {
            const a = own[j], b = own[j + 1] && own[j + 1].map === a.map && own[j + 1].t - a.t <= 30000 ? own[j + 1] : a;
            if (a.map !== q.map) continue;
            const dx = b.x - a.x, dy = (b.y - a.y) * 0.667, l2 = dx * dx + dy * dy;
            const f = l2 > 0 ? clamp(((q.x - a.x) * dx + (q.y - a.y) * 0.667 * dy) / l2, 0, 1) : 0;
            const far = Math.hypot(a.x + dx * f - q.x, (a.y - q.y) * 0.667 + dy * f), t = a.t + (b.t - a.t) * f;
            if (!best || far < best.far) best = { far, lag: Math.abs(t - q.t) };
          }
          return best; };
        // the middle of how far behind or ahead they were: at the two ends anyone on the route is level with a recorder standing there
        const on = (walks[p.name] || []).filter(q => q.t >= s.t0 && q.t <= s.t1).map(level), gap = on.filter(n => n && n.far < 2).map(n => n.lag).sort((a, b) => a - b);
        s.near[p.name] = gap.length >= Math.max(1, on.length / 2) && gap[gap.length >> 1] <= 3000 ? [[s.t0, s.t1]] : [];
        continue;
      }
      if (field ? !hasPos && !hasLog : !hasLog) { s.near[p.name] = null; continue; }
      const ts = (logEv[p.name] || []).filter(t => t >= s.t0 - 60000 && t <= s.t1 + 60000);
      if (field) for (const [t, map] of posEv[p.name] || []) if (map === s.map && t >= s.t0 - 60000 && t <= s.t1 + 60000) ts.push(t);
      ts.sort((a, b) => a - b);
      s.near[p.name] = stretches(ts, field ? 5 * 60000 : 10 * 60000, 20000, field ? 90000 : 120000);
    }
  }
  // ---- rests: a lull between fights where the party stayed put, and what they did meanwhile
  const rests = [], mending = hits.filter(h => inParty.has(h.who) && (h.way === "cast" ? ["rest", "res", "potion"].includes(noteOf(h.spell)[2]) : h.way === "aura" && DRINK.test(h.spell || "")));
  for (const s of scenes) {
    const busyIv = monsters.filter(m => m.end >= s.t0 && m.spawn <= s.t1).map(m => [m.spawn, m.end]).sort((a, b) => a[0] - b[0]);
    let until = null;
    for (const [a, b] of busyIv) {
      const lull = until == null ? 0 : a - until;
      if (lull >= 45000 && lull <= 20 * 60000) {
        const did = [...new Set(mending.filter(h => h.t > until && h.t < a).map(h => h.spell))].slice(0, 3);
        let still = true;
        if (s.kind === "field") { const ps = s.pts.filter(q => q.t >= until && q.t <= a); if (ps.length > 1) { const xs = ps.map(q => q.x), ys = ps.map(q => q.y); still = Math.hypot(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys)) < 1.2; } }
        if (still && (did.length || lull >= 75000)) {
          const icon = did.some(x => /水/.test(x)) ? "💧" : did.some(x => /食/.test(x)) ? "🍞" : did.some(x => /繃帶|急救/.test(x)) ? "🩹" : "💤", sec = Math.round(lull / 1000);
          rests.push({ a: until + 2000, b: a - 3000, scene: s, icon, did });
          events.push({ t: until + 2500, kind: "rest", text: `${icon} 休息 ${sec >= 60 ? Math.floor(sec / 60) + " 分 " : ""}${sec % 60} 秒` + (did.length ? `（${did.join("、")}）` : "") });
        }
      }
      until = Math.max(until == null ? b : until, b);
    }
  }
  events.sort((a, b) => a.t - b.t);

  // ---- replay time, warped: walking fast, fighting slower, a boss slowest
  const real = scenes.reduce((n, s) => n + s.t1 - s.t0, 0) || 1;
  const target = clamp(real / 60000 * 4, 60, 280);
  const fights = monsters.filter(m => !m.boss).map(m => [m.spawn, m.end]);
  const bosses = monsters.filter(m => m.boss).map(m => [m.enc ? m.enc.start : m.spawn, m.end]);
  // after a wipe (two or more of the party down within a minute) the dead lie, release and run back (what is left of
  // the fight goes on round them): not hurried by. The falling itself, from a little before the first to just after the
  // last, is played at FALL (so a boss's end and the first death are not a second apart, and a line can be said at
  // each), the lying, releasing and running back in AFTER seconds of film at least, to say how it came about
  const AFTER = 30, FALL = 0.4, downs = events.filter(e => e.kind === "death").sort((a, b) => a.t - b.t), wipes = [];
  for (let i = 0; i < downs.length;) {
    let j = i + 1; while (j < downs.length && downs[j].t - downs[j - 1].t <= 60000) j++;
    const g = downs.slice(i, j); i = j;
    if (new Set(g.map(e => e.who)).size < 2) continue;
    const a = g[0].t, last = g[g.length - 1].t;
    const back = Math.max(last + 30000, ...fates.filter(f => g.some(e => e.who === f.who && e.t === f.t)).map(f => f.ghost ? f.ghost[1] : f.up));
    const b = Math.min(back, last + 5 * 60000);
    wipes.push([a - 12000, last + 3000, FALL], [last + 3000, b, AFTER / Math.max(1, (b - last - 3000) / 1000)]);   // replay s per real s
  }
  for (const s of scenes) {
    s.quiet = !monsters.some(m => m.end > s.t0 && m.spawn < s.t1);  // nothing fought here: only passed through
    s.base = (s.theme === "flight" ? clamp((s.t1 - s.t0) / 60000 * 2.5, 6, 9) : Math.max(s.quiet ? 5 : 10, target * (s.t1 - s.t0) / real * (s.quiet ? 0.6 : 1))) / ((s.t1 - s.t0) / 1000);     // replay s per real s
    s.step = Math.max(250, (s.t1 - s.t0) / 6000); s.n = Math.ceil((s.t1 - s.t0) / s.step);
    s.cat = new Uint8Array(s.n);
    const mark = ([a, b], c) => { for (let i = Math.max(0, Math.floor((a - s.t0) / s.step)); i < Math.min(s.n, Math.ceil((b - s.t0) / s.step)); i++) s.cat[i] = Math.max(s.cat[i], c); };
    for (const w of fights) mark(w, 1);
    for (const w of bosses) mark(w, 2);
    s.wipe = new Float32Array(s.n);
    for (const [a, b, r] of wipes) for (let i = Math.max(0, Math.floor((a - s.t0) / s.step)); i < Math.min(s.n, Math.ceil((b - s.t0) / s.step)); i++) s.wipe[i] = r;
  }
  let fightRate = 1 / 6;                                           // six real seconds a replay second
  const bossRate = ([a, b]) => clamp(15 / ((b - a) / 1000), 1 / 4, 1);
  const tally = () => { let walk = 0, fightReal = 0, boss = 0;
    for (const s of scenes) for (let i = 0; i < s.n; i++) { const sec = s.step / 1000; if (s.cat[i] !== 2 && s.wipe[i] > s.base) walk += sec * s.wipe[i]; else if (s.cat[i] === 0) walk += sec * s.base; else if (s.cat[i] === 1) fightReal += sec; }
    for (const w of bosses) boss += (w[1] - w[0]) / 1000 * bossRate(w);
    return { walk, fightReal, boss }; };
  const tl = tally();
  if (tl.walk + tl.fightReal * fightRate + tl.boss > 600) fightRate = Math.max(1 / 40, (600 - tl.walk - tl.boss) / Math.max(1, tl.fightReal));
  let off = 0;
  for (const s of scenes) {
    s.rate = new Float32Array(s.n); s.cum = new Float32Array(s.n + 1);
    for (let i = 0; i < s.n; i++) {
      const t = s.t0 + (i + 0.5) * s.step;
      const bw = s.cat[i] === 2 ? bosses.find(w => t >= w[0] && t <= w[1]) : null;
      s.rate[i] = s.cat[i] === 2 && bw ? bossRate(bw) : Math.max(s.cat[i] === 1 ? Math.max(s.base, fightRate) : s.base, s.wipe[i]);   // a wipe's aftermath: its room, fought in or not
      s.cum[i + 1] = s.cum[i] + s.rate[i] * s.step / 1000;
    }
    const least = s.quiet ? 5 : 8;
    if (s.cum[s.n] < least) { const k = least / s.cum[s.n]; for (let i = 0; i < s.n; i++) { s.rate[i] *= k; s.cum[i + 1] = s.cum[i] + s.rate[i] * s.step / 1000; } }
    s.dur = s.cum[s.n]; s.off = off; off += s.dur;
    s.walk = 0; for (let i = 0; i < s.n; i++) if (!s.cat[i]) s.walk += s.cum[i + 1] - s.cum[i];       // replay seconds spent walking
  }
  const sceneOf = t => scenes.find(s => t >= s.t0 - 500 && t <= s.t1 + 500);
  const toReplay = (s, t) => { const i = clamp(Math.floor((t - s.t0) / s.step), 0, s.n - 1); return s.off + s.cum[i] + clamp((t - s.t0 - i * s.step) / 1000, 0, s.step / 1000) * s.rate[i]; };
  const replayOf = t => { const s = sceneOf(t); return s ? toReplay(s, t) : null; };
  const realOf = (s, g) => { const v = clamp(g - s.off, 0, s.dur); let lo = 0, hi = s.n - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (s.cum[m] <= v) lo = m; else hi = m - 1; } return s.t0 + lo * s.step + (v - s.cum[lo]) / s.rate[lo] * 1000; };
  const catOf = (s, g) => { const t = realOf(s, g); return s.cat[clamp(Math.floor((t - s.t0) / s.step), 0, s.n - 1)]; };

  for (const e of events) e.r = replayOf(e.t);
  for (const m of monsters) {
    m.scene = sceneOf(m.kill ?? m.end) || sceneOf(m.spawn);
    if (!m.scene) continue;
    m.endR = toReplay(m.scene, m.end); m.killR = m.kill != null ? toReplay(m.scene, m.kill) : null;
    m.spawnR = Math.min(m.endR - 0.6, toReplay(m.scene, Math.max(m.spawn, m.scene.t0)));
    m.peak = m.kill != null ? Math.max(1, m.total) : Math.max(1, m.total * 1.3);
  }
  // the moment the party is together and fighting: most of those ever seen at once, at the start of a fight
  const crowd = m => 1 + roster.filter(p => !p.owner && p.spans.some(([a, b]) => m.spawn >= a && m.spawn <= b) && (m.scene.near[p.name] == null || m.scene.near[p.name].some(([a, b]) => m.spawn >= a && m.spawn <= b))).length;
  const fought = monsters.filter(m => m.scene && !m.pvp), most = fought.reduce((n, m) => Math.max(n, m.crowd = crowd(m)), 1);
  const first = most > 1 ? fought.find(m => m.crowd >= Math.max(2, Math.ceil(most * 0.75))) : null;
  const rally = first && first.spawnR > 18 ? first.spawnR - 10 : null;
  const H = hits.filter(h => h.way !== "death" && h.way !== "aura" && h.way !== "cast").map(h => { h.r = replayOf(h.t); return h; }).filter(h => h.r != null);
  for (const p of roster) {
    const fateOf = e => fates.find(f => f.who === p.name && f.t === e.t);
    p.down = events.filter(e => e.kind === "death" && e.who === p.name && e.r != null).map(e => [e.r, Math.max(e.r + 2.5, replayOf((fateOf(e) || { up: e.t + 30000 }).up) || 0)]);
    p.ghost = fates.filter(f => f.who === p.name && f.ghost && replayOf(f.ghost[0]) != null).map(f => { const a = replayOf(f.ghost[0]), b = replayOf(f.ghost[1]); return [a, b != null && b > a ? b : a + 8, f.body]; });
    p.pet = hits.some(h => h.pet && h.who === p.name);
  }

  // damage each minute, for the bars and when there is no combat log
  const minutes = (d.damage_minutes || []).map(([ts, m]) => [T(ts), m]);
  let peak = 1;
  for (const [, m] of minutes) for (const v of Object.values(m)) peak = Math.max(peak, v);
  const fury = (name, t) => {
    const i = lowerBound(minutes, t + 30000, x => x[0]) - 1;
    if (i < 0 || t - minutes[i][0] > 90000) return 0;
    return (minutes[i][1][name] || 0) / peak;
  };
  return { roster, scenes, events: events.filter(e => e.r != null), monsters: monsters.filter(m => m.scene), hits: H, hasHits, forms, flights, rests, rally,
    total: off, fury, hasMeter: minutes.length > 0, realOf, replayOf, catOf, fightRate, places: parsePlaces(hitsJson, me, S - 60000, E + 60000),
    mates: Object.fromEntries(d.maps.map(m => [m.map_id, !stays[m.map_id] ? m.members || {} : Object.fromEntries(Object.entries(m.members || {}).map(([n, l]) =>
      [n, stays[m.map_id][n] ? l.concat(stays[m.map_id][n]).sort((a, b) => T(a[0]) - T(b[0])) : l]))])),
    mapInfo: Object.fromEntries(d.maps.map(m => [m.map_id, m])) };
}

// ------------------------------------------------------------------ textures drawn on a canvas
function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas"); c.width = w; c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
}
const FONT = '-apple-system, "PingFang TC", "Noto Sans TC", "Microsoft JhengHei", sans-serif';
function textSprite(text, { color = "#fff", size = 30, scale = 0.011, bold = true } = {}) {
  const font = `${bold ? "bold " : ""}${size}px ${FONT}`;
  const probe = document.createElement("canvas").getContext("2d"); probe.font = font;
  const w = Math.ceil(probe.measureText(text).width) + 16, h = size + 16;
  const tex = canvasTexture(w, h, c => { c.font = font; c.textAlign = "center"; c.textBaseline = "middle";
    c.lineWidth = 6; c.strokeStyle = "rgba(0,0,0,.85)"; c.strokeText(text, w / 2, h / 2); c.fillStyle = color; c.fillText(text, w / 2, h / 2); });
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false, depthTest: false }));
  s.scale.set(w * scale, h * scale, 1); s.renderOrder = 10; s.userData.base = s.scale.clone();
  return s;
}
const stoneTex = seed => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#4a4239"; c.fillRect(0, 0, w, w);
  for (let y = 0; y < 4; y++) for (let x = 0; x < 4; x++) {
    const v = 58 + r() * 26 | 0; c.fillStyle = `rgb(${v + 6},${v},${v - 8})`;
    c.fillRect(x * 64 + 2, y * 64 + 2, 60, 60);
    for (let k = 0; k < 30; k++) { c.fillStyle = `rgba(0,0,0,${r() * .12})`; c.fillRect(x * 64 + r() * 60, y * 64 + r() * 60, 3, 3); }
  }
});
const grassTex = seed => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#3f5a2c"; c.fillRect(0, 0, w, w);
  for (let k = 0; k < 2600; k++) { const g = 70 + r() * 60 | 0; c.fillStyle = `rgba(${g * .55 | 0},${g},${g * .4 | 0},.5)`; c.fillRect(r() * w, r() * w, 2, 3); }
});

// ------------------------------------------------------------------ the replay window
let styled = false;
function style() {
  if (styled) return; styled = true;
  const s = document.createElement("style");
  s.textContent = `
.rp{position:fixed;inset:0;z-index:1000;background:#0d0b09;color:#f3ead9;font:14px/1.45 ${FONT};user-select:none;overflow:hidden}
.rp canvas{position:absolute;inset:0;width:100%;height:100%;aspect-ratio:auto;border:0;border-radius:0;touch-action:none;cursor:grab}
.rp canvas:active{cursor:grabbing}
.rp-top{position:absolute;left:16px;right:16px;top:12px;display:flex;align-items:flex-start;gap:12px;pointer-events:none;text-shadow:0 1px 3px #000}
.rp-top h3{margin:0;font-size:19px;line-height:1.3}.rp-top small{display:block;color:#cbbfa8;font-size:13px}
.rp-x,.rp-view{pointer-events:auto;height:38px;border-radius:99px;border:1px solid #ffffff33;background:#00000080;color:#fff;font:inherit;cursor:pointer}
.rp-x{margin-left:auto;width:38px;font-size:18px}.rp-view{padding:0 14px;font-size:13px;font-weight:600;margin-left:auto}
.rp-view+.rp-x,.rp-view+.rp-link{margin-left:0}
.rp-top{z-index:5}.rp-menu{display:flex;gap:12px;margin-left:auto}.rp-menu .rp-view{margin-left:0}.rp-menu~.rp-x{margin-left:0}.rp-more{display:none}
.rp-kills{position:absolute;left:16px;top:64px;padding:3px 12px;border-radius:99px;background:#00000080;border:1px solid #ffffff30;font-size:13px;font-weight:600;pointer-events:none;font-variant-numeric:tabular-nums}
.rp-kills[hidden]{display:none}.rp-kills.hit,.rp-combo.hit{animation:rppop .3s}
@keyframes rppop{40%{transform:scale(1.3)}}
.rp-combo{position:absolute;left:16px;top:98px;font-size:22px;font-weight:800;font-style:italic;color:#ffd24a;text-shadow:0 2px 8px #000,0 0 14px #ff7a3c;pointer-events:none;opacity:0;transition:opacity .7s;transform-origin:left center;white-space:nowrap}
.rp-combo.on{opacity:1;transition:none}
.rp-mile{position:absolute;left:50%;top:32%;transform:translate(-50%,-50%);text-align:center;pointer-events:none;opacity:0;text-shadow:0 4px 18px #000,0 0 30px #ff7a3c}
.rp-mile b{display:block;font-size:clamp(70px,18vw,140px);line-height:1;font-style:italic;font-weight:800;color:#ffd24a}.rp-mile small{display:block;font-size:18px;letter-spacing:.4em;margin-right:-.4em;color:#f6e7c8}
.rp-mile.on{animation:rpmile 2.8s ease-out}
@keyframes rpmile{0%{opacity:0;transform:translate(-50%,-50%) scale(2.6)}12%{opacity:1;transform:translate(-50%,-50%) scale(1)}75%{opacity:1}100%{opacity:0;transform:translate(-50%,-50%) scale(1.08)}}
.rp-x:hover,.rp-view:hover{background:#000000b0}
.rp-link{margin-left:0;padding:0 12px;font-size:13px}
.rp-slow{position:absolute;left:50%;top:14px;transform:translateX(-50%);padding:4px 14px;border-radius:99px;background:#00000090;border:1px solid #ffffff30;font-size:13px;font-weight:600;letter-spacing:.04em;opacity:0;transition:opacity .4s;pointer-events:none;white-space:nowrap}
.rp-slow.on{opacity:1}.rp-slow.boss{background:#5a2a7acc;border-color:#c040ff}
.rp-boss{position:absolute;left:50%;top:46px;transform:translateX(-50%);width:min(420px,calc(100% - 140px));opacity:0;transition:opacity .4s;pointer-events:none;text-shadow:0 1px 3px #000}
.rp-boss.on{opacity:1}.rp-boss>div:first-child{display:flex;justify-content:space-between;font-size:13px;margin-bottom:3px}.rp-boss b{color:#e6a8ff}
.rp-boss-bar{height:10px;border-radius:5px;background:#1a1612e6;border:1px solid #c040ff99;overflow:hidden}.rp-boss-bar i{display:block;height:100%;background:linear-gradient(90deg,#8a2be2,#d36bff);transition:width .2s}
.rp-side{position:absolute;right:16px;top:64px;width:190px;display:grid;gap:4px;pointer-events:none}
.rp-m{display:grid;grid-template-columns:10px 1fr;gap:2px 7px;align-items:center;background:#0000006b;border-radius:6px;padding:4px 8px;font-size:12px;transition:opacity .4s}
.rp-m i{width:10px;height:10px;border-radius:50%}.rp-m span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rp-m b{grid-column:2;height:4px;border-radius:2px;background:#ffffff1f;overflow:hidden}.rp-m b u{display:block;height:100%;width:0;transition:width .25s}
.rp-m.down{opacity:.5}.rp-m.down span::after{content:"　☠"}
.rp-m.away{opacity:.22}.rp-m.away span::after{content:"　不在隊伍"}
.rp-m.far{opacity:.34}.rp-m.far span::after{content:"　不在附近"}
.rp-bars::before,.rp-bars::after{content:"";position:absolute;left:0;right:0;height:0;background:#000;transition:height .5s ease;pointer-events:none}
.rp-bars::before{top:0}.rp-bars::after{bottom:0}.rp.cine .rp-bars::before,.rp.cine .rp-bars::after{height:8%}
.rp-bars{position:absolute;inset:0;pointer-events:none}
.rp.cine .rp-side,.rp.cine .rp-tick{opacity:.25}.rp-side,.rp-tick{transition:opacity .5s}
.rp-curtain{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;text-align:center;background:radial-gradient(ellipse at center,#000000d0,#000000fa 70%);opacity:0;pointer-events:none;transition:opacity .9s}
.rp-curtain.on{opacity:1;transition:opacity .3s}
.rp-curtain b{font-size:clamp(30px,7vw,64px);letter-spacing:.22em;margin-right:-.22em;font-weight:700;color:#f6e7c8;text-shadow:0 0 28px var(--glow,#e0964a),0 2px 6px #000}
.rp-curtain small{font-size:14px;letter-spacing:.3em;color:#cbbfa8}
.rp-curtain i{display:block;width:min(360px,60%);height:1px;background:linear-gradient(90deg,transparent,var(--glow,#e0964a),transparent)}
.rp-tick{position:absolute;left:16px;bottom:124px;display:grid;gap:4px;max-width:min(420px,calc(100% - 32px));pointer-events:none}
.rp-tick div{background:#0000007a;border-radius:6px;padding:3px 10px;font-size:13px;text-shadow:0 1px 2px #000;animation:rpin .35s ease-out}
.rp-tick time{color:#cbbfa8;font-size:12px;margin-right:8px;font-variant-numeric:tabular-nums}
@keyframes rpin{from{opacity:0;transform:translateX(-12px)}}
.rp-bar{position:absolute;left:0;right:0;bottom:0;padding:28px 16px 14px;background:linear-gradient(transparent,#000000c8)}
.rp-row{display:flex;align-items:center;gap:10px}
.rp-track{position:relative;flex:1;min-width:100px;display:flex;align-items:center}
.rp-track input[type=range]{width:100%;margin:0;accent-color:#e0964a;position:relative;z-index:1}
.rp-marks{position:absolute;left:8px;right:8px;top:-9px;height:7px;pointer-events:none}
.rp-marks i{position:absolute;top:0;width:3px;height:7px;border-radius:2px;transform:translateX(-50%)}
.rp-marks i.scene{background:#ffffff55;width:1px;height:20px;top:2px}
.rp-btn{font:inherit;color:#fff;background:#e0964a;border:0;border-radius:99px;padding:6px 16px;cursor:pointer;font-weight:600;white-space:nowrap}
.rp-row select,.rp-mo{font:inherit;color:#fff;background:#00000080;border:1px solid #ffffff40;border-radius:6px;padding:4px 6px}
.rp-mo{font-size:12px;cursor:pointer;white-space:nowrap}
.rp-chips{display:flex;gap:6px;overflow-x:auto;margin-bottom:12px;scrollbar-width:none}
.rp-chips button{font:inherit;font-size:12px;color:#f3ead9;background:#00000080;border:1px solid #ffffff30;border-radius:99px;padding:3px 11px;cursor:pointer;white-space:nowrap}
.rp-chips button.on{background:#e0964a;border-color:#e0964a;color:#1c1710}
.rp-card{position:absolute;left:50%;top:36%;transform:translate(-50%,-50%);text-align:center;pointer-events:none;opacity:0;transition:opacity .6s;text-shadow:0 2px 12px #000}
.rp-card b{display:block;font-size:clamp(24px,5vw,42px);letter-spacing:.06em}.rp-card small{font-size:14px;color:#e8d9bd}
.rp-sum{position:absolute;left:50%;top:45%;transform:translate(-50%,-50%) scale(.95);width:min(540px,calc(100% - 32px));background:#15110df2;border:1px solid #c040ff88;border-radius:16px;padding:22px 26px;font-size:16px;opacity:0;transition:opacity .35s,transform .35s;pointer-events:none;box-shadow:0 20px 60px #000a}
.rp-sum.on{opacity:1;transform:translate(-50%,-50%);pointer-events:auto}.rp-sum b{display:block;font-size:26px;color:#e6a8ff}.rp-sum small{display:block;color:#cbbfa8;margin-bottom:12px}
.rp-sum p{display:grid;grid-template-columns:120px 1fr auto;gap:10px;align-items:center;margin:8px 0}.rp-sum p span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rp-sum p u{display:block;height:11px;border-radius:6px}.rp-sum em{display:block;font-style:normal;color:#e8d9bd;margin-top:6px;font-size:14px}
.rp-sum{max-height:calc(100% - 150px);overflow:auto}.rp-sum s{display:block;text-decoration:none;font-size:12px;letter-spacing:.25em;color:#c9a0e8;margin-bottom:2px}
.rp-sum h5{margin:14px 0 4px;font-size:13px;font-weight:600;color:#cbbfa8}.rp-sum h5+p{margin-top:4px}.rp-sum p+em{margin-top:14px}
.rp-bars{box-shadow:inset 0 0 0 0 #000;transition:box-shadow .6s}.rp.cine .rp-bars{box-shadow:inset 0 0 240px 30px #000000c0}
.rp-cap{position:absolute;left:50%;bottom:150px;transform:translateX(-50%);text-align:center;pointer-events:none;opacity:0;transition:opacity .5s;text-shadow:0 2px 10px #000;width:max-content;max-width:calc(100% - 32px)}
.rp-nar{position:absolute;left:50%;bottom:126px;transform:translateX(-50%);width:max-content;max-width:min(760px,calc(100% - 32px));padding:8px 18px;border-radius:10px;background:#000000a8;font-size:clamp(16px,2.1vw,21px);line-height:1.55;text-align:center;text-wrap:balance;text-shadow:0 1px 3px #000;pointer-events:none;opacity:0;transition:opacity .35s}
.rp-nar.on{opacity:1}
.rp-style{font:inherit;font-size:13px;color:#fff;background:#00000080;border:1px solid #ffffff40;border-radius:99px;padding:5px 10px}
.rp.nar .rp-tick{display:none}
.rp.nar .rp-cap{bottom:250px}
.rp.nar .rp-skipbox{bottom:auto;top:64px}
.rp-cap.on{opacity:1}.rp-cap b{display:block;font-size:clamp(34px,6vw,58px);line-height:1.15;letter-spacing:.3em;margin-right:-.3em;color:#f6e7c8;text-shadow:0 0 26px #e0964a,0 3px 10px #000}.rp-cap small{display:block;margin-top:8px;font-size:clamp(17px,2.4vw,24px);color:#f3ead9;white-space:normal}
.rp-rest{position:absolute;left:50%;top:30%;transform:translate(-50%,-50%);text-align:center;pointer-events:none;opacity:0;transition:opacity .6s;text-shadow:0 2px 12px #000;width:max-content;max-width:calc(100% - 32px)}
.rp-rest.on{opacity:1}.rp-rest.on b{animation:rpblink 1.5s ease-in-out infinite alternate}
.rp-rest b{display:block;font-size:clamp(28px,5vw,46px);letter-spacing:.3em;margin-right:-.3em;color:#bfe9ff}.rp-rest small{display:block;margin-top:6px;font-size:16px;color:#e8d9bd;white-space:normal}
@keyframes rpblink{from{opacity:.25}to{opacity:1}}
.rp-sum .acts{display:flex;align-items:center;gap:8px;margin-top:14px}.rp-sum .acts i{flex:1;font-style:normal;color:#cbbfa8;font-size:15px;font-variant-numeric:tabular-nums}
.rp-sum .ghost{background:transparent;border:1px solid #ffffff40}
.rp-skipbox{position:absolute;left:50%;bottom:132px;transform:translateX(-50%);display:flex;gap:8px;align-items:center;max-width:calc(100% - 24px)}.rp-skipbox[hidden]{display:none}
.rp-skipno{font:inherit;font-weight:600;color:#fff;background:#000000a0;border:1px solid #ffffff50;border-radius:99px;padding:8px 14px;cursor:pointer;white-space:nowrap}.rp-skipno[hidden]{display:none}
.rp-skip{font:inherit;font-variant-numeric:tabular-nums;font-weight:600;color:#1c1710;background:#e0964a;border:0;border-radius:99px;padding:8px 18px;cursor:pointer;box-shadow:0 6px 20px #0008;white-space:nowrap}
.rp-skip[hidden]{display:none}
.rp-flash{position:absolute;inset:0;background:#fff3d0;opacity:0;pointer-events:none;transition:opacity .5s}
.rp-wait{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);color:#cbbfa8}
.rp-help{color:#cbbfa8;font-size:12px;white-space:nowrap}
.rp-end{position:absolute;left:50%;top:46%;transform:translate(-50%,-50%) scale(.96);width:min(440px,calc(100% - 32px));background:#15110dee;border:1px solid #e0964a66;border-radius:14px;padding:20px 22px;opacity:0;pointer-events:none;transition:opacity .5s,transform .5s;box-shadow:0 20px 60px #000a}
.rp-end.on{opacity:1;pointer-events:auto;transform:translate(-50%,-50%)}
.rp-end h4{margin:0 0 2px;font-size:20px}.rp-end .sub{color:#cbbfa8;font-size:13px;margin-bottom:14px}
.rp-end .tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:14px}
.rp-end .tiles div{background:#ffffff0d;border-radius:8px;padding:8px 10px}.rp-end .tiles b{display:block;font-size:20px}.rp-end .tiles span{font-size:12px;color:#cbbfa8}
.rp-end ol{list-style:none;margin:0 0 12px;padding:0;display:grid;gap:5px}
.rp-end li{display:grid;grid-template-columns:76px 1fr auto;gap:8px;align-items:center;font-size:13px}
.rp-end li span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.rp-end li u{display:block;height:8px;border-radius:4px}
.rp-end .best{font-size:13px;color:#e8d9bd;margin-bottom:14px}
.rp-end .acts{display:flex;gap:8px;justify-content:flex-end}
.rp-end .ghost{background:transparent;border:1px solid #ffffff40}
@media (max-width:640px){.rp-side{top:auto;bottom:124px;right:16px;width:130px}.rp-tick{max-width:calc(100% - 170px)}.rp-help{display:none}
.rp-menu~.rp-more{display:block;margin-left:auto}.rp-top{gap:8px}
.rp-menu{display:none;position:absolute;right:0;top:46px;flex-direction:column;align-items:stretch;gap:6px;padding:8px;background:#15110df5;border:1px solid #ffffff30;border-radius:12px;box-shadow:0 12px 30px #000a;pointer-events:auto}
.rp-menu.open{display:flex}.rp-menu .rp-view,.rp-menu .rp-mo{height:40px;padding:0 14px;font-size:14px;border-radius:8px;text-align:left;font-weight:600}
.rp-tick div:nth-last-child(n+4){display:none}
.rp-slow{top:58px}.rp-boss{top:92px;width:calc(100% - 32px)}.rp-kills{top:58px}.rp-combo{top:124px}.rp-cap{bottom:auto;top:176px}
.rp-sum{padding:16px 16px;font-size:14px;max-height:calc(100% - 60px)}.rp-sum b{font-size:21px}.rp-sum p{grid-template-columns:84px 1fr auto;gap:8px;margin:6px 0}}
@media (prefers-reduced-motion:reduce){.rp-tick div{animation:none}.rp-bars::before,.rp-bars::after{transition:none}}`;
  document.head.append(s);
}

const SKIN = [0xe8c19c, 0xd9a37a, 0xb98159, 0x8d5a3b, 0xf0d0b0];
const HAIR = [0x2a2018, 0x5a3a20, 0xc9a050, 0x8a2a1a, 0xdcdcdc, 0x1a1a24];
const FOE_ARMOR = [0x9a3a30, 0x7a5a34, 0x5a7a3a, 0x5b5080, 0x8a6a4a, 0x40628a];
const FOE_SKIN = [0xc79a74, 0x7a9a5a, 0x8a8a8a, 0x9a7a5a, 0x6a8aa0];
const BEAST_FUR = [0x6b5034, 0x4a4440, 0x2e2a28, 0x8a6a44, 0x9a9590];
const BLOB_COLOR = [0x3fb8a0, 0x6abf4a, 0x8a5ad8, 0x4a8ad8];
const VIEW_KEY = "rp-view";

// Where the moments of a session fall in its replay: { total, points: [[moment in ms, second of the film]] }, a
// point every two seconds of the session. For the back office, which has the narration written to the room the
// film has (film.py on the server): only this file knows how the hours are squeezed.
export function filmOf(d, hitsJson) {
  const M = model(d, { name: n => n, color: {} }, hitsJson || null);
  const S = T(d.started_at), E = d.ended_at ? T(d.ended_at) : Date.now(), step = Math.max(2000, Math.ceil((E - S) / 15000)), points = [];
  for (let t = S; ; t += step) { const at = Math.min(t, E), r = M.replayOf(at); if (r != null) points.push([at, +r.toFixed(2)]); if (t >= E) break; }
  return { total: +M.total.toFixed(2), points };
}

export async function openReplay(d, ctx) {
  style();
  const h = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  // every hit of the session, when the combat log was recorded
  let hitsJson = ctx.hits || null;
  const logged = (d.skills || []).length || (d.meter && (d.meter.members || []).length);
  if (!hitsJson && logged && ctx.api) {
    try {
      const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 15000);
      const r = await fetch(`${ctx.api}/hits.json`, { signal: ctl.signal });
      clearTimeout(timer);
      if (r.ok) hitsJson = await r.json();
    } catch (e) { /* replay without it */ }
  }
  const M = model(d, ctx, hitsJson), N = ctx.name;
  if (!M.scenes.length) return false;
  let view = "chase";
  try { view = localStorage.getItem(VIEW_KEY) === "map" ? "map" : "chase"; } catch (e) { /* no storage: the default */ }

  const root = h("div", "rp"); root.setAttribute("role", "dialog"); root.setAttribute("aria-label", "3D 回放");
  const top = h("div", "rp-top"), titleBox = h("div"), title = h("h3"), sub = h("small"), close = h("button", "rp-x", "✕");
  const viewBtn = h("button", "rp-view"); viewBtn.type = "button";
  close.type = "button"; close.setAttribute("aria-label", "關閉回放");
  // on a phone the buttons fold into a menu under "⋯", so nothing at the top lies under anything else
  const menu = h("div", "rp-menu"), more = h("button", "rp-x rp-more", "⋯"); more.type = "button"; more.setAttribute("aria-label", "功能選單");
  more.addEventListener("click", () => menu.classList.toggle("open"));
  menu.addEventListener("click", () => menu.classList.remove("open"));
  root.addEventListener("pointerdown", e => { if (!top.contains(e.target)) menu.classList.remove("open"); });
  titleBox.append(title, sub); top.append(titleBox, menu, more); menu.append(viewBtn);
  // the replay has an address of its own (the party page's, ending in #replay): one press copies it
  if (ctx.link) {
    const link = h("button", "rp-view rp-link", "🔗 複製連結"); link.type = "button"; link.title = "複製這個回放的網址，傳給別人可以直接打開";
    link.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(ctx.link); link.textContent = "✓ 已複製"; }
      catch (e) { window.prompt("複製這個網址：", ctx.link); }
      setTimeout(() => { link.textContent = "🔗 複製連結"; }, 2000);
    });
    menu.append(link);
  }
  top.append(close);
  const slow = h("div", "rp-slow");
  const bossBox = h("div", "rp-boss"), bossName = h("b"), bossPct = h("span"), bossTrack = h("div", "rp-boss-bar"), bossFill = h("i");
  bossTrack.append(bossFill); const bossHead = h("div"); bossHead.append(bossName, bossPct); bossBox.append(bossHead, bossTrack);
  const side = h("div", "rp-side"), tick = h("div", "rp-tick"), card = h("div", "rp-card"), flash = h("div", "rp-flash"), wait = h("div", "rp-wait", "載入場景…");
  const bars = h("div", "rp-bars"), curtain = h("div", "rp-curtain");
  const bar = h("div", "rp-bar"), chips = h("div", "rp-chips"), row = h("div", "rp-row");
  const play = h("button", "rp-btn", "▶ 播放"); play.type = "button";
  const track = h("div", "rp-track"), marks = h("div", "rp-marks");
  const slider = h("input"); Object.assign(slider, { type: "range", min: 0, max: 1000, value: 0 }); slider.setAttribute("aria-label", "回放時間");
  track.append(marks, slider);
  const speed = h("select"); for (const v of [0.25, 0.5, 1, 2, 4, 8]) { const o = h("option", null, v + "×"); o.value = v; if (v === 1) o.selected = true; speed.append(o); }
  speed.setAttribute("aria-label", "播放速度");
  const help = h("span", "rp-help");
  row.append(play, track, speed, help);
  if (M.scenes.length > 1) bar.append(chips);
  bar.append(row);
  const endCard = h("div", "rp-end"), sum = h("div", "rp-sum"), skip = h("button", "rp-skip", "⏩ 跳到全隊開打"); skip.type = "button";
  // opened, it goes on its own to where the whole party starts fighting, eight seconds in, unless that is called off
  const skipBox = h("div", "rp-skipbox"), skipNo = h("button", "rp-skipno", "✕ 取消，從頭看"); skipNo.type = "button"; skipBox.hidden = true; skipBox.append(skip, skipNo);
  let auto = M.rally != null ? 8 : null;
  skipNo.addEventListener("click", () => { auto = null; });
  const restBox = h("div", "rp-rest"); let restShown = null;
  const openedAt = performance.now();
  const cap = h("div", "rp-cap"), kills = h("div", "rp-kills"), combo = h("div", "rp-combo"), mile = h("div", "rp-mile"); kills.hidden = true;
  // every kill has its number; kills within ten seconds of the one before make a run
  const KILLS = M.events.filter(e => e.kind === "kill" || e.kind === "boss");
  KILLS.forEach((e, i) => { e.n = i + 1; e.run = i && e.t - KILLS[i - 1].t <= 10000 ? KILLS[i - 1].run + 1 : 1; });
  const pop = el => { el.classList.remove("hit"); void el.offsetWidth; el.classList.add("hit"); };
  let killsShown = -1;
  const narEl = h("div", "rp-nar");
  root.append(bars, curtain, slow, bossBox, kills, combo, side, tick, card, mile, restBox, flash, wait, cap, narEl, skipBox, sum, endCard, bar, top);
  document.body.append(root);
  const prevOverflow = document.body.style.overflow; document.body.style.overflow = "hidden";

  const markAt = (r, cls, color, tip) => { const i = h("i", cls); i.style.left = (r / M.total * 100) + "%"; if (color) i.style.background = color; if (tip) i.title = tip; marks.append(i); };
  M.scenes.forEach((s, k) => { if (k) markAt(s.off, "scene"); });
  for (const e of M.events) {
    if (e.kind === "boss" || e.kind === "wipe") markAt(e.r, null, "#c040ff", e.text);
    else if (e.kind === "death") markAt(e.r, null, "#c9ced6", e.text);
    else if (e.kind === "level") markAt(e.r, null, "#ffd76a", e.text);
  }

  // ---- three.js basics
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  root.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 2400);
  const hemi = new THREE.HemisphereLight(0xfff2dd, 0x2a2018, 1.1), sun = new THREE.DirectionalLight(0xfff0d6, 1.6);
  sun.position.set(30, 60, 20);
  sun.shadow.mapSize.set(2048, 2048); Object.assign(sun.shadow.camera, { left: -32, right: 32, top: 32, bottom: -32, near: 1, far: 260 }); sun.shadow.bias = -0.0006; sun.shadow.normalBias = 0.03;
  const torch = new THREE.PointLight(0xffa04a, 0, 34, 1.6);
  const lamps = Array.from({ length: 6 }, () => { const l = new THREE.PointLight(0xff9a40, 0, 16, 1.4); scene.add(l); return l; });
  scene.add(hemi, sun, sun.target, torch);
  const GLOW = S.glowTex();
  const sky = S.makeSky(); const windTime = { value: 0 };

  // shared parts
  const G = { ring: new THREE.RingGeometry(0.55, 0.72, 40), disc: new THREE.CircleGeometry(0.7, 24), bolt: new THREE.SphereGeometry(0.13, 10, 8),
    beam: new THREE.CylinderGeometry(0.9, 0.9, 14, 24, 1, true), arrow: new THREE.CylinderGeometry(0.025, 0.025, 0.8, 5).rotateX(Math.PI / 2),
    slash: new THREE.TorusGeometry(0.8, 0.045, 4, 24, Math.PI * 0.85),
    crown: new THREE.ConeGeometry(0.07, 0.28, 5), ice: new THREE.BoxGeometry(1, 1, 1), log: new THREE.CylinderGeometry(0.07, 0.07, 0.9, 5).rotateX(Math.PI / 2) };
  const shared = new Set(Object.values(G));
  const shadowMat = new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.32, depthWrite: false });
  const GREY = new THREE.Color(0x555555);
  const iceMat = new THREE.MeshStandardMaterial({ color: 0x9adcff, transparent: true, opacity: 0.45, roughness: 0.1, emissive: 0x3a8ad8, emissiveIntensity: 0.4, depthWrite: false });
  // a fire the party sits by when it rests
  const camp = new THREE.Group(), campFlame = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color: 0xff9a40, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false })), campLight = new THREE.PointLight(0xff9a40, 0, 12, 1.5);
  for (let k = 0; k < 3; k++) { const lg = new THREE.Mesh(G.log, new THREE.MeshStandardMaterial({ color: 0x5a3d26, roughness: 1 })); lg.position.y = 0.1; lg.rotation.y = k * 2.1; camp.add(lg); }
  campFlame.position.y = 0.55; campLight.position.y = 1; camp.add(campFlame, campLight); camp.visible = false; scene.add(camp);

  const heroes = M.roster.map((p, i) => {
    const col = new THREE.Color(p.color), hs = hash(p.name);
    const rig = F.humanoid({ ...F.heroLook(p.cls), armor: col.clone(), trim: col.clone().multiplyScalar(0.5), skin: SKIN[hs % SKIN.length], hair: HAIR[(hs >>> 4) % HAIR.length],
      cape: col.clone().multiplyScalar(0.38) });
    const g = new THREE.Group();
    const shadow = new THREE.Mesh(G.disc, shadowMat); shadow.rotation.x = -Math.PI / 2; shadow.position.y = 0.03;
    const ring = new THREE.Mesh(G.ring, new THREE.MeshBasicMaterial({ color: col, transparent: true, opacity: p.owner ? 0.95 : 0.6, side: THREE.DoubleSide, depthWrite: false }));
    ring.rotation.x = -Math.PI / 2; ring.position.y = 0.05; if (p.owner) ring.scale.setScalar(1.25);
    const label = textSprite(N(p.name) + (p.owner ? " ★" : ""), { color: p.color, size: 26, scale: 0.011 }); label.position.y = 2.4;
    g.add(rig.root, shadow, ring, label);
    let pet = null;
    if (p.pet) {
      pet = new THREE.Group();
      const pr = F.pet(p.petKind, p.cls); pr.pose({ t: 0 });                        // a small beast, or a demon, by its family
      const ps = new THREE.Mesh(G.disc, shadowMat); ps.scale.setScalar(0.6); ps.rotation.x = -Math.PI / 2; ps.position.y = 0.03;
      pet.add(ps, pr.root); pet.userData.rig = pr; pet.userData.phase = 0; scene.add(pet);
    }
    scene.add(g);
    return { ...p, i, g, rig, cur: rig, rigs: { human: rig }, formKey: "human", base: col.clone(), ring, shadow, label, pet, alt: 0, mount: null, last: new THREE.Vector3(), charge: Math.random(), act: null,
      cool: 0, pend: null, foe: null, ui: null, shown: 0, walk: 0, phase: 0, face: 0 };
  });
  const heroOf = new Map(heroes.map(x => [x.name, x]));

  for (const hr of heroes) {
    const m = h("div", "rp-m"), dot = h("i"), name = h("span", null, N(hr.name)), b = h("b"), u = h("u");
    dot.style.background = hr.color; u.style.background = hr.color; b.append(u);
    m.append(dot, name); if (M.hasMeter) m.append(h("i"), b);
    side.append(m); hr.ui = { m, u };
  }
  if (heroes.length > 12) side.style.display = "none";

  // ---- per-scene world, rebuilt when the scene or the view changes
  let world = null, building = null, ticket = 0;
  const textures = new Map(), loaded = new Set();
  const loadImage = id => {
    const info = M.mapInfo[id];
    if (!info || !info.has_image) return Promise.resolve(null);
    if (!textures.has(id)) textures.set(id, new Promise(res => new THREE.TextureLoader().load(`${ctx.api}/map/${id}`, t => { t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = renderer.capabilities.getMaxAnisotropy(); loaded.add(t); res(t); }, undefined, () => res(null))));
    return textures.get(id);
  };
  const arounds = new Map();
  const loadAround = id => {
    if (!ctx.api) return Promise.resolve(null);
    if (!arounds.has(id)) arounds.set(id, Promise.race([fetch(`${ctx.api}/around/${id}`).then(r => r.ok ? r.json() : null).then(j => j && Array.isArray(j.spawns) ? j : null, () => null),
      new Promise(res => setTimeout(() => res(null), 6000))]));
    return arounds.get(id);
  };
  const skies = new Map();
  const loadSky = id => {                                         // the game's own sky and fog over a map, if the server has them
    if (!ctx.api) return Promise.resolve(null);
    if (!skies.has(id)) skies.set(id, Promise.race([fetch(`${ctx.api}/sky/${id}`).then(r => r.ok ? r.json() : null).then(j => j && Array.isArray(j.lights) && j.lights.length ? j : null, () => null),
      new Promise(res => setTimeout(() => res(null), 6000))]));
    return skies.get(id);
  };
  const dispose = o => o.traverse(x => {
    if (x.geometry && !shared.has(x.geometry)) x.geometry.dispose();
    if (x.material && x.material !== shadowMat) for (const m of [].concat(x.material)) { if (m.map && m.map !== GLOW && !loaded.has(m.map)) m.map.dispose(); m.dispose(); }
  });
  const disposeWorld = w => { if (!w) return; scene.remove(w.group); dispose(w.group); if (w.grass) { scene.remove(w.grass.group); w.grass.dispose(); } for (const mo of w.mobs.values()) releaseMob(mo); if (w.dwell) for (const mo of w.dwell.live.values()) releaseMob(mo); };

  const MOTES = 620, motePos = new Float32Array(MOTES * 3), moteR = rng(7);
  for (let k = 0; k < MOTES * 3; k++) motePos[k] = (moteR() - 0.5) * (k % 3 === 1 ? 8 : 44);
  const moteGeo = new THREE.BufferGeometry(); moteGeo.setAttribute("position", new THREE.BufferAttribute(motePos, 3));
  const motes = new THREE.Points(moteGeo, new THREE.PointsMaterial({ map: GLOW, color: 0xffd9a0, size: 0.16, transparent: true, opacity: 0.6, depthWrite: false, blending: THREE.AdditiveBlending }));
  scene.add(motes);

  // a made-up walk for a stretch without positions: the party advances while nothing is up, and stops to fight
  function walkway(sc, r) {
    const w = {};
    const mobs = M.monsters.filter(m => m.scene === sc), rests = M.rests.filter(x => x.scene === sc);
    const N_ = 900, cum = new Float32Array(N_ + 1);
    for (let k = 1; k <= N_; k++) { const t = sc.t0 + (sc.t1 - sc.t0) * k / N_; cum[k] = cum[k - 1] + (mobs.some(m => t >= m.spawn && t <= m.end) || rests.some(x => t >= x.a && t <= x.b) ? 0 : 1); }
    const L = sc.theme === "flight" ? 80 : clamp(24 + mobs.length * 3, 36, 420);               // not so long that the party has to dash between fights
    const path = [{ x: 0, z: 0 }]; let ang = -Math.PI / 2, len = 0, turn = r() < 0.5 ? 1 : -1;
    while (len < L + 40) { const seg = 16 + r() * 14; const p = path[path.length - 1]; path.push({ x: p.x + Math.cos(ang) * seg, z: p.z + Math.sin(ang) * seg }); len += seg; ang += turn * (Math.PI / 2) * (0.5 + r() * 0.5) * (sc.theme === "flight" ? 0.18 : 1); turn = -turn; }
    const segs = []; let acc = 0;
    for (let k = 1; k < path.length; k++) { const a = path[k - 1], b = path[k], l = Math.hypot(b.x - a.x, b.z - a.z); segs.push({ a, b, l, s: acc }); acc += l; }
    w.segs = segs;
    w.pathAt = s => {
      s = clamp(s, 0, acc - 0.01);
      const g = segs.find(x => s >= x.s && s < x.s + x.l) || segs[segs.length - 1];
      const f = (s - g.s) / g.l, dx = (g.b.x - g.a.x) / g.l, dz = (g.b.z - g.a.z) / g.l;
      return { x: lerp(g.a.x, g.b.x, f), z: lerp(g.a.z, g.b.z, f), dx, dz };
    };
    w.progress = t => { const k = clamp((t - sc.t0) / (sc.t1 - sc.t0), 0, 1) * N_; const i = Math.floor(k); const c = lerp(cum[i], cum[Math.min(N_, i + 1)], k - i); return 14 + (cum[N_] ? c / cum[N_] : k / N_) * L; };   // well inside, so the view behind them stays in the tunnel
    w.spot = m => {
      if (!m._spot || m._spotOf !== w) {
        const j = rng(hash(m.guid || m.kill || m.spawn));
        const p = w.pathAt(w.progress(m.spawn) + (m.boss ? 8 : 3.8 + j() * 1.6)); const side = m.boss ? 0 : (j() - 0.5) * 4.5;
        m._spot = [p.x - p.dz * side, p.z + p.dx * side]; m._spotOf = w;
      }
      return m._spot;
    };
    w.rooms = mobs.filter(m => m.boss).map(m => { const s = w.progress(m.spawn) + 8; return { ...w.pathAt(s), s }; });
    return w;
  }

  async function build(sc) {
    const my = ++ticket;
    const group = new THREE.Group();
    const seed = hash(sc.kind === "field" ? sc.map : sc.name + sc.t0), r = rng(seed);
    let w = { sc, group, mobs: new Map(), view, ground: () => 0 };
    const chase = view === "chase";
    if (sc.kind === "field") {
      const asked = chase ? loadAround(sc.map) : null, askedSky = chase ? loadSky(sc.map) : null;
      const tex = await loadImage(sc.map), ar = await asked, skyData = await askedSky;
      if (my !== ticket) return null;
      const aspect = tex && tex.image ? tex.image.height / tex.image.width : 2 / 3;
      const mates = {};
      for (const [name, list] of Object.entries(M.mates[sc.map] || {})) {
        const pts = list.map(p => ({ t: T(p[0]), x: p[1], y: p[2] })).filter(p => p.t >= sc.t0 - 60000 && p.t <= sc.t1 + 60000 && typeof p.y === "number");
        if (pts.length) mates[name] = pts;
      }
      const all = sc.pts.concat(...Object.values(mates));
      const xs = all.map(p => p.x), ys = all.map(p => p.y);
      const ext = Math.max(Math.max(...xs) - Math.min(...xs), (Math.max(...ys) - Math.min(...ys)) * aspect);
      const span = clamp(ext * 1.3, 8, 100);
      const cx = (Math.max(...xs) + Math.min(...xs)) / 2, cy = (Math.max(...ys) + Math.min(...ys)) / 2;
      // the map view fits the walk on screen; the third-person view keeps the world about life size
      let walked = 0; for (let k = 1; k < sc.pts.length; k++) { const a = sc.pts[k - 1], b = sc.pts[k]; if (b.t - a.t <= GAP) walked += Math.hypot(b.x - a.x, (b.y - a.y) * aspect); }
      const A = chase ? clamp(Math.min(1000, 1500 / Math.max(0.01, ext / 100), 10 * Math.max(2, sc.walk) * 100 / Math.max(0.01, walked)), 40, 1000) : clamp(5000 / span, 50, 600);
      const X = x => (x - cx) / 100 * A, Z = y => (y - cy) / 100 * A * aspect;
      w.track = sc.pts.map(p => ({ t: p.t, X: X(p.x), Z: Z(p.y) }));
      w.mates = Object.fromEntries(Object.entries(mates).map(([n, pts]) => [n, pts.map(p => ({ t: p.t, X: X(p.x), Z: Z(p.y) }))]));
      w.place = k => k ? [X(k.x), Z(k.y)] : null;
      w.zoneSky = chase ? S.zoneSky(skyData) : null; w.mapAt = (wx, wz) => [cx + wx / A * 100, cy + wz / (A * aspect) * 100];
      if (chase) {
        const sample = S.imageSampler(tex && tex.image);
        const xs2 = w.track.map(p => p.X).concat(...Object.values(w.mates).map(l => l.map(p => p.X))), zs2 = w.track.map(p => p.Z).concat(...Object.values(w.mates).map(l => l.map(p => p.Z)));
        const size = clamp(Math.max(Math.max(...xs2) - Math.min(...xs2), Math.max(...zs2) - Math.min(...zs2)) + 260, 260, 1800);
        const tc = { x: (Math.max(...xs2) + Math.min(...xs2)) / 2, z: (Math.max(...zs2) + Math.min(...zs2)) / 2 };
        // what the world database places near the way: things to draw, and who lives there
        let stuff = null;
        if (ar) {
          const taken = new Set(), things = [], folk = [], half = size / 2 - 6;
          for (const [k, id, px, py] of ar.spawns) {
            const x = X(px), z = Z(py);
            if (Math.abs(x - tc.x) > half || Math.abs(z - tc.z) > half) continue;
            if (k === "o") {
              const th = TH.thingOf(ar.objects[id]), key = Math.round(x / 3) + ":" + Math.round(z / 3);
              // ore and herbs have many places they may come up, a few at a time
              if (!th || taken.has(key) || (th.some && hash(px + ":" + py) % 100 >= 45)) continue;
              taken.add(key); things.push({ x, z, ...th });
            } else {
              const n = ar.npcs[id], key = "n" + Math.round(x / 2.6) + ":" + Math.round(z / 2.6);
              if (!n || !TH.dweller(n.name) || taken.has(key)) continue;
              taken.add(key); folk.push({ x, z, n });
            }
          }
          stuff = { things: things.slice(0, 260), folk: folk.slice(0, 500) };
        }
        outdoors(w, { cx: tc.x, cz: tc.z, size, seed, biome: sc.biome, avoid: w.track.map(p => [p.X, p.Z]), around: stuff,
          sample: sample ? (x, z) => sample((cx + x / A * 100) / 100, (cy + z / (A * aspect) * 100) / 100) : null });
      } else {
        if (tex) {
          const plane = new THREE.Mesh(new THREE.PlaneGeometry(A, A * aspect), new THREE.MeshStandardMaterial({ map: tex, roughness: 1 }));
          plane.rotation.x = -Math.PI / 2; plane.position.set(X(50), 0, Z(50));
          group.add(plane);
          const under = new THREE.Mesh(new THREE.PlaneGeometry(A * 6, A * 6), new THREE.MeshBasicMaterial({ color: 0x15120e }));
          under.rotation.x = -Math.PI / 2; under.position.y = -0.05; group.add(under);
        } else meadow(group, r, seed, w.track);
        ribbon(group, w.track, 0.32, null, w);
        for (const [n, pts] of Object.entries(w.mates)) { const hr = heroOf.get(n); if (hr) ribbon(group, pts, 0.14, hr.color, null); }
        flatLight(0x15120e, 60, 220, 1.1, 1.6, 0, 0xfff3b0);
      }
    } else {
      Object.assign(w, walkway(sc, r));
      const look = TH.wingOf(sc.look, M.monsters.filter(m => m.scene === sc && m.boss).map(m => m.title || m.name || ""));   // which wing, by who is fought in it
      if (chase && sc.theme === "dungeon" && !look.open) {
        // a long run does not stay the same all the way: from half way (a third, two thirds when longer still) a look of the same family
        const n = sc.dur >= 480 ? 3 : sc.dur >= 240 ? 2 : 1, cuts = [];
        for (let k = 1; k < n; k++) cuts.push(w.progress(M.realOf(sc, sc.off + sc.dur * k / n)));
        const tn = S.tunnel(w.segs, w.rooms, seed, TH.dungeonActs(look, n), cuts);
        group.add(tn.group); w.tunnel = tn; w.look = look; w.acts = tn.acts.length > 1 ? tn.acts : null; w.act = 0; w.lights = tn.lights; w.flames = tn.group.userData.flames; w.air = look.air;
        scene.fog = new THREE.Fog(look.fog, 10, look.far); scene.background = new THREE.Color(look.fog);
        hemi.color.set(look.hemi[0]); hemi.groundColor.set(look.hemi[1]); hemi.intensity = look.hemi[2]; sun.intensity = 0; sun.castShadow = false;
        torch.intensity = 26; torch.distance = 18; torch.color.set(look.torch).lerp(new THREE.Color(0xffffff), 0.45);
      } else if (chase) {
        const pts = []; for (const g of w.segs) pts.push([g.a.x, g.a.z]); pts.push([w.segs[w.segs.length - 1].b.x, w.segs[w.segs.length - 1].b.z]);
        const xs = pts.map(p => p[0]), zs = pts.map(p => p[1]);
        outdoors(w, { cx: (Math.max(...xs) + Math.min(...xs)) / 2, cz: (Math.max(...zs) + Math.min(...zs)) / 2, size: clamp(Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...zs) - Math.min(...zs)) + 260, 260, 1400),
          seed, biome: sc.biome, avoid: pts, road: sc.theme !== "flight", lush: 0.35, sample: null });
      } else if (sc.theme === "dungeon" && !look.open) dungeon(group, w.segs, w.rooms, r, seed, look); else forestRoad(group, w.segs, r, seed);
    }
    for (const l of lamps) l.intensity = 0;
    return w;

    function outdoors(w, o) {
      const tr = S.terrain(o);
      const trees = S.scatter(tr, o), sg = S.sights(tr, o, o.biome || {});
      group.add(tr.group, trees, sg.group);
      w.ground = tr.ground; w.terrain = tr; w.trees = trees; w.flames = sg.flames; w.lights = sg.lights; w.biome = o.biome || {}; w.air = w.airBase = w.biome.air || null; w.mapped = !!o.sample; w.local = { snow: 0, water: 0, forest: 0 };
      if (o.around) {
        const th = S.things(tr, o.around.things.filter(t => tr.pathDist(t.x, t.z) > 1.8 && (t.wet || tr.info(t.x, t.z).b.water < 0.4)), o.seed);
        group.add(th.group); w.flames = w.flames.concat(th.flames); w.lights = w.lights.concat(th.lights);
        // who lives here: only the nearest few are drawn at a time (see dwellers)
        w.dwell = { live: new Map(), at: 0, clock: 0, list: o.around.folk.filter(f => tr.pathDist(f.x, f.z) > 2.4).map((f, i) => {
          const small = (f.n.level || 0) <= 1 && f.n.side === "AH", arch = F.archetype(f.n.name);
          return { x: f.x, z: f.z, ph: (hash(f.n.name + i) % 628) / 100, roam: small || arch !== "humanoid",
            m: { name: f.n.name, quiet: true, kill: 0, spawn: i * 37, as: small && arch === "humanoid" ? "beast" : null, size: small ? 0.4 : 1, hostile: !f.n.side } };
        }) };
      }
      if (w.biome.grass !== false) { w.grass = S.grass(tr, windTime); scene.add(w.grass.group); }
      w.outdoors = true;
      scene.background = null; sun.castShadow = true; torch.intensity = 0;
    }
  }
  let flatMote = 0xfff3b0;
  function flatLight(fog, near, far, hemiI, sunI, torchI, mote) {
    scene.fog = new THREE.Fog(fog, near, far); scene.background = new THREE.Color(fog);
    hemi.color.set(0xfff2dd); hemi.groundColor.set(0x2a2018); hemi.intensity = hemiI; sun.intensity = sunI; sun.color.set(0xfff0d6); sun.castShadow = false;
    sun.position.set(30, 60, 20); sun.target.position.set(0, 0, 0); torch.intensity = torchI; torch.distance = 34; torch.color.set(0xffa04a); flatMote = mote;
  }

  function ribbon(group, pts, width, color, w) {
    const n = pts.length; if (n < 2) return;
    const pos = new Float32Array((n - 1) * 18), col = new Float32Array((n - 1) * 18);
    const c0 = new THREE.Color(0x39d0ff), c1 = new THREE.Color(0xff4d8d), fixed = color ? new THREE.Color(color) : null, c = new THREE.Color();
    for (let k = 1; k < n; k++) {
      const a = pts[k - 1], b = pts[k], dx = b.X - a.X, dz = b.Z - a.Z, l = Math.hypot(dx, dz) || 1;
      const nx = -dz / l * width, nz = dx / l * width, skip = b.t - a.t > GAP, y = color ? 0.05 : 0.07;
      const quad = [[a.X + nx, a.Z + nz], [a.X - nx, a.Z - nz], [b.X + nx, b.Z + nz], [b.X - nx, b.Z - nz], [b.X + nx, b.Z + nz], [a.X - nx, a.Z - nz]];
      c.copy(fixed || c0.clone().lerp(c1, k / n));
      quad.forEach(([x, z], v) => { const o = (k - 1) * 18 + v * 3; pos[o] = skip ? a.X : x; pos[o + 1] = y; pos[o + 2] = skip ? a.Z : z; col[o] = c.r; col[o + 1] = c.g; col[o + 2] = c.b; });
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3)); geo.setAttribute("color", new THREE.BufferAttribute(col, 3));
    const mesh = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, opacity: color ? 0.55 : 0.9, side: THREE.DoubleSide, depthWrite: false }));
    mesh.renderOrder = 2; group.add(mesh);
    if (w) w.trail = { geo, pts }; else (group.userData.mates = group.userData.mates || []).push({ geo, pts });
  }
  function grassPlane(group, seed, cx = 0, cz = 0) {
    const tex = grassTex(seed); tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.repeat.set(40, 40);
    const g = new THREE.Mesh(new THREE.PlaneGeometry(800, 800), new THREE.MeshStandardMaterial({ map: tex, roughness: 1 }));
    g.rotation.x = -Math.PI / 2; g.position.set(cx, 0, cz); group.add(g);
  }
  function meadow(group, r, seed, track) { grassPlane(group, seed); trees(group, r, 260, 140, (x, z) => !track.some(p => Math.hypot(p.X - x, p.Z - z) < 4)); }
  function trees(group, r, count, radius, ok) {
    const trunkG = new THREE.CylinderGeometry(0.18, 0.26, 1.4, 6), leafG = new THREE.ConeGeometry(1.3, 3.2, 7);
    const trunk = new THREE.InstancedMesh(trunkG, new THREE.MeshStandardMaterial({ color: 0x5a3d26, roughness: 1 }), count);
    const leaf = new THREE.InstancedMesh(leafG, new THREE.MeshStandardMaterial({ color: 0x2f5a2a, roughness: 0.9, flatShading: true }), count);
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3(), c = new THREE.Color(), up = new THREE.Vector3(0, 1, 0);
    let n = 0;
    for (let k = 0; k < count * 4 && n < count; k++) {
      const x = (r() - 0.5) * radius * 2, z = (r() - 0.5) * radius * 2;
      if (!ok(x, z)) continue;
      const sc = 0.7 + r() * 0.9;
      q.identity(); m.compose(p.set(x, 0.7 * sc, z), q, s.set(sc, sc, sc)); trunk.setMatrixAt(n, m);
      q.setFromAxisAngle(up, r() * 6); m.compose(p.set(x, 2.9 * sc, z), q, s.set(sc, sc, sc)); leaf.setMatrixAt(n, m);
      leaf.setColorAt(n, c.setHSL(0.27 + r() * 0.08, 0.45, 0.22 + r() * 0.1));
      n++;
    }
    trunk.count = leaf.count = n; group.add(trunk, leaf);
  }
  function forestRoad(group, segs, r, seed) {
    const cx = segs.reduce((n, g) => n + g.a.x, 0) / segs.length, cz = segs.reduce((n, g) => n + g.a.z, 0) / segs.length;
    grassPlane(group, seed, cx, cz);
    const road = new THREE.MeshStandardMaterial({ color: 0x8a6c47, roughness: 1 });
    for (const g of segs) {
      const m = new THREE.Mesh(new THREE.PlaneGeometry(g.l + 5, 5), road);
      m.rotation.x = -Math.PI / 2; m.rotation.z = -Math.atan2(g.b.z - g.a.z, g.b.x - g.a.x);
      m.position.set((g.a.x + g.b.x) / 2, 0.02, (g.a.z + g.b.z) / 2); group.add(m);
    }
    const near = (x, z) => segs.some(g => { const t = clamp(((x - g.a.x) * (g.b.x - g.a.x) + (z - g.a.z) * (g.b.z - g.a.z)) / (g.l * g.l), 0, 1); return Math.hypot(x - lerp(g.a.x, g.b.x, t), z - lerp(g.a.z, g.b.z, t)) < 5; });
    const sub = new THREE.Group(); trees(sub, r, 420, 160, (x, z) => !near(x + cx, z + cz)); sub.position.set(cx, 0, cz); group.add(sub);
    flatLight(0x1d2418, 40, 150, 1.0, 1.3, 0, 0xd8ff9a);
  }
  function dungeon(group, segs, rooms, r, seed, look) {
    const W = 8, tex = stoneTex(seed); tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
    const wallMat = new THREE.MeshStandardMaterial({ color: new THREE.Color(look.wall).multiplyScalar(0.3), roughness: 1, flatShading: true });
    const pillarMat = new THREE.MeshStandardMaterial({ color: new THREE.Color(look.wall).multiplyScalar(0.5), roughness: 0.9, flatShading: true });
    const flameMat = new THREE.SpriteMaterial({ map: GLOW, color: look.torch, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false });
    const pillarG = new THREE.BoxGeometry(0.9, 3.2, 0.9), wallG = new THREE.BoxGeometry(1, 1.6, 0.7);
    const inRoom = (x, z) => rooms.some(c => Math.hypot(x - c.x, z - c.z) < 12.5);
    const flames = [];
    for (const g of segs) {
      const ang = -Math.atan2(g.b.z - g.a.z, g.b.x - g.a.x), mx = (g.a.x + g.b.x) / 2, mz = (g.a.z + g.b.z) / 2;
      const ft = tex.clone(); ft.needsUpdate = true; ft.repeat.set((g.l + W) / 4, W / 4);
      const fl = new THREE.Mesh(new THREE.BoxGeometry(g.l + W, 0.3, W), new THREE.MeshStandardMaterial({ map: ft, roughness: 0.95 }));
      fl.position.set(mx, -0.15, mz); fl.rotation.y = ang; group.add(fl);
      const dx = (g.b.x - g.a.x) / g.l, dz = (g.b.z - g.a.z) / g.l;
      for (const side of [-1, 1]) {
        for (let s = W * 0.1; s < g.l - W * 0.1 - 0.5; s += 4) {
          const l = Math.min(4, g.l - W * 0.1 - s), c = s + l / 2;
          const wx = g.a.x + dx * c - dz * side * (W / 2 + 0.3), wz = g.a.z + dz * c + dx * side * (W / 2 + 0.3);
          if (inRoom(wx, wz)) continue;
          const wall = new THREE.Mesh(wallG, wallMat); wall.scale.set(l, 1 + r() * 0.25, 1);
          wall.position.set(wx, 0.8, wz); wall.rotation.y = ang; group.add(wall);
        }
        for (let s = 3; s < g.l - 2; s += 6) {
          const px = g.a.x + dx * s - dz * side * (W / 2), pz = g.a.z + dz * s + dx * side * (W / 2);
          if (inRoom(px, pz)) continue;
          const p = new THREE.Mesh(pillarG, pillarMat); p.position.set(px, 1.6, pz); group.add(p);
          if (((s / 6) | 0) % 2 === 0) { const f = new THREE.Sprite(flameMat.clone()); f.position.set(px + dz * side * 0.7, 2.6, pz - dx * side * 0.7); f.scale.setScalar(1.3); f.userData.ph = r() * 6; group.add(f); flames.push(f); }
        }
      }
    }
    for (const c of rooms) {
      const ft = tex.clone(); ft.needsUpdate = true; ft.repeat.set(5, 5);
      const fl = new THREE.Mesh(new THREE.CylinderGeometry(11, 11, 0.3, 40), new THREE.MeshStandardMaterial({ map: ft, roughness: 0.95 }));
      fl.position.set(c.x, -0.13, c.z); group.add(fl);
      const rune = new THREE.Mesh(new THREE.RingGeometry(5.2, 5.6, 48), new THREE.MeshBasicMaterial({ color: look.rune, transparent: true, opacity: 0.55, side: THREE.DoubleSide }));
      rune.rotation.x = -Math.PI / 2; rune.position.set(c.x, 0.04, c.z); group.add(rune); (group.userData.runes = group.userData.runes || []).push(rune);
      for (let k = 0; k < 10; k++) { const a = k / 10 * Math.PI * 2; const p = new THREE.Mesh(pillarG, pillarMat); p.position.set(c.x + Math.cos(a) * 11.5, 2.2, c.z + Math.sin(a) * 11.5); p.scale.y = 1.4; group.add(p);
        const f = new THREE.Sprite(flameMat.clone()); f.material.color.set(look.hall); f.position.set(c.x + Math.cos(a) * 10.8, 4.6, c.z + Math.sin(a) * 10.8); f.scale.setScalar(1.4); f.userData.ph = r() * 6; group.add(f); flames.push(f); }
    }
    group.userData.flames = flames;
    flatLight(look.fog, 14, 60, 0.4, 0.25, 60, look.air ? look.air.color : 0xffc27a); torch.color.set(look.torch).lerp(new THREE.Color(0xffffff), 0.4);
  }

  // ---- monsters: jointed figures by kind (people dressed by name, beasts shaped by name, oozes), kept in pools
  const pools = {};
  function takeMob(m) {
    const arch = m.pvp ? "humanoid" : m.as || F.archetype(m.name), hs = hash(m.name || "");
    const bform = m.boss && arch !== "beast" ? TH.bossForm(m.title || m.name) : null, kind = bform || (m.boss && arch !== "beast" ? "humanoid" : arch);   // an elemental lord, a dragon: bodies only bosses have
    let look = m.pvp ? F.heroLook(Object.keys(WEAPON)[hs % 9]) : kind === "humanoid" ? F.foeLook(m.name, hs) : null; const shape = kind === "beast" ? F.beastShape(m.name) : null, form = kind === "blob" ? F.blobForm(m.name) : null;
    // a boss has a look of its own: body, colours and a glow after its name and the damage it dealt
    const style = m.boss ? TH.bossStyle(m.title || m.name, m.school, look, m.scene && m.scene.look && m.scene.look.key) : null;
    if (style && look) look = style;
    const key = kind === "humanoid" ? `h:${look.head}:${look.gear}:${look.weapon}:${look.robe ? 1 : 0}:${look.shield ? 1 : 0}:${look.spikes ? 1 : 0}:${look.offhand ? 1 : 0}:${look.bulk || 1}:${look.weapon === "staff" ? look.orb || 0 : 0}:${look.naga ? 1 : 0}:${look.wings ? 1 : 0}:${look.cape ? 1 : 0}` : bform ? "x:" + bform : kind === "beast" ? "b:" + shape : "o:" + form;
    const list = pools[key] || (pools[key] = []);
    let o = list.pop();
    if (!o) {
      const rig = bform === "elemental" ? F.elementalLord({ color: 0x6a5a4a }) : bform === "dragon" ? F.dragon({ color: 0x6a2a24 }) : kind === "beast" ? F.beast({ color: 0x6b5034, shape }) : kind === "blob" ? F.blob({ color: 0x3fb8a0, form })
        : F.humanoid({ armor: 0x6a2a24, trim: 0x3a1a14, skin: 0xc79a74, hair: 0x1a1410, ...look, scale: 1 });
      const g = new THREE.Group();
      const shadow = new THREE.Mesh(G.disc, shadowMat); shadow.rotation.x = -Math.PI / 2; shadow.position.y = 0.03;
      const ring = new THREE.Mesh(G.ring, new THREE.MeshBasicMaterial({ color: 0xff3b2f, transparent: true, opacity: 0.7, side: THREE.DoubleSide, depthWrite: false }));
      ring.rotation.x = -Math.PI / 2; ring.position.y = 0.05;
      const barRim = new THREE.Sprite(new THREE.SpriteMaterial({ color: 0xf3ead9, transparent: true, opacity: 0.55, depthTest: false }));
      const barBg = new THREE.Sprite(new THREE.SpriteMaterial({ color: 0x1a1612, transparent: true, opacity: 0.92, depthTest: false }));
      const barFg = new THREE.Sprite(new THREE.SpriteMaterial({ color: 0x5bd85b, transparent: true, depthTest: false }));
      barRim.center.set(0, 0.5); barBg.center.set(0, 0.5); barFg.center.set(0, 0.5);
      barRim.renderOrder = 7; barBg.renderOrder = 8; barFg.renderOrder = 9;        // drawn in this order: rim, backing, bar
      let crown = null;
      if (kind === "humanoid") {                                   // worn by a boss
        crown = new THREE.Group(); const gold = rig.mats[6];
        for (let k = 0; k < 6; k++) { const c = new THREE.Mesh(G.crown, gold); const a = k / 6 * Math.PI * 2; c.position.set(Math.cos(a) * 0.17, 0.24, Math.sin(a) * 0.17); crown.add(c); }
        rig.head.add(crown);
      }
      g.add(rig.root, shadow, ring, barRim, barBg, barFg);
      o = { key, kind, g, rig, crown, ring, barRim, barBg, barFg, label: null, act: null, flinch: 0, lungeDir: new THREE.Vector3(), phase: 0, h0: rig.height };
    }
    const boss = !!m.boss, sc = (boss ? (look && look.scale) || 2.2 : (1.0 + (hs % 30) / 100) * (look && look.scale || 1)) * (kind === "beast" ? 1.15 : 1) * (m.size || 1);
    o.rig.root.scale.setScalar(sc); o.sc = sc; o.rig.root.visible = true; o.rig.root.position.y = 0; o.popped = false; o.riseAt = 0;
    o.end = boss ? hash((m.title || "") + m.kill) % 4 : 0;       // falls back, falls forward, sinks away, bursts
    const mats = o.rig.mats;
    if (kind === "humanoid") {
      const armor = boss ? style.armor : FOE_ARMOR[hs % FOE_ARMOR.length];
      mats[0].color.set(armor); mats[1].color.set(armor).multiplyScalar(0.55); mats[2].color.set(look.skin || (m.quiet && !m.hostile ? 0xc79a74 : FOE_SKIN[(hs >>> 3) % FOE_SKIN.length])); mats[3].color.set(HAIR[(hs >>> 5) % HAIR.length]);
      mats[4].color.set(boss ? style.aura : look.head === "skull" ? 0x6ad8ff : 0x1a1410);
      o.crown.visible = boss;
      if (o.rig.root.userData.cape) o.rig.root.userData.cape.material.color.set(boss ? style.armor : 0x5a2a20).multiplyScalar(0.6);
    } else if (bform) { mats[0].color.set(style.armor).lerp(new THREE.Color(0x6a6058), bform === "elemental" ? 0.4 : 0); mats[1].color.copy(mats[0].color).multiplyScalar(0.5); mats[2].color.set(style.aura); }
    else if (kind === "beast") { const pal = shape === "spider" ? [0x2a2420, 0x3a3a2a, 0x4a2a1a] : o.rig.colors || BEAST_FUR, c = new THREE.Color(pal[hs % pal.length]); mats[0].color.copy(c); mats[1].color.copy(c).multiplyScalar(0.5); }
    else { const pal = o.rig.colors || BLOB_COLOR, c = new THREE.Color(pal[hs % pal.length]); mats[0].color.copy(c); mats[0].emissive.copy(c).multiplyScalar(0.25); }
    o.rig.base = mats.map(x => x.color.clone());
    o.H = o.h0 * sc;
    o.ring.scale.setScalar(boss ? 2.4 : kind === "beast" ? 1.4 : 1);
    o.ring.material.color.set(boss ? style.aura : 0xff3b2f);
    if (boss) {                                                    // lights circling it
      o.aura = new THREE.Group();
      for (let k = 0; k < style.orbs; k++) { const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color: style.aura, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false })); sp.scale.setScalar(0.9); o.aura.add(sp); }
      o.g.add(o.aura);
    }
    const bw = boss ? 2.2 : 1.3, by = o.H + 0.3;
    o.barBg.scale.set(bw, 0.15, 1); o.barBg.position.set(-bw / 2, by, 0);
    o.barRim.scale.set(bw + 0.08, 0.23, 1); o.barRim.position.set(-bw / 2 - 0.04, by, 0);
    o.barFg.position.copy(o.barBg.position); o.barFg.scale.copy(o.barBg.scale); o.barW = bw;
    o.ring.visible = o.barRim.visible = o.barBg.visible = o.barFg.visible = !m.quiet;
    if (m.quiet) { o.label = textSprite(m.name, { color: m.hostile ? "#e8b8a8" : "#d8e8b0", size: 20, scale: 0.008 }); o.label.position.y = o.H + 0.25; o.g.add(o.label); }
    else if (boss || m.pvp || heroes.length <= 5) { o.label = textSprite((boss ? m.title : m.pvp ? "⚔ " + m.name : m.name) || "怪物", { color: boss ? "#e6a8ff" : m.pvp ? "#ff7a6a" : "#ffb3a8", size: boss ? 30 : 22, scale: boss ? 0.016 : 0.011 }); o.label.position.y = by + (boss ? 0.65 : 0.4); o.g.add(o.label); }
    o.act = null; o.flinch = 0; o.cc = null;
    scene.add(o.g);
    return o;
  }
  // ---- who lives here: the creatures and people the world database places near the way. Only the nearest few
  // are drawn, coming and going as the party moves; beasts amble about their spot, people stand at theirs.
  function dwellers(dt, now, lead) {
    const D = world.dwell, c = cam.target, far = 58, max = phone && phone.matches ? 8 : 14;
    if (playing) D.clock += dt;
    if (now - D.at > 400) {
      D.at = now;
      const pick = [];
      for (const s of D.list) {
        const d2 = (s.x - c.x) ** 2 + (s.z - c.z) ** 2;
        if (d2 < far * far * (D.live.has(s) ? 1.25 : 1) && (s.x - lead.x) ** 2 + (s.z - lead.z) ** 2 > 16) pick.push([d2, s]);
      }
      pick.sort((a, b) => a[0] - b[0]);
      const keep = new Set(pick.slice(0, max).map(p => p[1]));
      for (const s of D.live.keys()) s.out = !keep.has(s);
      for (const s of keep) if (!D.live.has(s)) { const o = takeMob(s.m); o.k = 0; D.live.set(s, o); }
    }
    for (const [s, o] of D.live) {
      o.k = clamp(o.k + (s.out ? -dt : dt) * 1.4, 0, 1);
      if (s.out && o.k <= 0) { releaseMob(o); D.live.delete(s); continue; }
      let x = s.x, z = s.z, walk = 0;
      if (s.roam) {
        const a = D.clock * 0.16 + s.ph, b = D.clock * 0.11 + s.ph * 1.7, vx = Math.cos(a) * 0.16 * 1.7, vz = Math.cos(b) * 0.11 * 1.7;
        x += Math.sin(a) * 1.7; z += Math.sin(b) * 1.7; walk = clamp(Math.hypot(vx, vz) / 0.2, 0, 1) * (playing ? 1 : 0);
        if (walk > 0.15) o.rig.root.rotation.y = Math.atan2(vx, vz);
        o.phase += dt * walk * 7;
      } else o.rig.root.rotation.y = s.ph;
      o.g.position.set(x, world.ground(x, z), z);
      o.rig.pose({ walk, phase: o.phase, act: null, f: 0, down: false, fall: 0, dir: 1, t: now / 1000 + s.ph });
      tint(o.rig, 0, o.k * nearK(o.g.position, o.H));
      if (o.label) o.label.material.opacity = o.k * 0.65;
    }
  }
  // held: a sheep in its place, a block of ice round it, or ice at its feet
  function hold(o, kind) {
    o.cc = kind; o.rig.root.visible = kind !== "sheep";
    if (kind === "sheep" && !o.sheep) { o.sheep = F.sheep(); o.g.add(o.sheep); }
    if (o.sheep) o.sheep.visible = kind === "sheep";
    const icy = kind === "ice" || kind === "snare";
    if (icy && !o.ice) { o.ice = new THREE.Mesh(G.ice, iceMat); o.g.add(o.ice); }
    if (o.ice) { o.ice.visible = icy; if (icy) { const hh = kind === "ice" ? o.H * 1.05 : 0.45; o.ice.scale.set(o.H * 0.6, hh, o.H * 0.6); o.ice.position.y = hh / 2; } }
  }
  function releaseMob(o) {
    scene.remove(o.g); if (o.cc) hold(o, null);
    if (o.label) { o.g.remove(o.label); o.label.material.map.dispose(); o.label.material.dispose(); o.label = null; }
    if (o.aura) { o.g.remove(o.aura); for (const sp of o.aura.children) sp.material.dispose(); o.aura = null; }
    pools[o.key].push(o);
  }

  // ---- effects that live on the wall clock
  const fx = [];
  let numbers = 0;
  const lift = (v, dy) => new THREE.Vector3(v.x, v.y + dy, v.z);
  const add = (o, life, step, done) => { scene.add(o); fx.push({ o, life, age: 0, step, done }); };
  function burst(pos, color, n = 36, power = 5, life = 0.9) {
    const geo = new THREE.BufferGeometry(), p = new Float32Array(n * 3), v = [], floor = pos.y - 1.2;
    for (let k = 0; k < n; k++) { p[k * 3] = pos.x; p[k * 3 + 1] = pos.y; p[k * 3 + 2] = pos.z; const a = Math.random() * 6.28, u = Math.random() * 2 - 1, s = power * (0.4 + Math.random() * 0.6); v.push([Math.cos(a) * Math.sqrt(1 - u * u) * s, Math.abs(u) * s + 1.5, Math.sin(a) * Math.sqrt(1 - u * u) * s]); }
    geo.setAttribute("position", new THREE.BufferAttribute(p, 3));
    const pts = new THREE.Points(geo, new THREE.PointsMaterial({ map: GLOW, color, size: 0.55, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    add(pts, life, (dt, f) => { const a = geo.attributes.position.array; for (let k = 0; k < n; k++) { v[k][1] -= 9 * dt; a[k * 3] += v[k][0] * dt; a[k * 3 + 1] = Math.max(floor, a[k * 3 + 1] + v[k][1] * dt); a[k * 3 + 2] += v[k][2] * dt; } geo.attributes.position.needsUpdate = true; pts.material.opacity = 1 - f; });
  }
  function rise(pos, color, n = 18) {
    const geo = new THREE.BufferGeometry(), p = new Float32Array(n * 3), v = [];
    for (let k = 0; k < n; k++) { const a = Math.random() * 6.28, r = Math.random() * 0.6; p[k * 3] = pos.x + Math.cos(a) * r; p[k * 3 + 1] = pos.y + Math.random() * 0.8; p[k * 3 + 2] = pos.z + Math.sin(a) * r; v.push(1.2 + Math.random() * 1.5); }
    geo.setAttribute("position", new THREE.BufferAttribute(p, 3));
    const pts = new THREE.Points(geo, new THREE.PointsMaterial({ map: GLOW, color, size: 0.35, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    add(pts, 1.1, (dt, f) => { const a = geo.attributes.position.array; for (let k = 0; k < n; k++) a[k * 3 + 1] += v[k] * dt; geo.attributes.position.needsUpdate = true; pts.material.opacity = 1 - f; });
  }
  // a floating number or word, starting at `at` (already above whoever it is about)
  function number(text, at, color, { big = false, crit = false, small = false } = {}) {
    if (numbers > 34 && !crit && !big) return;
    const k = view === "chase" ? 0.8 : 1;
    const s = textSprite(text, { color, size: crit ? 40 : big ? 34 : small ? 20 : 26, scale: 0.012 * k });
    s.position.copy(at); s.position.x += (Math.random() - 0.5) * 1.6; s.position.z += (Math.random() - 0.5) * 0.8; s.position.y += Math.random() * 0.5;
    const drift = (Math.random() - 0.5) * 1.4;
    numbers++;
    add(s, crit ? 1.5 : big ? 2.2 : 1.15, (dt, f) => {
      s.position.y += dt * (big ? 0.8 : 1.9); s.position.x += dt * drift;
      const pop = crit ? (f < 0.12 ? 1 + (1 - f / 0.12) * 0.9 : 1) : 1; s.scale.copy(s.userData.base).multiplyScalar(pop);
      s.material.opacity = f < 0.65 ? 1 : 1 - (f - 0.65) / 0.35;
    }, () => { numbers--; });
  }
  const above = hr => lift(hr.g.position, 2.6);
  const overMob = o => lift(o.g.position, o.H + 0.9);
  function beam(pos, color) {
    const m = new THREE.Mesh(G.beam, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.6, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
    m.position.set(pos.x, pos.y + 7, pos.z);
    add(m, 2.2, (dt, f) => { m.scale.set(1 - f * 0.6, 1, 1 - f * 0.6); m.material.opacity = 0.6 * (1 - f); m.rotation.y += dt * 2; });
    burst(lift(pos, 0.4), color, 50, 4, 1.4);
  }
  function spark(pos, color, size = 1) {
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false }));
    s.position.copy(pos);
    add(s, 0.25, (dt, f) => { s.scale.setScalar((0.6 + f * 1.4) * size); s.material.opacity = 1 - f; });
  }
  function slash(at, from, color) {
    const m = new THREE.Mesh(G.slash, new THREE.MeshBasicMaterial({ color, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
    m.position.copy(at); m.lookAt(from); const spin = (Math.random() < 0.5 ? 1 : -1);
    m.rotateZ(Math.random() * Math.PI);
    add(m, 0.22, (dt, f) => { m.rotateZ(spin * dt * 9); m.scale.setScalar(0.8 + f * 0.5); m.material.opacity = 1 - f; });
  }
  function projectile(from, to, color, kind, onHit) {
    const life = kind === "range" ? 0.22 : 0.34;
    let m;
    if (kind === "range") m = new THREE.Mesh(G.arrow, new THREE.MeshBasicMaterial({ color: 0xf2e6c8 }));
    else {
      m = new THREE.Mesh(G.bolt, new THREE.MeshBasicMaterial({ color, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }));
      const glow = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false })); glow.scale.setScalar(1); m.add(glow);
    }
    const a = from.clone(), b = to.clone(); let trail = 0;
    m.position.copy(a);
    add(m, life, (dt, f) => {
      const prev = m.position.clone();
      m.position.lerpVectors(a, b, f); m.position.y += Math.sin(f * Math.PI) * (kind === "range" ? 0.5 : 0.9);
      if (kind === "range") m.lookAt(m.position.clone().add(m.position.clone().sub(prev)));
      else if ((trail += dt) > 0.03) { trail = 0; spark(m.position, color, 0.55); }
    }, onHit);
  }
  function ring(pos, color, grow = 1.4, life = 0.45) {
    const m = new THREE.Mesh(G.ring, new THREE.MeshBasicMaterial({ color, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
    m.rotation.x = -Math.PI / 2; m.position.set(pos.x, pos.y + 0.07, pos.z);
    add(m, life, (dt, f) => { m.scale.setScalar(1 + f * grow); m.material.opacity = 1 - f; });
  }
  const dropFx = () => { for (const e of fx.splice(0)) { scene.remove(e.o); dispose(e.o); } numbers = 0; };

  // ---- camera. Map view: orbit around the party. Third person: behind the recorder, turning with them.
  const cam = { theta: 0.35, phi: 0.92, r: 24, want: 24, target: new THREE.Vector3(), aim: new THREE.Vector3(), shake: 0, touched: -1e9,
    yaw: 0, heading: 0, yawOff: 0, pitch: 0.3, dist: 9, pos: new THREE.Vector3(), look: new THREE.Vector3() };
  const pointers = new Map(); let pinch = 0;
  const cv = renderer.domElement;
  const touch = () => { cam.touched = performance.now(); };
  cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); pointers.set(e.pointerId, [e.clientX, e.clientY]); touch(); });
  cv.addEventListener("pointermove", e => {
    if (!pointers.has(e.pointerId)) return;
    const [px, py] = pointers.get(e.pointerId); pointers.set(e.pointerId, [e.clientX, e.clientY]); touch();
    if (pointers.size === 1) {
      if (view === "chase") { cam.yawOff -= (e.clientX - px) * 0.006; cam.pitch = clamp(cam.pitch + (e.clientY - py) * 0.004, 0.02, 1.25); }
      else { cam.theta -= (e.clientX - px) * 0.006; cam.phi = clamp(cam.phi - (e.clientY - py) * 0.005, 0.25, 1.45); }
    } else if (pointers.size === 2) { const [a, b] = [...pointers.values()]; const dd = Math.hypot(a[0] - b[0], a[1] - b[1]); if (pinch) zoom(pinch / dd); pinch = dd; }
  });
  const up = e => { pointers.delete(e.pointerId); if (pointers.size < 2) pinch = 0; };
  const zoom = k => { if (view === "chase") cam.dist = clamp(cam.dist * k, 3.5, 40); else cam.r = clamp(cam.r * k, 6, 160); };
  cv.addEventListener("pointerup", up); cv.addEventListener("pointercancel", up);
  cv.addEventListener("wheel", e => { e.preventDefault(); if (performance.now() - openedAt < 2500) return; touch(); zoom(Math.exp(e.deltaY * 0.0012)); }, { passive: false });
  const angLerp = (a, b, f) => { let d = (b - a) % (Math.PI * 2); if (d > Math.PI) d -= Math.PI * 2; if (d < -Math.PI) d += Math.PI * 2; return a + d * f; };

  // ---- state
  let g = 0, playing = false, lastNow = performance.now(), lastG = 0, curScene = null, tickShown = -1, uiAt = 0, first = true, shownScene = null;
  let evAt = 0, hitAt = 0, now = 0, lampAt = 0, sceneAt0 = 0, intro = null;
  // ---- staged moments: time slows and the camera swings round whoever it is about.
  // o: { rank, dur (s), slow (replay s per s; none: the chosen speed), focus() -> position, sweep, dist, pitch, h, label }
  let cine = null, cineAt = -1e9;
  const TICK = M.events.filter(e => !e.quiet);                      // the lines of the ticker
  // 運鏡: the staged moments, the changing views and the shaking can be turned off for a steady picture
  let calm = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  try { const v = localStorage.getItem("rp-motion"); if (v) calm = v === "calm"; } catch (e) { /* the default */ }
  const motion = h("button", "rp-mo"); motion.type = "button"; motion.title = "運鏡：慢動作特寫、自動換視角與震動。關掉後畫面保持平穩";
  const showMotion = () => { motion.textContent = calm ? "🎬 運鏡：關" : "🎬 運鏡：開"; };
  motion.addEventListener("click", () => { calm = !calm; try { localStorage.setItem("rp-motion", calm ? "calm" : "full"); } catch (e) { /* not kept */ } showMotion(); if (calm) endCine(); });
  showMotion();
  const phone = window.matchMedia ? window.matchMedia("(max-width:640px)") : null;
  const placeMotion = () => { if (phone && phone.matches) menu.append(motion); else row.insertBefore(motion, help); };
  placeMotion(); if (phone && phone.addEventListener) phone.addEventListener("change", placeMotion);
  // ---- 旁白: lines told over the replay. ctx.narration is the session told in one or more styles
  // ([{ style, label, lines }], or just the lines of one), a line being { t, by, text, audio } with t and by
  // moments of the session. A line starts when the replay reaches its moment and is shown as a subtitle; it is
  // spoken from its sound file when it has one, else by the browser's own voice. The replay waits at `by` (at
  // the latest where the next line starts) for a line still being told, so what is said never falls behind
  // what is seen. A spoken file says how long it is, so a line longer than the film it has is not waited for
  // at its end: it is said a little faster (a tenth at most) and the film runs slower from the line's start
  // (to three tenths of its speed at the slowest), the two ending together; only what is left after that is waited for.
  const told = ctx.narration || [];
  // every line is told: one at a moment no scene shows (between two, before the first, after the last) at the nearest edge of what is
  const sayAt = t => { const r = M.replayOf(t); if (r != null) return r; const s = M.scenes.find(x => x.t0 > t); return s ? s.off : M.total; };
  const STYLES = (told.length && told[0] && Array.isArray(told[0].lines) ? told : [{ style: "story", label: "旁白", lines: told }]).map(st => {
    const lines = spread((st.lines || []).filter(l => l && l.text && l.t).map(l => ({ text: String(l.text), audio: l.audio || null, aside: !!l.aside, r: sayAt(T(l.t)), by: l.by ? sayAt(T(l.by)) : null }))
      .filter(l => l.r != null).sort((a, b) => a.r - b.r), M.total);
    lines.forEach((l, i) => { l.r = clamp(l.r, 0, M.total); l.by =Math.max(l.r + 1, Math.min(l.by ?? Infinity, lines[i + 1] ? lines[i + 1].r - 0.4 : M.total)); });
    return { style: st.style, label: st.label || st.style, lines };
  }).filter(st => st.lines.length);
  let NAR = STYLES.length ? STYLES[0].lines : [];
  try { const st = STYLES.find(x => x.style === localStorage.getItem("rp-nar-style")); if (st) NAR = st.lines; } catch (e) { /* the first */ }
  const synth = window.speechSynthesis || null;
  let narMode = NAR.length ? "voice" : "off", narAt = 0, narNow = null, narStop = null, narHold = null, narLeft = null;
  try { const v = localStorage.getItem("rp-nar"); if (NAR.length && ["voice", "text", "off"].includes(v)) narMode = v; } catch (e) { /* the default */ }
  const hush = () => { const stop = narStop; narNow = null; narStop = narHold = narLeft = null; if (stop) stop(); narEl.classList.remove("on"); };
  // how much of its speed the film keeps while the line now told is longer than the film it has left
  const narPace = rate => {
    const left = narNow && narLeft ? narLeft() : null; if (left == null) return 1;
    const have = (narNow.by - g) / rate; return have >= left ? 1 : clamp(have / left, 0.3, 1);
  };
  const narVoice = () => {
    const score = v => (/TW|Hant/i.test(v.lang) ? 4 : 0) + (/Natural|Neural|Online/i.test(v.name) ? 2 : 0) + (/HsiaoChen|曉臻/i.test(v.name) ? 1 : 0);
    return synth.getVoices().filter(v => /^(zh|cmn)/i.test(v.lang)).sort((a, b) => score(b) - score(a))[0] || null;
  };
  function tell(l) {
    hush(); narNow = l; narEl.textContent = l.text; narEl.classList.add("on");
    const done = () => { if (narNow === l) hush(); };
    l.left = null;
    if (narMode === "voice" && l.audio) {
      const a = new Audio(l.audio); a.onended = a.onerror = done;
      a.onloadedmetadata = () => { const have = (l.by - g) / (+speed.value || 1); if (isFinite(a.duration) && a.duration > have) a.playbackRate = clamp(a.duration / Math.max(have, 0.5), 1, 1.1); };
      a.play().catch(done);
      narStop = () => { a.onended = a.onerror = a.onloadedmetadata = null; a.pause(); }; narHold = on => { if (on) a.pause(); else a.play().catch(done); };
      narLeft = () => isFinite(a.duration) ? (a.duration - a.currentTime) / a.playbackRate + 0.15 : null;
    } else if (narMode === "voice" && synth) {
      const u = new SpeechSynthesisUtterance(l.text), v = narVoice(); if (v) u.voice = v; u.lang = v ? v.lang : "zh-TW";
      u.onend = u.onerror = done; l.u = u;                          // kept, or the browser may drop it before it ends
      narStop = () => { u.onend = u.onerror = null; synth.cancel(); }; narHold = on => { if (on) synth.pause(); else synth.resume(); };
      synth.cancel(); synth.resume(); synth.speak(u);
    } else l.left = 1.2 + l.text.length / 5.5;                      // read, not heard: as long as reading it takes
  }
  // ---- 音效: a short sound at a moment of the replay (ctx.sounds: moment -> address; the same for every
  // session). Only while playing, not twice within `gap` ms, and quieter while a line is being spoken.
  const SFX = ctx.sounds || {}, sfxLast = {};
  let sfxOn = true;
  try { sfxOn = localStorage.getItem("rp-sfx") !== "off"; } catch (e) { /* on */ }
  function sfx(key, vol = 0.5, gap = 700) {
    if (!sfxOn || !SFX[key] || !playing || first) return;
    const at = performance.now(); if (at - (sfxLast[key] || 0) < gap) return; sfxLast[key] = at;
    const a = new Audio(SFX[key]); a.volume = clamp(vol * (narNow && narMode === "voice" ? 0.4 : 1), 0, 1); a.play().catch(() => {});
  }
  // ---- 背景音樂: ctx.music is the session's { tracks: [{ id, name, url, moods, volume }], cues: [{ t, track }] } (or
  // just the tracks). With cues, the track of the last cue before the moment plays. Without, the one for the
  // mood of the moment (boss, danger for a while after somebody fell, drive in a dungeon, calm on the road; a
  // mood no track is for takes the nearest that has one, and of several the one not heard longest); a mood is
  // kept for a few seconds before it changes; all of it quieter while a line is being spoken, silent when paused.
  const MUSIC = Array.isArray(ctx.music) ? { tracks: ctx.music } : ctx.music || {};
  const TRACKS = (MUSIC.tracks || []).filter(t => t && t.url).map(t => ({ id: t.id, url: t.url, moods: t.moods || [], volume: clamp(+t.volume || 0.3, 0, 1), vol: 0, a: null, tried: 0, last: 0 }));
  const CUES = (MUSIC.cues || []).map(c => ({ r: c && c.t ? M.replayOf(T(c.t)) : null, track: TRACKS.find(t => c && t.id === c.track) }))
    .map((c, i) => (i === 0 && c.r == null ? { ...c, r: 0 } : c)).filter(c => c.r != null && c.track).sort((a, b) => a.r - b.r);
  const NEAR = { boss: ["boss", "danger", "drive"], danger: ["danger", "boss", "drive"], drive: ["drive", "boss"],
                 town: ["town", "calm", "victory"], victory: ["victory", "town", "calm"], calm: ["calm", "town"] };
  let musicOn = true, musicNow = null, musicSince = 0, dangerTill = -1;
  function tune(mood) {
    if (CUES.length) { let c = CUES[0]; for (const x of CUES) { if (x.r <= g + 0.001) c = x; else break; } return c.track; }
    for (const m of NEAR[mood] || [mood]) {
      const fit = TRACKS.filter(t => t.moods.includes(m));
      if (fit.length) return fit.includes(musicNow) ? musicNow : fit.sort((a, b) => a.last - b.last)[0];
    }
    return musicNow || TRACKS[0];
  }
  try { musicOn = localStorage.getItem("rp-music") !== "off"; } catch (e) { /* on */ }
  function music(dt, mood) {
    if (!TRACKS.length) return;
    const at = performance.now(), want = tune(mood);
    if (want !== musicNow && (!musicNow || at - musicSince > 5000)) { musicNow = want; musicSince = at; want.last = at; }
    const on = musicOn && playing && !first, duck = narNow && narMode === "voice" ? 0.4 : 1;
    for (const t of TRACKS) {
      const to = on && t === musicNow ? t.volume * duck : 0;
      t.vol += clamp(to - t.vol, -dt * 0.3, dt * 0.3);
      if (to > 0 && !t.a) { t.a = new Audio(t.url); t.a.loop = true; }
      if (!t.a) continue;
      t.a.volume = clamp(t.vol, 0, 1);
      if (t.vol > 0.002 && t.a.paused && at - t.tried > 600) { t.tried = at; t.a.play().catch(() => {}); }
      else if (t.vol <= 0.002 && !t.a.paused) t.a.pause();
    }
  }
  const musicOff = () => { for (const t of TRACKS) if (t.a) { t.a.pause(); t.a = null; t.vol = 0; } };
  if (TRACKS.length) {
    const musicBtn = h("button", "rp-view"); musicBtn.type = "button"; musicBtn.title = "背景音樂";
    const showMusic = () => { musicBtn.textContent = musicOn ? "🎵 音樂：開" : "🎵 音樂：關"; };
    musicBtn.addEventListener("click", () => { musicOn = !musicOn; try { localStorage.setItem("rp-music", musicOn ? "on" : "off"); } catch (e) { /* not kept */ } showMusic(); });
    showMusic(); menu.append(musicBtn);
  }
  if (Object.keys(SFX).length) {
    const sfxBtn = h("button", "rp-view"); sfxBtn.type = "button"; sfxBtn.title = "音效：升級、首領、倒下、完成任務這些時刻的聲音";
    const showSfx = () => { sfxBtn.textContent = sfxOn ? "🔔 音效：開" : "🔕 音效：關"; };
    sfxBtn.addEventListener("click", () => { sfxOn = !sfxOn; try { localStorage.setItem("rp-sfx", sfxOn ? "on" : "off"); } catch (e) { /* not kept */ } showSfx(); });
    showSfx(); menu.append(sfxBtn);
  }
  if (NAR.length) {
    const narBtn = h("button", "rp-view"); narBtn.type = "button"; narBtn.title = "旁白：講解這場冒險。可以只看字幕，或關掉";
    const showNar = () => { narBtn.textContent = { voice: "🎙 旁白：語音", text: "🎙 旁白：字幕", off: "🎙 旁白：關" }[narMode] + " ᴮᴱᵀᴬ"; root.classList.toggle("nar", narMode !== "off"); };
    narBtn.addEventListener("click", () => { narMode = { voice: "text", text: "off", off: "voice" }[narMode]; try { localStorage.setItem("rp-nar", narMode); } catch (e) { /* not kept */ } hush(); showNar(); });
    showNar(); menu.append(narBtn);
    if (STYLES.length > 1) {                                        // told in more than one way: which one
      const pick = h("select", "rp-style"); pick.setAttribute("aria-label", "旁白風格"); pick.title = "旁白風格";
      for (const st of STYLES) { const o = h("option", null, st.label); o.value = st.style; o.selected = st.lines === NAR; pick.append(o); }
      pick.addEventListener("click", e => e.stopPropagation());
      pick.addEventListener("change", () => {
        NAR = STYLES.find(st => st.style === pick.value).lines; try { localStorage.setItem("rp-nar-style", pick.value); } catch (e) { /* not kept */ }
        hush(); narAt = lowerBound(NAR, g - 0.05, l => l.r);
      });
      menu.append(pick);
    }
    if (narMode !== "off") auto = null;                             // the telling starts at the start
  }
  // the stretches of the session told (ctx.toldParts, from the page): where this one has none, or others are told,
  // a choice of them; picking one has the page show that stretch and open its replay (ctx.goPart)
  const elsewhere = (ctx.toldParts || []).filter(t => !t.current);
  if (elsewhere.length && ctx.goPart) {
    const go = h("select", "rp-style rp-told"); go.setAttribute("aria-label", "有旁白的片段");
    go.title = NAR.length ? "其他有旁白的片段：選了就換到那一段播放" : "這段沒有旁白，只有畫面；選一段有旁白的換過去播放";
    const head = h("option", null, NAR.length ? "🎙 其他有旁白的片段" : "🎙 這段沒有旁白・換到…"); head.value = ""; head.disabled = head.selected = true; go.append(head);
    for (const t of elsewhere) { const o = h("option", null, `${t.name}（${t.styles.join("、")}）`); o.value = t.key; go.append(o); }
    go.addEventListener("click", e => e.stopPropagation());
    go.addEventListener("change", () => { if (go.value) ctx.goPart(go.value); });
    menu.append(go);
  }
  function stage(o) {
    if (!playing || calm || !world) return false;
    if (cine ? cine.rank >= o.rank : now - cineAt < 4000 && o.rank < 3) return false;
    cine = { age: 0, yaw0: cam.heading + cam.yawOff + Math.PI, h: 1.2, ...o }; root.classList.add("cine");
    if (!isFinite(cine.dist)) cine.dist = 8; if (!isFinite(cine.h)) cine.h = 1.2; if (!isFinite(cine.pitch)) cine.pitch = 0.25; if (!isFinite(cine.sweep)) cine.sweep = 1;
    if (cine.label) cap.replaceChildren(h("b", null, cine.label.replace(/^\S+\s/, "")), h("small", null, cine.why || ""));
    return true;
  }
  const endCine = () => { if (!cine) return; cine = null; cineAt = now; root.classList.remove("cine"); };
  const mobAt = m => () => { const o = world && world.mobs.get(m); return o ? o.g.position : null; };
  const raise = sc => {                                             // the curtain between two places
    const dg = sc.kind === "virtual" && sc.theme === "dungeon", glow = dg ? sc.look.glow : 0xe0964a;
    curtain.style.setProperty("--glow", "#" + glow.toString(16).padStart(6, "0"));
    curtain.replaceChildren(h("small", null, dg ? "進入副本" : clock(sc.t0).slice(0, 5)), h("i"), h("b", null, fmtScene(sc)), h("i"), h("small", null, dg ? "INSTANCE" : sc.kind === "field" ? "" : sc.theme === "flight" ? "飛行" : "示意場景"));
    curtain.classList.add("on");
  };
  const fmtScene = sc => (sc.kind === "field" ? (CONTINENT[sc.map] ? CONTINENT[sc.map] + "（移動中）" : (M.mapInfo[sc.map] && M.mapInfo[sc.map].name) || "地圖 " + sc.map) : sc.name);
  const sceneAt = v => { let k = M.scenes.length - 1; while (k > 0 && M.scenes[k].off > v) k--; return M.scenes[k]; };
  M.scenes.forEach(sc => {
    const b = h("button", null, `${clock(sc.t0).slice(0, 5)} ${fmtScene(sc)}${sc.kind === "virtual" && sc.theme === "dungeon" ? " ⚔" : ""}`); b.type = "button";
    b.addEventListener("click", () => { auto = null; seek(sc.off + 0.01); }); sc.chip = b; chips.append(b);
  });
  const showCard = (big, small) => { card.replaceChildren(h("b", null, big), h("small", null, small)); card.style.opacity = 1; clearTimeout(showCard.t); showCard.t = setTimeout(() => card.style.opacity = 0, 2200); };
  const setView = v => {
    view = v; try { localStorage.setItem(VIEW_KEY, v); } catch (e) { /* not kept: fine */ }
    viewBtn.textContent = v === "chase" ? "🗺 地圖視角" : "🎥 第三人稱";
    help.textContent = v === "chase" ? "拖曳轉鏡頭・滾輪拉遠近・空白鍵播放" : "拖曳旋轉・滾輪縮放・空白鍵播放";
    camera.fov = v === "chase" ? 58 : 48; camera.updateProjectionMatrix();
    scene.remove(sky.group); if (v === "chase") scene.add(sky.group);
    if (world) { disposeWorld(world); dropFx(); world = null; } building = null; ticket++; first = true; shownScene = null; endCine();
  };
  viewBtn.addEventListener("click", () => setView(view === "chase" ? "map" : "chase"));
  setView(view);

  function seek(v) {
    g = clamp(v, 0, M.total); lastG = g; slider.value = Math.round(g / M.total * 1000);
    evAt = lowerBound(M.events, g, e => e.r); hitAt = lowerBound(M.hits, g, x => x.r);
    for (const hr of heroes) { hr.pend = null; hr.act = null; }
    for (const m of M.monsters) { m.pend = null; m.fin = false; }
    endCard.classList.remove("on"); due = null; resume(); endCine();
    hush(); narAt = lowerBound(NAR, g - 0.05, l => l.r);
  }
  const setPlaying = on => {
    playing = on; play.textContent = on ? "❚❚ 暫停" : "▶ 播放";
    if (narHold) narHold(!on);
    if (on && g >= M.total - 0.01) seek(0);
    if (on) endCard.classList.remove("on");
    lastNow = performance.now();
  };
  play.addEventListener("click", () => setPlaying(!playing));
  skip.addEventListener("click", () => { auto = null; seek(M.rally); setPlaying(true); });
  slider.addEventListener("input", () => { auto = null; seek(slider.value / 1000 * M.total); });
  const onKey = e => {
    if (e.key === "Escape") { e.preventDefault(); shut(); }
    else if (e.key === " " && e.target.tagName !== "SELECT") { e.preventDefault(); setPlaying(!playing); }
    else if (e.key === "ArrowRight") seek(g + 3); else if (e.key === "ArrowLeft") seek(g - 3);
    else if (e.key === "v" || e.key === "V") setView(view === "chase" ? "map" : "chase");
  };
  document.addEventListener("keydown", onKey);
  close.addEventListener("click", () => shut());

  function credits() {
    const rows = (d.meter && d.meter.members && d.meter.members.length ? d.meter.members.map(m => ({ name: m.name, amount: m.damage })) : d.damage || []).filter(r => r.amount > 0).slice(0, 5);
    const topAmount = rows.length ? rows[0].amount : 1;
    const best = (d.meter && d.meter.members || []).filter(m => m.best).sort((a, b) => b.best.amount - a.best.amount)[0];
    const kills = (d.kill_times || []).length, deaths = (d.deaths_by || []).reduce((n, x) => n + x.deaths, 0) || d.deaths || 0;
    const mins = Math.round((d.duration || (M.scenes[M.scenes.length - 1].t1 - M.scenes[0].t0) / 1000) / 60);
    const tile = (n, l) => { const x = h("div"); x.append(h("b", null, n), h("span", null, l)); return x; };
    const tiles = h("div", "tiles"); tiles.append(tile(mins >= 60 ? `${Math.floor(mins / 60)}h${mins % 60}m` : `${mins} 分`, "時間"), tile(kills.toLocaleString(), "擊殺"), tile(String(deaths), "死亡"));
    const list = h("ol");
    for (const r of rows) {
      const hr = heroOf.get(r.name), li = h("li"), bar = h("u");
      bar.style.width = Math.max(4, r.amount / topAmount * 100) + "%"; bar.style.background = hr ? hr.color : "#e0964a";
      const wrap = h("div"); wrap.append(bar);
      li.append(h("span", null, N(r.name)), wrap, h("span", null, fmt(r.amount)));
      list.append(li);
    }
    const again = h("button", "rp-btn", "↺ 重播"), shutB = h("button", "rp-btn ghost", "關閉");
    again.type = shutB.type = "button";
    again.addEventListener("click", () => { seek(0); setPlaying(true); });
    shutB.addEventListener("click", () => shut());
    const acts = h("div", "acts"); acts.append(shutB, again);
    endCard.replaceChildren(h("h4", null, "這趟冒險"), h("div", "sub", `${clock(M.scenes[0].t0)} – ${clock(M.scenes[M.scenes.length - 1].t1)}　${M.scenes.map(fmtScene).filter((x, i, a) => a.indexOf(x) === i).join("、")}`),
      tiles, rows.length ? h("div", "sub", "傷害輸出") : "", rows.length ? list : "",
      best ? h("div", "best", `最強一擊：${N(best.name)} 的 ${best.best.spell || "攻擊"} ${fmt(best.best.amount)}${best.best.crit ? "（暴擊）" : ""}` + (best.best.target ? ` → ${best.best.target}` : "")) : "", acts);
    endCard.classList.add("on");
  }

  const at = (pts, t) => {
    let lo = 0, hi = pts.length - 1;
    if (t <= pts[0].t) return [pts[0].X, pts[0].Z];
    if (t >= pts[hi].t) return [pts[hi].X, pts[hi].Z];
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (pts[m].t <= t) lo = m; else hi = m; }
    const a = pts[lo], b = pts[hi];
    if (b.t - a.t > GAP) return [a.X, a.Z];
    const f = (t - a.t) / (b.t - a.t); return [lerp(a.X, b.X, f), lerp(a.Z, b.Z, f)];
  };
  const drawTo = (geo, pts, t) => geo.setDrawRange(0, Math.max(0, lowerBound(pts, t, p => p.t) - 1) * 6);
  const slot = k => k === 0 ? [0, 0] : [((k - 1) % 3 - 1) * 1.6, -(1 + Math.floor((k - 1) / 3)) * 1.5];
  const V = new THREE.Vector3(), V2 = new THREE.Vector3(), V3 = new THREE.Vector3(), V3c = new THREE.Color();
  const inGroup = (hr, t) => hr.spans.some(([a, b]) => t >= a && t <= b);
  // in the group and really there (see the model: sc.near)
  const present = (hr, t, sc) => { if (!inGroup(hr, t)) return false; if (hr.owner) return true; const n = sc.near[hr.name]; return n == null || n.some(([a, b]) => t >= a && t <= b); };
  const isDown = hr => hr.down.some(([a, b]) => g >= a && g < b);
  const ghostOf = hr => (hr.ghost || []).find(([a, b]) => g >= a && g < b) || null;   // the spirit let go: running back to the body
  const hpOf = (m, t) => { if (m.kill != null && t >= m.kill) return 0; if (!m.dmg.length) return m.kill != null ? clamp(1 - (t - m.spawn) / (m.kill - m.spawn), 0.05, 1) : 1;
    const i = lowerBound(m.dmg, t, x => x[0]) - 1; return clamp(1 - (i >= 0 ? m.dmg[i][1] : 0) / m.peak, 0.02, 1); };
  const SHADOW = new THREE.Color(0x3a1a5a), SPIRIT = new THREE.Color(0xcfe4ff);
  // whoever stands right in front of the lens goes see-through instead of blocking the view
  const nearK = (p, tall) => clamp((camera.position.distanceTo(V3.set(p.x, p.y + tall * 0.5, p.z)) - tall * 0.45) / 1.6, 0.1, 1);
  const tint = (rig, grey, opacity, veil) => rig.mats.forEach((m, k) => { m.color.copy(rig.base[k]); if (veil === "shadow") m.color.lerp(SHADOW, 0.55); if (veil === "ghost") m.color.lerp(SPIRIT, 0.85); m.color.lerp(GREY, grey);
    m.opacity = opacity * (rig.ghost ? 0.55 : 1) * (veil === "stealth" ? 0.32 : veil === "ghost" ? 0.42 : 1); });
  // the shape and veil someone has at a moment, from the combat log's auras
  const formAt = (hr, t) => { let shape = null, veil = null, from = -Infinity; for (const [a, b, k] of M.forms[hr.name] || []) if (t >= a && t <= b) { if (k === "stealth" || k === "shadow") veil = k; else if (a >= from) { shape = k; from = a; } } return { shape, veil }; };   // the shape taken last
  const meleeStand = hr => hr.formKey === "moonkin" ? false : hr.cur.kind !== "humanoid" ? true : MELEE.has(hr.cls) && hr.cls !== "DRUID";
  const meleeSpell = hr => hr.cur.kind === "beast" || ["WARRIOR", "ROGUE", "PALADIN"].includes(hr.cls);

  function update(dt) {
    const sc = sceneAt(g);
    if (!world || world.sc !== sc || world.view !== view) {
      if (building !== sc) {
        building = sc; wait.style.display = "";
        if (playing && sc !== curScene && !calm) { raise(sc); wait.style.display = "none"; }
        const v = view;
        build(sc).catch(e => { console.error("replay: scene failed", e); curtain.classList.remove("on"); wait.textContent = "這段場景載入失敗"; wait.style.display = ""; return null; }).then(w => {
          if (!w || building !== sc || view !== v) return;
          disposeWorld(world); dropFx(); world = w; scene.add(w.group); building = null; wait.style.display = "none";
          for (const s of M.scenes) s.chip && s.chip.classList.toggle("on", s === sc);
          if (sc !== curScene) { curScene = sc; showCard(fmtScene(sc), sc.kind === "virtual" ? (sc.theme === "dungeon" ? "副本內沒有座標，這段以示意場景呈現" : sc.theme === "flight" ? "搭乘飛行路線" : "這段沒有位置紀錄，以示意場景呈現") : `${clock(sc.t0)} – ${clock(sc.t1)}`); }
          title.textContent = fmtScene(sc);
          if (sc !== shownScene) { shownScene = sc; cam.phi = sc.kind === "virtual" && sc.theme === "dungeon" ? 0.72 : 0.92; intro = sc; }
          lastNow = performance.now(); first = true; sceneAt0 = lastNow; endCine();
          clearTimeout(raise.t); raise.t = setTimeout(() => curtain.classList.remove("on"), sc.kind === "virtual" && sc.theme === "dungeon" ? 1500 : 450);
        });
      }
      return;
    }
    const t = M.realOf(sc, g), cat = M.catOf(sc, g), chase = view === "chase", ground = world.ground;
    sky.group.visible = !!world.outdoors;
    // sky and light by the hour of the moment shown, outdoors in the third-person view
    if (world.outdoors) {
      const d0 = new Date(t), hour = d0.getHours() + d0.getMinutes() / 60, skyNow = S.skyAt(hour);
      const bio = world.biome, cv = bio.cavern;
      // where the game's own sky is known for this spot and hour, it is the sky: its bands, its fog, its light
      let zs = null;
      if (world.zoneSky && !cv) { const at = world.mapAt(cam.target.x, cam.target.z); zs = world.zoneSky.at(at[0], at[1], hour, first ? 1 : dt * 0.6); }
      if (zs) { skyNow.zenith = zs.c[0]; skyNow.horizon = zs.c[5]; skyNow.sun = zs.c[6]; skyNow.bands = [zs.c[4], zs.c[3], zs.c[2], zs.c[1], zs.c[0]]; skyNow.cloud = zs.cloud; }
      sky.set(skyNow); sky.follow(camera.position, dt);
      const fogC = cv ? new THREE.Color(cv.fog) : zs ? skyNow.horizon.clone() : skyNow.horizon.clone().lerp(new THREE.Color(0x000000), skyNow.night * 0.3);
      if (bio.fog && !cv && !zs) fogC.lerp(new THREE.Color(bio.fog[0]).multiplyScalar(0.3 + skyNow.light * 0.55), bio.fog[1]);
      // what the map says is right here goes into the air: snow falls on the snow, mist by the water, fireflies in the woods at night
      const loc = world.local;
      if (world.mapped && !cv) {
        const lb = world.terrain.info(cam.target.x, cam.target.z).b, kl = first ? 1 : Math.min(1, dt * 0.5);
        loc.snow = lerp(loc.snow, lb.snow, kl); loc.water = lerp(loc.water, lb.water, kl); loc.forest = lerp(loc.forest, lb.forest, kl);
        world.air = loc.snow > 0.45 ? TH.AIR.snow : loc.water > 0.3 ? TH.AIR.wisps : !world.airBase && loc.forest > 0.7 && skyNow.night > 0.5 ? TH.AIR.fireflies : world.airBase;
        if (!zs) fogC.lerp(new THREE.Color(0xe6eef4).multiplyScalar(0.3 + skyNow.light * 0.6), loc.snow * 0.4).lerp(new THREE.Color(0x8fb0c8).multiplyScalar(0.3 + skyNow.light * 0.5), loc.water * 0.3);
      }
      const haze = world.mapped && !cv ? Math.max(loc.snow, loc.water * 0.7) : 0;
      // how far the game lets one see there (500 yards in plain country) stretches or shortens the view
      const reach = zs && zs.end != null ? 330 * clamp(Math.pow(zs.end / 500, 0.6), 0.45, 1.25) : 0;
      const near = cv ? 14 : reach ? lerp(reach * clamp(zs.start, 0.04, 0.6), 30, haze * 0.5) : lerp(bio.near || 60, 30, haze * 0.7);
      const far = cv ? 120 : reach ? lerp(reach, Math.min(reach, 200), haze * 0.5) : lerp(bio.near ? 230 : 330, 200, haze * 0.7);
      if (!scene.fog || !scene.fog.isFog) scene.fog = new THREE.Fog(fogC, near, far); else { scene.fog.color.copy(fogC); scene.fog.near = near; scene.fog.far = far; }
      if (cv) {                                                    // a city under a mountain: no sky, its own light
        sky.group.visible = false; scene.background = fogC;
        hemi.color.set(cv.hemi[0]); hemi.groundColor.set(cv.hemi[1]); hemi.intensity = cv.hemi[2]; sun.color.set(cv.sun[0]); sun.intensity = cv.sun[1];
        sun.position.copy(cam.target).add(V3.set(20, 120, 30)); sun.target.position.copy(cam.target);
      } else {
        hemi.color.copy(skyNow.horizon).lerp(new THREE.Color(0xffffff), 0.4); hemi.groundColor.copy(world.terrain.avgColor).multiplyScalar(0.6); hemi.intensity = 0.35 + skyNow.light * 0.55;
        sun.color.copy(skyNow.sun); sun.intensity = skyNow.light * 1.9;
        if (zs) {                                                  // the colour of its sunlight and of its shade; how bright stays with the hour
          const hue = (c, keep) => { const m = Math.max(c.r, c.g, c.b, 0.02); return V3c.copy(c).multiplyScalar(lerp(1, Math.min(1, m / 0.75), keep) / m); };
          sun.color.copy(hue(zs.c[7], 0.5)).lerp(new THREE.Color(0xffffff), 0.4); hemi.color.copy(hue(zs.c[8], 0.3)).lerp(new THREE.Color(0xffffff), 0.35);
        }
        sun.position.copy(cam.target).addScaledVector(skyNow.dir, 120); sun.target.position.copy(cam.target);
      }
      if (world.trees && world.trees.userData.tint) world.trees.userData.tint(cv ? { horizon: fogC } : skyNow);
      world.night = cv ? 1 : skyNow.night;
      if (!world.air) { motes.material.color.set(skyNow.night > 0.5 ? 0xd8ff7a : 0xfff3c0); motes.material.opacity = skyNow.night > 0.5 ? 0.85 : 0.35; }
      windTime.value = now / 1000;
      if (world.grass) world.grass.update(cam.target.x, cam.target.z);
    } else if (!world.tunnel) { motes.material.color.set(flatMote); motes.material.opacity = 0.6; }
    else if (world.acts) {                                         // a run in parts: its fog, light and air follow the part the party is in
      const s = world.progress(t), A = world.acts; let i = A.findIndex(a => s < a.s1); if (i < 0) i = A.length - 1;
      const lk = A[i].look, k = first ? 1 : Math.min(1, dt * 1.2);
      scene.fog.color.lerp(V3c.set(lk.fog), k); scene.background.copy(scene.fog.color); scene.fog.far = lerp(scene.fog.far, lk.far, k);
      hemi.color.lerp(V3c.set(lk.hemi[0]), k); hemi.groundColor.lerp(V3c.set(lk.hemi[1]), k); world.hemiK = lerp(world.hemiK ?? hemi.intensity, lk.hemi[2], k);
      if (lk.flash && playing && Math.random() < dt * 0.12) world.bolt = 1;          // a storm: now and then the sky lights up, flickering
      world.bolt = Math.max(0, (world.bolt || 0) - dt * 2.5);
      hemi.intensity = world.hemiK + (world.bolt > 0 ? world.bolt * (0.6 + 0.4 * Math.sin(now / 28)) * 1.8 : 0);
      torch.color.lerp(V3c.set(lk.torch).lerp(new THREE.Color(0xffffff), 0.45), k);
      world.air = lk.air; world.act = i;
    }
    // a part open to the sky has daylight from above, casting shadows (misty: soft; in a storm: dim)
    if (world.tunnel) {
      const lk = world.acts ? world.acts[world.act].look : world.look, want = lk && lk.sky ? (lk.flash ? 0.5 : 1.0) : 0;
      world.skyK = first ? want : lerp(world.skyK || 0, want, Math.min(1, dt * 1.2));
      sun.intensity = world.skyK * 1.15; sun.color.set(0xfff2e0);
      if (sun.castShadow !== world.skyK > 0.05) sun.castShadow = world.skyK > 0.05;
      if (world.skyK > 0.01) { sun.position.copy(cam.target).add(V3.set(26, 52, 14)); sun.target.position.copy(cam.target); }
    }
    // what drifts in the air here: dust, bubbles, snow, embers…
    const air = world.air;
    if (air) { motes.material.color.set(air.color); motes.material.opacity = air.opacity; }
    motes.material.size = air ? air.size : 0.16; moteGeo.setDrawRange(0, air && air.many ? MOTES : 260);
    // monsters up at this moment
    const up = M.monsters.filter(m => m.scene === sc && g >= m.spawnR && g < m.endR + 1.4);
    const live = new Set(up);
    for (const [m, o] of world.mobs) if (!live.has(m)) { releaseMob(o); world.mobs.delete(m); }
    // where the party is
    let lead, dir;
    if (sc.kind === "field") {
      const [x, z] = at(world.track, t); lead = V.set(x, 0, z);
      const [x2, z2] = at(world.track, t + 4000); dir = V2.set(x2 - x, 0, z2 - z);
    } else {
      const p = world.pathAt(world.progress(t)); lead = V.set(p.x, 0, p.z); dir = V2.set(p.dx, 0, p.dz);
    }
    if (dir.lengthSq() > 1e-4) dir.normalize(); else dir.set(Math.sin(cam.heading), 0, Math.cos(cam.heading));
    lead.y = ground(lead.x, lead.z);
    const spot = m => {
      if (sc.kind !== "field") return world.spot(m);
      if (!m._spot || m._spotOf !== world) {
        const k = world.place(m.at), j = rng(hash(m.guid || m.kill || m.spawn));
        if (k && m.kill != null) m._spot = k;
        else { const [x, z] = at(world.track, m.first), [x2, z2] = at(world.track, m.first + 4000); let dx = x2 - x, dz = z2 - z; const l = Math.hypot(dx, dz) || 1; dx /= l; dz /= l; if (l < 0.01) { dx = 0; dz = -1; }
          const side = (j() - 0.5) * 4, ahead = 2.6 + j() * 1.8; m._spot = [x + dx * ahead - dz * side, z + dz * ahead + dx * side]; }
        m._spotOf = world;
      }
      return m._spot;
    };
    if (world.dwell) dwellers(dt, now, lead);
    // In a fight, everyone stands where the combat log says they stood, relative to the recorder (whose own
    // place, smoothed, is where the party is in the scene); a yard is YARD of the scene's measure, as the
    // fights are staged. Further than 45 yards away is not part of this fight. On a map north is up. A
    // dungeon's passage is made up and has no north: there the fight is turned so that the monsters are
    // ahead, and kept within the walls (pressed together towards them, the order kept).
    const PL = sc.theme === "flight" ? null : M.places, anchor = PL ? placeAt(PL.anchor, t, 12000, 6000) : null, YARD = 0.5, apart = [];
    let fwd = [0, -1], wideMax = 0, longMax = 0, bn = 1, bw = 0;      // fwd: the scene's direction for "north" (or for "towards the monsters")
    if (anchor && sc.kind !== "field") {
      const i = lowerBound(PL.bouts, t + 6000, q => q.a) - 1, q = PL.bouts[i];
      if (q) { bn = q.n; bw = q.w; } fwd = [dir.x, dir.z]; wideMax = world.tunnel ? 2.8 : 7; longMax = world.tunnel ? 9 : 16;
    }
    const stood = (list, hold) => {
      const p = anchor && list ? placeAt(list, t, 10000, hold) : null; if (!p) return null;
      const north = p[0] - anchor[0], west = p[1] - anchor[1]; if (Math.hypot(north, west) > 45) return null;
      let ahead = (north * bn + west * bw) * YARD, side = (north * bw - west * bn) * YARD;
      if (wideMax) { side = wideMax * Math.tanh(side / wideMax); ahead = longMax * Math.tanh(ahead / longMax); }
      const fa = Math.cos(p[2]) * bn + Math.sin(p[2]) * bw, fs = Math.cos(p[2]) * bw - Math.sin(p[2]) * bn;
      return [lead.x + fwd[0] * ahead - fwd[1] * side, lead.z + fwd[1] * ahead + fwd[0] * side, Math.atan2(fwd[0] * fa - fwd[1] * fs, fwd[1] * fa + fwd[0] * fs)];
    };
    const alive = []; let bossNow = null;
    for (const m of up) {
      let o = world.mobs.get(m); if (!o) { o = takeMob(m); o.sx = null; world.mobs.set(m, o); }
      let [x, z] = spot(m);
      const mp = PL && m.guid ? stood(PL.mobs.get(m.guid), 1e12) : null;
      if (mp) { x = mp[0]; z = mp[1]; }
      if (PL) {                                                    // no jump between the staged spot and the real one
        if (o.sx == null || first || Math.hypot(x - o.sx, z - o.sz) > 30) { o.sx = x; o.sz = z; } else { const far = Math.hypot(x - o.sx, z - o.sz), k2 = far < 1e-4 ? 1 : Math.min(1, dt * 6, 12 * dt / far); o.sx = lerp(o.sx, x, k2); o.sz = lerp(o.sz, z, k2); }   // at a run, no faster
        x = o.sx; z = o.sz;
      }
      const dying = m.killR != null && g >= m.killR, fled = m.kill == null && g >= m.endR, k = dying ? g - m.killR : fled ? g - m.endR : 0;
      if (!dying && !fled) alive.push({ m, o, p: [x, z] });
      // coming in: they run up from further out
      const comeIn = m.boss ? 1 : clamp((g - m.spawnR) / 0.7, 0, 1);
      if (comeIn < 1) { const ax = x - lead.x, az = z - lead.z, l = Math.hypot(ax, az) || 1; x += ax / l * (1 - comeIn) * 9; z += az / l * (1 - comeIn) * 9; }
      o.flinch = Math.max(0, o.flinch - dt * 6);
      let act = null, f = 0;
      if (o.act) { o.act.age += dt; f = o.act.age / o.act.dur; if (f >= 1) o.act = null; else act = o.act.kind; }
      const lg = act === "swing" ? Math.sin(f * Math.PI) * 0.6 : 0;
      const gy = ground(x, z);
      o.g.position.set(x + o.lungeDir.x * lg, gy - (k > 0.7 ? (k - 0.7) * 1.2 : 0), z + o.lungeDir.z * lg);
      const foe = m.foe && present(m.foe, t, sc) ? m.foe.g.position : lead;
      o.rig.root.rotation.y = comeIn < 1 ? Math.atan2(lead.x - x, lead.z - z) : Math.atan2(foe.x - x, foe.z - z);
      o.phase += dt * (comeIn < 1 ? 14 : 0);
      const end = dying ? o.end : 0;
      o.rig.pose({ walk: comeIn < 1 ? 1 : 0, phase: o.phase, act, f, down: k > 0 && end < 2, fall: clamp(k / 0.45, 0, 1), dir: end === 1 ? -1 : 1, t: now / 1000 + (m.spawn % 997) });
      if (end === 2) {                                             // sinks into the ground in its own light
        o.rig.root.position.y = -clamp(k / 1.2, 0, 1) * o.H * 0.9;
        if (playing && now - o.riseAt > 110) { o.riseAt = now; rise(o.g.position, o.ring.material.color.getHex(), 10); }
      } else if (end === 3) {                                      // swells, then bursts
        if (k < 0.4) { o.rig.root.scale.setScalar(o.sc * (1 + k * 0.7 + Math.sin(now / 35) * 0.03)); o.flinch = 1; }
        else if (!o.popped) { o.popped = true; o.rig.root.visible = false; const c = lift(o.g.position, o.H * 0.5), col = o.ring.material.color.getHex(); if (playing) { burst(c, col, 170, 11, 1.7); burst(c, 0xffffff, 70, 7, 1.1); ring(o.g.position, col, 14, 1.2); cam.shake = 0.7; } }
      }
      if (o.aura) { o.aura.visible = k === 0; const n = o.aura.children.length, R = o.H * 0.42; o.aura.children.forEach((sp, i) => { const a = now / 650 + i / n * Math.PI * 2; sp.position.set(Math.cos(a) * R, o.H * 0.5 + Math.sin(now / 420 + i * 2) * o.H * 0.16, Math.sin(a) * R); }); }
      // the last blow on a boss: slow it right down and swing the camera round
      if (m.boss && playing && !m.fin && m.killR != null && g < m.killR && m.killR - g < 0.55) {
        // seen one of three ways: circling it, pushing in low, or turning high above
        const shot = [{ sweep: Math.PI * 1.45, dist: Math.max(6.5, o.H * 1.7), pitch: 0.2 }, { sweep: 0.55, dist: Math.max(5, o.H * 1.25), pitch: 0.07, wide: 2.4 }, { sweep: 2.3, dist: Math.max(8, o.H * 2.1), pitch: 1.0 }][(hash(m.title || "") >>> 5) % 3];
        m.fin = stage({ rank: 3, dur: 5.4, slow: 0.2, focus: mobAt(m), h: o.H * 0.5, label: "🎬 最後一擊", why: `${m.title} 只剩最後一口氣——這一下就是致命一擊`, ...shot }) || true;
      }
      tint(o.rig, 0, (end === 2 ? clamp(1 - k / 1.2, 0, 1) : k > 0.7 ? Math.max(0, 1 - (k - 0.7) / 0.7) : 1) * nearK(o.g.position, o.H));
      const cc = m.cc && !dying ? (m.cc.find(([a, b]) => t >= a && t <= b) || [])[2] || null : null;
      if (cc !== o.cc) { hold(o, cc); if (cc && playing && !first) spark(lift(o.g.position, o.H * 0.5), cc === "sheep" ? 0xff8ff0 : 0x8fd8ff, 3); }
      if (cc === "sheep") o.sheep.position.y = Math.abs(Math.sin(now / 260 + o.phase)) * 0.14;
      for (const mt of o.rig.mats) if (mt.emissive && o.kind !== "blob") mt.emissive.setRGB(o.flinch * 0.45, o.flinch * 0.12, o.flinch * 0.06);
      o.ring.material.opacity = k > 0 ? 0 : 0.7;
      const hp = hpOf(m, t);
      o.barFg.scale.x = o.barW * hp; o.barFg.material.color.setHSL(0.33 * hp, 0.75, 0.5);
      o.barRim.visible = o.barBg.visible = o.barFg.visible = k === 0;
      if (o.label) o.label.visible = k === 0;
      if (m.boss && k === 0) bossNow = { m, hp };
    }
    const nearest = (x, z) => { let best = null, bd = 1e9; for (const a of alive) { const dd = Math.hypot(a.p[0] - x, a.p[1] - z); if (dd < bd) { bd = dd; best = a; } } return best; };
    const right = { x: -dir.z, z: dir.x };
    const rest = alive.length ? null : M.rests.find(x => x.scene === sc && t >= x.a && t <= x.b) || null;
    camp.visible = !!rest;
    if (rest) { const cx = lead.x + dir.x * 1.7, cz = lead.z + dir.z * 1.7; camp.position.set(cx, ground(cx, cz), cz); campFlame.scale.setScalar(1.5 + Math.sin(now / 90) * 0.15 + Math.random() * 0.1); campLight.intensity = 14; }
    let order = anchor && sc.kind !== "field" ? 1 : 0;             // the recorder stands where the log says: the first place of the line is theirs
    for (const hr of heroes) {
      const here = present(hr, t, sc) && !(sc.kind !== "field" && ghostOf(hr));     // a ghost is not in the dungeon: outside, on its way back
      hr.shown = lerp(hr.shown, here ? 1 : 0, first ? 1 : Math.min(1, dt * 4));
      hr.g.visible = hr.shown > 0.02; if (hr.pet) hr.pet.visible = hr.g.visible;
      if (!here && hr.shown < 0.02) { if (hr.grave) hr.grave.visible = false; continue; }
      const fm = formAt(hr, t), wantForm = fm.shape || "human";
      if (wantForm !== hr.formKey) {                               // shape-shift: swap the body
        let r2 = hr.rigs[wantForm];
        if (!r2) { r2 = hr.rigs[wantForm] = F.formRig(wantForm); hr.g.add(r2.root); }
        hr.cur.root.visible = false; r2.root.visible = true; hr.cur = r2; hr.formKey = wantForm;
        hr.label.position.y = r2.height + 0.45;
        if (playing && !first) { burst(lift(hr.g.position, 1), hr.cls === "DRUID" ? 0x7dff6a : hr.cls === "SHAMAN" ? 0x6ab8ff : 0xb0b0b0, 40, 3, 0.9); spark(lift(hr.g.position, 1), 0xffffff, 3); }
      }
      let x, z, real = false;
      if (sc.kind === "field" && hr.owner) { x = lead.x; z = lead.z; real = true; }
      else if (sc.kind === "field" && world.mates[hr.name]) {     // where the game last placed them, while that is recent
        const pts = world.mates[hr.name], i = lowerBound(pts, t, p => p.t);
        if (Math.min(i > 0 ? t - pts[i - 1].t : 1e12, i < pts.length ? pts[i].t - t : 1e12) < 5 * 60000) { [x, z] = at(pts, t); real = true; }
      }
      const hp = PL && here ? stood(PL.heroes.get(hr.name), 5000) : null;
      if (hp) { x = hp[0]; z = hp[1]; real = true; }
      const gh = ghostOf(hr), down = !gh && isDown(hr), out = down || !!gh;
      const fight = hr.foe && alive.find(a => a.m === hr.foe) || (alive.length ? nearest(lead.x, lead.z) : null);
      if (hp) {                                                    // figures are wider than a yard: not inside the monster, nor inside each other
        const out = (px, pz, min) => { let ax = x - px, az = z - pz, l = Math.hypot(ax, az); if (l >= min) return; if (l < 0.05) { ax = Math.sin(hp[2] + Math.PI + hr.i); az = Math.cos(hp[2] + Math.PI + hr.i); l = 1; } x = px + ax / l * min; z = pz + az / l * min; };
        for (const a of alive) out(a.p[0], a.p[1], a.m.boss ? 2.6 : 1.3);
        for (const q of apart) out(q[0], q[1], 0.85);
        apart.push([x, z]);
      }
      if (!real) {
        const k = sc.kind === "field" ? ++order : order++;
        const [sx, sf] = slot(k); x = lead.x + right.x * sx + dir.x * sf; z = lead.z + right.z * sx + dir.z * sf;
        if (fight && !out) {
          const [mx, mz] = fight.p, a = Math.atan2(x - mx, z - mz), reach = meleeStand(hr) ? 1.5 + (fight.m.boss ? 1.6 : 0) : 6.5;
          const dd = Math.hypot(x - mx, z - mz);
          if (meleeStand(hr) || dd > reach) { x = lerp(x, mx + Math.sin(a) * reach, 0.85); z = lerp(z, mz + Math.cos(a) * reach, 0.85); }
        }
        // someone the log does not place does not stand inside someone it does
        if (anchor) for (const q of apart) { let ax = x - q[0], az = z - q[1], l = Math.hypot(ax, az); if (l < 0.85) { if (l < 0.05) { ax = Math.sin(hr.i * 2.4); az = Math.cos(hr.i * 2.4); l = 1; } x = q[0] + ax / l * 0.85; z = q[1] + az / l * 0.85; } }
      }
      // on a flight path: up on a winged mount (the recorder, and whoever is placed close by)
      const fly = here && (sc.theme === "flight" || (sc.kind === "field" && (hr.owner || (real && Math.hypot(x - lead.x, z - lead.z) < 80)) && M.flights.some(([a, b]) => t >= a && t <= b)));
      hr.alt = lerp(hr.alt, fly ? 1 : 0, first ? 1 : Math.min(1, dt * 1.6));
      const aloft = hr.alt > 0.03;
      if (aloft && !hr.mount) { hr.mount = F.bird(hr.base.clone().multiplyScalar(0.55)); hr.mount.root.scale.setScalar(1.6); hr.mountG = new THREE.Group(); hr.mountG.add(hr.mount.root); hr.g.add(hr.mountG); }
      if (hr.mount) { hr.mountG.visible = aloft; if (aloft) { hr.mount.flap(now / 1000 + hr.i); hr.mountG.rotation.y = hr.face; hr.mountG.position.y = 0.35; for (const mt of hr.mount.mats) mt.opacity = hr.shown; } }
      hr.ring.visible = hr.shadow.visible = hr.alt < 0.3;
      const moved = Math.hypot(x - hr.g.position.x, z - hr.g.position.z);
      // going over to where they really stood, and back again afterwards, is walked, not jumped
      if (first) hr.blend = 0; else if (!!hp !== hr.stood) hr.blend = 1.5; else hr.blend = Math.max(0, (hr.blend || 0) - dt);
      hr.stood = !!hp;
      if (first || (moved > 6 && !hp && !hr.blend)) hr.g.position.set(x, 0, z);
      else { const k8 = Math.min(1, dt * 8, hp || hr.blend ? 14 * dt / Math.max(moved, 1e-4) : 1); hr.g.position.set(lerp(hr.g.position.x, x, k8), 0, lerp(hr.g.position.z, z, k8)); }
      const gy = ground(hr.g.position.x, hr.g.position.z);           // aloft, the height follows the land only slowly: no bobbing
      hr.sky = aloft ? (hr.sky == null || first ? gy + 15 : lerp(hr.sky, gy + 15, Math.min(1, dt * 0.45))) : null;
      hr.g.position.y = aloft ? lerp(gy, hr.sky, hr.alt) : gy;
      const step = Math.hypot(hr.g.position.x - hr.last.x, hr.g.position.z - hr.last.z);
      const want = hp && !out ? hp[2] : fight && !out ? Math.atan2(fight.p[0] - hr.g.position.x, fight.p[1] - hr.g.position.z) : step > 0.01 ? Math.atan2(hr.g.position.x - hr.last.x, hr.g.position.z - hr.last.z) : hr.face;
      hr.face = first ? want : angLerp(hr.face, want, Math.min(1, dt * 10));
      hr.last.copy(hr.g.position);
      const walking = step / Math.max(dt, 0.001) > 0.6 && !down && !aloft;
      hr.walk = lerp(hr.walk, walking ? 1 : 0, Math.min(1, dt * 8)); hr.phase += step * 3.4;
      let act = null, f = 0;
      if (hr.act) { hr.act.age += dt; f = hr.act.age / hr.act.dur; if (f >= 1) hr.act = null; else act = hr.act.kind; }
      const lunge = act === "swing" ? Math.sin(Math.min(1, f * 1.4) * Math.PI) * 0.5 : 0;
      hr.cur.root.rotation.y = hr.face;
      hr.cur.root.position.set(Math.sin(hr.face) * lunge, aloft ? 0.75 : 0, Math.cos(hr.face) * lunge);
      const sitting = !!rest && here && !down && !aloft;
      hr.sit = lerp(hr.sit || 0, sitting ? 1 : 0, first ? 1 : Math.min(1, dt * 4));
      if (sitting && (!hr.bub || hr.bub.icon !== rest.icon)) { if (hr.bub) { hr.g.remove(hr.bub.s); dispose(hr.bub.s); } const bs = textSprite(rest.icon, { size: 30, scale: 0.012 }); hr.g.add(bs); hr.bub = { icon: rest.icon, s: bs }; }
      if (hr.bub) { hr.bub.s.visible = hr.sit > 0.5 && (hr.i + Math.floor(now / 1500)) % 2 === 0; hr.bub.s.position.y = hr.cur.height + 0.35 + Math.sin(now / 300 + hr.i) * 0.06; }
      hr.cur.pose({ walk: hr.walk, phase: hr.phase, act, f, down, sit: hr.sit, t: now / 1000 + hr.i });
      if (hr.cur.glow) hr.cur.glow.scale.setScalar(0.6 + (act === "cast" ? Math.sin(f * Math.PI) * 2.2 : 0));
      tint(hr.cur, down ? 0.7 : 0, hr.shown * nearK(hr.g.position, 2), gh ? "ghost" : fm.veil);
      hr.ring.material.opacity = (out ? 0.15 : hr.owner ? 0.95 : 0.6) * hr.shown * (chase ? 0.6 : 1);
      hr.label.material.opacity = (down ? 0.5 : gh ? 0.7 : 1) * hr.shown;
      const lies = gh && gh[2] && sc.kind === "field" && gh[2].map === sc.map ? world.place(gh[2]) : null;   // the body left behind, where the ghost is going
      if (lies && !hr.grave) { hr.grave = textSprite("☠", { size: 44, scale: 0.02 }); scene.add(hr.grave); }
      if (hr.grave) { hr.grave.visible = !!lies; if (lies) { hr.grave.position.set(lies[0], ground(lies[0], lies[1]) + 1.1 + Math.sin(now / 500) * 0.08, lies[1]); hr.grave.material.opacity = 0.9 * hr.shown; } }
      if (hr.pet) {
        const pp = PL && here ? stood(PL.pets.get(hr.name), 5000) : null;
        const pa = pp ? pp : fight && !out ? [fight.p[0] + Math.sin(hr.face + 2.2) * 1.4, fight.p[1] + Math.cos(hr.face + 2.2) * 1.4] : [hr.g.position.x + right.x * 1.1 - dir.x * 0.4, hr.g.position.z + right.z * 1.1 - dir.z * 0.4];
        const px = hr.pet.position.x, pz = hr.pet.position.z;
        hr.pet.position.set(lerp(hr.pet.position.x, pa[0], first ? 1 : Math.min(1, dt * 6)), 0, lerp(hr.pet.position.z, pa[1], first ? 1 : Math.min(1, dt * 6)));
        const pv = first || !dt ? 0 : Math.hypot(hr.pet.position.x - px, hr.pet.position.z - pz) / dt, pu = hr.pet.userData;   // how fast it goes: its legs go with it
        pu.phase += dt * pv * 3; pu.rig.pose({ walk: Math.min(1, pv / 2.5), phase: pu.phase, t: now / 1000 });
        hr.pet.position.y = ground(hr.pet.position.x, hr.pet.position.z); if (aloft) hr.pet.visible = false;
        hr.pet.rotation.y = pp ? pp[2] : fight ? Math.atan2(fight.p[0] - hr.pet.position.x, fight.p[1] - hr.pet.position.z) : hr.face;
      }
      if (playing && fight && !fight.m.logged && !out && here && !hr.act) {
        hr.charge += dt * (0.6 + (M.hasMeter ? M.fury(hr.name, t) : 0.5) * 2.2) * Math.min(2, +speed.value);
        if (hr.charge >= 1) { hr.charge = 0; attack(hr, fight.m, { kind: meleeStand(hr) ? "swing" : WEAPON[hr.cls] === "bow" ? "range" : "spell", amount: 0, school: hr.cls === "MAGE" ? 16 : hr.cls === "WARLOCK" ? 32 : hr.cls === "PRIEST" ? 2 : hr.cls === "DRUID" ? 8 : 1 }); }
      }
    }
    if (playing && g > lastG && g - lastG < 3) {
      while (hitAt < M.hits.length && M.hits[hitAt].r <= g) take(M.hits[hitAt++], t);
      while (evAt < M.events.length && M.events[evAt].r <= g) fire(M.events[evAt++]);
    } else { evAt = lowerBound(M.events, g, e => e.r); hitAt = lowerBound(M.hits, g, x => x.r); }
    lastG = g;
    for (const hr of heroes) { hr.cool -= dt; if (hr.pend && hr.cool <= 0) flush(hr); }
    for (const m of M.monsters) if (m.pend && (m.cool -= dt) <= 0) flushMob(m);
    if (world.trail) drawTo(world.trail.geo, world.trail.pts, t);
    for (const mt of world.group.userData.mates || []) drawTo(mt.geo, mt.pts, t);
    const flames = world.flames || world.group.userData.flames || [];
    if (world.tunnel) world.tunnel.group.userData.swirl.rotation.z += dt * 1.6;
    if (world.tunnel) for (const g of world.tunnel.group.userData.spin || []) g.rotation.z += dt * g.userData.w;   // gears in the walls
    for (const f of flames) f.scale.setScalar((f.userData.s || (f.userData.s = f.scale.x)) * (1 + Math.sin(now / 90 + f.userData.ph) * 0.12 + Math.random() * 0.06));
    for (const r of (world.tunnel ? world.tunnel.group.userData.runes : world.group.userData.runes) || []) { r.rotation.z += dt * 0.3; r.material.opacity = 0.35 + Math.sin(now / 400) * 0.2 + (cat === 2 ? 0.3 : 0); }
    // the torches, fires and glowing things nearest the party light up
    const glows = world.lights && world.lights.length ? world.lights : null;
    if (glows && now - lampAt > 250) {
      lampAt = now;
      const near = glows.map(l => [l, l.p.distanceToSquared(cam.target)]).filter(x => x[1] < 3600).sort((a, b) => a[1] - b[1]).slice(0, lamps.length);
      lamps.forEach((l, i) => { const p = near[i]; if (p) { l.position.copy(p[0].p); l.userData.base = p[0].power; l.color.set(p[0].color); } else l.userData.base = 0; });
    }
    const lampK = !glows ? 0 : world.outdoors ? 0.15 + (world.night || 0) * 0.85 : 1;
    for (const l of lamps) l.intensity = (l.userData.base || 0) * lampK * (0.85 + Math.sin(now / 70 + l.id) * 0.08 + Math.random() * 0.07);
    const mp = moteGeo.attributes.position.array, vy = air ? air.vy : 0.2, sway = air ? Math.min(air.drift, 1.2) : 0.2, wind = air && air.drift > 2 ? air.drift : 0;
    for (let k = 0; k < MOTES; k++) {
      mp[k * 3 + 1] += dt * vy * (0.7 + (k % 7) * 0.1); mp[k * 3] += dt * (Math.sin(now / 2000 + k) * sway + wind);
      if (mp[k * 3 + 1] > 4) mp[k * 3 + 1] -= 8; else if (mp[k * 3 + 1] < -4) mp[k * 3 + 1] += 8;
      if (mp[k * 3] > 22) mp[k * 3] -= 44;
    }
    moteGeo.attributes.position.needsUpdate = true; motes.position.set(cam.target.x, cam.target.y + 2.5, cam.target.z);
    // camera
    const owner = heroes.find(x => x.owner);
    const focus = sc.kind === "field" && owner && owner.g.visible ? owner.g.position : lead;
    const aloftY = owner && owner.g.visible && owner.alt > 0.03 ? owner.g.position.y : -1e9;   // on a flight the view goes up with the bird, not along the ground under it
    cam.aim.set(focus.x, Math.max(focus.y, aloftY) + (chase ? 1.4 : 0.8), focus.z);
    const fightNow = alive.length && cat ? (alive.find(a => a.m.boss) || nearest(focus.x, focus.z)) : null;
    if (!chase && fightNow) { cam.aim.x = lerp(cam.aim.x, fightNow.p[0], 0.4); cam.aim.z = lerp(cam.aim.z, fightNow.p[1], 0.4); }
    // sideways it keeps up; up and down it follows slowly, so hills at speed do not shake the view
    const kt = first ? 1 : Math.min(1, dt * (chase ? 6 : 3)), ky = first ? 1 : Math.min(1, dt * 1.5);
    cam.target.set(lerp(cam.target.x, cam.aim.x, kt), lerp(cam.target.y, cam.aim.y, ky), lerp(cam.target.z, cam.aim.z, kt));
    const pace = first ? 0 : Math.min(400, Math.hypot(focus.x - cam.fx, focus.z - cam.fz) / Math.max(dt, 0.001)); cam.fx = focus.x; cam.fz = focus.z;
    cam.pace = first ? 0 : lerp(cam.pace || 0, pace, Math.min(1, dt * 2));
    const travel = cam.pace > 16 && !cat;                            // hurried along between fights: a calmer, wider view
    const idle = now - cam.touched > (chase ? 3500 : 6000);
    // the camera at a distance behind a point, kept inside the walls and under the roof of a tunnel
    const behind = (c, lift0, yaw, pitch, d0) => {
      let dist = d0;
      const place = (dd, pp = pitch) => cam.pos.set(c.x + Math.sin(yaw) * Math.cos(pp) * dd, c.y + lift0 + Math.sin(pp) * dd, c.z + Math.cos(yaw) * Math.cos(pp) * dd);
      place(dist);
      if (world.tunnel) {
        while (dist > 2.5 && world.tunnel.inside(cam.pos.x, cam.pos.z) > world.tunnel.W / 2 - 0.8) { dist *= 0.88; place(dist); }
        // in a boss hall the camera stays inside the ring of pillars: closer first, then higher
        const hall = world.tunnel.roomAt(c.x, c.z);
        if (hall) { let pp = pitch; for (let n = 0; n < 50 && Math.hypot(cam.pos.x - hall.x, cam.pos.z - hall.z) > 12.2; n++) { if (dist > 4.5) dist *= 0.93; else if (pp < 1.25) pp = Math.min(1.25, pp + 0.06); else break; place(dist, pp); } }
        cam.pos.y = Math.min(cam.pos.y, world.tunnel.roofAt(cam.pos.x, cam.pos.z) - 0.7);
      }
      cam.pos.y = Math.max(cam.pos.y, ground(cam.pos.x, cam.pos.z) + 1.0);
    };
    if (intro === sc && !first) { intro = null; if (!cat) stage({ rank: 0, dur: 3.4, focus: () => focus, sweep: 1.5, dist: world.tunnel ? 7 : 13, pitch: world.tunnel ? 0.3 : 0.42, h: 1.4, wide: 1.5 }); }
    if (cine) { const q = cine.focus(); if (q && Math.hypot(q.x - cam.target.x, q.z - cam.target.z) > 40) endCine(); }   // never off to somewhere empty
    if (cine) {
      const f = clamp(cine.age / cine.dur, 0, 1), e = f * f * (3 - 2 * f), p = cine.focus() || cam.target;
      behind(p, cine.h, cine.yaw0 + cine.sweep * e, cine.pitch, lerp(cine.dist * (cine.wide || 1.3), cine.dist, e) * (camera.aspect < 0.8 ? 1.3 : 1));
      cam.look.set(p.x, p.y + cine.h, p.z);
    }
    if (chase) {
      // facing: where they walk, or the fight when there is one
      // (in a passage with everyone where the log has them, the monster may be at their side: the view stays along the passage, not into the wall)
      const hw = fightNow && !(world.tunnel && anchor) ? Math.atan2(fightNow.p[0] - focus.x, fightNow.p[1] - focus.z) : Math.atan2(dir.x, dir.z);
      cam.heading = first ? hw : angLerp(cam.heading, hw, Math.min(1, dt * (fightNow ? 1.5 : travel ? 0.8 : 2.2)));
      if (idle) {
        // while they only walk, the view changes now and then: from the front, from the side, back behind
        const flying = owner && owner.alt > 0.5, since = (now - sceneAt0) / 1000 % 27;
        const shot = cat || !playing || calm || flying || travel || rest ? null : since > 9 && since < 14 ? [2.55, 8, 0.14] : since > 21 && since < 26 ? (world.tunnel ? [-0.95, 6, 0.2] : [-1.15, 15, 0.55]) : null;
        if (cat === 2) { if (!cam.bossAt) cam.bossAt = now; } else cam.bossAt = 0;
        const sway = camera.aspect < 0.8 ? 0.5 : 1.25;                // a tall screen is narrow: from the side the boss would be off it
        const turn = cat === 2 && playing && !calm ? [[0, 0, 0], [sway, 2, 0.08], [0, 0, 0], [-sway, 2, 0.08], [0, 3, 0.3]][Math.floor((now - cam.bossAt) / 5500) % 5] : [0, 0, 0];
        cam.yawOff = angLerp(cam.yawOff, shot ? shot[0] : turn[0], Math.min(1, dt * 0.8));
        cam.dist = lerp(cam.dist, shot ? shot[1] : flying ? 12 : travel ? clamp(8 + cam.pace * 0.35, 14, 34) : rest ? 7.5 : cat === 2 ? (world.tunnel ? 8 : 15) + turn[1] : cat === 1 ? 11 : 9.5, Math.min(1, dt * 0.6));
        cam.pitch = lerp(cam.pitch, shot ? shot[2] : flying ? 0.3 : travel && !world.tunnel ? clamp(0.4 + cam.pace * 0.004, 0.48, 0.7) : world.tunnel ? (cat === 2 ? 0.62 + turn[2] : 0.5) : cat === 2 ? 0.45 + turn[2] : 0.3, Math.min(1, dt * 0.6));
      }
      if (!cine) {
        behind(cam.target, 0.4, cam.heading + cam.yawOff + Math.PI, cam.pitch, cam.dist);
        const bp = cat === 2 && fightNow && fightNow.m.boss ? fightNow.p : null;
        if (bp) { const bd = Math.hypot(bp[0] - cam.target.x, bp[1] - cam.target.z) || 1, bk = Math.min(0.5, 6 / bd);   // party and boss both in the picture, whichever way it is turned
          cam.look.set(cam.target.x + (bp[0] - cam.target.x) * bk, cam.target.y + 1.1, cam.target.z + (bp[1] - cam.target.z) * bk); }
        else cam.look.set(cam.target.x + Math.sin(cam.heading + cam.yawOff) * 2.5, cam.target.y + 0.4, cam.target.z + Math.cos(cam.heading + cam.yawOff) * 2.5);
      }
    } else if (idle && playing) { cam.theta += dt * (cat === 2 ? 0.12 : 0.04); cam.want = cat === 2 ? 17 : cat === 1 ? 20 : 25; cam.r = lerp(cam.r, cam.want, Math.min(1, dt * 0.8)); }
    torch.position.set(cam.target.x, cam.target.y + 3.5, cam.target.z);
    bossBox.classList.toggle("on", !!bossNow);
    music(dt, bossNow ? "boss" : g < dangerTill && g > dangerTill - 12 ? "danger" : sc.theme === "dungeon" ? "drive" : "calm");
    if (bossNow) { bossName.textContent = bossNow.m.title; bossFill.style.width = (bossNow.hp * 100).toFixed(1) + "%"; bossPct.textContent = Math.round(bossNow.hp * 100) + "%"; }
    const staged = cine && cine.label; cap.classList.toggle("on", !!staged);
    const resting = rest && !cat && !staged ? rest : null; restBox.classList.toggle("on", !!resting);
    if (resting && restShown !== resting) { restShown = resting; restBox.replaceChildren(h("b", null, `${resting.icon} 休息中`), h("small", null, resting.did && resting.did.length ? resting.did.join("、") : "隊伍停下來喘口氣")); }
    slow.className = "rp-slow" + (cat || staged || rest ? " on" : "") + (cat === 2 || staged ? " boss" : "");
    slow.textContent = staged ? cine.label : rest && !cat ? "💤 休息中" : cat === 2 ? "⏱ 首領戰・慢動作" : "⏱ 戰鬥中・放慢";
    if (now - uiAt > 150) {
      uiAt = now;
      sub.textContent = `${clock(t)}${M.scenes.length > 1 ? `　第 ${M.scenes.indexOf(sc) + 1} / ${M.scenes.length} 段` : ""}`;
      const kn = lowerBound(KILLS, g, e => e.r);
      if (kn !== killsShown) { killsShown = kn; kills.hidden = !kn; kills.textContent = `⚔ 擊殺 ${kn}`; }
      const k = lowerBound(TICK, g, e => e.r) - 1;
      if (k !== tickShown) {
        tickShown = k;
        tick.replaceChildren(...TICK.slice(Math.max(0, k - 4), k + 1).map(e => { const n = h("div"); n.append(h("time", null, clock(e.t).slice(0, 5)), e.text); return n; }));
      }
      for (const hr of heroes) {
        const here = present(hr, t, sc), member = inGroup(hr, t);
        hr.ui.m.classList.toggle("away", !member); hr.ui.m.classList.toggle("far", member && !here); hr.ui.m.classList.toggle("down", here && (isDown(hr) || !!ghostOf(hr)));
        if (M.hasMeter) hr.ui.u.style.width = (here ? Math.round(M.fury(hr.name, t) * 100) : 0) + "%";
      }
    }
    first = false;
  }

  function take(x, t) {
    if (x.way === "out" || x.way === "heal") {
      const hr = heroOf.get(x.who); if (!hr || !hr.g.visible || isDown(hr) || ghostOf(hr)) return;
      if (x.way === "out" && x.mob) { hr.foe = x.mob; }
      const p = hr.pend || (hr.pend = { way: x.way, amount: 0, crit: false, n: 0, best: null, miss: null, mob: null, to: null, pet: false });
      if (p.way !== x.way) { flush(hr); return take(x, t); }
      p.n++; p.amount += x.amount; p.crit = p.crit || x.crit; p.pet = p.pet || x.pet;
      if (x.miss && !x.amount) p.miss = p.miss || x.miss;
      if (!p.best || x.amount > p.best.amount) p.best = x;
      if (x.way === "out") p.mob = x.mob || p.mob; else p.to = heroOf.get(typeof x.enemy === "string" ? x.enemy.split("-")[0] : x.who) || hr;
      if (hr.cool <= 0) flush(hr);
    } else if (x.way === "in" && x.mob) {
      const m = x.mob, hr = heroOf.get(x.who); if (!hr || !hr.g.visible) return;
      m.foe = hr;
      const p = m.pend || (m.pend = { amount: 0, crit: false, miss: null, hr });
      p.amount += x.amount; p.crit = p.crit || x.crit; if (x.miss && !x.amount) p.miss = x.miss; p.hr = hr; p.spell = x.spell;
      if (x.kind && x.kind !== "swing" && x.spell) { p.cast = x.spell; p.school = x.school; }
      if (!(m.cool > 0)) flushMob(m);
    }
  }
  function flush(hr) {
    const p = hr.pend; hr.pend = null; if (!p) return;
    hr.cool = 0.32;
    if (p.way === "heal") {
      const to = p.to || hr;
      hr.act = { kind: "cast", age: 0, dur: 0.45 }; ring(hr.g.position, 0x7dff6a);
      const show = () => { rise(to.g.position, 0x7dff6a); number(`+${fmt(p.amount)}` + (p.best && p.best.spell ? ` ${p.best.spell}` : ""), above(to), "#8dff8a", { crit: p.crit, small: !p.crit }); };
      if (to !== hr) projectile(lift(hr.g.position, 1.4), lift(to.g.position, 1.2), 0x7dff6a, "spell", show); else show();
      return;
    }
    const m = p.mob; if (!m) return;
    attack(hr, m, { kind: p.best.kind, school: p.best.school, amount: p.amount, crit: p.crit, spell: p.best.spell, miss: p.amount ? null : p.miss, n: p.n, pet: p.pet && p.best.pet });
  }
  function attack(hr, m, a) {
    const o = world && world.mobs.get(m); if (!o) return;
    const tp = lift(o.g.position, o.H * 0.55);
    const color = schoolColor(a.school), c3 = new THREE.Color(color);
    const label = a.miss ? (MISS[a.miss] || a.miss) : a.amount ? (a.spell && a.kind !== "swing" ? `${a.spell} ` : "") + fmt(a.amount) + (a.crit ? "!" : "") : null;
    const land = () => {
      o.flinch = a.amount ? 1 : 0;
      if (label) number(label, overMob(o), a.miss ? "#c9c2b6" : a.crit ? "#ffd84a" : a.kind === "swing" || a.kind === "range" ? "#ffffff" : color, { crit: a.crit && !a.miss, small: a.kind === "dot" || a.kind === "shield" });
      if (a.crit && !a.miss) { burst(tp, color === SCHOOL[1] ? 0xffd84a : color, 16, 3, 0.5); if (m.boss) cam.shake = 0.35; }
    };
    const from = a.pet && hr.pet ? hr.pet.position : hr.g.position;
    if (a.pet && hr.pet) { slash(tp, lift(from, 0.6), 0xffffff); land(); return; }
    if (a.kind === "swing") { hr.act = { kind: "swing", age: 0, dur: 0.36 }; setTimeout(() => { if (!alive_) return; slash(tp, lift(from, 1.1), a.crit ? 0xffd84a : 0xffffff); land(); }, 130); }
    else if (a.kind === "range") { hr.act = { kind: "shoot", age: 0, dur: 0.34 }; projectile(lift(from, 1.4), tp, c3, "range", land); }
    else if (a.kind === "dot" || a.kind === "shield") { burst(tp, c3, 8, 1.5, 0.45); land(); }
    else { hr.act = { kind: meleeSpell(hr) ? "swing" : "cast", age: 0, dur: 0.4 }; ring(from, c3);
      if (meleeSpell(hr)) setTimeout(() => { if (!alive_) return; slash(tp, lift(from, 1.1), color); spark(tp, c3, 1.5); land(); }, 130);
      else projectile(lift(from, 1.6), tp, c3, "spell", () => { spark(tp, c3, 1.8); land(); }); }
  }
  function flushMob(m) {
    const p = m.pend; m.pend = null; m.cool = 0.45; if (!p) return;
    const o = world && world.mobs.get(m); if (!o) return;
    const hr = p.hr;
    o.act = { kind: "swing", age: 0, dur: 0.4 }; o.lungeDir.set(hr.g.position.x - o.g.position.x, 0, hr.g.position.z - o.g.position.z).normalize();
    if (p.cast) {                                                  // a spell of theirs: a wave over the ground, and a boss names it
      const c = schoolColor(p.school);
      ring(o.g.position, c, m.boss ? 7 : 2.4, m.boss ? 0.8 : 0.5);
      if (m.boss && !(now - (m.saidAt || 0) < 1400)) { m.saidAt = now; number(p.cast, overMob(o), c, { small: true }); cam.shake = Math.max(cam.shake, 0.2); }
    }
    const pos = above(hr);
    setTimeout(() => { if (!alive_) return;
      if (p.miss) number(MISS[p.miss] || p.miss, pos, "#e8e8e8", { small: true });
      else if (p.amount) { number(`-${fmt(p.amount)}` + (p.crit ? "!" : ""), pos, "#ff6a5a", { crit: p.crit, small: !p.crit }); spark(lift(hr.g.position, 1.1), 0xff3b2f, 1.2); if (!hr.act) hr.act = { kind: "hurt", age: 0, dur: 0.3 }; if (m.boss && p.crit) cam.shake = 0.3; }
    }, 150);
  }

  // how a boss fight went: damage by member, most healing, most taken. Shown in the middle once the last blow
  // has played out, with time held for eight seconds (counted down; it can be kept open, or left at once).
  let due = null, halt = null;
  const resume = () => { halt = null; sum.classList.remove("on"); };
  function tally(m, won) {
    const x = m.enc && m.enc.raw; if (!x) return;
    const secs = x.duration || Math.round((m.enc.end - m.enc.start) / 1000), all = (x.damage || []).filter(r => r.amount > 0), total = all.reduce((n, r) => n + r.amount, 0) || 1;
    const bars = (list, n, color) => { const top = list.length ? list[0].amount : 1; return list.slice(0, n).map(r => { const hr = heroOf.get(r.name), p = h("p"), bar = h("u"), box = h("div");
      bar.style.width = Math.max(4, r.amount / top * 100) + "%"; bar.style.background = color || (hr ? hr.color : "#e0964a"); box.append(bar);
      p.append(h("span", null, N(r.name)), box, h("span", null, fmt(r.amount) + (color ? "" : `　${Math.round(r.amount / total * 100)}%`))); return p; }); };
    const heals = (x.healing || []).filter(r => r.amount > 0), took = (x.taken || []).filter(r => r.amount > 0);
    const fell = M.events.filter(e => e.kind === "death" && e.t >= m.enc.start - 1000 && e.t <= m.enc.end + 3000).map(e => N(e.who));
    const facts = [m.big && m.big.amount ? `最大一擊　${N(m.big.who)} 的 ${m.big.spell || "攻擊"} ${fmt(m.big.amount)}${m.big.crit ? "（暴擊）" : ""}` : "", won && m.by ? `最後一擊　${N(m.by)}` : "", `倒下　${fell.length ? fell.join("、") : "無人倒下"}`].filter(Boolean);
    sum.replaceChildren(h("s", null, "首領戰結算"), h("b", null, (won ? "擊敗 " : "失敗：") + m.title), h("small", null, `${clock(m.enc.end)}　打了 ${secs} 秒　全隊每秒傷害 ${fmt(total / Math.max(1, secs))}`),
      h("h5", null, "傷害輸出（每人打了多少、佔全隊幾成）"), ...bars(all, 5),
      ...(heals.length ? [h("h5", null, "治療量"), ...bars(heals, 3, "#7dff6a")] : []), ...(took.length ? [h("h5", null, "承受傷害（誰被打最多）"), ...bars(took, 3, "#ff6a5a")] : []),
      ...facts.map(x2 => h("em", null, x2)));
    const count = h("i"), keep = h("button", "rp-btn ghost", "⏸ 停住"), go = h("button", "rp-btn", "繼續 ▶"), acts = h("div", "acts"); keep.type = go.type = "button";
    halt = { left: window.__film ? 3 : 8, kept: false, count };     // being filmed (filmer/): nobody is there to read it for long
    keep.addEventListener("click", () => { if (!halt) return; halt.kept = !halt.kept; keep.textContent = halt.kept ? "▶ 倒數" : "⏸ 停住"; });
    go.addEventListener("click", resume);
    acts.append(count, keep, go); sum.append(acts); sum.classList.add("on");
  }
  function fire(e) {
    const sound = { boss: ["boss", 0.6], wipe: ["death", 0.55], pull: ["pull", 0.55], level: ["level", 0.5], achieve: ["level", 0.4], death: ["death", 0.5],
                    quest: ["quest", 0.4], enter: ["enter", 0.5], loot: ["loot", 0.18, 4000] }[e.kind] || (e.kind === "note" && e.sub === "res" ? ["revive", 0.5] : null);
    if (sound) sfx(...sound);
    if (e.kind === "death" || e.kind === "wipe") dangerTill = g + 12;
    const hr = e.who ? heroOf.get(e.who) : null;
    const seen = hr && hr.g.visible, pos = seen ? hr.g.position.clone() : cam.target.clone();
    if (e.kind === "kill" || e.kind === "boss") {
      if (e.n) {
        killsShown = e.n; kills.hidden = false; kills.textContent = `⚔ 擊殺 ${e.n}`; pop(kills);
        if (e.run >= 2) { combo.textContent = `${e.run} 連殺${e.run >= 10 ? " ⚡" : e.run >= 5 ? " 🔥" : "！"}`; combo.style.fontSize = Math.min(44, 18 + e.run * 2) + "px"; combo.classList.add("on"); pop(combo);
          clearTimeout(fire.runT); fire.runT = setTimeout(() => combo.classList.remove("on"), 3500); }
        if (e.n % 50 === 0) {                                      // every fiftieth: a banner, a flash, a breath of slow motion
          mile.replaceChildren(h("b", null, String(e.n)), h("small", null, "擊殺")); mile.classList.remove("on"); void mile.offsetWidth; mile.classList.add("on");
          flash.style.transition = "none"; flash.style.opacity = 0.4; requestAnimationFrame(() => { flash.style.transition = "opacity .9s"; flash.style.opacity = 0; });
          burst(lift(cam.target, 1.5), 0xffd24a, 150, 10, 1.6); ring(cam.target, 0xffd24a, 14, 1.2); cam.shake = 0.5;
          if (e.kind !== "boss") stage({ rank: 1, dur: 2.6, slow: 0.35, focus: () => cam.target, sweep: 1.6, dist: world.tunnel ? 7 : 11, pitch: 0.35, h: 1.2, label: "🔥 擊殺里程碑", why: `全隊已經擊殺 ${e.n} 隻` });
        }
      }
      const o = world.mobs.get(e.m), p = o ? lift(o.g.position, o.H * 0.5) : lift(pos, 0.8);
      burst(p, e.kind === "boss" ? 0xd36bff : 0xff7a3c, e.kind === "boss" ? 140 : 34, e.kind === "boss" ? 9 : 5, e.kind === "boss" ? 1.6 : 0.9);
      if (e.kind === "boss") { flash.style.transition = "none"; flash.style.opacity = 0.55; requestAnimationFrame(() => { flash.style.transition = "opacity .9s"; flash.style.opacity = 0; });
        showCard(`擊敗 ${e.m.title}`, e.m.by ? `最後一擊：${N(e.m.by)}　${clock(e.t)}` : clock(e.t)); cam.shake = 0.6; ring(o ? o.g.position : pos, 0xffffff, 12, 1.2); due = { m: e.m, won: true }; }
    } else if (e.kind === "wipe") { showCard(`${e.m.title}　首領戰失敗`, clock(e.t)); due = { m: e.m, won: false }; }
    else if (e.kind === "pull") { showCard(`首領戰：${e.m.title}`, clock(e.t)); const o = world.mobs.get(e.m);
      // from one side and above the party's heads, swinging across its front
      stage({ rank: 2, dur: 3, slow: 0.3, focus: mobAt(e.m), yaw0: cam.heading + Math.PI + 0.85, sweep: -1.1, dist: o ? Math.max(8.5, o.H * 2.1) : 9, pitch: 0.36, h: o ? o.H * 0.5 : 2, label: "⚔ 首領登場", why: `首領戰開始：${e.m.title}` }); }
    else if (e.kind === "pvp") { showCard("⚔ 敵對玩家", e.m.name); }
    else if (e.kind === "note") {
      if (seen) {
        number(`${e.icon} ${e.spell}`, above(hr), e.sub === "stop" ? "#ffe680" : e.sub === "skill" || e.sub === "quest" ? "#ffd86b" : "#bfe9ff", { small: true });
        const o = e.m && world.mobs.get(e.m);
        if (e.sub === "stop" && o) { spark(lift(o.g.position, o.H * 0.7), 0xffe680, 2.5); number("打斷！", overMob(o), "#ffe680"); }
        else if (e.sub === "res") { beam(pos, 0xfff0a0); stage({ rank: 1, dur: 2.6, slow: 0.4, focus: () => hr.g.position, sweep: 1.2, dist: 6, pitch: 0.3, label: "💫 復活", why: `${N(e.who)} 施放${e.spell}——把倒下的隊友救回來` }); } else if (e.sub === "buff") ring(hr.g.position, 0x8fd8ff, 2.2, 0.6);
      }
    }
    else if (e.kind === "best") { const o = world.mobs.get(e.m); showCard("本場最強一擊", e.text.replace(/^本場最強一擊：/, ""));
      stage({ rank: 2, dur: 2.6, slow: 0.15, focus: mobAt(e.m), sweep: 0.8, dist: 6.5, pitch: 0.25, h: o ? o.H * 0.5 : 1.2, label: "💥 本場最強一擊", why: e.text.replace(/^本場最強一擊：/, "") + "——整場打得最重的一下" }); }
    else if (e.kind === "level") { beam(pos, 0xffd76a); number("升級！", lift(pos, 2.6), "#ffe08a", { big: true });
      stage({ rank: 2, dur: 3.4, slow: 0.3, focus: seen ? () => hr.g.position : () => cam.target, sweep: 1.8, dist: seen ? 5.5 : 9, pitch: 0.22, label: "✨ 升級", why: e.text + (seen || !hr ? "" : "（人不在附近）") }); }
    else if (e.kind === "death") { burst(lift(pos, 1), 0x9aa0a6, 30, 3, 1.2); number("☠", lift(pos, 2.6), "#e8e8e8", { big: true });
      if (seen) stage({ rank: 1, dur: 2.2, slow: 0.3, focus: () => hr.g.position, sweep: 0.7, dist: 5, pitch: 0.5, h: 0.6, label: "☠ 倒下", why: `${N(e.who)} 在戰鬥中倒下了` }); }
    else if (e.kind === "loot") { if (!fire.lootAt || now - fire.lootAt > 350) { fire.lootAt = now; spark(lift(pos, 1.2), 0xffd24a); number(e.text.replace(/^拾取 /, ""), lift(pos, 2.6), "#ffd86b", { small: true }); } }
    else if (e.kind === "quest") { burst(lift(pos, 1.2), 0xffe066, 40, 4, 1.1); number("！任務完成", lift(pos, 2.6), "#ffe066", { big: true });
      if (seen && !(now - fire.questAt < 20000)) { fire.questAt = now; stage({ rank: 1, dur: 2.4, slow: 0.4, focus: () => hr.g.position, sweep: 1.1, dist: 6, pitch: 0.25, label: "📜 任務完成", why: e.text }); } }
    else if (e.kind === "achieve") { beam(pos, 0x8ad8ff); number("成就！", lift(pos, 2.6), "#bfe9ff", { big: true });
      if (seen) stage({ rank: 2, dur: 3, slow: 0.35, focus: () => hr.g.position, sweep: 1.5, dist: 5.5, pitch: 0.22, label: "🏆 成就達成", why: e.text.replace(/^成就：/, "") }); }
    else if (e.kind === "enter") { showCard(e.text, clock(e.t)); }
    else if (e.kind === "join") { beam(pos, 0x6ab8ff); }
    else if (e.kind === "leave") { burst(lift(pos, 1), 0x6ab8ff, 30, 3, 1); }
  }

  // ---- the loop
  let raf = 0, alive_ = true;
  const size = () => { const w = root.clientWidth, hh = root.clientHeight; renderer.setSize(w, hh, false); camera.aspect = w / hh; camera.updateProjectionMatrix(); };
  const ro = new ResizeObserver(size); ro.observe(root); size();
  function frame(ts) {
    if (!alive_) return;
    now = ts;
    const dt = Math.min(0.1, (ts - lastNow) / 1000); lastNow = ts;
    if (due && !cine) { const x = due; due = null; if (playing) tally(x.m, x.won); }
    if (halt) {                                                    // the tally is up: time stands still
      if (playing && !halt.kept) halt.left -= dt;
      halt.count.textContent = halt.kept ? "已停住" : `${Math.max(1, Math.ceil(halt.left))} 秒後繼續`;
      if (halt.left <= 0) resume();
    }
    if (M.rally != null) {
      const before = g < M.rally - 3; skipBox.hidden = !before; if (!before) auto = null;
      if (auto != null && playing && !building && world) { auto -= dt; if (auto <= 0) { auto = null; seek(M.rally); } }
      const label = auto != null ? `⏩ ${Math.max(1, Math.ceil(auto))} 秒後跳到全隊開打` : "⏩ 跳到全隊開打";
      if (skip.textContent !== label) skip.textContent = label; skipNo.hidden = auto == null;
    }
    if (playing && !halt && !building && world && world.sc === sceneAt(g)) {
      const rate = cine && cine.slow ? cine.slow : +speed.value;
      if (!(narNow && g >= narNow.by)) g = Math.min(M.total, g + dt * rate * narPace(rate));     // a line still being told: the replay slows for it, and at its `by` waits
      if (narMode !== "off") {
        if (narNow && narNow.left != null && (narNow.left -= dt) <= 0) hush();
        if (!narNow && narAt < NAR.length && NAR[narAt].r <= g) tell(NAR[narAt++]);
      }
      if (cine && (cine.age += dt) >= cine.dur) endCine();
      slider.value = Math.round(g / M.total * 1000);
      // the end waits for the narration: a line still told, or one whose moment is the very end, is heard out first
      if (g >= M.total && !(narMode !== "off" && (narNow || (narAt < NAR.length && NAR[narAt].r <= g + 0.01)))) { setPlaying(false); credits(); }
    }
    update(dt);
    for (let k = fx.length - 1; k >= 0; k--) {
      const e = fx[k]; e.age += dt; const f = Math.min(1, e.age / e.life); e.step(dt, f);
      if (f >= 1) { fx.splice(k, 1); if (e.done) e.done(); scene.remove(e.o); dispose(e.o); }
    }
    cam.shake = calm ? 0 : Math.max(0, cam.shake - dt * 1.5);
    const j = cam.shake * cam.shake * 1.2, jit = () => (Math.random() - 0.5) * j;
    if (view === "chase" || cine) {
      if (!isFinite(cam.pos.x + cam.pos.y + cam.pos.z)) cam.pos.set(cam.target.x, cam.target.y + 6, cam.target.z + 9);
      if (!isFinite(cam.look.x + cam.look.y + cam.look.z)) cam.look.copy(cam.target);
      if (!isFinite(camera.position.x + camera.position.y + camera.position.z)) camera.position.copy(cam.pos);
      const kp = first ? 1 : Math.min(1, dt * 7), kq = first ? 1 : Math.min(1, dt * (cine ? 7 : 3.5));   // height eased more than the rest
      camera.position.set(lerp(camera.position.x, cam.pos.x, kp) + jit(), lerp(camera.position.y, cam.pos.y, kq) + jit(), lerp(camera.position.z, cam.pos.z, kp));
      camera.lookAt(cam.look);
    } else {
      const s = Math.sin(cam.phi);
      camera.position.set(cam.target.x + cam.r * s * Math.sin(cam.theta) + jit(), cam.target.y + cam.r * Math.cos(cam.phi) + jit(), cam.target.z + cam.r * s * Math.cos(cam.theta) + jit());
      camera.lookAt(cam.target);
    }
    const lens0 = cine && cine.label ? 44 : view === "chase" ? 58 : 48;
    const lens = camera.aspect < 1 ? Math.min(82, 2 * Math.atan(Math.tan(lens0 * Math.PI / 360) * Math.min(1.7, Math.pow(1 / camera.aspect, 0.7))) * 180 / Math.PI) : lens0;   // held upright, the picture is opened up
    if (Math.abs(camera.fov - lens) > 0.1) { camera.fov = lerp(camera.fov, lens, Math.min(1, dt * 3)); camera.updateProjectionMatrix(); }
    renderer.render(scene, camera);
    raf = requestAnimationFrame(frame);
  }
  raf = requestAnimationFrame(frame);
  close.focus();
  setTimeout(() => { if (alive_) setPlaying(true); }, 600);

  let shutDone = false;
  function shut() {
    if (shutDone) return;              // Esc, ✕ and Back can all ask for it
    shutDone = true;
    alive_ = false; cancelAnimationFrame(raf); ro.disconnect(); if (phone && phone.removeEventListener) phone.removeEventListener("change", placeMotion);
    document.removeEventListener("keydown", onKey); hush(); musicOff();
    dropFx(); disposeWorld(world);
    for (const list of Object.values(pools)) for (const o of list) dispose(o.g);
    for (const hr of heroes) { dispose(hr.g); if (hr.pet) dispose(hr.pet); if (hr.grave) { scene.remove(hr.grave); dispose(hr.grave); } }
    dispose(camp); iceMat.dispose();
    dispose(motes); sky.dispose();
    for (const geo of shared) geo.dispose();
    shadowMat.dispose();
    textures.forEach(p => p.then(t => t && t.dispose()));
    GLOW.dispose(); renderer.dispose(); renderer.forceContextLoss();
    root.remove(); document.body.style.overflow = prevOverflow;
    if (ctx.onClose) ctx.onClose();
  }
  if (ctx.onOpen) ctx.onOpen(shut);       // the page closes it too, when Back leaves #replay
  return true;
}
