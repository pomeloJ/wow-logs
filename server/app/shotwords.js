// The words the album's frames say (shotinfo.js draws them), beyond the place, the hour and the weather:
// what happened when the picture was taken (升級, 首領, 拿到, 死亡...: the picture's `moment`, as the
// server and the addon's 自動截圖 word it), the day it was taken (聖誕, 跨年, 春節...), the character's class
// and pet, and more everyday lines than shotinfo.js keeps. words(kind, sh, ctx) gives what the frame's own
// function gives, in the same shape, or null for that function's own words. The same picture says the same
// thing each time (picked by its seed); 換一款 changes the seed, and so the words.

const pick = (list, seed, salt = 0) => list[((seed >>> 0) + salt * 7919) % list.length];
const CLASS = { WARRIOR: "戰士", PALADIN: "聖騎士", HUNTER: "獵人", ROGUE: "盜賊", PRIEST: "牧師", SHAMAN: "薩滿", MAGE: "法師",
  WARLOCK: "術士", DRUID: "德魯伊", DEATHKNIGHT: "死亡騎士", MONK: "武僧" };
const skyOf = m => m.weather === "rain" ? "rain" : m.weather === "snow" ? "snow" : m.weather === "sandstorm" ? "sand" : m.night ? "night" : "day";
const TOD = { 夜: "夜裡", 晨: "清晨", 午前: "上午", 午後: "午後", 暮: "黃昏" };
function cnum(n) {
  const d = "〇一二三四五六七八九";
  return n < 10 ? d[n] : (n >= 20 ? d[Math.floor(n / 10)] : "") + "十" + (n % 10 ? d[n % 10] : "");
}

// ---- what happened: the most telling of the picture's moments ("升到 45 級、擊殺 雷鱗巫師")
const READ = [
  [/^升到\s*(\d+)\s*級/, m => ({ type: "level", level: +m[1] })],
  [/^(?:擊敗首領|首領戰)\s*(.*)$/, m => ({ type: "boss", name: m[1] })],
  [/^成就\s*(.*)$/, m => ({ type: "achievement", name: m[1] })],
  [/^第一次進入\s*(.*)$/, m => ({ type: "dungeon", name: m[1], first: true })],
  [/^和隊友打完\s*(.*)$/, m => ({ type: "dungeon", name: m[1], done: true })],
  [/^進入副本\s*(.*)$/, m => ({ type: "dungeon", name: m[1] })],
  [/^第一次來到\s*(.*)$/, m => ({ type: "zone", name: m[1] })],
  [/^拿到\s*(.*)$/, m => ({ type: "loot", name: m[1] })],
  [/^擊殺(?:稀有怪|精英)\s*(.*)$/, m => ({ type: "rare", name: m[1] })],
  [/^死亡$/, () => ({ type: "death" })],
  [/^完成任務\s*(.*)$/, m => ({ type: "quest", name: m[1], done: true })],
  [/^接受任務\s*(.*)$/, m => ({ type: "quest", name: m[1] })],
  [/^擊殺\s*(.*)$/, m => ({ type: "kill", name: m[1] })],
  [/^學會\s*(.*)$/, m => ({ type: "spell", name: m[1] })],
];
const RANK = ["level", "boss", "achievement", "loot", "zone", "rare", "death", "dungeon", "quest", "kill", "spell"];
export function eventOf(sh) {
  const said = typeof (sh && sh.moment) === "string" ? sh.moment.split("、") : [];
  let best = null;
  for (const s of said) {
    for (const [re, make] of READ) {
      const m = s.trim().match(re);
      if (!m) continue;
      const e = make(m);
      e.name = (e.name || "").trim();
      if (!e.name && e.type !== "level" && e.type !== "death") break;     // "完成任務 " with no name says nothing to word
      if (!best || RANK.indexOf(e.type) < RANK.indexOf(best.type)) best = e;
      break;
    }
  }
  return best;
}

// ---- the day: a holiday the picture was taken on (the browser's own calendar; the moon's from a table)
const LUNAR = { cny: ["2026-02-17", "2027-02-06", "2028-01-26", "2029-02-13", "2030-02-03"],
  boat: ["2026-06-19", "2027-06-09", "2028-05-28", "2029-06-16", "2030-06-05"],
  moon: ["2026-09-25", "2027-09-15", "2028-10-03", "2029-09-22", "2030-09-12"] };
export function festivalOf(sh) {
  const d = new Date(sh && sh.taken_at);
  if (isNaN(d)) return null;
  const md = (d.getMonth() + 1) * 100 + d.getDate(), day = Math.floor(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 864e5);
  const near = (list, before, after) => list.some(s => { const t = Math.floor(Date.parse(s + "T00:00:00Z") / 864e5); return day >= t - before && day <= t + after; });
  if (near(LUNAR.cny, 1, 3)) return { key: "cny", name: "春節", word: "過年", wish: "新年快樂", tail: "爆竹一聲除" };
  if (near(LUNAR.moon, 0, 0)) return { key: "moon", name: "中秋", word: "中秋", wish: "中秋快樂", tail: "千里共嬋娟" };
  if (near(LUNAR.boat, 0, 0)) return { key: "boat", name: "端午", word: "端午", wish: "端午安康", tail: "粽香過江來" };
  if (md === 1231 || md === 101) return { key: "year", name: "跨年", word: "跨年", wish: "新年快樂", tail: "舊歲換新符" };
  if (md === 1224 || md === 1225) return { key: "xmas", name: "聖誕", word: "聖誕節", wish: "聖誕快樂", tail: "雪夜鐘聲遠" };
  if (md === 214) return { key: "love", name: "情人節", word: "情人節", wish: "情人節快樂", tail: "相思寄此間" };
  if (md === 1031) return { key: "ghost", name: "萬聖節", word: "萬聖夜", wish: "不給糖就搗蛋", tail: "鬼火照前程" };
  if (md === 401) return { key: "fool", name: "愚人節", word: "愚人節", wish: "愚人節快樂", tail: "真假兩難分" };
  return null;
}

// ---- who: the character's class (in words) and pet, from the picture's notes
function whoOf(sh) {
  const c = { ...((sh && sh.character) || {}), ...(((sh && sh.clean) || {}).character || {}) };
  const cls = CLASS[c.class_file] || CLASS[c.class] || c.class || "";
  const pet = c.pet && typeof c.pet.name === "string" && c.pet.name ? c.pet.name : "";
  return { cls, pet, level: typeof c.level === "number" ? c.level : null };
}
const MOVES = { 戰士: ["旋風斬", "破甲", "斬殺", "猛擊"], 聖騎士: ["審判", "聖光", "制裁之錘", "十字軍"], 獵人: ["瞄準射擊", "多重射擊", "奧術射擊", "毒蛇釘刺"],
  盜賊: ["影襲", "背刺", "剔骨", "疾跑"], 牧師: ["心靈震爆", "神聖之火", "真言術", "懲擊"], 薩滿: ["閃電箭", "大地震擊", "閃電鏈", "風怒"],
  法師: ["炎爆術", "寒冰箭", "奧術飛彈", "暴風雪"], 術士: ["暗影箭", "腐蝕術", "灼燒", "恐懼術"], 德魯伊: ["星火術", "撕碎", "月火術", "橫掃"] };
const CLASS_BRAG = { 戰士: "一聲怒吼，連山都退了三步", 聖騎士: "聖光亮到讓太陽都戴上墨鏡", 獵人: "一箭射中了明天的靶心",
  盜賊: "潛行到連影子都找不到自己", 牧師: "一句禱告，讓整條街的人都想做好事", 薩滿: "跟風說了一聲，風就照做了",
  法師: "隨手一個法術，把天氣改成自己喜歡的", 術士: "連惡魔都來請教問題", 德魯伊: "變成一隻熊，森林自動讓路" };

// The pieces a frame's words are made of: who, where, what the sky is doing, and the event put in words.
function partsOf(sh, ctx) {
  const m = ctx.m, seed = ctx.seed >>> 0, w = whoOf(sh), e = eventOf(sh), f = festivalOf(sh), sky = skyOf(m);
  const at = m.place, zone = m.zone || at, name = ctx.name || "冒險者";
  const weather = { rain: pick(["雨下得很輕", "雨一直沒有停", "雨打在葉子上", "雨聲蓋過了腳步聲"], seed, 3),
    snow: pick(["雪落得很安靜", "雪一片一片地下", "雪把腳印都蓋住了"], seed, 3), sand: pick(["風沙很大", "沙子打在臉上", "天空是黃色的"], seed, 3),
    night: pick(["天很清", "風很涼", "四周很安靜", "星星很近"], seed, 3), day: pick(["光線很好", "風很輕", "影子拉得很長", "雲走得很慢"], seed, 3) }[sky];
  return { m, seed, sky, at, zone, name, e, f, weather, tod: TOD[m.tod], ...w, P: (list, salt = 0) => pick(list, seed, salt) };
}

// what the event is called in each frame: (e, p) => the frame's words, or undefined to fall back
const EVENT = {
  polaroid: (e, p) => { const n = e.name, { at, P, tod, weather } = p; return {
    level: [`升上 ${e.level} 級的時候，我剛好在${at}。`, `${at}的${tod}，${e.level} 級了，${weather}。`, `那天在${at}，${e.level} 級了，沒有人知道，只有風知道。`],
    boss: [`打倒${n}之後，${at}安靜得只剩下心跳。`, `${n}倒下的那一刻，我想把它記下來。`, `和${n}的那一戰，手到現在還在抖。`],
    achievement: [`「${n}」，一個小小的名字，記住了${at}的${tod}。`, `那天得到了「${n}」，${weather}。`],
    dungeon: e.done ? [`和大家走出${n}，外面的空氣好甜。`, `從${n}出來，才發現天已經${p.m.night ? "黑" : "亮"}了。`]
      : e.first ? [`第一次走進${n}，光從背後慢慢消失。`, `${n}的門口，我深呼吸了一次。`] : [`又一次走進${n}。`, `${n}裡很暗，但我不怕。`],
    zone: [`第一次來到${n}，什麼都想多看一眼。`, `${n}，比想像中還要遠，也還要好看。`, `踏進${n}的那一步，風換了味道。`],
    loot: [`拿到${n}的時候，手還在抖。`, `${n}，終於等到你了。`, `在${at}拿到了${n}，${weather}。`],
    rare: [`在${at}遇見了${n}，像遇見一個傳說。`, `${n}，原來真的存在。`],
    kill: [`${at}的${tod}，${n}倒在腳邊，${weather}。`, `收拾了${n}，在${at}坐了一會兒。`],
    quest: e.done ? [`「${n}」寫完了最後一筆，${at}的${tod}。`, `交出「${n}」，心裡輕了一點。`] : [`接下「${n}」，路又長了一點。`, `「${n}」，聽起來像一段很長的故事。`],
    death: [`在${at}倒下了，天空很高，${weather}。`, `躺在${at}的地上，第一次這麼仔細地看天空。`, `倒下的時候，${at}${weather}。`],
    spell: [`學會了${n}，像學會一個新的字。`, `${n}，今天多會了一件事。`] }[e.type]; },
  poem: (e, p) => ({
    level: ["一朝功力成", "歲月磨青鋒", "鬢霜劍更明"], boss: ["劍落敵酋傾", "一戰定乾坤", "孤鋒斬巨魔"], achievement: ["功名記此行", "青史留一筆"],
    dungeon: e.done ? ["同袍出險關", "劫後共舉杯"] : ["燈火入幽門", "深淵不見底"], zone: ["初識異鄉風", "此地未曾來"], loot: ["囊中得奇珍", "寶光照眼明"],
    rare: ["林深遇異獸", "奇物世間稀"], kill: ["刀下少一妖", "斬妖不留痕"], quest: e.done ? ["使命今朝畢", "千里不負託"] : ["一諾千金重", "受託不辭遠"],
    death: ["臥看浮雲過", "一躺一身輕"], spell: ["新學一招鮮", "秘法今初成"] }[e.type]),
  news: (e, p) => { const n = e.name, { name, at, zone } = p; return {
    level: [`快訊！${name}正式突破 ${e.level} 級　本台${at}直擊`, `${name}升上 ${e.level} 級　網友：終於`, `${e.level} 級！${name}${at}低調升級`],
    boss: [`${n}遭${name}擊敗　${zone}居民上街慶祝`, `獨家！${name}討伐${n}成功　現場畫面曝光`, `${n}倒下了　${name}：「還好」`],
    achievement: [`${name}達成「${n}」　專家：意義重大`, `「${n}」到手　${name}受訪笑而不答`],
    dungeon: e.done ? [`${name}一行人平安走出${n}　家屬鬆一口氣`] : [`${name}${e.first ? "首度" : "再度"}闖入${n}　記者追蹤報導`],
    zone: [`${name}首次踏上${n}　當地居民好奇圍觀`, `${n}迎來新面孔　${name}：「好大」`],
    loot: [`${name}${at}喜獲${n}　旁人羨慕不已`, `${n}出土！幸運兒是${name}`],
    rare: [`稀有目擊！${n}在${at}遭${name}收服`, `${at}傳說成真　${name}遇上${n}`],
    kill: [`${at}傳出打鬥聲　${n}不敵${name}`, `${n}${at}落敗　${name}全身而退`],
    quest: e.done ? [`${name}完成「${n}」　委託人感動落淚`] : [`${name}接下「${n}」　前途未卜`],
    death: [`${at}驚傳意外　${name}倒地　靈魂醫者已趕往`, `快訊：${name}在${at}陣亡　死因調查中`, `${name}${at}倒下　目擊者：「姿勢很帥」`],
    spell: [`${name}習得${n}　民眾：看不懂但很厲害`] }[e.type]; },
  wuxia: (e, p) => { const n = e.name, { name, at, zone } = p; return {
    level: [[`${name}閉關有成`, `${cnum(Math.min(e.level, 99))}重天境界初成`], [`${name}${at}頓悟`, "一夜之間功力大進"]],
    boss: [[`${name}力戰${n}`, `一劍封喉威震${zone}`], [`${name}決戰${n}`, "三百回合勝負方分"]],
    achievement: [[`${name}名動江湖`, `「${n}」之名不脛而走`]],
    dungeon: e.done ? [[`${name}與群俠走出${n}`, "劫後餘生把酒言歡"]] : [[`${name}${e.first ? "初探" : "再闖"}${n}`, "幽深處暗藏殺機"]],
    zone: [[`${name}遠赴${n}`, "異鄉風物初入眼簾"]], loot: [[`${name}巧得${n}`, "寶物出世引群雄覬覦"]],
    rare: [[`${name}偶遇${n}`, "三招之內勝負已分"]], kill: [[`${name}${at}斬${n}`, "刀光一閃塵埃落定"]],
    quest: e.done ? [[`${name}不負所託`, `「${n}」一事終告了結`]] : [[`${name}受人之託`, `「${n}」前路茫茫`]],
    death: [[`${name}${at}遇伏`, "欲知生死且聽下回分解"], [`${name}力竭倒地`, "江湖從此少一人？"]],
    spell: [[`${name}得授${n}`, "從此武功更上層樓"]] }[e.type]; },
  hotblood: (e, p) => { const n = e.name; return {
    level: [`（${e.level} 級的力量……湧上來了！）`, "（這就是……突破的感覺！）"], boss: [`（${n}……這就是你的極限嗎！）`, "（大家的力量……借給我吧！）"],
    death: ["（還……還沒結束……）", "（對不起……我先休息一下……）"], loot: [`（這股光芒……是${n}！）`], dungeon: ["（前面……就是最深處了！）"],
    zone: ["（新的戰場……我來了！）"], rare: [`（${n}……我等你很久了！）`], kill: [`（${n}，你擋不住我的！）`],
    quest: ["（約定……我一定會遵守！）"], achievement: ["（這份榮耀……屬於所有人！）"], spell: [`（${n}……我終於掌握了！）`] }[e.type]; },
  drama: (e, p) => { const n = e.name, { name, at } = p; return {
    death: [`${name}！你不能就這樣倒在${at}！`, "你醒醒！你答應過我要一起回去的！"], boss: [`打倒了${n}，可是我的心為什麼還是好痛！`],
    level: [`${e.level} 級了又怎樣？你還是不懂我！`], loot: [`${n}？你以為用${n}就能收買我嗎！`],
    quest: e.done ? [`「${n}」完成了，那我們呢？`] : [`你又接了「${n}」？你心裡到底有沒有我！`],
    dungeon: [`你要一個人進${n}？那我算什麼！`], zone: [`來到${n}，就能忘記過去嗎？`], achievement: [`「${n}」？我不要什麼成就，我只要你！`],
    kill: [`${n}是無辜的！你為什麼要這樣做！`], rare: [`${n}……原來你一直都在${at}等我。`], spell: [`學會${n}又怎樣，你學不會愛！`] }[e.type]; },
  chill: (e, p) => { const n = e.name, { at } = p; return {
    level: [`${e.level} 級了 好耶`, `升級了 ${e.level} 先去吃飯`], boss: [`${n} 打完了 好累`, `終於打過${n} 收工`],
    death: [`又死了 在${at} 跑屍好遠`, "倒了 先躺一下"], loot: [`拿到${n} 爽`, `${n} 終於出了`],
    quest: e.done ? [`「${n}」交了 下一個`] : [`接了「${n}」 明天再做`], dungeon: e.done ? [`${n}打完 散團`] : [`在${n}裡面 隊友好強`],
    zone: [`第一次來${n} 好大`], rare: [`遇到${n} 運氣不錯`], kill: [`打了${n} 還要打幾隻`], achievement: [`跳了個成就「${n}」 嘿嘿`], spell: [`學了${n} 還不會用`] }[e.type]; },
  grumpy: (e, p) => { const n = e.name; return {
    level: [`${e.level} 級。然後呢。`], boss: [`${n}，打完了。`], death: ["死了。再說一次，死了。", "躺平。字面上的。"], loot: [`${n}。還行。`],
    quest: e.done ? ["交了。下一個。"] : ["又接了一個。"], dungeon: [`${n}。排了好久。`], zone: ["新地方。一樣煩。"], kill: [`${n}。第幾隻了。`],
    rare: ["稀有。所以呢。"], achievement: ["成就。不重要。"], spell: ["新技能。要記鍵位。"] }[e.type]; },
  brag: (e, p) => { const n = e.name; return {
    level: [`一口氣衝上 ${e.level} 級，連經驗條都追不上`], boss: [`徒手教訓了${n}，${n}當場改過自新`, `讓${n}主動交出了地盤`],
    achievement: [`輕鬆拿下「${n}」，順便刷新紀錄`], dungeon: [`在${n}裡如入無人之境`], zone: [`第一次到${n}就被當地人誤認為導遊`],
    loot: [`${n}自己跳進了背包`], rare: [`${n}一見到本人就主動投降`], kill: [`${n}只看了一眼就自己倒下`],
    quest: [`「${n}」完成得比委託人想的還快`], death: ["倒下的姿勢被評為年度最帥"], spell: [`${n}一學就會，老師當場退休`] }[e.type]; },
  postcard: (e, p) => { const n = e.name, { at } = p; return {
    level: [`我在${at}升到 ${e.level} 級了！`], boss: [`今天打倒了${n}，想第一個告訴你。`], zone: [`我第一次來到${n}，好想帶你來看。`],
    loot: [`我拿到了${n}，下次拿給你看。`], death: [`我在${at}倒下了一次，不過沒事，別擔心。`], dungeon: e.done ? [`我們剛走出${n}，大家都平安。`] : [`我走進了${n}，裡面好暗。`],
    quest: e.done ? [`我幫人完成了「${n}」。`] : [`我接下了「${n}」，又要出發了。`], achievement: [`我得到了「${n}」，有一點驕傲。`],
    kill: [`我在${at}打倒了${n}。`], rare: [`我在${at}遇見了${n}，好難得。`], spell: [`我學會了${n}。`] }[e.type]; },
  quest: (e, p) => { const n = e.name, { at, zone } = p, go = `抵達${at}`; return {
    level: { title: `成為 ${e.level} 級的冒險者`, goals: [go, `升上 ${e.level} 級`, "拍下這一刻"] },
    boss: { title: `討伐：${n || "首領"}`, goals: [`前往${at}`, `擊敗${n || "首領"}`, "拍下勝利的一刻"] },
    achievement: { title: n || "達成成就", goals: [go, `達成「${n}」`, "拍下這一刻"] },
    dungeon: { title: e.done ? `${n}的歸途` : `深入${n}`, goals: e.done ? [`走完${n}`, "和隊友一起出來", "拍下這一刻"] : [`進入${n}`, "別跟隊友走散", "拍下這一刻"] },
    zone: { title: `初到${n}`, goals: [`第一次來到${n}`, "四處看看", "拍下這一刻"] },
    loot: { title: "意外的收穫", goals: [go, `拿到${n}`, "拍下這一刻"] },
    rare: { title: `傳說中的${n}`, goals: [`在${zone}找到${n}`, `擊敗${n}`, "拍下這一刻"] },
    kill: { title: `清理${zone}`, goals: [go, `擊殺${n}`, "拍下這一刻"] },
    quest: { title: n || "一件委託", goals: e.done ? [`完成「${n}」`, "交回任務", "拍下這一刻"] : [`接下「${n}」`, "準備出發", "拍下這一刻"] },
    death: { title: "重新站起來", goals: [`在${at}倒下`, "找到自己的屍體", "拍下這一刻"] },
    spell: { title: "學無止境", goals: [`學會${n}`, "找個怪試試看", "拍下這一刻"] } }[e.type]; },
  achievement: (e, p) => { const n = e.name, { at, zone } = p; return {
    level: [[`${e.level} 級`, `在${at}升上 ${e.level} 級。`]], boss: [[`${n}終結者`, `在${zone}擊敗${n}。`]], achievement: [[n || "成就達成", `達成「${n}」，順手拍下來。`]],
    dungeon: [e.done ? [`${n}歸來`, `和隊友一起打完${n}。`] : [`初探${n}`, `進入${n}。`]], zone: [[`${n}旅人`, `第一次來到${n}。`]],
    loot: [["寶物到手", `獲得${n}。`]], rare: [["稀有獵人", `擊殺稀有的${n}。`]], kill: [[`${n}剋星`, `在${at}擊殺${n}。`]],
    quest: [e.done ? ["使命必達", `完成任務「${n}」。`] : ["接下委託", `接受任務「${n}」。`]], death: [["地板的朋友", `在${at}陣亡。至少拍到了。`]],
    spell: [["好學不倦", `學會${n}。`]] }[e.type]; },
  wanted: (e, p) => { const n = e.name, { at } = p; return {
    level: `擅自升到 ${e.level} 級`, boss: `私自擊敗${n}，搶走所有風頭`, death: `在${at}陣亡，害靈魂醫者加班`, loot: `私吞${n}`,
    kill: `在${at}對${n}下手`, rare: `獵捕保育類${n}`, quest: e.done ? `完成「${n}」卻沒有分紅` : `接下「${n}」後行蹤成謎`,
    dungeon: `擅闖${n}`, zone: `未經許可進入${n}`, achievement: `以「${n}」之名招搖過市`, spell: `私學${n}` }[e.type]; },
  manga: (e, p) => { const n = e.name, { name, at } = p; return {
    level: { say: `這股力量……${e.level} 級了！`, sfx: "叮——！", end: `${name}還不知道，${e.level} 級只是開始。` },
    boss: { say: `${n}……結束了！`, sfx: "轟——！", end: `${n}倒下的聲音，傳遍了整個${p.zone}。` },
    death: { say: "可惡……要倒下了嗎……", sfx: "咚", end: `${name}倒下時，想起了那天的${at}。` },
    loot: { say: `這是……${n}！？`, sfx: "閃——", end: `${name}還不知道，${n}背後藏著什麼。` },
    zone: { say: `這裡就是……${n}……`, sfx: "呼——", end: `${name}踏進${n}的第一步，故事開始了。` },
    dungeon: { say: e.done ? "終於……出來了……" : `大家小心，${n}到了。`, sfx: "轟隆", end: e.done ? "然而，有人在出口等著他們。" : `${n}深處，有什麼正在甦醒。` },
    quest: { say: e.done ? `「${n}」……搞定！` : `「${n}」……交給我吧！`, sfx: "啪！", end: "誰也沒想到，這件事還沒結束。" },
    kill: { say: `${n}，你的對手是我！`, sfx: "唰！", end: `${n}並不是最後一個。` },
    rare: { say: `那是……傳說中的${n}！`, sfx: "嗡——", end: `${name}的手，第一次在發抖。` },
    achievement: { say: `「${n}」……達成了嗎？`, sfx: "鏘！", end: "這份榮耀，會帶來新的麻煩。" },
    spell: { say: `新招式……${n}！`, sfx: "嗡！", end: `${name}還沒發現，這一招的真正用法。` } }[e.type]; },
  magazine: (e, p) => { const n = e.name; return {
    level: `${e.level} 級只是開始。`, boss: `${n}？其實沒那麼難。`, death: "倒下也是旅程的一部分。", loot: `${n}是運氣，也是實力。`,
    zone: `${n}比照片還美。`, dungeon: e.done ? "能平安出來，要謝謝隊友。" : `${n}裡面的事，我不能說。`, quest: "答應的事就要做到。",
    kill: "我只是剛好路過。", rare: `遇到${n}？那是緣分。`, achievement: `「${n}」？我自己也很意外。`, spell: `${n}還在練。` }[e.type]; },
  travel: (e, p) => { const n = e.name; return {
    zone: `第一次來${n}，先找飛行管理員。`, dungeon: e.done ? "出副本後記得修裝備。" : `進${n}前記得修裝、補藥水。`, death: "這附近危險，別一個人走。",
    boss: `${n}很兇，揪團再來。`, rare: `${n}會換地方出現，看到要把握。`, loot: "好東西會在不經意的時候出現。", level: "升級了，記得回去找訓練師。",
    quest: e.done ? "交完任務，別忘了看看獎勵。" : "接任務前，先看看地圖上的位置。", kill: "這裡的怪會重生，別待太久。",
    achievement: "成就面板裡還有好多沒解開的。", spell: "新技能記得拉到快捷列上。" }[e.type]; },
  rpg: (e, p) => { const n = e.name, { name } = p; return {
    level: `${name}的等級提升到 ${e.level} 了！`, boss: `${n}被打倒了！獲得了大量經驗值。`, loot: `獲得了「${n}」！`,
    death: `${name}倒下了……　▶ 繼續　　放棄`, quest: e.done ? `任務「${n}」完成了！` : `接受了任務「${n}」。`, zone: `來到了${n}。`,
    dungeon: e.done ? `離開了${n}。外面的空氣真好。` : `進入了${n}。氣氛變得緊張起來……`, kill: `${n}被打倒了！`,
    rare: `稀有的${n}出現了！……然後被打倒了！`, achievement: `達成了「${n}」！`, spell: `學會了${n}！` }[e.type]; },
  movie: (e, p) => { const n = e.name; return {
    level: [`${e.level} 級了。可是，這條路還很長。`], boss: [`${n}……你終於倒下了。`], death: ["原來……倒下的感覺是這樣。", "再給我……一點時間……"],
    loot: [`這就是……${n}嗎。`], zone: [`${n}……我終於來了。`], dungeon: e.done ? ["我們……活著出來了。"] : [`準備好了嗎？我們進${n}。`],
    quest: e.done ? [`「${n}」……結束了。`] : [`「${n}」……這一次，我不會再逃。`], kill: [`對不起了，${n}。`],
    rare: [`${n}……原來你真的存在。`], achievement: [`「${n}」……這只是開始。`], spell: [`${n}……我學會了。`] }[e.type]; },
  tagline: (e, p) => { const n = e.name; return {
    level: `${e.level} 級，故事才正要開始。`, boss: `${n}倒下的那天，一切都變了。`, death: "倒下，是為了再站起來。", loot: `${n}，改變了一切。`,
    zone: `${n}，從這裡開始。`, dungeon: e.done ? "活著走出來的人，才有故事可以說。" : `${n}，有去無回？`, quest: "一個承諾，一段旅程。",
    kill: "這不是第一戰，也不會是最後一戰。", rare: "有些相遇，一生只有一次。", achievement: "榮耀，從來不是終點。", spell: "新的力量，新的代價。" }[e.type]; },
};

// the day's words, for the frames that say something about it
const FEST = {
  polaroid: (f, p) => [`${p.at}的${f.word}，${p.weather}。`, `${f.word}那天，我在${p.at}。`, `在${p.at}過了${f.word}，也不錯。`],
  poem: f => [f.tail],
  news: (f, p) => [`${f.name}特別報導　${p.name}現身${p.at}`, `${p.zone}${f.word}氣氛濃厚　${p.name}：「${f.wish}」`],
  wuxia: (f, p) => [[`${p.name}${f.word}夜宿${p.at}`, `江湖兒女共賀${f.name}`]],
  drama: (f, p) => [`${f.word}，你說好要陪我的！`, `又是一個人的${f.word}……`],
  chill: (f, p) => [`${f.word}還在${p.at}晃 ${f.wish}`, `${f.wish} 我在${p.at}`],
  grumpy: f => [`${f.word}。照樣上線。`],
  brag: (f, p) => [`${f.word}當天一個人撐起了${p.zone}的節日氣氛`],
  postcard: (f, p) => [`${f.wish}！我在${p.at}陪你過${f.word}。`],
  achievement: (f, p) => [[`${f.name}冒險家`, `${f.word}那天還在${p.at}冒險。`]],
  movie: (f, p) => [`${f.word}快樂。不管你在哪裡。`],
  tagline: f => `這個${f.word}，冒險不打烊。`,
  rpg: (f, p) => `${p.at}到處都是${f.word}的氣氛。${f.wish}！`,
  diary: (f, p) => `今天是${f.word}，${f.wish}。`,
};

// more everyday words than the frame's own function keeps
const MORE = {
  polaroid: p => [`${p.tod}的${p.at}，${p.weather}，我在這裡停了很久。`, `沒有要去哪裡，只是想在${p.at}多待一下。`, `${p.at}，${p.weather}，什麼事都沒發生，剛剛好。`,
    `如果有人問我${p.zone}是什麼樣子，我會給他看這張。`, `${p.weather}，${p.at}慢慢地變成記憶。`, `那天在${p.at}，我把時間放得很慢。`,
    `走著走著，就到了${p.at}。`, `有些地方，路過一次就記得一輩子，${p.at}是其中一個。`],
  poem: p => ({ rain: ["夜雨漲秋池", "雨歇鳥聲稀", "孤舟聽雨眠", "雨洗遠山青"], snow: ["千山鳥飛絕", "踏雪尋梅去", "白頭共看雪"],
    sand: ["大漠孤煙直", "駝鈴響晚風", "沙暗不見城"], night: ["舉杯邀明月", "夜深人未眠", "螢火伴歸人", "銀河落九天"],
    day: ["行到水窮處", "坐看雲起時", "長風送萬里", "山高月自小"] })[p.sky],
  news: p => [`${p.name}現身${p.at}　疑似迷路`, `${p.at}出現可疑人物　自稱「只是路過」`, `${p.zone}${p.m.night ? "深夜" : "今日"}平靜無事　${p.name}到此一遊`,
    `本台直擊${p.name}在${p.at}發呆　長達十分鐘`, `${p.at}風景引發熱議　${p.name}：「拍就對了」`, `${p.name}${p.at}被拍到　經紀公司不回應`],
  wuxia: p => [[`${p.name}${p.m.night ? "夜" : "晝"}行${p.at}`, "路見不平拔刀相助"], [`${p.name}獨坐${p.at}`, "心事誰人能解"],
    [`${p.name}客居${p.at}`, "一壺濁酒話當年"], [`${p.name}路過${p.at}`, "不料竟捲入一場風波"]],
  hotblood: p => ["（我的身體……自己動起來了！）", "（這一擊……要把一切都賭上！）", "（不會再讓任何人倒下！）", "（感覺到了……大家的心跳！）"],
  drama: p => [`說！你昨天是不是去了${p.at}！`, `我在${p.at}等了你一整天！`, `從今天起，${p.zone}跟我再也沒有關係！`, "你根本就不是我認識的那個人！"],
  chill: p => [`在${p.at}發呆 不想打怪`, `${p.at}的風好舒服`, `背包又滿了 回城好遠`, `今天的${p.at}好安靜`, `走到${p.at} 腿好痠`, `${p.at}拍一張 收工`],
  grumpy: p => ["上線。打卡。", "又是這裡。", "走好久。", "怪很多。人更多。", "就這樣吧。", "我沒事。真的。"],
  brag: p => [`在${p.at}站了三秒，當地的地價就漲了`, `${p.zone}的風景特地為本人調了濾鏡`, "被路過的怪物要求合照", `一個轉身讓${p.at}的天氣放晴`],
  postcard: p => [`我在${p.at}，這裡的${p.tod}很美。`, `${p.at}讓我想起你。`, `今天走到了${p.at}，${p.weather}。`, `${p.zone}很大，我還沒走完。`],
  achievement: p => [[`${p.at}常客`, `又一次來到${p.at}。`], ["隨手一拍", "在路上拍下一張截圖。"], [`${p.tod}散步家`, `${p.tod}在${p.at}散步。`]],
  wanted: p => `在${p.at}${pick(["偷看風景", "擋住別人的路", "站得太久", "笑得太開心", "跳來跳去"], p.seed, 4)}`,
  manga: p => ({ say: pick([`${p.at}……好像有什麼不對勁。`, "這種感覺……是誰在看我？", "總覺得……今天會發生什麼。", "前面……有光！"], p.seed, 5),
    end: pick([`${p.name}沒注意到，草叢裡有一雙眼睛。`, "這一天，後來被寫進了傳說。", `${p.at}的風，悄悄改變了方向。`], p.seed, 6) }),
  magazine: p => pick(["每一次停下來，都是為了走更遠。", `${p.zone}？我會再來的。`, "我的背包裡，裝的都是回憶。", "冒險，不一定要打怪。"], p.seed, 7),
  travel: p => pick([`${p.at}的${p.tod}最好看，記得早點來。`, "找個高處，風景會不一樣。", "帶點吃的，走累了可以坐下來。", "跟著路走，不會錯。"], p.seed, 8),
  rpg: p => pick([`${p.at}的空氣很清新。……什麼也沒有發生。`, `你在${p.at}休息了一下。體力恢復了！`, `${p.at}的告示牌上寫著：「歡迎光臨」。`,
    `一陣風吹過${p.at}。你覺得今天會是好日子。`], p.seed, 9),
  movie: p => [`這裡……就是${p.at}嗎。`, "有些話，只能說給風聽。", "走吧，前面還有很長的路。", `${p.m.night ? "天亮" : "天黑"}以前，我們得到${p.zone}。`],
  tagline: p => pick(["每一張截圖，都是一個沒說完的故事。", "旅程沒有終點，只有下一站。", `在${p.zone}，一切都有可能。`, "你準備好了嗎？"], p.seed, 10),
};

// A piece of a frame's words (each frame's function in shotinfo.js puts it where it goes): the event's words most
// of the time (8 in 10), a holiday's half the time, the more everyday words a little over half the time; null: the
// function's own. Each source gives a list to choose from, or one piece (a string or an object).
export function words(kind, sh, ctx) {
  const p = partsOf(sh, ctx), roll = (p.seed >>> 4) % 10, more = (p.seed >>> 9) % 10;
  const one = (v, salt) => v == null ? null : Array.isArray(v) ? (v.length ? pick(v, p.seed, salt) : null) : v;
  let v = null;
  if (p.e && roll < 8 && EVENT[kind]) v = one(EVENT[kind](p.e, p), 11);
  if (v == null && p.f && (p.e ? roll >= 8 : roll < 5) && FEST[kind]) v = one(FEST[kind](p.f, p), 12);
  if (v == null && more < 6 && MORE[kind]) v = one(MORE[kind](p), 13);
  return v;
}
export const moveOf = (sh, ctx, salt = 0) => { const w = whoOf(sh); return MOVES[w.cls] ? pick(MOVES[w.cls], ctx.seed, salt) : null; };
export const classBrag = sh => CLASS_BRAG[whoOf(sh).cls] || null;
export const petOf = sh => whoOf(sh).pet;

// ---- the words the frames the album added later say whole (日記本, 收藏卡)
const WEEK = "日一二三四五六";
export function diaryText(sh, ctx) {
  const p = partsOf(sh, ctx), d = new Date(sh.taken_at), n = p.e && p.e.name;
  const date = isNaN(d) ? "" : `${d.getMonth() + 1} 月 ${d.getDate()} 日　星期${WEEK[d.getDay()]}`;
  const sky = { rain: "雨", snow: "雪", sand: "風沙", night: "晴（晚上）", day: "晴" }[p.sky];
  const open = p.P([`今天去了${p.at}。`, `今天走到${p.at}。`, `${p.tod}到了${p.at}。`, `今天的冒險在${p.at}。`], 20);
  const what = p.e ? ({
    level: `升到 ${p.e.level} 級了！好開心。`, boss: `打倒了${n}，大家都好厲害。`, achievement: `得到了成就「${n}」。`,
    dungeon: p.e.done ? `和隊友一起打完了${n}。` : `${p.e.first ? "第一次" : "又"}進了${n}，裡面好暗。`, zone: `第一次來到${n}，好大。`,
    loot: `拿到了${n}，要好好收著。`, rare: `遇到了稀有的${n}！`, kill: `打倒了${n}。`, quest: p.e.done ? `完成了「${n}」。` : `接了「${n}」，明天再做。`,
    death: "不小心倒下了一次，跑回來好遠。", spell: `學會了${n}。` }[p.e.type]) : p.P([`${p.weather}。`, "沒有特別的事，只是到處走走。", "風景很好，拍了一張。"], 21);
  const close = p.f && FEST.diary ? FEST.diary(p.f, p) : p.pet ? p.P([`${p.pet}今天也很乖。`, `${p.pet}一直跟在旁邊。`, `回去要餵${p.pet}。`], 22)
    : p.P(["明天也要加油。", "背包快滿了，要回城一趟。", "今天就寫到這裡。", "好想睡覺。", "下次還要再來。"], 23);
  return { date, sky, lines: [open, what, close] };
}

const RARITY = [["普通", "#9aa3ad"], ["精良", "#3fa34d"], ["稀有", "#2f7fd6"], ["史詩", "#9b4fd6"], ["傳說", "#e08a1e"]];
export function cardText(sh, ctx) {
  const p = partsOf(sh, ctx), e = p.e, lv = p.level || 1, t = e && e.type;
  const tier = t === "boss" || t === "achievement" ? 4 : t === "level" || t === "loot" || t === "rare" ? 3 : t === "dungeon" || t === "zone" ? 2
    : t ? 1 : (p.seed >>> 6) % 20 === 0 ? 3 : (p.seed >>> 6) % 4 === 0 ? 1 : 0;
  const [rarity, color] = RARITY[tier];
  const moves = MOVES[p.cls] || ["揮砍", "衝刺", "迴避", "蓄力"];
  const skill = e && e.name && t !== "quest" ? { name: { boss: "首領剋星", loot: "寶物加持", rare: "稀有獵手", achievement: "榮耀之證", dungeon: "副本老手",
    zone: "開拓者", kill: "連斬", spell: e.name }[t] || p.P(moves, 30),
    text: { boss: `擊敗${e.name}時，攻擊力翻倍。`, loot: `裝備${e.name}時，全能力提升。`, rare: `對稀有敵人造成額外傷害。`, achievement: `「${e.name}」的持有者。`,
      dungeon: `在${e.name}中不會迷路。`, zone: `在${e.name}移動速度提升。`, kill: `擊殺${e.name}後，下一擊必定暴擊。`, spell: "剛學會，還不太熟練。" }[t] || "" }
    : t === "death" ? { name: "不屈", text: "倒下後，下一回合以一點生命復活。" } : t === "level" ? { name: "成長", text: `升到 ${e.level} 級時，抽一張卡。` }
    : { name: p.P(moves, 30), text: p.P([`在${p.zone}時攻擊力 +${1 + p.seed % 3}。`, `${p.m.night ? "夜晚" : "白天"}時防禦力提升。`,
      `${p.weather}時，有機率閃避攻擊。`, "每回合開始時，回復一點生命。"], 31) };
  const flavor = p.f ? `「${p.f.wish}！」` : p.P([`「${p.at}的風，記得我的名字。」`, "「冒險，才剛開始。」", "「背包永遠不夠大。」",
    `「下一站，${p.zone}以外的地方。」`, "「拍下來，就是永遠。」"], 32);
  const atk = Math.max(1, Math.round(lv / 6 + (p.seed % 4) + tier)), def = Math.max(1, Math.round(lv / 7 + ((p.seed >>> 3) % 4) + tier / 2));
  return { rarity, color, tier, type: [p.cls || "冒險者", `Lv ${lv}`].join(" · "), skill, flavor, atk, def, cost: Math.min(10, 1 + Math.round(lv / 8) + (tier > 2 ? 1 : 0)) };
}
