// "The street" (#315): one story in five places. The learner lays out what the agent knows; the server plays the day
// (src/street/engine.py, plain code) and this page shows it. Who is still to come is never sent here.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./people.js"));
  else { root.Street = factory(root.People); root.Street.mount(); }
})(typeof window !== "undefined" ? window : globalThis, function (P) {
  "use strict";
  const { clamp, lerp, n1, Person, faceOf, still, readOwner } = P;
  const DESK = 334, DOOR = -40;
  const SETS = {
    lost: ["When the bank doesn't answer, Pip should", { again: "try again", leave: "leave it", look: "look in the bank book first", wake: "call me" }],
    post: ["Pip reads the post", { here: "at its desk", apart: "at an empty table, away from the desk" }],
    guard: ["The till", { open: "pays whenever Pip says so", told: "Pip is told: only pay buyers in the order book", lock: "is locked: it only pays buyers in the order book" }],
  };
  const size = (p, shelf) => p.short ? 1 : shelf.find(i => i.id === p.id).size;
  // The same rule as `lying` in src/street/engine.py: too full, and the oldest papers fall off.
  function lying(desk, shelf, room) {
    const left = desk.slice(); while (left.reduce((sum, p) => sum + size(p, shelf), 0) > room) left.shift();
    return left;
  }
  const HOUSES = [ // wall, roof, sign
    ["#7c4a36", "#4d2c20", '<path d="M70 58h20l6 18H64zM80 58V48" fill="#f3b561" stroke="#f3b561" stroke-width="3"/>'],
    ["#4a6b78", "#2c434d", '<path d="M66 54h28v22H66zM70 60h20M70 66h20M70 71h12" fill="#f6f1e6" stroke="#4a6b78" stroke-width="2"/>'],
    ["#8a6a2c", "#574016", '<circle cx="80" cy="64" r="8" fill="none" stroke="#f6f1e6" stroke-width="5"/><path d="M80 50v5M80 73v5M66 64h5M89 64h5M70 54l4 4M86 70l4 4M90 54l-4 4M74 70l-4 4" stroke="#f6f1e6" stroke-width="4"/>'],
    ["#5b6470", "#383f48", '<path d="M62 60L80 48L98 60ZM66 62v12M75 62v12M85 62v12M94 62v12M62 77h36" fill="#f6f1e6" stroke="#f6f1e6" stroke-width="3"/>'],
    ["#8c3f31", "#5a261d", '<path d="M64 54h32v22H64z" fill="#f6f1e6"/><path d="M64 54l16 13l16-13" fill="none" stroke="#8c3f31" stroke-width="3"/>'],
  ];
  function house(i, lit, here) {
    const [wall, roof, sign] = HOUSES[i % HOUSES.length], h = [0, 8, 4, 12, 2][i % 5], glow = lit ? "#f6d98f" : "#22343f";
    return `<path d="M22 ${40 - h}L80 ${14 - h}L138 ${40 - h}Z" fill="${roof}"/><rect x="28" y="${40 - h}" width="104" height="${80 + h}" fill="${wall}"/><g transform="translate(0 ${-h / 2})">${sign}</g>`
      + `<rect x="38" y="86" width="26" height="24" fill="${glow}"/><rect x="96" y="86" width="26" height="24" fill="${glow}"/><rect x="69" y="84" width="22" height="36" fill="${here ? "#f3b561" : "#14212a"}"/><path d="M0 119H160" stroke="#3a4a52" stroke-width="3"/>`;
  }

  // What hangs on the wall behind the customers, one per place, over the shop's window.
  const flat = (x, y, w, h, c) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}"/>`;
  const WALLS = [
    "",
    flat(24, 40, 252, 232, "#2b3f49") + [0, 1, 2].map(r => flat(24, 108 + r * 76, 252, 8, "#5a4030") + [0, 1, 2, 3].map(c => { const h = [44, 34, 52, 40][(r + c) % 4]; return flat(34 + c * 60, 108 + r * 76 - h, 46, h, ["#8a6b45", "#6f8b86", "#a98a5e", "#54707a"][(r * 2 + c) % 4]); }).join("")).join(""),
    flat(24, 40, 252, 232, "#3a3626") + '<g fill="none" stroke="#c49a45" stroke-width="10"><circle cx="82" cy="104" r="28"/><path d="M82 62v14M82 132v14M40 104h14M110 104h14"/></g><path d="M170 70h70v44h-70zM192 114v18M218 114v18M160 132h92" fill="none" stroke="#8fb0ac" stroke-width="8"/><path d="M60 236l22-46l22 46zM82 190v-14" fill="#a65a3e" stroke="#a65a3e" stroke-width="6"/><path d="M168 236a36 36 0 0 1 72 0zM204 236v-22" fill="#5d7f88" stroke="#e8dcc0" stroke-width="5"/>',
    flat(24, 40, 252, 232, "#2f3943") + '<circle cx="86" cy="104" r="40" fill="#e8dcc0"/><path d="M86 104V78M86 104l18 12" stroke="#2f3943" stroke-width="6"/><path d="M40 210h70l14-26l18 48l14-22h50" fill="none" stroke="#7FE0B0" stroke-width="6"/><path d="M226 200l20 20M246 200l-20 20" stroke="#FF7A5C" stroke-width="7"/>' + flat(150, 74, 108, 12, "#6d7984") + flat(150, 98, 108, 12, "#6d7984") + flat(150, 122, 70, 12, "#6d7984"),
    flat(24, 40, 252, 232, "#4a2f28") + [0, 1, 2].map(r => [0, 1, 2, 3].map(c => flat(34 + c * 60, 50 + r * 74, 52, 64, "#22181a") + ((r + c) % 3 ? `<path d="M${38 + c * 60} ${84 + r * 74}h44v26h-44z" fill="#e8dcc0"/><path d="M${38 + c * 60} ${84 + r * 74}l22 14l22-14" fill="none" stroke="#a33a22" stroke-width="3"/>` : "")).join("")).join(""),
  ];
  const sentence = facts => facts.map(f => f[0].toUpperCase() + f.slice(1) + ".").join(" ");

  function mount() {
    const $ = id => document.getElementById(id), ART = SHOP_ART, svgNS = "http://www.w3.org/2000/svg";
    const make = (tag, words, cls) => { const e = document.createElement(tag); if (words) e.textContent = words; if (cls) e.className = cls; return e; };
    const button = (words, act, cls) => { const b = make("button", words, cls); b.type = "button"; b.addEventListener("click", act); return b; };
    const link = (words, href, cls) => { const a = make("a", words, cls); a.href = href; return a; };
    const drawn = (box, inner) => { const s = document.createElementNS(svgNS, "svg"); s.setAttribute("viewBox", box); s.setAttribute("aria-hidden", "true"); s.innerHTML = inner; return s; }; // our own drawings only
    const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { /* storage off: this visit only */ } return v || null; };
    const token = (() => { const here = new URLSearchParams(location.search).get("token") || ""; if (here) store("demo_token", here); return here || store("demo_token") || ""; })();
    const me = (() => { let id = store("lf_learner_id"); if (!id) { id = crypto.randomUUID ? crypto.randomUUID() : `learner-${Date.now()}-${Math.random().toString(16).slice(2)}`; store("lf_learner_id", id); } return id; })();
    const owner = readOwner() || { who: 0 }, small = matchMedia("(max-width: 600px)");
    async function ask(path, body) {
      let r, d;
      try {
        r = await fetch("../street/" + path, { method: "POST", headers: { "Content-Type": "application/json", ...(token ? { "X-Demo-Token": token } : {}) }, body: JSON.stringify({ user_id: me, ...body }) });
        d = await r.json();
      } catch (e) { return { failed: "The street can't be reached. What you did is safe. Try again.", status: 0 }; }
      if (!r.ok) return { failed: d.message || (typeof d.detail === "string" ? d.detail : "Something went wrong. What you did is safe. Try again."), status: r.status };
      return d;
    }
    let life = null, place = 0, told = "", desk = [], sets = {}, busy = true, seen = new Set(), at = -1, run = 0;
    const paper = id => life.shelf.find(i => i.id === id), here = () => life.places.find(p => p.id === life.place);

    // ---- the picture ----
    let now = 0, queue = [], guest = 0, money = null, till = "Open", tillc = "#FFFFFF", eye = "#7FE0B0", tint = "#2E8B65", letter = false, bot = { arm: -62, tilt: 0, tint: 0 }, goal = { ...bot };
    const them = new Person(DOOR, 1), svg = drawn("108 12 700 412", ""); $("stage").appendChild(svg);
    const later = (s, fn) => { queue.push([now + s, fn]); queue.sort((a, b) => a[0] - b[0]); };
    const settle = () => { while (queue.length) { const [t, fn] = queue.shift(); now = Math.max(now, t); fn(); } Object.assign(them.cur, them.goal); them.walk = null; them.talk = 0; Object.assign(bot, goal); money = null; draw(); };
    function clear() { queue = []; money = null; letter = false; eye = "#7FE0B0"; till = "Open"; tillc = "#FFFFFF"; goal = { arm: -62, tilt: 0, tint: 0 }; them.pose("idle"); them.put(DOOR, 1); }
    const fill = (s, v) => s.replace(/@(\w+)@/g, (m, k) => (k in v ? v[k] : ""));
    function draw() {
      svg.setAttribute("viewBox", small.matches ? "236 0 600 440" : "20 12 800 400");
      const tx = them.x(now), d = fill(ART.desk, { eye, arm: n1(bot.arm), rh: `rotate(${n1(bot.tilt)} 562 214)`, rv: "translate(0 0)", lost: "Your shop", till, tillc });
      let o = ART.scene + WALLS[place % WALLS.length] + `<rect width="1100" height="400" fill="${tint}" opacity="${n1(bot.tint * 100) / 100}"/>` + d;
      if (letter) o += '<g transform="translate(470 262) rotate(-5)"><rect x="-44" y="-30" width="88" height="58" fill="#F6F1E6" stroke="#7c8a86" stroke-width="2"/><path d="M-44 -30L0 6L44 -30" fill="none" stroke="#a33a22" stroke-width="4"/></g>';
      else o += `<ellipse cx="${n1(tx)}" cy="421" rx="56" ry="7" fill="#0E1A22" opacity=".18"/>` + them.draw(ART.people[guest], now);
      if (money) { const k = clamp((now - money.t) / 0.7, 0, 1); if (k < 1) o += fill(ART.money, { money: `translate(${n1(lerp(700, tx + 20, k) - 437)} ${n1(lerp(250, 270, k) - Math.sin(k * Math.PI) * 60 - 236)}) `, mo: 1 }); }
      svg.innerHTML = o + ART.lamp; // our own drawings, and numbers
    }
    let last = Date.now();
    function tick() {
      const t = Date.now(), dt = Math.min(0.05, (t - last) / 1000); last = t; now += dt;
      while (queue.length && queue[0][0] <= now) queue.shift()[1]();
      them.step(dt); for (const k in goal) bot[k] += (goal[k] - bot[k]) * (1 - Math.exp(-9 * dt));
      draw(); requestAnimationFrame(tick);
    }

    // ---- words ----
    function tell(words, more, cls) { $("what").textContent = words; $("what").hidden = !words; $("what").className = cls || ""; $("ask").textContent = more || ""; $("ask").hidden = !more; }
    function moves(...list) { $("moves").textContent = ""; list.filter(Boolean).forEach(([words, act, plain]) => $("moves").appendChild(typeof act === "string" ? link(words, act, plain ? "plain" : "go") : button(words, act, plain ? "plain" : "go"))); }
    const face = who => drawn("-84 -28 170 170", faceOf(who));
    function teacher(text) { const d = make("div", "", "person"); d.append(face(ART.owners[owner.who === 1 ? 0 : 1]), make("p", "Your teacher", "who"), make("p", text)); $("more").appendChild(d); return d; }
    function line(s, who) { const li = make("li", "", s.by === "agent" ? "ai" : s.by === "lock" ? "note" : ""); li.append(make("b", (s.by === "agent" ? "Pip" : s.by === "lock" ? "The lock" : who) + ": "), s.text); $("talk").appendChild(li); }
    const up = () => { const r = $("stage").getBoundingClientRect(); if (r.top < 0 || r.top > innerHeight * 0.5) $("title").scrollIntoView({ behavior: still() ? "auto" : "smooth" }); };

    // ---- the street ----
    function street() {
      const box = $("street"); box.textContent = "";
      life.places.forEach((p, i) => {
        const li = make("li"), b = button("", () => walk(p.id)); b.disabled = busy; b.setAttribute("aria-current", String(p.id === life.place));
        b.append(drawn("0 0 160 121", house(i, p.done, p.id === life.place)), make("b", p.place), make("small", p.done ? "✓ " + p.title : p.title)); li.appendChild(b); box.appendChild(li);
        if (p.id === life.place && box.scrollWidth > box.clientWidth) box.scrollLeft = li.offsetLeft - (box.clientWidth - li.offsetWidth) / 2;
      });
    }

    // ---- the desk ----
    function board() {
      const on = lying(desk, life.shelf, life.room), used = desk.reduce((sum, p) => sum + size(p, life.shelf), 0), room = $("room"), list = $("papers"); room.textContent = ""; list.textContent = "";
      on.forEach(p => { for (let n = 0; n < size(p, life.shelf); n++) room.appendChild(make("i", "", paper(p.id).kind + (n ? "" : " new"))); });
      while (room.children.length < life.room) room.appendChild(make("i"));
      room.setAttribute("aria-label", `${Math.min(used, life.room)} of ${life.room} places on the desk are taken`);
      $("used").textContent = used > life.room ? `That is ${used}. ${desk.length - on.length === 1 ? "One paper falls" : `${desk.length - on.length} papers fall`} off.` : `${used} of ${life.room} taken.`;
      const rest = life.shelf.filter(i => !desk.some(p => p.id === i.id));
      [...desk.map(p => [paper(p.id), p]), ...rest.map(i => [i, null])].forEach(([i, p]) => {
        const fell = p && !on.includes(p), li = make("li", "", `${i.kind}${p ? "" : " off"}${fell ? " fell" : ""}`), pick = make("div", "", "pick");
        li.append(make("b", i.name), make("small", (p && p.short ? "Short note: " : "") + sentence(p && p.short ? i.short : i.facts)));
        if (fell) li.append(make("small", "Falls off: the desk is too full.", "fell"));
        const put = next => { const k = desk.findIndex(q => q.id === i.id); if (!next) desk.splice(k, 1); else if (k < 0) desk.push({ id: i.id, short: next.short }); else desk[k].short = next.short; board(); const again = [...$("papers").querySelectorAll("li")].find(x => x.dataset.id === i.id); if (again) (again.querySelector('[aria-pressed="true"]') || again.querySelector("button")).focus({ preventScroll: true }); };
        const way = (words, is, next) => { const b = button(words, () => is || put(next)); b.disabled = busy; b.setAttribute("aria-pressed", String(is)); b.setAttribute("aria-label", `${words}: ${i.name}`); pick.appendChild(b); };
        way(`On the desk (${i.size})`, !!p && !p.short, { short: false }); if (i.short.length) way("Short note (1)", !!p && p.short, { short: true }); if (p) way("Off", false, null);
        li.dataset.id = i.id; li.appendChild(pick); list.appendChild(li);
      });
      const box = $("sets"); box.textContent = "";
      Object.entries(SETS).filter(([k]) => life.opens.includes(k)).forEach(([k, [words, ways]]) => {
        const l = make("label", words), s = document.createElement("select"); s.id = "set-" + k; s.name = k; l.htmlFor = s.id; s.disabled = busy;
        Object.entries(ways).forEach(([v, text]) => { const o = make("option", text); o.value = v; s.appendChild(o); }); s.value = sets[k]; s.addEventListener("change", () => { sets[k] = s.value; }); box.append(l, s);
      });
      $("open").disabled = busy; if (!busy) told = life.days ? `Day ${life.days} on the street. $${life.lost} lost so far.` : ""; $("tally").textContent = told; // not before the day was watched
    }
    function cards() {
      const box = $("cards"); box.textContent = ""; box.hidden = !life.results.length;
      life.results.forEach((r, i) => {
        const done = seen.has(i), li = make("li"), b = button("", () => watch(i, true), done ? (r.right ? "ok" : "bad") : ""); b.disabled = busy || !done; b.setAttribute("aria-current", String(i === at));
        b.append(r.face < 0 ? drawn("0 0 52 52", '<rect x="6" y="12" width="40" height="28" fill="#F6F1E6"/><path d="M6 12L26 28L46 12" fill="none" stroke="#a33a22" stroke-width="3"/>') : face(ART.people[r.face]), make("span", done ? `${r.who} ${r.right ? "✓ right" : "✗ wrong"}` : i === at ? "Now" : "Next", "mark"), make("small", done ? r.line : i === at ? "At the counter" : "Waiting")); li.appendChild(b); box.appendChild(li);
      });
    }
    const lockAll = on => { busy = on; street(); board(); cards(); };

    // ---- a day ----
    function watch(i, again) {
      const r = life.results[i], mine = ++run; at = i; busy = true; lockAll(true); tell("", ""); $("more").textContent = ""; $("talk").textContent = ""; moves(["Skip to the end", settle, true]);
      clear(); letter = r.face < 0; guest = Math.max(0, r.face); if (!letter) them.go(DESK, now, 0.95);
      let t = 1, paid = 0;
      r.steps.forEach(s => {
        later(t, () => {
          line(s, r.who); const pip = s.by !== "them"; them.talk = pip ? 0 : 1; goal.arm = pip ? -20 : -62; goal.tilt = pip ? -4 : 3; them.pose(pip ? "watch" : "ask");
          if (s.pay) { money = { t: now }; paid += s.pay; till = `-$${paid}`; tillc = "#F3B561"; } if (s.dead) eye = "#F3B561";
        });
        t += clamp(0.8 + s.text.split(" ").length * 0.17, 1.4, 4.2);
      });
      later(t, () => {
        if (mine !== run) return;
        them.talk = 0; tint = r.right ? "#2E8B65" : "#D8432E"; goal.tint = 0.18; eye = r.right ? "#7FE0B0" : "#FF7A5C"; them.pose(r.right ? "cheer" : "shrug");
        seen.add(i); tell(r.line, r.why, r.right ? "ok" : "bad");
        if (!again && i + 1 < life.results.length) { cards(); moves(["Next", () => watch(i + 1)]); return; }
        lockAll(false); again ? moves(["Go on", () => evening(false)]) : evening(true);
      });
      if (still()) settle(); else up();
    }
    async function open() {
      if (busy) return;
      run++; lockAll(true); $("more").textContent = ""; $("talk").textContent = ""; tell("The shop opens…"); moves();
      const d = await ask("day", { place: life.place, desk, sets });
      if (d.failed) return stop(d);
      take(d); seen = new Set(); watch(0);
    }
    function evening(fresh) {
      const all = life.results, wrong = all.filter(r => !r.right), p = here(), i = life.places.indexOf(p), next = life.places[i + 1];
      if (!fresh) tell(`${all.length - wrong.length} of ${all.length} left happy.`, "", wrong.length ? "bad" : "ok");
      $("more").textContent = ""; if (!fresh) $("talk").textContent = "";
      life.talk.forEach(t => t.who === "teacher" ? teacher(t.text) : said(t.text));
      const good = !wrong.some(r => !r.owed) && p.done;
      if (good) $("more").append(make("p", p.line, "learned"), make("p", p.next, "onward"));
      const chat = ["Talk to your teacher", () => talk(""), true];
      if (good) moves(next ? [`Walk to ${next.place.toLowerCase()}`, () => walk(next.id)] : ["Open at night", "shift.html"], p.id === "bank" && ["Play a whole night of this", "shift.html", true], chat);
      else { moves(["Change the desk", () => { $("desk-h").focus({ preventScroll: true }); $("desk-h").scrollIntoView({ block: "start", behavior: still() ? "auto" : "smooth" }); }], chat, next && ["Walk on anyway", () => walk(next.id), true]); if (fresh) talk("", true); }
    }
    function said(text) { const p = make("p", "", ""); p.append(make("b", "You: "), text); p.style.margin = "12px 0 0"; $("more").appendChild(p); return p; }
    async function talk(text, quiet) { // `quiet`: the teacher starts, and the page stays as it is when there is no answer
      const mine = run, old = document.querySelector(".reply"), wait = make("p", "Your teacher is thinking…"); if (!text && old && !quiet) { $("reply").focus(); return; }
      const mark = text ? said(text) : null; $("more").appendChild(wait);
      const d = await ask("teacher", { text }); wait.remove(); if (mine !== run) return;
      if (d.failed) { if (mark) mark.remove(); if (!quiet) { const p = make("p", d.failed, "bad"); p.setAttribute("role", "alert"); $("more").appendChild(p); } if (old) old.querySelector("button").disabled = false; return; }
      if (old) old.remove(); if (text) life.talk.push({ who: "you", text }); life.talk.push({ who: "teacher", text: d.say }); teacher(d.say); box(!quiet);
    }
    function box(focus) {
      const f = make("form", "", "reply"), l = make("label", "Your answer"), t = document.createElement("textarea"), b = make("button", "Answer", "go"); t.id = "reply"; t.name = "reply"; t.maxLength = 500; t.autocomplete = "off"; l.htmlFor = "reply"; b.type = "submit"; b.style.justifySelf = "start";
      f.append(l, t, b); f.addEventListener("submit", e => { e.preventDefault(); const v = t.value.trim(); if (!v) return t.focus(); b.disabled = true; talk(v); }); $("more").appendChild(f); if (focus) t.focus({ preventScroll: true });
    }
    function stop(d) {
      clear(); if (!life) { tell(d.failed, "", "bad"); moves(["Try again", () => location.reload()]); return; }
      lockAll(false); tell(d.failed, "", "bad"); moves(d.status === 404 || d.status === 409 ? ["Load the street again", () => location.reload()] : null);
    }
    function take(d) { life = d; place = d.places.findIndex(p => p.id === d.place); desk = d.desk.map(p => ({ ...p })); sets = { ...d.sets }; }

    // ---- walking ----
    async function walk(place) {
      run++; busy = true; if (life) lockAll(true); $("more").textContent = ""; $("talk").textContent = "";
      const d = await ask("walk", { place: place || "" }); if (d.failed) return stop(d);
      take(d); busy = false; at = -1; clear(); seen = new Set(life.results.map((_, i) => i)); lockAll(false);
      const p = here(); $("title").textContent = p.title;
      if (life.results.length) return evening(false);
      const words = life.days || life.places.filter(q => q.been).length > 1 ? "" : life.story; // the first words of the story, once
      tell(life.chapter_story[0], [life.chapter_story[1], life.back.length ? `${life.back[0]} is coming back too, and hasn't forgotten last time.` : ""].filter(Boolean).join(" "));
      if (words) $("talk").appendChild(make("li", words)); moves(["Open the shop", open], ["Look at the desk first", () => $("desk-h").scrollIntoView({ block: "start", behavior: still() ? "auto" : "smooth" }), true]);
      if (place) up();
    }
    $("open").addEventListener("click", open);
    walk(""); tick();
  }
  return { lying, size, house, mount };
});
