// What a place and a boss look like in the replay, as plain data: no drawing here. A dungeon gets
// its theme from the instance's name, an outdoor stretch its biome from the zone's name, a boss
// its style from its name and the kind of damage it dealt. A future "skin" (anime, cyberpunk…)
// would be another table like these plus its own materials, loaded only when chosen.

const hashOf = str => { let h = 2166136261; for (const c of String(str)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };

// particles in the air: colour, size, opacity, speed up (+) or down (−), sideways drift
const AIR = {
  dust: { color: 0xffc27a, size: 0.16, opacity: 0.55, vy: 0.2, drift: 0.2 },
  bubbles: { color: 0xa8e4ff, size: 0.26, opacity: 0.7, vy: 1.3, drift: 0.35, many: true },
  spores: { color: 0x9dff7a, size: 0.2, opacity: 0.75, vy: 0.25, drift: 0.5 },
  embers: { color: 0xff7a2a, size: 0.2, opacity: 0.9, vy: 1.6, drift: 0.6, many: true },
  wisps: { color: 0x8ad8ff, size: 0.22, opacity: 0.6, vy: 0.35, drift: 0.4 },
  snow: { color: 0xffffff, size: 0.2, opacity: 0.9, vy: -1.6, drift: 0.7, many: true },
  rain: { color: 0x9fb8d8, size: 0.11, opacity: 0.7, vy: -15, drift: 0.1, many: true },
  sand: { color: 0xe0c48a, size: 0.14, opacity: 0.6, vy: -0.1, drift: 4.5, many: true },
  leaves: { color: 0xd8a04a, size: 0.2, opacity: 0.8, vy: -0.7, drift: 1.2, many: true },
  ash: { color: 0x9a9a9a, size: 0.16, opacity: 0.7, vy: -0.5, drift: 0.8, many: true },
  motes: { color: 0xfff3c0, size: 0.16, opacity: 0.35, vy: 0.2, drift: 0.2 },
  fireflies: { color: 0xd8ff7a, size: 0.2, opacity: 0.85, vy: 0.15, drift: 0.5 },
  drips: { color: 0xa8d8c0, size: 0.1, opacity: 0.6, vy: -5, drift: 0.05 },
  blood: { color: 0xb8402a, size: 0.1, opacity: 0.75, vy: -4, drift: 0.08 },
  steam: { color: 0xd8e8e0, size: 0.34, opacity: 0.28, vy: 0.9, drift: 0.5 },
  fallout: { color: 0xb8ff4a, size: 0.14, opacity: 0.7, vy: 0.3, drift: 0.35 },
  mist: { color: 0xe8f4f4, size: 0.3, opacity: 0.12, vy: 0.08, drift: 0.7 },
};

// ---------------------------------------------------------------- dungeons
// wall/floor/roof tint the stone; supports: timber | column | rib | none; props stand along the walls.
// open: a dungeon under the sky (an excavation in a jungle...): no walls, the way runs through that biome's land
const DUNGEON = {
  // sewers under a city, opening into its castle's halls: vaulted brick, a gutter of foul water down each side
  // of the walk, outflow pipes dripping into them; the halls hung with the city's purple
  sewer: { wall: 0x8a9a86, floor: 0x8e968a, roof: 0x6a786a, rock: false, fog: 0x050a07, far: 46, hemi: [0xc0e0cc, 0x0a140e, 0.38], torch: 0xffb050, hall: 0xa070ff, rune: 0xb07aff,
    supports: "rib", props: ["barrel", "crate", "rubble", "bones"], banner: 0x5a3a8a, gutter: 0x2a5a3a, air: AIR.drips, glow: 0xa070ff },
  // a world in a hollow under the earth, grown through with giant thorny vines (a demigod's blood, the story goes):
  // earth walls, arches of twisted vine, roots hanging from above, red drops falling from them; the quilboar's huts in the wider hollows
  bramble: { wall: 0xa07a56, floor: 0xa08462, roof: 0x8a6c48, rock: true, fog: 0x140c06, far: 50, hemi: [0xffd8a0, 0x2a1a0a, 0.58], torch: 0xffa040, hall: 0xff8a3a, rune: 0xc8ff5a,
    supports: "vine", vines: 0x6a5430, roots: true, camp: true, props: ["thorn", "bones", "totem", "thorn", "barrel"], air: AIR.blood, glow: 0xffb050 },
  // the crusaders' monastery: pale stone under pointed arches, a red carpet edged in gold down the middle, windows of
  // coloured glass, red banners with a golden sun, candelabras; further in, the library, its walls lined with books
  monastery: { wall: 0xd8d2c8, floor: 0xb8b0a4, roof: 0x9a8e80, rock: false, fog: 0x0e0a08, far: 56, hemi: [0xfff0dc, 0x1c140e, 0.52], torch: 0xffc070, hall: 0xffd27a, rune: 0xffd24a,
    supports: "gothic", carpet: 0x8a1414, trim: 0xd8a83a, glass: [0xd0202a, 0xf0c030, 0x2a5ae0, 0xf4ecd8, 0x9a2ac8], banner: 0xa01818, emblem: 0xf0c84a,
    props: ["candle", "urn", "crate", "candle", "barrel"], air: AIR.motes, glow: 0xffd27a },
  // a trolls' city risen out of the sea, half drowned: broken walls of sea-worn stone open to a misty sky, the sea
  // over the paving and all round, coral, great stone troll heads, blue fire in stone bowls, ruins and a wreck out
  // in the water; further in, halls still under the sea; at the last a storm (sky: no roof, the walls ruined and low)
  drowned: { wall: 0x9ab0a0, floor: 0xb0ac94, roof: 0x7a8c84, rock: false, sky: true, fog: 0x9ab4bc, far: 64, hemi: [0xf0f8ff, 0x2a3a3a, 0.9], torch: 0x5ad8ff, hall: 0x4ad8ff, rune: 0x4ae0d8,
    supports: "ruin", water: 0x2a7a8a, props: ["coral", "head", "bowl", "coral", "rubble"], air: AIR.mist, glow: 0x4ad8ff },
  jungle: { open: "jungle", fog: 0x2a4a2a, far: 60, hemi: [0xd8ffc0, 0x1a2a10, 0.6], torch: 0xffc060, hall: 0xc8ff5a, rune: 0xc8ff5a, air: AIR.leaves, glow: 0x8aff6a },
  mine: { wall: 0xb8b0a6, floor: 0xb8b8b8, roof: 0xb0a8a0, rock: false, fog: 0x0a0706, far: 48, hemi: [0xffd6a8, 0x1a120c, 0.32], torch: 0xffa040, hall: 0xff8a30, rune: 0xff9a3c,
    supports: "timber", props: ["barrel", "crate", "rubble"], rails: true, air: AIR.dust, glow: 0xffa040 },
  cave: { wall: 0x8ab87a, floor: 0x9ab88a, roof: 0x6a9a5a, rock: true, fog: 0x06100a, far: 52, hemi: [0xa8ffb8, 0x0c1a10, 0.4], torch: 0x8dff6a, hall: 0x5aff9a, rune: 0x5aff9a,
    supports: "rib", props: ["mushroom", "mushroom", "rubble", "thorn"], air: AIR.spores, glow: 0x6aff8a },
  deep: { wall: 0x6a9ad8, floor: 0x7aa8d0, roof: 0x4a78b8, rock: true, fog: 0x04101c, far: 44, hemi: [0x8ac8ff, 0x061420, 0.46], torch: 0x4ad8ff, hall: 0x3affd8, rune: 0x3ad8ff,
    supports: "column", props: ["coral", "crystal", "urn", "coral"], water: 0x1a5a8a, air: AIR.bubbles, glow: 0x4ad8ff },
  castle: { wall: 0xa8acb8, floor: 0xb0b0b8, roof: 0x8a8e9a, rock: false, fog: 0x07080c, far: 50, hemi: [0xc8d4ff, 0x10121a, 0.34], torch: 0x9ac0ff, hall: 0x7a9aff, rune: 0x8a6aff,
    supports: "column", props: ["urn", "crate", "bones", "barrel"], banner: 0x3a4a8a, air: AIR.wisps, glow: 0x9ac0ff },
  cathedral: { wall: 0xd8c8a8, floor: 0xd0c0a0, roof: 0xb8a888, rock: false, fog: 0x0c0806, far: 56, hemi: [0xffe8c0, 0x1a140c, 0.44], torch: 0xffd070, hall: 0xffe08a, rune: 0xffd24a,
    supports: "column", props: ["urn", "crate", "barrel"], banner: 0xa02020, air: AIR.dust, glow: 0xffd070 },
  crypt: { wall: 0x8a9a90, floor: 0x909a94, roof: 0x6a7a72, rock: false, fog: 0x050a08, far: 42, hemi: [0xa8ffd8, 0x0a1410, 0.3], torch: 0x5affc0, hall: 0x7affa0, rune: 0x5affc0,
    supports: "rib", props: ["coffin", "bones", "bones", "urn"], air: AIR.wisps, glow: 0x5affc0 },
  lava: { wall: 0xc8866a, floor: 0xb87a60, roof: 0x9a5a48, rock: true, fog: 0x120604, far: 46, hemi: [0xffa070, 0x2a0c06, 0.42], torch: 0xff5a1a, hall: 0xff3a10, rune: 0xff4a1a,
    supports: "rib", props: ["rubble", "crystal", "bones"], air: AIR.embers, glow: 0xff5a1a, molten: 0xff4a10 },
  // the gnomes' city under the mountain, flooded with its own poison: riveted metal walls and grated floors, steel girders
  // with warning stripes at their feet, great gears turning in the walls, consoles, vats and broken machines; white lamps,
  // and the green of the fallout in puddles on the floor and in the air
  gnome: { wall: 0x9aa4ac, floor: 0x8e969c, roof: 0x7a848c, rock: false, metal: true, fog: 0x060a0a, far: 48, hemi: [0xd0e8f0, 0x0a1210, 0.42], torch: 0xd8f0ff, hall: 0xffc83a, rune: 0x9dff3a,
    supports: "girder", stripes: true, gears: true, ooze: 0x7aff2a, props: ["console", "pipe", "crate", "vat", "bot", "barrel"], air: AIR.steam, glow: 0x9dff3a },
  tech: { wall: 0x8a9a8a, floor: 0x9aa09a, roof: 0x7a8a7a, rock: false, fog: 0x060a06, far: 46, hemi: [0xc8ffb0, 0x0c140a, 0.36], torch: 0x9dff3a, hall: 0xd8ff3a, rune: 0x9dff3a,
    supports: "column", props: ["pipe", "crate", "pipe", "barrel"], air: AIR.spores, glow: 0x9dff3a },
  thorn: { wall: 0xb89a7a, floor: 0xb09070, roof: 0x8a7050, rock: true, fog: 0x0c0804, far: 48, hemi: [0xffd8a0, 0x1a1008, 0.4], torch: 0xffb040, hall: 0xff7a3a, rune: 0xc8ff5a,
    supports: "rib", props: ["thorn", "thorn", "bones", "rubble"], air: AIR.dust, glow: 0xffb040 },
  ruins: { wall: 0xd0b88a, floor: 0xc8b080, roof: 0xa89068, rock: false, fog: 0x0e0a06, far: 54, hemi: [0xffe0a8, 0x1c140a, 0.44], torch: 0xffc060, hall: 0x6ae0ff, rune: 0x6ae0ff,
    supports: "column", props: ["urn", "rubble", "crystal", "rubble"], air: AIR.sand, glow: 0x6ae0ff },
  temple: { wall: 0x7aa880, floor: 0x8ab090, roof: 0x5a8a62, rock: false, fog: 0x050c08, far: 46, hemi: [0xb0ffc8, 0x0a1a10, 0.4], torch: 0x6affb0, hall: 0xc8ff5a, rune: 0x8aff5a,
    supports: "column", props: ["urn", "mushroom", "thorn", "bones"], water: 0x1a5a3a, air: AIR.spores, glow: 0x6affb0 },
};
const DUNGEON_BY_NAME = [
  [/挖掘場/, "jungle"], [/沉沒之城/, "drowned"], [/達拉然|下水道|水道/, "sewer"], [/剃刀沼澤/, "bramble"], [/修道院/, "monastery"],
  [/礦|坑道/, "mine"], [/哀嚎|洞穴|巢穴|瑪拉頓/, "cave"], [/黑澗|黑暗深淵|深淵|水|海|毒蛇神殿/, "deep"], [/影牙|城堡|監獄|要塞|卡拉贊/, "castle"],
  [/修道院|教堂|大教堂|聖/, "cathedral"], [/通靈|斯坦索姆|納克薩|墓|陵|亡/, "crypt"], [/黑石|熔火|怒焰|火|熔/, "lava"], [/諾姆瑞根|諾莫瑞根/, "gnome"], [/機|工廠/, "tech"],
  [/剃刀|荊棘/, "thorn"], [/奧達曼|祖爾法拉克|厄運|遺跡|廢墟/, "ruins"], [/神廟|神殿|祖爾/, "temple"],
];
// A long run (see replay.js) changes, part way, to a look of the same family: deeper in, the same place
// a little different. Some have their own; the rest turn their colours a little, their supports and their things.
const LATER = {
  sewer: { wall: 0xaaa6ba, floor: 0xb0acba, roof: 0x8c88a2, rock: false, fog: 0x08060c, hemi: [0xd8c8ff, 0x120c1a, 0.4], torch: 0xffc070,      // up into the castle above
    supports: "column", gutter: null, props: ["urn", "crate", "barrel", "bones"], air: AIR.motes },
  mine: { wall: 0x9aa0aa, floor: 0xa0a4ac, roof: 0x8a909a, rock: true, fog: 0x06080c, hemi: [0xb8d8ff, 0x0c1018, 0.34], hall: 0x5ac8ff, rune: 0x6ae0ff, glow: 0x6ae0ff,   // into the crystal seam
    props: ["crystal", "rubble", "barrel", "crystal"], air: AIR.motes },
  cave: { wall: 0x8a90b8, floor: 0x8a94b0, roof: 0x6a6a9a, fog: 0x06061a, hemi: [0xb8b8ff, 0x0c0c1a, 0.4], torch: 0x9a8aff, hall: 0xa07aff, rune: 0x9a7aff, glow: 0x8a9aff,
    props: ["crystal", "mushroom", "crystal", "rubble"], air: AIR.wisps },
  castle: { wall: 0x8e8c8a, floor: 0x8e8c8e, roof: 0x6c6a6c, fog: 0x0a0604, hemi: [0xffc8a0, 0x1a100a, 0.34], torch: 0xff9a40, banner: 0x7a2a2a,      // down into its dungeons
    supports: "rib", props: ["bones", "rubble", "crate", "bones"], air: AIR.dust },
  bramble: { wall: 0x8e8a5a, floor: 0x948c64, roof: 0x6a6a3a, fog: 0x0a1006, hemi: [0xd8ffb0, 0x161e0a, 0.5], torch: 0xff7a2a, hall: 0x9aff5a, rune: 0xc8ff5a, glow: 0xb8ff5a,   // deeper, where the thornweavers' magic glows
    vines: 0x4a5a28, props: ["thorn", "totem", "bones", "thorn"] },
  gnome: { wall: 0x8a9a86, floor: 0x848e80, roof: 0x6a7a66, fog: 0x081008, hemi: [0xc8ffb0, 0x0c140a, 0.4], torch: 0xc8ff9a, hall: 0x9dff3a, glow: 0xb0ff3a,   // deeper, where the fallout is thickest
    props: ["vat", "bot", "console", "vat", "pipe"], air: AIR.fallout },
  monastery: { wall: 0xc8b8a0, floor: 0xa89880, roof: 0x7a6a58, hemi: [0xffe0b0, 0x1c120a, 0.46], torch: 0xffa850, shelves: true, props: ["candle", "urn", "candle"], air: AIR.dust },   // the library
  crypt: { wall: 0x9a8aa0, floor: 0x948a9a, roof: 0x6a5a72, fog: 0x08050c, hemi: [0xd8b8ff, 0x100a14, 0.32], torch: 0xb07aff, hall: 0xc08aff, rune: 0xb07aff, glow: 0xb07aff,
    supports: "column", props: ["coffin", "urn", "bones", "coffin"] },
};
const rgbOf = c => [(c >> 16) & 255, (c >> 8) & 255, c & 255].map(v => v / 255);
const hexOf = ([r, g, b]) => (Math.round(r * 255) << 16) | (Math.round(g * 255) << 8) | Math.round(b * 255);
const mix = (a, b, k) => hexOf(rgbOf(a).map((v, i) => v + (rgbOf(b)[i] - v) * k));
const dim = (a, k) => hexOf(rgbOf(a).map(v => Math.min(1, v * k)));
function turn(c, by) {                                             // the hue turned round by a fraction of the circle
  const [r, g, b] = rgbOf(c), mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, d = mx - mn;
  if (!d) return c;
  const s = d / (1 - Math.abs(2 * l - 1)); let h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  h = ((h / 6 + by) % 1 + 1) % 1;
  const f = n => { const k = (n + h * 12) % 12; return l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1)); };
  return hexOf([f(0), f(8), f(4)]);
}
function shifted(look, i) {
  const by = i % 2 ? 0.07 : -0.07, glow = turn(look.glow, by);
  return { ...look, glow, hall: turn(look.hall, by), rune: turn(look.rune, by), torch: turn(look.torch, by / 2),
    wall: mix(dim(look.wall, 0.88), glow, 0.12), floor: dim(look.floor, 0.9), roof: mix(dim(look.roof, 0.88), glow, 0.1), fog: mix(look.fog, glow, 0.08),
    hemi: [mix(look.hemi[0], glow, 0.2), look.hemi[1], look.hemi[2]], banner: look.banner && turn(look.banner, by),
    supports: { rib: "column", column: "rib" }[look.supports] || look.supports, props: [...look.props.slice(1), look.props[0], look.rock ? "crystal" : "urn"] };
}
// a dungeon of several wings: which one a run was in, by the bosses fought there
const WINGS = {
  monastery: [
    [/洛克希|杜安/, "library", LATER.monastery],
    [/韋沙斯|薩爾諾斯/, "graveyard", { wall: 0xa8aca8, floor: 0x9a9e98, roof: 0x6a6e6a, fog: 0x060a0c, hemi: [0xc8e0f0, 0x0a1014, 0.44], torch: 0x9ad0ff, hall: 0x9ad0ff, rune: 0xb8e0ff, glow: 0x9ad0ff,
      props: ["coffin", "bones", "urn", "candle"], air: AIR.wisps }],     // the graveyard: cold light, coffins and the restless dead
  ],
};
export function wingOf(look, bosses) {
  const w = (WINGS[look.key] || []).find(([re]) => bosses.some(n => re.test(n)));
  return w ? { ...look, ...w[2], key: look.key + ":" + w[1] } : look;
}
// a place whose parts are told in order, each its own (later parts not listed: as for any other)
const ACTS = {
  drowned: [
    { wall: 0x6a9a9a, floor: 0x7a9a90, roof: 0x4a7a7a, sky: false, rock: true, fog: 0x06283a, far: 40, hemi: [0x8ad8ff, 0x04141c, 0.55], torch: 0x4ae8ff,     // the halls still under the sea
      supports: "rib", props: ["kelp", "coral", "urn", "kelp", "head"], air: AIR.bubbles, glow: 0x3affe0 },
    { wall: 0x8a9a98, floor: 0x9a9a88, roof: 0x5a6a6a, fog: 0x3a4652, far: 52, hemi: [0xb0c4e0, 0x101820, 0.62], torch: 0x7ab8ff, hall: 0x8ab8ff, glow: 0x8ab8ff,   // up again, into the storm
      props: ["head", "rubble", "bowl", "coral"], air: AIR.rain, flash: true },
  ],
};
// n looks for a run in n parts
export function dungeonActs(look, n) {
  const out = [look];
  for (let i = 1; i < n; i++) out.push(ACTS[look.key] && ACTS[look.key][i - 1] ? { ...look, ...ACTS[look.key][i - 1] } : i === 1 && LATER[look.key] ? { ...look, ...LATER[look.key] } : shifted(look, i));
  return out;
}

export { AIR };
export function dungeonTheme(name) {
  const n = name || "";
  const hit = DUNGEON_BY_NAME.find(([re]) => re.test(n));
  const key = hit ? hit[1] : ["mine", "cave", "castle", "crypt", "ruins", "temple"][hashOf(n) % 6];
  const look = { key, ...DUNGEON[key] };
  if (look.open) look.biome = { key: look.open, ...BIOME[look.open], sights: ["ruin", "totem", "stones", "camp", "ruin"] };
  return look;
}

// ---------------------------------------------------------------- outdoors
// trees: how often each kind grows (null: by the colour of the map); leaf: [tint, how much];
// sights: what stands near the way; cavern: a city under a mountain, no sky
const BIOME = {
  temperate: { trees: null, sights: ["camp", "stones", "ruin", "sign", "tower"], air: null },
  elven: { ground: [0x4a9a6a, 0x5f8068], trees: { giant: 3, broad: 2, pine: 1, bush: 1 }, leaf: [0x4a6a9a, 0.4], lush: 0.12, sights: ["moonwell", "lantern", "ruin", "stones"], air: AIR.fireflies, fog: [0x3a4a7a, 0.3] },
  coast: { ground: [0x5a7048, 0x8a8468], trees: { pine: 3, dead: 2, bush: 1, broad: 1 }, leaf: [0x4a5a6a, 0.35], sights: ["ruin", "stones", "bones", "camp"], air: AIR.wisps, fog: [0x5a6a8a, 0.45], near: 40 },
  snow: { ground: [0xb8ccc0, 0xe2eaf0], trees: { pine: 5, dead: 1 }, leaf: [0xdfe8ee, 0.35], sights: ["camp", "stones", "tower", "sign"], air: AIR.snow, fog: [0xdfe8f2, 0.4] },
  swamp: { ground: [0x55803c, 0x6a6a42], trees: { dead: 3, broad: 3, bush: 2 }, leaf: [0x5a6a3a, 0.4], lush: 0.1, sights: ["bones", "ruin", "totem", "camp"], air: AIR.rain, fog: [0x4a5a4a, 0.5], near: 35 },
  haunted: { ground: [0x5a6650, 0x6a6250], trees: { dead: 5, pine: 2, bush: 1 }, leaf: [0x3a3a4a, 0.5], sights: ["tomb", "tomb", "ruin", "lantern"], air: AIR.ash, fog: [0x2a3040, 0.55], near: 35 },
  savanna: { ground: [0x9a9a48, 0xb89a58], trees: { broad: 2, bush: 4, dead: 1 }, leaf: [0xa89a4a, 0.45], lush: -0.03, sights: ["bones", "totem", "camp", "stones"], air: AIR.motes },
  desert: { ground: [0xa8a060, 0xcfb27a], trees: { cactus: 4, bush: 2, dead: 1, palm: 1 }, leaf: [0x8a9a5a, 0.3], lush: -0.04, sights: ["bones", "ruin", "obelisk", "camp"], air: AIR.sand, mesa: true, fog: [0xe0c890, 0.3] },
  scorched: { ground: [0x4a3a30, 0x3a2c26], trees: { dead: 6 }, leaf: [0x2a2420, 0.7], lush: -0.04, sights: ["bones", "obelisk", "ruin"], air: AIR.embers, mesa: true, fog: [0x4a2a1a, 0.5] },
  jungle: { ground: [0x2f7a34, 0x5a6a34], trees: { palm: 4, broad: 3, bush: 2, giant: 1 }, leaf: [0x2a8a3a, 0.3], lush: 0.25, sights: ["ruin", "totem", "stones", "camp"], air: AIR.leaves, fog: [0x4a7a4a, 0.25] },
  town: { trees: { broad: 2, bush: 1 }, lush: -0.05, sights: ["house", "lamp", "house", "well", "lamp", "sign"], dense: 2.2, air: AIR.motes },
  elftown: { trees: { giant: 3, broad: 1 }, leaf: [0x5a6aa8, 0.4], sights: ["moonwell", "lantern", "house", "lantern"], dense: 2, air: AIR.fireflies, fog: [0x3a4a7a, 0.3], roof: 0x5a4a8a },
  forge: { trees: {}, grass: false, sights: ["brazier", "column", "brazier", "house", "column"], dense: 2.4, air: AIR.embers, roof: 0x4a4a52,
    cavern: { fog: 0x140a06, hemi: [0xffb070, 0x2a1408, 0.7], sun: [0xff9a50, 0.5] } },
  crypttown: { trees: { dead: 2 }, grass: false, sights: ["lantern", "column", "tomb", "column"], dense: 2, air: AIR.wisps, roof: 0x3a4a3a,
    cavern: { fog: 0x060c08, hemi: [0xa0ffc0, 0x0a140c, 0.6], sun: [0x8affb0, 0.4] } },
  sky: { trees: null, sights: [], air: null },
};
const BIOME_BY_NAME = [
  [/鐵爐堡/, "forge"], [/幽暗城/, "crypttown"], [/達納蘇斯/, "elftown"], [/暴風城|奧格瑪|雷霆崖|旅店|鎮|村|哨站|營地|港|要塞/, "town"],
  [/丹莫洛|冬泉|奧特蘭克/, "snow"], [/黑海岸/, "coast"], [/泰達希爾|灰谷|梣谷|費伍德|月光林地/, "elven"],
  [/濕地|沼澤/, "swamp"], [/暮色|提里斯法|瘟疫|銀松|詛咒/, "haunted"], [/貧瘠|莫高雷|荒野|阿拉希/, "savanna"],
  [/塔納利斯|希利蘇斯|杜洛塔|千針|凄涼|淒涼|荒蕪|沙漠/, "desert"], [/燃燒平原|灼熱|黑石/, "scorched"], [/荊棘谷|菲拉斯|安戈洛|叢林/, "jungle"],
];
export function biomeOf(name, continent) {
  if (continent) return { key: "sky", ...BIOME.sky };
  const hit = BIOME_BY_NAME.find(([re]) => re.test(name || ""));
  const key = hit ? hit[1] : "temperate";
  const b = { key, ...BIOME[key] };
  if (key === "temperate") {                                       // unknown places still differ from one another
    const h = hashOf(name || "");
    b.sights = [["camp", "stones", "ruin", "sign"], ["tower", "camp", "sign", "well"], ["ruin", "stones", "bones", "camp"]][h % 3];
    b.air = [null, AIR.leaves, AIR.motes][(h >>> 3) % 3];
  }
  return b;
}

// ---------------------------------------------------------------- what stands at a place
// The world database knows where things stand. By its name, what to draw there: ore, a herb, a fire,
// a crate... or nothing (holiday decorations, furniture, things with no shape of their own).
const NO_THING = /彩蛋|南瓜|糖果|聖誕|禮物|長襪|節慶|仲夏|收穫節|懸掛|直立|^G_|陷阱|傷害|光源|蠟燭|魚群|殘骸/;
const ORE = [[/秘銀/, 0x8ad8e8], [/瑟銀/, 0x4ac8a0], [/火岩|黑鐵/, 0xff5a2a], [/銅/, 0xd88a4a], [/錫/, 0xc8ccd0], [/銀/, 0xf0f4ff], [/鐵/, 0x8a7a70], [/金/, 0xffd24a]];
const HERB = [[/寧神花/, 0xfff4d8], [/銀葉草/, 0xd8e8f0], [/地根草/, 0xb88a5a], [/魔皇草/, 0xc86ad8], [/石南草/, 0xe8c85a], [/荊棘藻/, 0x6ac86a], [/跌打草/, 0xd8a04a], [/野鋼花/, 0x9ab8d8],
  [/墓地苔/, 0x7a9a7a], [/皇血草/, 0xd84a4a], [/活根草/, 0x8ad84a], [/枯葉草/, 0xc8a86a], [/金棘草/, 0xffd24a], [/紫蓮花/, 0xb06ae8], [/火焰花/, 0xff6a2a], [/太陽草/, 0xffe06a]];
const HERB_TINT = [0xfff4d8, 0xc86ad8, 0xe8c85a, 0xd84a4a, 0x9ab8d8, 0xffd24a];
export function thingOf(name) {
  const n = name || "";
  if (!/[一-鿿]/.test(n) || NO_THING.test(n)) return null;
  if (/礦脈|礦床/.test(n)) return { kind: "ore", color: (ORE.find(([re]) => re.test(n)) || [0, 0xb0b0b0])[1], some: true };
  if (/[草花藻苔]$|鬍鬚$|之淚$|黃金參|冬刺/.test(n)) return { kind: "herb", color: (HERB.find(([re]) => re.test(n)) || [0, HERB_TINT[hashOf(n) % HERB_TINT.length]])[1], wet: /藻/.test(n), some: true };
  if (/篝火|營火|小火|火堆/.test(n)) return { kind: "fire" };
  if (/火盆/.test(n)) return { kind: "brazier" };
  if (/寶箱|保險箱/.test(n)) return { kind: "chest" };
  if (/箱/.test(n)) return { kind: "crate", wet: /浸水/.test(n) };
  if (/桶/.test(n)) return { kind: "barrel" };
  if (/蘑菇|菇$/.test(n)) return { kind: "mushroom", color: [0xb06ae8, 0xd84a4a, 0x8ad8e8][hashOf(n) % 3] };
  if (/郵箱|信箱/.test(n)) return { kind: "mailbox" };
  return null;
}
// someone or something a player would see standing there (the database also lists unseen helpers of the game)
export const dweller = name => !!name && /[一-鿿]/.test(name) && !/風井|帳篷|魚群|觸發|陷阱|圖騰|法陣|光環|目標|假人|標記|傳送|隱形|兔女郎|集合石/.test(name);

// ---------------------------------------------------------------- bosses
const BOSS_COLOR = { 4: [0x7a2418, 0xff6a2a], 16: [0x2a4a7a, 0x7ad0ff], 8: [0x2f5a2a, 0x7dff6a], 32: [0x4a2266, 0xc040ff], 64: [0x6a2a6a, 0xff8ff0], 2: [0x8a6a1a, 0xffe680] };
const BOSS_PLAIN = [[0x8a8270, 0xfff0c0], [0x6a1a1a, 0xff4030], [0x3a4654, 0xa8c8ff], [0x4a2266, 0xc040ff], [0x1a5a5a, 0x4affd8], [0x4a5a24, 0xc8ff5a]];
const BOSS_BODY = [
  { head: "horns", gear: "leather", weapon: "axe", bulk: 1.5, scale: 2.3 },                    // a brute
  { head: "hood", gear: "cloth", robe: true, weapon: "staff", bulk: 1.0, scale: 2.2 },         // a caster
  { head: "greathelm", gear: "plate", weapon: "sword", shield: true, spikes: true, bulk: 1.25, scale: 2.2 },   // a knight
  { head: "snout", gear: "mail", weapon: "mace", bulk: 1.35, scale: 2.4 },                     // a beast lord
  { head: "skull", gear: "cloth", robe: true, weapon: "staff", bulk: 0.95, scale: 2.5 },       // a wraith
  { head: "helm", gear: "mail", weapon: "axe", offhand: true, spikes: true, bulk: 1.2, scale: 2.1 },   // a warlord
];
// a boss whose name says it is no person: a body of its own
export const bossForm = name => { const n = name || "";
  return /元素|之心|熔岩|岩石|石頭|風暴之|潮汐|洪流|烈焰|寒冰之|魔像|傀儡/.test(n) && !/人|術士|法師|祭司/.test(n) ? "elemental"
    : /龍|德拉克|飛龍/.test(n) && !/龍蝦|龍人|龍鷹/.test(n) ? "dragon" : null; };
// people a boss's name (or where it stands) says it is, each its own look
const BOSS_KIN = [
  [/船長|海盜|艦長|水手長/, hs => ({ head: "tricorn", gear: "leather", weapon: "sword", offhand: hs % 2 === 0, bulk: 1.2, scale: 2.2 })],
  [/惡魔|魔王|恐懼|地獄|魅魔|末日|深淵領主/, () => ({ head: "horns", gear: "plate", weapon: "sword", wings: true, spikes: true, bulk: 1.3, scale: 2.4 })],
  [/祖爾|贊|阿塔|巨魔|哈卡|加茲/, hs => hs % 3 === 0 ? { head: "troll", gear: "cloth", robe: true, weapon: "staff", bulk: 1.05, scale: 2.4, skin: [0x4a8a7a, 0x5a7a9a, 0x6a8a5a][hs % 3] }
    : { head: "troll", gear: "leather", weapon: ["axe", "mace"][hs % 2], offhand: hs % 2 === 1, bulk: 1.3, scale: 2.5, skin: [0x4a8a7a, 0x5a7a9a, 0x6a8a5a][hs % 3] }],
];
// places where the bosses are trolls even when the name does not say so
const TROLL_PLACES = new Set(["drowned"]);
// school: the kind of damage the boss dealt most, when the combat log has it; look: what its name already says
export function bossStyle(name, school, look, place) {
  const hs = hashOf(name || "boss");
  const magic = [4, 16, 8, 32, 64, 2].find(b => school & b);
  const [armor, aura] = magic ? BOSS_COLOR[magic] : BOSS_PLAIN[hs % BOSS_PLAIN.length];
  const named = look && ["snout", "fish", "skull", "bandana"].includes(look.head);
  const kin = BOSS_KIN.find(([re]) => re.test(name || "")) || (TROLL_PLACES.has(place) && !named ? BOSS_KIN[2] : null);
  const body = kin ? kin[1](hs) : named ? { ...look, bulk: 1.25, scale: 2.2 * (look.scale || 1) } : look && look.robe ? { ...BOSS_BODY[hs % 2 ? 1 : 4], orb: aura } : BOSS_BODY[(hs >>> 4) % BOSS_BODY.length];
  return { ...body, orb: aura, armor, aura, cape: armor, orbs: 3 + (hs >>> 9) % 3 };
}
