// The people in every scene (#242): how they walk, stand, talk, and which one the learner is.
// Shared by the shop (shop.js) and the scenes the agent writes (play.js). Pure drawing: nothing is sent anywhere.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./shop-art.js"));
  else root.People = factory(SHOP_ART);
})(typeof window !== "undefined" ? window : globalThis, function (ART) {
  "use strict";

  const escape = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const OWNER_KEY = "lf_owner", NAME_MAX = 12;
  const OWNERS = ["Ponytail", "Beard", "Headscarf", "Glasses"];

  // ---- movement: planted feet, two-bone legs, arms, face. Pure functions of time ----
  const R = Math.PI / 180, clamp = (v, a, b) => Math.max(a, Math.min(b, v)), lerp = (a, b, k) => a + (b - a) * k;
  const ease = (k) => k * k * (3 - 2 * k), n1 = (v) => Math.round(v * 10) / 10;
  const REST = [28, -30]; // where the two feet stand, from the body centre
  // A walk is a list of footsteps. A foot on the ground never slides.
  function planWalk(x0, x1, t0, dur) {
    const dir = x1 >= x0 ? 1 : -1, D = Math.abs(x1 - x0), n = Math.max(3, Math.round(D / 172)), T = dur / (n + 0.6), acc = 0.45;
    const pos = (t) => { const u = clamp(t - t0, 0, dur), v = D / (dur - acc); return u < acc ? v * u * u / (2 * acc) : u > dur - acc ? D - v * (dur - u) ** 2 / (2 * acc) : v * (u - acc / 2); };
    const feet = [[{ t: -1e9, x: REST[0] }], [{ t: -1e9, x: REST[1] }]];
    for (let k = 0; k <= n; k++) {
      const f = (k + 1) % 2, land = t0 + T * (k + 0.95), last = k >= n - 1;
      feet[f].push({ t: land, x: last ? D + REST[f] : pos(land + T * 0.62) + 14, sw: T * 0.86 });
    }
    return { x0, dir, t0, end: t0 + dur + T * 0.5, pos, feet, n };
  }
  function legs(w, t) {
    if (!w || t >= w.end) return { x: w ? w.x0 + w.dir * w.pos(1e9) : 0, foot: [{ x: REST[0], y: 0, p: 0 }, { x: REST[1], y: 0, p: 0 }], swing: 0, on: 0, bob: 0 };
    const b = w.pos(t), foot = w.feet.map((s) => {
      let i = 0; while (i + 1 < s.length && t >= s[i + 1].t) i++;
      const cur = s[i], nx = s[i + 1];
      if (nx && t > nx.t - nx.sw) {
        const k = (t - nx.t + nx.sw) / nx.sw, far = Math.min(1, (nx.x - cur.x) / 260);
        return { x: lerp(cur.x, nx.x, ease(k)) - b, y: Math.sin(Math.PI * Math.pow(k, 0.8)) * 34 * far, p: k < 0.55 ? lerp(34, -4, ease(k / 0.55)) * far : lerp(-4, -17, ease((k - 0.55) / 0.45)) * far };
      }
      const since = t - cur.t, until = nx ? nx.t - nx.sw - t : 9, big = nx ? Math.min(1, (nx.x - cur.x) / 260) : 0;
      let p = i && !(nx == null) && since < 0.09 ? lerp(-17, 0, since / 0.09) : 0;
      if (until < 0.2) p = lerp(34, 0, ease(until / 0.2)) * big;
      return { x: cur.x - b, y: 0, p };
    });
    const on = clamp(Math.min((t - w.t0) / 0.35, (w.end - t) / 0.45), 0, 1), gap = foot[0].x - foot[1].x - 58;
    return { x: w.x0 + w.dir * b, foot, swing: clamp(gap / 190, -1.2, 1.2) * on, on, bob: Math.abs(gap) / 190 * 13 * on };
  }
  function leg(hx, hy, foot, P, K, back) {
    // the ankle turns about the toe when the heel lifts, about the heel when the toe lifts
    const px = foot.x + (foot.p > 0 ? 44 : -20), py = 750 - foot.y, a = foot.p * R;
    const rx = foot.x - px, ry = -36, ax = px + rx * Math.cos(a) - ry * Math.sin(a), ay = py + rx * Math.sin(a) + ry * Math.cos(a);
    const L1 = 162.5, L2 = 162.5, dx = ax - hx, dy = ay - hy, d = Math.min(Math.hypot(dx, dy), L1 + L2 - 0.5);
    const base = Math.atan2(dy, dx), bend = Math.acos(clamp((L1 * L1 + d * d - L2 * L2) / (2 * L1 * d), -1, 1)), th = base - bend;
    const kx = hx + Math.cos(th) * L1, ky = hy + Math.sin(th) * L1, sh = Math.atan2(ay - ky, ax - kx);
    const u = (x, y, ang, w) => [x - Math.sin(ang) * w, y + Math.cos(ang) * w], mid = (th + sh) / 2;
    const F = (q) => n1(q[0]) + ' ' + n1(q[1]);
    const hf = u(hx, hy, th, -34), hb = u(hx, hy, th, 34), kf = u(kx, ky, mid, -25), kb = u(kx, ky, mid, 25), af = u(ax, ay, sh, -18), ab = u(ax, ay, sh, 18);
    const c1 = u((hx + kx) / 2, (hy + ky) / 2, th, -31), c2 = u((kx + ax) / 2, (ky + ay) / 2, sh, -22), c3 = u((kx + ax) / 2, (ky + ay) / 2, sh, 25), c4 = u((hx + kx) / 2, (hy + ky) / 2, th, 31);
    const path = `M${F(hf)}Q${F(c1)} ${F(kf)}Q${F(c2)} ${F(af)}L${F(ab)}Q${F(c3)} ${F(kb)}Q${F(c4)} ${F(hb)}Z`;
    const st = K.line ? ` stroke="${K.line}" stroke-width="5" stroke-linejoin="round"` : '';
    return `<g transform="translate(${n1(ax)} ${n1(ay)}) rotate(${n1(foot.p)}) translate(-28 -714)">${P.shoe}</g><path d="${path}" fill="${P.trs}"${st}></path>` + (back && !P.trsDk ? `<path d="${path}" fill="${K.shade}" opacity="${K.so}"></path>` : '');
  }
  const POSE = { lean: 0, head: 0, na: 1, nf: 76, fa: 4, ff: 74, brow: 0, smile: 0, talk: 0, blink: 0 };
  // a: pose, walk, person, look kit. Returns svg text in body units (750 tall)
  function actor(P, K, pose, L, t) {
    const p = { ...POSE, ...pose }, br = Math.sin(t * 1.9) * 1.6, w = L.on, by = L.bob + br * 0.5;
    const lean = p.lean + 3 * w, na = lerp(p.na, -L.swing * 24, w * (1 - (p.hold || 0))), nf = lerp(p.nf, 82 - Math.max(0, -L.swing) * 12, w * (1 - (p.hold || 0)));
    const fa = lerp(p.fa, L.swing * 24, w), ff = lerp(p.ff, 82 - Math.max(0, L.swing) * 12, w);
    const st = K.line ? ` stroke="${K.line}" stroke-width="5" stroke-linejoin="round"` : '';
    const arm = (a, f, far) => `<g transform="${far ? 'translate(26 4) ' : ''}rotate(${n1(-a)} -22 150)"><g transform="translate(-4 272) rotate(${n1(f)})">${P.fore}</g>${P.up}</g>`;
    const blink = p.blink || ((t * 0.31 + 0.2) % 1) < 0.035 ? 0.12 : 1;
    const talk = p.talk ? Math.abs(Math.sin(t * 11)) * Math.abs(Math.sin(t * 4.3 + 1)) * 7 * p.talk : 0;
    const mouth = talk > 1 ? `<path d="M34 79C38 ${n1(78 - talk * 0.3)} 42 78 46 78C45 ${n1(80 + talk)} 38 ${n1(81 + talk)} 34 79Z" fill="#1C1A1A"></path>` : `<path d="M${n1(33 - p.smile * 2)} ${n1(80 - p.smile * 4)}C37 ${n1(81 + p.smile * 2)} 42 80 45 79" fill="none" stroke="#1C1A1A" stroke-width="2.6" stroke-linecap="round"></path>`;
    const face = `<g transform="translate(0 47) scale(1 ${blink}) translate(0 -47)"><path d="M22 47C27 43 33 43 37 47C34 51 27 51 22 47Z" fill="#1C1A1A"></path></g><path d="M18 37C25 32 33 32 38 36" transform="translate(0 ${n1(-Math.max(0, -p.brow) * 5)}) rotate(${n1(p.brow * 14)} 30 36)" fill="none" stroke="${P.brow}" stroke-width="4" stroke-linecap="round"></path>${mouth}`;
    let body = P.top;
    if (P.long) {
      const b = clamp(Math.min(L.foot[0].x, L.foot[1].x) + 30, -90, 0) * 0.42, f = clamp(Math.max(L.foot[0].x, L.foot[1].x) - 28, 0, 120) * 0.38;
      const d = `M-34 116C-58 124 -72 142 -72 190C-74 300 ${n1(-70 + b * 0.4)} 420 ${n1(-86 + b)} 545C-40 562 30 562 ${n1(72 + f)} 548C${n1(62 + f * 0.5)} 440 58 330 60 236C62 180 54 138 14 116C0 126 -20 126 -34 116Z`;
      body = `<path d="${d}" fill="${P.coat}"${st}></path>` + (P.dk ? '' : `<path d="M-34 116C-58 124 -72 142 -72 190C-74 300 ${n1(-70 + b * 0.4)} 420 ${n1(-86 + b)} 545C${n1(-64 + b)} 553 -46 556 -28 558C-38 420 -44 260 -30 170C-28 146 -30 130 -34 116Z" fill="${K.shade}" opacity="${K.so}"></path>`);
    }
    const up = `translate(0 ${n1(by)}) rotate(${n1(lean)} -6 390)`;
    return `<g transform="${up}">${arm(fa, ff, true)}</g>` + leg(-20, 392 + by, L.foot[1], P, K, true) + leg(8, 392 + by, L.foot[0], P, K, false)
      + `<g transform="${up}"><g transform="rotate(${n1(p.head - lean * 0.6)} -14 112) translate(0 ${n1(br * 0.4)})">${P.head}${face}${P.gl}</g>${body}${P.tee}${P.folds}${P.bag ? `<g transform="rotate(${n1(-L.swing * 5)} -34 140)">${P.bag}</g>` : ''}${arm(na, nf, false)}</g>`;
  }
  function handAt(pose, L) { // where the near hand is, in body units
    const p = { ...POSE, ...pose }, w = L.on * (1 - (p.hold || 0)), a = -lerp(p.na, -L.swing * 24, w) * R, f = lerp(p.nf, 82 - Math.max(0, -L.swing) * 12, w) * R;
    const ex = 18 * Math.cos(a) - 122 * Math.sin(a), ey = 18 * Math.sin(a) + 122 * Math.cos(a);
    let x = -22 + ex + 122 * Math.cos(a + f), y = 150 + ey + 122 * Math.sin(a + f);
    const l = (p.lean + 3 * L.on) * R, dx = x + 6, dy = y - 390; return [-6 + dx * Math.cos(l) - dy * Math.sin(l), 390 + dx * Math.sin(l) + dy * Math.cos(l) + L.bob];
  }
  const S = 0.45, GY = 82; // a person's size, and how far down the scene their head starts
  const POSES = {
    idle: { lean: 0, head: 0, na: 1, nf: 76, fa: 4, ff: 74, brow: 0, smile: 0 },
    watch: { na: 14, nf: -84, fa: 20, ff: -70, lean: -2 },
    point: { na: 84, nf: 74, fa: 30, ff: 30, head: 3, lean: 5, brow: -1 },
    cheer: { na: 122, nf: 34, fa: 138, ff: 42, head: -8, lean: -3, smile: 1, brow: -1 },
    fix: { na: 22, nf: -2, fa: 14, ff: 14, lean: 7, head: 8, brow: 0.6 },
    ask: { na: 14, nf: -6, lean: 5, head: -3 },
    shrug: { na: -8, nf: -28, fa: -5, ff: -30, head: 9, brow: -1, lean: -3 },
  };
  // One person: a walk, and joints that chase their targets like springs.
  class Person {
    constructor(x, dir) { this.home = x; this.walk = null; this.cur = { ...POSES.idle, dir, bubble: 0 }; this.goal = { ...this.cur }; this.speed = {}; this.hold = 0; this.talk = 0; this.line = ["", ""]; }
    pose(name, more) { Object.assign(this.goal, POSES.idle, POSES[name], more); }
    go(x, now, seconds) { const from = this.x(now); this.goal.dir = this.cur.dir = x >= from ? 1 : -1; this.walk = planWalk(from / S, x / S, now, seconds); this.home = x; }
    put(x, dir) { this.walk = null; this.home = x; this.goal.dir = this.cur.dir = dir; }
    x(now) { return this.walk ? legs(this.walk, now).x * S : this.home; }
    step(dt) {
      for (const k in this.goal) {
        const w = k === "bubble" ? 20 : k === "dir" ? 17 : k === "head" ? 9 : 12, z = k === "dir" ? 1 : 0.72, v = this.speed[k] || 0;
        this.speed[k] = v + (w * w * (this.goal[k] - this.cur[k]) - 2 * z * w * v) * dt;
        this.cur[k] += this.speed[k] * dt;
      }
    }
    draw(art, now) {
      const d = Math.abs(this.cur.dir) < 0.12 ? 0.12 : this.cur.dir;
      return `<g transform="translate(${n1(this.x(now))} ${GY}) scale(${n1(d * S * 1000) / 1000} ${S})">${actor(art, ART, { ...this.cur, talk: this.talk, hold: this.hold }, legs(this.walk, now), now)}</g>`;
    }
  }
  function bubble(x, y, [a, b], k, flip, big) {
    if (k < 0.02) return "";
    const f = big ? 1.5 : 1, w = (Math.max(a.length * 10.8, (b || "").length * 8.9) + 34) * f, h = (b && !big ? 64 : 42) * f, x0 = flip ? x - w - 6 : x + 6;
    const d = flip ? `M${x0} ${y - h - 14}H${x0 + w}V${y - 20}L${x} ${y}L${x0 + w - 24} ${y - 14}H${x0}Z` : `M${x0} ${y - h - 14}H${x0 + w}V${y - 14}H${x0 + 24}L${x} ${y}L${x0} ${y - 20}Z`;
    return `<g transform="translate(${x} ${y}) scale(${n1(clamp(k, 0, 1.2) * 100) / 100}) translate(${-x} ${-y})"><path d="${d}" fill="${ART.bubc}"/><text x="${x0 + 16}" y="${y - h + 13 * f}" font-size="${20 * f}" font-weight="600" fill="#1C2523">${escape(a)}</text>${b && !big ? `<text x="${x0 + 16}" y="${y - h + 37}" font-size="17" fill="#1C2523">${escape(b)}</text>` : ""}</g>`;
  }

  const faceOf = p => `${p.head}<path d="M22 47C27 43 33 43 37 47C34 51 27 51 22 47Z" fill="#1C1A1A"/><path d="M18 37C25 32 33 32 38 36" fill="none" stroke="${p.brow}" stroke-width="4" stroke-linecap="round"/><path d="M33 80C37 81 42 80 45 79" fill="none" stroke="#1C1A1A" stroke-width="2.6" stroke-linecap="round"/>${p.gl}`;
  function readOwner() {
    try {
      const kept = JSON.parse(localStorage.getItem(OWNER_KEY) || "null");
      if (kept && Number.isInteger(kept.who) && OWNERS[kept.who]) return { who: kept.who, name: String(kept.name || "").slice(0, NAME_MAX) };
    } catch (e) { /* storage off: ask again next time */ }
    return null;
  }
  const still = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  return { escape, clamp, lerp, n1, R, S, GY, legs, handAt, POSES, Person, bubble, faceOf, OWNERS, OWNER_KEY, NAME_MAX, readOwner, still };
});
