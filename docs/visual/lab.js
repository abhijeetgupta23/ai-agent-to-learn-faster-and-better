// "Train a robot": the page. It draws the room, plays back what the robots really did (lab-engine.js), and
// lets the tutor change the room and run it (POST /lab/tutor). The learner's place is kept on this device.
(function () {
  "use strict";
  const E = window.LabEngine, { ROOMS, KNOBS } = window.LabRooms, P = window.People, esc = P.escape;
  const $ = id => document.getElementById(id);
  const KEEP = "lf_lab", TOKEN = demoToken();
  const STILL = P.still(), W = 1000, H = 470, GRID = { x: 236, y: 22, w: 744, h: 426 };
  const PHONE = matchMedia("(max-width: 600px)"), big = n => PHONE.matches ? n * 1.55 : n; // on a phone the floor fills the width, its words grow, and the person stands below

  function demoToken() { // from the link, or the one the home page kept
    const here = new URLSearchParams(location.search).get("token") || "";
    try { if (here) localStorage.setItem("demo_token", here); return here || localStorage.getItem("demo_token") || ""; } catch (e) { return here; }
  }

  // ---- the learner's place ----
  function load() { try { return JSON.parse(localStorage.getItem(KEEP) || "null") || {}; } catch (e) { return {}; } }
  const place = Object.assign({ at: "pay", done: {}, later: {}, rules: {}, floors: {} }, load());
  function save() { try { localStorage.setItem(KEEP, JSON.stringify(place)); } catch (e) { /* storage off: this visit only */ } }

  let room, rules, floor, result = null, mine = null, guess = null, phase = "guess", missed = 0, stuck = 0, runs = 0, chat = [], lit = [], trial = null, checked = null;
  let prior = null; // the learner's own run, for the tutor to compare its experiment with
  let play = null, turnNo = 0, learner = null, lastFrame = 0;

  const pct = v => `${Math.round(v * 100)}%`;
  const plural = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
  const full = r => E.knobs(r);
  const trained = (onFloor, withRules) => ({ ...E.crowd(onFloor, withRules), floor: onFloor, rules: { ...withRules } }); // a run keeps the settings that made it

  // ---- drawing ----
  function box() {
    const h = floor.length, w = floor[0].length, s = Math.min(GRID.w / w, GRID.h / h);
    return { s, w, h, x0: GRID.x + (GRID.w - s * w) / 2, y0: GRID.y + (GRID.h - s * h) / 2 };
  }
  const mix = (a, b, k) => "#" + [1, 3, 5].map(i => Math.round(P.lerp(parseInt(a.slice(i, i + 2), 16), parseInt(b.slice(i, i + 2), 16), k)).toString(16).padStart(2, "0")).join("");
  // A tile glows by how much pay the robot expects from there: the room lights up as it learns.
  function glow(v, top, low) { return v > 0 ? mix("#2b414d", "#c98a3c", Math.min(1, Math.pow(v / (top || 1), 0.7))) : v < 0 ? mix("#2b414d", "#7a3b36", Math.min(1, v / (low || -1))) : "#2b414d"; }

  // Black or white, whichever reads better: this cut-off keeps every tile at 4.5:1 or more.
  const inkOn = c => [0.2126, 0.7152, 0.0722].reduce((sum, w, i) => { const v = parseInt(c.slice(1 + 2 * i, 3 + 2 * i), 16) / 255; return sum + w * (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); }, 0) > 0.179 ? "#000000" : "#ffffff";

  function thing(t, x, y, s, on) {
    const c = x + s / 2, m = y + s / 2, u = s / 100, tag = (words, fill) => `<text x="${c}" y="${y + s - 9 * u}" text-anchor="middle" font-size="${big(Math.max(15, 17 * u))}" font-weight="700" fill="${fill}">${esc(words)}</text>`;
    const pay = v => (v > 0 ? "+" : "") + v;
    if (t === "#") return `<g transform="translate(${x} ${y}) scale(${u})"><rect x="8" y="12" width="84" height="80" fill="#5a3e2c"/><path d="M8 40H92M8 68H92" stroke="#3e2a1e" stroke-width="6"/><rect x="16" y="20" width="20" height="18" fill="#a8764a"/><rect x="42" y="24" width="16" height="14" fill="#54707a"/><rect x="66" y="18" width="18" height="20" fill="#8b7355"/><rect x="18" y="48" width="26" height="18" fill="#54707a"/><rect x="56" y="46" width="24" height="20" fill="#a8764a"/><rect x="20" y="74" width="18" height="16" fill="#8b7355"/><rect x="50" y="76" width="30" height="14" fill="#54707a"/></g>`;
    if (t === "D" || t === "d") {
      const main = t === "D", k = main ? 1 : 0.72, fill = main ? "#3b7259" : "#54707a";
      return `<g transform="translate(${c} ${m - 8 * u}) scale(${u * k})"><rect x="-30" y="-40" width="60" height="78" fill="#0e181d"/><rect x="-24" y="-34" width="48" height="72" fill="${fill}"/><rect x="-16" y="-26" width="32" height="24" fill="${main ? "#7fcf9f" : "#a9b7bd"}"/><circle cx="15" cy="10" r="4" fill="#f3ede1"/></g>` + tag(pay(main ? full(rules).door : full(rules).small), "#f3ede1");
    }
    if (t === "~") return [[-22, -14, 9], [4, -22, 7], [20, -4, 10], [-8, 4, 11], [-26, 10, 6], [12, 14, 7]].map(([a, b, r]) => `<circle cx="${c + a * u}" cy="${m - 6 * u + b * u}" r="${r * u}" fill="#c9b795" opacity=".8"/>`).join("") + tag(pay(full(rules).dust) + (full(rules).dustPays === "once" ? " once" : ""), on);
    if (t === "x") return `<rect x="${x + 2}" y="${y + 2}" width="${s - 4}" height="${s - 4}" fill="#070d11"/><path d="M${x + 2} ${y + 6}H${x + s - 2}" stroke="#f3b561" stroke-width="${8 * u}" stroke-dasharray="${14 * u} ${10 * u}"/>` + tag(pay(full(rules).fall), "#ff9c86");
    return "";
  }

  function robotArt(x, y, s, hop, carry) {
    return `<g transform="translate(${P.n1(x)} ${P.n1(y - hop)}) scale(${s / 100})"><ellipse cx="0" cy="${34 + hop * 100 / s}" rx="28" ry="7" fill="#0b1419" opacity=".55"/><rect x="-24" y="2" width="48" height="30" rx="6" fill="#e6e3da"/><path d="M8 2h10a6 6 0 0 1 6 6v18a6 6 0 0 1-6 6H8z" fill="#a9ada8"/><circle cx="-14" cy="34" r="6" fill="#0e181d"/><circle cx="14" cy="34" r="6" fill="#0e181d"/><rect x="-20" y="-28" width="40" height="28" rx="10" fill="#e6e3da"/><rect x="-14" y="-21" width="28" height="13" rx="4" fill="#0e181d"/><circle cx="-6" cy="-14.500" r="3" fill="#7fcf9f"/><circle cx="6" cy="-14.500" r="3" fill="#7fcf9f"/>${carry ? `<rect x="-15" y="-46" width="30" height="19" fill="#a8764a"/><path d="M0 -46V-27" stroke="#5a3e2c" stroke-width="4"/>` : ""}</g>`;
  }

  function drawFloor(worth, showNumbers) {
    const b = box(), vals = (worth || []).filter(v => v != null), top = Math.max(0, ...vals), low = Math.min(0, ...vals);
    const asked = phase === "won" && room.check && checked == null && !trial ? Number(room.check.choices[room.check.right]) : null; // no peeking
    let out = "";
    floor.forEach((r, y) => [...r].forEach((t, x) => {
      const i = y * b.w + x, v = worth ? worth[i] : null, px = b.x0 + x * b.s, py = b.y0 + y * b.s;
      const name = { ".": "floor", "#": "shelf", S: "start", D: "green door", d: "small door", "~": "dust", x: "drop" }[t];
      out += `<g${room.open && !play ? ` data-tile="${i}" role="button" tabindex="0" aria-label="Column ${x + 1}, row ${y + 1}: ${name}. Change it"` : ""}><rect x="${px + 1.5}" y="${py + 1.5}" width="${b.s - 3}" height="${b.s - 3}" fill="${glow(v || 0, top, low)}"/>`
        + thing(t, px, py, b.s, inkOn(glow(v || 0, top, low)))
        + (t === "S" ? `<text x="${px + b.s / 2}" y="${py + b.s - 9}" text-anchor="middle" font-size="${big(16)}" fill="${inkOn(glow(v || 0, top, low))}">start</text>` : "")
        + (showNumbers && v != null && t !== "S" ? `<text x="${px + 8}" y="${py + big(21)}" font-size="${big(Math.min(17, b.s / 5))}" font-weight="600" fill="${v ? inkOn(glow(v, top, low)) : "#a9b7bd"}">${asked === v ? "?" : v}</text>` : "") + "</g>";
      if (lit.some(p => p[0] === x && p[1] === y)) out += `<rect x="${px + 4}" y="${py + 4}" width="${b.s - 8}" height="${b.s - 8}" fill="none" stroke="#f3b561" stroke-width="5"${STILL ? "" : ` class="lit"`}/>`;
    }));
    return out;
  }

  function frameSvg() {
    const tall = PHONE.matches, sign = trial ? `<g${tall ? ` transform="translate(360 462) scale(1.5)"` : ""}><rect x="10" y="14" width="216" height="58" fill="#f3b561"/><text x="22" y="37" font-size="16" font-weight="600" fill="#14212a">Tutor’s experiment</text><text x="22" y="60" font-size="18" font-weight="700" fill="#14212a">${esc(trial.title.length > 24 ? trial.title.slice(0, 23) + "…" : trial.title)}</text></g>` : "";
    $("stage").innerHTML = `<svg viewBox="${tall ? `228 0 772 ${H + 170}` : `0 0 ${W} ${H}`}" role="group" aria-label="${esc(room.title)}: the floor plan and your robot"><rect y="420" width="${W}" height="50" fill="#1a2830"/><rect x="${GRID.x - 8}" y="0" width="${W - GRID.x + 8}" height="${H}" fill="#1a2830"/><g id="g-floor"></g><g id="g-trail"></g><g id="g-robot"></g><g id="g-person"${tall ? ` transform="translate(243 447) scale(.4)"` : ""}></g>${sign}<text id="g-count" x="${tall ? 372 : 16}" y="${tall ? 610 : 456}" font-size="${tall ? 30 : 18}" font-weight="600" fill="#f3ede1"></text></svg>`;
  }
  function centre(i) { const b = box(); return [b.x0 + (i % b.w + 0.5) * b.s, b.y0 + (Math.floor(i / b.w) + 0.5) * b.s]; }
  function trail(path, colour) { return path.length < 2 ? "" : `<polyline points="${path.map(i => centre(i).map(P.n1).join(",")).join(" ")}" fill="none" stroke="${colour}" stroke-width="6" stroke-linejoin="round" stroke-linecap="round" opacity=".6"/>`; }
  function rest(worth, showNumbers) {
    frameSvg();
    $("g-floor").innerHTML = drawFloor(worth, showNumbers);
    const start = floor.join("").indexOf("S"), [x, y] = centre(start);
    $("g-robot").innerHTML = robotArt(x, y, box().s, 0, true);
  }

  // ---- playing back a run: a few of its practice tries, then the walk it learned ----
  function script(run) {
    const out = [];
    let pick = run.shots;
    if (pick.length > 8) pick = pick.filter((s, i) => i < 3 || i === pick.length - 1 || i % 2 === 0);
    pick.forEach(s => out.push({ kind: "try", path: s.path.slice(0, 40), end: s.end, worth: s.worth, after: s.after, time: P.clamp(s.path.length * 0.035, 0.35, 0.8) }));
    const walk = run.final.path.slice(0, 27);
    out.push({ kind: "walk", path: walk, end: run.final.path.length > 27 ? null : run.final.end, worth: run.worth, time: walk.length * 0.2 });
    return out;
  }
  function show(res, after) {
    const run = res.run; lit = [];
    $("crowd").hidden = true; $("again").hidden = true; $("skip").hidden = false; $("legend").hidden = false; $("says").textContent = "";
    play = { run, res, parts: script(run), at: -1, t: 0, after };
    if ($("stage").getBoundingClientRect().top < 0) $("title").scrollIntoView({ behavior: STILL ? "auto" : "smooth" }); // on a phone the button is far below the floor
    frameSvg(); next();
    if (STILL) finish();
  }
  function next() {
    play.at++; play.t = 0;
    const part = play.parts[play.at];
    if (!part) return finish();
    $("g-floor").innerHTML = drawFloor(part.worth, true);
    $("g-count").textContent = part.kind === "try" ? `Practice try ${part.after} of ${play.run.log.length}` : "Now, what it learned";
    if (part.kind === "walk" && learner) learner.pose("watch");
  }
  function finish() {
    const p = play; if (!p) return; play = null;
    $("skip").hidden = true; $("again").hidden = false;
    rest(p.run.worth, true);
    const walk = p.run.final.path, last = walk[walk.length - 1], [x, y] = centre(last), end = p.run.final.end;
    $("g-trail").innerHTML = trail(walk.slice(0, 27), "#f3ede1");
    $("g-robot").innerHTML = robotArt(x, y, box().s * (end === "fall" ? 0.6 : 1), 0, end !== "door");
    $("says").textContent = tell(p.res.facts, p.run);
    drawCrowd(p.res);
    p.after();
  }
  function tell(f, run) { // what happened, from the run's own numbers
    const k = run.knobs;
    if (f.outcome === "delivered") {
      const dust = !run.floor.tile.includes("~") ? "" : f.sweeps ? `, and swept the dust ${f.sweeps === 1 ? "once" : `${f.sweeps} times`}` : ", and never swept the dust";
      return `It delivered in ${plural(f.steps, "step")}${dust}.${run.floor.tile.includes("x") ? ` While learning, each robot fell about ${plural(f.falls, "time")}.` : ""}`;
    }
    if (f.outcome === "small_door") return `It went to the small door, earned ${plural(k.small, "point")}, and never carried the parcel to the green one.`;
    if (f.outcome === "sweeps_forever") return `It swept the dust ${f.sweeps} times in ${f.steps} steps, earned ${f.pay} points, and never delivered.`;
    if (f.outcome === "fell") return `It fell off after ${plural(f.steps, "step")}.`;
    return `It wandered for ${f.steps} steps and never reached a door.`;
  }
  function drawCrowd(res) {
    const good = o => o === "delivered";
    $("crowd").innerHTML = res.robots.map(o => `<i class="${good(o) ? "ok" : ""}" title="${o.replace(/_/g, " ")}">${good(o) ? "✓" : "✕"}</i>`).join("") + `<span>${res.facts.robots_delivered} of 30 robots delivered</span>`;
    $("crowd").hidden = false;
  }

  function tick(now) {
    const dt = Math.min(0.05, (now - lastFrame) / 1000 || 0); lastFrame = now;
    if (!document.hidden) {
      if (play) {
        const part = play.parts[play.at]; play.t += dt;
        const k = P.clamp(play.t / part.time, 0, 1), f = k * (part.path.length - 1), i = Math.floor(f), a = centre(part.path[i]), b = centre(part.path[Math.min(i + 1, part.path.length - 1)]), u = f - i;
        const x = P.lerp(a[0], b[0], u), y = P.lerp(a[1], b[1], u), s = box().s;
        $("g-trail").innerHTML = trail(part.path.slice(0, i + 1).slice(-14), part.kind === "try" ? "#a9b7bd" : "#f3ede1");
        $("g-robot").innerHTML = robotArt(x, y, s * (part.end === "fall" && k === 1 ? 0.6 : 1), part.kind === "walk" ? Math.sin(u * Math.PI) * s * 0.05 : 0, true);
        if (play.t > part.time + (part.kind === "walk" ? 0.5 : 0.14)) next();
      }
      if (learner && $("g-person")) {
        if (!STILL) learner.step(dt);
        $("g-person").innerHTML = learner.draw(SHOP_ART.people[P.readOwner()?.who || 0], STILL ? 0 : now / 1000);
      }
    }
    requestAnimationFrame(tick);
  }

  // ---- the panel: one thing to do at a time ----
  function drawNav() {
    $("rooms").innerHTML = ROOMS.map(r => `<button type="button" data-room="${r.id}"${r.id === room.id ? ` aria-current="step"` : ""} class="${place.done[r.id] ? "done" : place.later[r.id] ? "later" : ""}">${esc(r.tab)}</button>`).join("");
  }
  function knobHtml(id) {
    const d = KNOBS[id], v = full(rules)[id], off = trial ? " disabled" : ""; // the tutor's experiment is only to look at
    if (d.choices) return `<div class="knob"><span class="lab" id="k-${id}">${esc(d.label)}</span><div class="choices" role="group" aria-labelledby="k-${id}">${d.choices.map(([val, words]) => `<button type="button" data-knob="${id}" data-value="${val}" aria-pressed="${v === val}"${off}>${esc(words)}</button>`).join("")}</div></div>`;
    return `<div class="knob"><label for="k-${id}"><span>${esc(d.label)}</span><output id="o-${id}">${d.percent ? pct(v) : v}</output></label><input type="range" id="k-${id}" data-knob="${id}" min="${d.min}" max="${d.max}" step="${d.step}" value="${v}"${off}></div>`;
  }
  const later = () => place.done[room.id] || room.open ? "" : `<button type="button" class="plain" data-do="later">Skip this room, come back later</button>`;
  function nextRoom() { const i = ROOMS.indexOf(room); return ROOMS.slice(i + 1).find(r => !place.done[r.id]) || ROOMS.find(r => !place.done[r.id] && r !== room && !r.open) || ROOMS[ROOMS.length - 1]; }

  function drawPanel() {
    const el = $("panel"), busy = !!play || !!trial;
    let h = "";
    if (!P.readOwner()) {
      h = `<h2>Who runs this shop at night?</h2><div class="faces" role="group" aria-label="Pick your character">${P.OWNERS.map((n, i) => `<button type="button" data-who="${i}" aria-label="${esc(n)}"><svg viewBox="-85 -28 180 160" aria-hidden="true">${P.faceOf(SHOP_ART.people[i])}</svg></button>`).join("")}</div>`;
    } else if (phase === "guess") {
      h = `<p>${esc(room.setup)}</p><h2>${esc(room.ask)}</h2><div class="pick">${room.guesses.map((g, i) => `<button type="button" data-guess="${i}">${esc(g)}</button>`).join("")}</div>${later()}`;
    } else if (phase === "watch") {
      h = `<p>${esc(room.setup)}</p>${guess == null ? "" : `<p>Your guess: <b>${esc(room.guesses[guess])}</b></p>`}`;
    } else if (phase === "won") {
      const n = nextRoom(), check = room.check;
      h = `<h2>${room.alone ? "You did it alone." : "That works."}</h2><div class="why"><p>${esc(room.learned)}${room.alone && runs ? ` It took you ${plural(runs, "training")}.` : ""}</p>${room.name ? `<p style="margin:0">Engineers call this <b>${esc(room.name)}</b>.</p>` : ""}</div>`;
      if (check) h += `<h2>${esc(check.ask)}</h2><div class="pick">${check.choices.map((c, i) => `<button type="button" data-check="${i}" class="${checked == null ? "" : i === check.right ? "right" : i === checked ? "wrong" : ""}"${checked == null ? "" : " disabled"}>${esc(c)}</button>`).join("")}</div>${checked == null ? "" : `<p role="status">${checked === check.right ? "Yes. " : "Not quite. "}${esc(check.because)} Find it on the floor.</p>`}`;
      h += `<button type="button" class="go" data-room="${n.id}">Next: ${esc(n.title)}</button><button type="button" class="plain" data-do="more">Keep playing here</button>`;
    } else {
      const right = guess != null && result ? guess === mine.truth : null;
      h = (right == null || runs > 1 || room.open || room.alone ? "" : `<p>${right ? "You called it." : `You guessed “${esc(room.guesses[guess])}”.`}</p>`)
        + (missed && room.why && !place.done[room.id] ? `<div class="why">${esc(room.why)}</div>` : "")
        + (room.alone && !runs || room.open ? `<p>${esc(room.setup)}</p>` : "")
        + (room.goal ? `<p class="goal">${esc(room.goal)}</p>` : "")
        + room.turn.map(knobHtml).join("")
        + `<button type="button" class="go" data-do="train"${busy ? " disabled" : ""}>Train 30 robots</button>`
        + (missed && !room.alone && !room.open && !place.done[room.id] ? `<div class="rowed"><button type="button" class="plain" data-do="stuck">I’m stuck</button>${later()}</div>` : later());
    }
    const held = el.contains(document.activeElement); // redrawing drops the pressed button: keep a keyboard user here
    el.innerHTML = h;
    if (held) el.focus({ preventScroll: true });
    $("tutor").hidden = !!room.alone || phase === "guess" || phase === "watch" && !trial && !room.open;
    $("back").hidden = !trial || !!play;
    $("ideas").innerHTML = trial || !room.ideas ? "" : room.ideas.map(([ask, why]) => `<button type="button" data-idea="${esc(ask)}"><b>${esc(ask)}</b><span>${esc(why)}</span></button>`).join("");
    $("ideas-lead").hidden = !!trial || !room.ideas;
    lockTutor(!!play);
  }
  function lockTutor(on) { $("ask-send").disabled = on; document.querySelectorAll("#ideas button, [data-do=stuck]").forEach(b => { b.disabled = on; }); }

  function enter(id) {
    turnNo++; play = null; trial = null;
    room = ROOMS.find(r => r.id === id) || ROOMS[0];
    place.at = room.id; save();
    rules = { ...room.rules, ...(place.rules[room.id] || {}) }; floor = place.floors[room.id] || room.floor;
    try { E.readFloor(floor); } catch (e) { floor = room.floor; }
    result = mine = guess = checked = null; missed = stuck = runs = 0; chat = []; lit = [];
    phase = room.alone || room.open || place.done[room.id] ? "turn" : "guess";
    if (phase === "guess") rules = { ...room.rules };
    $("title").textContent = room.title; $("says").textContent = ""; $("crowd").hidden = $("again").hidden = $("skip").hidden = $("legend").hidden = true; tutorSays("");
    if (!learner) learner = new P.Person(118, 1);
    learner.pose("idle");
    rest(null, false); drawNav(); drawPanel();
  }

  function train() {
    turnNo++; tutorSays(""); // an answer about the last run would be about the wrong robots
    result = trained(floor, rules); runs++;
    phase = "watch";
    if (room.open) phase = "turn";
    learner.pose("point");
    show(result, () => {
      const good = room.done ? room.done(result.facts) : null;
      mine = { truth: room.truth ? room.truth(result.facts, result.run) : null };
      if (good) { place.done[room.id] = true; delete place.later[room.id]; phase = "won"; checked = null; redrawTags(); learner.pose("cheer"); setTimeout(() => learner.pose("idle"), 2600); }
      else { phase = "turn"; if (room.done) { missed++; learner.pose("shrug"); setTimeout(() => learner.pose("idle"), 2600); } else learner.pose("idle"); }
      place.rules[room.id] = { ...rules }; save(); drawNav(); drawPanel();
      if (good === false && !room.alone) askTutor("run");
    });
    drawPanel();
  }

  // ---- the tutor ----
  function tutorSays(words, busy) { $("tutor-says").textContent = words || "Ask me anything about these robots."; $("tutor-says").classList.toggle("busy", !!busy); }
  async function askTutor(kind, text) {
    const turn = ++turnNo, here = room.id;
    if (kind === "stuck") stuck++;
    // a question is about the room as it is set now, and an experiment starts from exactly that room
    const asked = kind === "ask" ? trained(floor, rules) : null, res = asked || (trial ? trial.result : result);
    tutorSays(kind === "ask" ? "Thinking about your question…" : kind === "result" ? "Reading what happened…" : "Looking at your robots…", true); lockTutor(true);
    const body = { kind, room: here, floor: res ? res.floor : floor, rules: res ? res.rules : rules, facts: res && (!asked || result) ? res.facts : {}, before: kind === "result" && prior ? prior.facts : {}, was: kind === "result" && prior ? full(prior.rules) : {}, goal: room.goal || "", text: text || "", stuck: Math.max(1, stuck), history: chat.slice(-6) };
    let reply = null, trouble = "The tutor can’t answer right now. Your robots still work, so keep trying things.";
    try {
      const r = await fetch("../lab/tutor", { method: "POST", headers: { "Content-Type": "application/json", ...(TOKEN ? { "X-Demo-Token": TOKEN } : {}) }, body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.say) reply = d; else if (d.message) trouble = d.message;
    } catch (e) { /* offline: the line above says so */ }
    if (turn !== turnNo || here !== room.id) return; // the learner has moved on
    lockTutor(!!play);
    if (!reply) { tutorSays(trouble); return; }
    if (kind === "ask") chat.push({ role: "learner", text: text.slice(0, 600) });
    chat.push({ role: "tutor", text: reply.say.slice(0, 600) });
    tutorSays(reply.say);
    if (reply.experiment) return experiment(reply.experiment, asked);
    lit = reply.point || [];
    if (!play && lit.length) $("g-floor").innerHTML = drawFloor(result ? (trial || { result }).result.run.worth : null, !!result);
  }
  function experiment(x, from) {
    const nextRules = { ...from.rules }, nextFloor = x.floor || from.floor;
    for (const k in x.rules) if (x.rules[k] != null) nextRules[k] = x.rules[k];
    try { E.readFloor(nextFloor); } catch (e) { return; }
    prior = from; // so the experiment is the only change
    if (room.open) { // in the open lab the tutor builds the learner's own room
      rules = nextRules; floor = nextFloor; keepFloor(); result = trained(floor, rules); runs++;
      show(result, () => { place.rules[room.id] = { ...rules }; save(); drawPanel(); askTutor("result"); }); drawPanel(); return;
    }
    trial = { title: x.title, rules, floor, result: trained(nextFloor, nextRules), phase };
    rules = nextRules; floor = nextFloor;
    learner.pose("watch");
    show(trial.result, () => { drawPanel(); askTutor("result"); });
    drawPanel();
  }
  function backToMine() {
    if (!trial) return;
    ({ rules, floor, phase } = trial); trial = null; turnNo++; lit = [];
    $("crowd").hidden = $("again").hidden = true; $("says").textContent = "";
    rest(result ? result.run.worth : null, !!result);
    if (result) { $("says").textContent = tell(result.facts, result.run); drawCrowd(result); }
    learner.pose("idle"); drawPanel();
  }
  function keepFloor() { place.floors[room.id] = floor; save(); }
  function changeTile(i) { // the open lab: tap a tile to turn it into the next kind
    const cycle = ".#~xdD", all = floor.join("").split(""), w = floor[0].length;
    if (all[i] === "S") { $("says").textContent = "The robot starts here. Change any other tile."; return; }
    all[i] = cycle[(cycle.indexOf(all[i]) + 1) % cycle.length];
    if (all[i] === "~" && all.filter(t => t === "~").length > E.MAX_DUST) all[i] = "x";
    floor = floor.map((_, y) => all.slice(y * w, (y + 1) * w).join("")); keepFloor();
    result = null; $("crowd").hidden = $("again").hidden = true; $("says").textContent = ""; rest(null, false);
    document.querySelector(`[data-tile="${i}"]`)?.focus();
  }

  // ---- what the learner presses ----
  document.addEventListener("click", ev => {
    const b = ev.target.closest("button, [data-tile]"); if (!b || b.disabled) return;
    const d = b.dataset;
    if (d.room) { enter(d.room); $("title").focus(); }
    else if (d.who) { try { localStorage.setItem(P.OWNER_KEY, JSON.stringify({ who: Number(d.who), name: "" })); } catch (e) { /* storage off */ } if (!P.readOwner()) P.readOwner = () => ({ who: Number(d.who), name: "" }); drawPanel(); }
    else if (d.guess) { guess = Number(d.guess); train(); }
    else if (d.check) { checked = Number(d.check); redrawTags(); drawPanel(); }
    else if (d.value) { rules = { ...rules, [d.knob]: d.value }; b.parentElement.querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", String(x === b))); if (!play) redrawTags(); }
    else if (d.do === "train") train();
    else if (d.do === "stuck") askTutor("stuck");
    else if (d.do === "more") { phase = "turn"; redrawTags(); drawPanel(); }
    else if (d.do === "later") { place.later[room.id] = true; save(); enter(nextRoom().id); }
    else if (d.idea) askTutor("ask", d.idea);
    else if (d.tile && room.open && !play) changeTile(Number(d.tile));
    else if (b.id === "skip") finish();
    else if (b.id === "again") { const r = trial ? trial.result : result; if (r) show(r, drawPanel); drawPanel(); }
    else if (b.id === "back") backToMine();
  });
  document.addEventListener("keydown", ev => { const t = ev.target.closest && ev.target.closest("[data-tile]"); if (t && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); changeTile(Number(t.dataset.tile)); } });
  document.addEventListener("input", ev => {
    const id = ev.target.dataset && ev.target.dataset.knob; if (!id) return;
    const v = Number(ev.target.value); rules = { ...rules, [id]: v }; $("o-" + id).textContent = KNOBS[id].percent ? pct(v) : v;
    if (!play) redrawTags();
  });
  function redrawTags() { lit = []; $("g-floor").innerHTML = drawFloor(result ? result.run.worth : null, !!result); }
  $("ask").addEventListener("submit", ev => { ev.preventDefault(); const t = $("ask-text").value.trim(); if (!t || play) return; if (trial) backToMine(); $("ask-text").value = ""; askTutor("ask", t); });

  PHONE.addEventListener("change", () => { if (play) finish(); else { const r = trial ? trial.result : result; rest(r ? r.run.worth : null, !!r); } }); // the phone was turned

  enter(ROOMS.some(r => r.id === place.at) ? place.at : "pay");
  requestAnimationFrame(tick);
})();
