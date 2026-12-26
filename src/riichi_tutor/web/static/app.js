const tileCatalog = {
  "1m": { face: "一", sub: "萬", suit: "man", label: "一萬" },
  "2m": { face: "二", sub: "萬", suit: "man", label: "二萬" },
  "3m": { face: "三", sub: "萬", suit: "man", label: "三萬" },
  "4m": { face: "四", sub: "萬", suit: "man", label: "四萬" },
  "5m": { face: "五", sub: "萬", suit: "man", label: "五萬" },
  "6m": { face: "六", sub: "萬", suit: "man", label: "六萬" },
  "7m": { face: "七", sub: "萬", suit: "man", label: "七萬" },
  "8m": { face: "八", sub: "萬", suit: "man", label: "八萬" },
  "9m": { face: "九", sub: "萬", suit: "man", label: "九萬" },
  "1p": { face: "①", sub: "筒", suit: "pin", label: "一筒" },
  "2p": { face: "②", sub: "筒", suit: "pin", label: "二筒" },
  "3p": { face: "③", sub: "筒", suit: "pin", label: "三筒" },
  "4p": { face: "④", sub: "筒", suit: "pin", label: "四筒" },
  "5p": { face: "⑤", sub: "筒", suit: "pin", label: "五筒" },
  "6p": { face: "⑥", sub: "筒", suit: "pin", label: "六筒" },
  "7p": { face: "⑦", sub: "筒", suit: "pin", label: "七筒" },
  "8p": { face: "⑧", sub: "筒", suit: "pin", label: "八筒" },
  "9p": { face: "⑨", sub: "筒", suit: "pin", label: "九筒" },
  "1s": { face: "1", sub: "索", suit: "sou", label: "一索" },
  "2s": { face: "2", sub: "索", suit: "sou", label: "二索" },
  "3s": { face: "3", sub: "索", suit: "sou", label: "三索" },
  "4s": { face: "4", sub: "索", suit: "sou", label: "四索" },
  "5s": { face: "5", sub: "索", suit: "sou", label: "五索" },
  "6s": { face: "6", sub: "索", suit: "sou", label: "六索" },
  "7s": { face: "7", sub: "索", suit: "sou", label: "七索" },
  "8s": { face: "8", sub: "索", suit: "sou", label: "八索" },
  "9s": { face: "9", sub: "索", suit: "sou", label: "九索" },
  "E": { face: "東", sub: "", suit: "honor", label: "東" },
  "S": { face: "南", sub: "", suit: "honor", label: "南" },
  "W": { face: "西", sub: "", suit: "honor", label: "西" },
  "N": { face: "北", sub: "", suit: "honor", label: "北" },
  "P": { face: "白", sub: "", suit: "honor", label: "白" },
  "F": { face: "發", sub: "", suit: "sou", label: "發" },
  "C": { face: "中", sub: "", suit: "red", label: "中" }
};

const gameState = {
  preview: {
    initialScore: 25000,
    initialRemaining: 69,
    handCount: 13,
    shanten: 4,
    redTile: "5p",
    riichiSeats: ["east"],
    rivers: {
      south: ["N", "9m", "1p", "P", "6s", "2m", "8p", "F", "4s", "7m", "3p", "C"],
      west: ["N", "1p", "9s", "3m", "C", "6p", "8m", "S", "2s", "P", "7p", "5m"],
      north: ["9m", "2p", "W", "7s", "1m", "P", "4p", "6m", "E", "9p", "3s", "F"],
      east: ["9p", "S", "1s", "6m", "W", "2s", "8m", "C", "5p", "N", "4m", "7s"]
    },
    hands: [
      ["2m", "3m", "4m", "5m", "6m", "2p", "3p", "4p", "5p", "7s", "8s", "9s", "E", "3s"],
      ["1m", "2m", "3m", "5m", "6m", "7m", "2p", "4p", "5p", "6p", "3s", "4s", "P", "8s"],
      ["2m", "4m", "5m", "6m", "7m", "1p", "2p", "3p", "5p", "6p", "7s", "8s", "F", "9m"]
    ],
    melds: { west: [["F", "F", "F"]] },
    decision: { chosen_tile: "東", chosen_q: 0.72, recommended_tile: "五筒", recommended_q: 0.95, q_gap: 0.23 },
    explanation: "離線預覽示例：先比較有效進張，再檢查他家立直後的安全牌。正式 Q 值與解釋需啟動後端。"
  },
  replay: {
    rounds: [
      { name: "東 1 局", dora: ["1m", "5p"], scores: [25000, 25000, 25000, 25000] },
      { name: "東 2 局", dora: ["3s", "8m"], scores: [23300, 26700, 25000, 25000] },
      { name: "東 3 局", dora: ["5p", "7s"], scores: [11100, 32100, 27800, 29000] },
      { name: "東 4 局", dora: ["7m", "2p"], scores: [14900, 29100, 30500, 25500] }
    ],
    maxTurn: 12,
    passRate: 30,
    mistakes: [
      { round: 0, turn: 4, chosen: "P", best: "5p", chosenQ: 0.72, bestQ: 0.95 },
      { round: 1, turn: 6, chosen: "2m", best: "5p", chosenQ: 0.51, bestQ: 0.89 },
      { round: 2, turn: 8, chosen: "F", best: "5p", chosenQ: 0.31, bestQ: 0.93 },
      { round: 3, turn: 10, chosen: "7m", best: "5p", chosenQ: 0.44, bestQ: 0.91 }
    ]
  }
};

// 以自家為 0 依打牌順序排列：下家在右（east）、對家在上（north）、上家在左（west）
const SEAT_ORDER = ["south", "east", "north", "west"];

const tileInk = { blue: "#1d5c9b", green: "#14804f", red: "#c8232f", black: "#1b2530", teal: "#17708f" };
const tileSvg = (body) => `<svg class="tile-symbol" viewBox="0 0 52 68" aria-hidden="true">${body}</svg>`;

// 筒子：外環 + 象牙環 + 八瓣內圈 + 花心，縮小到牌河尺寸仍保留輪廓
const pip = (x, y, r, color) => {
  const petal = (2 * Math.PI * r * .5) / 16;
  return `<g transform="translate(${x} ${y})">
    <circle r="${r}" fill="${color}"/>
    <circle r="${(r * .8).toFixed(2)}" fill="#fffaf0"/>
    <circle r="${(r * .64).toFixed(2)}" fill="${color}"/>
    <circle r="${(r * .5).toFixed(2)}" fill="none" stroke="#fffaf0" stroke-width="${(r * .16).toFixed(2)}" stroke-dasharray="${petal.toFixed(2)} ${petal.toFixed(2)}"/>
    <circle r="${(r * .2).toFixed(2)}" fill="#fffaf0"/>
  </g>`;
};

const { blue: B, green: G, red: R } = tileInk;
const pinLayouts = {
  2: [[26, 19, 11, G], [26, 49, 11, B]],
  3: [[13, 13, 9, B], [26, 34, 9, R], [39, 55, 9, G]],
  4: [[15, 19, 10, B], [37, 19, 10, G], [15, 49, 10, G], [37, 49, 10, B]],
  5: [[14, 14, 8.5, B], [38, 14, 8.5, G], [26, 34, 8.5, R], [14, 54, 8.5, G], [38, 54, 8.5, B]],
  6: [[15, 12, 8.4, G], [37, 12, 8.4, G], [15, 36, 8.4, R], [37, 36, 8.4, R], [15, 56, 8.4, R], [37, 56, 8.4, R]],
  7: [[11, 8, 6.6, G], [26, 14, 6.6, G], [41, 20, 6.6, G], [15, 38, 7.6, R], [37, 38, 7.6, R], [15, 57, 7.6, R], [37, 57, 7.6, R]],
  8: [[15, 9, 7.4, B], [37, 9, 7.4, B], [15, 26, 7.4, B], [37, 26, 7.4, B], [15, 42, 7.4, B], [37, 42, 7.4, B], [15, 59, 7.4, B], [37, 59, 7.4, B]],
  9: [[11, 12, 7, B], [26, 12, 7, B], [41, 12, 7, B], [11, 34, 7, R], [26, 34, 7, R], [41, 34, 7, R], [11, 56, 7, G], [26, 56, 7, G], [41, 56, 7, G]]
};

const pinSvg = (rank, red) => {
  if (rank === 1) {
    const ring = Array.from({ length: 12 }, (_, i) => {
      const a = i * Math.PI / 6;
      return `<circle cx="${(26 + Math.cos(a) * 18.5).toFixed(2)}" cy="${(34 + Math.sin(a) * 18.5).toFixed(2)}" r="2.2" fill="${G}"/>`;
    }).join("");
    return tileSvg(`<circle cx="26" cy="34" r="22" fill="none" stroke="${B}" stroke-width="1.6"/>${ring}
      ${pip(26, 34, 15, R)}
      <circle cx="26" cy="34" r="15.6" fill="none" stroke="${B}" stroke-width="1.4"/>`);
  }
  return tileSvg(pinLayouts[rank].map(([x, y, r, c]) => pip(x, y, r, red ? R : c)).join(""));
};

// 索子：圓頭竹節，中央與兩端有節，左側高光
const stick = (x, y, len, color, angle = 0) => {
  const h = len / 2;
  return `<g transform="translate(${x} ${y}) rotate(${angle})">
    <rect x="-3.3" y="${-h}" width="6.6" height="${len}" rx="3.3" fill="${color}"/>
    <rect x="-1.9" y="${-h + 2}" width="1.4" height="${len - 4}" rx=".7" fill="#fff" opacity=".38"/>
    <path d="M-3.3 0h6.6M-3.3 ${(-h + 2.6).toFixed(1)}h6.6M-3.3 ${(h - 2.6).toFixed(1)}h6.6" stroke="#fffaf0" stroke-width="1.15"/>
    <rect x="-3.3" y="${-h}" width="6.6" height="${len}" rx="3.3" fill="none" stroke="rgba(0,0,0,.28)" stroke-width=".6"/>
  </g>`;
};

const T = tileInk.teal;
const souLayouts = {
  2: [[26, 19, 25, T], [26, 49, 25, G]],
  3: [[26, 19, 25, T], [15, 49, 25, G], [37, 49, 25, G]],
  4: [[15, 19, 25, T], [37, 19, 25, G], [15, 49, 25, G], [37, 49, 25, T]],
  5: [[12, 19, 25, G], [40, 19, 25, T], [26, 34, 25, R], [12, 49, 25, T], [40, 49, 25, G]],
  6: [[12, 19, 25, T], [26, 19, 25, T], [40, 19, 25, T], [12, 49, 25, G], [26, 49, 25, G], [40, 49, 25, G]],
  7: [[26, 11, 17, R], [12, 33, 19, G], [26, 33, 19, G], [40, 33, 19, G], [12, 56, 19, T], [26, 56, 19, T], [40, 56, 19, T]],
  8: [[9, 19, 25, G], [20, 19, 25, G, 22], [32, 19, 25, G, -22], [43, 19, 25, G], [9, 49, 25, T], [20, 49, 25, T, -22], [32, 49, 25, T, 22], [43, 49, 25, T]],
  9: [[12, 12, 19, G], [26, 12, 19, R], [40, 12, 19, T], [12, 34, 19, G], [26, 34, 19, R], [40, 34, 19, T], [12, 56, 19, G], [26, 56, 19, R], [40, 56, 19, T]]
};

const bambooSvg = (rank, red) => {
  if (rank === 1) {
    return tileSvg(`
      <path d="M20 45Q12 52 9 62Q18 59 24 52M27 49Q31 58 41 62Q38 52 32 45" fill="${G}" stroke="#0d5237" stroke-width="1.1"/>
      <path d="M17 44Q8 41 6 34Q15 36 21 33" fill="#2e9f68" stroke="#0d5237" stroke-width=".8"/>
      <ellipse cx="26" cy="35" rx="11.5" ry="15.5" fill="${red ? R : "#197c50"}" stroke="#0f4a36" stroke-width="1.4"/>
      <path d="M20 27Q28 33 33 39Q27 45 19 42" fill="#38b07a"/>
      <path d="M21 29Q26 32 30 35M19 34Q26 38 31 40M21 39Q25 41 29 43" fill="none" stroke="#e8c45a" stroke-width="1.6" stroke-linecap="round"/>
      <circle cx="29" cy="16" r="7.2" fill="#238a59" stroke="#0f4a36" stroke-width="1.3"/>
      <path d="M27 9.5Q29 4 33 6" fill="none" stroke="${R}" stroke-width="1.6" stroke-linecap="round"/>
      <circle cx="31" cy="15" r="1.6" fill="#0d221b"/><circle cx="31.5" cy="14.5" r=".5" fill="#fff"/>
      <path d="M35.5 15.5l8 2.4-8 2.8z" fill="${R}"/>
      <path d="M23 50l-3 9m10-9 3 9" stroke="#9a6b35" stroke-width="1.8" stroke-linecap="round"/>`);
  }
  return tileSvg(souLayouts[rank].map(([x, y, len, c, a]) => stick(x, y, len, red ? R : c, a)).join(""));
};

const glyph = (text, y, size, color) => `<text x="26" y="${y}" text-anchor="middle" font-family="'Noto Serif TC','Source Han Serif TC',serif" font-weight="900" font-size="${size}" fill="${color}">${text}</text>`;

const faceMarkup = (code, red = false) => {
  const tile = tileCatalog[code] || tileCatalog.P;
  let symbol;
  if (code.endsWith("p")) symbol = pinSvg(Number(code[0]), red);
  else if (code.endsWith("s")) symbol = bambooSvg(Number(code[0]), red);
  else if (code.endsWith("m")) symbol = tileSvg(glyph(tile.face, 30, 28, red ? R : tileInk.black) + glyph("萬", 62, 27, R));
  else if (code === "P") symbol = tileSvg(`<rect x="9" y="10" width="34" height="48" rx="3" fill="none" stroke="${tileInk.blue}" stroke-width="3"/><rect x="13.5" y="14.5" width="25" height="39" rx="1.5" fill="none" stroke="${tileInk.blue}" stroke-width="1" opacity=".55"/>`);
  else {
    const color = code === "C" ? R : code === "F" ? G : tileInk.black;
    symbol = tileSvg(glyph(tile.face, 49, 42, color));
  }
  return `<span class="tile-face-content">${symbol}${red ? '<span class="aka-mark" aria-hidden="true"></span>' : ""}</span>`;
};

const tileLabel = (item) => {
  const tile = tileCatalog[item.code] || tileCatalog.P;
  return `${item.red ? "赤" : ""}${tile.label}`;
};

// 伺服器的牌名（3p、赤5p、東）換成畫面上的叫法
const labelFromName = (name) => {
  const red = name.startsWith("赤");
  const tile = tileCatalog[red ? name.slice(1) : name];
  return tile ? `${red ? "赤" : ""}${tile.label}` : name;
};

// 機器人回合逐步播放：輪到的座位亮起 → 摸牌 → 打牌丟進牌河；鳴牌、立直顯示提示。
// 播放中點一下牌桌可快轉到底；最後一律以伺服器回傳的狀態重繪，確保與實際牌局一致。
const PLAYBACK_DELAY = { tsumo: 240, dahai: 460, call: 760, reach: 560, dora: 320 };
const CALL_LABELS = { chi: "吃", pon: "碰", daiminkan: "槓", ankan: "槓", kakan: "槓" };
let playbackSkip = false;
let skipOwnDiscard = false;  // 自己剛打出的牌已在出牌時播過；立直後自動摸切的牌照常播放
let skipWaiter = null;
let lastDiscardSeat = null;
const pendingRiichi = new Set();

const wait = (ms) => new Promise((resolve) => {
  if (playbackSkip) { resolve(); return; }
  const timer = setTimeout(resolve, ms);
  skipWaiter = () => { clearTimeout(timer); resolve(); };
});

const setActiveSeat = (seat) => {
  document.querySelectorAll(".seat").forEach((element) => element.classList.toggle("active", !!seat && element.classList.contains(seat)));
  document.querySelectorAll(".center-score").forEach((element) => element.classList.toggle("active", !!seat && element.classList.contains(seat)));
};

const showCallout = (seat, text) => {
  if (playbackSkip) return;
  const bubble = document.createElement("span");
  bubble.className = "call-callout";
  bubble.textContent = text;
  document.querySelector(`.seat.${seat}`).appendChild(bubble);
  setTimeout(() => bubble.remove(), 1200);
};

const markLatestDiscard = (seat) => {
  document.querySelectorAll(".mini-tile.latest").forEach((tile) => tile.classList.remove("latest"));
  const tile = seat && riverLast(seat);
  if (tile) tile.classList.add("latest");
};

const removeBacks = (seat, count) => {
  const hand = document.getElementById(`${seat}-hand`);
  for (let index = 0; index < count; index += 1) (hand.querySelector(".drawn-back") || hand.lastElementChild)?.remove();
};

// 套用一個事件並回傳要停留的毫秒數；自家打牌已在出牌時播放過
const applyEvent = (event) => {
  const { seat } = event;
  if (event.type === "tsumo") {
    setActiveSeat(seat);
    const remaining = document.getElementById("remaining-tiles");
    remaining.textContent = Math.max(0, Number(remaining.textContent) - 1);
    if (wall) { wall.remaining = Number(remaining.textContent); updateWall(); }
    if (seat === "south") return 0;
    document.getElementById(`${seat}-hand`).appendChild(createBack(true));
    return PLAYBACK_DELAY.tsumo;
  }
  if (event.type === "dahai") {
    lastDiscardSeat = seat;
    if (seat === "south" && skipOwnDiscard) {
      skipOwnDiscard = false;
      return 0;
    }
    setActiveSeat(seat);
    if (seat !== "south") {
      const hand = document.getElementById(`${seat}-hand`);
      const drawn = hand.querySelector(".drawn-back");
      if (event.tsumogiri && drawn) drawn.remove();
      else {
        // 手切：從手牌中間抽出一張，摸進的牌併入手牌
        const kept = [...hand.children].filter((back) => back !== drawn);
        kept[Math.floor(Math.random() * kept.length)]?.remove();
        drawn?.classList.remove("drawn-back");
      }
    }
    const tile = createMiniTile({ ...event.tile, riichi: pendingRiichi.has(seat) });
    pendingRiichi.delete(seat);
    tile.classList.add("thrown");
    riverAppend(seat, tile);
    markLatestDiscard(seat);
    return PLAYBACK_DELAY.dahai;
  }
  if (event.type === "reach") {
    if (seat === "south") return 0;
    setActiveSeat(seat);
    pendingRiichi.add(seat);
    showCallout(seat, "立直");
    return PLAYBACK_DELAY.reach;
  }
  if (event.type === "reach_accepted") {
    const stick = document.getElementById(`${seat}-riichi`);
    stick.classList.remove("hidden");
    return 0;
  }
  if (event.type === "dora") {
    // 開槓後翻開下一張蓋著的寶牌指示牌
    const slot = document.getElementById("dora-slot");
    const tile = doraIndicator(event.tile, true);
    const back = slot.querySelector(".dora-back");
    if (back) back.replaceWith(tile);
    else slot.appendChild(tile);
    if (wall) { wall.dora.push(event.tile); updateWall(); }
    showToast(`新寶牌指示牌：${tileLabel(event.tile)}`);
    return PLAYBACK_DELAY.dora;
  }
  if (event.type in CALL_LABELS) {
    setActiveSeat(seat);
    showCallout(seat, CALL_LABELS[event.type]);
    if (event.type === "kakan") return PLAYBACK_DELAY.call;  // 加槓只改既有的碰，最後重繪時補上
    if (event.target) riverLast(event.target)?.remove();
    if (seat !== "south") removeBacks(seat, event.consumed.length);
    const group = document.createElement("span");
    group.className = "meld-group";
    meldFromEvent(event).forEach((tile) => group.appendChild(createMiniTile(tile)));
    document.getElementById(`${seat}-fuuro`).appendChild(group);
    return PLAYBACK_DELAY.call;
  }
  return 0;
};

// 開局播放用：把伺服器回傳的局面倒回配牌當下（牌河、副露清空、各家 13 張、只剩第一張寶牌），
// 自家第 14 張摸牌先不顯示，播放完再以實際狀態重繪
const openingState = (game, events) => {
  const count = (type) => events.filter((event) => event.type === type).length;
  const players = Object.fromEntries(Object.entries(game.players).map(([seat, player]) => [
    seat,
    { ...player, river: [], open_melds: [], riichi: false, hand_count: 13 }
  ]));
  return {
    ...game,
    players,
    remaining: game.remaining + count("tsumo"),
    dora: game.dora.slice(0, Math.max(1, game.dora.length - count("dora"))),
    hand: game.hand.filter((tile) => !tile.drawn).map((tile) => ({ ...tile, legal: false })),
    operations: []
  };
};

const showScoreChanges = (game) => {
  const changes = game.battle_result?.score_changes || {};
  SEAT_ORDER.forEach((seat) => {
    const change = changes[`${game.players[seat].wind}家`] || 0;
    const chip = document.createElement("span");
    chip.className = `score-delta${change > 0 ? " gain" : change < 0 ? " loss" : ""}`;
    chip.textContent = change ? `${change > 0 ? "+" : "−"}${Math.abs(change).toLocaleString("zh-TW")}` : "±0";
    document.querySelector(`.seat.${seat}`).appendChild(chip);
    setTimeout(() => chip.remove(), 4200);
  });
};

const playEvents = async (events, { ownDiscard = false } = {}) => {
  playbackSkip = false;
  skipOwnDiscard = ownDiscard;
  document.body.classList.add("playing-back");
  for (const event of events) {
    const delay = applyEvent(event);
    if (delay) await wait(delay);
  }
  document.body.classList.remove("playing-back");
  skipWaiter = null;
};

// 他家手牌的一張牌。上家／下家以 CSS 3D 立起：頂面、朝牌桌中央的牌背、朝自家的近端側面；對家不使用這些面
const createBack = (drawn = false) => {
  const tile = document.createElement("span");
  tile.className = `tile-back${drawn ? " drawn-back" : ""}`;
  tile.setAttribute("aria-hidden", "true");
  tile.innerHTML = '<i class="face top"></i><i class="face back"></i><i class="face end"></i>';
  return tile;
};

const renderBacks = (seat, count) => {
  const hand = document.getElementById(`${seat}-hand`);
  hand.replaceChildren(...Array.from({ length: count }, () => createBack()));
};

// 牌山：四面各 17 墩、每墩上下兩張，共 136 張，照實際規則排。
// 骰子點數從莊家起算決定開門的那一面，從該家右手邊數過同樣墩數後開始拿牌，之後順時針一路拿下去；
// 開門處另一側的 7 墩是王牌，第三墩上層就是寶牌指示牌，直接在牌山裡翻開。
const WALL_LENGTH = 17;
const RING = SEAT_ORDER.length * WALL_LENGTH;
const RING_SEATS = ["south", "west", "north", "east"];  // 拿牌方向：俯看順時針
let wall = null;

const diceOf = (seed) => {
  let hash = 2166136261;
  for (const letter of seed) hash = Math.imul(hash ^ letter.charCodeAt(0), 16777619) >>> 0;
  return [1 + (hash >>> 8) % 6, 1 + (hash >>> 16) % 6];
};
const PIPS = { 1: [5], 2: [1, 9], 3: [1, 5, 9], 4: [1, 3, 7, 9], 5: [1, 3, 5, 7, 9], 6: [1, 3, 4, 6, 7, 9] };
const showDice = (dice) => ["die-a", "die-b"].forEach((id, index) => {
  document.getElementById(id).innerHTML = PIPS[dice[index]]
    .map((cell) => `<i style="grid-area:${Math.ceil(cell / 3)}/${(cell - 1) % 3 + 1}"></i>`).join("");
});

// 依剩餘張數更新每一墩的高度；只改有變動的墩，播放時一張一張減少也不必整排重畫
const updateWall = () => {
  if (!wall) return;
  const opened = Math.max(1, wall.dora.length);
  const kans = opened - 1;
  const drawn = Math.max(0, 136 - 14 - wall.remaining - kans);
  wall.stacks.forEach((stack, ring) => {
    const order = (ring - wall.start + RING) % RING;   // 從開門處數起是第幾墩
    const fromEnd = RING - 1 - order;                  // 王牌側：0、1 是嶺上牌，2–6 是指示牌
    let height = 2 - Math.max(0, Math.min(2, drawn - order * 2));
    if (fromEnd < 2) height = 2 - Math.max(0, Math.min(2, kans - fromEnd * 2));
    const slot = fromEnd - 2;
    const dora = slot >= 0 && slot < opened ? wall.dora[slot] : null;
    const key = `${height}${dora ? `:${dora.code}${dora.red}` : ""}`;
    if (stack.dataset.key === key) return;
    const flip = stack.dataset.key === "2" && dora;
    stack.dataset.key = key;
    stack.dataset.height = dora ? 1 : height;
    stack.querySelector(".mini-tile")?.remove();
    if (dora) {
      const tile = createMiniTile(dora);
      if (flip) tile.classList.add("turning");
      stack.appendChild(tile);
    }
  });
  // 被隔壁一樣高的墩擋住的側面不畫，省下大半的立體面
  RING_SEATS.forEach((seat) => {
    const row = [...document.getElementById(`${seat}-wall`).children];
    const height = (index) => Number((row[index]?.dataset.key || "0")[0]);
    row.forEach((stack, index) => {
      const beside = seat === "west" ? index + 1 : seat === "east" ? index - 1 : index < 9 ? index + 1 : index - 1;
      stack.classList.toggle("covered", height(beside) >= height(index));
    });
  });
};

const renderWall = (game) => {
  const dealer = Math.max(0, SEAT_ORDER.findIndex((seat) => game.players[seat].dealer));
  const seed = [game.round, game.honba, game.dora[0]?.code, game.learning?.question_id || ""].join("|");
  if (!wall || wall.seed !== seed) {
    const dice = diceOf(seed);
    const count = dice[0] + dice[1];
    const owner = SEAT_ORDER[(dealer + count - 1) % 4];
    const stacks = [];
    RING_SEATS.forEach((seat) => {
      const row = Array.from({ length: WALL_LENGTH }, (_, index) => {
        const stack = document.createElement("span");
        stack.className = "stack";
        stack.innerHTML = '<i class="top"></i><i class="side-a"></i><i class="side-b"></i>';
        stack.style.setProperty("--jy", `${(jitter(`${seed}${seat}${index}`) * .05).toFixed(3)}`);
        return stack;
      });
      document.getElementById(`${seat}-wall`).replaceChildren(...row);
      stacks.push(...row.slice().reverse());
    });
    wall = { seed, stacks, start: RING_SEATS.indexOf(owner) * WALL_LENGTH + count, dora: [], remaining: 0 };
    showDice(dice);
  }
  wall.remaining = game.remaining;
  wall.dora = (game.dora || []).slice();
  updateWall();
};

// 同一張牌每次重畫都歪在同一個角度：由固定字串算出 -1 到 1 的偏差，不用亂數
const jitter = (seed) => {
  let hash = 5381;
  for (const letter of seed) hash = (Math.imul(hash, 33) ^ letter.charCodeAt(0)) >>> 0;
  return (Math.imul(hash, 2654435761) >>> 0) / 2147483648 - 1;
};

const createMiniTile = (item, entering = false) => {
  const tile = document.createElement("span");
  tile.className = `mini-tile${entering ? " entering" : ""}${item.riichi ? " riichi-tile" : ""}${item.red ? " aka-tile" : ""}`;
  if (item.sideways) tile.classList.add("riichi-tile");
  if (item.added) tile.classList.add("added-tile");
  if (item.down) tile.classList.add("down-tile");
  tile.innerHTML = item.down ? '<span class="tile-face-content"></span>' : faceMarkup(item.code, item.red);
  if (!item.down) tile.title = tileLabel(item);
  return tile;
};

// 叫來的牌橫放，位置代表從哪一家叫來：上家在左、對家在中、下家在右；暗槓兩端蓋著
const meldFromEvent = (event) => {
  const tiles = event.consumed.map((tile) => ({ code: tile.code, red: tile.red }));
  if (event.type === "ankan") {
    tiles[0].down = true;
    tiles[tiles.length - 1].down = true;
    return tiles;
  }
  const from = (SEAT_ORDER.indexOf(event.target) - SEAT_ORDER.indexOf(event.seat) + 4) % 4;
  const place = from === 3 ? 0 : from === 2 ? 1 : tiles.length;
  tiles.splice(place, 0, { code: event.tile.code, red: event.tile.red, sideways: true });
  return tiles;
};

// 牌河固定三列：前兩列各 6 張，第三列之後全部排在第三列（依規則往外延伸，不另起第四列）
const riverTiles = (seat) => [...document.getElementById(`${seat}-river`).querySelectorAll(".river-row > *")];
const riverAppend = (seat, element) => {
  const river = document.getElementById(`${seat}-river`);
  while (river.children.length < 3) {
    const row = document.createElement("div");
    row.className = "river-row";
    river.appendChild(row);
  }
  const count = riverTiles(seat).length;
  // 手放的牌不會完全對齊：每張有固定的小角度與小位移
  element.style.setProperty("--tilt", `${(jitter(`${seat}${count}a`) * 2.2).toFixed(2)}deg`);
  element.style.setProperty("--slip", (jitter(`${seat}${count}b`) * .045).toFixed(3));
  river.children[Math.min(2, Math.floor(count / 6))].appendChild(element);
};
const riverLast = (seat) => riverTiles(seat).pop();

// 王牌中的寶牌指示牌共 5 個位置：開局翻開第一張，每次開槓再翻開一張
const DORA_SLOTS = 5;
const doraIndicator = (dora, flip = false) => {
  const tile = document.createElement("span");
  tile.className = `dora-tile${dora.red ? " aka-tile" : ""}${flip ? " flip" : ""}`;
  tile.innerHTML = faceMarkup(dora.code, dora.red);
  tile.title = tileLabel(dora);
  return tile;
};
const doraBack = () => {
  const back = document.createElement("span");
  back.className = "dora-tile dora-back";
  back.setAttribute("aria-hidden", "true");
  return back;
};

const renderMelds = (seat, melds) => {
  const container = document.getElementById(`${seat}-fuuro`);
  container.replaceChildren();
  const label = document.createElement("span");
  label.textContent = `副露：${melds.length ? "" : "無"}`;
  container.appendChild(label);
  melds.forEach((meld) => {
    const group = document.createElement("span");
    group.className = "meld-group";
    meld.forEach((tile) => group.appendChild(createMiniTile(tile)));
    container.appendChild(group);
  });
};

const toast = document.getElementById("toast");
let toastTimer;
const showToast = (message) => {
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 1300);
};

const loadingMask = document.getElementById("loading-mask");
const loadingMessage = document.getElementById("loading-message");
const setLoading = (loading, message = "牌局準備中") => {
  loadingMessage.textContent = message;
  loadingMask.classList.toggle("visible", loading);
  loadingMask.setAttribute("aria-hidden", String(!loading));
};

let sessionId = null;
let account = null;
let authMode = "login";
let learnerId = null;
try {
  learnerId = window.localStorage.getItem("riichiTutorLearner") || window.localStorage.getItem("riichiTutorSession");
  if (!learnerId) {
    const bytes = new Uint8Array(24);
    window.crypto.getRandomValues(bytes);
    learnerId = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  }
  window.localStorage.setItem("riichiTutorLearner", learnerId);
} catch (error) {
  learnerId = `local_${Date.now()}_${Math.random().toString(36).slice(2)}`;
}
let currentGame = null;
let currentMode = "battle";
let selectedTile = null;
let riichiMode = false;      // 按下「立直」後：只能打宣告牌，打出即立直
let busy = false;
const previewMode = location.protocol === "file:";
let liveGame = null;
let replayActive = false;
let replayRound = 2;
let replayTurn = 8;
let guideStep = 0;
let guideSkipped = false;
let prayerEnabled = true;
let differenceEnabled = true;
let reviewWasVisible = false;
let resultWasVisible = false;
let lastPracticeResult = null;

const previewGame = (mode, dealerOverride = null) => {
  const dealerId = dealerOverride === null ? Math.floor(Math.random() * 4) : dealerOverride;
  const winds = ["東", "南", "西", "北"];
  const sampleTile = (code) => ({ code, red: false, riichi: false });
  const player = (id) => ({
    wind: winds[(id - dealerId + 4) % 4],
    dealer: id === dealerId,
    score: gameState.preview.initialScore,
    riichi: gameState.preview.riichiSeats.includes(SEAT_ORDER[id]),
    hand_count: gameState.preview.handCount,
    river: gameState.preview.rivers[SEAT_ORDER[id]].map(sampleTile),
    open_melds: (gameState.preview.melds[SEAT_ORDER[id]] || [])
      .map((meld) => meld.map(sampleTile))
  });
  return {
    session_id: "local-preview",
    mode,
    round: gameState.replay.rounds[dealerId].name,
    honba: 0,
    riichi_sticks: 0,
    remaining: gameState.preview.initialRemaining,
    dora: [sampleTile(gameState.replay.rounds[dealerId].dora[0])],
    players: Object.fromEntries(SEAT_ORDER.map((seat, id) => [seat, player(id)])),
    hand: gameState.preview.hands[0]
      .map((code, index, hand) => ({ code, red: code === gameState.preview.redTile, action: index, legal: true, drawn: index === hand.length - 1 })),
    shanten: gameState.preview.shanten,
    selected: null,
    match_over: false,
    decision_count: 0,
    profile: { attempts: 0, accuracy: null, average_q_gap: null, mistakes: {} }
  };
};

const replayGame = () => {
  const snapshot = previewGame(currentMode, replayRound);
  const round = gameState.replay.rounds[replayRound];
  const sampleTile = (code) => ({ code, red: false, riichi: false });
  snapshot.round = round.name;
  snapshot.remaining = Math.max(0, gameState.preview.initialRemaining - (replayTurn - 1) * 4);
  snapshot.dora = [sampleTile(round.dora[replayTurn >= 8 ? 1 : 0])];
  snapshot.decision_count = replayTurn - 1;
  SEAT_ORDER.forEach((seat, index) => {
    snapshot.players[seat].river = gameState.preview.rivers[seat].slice(0, replayTurn).map(sampleTile);
    snapshot.players[seat].score = round.scores[index];
  });
  snapshot.hand = gameState.preview.hands[(replayTurn - 1) % gameState.preview.hands.length]
    .map((code, index, hand) => ({ code, red: code === gameState.preview.redTile, action: index, legal: false, drawn: index === hand.length - 1 }));
  return snapshot;
};

const postJson = async (path, body) => {
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok || !result.ok) throw new Error(result.error || "伺服器無法處理請求");
  return result;
};

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

// 彈簧動畫（Apple 的 damping／response 參數）：每個通道從目前值與速度出發，
// 可隨時 stop() 中斷；X、Y 分開計算，避免兩軸速度不同時互相拖累
const animateSprings = (channels, { response = .35, damping = 1 } = {}, onUpdate) => {
  const stiffness = (2 * Math.PI / response) ** 2;
  const friction = 4 * Math.PI * damping / response;
  const state = Object.entries(channels).map(([key, channel]) => ({
    key,
    value: channel.from,
    speed: channel.velocity || 0,
    to: channel.to,
    precision: channel.precision ?? .5
  }));
  const values = () => Object.fromEntries(state.map((item) => [item.key, item.value]));
  let frame = 0;
  let last = performance.now();
  let finish;
  const finished = new Promise((resolve) => { finish = resolve; });
  const settle = () => {
    state.forEach((item) => { item.value = item.to; item.speed = 0; });
    onUpdate(values());
    finish(true);
  };
  const step = (now) => {
    const elapsed = Math.min(.064, (now - last) / 1000);
    last = now;
    let resting = true;
    state.forEach((item) => {
      for (let remaining = elapsed; remaining > 0; remaining -= 1 / 240) {
        const h = Math.min(remaining, 1 / 240);
        item.speed += (-stiffness * (item.value - item.to) - friction * item.speed) * h;
        item.value += item.speed * h;
      }
      if (Math.abs(item.value - item.to) > item.precision || Math.abs(item.speed) > item.precision * 10) resting = false;
    });
    if (resting) settle();
    else {
      onUpdate(values());
      frame = requestAnimationFrame(step);
    }
  };
  if (reduceMotion.matches) settle();
  else frame = requestAnimationFrame(step);
  return {
    finished,
    stop() {
      cancelAnimationFrame(frame);
      finish(false);
    }
  };
};

// 自家牌河的下一個空位：放進格線本身，3D 透視下的落點位置自然正確
const createRiverSlot = (riichi = false) => {
  const slot = document.createElement("span");
  slot.className = `river-slot${riichi ? " riichi" : ""}`;
  slot.setAttribute("aria-hidden", "true");
  riverAppend("south", slot);
  return slot;
};

// 從牌目前在畫面上的位置與速度飛進牌河，與拖曳之間沒有接縫
const animateDiscard = (button, drop = null, riichi = false) => new Promise((resolve) => {
  const source = button.getBoundingClientRect();
  const code = button.dataset.code;
  const red = button.dataset.red === "true";
  const slot = drop?.slot || createRiverSlot(riichi);
  const target = slot.getBoundingClientRect();
  const clone = button.cloneNode(true);
  clone.className = "hand-tile flight-tile";
  clone.removeAttribute("style");
  clone.style.left = `${source.left}px`;
  clone.style.top = `${source.top}px`;
  clone.style.width = `${source.width}px`;
  clone.style.height = `${source.height}px`;
  document.body.appendChild(clone);
  button.style.visibility = "hidden";

  // 以中心對齊；立直宣告牌在飛行中轉成橫放，牌寬對應落點的高
  const dx = target.left + target.width / 2 - (source.left + source.width / 2);
  const dy = target.top + target.height / 2 - (source.top + source.height / 2);
  const velocity = drop?.velocity || { x: 0, y: 0 };
  animateSprings({
    x: { from: 0, to: dx, velocity: velocity.x, precision: 1 },
    y: { from: 0, to: dy, velocity: velocity.y, precision: 1 },
    scale: { from: 1, to: (riichi ? target.height : target.width) / source.width, precision: .003 },
    rotate: { from: 0, to: riichi ? -90 : 0, precision: .5 }
  }, { response: .26, damping: 1 }, ({ x, y, scale, rotate }) => {
    const progress = dy ? Math.min(1, Math.max(0, y / dy)) : 1;
    clone.style.transform = `translate(${x}px, ${y}px) rotate(${rotate}deg) scale(${scale})`;
    clone.style.opacity = String(1 - progress * .6);
  }).finished.then(() => {
    slot.replaceWith(createMiniTile({ code, red, riichi }, true));
    clone.remove();
    button.remove();
    selectedTile = null;
    resolve();
  });
});

// 拖曳出牌：按下即選取並抬起，移動超過門檻後 1:1 跟手（保留抓取位置），
// 放開時以「目前位置 + 甩動動量」判斷打出或彈回
const DRAG_THRESHOLD = 8;
let drag = null;

const projectMomentum = (velocity, rate = .99) => (velocity / 1000) * rate / (1 - rate);
const rubberband = (overshoot, dimension, constant = .55) =>
  (overshoot * dimension * constant) / (dimension + constant * Math.abs(overshoot));

const setTileOffset = (button, x, y) => {
  button._offset = { x, y };
  button.style.transform = `translate(${x}px, ${y}px)`;
};

const presentationOffset = (button) => {
  const matrix = new DOMMatrixReadOnly(getComputedStyle(button).transform);
  return { x: matrix.m41, y: matrix.m42 };
};

// 牌放下後該停的位置（例如選中時的抬起高度），直接讀 CSS，不在腳本裡重複數值
const restOffset = (button) => {
  const inline = button.style.transform;
  button.style.transform = "";
  const rest = presentationOffset(button);
  button.style.transform = inline;
  return rest;
};

const settleTile = (button, velocity = { x: 0, y: 0 }) => {
  const from = button._offset || presentationOffset(button);
  const rest = restOffset(button);
  // 帶著甩動速度彈回時才允許些微回彈
  const flicked = Math.hypot(velocity.x, velocity.y) > 300;
  const spring = animateSprings({
    x: { from: from.x, to: rest.x, velocity: velocity.x },
    y: { from: from.y, to: rest.y, velocity: velocity.y }
  }, { response: .35, damping: flicked ? .8 : 1 }, ({ x, y }) => setTileOffset(button, x, y));
  button._spring = spring;
  spring.finished.then((done) => {
    if (!done) return;
    button._spring = null;
    button._offset = null;
    button.classList.remove("driven");
    button.style.transform = "";
  });
};

const releaseVelocity = (history, now) => {
  const latest = history[history.length - 1];
  if (now - latest.t > 80) return { x: 0, y: 0 };
  const earliest = history.find((point) => latest.t - point.t <= 100) || latest;
  const elapsed = (latest.t - earliest.t) / 1000;
  if (!elapsed) return { x: 0, y: 0 };
  return { x: (latest.x - earliest.x) / elapsed, y: (latest.y - earliest.y) / elapsed };
};

const startTileDrag = (event, button) => {
  if (event.button !== 0 || busy || button.disabled) return;
  let from;
  if (button._spring) {
    // 彈回途中再次抓住：從畫面上當下的位置接手，不跳回原位
    button._spring.stop();
    button._spring = null;
    from = button._offset;
  } else {
    from = presentationOffset(button);
  }
  selectTile(button, "拖到牌桌即可打出");
  try { button.setPointerCapture(event.pointerId); } catch (error) { /* 合成事件沒有可擷取的指標 */ }
  drag = {
    button,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    from,
    // 側邊欄開啟時牌桌被縮放，螢幕位移需換算回牌本身的座標
    ratio: button.offsetWidth / button.getBoundingClientRect().width || 1,
    rackTop: document.getElementById("player-hand").getBoundingClientRect().top,
    history: [{ x: event.clientX, y: event.clientY, t: event.timeStamp }],
    active: false,
    slot: null
  };
};

const overTable = (button, rackTop, extra = 0) => {
  const rect = button.getBoundingClientRect();
  return rect.top + rect.height / 2 + extra < rackTop;
};

const moveTileDrag = (event) => {
  if (!drag || event.pointerId !== drag.pointerId) return;
  const dx = event.clientX - drag.startX;
  const dy = event.clientY - drag.startY;
  drag.history.push({ x: event.clientX, y: event.clientY, t: event.timeStamp });
  if (drag.history.length > 8) drag.history.shift();
  if (!drag.active) {
    if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
    drag.active = true;
    drag.button.classList.add("driven", "held");
    drag.slot = createRiverSlot(riichiMode);
  }
  const x = drag.from.x + dx * drag.ratio;
  let y = drag.from.y + dy * drag.ratio;
  // 往下拖進牌架時逐漸變緊，而不是硬停住
  if (y > 0) y = rubberband(y, drag.button.offsetHeight);
  setTileOffset(drag.button, x, y);
  drag.slot.classList.toggle("ready", overTable(drag.button, drag.rackTop));
};

const endTileDrag = (event) => {
  if (!drag || event.pointerId !== drag.pointerId) return;
  const current = drag;
  drag = null;
  const { button } = current;
  if (!current.active) {
    // 只是點一下：保持選取；若是中途抓住彈回中的牌，讓它回到定位
    if (button.classList.contains("driven")) settleTile(button);
    return;
  }
  button.classList.remove("held");
  const velocity = releaseVelocity(current.history, event.timeStamp);
  const commit = event.type === "pointerup" && !busy && button.isConnected
    && overTable(button, current.rackTop, projectMomentum(velocity.y));
  if (commit) {
    current.slot.classList.add("ready");
    confirmDiscard(button, { slot: current.slot, velocity });
    return;
  }
  current.slot.remove();
  settleTile(button, { x: velocity.x * current.ratio, y: velocity.y * current.ratio });
};

const renderPlayerHand = (tiles, replay = false) => {
  const hand = document.getElementById("player-hand");
  hand.replaceChildren();
  selectedTile = null;
  drag = null;
  tiles.forEach((item, index) => {
    const data = tileCatalog[item.code] || tileCatalog.P;
    const button = document.createElement("button");
    button.type = "button";
    button.className = `hand-tile${item.drawn ? " drawn" : ""}`;
    if (item.red) button.classList.add("aka-tile");
    button.dataset.code = item.code;
    button.dataset.red = String(item.red);
    button.dataset.action = String(item.action);
    button.dataset.index = String(index);
    button.dataset.label = tileLabel(item);
    const locked = riichiMode && !(currentGame?.riichi_discards || []).includes(item.action);
    button.disabled = replay || !item.legal || locked;
    button.classList.toggle("riichi-locked", locked);
    button.setAttribute("aria-label", `選擇 ${tileLabel(item)}${item.drawn ? "，摸牌" : ""}`);
    button.innerHTML = faceMarkup(item.code, item.red);
    button.addEventListener("pointerdown", (event) => startTileDrag(event, button));
    button.addEventListener("pointermove", moveTileDrag);
    button.addEventListener("pointerup", endTileDrag);
    button.addEventListener("pointercancel", endTileDrag);
    // 滑鼠與觸控只能拖曳出牌；鍵盤（Enter／空白鍵，detail 為 0）保留選取後再按一次確認
    button.addEventListener("click", (event) => {
      if (event.detail === 0) selectOrDiscard(button);
    });
    hand.appendChild(button);
  });
};

const renderOperations = (game, replay = false) => {
  const bar = document.getElementById("action-bar");
  bar.replaceChildren();
  if (replay || game.match_over || game.selected !== null || game.mode !== "battle") return;
  const operations = game.operations || [];
  if ((game.riichi_discards || []).length) {
    // 先按立直再打牌：可打的牌由伺服器依門前、聽牌、點數與牌山判定
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = `riichi-toggle${riichiMode ? " on" : ""}`;
    toggle.setAttribute("aria-pressed", String(riichiMode));
    const name = document.createElement("span");
    name.textContent = riichiMode ? "取消立直" : "立直";
    const detail = document.createElement("small");
    detail.textContent = riichiMode ? "選擇要打出的宣告牌" : `可宣告的打牌 ${game.riichi_discards.length} 種`;
    toggle.append(name, detail);
    toggle.addEventListener("click", () => {
      riichiMode = !riichiMode;
      renderPlayerHand(game.hand);
      renderOperations(game);
      if (riichiMode) showToast("選一張亮著的牌打出，打出即宣告立直");
    });
    bar.appendChild(toggle);
  }
  const addButton = (operation, click, title = operation.label) => {
    const button = document.createElement("button");
    button.type = "button";
    const name = document.createElement("span");
    name.textContent = title;
    const detail = document.createElement("small");
    detail.textContent = operation.description || "對局結束後統一複盤";
    button.append(name, detail);
    button.title = operation.description || "對局結束後統一複盤";
    button.setAttribute("aria-label", `${title}。${operation.description || ""}`);
    button.addEventListener("click", click);
    bar.appendChild(button);
  };
  const showChoices = (kind, choices) => {
    bar.replaceChildren();
    const heading = document.createElement("span");
    heading.className = "action-choice-title";
    heading.textContent = `選擇${kind}的組合`;
    bar.appendChild(heading);
    choices.forEach((operation) => {
      const needed = operation.needed?.join("、") || operation.label;
      addButton(operation, () => submitOperation(operation), `${kind} ${operation.target}：${needed}`);
    });
    const back = document.createElement("button");
    back.type = "button";
    back.textContent = "返回";
    back.addEventListener("click", () => renderOperations(game, replay));
    bar.appendChild(back);
  };
  const shown = new Set();
  operations.forEach((operation) => {
    const kind = operation.action >= 37 && operation.action <= 42 ? "吃"
      : operation.action === 43 || operation.action === 44 ? "碰" : null;
    if (!kind) {
      addButton(operation, () => submitOperation(operation));
      return;
    }
    if (shown.has(kind)) return;
    shown.add(kind);
    const choices = operations.filter((item) => kind === "吃"
      ? item.action >= 37 && item.action <= 42
      : item.action === 43 || item.action === 44);
    addButton(operation, () => choices.length === 1
      ? submitOperation(choices[0])
      : showChoices(kind, choices), choices.length > 1 ? `${kind} ${operation.target} · 選擇組合` : operation.label);
  });
};

const addLearningEntries = (container, entries) => {
  container.replaceChildren();
  if (!entries.length) {
    const empty = document.createElement("span");
    empty.className = "learning-caption";
    empty.textContent = "尚無決策紀錄，完成一題後會出現在這裡。";
    container.appendChild(empty);
    return;
  }
  entries.slice(0, 3).forEach((entry) => {
    const row = document.createElement("div");
    row.className = "learning-entry";
    const kind = entry.kind === "operation" ? entry.label : `打 ${entry.chosen_tile}`;
    const gap = entry.q_gap === undefined || entry.q_gap === null ? "" : ` · Q 差 ${Number(entry.q_gap).toFixed(2)}`;
    const when = entry.created_at ? `${new Date(entry.created_at).toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })} · ` : "";
    const mode = entry.mode ? `${entry.mode === "battle" ? "對戰" : "何切"} · ` : "";
    row.textContent = `${when}${mode}${entry.stage || entry.round || "對局"} · ${kind}${gap}${entry.category ? ` · ${entry.category}` : ""}`;
    container.appendChild(row);
  });
};

const renderLearningProfile = (profile) => {
  document.getElementById("style-value").textContent = profile.style || "牌風觀察中";
  document.getElementById("style-note").textContent = profile.style_note || "完成練習後逐步更新。";
  document.getElementById("stage-weakness-value").textContent = profile.weakest_stage || "觀察中";
  document.getElementById("weakness-count-value").textContent = `${profile.mistakes?.["牌效問題"] || 0}／${profile.mistakes?.["防守失誤"] || 0} 次`;
  document.getElementById("threat-count-value").textContent = `${profile.threat_decisions || 0} 次`;
  document.getElementById("call-choice-value").textContent = `${profile.call_opportunities || 0}／${profile.calls_taken || 0} 次`;
  document.getElementById("call-style-value").textContent = `${profile.call_count || 0}／${profile.riichi_count || 0} 次`;
  document.getElementById("stage-breakdown").textContent = ["序盤", "中盤", "後盤"].map((stage) => {
    const stats = profile.stage_stats?.[stage];
    return `${stage} ${stats?.attempts ? `${stats.attempts} 題 · 平均差 ${stats.average_q_gap.toFixed(2)}` : "未練習"}`;
  }).join("　／　");
  addLearningEntries(document.getElementById("practice-learning-history"), profile.recent_decisions || []);
};

const updateStats = (game) => {
  const profile = game.profile;
  document.getElementById("accuracy-value").textContent = profile.accuracy === null ? "尚未作答" : `${profile.accuracy.toFixed(1)}%`;
  document.getElementById("q-gap-value").textContent = profile.average_q_gap === null ? "尚未作答" : profile.average_q_gap.toFixed(3);
  document.getElementById("weakness-value").textContent = profile.weakest_focus || "綜合判斷";
  document.getElementById("game-status-value").textContent = game.match_over ? "已結束" : game.mode === "battle" ? `第 ${game.decision_count + 1} 巡` : "練習中";
  renderLearningProfile(profile);
};

const setAccount = (value) => {
  account = value;
  document.getElementById("account-status").textContent = value ? value.username : "";
  document.getElementById("auth-open").hidden = !!value;
  document.getElementById("auth-logout").hidden = !value;
};

const loadAccount = async () => {
  if (previewMode) return;
  try {
    const response = await fetch("/api/auth/me", { credentials: "same-origin" });
    const result = await response.json();
    setAccount(result.account || null);
  } catch (error) {
    setAccount(null);
  }
};

const setAuthMode = (mode) => {
  authMode = mode;
  document.getElementById("auth-title").textContent = mode === "register" ? "建立學習帳號" : "登入學習帳號";
  document.getElementById("auth-submit").textContent = mode === "register" ? "建立帳號" : "登入";
  document.getElementById("auth-password").autocomplete = mode === "register" ? "new-password" : "current-password";
  document.getElementById("auth-password").minLength = mode === "register" ? 12 : 1;
  document.getElementById("auth-claim").checked = mode === "register";
  document.getElementById("auth-error").textContent = "";
  document.querySelectorAll("[data-auth-mode]").forEach((button) => button.classList.toggle("active", button.dataset.authMode === mode));
};

const closeAuth = () => {
  document.getElementById("auth-modal").hidden = true;
  document.getElementById("auth-form").reset();
  document.getElementById("auth-error").textContent = "";
};

const renderState = (game, replay = false) => {
  const previousDoraCount = !replay && currentGame ? currentGame.dora.length : 0;
  if (!replay) {
    currentGame = game;
    liveGame = game;
    sessionId = game.session_id;
    if (game.learner_id) {
      learnerId = game.learner_id;
      try { window.localStorage.setItem("riichiTutorLearner", learnerId); } catch (error) { /* 私密模式仍可遊玩 */ }
    }
    currentMode = game.mode;
    document.body.classList.toggle("practice-view", game.mode === "practice");
    document.body.classList.toggle("battle-view", game.mode === "battle");
    document.body.classList.toggle("match-finished", !!game.match_over);
  }
  document.getElementById("center-round").textContent = game.round;
  document.getElementById("center-counter").textContent = `本場 ${game.honba} · 供託 ${game.riichi_sticks}`;
  document.getElementById("remaining-tiles").textContent = game.remaining;
  const doraSlot = document.getElementById("dora-slot");
  // 只有畫面上還蓋著、這次才翻開的指示牌播放翻牌（播放中已翻過的不重播）
  const shownBefore = doraSlot.querySelectorAll(".dora-tile:not(.dora-back)").length;
  doraSlot.replaceChildren();
  (game.dora || []).forEach((dora, index) => {
    doraSlot.appendChild(doraIndicator(dora, !replay && previousDoraCount > 0 && index >= Math.max(shownBefore, previousDoraCount)));
  });
  for (let index = (game.dora || []).length; index < DORA_SLOTS; index += 1) doraSlot.appendChild(doraBack());
  doraSlot.setAttribute("aria-label", `寶牌指示牌：${game.dora.map(tileLabel).join("、") || "未揭示"}`);
  document.getElementById("wall-details").textContent = `牌山：剩餘 ${game.remaining} 張 · 寶牌指示牌 ${game.dora.map(tileLabel).join("、") || "未揭示"}`;
  renderWall(game);

  ["south", "west", "north", "east"].forEach((seat) => {
    const player = game.players[seat];
    const seatBlock = document.querySelector(`.seat.${seat}`);
    seatBlock.classList.toggle("dealer", player.dealer);
    seatBlock.querySelector(".seat-name").textContent = `${player.wind}家${seat === "south" ? " · 你" : ""}`;
    seatBlock.setAttribute("aria-label", `${player.wind}家${seat === "south" ? "，你目前決策" : ""}${player.dealer ? "，莊家" : ""}`);
    document.getElementById(`${seat}-score`).textContent = `${player.score.toLocaleString("zh-TW")} 點`;
    const centerScore = document.getElementById(`center-score-${seat}`);
    centerScore.querySelector("span").textContent = player.wind;
    centerScore.querySelector("strong").textContent = player.score.toLocaleString("zh-TW");
    centerScore.classList.toggle("dealer", player.dealer);
    const riichi = document.getElementById(`${seat}-riichi`);
    riichi.classList.toggle("hidden", !player.riichi);
    const river = document.getElementById(`${seat}-river`);
    const riverZone = document.querySelector(`.${seat}-river`);
    riverZone.querySelector(".river-label").textContent = `${player.wind}家牌河`;
    riverZone.setAttribute("aria-label", `${player.wind}家牌河`);
    river.replaceChildren();
    player.river.forEach((tile) => riverAppend(seat, createMiniTile(tile)));
    renderMelds(seat, player.open_melds);
    if (seat !== "south") {
      renderBacks(seat, player.hand_count);
      document.getElementById(`${seat}-hand`).setAttribute("aria-label", `${player.wind}家手牌背面`);
    }
  });

  if (!replay) riichiMode = false;
  renderPlayerHand(game.hand, replay);
  renderOperations(game, replay);
  if (!replay) {
    const learning = game.learning || {};
    const check = !!learning.check_question;
    const answered = game.mode === "practice" && game.selected !== null && game.selected !== undefined;
    document.body.classList.toggle("answered", answered);
    document.body.classList.toggle("check-question", check);
    document.getElementById("check-pill").hidden = !check;
    document.getElementById("practice-stage").textContent = learning.stage || "序盤";
    document.getElementById("practice-focus").textContent = check ? "這題自己打：沒有提示，也不公布答案" : `本題焦點：${learning.focus || "綜合判斷"}`;
    document.getElementById("practice-training-reason").textContent = check ? "每五題有一題，用來看沒有解說時打得怎麼樣。" : learning.training_reason || "觀察局況後選牌。";
    document.getElementById("practice-situation").textContent = `第 ${learning.turn_number || 1} 巡 · 四家已打出 ${learning.visible_discards ?? 0} 張牌 · 他家立直 ${learning.riichi_opponents ?? 0} 人 · 牌山剩餘 ${game.remaining} 張`;
    document.getElementById("difference-note").hidden = true;
    updateStats(game);
    setModeSelection(game.mode);
  }
  updateReplayControls(game, replay);
  renderGuide(game, replay);
  if (replay) renderDifferenceMarks();
  if (!replay) {
    // 新的一局開始時，清掉上一局殘留的點數增減
    if (!game.match_over) document.querySelectorAll(".score-delta").forEach((chip) => chip.remove());
    setActiveSeat(game.match_over ? null : "south");
    markLatestDiscard(lastDiscardSeat);
  }
};

const updateReplayControls = (game, replay) => {
  document.body.classList.toggle("replay-view", replay);
  document.getElementById("replay-round").textContent = game.round;
  document.getElementById("replay-turn").textContent = `${replay ? replayTurn : Math.max(1, game.players.south.river.length + 1)} 巡`;
  document.getElementById("replay-return").textContent = replay ? "返回對局" : "示例復盤";
};

const renderGuide = (game, replay = false) => {
  if (!game) return;
  const card = document.getElementById("step-guide");
  card.hidden = !prayerEnabled || guideSkipped || (!replay && !!game.learning?.check_question);
  if (card.hidden) return;
  const paused = game.mode === "battle" && !replay && !game.match_over;
  card.classList.toggle("paused", paused);
  if (paused) {
    document.getElementById("step-count").textContent = "終局揭曉";
    document.getElementById("step-title").textContent = "對戰中暫不提示";
    document.getElementById("step-description").textContent = "機器人對戰期間不透露逐巡分析。終局統一複盤；切換練習模式可使用五步指導。";
    document.querySelectorAll("#step-progress span").forEach((bar) => bar.classList.remove("filled"));
    return;
  }

  const own = game.players.south;
  const scores = Object.values(game.players).map((player) => player.score);
  const rank = 1 + scores.filter((score) => score > own.score).length;
  const suitCount = { m: 0, p: 0, s: 0 };
  game.hand.forEach((tile) => { if (tile.code[1] in suitCount) suitCount[tile.code[1]] += 1; });
  const suitNames = { m: "萬子", p: "筒子", s: "索子" };
  const mainSuits = Object.keys(suitCount).sort((a, b) => suitCount[b] - suitCount[a]).slice(0, 2).map((suit) => suitNames[suit]).join("與");
  const riichiPlayer = ["west", "north", "east"].map((seat) => game.players[seat]).find((player) => player.riichi);
  const safety = riichiPlayer
    ? `${riichiPlayer.wind}家已立直；其牌河中的 ${riichiPlayer.river.slice(-4).map(tileLabel).join("、") || "尚無可見捨牌"} 是已見現物。`
    : "目前無他家立直；仍要觀察四家牌河與副露。";
  const steps = [
    ["觀察局況", `${game.round}，你是${own.wind}家，${own.score.toLocaleString("zh-TW")} 點，目前第 ${rank} 位。先看與前後名次的點差。`],
    ["評估手牌", `向聽數：${game.shanten ?? "待計算"}。主要花色為${mainSuits}；先確認有效進張。`],
    ["觀察牌河與立直", safety],
    ["危險度判斷", replay
      ? `此復盤示例設定的通過率約 ${gameState.replay.passRate}%；真實對局仍須核對現物、筋與巡目。`
      : "檢查現物、筋與他家副露。尚無即時通過率模型，請勿把示例百分比當作本局機率。"],
    ["做出決策", "你應該打出哪一張？把要打的牌拖到牌桌上；作答前不揭露模型答案。"]
  ];
  document.getElementById("step-count").textContent = `步驟 ${guideStep + 1} / 5`;
  document.getElementById("step-title").textContent = steps[guideStep][0];
  document.getElementById("step-description").textContent = steps[guideStep][1];
  document.querySelectorAll("#step-progress span").forEach((bar, index) => bar.classList.toggle("filled", index <= guideStep));
  document.getElementById("step-prev").disabled = guideStep === 0;
  document.getElementById("step-next").disabled = guideStep === 4;
};

const renderDifferenceMarks = () => {
  document.querySelectorAll(".review-mark").forEach((tile) => tile.classList.remove("review-mark", "chosen", "best"));
  const note = document.getElementById("difference-note");
  note.hidden = true;
  if (!replayActive || !differenceEnabled) return;
  const point = gameState.replay.mistakes.find((item) => item.round === replayRound && item.turn === replayTurn);
  if (!point) return;
  note.textContent = `你打：${tileLabel({ code: point.chosen, red: false })}（Q ${point.chosenQ.toFixed(2)}）／建議：${tileLabel({ code: point.best, red: false })}（Q ${point.bestQ.toFixed(2)}）`;
  note.hidden = false;
  const river = document.querySelectorAll("#south-river .mini-tile");
  if (river.length) river[river.length - 1].classList.add("review-mark", "chosen");
  const best = document.querySelector('#player-hand .hand-tile[data-code="5p"]');
  if (best) best.classList.add("review-mark", "best");
};

const enterReplay = () => {
  if (!replayActive) {
    guideStep = 0;
    guideSkipped = false;
    reviewWasVisible = document.getElementById("review-card").classList.contains("visible");
    resultWasVisible = !document.getElementById("result-card").hidden;
  }
  replayActive = true;
  document.getElementById("result-card").hidden = true;
  renderState(replayGame(), true);
  hideReview();
};

const returnToLive = () => {
  if (!liveGame) return;
  replayActive = false;
  renderState(liveGame);
  document.getElementById("review-card").classList.toggle("visible", reviewWasVisible);
  if (resultWasVisible && lastPracticeResult) showPracticeResult(lastPracticeResult);
  else document.getElementById("result-card").hidden = true;
};

// 打出前的把握程度與理由
let confidence = null;
const setConfidence = (value) => {
  confidence = value;
  document.querySelectorAll("#confidence button").forEach((button) => {
    button.setAttribute("aria-pressed", String(Number(button.dataset.value) === value));
  });
};
const resetThought = () => {
  setConfidence(null);
  document.getElementById("reason").value = "";
};
const readThought = () => ({ confidence, reason: document.getElementById("reason").value.trim() });

// 解說在伺服器背景寫好、核對過才送來；等待時可以先看結果，也可以直接下一題
const loadExplanation = async (questionId) => {
  const session = sessionId;
  const stillHere = () => sessionId === session && currentGame?.learning?.question_id === questionId;
  try {
    const result = await postJson("/api/game/analysis", { session_id: session, question_id: questionId });
    if (stillHere()) showExplanation(result);
  } catch (error) {
    if (!stillHere()) return;
    document.getElementById("review-waiting").hidden = true;
    document.getElementById("review-content").innerHTML = "<p>這次的解說沒有讀到，結果仍以上面的 Q 值為準。</p>";
  }
};

const verifySummary = (verified) => {
  if (!verified) return "";
  const parts = [`已核對 ${verified.checked} 處`];
  if (verified.fixed) parts.push(`修正了 ${verified.fixed} 處`);
  if (verified.removed) parts.push(`刪掉 ${verified.removed} 句錯的說法`);
  if (verified.replaced.length) parts.push(`${verified.replaced.length} 段有錯改用系統算出的內容`);
  return parts.length === 1 ? `${parts[0]}數字與說法` : parts.join("，");
};

const showExplanation = (result) => {
  document.getElementById("review-waiting").hidden = true;
  document.getElementById("review-content").innerHTML = formatAnalysis(result.analysis);
  const summary = verifySummary(result.verified);
  const note = document.getElementById("verify-note");
  note.hidden = !summary;
  note.querySelector("span").textContent = summary;
  document.getElementById("dispute").hidden = previewMode;
};

const resetExplanation = () => {
  document.getElementById("review-waiting").hidden = true;
  document.getElementById("verify-note").hidden = true;
  document.getElementById("dispute").hidden = true;
  document.getElementById("dispute-form").hidden = true;
  document.getElementById("dispute-form").reset();
  document.getElementById("dispute-reply").hidden = true;
  document.getElementById("dispute-toggle").hidden = false;
  document.getElementById("dispute-toggle").setAttribute("aria-expanded", "false");
};

const REASON_SCORES = ["還沒抓到重點", "有抓到一部分", "抓到重點"];
const showReasonGrade = (result) => {
  const box = document.getElementById("reason-grade");
  const grade = result.reason_grade;
  box.hidden = !grade;
  if (!grade) return;
  document.getElementById("reason-score").textContent = `${REASON_SCORES[grade.score]} · ${grade.score}／2`;
  document.getElementById("reason-text").textContent = result.reason ? `「${result.reason}」` : "";
  document.getElementById("reason-note").textContent = grade.note;
};

const showPracticeResult = (result) => {
  lastPracticeResult = result;
  const decision = result.decision;
  const card = document.getElementById("result-card");
  document.getElementById("confident-mistake").hidden = !result.confident_mistake;
  showReasonGrade(result);
  if (!decision) { card.hidden = true; return; }
  const chosen = Number(decision.chosen_q);
  const best = Number(decision.recommended_q);
  // Q 值本身可正可負，長條比的是差距：推薦打法是滿格，差 2 以上見底
  const width = (value) => `${Math.max(4, Math.min(100, 100 - (Math.max(chosen, best) - value) * 50))}%`;
  const chosenLabel = labelFromName(decision.chosen_tile);
  const bestLabel = labelFromName(decision.recommended_tile);
  document.getElementById("chosen-tile-label").textContent = `你選：${chosenLabel}`;
  document.getElementById("best-tile-label").textContent = `推薦：${bestLabel}`;
  document.getElementById("chosen-q-label").textContent = `Q ${chosen.toFixed(2)}`;
  document.getElementById("best-q-label").textContent = `Q ${best.toFixed(2)}`;
  document.getElementById("chosen-q-bar").style.width = width(chosen);
  document.getElementById("best-q-bar").style.width = width(best);
  card.hidden = false;
  const differenceNote = document.getElementById("difference-note");
  differenceNote.textContent = `你打：${chosenLabel}（Q ${chosen.toFixed(2)}）／建議：${bestLabel}（Q ${best.toFixed(2)}）`;
  differenceNote.hidden = !differenceEnabled;
  const river = document.querySelectorAll("#south-river .mini-tile");
  if (river.length) river[river.length - 1].classList.add("review-mark", "chosen");
  const recommended = [...document.querySelectorAll("#player-hand .hand-tile")]
    .find((tile) => tile.dataset.label === bestLabel);
  if (recommended) recommended.classList.add("review-mark", "best");
  document.getElementById("analysis-panel").scrollTo({ top: 0, behavior: "smooth" });
};

const escapeHtml = (value) => value
  .replaceAll("&", "&amp;")
  .replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;");

const formatAnalysis = (value) => {
  const safe = escapeHtml(value || "暫無分析內容");
  // 「### 標題」獨立成標題；連續的「- 」行組成條列，其餘行為段落
  const html = [];
  let list = [];
  let paragraph = [];
  const flush = () => {
    if (list.length) html.push(`<ul>${list.map((item) => `<li>${item}</li>`).join("")}</ul>`);
    if (paragraph.length) html.push(`<p>${paragraph.join("<br>")}</p>`);
    list = [];
    paragraph = [];
  };
  safe.split("\n").forEach((line) => {
    const text = line.trim();
    if (!text) return flush();
    if (text.startsWith("### ")) {
      flush();
      html.push(`<h3>${text.slice(4)}</h3>`);
    } else if (/^[-•]\s/.test(text)) {
      if (paragraph.length) flush();
      list.push(text.replace(/^[-•]\s+/, ""));
    } else {
      if (list.length) flush();
      paragraph.push(text);
    }
  });
  flush();
  return html.join("");
};

const hideReview = () => {
  document.getElementById("review-card").classList.remove("visible");
};

const showReview = (result) => {
  document.getElementById("review-title").textContent = result.review_title || "教學解析";
  document.getElementById("review-feedback").textContent = result.feedback || "";
  const summary = result.game.battle_result;
  const battleSummary = document.getElementById("battle-summary");
  battleSummary.hidden = !summary;
  if (summary) {
    const ownWind = result.game.players.south.wind;
    const change = summary.score_changes[`${ownWind}家`] || 0;
    const calls = (summary.turns || []).filter((item) => /^(吃|碰|暗槓|明槓|加槓)/.test(item.action)).length;
    const riichi = (summary.turns || []).filter((item) => item.action.startsWith("立直")).length;
    const outcome = summary.winners.length ? `${summary.winners.join("、")}${summary.outcome}` : `${summary.outcome}（無人和牌）`;
    document.getElementById("battle-outcome").textContent = `${outcome}${summary.outcome === "榮和" && summary.losers.length ? ` · 放銃：${summary.losers.join("、")}` : ""}`;
    document.getElementById("battle-score").textContent = `你的點數變化：${change > 0 ? "+" : ""}${change.toLocaleString("zh-TW")} 點`; 
    document.getElementById("battle-operations").textContent = `你本局 ${summary.decisions} 次操作 · 鳴牌／槓 ${calls} 次 · 立直 ${riichi} 次`;
    document.getElementById("battle-dora").textContent = `最終寶牌指示牌：${summary.dora_indicators.join("、") || "無"}`;
    const match = summary.match;
    document.getElementById("battle-standings").textContent = !match ? ""
      : match.finished
        ? `東風戰結束 · 最終順位：${match.standings.map((item) => `${item.rank} 位 ${item.seat} ${item.score.toLocaleString("zh-TW")}`).join("、")}`
        : `下一局：${match.next_round}；目前順位：${match.standings.map((item) => `${item.rank} 位 ${item.seat}`).join("、")}`;
  }
  const turns = document.getElementById("review-turns");
  turns.replaceChildren();
  (result.game.review_turns || []).forEach((item) => {
    const row = document.createElement("div");
    row.className = "review-turn";
    const score = item.chosen_q === null
      ? item.category
      : item.recommended === null
        ? `Q ${Number(item.chosen_q).toFixed(2)} · ${item.category}`
        : `Q ${Number(item.chosen_q).toFixed(2)} · 推薦 ${item.recommended} Q ${Number(item.recommended_q).toFixed(2)} · ${item.category}`;
    row.textContent = `第 ${item.turn} 次決策｜${item.action}｜${score}${item.description && item.description !== "自家打牌" ? ` · ${item.description}` : ""}`;
    turns.appendChild(row);
  });
  resetExplanation();
  document.getElementById("review-waiting").hidden = !result.analysis_pending;
  document.getElementById("review-content").innerHTML = result.analysis_pending ? ""
    : result.check_question ? "<p>檢核題不公布答案，也沒有解說。結果會記進練習統計，用來看你自己打的時候有沒有進步。</p>"
    : formatAnalysis(result.analysis);
  const action = document.getElementById("review-action");
  const match = result.game.battle_result?.match;
  action.textContent = !result.game.match_over ? "下一題"
    : match && !match.finished ? `下一局（${match.next_round}）`
    : match ? "再戰一場" : "再戰一局";
  document.getElementById("review-home").hidden = !result.game.match_over;
  document.getElementById("review-card").classList.add("visible");
  document.body.classList.add("analysis-open");
  setDrawer(false);
  if (currentMode === "practice") showPracticeResult(result);
};

const submitOperation = async (operation) => {
  if (busy || previewMode) return;
  busy = true;
  document.getElementById("action-bar").replaceChildren();
  try {
    await postJson("/api/game/action", {
      session_id: sessionId,
      action: operation.action
    });
    await advanceGame();
  } catch (error) {
    showToast(error.message);
    busy = false;
  }
};

const advanceGame = async (ownDiscard = false) => {
  const battle = currentMode === "battle";
  // 對戰：等伺服器時先亮起下家，回應後一手一手播放；練習：換題時仍用載入提示
  if (battle) setActiveSeat(SEAT_ORDER[1]);
  else setLoading(true, "產生下一題");
  try {
    const result = await postJson("/api/game/next", { session_id: sessionId });
    document.getElementById("result-card").hidden = true;
    document.getElementById("difference-note").hidden = true;
    guideStep = 0;
    guideSkipped = false;
    const events = battle ? result.events || [] : [];
    await playEvents(events, { ownDiscard });
    const summary = battle && result.game.match_over ? result.game.battle_result : null;
    if (summary) {
      // 和牌者頭上顯示榮和／自摸，流局則以提示帶過，再進入複盤
      const winners = SEAT_ORDER.filter((seat) => summary.winners.includes(`${result.game.players[seat].wind}家`));
      winners.forEach((seat) => showCallout(seat, summary.outcome));
      if (!winners.length) showToast(summary.outcome);
      showScoreChanges(result.game);
      await wait(1000);
    }
    resetThought();
    renderState(result.game);
    if (!events.length && (result.revealed_dora || []).length) showToast(`新寶牌指示牌：${result.revealed_dora.map(tileLabel).join("、")}`);
    if (result.review_pending) {
      // 最後幾手已播完，複盤文字在伺服器背景產生，再向同一個端點取回
      setLoading(true, "整理整場複盤");
      showReview(await postJson("/api/game/next", { session_id: sessionId }));
    } else if (result.analysis) showReview(result);
    else hideReview();
  } catch (error) {
    showToast(error.message);
  } finally {
    setLoading(false);
    busy = false;
  }
};

const confirmDiscard = async (button, drop = null) => {
  busy = true;
  const label = button.dataset.label;
  if (previewMode) {
    await animateDiscard(button, drop);
    currentGame.players.south.river.push({
      code: button.dataset.code,
      red: button.dataset.red === "true",
      riichi: false
    });
    currentGame.hand.splice(Number(button.dataset.index), 1);
    currentGame.remaining = Math.max(0, currentGame.remaining - 1);
    currentGame.decision_count += 1;
    renderState(currentGame);
    showToast(`已打出 ${label} · 請繼續`);
    if (currentMode === "practice") {
      const sample = { ...gameState.preview.decision, chosen_tile: label };
      showReview({
        game: currentGame,
        review_title: "離線預覽示例",
        feedback: "此為離線示例；正式模型評分需啟動後端。",
        analysis: gameState.preview.explanation,
        decision: sample
      });
    }
    busy = false;
    return;
  }
  const riichi = riichiMode && (currentGame?.riichi_discards || []).includes(Number(button.dataset.action));
  const thought = currentMode === "practice" ? readThought() : {};
  const request = postJson("/api/game/action", {
    session_id: sessionId,
    action: Number(button.dataset.action),
    riichi,
    ...thought
  });
  if (riichi) {
    showCallout("south", "立直");
    document.getElementById("action-bar").replaceChildren();
  }
  await animateDiscard(button, drop, riichi);
  lastDiscardSeat = "south";
  markLatestDiscard("south");
  if (currentMode === "practice") {
    showToast(`已打出 ${label}`);
    setLoading(true, "正在評分");
  }

  try {
    const result = await request;
    updateStats(result.game);
    if (currentMode === "battle") {
      await advanceGame(true);
      return;
    }
    const chosenIndex = result.game.hand.findIndex((tile) => tile.action === Number(button.dataset.action));
    if (chosenIndex >= 0) result.game.hand.splice(chosenIndex, 1);
    result.game.hand.forEach((tile) => { tile.legal = false; });
    result.game.players.south.river.push({
      code: button.dataset.code,
      red: button.dataset.red === "true",
      riichi: false
    });
    renderState(result.game);
    showReview({ ...result, reason: thought.reason });
    if (result.analysis_pending) loadExplanation(result.game.learning.question_id);
  } catch (error) {
    showToast(error.message);
    if (currentGame) renderState(currentGame);
  } finally {
    setLoading(false);
    busy = false;
  }
};

const selectTile = (button, hint) => {
  if (button === selectedTile) return;
  if (selectedTile) selectedTile.classList.remove("selected");
  selectedTile = button;
  button.classList.add("selected");
  showToast(`${button.dataset.label}：${hint}`);
};

const selectOrDiscard = (button) => {
  if (busy || button.disabled) return;
  if (button !== selectedTile) {
    selectTile(button, "再按一次 Enter 打出");
    return;
  }
  confirmDiscard(button);
};

const setDrawer = (open) => {
  document.body.classList.toggle("drawer-open", open);
  document.getElementById("classroom").setAttribute("aria-hidden", String(!open));
  const handle = document.getElementById("drawer-handle");
  handle.setAttribute("aria-expanded", String(open));
  handle.setAttribute("aria-label", open ? "收起模式選單" : "開啟模式選單");
};

const setModeSelection = (mode) => {
  document.querySelectorAll(".mode-option").forEach((item) => {
    const selected = item.dataset.mode === mode;
    item.classList.toggle("selected", selected);
    item.setAttribute("aria-pressed", String(selected));
  });
  document.getElementById("mode-note").textContent = mode === "battle"
    ? "對戰途中不顯示分析或提示。所有決策會在牌局結束後統一複盤。"
    : "每次作答後揭曉 Q 值與教學分析。";
  if (previewMode) {
    document.getElementById("mode-note").textContent = "單檔離線預覽：可查看牌桌與出牌動畫。完整對局請執行 riichi-tutor。";
  }
};

const startGame = async (mode) => {
  if (busy) return;
  busy = true;
  replayActive = false;
  guideStep = 0;
  guideSkipped = false;
  lastPracticeResult = null;
  resetThought();
  document.getElementById("result-card").hidden = true;
  document.getElementById("difference-note").hidden = true;
  document.body.classList.remove("replay-view");
  if (previewMode) {
    hideReview();
    renderState(previewGame(mode));
    document.getElementById("home-screen").hidden = true;
    document.body.classList.toggle("analysis-open", mode === "practice");
    if (mode === "battle") setDrawer(false);
    busy = false;
    return;
  }
  setLoading(true, mode === "battle" ? "建立機器人對局" : "準備練習題");
  hideReview();
  try {
    const result = await postJson("/api/game/new", {
      mode,
      learner_id: learnerId
    });
    const events = mode === "battle" ? result.events || [] : [];
    // 自家是莊家時只有自己的第一次摸牌，不需要播放
    const opening = events.some((event) => event.seat !== "south");
    lastDiscardSeat = null;
    pendingRiichi.clear();
    renderState(opening ? openingState(result.game, events) : result.game);
    document.getElementById("home-screen").hidden = true;
    document.body.classList.toggle("analysis-open", mode === "practice");
    if (mode === "battle") setDrawer(false);
    if (opening) {
      setLoading(false);
      showToast(`${result.game.round} 開始`);
      await playEvents(events);
      renderState(result.game);
    }
  } catch (error) {
    const directFile = location.protocol === "file:"
      ? "請使用 riichi-tutor 啟動完整系統"
      : error.message;
    showToast(directFile);
    document.getElementById("game-status-value").textContent = "連線失敗";
  } finally {
    setLoading(false);
    busy = false;
  }
};

// 東風戰下一局：點數、莊家、本場與供託延續上一局；開局前幾家的出牌同樣逐手播放
const continueMatch = async () => {
  if (busy) return;
  busy = true;
  hideReview();
  document.body.classList.remove("analysis-open");
  try {
    const result = await postJson("/api/game/next-hand", { session_id: sessionId });
    const events = result.events || [];
    const opening = events.some((event) => event.seat !== "south");
    lastDiscardSeat = null;
    pendingRiichi.clear();
    renderState(opening ? openingState(result.game, events) : result.game);
    showToast(`${result.game.round}${result.game.honba ? ` ${result.game.honba} 本場` : ""} 開始`);
    if (opening) {
      await playEvents(events);
      renderState(result.game);
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    busy = false;
  }
};

const showHome = () => {
  if (busy) return;
  document.getElementById("home-screen").hidden = false;
  document.body.classList.remove("analysis-open");
  setDrawer(false);
  hideReview();
  replayActive = false;
  loadAccount();
};

// ---------- 練習統計儀表板 ----------
const dashState = { mode: "practice", days: 30, data: null };
const dashBody = document.getElementById("dash-body");
const dashTooltip = document.getElementById("dash-tooltip");
const SVG_NS = "http://www.w3.org/2000/svg";
const percent = (value) => value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`;
const fixed = (value, digits = 2) => value === null || value === undefined ? "—" : Number(value).toFixed(digits);
const shortDate = (iso) => `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}`;

const node = (tag, className, text) => {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
};
const svgNode = (tag, attributes = {}, text) => {
  const element = document.createElementNS(SVG_NS, tag);
  Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, value));
  if (text !== undefined) element.textContent = text;
  return element;
};
const icon = (name) => {
  const svg = svgNode("svg", { class: "icon", "aria-hidden": "true" });
  svg.append(svgNode("use", { href: `#${name}` }));
  return svg;
};

// 提示框：數值在前、說明在後；全部用 textContent 寫入
const showTip = (x, y, rows) => {
  dashTooltip.replaceChildren(...rows.map(([value, label]) => {
    const row = node("div", "tip-row");
    row.append(node("strong", "", value), node("span", "", label));
    return row;
  }));
  dashTooltip.hidden = false;
  const box = dashTooltip.getBoundingClientRect();
  dashTooltip.style.left = `${Math.max(8, Math.min(window.innerWidth - box.width - 8, x + 14))}px`;
  dashTooltip.style.top = `${Math.max(8, y - box.height - 12)}px`;
};
const hideTip = () => { dashTooltip.hidden = true; };
const tipOnFocus = (element, rows) => {
  element.addEventListener("focus", () => {
    const box = element.getBoundingClientRect();
    showTip(box.left + box.width / 2, box.top, rows());
  });
  element.addEventListener("blur", hideTip);
};

const card = (title, subtitle, size = "") => {
  const section = node("section", `dash-card ${size}`.trim());
  section.append(node("h2", "", title));
  if (subtitle) section.append(node("p", "dash-sub", subtitle));
  return section;
};

const dataTable = (headers, rows, numeric = []) => {
  const table = node("table", "dash-table");
  const head = node("tr");
  headers.forEach((header, index) => head.append(node("th", numeric.includes(index) ? "num" : "", header)));
  table.append(head);
  rows.forEach((cells) => {
    const row = node("tr");
    cells.forEach((cell, index) => {
      const td = node("td", numeric.includes(index) ? "num" : "");
      if (cell instanceof Node) td.append(cell);
      else td.textContent = cell;
      row.append(td);
    });
    table.append(row);
  });
  const wrap = node("div", "table-scroll");
  wrap.append(table);
  return wrap;
};

const tableView = (headers, rows, numeric) => {
  const details = node("details", "dash-details");
  details.append(node("summary", "", "以表格檢視"), dataTable(headers, rows, numeric));
  return details;
};

// 與前一段同長度期間比較；upIsGood 決定上升算好或壞，顏色之外一定附箭頭與文字
const kpiTile = (label, value, current, previous, { upIsGood = true, points = false, digits = 2 } = {}) => {
  const tile = node("div", "kpi");
  tile.append(node("div", "kpi-label", label), node("div", "kpi-value", value));
  if (previous !== undefined) {
    const delta = node("div", "kpi-delta");
    if (previous === null || current === null) delta.textContent = "前一期間無紀錄";
    else {
      const change = current - previous;
      if (Math.abs(change) < 1e-9) delta.textContent = "與前一期間相同";
      else {
        const good = change > 0 === upIsGood;
        delta.classList.add(good ? "good" : "bad");
        const amount = points ? `${Math.abs(change * 100).toFixed(1)} 個百分點` : Math.abs(change).toFixed(digits);
        delta.append(icon(change > 0 ? "i-arrow-up" : "i-arrow-down"), document.createTextNode(`${change > 0 ? "增加" : "減少"} ${amount}（vs 前一期間）`));
      }
    }
    tile.append(delta);
  }
  return tile;
};

// 折線：最近 10 題一致率；十字線對齊最近的一題，提示列出該題數值
const lineChart = (container, points) => {
  container.replaceChildren();
  if (points.length < 2) {
    container.append(node("p", "dash-note", "作答 2 題以上才會顯示走勢。"));
    return;
  }
  const width = Math.max(280, container.clientWidth), height = 220;
  const pad = { top: 14, right: 48, bottom: 26, left: 40 };
  const plotWidth = width - pad.left - pad.right, plotHeight = height - pad.top - pad.bottom;
  const x = (index) => pad.left + index / (points.length - 1) * plotWidth;
  const y = (value) => pad.top + (1 - value) * plotHeight;
  const svg = svgNode("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "最近 10 題推薦一致率走勢" });
  [0, 0.5, 1].forEach((value) => {
    svg.append(svgNode("line", { x1: pad.left, x2: width - pad.right, y1: y(value), y2: y(value), class: value === 0 ? "axis" : "grid" }));
    svg.append(svgNode("text", { x: pad.left - 8, y: y(value) + 4, class: "tick", "text-anchor": "end" }, `${value * 100}%`));
  });
  const tickIndexes = [...new Set([0, Math.floor((points.length - 1) / 2), points.length - 1])];
  tickIndexes.forEach((index) => svg.append(svgNode("text", {
    x: x(index), y: height - 6, class: "tick", "text-anchor": index === 0 ? "start" : index === points.length - 1 ? "end" : "middle"
  }, `第 ${points[index].index} 題`)));
  const path = points.map((point, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(point.match_rate).toFixed(1)}`).join("");
  svg.append(svgNode("path", { d: `${path}L${x(points.length - 1)},${y(0)}L${x(0)},${y(0)}Z`, class: "area" }));
  svg.append(svgNode("path", { d: path, class: "line" }));
  const last = points[points.length - 1];
  svg.append(svgNode("circle", { cx: x(points.length - 1), cy: y(last.match_rate), r: 4, class: "dot" }));
  svg.append(svgNode("text", { x: x(points.length - 1) + 8, y: y(last.match_rate) + 4, class: "end-label" }, percent(last.match_rate)));

  const crosshair = svgNode("line", { y1: pad.top, y2: pad.top + plotHeight, class: "crosshair", visibility: "hidden" });
  const focusDot = svgNode("circle", { r: 4, class: "dot", visibility: "hidden" });
  const hit = svgNode("rect", { x: pad.left, y: pad.top, width: plotWidth, height: plotHeight, class: "hit", tabindex: "0", "aria-label": "以方向鍵逐題查看" });
  svg.append(crosshair, focusDot, hit);
  let active = points.length - 1;
  const show = (index, clientX, clientY) => {
    active = index;
    const point = points[index];
    crosshair.setAttribute("x1", x(index));
    crosshair.setAttribute("x2", x(index));
    focusDot.setAttribute("cx", x(index));
    focusDot.setAttribute("cy", y(point.match_rate));
    crosshair.setAttribute("visibility", "visible");
    focusDot.setAttribute("visibility", "visible");
    showTip(clientX, clientY, [[percent(point.match_rate), "最近 10 題一致率"], [`第 ${point.index} 題`, shortDate(point.date)]]);
  };
  const clear = () => {
    crosshair.setAttribute("visibility", "hidden");
    focusDot.setAttribute("visibility", "hidden");
    hideTip();
  };
  hit.addEventListener("pointermove", (event) => {
    const box = svg.getBoundingClientRect();
    const ratio = (event.clientX - box.left - pad.left) / plotWidth;
    show(Math.max(0, Math.min(points.length - 1, Math.round(ratio * (points.length - 1)))), event.clientX, event.clientY);
  });
  hit.addEventListener("pointerleave", clear);
  hit.addEventListener("blur", clear);
  const keyShow = () => {
    const box = svg.getBoundingClientRect();
    show(active, box.left + x(active), box.top + y(points[active].match_rate));
  };
  hit.addEventListener("focus", keyShow);
  hit.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    active = Math.max(0, Math.min(points.length - 1, active + (event.key === "ArrowRight" ? 1 : -1)));
    keyShow();
  });
  container.append(svg);
};

// 直條：每日作答數；柱寬上限 24px、柱間留 2px，頂端圓角、貼底直角
const columnChart = (container, days) => {
  container.replaceChildren();
  const width = Math.max(240, container.clientWidth), height = 180;
  const pad = { top: 18, right: 6, bottom: 24, left: 28 };
  const plotWidth = width - pad.left - pad.right, plotHeight = height - pad.top - pad.bottom;
  const peak = Math.max(1, ...days.map((day) => day.attempts));
  const y = (value) => pad.top + (1 - value / peak) * plotHeight;
  const band = plotWidth / days.length;
  const barWidth = Math.max(2, Math.min(24, band - 2));
  const svg = svgNode("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "每日作答題數" });
  svg.append(svgNode("line", { x1: pad.left, x2: width - pad.right, y1: y(peak), y2: y(peak), class: "grid" }));
  svg.append(svgNode("line", { x1: pad.left, x2: width - pad.right, y1: y(0), y2: y(0), class: "axis" }));
  svg.append(svgNode("text", { x: pad.left - 6, y: y(peak) + 4, class: "tick", "text-anchor": "end" }, String(peak)));
  svg.append(svgNode("text", { x: pad.left - 6, y: y(0) + 4, class: "tick", "text-anchor": "end" }, "0"));
  const peakIndex = days.findIndex((day) => day.attempts === peak);
  const bars = [];
  days.forEach((day, index) => {
    const center = pad.left + band * (index + 0.5);
    const left = center - barWidth / 2, right = center + barWidth / 2;
    const top = y(day.attempts), base = y(0);
    if (day.attempts) {
      const radius = Math.min(4, barWidth / 2, base - top);
      const bar = svgNode("path", {
        class: "bar",
        d: `M${left},${base}V${top + radius}Q${left},${top} ${left + radius},${top}H${right - radius}Q${right},${top} ${right},${top + radius}V${base}Z`
      });
      svg.append(bar);
      bars.push(bar);
    } else bars.push(null);
    if (index === peakIndex && day.attempts) svg.append(svgNode("text", { x: center, y: top - 5, class: "end-label", "text-anchor": "middle" }, String(day.attempts)));
    const hit = svgNode("rect", { x: center - band / 2, y: pad.top, width: band, height: plotHeight, class: "hit", tabindex: "0", "aria-label": `${day.date} ${day.attempts} 題` });
    const rows = () => [[`${day.attempts} 題`, shortDate(day.date)], [percent(day.match_rate), "推薦一致率"]];
    const highlight = (on) => bars.forEach((bar, barIndex) => bar?.classList.toggle("dim", on && barIndex !== index));
    hit.addEventListener("pointermove", (event) => { highlight(true); showTip(event.clientX, event.clientY, rows()); });
    hit.addEventListener("pointerleave", () => { highlight(false); hideTip(); });
    hit.addEventListener("focus", () => highlight(true));
    hit.addEventListener("blur", () => highlight(false));
    tipOnFocus(hit, rows);
    svg.append(hit);
  });
  const labelIndexes = [...new Set([0, days.length > 10 ? Math.floor(days.length / 2) : 0, days.length - 1])];
  labelIndexes.forEach((index) => svg.append(svgNode("text", {
    x: pad.left + band * (index + 0.5), y: height - 6, class: "tick",
    "text-anchor": days.length === 1 ? "middle" : index === 0 ? "start" : index === days.length - 1 ? "end" : "middle"
  }, shortDate(days[index].date))));
  container.append(svg);
};

// 橫條：判斷類型的題數；類型沒有順序，所有條同一色
const barList = (rows) => {
  const list = node("div", "bar-list");
  const total = rows.reduce((sum, row) => sum + row.count, 0);
  const peak = Math.max(1, ...rows.map((row) => row.count));
  rows.forEach((row) => {
    const line = node("div", "bar-row");
    line.tabIndex = 0;
    const track = node("div", "bar-track");
    if (row.count) {
      const fill = node("div", "bar-fill");
      fill.style.width = `${row.count / peak * 100}%`;
      track.append(fill);
    }
    line.append(node("span", "bar-label", row.name), track, node("span", "bar-value", String(row.count)));
    const rows_ = () => [[`${row.count} 題`, row.name], [percent(total ? row.count / total : null), "占全部作答"]];
    line.addEventListener("pointermove", (event) => showTip(event.clientX, event.clientY, rows_()));
    line.addEventListener("pointerleave", hideTip);
    tipOnFocus(line, rows_);
    list.append(line);
  });
  return list;
};

const meterCell = (value) => {
  const wrap = node("span");
  const meter = node("span", "meter");
  const fill = node("span");
  fill.style.width = `${(value || 0) * 100}%`;
  meter.append(fill);
  wrap.append(meter, document.createTextNode(percent(value)));
  return wrap;
};

const renderDashboard = () => {
  const data = dashState.data;
  dashBody.replaceChildren();
  hideTip();
  if (!data) return;
  const kpi = data.kpi;
  const previous = data.previous || undefined;
  if (!kpi.attempts && !data.calls.opportunities && !data.calls.riichi) {
    dashBody.append(node("div", "dash-empty", data.first_record ? "這個範圍內還沒有作答紀錄，換個範圍看看。" : "還沒有作答紀錄。完成幾題練習或一局對戰後，統計會出現在這裡。"));
    return;
  }

  const kpis = node("div", "kpi-row");
  kpis.append(
    kpiTile("作答題數", kpi.attempts.toLocaleString("zh-TW"), kpi.attempts, previous && previous.attempts, { digits: 0 }),
    kpiTile("推薦一致率", percent(kpi.match_rate), kpi.match_rate, previous && previous.match_rate, { points: true }),
    kpiTile("平均 Q 差", fixed(kpi.average_gap), kpi.average_gap, previous && previous.average_gap, { upIsGood: false }),
    kpiTile("失誤率", percent(kpi.mistake_rate), kpi.mistake_rate, previous && previous.mistake_rate, { upIsGood: false, points: true })
  );
  if (!previous) kpis.querySelectorAll(".kpi-delta").forEach((element) => element.remove());
  dashBody.append(kpis);

  const trend = card("推薦一致率走勢", "依作答順序，每點為最近 10 題中打出推薦打法的比例", "two-thirds");
  const trendChart = node("div", "chart");
  trend.append(trendChart);
  if (data.rolling.length >= 2) {
    trend.append(tableView(["題號", "日期", "最近 10 題一致率"], data.rolling.map((point) => [String(point.index), point.date, percent(point.match_rate)]), [0, 2]));
  }
  const daily = card("每日作答", data.days ? `最近 ${data.days} 天` : "最近 60 天內", "one-third");
  const dailyChart = node("div", "chart");
  daily.append(dailyChart, tableView(["日期", "題數", "一致率"], data.daily.filter((day) => day.attempts).map((day) => [day.date, String(day.attempts), percent(day.match_rate)]), [1, 2]));
  dashBody.append(trend, daily);

  const answers = (data.skills || []).reduce((sum, skill) => sum + skill.attempts, 0);
  if (answers) {
    const skills = card("三項能力", "打出可接受打法的比例：Q 差小於 0.5，或兩套評估意見不同");
    skills.append(dataTable(["能力", "題數", "可接受比例"], data.skills.map((skill) => [skill.skill, String(skill.attempts), meterCell(skill.acceptable_rate)]), [1]));
    dashBody.append(skills);
  }
  if (data.mode !== "battle" && data.checks && data.checks.check.attempts + data.checks.guided.attempts) {
    const { check, guided } = data.checks;
    const alone = card("自己打，和有解說時差多少", "每五題有一題檢核題：沒有提示，也不公布答案", answers ? "" : "wide");
    const pair = node("div", "compare");
    [["檢核題（自己打）", check], ["一般練習題", guided]].forEach(([label, stats]) => {
      const cell = node("div", "compare-cell");
      cell.append(node("span", "", `${label} · ${stats.attempts} 題`), node("strong", "", percent(stats.acceptable_rate)), node("span", "", "可接受打法的比例"));
      pair.append(cell);
    });
    alone.append(pair);
    if (check.attempts < 10) alone.append(node("p", "dash-note", `檢核題目前 ${check.attempts} 題，少於 10 題時先當參考。`));
    if (data.checks.confidence_answers) alone.append(node("p", "dash-note", `很有把握卻打錯：${kpi.confident_mistakes} 次（填過把握程度的有 ${data.checks.confidence_answers} 題）`));
    dashBody.append(alone);
  }

  const categories = card("判斷類型", "每次作答依 Q 差與攻守證據歸類");
  categories.append(barList(data.categories.filter((row) => row.count || ["牌效問題", "防守失誤"].includes(row.name))));
  const stages = card("各階段表現", "序盤 1–5 巡、中盤 6–11 巡、後盤 12 巡以後");
  stages.append(dataTable(
    ["階段", "題數", "推薦一致率", "平均 Q 差", "失誤率"],
    data.stages.map((stage) => [stage.stage, String(stage.attempts), meterCell(stage.match_rate), fixed(stage.average_gap), percent(stage.mistake_rate)]),
    [1, 3, 4]
  ));
  dashBody.append(categories, stages);

  const threat = card("面對立直", "他家立直時與平常的表現比較", data.mode === "practice" ? "wide" : "");
  const compare = node("div", "compare");
  [["他家立直時", data.threat.riichi], ["無人立直", data.threat.calm]].forEach(([label, stats]) => {
    const cell = node("div", "compare-cell");
    cell.append(node("span", "", `${label} · ${stats.attempts} 題`), node("strong", "", percent(stats.match_rate)), node("span", "", `推薦一致率 · 平均 Q 差 ${fixed(stats.average_gap)}`));
    compare.append(cell);
  });
  threat.append(compare);
  const risk = data.risk;
  threat.append(node("p", "dash-note", risk.samples
    ? `攻守估計（${risk.samples} 題）：你的打牌平均立即放銃率 ${percent(risk.chosen_deal_in)}，推薦打法 ${percent(risk.recommended_deal_in)}。` +
      (risk.attack_loss !== null ? `失誤時平均損失：牌效面 ${fixed(risk.attack_loss)}、防守面 ${fixed(risk.defense_loss)}。` : "")
    : "完成新的練習題後，這裡會累積每一打的放銃率估計。"));
  dashBody.append(threat);
  if (data.mode !== "practice") {
    const calls = card("鳴牌與立直", "對戰中的操作次數");
    const callCompare = node("div", "compare");
    [["鳴牌機會", data.calls.opportunities], ["選擇鳴牌", data.calls.taken]].forEach(([label, count]) => {
      const cell = node("div", "compare-cell");
      cell.append(node("span", "", label), node("strong", "", String(count)), node("span", "", label === "選擇鳴牌" ? `鳴牌率 ${percent(data.calls.opportunities ? count / data.calls.opportunities : null)}` : "次"));
      callCompare.append(cell);
    });
    calls.append(callCompare, node("p", "dash-note", `立直 ${data.calls.riichi} 次`));
    dashBody.append(calls);
  }

  const worst = card("最需要回看的選擇", "與推薦打法 Q 差最大的作答", "wide");
  worst.append(data.worst.length
    ? dataTable(
      ["時間", "模式", "局・巡", "你打", "推薦", "Q 差", "類型"],
      data.worst.map((item) => [
        `${shortDate(item.created_at.slice(0, 10))} ${item.created_at.slice(11, 16)}`,
        item.mode === "battle" ? "對戰" : "練習",
        `${item.round || "—"} · 第 ${item.turn ?? "—"} 巡`,
        item.chosen, item.recommended, fixed(item.q_gap), item.category || "—"
      ]),
      [5]
    )
    : node("p", "dash-note", "這個範圍內每一題都打出了推薦打法。"));
  dashBody.append(worst);

  lineChart(trendChart, data.rolling);
  columnChart(dailyChart, data.daily);
};

const loadDashboard = async () => {
  document.querySelectorAll("#dashboard-screen .segmented button").forEach((button) => {
    const filter = button.parentElement.dataset.filter;
    const value = button.dataset.value === "" ? null : filter === "days" ? Number(button.dataset.value) : button.dataset.value;
    button.setAttribute("aria-pressed", String(dashState[filter] === value));
  });
  if (previewMode) {
    dashState.data = null;
    dashBody.replaceChildren(node("div", "dash-empty", "離線預覽不保存學習紀錄；啟動後端後即可查看統計。"));
    return;
  }
  // 重新讀取時保留原本畫面、降低不透明度，不閃爍也不跳動
  dashBody.classList.add("is-loading");
  try {
    dashState.data = await postJson("/api/learning/dashboard", { learner_id: learnerId, mode: dashState.mode, days: dashState.days });
    renderDashboard();
  } catch (error) {
    showToast(error.message);
  } finally {
    dashBody.classList.remove("is-loading");
  }
};

const openDashboard = () => {
  document.getElementById("dashboard-screen").hidden = false;
  loadDashboard();
};
const closeDashboard = () => {
  document.getElementById("dashboard-screen").hidden = true;
  hideTip();
};

document.querySelectorAll("[data-open-dashboard]").forEach((button) => button.addEventListener("click", openDashboard));
document.getElementById("dashboard-back").addEventListener("click", closeDashboard);
document.querySelectorAll("#dashboard-screen .segmented button").forEach((button) => {
  button.addEventListener("click", () => {
    const filter = button.parentElement.dataset.filter;
    dashState[filter] = button.dataset.value === "" ? null : filter === "days" ? Number(button.dataset.value) : button.dataset.value;
    loadDashboard();
  });
});
let dashResize = 0;
new ResizeObserver(() => {
  cancelAnimationFrame(dashResize);
  dashResize = requestAnimationFrame(() => {
    if (dashState.data && !document.getElementById("dashboard-screen").hidden) renderDashboard();
  });
}).observe(dashBody);

document.getElementById("auth-open").addEventListener("click", () => {
  if (previewMode) {
    showToast("請先啟動後端，才能使用帳號功能");
    return;
  }
  setAuthMode("login");
  document.getElementById("auth-modal").hidden = false;
  document.getElementById("auth-username").focus();
});
document.getElementById("auth-close").addEventListener("click", closeAuth);
document.getElementById("auth-modal").addEventListener("click", (event) => {
  if (event.target.id === "auth-modal") closeAuth();
});
document.querySelectorAll("[data-auth-mode]").forEach((button) => {
  button.addEventListener("click", () => setAuthMode(button.dataset.authMode));
});
document.getElementById("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = document.getElementById("auth-submit");
  submit.disabled = true;
  document.getElementById("auth-error").textContent = "";
  try {
    const result = await postJson(`/api/auth/${authMode}`, {
      username: document.getElementById("auth-username").value,
      password: document.getElementById("auth-password").value,
      claim_learner_id: document.getElementById("auth-claim").checked ? learnerId : null
    });
    setAccount(result.account);
    closeAuth();
  } catch (error) {
    document.getElementById("auth-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});
document.getElementById("auth-logout").addEventListener("click", async () => {
  try {
    await postJson("/api/auth/logout", {});
    setAccount(null);
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelectorAll("[data-start]").forEach((button) => {
  button.addEventListener("click", () => startGame(button.dataset.start));
});
document.getElementById("home-return").addEventListener("click", () => {
  if (currentGame && !currentGame.match_over && !window.confirm("返回主頁將離開目前牌局，確定嗎？")) return;
  showHome();
});
document.querySelectorAll("#confidence button").forEach((button) => button.addEventListener("click", () => {
  const value = Number(button.dataset.value);
  setConfidence(confidence === value ? null : value);
}));
document.getElementById("dispute-toggle").addEventListener("click", (event) => {
  const form = document.getElementById("dispute-form");
  form.hidden = !form.hidden;
  event.currentTarget.setAttribute("aria-expanded", String(!form.hidden));
  if (!form.hidden) document.getElementById("dispute-text").focus();
});
document.getElementById("dispute-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = document.getElementById("dispute-text").value.trim();
  if (!message) { showToast("先寫一句哪裡不對"); return; }
  const send = document.getElementById("dispute-send");
  const questionId = currentGame?.learning?.question_id;
  send.disabled = true;
  try {
    const result = await postJson("/api/game/dispute", { session_id: sessionId, question_id: questionId, message });
    if (currentGame?.learning?.question_id !== questionId) return;
    const reply = document.getElementById("dispute-reply");
    reply.textContent = result.reply;
    reply.hidden = false;
    document.getElementById("dispute-form").hidden = true;
    document.getElementById("dispute-toggle").setAttribute("aria-expanded", "false");
  } catch (error) {
    showToast(error.message);
  } finally {
    send.disabled = false;
  }
});
document.getElementById("review-home").addEventListener("click", showHome);
document.getElementById("analysis-close").addEventListener("click", () => document.body.classList.remove("analysis-open"));
document.getElementById("analysis-open-button").addEventListener("click", () => document.body.classList.add("analysis-open"));

document.getElementById("game-stage").addEventListener("pointerdown", () => {
  if (!document.body.classList.contains("playing-back")) return;
  playbackSkip = true;
  skipWaiter?.();
});

document.getElementById("drawer-handle").addEventListener("click", () => {
  setDrawer(!document.body.classList.contains("drawer-open"));
});
document.getElementById("drawer-close").addEventListener("click", () => setDrawer(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !document.getElementById("auth-modal").hidden) closeAuth();
  if (event.key === "Escape") setDrawer(false);
  if (event.key === "Escape" && !document.getElementById("dashboard-screen").hidden) closeDashboard();
});

document.querySelectorAll(".mode-option").forEach((option) => {
  option.addEventListener("click", () => {
    if (option.dataset.mode === currentMode) return;
    setModeSelection(option.dataset.mode);
    startGame(option.dataset.mode);
  });
});

document.getElementById("review-action").addEventListener("click", () => {
  if (busy) return;
  const match = currentGame?.battle_result?.match;
  if (currentGame && currentGame.match_over && match && !match.finished) continueMatch();
  else if (currentGame && currentGame.match_over) startGame(currentMode);
  else advanceGame();
});

document.getElementById("step-prev").addEventListener("click", () => {
  guideStep = Math.max(0, guideStep - 1);
  renderGuide(replayActive ? replayGame() : currentGame, replayActive);
});
document.getElementById("step-next").addEventListener("click", () => {
  guideStep = Math.min(4, guideStep + 1);
  renderGuide(replayActive ? replayGame() : currentGame, replayActive);
});
document.getElementById("step-skip").addEventListener("click", () => {
  guideSkipped = true;
  renderGuide(replayActive ? replayGame() : currentGame, replayActive);
  document.getElementById("player-hand").querySelector("button:not(:disabled)")?.focus();
});

document.getElementById("wall-toggle").addEventListener("click", (event) => {
  const details = document.getElementById("wall-details");
  details.hidden = !details.hidden;
  event.currentTarget.classList.toggle("active", !details.hidden);
  event.currentTarget.setAttribute("aria-pressed", String(!details.hidden));
});

const moveReplay = (kind, change) => {
  if (kind === "round") {
    replayRound = Math.max(0, Math.min(gameState.replay.rounds.length - 1, replayRound + change));
  } else {
    replayTurn = Math.max(1, Math.min(gameState.replay.maxTurn, replayTurn + change));
  }
  enterReplay();
};
document.getElementById("round-prev").addEventListener("click", () => moveReplay("round", -1));
document.getElementById("round-next").addEventListener("click", () => moveReplay("round", 1));
document.getElementById("turn-prev").addEventListener("click", () => moveReplay("turn", -1));
document.getElementById("turn-next").addEventListener("click", () => moveReplay("turn", 1));
document.getElementById("replay-return").addEventListener("click", () => {
  if (replayActive) returnToLive();
  else { replayRound = 2; replayTurn = 8; enterReplay(); }
});

document.getElementById("prayer-toggle").addEventListener("click", (event) => {
  prayerEnabled = !prayerEnabled;
  event.currentTarget.classList.toggle("on", prayerEnabled);
  event.currentTarget.classList.toggle("off", !prayerEnabled);
  event.currentTarget.textContent = `${prayerEnabled ? "ON" : "OFF"} 祈禱提示`;
  event.currentTarget.setAttribute("aria-pressed", String(prayerEnabled));
  if (replayActive || currentGame) renderGuide(replayActive ? replayGame() : currentGame, replayActive);
});
document.getElementById("difference-toggle").addEventListener("click", (event) => {
  differenceEnabled = !differenceEnabled;
  event.currentTarget.classList.toggle("on", differenceEnabled);
  event.currentTarget.classList.toggle("off", !differenceEnabled);
  event.currentTarget.textContent = `${differenceEnabled ? "ON" : "OFF"} 差異`;
  event.currentTarget.setAttribute("aria-pressed", String(differenceEnabled));
  if (replayActive) renderDifferenceMarks();
  else if (lastPracticeResult) document.getElementById("difference-note").hidden = !differenceEnabled;
});
document.getElementById("next-difference").addEventListener("click", () => {
  const points = gameState.replay.mistakes;
  const next = points.find((point) => point.round > replayRound || point.round === replayRound && point.turn > replayTurn) || points[0];
  if (!differenceEnabled) document.getElementById("difference-toggle").click();
  replayRound = next.round;
  replayTurn = next.turn;
  enterReplay();
});

loadAccount();
