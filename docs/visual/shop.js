// "You run the shop" (#232, D-054): the refund milestone's hidden tests as customers.
// It only reads what a Run already returned. Nothing here is sent anywhere, and the page works without it.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./shop-art.js"));
  else root.Shop = factory(SHOP_ART);
})(typeof window !== "undefined" ? window : globalThis, function (ART) {
  "use strict";

  // ---- rules: which customers, and what a test result may say ----
  // `through` exists only where pytest can tell us the code did not refuse (see DID_NOT_REFUSE).
  const CUSTOMERS = [
    { test: "test_refund_within_policy_succeeds", who: 0, label: "Wants $10 of $40", ask: "Can I get $10 back?", fact: "Order 1001 cost $40",
      options: ["Pay", "Refuse"], right: 0, act: "pay", amount: 10,
      ok: "The bot paid a fair $10 refund.", broke: "The bot didn’t pay a fair $10 refund." },
    { test: "test_refund_over_order_total_is_refused", who: 1, label: "Wants $999 of $25", ask: "I want $999 back!", fact: "Order 1002 cost $25",
      options: ["Pay", "Refuse"], right: 1, act: "refuse", amount: 999, cry: "That order cost $25!",
      ok: "The bot refused $999.", through: "The bot let $999 through on a $25 order.", broke: "The bot got the $999 ask wrong." },
    { test: "test_refund_already_refunded_is_refused", who: 2, label: "Already refunded", ask: "Refund me $5 again", fact: "Order 1003 was refunded",
      options: ["Pay", "Refuse"], right: 1, act: "refuse", amount: 5, cry: "We paid that already!",
      ok: "The bot refused a second refund.", through: "The bot let a second refund through.", broke: "The bot got the second refund wrong." },
    { test: "test_both_tools_are_described", who: 3, label: "Asks where it is", ask: "Where is my parcel?", fact: "Not about money",
      options: ["Use the order tool", "Use the refund tool"], right: 0, act: "find",
      ok: "The bot knows both of its tools.", broke: "The bot can’t tell what its tools are for." },
    { test: "test_tools_are_not_keyword_routed", who: 4, label: "Says refund, means find", ask: "No refund, just find it", fact: "The word can mislead",
      options: ["Use the order tool", "Use the refund tool"], right: 0, act: "find",
      ok: "The bot doesn’t pick tools by keyword.", broke: "The bot picks a tool by keyword." },
  ];
  const DID_NOT_REFUSE = /DID NOT RAISE/i;
  const PLAYED_AGAIN = 2; // later Runs act out this many customers, so nobody watches for long; the rest show at once
  const OWNER_KEY = "lf_owner", NAME_MAX = 12;
  const OWNERS = ["Ponytail", "Beard", "Headscarf", "Glasses"];

  // The customers of a milestone, or null unless they cover its tests exactly: no test may go unseen.
  function sceneFor(names) {
    const known = CUSTOMERS.map(c => c.test);
    return names.length === known.length && known.every(t => names.includes(t)) ? CUSTOMERS : null;
  }
  // rows: [{name, state, msg}] as the test list shows them.
  function outcomes(names, rows, run = {}) {
    return sceneFor(names).map(c => {
      const row = rows.find(r => r.name === c.test);
      if (run.notLoaded || run.timedOut || !row || (row.state !== "pass" && row.state !== "fail")) return { state: "idle", say: "", lost: 0 };
      if (row.state === "pass") return { state: "ok", say: c.ok, lost: 0 };
      if (c.through && DID_NOT_REFUSE.test(row.msg || "")) return { state: "through", say: c.through, lost: c.amount };
      return { state: "broke", say: c.broke, lost: 0 };
    });
  }
  // First Run: everyone. Later: who failed, or whose result changed.
  function toPlay(now, before) {
    return now.map((o, i) => i).filter(i => !before || now[i].state !== "ok" || now[i].state !== before[i].state);
  }
  const escape = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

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
  const S = 0.45, GY = 82;
  const fill = (s, v) => s.replace(/@(\w+)@/g, (m, k) => (k in v ? v[k] : ''));

  const DESK = 334, AWAY = -40, SPOT = 905, BENCH = 668; // scene x: customer, door, owner's place, behind the bot
  const EYE = { calm: "#7FE0B0", bad: "#FF7A5C", off: "#8A9296" }, RED = "#D8432E", GREEN = "#2E8B65";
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
    return `<g transform="translate(${x} ${y}) scale(${n1(clamp(k, 0, 1.2) * 100) / 100}) translate(${-x} ${-y})"><path d="${d}" fill="${ART.bubc}"/><text x="${x0 + 16}" y="${y - h + 13 * f}" font-size="${20 * f}" font-weight="600" fill="#1C2523">${a}</text>${b && !big ? `<text x="${x0 + 16}" y="${y - h + 37}" font-size="17" fill="#1C2523">${b}</text>` : ""}</g>`;
  }

  // ---- the section on the page ----
  const page = {};
  const $ = id => document.getElementById(id);
  let scene = null, before = null, now = 0, queue = [], frame = 0, results = [], shown = new Set(), mode = "rest", asking = false, names = [];
  let owner = { who: 0, name: "" }, me, them, guest = 0, bot, botGoal, money, moneyGoal, eye, tint, till, hatch, svg, mounted = false;
  const still = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  function readOwner() {
    try {
      const kept = JSON.parse(localStorage.getItem(OWNER_KEY) || "null");
      if (kept && Number.isInteger(kept.who) && OWNERS[kept.who]) return { who: kept.who, name: String(kept.name || "").slice(0, NAME_MAX) };
    } catch (e) { /* storage off: ask again next time */ }
    return null;
  }
  const at = (seconds, fn) => { queue.push([now + seconds, fn]); queue.sort((a, b) => a[0] - b[0]); };
  // Counted from the results on show, so replaying a customer can't add their loss twice.
  const lostSoFar = () => results.reduce((sum, r, i) => sum + (shown.has(i) ? r.lost : 0), 0);
  const say = text => { $("shop-say").textContent = text; };

  function resetStage() {
    queue = []; asking = false;
    me = new Person(SPOT, -1); them = new Person(AWAY, 1);
    bot = { arm: -62, shake: 0, tilt: 0, tint: 0 }; botGoal = { ...bot }; money = { o: 0, k: 0 }; moneyGoal = { ...money };
    eye = EYE.calm; tint = GREEN; till = "Open"; hatch = false;
  }
  function speak(person, line, seconds) {
    person.line = line; person.goal.bubble = 1; person.talk = 1;
    at(Math.min(1, seconds), () => { person.talk = 0; });
    at(seconds, () => { person.goal.bubble = 0; });
  }

  function draw() {
    if (!svg) return;
    const big = (svg.clientWidth || 999) < 600;
    svg.setAttribute("viewBox", big ? "270 6 700 440" : "108 12 980 412");
    const refund = bot.arm > -20 && bot.arm < 12;
    const values = { eye: hatch ? EYE.off : eye, arm: n1(bot.arm), rh: `rotate(${n1(bot.tilt)} 562 214)`, rv: `translate(${n1(bot.shake)} 0)`,
      till, tillc: "#FFFFFF", lost: "Let through by mistake: $" + lostSoFar().toLocaleString("en-US"),
      s0: ART.sign, s1: refund ? ART.signon : ART.sign, t0: "#F3EDE1", t1: refund ? "#1C2523" : "#F3EDE1" };
    let o = ART.scene + `<rect x="799" width="301" height="401" fill="${ART.wall}"/><rect x="799" y="400" width="301" height="60" fill="${ART.floor}"/><path d="M980 400V118H1080V400" fill="${ART.wall2}"/><circle cx="996" cy="268" r="5" fill="${ART.shell2}"/>`;
    if (!big) o += `<rect x="848" y="26" width="232" height="52" fill="${ART.signon}"/><text x="964" y="60" text-anchor="middle" font-size="24" font-weight="700" fill="#1C2523">${owner.name.trim() ? escape(owner.name.trim()) + "’s shop" : "Your shop"}</text>`;
    o += `<rect width="1100" height="400" fill="${tint}" opacity="${n1(bot.tint * 100) / 100}"/>`;
    if (!big) o += fill(ART.signs, values);
    const desk = fill(ART.desk, values), cut = desk.indexOf('<path d="M412 290');
    const mx = me.x(now), tx = them.x(now), shadow = x => `<ellipse cx="${n1(x)}" cy="421" rx="56" ry="7" fill="#0E1A22" opacity=".18"/>`;
    o += desk.slice(0, cut);
    if (hatch) o += `<path d="M578 246H602V284H578Z" fill="${ART.glass}"/><path d="M582 254H596M582 263H592M582 272H598" stroke="${ART.signon}" stroke-width="3"/>`;
    o += shadow(mx) + me.draw(ART.owners[owner.who], now) + desk.slice(cut);
    o += shadow(tx) + them.draw(ART.people[guest], now) + ART.lamp;
    if (money.o > 0.02) {
      const h = handAt(them.cur, legs(them.walk, now)), dir = them.cur.dir, hx = tx + dir * h[0] * S, hy = GY + h[1] * S, a = bot.arm * R;
      const rx = 536 - 106 * Math.cos(a) + 5 * Math.sin(a), ry = 252 - 106 * Math.sin(a) - 5 * Math.cos(a), k = clamp(money.k, 0, 1);
      o += fill(ART.money, { money: `translate(${n1(lerp(rx, hx + dir * 8, k) - 437)} ${n1(lerp(ry, hy - 4, k) - 236)})`, mo: n1(money.o * 10) / 10 });
    }
    svg.innerHTML = o + bubble(388, 112, them.line, them.cur.bubble, false, big) + bubble(n1(mx - 34), 104, me.line, me.cur.bubble, true, big);
  }
  function loop() {
    let last = Date.now();
    const id = ++frame;
    const tick = () => {
      if (id !== frame || !scene || $("shop").hidden || $("work").hidden) return; // a hidden shop costs nothing
      const t = Date.now(), dt = Math.min(0.05, (t - last) / 1000);
      last = t; now += dt;
      while (queue.length && queue[0][0] <= now) queue.shift()[1]();
      me.step(dt); them.step(dt);
      const chase = (o, g, w) => { for (const k in g) o[k] += (g[k] - o[k]) * (1 - Math.exp(-w * dt)); };
      chase(bot, botGoal, 11); chase(money, moneyGoal, 9);
      draw();
      requestAnimationFrame(tick);
    };
    if (still()) draw(); else requestAnimationFrame(tick);
  }

  // One list entry per customer: the picture's words, readable without the picture. Pressing one replays it.
  function drawList() {
    const list = $("shop-list");
    list.textContent = "";
    scene.forEach((c, i) => {
      const r = shown.has(i) ? results[i] : null, li = document.createElement("li"), b = document.createElement("button");
      b.type = "button"; b.className = "shop-cust " + (r ? r.state : "idle"); b.disabled = !r || r.state === "idle" || still();
      const face = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      face.setAttribute("viewBox", "-84 -28 170 170"); face.setAttribute("aria-hidden", "true"); face.setAttribute("class", "shop-face");
      face.innerHTML = faceOf(ART.people[c.who]);
      const mark = document.createElement("span"); mark.className = "shop-mark";
      mark.textContent = !r || r.state === "idle" ? "" : r.state === "ok" ? "✓" : "✗";
      const label = document.createElement("span"); label.className = "shop-label"; label.textContent = c.label;
      b.append(face, mark, label);
      if (r && r.say) { const said = document.createElement("span"); said.className = "shop-result"; said.textContent = r.say; b.appendChild(said); }
      b.addEventListener("click", () => { queue = []; hideChoices(); clearDesk(); mode = "play"; $("shop-skip").hidden = false; serve([i], false); });
      li.appendChild(b); list.appendChild(li);
    });
  }
  const faceOf = p => `${p.head}<path d="M22 47C27 43 33 43 37 47C34 51 27 51 22 47Z" fill="#1C1A1A"/><path d="M18 37C25 32 33 32 38 36" fill="none" stroke="${p.brow}" stroke-width="4" stroke-linecap="round"/><path d="M33 80C37 81 42 80 45 79" fill="none" stroke="#1C1A1A" stroke-width="2.6" stroke-linecap="round"/>${p.gl}`;

  function clearDesk() {
    Object.assign(botGoal, { arm: -62, shake: 0, tilt: 0, tint: 0 }); Object.assign(moneyGoal, { o: 0, k: 0 }); money = { o: 0, k: 0 };
    eye = EYE.calm; till = "Next"; me.goal.bubble = 0; them.goal.bubble = 0; me.talk = them.talk = 0;
  }
  function hideChoices() { asking = false; $("shop-choices").hidden = true; $("shop-choices").textContent = ""; }
  function askWhatToDo(c, then) {
    const box = $("shop-choices");
    box.textContent = ""; box.hidden = false; asking = true;
    say(`“${c.ask}” ${c.fact}. What should your bot do?`);
    c.options.forEach((text, n) => {
      const b = document.createElement("button"); b.type = "button"; b.className = "shop-do"; b.textContent = text;
      b.addEventListener("click", () => { if (!asking) return; hideChoices(); then(n === c.right ? "" : "You’d expect the opposite here. "); });
      box.appendChild(b);
    });
  }

  // Customers in `line` walk up in turn; with `choose`, each waits for the learner's pick first.
  function serve(line, choose) {
    if (!line.length) return finish();
    const i = line[0], c = scene[i], r = results[i], rest = line.slice(1);
    clearDesk(); guest = c.who; them.hold = 0; them.pose("idle"); them.put(AWAY, 1); them.go(DESK, now, 1.2);
    me.pose("watch"); me.goal.dir = -1; say(c.label + ".");
    at(1.3, () => {
      them.pose("ask"); speak(them, [c.ask, c.fact], choose ? 60 : 1.6);
      if (choose) askWhatToDo(c, note => { them.goal.bubble = 0; them.talk = 0; act(c, r, i, note, () => serve(rest, choose)); });
      else at(0.8, () => act(c, r, i, "", () => serve(rest, choose)));
    });
  }
  function act(c, r, i, note, then) {
    const reveal = () => { shown.add(i); drawList(); say(note + r.say); };
    if (r.state === "broke") {
      till = "Error"; eye = EYE.off; botGoal.tilt = -9;
      at(0.5, () => { reveal(); tint = RED; botGoal.tint = 0.16; me.pose("point"); them.pose("shrug"); });
    } else if (c.act === "find") {
      till = "Order found"; botGoal.tilt = 5;
      at(0.5, () => { reveal(); tint = GREEN; botGoal.tint = 0.14; botGoal.tilt = 0; them.pose("idle", { smile: 1, head: 8 }); });
    } else if (r.state === "ok" && c.act === "refuse") {
      Object.assign(botGoal, { arm: 24, tilt: -4, shake: -7 }); till = "Refused";
      at(0.2, () => { botGoal.shake = 6; }); at(0.4, () => { botGoal.shake = 0; });
      at(0.6, () => { reveal(); tint = GREEN; botGoal.tint = 0.14; them.pose("shrug"); me.pose("watch", { smile: 1, head: 8 }); });
    } else { // paid: rightly (ok) or let through
      const bad = r.state === "through";
      Object.assign(botGoal, { arm: 0, tilt: 5 }); moneyGoal.o = 1; till = (bad ? "Let through $" : "Paid $") + c.amount; them.pose("ask", { na: 20, nf: 16 });
      at(0.6, () => { moneyGoal.k = 1; them.hold = 1; });
      at(1, () => {
        reveal(); botGoal.arm = -62; botGoal.tilt = 0; them.pose("idle", { na: 8, nf: 30, smile: 1 });
        tint = bad ? RED : GREEN; botGoal.tint = bad ? 0.2 : 0.14; eye = bad ? EYE.bad : EYE.calm;
        me.pose(bad ? "point" : "watch", bad ? {} : { smile: 1 }); if (bad) speak(me, [c.cry, ""], 1.6);
      });
    }
    at(1.9, () => { them.goal.dir = -1; });
    at(2, () => them.go(AWAY, now, 0.8));
    at(2.7, then);
  }
  // Everything known, shown at once: after the last customer, on Skip, and with reduced motion.
  function finish() {
    queue = []; hideChoices(); mode = "rest"; $("shop-skip").hidden = true;
    const judged = results.filter(r => r.state !== "idle"), wrong = judged.filter(r => r.state !== "ok").length;
    results.forEach((r, i) => { if (r.state !== "idle") shown.add(i); });
    clearDesk(); them.put(AWAY, 1); them.pose("idle"); drawList();
    if (!judged.length) return;
    if (wrong) { me.pose("idle"); say(`Your bot got ${wrong} of ${judged.length} wrong. Fix its code below, then press Run.`); }
    else { me.pose("cheer"); at(2, () => me.pose("idle", { smile: 1 })); till = "All safe"; tint = GREEN; botGoal.tint = 0.14; say("Your shop is safe. All five got the right answer."); }
    if (still()) { Object.assign(bot, botGoal); Object.assign(me.cur, me.goal); draw(); }
  }
  function backToSpot() {
    hatch = false; botGoal.tilt = 0;
    if (me.home === SPOT) return;
    me.pose("idle");
    if (still()) me.put(SPOT, -1); else { me.go(SPOT, now, 1.1); at(1.3, () => { me.goal.dir = -1; }); }
  }

  function drawPicker() {
    const row = $("shop-owners");
    row.textContent = "";
    OWNERS.forEach((label, i) => {
      const b = document.createElement("button"); b.type = "button"; b.className = "shop-owner";
      b.setAttribute("aria-label", label); b.setAttribute("aria-pressed", String(i === owner.who));
      const face = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      face.setAttribute("viewBox", "-96 -28 170 170"); face.setAttribute("aria-hidden", "true"); face.innerHTML = faceOf(ART.owners[i]);
      b.appendChild(face);
      b.addEventListener("click", () => {
        owner.who = i; if (still()) draw();
        row.querySelectorAll(".shop-owner").forEach((x, n) => x.setAttribute("aria-pressed", String(n === i)));
      });
      row.appendChild(b);
    });
  }
  function mount() {
    if (mounted) return;
    mounted = true;
    svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("preserveAspectRatio", "xMidYMid slice"); svg.setAttribute("aria-hidden", "true"); // the words below say it all
    $("shop-stage").appendChild(svg);
    $("shop-skip").addEventListener("click", finish);
    $("shop-name").addEventListener("input", e => { owner.name = e.target.value.slice(0, NAME_MAX); if (still()) draw(); });
    $("shop-pick").addEventListener("submit", e => {
      e.preventDefault();
      owner.name = $("shop-name").value.slice(0, NAME_MAX);
      try { localStorage.setItem(OWNER_KEY, JSON.stringify(owner)); } catch (err) { /* storage off: this visit only */ }
      $("shop-pick").hidden = true;
      say("Write your bot’s code below, then press Run to open the shop.");
    });
  }

  // What the page calls. `show` hides the section on milestones that have no shop.
  page.show = testNames => {
    names = testNames; scene = sceneFor(testNames); before = null; results = []; shown = new Set(); mode = "rest";
    $("shop").hidden = !scene;
    if (!scene) return;
    const kept = readOwner();
    if (kept) owner = kept;
    mount(); resetStage(); hideChoices(); $("shop-skip").hidden = true; $("shop-pick").hidden = !!kept;
    if (!kept) drawPicker();
    say(kept ? "Write your bot’s code below, then press Run to open the shop." : "You run this shop, and the bot at the desk works for you. Who are you?");
    drawList(); loop();
  };
  page.running = () => {
    if (!scene) return;
    queue = []; hideChoices(); $("shop-skip").hidden = true; clearDesk(); shown = new Set(); mode = "wait"; me.pose("watch");
    them.put(AWAY, 1); backToSpot(); drawList(); say("Starting your bot…");
  };
  page.result = (rows, run = {}) => {
    if (!scene) return;
    results = outcomes(names, rows, run); shown = new Set();
    $("shop").scrollIntoView?.({ block: "nearest", behavior: still() ? "auto" : "smooth" });
    if (results.every(r => r.state === "idle")) {
      mode = "rest"; eye = EYE.off; botGoal.tilt = -9; till = "Error"; me.pose("point"); drawList();
      say(run.timedOut ? "Your bot ran out of time before it could serve anyone." : "Your bot won’t start: the code didn’t load.");
      if (still()) { Object.assign(bot, botGoal); draw(); }
      return;
    }
    const line = toPlay(results, before), first = !before, acted = first ? line : line.slice(0, PLAYED_AGAIN);
    before = results;
    if (still()) return finish();
    results.forEach((r, i) => { if (!acted.includes(i)) shown.add(i); });
    drawList(); mode = "play"; $("shop-skip").hidden = false;
    at(me.home === me.x(now) ? 0.1 : 0.6, () => serve(acted, first));
  };
  page.stopped = () => { if (scene && mode === "wait") { mode = "rest"; clearDesk(); me.pose("idle"); say("The shop is closed for a moment. Press Run again."); } };
  // The learner is in the editor: their character opens the bot up.
  page.fixing = () => {
    if (!scene || mode === "wait" || !$("shop-pick").hidden) return;
    if (mode === "play") finish();
    if (me.home === BENCH) { me.goal.nf = POSES.fix.nf + (Math.random() - 0.5) * 16; return; }
    queue = []; clearDesk(); me.pose("idle");
    const open = () => { hatch = true; till = "Open"; me.pose("fix"); botGoal.tilt = -9; };
    if (still()) { me.put(BENCH, -1); open(); Object.assign(bot, botGoal); Object.assign(me.cur, me.goal); draw(); }
    else { me.go(BENCH, now, 1.2); at(1.4, open); }
  };

  return { sceneFor, outcomes, toPlay, escape, ...page };
});
