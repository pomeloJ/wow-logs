// A clock of its own for the page, so a replay can be filmed a frame at a time: performance.now, timers,
// animation frames, CSS animations and sounds all go by `v` (ms), which only __film.step moves. Sounds are
// not played: what would have played, when and how loud is written down for mixing afterwards.
(() => {
  if (window.__film) return;
  const RealAudio = window.Audio, realFetch = window.fetch.bind(window);
  let v = 0, seq = 1, busy = 0, party = null, card = null;
  const timers = new Map(), rafs = new Map(), playing = new Set(), sounds = [], seen = new WeakMap();
  performance.now = () => v;
  window.setTimeout = (fn, ms, ...args) => { const id = seq++; timers.set(id, { at: v + Math.max(0, +ms || 0), fn, args, every: null }); return id; };
  window.setInterval = (fn, ms, ...args) => { const id = seq++, every = Math.max(1, +ms || 0); timers.set(id, { at: v + every, fn, args, every }); return id; };
  window.clearTimeout = window.clearInterval = id => { timers.delete(id); };
  window.requestAnimationFrame = fn => { const id = seq++; rafs.set(id, fn); return id; };
  window.cancelAnimationFrame = id => { rafs.delete(id); };
  window.fetch = (...a) => {
    busy++;
    const got = realFetch(...a).finally(() => { busy--; });
    // the session itself, as the page asks for it: kept for the opening card
    if (/\/api\/v1\/shared\/party\/[^\/?#]+$/.test(String(a[0] && a[0].url || a[0]))) got.then(r => r.clone().json()).then(j => { party = j; }).catch(() => {});
    return got;
  };
  const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
  Object.defineProperty(HTMLImageElement.prototype, "src", { configurable: true, enumerable: true, get: src.get, set(u) {
    if (u && !/^data:/.test(u)) {
      busy++; const done = () => { busy--; this.removeEventListener("load", done); this.removeEventListener("error", done); };
      this.addEventListener("load", done); this.addEventListener("error", done);
    }
    src.set.call(this, u);
  } });

  class FilmAudio {
    constructor(u) {
      this.loop = false; this.paused = true; this.currentTime = 0; this.duration = NaN; this._v = 1; this._r = 1; this._bad = false;
      this.onended = this.onerror = this.onloadedmetadata = null;
      this._rec = { url: null, segs: [], vol: [[v, 1]], loop: false, dur: null }; this._seg = null; sounds.push(this._rec);
      if (u) this.src = u;
    }
    set src(u) {
      this._src = u; this._rec.url = new URL(u, location.href).href;
      busy++; const a = new RealAudio(); a.preload = "metadata";
      a.onloadedmetadata = () => { busy--; this.duration = this._rec.dur = a.duration; if (this.onloadedmetadata) this.onloadedmetadata(); };
      a.onerror = () => { busy--; this._bad = true; if (this.onerror) this.onerror(); };
      a.src = u;
    }
    get src() { return this._src; }
    get volume() { return this._v; }
    set volume(x) { x = Math.max(0, Math.min(1, +x || 0)); if (x !== this._v) { this._v = x; this._rec.vol.push([v, x]); } }
    get playbackRate() { return this._r; }
    set playbackRate(x) { const on = !this.paused; if (on) this._shut(); this._r = +x || 1; if (on) this._open(); }
    _open() { this._seg = { at: v, from: this.currentTime, rate: this._r, to: null }; this._rec.segs.push(this._seg); this._rec.loop = this.loop; }
    _shut() { if (this._seg) { this._seg.to = v; this._seg = null; } }
    play() { if (this._bad) return Promise.reject(new Error("no sound")); if (this.paused) { this.paused = false; this._open(); playing.add(this); } return Promise.resolve(); }
    pause() { if (!this.paused) { this.paused = true; this._shut(); playing.delete(this); } }
    _go(dt) {
      if (!isFinite(this.duration)) return;
      this.currentTime += dt / 1000 * this._r;
      if (this.currentTime < this.duration) return;
      if (this.loop) { this.currentTime %= this.duration; return; }
      this.currentTime = this.duration; this.paused = true; this._shut(); playing.delete(this);
      if (this.onended) this.onended();
    }
  }
  window.Audio = FilmAudio;

  const safe = fn => { try { fn(); } catch (e) { console.error("film:", e); } };
  window.__film = {
    step(dt) {
      v += dt;
      for (const a of [...playing]) safe(() => a._go(dt));
      for (let n = 0; n < 2000; n++) {
        let id = null, t = null;
        for (const [k, x] of timers) if (x.at <= v && (t == null || x.at < t.at)) { id = k; t = x; }
        if (t == null) break;
        if (t.every) t.at += t.every; else timers.delete(id);
        safe(() => t.fn(...t.args));
      }
      const due = [...rafs.values()]; rafs.clear();
      for (const fn of due) safe(() => fn(v));
      for (const a of document.getAnimations()) {
        let s = seen.get(a); if (s == null) { s = v; seen.set(a, s); }
        safe(() => {
          const end = a.effect ? a.effect.getComputedTiming().endTime : Infinity;
          if (isFinite(end) && v - s >= end) a.finish(); else { a.pause(); a.currentTime = v - s; }
        });
      }
      return this.peek();
    },
    peek() {
      const bar = document.querySelector(".rp-track input");      // how far the replay is, as its own slider has it
      return { v, busy, open: !!document.querySelector(".rp"), ended: !!document.querySelector(".rp-end.on"), part: bar ? bar.value / (+bar.max || 1000) : 0 };
    },
    // ---- the opening card, a film's own: where, when, how long and who. Drawn over the page and moved by
    // the one filming (cardAt: seconds since it came up, of `all`), not by the page's clock.
    card() {
      const d = party; if (!d || card) return !!card;
      const CLS = { WARRIOR: ["戰士", "#C69B6D"], PALADIN: ["聖騎士", "#F48CBA"], HUNTER: ["獵人", "#AAD372"], ROGUE: ["盜賊", "#FFF468"], PRIEST: ["牧師", "#FFFFFF"],
                    SHAMAN: ["薩滿", "#0070DD"], MAGE: ["法師", "#3FC7EB"], WARLOCK: ["術士", "#8788EE"], DRUID: ["德魯伊", "#FF7C0A"], DEATHKNIGHT: ["死亡騎士", "#C41E3A"] };
      const el = (tag, css, text) => { const n = document.createElement(tag); n.style.cssText = css; if (text != null) n.textContent = text; return n; };
      const k = innerHeight / 1080, px = n => Math.round(n * k) + "px", two = n => String(n).padStart(2, "0");
      const a = new Date(d.started_at), b = d.ended_at ? new Date(d.ended_at) : null, mins = Math.round((d.duration || 0) / 60);
      const where = (d.instances && d.instances.length ? d.instances : (d.zones || []).slice(0, 3)).join("・") || "冒險";
      const road = (d.zones || []).filter(z => !(d.instances || []).includes(z));
      const full = n => (d.full_names && d.full_names[n]) || n;
      const cast = [d.owner, ...(d.members || [])].filter(m => m && m.name).slice(0, 10);
      const root = el("div", `position:fixed;inset:0;z-index:2147483647;background:radial-gradient(ellipse at 50% 42%,#241a12 0%,#0b0806 62%,#000 100%);color:#f3ead9;display:flex;flex-direction:column;align-items:center;justify-content:center;font-family:"Microsoft JhengHei","PingFang TC","Noto Sans TC",sans-serif;text-align:center`);
      const box = el("div", "display:flex;flex-direction:column;align-items:center;will-change:transform,opacity");
      box.append(
        el("div", `font-size:${px(20)};letter-spacing:.5em;color:#e0964a;margin-bottom:${px(26)};padding-left:.5em`, "冒險紀錄"),
        el("div", `font-size:${px(where.length > 14 ? 64 : 88)};font-weight:800;letter-spacing:.06em;line-height:1.2;text-shadow:0 ${px(6)} ${px(40)} #e0964a55;max-width:${px(1500)}`, where),
        el("div", `width:${px(120)};height:${px(3)};background:#e0964a;margin:${px(30)} 0 ${px(26)}`),
        el("div", `font-size:${px(26)};color:#cbbfa8;letter-spacing:.08em`,
           `${a.getFullYear()} 年 ${a.getMonth() + 1} 月 ${a.getDate()} 日　${two(a.getHours())}:${two(a.getMinutes())}${b ? " – " + two(b.getHours()) + ":" + two(b.getMinutes()) : ""}` +
           (mins ? `　${mins >= 60 ? Math.floor(mins / 60) + " 小時 " + (mins % 60) + " 分" : mins + " 分鐘"}` : "")),
        road.length ? el("div", `font-size:${px(20)};color:#8f8676;margin-top:${px(12)};max-width:${px(1300)};line-height:1.6`, "途經　" + road.slice(0, 8).join("、") + (road.length > 8 ? " 等" : "")) : "");
      const list = el("div", `display:flex;flex-wrap:wrap;justify-content:center;gap:${px(14)} ${px(34)};margin-top:${px(54)};max-width:${px(1400)}`);
      for (const m of cast) {
        const c = CLS[String(m.class || "").toUpperCase()] || ["", "#cbbfa8"], one = el("div", `display:flex;flex-direction:column;align-items:center;min-width:${px(190)}`);
        one.append(el("div", `font-size:${px(30)};font-weight:700;color:${c[1]};text-shadow:0 ${px(2)} ${px(8)} #000`, full(m.name)),
                   el("div", `font-size:${px(18)};color:#a89c88;margin-top:${px(4)}`, [m.level ? m.level + " 級" : "", c[0]].filter(Boolean).join(" ")));
        list.append(one);
      }
      const head = el("div", `font-size:${px(17)};letter-spacing:.5em;color:#8f8676;margin-top:${px(60)};padding-left:.5em`, "隊伍");
      box.append(head, list); list.style.marginTop = px(18);
      root.append(box); document.documentElement.append(root); card = { root, box };
      return true;
    },
    cardAt(t, all, fade) {
      if (!card) return;
      const ease = x => 1 - Math.pow(1 - Math.max(0, Math.min(1, x)), 3), up = ease(t / 0.9), out = Math.max(0, Math.min(1, (t - (all - fade)) / fade));
      card.box.style.opacity = up * (1 - Math.min(1, out * 1.6));
      card.box.style.transform = `translateY(${(1 - up) * 18 - out * 10}px) scale(${1 + t / all * 0.03})`;
      card.root.style.opacity = 1 - out * out;
      if (t >= all) { card.root.remove(); card = { gone: true }; }
    },
    sounds() { return sounds.map(r => ({ ...r, segs: r.segs.map(s => ({ ...s, to: s.to == null ? v : s.to })) })).filter(r => r.segs.length); },
  };
})();
