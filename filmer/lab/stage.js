// An experiment (filmer/lab): what the replay's three.js scene holds, written out a frame at a time so
// that something other than a browser can draw it. Wants __film (shim.js) and __film.stage, which
// dump.py gives the page by adding a line to replay.js as it is fetched (the file itself is not changed).
// __film.dump() answers with what is new since the last call: shapes, materials, pictures and things
// seen for the first time (defs), then who is to be seen, and what has moved or changed colour.
(() => {
  const b64 = ta => { const u = new Uint8Array(ta.buffer, ta.byteOffset, ta.byteLength); let s = ""; for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };
  const f32 = a => b64(a instanceof Float32Array ? a : new Float32Array(a));
  const r4 = x => Math.round(x * 1e4) / 1e4;
  const col = c => [r4(c.r), r4(c.g), r4(c.b)];
  const sentGeo = new Set(), sentTex = new Set(), sentObj = new Map(), matState = new Map(), lastM = new Map();

  function tex(t, defs) {
    if (!t || !t.image) return null;
    if (!sentTex.has(t.uuid)) {
      sentTex.add(t.uuid);
      let url = null;
      try {
        const im = t.image, w = im.naturalWidth || im.videoWidth || im.width, h = im.naturalHeight || im.height;
        const c = document.createElement("canvas"); c.width = w; c.height = h; c.getContext("2d").drawImage(im, 0, 0); url = c.toDataURL("image/png");
      } catch (e) { url = null; }
      defs.texs[t.uuid] = { url, repeat: [t.repeat.x, t.repeat.y], srgb: t.colorSpace === "srgb", wrap: t.wrapS === 1000 };
    }
    return t.uuid;
  }

  // a shape as it stands now: its points are sent again when they have changed, or when less or more of it is drawn
  function geo(g, defs) {
    const p = g.attributes.position; if (!p) return null;
    const dr = g.drawRange, key = `${g.uuid}@${p.version}@${dr.start}:${dr.count === Infinity ? "" : dr.count}`;
    if (!sentGeo.has(key)) {
      sentGeo.add(key);
      const flat = a => { if (a.isInterleavedBufferAttribute) { const o = new Float32Array(a.count * a.itemSize); for (let i = 0; i < a.count; i++) for (let k = 0; k < a.itemSize; k++) o[i * a.itemSize + k] = a.getComponent(i, k); return o; } return a.array; };
      const d = { n: p.count, p: f32(flat(p)) };
      if (g.index) { const a = g.index.array, s = dr.start, e = Math.min(a.length, dr.count === Infinity ? a.length : s + dr.count); d.i = b64(new Uint32Array(a.subarray ? a.subarray(s, e) : a.slice(s, e))); }
      else if (dr.start > 0 || dr.count !== Infinity) d.range = [dr.start, Math.min(p.count, dr.start + dr.count)];
      const c = g.attributes.color; if (c) { d.c = f32(Float32Array.from(flat(c))); d.cs = c.itemSize; if (c.normalized && !(c.array instanceof Float32Array)) d.cn = c.array instanceof Uint8Array ? 255 : 65535; }
      const uv = g.attributes.uv; if (uv) d.uv = f32(Float32Array.from(flat(uv)));
      defs.geos[key] = d;
    }
    return key;
  }

  function mat(m, defs) {
    if (Array.isArray(m)) m = m[0];
    if (!m) return null;
    if (!matState.has(m.uuid)) {
      defs.mats[m.uuid] = { type: m.type, rough: m.roughness ?? 1, metal: m.metalness ?? 0, flat: !!m.flatShading, side: m.side, vc: !!m.vertexColors,
        add: m.blending === 2, depthWrite: m.depthWrite, transparent: !!m.transparent, map: tex(m.map, defs), size: m.size, atten: m.sizeAttenuation, fog: m.fog !== false };
      matState.set(m.uuid, "");
    }
    return m.uuid;
  }
  const state = m => ({ c: m.color ? col(m.color) : [1, 1, 1], o: r4(m.opacity), e: m.emissive ? col(m.emissive) : [0, 0, 0], ei: r4(m.emissiveIntensity ?? 0) });

  window.__film.dump = () => {
    const st = window.__film.stage; if (!st) return null;
    const { scene, camera } = st, pk = st.peek();
    scene.updateMatrixWorld(); camera.updateMatrixWorld();
    const defs = { geos: {}, mats: {}, texs: {}, objs: {} }, vis = [], mx = {}, ms = {}, og = {}, lights = [];
    const out = { defs, vis, mx, ms, og, lights, sky: null };
    const seenMat = new Map();
    const walk = o => {
      if (!o.visible) return;
      if (o.isLight) {
        const p = o.getWorldPosition(new st.THREE.Vector3()), l = { id: o.id, type: o.type, c: col(o.color), i: r4(o.intensity), p: [r4(p.x), r4(p.y), r4(p.z)] };
        if (o.isDirectionalLight) { const t = o.target.getWorldPosition(new st.THREE.Vector3()); l.t = [r4(t.x), r4(t.y), r4(t.z)]; }
        if (o.isHemisphereLight) l.ground = col(o.groundColor);
        if (o.isPointLight) { l.dist = o.distance; l.decay = o.decay; }
        if (o.intensity > 0.001) lights.push(l);
      } else if (o.isMesh || o.isPoints || o.isSprite) {
        const m = Array.isArray(o.material) ? o.material[0] : o.material;
        if (m && m.isShaderMaterial && m.uniforms && m.uniforms.top) {          // the sky's dome: told as colours, not as a shape
          const u = m.uniforms; out.sky = { top: col(u.top.value), horizon: col(u.horizon.value), sunDir: u.sunDir.value.toArray().map(r4), sunColor: col(u.sunColor.value),
            banded: u.banded.value, bands: u.bands.value.map(col) };
        } else if (m && m.visible !== false && !(m.transparent && m.opacity <= 0.004)) {
          const gk = o.isSprite ? null : geo(o.geometry, defs), mk = mat(m, defs);
          if (o.isSprite || gk) {
            const ver = o.isInstancedMesh ? o.instanceMatrix.version + ":" + o.count + ":" + (o.instanceColor ? o.instanceColor.version : "") : "";
            if (sentObj.get(o.id) !== ver) {
              sentObj.set(o.id, ver);
              const d = { type: o.isInstancedMesh ? "Instanced" : o.isPoints ? "Points" : o.isSprite ? "Sprite" : "Mesh", mat: mk, cast: !!o.castShadow, recv: !!o.receiveShadow, name: o.name || (o.parent && o.parent.name) || "" };
              if (o.isSprite) d.center = [o.center.x, o.center.y];
              if (o.isInstancedMesh) { d.count = o.count; d.im = f32(o.instanceMatrix.array.subarray(0, o.count * 16)); if (o.instanceColor) d.ic = f32(o.instanceColor.array.subarray(0, o.count * 3)); }
              defs.objs[o.id] = d;
            }
            vis.push(o.id);
            if (gk && lastM.get("g" + o.id) !== gk) { lastM.set("g" + o.id, gk); og[o.id] = gk; }
            const e = o.matrixWorld.elements; let s = ""; for (let k = 0; k < 16; k++) s += r4(e[k]) + ",";
            if (lastM.get(o.id) !== s) { lastM.set(o.id, s); mx[o.id] = Array.from(e, r4); }
            seenMat.set(mk, m);
          }
        }
      }
      for (const c of o.children) walk(c);
    };
    walk(scene);
    for (const [k, m] of seenMat) { const s = state(m), j = JSON.stringify(s); if (matState.get(k) !== j) { matState.set(k, j); ms[k] = s; } }
    const look = pk.view === "chase" || pk.cine ? pk.cam.look : pk.cam.target;
    out.cam = { m: Array.from(camera.matrixWorld.elements, r4), fov: r4(camera.fov), aspect: r4(camera.aspect), focus: r4(camera.position.distanceTo(look)) };
    out.fog = scene.fog ? { c: col(scene.fog.color), near: scene.fog.near, far: scene.fog.far } : null;
    out.bg = scene.background && scene.background.isColor ? col(scene.background) : null;
    out.g = pk.g; out.cine = pk.cine ? (pk.cine.label || "cine") : null;
    return out;
  };
  // where the film is, cheaply: for finding a stretch worth trying
  window.__film.mark = () => {
    const st = window.__film.stage, pk = st ? st.peek() : null, slow = document.querySelector(".rp-slow.on");
    return { g: pk ? Math.round(pk.g) : null, boss: !!document.querySelector(".rp-boss.on"), cine: pk && pk.cine ? (pk.cine.label || "cine") : null, slow: slow ? slow.textContent : null,
             halt: pk ? !!pk.halt : false, ended: !!document.querySelector(".rp-end.on") };
  };
})();
