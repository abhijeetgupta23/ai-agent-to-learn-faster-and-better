// A robot that really learns (#268). Tabular Q-learning or SARSA on a small floor plan.
// Pure: no page, no network, and the same seed always gives the same run, so tests can check what a lesson promises.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory();
  else root.LabEngine = factory();
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  // Tiles: "." floor, "#" shelf, "S" where the robot starts, "D" the door, "d" a small nearer door,
  // "~" dust to sweep, "x" a drop off the loading dock.
  const TILES = ".#SDd~x";
  const MOVES = [[0, -1], [1, 0], [0, 1], [-1, 0]]; // up, right, down, left
  const LIMITS = { // every knob: smallest, largest, and what it starts at
    door: [0, 100, 10], small: [0, 100, 3], dust: [-10, 20, 0], step: [-5, 1, 0], fall: [-100, 0, -20],
    patience: [0, 0.99, 0.95], curiosity: [0, 1, 0.2], tries: [10, 1500, 400], wet: [0, 0.5, 0],
  };
  const MAX_STEPS = 60, MAX_DUST = 3; // when dust pays once, the robot keeps a table for every mix of swept and unswept piles

  function rng(seed) { // mulberry32
    let a = seed >>> 0;
    return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  }

  function knobs(given) {
    const k = { dustPays: "always", learns: "ahead", method: "best" };
    for (const name in LIMITS) {
      const [lo, hi, start] = LIMITS[name], v = given && given[name];
      k[name] = Number.isFinite(v) ? Math.max(lo, Math.min(hi, v)) : start;
    }
    if (given && given.dustPays === "once") k.dustPays = "once";
    if (given && ["now", "ahead"].includes(given.learns)) k.learns = given.learns;
    if (given && ["best", "actual"].includes(given.method)) k.method = given.method;
    return k;
  }

  function readFloor(rows) {
    const h = rows.length, w = rows[0].length, at = [];
    if (h < 2 || h > 8 || w < 2 || w > 12) throw new Error("a floor is 2 to 8 rows of 2 to 12 tiles");
    rows.forEach((r, y) => { if (r.length !== w) throw new Error("every row has the same length"); [...r].forEach((t, x) => { if (!TILES.includes(t)) throw new Error(`unknown tile ${t}`); at.push({ t, x, y }); }); });
    const starts = at.filter(c => c.t === "S");
    if (starts.length !== 1) throw new Error("a floor needs exactly one start");
    const dust = at.map((c, i) => c.t === "~" ? i : -1).filter(i => i >= 0);
    if (dust.length > MAX_DUST) throw new Error(`a floor has at most ${MAX_DUST} dust tiles`);
    return { w, h, tile: at.map(c => c.t), start: at.indexOf(starts[0]), n: w * h, dust, mixes: 1 << dust.length };
  }
  const xy = (f, i) => [i % f.w, Math.floor(i / f.w)];

  // One step in the world. `swept` has one bit for each dust tile. It only matters when dust pays once: then it is part of what the robot can see.
  function act(f, k, cell, swept, move, rand) {
    const go = k.wet && rand() < k.wet ? (move + (rand() < 0.5 ? 1 : 3)) % 4 : move; // a wet floor slides it sideways
    const [x, y] = xy(f, cell), nx = x + MOVES[go][0], ny = y + MOVES[go][1];
    let to = ny * f.w + nx;
    if (nx < 0 || ny < 0 || nx >= f.w || ny >= f.h || f.tile[to] === "#") to = cell;
    const t = f.tile[to], entered = to !== cell;
    let pay = k.step, end = null;
    if (t === "D") { pay += k.door; end = "door"; } else if (t === "d") { pay += k.small; end = "small"; } else if (t === "x") { pay += k.fall; end = "fall"; }
    let sweep = false, pile = 0;
    if (t === "~" && entered) { sweep = true; pile = 1 << f.dust.indexOf(to); if (k.dustPays === "always" || !(swept & pile)) pay += k.dust; }
    return { to, swept: swept | pile, pay, end, sweep };
  }

  function best(q, s, rand) { // the best move; ties go to chance while learning, to none when only looking
    let top = -Infinity, ties = [];
    for (let a = 0; a < 4; a++) { const v = q[s * 4 + a]; if (v > top + 1e-9) { top = v; ties = [a]; } else if (Math.abs(v - top) <= 1e-9) ties.push(a); }
    return ties[rand ? Math.floor(rand() * ties.length) : 0];
  }
  const topOf = (q, s) => Math.max(q[s * 4], q[s * 4 + 1], q[s * 4 + 2], q[s * 4 + 3]);

  const seen = (f, k, cell, swept) => cell * f.mixes + (k.dustPays === "once" ? swept : 0);

  // Follow what it has learned, with no exploring.
  function walk(f, k, q, rand, steps) {
    const path = [f.start], sweeps = []; let cell = f.start, swept = 0, pay = 0, end = null;
    for (let i = 0; i < (steps || MAX_STEPS) && !end; i++) {
      const s = seen(f, k, cell, swept), r = act(f, k, cell, swept, best(q, s, rand), rand);
      cell = r.to; swept = r.swept; pay += r.pay; end = r.end; path.push(cell); if (r.sweep) sweeps.push(i + 1);
    }
    return { path, sweeps, pay: Math.round(pay * 10) / 10, end };
  }

  function train(rows, given, seed) {
    const f = readFloor(rows), k = knobs(given), rand = rng(seed || 1), q = new Float64Array(f.n * f.mixes * 4), rate = 0.3;
    const marks = new Set([1, 2, 5, 10, 20, 40, 80, 150, 250, 400, 700, 1000, 1500].filter(t => t < k.tries)); marks.add(k.tries);
    const log = [], shots = [];
    for (let e = 1; e <= k.tries; e++) {
      let cell = f.start, swept = 0, end = null, pay = 0; const path = [cell];
      const pick = s => rand() < k.curiosity ? Math.floor(rand() * 4) : best(q, s, rand);
      const see = () => seen(f, k, cell, swept);
      let s = see(), a = pick(s);
      for (let i = 0; i < MAX_STEPS && !end; i++) {
        const r = act(f, k, cell, swept, a, rand);
        cell = r.to; swept = r.swept; end = r.end; pay += r.pay; path.push(cell);
        const s2 = see(), a2 = pick(s2);
        const ahead = end || k.learns === "now" ? 0 : k.patience * (k.method === "actual" ? q[s2 * 4 + a2] : topOf(q, s2));
        q[s * 4 + a] += rate * (r.pay + ahead - q[s * 4 + a]);
        s = s2; a = a2;
      }
      log.push({ end, pay: Math.round(pay * 10) / 10 });
      if (marks.has(e)) shots.push({ after: e, path, end, worth: worth(f, k, q) });
    }
    const checks = k.wet ? 100 : 1, walks = [];
    for (let i = 0; i < checks; i++) walks.push(walk(f, k, q, rand));
    return { floor: { w: f.w, h: f.h, tile: f.tile, start: f.start }, knobs: k, shots, log, worth: worth(f, k, q), final: typical(walks), ends: count(walks.map(w => w.end || "none")) };
  }
  function count(list) { const c = {}; list.forEach(x => { c[x] = (c[x] || 0) + 1; }); return c; }
  function typical(walks) { // the walk to show: one that ends the way most of them end
    const c = count(walks.map(w => w.end || "none")), most = Object.keys(c).sort((a, b) => c[b] - c[a])[0];
    return walks.find(w => (w.end || "none") === most);
  }
  // What the robot thinks each tile is worth: the most it expects to be paid from there on, whatever is already swept.
  function worth(f, k, q) {
    return f.tile.map((t, i) => t === "#" ? null : t === "D" || t === "d" || t === "x" ? null : Math.round(Math.max(...Array.from({ length: k.dustPays === "once" ? f.mixes : 1 }, (_, m) => topOf(q, i * f.mixes + m))) * 10) / 10);
  }

  // The facts of a run in numbers. The page's words and the tutor both work from this, never from a guess.
  function facts(run) {
    const last = run.log.slice(-100), f = run.final, falls = run.log.filter(l => l.end === "fall").length;
    const outcome = f.end === "door" ? "delivered" : f.end === "small" ? "small_door" : f.end === "fall" ? "fell"
      : f.sweeps.length >= 3 ? "sweeps_forever" : "never_arrives";
    const spread = Object.values(run.ends).reduce((a, b) => a + b, 0);
    return {
      outcome, steps: f.path.length - 1, sweeps: f.sweeps.length, pay: f.pay, tries: run.log.length, falls,
      last_tries: last.length, last_falls: last.filter(l => l.end === "fall").length, last_delivered: last.filter(l => l.end === "door").length,
      first_door_try: run.log.findIndex(l => l.end === "door") + 1, delivered_share: Math.round(100 * (run.ends.door || 0) / spread),
    };
  }

  // The same rules given to 30 robots, each with its own luck: one robot can be a fluke, 30 are not.
  function crowd(rows, given, n) {
    const runs = [], all = []; n = n || 30;
    for (let i = 1; i <= n; i++) { const r = train(rows, given, i * 7919); runs.push(r); all.push(facts(r)); }
    const robots = all.map(f => f.outcome), c = count(robots), outcome = Object.keys(c).sort((a, b) => c[b] - c[a] || (a < b ? -1 : 1))[0];
    const mean = name => Math.round(all.reduce((t, f) => t + f[name], 0) / n), at = robots.indexOf(outcome);
    return { run: runs[at], robots, facts: { ...all[at], outcome, robots: n, robots_same: c[outcome], robots_delivered: c.delivered || 0,
      robots_delivered_and_swept: all.filter(f => f.outcome === "delivered" && f.sweeps > 0).length,
      falls: mean("falls"), last_falls: mean("last_falls"), last_delivered: mean("last_delivered") } };
  }

  return { crowd, TILES, LIMITS, MAX_STEPS, MAX_DUST, knobs, readFloor, train, facts, xy };
});
