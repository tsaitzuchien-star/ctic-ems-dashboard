const D = __DATA__;
const root = document.querySelector(".cz");
const stage = root.querySelector(".cz-stage");
const asm = stage.querySelector(".cz-assembled");
const apt = stage.querySelector(".cz-apart");
const readout = root.querySelector("[data-readout]");
const live = root.querySelector("[data-live]");
const toggle = root.querySelector("[data-toggle]");
const buttons = [...root.querySelectorAll(".cz-part")];
const still = matchMedia("(prefers-reduced-motion: reduce)");
const DRIFT = 0.1; // 拆開時各組件從「往原位退 10%」的地方滑到定位
const SPRING = { stagger: 0.045, stiffness: 64, damping: 14.2, substeps: 4 };

const nodes = [...apt.querySelectorAll(".it")].map((el) => ({ el, piece: el.dataset.piece, m: el.dataset.m.split(",").map(Number), shown: "" }));
const IDS = Object.keys(D.pieces);
const st = Object.fromEntries(IDS.map((id) => [id, { x: 0, v: 0, target: 0, at: 0 }]));
const fade = { x: 0, v: 0, target: 0, at: 0 };
let clock = 0, apart = false, selected = null, running = false, last = 0, leaveTimer = 0;

const say = (t) => { if (readout.textContent !== t) readout.textContent = t; };
function words() {
  if (selected) return say(D.pieces[selected].say);
  const moving = Math.abs(fade.x - fade.target) > 0.02;
  say(moving ? (apart ? "拆開中…" : "組回中…") : apart ? `拆開 · ${D.order.length} 組零件` : "組裝完成 · 無油運轉");
}
function describe() {
  const t = selected ? D.pieces[selected].name : apart ? `拆開，共 ${D.order.length} 組零件` : "組裝完成";
  stage.setAttribute("aria-valuetext", t);
  live.textContent = t;
}
function setApart(on) {
  if (apart === on) return;
  apart = on;
  toggle.textContent = on ? "組回" : "拆開";
  fade.target = on ? 1 : 0; fade.at = clock;
  D.stagger.forEach((id, i) => { st[id].target = on ? 1 : 0; st[id].at = clock + (on && !still.matches ? 0.08 + i * SPRING.stagger : 0); });
  stage.toggleAttribute("data-apart", on);
  describe();
  run();
}
function select(id) {
  if (id === "stand") id = null;
  if (selected === id) return;
  selected = id;
  for (const n of nodes) n.el.toggleAttribute("data-on", n.piece === id);
  stage.toggleAttribute("data-focus", !!id);
  buttons.forEach((b) => b.toggleAttribute("data-on", b.dataset.part === id));
  stage.setAttribute("aria-valuenow", String(id ? D.order.indexOf(id) + 1 : 0));
  describe();
  words();
}
function step(p, dt) {
  if (clock < p.at) return true;
  if (still.matches) { p.x = p.target; p.v = 0; return false; }
  for (let i = 0; i < SPRING.substeps; i++) {
    const h = dt / SPRING.substeps;
    p.v += ((p.target - p.x) * SPRING.stiffness - p.v * SPRING.damping) * h;
    p.x += p.v * h;
  }
  if (Math.abs(p.target - p.x) < 2e-4 && Math.abs(p.v) < 2e-4) { p.x = p.target; p.v = 0; return false; }
  return true;
}
function place() {
  const f = Math.min(1, Math.max(0, fade.x));
  asm.style.opacity = (1 - f).toFixed(3);
  apt.style.opacity = f.toFixed(3);
  asm.style.visibility = f > 0.999 ? "hidden" : "visible";
  apt.style.visibility = f < 0.001 ? "hidden" : "visible";
  for (const n of nodes) {
    const back = (1 - st[n.piece].x) * DRIFT; // 0 = 定位
    const tx = -(D.EX[0] * n.m[0] + D.EY[0] * n.m[1] + D.EZ[0] * n.m[2]) * back;
    const ty = -(D.EX[1] * n.m[0] + D.EY[1] * n.m[1] + D.EZ[1] * n.m[2]) * back;
    const t = Math.abs(tx) + Math.abs(ty) < 0.01 ? "" : `translate(${tx.toFixed(2)} ${ty.toFixed(2)})`;
    if (t !== n.shown) { n.shown = t; t ? n.el.setAttribute("transform", t) : n.el.removeAttribute("transform"); }
  }
}
function tick(now) {
  const dt = Math.min(0.05, (now - last) / 1000 || 0.016);
  last = now; clock += dt;
  let busy = step(fade, dt);
  for (const id of IDS) busy = step(st[id], dt) || busy;
  place(); words();
  if (busy) requestAnimationFrame(tick); else running = false;
}
function run() { if (running) return; running = true; last = performance.now(); requestAnimationFrame(tick); }

stage.addEventListener("pointerenter", () => { clearTimeout(leaveTimer); setApart(true); });
stage.addEventListener("pointerleave", () => { leaveTimer = setTimeout(() => { select(null); setApart(false); }, 700); });
stage.addEventListener("pointermove", (e) => {
  if (!apart) return;
  const g = e.target.closest && e.target.closest(".cz-apart .it");
  select(g ? g.dataset.piece : null);
});
toggle.addEventListener("click", () => { select(null); setApart(!apart); });
buttons.forEach((b) => b.addEventListener("click", () => { setApart(true); select(selected === b.dataset.part ? null : b.dataset.part); }));
stage.addEventListener("keydown", (e) => {
  if (e.key === " " || e.key === "Enter") { e.preventDefault(); select(null); setApart(!apart); }
  else if (e.key === "Escape") { select(null); setApart(false); }
  else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault(); setApart(true);
    const i = selected ? D.order.indexOf(selected) : -1;
    const n = (i + (e.key === "ArrowRight" ? 1 : -1) + D.order.length + 1) % (D.order.length + 1);
    select(n === D.order.length ? null : D.order[n]);
  }
});
place(); words();
