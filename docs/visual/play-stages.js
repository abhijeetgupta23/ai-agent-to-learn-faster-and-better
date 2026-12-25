// What moves in a scene (#242): six ways a decision can change the thing being learned.
// Each stage draws any state between `from` and `to`; k runs 0 to 1. No topic is named here, and the
// picture has to tell what happened with every word hidden, so meaning is never in the labels alone.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./shop-art.js"), require("./people.js"));
  else root.Stages = factory(SHOP_ART, People);
})(typeof window !== "undefined" ? window : globalThis, function (ART, People) {
  "use strict";
  const { escape, clamp, lerp, n1 } = People;
  const L = 350, R = 818, MID = (L + R) / 2, FLOOR = 400; // the space between the two people
  const INK = "#1C2523", PALE = "#F3EDE1", WOOD = "#8A5F3C", WOOD_D = "#6B482D", KIND = ["#F3EDE1", "#E8794A", "#7FB7C9", "#E8B35A"];
  const ease = k => { const t = clamp(k, 0, 1); return t * t * (3 - 2 * t); };
  const part = (k, a, b) => ease((k - a) / (b - a));
  const rect = (x, y, w, h, fill, more = "") => `<rect x="${n1(x)}" y="${n1(y)}" width="${n1(w)}" height="${n1(h)}" fill="${fill}" ${more}/>`;
  // Text that always fits its width; `big` is the phone's scale.
  function label(x, y, text, room, o) {
    if (o.mute) return "";
    const size = Math.min((o.size || 20) * (o.big ? 1.45 : 1), room / (String(text).length * 0.53));
    return `<text x="${n1(x)}" y="${n1(y)}" text-anchor="middle" font-size="${n1(size)}" font-weight="600" fill="${o.fill || PALE}">${escape(text)}</text>`;
  }
  // One drawn thing. Kinds differ in shape as well as colour.
  function token(x, y, kind, s = 13) {
    const at = `transform="translate(${n1(x)} ${n1(y)})"`;
    return kind % 2 ? `<circle ${at} r="${s}" fill="${KIND[kind]}"/>` : `<rect ${at} x="${-s}" y="${-s}" width="${2 * s}" height="${2 * s}" fill="${KIND[kind]}"/>`;
  }

  // ---- piles: things move between places ----
  const slot = (cx, i) => [cx - 51 + (i % 4) * 34, FLOOR - 40 - Math.floor(i / 4) * 32];
  function piles(st, from, to, k, o) {
    const n = st.places.length, wide = (R - L) / n, cx = i => L + wide * (i + 0.5);
    const seat = state => { const all = []; state.forEach((counts, p) => { let i = 0; counts.forEach((c, kind) => { for (let j = 0; j < c; j++) all.push({ p, kind, i: i++ }); }); }); return all; };
    const a = seat(from), b = seat(to), pairs = [];
    // Whatever can stay in its place stays; only the rest travels.
    a.forEach(t => { const j = b.findIndex(u => !u.used && u.kind === t.kind && u.p === t.p); if (j >= 0) { b[j].used = true; pairs.push([t, b[j]]); t.used = true; } });
    a.filter(t => !t.used).forEach(t => { const u = b.find(x => !x.used && x.kind === t.kind); if (u) { u.used = true; pairs.push([t, u, true]); } });
    let out = "", trip = 0;
    const trips = pairs.filter(p => p[2]).length || 1;
    st.places.forEach((name, i) => { out += `<path d="M${n1(cx(i) - 78)} ${FLOOR - 118}V${FLOOR - 14}H${n1(cx(i) + 78)}V${FLOOR - 118}" fill="#1A2830" stroke="${WOOD}" stroke-width="9"/>` + label(cx(i), FLOOR + 24, name, wide - 8, o); });
    pairs.sort((x, y) => (x[2] ? 1 : 0) - (y[2] ? 1 : 0)).forEach(([t, u, moves]) => {
      const start = moves ? 0.55 * (trip++ / trips) : 0, q = moves ? part(k, start, start + 0.45) : part(k, 0, 0.6), [x0, y0] = slot(cx(t.p), t.i), [x1, y1] = slot(cx(u.p), u.i);
      out += token(lerp(x0, x1, q), lerp(y0, y1, q) - (moves ? Math.sin(Math.PI * q) * 120 : 0), t.kind);
    });
    st.things.forEach((name, i) => { const x = L + (R - L) / st.things.length * (i + 0.5); out += o.mute ? "" : token(x, 116, i, 9) + label(x, 154, name, (R - L) / st.things.length - 12, o); });
    return out;
  }

  // ---- links: how strongly one thing takes from others ----
  function links(st, from, to, k, o) {
    const n = st.others.length, wide = (R - L) / n, cy = 326, q = part(k, 0, 0.55), w = st.others.map((_, i) => lerp(from[i], to[i], q)), sum = w.reduce((a, b) => a + b, 0);
    let out = "";
    st.others.forEach((name, i) => {
      const x = L + wide * (i + 0.5), y = 172;
      if (w[i] > 0.05) {
        out += `<path d="M${n1(x)} ${y}L${MID} ${cy}" stroke="${KIND[i]}" stroke-width="${n1(w[i] * 6)}" opacity=".55"/>`;
        // What is taken travels down the line: more of it where the link is strong.
        for (let j = 0; j < Math.round(to[i]); j++) { const p = part(k, 0.35 + j * 0.09, 0.75 + j * 0.05); if (p > 0 && p < 1) out += token(lerp(x, MID, p), lerp(y, cy, p), i, 9); }
      }
      const s = 1 + w[i] * 0.03, half = Math.min(54, wide / 2 - 12);
      out += `<g transform="translate(${n1(x)} ${y}) scale(${n1(s * 100) / 100})">${rect(-half, -26, 2 * half, 52, KIND[i])}${label(0, 7, name, 2 * half - 8, { ...o, fill: INK })}</g>`;
    });
    out += rect(MID - 96, cy - 32, 192, 78, PALE) + label(MID, cy - 4, st.center, 176, { ...o, fill: INK });
    let x = MID - 84;
    if (sum > 0.05) w.forEach((v, i) => { const part = 168 * v / sum; out += rect(x, cy + 10, part, 24, i ? KIND[i] : "#B9AE98"); x += part; });
    return out + rect(MID - 60, cy + 46, 12, FLOOR - cy - 46, WOOD_D) + rect(MID + 48, cy + 46, 12, FLOOR - cy - 46, WOOD_D);
  }

  // ---- gate: what gets through, and what that does behind it ----
  function gate(st, from, to, k, o) {
    const n = st.items.length, gx = 560, each = 0.7 / n;
    let out = rect(L - 6, 334, R - L + 24, 12, WOOD) + rect(L + 10, 346, 10, 54, WOOD_D) + rect(R - 16, 346, 10, 54, WOOD_D), hurt = 0, lift = 0;
    st.items.forEach((it, i) => { const q = part(k, i * each, i * each + 0.36); if (to[i]) { lift = Math.max(lift, Math.sin(Math.PI * clamp(q, 0, 1))); if (it.harmful) hurt = Math.max(hurt, part(k, i * each + 0.3, i * each + 0.5)); } });
    // The store behind the gate: whole, or knocked over.
    for (let i = 0; i < 9; i++) {
      const col = i % 3, row = Math.floor(i / 3), x = 730 + col * 30, y = 320 - row * 28, fall = hurt * (row > 0 || col === 0 ? 1 : 0.35), fy = lerp(y, i % 2 ? 388 : 320, fall);
      out += `<g transform="translate(${n1(x + fall * (i * 17 % 50 - 34))} ${n1(fy)}) rotate(${n1(fall * (i * 47 % 120 - 60))})">${rect(-13, -13, 26, 26, "#E8B35A")}</g>`;
    }
    out += label(760, 240, st.store, 130, o);
    st.items.forEach((it, i) => {
      const q = part(k, i * each, i * each + 0.36), home = gx - 58 - (n - 1 - i) * 4, x0 = L + 44 + (n - 1 - i) * 0, y0 = 306 - (n - 1 - i) * 50;
      let x, y, turn = 0;
      if (to[i]) { x = lerp(x0, it.harmful ? 724 : 628, q); y = lerp(y0, 306, Math.min(1, q * 3)) - (it.harmful ? 0 : 44 * to.slice(0, i).filter((v, j) => v && !st.items[j].harmful).length * q); }
      else { const hit = Math.sin(Math.PI * q); x = lerp(x0, home, hit); y = lerp(y0, 306, hit); turn = -14 * hit; if (q >= 1) { x = x0; y = y0; turn = -8; } }
      out += `<g transform="translate(${n1(x)} ${n1(y)}) rotate(${n1(turn)})">${rect(-46, -20, 92, 40, PALE)}${label(0, 7, it.name, 84, { ...o, size: 18, fill: INK })}</g>`;
    });
    return out + rect(gx - 7, 196, 14, 138, ART.sign) + `<g transform="translate(${gx} ${n1(-92 * lift)})">${rect(-16, 262, 32, 72, "#C9D3D6")}${rect(-16, 276, 32, 8, "#7A2A20")}${rect(-16, 300, 32, 8, "#7A2A20")}</g>` + rect(gx - 58, 170, 116, 34, ART.sign) + label(gx, 194, st.gate, 108, { ...o, size: 18 });
  }

  // ---- levels: amounts rise and fall ----
  function levels(st, from, to, k, o) {
    const n = st.names.length, wide = (R - L) / n, top = 160, h = FLOOR - 14 - top;
    return st.names.map((name, i) => {
      const x = L + wide * (i + 0.5), v = lerp(from[i], to[i], part(k, 0.08 * i, 0.7 + 0.08 * i)), y = FLOOR - 14 - h * v / 10, was = FLOOR - 14 - h * from[i] / 10;
      return rect(x - 48, top, 96, h, "#1A2830") + rect(x - 48, y, 96, FLOOR - 14 - y, KIND[(i + 1) % 4]) + (k > 0.02 && from[i] !== to[i] ? `<path d="M${n1(x - 60)} ${n1(was)}H${n1(x + 60)}" stroke="${PALE}" stroke-width="3" stroke-dasharray="7 6"/>` : "")
        + `<path d="M${n1(x - 52)} ${top}V${FLOOR - 10}H${n1(x + 52)}V${top}" fill="none" stroke="${ART.sign}" stroke-width="8"/>` + label(x, FLOOR + 24, name, wide - 8, o);
    }).join("");
  }

  // ---- bridge: steps that hold, or a gap where one is missing. The learner walks it (see `actors`) ----
  const span = st => (R - L) / st.steps.length;
  function bridge(st, from, to, k, o) {
    const w = span(st), y = 401;
    let out = rect(L, 400, R - L, 80, "#0E171C");
    st.steps.forEach((name, i) => { // laid from the learner's side, right to left
      const x = R - w * (i + 1), q = part(k, i * 0.07, 0.12 + i * 0.07), laid = to[i] && q > 0, mid = x + w / 2;
      if (laid) out += `<g opacity="${n1(q * 10) / 10}">${rect(x + 3, y - 60 * (1 - q), w - 6, 14, WOOD)}</g>`;
      else out += `<path d="M${n1(x + 6)} ${y + 7}H${n1(x + w - 6)}" stroke="${ART.sign}" stroke-width="3" stroke-dasharray="6 7"/>`;
      // Its sign: solid when the step is there, an empty frame when it isn't.
      out += (laid ? `<path d="M${n1(mid)} 180V400" stroke="${ART.sign}" stroke-width="5"/>` : "") + rect(mid - w / 2 + 6, 128, w - 12, 54, laid ? KIND[3] : "none", laid ? "" : `stroke="${ART.sign}" stroke-width="3" stroke-dasharray="8 7"`)
        + (k > 0.02 ? label(mid, 162, name, w - 24, { ...o, fill: laid ? INK : PALE }) : ""); // unnamed until the choice: the steps would give it away
    });
    return out;
  }

  // ---- bond: nothing on the floor between two people but the distance ----
  const bond = () => "";
  const MOOD = {
    open: { na: 14, nf: -6, lean: 2 }, happy: { smile: 1, head: -4, na: 24, nf: 40, lean: 4 }, thinking: { na: 14, nf: 128, head: 8, brow: -0.4 },
    closed: { na: 34, nf: 96, fa: 30, ff: 92, lean: -5, head: -4, brow: 0.7 }, angry: { na: 74, nf: 34, lean: 9, head: 5, brow: 1.2 }, sad: { na: -4, nf: 6, fa: -4, ff: 6, head: 24, lean: 6, brow: -1 },
  };
  const near = d => lerp(720, 214, (d - 1) / 4); // 1 close to 5 far

  const DRAW = { piles, links, gate, levels, bridge, bond };
  const begin = st => st.kind === "gate" ? st.items.map(() => false) : st.kind === "bridge" ? st.steps.map(() => false) : st.start;
  // Words hidden, does the picture differ? The same numbers the page draws from, so it can't pass on text.
  function change(kind, a, b) {
    const d = (x, y) => Array.isArray(x) ? x.reduce((s, v, i) => s + d(v, y[i]), 0) : Math.abs(Number(x) - Number(y));
    if (kind === "bond") return Math.abs(a.distance - b.distance) + (a.mood !== b.mood ? 1 : 0);
    return d(a, b);
  }
  const draw = (st, from, to, k, o = {}) => DRAW[st.kind](st, from, to, k, o);
  // Where the walker has got to on the bridge: { x, fall 0..1, across }
  function crossing(st, to) {
    const w = span(st), gap = to.findIndex(v => !v);
    return gap < 0 ? { x: L - 40, across: true } : { x: R - w * (gap + 0.35), across: false };
  }
  return { KINDS: Object.keys(DRAW), MOODS: Object.keys(MOOD), MOOD, begin, change, draw, near, crossing };
});
