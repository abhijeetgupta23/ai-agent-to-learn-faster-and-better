// "You run the shop" (#232, #233, D-054, D-057): a milestone's hidden tests as customers.
// It only reads what a Run already returned. Nothing here is sent anywhere, and the page works without it.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./shop-art.js"), require("./people.js"));
  else root.Shop = factory(SHOP_ART, People);
})(typeof window !== "undefined" ? window : globalThis, function (ART, People) {
  "use strict";
  const { escape, clamp, lerp, n1, R, S, GY, legs, handAt, POSES, Person, bubble, faceOf, OWNERS, OWNER_KEY, NAME_MAX, readOwner, still } = People;

  // ---- rules: who plays, and what a test result may say. The cast comes from the course (#233) ----
  const DID_NOT_REFUSE = /DID NOT RAISE/i;
  const PLAYED_AGAIN = 2; // later Runs act out this many customers, so nobody watches for long; the rest show at once

  // A milestone's cast, or null unless it covers the milestone's tests exactly: no test may go unseen.
  function sceneFor({ scene, test_names: names }) {
    if (!scene || scene.place !== "shop") return null;
    const played = scene.cast.map(c => c.test);
    return names.length === played.length && played.every(t => names.includes(t)) ? scene.cast : null;
  }
  // rows: [{name, state, msg}] as the test list shows them. `through` exists only where pytest can
  // tell us the code did not refuse.
  function outcomes(cast, rows, run = {}) {
    return cast.map(c => {
      const row = rows.find(r => r.name === c.test);
      if (run.notLoaded || run.timedOut || !row || (row.state !== "pass" && row.state !== "fail")) return { state: "idle", say: "", lost: 0 };
      if (row.state === "pass") return { state: "ok", say: c.ok, lost: 0 };
      if (c.through && DID_NOT_REFUSE.test(row.msg || "")) return { state: "through", say: c.through, lost: c.act === "refuse" ? c.amount : 0 };
      return { state: "broke", say: c.broke, lost: 0 };
    });
  }
  // First Run: everyone. Later: who failed, or whose result changed.
  function toPlay(now, before) {
    return now.map((o, i) => i).filter(i => !before || now[i].state !== "ok" || now[i].state !== before[i].state);
  }

  const fill = (s, v) => s.replace(/@(\w+)@/g, (m, k) => (k in v ? v[k] : ''));

  const DESK = 334, AWAY = -40, SPOT = 905, BENCH = 668; // scene x: customer, door, owner's place, behind the bot
  const EYE = { calm: "#7FE0B0", bad: "#FF7A5C", off: "#8A9296" }, RED = "#D8432E", GREEN = "#2E8B65";
  // ---- the section on the page ----
  const page = {};
  const $ = id => document.getElementById(id);
  let scene = null, before = null, now = 0, queue = [], frame = 0, results = [], shown = new Set(), mode = "rest", asking = false, right = {}, takesMoney = false;
  let owner = { who: 0, name: "" }, me, them, guest = 0, bot, botGoal, money, moneyGoal, eye, tint, till, hatch, svg, mounted = false;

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
    svg.style.aspectRatio = big ? "700 / 440" : "980 / 412"; // the frame follows the view, or heads and words are cut off
    const refund = bot.arm > -20 && bot.arm < 12;
    const values = { eye: hatch ? EYE.off : eye, arm: n1(bot.arm), rh: `rotate(${n1(bot.tilt)} 562 214)`, rv: `translate(${n1(bot.shake)} 0)`,
      till: escape(till), tillc: "#FFFFFF", lost: takesMoney ? "Let through by mistake: $" + lostSoFar().toLocaleString("en-US") : "Ask about your order",
      s0: ART.sign, s1: refund ? ART.signon : ART.sign, t0: "#F3EDE1", t1: refund ? "#1C2523" : "#F3EDE1" };
    let o = ART.scene + `<rect x="799" width="301" height="401" fill="${ART.wall}"/><rect x="799" y="400" width="301" height="60" fill="${ART.floor}"/><path d="M980 400V118H1080V400" fill="${ART.wall2}"/><circle cx="996" cy="268" r="5" fill="${ART.shell2}"/>`;
    if (!big) o += `<rect x="848" y="26" width="232" height="52" fill="${ART.signon}"/><text x="964" y="60" text-anchor="middle" font-size="24" font-weight="700" fill="#1C2523">${owner.name.trim() ? escape(owner.name.trim()) + "’s shop" : "Your shop"}</text>`;
    o += `<rect width="1100" height="400" fill="${tint}" opacity="${n1(bot.tint * 100) / 100}"/>`;
    if (!big && takesMoney) o += fill(ART.signs, values); // the signs name the refund shop's two tools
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
      b.addEventListener("click", () => { if (!asking) return; hideChoices(); then(n); });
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
      if (choose) askWhatToDo(c, pick => { them.goal.bubble = 0; them.talk = 0; yourCall(c, pick, () => act(c, r, i, () => serve(rest, choose))); });
      else at(0.8, () => act(c, r, i, () => serve(rest, choose)));
    });
  }
  // The learner's own decision happens on the shop floor first, so it is seen and not only read (#244).
  // It is never counted as let through: that number is what their code did.
  function yourCall(c, pick, then) {
    const good = pick === right[c.test], best = c.options[right[c.test]];
    if (!(c.test in right)) return then();
    const toBot = pause => { calm(); say("Now your bot, with your code…"); at(pause, then); };
    speak(me, [c.options[pick], ""], good ? 0.9 : 1.6);
    me.pose("point", { brow: 0 });
    if (good) {
      say(`Your call: “${c.options[pick]}”. That’s right.`);
      them.pose(c.act === "refuse" ? "shrug" : "idle", c.act === "refuse" ? {} : { smile: 1, head: 8 }); tint = GREEN; botGoal.tint = 0.14;
      at(1.4, () => toBot(0.5));
      return;
    }
    tint = RED;
    if (c.act === "refuse") { // paid someone who shouldn't be: the money walks towards them
      till = "Paid $" + c.amount; botGoal.arm = 0; moneyGoal.o = 1; them.pose("ask", { na: 20, nf: 16 });
      at(0.5, () => { moneyGoal.k = 1; them.hold = 1; them.pose("idle", { na: 8, nf: 30, smile: 1 }); botGoal.tint = 0.2; });
      say(`Your call: “${c.options[pick]}”. The shop loses $${c.amount.toLocaleString("en-US")}. The right call was “${best}”.`);
    } else if (c.act === "pay") { // sent away without what they were owed
      till = "Refused"; botGoal.arm = 24; botGoal.tint = 0.16; them.pose("shrug");
      at(0.8, () => { them.goal.dir = -1; });
      say(`Your call: “${c.options[pick]}”. They’re owed $${c.amount.toLocaleString("en-US")} and get nothing. The right call was “${best}”.`);
    } else { // the answer doesn't help
      till = "Wrong answer"; eye = EYE.bad; botGoal.tilt = 5; botGoal.tint = 0.16; them.pose("shrug");
      say(`Your call: “${c.options[pick]}”. That doesn’t help them. The right call was “${best}”.`);
    }
    at(2.8, () => toBot(0.8));
  }
  // The desk as it was before the call, with the customer still at it.
  function calm() { clearDesk(); them.hold = 0; them.goal.dir = 1; them.pose("ask"); me.pose("watch"); }
  function act(c, r, i, then) {
    const reveal = () => { shown.add(i); drawList(); say(r.say); };
    if (r.state === "broke") {
      till = "Error"; eye = EYE.off; botGoal.tilt = -9;
      at(0.5, () => { reveal(); tint = RED; botGoal.tint = 0.16; me.pose("point"); them.pose("shrug"); });
    } else if (c.act === "find") {
      const bad = r.state === "through";
      till = bad ? "Order found?" : c.till || "Order found"; botGoal.tilt = 5;
      at(0.5, () => {
        reveal(); botGoal.tilt = 0; tint = bad ? RED : GREEN; botGoal.tint = bad ? 0.2 : 0.14; eye = bad ? EYE.bad : EYE.calm;
        them.pose(bad ? "shrug" : "idle", bad ? {} : { smile: 1, head: 8 });
        if (bad) { me.pose("point"); if (c.cry) speak(me, [c.cry, ""], 1.6); }
      });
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
        me.pose(bad ? "point" : "watch", bad ? {} : { smile: 1 }); if (bad && c.cry) speak(me, [c.cry, ""], 1.6);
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
    else { me.pose("cheer"); at(2, () => me.pose("idle", { smile: 1 })); till = "All safe"; tint = GREEN; botGoal.tint = 0.14; say("Your shop is safe. Everyone got the right answer."); }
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
  page.show = milestone => {
    scene = sceneFor(milestone); right = {}; takesMoney = !!scene && scene.some(c => c.act === "refuse"); before = null; results = []; shown = new Set(); mode = "rest";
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
    results = outcomes(scene, rows, run); right = run.right || {}; shown = new Set();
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

  return { sceneFor, outcomes, toPlay, escape, bubbleFor: line => bubble(0, 0, line, 1), ...page };
});
