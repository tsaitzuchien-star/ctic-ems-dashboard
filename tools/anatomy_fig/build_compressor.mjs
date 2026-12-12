// 磁浮離心壓縮機（Danfoss Turbocor）互動爆炸圖
// 用 anatomy 技能的 kit（wheresryan22/anatomy @1482e84，MIT，見 kit/LICENSE_anatomy_MIT.txt）產生單一 HTML。
// 零件名稱依「KLTW-磁浮無油離心機簡報-230505.ppt」第 21 頁〈壓縮機構造圖〉；示意圖、非比例。
// 用法：node tools/anatomy_fig/build_compressor.mjs [--audit]   → 輸出 chu2_compressor.html（repo 根目錄）
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import * as k from "./kit/iso-kit.mjs";
import * as G from "./kit/lathe.mjs";
import * as A from "./kit/audit.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = join(HERE, "..", "..", "chu2_compressor.html");
const strip = (file) => readFileSync(join(HERE, "kit", file), "utf8").replace(/^export /gm, "");

const W = 980;
const H = 560;
const AZ = 62;
const EL = 26;
const Z0 = 64; // 主軸中心高
const R_HOUSE = 38;
const SHAFT = 4.5;

// ===== 零件組（拆解方向、文字）=====
const PIECES = {
  igv: { name: "入口導葉組（Inlet Guide Vane）", say: "入口導葉 · 調節進氣量", move: [-240, 0, 0] },
  aero: { name: "壓縮段殼體與擴壓器", say: "壓縮段殼體 · 兩段葉輪在裡面", move: [-200, 0, 0] },
  imp1: { name: "第一段離心葉輪", say: "第一段葉輪 · 二段式離心壓縮", move: [-120, 0, 0] },
  imp2: { name: "第二段離心葉輪", say: "第二段葉輪 · 二段式離心壓縮", move: [-90, 0, 0] },
  fbrg: { name: "前磁浮徑向軸承與感測元件", say: "前磁浮軸承 · 無油、轉子懸浮", move: [-70, 0, 0] },
  elec: { name: "變頻器、電容、緩啟動與數位控制模組", say: "電控模組 · 變頻控制轉速", move: [150, 0, 92] },
  motor: { name: "永磁同步馬達定子與馬達殼", say: "永磁同步馬達 · 定子", move: [150, 0, 0] },
  rbrg: { name: "後磁浮徑向軸承與感測元件", say: "後磁浮軸承 · 無油、轉子懸浮", move: [190, 0, 0] },
  thrust: { name: "磁浮軸向（推力）軸承", say: "軸向軸承 · 承受軸向推力", move: [220, 0, 0] },
  cap: { name: "後端蓋與軸承殼", say: "後端蓋", move: [290, 0, 0] },
  rotor: { name: "轉子（主軸與永磁轉子）", say: "轉子 · 唯一的運動件", move: [0, 0, 0] },
  stand: { name: "支架", say: "", move: [0, 0, 0] },
};
// 動畫：組裝圖與拆開圖各自排好前後順序，切換時交叉淡入，拆開圖的零件再依序沿拆解方向就位
const STAGGER = ["elec", "cap", "igv", "thrust", "aero", "rbrg", "imp1", "motor", "imp2", "fbrg", "rotor"];
const LEGEND = ["igv", "aero", "imp1", "imp2", "fbrg", "rotor", "motor", "rbrg", "thrust", "cap", "elec"];

// ===== 相機：把拆開後的範圍也框進來 =====
const BASE = { x: -150, y: -56, w: 262, d: 112, r: 8 };
const ext = [
  ...k.boxCorners(BASE, -14, 0),
  [-394, -46, Z0 - 46], [-394, 46, Z0 + 46],
  [392, -46, Z0 - 46], [392, 46, Z0 + 46],
  [110, -20, Z0 + R_HOUSE + 3 + 92 + 22], [190, 20, Z0 + R_HOUSE + 3 + 92 + 22],
];
const P = k.fitProjection(ext, W, H, { pad: 20, azimuth: AZ, elevation: EL });
const at = (p) => k.iso(p, P);
const S = (paths, style) => k.solidSvg(paths, style);
const Ln = (d, style) => k.lineSvg(d, style);
const Dots = (pts, style) => k.dotsSvg(pts, style);
const Faded = (list, style) => k.fadedSvg(list, style);
const FADE = [0.04, 0.42];
const RIBFADE = [0.1, 0.55];

function build(APART) {
let F = G.frameOf([0, 0, Z0], [1, 0, 0], [0, 1, 0], [0, 0, 1]);
const FR = (piece) => (F = G.frameOf([ds(piece), 0, Z0 + dz(piece)], [1, 0, 0], [0, 1, 0], [0, 0, 1]));
const onAxis = (s) => G.pointOf(F, s, 0, 0);

const R = A.recorder(P, {});
const record = R.solid;
// 這個姿勢下各零件的位移（組裝＝0；拆開＝PIECES.move）
const off = (piece) => (APART ? PIECES[piece].move : [0, 0, 0]);
const ds = (piece) => off(piece)[0];
const dz = (piece) => off(piece)[2];
// 組裝時被殼體包住、看不到的零件不畫（避免殼體與內部零件互相遮擋）
const HIDDEN = ["imp1", "imp2", "fbrg", "rbrg", "thrust", "rotor"];
const shown = (piece) => APART || !HIDDEN.includes(piece);
function put(piece, ref, svg, { bias = 0, shapes = [], name } = {}) {
  if (!shown(piece)) return;
  for (const sh of shapes) if (APART && piece !== "stand") sh.ground = true; // 拆開姿勢：各組件懸空展示
  R.put({ piece, ride: piece, at: ref, bias, svg, move: [0, 0, 0], shapes, name: name ?? R.nameFor(`${piece}.item`) });
}

// 有內孔的迴轉件（環、帶孔圓盤、葉輪）
function ringPart(piece, name, s0, s1, rIn, rOut, style = {}, { inner = "", extra = "", bias = 0 } = {}) {
  if (!shown(piece)) return null;
  const paths = G.ringBand(s0, s1, rIn, rOut, F, P);
  const shape = record(A.ring(F, s0, s1, rIn, rOut, { name: `${piece}.${name}` }));
  put(piece, onAxis((s0 + s1) / 2), S(paths, { tone: "hi", ...style, inner }) + extra, { bias, shapes: [shape], name: `${piece}.${name}` });
  return shape;
}
function discPart(piece, name, s0, s1, r, style = {}, { inner = "", extra = "", bias = 0 } = {}) {
  if (!shown(piece)) return null;
  const paths = G.disc(s0, s1, r, F, P);
  const shape = record(A.disc(F, s0, s1, r, { name: `${piece}.${name}` }));
  put(piece, onAxis((s0 + s1) / 2), S(paths, { tone: "hi", ...style, inner }) + extra, { bias, shapes: [shape], name: `${piece}.${name}` });
}
const seam = (s, r, tone = "faint") => Ln(G.arcOf(F, s, r, P), { tone });
const bolts = (s, r, n) => Dots(G.dotsOf(F, s, r, n, P, { fade: FADE }), { size: 0.42 });

FR("stand");
// ===== 支架（不動）=====
const back = [];
back.push(`<path class="iso-halo" d="${k.haloOf(BASE, -14, 14, P)}"/>`);
for (const [x, y] of k.corners(BASE, 16).sort((a, b) => k.depthOf([a[0], a[1], 0], P) - k.depthOf([b[0], b[1], 0], P))) {
  back.push(S(k.cylinder(x, y, 7, -14, 1.6, P, 28), { tone: "lo" }));
  back.push(S(k.cylinder(x, y, 5.4, -12.4, 4.4, P, 28), { tone: "mid" }));
  record(A.cylinder(x, y, 7, -14, 6, { name: "stand.foot", ground: true }));
}
back.push(S(k.slabOf(BASE, -8, 8, P, 8, 1.4), { tone: "mid" }));
record(A.slab(BASE, -8, 8, { name: "stand.plate", ground: true }));
back.push(Ln(k.planOutline(k.insetPlan(BASE, 5), 0, P), { tone: "lo" }));
const screws = k.corners(BASE, 9);
back.push(Ln(screws.map(([x, y]) => k.ring(x, y, 2.2, 0, P, 16)).join(""), { tone: "lo" }));
back.push(Dots(screws.map(([x, y]) => at([x, y, 0])), { size: 0.5 }));
// 刻度尺與銘牌
const strip0 = { x: BASE.x + 14, y: BASE.y + BASE.d - 15, w: 150, d: 7, r: 1 };
back.push(S(k.slabOf(strip0, 0, 0.6, P, 3), { tone: "lo", crease: "none" }));
const ticks = k.topTicks(strip0.x + 4, strip0.x + strip0.w - 4, 4, 5, strip0.y + 0.8, 0.6, [2, 3.6], P);
back.push(Ln(ticks.minor, { tone: "lo" }), Ln(ticks.major, { tone: "mid" }));
const label = { x: BASE.x + BASE.w - 62, y: BASE.y + BASE.d - 26, w: 46, d: 18, r: 1.5 };
back.push(S(k.slabOf(label, 0, 0.8, P, 3, 0.3), { tone: "lo" }));
for (const yy of [label.y + 5, label.y + 9, label.y + 13]) back.push(Ln(k.lineOnTop([label.x + 5, yy], [label.x + label.w - 5, yy], 0.8, P), { tone: "faint", free: true }));
back.push(Dots([[label.x + 2.5, label.y + 2.5], [label.x + label.w - 2.5, label.y + 2.5], [label.x + 2.5, label.y + label.d - 2.5], [label.x + label.w - 2.5, label.y + label.d - 2.5]].map(([x, y]) => at([x, y, 0.8])), { size: 0.4 }));
// 兩個鞍座，頂面剛好托住馬達殼底
const CRADLE_TOP = Z0 - R_HOUSE;
for (const x0 of [-36, 18]) {
  const plan = { x: x0, y: -24, w: 18, d: 48, r: 2 };
  back.push(S(k.slabOf({ x: x0 - 4, y: -28, w: 26, d: 56, r: 2 }, 0, 4, P, 3, 0.5), { tone: "mid" }));
  back.push(S(k.slabOf(plan, 4, CRADLE_TOP - 4, P, 3, 0.6), { tone: "mid" }));
  back.push(Dots([[x0, -24], [x0 + 22, -24], [x0, 24], [x0 + 22, 24]].map(([x, y]) => at([x - 2 + 2, y + (y < 0 ? -2 : 2), 4])), { size: 0.42 }));
  record(A.slab({ x: x0 - 4, y: -28, w: 26, d: 56, r: 2 }, 0, 4, { name: "stand.cradle-foot", ground: true }));
  record(A.slab(plan, 4, CRADLE_TOP - 4, { name: "stand.cradle", ground: true }));
}

// ===== 入口導葉組 =====
FR("igv");
ringPart("igv", "flange", -152, -147, 17, 33, { tone: "mid" }, { extra: bolts(-147, 28, 12) });
ringPart("igv", "nozzle", -147, -128, 17, 23, { tone: "mid" }, { inner: seam(-138, 23) });
ringPart("igv", "vane-ring", -128, -122, 6, 30, { tone: "hi" }, {
  extra: Ln(G.spokesOf(F, -122, 7, 28, 11, P, { sweep: 0.5 }), { tone: "lo" }) + Ln(G.circleOf(F, -122, 7, P), { tone: "lo" }),
});

// ===== 壓縮段殼體（中空，內徑大於葉輪，可整個往前滑出）=====
FR("aero");
if (shown("aero")) {
  const mer = [[-122, 30], [-122, R_HOUSE], [-112, R_HOUSE], [-112, R_HOUSE + 6], [-96, R_HOUSE + 6], [-96, R_HOUSE], [-56, R_HOUSE], [-56, R_HOUSE + 4], [-48, R_HOUSE + 4], [-48, 30]];
  const shape = record(A.lathe(F, mer, { name: "aero.casing" }));
  const extra = bolts(-122, 34, 16) + bolts(-48, R_HOUSE + 1.5, 18) + Ln(G.circleOf(F, -48, 30, P), { tone: "lo" });
  put("aero", onAxis(-85), S(G.lathe(mer, F, P, {}), { tone: "hi", inner: seam(-74, R_HOUSE) + seam(-104, R_HOUSE + 6) }) + extra, { shapes: [shape], name: "aero.casing" });
}

// ===== 兩段葉輪（套在主軸上）=====
function impeller(piece, s0) {
  if (!shown(piece)) return;
  FR(piece);
  // 葉輪輪廓：r = 9 + 18·sin(π/2·t)，t 從 s0+2 到 s0+13，與外緣平順銜接（解析斜率，避免色階階梯）
  const a0 = s0 + 2, a1 = s0 + 13, rr = (t) => 9 + 18 * Math.sin((Math.PI / 2) * t);
  const knots = Array.from({ length: 25 }, (_, i) => { const t = i / 24; return [a0 + (a1 - a0) * t, rr(t), 1]; });
  const slope = (s) => { const t = (s - a0) / (a1 - a0); return t <= 0 || t >= 1 ? 0 : ((18 * Math.PI) / 2 / (a1 - a0)) * Math.cos((Math.PI / 2) * t); };
  const mer = [[s0, SHAFT], [s0, 9], ...knots.slice(1, -1), [a1, 27], [s0 + 16, 27], [s0 + 16, SHAFT]];
  const paths = G.lathe(mer, F, P, { smooth: { slope } });
  const shape = record(A.lathe(F, mer, { name: `${piece}.wheel` }));
  const blades = Faded(G.ribsOf(F, s0 + 3, s0 + 12, 11, 14, P, { r1: 25, twist: 0.6, fade: RIBFADE }), { tone: "lo" });
  put(piece, onAxis(s0 + 8), S(paths, { tone: "hi" }) + blades + Ln(G.spokesOf(F, s0 + 16, 7, 26, 14, P, { sweep: 0.35 }), { tone: "faint" }), { shapes: [shape], name: `${piece}.wheel` });
}
impeller("imp1", -116);
impeller("imp2", -94);

// ===== 前磁浮軸承（外徑貼殼體內壁、內徑貼主軸）=====
FR("fbrg");
ringPart("fbrg", "sensor", -72, -68, SHAFT, 14, { tone: "mid" }, { inner: "" });
ringPart("fbrg", "stator", -68, -56, SHAFT, 29.9, { tone: "hi" }, { extra: Faded(G.ribsOf(F, -68, -56, 29.9, 28, P, { fade: RIBFADE, seams: true }), { tone: "lo" }) });

// ===== 轉子（亮色主角，不動）=====
FR("rotor");
discPart("rotor", "nut", -122, -116, 5.5, { tone: "hi", lit: true });
discPart("rotor", "shaft-front", -116, -36, SHAFT, { tone: "hi", lit: true, crease: "none" });
discPart("rotor", "magnet", -36, 38, 13, { tone: "hi", lit: true }, {
  extra: Faded(G.ribsOf(F, -36, 38, 13, 16, P, { fade: RIBFADE, seams: true }), { tone: "lo" }),
});
discPart("rotor", "shaft-rear", 38, 88, SHAFT, { tone: "hi", lit: true, crease: "none" });

// ===== 馬達：定子＋馬達殼＋電控座 =====
FR("motor");
const HOUSING = ringPart("motor", "housing", -48, 48, 15, R_HOUSE, { tone: "hi" }, {
  inner: [-30, -12, 6, 24].map((s) => seam(s, R_HOUSE)).join(""),
  extra: Faded(G.ribsOf(F, -44, 44, R_HOUSE, 36, P, { fade: RIBFADE, seams: true }), { tone: "faint" }) + Ln(G.circleOf(F, 48, 24, P), { tone: "lo" }) + Ln(G.spokesOf(F, 48, 15.5, 23.5, 24, P), { tone: "faint" }),
});
const MX = ds("motor");
const SADDLE = { x: -40 + MX, y: -16, w: 80, d: 32, r: 2 };
const SAD_Z = Z0 + Math.sqrt(R_HOUSE ** 2 - 16 ** 2); // 鞍板底剛好落在圓筒頂面寬度內
const SAD_TOP = Z0 + R_HOUSE + 3;
put("motor", [MX, 0, SAD_TOP], S(k.slabOf(SADDLE, SAD_Z, SAD_TOP - SAD_Z, P, 3, 0.5), { tone: "mid" }) + Dots(k.corners(SADDLE, 4).map(([x, y]) => at([x, y, SAD_TOP])), { size: 0.42 }), {
  shapes: [record(A.slab(SADDLE, SAD_Z, SAD_TOP - SAD_Z, { name: "motor.saddle", seated: true, cut: [HOUSING] }))], name: "motor.saddle",
});

// ===== 電控模組（整組往上抬）=====
const EX0 = ds("elec");
const EZ0 = SAD_TOP + dz("elec");
const COOL = { x: -38 + EX0, y: -15, w: 76, d: 30, r: 1.5 };
put("elec", [EX0, 0, EZ0 + 1.5], S(k.slabOf(COOL, EZ0, 3, P, 3, 0.4), { tone: "lo" }), { shapes: [record(A.slab(COOL, EZ0, 3, { name: "elec.coldplate" }))], name: "elec.coldplate" });
const E0 = EZ0 + 3;
const INV = { x: -36 + EX0, y: -13, w: 30, d: 26, r: 1.5 };
put("elec", [EX0 - 21, 0, E0 + 7], S(k.slabOf(INV, E0, 13, P, 3, 0.6), { tone: "mid" }) + Ln(k.sideSeam(INV, E0 + 5, P, 3), { tone: "faint" }), { shapes: [record(A.slab(INV, E0, 13, { name: "elec.inverter" }))], name: "elec.inverter" });
const DCM = { x: -32 + EX0, y: -9, w: 22, d: 18, r: 1 };
put("elec", [EX0 - 21, 0, E0 + 14.5], S(k.slabOf(DCM, E0 + 13, 2.4, P, 2, 0.3), { tone: "hi" }) + Dots(k.dotGrid(DCM.x + 4, DCM.y + 4, 5, 3, 3.4, E0 + 15.4, P), { size: 0.35, tone: "lo" }), { shapes: [record(A.slab(DCM, E0 + 13, 2.4, { name: "elec.control" }))], name: "elec.control" });
for (const [x, y] of [[6 + EX0, -6.5], [18 + EX0, -6.5], [6 + EX0, 6.5], [18 + EX0, 6.5]].sort((a, b) => k.depthOf([a[0], a[1], 0], P) - k.depthOf([b[0], b[1], 0], P))) {
  put("elec", [x, y, E0 + 9], S(k.cylinder(x, y, 5, E0, 17, P, 28, 0.5), { tone: "hi" }) + Ln(k.sideArc(x, y, 5, E0 + 14, P, 16), { tone: "faint" }) + Ln(k.ring(x, y, 2.2, E0 + 17, P, 16), { tone: "lo" }), {
    shapes: [record(A.cylinder(x, y, 5, E0, 17, { name: "elec.capacitor" }))], name: R.nameFor("elec.capacitor"),
  });
}
const SOFT = { x: 27 + EX0, y: -13, w: 10, d: 26, r: 1.2 };
put("elec", [EX0 + 32, 0, E0 + 5], S(k.slabOf(SOFT, E0, 10, P, 3, 0.5), { tone: "mid" }) + Ln([E0 + 3, E0 + 6].map((z) => k.sideSeam(SOFT, z, P, 3)).join(""), { tone: "faint" }), { shapes: [record(A.slab(SOFT, E0, 10, { name: "elec.softstart" }))], name: "elec.softstart" });

// ===== 後磁浮軸承、軸向軸承、後端蓋 =====
FR("rbrg");
ringPart("rbrg", "stator", 50, 62, SHAFT, 24.9, { tone: "hi" }, { extra: Faded(G.ribsOf(F, 50, 62, 24.9, 26, P, { fade: RIBFADE, seams: true }), { tone: "lo" }) });
ringPart("rbrg", "sensor", 62, 66, SHAFT, 14, { tone: "mid" });
FR("thrust");
ringPart("thrust", "stator-a", 68, 72, SHAFT, 24.9, { tone: "mid" });
ringPart("thrust", "disc", 72, 75, SHAFT, 21, { tone: "hi" }, { extra: seam(73.5, 21) });
ringPart("thrust", "stator-b", 75, 79, SHAFT, 24.9, { tone: "mid" });
FR("cap");
ringPart("cap", "bearing-shell", 48, 88, 25, R_HOUSE, { tone: "hi" }, { inner: seam(68, R_HOUSE) });
discPart("cap", "end-cover", 88, 95, R_HOUSE + 2, { tone: "mid" }, { extra: bolts(95, R_HOUSE - 2, 16) + Ln(G.circleOf(F, 95, 12, P), { tone: "lo" }) });
discPart("cap", "boss", 95, 99, 10, { tone: "mid" });


return { R, back };
}
// ===== 兩個姿勢各自排序、輸出 =====
const poses = {};
for (const pose of ["assembled", "apart"]) {
  const { R, back } = build(pose === "apart");
  A.settle(R, P);
  R.items.sort((a, b) => a.key - b.key);
  poses[pose] = { R, back };
}
const groupsOf = (R, pose) => R.items.map((item) => {
  const m = pose === "apart" ? PIECES[item.piece].move : [0, 0, 0];
  return `<g class="it" data-piece="${item.piece}" data-m="${m.map((v) => v.toFixed(1)).join(",")}">${item.svg}</g>`;
}).join("");
const unit = (v) => { const o = at([0, 0, 0]); const p = at(v); return [p[0] - o[0], p[1] - o[1]]; };
const DATA = {
  EX: unit([1, 0, 0]), EY: unit([0, 1, 0]), EZ: unit([0, 0, 1]),
  pieces: Object.fromEntries(Object.entries(PIECES).map(([id, p]) => [id, { name: p.name, say: p.say }])),
  stagger: STAGGER, order: LEGEND,
};
const LABEL = "磁浮離心壓縮機的示意爆炸圖：底座與兩個鞍座上放著壓縮機。前端是入口導葉組、壓縮段殼體與兩段離心葉輪，中段是永磁同步馬達與馬達殼，上方是變頻器、電容、緩啟動與數位控制模組，後端是磁浮徑向軸承、軸向軸承與後端蓋，中間貫穿的是唯一運動件：主軸與永磁轉子。";
const svg = `<svg xmlns="http://www.w3.org/2000/svg" class="iso-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${LABEL}"><g class="cz-back">${poses.assembled.back.join("")}</g><g class="cz-pose cz-assembled">${groupsOf(poses.assembled.R, "assembled")}</g><g class="cz-pose cz-apart">${groupsOf(poses.apart.R, "apart")}</g></svg>`;
const PARTS = LEGEND.map((id, i) => `<button type="button" class="cz-part" data-part="${id}"><span class="cz-num">${String(i + 1).padStart(2, "0")}</span>${PIECES[id].name}</button>`).join("");
const CSS = readFileSync(join(HERE, "compressor.css"), "utf8");
const LIVE = readFileSync(join(HERE, "compressor_live.js"), "utf8").replace("__DATA__", JSON.stringify(DATA));
const corners = `<div class="iso-plate-corners" aria-hidden="true"><span class="iso-plate-corner" data-corner="fig">Fig 1</span><span class="iso-plate-corner" data-corner="title">磁浮離心壓縮機 · 構造示意</span><span class="iso-plate-corner" data-corner="hint">滑鼠移到機器上拆開，指著零件看名稱</span><span class="iso-plate-corner" data-corner="readout" data-readout>組裝完成 · 無油運轉</span></div>`;
const stage = `<div class="cz-stage" tabindex="0" role="slider" aria-label="磁浮離心壓縮機。滑鼠移入或按空白鍵拆開，方向鍵逐一選零件，Esc 組回。" aria-valuemin="0" aria-valuemax="${LEGEND.length}" aria-valuenow="0" aria-valuetext="組裝完成">${svg}</div>`;
const caption = readFileSync(join(HERE, "compressor_caption.html"), "utf8");
const body = `<header class="cz-top"><a href="hub.html">← 儀表板總覽</a><span>中創園區 · 空調主機房設備拆解</span></header><figure class="iso-figure cz"><div class="iso-plate">${corners}${stage}<div class="cz-controls"><button type="button" class="cz-toggle" data-toggle>拆開</button><span class="cz-live" aria-live="polite" data-live></span></div></div><figcaption class="iso-legend"><span class="cz-parts-list">${PARTS}</span>${caption}</figcaption></figure>`;
let page = k.pageHtml({ title: "CHU-2 磁浮壓縮機構造（互動爆炸圖）", theme: "dark", body: `<style>${CSS}</style>${body}`, script: LIVE, width: 1020 });
page = page.replace('<html lang="en">', '<html lang="zh-TW">');
writeFileSync(OUT, page);
console.log("wrote", OUT, `${(page.length / 1024).toFixed(0)} KB`, `assembled ${poses.assembled.R.items.length} items, apart ${poses.apart.R.items.length} items`);
if (process.argv.includes("--audit")) {
  let bad = 0;
  for (const pose of ["assembled", "apart"]) {
    const res = A.audit(poses[pose].R, P, {});
    const n = A.failures(res);
    console.log(`--- ${pose}: ${n} problems`);
    if (n) console.log(A.report(res, { limit: 3000 }));
    bad += n;
  }
  if (bad) process.exitCode = 1; else console.log("audit passed");
}
