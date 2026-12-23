// Jointed figures for the replay: people (dressed by class or by name), beasts, spiders, oozes and
// the forms a shape-shifter takes. Every figure has pose({walk, phase, act, f, down, fall, t}).
import * as THREE from "./three.module.min.js";
import { lerp, glowTex, part, rng } from "./scenery.js";
import { PARTS } from "./parts.js";

// ---------------------------------------------------------------- jointed figures
// bodies of their own, told by name: the first rule that fits gives the kind and the shape
const BODY = [
  [/龍蝦人|螯蝦人/, "beast", "lobster"],
  [/魚人|納迦|娜迦|海鱗/, "humanoid"],
  [/狂魚|鯊|鰻|食人魚|魚$/, "beast", "fish"],
  [/龍蝦|蝦|蟹|爬行者/, "beast", "crab"],
  [/蟾蜍|青蛙|蛙/, "beast", "toad"],
  [/吞食者|吞噬者|蠕蟲|沙蟲|巨蟲/, "beast", "worm"],
  [/^[^人]*[蛇蟒][^人髮]*$/, "beast", "snake"],
  [/水晶|晶體|晶石/, "blob", "crystal"],
  [/靈魂|幽靈|鬼魂|怨靈|亡魂|魂魄/, "blob", "wisp"],
];
const bodyRule = name => BODY.find(([re]) => re.test(name || ""));
const BEAST = ["狼", "豹", "熊", "豬", "蜘蛛", "蛛", "鷹", "鷲", "蛇", "鱷", "狐", "狗", "鼠", "蠍", "獅", "虎", "蟹", "鳥", "猩", "蝙蝠", "迅猛龍", "山貓", "陸行鳥", "蜥蜴", "龜", "鹿", "牛", "羊", "馬", "駝", "貓", "蝠", "蟲"];
const BLOB = ["元素", "軟泥", "幽靈", "鬼魂", "泥漿", "精華", "怨靈", "之髓"];
export const archetype = name => !name ? "humanoid" : bodyRule(name) ? bodyRule(name)[1] : BEAST.some(k => name.includes(k)) && !/人|魚人/.test(name) ? "beast" : BLOB.some(k => name.includes(k)) ? "blob" : "humanoid";
// the body of a beast, from its name
export const beastShape = name => !name ? "wolf" : bodyRule(name) && bodyRule(name)[1] === "beast" ? bodyRule(name)[2] : /熊/.test(name) ? "bear" : /豹|貓|獅|虎|山貓/.test(name) ? "cat" : /鹿|羊|牛|馬|駝/.test(name) ? "stag"
  : /蜘蛛|蛛|蠍|蟹/.test(name) ? "spider" : /龜|鱷|蜥蜴|蛇/.test(name) ? "seal" : "wolf";
// what an ooze-kind enemy is: an ooze, a crystal or a spirit
export const blobForm = name => (bodyRule(name) && bodyRule(name)[1] === "blob" && bodyRule(name)[2]) || "ooze";
// how a person-shaped enemy looks, from its name
export function foeLook(name, hs) {
  const n = name || "";
  const caster = /法師|術士|祭司|巫|薩滿|先知|學徒|侍僧|教徒|秘法|召喚|女祭司/.test(n), guard = /衛兵|騎士|士兵|守衛|戰士|隊長|指揮官|哨兵|守護者|看守者|勇士/.test(n);
  if (/納迦|娜迦|海鱗/.test(n)) return { naga: true, head: caster ? "none" : ["helm", "none"][hs % 2], gear: caster ? "cloth" : "mail", weapon: caster ? "staff" : ["sword", "axe"][hs % 2], orb: 0x6ad8ff, skin: [0x3f8a7a, 0x4a7a9a, 0x5a8a5a][hs % 3], shield: !caster && hs % 3 === 0 };
  if (/不滅|不死|死靈|復活的|亡者|屍/.test(n)) return caster ? { head: "skull", gear: "cloth", robe: true, weapon: "staff", orb: 0x6aff9a, skin: 0xd8d0b8 }
    : { head: "skull", gear: guard ? "plate" : "mail", weapon: ["sword", "axe", "mace"][hs % 3], shield: guard && hs % 2 === 0, skin: 0xd8d0b8 };
  if (/豺狼人|狗頭人|鼠人|狼人/.test(n)) return { head: "snout", gear: "leather", weapon: ["axe", "mace", "dagger"][hs % 3], scale: /狗頭人/.test(n) ? 0.75 : 1.08 };
  if (/魚人/.test(n)) return { head: "fish", gear: "none", weapon: "dagger", scale: 0.85, skin: 0x5a8a6a };
  if (/骷髏|亡靈|殭屍|食屍鬼|骸骨|天譴|死亡/.test(n)) return { head: "skull", gear: "mail", weapon: ["sword", "axe"][hs % 2], skin: 0xd8d0b8 };
  if (/迪菲亞|盜匪|強盜|土匪|劫匪|盜賊|海盜/.test(n)) return { head: "bandana", gear: "leather", weapon: ["sword", "dagger", "axe"][hs % 3] };
  if (/法師|術士|祭司|巫|薩滿|先知|學徒|侍僧|教徒|秘法|召喚/.test(n)) return { head: "hood", gear: "cloth", robe: true, weapon: "staff", orb: [0xb98cff, 0xff8a3c, 0x8fd8ff][hs % 3] };
  if (/衛兵|騎士|士兵|守衛|戰士|隊長|指揮官|哨兵/.test(n)) return { head: "helm", gear: "plate", weapon: "sword", shield: true };
  return { head: ["none", "helm", "hood", "cap", "none"][hs % 5], gear: ["leather", "mail", "cloth"][hs % 3], weapon: ["sword", "axe", "mace", "dagger"][(hs >>> 2) % 4] };
}
// how a player looks, from the class
export function heroLook(cls) {
  return ({
    WARRIOR: { gear: "plate", head: "helm", weapon: "sword", shield: true, spikes: true },
    PALADIN: { gear: "plate", head: "greathelm", weapon: "mace", shield: true },
    HUNTER: { gear: "mail", head: "cap", weapon: "bow" },
    ROGUE: { gear: "leather", head: "hood", weapon: "dagger", offhand: true, mask: true },
    SHAMAN: { gear: "mail", head: "helm", weapon: "mace", shield: true },
    MAGE: { gear: "cloth", head: "hat", weapon: "staff", robe: true, orb: 0x8fd8ff },
    WARLOCK: { gear: "cloth", head: "horns", weapon: "staff", robe: true, orb: 0xb98cff },
    PRIEST: { gear: "cloth", head: "hood", weapon: "staff", robe: true, orb: 0xffe680 },
    DRUID: { gear: "leather", head: "antlers", weapon: "staff", orb: 0x7dff6a },
  })[cls] || { gear: "mail", head: "none", weapon: "sword" };
}
// shape-shifts and states from the combat log's auras
export const FORMS = { "獵豹形態": "cat", "熊形態": "bear", "巨熊形態": "bear", "水棲形態": "seal", "旅行形態": "cheetah", "梟獸形態": "moonkin", "枭獸形態": "moonkin", "幽魂之狼": "ghostwolf" };
export const VEILS = { "潛行": "stealth", "隱形術": "stealth", "次級隱形術": "stealth", "影遁": "stealth", "暗影形態": "shadow" };

const G = {};
function geos() {
  if (G.ready) return G;
  const cap = (r, l, s = 8) => new THREE.CapsuleGeometry(r, l, 3, s);
  Object.assign(G, { ready: true,
    pelvis: new THREE.CylinderGeometry(0.19, 0.17, 0.18, 14).scale(1, 1, 0.66), thigh: cap(0.1, 0.3).translate(0, -0.21, 0), shin: cap(0.082, 0.3).translate(0, -0.2, 0),
    knee: new THREE.SphereGeometry(0.075, 8, 6), boot: new THREE.BoxGeometry(0.17, 0.12, 0.3).translate(0, -0.43, 0.05), cuff: new THREE.CylinderGeometry(0.1, 0.095, 0.1, 10).translate(0, -0.32, 0),
    abdomen: new THREE.CylinderGeometry(0.2, 0.185, 0.24, 14).scale(1, 1, 0.66), chest: new THREE.CylinderGeometry(0.265, 0.205, 0.36, 16).scale(1, 1, 0.62),
    plate: new THREE.SphereGeometry(0.2, 14, 10, -Math.PI / 2, Math.PI, 0, Math.PI).scale(1, 0.75, 0.35),
    strap: new THREE.BoxGeometry(0.07, 0.48, 0.03), neck: new THREE.CylinderGeometry(0.065, 0.075, 0.12, 8),
    head: new THREE.SphereGeometry(0.185, 18, 14), nose: new THREE.BoxGeometry(0.045, 0.06, 0.06), brow: new THREE.BoxGeometry(0.075, 0.018, 0.02), eye: new THREE.SphereGeometry(0.028, 8, 6),
    ear: new THREE.ConeGeometry(0.035, 0.09, 4), hair: new THREE.SphereGeometry(0.2, 16, 10, 0, Math.PI * 2, 0, Math.PI * 0.55),
    upper: cap(0.074, 0.22).translate(0, -0.15, 0), fore: cap(0.066, 0.21).translate(0, -0.15, 0), elbow: new THREE.SphereGeometry(0.07, 8, 6), glove: new THREE.SphereGeometry(0.075, 10, 8),
    padPlate: new THREE.SphereGeometry(0.17, 12, 8, 0, Math.PI * 2, 0, Math.PI * 0.6), padSoft: new THREE.SphereGeometry(0.13, 10, 8, 0, Math.PI * 2, 0, Math.PI * 0.55), spike: new THREE.ConeGeometry(0.04, 0.16, 6),
    belt: new THREE.CylinderGeometry(0.205, 0.205, 0.07, 16).scale(1, 1, 0.68), buckle: new THREE.BoxGeometry(0.08, 0.06, 0.02), tabard: new THREE.PlaneGeometry(0.24, 0.46).translate(0, -0.23, 0),
    robe: new THREE.CylinderGeometry(0.21, 0.37, 0.66, 12, 1, true).translate(0, -0.33, 0), cape: new THREE.PlaneGeometry(0.54, 1.02).translate(0, -0.51, 0),
    helm: new THREE.SphereGeometry(0.215, 16, 10, 0, Math.PI * 2, 0, Math.PI * 0.6), guard: new THREE.BoxGeometry(0.035, 0.13, 0.03),
    great: new THREE.CylinderGeometry(0.2, 0.215, 0.32, 14), slit: new THREE.BoxGeometry(0.22, 0.025, 0.02), plume: new THREE.ConeGeometry(0.05, 0.32, 6),
    hood: new THREE.SphereGeometry(0.235, 16, 12, 0, Math.PI * 2, 0, Math.PI * 0.72), hoodTip: new THREE.ConeGeometry(0.09, 0.22, 8),
    hat: new THREE.ConeGeometry(0.2, 0.52, 14), brim: new THREE.CylinderGeometry(0.33, 0.33, 0.025, 20), horn: new THREE.ConeGeometry(0.045, 0.26, 6),
    circlet: new THREE.TorusGeometry(0.19, 0.018, 6, 20), tine: new THREE.CylinderGeometry(0.012, 0.022, 0.2, 5), capTop: new THREE.SphereGeometry(0.205, 14, 8, 0, Math.PI * 2, 0, Math.PI * 0.42),
    feather: new THREE.ConeGeometry(0.03, 0.3, 4), mask: new THREE.BoxGeometry(0.3, 0.11, 0.08), band: new THREE.TorusGeometry(0.19, 0.03, 6, 18),
    snoutHead: new THREE.BoxGeometry(0.3, 0.28, 0.32), snout: new THREE.BoxGeometry(0.17, 0.13, 0.2), fin: new THREE.ConeGeometry(0.06, 0.24, 4), fishHead: new THREE.SphereGeometry(0.24, 14, 12),
    socket: new THREE.SphereGeometry(0.045, 8, 6), beak: new THREE.ConeGeometry(0.06, 0.16, 6),
    blade: new THREE.BoxGeometry(0.065, 0.82, 0.022).translate(0, 0.52, 0), xguard: new THREE.BoxGeometry(0.28, 0.045, 0.06).translate(0, 0.1, 0), grip: new THREE.CylinderGeometry(0.028, 0.028, 0.22, 6),
    pommel: new THREE.SphereGeometry(0.04, 8, 6).translate(0, -0.12, 0), staff: new THREE.CylinderGeometry(0.028, 0.034, 1.6, 6), orb: new THREE.SphereGeometry(0.095, 12, 10),
    prong: new THREE.ConeGeometry(0.025, 0.2, 5), maceHead: new THREE.DodecahedronGeometry(0.13, 0), axeHead: new THREE.BoxGeometry(0.03, 0.22, 0.26).translate(0, 0, 0.1),
    bow: new THREE.TorusGeometry(0.46, 0.022, 5, 22, Math.PI), shield: new THREE.CylinderGeometry(0.32, 0.32, 0.05, 16).rotateX(Math.PI / 2), boss: new THREE.SphereGeometry(0.08, 8, 6),
  });
  // parts made in Blender (parts.js, written by filmer/lab/figure/parts.py) stand in for the ones above of the same
  // name: each keeps the size and the joint of the one it replaces, so nothing that moves them need know
  for (const name of Object.keys(PARTS)) G[name] = part(name);
  return G;
}
const mat = (c, kind = "cloth") => new THREE.MeshStandardMaterial({ color: c, transparent: true, roughness: kind === "metal" ? 0.32 : kind === "leather" ? 0.7 : 0.88, metalness: kind === "metal" ? 0.7 : 0.04 });

// A person facing +Z, about 1.95 tall. o: { armor, trim, skin, hair, eyes, gear, head, weapon, orb, shield, offhand, robe, cape, spikes, mask, scale }
export function humanoid(o) {
  const g = geos(), root = new THREE.Group(), body = new THREE.Group(); root.add(body);
  const gear = o.gear || "mail", metal = gear === "plate" || gear === "mail";
  const armor = mat(o.armor, gear === "plate" ? "metal" : gear === "leather" ? "leather" : "cloth");
  const trim = mat(o.trim, metal ? "metal" : "leather"), skin = mat(o.skin || 0xe0b48c), dark = mat(o.hair || 0x2a2018, "leather");
  const leather = mat(0x4a3424, "leather"), gold = mat(0xd8b048, "metal"), steel = mat(0xd8dde3, "metal"), wood = mat(0x6b4a2b, "leather");
  const eyeM = new THREE.MeshBasicMaterial({ color: o.eyes || 0x1a1410, transparent: true });
  const mats = [armor, trim, skin, dark, eyeM, leather, gold, steel, wood];
  const mk = (geo, m, x, y, z, parent = body) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; parent.add(n); return n; };
  const pair = f => [-1, 1].map(f);
  if (o.moonkin) return moonkin(o, { g, root, body, armor, trim, skin, dark, eyeM, gold, mats, mk, pair });
  // legs: hip → knee (a naga has a serpent's tail instead: its legs are joints that move nothing)
  let tail = null;
  if (o.naga) {
    tail = [[0, 0.82, 0, 0.2], [0, 0.58, -0.05, 0.2], [0, 0.35, -0.15, 0.19], [0, 0.18, -0.35, 0.17], [0, 0.11, -0.6, 0.15], [0, 0.09, -0.85, 0.13], [0, 0.08, -1.08, 0.11], [0, 0.07, -1.28, 0.09], [0, 0.06, -1.45, 0.07], [0, 0.06, -1.6, 0.05]]
      .map(([x, y, z, r], i) => { const n = mk(new THREE.SphereGeometry(r, 10, 8), i % 2 ? skin : dark, x, y, z); n.scale.set(1, 0.85, 1.25); n.userData.z = z; return n; });
  }
  const hips = o.naga ? pair(() => ({ hip: new THREE.Group(), knee: new THREE.Group() })) : pair(s => { const hip = new THREE.Group(); hip.position.set(0.11 * s, 0.95, 0); body.add(hip);
    mk(g.thigh, o.robe ? dark : trim, 0, 0, 0, hip);
    const knee = new THREE.Group(); knee.position.y = -0.43; hip.add(knee); mk(g.knee, metal ? trim : dark, 0, 0, 0.02, knee);
    mk(g.shin, o.robe ? dark : trim, 0, 0, 0, knee); mk(g.cuff, leather, 0, 0, 0, knee); mk(g.boot, leather, 0, 0, 0, knee);
    return { hip, knee }; });
  mk(g.pelvis, o.robe ? armor : dark, 0, 0.97, 0);
  const torso = new THREE.Group(); torso.position.y = 1.05; body.add(torso);
  mk(g.abdomen, gear === "plate" ? trim : armor, 0, 0.12, 0, torso);
  const chest = mk(g.chest, armor, 0, 0.38, 0, torso);
  if (gear === "plate") mk(g.plate, trim, 0, 0.38, 0.1, torso);
  else if (gear === "leather" || gear === "mail") mk(g.strap, leather, 0.02, 0.3, 0.14, torso).rotation.z = 0.55;
  mk(g.belt, leather, 0, 0, 0, torso); mk(g.buckle, gold, 0, 0, 0.13, torso);
  if (gear === "plate") { const tb = mk(g.tabard, armor, 0, -0.02, 0.125, torso); tb.material = tb.material.clone(); tb.material.side = THREE.DoubleSide; tb.material.color.set(o.armor).multiplyScalar(0.85); mats.push(tb.material); }
  let robe = null;
  if (o.robe && !o.naga) { robe = mk(g.robe, armor, 0, 0.02, 0, torso); robe.material = armor.clone(); robe.material.side = THREE.DoubleSide; mats.push(robe.material); }
  if (o.cape) { const cm = mat(o.cape); cm.side = THREE.DoubleSide; mats.push(cm); const cape = mk(g.cape, cm, 0, 0.53, -0.16, torso); cape.castShadow = false; root.userData.cape = cape; }
  // head
  const neck = new THREE.Group(); neck.position.y = 0.57; torso.add(neck);
  mk(g.neck, skin, 0, 0.04, 0, neck);
  const head = new THREE.Group(); head.position.y = 0.2; neck.add(head);
  headgear(o.head || "none", head, { skin, dark, armor, trim, eyeM, gold, steel, mats, mask: o.mask }, mk, g);
  // shoulders and arms: shoulder → elbow → hand
  const arms = pair(s => {
    if (gear === "plate" || gear === "mail") { const p = mk(g.padPlate, trim, 0.3 * s, 0.53, 0, torso); p.scale.set(1.1, 0.85, 1.05);
      if (o.spikes) for (const z of [-0.05, 0.06]) { const sp = mk(g.spike, steel, 0.33 * s, 0.66, z, torso); sp.rotation.z = -0.5 * s; } }
    else mk(g.padSoft, gear === "cloth" ? trim : leather, 0.29 * s, 0.51, 0, torso).scale.set(1, 0.8, 1);
    const sh = new THREE.Group(); sh.position.set(0.31 * s, 0.48, 0); torso.add(sh);
    mk(g.upper, armor, 0, 0, 0, sh);
    const el = new THREE.Group(); el.position.y = -0.31; sh.add(el); mk(g.elbow, metal ? trim : armor, 0, 0, 0, el);
    mk(g.fore, gear === "cloth" ? armor : trim, 0, 0, 0, el); mk(g.glove, leather, 0, -0.31, 0, el);
    const hand = new THREE.Group(); hand.position.y = -0.33; el.add(hand);
    return { sh, el, hand }; });
  // what they carry
  let glow = null;
  const w = weapon(o.weapon, { steel, wood, gold, mats, orb: o.orb }, mk, g);
  if (w) { if (o.weapon === "bow") arms[0].hand.add(w); else arms[1].hand.add(w); glow = w.userData.glow || null; }
  if (o.offhand) { const w2 = weapon(o.weapon, { steel, wood, gold, mats }, mk, g); arms[0].hand.add(w2); }
  if (o.wings) {                                                   // a demon's bat wings from the shoulder blades
    const wm = mat(o.trim, "leather"); wm.side = THREE.DoubleSide; mats.push(wm);
    const sh = new THREE.Shape(); sh.moveTo(0, 0); sh.lineTo(0.5, 0.55); sh.lineTo(1.25, 0.75); sh.lineTo(1.1, 0.2); sh.lineTo(1.2, -0.35); sh.lineTo(0.8, -0.1); sh.lineTo(0.6, -0.6); sh.lineTo(0.3, -0.2); sh.lineTo(0, -0.3); sh.lineTo(0, 0);
    root.userData.wings = [-1, 1].map(s => { const w = new THREE.Group(); w.position.set(0.1 * s, 0.42, -0.14); torso.add(w); const m0 = mk(new THREE.ShapeGeometry(sh), wm, 0, 0, 0, w); m0.scale.x = s; w.rotation.y = 0.5 * s; return { w, s }; });
  }
  if (o.shield) { const sh = new THREE.Group(); mk(g.shield, trim, 0, 0, 0, sh); mk(g.boss, gold, 0, 0, 0.04, sh); sh.position.set(-0.06, 0.02, 0.08); sh.rotation.y = -Math.PI / 2; arms[0].hand.add(sh); }
  const S = o.scale || 1; root.scale.setScalar(S);
  if (o.bulk) body.scale.set(o.bulk, 1, o.bulk);
  const rig = { root, body, torso, chest, head, neck, legs: hips, arms, robe, tail, mats, glow, base: mats.map(m => m.color.clone()), kind: "humanoid", height: 2.0 * S };
  rig.pose = st => humanoidPose(rig, st);
  return rig;
}
// A moonkin: a humanoid's joints (so it moves and casts as one), in a barrel of feathers in tiers, a mantle of them
// over the shoulders, shaggy thighs on taloned feet, a fringe of long feathers behind each forearm and a fist of
// claws; the head broad, a pale disc about each eye, horns sweeping out and back and a tuft over each eye.
function moonkin(o, { g, root, body, armor, trim, skin, dark, eyeM, gold, mats, mk, pair }) {
  const horn = mat(0xd8cbb0, "leather"), claw = mat(0x2a2420, "leather"); mats.push(horn, claw);
  const hips = pair(s => { const hip = new THREE.Group(); hip.position.set(0.13 * s, 0.85, 0); body.add(hip);   // short legs
    mk(g.moonkinThigh, armor, 0, 0, 0, hip);
    const knee = new THREE.Group(); knee.position.y = -0.36; hip.add(knee);
    mk(g.shin, trim, 0, 0, 0, knee).scale.set(0.95, 1, 0.95); mk(g.moonkinTalon, claw, 0, 0, 0, knee);
    return { hip, knee }; });
  mk(g.pelvis, trim, 0, 0.88, 0);
  const torso = new THREE.Group(); torso.position.y = 0.97; body.add(torso);
  const chest = mk(g.moonkinChest, armor, 0, 0.38, 0, torso);
  mk(g.moonkinBelly, skin, 0, 0.25, 0.3, torso);
  mk(g.moonkinMantle, trim, 0, 0.6, 0, torso);
  const neck = new THREE.Group(); neck.position.set(0, 0.5, 0.05); torso.add(neck);
  const head = new THREE.Group(); head.position.y = 0.2; neck.add(head);
  mk(g.moonkinHead, armor, 0, 0, 0, head);
  mk(g.moonkinFace, skin, 0, 0, 0, head);
  const pu = new THREE.MeshBasicMaterial({ color: 0x0a0806, transparent: true }); mats.push(pu);
  for (const s of [-1, 1]) {
    mk(g.eye, eyeM, 0.085 * s, 0.03, 0.215, head).scale.setScalar(2.1); mk(g.eye, pu, 0.085 * s, 0.03, 0.265, head).scale.set(1, 1, 0.5);
    const h = mk(g.moonkinHorn, horn, 0.15 * s, 0.12, -0.03, head); h.scale.x = s;
    const t = mk(g.moonkinTuft, dark, 0.06 * s, 0.1, 0.17, head); t.scale.x = s;
  }
  const b = mk(g.beak, gold, 0, -0.05, 0.23, head); b.rotation.x = Math.PI / 2 + 0.3;
  const arms = pair(s => {
    const sh = new THREE.Group(); sh.position.set(0.33 * s, 0.48, 0); torso.add(sh);
    mk(g.upper, armor, 0, 0, 0, sh).scale.set(1.25, 1, 1.25);
    const el = new THREE.Group(); el.position.y = -0.31; sh.add(el);
    mk(g.fore, armor, 0, 0, 0, el).scale.set(1.15, 1, 1.15); mk(g.moonkinWing, trim, 0, 0, 0, el); mk(g.moonkinHand, claw, 0, 0, 0, el);
    const hand = new THREE.Group(); hand.position.y = -0.33; el.add(hand);
    return { sh, el, hand }; });
  const S = o.scale || 1; root.scale.setScalar(S);
  if (o.bulk) body.scale.set(o.bulk, 1, o.bulk);
  const rig = { root, body, torso, chest, head, neck, legs: hips, arms, robe: null, mats, glow: null, base: mats.map(m => m.color.clone()), kind: "humanoid", height: 2.0 * S };
  rig.pose = st => humanoidPose(rig, st);
  return rig;
}
function headgear(kind, head, m, mk, g) {
  const face = (skin, eyes = true) => {
    mk(g.head, skin, 0, 0, 0, head).scale.set(1, 1.08, 1);
    if (eyes) { mk(g.eye, m.eyeM, -0.065, 0.02, 0.165, head); mk(g.eye, m.eyeM, 0.065, 0.02, 0.165, head);
      mk(g.brow, m.dark, -0.065, 0.065, 0.17, head); mk(g.brow, m.dark, 0.065, 0.065, 0.17, head); mk(g.nose, skin, 0, -0.02, 0.185, head);
      const lip = mat(skin.color.clone().multiplyScalar(0.55)); m.mats.push(lip); mk(g.brow, lip, 0, -0.085, 0.152, head).scale.set(0.7, 0.8, 1); }   // a mouth
  };
  if (kind === "snout") {                                         // a dog-like head
    mk(g.snoutHead, m.skin, 0, 0, 0.02, head); mk(g.snout, m.dark, 0, -0.05, 0.22, head);
    mk(g.eye, m.eyeM, -0.08, 0.05, 0.17, head); mk(g.eye, m.eyeM, 0.08, 0.05, 0.17, head);
    for (const s of [-1, 1]) { const e = mk(g.ear, m.skin, 0.11 * s, 0.19, -0.02, head); e.scale.set(1.3, 1.6, 1); }
    return;
  }
  if (kind === "fish") {
    mk(g.fishHead, m.skin, 0, 0.02, 0.02, head).scale.set(1, 1.1, 1.05);
    for (const s of [-1, 1]) { mk(g.eye, m.eyeM, 0.12 * s, 0.07, 0.17, head).scale.setScalar(1.8); const f = mk(g.fin, m.dark, 0.2 * s, 0.05, -0.05, head); f.rotation.z = -1.2 * s; }
    mk(g.fin, m.dark, 0, 0.28, -0.04, head).scale.set(1, 1.3, 2.4);
    const mo = new THREE.MeshBasicMaterial({ color: 0x0a0806, transparent: true }); m.mats.push(mo);    // the wide mouth under the eyes
    mk(g.fishMouth || g.slit, mo, 0, 0.02, 0.02, head).scale.set(1, 1.1, 1.05);
    return;
  }
  if (kind === "owl") {
    mk(g.head, m.skin, 0, 0, 0, head).scale.set(1.25, 1.1, 1.15);
    const pu = new THREE.MeshBasicMaterial({ color: 0x0a0806, transparent: true }); m.mats.push(pu);
    for (const s of [-1, 1]) { const e = mk(g.eye, m.eyeM, 0.08 * s, 0.03, 0.19, head); e.scale.setScalar(2.4); mk(g.eye, pu, 0.08 * s, 0.03, 0.245, head).scale.set(1, 1, 0.5);   // and a pupil in each
      const t = mk(g.ear, m.dark, 0.13 * s, 0.24, 0, head); t.scale.set(1.2, 2, 1); }
    const b = mk(g.beak, m.gold, 0, -0.05, 0.23, head); b.rotation.x = Math.PI / 2 + 0.3;
    return;
  }
  if (kind === "skull") {
    mk(g.head, m.skin, 0, 0, 0, head).scale.set(0.95, 1.08, 1);
    const sock = new THREE.MeshBasicMaterial({ color: 0x0a0806, transparent: true }); m.mats.push(sock);
    mk(g.socket, sock, -0.065, 0.02, 0.15, head); mk(g.socket, sock, 0.065, 0.02, 0.15, head);
    mk(g.eye, m.eyeM, -0.065, 0.02, 0.17, head).scale.setScalar(0.6); mk(g.eye, m.eyeM, 0.065, 0.02, 0.17, head).scale.setScalar(0.6);
    return;
  }
  if (kind === "troll") {                                         // long-faced, a great nose, tusks up out of the jaw, long ears, a tall crest of hair
    mk(g.head, m.skin, 0, 0, 0.02, head).scale.set(0.95, 1.12, 1.18);
    mk(g.head, m.skin, 0, -0.1, 0.07, head).scale.set(0.8, 0.55, 1.05);
    mk(g.eye, m.eyeM, -0.07, 0.04, 0.19, head); mk(g.eye, m.eyeM, 0.07, 0.04, 0.19, head);
    mk(g.brow, m.dark, -0.07, 0.085, 0.2, head).scale.set(1.3, 1.6, 1); mk(g.brow, m.dark, 0.07, 0.085, 0.2, head).scale.set(1.3, 1.6, 1);
    mk(g.nose, m.skin, 0, -0.01, 0.235, head).scale.set(1.4, 1.8, 1.8);
    const tusk = mat(0xf0e8d0); m.mats.push(tusk);
    for (const s of [-1, 1]) { const t = mk(new THREE.ConeGeometry(0.022, 0.16, 6), tusk, 0.075 * s, -0.1, 0.22, head); t.rotation.set(-0.3, 0, -0.25 * s);
      const e = mk(g.ear, m.skin, 0.2 * s, 0.04, -0.02, head); e.scale.set(1.2, 3.2, 1); e.rotation.z = -1.25 * s; }
    for (let k = 0; k < 5; k++) { const c = mk(new THREE.ConeGeometry(0.04, 0.22 - Math.abs(k - 2) * 0.03, 5), m.dark, 0, 0.2 + Math.cos((k - 2) * 0.45) * 0.02, 0.1 - k * 0.075, head); c.rotation.x = -0.3 - k * 0.22; }
    return;
  }
  face(m.skin);
  if (kind === "tricorn") {                                        // a captain's hat, its brim turned up on three sides
    mk(g.hair, m.dark, 0, 0.0, -0.02, head);
    mk(new THREE.CylinderGeometry(0.16, 0.2, 0.14, 12), m.armor, 0, 0.19, -0.01, head);
    for (let k = 0; k < 3; k++) { const a = k / 3 * Math.PI * 2, side = mk(new THREE.BoxGeometry(0.34, 0.12, 0.03), m.armor, Math.sin(a) * 0.2, 0.17, Math.cos(a) * 0.2 - 0.01, head); side.rotation.y = a; side.rotateX(-0.45); }
    mk(g.feather, m.gold, -0.14, 0.27, -0.1, head).rotation.z = 0.9;
  }
  if (kind === "none" || kind === "bandana" || kind === "antlers" || kind === "cap") mk(g.hair, m.dark, 0, 0.02, -0.01, head);
  if (kind === "helm") { mk(g.helm, m.trim, 0, 0.02, 0, head); mk(g.guard, m.trim, 0, 0.0, 0.2, head); }
  else if (kind === "greathelm") { mk(g.great, m.trim, 0, 0.03, 0, head); const sl = new THREE.MeshBasicMaterial({ color: 0x0a0806, transparent: true }); m.mats.push(sl); mk(g.slit, sl, 0, 0.04, 0.205, head); mk(g.plume, m.armor, 0, 0.32, -0.02, head); }
  else if (kind === "hood") { const hd = mk(g.hood, m.armor, 0, 0.03, -0.03, head); hd.rotation.x = -0.25; const tp = mk(g.hoodTip, m.armor, 0, 0.05, -0.24, head); tp.rotation.x = -1.9; }
  else if (kind === "hat") { mk(g.brim, m.armor, 0, 0.12, 0, head); const h = mk(g.hat, m.armor, 0, 0.38, -0.03, head); h.rotation.x = -0.15; mk(g.hair, m.dark, 0, 0.0, -0.02, head); }
  else if (kind === "horns") { const hd = mk(g.hood, m.armor, 0, 0.03, -0.03, head); hd.rotation.x = -0.25; for (const s of [-1, 1]) { const hn = mk(g.horn, m.trim, 0.13 * s, 0.2, -0.02, head); hn.rotation.z = -0.6 * s; hn.rotation.x = -0.3; } }
  else if (kind === "antlers") { const c = mk(g.circlet, m.gold, 0, 0.09, 0, head); c.rotation.x = Math.PI / 2; for (const s of [-1, 1]) for (let k = 0; k < 3; k++) { const t = mk(g.tine, m.trim, (0.12 + k * 0.05) * s, 0.2 + k * 0.06, -0.02, head); t.rotation.z = (-0.5 - k * 0.25) * s; } }
  else if (kind === "cap") { mk(g.capTop, m.armor, 0, 0.04, 0, head); const f = mk(g.feather, m.gold, 0.12, 0.2, -0.08, head); f.rotation.z = -0.6; f.rotation.x = -0.5; }
  else if (kind === "bandana") { const mm = mat(0xa02020); m.mats.push(mm); mk(g.mask, mm, 0, -0.07, 0.11, head); const b = mk(g.band, mm, 0, 0.09, 0, head); b.rotation.x = Math.PI / 2; }
  if (m.mask) mk(g.mask, m.dark, 0, -0.07, 0.11, head);
}
function weapon(kind, m, mk, g) {
  if (!kind) return null;
  const w = new THREE.Group();
  if (kind === "sword" || kind === "dagger") {
    const k = kind === "dagger" ? 0.5 : 1;
    const b = mk(g.blade, m.steel, 0, 0, 0, w); b.scale.y = k; b.position.y = (1 - k) * -0.1;
    mk(g.xguard, m.gold, 0, 0, 0, w); mk(g.grip, m.wood, 0, 0, 0, w); mk(g.pommel, m.gold, 0, 0, 0, w);
    w.rotation.x = Math.PI / 2;
  } else if (kind === "mace" || kind === "axe") {
    const st = mk(g.staff, m.wood, 0, 0.25, 0, w); st.scale.y = 0.45;
    if (kind === "mace") { mk(g.maceHead, m.steel, 0, 0.62, 0, w); for (let k = 0; k < 4; k++) { const p = mk(g.prong, m.steel, Math.cos(k * 1.57) * 0.11, 0.62, Math.sin(k * 1.57) * 0.11, w); p.rotation.z = Math.cos(k * 1.57) * -1.57; p.rotation.x = Math.sin(k * 1.57) * 1.57; } }
    else mk(g.axeHead, m.steel, 0, 0.56, 0, w);
    w.rotation.x = Math.PI / 2;
  } else if (kind === "staff") {
    mk(g.staff, m.wood, 0, 0.2, 0, w);
    for (let k = 0; k < 3; k++) { const p = mk(g.prong, m.gold, Math.cos(k * 2.1) * 0.07, 1.0, Math.sin(k * 2.1) * 0.07, w); p.rotation.z = Math.cos(k * 2.1) * -0.5; p.rotation.x = Math.sin(k * 2.1) * 0.5; }
    const om = new THREE.MeshBasicMaterial({ color: m.orb || 0xffffff, transparent: true }); m.mats.push(om); mk(g.orb, om, 0, 1.06, 0, w);
    const glow = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex(), color: m.orb || 0xffffff, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false, opacity: 0.75 }));
    glow.position.y = 1.06; glow.scale.setScalar(0.6); w.add(glow); m.mats.push(glow.material); w.userData.glow = glow;
  } else if (kind === "bow") { const bw = mk(g.bow, m.wood, 0, 0, 0, w); bw.rotation.y = Math.PI / 2; }
  return w;
}
function humanoidPose(rig, { walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, dir = 1, sit = 0, t = 0 }) {
  const dn = down ? fall * fall * (3 - 2 * fall) : 0;              // falling over, eased
  const sw = Math.sin(phase) * 0.65 * walk;
  const [L, R] = rig.legs, [aL, aR] = rig.arms;
  L.hip.rotation.x = -sw; R.hip.rotation.x = sw;
  L.knee.rotation.x = Math.max(0, Math.sin(phase + 1.5)) * 1.1 * walk + 0.04; R.knee.rotation.x = Math.max(0, Math.sin(phase + 1.5 + Math.PI)) * 1.1 * walk + 0.04;
  let sL = sw * 0.6, sR = -sw * 0.6, eL = -0.2 - walk * 0.3, eR = -0.2 - walk * 0.3, zL = 0.07, zR = -0.07, twist = 0, lean = 0;
  if (!walk) { sL = Math.sin(t * 1.6) * 0.04; sR = -sL; }
  if (act === "swing") { if (f < 0.35) { const k = f / 0.35; sR = lerp(0, -2.7, k); eR = lerp(-0.2, -1.3, k); } else { const k = Math.min(1, (f - 0.35) / 0.3); sR = lerp(-2.7, 0.3, k); eR = lerp(-1.3, -0.1, k); } twist = Math.sin(f * Math.PI) * 0.45; }
  else if (act === "cast") { const k = Math.sin(f * Math.PI); sR = -1.3 * k - 0.1; eR = -0.5 * k - 0.15; sL = -1.1 * k; eL = -0.6 * k - 0.15; zL = 0.07 + k * 0.3; zR = -0.07 - k * 0.3; }
  else if (act === "shoot") { const k = Math.sin(Math.min(1, f * 1.5) * Math.PI / 2); sL = -1.55 * k; eL = -0.05; sR = -1.45 * k; eR = -1.8 * k; twist = -0.45 * k; }
  else if (act === "hurt") lean = Math.sin(f * Math.PI) * 0.18;
  aL.sh.rotation.x = sL; aR.sh.rotation.x = sR; aL.el.rotation.x = eL; aR.el.rotation.x = eR; aL.sh.rotation.z = zL; aR.sh.rotation.z = zR;
  rig.torso.rotation.y = twist; rig.torso.rotation.x = -lean + walk * 0.06;
  rig.chest.scale.y = 1 + Math.sin(t * 1.6) * 0.012;
  rig.head.rotation.y = Math.sin(t * 0.4) * 0.12 * (1 - walk);
  if (rig.robe) rig.robe.rotation.x = sw * 0.12;
  if (rig.tail) rig.tail.forEach((n, i) => { n.position.x = Math.sin(t * (walk ? 7 : 1.8) + phase - i * 0.7) * (0.02 + walk * 0.07) * i; });
  rig.body.rotation.x = -Math.PI / 2 * 0.95 * dn * dir; rig.body.position.y = 0.22 * dn;       // dir -1: onto the face
  if (sit && !down) {                                              // sitting on the ground, knees up
    for (const leg of rig.legs) { leg.hip.rotation.x = lerp(leg.hip.rotation.x, -1.5, sit); leg.knee.rotation.x = lerp(leg.knee.rotation.x, 1.7, sit); }
    rig.body.position.y = -0.5 * sit; rig.torso.rotation.x = 0.12 * sit;
  }
  if (rig.root.userData.wings) for (const { w, s } of rig.root.userData.wings) w.rotation.y = (0.5 + Math.sin(t * (act ? 8 : 1.5)) * (act ? 0.45 : 0.15)) * s;
  if (rig.root.userData.cape) rig.root.userData.cape.rotation.x = 0.12 + walk * 0.4 + Math.sin(t * 3) * 0.04;
}

// Four legs (or eight). o: { color, shape: wolf|cat|bear|stag|seal|spider, scale, ghost }
const SHAPES = {
  wolf: { body: [0.48, 0.42, 1.0], leg: 0.36, legR: 0.075, head: [0.32, 0.29, 0.38], snout: [0.17, 0.14, 0.24], ears: "point", tail: 0.55, neckY: 0.86 },
  cat: { body: [0.4, 0.38, 1.25], leg: 0.3, legR: 0.075, head: [0.28, 0.25, 0.28], snout: [0.14, 0.1, 0.09], ears: "cat", tail: 1, neckY: 0.74, kit: "cat" },
  cheetah: { body: [0.36, 0.36, 1.1], leg: 0.52, legR: 0.062, head: [0.26, 0.23, 0.26], snout: [0.13, 0.1, 0.09], ears: "cat", tail: 0.95, neckY: 0.98, kit: "cat", spots: true },
  bear: { body: [0.82, 0.72, 1.25], leg: 0.36, legR: 0.13, head: [0.46, 0.4, 0.42], snout: [0.22, 0.17, 0.18], ears: "round", tail: 0.1, neckY: 1.0, hump: true },
  stag: { body: [0.44, 0.44, 1.0], leg: 0.62, legR: 0.055, head: [0.22, 0.24, 0.36], snout: [0.12, 0.12, 0.14], ears: "point", tail: 0.15, neckY: 1.28, antlers: true },
  seal: { body: [0.6, 0.44, 1.5], leg: 0.1, legR: 0.09, head: [0.34, 0.3, 0.34], snout: [0.17, 0.13, 0.13], ears: null, tail: 0, neckY: 0.44, kit: "seal" },
};
export function beast(o) {
  if (o.shape === "spider") return spider(o);
  const own = { fish, crab, lobster: crab, toad, snake, worm }[o.shape];
  if (own) return own(o);
  const P = SHAPES[o.shape] || SHAPES.wolf, root = new THREE.Group(), body = new THREE.Group(); root.add(body);
  const fur = new THREE.MeshStandardMaterial({ color: o.color, roughness: 0.85, flatShading: true, transparent: true });
  const dark = new THREE.MeshStandardMaterial({ color: new THREE.Color(o.color).multiplyScalar(0.5), roughness: 0.9, transparent: true });
  const eyeM = new THREE.MeshBasicMaterial({ color: o.ghost ? 0xd8f4ff : 0xffd23c, transparent: true });
  const horn = new THREE.MeshStandardMaterial({ color: 0xd8cbb0, roughness: 0.6, transparent: true });
  if (o.ghost) for (const m of [fur, dark]) { m.emissive = new THREE.Color(0x4aa8ff); m.emissiveIntensity = 0.7; }
  const mk = (geo, m, x, y, z, parent = body) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; parent.add(n); return n; };
  const lh = P.leg + 0.16, [bw, bh, bl] = P.body, g = geos(), extra = [];      // a beast's parts are one unit big (parts.js), and sized here
  const cat = P.kit === "cat", seal = P.kit === "seal", trunkY = seal ? bh * 0.5 : lh + bh * 0.35;   // a cat's and a seal's own parts
  mk(cat ? g.catTrunk : seal ? g.sealBody : g.beastTrunk, fur, 0, trunkY, 0).scale.set(bw, bh, bl);
  if (P.spots) { const sm = new THREE.MeshStandardMaterial({ color: 0x2a1e12, roughness: 0.9, flatShading: true, transparent: true }); mk(g.cheetahSpots, sm, 0, trunkY, 0).scale.set(bw, bh, bl); extra.push(sm); }
  if (P.hump) mk(g.beastHump, fur, 0, lh + bh * 0.75, bl * 0.18).scale.setScalar(bh * 0.45);
  const neck = new THREE.Group(); neck.position.set(0, P.neckY, seal ? bl * 0.42 : bl / 2 + 0.02); body.add(neck);
  if (P.neckY - (lh + bh * 0.35) > 0.25) { const len = P.neckY - (lh + bh * 0.35); const nk = mk(new THREE.CylinderGeometry(0.08, 0.12, len + 0.1, 8), fur, 0, -len / 2, -0.05, neck); nk.rotation.x = 0.35; }
  const [hw, hh, hl] = P.head, [sw, sh, sl] = P.snout;
  mk(cat ? g.catHead : seal ? g.sealHead : g.beastHead, fur, 0, 0.04, hl * 0.4, neck).scale.set(hw, hh, hl);
  mk(cat ? g.catMuzzle : seal ? g.sealMuzzle : g.beastSnout, cat || seal ? fur : dark, 0, cat ? -0.03 : -0.02, hl * 0.4 + hl / 2 + sl / 2 - (cat || seal ? 0.05 : 0.02), neck).scale.set(sw, sh, sl);
  if (cat || seal) mk(new THREE.SphereGeometry(0.03, 6, 4), dark, 0, (cat ? -0.03 : -0.02) + sh * 0.3, hl * 0.4 + hl / 2 + sl - 0.05, neck).scale.set(1.3, 0.8, 0.8);   // the nose
  if (seal) mk(g.sealWhiskers, dark, 0, -0.04, hl * 0.4 + hl / 2 + sl * 0.6 - 0.05, neck);
  for (const s of [-1, 1]) {
    mk(new THREE.SphereGeometry(0.032, 8, 6), eyeM, hw * 0.32 * s, hh * 0.22, hl * 0.4 + hl / 2, neck);
    if (P.ears === "point") mk(g.beastEar, dark, hw * 0.3 * s, hh / 2 + 0.07, hl * 0.25, neck);
    else if (P.ears === "round") mk(g.beastEarRound, dark, hw * 0.38 * s, hh / 2 + 0.02, hl * 0.2, neck);
    else if (P.ears === "cat") { const e = mk(g.catEar, dark, hw * 0.3 * s, hh * 0.38, hl * 0.25, neck); e.rotation.set(-0.15, 0.25 * s, -0.3 * s); e.scale.setScalar(hw / 0.32); }
    if (P.antlers) for (let k = 0; k < 3; k++) { const t = mk(g.tine, horn, (0.08 + k * 0.06) * s, hh / 2 + 0.12 + k * 0.1, hl * 0.2 - k * 0.04, neck); t.rotation.z = (-0.5 - k * 0.3) * s; t.rotation.x = -0.3; t.scale.setScalar(1.4); }
  }
  const legs = [[-1, 1], [1, 1], [-1, -1], [1, -1]].map(([sx, sz]) => { const l = new THREE.Group(); body.add(l);
    if (seal) { l.position.set(sz > 0 ? bw * 0.4 * sx : 0.07 * sx, sz > 0 ? 0.18 : 0.07, sz > 0 ? bl * 0.16 : -bl * 0.47); mk(sz > 0 ? g.sealFlipper : g.sealFlipperRear, fur, 0, 0, 0, l).scale.x = sx; return l; }   // flippers
    l.position.set(bw * 0.36 * sx, lh, bl * 0.36 * sz); mk(P.stub ? g.beastStub : g.beastLeg, dark, 0, 0, 0, l).scale.set(P.stub ? P.legR * sx : P.legR, P.leg + P.legR * 2, P.legR); return l; });
  const tail = new THREE.Group(); tail.position.set(0, lh + bh * 0.5, -bl / 2); body.add(tail);
  if (cat) mk(g.catTail, fur, 0, 0, 0, tail).scale.setScalar(P.tail);
  else if (seal) {}
  else if (P.tail > 0.12) { const tl = mk(g.beastTail, dark, 0, P.tail * 0.2, -P.tail * 0.45, tail); tl.scale.y = P.tail; tl.rotation.x = -1.1; }
  else mk(g.beastEarRound, dark, 0, 0, 0, tail);
  const mats = [fur, dark, eyeM, horn, ...extra];
  if (o.ghost) for (const m of mats) m.opacity = 0.55;
  const S = o.scale || 1; root.scale.setScalar(S);
  const rig = { root, body, neck, legs, tail, mats, base: mats.map(m => m.color.clone()), kind: "beast", height: (P.neckY + hh / 2 + 0.1) * S, ghost: !!o.ghost };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, dir = 1, sit = 0, t = 0 }) => {
    const s = Math.sin(phase * 1.3) * 0.6 * walk, dn = down ? fall * fall * (3 - 2 * fall) : 0;
    legs[0].rotation.x = s; legs[3].rotation.x = s; legs[1].rotation.x = -s; legs[2].rotation.x = -s;
    const bite = act === "swing" || act === "cast" ? Math.sin(f * Math.PI) : 0;
    neck.rotation.x = -bite * 0.6 + Math.sin(t * 2) * 0.04;
    neck.position.z = bl / 2 + 0.02 + bite * 0.25;
    tail.rotation.y = Math.sin(t * 4) * 0.4;
    body.rotation.z = Math.PI / 2 * 0.95 * dn * dir; body.position.y = down ? -0.2 * dn : Math.abs(s) * 0.05 - P.leg * 0.75 * sit;
    if (seal) body.rotation.x = Math.sin(phase * 1.3) * 0.06 * walk;   // a seal heaves itself along
    if (sit && !down && !seal) legs.forEach((l, i) => { l.rotation.x = (i < 2 ? -1.35 : 1.35) * sit; });   // lying down, legs folded
  };
  return rig;
}
function spider(o) {
  const root = new THREE.Group(), body = new THREE.Group(); root.add(body);
  const shell = new THREE.MeshStandardMaterial({ color: o.color, roughness: 0.5, flatShading: true, transparent: true });
  const dark = new THREE.MeshStandardMaterial({ color: new THREE.Color(o.color).multiplyScalar(0.45), roughness: 0.6, transparent: true });
  const eyeM = new THREE.MeshBasicMaterial({ color: 0xff3030, transparent: true });
  const mk = (geo, m, x, y, z, parent = body) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; parent.add(n); return n; };
  const g = geos();
  mk(g.spiderBody, shell, 0, 0.6, -0.4).scale.set(1, 0.85, 1.15);
  const front = new THREE.Group(); front.position.set(0, 0.55, 0.15); body.add(front);
  mk(g.spiderHead, dark, 0, 0, 0, front);
  for (const s of [-1, 1]) for (let k = 0; k < 2; k++) mk(new THREE.SphereGeometry(0.035, 6, 5), eyeM, (0.06 + k * 0.06) * s, 0.08 + k * 0.03, 0.21, front);
  const up = g.spiderUp, low = g.spiderLow;
  const legs = [];
  for (const s of [-1, 1]) for (let k = 0; k < 4; k++) {
    const hip = new THREE.Group(); hip.position.set(0.18 * s, 0.55, 0.22 - k * 0.15); hip.rotation.y = (-0.6 + k * 0.4) * s; body.add(hip);
    const a = new THREE.Group(); a.rotation.z = -1.0 * s; hip.add(a); mk(up, dark, 0, 0, 0, a);
    const b = new THREE.Group(); b.position.y = 0.5; b.rotation.z = 1.9 * s; a.add(b); mk(low, dark, 0, 0, 0, b);
    legs.push({ a, s, k });
  }
  const mats = [shell, dark, eyeM];
  const S = o.scale || 1; root.scale.setScalar(S);
  const rig = { root, body, legs, mats, base: mats.map(m => m.color.clone()), kind: "beast", height: 1.1 * S };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1 }) => {
    const dn = down ? fall * fall * (3 - 2 * fall) : 0;
    for (const l of legs) l.a.rotation.x = Math.sin(phase * 2 + l.k * 1.6 + (l.s > 0 ? Math.PI : 0)) * 0.35 * walk;
    front.rotation.x = act ? -Math.sin(f * Math.PI) * 0.5 : 0;
    body.rotation.z = Math.PI * 0.95 * dn; body.position.y = 0.9 * dn;
  };
  return rig;
}

export function blob(opts) {
  if (opts.form === "crystal") return crystal(opts);
  if (opts.form === "wisp") return wisp(opts);
  const root = new THREE.Group(), body = new THREE.Group(); root.add(body);
  const m = new THREE.MeshStandardMaterial({ color: opts.color, roughness: 0.25, metalness: 0.1, transparent: true, opacity: 0.88, emissive: new THREE.Color(opts.color).multiplyScalar(0.25), flatShading: true });
  const eyeM = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true });
  const core = new THREE.Mesh(new THREE.IcosahedronGeometry(0.62, 1), m); core.position.y = 0.65; core.castShadow = true; body.add(core);
  for (const x of [-0.18, 0.18]) { const e = new THREE.Mesh(new THREE.SphereGeometry(0.06, 8, 6), eyeM); e.position.set(x, 0.85, 0.52); body.add(e); }
  const S = opts.scale || 1; root.scale.setScalar(S);
  const rig = { root, body, core, mats: [m, eyeM], base: [m.color.clone(), eyeM.color.clone()], kind: "blob", height: 1.35 * S };
  rig.pose = ({ walk = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const sq = Math.sin(t * (walk ? 9 : 3)) * (walk ? 0.12 : 0.05) + (act === "swing" ? Math.sin(f * Math.PI) * 0.3 : 0);
    core.scale.set(1 + sq * 0.5, 1 - sq, 1 + sq * 0.5);
    body.position.y = down ? -0.4 * fall : 0; body.scale.y = down ? 1 - 0.65 * fall : 1;
  };
  return rig;
}

// ---------------------------------------------------------------- creatures of their own shape
// fish, crabs and lobsters, toads, snakes, great worms (beasts), and crystals and drowned spirits (oozes'
// kind). Each gives mats [main, dark, ...] coloured by the replay from its colors, and pose() as the others.
const smat = (c, o = {}) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.6, flatShading: true, transparent: true, ...o });
function kit(o) {
  const root = new THREE.Group(), body = new THREE.Group(); root.add(body);
  const mk = (geo, m, x, y, z, parent = body) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; parent.add(n); return n; };
  return { root, body, mk, S: o.scale || 1 };
}
const eased = (down, fall) => down ? fall * fall * (3 - 2 * fall) : 0;
function finish(root, S, rig) { root.scale.setScalar(S); rig.base = rig.mats.map(m => m.color.clone()); return rig; }

// a fish swimming a little above the ground: a deep body, a forked tail, fins and a jaw of teeth
function fish(o) {
  const { root, body, mk, S } = kit(o), skin = smat(o.color, { roughness: 0.35, metalness: 0.2 }), fin = smat(new THREE.Color(o.color).multiplyScalar(0.55), { side: THREE.DoubleSide });
  const eyeM = new THREE.MeshBasicMaterial({ color: 0xffe27a, transparent: true }), tooth = smat(0xf2ecd8);
  body.position.y = 0.8;
  mk(new THREE.SphereGeometry(0.4, 14, 10), skin, 0, 0, 0).scale.set(0.62, 0.95, 1.45);
  mk(new THREE.SphereGeometry(0.4, 12, 8, 0, Math.PI * 2, Math.PI * 0.5, Math.PI * 0.5), fin, 0, -0.04, 0.05).scale.set(0.55, 0.6, 1.3);   // a pale belly
  const jaw = new THREE.Group(); jaw.position.set(0, -0.12, 0.42); body.add(jaw);
  mk(new THREE.SphereGeometry(0.2, 10, 6, 0, Math.PI * 2, Math.PI * 0.5, Math.PI * 0.5), skin, 0, 0.04, 0.05, jaw).scale.set(1, 0.7, 1.4);
  for (let k = 0; k < 5; k++) { const a = (k / 4 - 0.5) * 2.2; const t = mk(new THREE.ConeGeometry(0.025, 0.09, 4), tooth, Math.sin(a) * 0.15, 0.05, 0.08 + Math.cos(a) * 0.17, jaw); }
  for (let k = 0; k < 5; k++) { const a = (k / 4 - 0.5) * 2.2; const t = mk(new THREE.ConeGeometry(0.025, 0.09, 4), tooth, Math.sin(a) * 0.15, -0.05, 0.5 + Math.cos(a) * 0.1); t.rotation.x = Math.PI; }
  for (const s of [-1, 1]) {
    mk(new THREE.SphereGeometry(0.06, 8, 6), eyeM, 0.19 * s, 0.1, 0.36);
    const pf = mk(new THREE.ConeGeometry(0.12, 0.3, 3), fin, 0.24 * s, -0.12, 0.12); pf.rotation.set(1.2, 0, 1.1 * s); pf.scale.z = 0.2;
  }
  const dorsal = mk(new THREE.ConeGeometry(0.2, 0.45, 3), fin, 0, 0.42, -0.05); dorsal.rotation.x = -0.6; dorsal.scale.z = 0.25;
  const tail = new THREE.Group(); tail.position.set(0, 0, -0.55); body.add(tail);
  for (const s of [-1, 1]) { const t = mk(new THREE.ConeGeometry(0.16, 0.5, 3), fin, 0, 0.17 * s, -0.2, tail); t.rotation.x = -Math.PI / 2 + 0.7 * s; t.scale.x = 0.25; }
  const mats = [skin, fin, eyeM, tooth];
  const rig = { root, body, mats, kind: "beast", height: 1.35 * S, colors: [0x3a6a8a, 0x5a7a4a, 0x8a4a4a, 0x6a6a8a, 0x2a5a6a] };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), bite = act ? Math.sin(f * Math.PI) : 0;
    tail.rotation.y = Math.sin(t * (walk ? 11 : 4) + phase) * (0.25 + walk * 0.35) * (1 - dn);
    body.rotation.y = -tail.rotation.y * 0.15;
    jaw.rotation.x = bite * 0.6 + Math.sin(t * 3) * 0.05;
    body.position.set(0, 0.8 + Math.sin(t * 2 + phase) * 0.07 - 0.55 * dn, bite * 0.35);
    body.rotation.z = Math.PI * dn;                                  // belly up
  };
  return finish(root, S, rig);
}

// a crab: a broad shell on six legs and two claws; long, with a jointed tail, a lobster
function crab(o) {
  const long = o.shape === "lobster", { root, body, mk, S } = kit(o);
  const shell = smat(o.color, { roughness: 0.45 }), dark = smat(new THREE.Color(o.color).multiplyScalar(0.5)), eyeM = new THREE.MeshBasicMaterial({ color: 0x111111, transparent: true });
  const lift = long ? 0.7 : 0.5;
  mk(new THREE.SphereGeometry(0.5, 14, 8), shell, 0, lift, long ? 0.1 : 0).scale.set(long ? 0.7 : 1.05, 0.42, long ? 1.0 : 0.78);
  if (long) for (let k = 0; k < 4; k++) mk(new THREE.SphereGeometry(0.3 - k * 0.05, 10, 6), shell, 0, lift - 0.04 - k * 0.07, -0.42 - k * 0.24).scale.set(1.1, 0.5, 0.9);
  if (long) { const fan = mk(new THREE.ConeGeometry(0.22, 0.3, 5), dark, 0, lift - 0.3, -1.42); fan.rotation.x = -Math.PI / 2 - 0.4; fan.scale.y = 0.6; }
  for (const s of [-1, 1]) { const st = mk(new THREE.CylinderGeometry(0.025, 0.03, 0.22, 5), dark, 0.13 * s, lift + 0.25, 0.32); mk(new THREE.SphereGeometry(0.05, 8, 6), eyeM, 0.13 * s, lift + 0.37, 0.32); }
  const up = new THREE.CylinderGeometry(0.04, 0.05, 0.42, 6).translate(0, 0.21, 0), low = new THREE.CylinderGeometry(0.02, 0.04, 0.5, 6).translate(0, 0.25, 0);
  const legs = [];
  for (const s of [-1, 1]) for (let k = 0; k < 3; k++) {
    const hip = new THREE.Group(); hip.position.set(0.32 * s, lift - 0.05, (long ? 0.15 : 0.12) - k * (long ? 0.2 : 0.17)); hip.rotation.y = (0.3 - k * 0.3) * s; body.add(hip);
    const a = new THREE.Group(); a.rotation.z = -1.1 * s; hip.add(a); mk(up, dark, 0, 0, 0, a);
    const b = new THREE.Group(); b.position.y = 0.42; b.rotation.z = 1.9 * s; a.add(b); mk(low, dark, 0, 0, 0, b);
    legs.push({ a, s, k });
  }
  const claws = [-1, 1].map(s => {
    const arm = new THREE.Group(); arm.position.set(0.36 * s, lift + 0.02, long ? 0.55 : 0.36); arm.rotation.y = 0.5 * s; body.add(arm);
    const seg = mk(new THREE.CylinderGeometry(0.05, 0.065, 0.36, 6).rotateX(Math.PI / 2).translate(0, 0, 0.18), dark, 0, 0, 0, arm);
    const hand = new THREE.Group(); hand.position.z = 0.36; arm.add(hand);
    const big = long ? 1.5 : 1;
    mk(new THREE.SphereGeometry(0.13 * big, 10, 8), shell, 0, 0, 0.08 * big, hand).scale.set(0.8, 0.7, 1.3);
    mk(new THREE.ConeGeometry(0.06 * big, 0.26 * big, 6).rotateX(Math.PI / 2), shell, 0, 0.04, 0.3 * big, hand);
    const pin = new THREE.Group(); pin.position.set(0, -0.03, 0.14 * big); hand.add(pin);
    mk(new THREE.ConeGeometry(0.045 * big, 0.24 * big, 6).rotateX(Math.PI / 2).translate(0, 0, 0.12 * big), dark, 0, 0, 0, pin);
    return { arm, pin, s };
  });
  const mats = [shell, dark, eyeM];
  const rig = { root, body, mats, kind: "beast", height: (lift + 0.5) * S, colors: long ? [0x9a3a2a, 0x3a4a6a, 0x6a3a5a] : [0xb04a2a, 0x8a5a3a, 0x4a6a6a, 0x9a7a4a] };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), k = act ? Math.sin(f * Math.PI) : 0;
    for (const l of legs) l.a.rotation.x = Math.sin(phase * 2.2 + l.k * 2.1 + (l.s > 0 ? Math.PI : 0)) * 0.4 * walk, l.a.rotation.z = (-1.1 + dn * 0.9) * l.s;
    for (const c of claws) { c.arm.rotation.x = -k * 0.9 + Math.sin(t * 1.5 + c.s) * 0.05; c.pin.rotation.x = 0.35 + Math.sin(t * (act ? 14 : 2) + c.s) * 0.3; }
    body.rotation.z = Math.PI * 0.95 * dn; body.position.y = (lift + 0.3) * dn + Math.abs(Math.sin(phase * 2.2)) * 0.03 * walk;
  };
  return finish(root, S, rig);
}

// a toad: squat, wide-mouthed, eyes on top; it hops, and its tongue lashes out
function toad(o) {
  const { root, body, mk, S } = kit(o), skin = smat(o.color, { roughness: 0.8 }), dark = smat(new THREE.Color(o.color).multiplyScalar(0.5));
  const eyeM = new THREE.MeshBasicMaterial({ color: 0xe8c23a, transparent: true }), tongueM = smat(0xd8606a);
  mk(new THREE.SphereGeometry(0.45, 14, 10), skin, 0, 0.42, -0.05).scale.set(1.15, 0.8, 1.05);
  for (let k = 0; k < 7; k++) mk(new THREE.SphereGeometry(0.05 + (k % 3) * 0.015, 6, 4), dark, Math.sin(k * 2.3) * 0.32, 0.66 + (k % 2) * 0.04, -0.25 + (k % 4) * 0.12);   // warts
  const head = new THREE.Group(); head.position.set(0, 0.5, 0.32); body.add(head);
  mk(new THREE.SphereGeometry(0.34, 14, 8), skin, 0, 0, 0, head).scale.set(1.25, 0.62, 0.9);
  mk(new THREE.BoxGeometry(0.62, 0.02, 0.05), dark, 0, -0.06, 0.28, head);
  for (const s of [-1, 1]) { mk(new THREE.SphereGeometry(0.1, 10, 8), skin, 0.2 * s, 0.17, 0.08, head); mk(new THREE.SphereGeometry(0.065, 8, 6), eyeM, 0.22 * s, 0.2, 0.14, head); }
  const throat = mk(new THREE.SphereGeometry(0.22, 10, 8), smat(0xe8d8a8), 0, -0.14, 0.12, head); throat.scale.set(1.2, 0.6, 0.9);
  const tongue = mk(new THREE.CylinderGeometry(0.035, 0.035, 1, 6).rotateX(Math.PI / 2).translate(0, 0, 0.5), tongueM, 0, -0.06, 0.25, head); tongue.scale.z = 0.01;
  const legs = [];
  for (const s of [-1, 1]) {
    const fl = mk(new THREE.CylinderGeometry(0.06, 0.05, 0.36, 6), dark, 0.3 * s, 0.17, 0.32); fl.rotation.z = 0.25 * s;
    const hl = mk(new THREE.SphereGeometry(0.22, 10, 8), skin, 0.42 * s, 0.22, -0.3); hl.scale.set(0.7, 0.75, 1.2); legs.push(hl);
    mk(new THREE.BoxGeometry(0.16, 0.04, 0.3), dark, 0.45 * s, 0.03, -0.12);
  }
  const mats = [skin, dark, eyeM, tongueM, throat.material];
  const rig = { root, body, mats, kind: "beast", height: 0.95 * S, colors: [0x5a6a3a, 0x6a5a3a, 0x3a5a3a, 0x7a6a4a] };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), hop = Math.max(0, Math.sin(phase * 1.2)) * walk;
    body.position.y = hop * 0.35 + 0.5 * dn; body.rotation.x = -hop * 0.25;
    for (const l of legs) l.scale.z = 1.2 + hop * 0.6;
    throat.scale.y = 0.6 + Math.max(0, Math.sin(t * 3)) * 0.25;
    tongue.scale.z = act ? Math.max(0.01, Math.sin(f * Math.PI) * 1.6) : 0.01;
    body.rotation.z = Math.PI * 0.95 * dn;
  };
  return finish(root, S, rig);
}

// a snake: the head reared up on the front of the body, the rest lying in loose curves behind
function snake(o) {
  const { root, body, mk, S } = kit(o), skin = smat(o.color, { roughness: 0.5 }), dark = smat(new THREE.Color(o.color).multiplyScalar(0.5));
  const eyeM = new THREE.MeshBasicMaterial({ color: 0xffd23c, transparent: true }), fang = smat(0xf2ecd8);
  const N = 14, base = [];
  for (let i = 0; i < N; i++) {                                    // 0: under the head … N-1: the tip of the tail
    const u = i / (N - 1), up = Math.max(0, 1 - i / 4);
    base.push(new THREE.Vector3(Math.sin(u * 7) * 0.35 * u, 0.12 + up * up * 0.78, 0.3 - i * 0.13 + (i < 4 ? i * 0.04 : 0.16)));
  }
  const segs = base.map((p, i) => mk(new THREE.SphereGeometry(0.15 * (1 - i / N * 0.75), 10, 8), i % 2 ? dark : skin, p.x, p.y, p.z));
  const head = new THREE.Group(); body.add(head);
  mk(new THREE.SphereGeometry(0.16, 12, 8), skin, 0, 0, 0.06, head).scale.set(1.15, 0.7, 1.5);
  for (const s of [-1, 1]) { mk(new THREE.SphereGeometry(0.035, 6, 4), eyeM, 0.1 * s, 0.06, 0.14, head); const fg = mk(new THREE.ConeGeometry(0.018, 0.09, 4), fang, 0.05 * s, -0.09, 0.24, head); fg.rotation.x = Math.PI; }
  const hood = mk(new THREE.SphereGeometry(0.26, 12, 6), dark, 0, -0.12, -0.04, head); hood.scale.set(1.2, 1.0, 0.25);
  const mats = [skin, dark, eyeM, fang];
  const rig = { root, body, mats, kind: "beast", height: 1.15 * S, colors: [0x5a7a3a, 0x8a7a3a, 0x4a4a3a, 0x6a3a3a, 0x3a6a5a] };
  const p = new THREE.Vector3();
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), strike = act ? Math.sin(f * Math.PI) : 0;
    segs.forEach((m, i) => {
      const b = base[i], w = Math.max(0, 1 - i / 4);
      p.set(b.x + Math.sin(t * (walk ? 6 : 1.5) + phase - i * 0.7) * (0.04 + walk * 0.12) * Math.min(1, i / 3), lerp(b.y, 0.1, dn), b.z + strike * 0.5 * w);
      m.position.copy(p);
    });
    const h0 = segs[0].position; head.position.set(h0.x, h0.y + 0.12 * (1 - dn), h0.z + 0.08);
    head.rotation.x = -strike * 0.4 + dn * 0.3; head.rotation.y = Math.sin(t * 0.8) * 0.2 * (1 - walk);
  };
  rig.pose({});
  return finish(root, S, rig);
}

// a great worm risen out of the ground: ringed, swaying, a round mouth of teeth at the top
function worm(o) {
  const { root, body, mk, S } = kit(o), skin = smat(o.color, { roughness: 0.75 }), dark = smat(new THREE.Color(o.color).multiplyScalar(0.45));
  const tooth = smat(0xeee4c8), maw = new THREE.MeshBasicMaterial({ color: 0x2a0808, transparent: true });
  mk(new THREE.SphereGeometry(0.6, 12, 6, 0, Math.PI * 2, 0, Math.PI / 2), dark, 0, 0, 0, root).scale.set(1, 0.35, 1);   // the earth thrown up
  const N = 7, segs = [];
  let parent = body;
  for (let i = 0; i < N; i++) {
    const s = new THREE.Group(); s.position.y = i ? 0.26 : 0.1; parent.add(s); parent = s;
    mk(new THREE.SphereGeometry(0.34 - i * 0.012, 12, 8), i % 2 ? skin : dark, 0, 0.13, 0, s).scale.set(1, 0.62, 1);
    segs.push(s);
  }
  const head = new THREE.Group(); head.position.y = 0.3; parent.add(head);
  mk(new THREE.CylinderGeometry(0.36, 0.3, 0.22, 14), skin, 0, 0, 0, head);
  mk(new THREE.CircleGeometry(0.27, 14).rotateX(-Math.PI / 2), maw, 0, 0.115, 0, head);
  for (let k = 0; k < 12; k++) { const a = k / 12 * Math.PI * 2; const t = mk(new THREE.ConeGeometry(0.035, 0.16, 4), tooth, Math.cos(a) * 0.28, 0.14, Math.sin(a) * 0.28, head); t.rotation.set(Math.sin(a) * 0.9, 0, -Math.cos(a) * 0.9); }
  head.rotation.x = 0.9;                                           // the mouth looks forward
  const mats = [skin, dark, tooth, maw];
  const rig = { root, body, mats, kind: "beast", height: 2.3 * S, colors: [0x8a6a5a, 0x6a5a4a, 0x9a8a6a, 0x5a4a5a] };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), k = act ? Math.sin(f * Math.PI) : 0;
    segs.forEach((s, i) => { s.rotation.x = 0.1 + k * 0.12 + Math.sin(t * 1.6 + phase - i * 0.5) * 0.06; s.rotation.z = Math.sin(t * 1.1 + i * 0.6) * (0.06 + walk * 0.05); });
    head.scale.setScalar(1 + k * 0.25);
    body.position.y = -2.1 * dn;
  };
  return finish(root, S, rig);
}

// a crystal: shards about a glowing heart, floating and turning (coloured as an ooze: mats[0] glows)
function crystal(o) {
  const { root, body, mk, S } = kit(o);
  const m = smat(o.color, { roughness: 0.15, metalness: 0.3, opacity: 0.9, emissive: new THREE.Color(o.color).multiplyScalar(0.25) });
  const heart = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.85 });
  const spin = new THREE.Group(); spin.position.y = 0.9; body.add(spin);
  const big = mk(new THREE.OctahedronGeometry(0.34, 0), m, 0, 0, 0, spin); big.scale.y = 1.9;
  const shards = [];
  for (let k = 0; k < 5; k++) { const a = k / 5 * Math.PI * 2; const s = mk(new THREE.OctahedronGeometry(0.14, 0), m, Math.cos(a) * 0.5, Math.sin(k * 1.7) * 0.25, Math.sin(a) * 0.5, spin); s.scale.y = 1.8; s.rotation.z = Math.cos(a) * 0.4; shards.push(s); }
  mk(new THREE.SphereGeometry(0.09, 8, 6), heart, 0, 0, 0, spin);
  const mats = [m, heart];
  const rig = { root, body, mats, kind: "blob", height: 1.7 * S, colors: [0xb070ff, 0x60c8ff, 0xff70c0, 0x70ffd0] };
  rig.pose = ({ walk = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), k = act ? Math.sin(f * Math.PI) : 0;
    spin.rotation.y = t * 0.8; spin.position.y = 0.9 + Math.sin(t * 1.7) * 0.1 - 0.75 * dn;
    const r = 0.5 + k * 0.35 + dn * 0.4;
    shards.forEach((s, i) => { const a = i / 5 * Math.PI * 2; s.position.set(Math.cos(a) * r, Math.sin(i * 1.7) * 0.25 - dn * 0.4, Math.sin(a) * r); });
    spin.scale.setScalar(1 - dn * 0.3);
  };
  return finish(root, S, rig);
}

// a drowned spirit: a hooded shape with long arms, no legs, trailing away to nothing, see-through and glowing-eyed
function wisp(o) {
  const { root, body, mk, S } = kit(o);
  const m = smat(o.color, { roughness: 0.4, opacity: 0.6, emissive: new THREE.Color(o.color).multiplyScalar(0.25), side: THREE.DoubleSide, depthWrite: false });
  const eyeM = new THREE.MeshBasicMaterial({ color: 0xe8fbff, transparent: true });
  const pts = [[0.0, 0], [0.12, 0.15], [0.2, 0.45], [0.3, 0.85], [0.32, 1.15], [0.27, 1.4], [0.24, 1.55], [0.2, 1.75], [0.06, 1.9], [0, 1.93]].map(([x, y]) => new THREE.Vector2(x, y));
  const shape = mk(new THREE.LatheGeometry(pts, 14), m, 0, 0, 0); shape.castShadow = false;
  const face = mk(new THREE.SphereGeometry(0.17, 10, 8), new THREE.MeshBasicMaterial({ color: 0x050a14, transparent: true, opacity: 0.85 }), 0, 1.6, 0.09); face.scale.set(1, 1.1, 0.7);
  for (const s of [-1, 1]) mk(new THREE.SphereGeometry(0.035, 6, 4), eyeM, 0.06 * s, 1.63, 0.2);
  const arms = [-1, 1].map(s => { const a = new THREE.Group(); a.position.set(0.28 * s, 1.35, 0); body.add(a); const c = mk(new THREE.ConeGeometry(0.08, 0.85, 6).rotateX(Math.PI).translate(0, -0.42, 0), m, 0, 0, 0, a); c.castShadow = false; return a; });
  const mats = [m, eyeM, face.material];
  const rig = { root, body, mats, kind: "blob", height: 1.95 * S, colors: [0x6ab8d8, 0x7ad8c0, 0x9aa8e8, 0x5a98a8] };
  rig.pose = ({ walk = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), k = act ? Math.sin(f * Math.PI) : 0;
    body.position.y = 0.25 + Math.sin(t * 1.8) * 0.1 - 0.25 * dn; body.rotation.x = walk * 0.25 + k * 0.2;
    arms.forEach((a, i) => { a.rotation.x = -k * 1.6 - walk * 0.4 + Math.sin(t * 2 + i) * 0.1; a.rotation.z = (i ? -1 : 1) * (0.15 + Math.sin(t * 1.3 + i) * 0.05); });
    body.scale.set(1 + dn * 0.4, 1 - dn * 0.75, 1 + dn * 0.4);
  };
  return finish(root, S, rig);
}

// ---------------------------------------------------------------- bodies only bosses have
// an elemental lord: a glowing heart in a body of floating stones, arms of stones apart, a whirl of them for legs.
// mats [stone, dark stone, glow]: the replay colours them by the boss's colour and its glow
export function elementalLord(o) {
  const { root, body, mk, S } = kit(o), rock = smat(o.color, { roughness: 0.85 }), dark = smat(new THREE.Color(o.color).multiplyScalar(0.5), { roughness: 0.9 });
  const glow = new THREE.MeshBasicMaterial({ color: o.glow || 0xff8a3c, transparent: true });
  const q = rng(7), stone = (r0, m, x, y, z, parent) => { const n = mk(new THREE.DodecahedronGeometry(r0, 0), m, x, y, z, parent); n.rotation.set(q() * 3, q() * 3, q() * 3); return n; };
  const torso = new THREE.Group(); torso.position.y = 1.55; body.add(torso);
  mk(new THREE.IcosahedronGeometry(0.22, 1), glow, 0, 0.05, 0.12, torso);
  for (const [x, y, z, r0] of [[0, 0.32, -0.05, 0.36], [-0.3, 0.05, -0.08, 0.3], [0.3, 0.05, -0.08, 0.3], [0, -0.3, -0.02, 0.3], [-0.2, 0.35, 0.12, 0.2], [0.2, 0.35, 0.12, 0.2], [0, -0.05, -0.3, 0.32]]) stone(r0, y > 0.2 ? rock : dark, x, y, z, torso);
  const head = new THREE.Group(); head.position.set(0, 0.78, 0.05); torso.add(head);
  stone(0.22, rock, 0, 0, 0, head);
  for (const s of [-1, 1]) mk(new THREE.BoxGeometry(0.07, 0.04, 0.04), glow, 0.08 * s, 0.02, 0.2, head);
  for (const s of [-1, 1]) { const c = mk(new THREE.ConeGeometry(0.09, 0.4, 4), dark, 0.2 * s, 0.17, -0.05, head); c.rotation.z = -0.6 * s; }
  const arms = [-1, 1].map(s => {
    const sh = new THREE.Group(); sh.position.set(0.62 * s, 0.38, 0); torso.add(sh);
    stone(0.26, rock, 0, 0, 0, sh);
    const parts = [stone(0.17, dark, 0.05 * s, -0.42, 0.02, sh), stone(0.16, dark, 0.08 * s, -0.78, 0.06, sh), stone(0.3, rock, 0.1 * s, -1.18, 0.1, sh)];
    return { sh, parts, s };
  });
  const whirl = new THREE.Group(); whirl.position.y = 0.95; body.add(whirl);
  const bits = Array.from({ length: 10 }, (_, k) => { const a = k / 10 * Math.PI * 2, rr = 0.15 + (k % 3) * 0.12, y = -0.15 - k * 0.07; return stone(0.07 + (k % 3) * 0.04, k % 2 ? rock : dark, Math.cos(a) * rr, y, Math.sin(a) * rr, whirl); });
  const mats = [rock, dark, glow];
  const rig = { root, body, mats, kind: "beast", height: 2.6 * S };
  rig.pose = ({ walk = 0, act = null, f = 0, down = false, fall = 1, t = 0 }) => {
    const dn = eased(down, fall), k = act ? Math.sin(f * Math.PI) : 0;
    torso.position.y = 1.55 + Math.sin(t * 1.4) * 0.07 - 1.2 * dn; torso.rotation.x = walk * 0.15 + k * 0.25;
    whirl.rotation.y = t * 2.5; whirl.scale.setScalar(1 - dn * 0.6);
    arms.forEach(({ sh, parts, s }, i) => { sh.rotation.x = -k * (i ? 1.9 : 0.6) + Math.sin(t * 1.2 + i * 2) * 0.12 - walk * Math.sin(t * 5 + i * Math.PI) * 0.3; sh.rotation.z = (0.15 + dn * 0.9) * s;
      parts.forEach((p, j) => { p.position.y = [-0.42, -0.78, -1.18][j] + Math.sin(t * 2 + j + i) * 0.04 - dn * 0.2 * j; }); });
    head.rotation.y = Math.sin(t * 0.5) * 0.25;
  };
  return finish(root, S, rig);
}

// a dragon: four legs, a long neck and tail, horns, wings that beat; it breathes when it casts
export function dragon(o) {
  const { root, body, mk, S } = kit(o), hide = smat(o.color, { roughness: 0.55 }), dark = smat(new THREE.Color(o.color).multiplyScalar(0.5), { side: THREE.DoubleSide });
  const eyeM = new THREE.MeshBasicMaterial({ color: o.glow || 0xffd23c, transparent: true }), horn = smat(0xe0d4b8, { roughness: 0.5 });
  mk(new THREE.SphereGeometry(0.5, 16, 12), hide, 0, 1.05, 0).scale.set(1.15, 1.0, 1.9);
  mk(new THREE.SphereGeometry(0.42, 12, 8), dark, 0, 0.88, 0.05).scale.set(1.05, 0.7, 1.75);   // the belly
  for (let k = 0; k < 6; k++) { const sp = mk(new THREE.ConeGeometry(0.07, 0.24, 4), horn, 0, 1.5 - k * 0.02, 0.6 - k * 0.26); sp.rotation.x = -0.4; }   // spines down the back
  const neck = []; let parent = body;
  for (let i = 0; i < 4; i++) { const g = new THREE.Group(); g.position.set(0, i ? 0.26 : 1.3, i ? 0.08 : 0.85); parent.add(g); parent = g; mk(new THREE.SphereGeometry(0.24 - i * 0.02, 10, 8), hide, 0, 0, 0, g); neck.push(g); }
  const head = new THREE.Group(); head.position.set(0, 0.2, 0.15); parent.add(head);
  mk(new THREE.BoxGeometry(0.36, 0.28, 0.5), hide, 0, 0.02, 0.15, head);
  mk(new THREE.BoxGeometry(0.28, 0.16, 0.36), hide, 0, 0.02, 0.5, head);
  const jaw = new THREE.Group(); jaw.position.set(0, -0.1, 0.1); head.add(jaw); mk(new THREE.BoxGeometry(0.26, 0.08, 0.6), dark, 0, 0, 0.28, jaw);
  for (const s of [-1, 1]) { mk(new THREE.SphereGeometry(0.045, 8, 6), eyeM, 0.15 * s, 0.1, 0.32, head); const h = mk(new THREE.ConeGeometry(0.05, 0.45, 6), horn, 0.12 * s, 0.22, -0.08, head); h.rotation.set(-1.0, 0, -0.3 * s); }
  const legs = [[-1, 1], [1, 1], [-1, -1], [1, -1]].map(([sx, sz]) => { const l = new THREE.Group(); l.position.set(0.42 * sx, 0.95, 0.55 * sz); body.add(l);
    mk(new THREE.CapsuleGeometry(0.13, 0.45, 3, 8).translate(0, -0.3, 0), hide, 0, 0, 0, l); mk(new THREE.BoxGeometry(0.22, 0.1, 0.3), dark, 0, -0.85, 0.06, l); mk(new THREE.CapsuleGeometry(0.09, 0.35, 3, 6).translate(0, -0.6, 0), dark, 0, 0, 0, l); return l; });
  const wingShape = new THREE.Shape(); wingShape.moveTo(0, 0); wingShape.lineTo(2.0, 0.5); wingShape.lineTo(1.7, -0.15); wingShape.lineTo(1.25, -0.25); wingShape.lineTo(0.9, -0.5); wingShape.lineTo(0.5, -0.6); wingShape.lineTo(0, -0.5); wingShape.lineTo(0, 0);
  const wings = [-1, 1].map(s => { const w = new THREE.Group(); w.position.set(0.3 * s, 1.45, 0.35); body.add(w);
    const m = mk(new THREE.ShapeGeometry(wingShape), dark, 0, 0, 0, w); m.rotation.x = -Math.PI / 2; m.scale.x = s;
    const bone = mk(new THREE.CylinderGeometry(0.03, 0.05, 2.05, 5).rotateZ(Math.PI / 2).translate(1.0, 0, 0), horn, 0, 0.01, 0, w); bone.rotation.y = 0.245 * s; bone.scale.x = s;
    return { w, s }; });
  const tail = []; parent = body;
  for (let i = 0; i < 7; i++) { const g = new THREE.Group(); g.position.set(0, i ? -0.02 : 1.0, i ? -0.3 : -0.9); parent.add(g); parent = g; mk(new THREE.SphereGeometry(0.2 - i * 0.025, 8, 6), hide, 0, 0, 0, g).scale.z = 1.6; tail.push(g); }
  const tip = mk(new THREE.ConeGeometry(0.12, 0.35, 4), horn, 0, 0, -0.2, parent); tip.rotation.x = -Math.PI / 2;
  const mats = [hide, dark, eyeM, horn];
  const rig = { root, body, mats, kind: "beast", height: 2.0 * S };
  rig.pose = ({ walk = 0, phase = 0, act = null, f = 0, down = false, fall = 1, dir = 1, t = 0 }) => {
    const dn = eased(down, fall), k = act ? Math.sin(f * Math.PI) : 0, sw = Math.sin(phase * 1.1) * 0.5 * walk;
    legs[0].rotation.x = sw; legs[3].rotation.x = sw; legs[1].rotation.x = -sw; legs[2].rotation.x = -sw;
    const beat = Math.sin(t * (act ? 9 : 1.6)) * (act ? 0.6 : 0.18);
    wings.forEach(({ w, s }) => { w.rotation.z = (0.75 + beat) * s * (1 - dn) - dn * 0.3 * s; w.rotation.y = -0.2 * s; });
    neck.forEach((g, i) => { g.rotation.x = 0.1 + (act ? k * 0.12 : 0) + Math.sin(t * 1.2 - i * 0.4) * 0.04; g.rotation.y = Math.sin(t * 0.6) * 0.08; });
    head.rotation.x = -0.05 + k * 0.25; jaw.rotation.x = k * 0.7 + Math.max(0, Math.sin(t * 0.9)) * 0.06;
    tail.forEach((g, i) => { g.rotation.y = Math.sin(t * 2 - i * 0.6) * 0.12; g.rotation.x = i ? -0.05 : 0.3; });
    body.rotation.z = Math.PI / 2 * 0.95 * dn * dir; body.position.y = -0.3 * dn;
  };
  return finish(root, S, rig);
}

// A shape-shifted player: the form's own body, coloured for the class.
export function formRig(form) {
  if (form === "moonkin") return humanoid({ armor: 0x6a5a44, trim: 0x4a3c2c, skin: 0xcdb894, hair: 0x4a3c2c, eyes: 0xffe680, gear: "none", head: "moonkin", moonkin: true, bulk: 1.25, scale: 1.18 });
  if (form === "ghostwolf") return beast({ color: 0x8ac8ff, shape: "wolf", ghost: true, scale: 1.15 });
  const look = { cat: [0x3a3046, "cat", 1.1], bear: [0x5a3a24, "bear", 1.15], seal: [0x6a7a8a, "seal", 1.0], stag: [0x8a6a44, "stag", 1.05], cheetah: [0xc89a52, "cheetah", 1.0] }[form] || [0x6b5034, "wolf", 1];
  return beast({ color: look[0], shape: look[1], scale: look[2] });
}

// What a polymorphed enemy turns into: a fleece of tufts on thin dark legs, a dark face with the ears hanging out.
export function sheep() {
  const g = new THREE.Group(), P = geos(), wool = new THREE.MeshStandardMaterial({ color: 0xf2efe6, roughness: 1, flatShading: true }), dark = new THREE.MeshStandardMaterial({ color: 0x2a2420, roughness: 0.9 });
  const mk = (geo, m, x, y, z, parent = g) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; parent.add(n); return n; };
  mk(P.beastTrunk, wool, 0, 0.56, 0).scale.set(0.62, 0.5, 0.88);
  for (const [x, y, z, r] of [[0, 0.83, 0.04, 0.2], [-0.21, 0.72, 0.2, 0.17], [0.21, 0.72, 0.2, 0.17], [-0.21, 0.72, -0.22, 0.18], [0.21, 0.72, -0.22, 0.18], [0, 0.79, -0.3, 0.17], [0, 0.66, 0.36, 0.17], [0, 0.6, -0.48, 0.1]])
    mk(new THREE.IcosahedronGeometry(r, 0), wool, x, y, z).rotation.set(x * 7, z * 5, y * 3);      // tufts, each turned its own way
  const head = new THREE.Group(); head.position.set(0, 0.74, 0.5); head.rotation.x = 0.35; g.add(head);
  mk(P.beastHead, dark, 0, 0, 0.04, head).scale.set(0.2, 0.2, 0.25); mk(P.beastSnout, dark, 0, -0.04, 0.2, head).scale.set(0.13, 0.12, 0.12);
  mk(new THREE.IcosahedronGeometry(0.12, 0), wool, 0, 0.11, -0.02, head);
  for (const s of [-1, 1]) { const e = mk(P.beastEar, dark, 0.13 * s, 0.03, 0, head); e.rotation.z = -1.4 * s; e.scale.set(1.2, 1.3, 1.6); }
  for (const [x, z] of [[-0.2, 0.3], [0.2, 0.3], [-0.2, -0.3], [0.2, -0.3]]) mk(P.beastLeg, dark, x, 0.36, z).scale.set(0.045, 0.36, 0.045);
  return g;
}

// A winged mount for a flight path: flap() beats the wings.
export function bird(color) {
  const root = new THREE.Group(), P = geos();
  const fur = new THREE.MeshStandardMaterial({ color, roughness: 0.8, flatShading: true, transparent: true });
  const pale = new THREE.MeshStandardMaterial({ color: 0xe8e0d0, roughness: 0.8, flatShading: true, transparent: true });
  const beak = new THREE.MeshStandardMaterial({ color: 0xe0a030, roughness: 0.6, flatShading: true, transparent: true });
  const eye = new THREE.MeshBasicMaterial({ color: 0x14100c, transparent: true });
  const mk = (geo, m, x, y, z, parent = root) => { const n = new THREE.Mesh(geo, m); n.position.set(x, y, z); n.castShadow = true; parent.add(n); return n; };
  mk(P.beastTrunk, fur, 0, 0, -0.05).scale.set(0.84, 0.78, 2.2);
  mk(new THREE.IcosahedronGeometry(0.36, 1), pale, 0, 0.12, 0.72).scale.set(1, 1, 1.25);                      // the pale breast
  mk(new THREE.IcosahedronGeometry(0.33, 1), pale, 0, 0.42, 1.12);
  const bk = mk(P.beak, beak, 0, 0.36, 1.5); bk.rotation.x = Math.PI / 2 + 0.25; bk.scale.set(2.2, 2.9, 2.2);
  for (const s of [-1, 1]) mk(new THREE.IcosahedronGeometry(0.045, 0), eye, 0.2 * s, 0.5, 1.3);
  // a thin plate (a face above, one below) from an outline fanned about its first point, which turns so its face is up
  const fan = pts => { const v = [], d = 0.012; for (let k = 1; k < pts.length - 1; k++) { const [a, b, c] = [pts[0], pts[k], pts[k + 1]];
      v.push(a[0], a[1] + d, a[2], b[0], b[1] + d, b[2], c[0], c[1] + d, c[2], a[0], a[1] - d, a[2], c[0], c[1] - d, c[2], b[0], b[1] - d, b[2]); }
    const geo = new THREE.BufferGeometry(); geo.setAttribute("position", new THREE.Float32BufferAttribute(v, 3)); geo.computeVertexNormals(); return geo; };
  // the tail, spread in feathers; the wings, long feathers at the trailing edge and the tip
  const tl = new THREE.Mesh(fan([[0, 0.05, -0.9], [-0.18, 0.05, -1.0], [-0.42, 0.05, -1.75], [-0.22, 0.05, -1.62], [-0.1, 0.05, -1.85], [0, 0.05, -1.7], [0.1, 0.05, -1.85], [0.22, 0.05, -1.62], [0.42, 0.05, -1.75], [0.18, 0.05, -1.0]]), fur);
  tl.castShadow = true; root.add(tl);
  const wing = [[0.7, 0.02, -0.15], [0, 0, 0.55], [0.8, 0.04, 0.42], [1.6, 0.08, 0.2], [2.4, 0.13, -0.05], [3.1, 0.18, -0.35], [2.75, 0.16, -0.62], [2.55, 0.14, -0.5], [2.25, 0.12, -0.92], [2.0, 0.1, -0.68], [1.65, 0.08, -1.02],
    [1.38, 0.07, -0.7], [1.05, 0.05, -0.95], [0.78, 0.04, -0.62], [0.42, 0.02, -0.82], [0.22, 0.01, -0.52], [0, 0, -0.5], [0, 0, 0.55]];
  // each wing made as it lies (the left one mirrored point by point, its turn reversed) so both are lit from above alike
  const wings = [-1, 1].map(s => { const w = new THREE.Group(); w.position.set(0.3 * s, 0.15, 0.1);
    const pts = s > 0 ? wing : [wing[0], ...wing.slice(1).reverse()].map(([x, y, z]) => [-x, y, z]), m = new THREE.Mesh(fan(pts), fur);
    m.castShadow = true; w.add(m); root.add(w); return w; });
  const mats = [fur, pale, beak, eye];
  return { root, mats, base: mats.map(m => m.color.clone()), flap(t) { const a = Math.sin(t * 7) * 0.55; wings[0].rotation.z = -a; wings[1].rotation.z = a; root.position.y = Math.sin(t * 7 + 1) * 0.12; } };
}

// A player's pet, from its family (as the game names it) or else the class: a small beast for a hunter, a demon for
// a warlock. Has pose() as the other figures.
export function pet(family, cls) {
  const f = family || (cls === "WARLOCK" ? "小鬼" : "狼");
  if (/小鬼/.test(f)) return humanoid({ armor: 0x8a2a18, trim: 0x4a1a10, skin: 0xd8582c, hair: 0x2a1008, eyes: 0xffd040, gear: "none", head: "horns", scale: 0.5 });
  if (/魅魔/.test(f)) return humanoid({ armor: 0x3a1a3a, trim: 0x1a0a1a, skin: 0xb06aa0, hair: 0x1a0a1a, gear: "leather", head: "horns", weapon: "dagger", scale: 0.9 });
  if (/虛空|虛無/.test(f)) return blob({ color: 0x5a4aa8, scale: 0.75 });
  if (/地獄獵犬/.test(f)) return beast({ color: 0x5a4a6a, shape: "wolf", scale: 0.75 });
  const shape = beastShape(f), color = { bear: 0x5a3a24, cat: 0x8a6a3a, spider: 0x3a3046, seal: 0x5a6a50, stag: 0x8a6a44 }[shape] || 0x7a6040;
  return beast({ color, shape, scale: shape === "bear" ? 0.65 : 0.75 });
}
