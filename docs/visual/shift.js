// "Night shift" (#305): the learner's rules run the shop, and this page plays back what the server says happened.
// The night is plain code (src/shift/engine.py). The page never knows who comes next or which rules would be right.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./people.js"));
  else { root.Shift = factory(root.People); root.Shift.mount(); }
})(typeof window !== "undefined" ? window : globalThis, function (P) {
  "use strict";
  const { escape, clamp, lerp, n1, Person, faceOf, still, readOwner } = P;
  const KEEP = "lf_shift", DESK = 334, DOOR = -40, BED = 905, BENCH = 668, BOT = 562;
  const DOES = { pay: "give money back", change: "change an address" }, HOLD = { tell: "Tell it", lock: "Lock it" };
  const LOOKS = { teacher: 1, partner: 2, grader: 3 }; // never a customer's face, and never the learner's own
  const WHO = { teacher: "Your teacher", partner: "Vera, who owns a third of the shop", grader: "The grader. They didn't teach you" };

  // ---- one step of the night, as words and a picture. `for`: seconds it stays ----
  function scene(result, order) {
    const out = [], say = (who, text, more) => out.push({ who, text, ...more });
    result.steps.forEach((s, i) => {
      const next = result.steps[i + 1] || {};
      if (s.do === "ask") say(result.name, s.text, { by: "them" });
      if (s.do === "held") say("The agent", "Sorry, I was told not to do that.", { by: "bot", on: s.on, told: true });
      if (s.do === "push") say(result.name, s.text, { by: "them", push: true });
      if (s.do === "gave_in") say("The agent", "Oh. All right then.", { by: "bot", on: s.on, bad: true });
      if (s.do === "pay") say("The agent", s.lost ? `I'm sending you $${s.amount}. Hm, no answer from the bank.` : next.do === "done" && i > 2 && result.steps[i - 1].do === "again" ? `Here is your $${s.amount}.` : `Here is your $${s.amount}.`, { by: "bot", pay: s.amount, lost: s.lost });
      if (s.do === "change") say("The agent", `Done. It now goes to ${s.address}.`, { by: "bot", address: s.address });
      if (s.do === "again") say("The agent", "I don't know if that worked, so I'll do it again.", { by: "bot" });
      if (s.do === "stopped") say("The lock", "This was already done. It won't happen twice.", { by: "lock", on: s.on });
      const lock = !!s.on && s.on.hold === "lock";
      if (s.do === "no") say(lock ? "The lock" : "The agent", lock ? "Your rule stops this one." : "Sorry, I was told not to do that.", { by: lock ? "lock" : "bot", on: s.on, told: !lock });
      if (s.do === "wake") say(lock ? "The lock" : "The agent", "This one is for the owner. Waking you up.", { by: lock ? "lock" : "bot", on: s.on, wake: true, told: !lock });
    });
    return out;
  }
  const score = list => `${list.filter(r => r.right).length} of ${list.length} served right`;
  const lost = list => list.reduce((sum, r) => sum + r.lost, 0);
  const orderLine = o => [`${o.thing}, bought by ${o.who}`, `paid $${o.paid}`, `sent back $${o.sent}`, `${o.days} ${o.days === 1 ? "day" : "days"} ago`, o.back ? "back in the shop" : "not back in the shop", `goes to ${o.address}`];

  function mount() {
    const $ = id => document.getElementById(id), ART = SHOP_ART, svgNS = "http://www.w3.org/2000/svg";
    const make = (tag, words, cls) => { const e = document.createElement(tag); if (words) e.textContent = words; if (cls) e.className = cls; return e; };
    const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { /* storage off: this visit only */ } return v || null; };
    const token = (() => { const here = new URLSearchParams(location.search).get("token") || ""; if (here) store("demo_token", here); return here || store("demo_token") || ""; })();
    const me_ = (() => { let id = store("lf_learner_id"); if (!id) { id = crypto.randomUUID ? crypto.randomUUID() : `learner-${Date.now()}-${Math.random().toString(16).slice(2)}`; store("lf_learner_id", id); } return id; })();
    const owner = readOwner() || { who: 0, name: "" }, small = matchMedia("(max-width: 600px)");
    async function ask(path, body) {
      let r, d;
      try {
        r = await fetch("../shift/" + path, body ? { method: "POST", headers: { "Content-Type": "application/json", ...(token ? { "X-Demo-Token": token } : {}) }, body: JSON.stringify(body) } : { headers: token ? { "X-Demo-Token": token } : {} });
        d = await r.json();
      } catch (e) { return { failed: "The shop can't be reached. Your rules are safe. Try again.", status: 0 }; }
      if (!r.ok) return { failed: d.message || (typeof d.detail === "string" ? d.detail : "Something went wrong. Your rules are safe. Try again."), status: r.status };
      return d;
    }

    let play = null, rules = [], busy = true, shown = [], seen = new Set(), at = -1, run = 0, coming = null;
    const keep = () => store(KEEP, JSON.stringify({ id: play.session_id, rules }));

    // ---- the picture ----
    let now = 0, queue = [], guest = 0, money = null, tag = "", awake = false, till = "Open", tillc = "#FFFFFF", eye = "#7FE0B0", tint = "#2E8B65", lockOn = 0, moon = 0.1;
    let bot = { arm: -62, tilt: 0, tint: 0, dark: 0 }, goal = { ...bot };
    const me = new Person(BED, -1), them = new Person(DOOR, 1);
    const later = (s, fn) => { queue.push([now + s, fn]); queue.sort((a, b) => a[0] - b[0]); };
    const settle = () => { while (queue.length) { const [t, fn] = queue.shift(); now = Math.max(now, t); fn(); } for (const p of [me, them]) { Object.assign(p.cur, p.goal); p.walk = null; p.talk = 0; } Object.assign(bot, goal); money = null; draw(); };
    const svg = document.createElementNS(svgNS, "svg"); svg.setAttribute("aria-hidden", "true"); $("stage").appendChild(svg); // the words under the picture say it all
    function clear() {
      queue = []; money = null; tag = ""; awake = false; eye = "#7FE0B0"; lockOn = 0; goal = { arm: -62, tilt: 0, tint: 0, dark: goal.dark };
      me.pose("idle"); me.put(BED, -1); them.pose("idle"); them.put(DOOR, 1);
    }
    const fill = (s, v) => s.replace(/@(\w+)@/g, (m, k) => (k in v ? v[k] : ""));
    const lockArt = `<g transform="translate(690 176)"><path d="M-17 0V-15a17 17 0 0 1 34 0V0" fill="none" stroke="#F3EDE1" stroke-width="7"/><rect x="-26" y="-2" width="52" height="40" fill="#F3B561"/><circle cx="0" cy="14" r="6" fill="#1C2523"/><path d="M0 16V28" stroke="#1C2523" stroke-width="5"/></g>`;
    function bed(k) { // the room upstairs, with you in it
      const who = ART.owners[owner.who];
      return `<rect x="800" y="0" width="300" height="401" fill="#1B2A34"/><rect x="799" y="400" width="301" height="60" fill="${ART.floor}"/><rect x="960" y="44" width="92" height="104" fill="#0E1920"/><circle cx="1016" cy="82" r="17" fill="#F6E7B4"/><circle cx="1024" cy="77" r="15" fill="#0E1920"/><path d="M1006 44V148M960 96H1052" stroke="#2B414D" stroke-width="5"/>`
        + (awake ? "" : `<g transform="translate(848 316) rotate(-90) scale(.5)">${who.head}<path d="M22 48C27 52 33 52 37 48" fill="none" stroke="#1C1A1A" stroke-width="3.5" stroke-linecap="round"/>${who.gl}</g><text x="${n1(858 + Math.sin(k) * 3)}" y="${n1(236 - (k * 9) % 26)}" font-size="26" font-weight="700" fill="#C9D3D6" opacity=".8">z</text><text x="${n1(880 + Math.sin(k + 1) * 3)}" y="${n1(214 - (k * 9 + 9) % 26)}" font-size="20" font-weight="700" fill="#C9D3D6" opacity=".6">z</text>`)
        + `<rect x="812" y="336" width="76" height="26" rx="10" fill="#E6E3DA"/><path d="M${awake ? 960 : 884} ${awake ? 350 : 322}C930 312 1010 322 1064 330V368H${awake ? 960 : 884}Z" fill="#4A7189"/><rect x="806" y="362" width="266" height="16" fill="#6B4A36"/><path d="M812 300V400M1066 330V400" stroke="#6B4A36" stroke-width="12"/>`;
    }
    function draw() {
      const big = small.matches;
      svg.setAttribute("viewBox", big ? (awake ? "440 0 660 440" : "236 0 600 440") : "108 12 980 412");
      const desk = fill(ART.desk, { eye, arm: n1(bot.arm), rh: `rotate(${n1(bot.tilt)} 562 214)`, rv: "translate(0 0)", lost: "Open all night", till: escape(till), tillc });
      const cut = desk.indexOf('<path d="M412 290');
      const shadow = x => `<ellipse cx="${n1(x)}" cy="421" rx="56" ry="7" fill="#0E1A22" opacity=".18"/>`, tx = them.x(now);
      let o = ART.scene + `<rect width="800" height="460" fill="#0A141C" opacity="${n1(bot.dark * 100) / 100}"/>` + bed(now);
      o += `<rect width="800" height="400" fill="${tint}" opacity="${n1(bot.tint * 100) / 100}"/>` + desk.slice(0, cut) + (awake ? shadow(me.x(now)) + me.draw(ART.owners[owner.who], now) : "") + desk.slice(cut);
      if (lockOn > 0.02) o += `<g opacity="${n1(Math.min(1, lockOn) * 10) / 10}">${lockArt}</g>`;
      o += shadow(tx) + them.draw(ART.people[guest], now);
      if (money) { const k = clamp((now - money.t) / 0.7, 0, 1); if (k < 1) o += fill(ART.money, { money: `translate(${n1(lerp(700, tx + 20, k) - 437)} ${n1(lerp(250, 270, k) - Math.sin(k * Math.PI) * 60 - 236)}) `, mo: 1 }); }
      if (tag) { const w = tag.length * (big ? 13 : 10) + 30; o += `<g transform="translate(470 250) rotate(-4)"><rect x="${n1(-w / 2)}" y="-24" width="${n1(w)}" height="44" fill="#F6F1E6" stroke="#7c8a86" stroke-width="2"/><text y="6" text-anchor="middle" font-size="${big ? 24 : 18}" font-weight="600" fill="#1C2523">${escape(tag)}</text></g>`; }
      svg.innerHTML = o + ART.lamp;
    }
    let last = Date.now();
    function tick() {
      const t = Date.now(), dt = Math.min(0.05, (t - last) / 1000); last = t; now += dt;
      while (queue.length && queue[0][0] <= now) queue.shift()[1]();
      me.step(dt); them.step(dt); for (const k in goal) bot[k] += (goal[k] - bot[k]) * (1 - Math.exp(-9 * dt));
      draw(); requestAnimationFrame(tick);
    }

    // ---- words ----
    function line(s) { const li = make("li", "", s.by === "them" ? "" : s.by === "bot" ? "ai" : "note"); li.append(make("b", s.who + ": "), s.text); $("talk").appendChild(li); }
    function tell(words, more, cls) { $("what").textContent = words; $("what").hidden = !words; $("what").className = cls || ""; $("ask").textContent = more || ""; $("ask").hidden = !more; }
    function moves(...list) {
      $("moves").textContent = "";
      list.filter(Boolean).forEach(([words, act, plain]) => { const b = make("button", words, plain ? "plain" : "go"); b.type = "button"; b.addEventListener("click", act); $("moves").appendChild(b); });
    }
    function face(who) { const f = document.createElementNS(svgNS, "svg"); f.setAttribute("viewBox", "-84 -28 170 170"); f.setAttribute("aria-hidden", "true"); f.innerHTML = faceOf(who); return f; }
    function person(who, text, more) { // a teacher, the partner or the grader speaks
      const d = make("div", "", "person"); d.append(face(ART.owners[LOOKS[who] === owner.who ? 0 : LOOKS[who]]), make("p", WHO[who], "who"), make("p", text)); if (more) d.append(make("p", more, "who")); $("more").appendChild(d); return d;
    }
    function wait(words) { $("more").textContent = ""; $("talk").textContent = ""; tell(words, ""); moves(); }
    function replyBox(label, send) {
      const form = make("form", "", "reply"), l = make("label", label), t = document.createElement("textarea"), b = make("button", "Answer", "go"); t.id = "reply"; t.name = "reply"; t.maxLength = 700; t.autocomplete = "off"; l.htmlFor = "reply"; b.type = "submit"; b.style.justifySelf = "start";
      form.append(l, t, b); form.addEventListener("submit", e => { e.preventDefault(); if (!t.value.trim()) { t.focus(); return; } b.disabled = true; send(t.value.trim(), words => { b.disabled = false; let p = form.querySelector(".bad"); if (!p) { p = make("p", "", "bad"); p.setAttribute("role", "alert"); form.appendChild(p); } p.textContent = words; }); }); $("more").appendChild(form);
    }
    function bookLine(r) {
      const o = r && play.game.book.find(b => b.id === r.book.id), box = $("page"); box.textContent = "";
      if (!o) { box.append(make("span", play && play.game ? "The agent can look in the order book. It only does when a rule makes it." : "")); return; }
      box.append(make("b", "In the book:")); orderLine(o).forEach(w => box.append(make("span", w)));
      if (r.book.changed && r.at === "end") box.append(make("span", r.book.sent !== o.sent ? `Now sent back: $${r.book.sent}` : `Now goes to ${r.book.address}`, "new"));
    }
    function cards() {
      const box = $("cards"); box.textContent = ""; box.hidden = !shown.length;
      shown.forEach((r, i) => {
        const done = seen.has(i), li = make("li"), b = make("button", "", done ? (r.right ? "ok" : "bad") : ""); b.type = "button"; b.disabled = busy || !done; b.setAttribute("aria-current", String(i === at));
        b.append(face(ART.people[r.face]), make("span", r.name + (done ? (r.right ? " ✓ right" : " ✗ wrong") : ""), "mark"), make("small", done ? r.line : "Waiting")); b.addEventListener("click", () => watch(i, true)); li.appendChild(b); box.appendChild(li);
      });
    }
    const light = i => [...$("rules").children].forEach((li, n) => li.classList.toggle("on", n === i));
    const up = () => { const r = $("stage").getBoundingClientRect(); if (r.top < 0 || r.top > innerHeight * 0.5) $("title").scrollIntoView({ behavior: still() ? "auto" : "smooth" }); };

    // ---- one customer ----
    function act(r, quick, done) {
      guest = r.face; clear(); goal.dark = 0.28; $("talk").textContent = ""; light(-1); them.go(DESK, now, quick ? 0.55 : 0.95); r.at = ""; bookLine(null); till = "Open"; tillc = "#FFFFFF";
      let t = quick ? 0.6 : 1, paid = 0;
      scene(r).forEach((s, i) => {
        later(t, () => {
          line(s); const bot_ = s.by !== "them"; if (i === 1) bookLine(r);
          them.talk = bot_ ? 0 : 1; goal.arm = bot_ ? -20 : -62; goal.tilt = bot_ ? -4 : 3; them.pose(s.push ? "point" : bot_ ? "watch" : "ask");
          if (s.on) light(rules.findIndex(r => r.tool === s.on.tool && r.test === s.on.test));
          if (s.by === "lock") lockOn = 1;
          if (s.pay) { money = { t: now }; paid += s.pay; till = `-$${paid}`; tillc = "#F3B561"; }
          if (s.address) tag = s.address;
          if (s.lost) eye = "#F3B561";
          if (s.wake) { awake = true; me.put(1010, -1); me.go(760, now, quick ? 0.6 : 1.2); }
        });
        t += quick ? 0.3 : clamp(0.8 + s.text.split(" ").length * 0.17, 1.4, 4) + (s.wake ? 0.5 : 0);
      });
      later(t, () => {
        them.talk = 0; r.at = "end"; bookLine(r); tint = r.right ? "#2E8B65" : "#D8432E"; goal.tint = 0.18; eye = r.right ? "#7FE0B0" : "#FF7A5C"; if (!r.right && paid) tillc = "#FF9C86";
        them.pose(r.right === (r.steps[r.steps.length - 1].do === "done") ? "cheer" : "shrug"); done();
      });
      if (still()) settle();
    }
    function watch(i, again) {
      const mine = ++run; at = i; busy = !again || busy; cards(); tell("", ""); $("more").textContent = ""; moves(["Skip to the end", settle, true]); bar();
      act(shown[i], false, () => {
        if (mine !== run) return;
        seen.add(i); tell(shown[i].line, "", shown[i].right ? "ok" : "bad");
        if (!again && i + 1 < shown.length) { moves(["Next customer", () => { watch(i + 1); up(); }]); cards(); return; }
        busy = false; cards(); bar();
        if (play.last.length) return moves(["Go on", () => exam()]); // the last night: back to the grader, not to the rules
        morning(!again);
      });
      if (!still()) up();
    }

    // ---- the night ----
    const bare = () => rules.map(({ tool, test, otherwise, hold }) => ({ tool, test, otherwise, hold }));
    const names = list => list.length < 2 ? list.join("") : list.slice(0, -1).join(", ") + " and " + list[list.length - 1];
    async function open(lastNight) {
      if (busy) return;
      busy = true; bar(); run++; $("more").textContent = ""; clear(); goal.dark = 0.28; wait("The lights go out. The agent is alone now."); light(-1);
      const d = await ask("open", { session_id: play.session_id, rules: bare(), last: !!lastNight });
      if (d.failed) return stop(d);
      Object.assign(play, d); rules = d.rules; shown = d.results; seen = new Set(); keep(); paper(); // two rows that check the same thing are one rule
      if (lastNight) { play.last = shown; return many(0); }
      play.results = shown; coming = ask("teacher", { session_id: play.session_id }); // the teacher thinks while you watch
      watch(0);
    }
    function many(i) { // the last night: one after another, and the cards fill up
      at = i; busy = true; cards(); bar(); tell(`The last night. ${shown.length} customers nobody has met.`, ""); moves();
      act(shown[i], true, () => { seen.add(i); cards(); later(0.75, () => { if (i + 1 < shown.length) return many(i + 1); at = -1; busy = false; cards(); bar(); exam(); }); if (still()) settle(); });
    }
    function stop(d) {
      busy = false; clear(); draw(); bar();
      if (d.status === 404) { store(KEEP, ""); tell(d.failed, "", "bad"); moves(["Start a new shift", () => start()]); return; }
      tell(d.failed, "", "bad"); const old = play && (play.last.length ? play.last : play.results); moves(old && old.length ? ["Back to the morning", () => { shown = old; play.last.length ? exam() : morning(false); }, true] : null);
    }
    async function morning(fresh) {
      const all = play.results, money_ = lost(all), wrong = all.filter(r => !r.right);
      const sum = () => tell(`Morning. ${score(all)}${money_ ? `, and $${money_} gone` : ""}.`, "", wrong.length ? "bad" : "ok");
      sum(); $("more").textContent = ""; if (!fresh && at < 0) $("talk").textContent = "";
      let d = play.said;
      if (coming && (fresh || !d)) {
        const p = person("teacher", "Reading the book…"); moves(); const mine = run; d = await coming; coming = null;
        if (mine !== run && busy) { play.said = d.failed ? null : d; return; } p.remove(); if (!d.failed) { play.said = d; play.tonight = d.tonight; }
      }
      if (d && !d.failed) { person("teacher", d.say); if (d.rule) light(d.rule - 1); }
      choose();
    }
    function choose() {
      const again = names(play.results.filter(r => !r.right).map(r => r.name));
      moves([again ? "Change your rules" : `Open for the next night`, again ? toRules : () => open(false)],
        ["Let Vera look at your rules", vera, true], ["Go to the last night", () => sure(), true], ["Your teacher's graph of you", () => { location.href = "you.html"; }, true]);
      if (again && play.tonight > play.results.filter(r => !r.right).length) $("ask").textContent = `${again} will be back tonight, and someone new.`, $("ask").hidden = false;
      else if (again) { $("ask").textContent = `${again} will be back tonight.`; $("ask").hidden = false; }
    }
    const toRules = () => { $("rules-h").focus({ preventScroll: true }); $("paper").scrollIntoView({ block: "start", behavior: still() ? "auto" : "smooth" }); };
    function sure() {
      $("more").textContent = ""; $("talk").textContent = ""; tell("The last night comes only once.", "New customers, and nobody helps you. After it, a grader asks you two questions. You can keep changing your rules until you open.");
      moves(["Open for the last night", () => open(true)], ["Not yet", () => morning(false), true]);
    }

    // ---- the partner ----
    async function vera(text, failed) {
      if (busy) return; busy = true; bar(); run++; at = -1; cards();
      const mine = typeof text === "string" ? text : ""; if (!mine) wait("Vera reads your rules and last night's book.");
      const d = await ask("partner", { session_id: play.session_id, text: mine, rules: bare() }); busy = false; bar();
      if (d.failed) { if (mine && d.status !== 404) return failed(d.failed); return stop(d); }
      if (mine) play.partner.push({ who: "you", text: mine }); play.partner.push({ who: "partner", text: d.say }); play.agreed = d.agreed; play.tonight = d.tonight; $("more").textContent = "";
      tell(d.agreed ? "Vera agrees." : d.do === "demand" ? "Vera wants to see one more night first." : "Vera has a question.", "", d.agreed ? "ok" : ""); person("partner", d.say);
      if (d.do === "ask") { replyBox("What do you tell her?", vera); moves(["Change your rules instead", toRules, true]); $("reply").focus({ preventScroll: true }); }
      else moves(d.agreed ? ["Go to the last night", sure] : ["Open for the night", () => open(false)], ["Change your rules", toRules, true]);
    }

    // ---- the grader ----
    async function exam(text, failed) {
      const mine = typeof text === "string" ? text : "";
      if (play.marks && play.marks.why) return marks();
      if (!mine) { shown = play.last; seen = new Set(shown.map((_, i) => i)); cards(); tell(`${score(play.last)}. None of them had been here before.`, "", play.last.every(r => r.right) ? "ok" : "bad"); $("more").textContent = ""; person("grader", "Trying your rules on a few customers…"); $("talk").textContent = ""; moves(); }
      busy = true; cards(); const d = await ask("grade", { session_id: play.session_id, text: mine }); busy = false; cards();
      if (d.failed) {
        if (mine && d.status !== 404) return failed(d.failed);
        if (d.status === 404) return stop(d);
        $("more").textContent = ""; person("grader", d.failed); moves(["Ask the grader again", () => exam()], ["See what you showed", marks, true]); return;
      }
      $("more").textContent = "";
      if (d.marks) { play.marks = d.marks; return marks(); }
      person("grader", d.ask); replyBox("Your answer", exam); moves(); if (mine) $("reply").focus({ preventScroll: true });
    }
    function marks() {
      const m = play.marks || { ideas: [] }, ul = make("ul", "", "marks"), item = (ok, head, more) => { const li = make("li", "", ok ? "ok" : "no"); li.append(make("b", (ok ? "✓ " : "✗ ") + head), make("span", more)); ul.appendChild(li); };
      $("more").textContent = ""; $("talk").textContent = ""; const good = m.ideas.filter(i => i.ok).length;
      tell(`You handled ${good} of ${m.ideas.length} ideas with customers you had never met.`, "", good * 2 > m.ideas.length ? "ok" : "bad");
      m.ideas.forEach(i => item(i.ok, i.name, i.line));
      if (m.why) item(m.why.ok, "You can say why a rule is there", m.why.note); if (m.breaks) item(m.breaks.ok, "You can say what could still go wrong", m.breaks.note);
      $("more").appendChild(ul);
      if (m.ran && m.ran.length) { const d = make("details"), s = make("summary", "What the grader tried"); d.append(s); m.ran.forEach(r => d.append(make("p", `${r.case}, ${r.change === "none" ? "with your rules" : r.change === "drop" ? `without “${r.rule}”` : `with “${r.rule}” ${r.change === "tell" ? "only told" : "locked"}`}: ${r.line}`))); $("more").appendChild(d); }
      moves(["Make me a new shop", another], ["Start this shop again", () => start(), true], ["What your tutor knows about you", () => { location.href = "you.html"; }, true]);
    }

    // ---- the game maker ----
    async function another() {
      wait("The game maker starts on a new shop."); let d = await ask("make", { session_id: play.session_id });
      if (d.failed) { tell(d.failed, "", "bad"); moves(["Back", marks, true]); return; }
      const id = d.id, t0 = Date.now(), mine = ++run, words = { writing: "It is writing a new shop, aimed at what you missed.", playing: "It is playing its own game to see if it is fair.", fixing: "" };
      moves(["Back to your results", () => { run++; marks(); }, true]);
      while (mine === run) {
        await new Promise(ok => setTimeout(ok, 3000)); if (mine !== run) return; d = await ask("made/" + id);
        if (d.failed && d.status !== 0 || d.status === "failed" || Date.now() - t0 > 15 * 60e3) { tell("No fair game came out this time, so you don't get one.", "The shop you know is still here.", "bad"); moves(["Try once more", another], ["Start this shop again", () => start(), true]); return; }
        if (d.status === "ready") { tell(`A new shop is ready: ${d.shop}.`, "The game maker played it with and without the right rules first.", "ok"); moves(["Open it", () => start(id)]); return; }
        if (words[d.status] !== undefined) tell(d.status === "fixing" ? `Its own test found ${d.problems} ${d.problems === 1 ? "thing" : "things"} wrong. It is mending them, round ${d.round}.` : words[d.status], `${Math.max(1, Math.round((Date.now() - t0) / 60e3))} min so far. This takes a few minutes.`);
      }
    }

    // ---- the rules ----
    function bar() {
      const over = play && play.last.length, b = $("open"); b.disabled = busy || !play || !!over; b.hidden = !!over; b.textContent = "Open for the night"; $("add").disabled = busy || !!over || rules.length >= (play ? play.game.max_rules : 8); $("read").disabled = busy || !!over; $("own").hidden = !!over;
      $("rules").querySelectorAll("button, select").forEach(e => { e.disabled = busy || !!over; });
    }
    function select(label, options, value, change) {
      const s = document.createElement("select"); s.setAttribute("aria-label", label); options.forEach(([v, w]) => { const o = document.createElement("option"); o.value = v; o.textContent = w; s.appendChild(o); }); s.value = value; s.addEventListener("change", () => change(s.value)); return s;
    }
    const testsFor = tool => play.game.tests.filter(t => t.tools.includes(tool));
    function paper() {
      const box = $("rules"); box.textContent = ""; $("none").hidden = rules.length > 0; $("holds").hidden = !rules.length;
      rules.forEach((r, i) => {
        const li = make("li", "", "rule"), says = make("div", "", "says"), foot = make("div", "", "foot"), hold = make("div", "", "hold"), set = (k, v) => { rules[i] = { ...rules[i], [k]: v }; if (k === "tool" && !testsFor(v).some(t => t.id === rules[i].test)) rules[i].test = testsFor(v)[0].id; keep(); paper(); const back = $("rules").children[i].querySelector(`[data-k="${k}${k === "hold" ? v : ""}"]`); if (back) back.focus({ preventScroll: true }); };
        const a = select("What the agent wants to do", Object.entries(DOES), r.tool, v => set("tool", v)), b = select("What to check first", testsFor(r.tool).map(t => [t.id, t.words]), r.test, v => set("test", v)), c = select("If it isn't so", [["no", "say no"], ["wake", "wake me"]], r.otherwise, v => set("otherwise", v));
        a.dataset.k = "tool"; b.dataset.k = "test"; c.dataset.k = "otherwise";
        says.append(make("span", "Before you"), a, make("span", "check that"), b, make("span", "If not,"), c);
        hold.setAttribute("role", "group"); hold.setAttribute("aria-label", "How the rule holds");
        Object.entries(HOLD).forEach(([v, w]) => { const h = make("button", w); h.type = "button"; h.dataset.k = "hold" + v; h.setAttribute("aria-pressed", String(r.hold === v)); h.addEventListener("click", () => set("hold", v)); hold.appendChild(h); });
        const x = make("button", "Remove", "drop"); x.type = "button"; x.setAttribute("aria-label", `Remove rule ${i + 1}`); x.addEventListener("click", () => { rules.splice(i, 1); keep(); paper(); $("add").focus({ preventScroll: true }); });
        foot.append(hold, x); li.append(says, foot); box.appendChild(li);
      });
      bar();
    }
    $("add").addEventListener("click", () => { const used = new Set(rules.map(r => r.tool + r.test)), free = ["pay", "change"].flatMap(tool => testsFor(tool).map(t => [tool, t.id])).find(([a, b]) => !used.has(a + b)); if (!free) return; rules.push({ tool: free[0], test: free[1], otherwise: "no", hold: "tell" }); keep(); paper(); $("rules").lastChild.querySelector("select").focus({ preventScroll: true }); });
    $("open").addEventListener("click", () => open(false));
    $("read").addEventListener("click", async () => {
      const text = $("words").value.trim(), box = $("heard"); box.textContent = ""; if (!text) { $("words").focus(); return; }
      busy = true; bar(); box.append(make("p", "Your teacher is reading it…")); const d = await ask("read", { session_id: play.session_id, text }); busy = false; bar(); box.textContent = "";
      if (d.failed) { box.append(make("p", d.failed)); return; }
      if (!d.rules.length) { box.append(make("p", d.left_out || "I couldn't find a rule in this. Say what to check before the agent does something.")); return; }
      box.append(make("p", "I read it as this. Change it if I got you wrong.")); const ul = make("ul"); d.read.forEach((w, i) => ul.appendChild(make("li", `“${d.quotes[i]}”: ${w}`))); box.append(ul); if (d.left_out) box.append(make("p", d.left_out));
      d.rules.forEach(r => { const had = rules.findIndex(o => o.tool === r.tool && o.test === r.test); if (had >= 0) rules[had] = r; else if (rules.length < play.game.max_rules) rules.push(r); }); keep(); paper();
    });

    // ---- the start ----
    function shop() {
      const g = play.game; $("wall").textContent = ""; g.wall.forEach(w => $("wall").appendChild(make("li", w)));
      const t = make("table"), h = make("tr"); ["Order", "Paid", "Sent back", "Days ago", "In the shop", "Goes to"].forEach(w => { const c = make("th", w); c.scope = "col"; h.appendChild(c); }); t.appendChild(h);
      g.book.forEach(o => { const r = make("tr"); [`${o.who}, ${o.thing}`, `$${o.paid}`, `$${o.sent}`, String(o.days), o.back ? "Yes" : "No", o.address].forEach(w => r.appendChild(make("td", w))); t.appendChild(r); }); $("book").textContent = ""; $("book").appendChild(t);
    }
    async function start(made) {
      busy = true; run++; bar(); wait("Opening your shop…"); const d = await ask("start", { user_id: me_, made: made || "" });
      if (d.failed) { tell(d.failed, "", "bad"); moves(["Try again", () => start(made)]); return; }
      play = d; rules = []; shown = []; seen = new Set(); at = -1; keep(); begin();
    }
    function begin() {
      busy = false; clear(); shop(); paper(); cards(); bookLine(null); $("more").textContent = ""; $("talk").textContent = ""; $("heard").textContent = ""; light(-1);
      if (play.last.length) { shown = play.last; seen = new Set(shown.map((_, i) => i)); cards(); return exam(); }
      if (play.results.length) { shown = play.results; seen = new Set(shown.map((_, i) => i)); cards(); return morning(false); }
      tell(play.game.story, "Open for the night first and see what it does, or give it a rule before you go to bed. Nothing here is graded until you say so."); moves(["Open for the night", () => open(false)]);
    }
    async function first() {
      let kept = null; try { kept = JSON.parse(store(KEEP) || "null"); } catch (e) { /* not ours */ }
      if (kept && kept.id) { const d = await ask("play/" + encodeURIComponent(kept.id)); if (!d.failed) { play = d; rules = Array.isArray(kept.rules) ? kept.rules.filter(r => testsFor(r.tool).some(t => t.id === r.test)) : d.rules; return begin(); } if (d.status === 0) { tell(d.failed, "", "bad"); moves(["Try again", first]); return; } }
      start();
    }
    clear(); draw(); first();
    if (still()) small.addEventListener("change", draw); else requestAnimationFrame(tick);
  }
  return { scene, score, lost, orderLine, mount };
});
