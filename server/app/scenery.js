// Made-up 3D surroundings for the replay's third-person view: terrain coloured after the map
// image, sky by the hour, trees, grass, a mine-like dungeon, and jointed figures. Everything is
// generated here from shapes and canvas textures; nothing is taken from the game.
import * as THREE from "./three.module.min.js";
import { PARTS, UNIT } from "./parts.js";

// a part made in Blender (parts.js, written by filmer/lab/figure/parts.py) as a shape, once; null if there is none of that name
const parts = {};
export function part(name) {
  if (parts[name] || !PARTS[name]) return parts[name] || null;
  const raw = atob(PARTS[name]), n = raw.length >> 1, p = new Float32Array(n), u = (UNIT && UNIT[name]) || 1e4;
  for (let i = 0; i < n; i++) { const v = raw.charCodeAt(2 * i) | raw.charCodeAt(2 * i + 1) << 8; p[i] = (v > 32767 ? v - 65536 : v) / u; }
  const g = parts[name] = new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(p, 3)); g.computeVertexNormals();   // facets: no points are shared
  return g;
}
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
export const lerp = (a, b, f) => a + (b - a) * f;
export function rng(seed) { let s = seed >>> 0 || 1; return () => { s ^= s << 13; s >>>= 0; s ^= s >> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; }; }
export const hash = str => { let h = 2166136261; for (const c of String(str)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };

// ---------------------------------------------------------------- noise
export function noise(seed) {
  const s = (seed % 1000) * 0.731;
  const h = (i, j) => { const v = Math.sin(i * 127.1 + j * 311.7 + s) * 43758.5453; return v - Math.floor(v); };
  const one = (x, z) => {
    const i = Math.floor(x), j = Math.floor(z), fx = x - i, fz = z - j;
    const u = fx * fx * (3 - 2 * fx), v = fz * fz * (3 - 2 * fz);
    return lerp(lerp(h(i, j), h(i + 1, j), u), lerp(h(i, j + 1), h(i + 1, j + 1), u), v);
  };
  return (x, z, oct = 4) => { let a = 0, amp = 0.5, f = 1; for (let k = 0; k < oct; k++) { a += one(x * f, z * f) * amp; f *= 2.03; amp *= 0.5; } return a; };
}

export function canvasTexture(w, h, draw, repeat) {
  const c = document.createElement("canvas"); c.width = w; c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; }
  return t;
}
// a normal map from a canvas texture: its lightness taken as height, so mortar sinks and stones stand out under a light
const NORMALS = new WeakMap();
export function normalOf(tex, strength = 3) {
  const src = tex.image; if (!src || !src.getContext) return null;
  if (NORMALS.has(src)) return NORMALS.get(src);
  const w = src.width, h = src.height, d = src.getContext("2d").getImageData(0, 0, w, h).data;
  const L = new Float32Array(w * h); for (let i = 0; i < w * h; i++) L[i] = (d[i * 4] * 0.3 + d[i * 4 + 1] * 0.59 + d[i * 4 + 2] * 0.11) / 255;
  const at = (x, y) => L[((y + h) % h) * w + (x + w) % w];
  const c = document.createElement("canvas"); c.width = w; c.height = h; const g = c.getContext("2d"), img = g.createImageData(w, h), o = img.data;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const nx = -(at(x + 1, y) - at(x - 1, y)) * strength, ny = (at(x, y + 1) - at(x, y - 1)) * strength, l = Math.hypot(nx, ny, 1), i = (y * w + x) * 4;
    o[i] = (nx / l * 0.5 + 0.5) * 255; o[i + 1] = (ny / l * 0.5 + 0.5) * 255; o[i + 2] = (1 / l * 0.5 + 0.5) * 255; o[i + 3] = 255;
  }
  g.putImageData(img, 0, 0);
  const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; NORMALS.set(src, t);
  return t;
}
// texture coordinates stretched to so many yards a repeat (a primitive's run 0..1 each way)
const uvScale = (geo, su, sv) => { const uv = geo.attributes.uv; for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) * su, uv.getY(i) * sv); return geo; };
const detailTex = seed => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#c8c8c8"; c.fillRect(0, 0, w, w);
  for (let k = 0; k < 5000; k++) { const v = 150 + r() * 105 | 0; c.fillStyle = `rgba(${v},${v},${v},.35)`; c.fillRect(r() * w, r() * w, 1 + r() * 3, 1 + r() * 3); }
}, true);
const brickTex = (seed, base) => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#1e1914"; c.fillRect(0, 0, w, w);
  for (let y = 0; y < 8; y++) for (let x = -1; x < 4; x++) {
    const v = base + r() * 28 | 0; c.fillStyle = `rgb(${v + 8},${v},${v - 10})`;
    c.fillRect(x * 64 + (y % 2) * 32 + 2, y * 32 + 2, 60, 28);
    for (let k = 0; k < 12; k++) { c.fillStyle = `rgba(0,0,0,${r() * .18})`; c.fillRect(x * 64 + (y % 2) * 32 + r() * 58, y * 32 + r() * 26, 4, 3); }
  }
}, true);
const flagTex = seed => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#3b342c"; c.fillRect(0, 0, w, w);
  for (let k = 0; k < 26; k++) {
    const x = r() * w, y = r() * w, s = 30 + r() * 50, v = 70 + r() * 40 | 0;
    c.fillStyle = `rgb(${v + 6},${v},${v - 8})`; c.beginPath();
    for (let a = 0; a < 6; a++) { const ang = a / 6 * Math.PI * 2 + r() * .4, rr = s * (.5 + r() * .3); c.lineTo(x + Math.cos(ang) * rr, y + Math.sin(ang) * rr); }
    c.fill();
  }
}, true);
// riveted metal plates, a little stained (the gnomes' halls)
const plateTex = (seed, base) => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#15181a"; c.fillRect(0, 0, w, w);
  for (let y = 0; y < 2; y++) for (let x = 0; x < 2; x++) {
    const v = base + r() * 22 | 0, X = x * 128 + 2, Y = y * 128 + 2;
    c.fillStyle = `rgb(${v - 4},${v + 2},${v + 6})`; c.fillRect(X, Y, 124, 124);
    c.fillStyle = "rgba(255,255,255,.07)"; c.fillRect(X, Y, 124, 3); c.fillStyle = "rgba(0,0,0,.22)"; c.fillRect(X, Y + 121, 124, 3);
    for (let k = 0; k < 5; k++) { c.fillStyle = `rgba(${r() < 0.5 ? "60,40,20" : "0,0,0"},${r() * .16})`; c.beginPath(); c.ellipse(X + r() * 124, Y + r() * 124, 6 + r() * 22, 4 + r() * 12, r() * 3, 0, 7); c.fill(); }
    for (const [a, b] of [[8, 8], [116, 8], [8, 116], [116, 116], [62, 8], [62, 116]]) { c.fillStyle = "rgba(0,0,0,.45)"; c.beginPath(); c.arc(X + a + 1, Y + b + 1, 3.4, 0, 7); c.fill();
      c.fillStyle = `rgb(${v + 30},${v + 34},${v + 38})`; c.beginPath(); c.arc(X + a, Y + b, 3, 0, 7); c.fill(); }
  }
}, true);
// a floor grating over the dark
const grateTex = seed => canvasTexture(256, 256, (c, w) => {
  const r = rng(seed); c.fillStyle = "#0e1112"; c.fillRect(0, 0, w, w);
  c.strokeStyle = "#6e767c"; c.lineWidth = 5;
  for (let k = -w; k < w * 2; k += 21) { c.beginPath(); c.moveTo(k, 0); c.lineTo(k + w, w); c.stroke(); c.beginPath(); c.moveTo(k, w); c.lineTo(k + w, 0); c.stroke(); }
  c.fillStyle = "#4e565c"; for (const y of [0, 126]) c.fillRect(0, y, w, 4); for (const x of [0, 126]) c.fillRect(x, 0, 4, w);
  for (let k = 0; k < 14; k++) { c.fillStyle = `rgba(0,0,0,${r() * .3})`; c.fillRect(r() * w, r() * w, 10 + r() * 30, 8 + r() * 20); }
}, true);
// yellow and black warning stripes
const stripeTex = () => canvasTexture(128, 32, (c, w, h) => {
  c.fillStyle = "#e0b020"; c.fillRect(0, 0, w, h); c.fillStyle = "#1a1a16";
  for (let x = -h; x < w + h; x += 32) { c.beginPath(); c.moveTo(x, h); c.lineTo(x + 16, h); c.lineTo(x + 16 + h, 0); c.lineTo(x + h, 0); c.fill(); }
}, true);
const woodTex = seed => canvasTexture(64, 256, (c, w, h) => {
  const r = rng(seed); c.fillStyle = "#6b4a2b"; c.fillRect(0, 0, w, h);
  for (let k = 0; k < 40; k++) { c.fillStyle = `rgba(30,18,8,${.1 + r() * .25})`; c.fillRect(r() * w, 0, 1 + r() * 2, h); }
}, true);
const cloudTex = () => canvasTexture(256, 128, (c, w, h) => {
  const r = rng(11);
  for (let k = 0; k < 18; k++) { const x = w * (.2 + r() * .6), y = h * (.45 + r() * .2), rr = 20 + r() * 34;
    const g = c.createRadialGradient(x, y, 0, x, y, rr); g.addColorStop(0, "rgba(255,255,255,.75)"); g.addColorStop(1, "rgba(255,255,255,0)"); c.fillStyle = g; c.fillRect(0, 0, w, h); }
});

// ---------------------------------------------------------------- sky by the hour
const KEYS = [   // hour, zenith, horizon, sun colour, light
  [0, "#0b1230", "#232c4c", "#9fb4ff", 0.42], [4.5, "#0e1636", "#2c3656", "#9fb4ff", 0.44], [6, "#3b5a8f", "#f2a27a", "#ffb37a", 0.75],
  [8, "#3f7fd2", "#bcdcf2", "#fff1d8", 1.25], [16, "#3a7ad0", "#c4e0f2", "#fff1d8", 1.25], [18.5, "#35508e", "#ff9e62", "#ffad6a", 0.8],
  [20.5, "#151d40", "#3a3656", "#a0b0ff", 0.46], [24, "#0b1230", "#232c4c", "#9fb4ff", 0.42]];
export function skyAt(hour) {
  let k = 0; while (k < KEYS.length - 2 && KEYS[k + 1][0] <= hour) k++;
  const [h0, z0, o0, s0, l0] = KEYS[k], [h1, z1, o1, s1, l1] = KEYS[k + 1], f = clamp((hour - h0) / (h1 - h0), 0, 1);
  const mix = (a, b) => new THREE.Color(a).lerp(new THREE.Color(b), f);
  const elev = Math.sin((hour - 6) / 12 * Math.PI);              // the sun above the horizon by day, the moon by night
  const az = (hour / 24) * Math.PI * 2;
  const dir = new THREE.Vector3(Math.cos(az) * 0.8, Math.max(0.12, Math.abs(elev)), Math.sin(az) * 0.8).normalize();
  return { zenith: mix(z0, z1), horizon: mix(o0, o1), sun: mix(s0, s1), light: lerp(l0, l1, f), night: clamp((0.62 - lerp(l0, l1, f)) / 0.3, 0, 1), dir };
}
export function makeSky() {
  const group = new THREE.Group();
  const mat = new THREE.ShaderMaterial({
    uniforms: { top: { value: new THREE.Color() }, horizon: { value: new THREE.Color() }, sunDir: { value: new THREE.Vector3(0, 1, 0) }, sunColor: { value: new THREE.Color() },
      bands: { value: [0, 1, 2, 3, 4].map(() => new THREE.Color()) }, banded: { value: 0 } },
    vertexShader: "varying vec3 vDir; void main(){ vDir = normalize(position); vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position = p.xyww; }",
    fragmentShader: "uniform vec3 top; uniform vec3 horizon; uniform vec3 sunDir; uniform vec3 sunColor; uniform vec3 bands[5]; uniform float banded; varying vec3 vDir;" +
      "void main(){ float h = vDir.y; vec3 c = h > 0.0 ? mix(horizon, top, pow(h, 0.55)) : mix(horizon, horizon * 0.55, pow(-h, 0.5));" +
      // the game's sky: the fog at the horizon, then four bands up to the top
      "if (banded > 0.5) { c = horizon; if (h > 0.0) { c = mix(c, bands[0], smoothstep(0.0, 0.035, h)); c = mix(c, bands[1], smoothstep(0.035, 0.11, h));" +
      "c = mix(c, bands[2], smoothstep(0.11, 0.24, h)); c = mix(c, bands[3], smoothstep(0.24, 0.52, h)); c = mix(c, bands[4], smoothstep(0.52, 1.0, h)); } }" +
      "float s = max(dot(normalize(vDir), normalize(sunDir)), 0.0); c += sunColor * (pow(s, 900.0) * 3.0 + pow(s, 10.0) * 0.22); gl_FragColor = vec4(pow(c, vec3(1.0 / 2.2)), 1.0); }",
    side: THREE.BackSide, depthWrite: false, fog: false });
  const dome = new THREE.Mesh(new THREE.SphereGeometry(1000, 32, 16), mat); dome.renderOrder = -2; dome.frustumCulled = false;
  // stars for the night
  const n = 900, p = new Float32Array(n * 3), r = rng(5);
  for (let k = 0; k < n; k++) { const a = r() * Math.PI * 2, y = 0.08 + r() * 0.92, q = Math.sqrt(1 - y * y); p[k * 3] = Math.cos(a) * q * 950; p[k * 3 + 1] = y * 950; p[k * 3 + 2] = Math.sin(a) * q * 950; }
  const sg = new THREE.BufferGeometry(); sg.setAttribute("position", new THREE.BufferAttribute(p, 3));
  const stars = new THREE.Points(sg, new THREE.PointsMaterial({ color: 0xffffff, size: 2.2, sizeAttenuation: false, transparent: true, opacity: 0, depthWrite: false, fog: false }));
  stars.renderOrder = -1; stars.frustumCulled = false;
  // clouds drifting high up
  const ct = cloudTex(), clouds = [];
  for (let k = 0; k < 26; k++) {
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: ct, transparent: true, depthWrite: false, fog: false, opacity: 0.8 }));
    const a = r() * Math.PI * 2, d = 150 + r() * 500; s.position.set(Math.cos(a) * d, 110 + r() * 90, Math.sin(a) * d);
    s.scale.set(140 + r() * 120, 60 + r() * 40, 1); s.renderOrder = -1; clouds.push(s); group.add(s);
  }
  group.add(dome, stars);
  return {
    group,
    set(sky) {
      mat.uniforms.top.value.copy(sky.zenith); mat.uniforms.horizon.value.copy(sky.horizon);
      mat.uniforms.sunDir.value.copy(sky.dir); mat.uniforms.sunColor.value.copy(sky.sun);
      mat.uniforms.banded.value = sky.bands ? 1 : 0; if (sky.bands) sky.bands.forEach((c, k) => mat.uniforms.bands.value[k].copy(c));
      stars.material.opacity = sky.night;
      const thick = sky.cloud == null ? 1 : clamp(sky.cloud * 2, 0, 1.3);
      for (const c of clouds) { c.material.color.copy(sky.horizon).lerp(new THREE.Color(0xffffff), 0.55).multiplyScalar(0.4 + sky.light * 0.5); c.material.opacity = Math.min(1, (0.75 - sky.night * 0.45) * thick); }
    },
    follow(pos, dt) { group.position.set(pos.x, 0, pos.z); for (const c of clouds) { c.position.x += dt * 2; if (c.position.x > 650) c.position.x -= 1300; } },
    dispose() { group.traverse(o => { if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); }); ct.dispose(); },
  };
}

// ---------------------------------------------------------------- the game's own sky over a map
// data is what the server's /sky gives: the game's lights over the map (where, how far each reaches) and
// what each shows through the day. at(x, y in map percent, hour, k) is the sky there at that hour, moved
// towards by k (1 at once) so that walking from one light into another is a slow change:
// { c: [top, middle, band1, band2, smog, fog, sun, sunlight, shade], end (how far the fog lets one see,
// yards, or null), start (where it begins, as a share), cloud }. Null when there is nothing to go by.
export function zoneSky(data) {
  if (!data || !Array.isArray(data.lights) || !Array.isArray(data.size)) return null;
  const [wide, tall] = data.size, DAY = 2880, sets = new Map();
  for (const [id, keys] of Object.entries(data.sets || {})) {
    if (!Array.isArray(keys) || !keys.length) continue;
    const all = keys.map(k => ({ t: k[0], c: k.slice(1, 10).map(v => new THREE.Color().setHex(v)), end: k[10], start: k[11], cloud: k[12] }));
    sets.set(+id, { all, fog: all.filter(k => k.end > 0) });      // the fog's reach is only known at some of the times
  }
  const lights = data.lights.filter(l => sets.has(l[4])).sort((a, b) => (b[3] || 1e9) - (a[3] || 1e9));   // the widest first, the local ones over them
  if (!lights.length) return null;
  const around = (keys, time) => {                                // the two times a moment lies between, and how far along
    if (keys.length < 2) return [keys[0], keys[0], 0];
    let k = keys.length - 1; for (let i = 0; i < keys.length && keys[i].t <= time; i++) k = i;
    const a = keys[k], b = keys[(k + 1) % keys.length], span = (b.t - a.t + DAY) % DAY || DAY;
    return [a, b, ((time - a.t + DAY) % DAY) / span];
  };
  const mk = () => ({ c: Array.from({ length: 9 }, () => new THREE.Color()), end: null, start: 0.25, cloud: 0.5 });
  const one = mk(), want = mk(), cur = mk(); let fresh = true;
  const read = (set, time, o) => {
    const [a, b, f] = around(set.all, time); for (let k = 0; k < 9; k++) o.c[k].copy(a.c[k]).lerp(b.c[k], f);
    o.cloud = lerp(a.cloud, b.cloud, f); o.end = null;
    if (set.fog.length) { const [fa, fb, ff] = around(set.fog, time); o.end = lerp(fa.end, fb.end, ff); o.start = lerp(fa.start, fb.start, ff); }
  };
  return {
    at(px, py, hour, k) {
      const time = ((hour % 24) + 24) % 24 * 120; let any = false;
      for (const l of lights) {
        const d = l[3] ? Math.hypot((px - l[0]) / 100 * wide, (py - l[1]) / 100 * tall) : 0;
        const wt = !l[3] ? 1 : d <= l[2] ? 1 : d >= l[3] ? 0 : (l[3] - d) / (l[3] - l[2]);
        if (wt <= 0) continue;
        read(sets.get(l[4]), time, one); const f = any ? wt : 1;
        for (let i = 0; i < 9; i++) want.c[i].lerp(one.c[i], f);
        want.cloud = lerp(want.cloud, one.cloud, f);
        if (one.end != null) { if (want.end == null || !any) { want.end = one.end; want.start = one.start; } else { want.end = lerp(want.end, one.end, f); want.start = lerp(want.start, one.start, f); } }
        else if (!any) want.end = null;
        any = true;
      }
      if (!any) return null;
      const m = fresh ? 1 : clamp(k, 0, 1); fresh = false;
      for (let i = 0; i < 9; i++) cur.c[i].lerp(want.c[i], m);
      cur.cloud = lerp(cur.cloud, want.cloud, m);
      if (want.end == null) cur.end = null; else if (cur.end == null) { cur.end = want.end; cur.start = want.start; } else { cur.end = lerp(cur.end, want.end, m); cur.start = lerp(cur.start, want.start, m); }
      return cur;
    },
  };
}

// ---------------------------------------------------------------- terrain, coloured after the map image
export function imageSampler(img) {
  if (!img) return null;
  const W = 256, H = Math.round(256 * img.height / img.width);
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const x = c.getContext("2d", { willReadFrequently: true });
  let d, tex;
  try {
    x.drawImage(img, 0, 0, W, H); const raw = x.getImageData(0, 0, W, H).data, L = new Float32Array(W * H);
    for (let k = 0; k < W * H; k++) L[k] = (0.3 * raw[k * 4] + 0.59 * raw[k * 4 + 1] + 0.11 * raw[k * 4 + 2]) / 255;
    // how much the brightness varies in the 5 x 5 around each point, then smoothed
    const sd = new Float32Array(W * H);
    for (let j = 0; j < H; j++) for (let i = 0; i < W; i++) { let s = 0, s2 = 0; for (let b = -2; b <= 2; b++) for (let a = -2; a <= 2; a++) { const v = L[clamp(j + b, 0, H - 1) * W + clamp(i + a, 0, W - 1)]; s += v; s2 += v * v; } sd[j * W + i] = Math.sqrt(Math.max(0, s2 / 25 - s * s / 625)); }
    tex = new Float32Array(W * H);
    for (let j = 0; j < H; j++) for (let i = 0; i < W; i++) { let s = 0; for (let b = -2; b <= 2; b++) for (let a = -2; a <= 2; a++) s += sd[clamp(j + b, 0, H - 1) * W + clamp(i + a, 0, W - 1)]; tex[j * W + i] = s / 25; }
    x.filter = "blur(2.5px)"; x.drawImage(img, 0, 0, W, H); d = x.getImageData(0, 0, W, H).data;
  } catch (e) { return null; }
  return (u, v) => {                                              // u, v in 0..1 over the whole map: [r, g, b, roughness]
    const fx = clamp(u, 0, 1) * (W - 1), fy = clamp(v, 0, 1) * (H - 1), i = Math.floor(fx), j = Math.floor(fy), a = fx - i, b = fy - j;
    const px = (ii, jj) => { const q = Math.min(H - 1, jj) * W + Math.min(W - 1, ii), o = q * 4; return [d[o] / 255, d[o + 1] / 255, d[o + 2] / 255, tex[q]]; };
    const p00 = px(i, j), p10 = px(i + 1, j), p01 = px(i, j + 1), p11 = px(i + 1, j + 1);
    return [0, 1, 2, 3].map(k => lerp(lerp(p00[k], p10[k], a), lerp(p01[k], p11[k], a), b));
  };
}
const segDist = (x, z, a, b) => { const dx = b[0] - a[0], dz = b[1] - a[1], l = dx * dx + dz * dz || 1; const t = clamp(((x - a[0]) * dx + (z - a[1]) * dz) / l, 0, 1); return Math.hypot(x - a[0] - dx * t, z - a[1] - dz * t); };

// What the ground is like where the map is this colour: water, snow, forest (green lowland), mount (drawn
// ridges), dry (little grows). The maps are drawn on parchment, everything yellow-brown, so a colour is read
// against the paper: greener than it is lowland, grey-blue is water, pale is snow, a ridged drawing is mountain.
function biome(rgb) {
  if (!rgb) return { water: 0, snow: 0, forest: 0.45, mount: 0.1, dry: 0 };
  const [r, g, b, tex = 0] = rgb, lum = 0.3 * r + 0.59 * g + 0.11 * b, sat = Math.max(r, g, b) - Math.min(r, g, b), br = b / Math.max(r, 0.05);
  const water = clamp((br - 0.5) * 8, 0, 1) * clamp((0.3 - sat) * 10, 0, 1) * clamp((0.62 - lum) * 20, 0, 1);
  const snow = clamp((lum - 0.6) * 8, 0, 1) * clamp((br - 0.4) * 6, 0, 1);
  const forest = clamp((g - r + 0.11) * 12, 0, 1) * clamp((0.62 - br) * 6, 0, 1) * (1 - water);
  const mount = clamp((tex - 0.04) * 30, 0, 1) * (1 - forest) * (1 - water);
  return { water, snow, forest, mount, dry: mount * 0.8 };
}

// opts: { cx, cz, size, seed, sample(x, z) -> map rgb or null, avoid: [[x, z], ...] polyline to keep clear, road }
export function terrain(opts) {
  const { size, seed } = opts, n2 = noise(seed), n3 = noise(seed + 17);
  const seg = clamp(Math.round(size / 1.7), 80, 360);
  const geo = new THREE.PlaneGeometry(size, size, seg, seg); geo.rotateX(-Math.PI / 2);
  geo.translate(opts.cx, 0, opts.cz);
  const pos = geo.attributes.position, col = new Float32Array(pos.count * 3);
  let avoid = opts.avoid || [];
  if (avoid.length > 300) { const k = Math.ceil(avoid.length / 300); avoid = avoid.filter((_, i) => i % k === 0 || i === avoid.length - 1); }
  const near = (x, z) => { let d = 1e9; for (let k = 1; k < avoid.length; k++) d = Math.min(d, segDist(x, z, avoid[k - 1], avoid[k])); return d; };
  // a coarse grid of distances to the path, so each vertex need not walk the whole path
  const G = 96, cell = size / G, grid = new Float32Array((G + 1) * (G + 1));
  for (let j = 0; j <= G; j++) for (let i = 0; i <= G; i++) grid[j * (G + 1) + i] = avoid.length > 1 ? near(opts.cx - size / 2 + i * cell, opts.cz - size / 2 + j * cell) : 1e9;
  const pathDist = (x, z) => { const fi = clamp((x - opts.cx + size / 2) / cell, 0, G), fj = clamp((z - opts.cz + size / 2) / cell, 0, G), i = Math.min(G - 1, Math.floor(fi)), j = Math.min(G - 1, Math.floor(fj)), a = fi - i, b = fj - j;
    return lerp(lerp(grid[j * (G + 1) + i], grid[j * (G + 1) + i + 1], a), lerp(grid[(j + 1) * (G + 1) + i], grid[(j + 1) * (G + 1) + i + 1], a), b); };
  const base = new THREE.Color(), c = new THREE.Color(), rock = new THREE.Color(0x7a7266), snow = new THREE.Color(0xeef2f6), dirt = new THREE.Color(0x8a6c47), sand = new THREE.Color(0xb8a27a);
  const fallback = opts.palette || [0.3, 0.46, 0.2], avg = new THREE.Color(0, 0, 0);
  // the ground is painted in the zone's own colours, by what the map says is there: grass on the lowland,
  // the zone's bare earth elsewhere, rock on the mountains, white where it is snow
  const gr = opts.biome && opts.biome.ground, cG = new THREE.Color(gr ? gr[0] : 0x5a8c3a), cB = new THREE.Color(gr ? gr[1] : 0x858846), cR = new THREE.Color(0x7d7263), cS = new THREE.Color(0xe8eef2), tmp = new THREE.Color();
  const flat = !!(opts.biome && opts.biome.dense);                  // in a town the drawing is of buildings, not of ridges
  const paint = b => { tmp.copy(cB).lerp(cG, b.forest).lerp(cR, b.mount * 0.7).lerp(cS, b.snow * 0.85).convertLinearToSRGB(); return [tmp.r, tmp.g, tmp.b]; };
  const info = (x, z) => { const raw = opts.sample ? opts.sample(x, z) : null, b = biome(raw); if (flat) b.mount = b.dry = 0; return { rgb: raw || gr ? paint(b) : null, b }; };
  const heightRaw = (x, z, b) => {
    const hills = (n2(x * 0.006, z * 0.006, 4) - 0.45) * 26 + (n3(x * 0.03, z * 0.03, 3) - 0.5) * 2.2;
    let h = hills * (0.45 + b.mount * 0.6 + b.snow * 0.2);
    h = lerp(h, -3.2, b.water);
    const pd = pathDist(x, z);                                       // the way walked stays fairly level
    if (pd < 14) h = lerp(h, h * 0.35 + 0.4, 1 - pd / 14);
    return h;
  };
  for (let k = 0; k < pos.count; k++) {
    const x = pos.getX(k), z = pos.getZ(k), { rgb, b } = info(x, z);
    const h = heightRaw(x, z, b); pos.setY(k, h);
    if (rgb) base.setRGB(rgb[0], rgb[1], rgb[2]).convertSRGBToLinear(); else base.setRGB(fallback[0], fallback[1], fallback[2]);
    const hsl = {}; base.getHSL(hsl); base.setHSL(hsl.h, clamp(hsl.s * 1.15, 0, 1), clamp(hsl.l * 1.05, 0, 0.8));
    c.copy(base).multiplyScalar(0.88 + n3(x * 0.15, z * 0.15, 2) * 0.24);
    if (b.water > 0.3) c.lerp(sand, 0.5);
    c.lerp(snow, b.snow * 0.6);
    if (opts.road) { const pd = pathDist(x, z); if (pd < 3.2) c.lerp(dirt, (1 - pd / 3.2) * 0.85); }
    col[k * 3] = c.r; col[k * 3 + 1] = c.g; col[k * 3 + 2] = c.b; avg.r += c.r; avg.g += c.g; avg.b += c.b;
  }
  avg.multiplyScalar(1 / pos.count);
  geo.computeVertexNormals();
  const nrm = geo.attributes.normal;                                // steep ground shows rock
  for (let k = 0; k < pos.count; k++) { const steep = clamp((0.86 - nrm.getY(k)) * 5, 0, 1); if (steep > 0) { c.setRGB(col[k * 3], col[k * 3 + 1], col[k * 3 + 2]).lerp(rock, steep); col[k * 3] = c.r; col[k * 3 + 1] = c.g; col[k * 3 + 2] = c.b; } }
  geo.setAttribute("color", new THREE.BufferAttribute(col, 3));
  const detail = detailTex(seed); detail.repeat.set(size / 7, size / 7);
  const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, map: detail, roughness: 0.96 }));
  mesh.receiveShadow = true;
  const group = new THREE.Group(); group.add(mesh);
  // exact height from the mesh, so feet stand on what is drawn
  const step = size / seg, x0 = opts.cx - size / 2, z0 = opts.cz - size / 2;
  const height = (x, z) => {
    const fi = clamp((x - x0) / step, 0, seg - 0.001), fj = clamp((z - z0) / step, 0, seg - 0.001), i = Math.floor(fi), j = Math.floor(fj), a = fi - i, b = fj - j;
    const y = (ii, jj) => pos.getY(jj * (seg + 1) + ii);
    return lerp(lerp(y(i, j), y(i + 1, j), a), lerp(y(i, j + 1), y(i + 1, j + 1), a), b);
  };
  let water = null;
  const wet = (() => { let w = 0; for (let k = 0; k < 400; k++) { const r = info(opts.cx + (k % 20 - 10) / 20 * size, opts.cz + (Math.floor(k / 20) - 10) / 20 * size); w += r.b.water > 0.4; } return w; })();
  if (wet > 3) {
    water = new THREE.Mesh(new THREE.PlaneGeometry(size * 1.2, size * 1.2), new THREE.MeshStandardMaterial({ color: 0x2b5f7e, transparent: true, opacity: 0.82, roughness: 0.08, metalness: 0.35 }));
    water.rotation.x = -Math.PI / 2; water.position.set(opts.cx, -1.1, opts.cz); group.add(water);
  }
  const ground = (x, z) => Math.max(height(x, z), water ? -1.1 : -1e9);
  return { group, height, ground, info, pathDist, waterLevel: water ? -1.1 : null, size, seed, mesh, avgColor: avg };
}

// ---------------------------------------------------------------- trees, rocks and grass
export function scatter(T, opts) {
  const group = new THREE.Group(), r = rng(T.seed ^ 0x5151), { size } = T;
  const cx = opts.cx, cz = opts.cz;
  const kinds = {
    pine: { trunk: part("treePineTrunk") || new THREE.CylinderGeometry(0.16, 0.28, 2.0, 6).translate(0, 1, 0), crown: part("treePine") || mergeCones() },
    broad: { trunk: part("treeBroadTrunk") || new THREE.CylinderGeometry(0.18, 0.3, 2.2, 6).translate(0, 1.1, 0), crown: part("treeBroad") || new THREE.IcosahedronGeometry(1.5, 0).translate(0, 3.2, 0) },
    bush: { trunk: null, crown: part("treeBush") || new THREE.DodecahedronGeometry(0.8, 0).translate(0, 0.5, 0) },
    palm: { trunk: part("treePalmTrunk") || new THREE.CylinderGeometry(0.1, 0.17, 4.2, 6).translate(0, 2.1, 0), crown: part("treePalm") || mergeGeos(Array.from({ length: 7 }, (_, k) => new THREE.ConeGeometry(0.34, 2.3, 4).scale(1, 1, 0.25).rotateX(1.95).translate(0, 4.05, 0.95).rotateY(k / 7 * Math.PI * 2))) },
    dead: { trunk: part("treeDeadTrunk") || new THREE.CylinderGeometry(0.1, 0.24, 2.6, 5).translate(0, 1.3, 0), crown: part("treeDead") || mergeGeos([[0.9, 0.7, 0], [-0.8, 1.0, 2.1], [0.6, 1.3, 4.2]].map(([t, l, a]) => new THREE.CylinderGeometry(0.03, 0.08, 1.5 * l, 4).translate(0, 0.75 * l, 0).rotateZ(t).rotateY(a).translate(0, 1.9, 0))), bare: true },
    cactus: { trunk: null, crown: part("treeCactus") || mergeGeos([new THREE.CapsuleGeometry(0.22, 1.5, 3, 7).translate(0, 0.95, 0), new THREE.CapsuleGeometry(0.13, 0.5, 3, 6).translate(0.45, 1.25, 0), new THREE.CapsuleGeometry(0.13, 0.3, 3, 6).rotateZ(Math.PI / 2).translate(0.25, 0.95, 0),
      new THREE.CapsuleGeometry(0.12, 0.4, 3, 6).translate(-0.42, 1.0, 0), new THREE.CapsuleGeometry(0.12, 0.25, 3, 6).rotateZ(Math.PI / 2).translate(-0.24, 0.78, 0)]) },
    giant: { trunk: part("treeGiantTrunk") || new THREE.CylinderGeometry(0.34, 0.6, 5.5, 7).translate(0, 2.75, 0), crown: part("treeGiant") || mergeGeos([new THREE.IcosahedronGeometry(2.6, 0).scale(1, 0.55, 1).translate(0, 6.2, 0), new THREE.IcosahedronGeometry(1.7, 0).scale(1, 0.6, 1).translate(1.4, 5.0, 0.6), new THREE.IcosahedronGeometry(1.5, 0).scale(1, 0.6, 1).translate(-1.3, 5.3, -0.7)]) },
  };
  const bio = opts.biome || {}, weights = bio.trees ? Object.entries(bio.trees) : null, wsum = weights ? weights.reduce((n, w) => n + w[1], 0) : 0;
  const byBiome = () => { let v = r() * wsum; for (const [k, w] of weights) if ((v -= w) <= 0) return k; return weights[0][0]; };
  const leafTint = bio.leaf ? [new THREE.Color(bio.leaf[0]), bio.leaf[1]] : null;
  const count = weights && !wsum ? 0 : clamp(Math.round(size * size / 70), 400, 4200), picks = Object.fromEntries(Object.keys(kinds).map(k => [k, []]));
  let grown = 0;
  for (let k = 0; k < count * 3 && grown < count; k++) {
    const x = cx + (r() - 0.5) * size, z = cz + (r() - 0.5) * size;
    if (T.pathDist(x, z) < 4.5) continue;
    const { b } = T.info(x, z);
    if (b.water > 0.25) continue;
    const dense = 0.06 + b.forest * 0.8 + (opts.lush || 0) + (bio.lush || 0) - b.mount * 0.08 - b.snow * 0.03;
    if (r() > dense) continue;
    grown++;
    const kind = !bio.mesa && b.snow > 0.4 && r() < 0.8 ? "pine" : b.mount > 0.6 && r() < 0.5 ? (bio.mesa ? (r() < 0.6 ? "dead" : "bush") : r() < 0.6 ? "pine" : "dead") : weights ? byBiome() : b.snow > 0.3 || (b.forest > 0.5 && r() < 0.55) ? "pine" : b.dry > 0.5 ? (r() < 0.7 ? "bush" : "broad") : r() < 0.35 ? "pine" : r() < 0.82 ? "broad" : "bush";
    picks[kind].push([x, T.height(x, z), z, 0.7 + r() * 0.8, r() * 6, b]);
  }
  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3(), up = new THREE.Vector3(0, 1, 0), c = new THREE.Color();
  const barkMat = new THREE.MeshStandardMaterial({ color: 0x5a3d26, roughness: 1, flatShading: true });
  const leafMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.85, flatShading: true });
  for (const [kind, list] of Object.entries(picks)) {
    if (!list.length) continue;
    const K = kinds[kind];
    const crown = new THREE.InstancedMesh(K.crown, leafMat, list.length), trunk = K.trunk ? new THREE.InstancedMesh(K.trunk, barkMat, list.length) : null;
    list.forEach(([x, y, z, sc, rot, b], i) => {
      q.setFromAxisAngle(up, rot); m.compose(p.set(x, y - 0.1, z), q, s.set(sc, sc * (0.9 + (i % 5) * 0.06), sc));
      crown.setMatrixAt(i, m); if (trunk) trunk.setMatrixAt(i, m);
      if (K.bare) c.setHSL(0.07 + r() * 0.03, 0.22, 0.2 + r() * 0.08);
      else { if (kind === "pine") c.setHSL(0.33 + r() * 0.05, 0.42, 0.17 + r() * 0.07); else if (kind === "broad" || kind === "giant") c.setHSL(0.24 + r() * 0.08, 0.48, 0.24 + r() * 0.1); else if (kind === "palm" || kind === "cactus") c.setHSL(0.28 + r() * 0.05, 0.5, 0.25 + r() * 0.08); else c.setHSL(0.2 + r() * 0.06, 0.38, 0.26 + r() * 0.08);
        if (leafTint) c.lerp(leafTint[0], leafTint[1]);
        if (b.snow > 0.3) c.lerp(new THREE.Color(0xe8eef2), 0.45); if (b.dry > 0.5 && !leafTint) c.lerp(new THREE.Color(0x9a8a4a), 0.4); }
      crown.setColorAt(i, c);
    });
    crown.castShadow = true; group.add(crown); if (trunk) { trunk.castShadow = true; group.add(trunk); }
  }
  // rocks
  const rocks = new THREE.InstancedMesh(new THREE.DodecahedronGeometry(0.7, 0), new THREE.MeshStandardMaterial({ color: 0x8a8378, roughness: 0.9, flatShading: true }), 420);
  let n = 0;
  for (let k = 0; k < 4000 && n < 420; k++) {
    const x = cx + (r() - 0.5) * size, z = cz + (r() - 0.5) * size, rb = T.info(x, z).b;
    if (T.pathDist(x, z) < 2.5 || rb.water > 0.3 || r() > 0.35 + rb.mount) continue;      // more of them on the mountains
    const sc = 0.4 + r() * r() * 2.4; q.setFromEuler(new THREE.Euler(r() * 3, r() * 3, r() * 3));
    m.compose(p.set(x, T.height(x, z) - sc * 0.3, z), q, s.set(sc, sc * 0.6, sc)); rocks.setMatrixAt(n++, m);
  }
  rocks.count = n; rocks.castShadow = true; group.add(rocks);
  // distant hills all around
  const hills = new THREE.Group(), R = size * 0.65 + 160;
  const hm = new THREE.MeshBasicMaterial({ color: 0xffffff, fog: false });
  for (let k = 0; k < 46; k++) { const a = k / 46 * Math.PI * 2 + r() * 0.1, hh = 40 + r() * 110; const rad = 70 + r() * 70; const cone = new THREE.Mesh(bio.mesa ? new THREE.CylinderGeometry(rad * 0.62, rad, hh * 0.7, 6) : new THREE.ConeGeometry(rad, hh, 5), hm); cone.position.set(cx + Math.cos(a) * R, hh / 2 - 12, cz + Math.sin(a) * R); cone.rotation.y = r() * 3; hills.add(cone); }
  group.add(hills);
  group.userData.tint = sky => hm.color.copy(sky.horizon).lerp(T.avgColor, 0.25).multiplyScalar(0.8);
  return group;
  function mergeCones() {
    const a = new THREE.ConeGeometry(1.3, 2.4, 7).translate(0, 2.6, 0), b = new THREE.ConeGeometry(1.0, 2.0, 7).translate(0, 3.7, 0), cc = new THREE.ConeGeometry(0.65, 1.5, 7).translate(0, 4.6, 0);
    return mergeGeos([a, b, cc]);
  }
}
// Things standing near the way, by the biome: camps, ruins, houses, lamps… Returns the group, the
// flames to flicker and the lights for the pool of lamps: { group, flames, lights: [{p, color, power}] }.
export function sights(T, opts, biome) {
  const group = new THREE.Group(), flames = [], lights = [], r = rng(T.seed ^ 0x9e37), kinds = (biome && biome.sights) || [];
  const path = opts.avoid || [];
  if (!kinds.length || path.length < 2) return { group, flames, lights };
  let len = 0; const cum = [0];
  for (let k = 1; k < path.length; k++) { len += Math.hypot(path[k][0] - path[k - 1][0], path[k][1] - path[k - 1][1]); cum.push(len); }
  const at = d => { let k = 1; while (k < cum.length - 1 && cum[k] < d) k++; const a = path[k - 1], b = path[k], l = cum[k] - cum[k - 1] || 1, f = clamp((d - cum[k - 1]) / l, 0, 1); return { x: lerp(a[0], b[0], f), z: lerp(a[1], b[1], f), dx: (b[0] - a[0]) / l, dz: (b[1] - a[1]) / l }; };
  const stone = new THREE.MeshStandardMaterial({ color: 0x9a9488, roughness: 0.95, flatShading: true }), wood = new THREE.MeshStandardMaterial({ color: 0x6b4a2b, roughness: 0.9 });
  const wall = new THREE.MeshStandardMaterial({ color: 0xd8c8a8, roughness: 0.95 }), roof = new THREE.MeshStandardMaterial({ color: (biome && biome.roof) || 0x8a3a2a, roughness: 0.85, flatShading: true });
  const cloth = new THREE.MeshStandardMaterial({ color: 0xb89a6a, roughness: 1, flatShading: true }), bone = new THREE.MeshStandardMaterial({ color: 0xe0d8c0, roughness: 0.8 });
  const dark = new THREE.MeshStandardMaterial({ color: 0x2b2b2b, roughness: 0.6, metalness: 0.5 }), gt = glowTex();
  const mk = (g, geo, m, x, y, z) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; n.receiveShadow = true; g.add(n); return n; };
  const glass = new THREE.MeshStandardMaterial({ color: 0x2a2018, roughness: 0.4 });          // a window's dark
  const shade = new THREE.MeshStandardMaterial({ color: 0x2a2018, roughness: 1 }), char = new THREE.MeshStandardMaterial({ color: 0x3a2a1e, roughness: 1, flatShading: true });
  const bed = new THREE.MeshStandardMaterial({ color: 0x6a4a3a, roughness: 1, flatShading: true }), paint = new THREE.MeshStandardMaterial({ color: 0x2f6f74, roughness: 0.8, flatShading: true });
  const warm = new THREE.MeshBasicMaterial({ color: 0xffd890 }), pale = new THREE.MeshBasicMaterial({ color: 0xa8dcff }), rune = new THREE.MeshBasicMaterial({ color: 0x6ae0ff });
  const soil = new THREE.MeshStandardMaterial({ color: 0x4a3a2a, roughness: 1, flatShading: true });                    // lit from within
  const own = g => rng((Math.round(g.position.x * 97) * 73856093 ^ Math.round(g.position.z * 89) * 19349663) >>> 0);   // a sight's own draws, so those after it stand where they stood
  // a gabled roof w long and d deep, rising h to the ridge, as two shapes: the slopes (a thin plate, a face above and below)
  // and the two triangles of wall under its ends (wall wide); both from the eaves up
  const gable = (w, d, h, wall) => {
    const x = w / 2, z = d / 2, t = 0.09, v = [];
    const quad = (a, b, c, e) => v.push(...a, ...b, ...c, ...a, ...c, ...e);
    quad([-x, 0, z], [x, 0, z], [x, h, 0], [-x, h, 0]); quad([-x, -t, z], [-x, h - t, 0], [x, h - t, 0], [x, -t, z]);             // the front slope, above and below
    quad([-x, -t, z], [-x, 0, z], [-x, h, 0], [-x, h - t, 0]); quad([x, -t, z], [x, h - t, 0], [x, h, 0], [x, 0, z]); quad([-x, -t, z], [x, -t, z], [x, 0, z], [-x, 0, z]);
    for (let i = 0, n = v.length; i < n; i += 9) v.push(v[i], v[i + 1], -v[i + 2], v[i + 6], v[i + 7], -v[i + 8], v[i + 3], v[i + 4], -v[i + 5]);   // the back: mirrored, turned about
    const rf = new THREE.BufferGeometry(); rf.setAttribute("position", new THREE.Float32BufferAttribute(v, 3)); rf.computeVertexNormals();
    const wx = wall / 2, zz = z - 0.35, hh = h * (zz / z), u = [];
    for (const s of [1, -1]) u.push(s * wx, 0, s * zz, s * wx, 0, -s * zz, s * wx, hh, 0);
    const gb = new THREE.BufferGeometry(); gb.setAttribute("position", new THREE.Float32BufferAttribute(u, 3)); gb.computeVertexNormals();
    return [rf, gb];
  };
  const flame = (g, x, y, z, color, size, power) => {
    const f = new THREE.Sprite(new THREE.SpriteMaterial({ map: gt, color, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false }));
    f.position.set(x, y, z); f.scale.setScalar(size); f.userData.ph = r() * 6; g.add(f); flames.push(f);
    if (power) lights.push({ at: [g, x, y, z], color, power });
  };
  const make = {
    camp(g) {                                                       // a tent with its flaps thrown back, a fire in a ring of stones under a spit, a log to sit on, a crate, a barrel, a bedroll
      const q = own(g), at = (geo, m, x, z, ry = 0, y = 0) => { const n = mk(g, geo, m, x, y, z); n.rotation.y = ry; return n; };
      at(part("tent"), cloth, -2, -0.8, 1.0); at(part("tentDoor"), shade, -2, -0.8, 1.0); at(part("bedroll"), bed, -0.5, 0.75, 0.4 + q() * 0.4);
      for (let k = 0; k < 8; k++) { const a = k / 8 * Math.PI * 2; at(part("boulder"), stone, 1.5 + Math.cos(a) * 0.62, Math.sin(a) * 0.62, k * 1.7).scale.setScalar(0.28 + q() * 0.08); }
      at(part("campLogs"), char, 1.5, 0, q() * 3); at(part("campSpit"), wood, 1.5, 0, 0.2);
      flame(g, 1.5, 0.55, 0, 0xff9a40, 1.5, 16);
      at(part("logSeat"), wood, 1.5, 1.45, (q() - 0.5) * 0.4); at(part("logSeat"), wood, 2.95, 0.1, Math.PI / 2 + (q() - 0.5) * 0.4);
      at(new THREE.BoxGeometry(0.6, 0.5, 0.6), wood, 0.1, -1.6, 0.3, 0.25); at(new THREE.BoxGeometry(0.64, 0.05, 0.64), char, 0.1, -1.6, 0.3, 0.5);
      at(part("barrel"), wood, 0.85, -1.75); at(part("barrelHoops"), dark, 0.85, -1.75);
    },
    stones(g) {                                                     // a ring of standing stones, worn, leaning a little, about a low altar
      const q = own(g), n = 5 + Math.floor(r() * 3);
      for (let k = 0; k < n; k++) {
        const a = k / n * Math.PI * 2, h = 1.6 + r() * 1.6, s = mk(g, part(q() < 0.5 ? "menhir" : "menhirB"), stone, Math.cos(a) * 3, -0.2, Math.sin(a) * 3);
        s.scale.set(0.85 + q() * 0.3, h, 0.9 + q() * 0.2); s.rotation.set((r() - 0.5) * 0.25, -a, (r() - 0.5) * 0.2);
      }
      mk(g, part("altar"), stone, 0, -0.05, 0).rotation.y = q() * 3;
      for (let k = 0; k < 4; k++) { const a = q() * 6.28, d = 1.2 + q() * 2.6; mk(g, part("boulder"), stone, Math.cos(a) * d, -0.05, Math.sin(a) * d).scale.setScalar(0.25 + q() * 0.3); }
    },
    ruin(g) {                                                       // a broken floor, stumps of columns, a wall worn down unevenly, a fallen drum, rubble
      const q = own(g);
      mk(g, new THREE.BoxGeometry(5, 0.3, 4), stone, 0, 0.05, 0);
      for (let k = 0; k < 5; k++) { const h = 1 + r() * 3.2, x = (k % 3 - 1) * 2, z = k < 3 ? -1.5 : 1.5; mk(g, new THREE.CylinderGeometry(0.32, 0.38, h, 8), stone, x, h / 2, z); mk(g, new THREE.BoxGeometry(0.95, 0.25, 0.95), stone, x, 0.12, z); if (h > 3) mk(g, new THREE.BoxGeometry(0.9, 0.25, 0.9), stone, x, h + 0.1, z); }
      for (let k = 0; k < 6; k++) { const h = 0.5 + q() * 2.2 * (1 - Math.abs(k - 2) / 4); mk(g, new THREE.BoxGeometry(0.82, h, 0.5), stone, -2.85, h / 2, -1.9 + k * 0.78); }
      mk(g, new THREE.CylinderGeometry(0.32, 0.32, 2.6, 8), stone, 0.6, 0.4, 2.6).rotation.set(Math.PI / 2, 0, 0.5);
      for (let k = 0; k < 5; k++) { const sz = 0.2 + q() * 0.3; mk(g, new THREE.DodecahedronGeometry(sz, 0), stone, (q() - 0.5) * 5, sz * 0.5, (q() - 0.5) * 4).rotation.set(q() * 3, q() * 3, 0); }
    },
    house(g) {                                                      // timber-framed, on a stone footing, under a gabled roof that overhangs
      const w = 3.4 + r() * 1.4, d = 3 + r() * 1.2, H = 2.3, y0 = 0.35;
      mk(g, new THREE.BoxGeometry(w + 0.24, y0, d + 0.24), stone, 0, y0 / 2, 0); mk(g, new THREE.BoxGeometry(w, H, d), wall, 0, y0 + H / 2, 0);
      for (const [x, z] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) mk(g, new THREE.BoxGeometry(0.2, H, 0.2), wood, x * (w / 2 - 0.02), y0 + H / 2, z * (d / 2 - 0.02));
      for (const y of [y0 + 0.08, y0 + H * 0.55, y0 + H - 0.08]) { mk(g, new THREE.BoxGeometry(w + 0.04, 0.14, 0.06), wood, 0, y, d / 2 + 0.02); mk(g, new THREE.BoxGeometry(w + 0.04, 0.14, 0.06), wood, 0, y, -d / 2 - 0.02); }
      const [rf, gb] = gable(d + 0.6, w + 0.7, w * 0.5, d); mk(g, rf, roof, 0, y0 + H - 0.05, 0).rotation.y = Math.PI / 2; mk(g, gb, wall, 0, y0 + H - 0.05, 0).rotation.y = Math.PI / 2;   // the gable end to the road
      mk(g, new THREE.BoxGeometry(0.85, 1.55, 0.1), wood, 0, y0 + 0.78, d / 2 + 0.04);
      for (const x of [-1, 1]) { mk(g, new THREE.BoxGeometry(0.55, 0.55, 0.06), glass, x * w * 0.3, y0 + 1.45, d / 2 + 0.03); mk(g, new THREE.BoxGeometry(0.06, 0.55, 0.55), glass, x * (w / 2 + 0.03), y0 + 1.45, 0); }
      mk(g, new THREE.BoxGeometry(0.4, 0.4, 0.06), glass, 0, y0 + H + w * 0.2, d / 2 + 0.03);   // a small window up in the gable
      mk(g, new THREE.BoxGeometry(0.45, 1.6, 0.45), stone, w * 0.22, y0 + H + w * 0.3, -d * 0.25);
    },
    lamp(g) {                                                       // an iron post on a stepped foot, its arm curling out over the road to hang a glazed lantern
      mk(g, part("lampPost"), dark, 0, 0, 0).rotation.y = -Math.PI / 2; const l = mk(g, part("lampGlass"), warm, 0, 0, 0); l.rotation.y = -Math.PI / 2; l.castShadow = false;
      flame(g, 0, 2.6, 0.55, 0xffc060, 1.0, 14);
    },
    lantern(g) {                                                    // a slender stalk of stone bending over like a crook, a pale light hanging from it under a leafed cap
      mk(g, part("lanternStalk"), stone, 0, 0, 0).rotation.y = -Math.PI / 2; mk(g, part("lanternCap"), stone, 0, 0, 0).rotation.y = -Math.PI / 2;
      const o = mk(g, part("lanternOrb"), pale, 0, 0, 0); o.rotation.y = -Math.PI / 2; o.castShadow = false;
      flame(g, 0, 2.42, 0.64, 0x8ac8ff, 1.2, 14);
    },
    brazier(g) { mk(g, new THREE.CylinderGeometry(0.2, 0.35, 1.2, 6), dark, 0, 0.6, 0); mk(g, new THREE.CylinderGeometry(0.8, 0.4, 0.5, 10), dark, 0, 1.4, 0); flame(g, 0, 2.2, 0, 0xff7a2a, 2.4, 22); },
    column(g) { const h = 9 + r() * 5; mk(g, new THREE.CylinderGeometry(0.9, 1.1, h, 10), stone, 0, h / 2, 0); mk(g, new THREE.BoxGeometry(2.6, 0.6, 2.6), stone, 0, 0.3, 0); mk(g, new THREE.BoxGeometry(2.4, 0.5, 2.4), stone, 0, h, 0); },
    well(g) {                                                       // a stone ring under a little gabled roof, a winch and its bucket
      mk(g, new THREE.CylinderGeometry(1, 1.05, 0.8, 10), stone, 0, 0.4, 0); mk(g, new THREE.CylinderGeometry(1.08, 1.08, 0.14, 10), stone, 0, 0.82, 0);
      for (const x of [-0.9, 0.9]) mk(g, new THREE.BoxGeometry(0.14, 2, 0.14), wood, x, 1, 0);
      const [rf, gb] = gable(2.2, 1.9, 0.75, 1.9); mk(g, rf, roof, 0, 1.95, 0); mk(g, gb, wood, 0, 1.95, 0);
      mk(g, new THREE.CylinderGeometry(0.07, 0.07, 1.8, 6), wood, 0, 1.6, 0).rotation.z = Math.PI / 2; mk(g, new THREE.CylinderGeometry(0.16, 0.13, 0.26, 7), wood, 0.2, 1.05, 0);
    },
    moonwell(g) { mk(g, new THREE.TorusGeometry(1.8, 0.3, 6, 18), stone, 0, 0.2, 0).rotation.x = Math.PI / 2; const w = mk(g, new THREE.CircleGeometry(1.7, 20), new THREE.MeshBasicMaterial({ color: 0x9ad8ff, transparent: true, opacity: 0.85 }), 0, 0.3, 0); w.rotation.x = -Math.PI / 2; w.castShadow = false; flame(g, 0, 0.9, 0, 0x8ac8ff, 3, 18); },
    bones(g) {                                                      // the bones of something great, fallen: a spine sinking to the tail, ribs curving down (two broken), a horned skull, bones about
      mk(g, part("ribcage"), bone, 0, 0, 0); mk(g, part("boneBits"), bone, 0, 0, 0); mk(g, part("skull"), bone, 0, 0.36, 3.3); mk(g, part("skullHollows"), shade, 0, 0.36, 3.3).castShadow = false;
    },
    totem(g) {                                                      // a pole carved in three faces (painted brows, beaks and jaws, white eyes), a bird on top with its wings spread
      mk(g, part("totemPole"), wood, 0, 0, 0); mk(g, part("totemStones"), stone, 0, 0, 0); mk(g, part("totemPaint"), roof, 0, 0, 0); mk(g, part("totemEyes"), bone, 0, 0, 0); mk(g, part("totemWings"), paint, 0, 0, 0);
    },
    tomb(g) {                                                       // headstones of three kinds (rounded, pointed, a cross), sunk a little and leaning, a mound of earth before each
      const q = own(g), n = 4 + Math.floor(r() * 4), kinds = ["tombRound", "tombPoint", "tombCross"];
      for (let k = 0; k < n; k++) {
        const h = 0.9 + r() * 0.5, x = (k % 3 - 1) * 1.5 + (r() - 0.5) * 0.4, z = Math.floor(k / 3) * 1.8 - 1, kind = kinds[Math.floor(q() * 3)];
        const t = mk(g, part(kind), stone, x, -0.05, z); t.scale.set(1, h * 0.85, 1); t.rotation.set((q() - 0.5) * 0.2, (q() - 0.5) * 0.3, (r() - 0.5) * 0.3);
        if (kind !== "tombCross") { const m = mk(g, part("tombMark"), shade, x, -0.05, z); m.scale.copy(t.scale); m.rotation.copy(t.rotation); m.castShadow = false; }
        mk(g, part("graveMound"), soil, x, 0, z + 0.75).rotation.y = (q() - 0.5) * 0.2;
      }
    },
    obelisk(g) {                                                    // a shaft on two steps, a band below its point, a column of glowing marks on each face, a crystal floating above
      mk(g, part("obelisk"), stone, 0, 0, 0); mk(g, part("obeliskRunes"), rune, 0, 0, 0).castShadow = false; mk(g, part("obeliskCrystal"), rune, 0, 0, 0).castShadow = false;
      flame(g, 0, 7, 0, 0x6ae0ff, 1.4, 0);
    },
    tower(g) {                                                      // a round stone tower on a plinth, slit windows, a corbelled rim and a tall roof
      mk(g, new THREE.CylinderGeometry(2.05, 2.25, 0.7, 8), stone, 0, 0.35, 0); mk(g, new THREE.CylinderGeometry(1.5, 1.75, 7, 8), stone, 0, 4.2, 0);
      mk(g, new THREE.CylinderGeometry(1.8, 1.55, 0.45, 8), stone, 0, 7.85, 0);
      for (let k = 0; k < 4; k++) { const a = k * Math.PI / 2 + 0.4, y = 2.6 + (k % 2) * 2.2; mk(g, new THREE.BoxGeometry(0.22, 0.85, 0.1), glass, Math.sin(a) * 1.62, y, Math.cos(a) * 1.62).rotation.y = a; }
      mk(g, new THREE.ConeGeometry(2.15, 3.2, 8), roof, 0, 9.65, 0); mk(g, new THREE.ConeGeometry(0.12, 0.8, 4), dark, 0, 11.6, 0);
      mk(g, new THREE.BoxGeometry(0.9, 1.6, 0.12), wood, 0, 1.5, 1.72);
    },
    sign(g) {                                                       // a squared post, pointed, stones at its foot, boards cut to arrows pointing three ways with letters scored on them
      mk(g, part("signPost"), wood, 0, 0, 0); mk(g, part("signLetters"), shade, 0, 0, 0).castShadow = false; mk(g, part("signStones"), stone, 0, 0, 0);
    },
  };
  const every = 46 / (biome.dense || 1), n = clamp(Math.round(len / every), 3, 26);
  for (let k = 0; k < n; k++) {
    const kind = kinds[Math.floor(r() * kinds.length)], small = kind === "lamp" || kind === "lantern" || kind === "sign" || kind === "brazier";
    for (let tries = 0; tries < 6; tries++) {
      const p = at((k + 0.2 + r() * 0.6) / n * len), side = r() < 0.5 ? 1 : -1, off = small ? 3.2 + r() * 2 : 8 + r() * 13;
      const x = p.x - p.dz * side * off, z = p.z + p.dx * side * off;
      if (T.pathDist(x, z) < (small ? 2.6 : 6.5) || T.info(x, z).b.water > 0.25) continue;
      const g = new THREE.Group(); g.position.set(x, T.height(x, z) - 0.05, z); g.rotation.y = Math.atan2(p.x - x, p.z - z) + (r() - 0.5) * 0.6;
      make[kind](g); group.add(g); break;
    }
  }
  group.updateMatrixWorld(true);
  for (const l of lights) { const [g, x, y, z] = l.at; l.p = new THREE.Vector3(x, y, z).applyMatrix4(g.matrixWorld); delete l.at; }
  return { group, flames, lights };
}
// The things the world database places near the way: ore, herbs, fires, crates, each a few plain shapes.
// list: [{ x, z, kind, color }]. One instanced mesh per shape, so a hundred of them cost a handful of draws.
export function things(T, list, seed) {
  const group = new THREE.Group(), flames = [], lights = [], r = rng((seed ^ 0x51ed) >>> 0 || 7), gt = glowTex();
  const geos = { box: new THREE.BoxGeometry(1, 1, 1), cyl: new THREE.CylinderGeometry(0.5, 0.5, 1, 8), cone: new THREE.ConeGeometry(0.5, 1, 6), rock: new THREE.DodecahedronGeometry(0.5, 0), ball: new THREE.SphereGeometry(0.5, 8, 6) };
  const bins = {}, d = new THREE.Object3D();
  let ox = 0, oy = 0, oz = 0, turn = 0;
  // a shape of the thing being built: where it is from the thing's own middle, its size, how it is turned
  const put = (geo, color, x, y, z, sx, sy, sz, ry = 0, rx = 0, rz = 0) => {
    const c = Math.cos(turn), s = Math.sin(turn);
    d.position.set(ox + x * c + z * s, oy + y, oz - x * s + z * c); d.rotation.set(rx, ry + turn, rz); d.scale.set(sx, sy, sz); d.updateMatrix();
    const b = bins[geo] || (bins[geo] = { m: [], c: [] }); b.m.push(d.matrix.clone()); b.c.push(color);
  };
  const glow = (y, color, size, power) => {
    const f = new THREE.Sprite(new THREE.SpriteMaterial({ map: gt, color, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false }));
    f.position.set(ox, oy + y, oz); f.scale.setScalar(size); f.userData.ph = r() * 6; group.add(f); flames.push(f);
    if (power) lights.push({ p: new THREE.Vector3(ox, oy + y, oz), color, power });
  };
  const WOOD = 0x8a6238, DARK = 0x4a3520, STONE = 0x7d7468, LEAF = 0x4a8a3a;
  const make = {
    ore(t) { put("rock", STONE, 0, 0.3, 0, 1.4, 1.0, 1.2, r() * 3); put("rock", STONE, 0.55, 0.18, 0.3, 0.8, 0.6, 0.7, r() * 3);
      for (let k = 0; k < 4; k++) { const a = r() * 6.28; put("rock", t.color, Math.cos(a) * 0.42, 0.42 + r() * 0.3, Math.sin(a) * 0.38, 0.26, 0.26, 0.26, r() * 3, r() * 3); }
      glow(0.7, t.color, 1.1, 0); },
    herb(t) { for (let k = 0; k < 5; k++) { const a = k / 5 * 6.28 + r(); put("cone", LEAF, Math.cos(a) * 0.14, 0.3, Math.sin(a) * 0.14, 0.16, 0.6, 0.16, 0, Math.sin(a) * 0.5, -Math.cos(a) * 0.5); }
      for (let k = 0; k < 3; k++) { const a = k / 3 * 6.28 + r(); put("ball", t.color, Math.cos(a) * 0.16, 0.56 + r() * 0.12, Math.sin(a) * 0.16, 0.17, 0.17, 0.17); }
      glow(0.6, t.color, 0.8, 0); },
    fire() { for (let k = 0; k < 6; k++) { const a = k / 6 * 6.28; put("rock", STONE, Math.cos(a) * 0.62, 0.1, Math.sin(a) * 0.62, 0.32, 0.26, 0.32, r() * 3); }
      for (let k = 0; k < 3; k++) put("cyl", DARK, 0, 0.16, 0, 0.14, 0.95, 0.14, k * 2.1, Math.PI / 2);
      glow(0.6, 0xff9a40, 1.6, 16); },
    brazier() { put("cyl", 0x2b2b2b, 0, 0.5, 0, 0.3, 1, 0.3); put("cyl", 0x2b2b2b, 0, 1.1, 0, 0.9, 0.3, 0.9); glow(1.6, 0xff7a2a, 1.6, 14); },
    crate() { const s = 0.7 + r() * 0.3; put("box", WOOD, 0, s / 2, 0, s, s, s); put("box", DARK, 0, s / 2, 0, s * 1.03, s * 0.14, s * 1.03); if (r() < 0.5) put("box", WOOD, s * 0.95, s * 0.3, 0.2, s * 0.6, s * 0.6, s * 0.6, 0.5); },
    chest() { put("box", DARK, 0, 0.25, 0, 0.95, 0.5, 0.62); put("box", WOOD, 0, 0.58, 0, 1.0, 0.2, 0.66); put("box", 0xffd24a, 0, 0.44, 0.33, 0.16, 0.2, 0.06); glow(0.7, 0xffd24a, 1.1, 0); },
    barrel() { put("cyl", WOOD, 0, 0.45, 0, 0.62, 0.9, 0.62); for (const y of [0.22, 0.68]) put("cyl", 0x2b2b2b, 0, y, 0, 0.66, 0.06, 0.66); },
    mushroom(t) { for (let k = 0; k < 3; k++) { const a = k * 2.1 + r(), q = 0.25 * k, h = 0.5 - k * 0.12; put("cyl", 0xe8e0d0, Math.cos(a) * q, h / 2, Math.sin(a) * q, 0.1, h, 0.1); put("cone", t.color, Math.cos(a) * q, h + 0.08, Math.sin(a) * q, 0.5 - k * 0.1, 0.24, 0.5 - k * 0.1); } },
    mailbox() { put("cyl", DARK, 0, 0.55, 0, 0.1, 1.1, 0.1); put("box", 0x3a5a9a, 0, 1.2, 0, 0.34, 0.3, 0.5); },
  };
  for (const t of list) { if (!make[t.kind]) continue; ox = t.x; oz = t.z; oy = T.height(t.x, t.z) - 0.04; turn = r() * 6.28; make[t.kind](t); }
  const col = new THREE.Color();
  for (const [geo, b] of Object.entries(bins)) {
    const mesh = new THREE.InstancedMesh(geos[geo], new THREE.MeshStandardMaterial({ roughness: 0.9, flatShading: true }), b.m.length);
    b.m.forEach((m, k) => { mesh.setMatrixAt(k, m); mesh.setColorAt(k, col.set(b.c[k])); });
    mesh.castShadow = true; mesh.receiveShadow = true; group.add(mesh);
  }
  for (const [geo, g] of Object.entries(geos)) if (!bins[geo]) g.dispose();
  return { group, flames, lights };
}
export function mergeGeos(list) {
  const geos = list.map(g => g.index ? g.toNonIndexed() : g);
  const total = geos.reduce((n, g) => n + g.attributes.position.count, 0);
  const withUv = geos.every(g => g.attributes.uv), uvs = withUv ? new Float32Array(total * 2) : null;
  const pos = new Float32Array(total * 3), nor = new Float32Array(total * 3); let o = 0;
  for (const g of geos) { pos.set(g.attributes.position.array, o * 3); nor.set(g.attributes.normal.array, o * 3); if (uvs) uvs.set(g.attributes.uv.array, o * 2); o += g.attributes.position.count; }
  const out = new THREE.BufferGeometry(); out.setAttribute("position", new THREE.BufferAttribute(pos, 3)); out.setAttribute("normal", new THREE.BufferAttribute(nor, 3));
  if (uvs) out.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
  return out;
}

// Grass in square patches around the camera, made as the camera moves; it sways in the wind.
export function grass(T, time) {
  const CH = 12, RAD = 4, group = new THREE.Group(), chunks = new Map();
  const mat = new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide });
  mat.onBeforeCompile = sh => {
    sh.uniforms.uTime = time;
    sh.vertexShader = "uniform float uTime;\nattribute float aTip;\n" + sh.vertexShader.replace("#include <begin_vertex>",
      "#include <begin_vertex>\nvec4 wp = modelMatrix * vec4(transformed, 1.0);\ntransformed.x += sin(uTime * 1.7 + wp.x * 0.35 + wp.z * 0.2) * 0.18 * aTip;\ntransformed.z += cos(uTime * 1.3 + wp.z * 0.3) * 0.1 * aTip;");
  };
  const make = (ci, cj) => {
    const r = rng(T.seed ^ (ci * 73856093) ^ (cj * 19349663)), N = 420;
    const pos = [], col = [], tip = [], c = new THREE.Color();
    for (let k = 0; k < N; k++) {
      const x = (ci + r()) * CH, z = (cj + r()) * CH, { rgb, b } = T.info(x, z);
      if (b.water > 0.2 || b.snow > 0.5 || r() < b.dry * 0.7) continue;
      const y = T.height(x, z), h = 0.18 + r() * 0.34, w = 0.035 + r() * 0.03, a = r() * Math.PI;
      const dx = Math.cos(a) * w, dz = Math.sin(a) * w, lean = (r() - 0.5) * 0.15;
      pos.push(x - dx, y, z - dz, x + dx, y, z + dz, x + lean, y + h, z + lean * 0.5);
      if (rgb) c.setRGB(rgb[0], rgb[1], rgb[2]).convertSRGBToLinear(); else c.setRGB(0.3, 0.46, 0.2);
      c.multiplyScalar(0.75 + r() * 0.35);
      const flower = r() < 0.025 ? new THREE.Color([0xffe066, 0xffffff, 0xc58cff, 0xff8a8a][Math.floor(r() * 4)]) : null;
      const base = c.clone().multiplyScalar(0.55), top = flower || c.clone().lerp(new THREE.Color(0xd8e8a0), 0.15);
      col.push(base.r, base.g, base.b, base.r, base.g, base.b, top.r, top.g, top.b); tip.push(0, 0, 1);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("color", new THREE.Float32BufferAttribute(col, 3)); g.setAttribute("aTip", new THREE.Float32BufferAttribute(tip, 1));
    g.computeVertexNormals();
    const mesh = new THREE.Mesh(g, mat); mesh.receiveShadow = true; group.add(mesh); return mesh;
  };
  return {
    group,
    update(cx, cz) {
      const ci = Math.floor(cx / CH), cj = Math.floor(cz / CH), want = new Set();
      let made = 0;
      for (let dj = -RAD; dj <= RAD; dj++) for (let di = -RAD; di <= RAD; di++) {
        if (di * di + dj * dj > RAD * RAD + 1) continue;
        const key = (ci + di) + "," + (cj + dj); want.add(key);
        if (!chunks.has(key) && made < 4) { chunks.set(key, make(ci + di, cj + dj)); made++; }
      }
      for (const [key, mesh] of chunks) if (!want.has(key)) { group.remove(mesh); mesh.geometry.dispose(); chunks.delete(key); }
    },
    dispose() { for (const m of chunks.values()) m.geometry.dispose(); mat.dispose(); },
  };
}

// ---------------------------------------------------------------- the dungeon: a walled, roofed tunnel
// segs: [{a:{x,z}, b:{x,z}, l, s}], rooms: [{x, z, dx, dz}] where a boss waits; theme: how this instance
// looks (see themes.js). The middle of a long stretch may open into a hall, a cavern or a bridge over a
// pit, and boss halls come in three kinds, so two runs do not look alike.
// Returns { group, lights: [{p, color, power}], inside, roofAt, W, H, inRoom }.
// theme: one look, or a look for each part of a long run, the parts cut at the distances in cuts
// (moved to a plain stretch of tunnel, clear of boss halls, with a doorway where the next part begins)
export function tunnel(segs, rooms, seed, theme, cuts = []) {
  const looks = [].concat(theme);
  const W = 9, H = 6.2, r = rng(seed), group = new THREE.Group();
  const pts = [segs[0].a, ...segs.map(s => s.b)];
  // left and right edges with mitred corners, so the walls meet
  const L = [], R = [];
  for (let k = 0; k < pts.length; k++) {
    const d1 = k > 0 ? norm(pts[k].x - pts[k - 1].x, pts[k].z - pts[k - 1].z) : null, d2 = k < pts.length - 1 ? norm(pts[k + 1].x - pts[k].x, pts[k + 1].z - pts[k].z) : null;
    const n1 = d1 && [-d1[1], d1[0]], n2 = d2 && [-d2[1], d2[0]];
    let m = n1 && n2 ? norm(n1[0] + n2[0], n1[1] + n2[1]) : (n1 || n2), len = W / 2;
    if (n1 && n2) len = W / 2 / Math.max(0.5, m[0] * n1[0] + m[1] * n1[1]);
    L.push([pts[k].x + m[0] * len, pts[k].z + m[1] * len]); R.push([pts[k].x - m[0] * len, pts[k].z - m[1] * len]);
  }
  const inRoom = (x, z, pad = 0) => rooms.some(c => Math.hypot(x - c.x, z - c.z) < 13 + pad);
  // what the middle of each stretch is: null (plain tunnel) or { kind, f0, f1, hw: half width, hh: height }
  const SEC = { hall: [8.5, 9.5], cavern: [10.5, 13], bridge: [12, 14] };
  let lastKind = null;
  const secs = segs.map((g, k) => {
    const near = rooms.some(c => segDist(c.x, c.z, [g.a.x, g.a.z], [g.b.x, g.b.z]) < 24);
    const v = r(); let kind = v < 0.28 ? "hall" : v < 0.56 ? "cavern" : v < 0.8 ? "bridge" : null;
    if (k === 0 || near || g.l < 21 || kind === lastKind) kind = null;
    if (kind) lastKind = kind;
    return kind ? { kind, f0: 5 / g.l, f1: 1 - 5 / g.l, hw: SEC[kind][0], hh: SEC[kind][1] } : null;
  });
  const total = segs.reduce((a, g) => a + g.l, 0), lights = [], flames = [];
  // where each part begins: a piece edge of a plain stretch, 21 yards or more from a boss hall
  const okAt = s => { const p = along(s); return !p.sec && !inRoom(p.x, p.z, 8); };
  const snap = s => { const g = segs.find(x => s >= x.s && s < x.s + x.l) || segs[segs.length - 1], sec = secs[segs.indexOf(g)], cs = sec ? [0, sec.f0, sec.f1, 1] : [0, 1];
    let best = g.s; for (let c = 0; c < cs.length - 1; c++) { const n = Math.max(1, Math.ceil(g.l * (cs[c + 1] - cs[c]) / 3)); for (let p = 0; p <= n; p++) { const v = g.s + g.l * lerp(cs[c], cs[c + 1], p / n); if (Math.abs(v - s) < Math.abs(best - s)) best = v; } }
    return best; };
  const starts = [0];
  for (const want of cuts.slice(0, looks.length - 1)) {
    let got = null;
    for (let d = 0; d < 90 && got == null; d++) for (const v of [want + d, want - d]) { const sv = snap(v); if (sv > starts[starts.length - 1] + 30 && sv < total - 25 && okAt(sv)) { got = sv; break; } }
    if (got != null) starts.push(got);
  }
  const acts = starts.map((s0, i) => ({ s0, s1: i + 1 < starts.length ? starts[i + 1] : Infinity, look: looks[i] }));
  const sOf = c => c.s != null ? c.s : segs.reduce((b, g) => { const dx = g.b.x - g.a.x, dz = g.b.z - g.a.z, f = clamp(((c.x - g.a.x) * dx + (c.z - g.a.z) * dz) / (g.l * g.l), 0, 1), d = Math.hypot(c.x - g.a.x - dx * f, c.z - g.a.z - dz * f); return d < b.d ? { d, s: g.s + g.l * f } : b; }, { d: Infinity, s: 0 }).s;
  acts.forEach((a, i) => part(a.look, a.s0, a.s1, i, i ? rng(seed + i * 7919) : r));
  group.userData.flames = flames;

  function part(theme, s0, s1, ai, r) {
  const inR = s => s >= s0 && s < s1, tseed = seed + ai * 7919, SKY = !!theme.sky;
  const floorB = builder(), ceilB = builder(), wallB = builder(), capB = builder(), rockB = builder(), gutterB = builder(), stripeB = builder(), carpetB = builder(), trimB = builder(), GUT = theme.gutter ? 1.25 : 0;
  const posts = [], beams = [], torches = [], props = [], flags = [], columns = [], spikes = [], rails = [], railPosts = [], glowAt = [], puddles = [], cogs = [];
  let run = 0;
  // under the sky the walls are ruins: so thick, broken off along the top at heights that run on from one piece to
  // the next (no steps, no paper-thin edges), each piece closed at its ends
  const wn = noise(tseed + 17), TH = 0.75, ruinH = (side, s) => Math.max(0.5, 0.9 + wn(s * 0.09, side * 40) * 5.2 + (wn(s * 1.1, side * 40 + 9, 1) - 0.5) * 1.1);
  // e0 → e1 along the wall's face, n: the way out of it (away from the walk), s0w → s1w: how far along, for its heights
  const ruin = (e0, e1, n, s0w, s1w, side) => {
    const m = Math.max(1, Math.round(Math.hypot(e1[0] - e0[0], e1[1] - e0[1]) / 0.75)), P = [], Q = [], Hs = [];
    for (let j = 0; j <= m; j++) { const f = j / m, e = [lerp(e0[0], e1[0], f), lerp(e0[1], e1[1], f)]; P.push(e); Q.push([e[0] + n[0] * TH, e[1] + n[1] * TH]); Hs.push(ruinH(side, lerp(s0w, s1w, f))); }
    for (let j = 0; j < m; j++) {
      const a = P[j], b = P[j + 1], A = Q[j], B = Q[j + 1], ha = Hs[j], hb = Hs[j + 1], ua = lerp(s0w, s1w, j / m) / 3, ub = lerp(s0w, s1w, (j + 1) / m) / 3;
      wallB.quad([a[0], 0, a[1]], [b[0], 0, b[1]], [b[0], hb, b[1]], [a[0], ha, a[1]], [ua, 0, ub, 0, ub, hb / 3, ua, ha / 3]);
      wallB.quad([B[0], -0.6, B[1]], [A[0], -0.6, A[1]], [A[0], ha, A[1]], [B[0], hb, B[1]], [ub, -0.2, ua, -0.2, ua, ha / 3, ub, hb / 3]);
      capB.quad([a[0], ha, a[1]], [b[0], hb, b[1]], [B[0], hb, B[1]], [A[0], ha, A[1]], [ua, 0, ub, 0, ub, TH / 3, ua, TH / 3]);
    }
    for (const [j, e, E] of [[0, P[0], Q[0]], [m, P[m], Q[m]]]) wallB.quad([e[0], 0, e[1]], [E[0], -0.6, E[1]], [E[0], Hs[j], E[1]], [e[0], Hs[j], e[1]], [0, 0, TH / 3, 0, TH / 3, Hs[j] / 3, 0, Hs[j] / 3]);
  };
  for (let k = 0; k < pts.length - 1; k++) {
    const l = segs[k].l, sec = secs[k];
    const at = (E, f) => [lerp(E[k][0], E[k + 1][0], f), lerp(E[k][1], E[k + 1][1], f)];
    const cuts = sec ? [0, sec.f0, sec.f1, 1] : [0, 1];
    for (let c = 0; c < cuts.length - 1; c++) {
      const open = sec && c === 1, n = Math.max(1, Math.ceil(l * (cuts[c + 1] - cuts[c]) / 3));
      for (let p = 0; p < n; p++) {
        const f0 = lerp(cuts[c], cuts[c + 1], p / n), f1 = lerp(cuts[c], cuts[c + 1], (p + 1) / n);
        const l0 = at(L, f0), l1 = at(L, f1), r0 = at(R, f0), r1 = at(R, f1), u0 = (run + l * f0) / 3, u1 = (run + l * f1) / 3;
        if (!inR(run + l * (f0 + f1) / 2)) continue;
        if (!(open && sec.kind === "bridge")) floorB.quad([l0[0], 0, l0[1]], [l1[0], 0, l1[1]], [r1[0], 0, r1[1]], [r0[0], 0, r0[1]], [0, u0, 0, u1, W / 3, u1, W / 3, u0]);
        if (theme.carpet && !inRoom((l0[0] + r1[0]) / 2, (l0[1] + r1[1]) / 2, 1)) for (const [k0, k1, B] of [[-1.15, 1.15, carpetB], [-1.3, -1.15, trimB], [1.15, 1.3, trimB]]) {   // a carpet down the middle, edged
          const e = (E0, E1, k) => [lerp(E0[0], E1[0], 0.5 + k / W), lerp(E0[1], E1[1], 0.5 + k / W)], a0 = e(l0, r0, k0), a1 = e(l1, r1, k0), b0 = e(l0, r0, k1), b1 = e(l1, r1, k1);
          B.quad([a0[0], 0.025, a0[1]], [a1[0], 0.025, a1[1]], [b1[0], 0.025, b1[1]], [b0[0], 0.025, b0[1]], [0, 0, 1, 0, 1, 1, 0, 1]);
        }
        if (open || inRoom((l0[0] + r1[0]) / 2, (l0[1] + r1[1]) / 2, 1)) continue;      // left out where it opens up
        const wl = H, wr = H;
        if (GUT) for (const [e0, e1, o0, o1] of [[l0, l1, r0, r1], [r1, r0, l1, l0]]) {     // a gutter by each wall, its kerb towards the walk
          const k = GUT / W, i0 = [lerp(e0[0], o0[0], k), lerp(e0[1], o0[1], k)], i1 = [lerp(e1[0], o1[0], k), lerp(e1[1], o1[1], k)];
          gutterB.quad([e0[0], 0.03, e0[1]], [e1[0], 0.03, e1[1]], [i1[0], 0.03, i1[1]], [i0[0], 0.03, i0[1]], [0, 0, 1, 0, 1, 1, 0, 1]);
          wallB.quad([i0[0], 0, i0[1]], [i1[0], 0, i1[1]], [i1[0], 0.2, i1[1]], [i0[0], 0.2, i0[1]], [u0, 0, u1, 0, u1, 0.07, u0, 0.07]);
        }
        if (!SKY) ceilB.quad([l0[0], H, l0[1]], [r0[0], H, r0[1]], [r1[0], H, r1[1]], [l1[0], H, l1[1]], [0, u0, W / 3, u0, W / 3, u1, 0, u1]);
        if (SKY) { const n = norm(l0[0] - r0[0], l0[1] - r0[1]); ruin(l0, l1, n, run + l * f0, run + l * f1, 1); ruin(r1, r0, [-n[0], -n[1]], run + l * f1, run + l * f0, -1); }
        else {
          wallB.quad([l0[0], 0, l0[1]], [l1[0], 0, l1[1]], [l1[0], wl, l1[1]], [l0[0], wl, l0[1]], [u0, 0, u1, 0, u1, wl / 3, u0, wl / 3]);
          wallB.quad([r1[0], 0, r1[1]], [r0[0], 0, r0[1]], [r0[0], wr, r0[1]], [r1[0], wr, r1[1]], [u1, 0, u0, 0, u0, wr / 3, u1, wr / 3]);
        }
        if (theme.stripes) {                                       // a band of warning stripes at the foot of each wall, just off it
          const k = 0.03 / W, il0 = [lerp(l0[0], r0[0], k), lerp(l0[1], r0[1], k)], il1 = [lerp(l1[0], r1[0], k), lerp(l1[1], r1[1], k)], ir0 = [lerp(r0[0], l0[0], k), lerp(r0[1], l0[1], k)], ir1 = [lerp(r1[0], l1[0], k), lerp(r1[1], l1[1], k)];
          stripeB.quad([il0[0], 0.05, il0[1]], [il1[0], 0.05, il1[1]], [il1[0], 0.5, il1[1]], [il0[0], 0.5, il0[1]], [u0 * 2, 0, u1 * 2, 0, u1 * 2, 1, u0 * 2, 1]);
          stripeB.quad([ir1[0], 0.05, ir1[1]], [ir0[0], 0.05, ir0[1]], [ir0[0], 0.5, ir0[1]], [ir1[0], 0.5, ir1[1]], [u1 * 2, 0, u0 * 2, 0, u0 * 2, 1, u1 * 2, 1]);
        }
      }
    }
    if (sec && inR(run + l * (sec.f0 + sec.f1) / 2)) {            // the wider room around the middle
      const g = segs[k], d = norm(g.b.x - g.a.x, g.b.z - g.a.z), nL = [-d[1], d[0]], out = sec.hw - W / 2, B = sec.kind === "hall" || theme.metal ? wallB : rockB, hh = SKY ? 4.6 : sec.hh;
      const l0 = at(L, sec.f0), l1 = at(L, sec.f1), r0 = at(R, sec.f0), r1 = at(R, sec.f1);
      const L0 = [l0[0] + nL[0] * out, l0[1] + nL[1] * out], L1 = [l1[0] + nL[0] * out, l1[1] + nL[1] * out], R0 = [r0[0] - nL[0] * out, r0[1] - nL[1] * out], R1 = [r1[0] - nL[0] * out, r1[1] - nL[1] * out];
      const len = l * (sec.f1 - sec.f0), deep = sec.kind === "bridge" ? -9 : 0;
      const flat = (a, b, y0, y1) => B.quad([a[0], y0, a[1]], [b[0], y0, b[1]], [b[0], y1, b[1]], [a[0], y1, a[1]], [0, y0 / 3, Math.hypot(b[0] - a[0], b[1] - a[1]) / 3, y0 / 3, Math.hypot(b[0] - a[0], b[1] - a[1]) / 3, y1 / 3, 0, y1 / 3]);
      // under the sky (and not over a pit) the walls are ruins, thick and broken, like the tunnel's
      const so = 1000 + k * 97, wall = (a, b, y0, y1, n) => SKY && !deep && n ? ruin(a, b, n, so + a[0] * 0.37 + a[1] * 0.61, so + b[0] * 0.37 + b[1] * 0.61, 2) : flat(a, b, y0, y1);
      const nR = [-nL[0], -nL[1]], back = [-d[0], -d[1]];
      wall(L0, L1, deep, hh, nL); wall(R1, R0, deep, hh, nR);                 // the long sides
      wall(l0, L0, deep, hh, back); wall(R0, r0, deep, hh, back); wall(L1, l1, deep, hh, d); wall(r1, R1, deep, hh, d);   // the shoulders beside each doorway
      if (!SKY) { wall(r0, l0, H, hh); wall(l1, r1, H, hh); }          // above the doorways
      if (deep) { wall(r0, l0, deep, 0); wall(l1, r1, deep, 0); }
      if (sec.kind === "hall" && !SKY) ceilB.quad([L0[0], hh, L0[1]], [R0[0], hh, R0[1]], [R1[0], hh, R1[1]], [L1[0], hh, L1[1]], [0, 0, sec.hw * 2 / 3, 0, sec.hw * 2 / 3, len / 3, 0, len / 3]);
      const mid = f => { const a = at(L, f), b = at(R, f); return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; }, ang = Math.atan2(d[0], d[1]);
      const m0 = mid(sec.f0), m1 = mid(sec.f1);
      if (sec.kind === "bridge") {                                 // a walkway across, the pit far below
        const hw = 3, e = s => [[m0[0] + nL[0] * hw * s, m0[1] + nL[1] * hw * s], [m1[0] + nL[0] * hw * s, m1[1] + nL[1] * hw * s]];
        const [a0, a1] = e(1), [b0, b1] = e(-1);
        floorB.quad([a0[0], 0, a0[1]], [a1[0], 0, a1[1]], [b1[0], 0, b1[1]], [b0[0], 0, b0[1]], [0, 0, 0, len / 3, 2, len / 3, 2, 0]);
        wallB.quad([a1[0], -0.6, a1[1]], [a0[0], -0.6, a0[1]], [a0[0], 0, a0[1]], [a1[0], 0, a1[1]], [0, 0, len / 3, 0, len / 3, 0.2, 0, 0.2]);
        wallB.quad([b0[0], -0.6, b0[1]], [b1[0], -0.6, b1[1]], [b1[0], 0, b1[1]], [b0[0], 0, b0[1]], [0, 0, len / 3, 0, len / 3, 0.2, 0, 0.2]);
        for (const s of [1, -1]) { rails.push([(m0[0] + m1[0]) / 2 + nL[0] * (hw - 0.15) * s, (m0[1] + m1[1]) / 2 + nL[1] * (hw - 0.15) * s, ang, len]);
          for (let q = 0; q <= len; q += 2.6) railPosts.push([m0[0] + d[0] * q + nL[0] * (hw - 0.15) * s, m0[1] + d[1] * q + nL[1] * (hw - 0.15) * s, ang]); }
        const pit = new THREE.Mesh(new THREE.PlaneGeometry(sec.hw * 2, len), theme.molten ? new THREE.MeshBasicMaterial({ color: theme.molten }) : new THREE.MeshStandardMaterial({ color: theme.water || theme.fog, emissive: theme.glow, emissiveIntensity: 0.22, roughness: 0.2, metalness: 0.4 }));
        pit.rotation.set(-Math.PI / 2, 0, -ang); pit.position.set((m0[0] + m1[0]) / 2, -8.9, (m0[1] + m1[1]) / 2); group.add(pit);
        for (const f of [0.25, 0.75]) { const c = [lerp(m0[0], m1[0], f), lerp(m0[1], m1[1], f)]; glowAt.push([c[0], -5, c[1], 9, 14]); }
      } else {
        floorB.quad([L0[0], -0.02, L0[1]], [L1[0], -0.02, L1[1]], [R1[0], -0.02, R1[1]], [R0[0], -0.02, R0[1]], [0, 0, 0, len / 3, sec.hw * 2 / 3, len / 3, sec.hw * 2 / 3, 0]);
        if (sec.kind === "hall") {
          for (let q = 2.5; q < len - 1; q += 5) for (const s of [1, -1]) columns.push([m0[0] + d[0] * q + nL[0] * 6 * s, m0[1] + d[1] * q + nL[1] * 6 * s, ang, hh]);
          for (let q = 5; q < len - 2; q += 10) { const c = [m0[0] + d[0] * q, m0[1] + d[1] * q]; glowAt.push([c[0], hh - 2.2, c[1], 2.6, 20]); if (theme.banner) for (const s of [1, -1]) flags.push([c[0] + nL[0] * (sec.hw - 0.15) * s, c[1] + nL[1] * (sec.hw - 0.15) * s, ang + Math.PI / 2, 2]); }
        } else {
          if (!theme.metal && !SKY) for (let q = 0; q < len * 1.6; q++) { const along0 = r() * len, side = (3.4 + r() * (sec.hw - 4.2)) * (r() < 0.5 ? 1 : -1); spikes.push([m0[0] + d[0] * along0 + nL[0] * side, m0[1] + d[1] * along0 + nL[1] * side, r() * 6, 0.6 + r() * r() * 2.6]); }
          if (theme.camp) for (let q = 4; q < len - 2; q += 7) { const side = (6.6 + r() * 1.4) * (q % 14 < 7 ? 1 : -1), c = [m0[0] + d[0] * q + nL[0] * side, m0[1] + d[1] * q + nL[1] * side]; props.push([c[0], c[1], "hut", r() * 6, 0.9 + r() * 0.3]);   // the quilboar's huts, a fire before each
            const f = [m0[0] + d[0] * q + nL[0] * side * 0.62, m0[1] + d[1] * q + nL[1] * side * 0.62]; glowAt.push([f[0], 0.6, f[1], 1.8, 14]); }
          else for (let q = 3; q < len; q += 6) { const side = (4.5 + r() * 4) * (r() < 0.5 ? 1 : -1); const c = [m0[0] + d[0] * q + nL[0] * side, m0[1] + d[1] * q + nL[1] * side]; if (SKY) { props.push([c[0], c[1], theme.props[q % theme.props.length], r() * 6, 1 + r() * 0.6]); continue; } props.push([c[0], c[1], theme.metal ? "vat" : "crystal", r() * 6, theme.metal ? 1.3 + r() * 0.5 : 1.6 + r() * 1.4]); glowAt.push([c[0], 1.6, c[1], 2.4, 12]); }
        }
      }
    }
    run += l;
  }
  const tint = hex => new THREE.Color(hex).multiplyScalar(2);       // over the dark stone textures
  const MT = theme.metal;
  const stone = MT ? grateTex(tseed) : flagTex(tseed), brick = MT ? plateTex(tseed, 66) : theme.rock ? flagTex(tseed + 5) : brickTex(tseed, 62), ceil = MT ? plateTex(tseed + 3, 46) : theme.rock ? flagTex(tseed + 9) : brickTex(tseed + 3, 38);
  const relief = (t, k = 1) => ({ normalMap: normalOf(t), normalScale: new THREE.Vector2(k, k) });
  const floor = new THREE.Mesh(floorB.geo(), new THREE.MeshStandardMaterial({ map: stone, color: tint(theme.floor), roughness: MT ? 0.6 : 0.95, metalness: MT ? 0.45 : 0, ...relief(stone) })); floor.receiveShadow = true;
  const walls = new THREE.Mesh(wallB.geo(), new THREE.MeshStandardMaterial({ map: brick, color: tint(theme.wall), roughness: MT ? 0.55 : 0.95, metalness: MT ? 0.4 : 0, side: THREE.DoubleSide, ...relief(brick) })); walls.receiveShadow = true; walls.castShadow = SKY;
  if (SKY) { const capT = flagTex(tseed + 13), caps = new THREE.Mesh(capB.geo(), new THREE.MeshStandardMaterial({ map: capT, color: tint(theme.wall).multiplyScalar(0.85), roughness: 1, side: THREE.DoubleSide, ...relief(capT) })); caps.receiveShadow = caps.castShadow = true; group.add(caps); }
  const rockT = flagTex(tseed + 5), rocks = new THREE.Mesh(rockB.geo(), new THREE.MeshStandardMaterial({ map: rockT, color: tint(theme.wall).multiplyScalar(0.8), roughness: 1, side: THREE.DoubleSide, ...relief(rockT) }));
  const roof = new THREE.Mesh(ceilB.geo(), new THREE.MeshStandardMaterial({ map: ceil, color: tint(theme.roof), roughness: 1, side: THREE.DoubleSide, ...relief(ceil) }));
  group.add(floor, walls, rocks, roof);
  const stripes = stripeTex();
  if (theme.stripes) group.add(new THREE.Mesh(stripeB.geo(), new THREE.MeshStandardMaterial({ map: stripes, roughness: 0.7, side: THREE.DoubleSide })));
  if (theme.carpet) group.add(new THREE.Mesh(carpetB.geo(), new THREE.MeshStandardMaterial({ color: theme.carpet, roughness: 1, side: THREE.DoubleSide })),
    new THREE.Mesh(trimB.geo(), new THREE.MeshStandardMaterial({ color: theme.trim, metalness: 0.5, roughness: 0.5, side: THREE.DoubleSide })));
  if (GUT) group.add(new THREE.Mesh(gutterB.geo(), new THREE.MeshStandardMaterial({ color: theme.gutter, emissive: theme.gutter, emissiveIntensity: 0.25, roughness: 0.08, metalness: 0.55, side: THREE.DoubleSide })));
  const sea = SKY ? 90 : 20, xs = pts.map(p => p.x), zs = pts.map(p => p.z), bx = [Math.min(...xs) - sea, Math.max(...xs) + sea], bz = [Math.min(...zs) - sea, Math.max(...zs) + sea];
  const sheet = (y, m) => { const n = new THREE.Mesh(new THREE.PlaneGeometry(bx[1] - bx[0], bz[1] - bz[0]), m); n.rotation.x = -Math.PI / 2; n.position.set((bx[0] + bx[1]) / 2, y, (bz[0] + bz[1]) / 2); group.add(n); return n; };
  if (!ai && theme.water) sheet(0.17, new THREE.MeshStandardMaterial({ color: theme.water, transparent: true, opacity: 0.55, roughness: 0.06, metalness: 0.5, depthWrite: false }));
  if (!ai && theme.molten) sheet(0.04, new THREE.MeshBasicMaterial({ color: theme.molten, transparent: true, opacity: 0.16, blending: THREE.AdditiveBlending, depthWrite: false }));
  // supports, torches and things along the walls of the plain tunnel
  const vineMat = new THREE.MeshStandardMaterial({ color: theme.vines || 0x5a4a2a, roughness: 0.9, flatShading: true });
  // a vine along points: a tube with thorns sticking out of it
  const vineGeo = (pts, rad, thorns) => { const cv = new THREE.CatmullRomCurve3(pts.map(p => new THREE.Vector3(...p))), list = [new THREE.TubeGeometry(cv, pts.length * 5, rad, 6, false)], up = new THREE.Vector3(0, 1, 0);
    for (let i = 0; i < thorns; i++) { const u = (i + 0.5) / thorns, p = cv.getPointAt(u), tg = cv.getTangentAt(u), out = new THREE.Vector3(Math.cos(i * 2.4), Math.sin(i * 2.4) * 0.8, Math.sin(i * 1.7)).cross(tg).normalize();
      list.push(new THREE.ConeGeometry(rad * 0.4, rad * 2.4, 4).translate(0, rad * 1.9, 0).applyQuaternion(new THREE.Quaternion().setFromUnitVectors(up, out)).translate(p.x, p.y, p.z)); }
    return mergeGeos(list); };
  const wood = new THREE.MeshStandardMaterial({ map: woodTex(seed), roughness: 0.9 }), pillar = new THREE.MeshStandardMaterial({ map: brick, color: tint(theme.wall).multiplyScalar(1.15), roughness: 0.9, ...relief(brick) });
  const outflows = [], roots = [], panes = [], shelves = [];
  // on the inside of a bend a thing against one wall stands in the way of the next stretch: left out there
  const byWall = (x, z) => segs.every(g => segDist(x, z, [g.a.x, g.a.z], [g.b.x, g.b.z]) > W / 2 - 1.4);
  for (let s = 2; s < total - 1; s += 5) {
    if (!inR(s)) continue;
    const p = along(s); if (inRoom(p.x, p.z, 2) || p.sec) continue;
    const step = Math.round(s / 5), clear = !inRoom(p.x, p.z, 9);   // nothing stands in the way of the view into a boss hall
    const pl = [p.x - p.dz * (W / 2 - 0.35), p.z + p.dx * (W / 2 - 0.35)], pr = [p.x + p.dz * (W / 2 - 0.35), p.z - p.dx * (W / 2 - 0.35)], both = byWall(...pl) && byWall(...pr);
    if (clear && both) { posts.push([...pl, p.ang], [...pr, p.ang]); beams.push([p.x, p.z, p.ang]); }
    if (step % 2 === 0) { const side = Math.round(s / 10) % 2 ? 1 : -1, x = p.x - p.dz * side * (W / 2 - 0.45), z = p.z + p.dx * side * (W / 2 - 0.45); if (byWall(x, z)) torches.push(new THREE.Vector3(x, 3.4, z)); }
    else if (theme.glass && step % 4 === 3) { for (const side of [1, -1]) { const x = p.x - p.dz * side * (W / 2 - 0.06), z = p.z + p.dx * side * (W / 2 - 0.06); if (byWall(p.x - p.dz * side * (W / 2 - 0.5), p.z + p.dx * side * (W / 2 - 0.5))) panes.push([x, z, p.ang + Math.PI / 2]); } }
    else if (theme.banner) { const side = step % 4 === 1 ? 1 : -1, x = p.x - p.dz * side * (W / 2 - 0.5), z = p.z + p.dx * side * (W / 2 - 0.5); if (byWall(x, z)) flags.push([x, z, p.ang + Math.PI / 2, 1]); }
    if (r() < 0.62) { const side = r() < 0.5 ? 1 : -1, off = 1.2 + r() * 2.5, inset = W / 2 - 1.1 - GUT * 0.75, kind = theme.props[Math.floor(r() * theme.props.length)], a = r() * 6, sc = 0.8 + r() * 0.5, x = p.x - p.dz * side * inset + p.dx * off, z = p.z + p.dx * side * inset + p.dz * off;
      if (segs.every(g => segDist(x, z, [g.a.x, g.a.z], [g.b.x, g.b.z]) > W / 2 - 2.2 - GUT * 0.75)) props.push([x, z, kind, a, sc]); }
    if (theme.shelves && clear && !(theme.glass && step % 4 === 3)) for (const side of [1, -1]) for (const off of [-1.08, 1.08]) {   // bookshelves against both walls
      const x = p.x - p.dz * side * (W / 2 - 0.4) + p.dx * off, z = p.z + p.dx * side * (W / 2 - 0.4) + p.dz * off; if (byWall(x, z) && !along(s + off).sec) shelves.push([x, z, p.ang]); }
    if (theme.roots) for (let q = 0; q < 2; q++) { const off = r() * 5, side = (r() - 0.5) * (W - 1.6), x = p.x - p.dz * side + p.dx * off, z = p.z + p.dx * side + p.dz * off; if (!along(s + off).sec && !inRoom(x, z, 2)) roots.push([x, z, r() * 6, 0.5 + r() * 0.9]); }
    if (theme.ooze && r() < 0.38) { const side = (r() - 0.5) * (W - 3), off = r() * 4, x = p.x - p.dz * side + p.dx * off, z = p.z + p.dx * side + p.dz * off; if (!inRoom(x, z, 1)) puddles.push([x, z, r() * 6, 0.8 + r() * 1.3, 0.5 + r() * 0.6]); }
    if (theme.gears && clear && step % 3 === 1) { const side = step % 6 === 1 ? 1 : -1, x = p.x - p.dz * side * (W / 2 - 0.22), z = p.z + p.dx * side * (W / 2 - 0.22); if (byWall(p.x - p.dz * side * (W / 2 - 1.4), p.z + p.dx * side * (W / 2 - 1.4))) cogs.push([x, z, p.ang, 1.3 + r() * 0.9, side]); }
    if (GUT && step % 2 === 1) { const side = step % 4 === 1 ? -1 : 1; outflows.push([p.x - p.dz * side * (W / 2 - 0.2), p.z + p.dx * side * (W / 2 - 0.2), p.ang + (side > 0 ? 0 : Math.PI)]); }
  }
  const im = (geo, mat, list, place) => { if (!list.length) return null; const m = new THREE.InstancedMesh(geo, mat, list.length); const M = new THREE.Matrix4(), q = new THREE.Quaternion(), S = new THREE.Vector3(1, 1, 1), P = new THREE.Vector3(), up = new THREE.Vector3(0, 1, 0);
    list.forEach((it, i) => { const [x, y, z, a, sx, sy, sz] = place(it); q.setFromAxisAngle(up, a); M.compose(P.set(x, y, z), q, S.set(sx || 1, sy || 1, sz || 1)); m.setMatrixAt(i, M); }); m.castShadow = true; m.receiveShadow = true; group.add(m); return m; };
  if (theme.supports === "timber") {
    im(new THREE.BoxGeometry(0.45, H, 0.45), wood, posts, ([x, z, a]) => [x, H / 2, z, a]);
    im(new THREE.BoxGeometry(0.4, 0.45, W), wood, beams, ([x, z, a]) => [x, H - 0.45, z, a + Math.PI / 2]);
  } else if (theme.supports === "column") {
    im(new THREE.CylinderGeometry(0.42, 0.5, H, 10), pillar, posts, ([x, z, a]) => [x, H / 2, z, a]);
    im(new THREE.BoxGeometry(1.2, 0.4, 1.2), pillar, posts, ([x, z, a]) => [x, 0.2, z, a]);
  } else if (theme.supports === "gothic") {                     // pointed arches of stone springing from the floor
    const w = W / 2 - 0.35, yb = 1.2, s = 0.76, R = w + s, top = yb + Math.sqrt(R * R - s * s);
    const half = side => { const pts = [new THREE.Vector3(-w * side, 0, 0), new THREE.Vector3(-w * side, yb, 0)], a0 = Math.PI, a1 = Math.atan2(top - yb, -s);
      for (let k = 1; k <= 8; k++) { const a = lerp(a0, a1, k / 8); pts.push(new THREE.Vector3((s + Math.cos(a) * R) * side, yb + Math.sin(a) * R, 0)); }
      return new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts, false, "centripetal"), 24, 0.26, 4, false); };
    im(mergeGeos([half(1), half(-1), new THREE.BoxGeometry(0.7, 0.3, 0.7).translate(-w, 0.15, 0), new THREE.BoxGeometry(0.7, 0.3, 0.7).translate(w, 0.15, 0)]), pillar, beams, ([x, z, a]) => [x, 0, z, a]);
  } else if (theme.supports === "vine") {                        // arches of twisted thorny vine, every other one turned round
    const arch = vineGeo(Array.from({ length: 9 }, (_, k) => { const a = k / 8 * Math.PI; return [-Math.cos(a) * (W / 2 - 0.35), Math.sin(a) * (H - 0.5) + (k % 2 ? 0.25 : -0.1), (k % 3 - 1) * 0.3]; }), 0.32, 16);
    im(arch, vineMat, beams, ([x, z, a]) => [x, 0, z, a + ((Math.round(x * 3 + z * 7) & 1) ? Math.PI : 0)]);
  } else if (theme.supports === "girder") {                     // steel I-beams, a crossbeam braced at the corners, warning stripes at their feet
    const steel = new THREE.MeshStandardMaterial({ color: 0x5a646a, metalness: 0.75, roughness: 0.42 });
    const ibeam = mergeGeos([new THREE.BoxGeometry(0.12, H, 0.44), new THREE.BoxGeometry(0.5, H, 0.08).translate(0, 0, 0.2), new THREE.BoxGeometry(0.5, H, 0.08).translate(0, 0, -0.2)]);
    im(ibeam, steel, posts, ([x, z, a]) => [x, H / 2, z, a]);
    const crossW = W - 0.7, brace = new THREE.BoxGeometry(0.14, 1.9, 0.14);
    im(mergeGeos([new THREE.BoxGeometry(0.5, 0.42, crossW), brace.clone().rotateX(0.78).translate(0, -0.66, crossW / 2 - 0.66), brace.clone().rotateX(-0.78).translate(0, -0.66, -crossW / 2 + 0.66)]), steel, beams, ([x, z, a]) => [x, H - 0.21, z, a + Math.PI / 2]);
    const foot = new THREE.MeshStandardMaterial({ map: stripes, roughness: 0.7 });
    im(new THREE.BoxGeometry(0.66, 0.7, 0.66), foot, posts, ([x, z, a]) => [x, 0.35, z, a + Math.PI / 4]);
  } else if (theme.supports === "ruin") {                       // columns by the walls, most broken off, a few still whole
    const hOf = (x, z) => { const v = (hash(Math.round(x * 10) + ":" + Math.round(z * 10)) % 1000) / 1000; return v < 0.25 ? 0 : v < 0.8 ? 1.2 + v * 3 : 5.4; };
    const cols = posts.filter(([x, z]) => hOf(x, z) > 0);
    im(new THREE.CylinderGeometry(0.38, 0.46, 1, 9).translate(0, 0.5, 0), pillar, cols, ([x, z, a]) => [x, 0, z, a, 1, hOf(x, z), 1]);
    im(new THREE.BoxGeometry(1.1, 0.4, 1.1), pillar, cols, ([x, z, a]) => [x, 0.2, z, a]);
  } else if (theme.supports === "rib") {
    im(new THREE.TorusGeometry(W / 2 - 0.25, 0.3, 6, 16, Math.PI), pillar, beams, ([x, z, a]) => [x, 0, z, a, 1, (H - 0.1) / (W / 2 - 0.25), 1.3]);
  }
  if (roots.length) im(new THREE.ConeGeometry(0.07, 1, 5).rotateX(Math.PI).translate(0, -0.5, 0), vineMat, roots, ([x, z, a, l]) => [x, H, z, a, 1, l, 1]);   // roots hanging from above
  if (outflows.length) {                                          // a pipe out of the wall, a thin fall of water into the gutter below
    const iron = new THREE.MeshStandardMaterial({ color: 0x4a524a, metalness: 0.6, roughness: 0.5 });
    im(new THREE.CylinderGeometry(0.28, 0.28, 0.7, 10).rotateZ(Math.PI / 2), iron, outflows, ([x, z, a]) => [x, 1.1, z, a]);       // turned by a, its x points away from the wall
    im(new THREE.PlaneGeometry(0.3, 1.05), new THREE.MeshStandardMaterial({ color: 0x9fd0b0, emissive: theme.gutter, emissiveIntensity: 0.4, transparent: true, opacity: 0.45, side: THREE.DoubleSide, depthWrite: false }),
      outflows, ([x, z, a]) => [x + Math.cos(a) * 0.45, 0.55, z - Math.sin(a) * 0.45, a]);
  }
  if (puddles.length) {                                           // fallout pooled on the floor, glowing
    im(new THREE.CircleGeometry(1, 18).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ color: theme.ooze, transparent: true, opacity: 0.55, blending: THREE.AdditiveBlending, depthWrite: false }),
      puddles, ([x, z, a, sx, sz]) => [x, 0.035, z, a, sx, 1, sz]);
    puddles.forEach(([x, z], i) => { if (i % 3 === 0) lights.push({ p: new THREE.Vector3(x, 0.8, z), color: theme.ooze, power: 7 }); });
  }
  if (cogs.length) {                                              // great gears half in the walls, turning (replay.js turns what is in userData.spin)
    const brass = new THREE.MeshStandardMaterial({ color: 0x8a7a52, metalness: 0.8, roughness: 0.38, flatShading: true });
    const cog = mergeGeos([new THREE.CylinderGeometry(1, 1, 0.3, 24).rotateX(Math.PI / 2), new THREE.CylinderGeometry(0.28, 0.28, 0.5, 10).rotateX(Math.PI / 2),
      ...Array.from({ length: 12 }, (_, k) => new THREE.BoxGeometry(0.34, 0.36, 0.3).translate(0, 1.12, 0).rotateZ(k / 12 * Math.PI * 2)),
      ...Array.from({ length: 4 }, (_, k) => new THREE.BoxGeometry(0.16, 1.5, 0.12).translate(0, 0, 0.17).rotateZ(k / 4 * Math.PI))]);
    for (const [x, z, a, sz, side] of cogs) {
      const hold = new THREE.Group(); hold.position.set(x, 3.1, z); hold.rotation.y = a + Math.PI / 2;
      const g = new THREE.Mesh(cog, brass); g.scale.setScalar(sz); g.castShadow = true; g.userData.w = (side > 0 ? 0.35 : -0.35) / sz; hold.add(g); group.add(hold);
      (group.userData.spin = group.userData.spin || []).push(g);
    }
  }
  im(new THREE.CylinderGeometry(0.7, 0.85, 1, 10), pillar, columns, ([x, z, a, h]) => [x, h / 2, z, a, 1, h, 1]);
  im(new THREE.BoxGeometry(2, 0.5, 2), pillar, columns, ([x, z, a]) => [x, 0.25, z, a]);
  im(new THREE.ConeGeometry(0.55, 1.6, 6).translate(0, 0.8, 0), new THREE.MeshStandardMaterial({ map: flagTex(seed + 5), color: tint(theme.wall).multiplyScalar(0.7), roughness: 1, flatShading: true }), spikes, ([x, z, a, sc]) => [x, 0, z, a, sc, sc * 1.3, sc]);
  im(new THREE.BoxGeometry(0.1, 0.1, 1), wood, rails, ([x, z, a, l]) => [x, 1.0, z, a, 1, 1, l]);
  im(new THREE.BoxGeometry(0.16, 1.1, 0.16), wood, railPosts, ([x, z, a]) => [x, 0.55, z, a]);
  if (SKY) {                                                       // out in the sea: the rest of the city, broken columns, stepped temples, a wreck
    const far = [], steps = [], wrecks = [], q = rng(tseed + 53), clearOf = (x, z, d) => segs.every(g => segDist(x, z, [g.a.x, g.a.z], [g.b.x, g.b.z]) > d) && !inRoom(x, z, 6);
    for (let s = 6; s < total; s += 9) {
      if (!inR(s)) continue;
      const p = along(s);
      for (const side of [1, -1]) {
        const out = 11 + q() * 26, x = p.x - p.dz * side * out + p.dx * (q() - 0.5) * 6, z = p.z + p.dx * side * out + p.dz * (q() - 0.5) * 6, v = q();
        if (!clearOf(x, z, W / 2 + 3 + (v > 0.86 ? 7 : 0))) continue;
        if (v > 0.86) steps.push([x, z, q() * 6, 0.8 + q() * 0.7]); else if (v > 0.83 && !wrecks.length) wrecks.push([x, z, q() * 6, 1]); else far.push([x, z, q() * 6, 2 + q() * q() * 11, 0.7 + q() * 0.8]);
      }
    }
    im(uvScale(new THREE.CylinderGeometry(0.6, 0.75, 1, 12), 1.4, 1.2).translate(0, 0.5, 0), pillar, far, ([x, z, a, h, w]) => [x, -0.6, z, a, w, h, w]);
    im(mergeGeos([[7, 1.6, 0], [5.2, 1.4, 1.6], [3.6, 1.3, 3], [2.2, 1.6, 4.3]].map(([w, h, y]) => uvScale(new THREE.BoxGeometry(w, h, w), w / 3, h / 3).translate(0, y + h / 2 - 0.4, 0))), pillar, steps, ([x, z, a, sc]) => [x, 0, z, a, sc, sc, sc]);
    im(mergeGeos([new THREE.SphereGeometry(1, 14, 8, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2).scale(1.7, 1.4, 5).translate(0, 0.6, 0),
      new THREE.CylinderGeometry(0.14, 0.18, 7, 6).rotateZ(0.5).translate(1.4, 3.2, 0.6), new THREE.CylinderGeometry(0.1, 0.12, 3.4, 6).rotateZ(Math.PI / 2 - 0.1).translate(1.6, 4.6, 0.6),
      ...[-3, -1.5, 0, 1.5, 3].map(o => new THREE.TorusGeometry(1.6, 0.12, 4, 10, Math.PI * 0.7).rotateY(Math.PI / 2).rotateX(-0.2).translate(0, 0.6, o))]), wood, wrecks, ([x, z, a]) => [x, -0.2, z, a, 1, 1, 1]);
  }
  if (panes.length) {                                              // windows of coloured glass, lit from outside
    const gl = theme.glass, glassTex = canvasTexture(64, 128, (c, w, h) => { const q = rng(tseed + 77); c.fillStyle = "#1a1410"; c.fillRect(0, 0, w, h);
      for (let y = 0; y < h; y += 12) for (let x = 0; x < w; x += 12) { c.fillStyle = "#" + gl[Math.floor(q() * gl.length)].toString(16).padStart(6, "0"); c.fillRect(x + 1, y + 1, 10, 10); }
      c.strokeStyle = "#1a1410"; c.lineWidth = 2; for (let k = -h; k < w + h; k += 16) { c.beginPath(); c.moveTo(k, 0); c.lineTo(k + h, h); c.stroke(); c.beginPath(); c.moveTo(k, 0); c.lineTo(k - h, h); c.stroke(); } });
    const sh = new THREE.Shape(); sh.moveTo(-0.6, -1.1); sh.lineTo(0.6, -1.1); sh.lineTo(0.6, 0.6); sh.quadraticCurveTo(0.6, 1.25, 0, 1.6); sh.quadraticCurveTo(-0.6, 1.25, -0.6, 0.6); sh.lineTo(-0.6, -1.1);
    const pg = new THREE.ShapeGeometry(sh, 6), uv = pg.attributes.uv; for (let i = 0; i < uv.count; i++) uv.setXY(i, (uv.getX(i) + 0.6) / 1.2, (uv.getY(i) + 1.1) / 2.7);
    im(pg, new THREE.MeshBasicMaterial({ map: glassTex, side: THREE.DoubleSide }), panes, ([x, z, a]) => [x, 2.9, z, a]);
    im(new THREE.BoxGeometry(1.5, 0.18, 0.16), pillar, panes, ([x, z, a]) => [x, 1.75, z, a]);
    panes.forEach(([x, z], i) => { if (i % 2 === 0) lights.push({ p: new THREE.Vector3(x, 2.8, z), color: theme.glow, power: 10 }); });
  }
  if (shelves.length) {                                            // a bookcase: its frame, and rows of books of many colours
    im(mergeGeos([new THREE.BoxGeometry(0.62, 2.7, 0.08).translate(0, 1.35, -1), new THREE.BoxGeometry(0.62, 2.7, 0.08).translate(0, 1.35, 1), ...[0.04, 0.9, 1.76, 2.66].map(y => new THREE.BoxGeometry(0.62, 0.07, 2.08).translate(0, y, 0))]), wood, shelves, ([x, z, a]) => [x, 0, z, a]);
    const books = [], q = rng(tseed + 31), BOOK = [0x7a1a1a, 0x1a3a6a, 0x2a5a2a, 0x6a4a1a, 0x4a2a5a, 0x8a6a3a, 0x2a2a2a];
    for (const [x, z, a] of shelves) { const dx = Math.sin(a), dz = Math.cos(a);
      for (const y of [0.08, 0.94, 1.8]) for (let o = -0.94; o < 0.9;) { const bw = 0.12 + q() * 0.26, h = 0.5 + q() * 0.28; if (q() > 0.1) books.push([x + dx * (o + bw / 2), z + dz * (o + bw / 2), a, y, h, bw, BOOK[Math.floor(q() * BOOK.length)]]); o += bw + 0.01; } }
    const bm = im(new THREE.BoxGeometry(0.46, 1, 1).translate(0, 0.5, 0), new THREE.MeshStandardMaterial({ roughness: 0.85 }), books, ([x, z, a, y, h, bw]) => [x, y, z, a, 1, h, bw]);
    const col = new THREE.Color(); books.forEach((b, i) => bm.setColorAt(i, col.set(b[6]))); bm.instanceColor.needsUpdate = true;
  }
  if (flags.length && theme.emblem) for (const s of [1, -1]) im(new THREE.CircleGeometry(0.3, 16), new THREE.MeshStandardMaterial({ color: theme.emblem, emissive: theme.emblem, emissiveIntensity: 0.25, metalness: 0.5, roughness: 0.4, side: THREE.DoubleSide }),
    flags, ([x, z, a, big]) => [x + Math.sin(a) * 0.03 * s, 3.9 * big, z + Math.cos(a) * 0.03 * s, a, big, big, 1]);   // the golden sun on each banner
  if (flags.length) im(new THREE.PlaneGeometry(1.1, 2.6), new THREE.MeshStandardMaterial({ color: theme.banner, roughness: 1, side: THREE.DoubleSide }), flags, ([x, z, a, big]) => [x, 3.5 * big, z, a, big, big, 1]);
  const g3 = new THREE.Color(theme.glow), lit = k => ({ color: g3, emissive: g3, emissiveIntensity: k, roughness: 0.5, flatShading: true });
  const oct = (rad, h, x, z, tilt = 0) => new THREE.OctahedronGeometry(rad, 0).scale(1, h, 1).rotateZ(tilt).translate(x, rad * h * 0.8, z);
  const PROP = {
    barrel: () => [new THREE.CylinderGeometry(0.42, 0.42, 1.0, 10).translate(0, 0.5, 0), { color: 0x6a4527, roughness: 0.8 }],
    crate: () => [new THREE.BoxGeometry(0.9, 0.9, 0.9).translate(0, 0.45, 0), { color: 0x7a5a36, roughness: 0.9 }],
    rubble: () => [mergeGeos([new THREE.DodecahedronGeometry(0.5, 0).translate(0, 0.25, 0), new THREE.DodecahedronGeometry(0.3, 0).translate(0.55, 0.15, 0.2), new THREE.DodecahedronGeometry(0.22, 0).translate(-0.4, 0.1, -0.3)]), { color: tint(theme.wall).multiplyScalar(0.38), roughness: 1, flatShading: true }],
    mushroom: () => [mergeGeos([new THREE.CylinderGeometry(0.07, 0.11, 0.8, 6).translate(0, 0.4, 0), new THREE.SphereGeometry(0.42, 10, 6, 0, Math.PI * 2, 0, Math.PI / 2).scale(1, 0.6, 1).translate(0, 0.75, 0),
      new THREE.CylinderGeometry(0.04, 0.06, 0.4, 5).translate(0.4, 0.2, 0.15), new THREE.SphereGeometry(0.2, 8, 5, 0, Math.PI * 2, 0, Math.PI / 2).scale(1, 0.6, 1).translate(0.4, 0.38, 0.15)]), lit(0.75), true],
    crystal: () => [mergeGeos([oct(0.3, 2.6, 0, 0), oct(0.2, 2.2, 0.32, 0.1, -0.5), oct(0.16, 2, -0.25, -0.15, 0.45)]), lit(0.9), true],
    coral: () => [mergeGeos(Array.from({ length: 6 }, (_, k) => new THREE.ConeGeometry(0.09, 0.9 + (k % 3) * 0.3, 5).translate(0, 0.5 + (k % 3) * 0.15, 0).rotateZ((k % 2 ? 1 : -1) * (0.25 + k * 0.08)).rotateY(k * 1.1))), { color: 0xff8a9a, emissive: 0xa02a4a, emissiveIntensity: 0.5, roughness: 0.6, flatShading: true }, true],
    bones: () => [mergeGeos([new THREE.SphereGeometry(0.17, 8, 6).translate(0, 0.17, 0), ...[0.4, 1.7, 2.9].map(a => new THREE.CylinderGeometry(0.03, 0.03, 0.8, 4).rotateZ(Math.PI / 2).rotateY(a).translate(Math.cos(a) * 0.3, 0.04, 0.35))]), { color: 0xe0d8c0, roughness: 0.8 }],
    coffin: () => [new THREE.BoxGeometry(0.8, 0.55, 2.0).translate(0, 0.28, 0), { color: 0x3a2c20, roughness: 0.9 }],
    urn: () => [mergeGeos([new THREE.SphereGeometry(0.34, 10, 8).scale(1, 1.2, 1).translate(0, 0.45, 0), new THREE.CylinderGeometry(0.16, 0.2, 0.22, 8).translate(0, 0.92, 0), new THREE.CylinderGeometry(0.2, 0.24, 0.1, 8).translate(0, 0.05, 0)]), { color: 0x9a7a5a, roughness: 0.7 }],
    thorn: () => [mergeGeos(Array.from({ length: 5 }, (_, k) => new THREE.ConeGeometry(0.1, 1.6 + (k % 2) * 0.7, 5).translate(0, 0.8, 0).rotateZ((k % 2 ? 1 : -1) * (0.3 + k * 0.12)).rotateY(k * 1.3))), { color: 0x4a3420, roughness: 0.9, flatShading: true }],
    hut: () => [mergeGeos([new THREE.ConeGeometry(1.9, 2.9, 8).translate(0, 1.45, 0), ...[0, 1.6, 3.2, 4.7].map(a => new THREE.ConeGeometry(0.07, 1.5, 4).rotateZ(0.5).rotateY(a).translate(Math.cos(a) * 0.35, 3.1, -Math.sin(a) * 0.35)),
      new THREE.TorusGeometry(1.85, 0.12, 4, 16).rotateX(Math.PI / 2).translate(0, 0.12, 0)]), { color: 0x8a6a48, roughness: 1, flatShading: true }],
    candle: () => [mergeGeos([new THREE.CylinderGeometry(0.28, 0.34, 0.1, 10).translate(0, 0.05, 0), new THREE.CylinderGeometry(0.04, 0.05, 1.6, 6).translate(0, 0.85, 0), new THREE.BoxGeometry(0.9, 0.05, 0.05).translate(0, 1.55, 0),
      ...[-0.42, 0, 0.42].map(x => new THREE.CylinderGeometry(0.06, 0.05, 0.14, 6).translate(x, 1.65, 0)), ...[-0.42, 0, 0.42].map(x => new THREE.CylinderGeometry(0.03, 0.03, 0.18, 5).translate(x, 1.81, 0))]), { color: 0xc8a040, metalness: 0.7, roughness: 0.35 }],
    // the drowned city's things: a great stone troll head, a stone bowl of blue fire, kelp swaying up
    head: () => [mergeGeos([new THREE.BoxGeometry(1.7, 0.3, 1.5).translate(0, 0.15, 0), new THREE.BoxGeometry(1.3, 1.5, 1.1).translate(0, 1.05, 0),
      new THREE.BoxGeometry(1.5, 0.3, 0.5).translate(0, 1.5, 0.42), new THREE.BoxGeometry(0.38, 0.62, 0.42).rotateX(-0.18).translate(0, 1.08, 0.72), new THREE.SphereGeometry(0.2, 6, 4).scale(1.3, 0.8, 1).translate(0, 0.82, 0.86),
      ...[-0.43, 0.43].map(x => new THREE.BoxGeometry(0.42, 0.3, 0.3).translate(x, 0.92, 0.58)), new THREE.BoxGeometry(1.05, 0.34, 0.36).translate(0, 0.52, 0.6),
      ...[-0.4, 0.4].map(x => new THREE.ConeGeometry(0.08, 0.62, 6).rotateZ(x > 0 ? -0.15 : 0.15).translate(x, 0.86, 0.8)),
      ...[-1, 1].map(s => new THREE.ConeGeometry(0.24, 1.1, 4).rotateZ(-s * 1.25).rotateY(s * 0.35).translate(s * 0.88, 1.42, -0.1)),
      new THREE.BoxGeometry(1.15, 0.22, 0.95).translate(0, 1.91, 0), new THREE.BoxGeometry(0.8, 0.22, 0.7).translate(0, 2.13, 0), new THREE.ConeGeometry(0.4, 0.5, 4).rotateY(Math.PI / 4).translate(0, 2.49, 0)]),
      { color: tint(theme.wall).multiplyScalar(0.3), roughness: 1, flatShading: true }, false,
      [mergeGeos([-0.3, 0.3].map(x => new THREE.BoxGeometry(0.28, 0.1, 0.06).translate(x, 1.28, 0.58))), { color: theme.glow, emissive: theme.glow, emissiveIntensity: 1.3, roughness: 0.5 }]],
    bowl: () => [mergeGeos([new THREE.CylinderGeometry(0.62, 0.36, 0.42, 10).translate(0, 1.0, 0), new THREE.CylinderGeometry(0.22, 0.32, 0.8, 8).translate(0, 0.4, 0)]), { color: tint(theme.wall).multiplyScalar(0.42), roughness: 0.95 }],
    kelp: () => [mergeGeos(Array.from({ length: 5 }, (_, k) => new THREE.CylinderGeometry(0.02, 0.07, 2.4 + (k % 3) * 0.8, 4, 4).translate(0, 1.2 + (k % 3) * 0.4, 0).rotateZ((k % 2 ? 1 : -1) * 0.12 * k).translate(Math.cos(k * 2.3) * 0.3, 0, Math.sin(k * 2.3) * 0.3))), { color: 0x3a7a4a, emissive: 0x0a3a2a, emissiveIntensity: 0.5, roughness: 0.8 }],
    totem: () => [mergeGeos([new THREE.CylinderGeometry(0.1, 0.13, 2.2, 6).translate(0, 1.1, 0), new THREE.SphereGeometry(0.26, 8, 6).scale(1, 0.85, 1.25).translate(0, 2.3, 0),
      new THREE.ConeGeometry(0.05, 0.42, 4).rotateX(-1.1).translate(0.15, 2.18, 0.32), new THREE.ConeGeometry(0.05, 0.42, 4).rotateX(-1.1).translate(-0.15, 2.18, 0.32)]), { color: 0xc8b48a, roughness: 0.85 }],
    // the gnomes' things: a console with a glowing screen, a vat of the green, a broken machine
    console: () => [mergeGeos([new THREE.BoxGeometry(1.2, 1.0, 0.7).translate(0, 0.5, 0), new THREE.BoxGeometry(1.2, 0.12, 0.8).rotateX(-0.5).translate(0, 1.05, 0.05), new THREE.BoxGeometry(1.0, 0.7, 0.12).translate(0, 1.45, -0.28)]),
      { color: 0x5a646c, metalness: 0.6, roughness: 0.45 }, false, [new THREE.PlaneGeometry(0.82, 0.52).translate(0, 1.45, -0.215), { color: theme.glow, emissive: theme.glow, emissiveIntensity: 1.1, roughness: 0.4 }]],
    vat: () => [mergeGeos([new THREE.CylinderGeometry(0.62, 0.62, 0.2, 14).translate(0, 0.1, 0), new THREE.CylinderGeometry(0.62, 0.62, 0.2, 14).translate(0, 2.1, 0), new THREE.TorusGeometry(0.6, 0.05, 5, 16).rotateX(Math.PI / 2).translate(0, 1.1, 0),
      ...[0, 2.1, 4.2].map(a => new THREE.CylinderGeometry(0.04, 0.04, 2, 4).translate(Math.cos(a) * 0.6, 1.1, Math.sin(a) * 0.6))]), { color: 0x6a7276, metalness: 0.7, roughness: 0.4 }, true,
      [new THREE.CylinderGeometry(0.56, 0.56, 1.8, 14).translate(0, 1.1, 0), { color: theme.glow, emissive: theme.glow, emissiveIntensity: 0.7, transparent: true, opacity: 0.6, roughness: 0.15 }]],
    bot: () => [mergeGeos([new THREE.BoxGeometry(0.9, 0.7, 0.6).rotateZ(0.5).translate(0, 0.42, 0), new THREE.SphereGeometry(0.28, 8, 6).translate(0.62, 0.3, 0.2), new THREE.CylinderGeometry(0.09, 0.09, 0.9, 6).rotateZ(1.4).translate(-0.6, 0.12, 0.25),
      new THREE.CylinderGeometry(0.09, 0.09, 0.8, 6).rotateX(1.3).translate(-0.2, 0.1, -0.5), new THREE.TorusGeometry(0.22, 0.06, 5, 10).translate(0.1, 0.06, 0.6).rotateX(Math.PI / 2)]), { color: 0x8a8670, metalness: 0.65, roughness: 0.5, flatShading: true }],
    pipe: () => [mergeGeos([new THREE.CylinderGeometry(0.2, 0.2, H, 8).translate(0, H / 2, 0), new THREE.TorusGeometry(0.27, 0.06, 5, 12).rotateX(Math.PI / 2).translate(0, 1.2, 0), new THREE.TorusGeometry(0.27, 0.06, 5, 12).rotateX(Math.PI / 2).translate(0, 3.6, 0)]), { color: 0x7a8a7a, metalness: 0.7, roughness: 0.4 }],
  };
  const flameTex = glowTex();
  const flame = (x, y, z, color, size) => { const f = new THREE.Sprite(new THREE.SpriteMaterial({ map: flameTex, color, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false })); f.position.set(x, y, z); f.scale.setScalar(size); f.userData.ph = r() * 6; group.add(f); flames.push(f); return f; };
  const bracket = new THREE.MeshStandardMaterial({ color: 0x2b2b2b, metalness: 0.6, roughness: 0.5 });
  const brazier = (x, z, color, size = 1) => {
    const bowl = new THREE.Mesh(new THREE.CylinderGeometry(0.7 * size, 0.35 * size, 0.5 * size, 10), bracket); bowl.position.set(x, 1.3 * size, z); group.add(bowl);
    const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.12 * size, 0.2 * size, 1.1 * size, 6), bracket); leg.position.set(x, 0.55 * size, z); group.add(leg);
    flame(x, 2.1 * size, z, color, 2.2 * size); lights.push({ p: new THREE.Vector3(x, 2.2 * size, z), color, power: 30 });
  };
  // a column: a plinth, a moulded base, the shaft and a capital; broken: the shaft ends in a jagged break
  const drumGeo = uvScale(new THREE.CylinderGeometry(0.85, 0.85, 1.5, 18), 1.8, 0.5);
  const columnGeo = (h, broken, v) => {
    const parts = [uvScale(new THREE.BoxGeometry(2.5, 0.6, 2.5), 0.8, 0.2).translate(0, 0.3, 0), uvScale(new THREE.CylinderGeometry(1.12, 1.25, 0.35, 20), 2.5, 0.12).translate(0, 0.78, 0),
      uvScale(new THREE.TorusGeometry(1.02, 0.12, 6, 20), 2, 0.1).rotateX(Math.PI / 2).translate(0, 1.0, 0)];
    const top = broken ? h : h - 1.15, sh = top - 1.0;
    parts.push(uvScale(new THREE.CylinderGeometry(0.85, 0.95, sh, 20, Math.max(1, Math.round(sh / 1.5))), 1.9, sh / 3).translate(0, 1.0 + sh / 2, 0));
    if (broken) {                                                  // the break: the top ring pushed up and down, unevenly
      const cap = new THREE.CylinderGeometry(0.85, 0.85, 0.6, 20, 1), q = rng((v * 1e6) | 0), pos = cap.attributes.position;
      const jag = Array.from({ length: 21 }, () => (q() - 0.6) * 0.9); jag[20] = jag[0];
      for (let i = 0; i < pos.count; i++) if (pos.getY(i) > 0.2) { const a = Math.atan2(pos.getX(i), pos.getZ(i)), k = Math.round(((a + Math.PI) / (Math.PI * 2)) * 20) % 21, rr = Math.hypot(pos.getX(i), pos.getZ(i));
        pos.setY(i, 0.3 + jag[k] - (rr < 0.01 ? 0.25 : 0)); if (rr > 0.01) { pos.setX(i, pos.getX(i) * (0.88 + q() * 0.1)); pos.setZ(i, pos.getZ(i) * (0.88 + q() * 0.1)); } }
      cap.computeVertexNormals(); parts.push(uvScale(cap, 1.9, 0.2).translate(0, top + 0.3, 0));
    } else {
      parts.push(uvScale(new THREE.TorusGeometry(0.88, 0.1, 6, 20), 2, 0.1).rotateX(Math.PI / 2).translate(0, top - 0.05, 0),
        uvScale(new THREE.CylinderGeometry(1.25, 0.88, 0.6, 20), 2.5, 0.2).translate(0, top + 0.3, 0), uvScale(new THREE.BoxGeometry(2.7, 0.55, 2.7), 0.9, 0.18).translate(0, top + 0.875, 0));
    }
    return mergeGeos(parts);
  };
  // boss halls: a ring of pillars, a throne room, or a grotto with a glowing pool
  const trunk = theme.vines ? vineGeo(Array.from({ length: 7 }, (_, k) => [Math.sin(k * 1.3) * 0.35, k / 6 * 11.5 - 0.3, Math.cos(k * 1.1) * 0.35]), 0.85, 22) : null;   // a giant thorny vine standing up
  rooms.forEach((c, i) => {
    if (!inR(sOf(c))) return;
    const kind = (hash(seed + ":" + i) >>> 3) % 3, dx = c.dx || 0, dz = c.dz == null ? 1 : c.dz;
    const fl = new THREE.Mesh(new THREE.CircleGeometry(14, 48), new THREE.MeshStandardMaterial({ map: stone, color: tint(theme.floor), roughness: 0.95 }));
    fl.rotation.x = -Math.PI / 2; fl.position.set(c.x, 0.02, c.z); fl.receiveShadow = true; group.add(fl);
    const rune = new THREE.Mesh(new THREE.RingGeometry(5.4, 5.9, 64), new THREE.MeshBasicMaterial({ color: theme.rune, transparent: true, opacity: 0.6, side: THREE.DoubleSide }));
    rune.rotation.x = -Math.PI / 2; rune.position.set(c.x, theme.water ? 0.2 : 0.05, c.z); group.add(rune); (group.userData.runes = group.userData.runes || []).push(rune);
    // around the hall, but not on the side the party comes in from: that is where the camera looks in
    // nor on the way through: the way goes on out of the hall, and nothing may stand in it
    const onWay = (x, z) => segs.some(g => segDist(x, z, [g.a.x, g.a.z], [g.b.x, g.b.z]) < W / 2 + 1.5);
    const ringOf = (n, rad, each) => { for (let k = 0; k < n; k++) { const a = k / n * Math.PI * 2 + 0.26, x = c.x + Math.cos(a) * rad, z = c.z + Math.sin(a) * rad;
      if (Math.cos(a) * -dx + Math.sin(a) * -dz > 0 || onWay(x, z)) continue; each(x, z, a, k); } };
    const pil = (x, z, h = 11) => {
      if (theme.vines) { const p = new THREE.Mesh(trunk, vineMat); p.scale.y = h / 11; p.rotation.y = x * 1.7; p.position.set(x, 0, z); p.castShadow = true; group.add(p); return; }
      const v = (hash(Math.round(x * 10) + ":" + Math.round(z * 10)) % 1000) / 1000, broken = SKY && v < 0.65, hh = broken ? 2.6 + v * 7 : h;
      const p = new THREE.Mesh(columnGeo(hh, broken, v), pillar); p.position.set(x, 0, z); p.rotation.y = v * 6; p.castShadow = p.receiveShadow = true; group.add(p);
      if (broken) for (let k = 0; k < 1 + (v * 10 | 0) % 2; k++) {   // what fell off lies at its foot
        const a = v * 40 + k * 2.1, d = new THREE.Mesh(drumGeo, pillar); d.position.set(x + Math.cos(a) * (2 + k * 1.3), 0.75, z + Math.sin(a) * (2 + k * 1.3)); d.rotation.set(0, a + 1, Math.PI / 2 + (k - 0.5) * 0.2); d.castShadow = d.receiveShadow = true; group.add(d);
      }
    };
    // a raised kerb round the hall's floor, broken where the way comes in and goes out
    const kerb = [];
    for (let k = 0; k < 40; k++) { const a0 = k / 40 * Math.PI * 2, am = a0 + Math.PI / 40; if (onWay(c.x + Math.sin(am) * 14, c.z + Math.cos(am) * 14)) continue;
      kerb.push(uvScale(new THREE.LatheGeometry([[13.3, -0.3], [13.3, 0.32], [13.5, 0.42], [14.4, 0.42], [14.6, 0.3], [14.6, -0.4]].map(([r0, y]) => new THREE.Vector2(r0, y)), 2, a0, Math.PI / 20 - 0.02), 14.6 * Math.PI / 20 / 3, 0.5)); }
    if (kerb.length) { const kb = new THREE.Mesh(mergeGeos(kerb), pillar); kb.position.set(c.x, theme.water ? 0.02 : 0, c.z); kb.receiveShadow = kb.castShadow = true; group.add(kb); }
    if (kind === 0) { ringOf(12, 14.5, (x, z) => pil(x, z)); ringOf(4, 9, (x, z) => brazier(x, z, theme.hall)); }
    else if (kind === 1) {                                         // a throne behind the boss, great fires beside it
      ringOf(6, 14.5, (x, z) => pil(x, z, 13));
      // the throne to one side of the way, facing across it (straight ahead it would stand where the way goes on)
      const side = onWay(c.x + dz * 9.5, c.z - dx * 9.5) ? -1 : 1, tx = dz * side, tz = -dx * side;
      const bx0 = c.x + tx * 9.5, bz0 = c.z + tz * 9.5, ang = Math.atan2(tx, tz);
      const seat = new THREE.Mesh(new THREE.BoxGeometry(4.4, 1.2, 3), pillar); seat.position.set(bx0, 0.6, bz0); seat.rotation.y = ang; seat.castShadow = true; group.add(seat);
      const back = new THREE.Mesh(new THREE.BoxGeometry(3.4, 7, 0.8), pillar); back.position.set(bx0 + tx * 1.2, 3.5, bz0 + tz * 1.2); back.rotation.y = ang; back.castShadow = true; group.add(back);
      const gem = new THREE.Mesh(new THREE.OctahedronGeometry(0.6, 0), new THREE.MeshBasicMaterial({ color: theme.hall })); gem.position.set(bx0 + tx * 0.7, 7.4, bz0 + tz * 0.7); group.add(gem); flame(gem.position.x, 7.4, gem.position.z, theme.hall, 3);
      for (const s of [1, -1]) { const fx = bx0 - tz * 4.6 * s - tx * 1.5, fz = bz0 + tx * 4.6 * s - tz * 1.5; if (!onWay(fx, fz)) brazier(fx, fz, theme.hall, 1.5); }
      const cloth = new THREE.MeshStandardMaterial({ color: theme.banner || theme.hall, roughness: 1, side: THREE.DoubleSide });
      ringOf(6, 12.6, (x, z, a) => { const f = new THREE.Mesh(new THREE.PlaneGeometry(1.6, 4.4), cloth); f.position.set(x, 6, z); f.rotation.y = -a + Math.PI / 2; group.add(f); });
    } else {                                                       // a grotto: tall crystals around a glowing pool
      const cm = new THREE.MeshStandardMaterial(lit(0.8));
      ringOf(9, 15, (x, z, a, k) => { const h = 4 + (k * 37 % 5); const s = new THREE.Mesh(theme.metal ? new THREE.CylinderGeometry(0.75, 0.75, 1.6, 12) : new THREE.OctahedronGeometry(0.8, 0), cm); s.scale.set(1, h / 1.6, 1); s.position.set(x, theme.metal ? h / 2 : h * 0.55, z); if (!theme.metal) s.rotation.set(0.12 * (k % 3 - 1), a, 0.1 * (k % 2 ? 1 : -1)); group.add(s); if (k % 3 === 0) lights.push({ p: new THREE.Vector3(x, 2.5, z), color: theme.glow, power: 16 }); });
      const pool = new THREE.Mesh(new THREE.CircleGeometry(4.8, 40), new THREE.MeshBasicMaterial({ color: theme.glow, transparent: true, opacity: 0.35, blending: THREE.AdditiveBlending, depthWrite: false }));
      pool.rotation.x = -Math.PI / 2; pool.position.set(c.x, theme.water ? 0.22 : 0.07, c.z); group.add(pool);
      ringOf(3, 8.5, (x, z) => brazier(x, z, theme.hall));
    }
  });
  for (const kind of new Set(props.map(p => p[2]))) {
    const list = props.filter(p => p[2] === kind);
    const [geo, m, glows, extra] = PROP[kind]();
    im(geo, new THREE.MeshStandardMaterial(m), list, ([x, z, , a, sc]) => [x, 0, z, a, sc, sc, sc]);
    if (extra) im(extra[0], new THREE.MeshStandardMaterial(extra[1]), list, ([x, z, , a, sc]) => [x, 0, z, a, sc, sc, sc]);
    if (kind === "bowl") list.forEach(([x, z, , a, sc], i) => { flame(x, 1.45 * sc, z, theme.torch, 1.3 * sc); if (i % 2 === 0) lights.push({ p: new THREE.Vector3(x, 1.9, z), color: theme.torch, power: 12 }); });
    if (kind === "candle") list.forEach(([x, z, , a, sc], i) => { for (const o of [-0.42, 0, 0.42]) flame(x + Math.cos(a) * o * sc, 1.95 * sc, z - Math.sin(a) * o * sc, theme.torch, 0.35 * sc); if (i % 2 === 0) lights.push({ p: new THREE.Vector3(x, 2, z), color: theme.torch, power: 8 }); });
    if (glows) list.forEach(([x, z], i) => { if (i % 2 === 0) lights.push({ p: new THREE.Vector3(x, 1.0, z), color: theme.glow, power: 9 }); });
  }
  if (theme.rails) {                                               // rails down the middle
    const sleepers = [], irons = [];
    for (let s = 0.5; s < total; s += 1.1) { const p = along(s); if (inR(s) && !inRoom(p.x, p.z)) sleepers.push([p.x, p.z, p.ang]); }
    for (let k = 0; k < segs.length; k++) { const g = segs[k], ang = Math.atan2(g.b.x - g.a.x, g.b.z - g.a.z), dx = (g.b.x - g.a.x) / g.l, dz = (g.b.z - g.a.z) / g.l;
      const a0 = Math.max(g.s, s0), a1 = Math.min(g.s + g.l, s1), m = ((a0 + a1) / 2 - g.s) / g.l; if (a1 <= a0) continue;
      for (const side of [-0.55, 0.55]) irons.push([lerp(g.a.x, g.b.x, m) - dz * side, lerp(g.a.z, g.b.z, m) + dx * side, ang, a1 - a0]); }
    im(new THREE.BoxGeometry(1.7, 0.08, 0.28), wood, sleepers, ([x, z, a]) => [x, 0.04, z, a]);
    im(new THREE.BoxGeometry(0.08, 0.1, 1), new THREE.MeshStandardMaterial({ color: 0x8b8b8b, metalness: 0.7, roughness: 0.4 }), irons, ([x, z, a, l]) => [x, 0.12, z, a, 1, 1, l]);
  }
  for (const t of torches) {
    const stick = new THREE.Mesh(theme.metal ? new THREE.BoxGeometry(0.34, 0.5, 0.34) : new THREE.CylinderGeometry(0.06, 0.08, 0.7, 6), bracket); stick.position.copy(t).setY(theme.metal ? 3.55 : 3.05); group.add(stick);   // a caged lamp, or a torch
    flame(t.x, 3.55, t.z, theme.torch, theme.metal ? 0.9 : 1.1); lights.push({ p: t, color: theme.torch, power: 18 });
  }
  for (const [x, y, z, size, power] of glowAt) { flame(x, y, z, theme.glow, size); lights.push({ p: new THREE.Vector3(x, Math.max(1.5, y), z), color: theme.glow, power }); }
  if (s0 > 0) {                                                   // a doorway where this part begins, its piers against the walls
    const p = along(s0), frame = [];
    for (const side of [1, -1]) frame.push([new THREE.BoxGeometry(1.1, H, 1.5), p.x - p.dz * side * (W / 2 - 0.5), H / 2, p.z + p.dx * side * (W / 2 - 0.5), p.ang]);
    frame.push([new THREE.BoxGeometry(1.5, 1, W), p.x, H - 0.5, p.z, p.ang + Math.PI / 2]);
    for (const [geo, x, y, z, a] of frame) { const m = new THREE.Mesh(geo, pillar); m.position.set(x, y, z); m.rotation.y = a; m.castShadow = true; group.add(m); }
    for (const side of [1, -1]) { const x = p.x - p.dz * side * (W / 2 - 1.2) - p.dx * 0.9, z = p.z + p.dx * side * (W / 2 - 1.2) - p.dz * 0.9; flame(x, 3.6, z, theme.torch, 1.3); lights.push({ p: new THREE.Vector3(x, 3.6, z), color: theme.torch, power: 20 }); }
  }
  if (s0 > 0) return;
  // the way in: a swirling gate behind where the party starts, and the wall it stands against
  { const b0 = builder(); b0.quad([R[0][0], 0, R[0][1]], [L[0][0], 0, L[0][1]], [L[0][0], H, L[0][1]], [R[0][0], H, R[0][1]], [0, 0, W / 3, 0, W / 3, H / 3, 0, H / 3]); group.add(new THREE.Mesh(b0.geo(), walls.material)); }
  const p0 = along(0.5), gate = new THREE.Group(); gate.position.set(p0.x, 2.6, p0.z); gate.rotation.y = p0.ang;
  gate.add(new THREE.Mesh(new THREE.TorusGeometry(2.5, 0.28, 8, 30), pillar));
  const swirl = new THREE.Mesh(new THREE.CircleGeometry(2.4, 30), new THREE.MeshBasicMaterial({ color: theme.glow, transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, depthWrite: false }));
  gate.add(swirl); group.add(gate); flame(p0.x + p0.dx * 0.4, 2.6, p0.z + p0.dz * 0.4, theme.glow, 4.5); lights.push({ p: new THREE.Vector3(p0.x + p0.dx * 2, 2.6, p0.z + p0.dz * 2), color: theme.glow, power: 22 });
  group.userData.swirl = swirl;
  }
  // where a point is along the way: the stretch, how far from its middle line, and the wider room there if any
  const where = (x, z) => {
    let best = null;
    segs.forEach((g, k) => { const dx = g.b.x - g.a.x, dz = g.b.z - g.a.z, f = clamp(((x - g.a.x) * dx + (z - g.a.z) * dz) / (g.l * g.l), 0, 1), d = Math.hypot(x - g.a.x - dx * f, z - g.a.z - dz * f); if (!best || d < best.d) best = { d, s: g.s + g.l * f, sec: secs[k] && f > secs[k].f0 && f < secs[k].f1 ? secs[k] : null }; });
    return best;
  };
  // for keeping the camera inside: a distance to compare with W / 2, and the height of the roof
  const inside = (x, z) => { if (rooms.some(c => Math.hypot(x - c.x, z - c.z) < 12)) return 0; const w = where(x, z); return w.sec ? w.d * (W / 2 - 0.8) / (w.sec.hw - 1.2) : w.d; };
  const roofAt = (x, z) => { if (inRoom(x, z, -2)) return 60; const w = where(x, z), a = acts.find(q => w.s < q.s1) || acts[acts.length - 1]; return a.look.sky ? 40 : w.sec ? w.sec.hh : H; };
  const roomAt = (x, z) => rooms.find(c => Math.hypot(x - c.x, z - c.z) < 13.5) || null;
  return { group, lights, inside, roofAt, roomAt, W, H, inRoom, acts };

  function along(s) { const k = Math.max(0, segs.findIndex(x => s >= x.s && s < x.s + x.l)), g = s >= total ? segs[segs.length - 1] : segs[k]; const f = clamp((s - g.s) / g.l, 0, 1), dx = (g.b.x - g.a.x) / g.l, dz = (g.b.z - g.a.z) / g.l, sc = secs[segs.indexOf(g)];
    return { x: lerp(g.a.x, g.b.x, f), z: lerp(g.a.z, g.b.z, f), dx, dz, ang: Math.atan2(dx, dz), sec: !!(sc && f > sc.f0 - 0.5 / g.l && f < sc.f1 + 0.5 / g.l) }; }
  function norm(x, z) { const l = Math.hypot(x, z) || 1; return [x / l, z / l]; }
}
export const glowTex = () => canvasTexture(64, 64, (c, w) => { const g = c.createRadialGradient(w / 2, w / 2, 0, w / 2, w / 2, w / 2);
  g.addColorStop(0, "rgba(255,255,255,1)"); g.addColorStop(.35, "rgba(255,255,255,.55)"); g.addColorStop(1, "rgba(255,255,255,0)"); c.fillStyle = g; c.fillRect(0, 0, w, w); });
function builder() {
  const pos = [], uv = [];
  return {
    quad(a, b, c, d, t) { pos.push(...a, ...b, ...c, ...a, ...c, ...d); uv.push(t[0], t[1], t[2], t[3], t[4], t[5], t[0], t[1], t[4], t[5], t[6], t[7]); },
    geo() { const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); g.computeVertexNormals(); return g; },
  };
}
