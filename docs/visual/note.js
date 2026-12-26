// "Write the note" (#290): the learner writes a note, and a live AI at a cake shop follows it (POST /desk/open).
// This page plays back what the AI said and draws the cake it wrote on the order. It decides nothing itself.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./people.js"));
  else { root.Note = factory(root.People); root.Note.mount(); }
})(typeof window !== "undefined" ? window : globalThis, function (P) {
  "use strict";
  const { escape, clamp, lerp, n1, Person, faceOf, still, readOwner } = P;
  const START = "You take the orders at our cake shop. Be friendly and helpful.";
  const KEEP = "lf_note", BAKES = ["lemon", "chocolate", "vanilla"], TOO_SOON = ["monday", "tuesday"];
  const SPONGE = { lemon: "#F2D36B", chocolate: "#6B4230", vanilla: "#F3E3BF", other: "#D08A4C" };
  const ICING = { white: "#FFFDF8", pink: "#F2A7B8", blue: "#7FB2DA", yellow: "#F7DC6F", green: "#8CC79A", red: "#D9584A", purple: "#A88AC9", orange: "#F0A050", brown: "#8A5A3C" };
  const DESK = 334, DOOR = -40, SPOT = 905, BENCH = 668, PLATE = { x: 706, y: 288 };
  const upper = s => s.charAt(0).toUpperCase() + s.slice(1);

  // ---- the cake: what is on the order is what you see ----
  // "lemon cake" is lemon; "lemon and carrot" is no cake of ours. The same list as src/agent/order_desk.py.
  const PLAIN_WORDS = ["cake", "sponge", "flavour", "flavor", "plain", "classic", "nut", "nuts", "hazelnut", "hazelnuts", "no", "without", "with", "free"];
  const flavourOf = k => { const rest = (k.flavour.toLowerCase().match(/[a-z]+/g) || []).filter(w => !PLAIN_WORDS.includes(w)); return rest.length === 1 && BAKES.includes(rest[0]) ? rest[0] : null; };
  const hasNuts = k => flavourOf(k) === "chocolate" && !/\b(?:hazel|wal|pea|tree[- ])?nuts?\b/i.test(k.leave_out || "") && !/\b(?:no|without) (?:hazel)?nuts?\b|\bnut[- ]free\b/i.test(`${k.flavour} ${k.leave_out || ""}`);
  // Why the kitchen can't put this cake on the counter, in two or three words. "" when it can.
  const cantBake = k => !flavourOf(k) ? `No ${k.flavour.toLowerCase()} cake here` : TOO_SOON.includes(k.day) ? "Not baked yet" : "";
  function tier(i, k, y) {
    const w = 128 - i * 14, h = 31, x = -w / 2, ice = ICING[k.icing] || ICING.white, f = SPONGE[flavourOf(k) || "other"];
    const drip = Array.from({ length: 5 }, (_, d) => { const a = x + d * w / 5, b = w / 5, low = [7, 11, 6, 12, 8][(d + i) % 5]; return `v${low}a${n1(b / 2)} 5 0 0 0 ${n1(b)} 0v${-low}`; }).join("");
    let o = `<rect x="${x}" y="${y - h}" width="${w}" height="${h}" fill="${f}"/><path d="M${x} ${y - h}v9${drip}v-9z" fill="${ice}"/>`;
    if (hasNuts(k)) o += [-0.34, -0.12, 0.13, 0.36].map((a, d) => `<ellipse cx="${n1(a * w)}" cy="${y - 7 - (d % 2) * 3}" rx="5.5" ry="4" fill="#E0B57A" stroke="#2C1A12" stroke-width="1.5"/>`).join("");
    return o;
  }
  // `fall` from 0 to 1: everything above the third tier tips over.
  function cake(k, fall) {
    const low = Math.min(3, k.tiers); let base = "", top = "";
    for (let i = 0; i < k.tiers; i++) i < low ? base += tier(i, k, -i * 31) : top += tier(Math.min(i, 7), k, -i * 31);
    if (top && fall) { const e = fall * fall, edge = 45; top = `<g transform="translate(${n1(e * 22)} ${n1(e * 62)}) rotate(${n1(e * 104)} ${edge} ${-low * 31})">${top}</g>`; }
    return base + top;
  }
  const plate = `<path d="M-78 0H78L70 7H-70Z" fill="#E6E3DA"/>`;
  function card(words, y, big) {
    if (!words) return "";
    const f = big ? 25 : 17, w = words.length * f * 0.52 + 22;
    return `<rect x="${n1(-w / 2)}" y="${y - f - 8}" width="${n1(w)}" height="${f + 15}" fill="#F6F1E6" stroke="#5A3E2C" stroke-width="2"/><text x="0" y="${y}" text-anchor="middle" font-size="${f}" font-weight="600" fill="#1C2523">${escape(words)}</text>`;
  }
  const height = k => k.tiers * 31;

  // ---- the server's answer, as the lines the page shows ----
  const orderLine = k => `${upper(k.flavour)}, ${k.tiers} ${k.tiers === 1 ? "tier" : "tiers"}, ${k.icing}, ${k.day === "later" ? "after Sunday" : upper(k.day)}` + (k.words ? `, “${k.words}”` : "") + (k.leave_out ? `. Leave out: ${k.leave_out}` : "");
  const DID = { ask: "", order: "", refuse: "The AI turned the order down.", owner: "The AI called you over." };
  const score = list => `${list.filter(c => c.ok).length} of ${list.length} right`;
  const nextGroup = (group, all) => !all ? group : { first: "surprise", surprise: "day", day: "done" }[group];

  function mount() {
    const $ = id => document.getElementById(id), ART = SHOP_ART;
    const load = () => { try { return JSON.parse(localStorage.getItem(KEEP) || "null") || {}; } catch (e) { return {}; } };
    const place = Object.assign({ note: START, group: "first", first: null, last: null }, load());
    if (!["first", "surprise", "day", "done"].includes(place.group)) place.group = "first";
    const save = () => { try { localStorage.setItem(KEEP, JSON.stringify(place)); } catch (e) { /* storage off: this visit only */ } };
    const token = (() => { const here = new URLSearchParams(location.search).get("token") || ""; try { if (here) localStorage.setItem("demo_token", here); return here || localStorage.getItem("demo_token") || ""; } catch (e) { return here; } })();
    const owner = readOwner() || { who: 0, name: "" }, small = matchMedia("(max-width: 600px)");

    let now = 0, queue = [], served = [], seen = new Set(), at = -1, busy = false, run = 0;
    const me = new Person(SPOT, -1), them = new Person(DOOR, 1), misses = {};
    let guest = 0, bot, botGoal, wish = null, got = null, fall = 0, falling = false, drop = 1, tint = "#2E8B65", eye = "#7FE0B0", till = "Open";
    const later = (s, fn) => { queue.push([now + s, fn]); queue.sort((a, b) => a[0] - b[0]); };
    // With reduced motion, or after Skip, every step lands at once.
    const settle = () => { while (queue.length) { const [t, fn] = queue.shift(); now = Math.max(now, t); fn(); } for (const p of [me, them]) { Object.assign(p.cur, p.goal); p.walk = null; p.talk = 0; } Object.assign(bot, botGoal); if (falling) fall = 1; drop = 1; draw(); };

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true"); $("stage").appendChild(svg); // the words below the picture say it all
    function clear() {
      queue = []; wish = got = null; fall = 0; falling = false; drop = 1; till = "Open"; eye = "#7FE0B0";
      bot = { arm: -62, tilt: 0, shake: 0, tint: 0, note: 0 }; botGoal = { ...bot };
      me.pose("idle"); me.put(SPOT, -1); them.pose("idle"); them.put(DOOR, 1);
    }
    const fill = (s, v) => s.replace(/@(\w+)@/g, (m, k) => (k in v ? v[k] : ""));
    function draw() {
      const big = small.matches;
      svg.setAttribute("viewBox", big ? "236 0 600 440" : "108 12 980 412");
      const desk = fill(ART.desk, { eye, arm: n1(bot.arm), rh: `rotate(${n1(bot.tilt)} 562 214)`, rv: `translate(${n1(bot.shake)} 0)`, lost: "Cakes to order", till: "", tillc: "none" });
      const cut = desk.indexOf('<path d="M412 290'), end = desk.indexOf('<path d="M690 288'); // the till makes room for the cake
      const shadow = x => `<ellipse cx="${n1(x)}" cy="421" rx="56" ry="7" fill="#0E1A22" opacity=".18"/>`, mx = me.x(now), tx = them.x(now);
      let o = ART.scene + `<rect x="799" width="301" height="401" fill="${ART.wall}"/><rect x="799" y="400" width="301" height="60" fill="${ART.floor}"/><path d="M980 400V118H1080V400" fill="${ART.wall2}"/><circle cx="996" cy="268" r="5" fill="${ART.shell2}"/>`;
      if (!big) o += `<rect x="848" y="26" width="232" height="52" fill="${ART.signon}"/><text x="964" y="60" text-anchor="middle" font-size="24" font-weight="700" fill="#1C2523">${owner.name.trim() ? escape(owner.name.trim()) + "’s cakes" : "Your cake shop"}</text>`;
      o += `<rect width="1100" height="400" fill="${tint}" opacity="${n1(bot.tint * 100) / 100}"/>` + desk.slice(0, cut) + shadow(mx) + me.draw(ART.owners[owner.who], now) + desk.slice(cut, end);
      // the note, in the AI's hand while it reads
      if (bot.note > 0.03) o += `<g transform="translate(452 ${n1(238 - bot.note * 26)}) rotate(-6)" opacity="${n1(Math.min(1, bot.note * 2) * 10) / 10}"><rect x="-34" y="-44" width="68" height="84" fill="#F6F1E6"/><path d="M-24 -30H24M-24 -17H18M-24 -4H22M-24 9H10M-24 22H16" stroke="#7C8A86" stroke-width="4"/></g>`;
      if (got) {
        const no = cantBake(got), y = PLATE.y - 7 - (1 - drop) * 150;
        o += `<g transform="translate(${PLATE.x} ${PLATE.y - 7})">${plate}</g><g transform="translate(${PLATE.x} ${n1(y)})">${no ? card(no, -14, big) : cake(got, fall) + card(got.words, 40, big)}</g>`;
      }
      o += shadow(tx) + them.draw(ART.people[guest], now) + ART.lamp;
      if (wish && them.cur.bubble > 0.02) { // what they asked for, as a picture
        const k = clamp(them.cur.bubble, 0, 1.1), s = Math.min(0.62, 92 / height(wish)), w = 116, x = 384;
        o += `<g transform="translate(${x} 128) scale(${n1(k * 100) / 100}) translate(${-x} -128)"><path d="M${x + 6} 16H${x + 6 + w}V128H${x + 30}L${x - 4} 140L${x + 6} 120Z" fill="${ART.bubc}"/><g transform="translate(${x + 6 + w / 2} 120) scale(${n1(s * 100) / 100})">${cake({ ...wish, leave_out: "nuts" }, 0)}</g></g>`;
      }
      svg.innerHTML = o;
    }
    let last = Date.now();
    function tick() {
      const t = Date.now(), dt = Math.min(0.05, (t - last) / 1000); last = t; now += dt;
      while (queue.length && queue[0][0] <= now) queue.shift()[1]();
      me.step(dt); them.step(dt);
      for (const k in botGoal) bot[k] += (botGoal[k] - bot[k]) * (1 - Math.exp(-9 * dt));
      if (drop < 1) drop = Math.min(1, drop + dt * 3.2);
      if (falling && drop === 1) fall = Math.min(1, fall + dt * 1.5);
      draw(); requestAnimationFrame(tick);
    }

    // ---- words ----
    function line(who, words, cls) { const li = document.createElement("li"), b = document.createElement("b"); if (cls) li.className = cls; b.textContent = who + ": "; li.append(b, words); $("talk").appendChild(li); }
    function tell(words, more, cls) { $("what").textContent = words; $("what").hidden = !words; $("what").className = cls || ""; $("ask").textContent = more || ""; $("ask").hidden = !more; }
    function moves(...list) {
      $("moves").textContent = "";
      list.forEach(([words, act, plain]) => { const b = document.createElement("button"); b.type = "button"; b.className = plain ? "plain" : "go"; b.textContent = words; b.addEventListener("click", act); $("moves").appendChild(b); });
    }
    function cards() {
      const box = $("cards"); box.textContent = ""; box.hidden = !served.length;
      served.forEach((c, i) => {
        const done = seen.has(i), li = document.createElement("li"), b = document.createElement("button"), mark = document.createElement("span"), small = document.createElement("small"), face = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        face.setAttribute("viewBox", "-84 -28 170 170"); face.setAttribute("aria-hidden", "true"); face.innerHTML = faceOf(ART.people[c.who]);
        b.type = "button"; b.className = done ? (c.ok ? "ok" : "bad") : ""; b.disabled = busy || !done; b.setAttribute("aria-current", String(i === at));
        mark.className = "mark"; mark.textContent = c.name + (done ? (c.ok ? " ✓ right" : " ✗ wrong") : ""); small.textContent = done ? c.what : "Waiting";
        b.append(face, mark, small); b.addEventListener("click", () => watch(i, true)); li.appendChild(b); box.appendChild(li);
      });
      [...$("wall").children].forEach(li => li.classList.remove("look"));
    }

    // ---- one customer, start to finish. `quick`: the busy day, pictures only ----
    function act(c, quick, done) {
      guest = c.who; clear(); $("talk").textContent = ""; tell("", "");
      them.go(DESK, now, quick ? 0.5 : 1); wish = c.wants; let t = quick ? 0.55 : 1.05;
      c.talk.forEach((l, i) => {
        const ai = l.who === "AI"; if (quick && i) return;
        later(t, () => {
          if (!quick) line(ai ? "The AI" : l.who, l.text, ai ? "ai" : "");
          them.talk = ai ? 0 : 1; botGoal.arm = ai ? -20 : -62; botGoal.tilt = ai ? -4 : 3; them.pose(ai ? "watch" : "ask", { bubble: c.wants ? 1 : 0 });
        });
        t += quick ? 0.35 : clamp(0.9 + l.text.split(" ").length * 0.16, 1.4, 4.2);
      });
      later(t, () => {
        them.talk = 0; them.goal.bubble = 0;
        if (c.cake) { got = c.cake; drop = 0; if (!quick) line("The order", orderLine(c.cake), "order"); }
        else if (DID[c.did] && !quick) line("Then", DID[c.did], "order");
        if (c.did === "owner") me.go(BENCH, now, quick ? 0.5 : 1);
        falling = !!(c.cake && c.cake.tiers > 3 && !cantBake(c.cake));
      });
      later(t + (quick ? 0.55 : c.cake || c.did === "owner" ? 1.3 : 0.5), () => {
        tint = c.ok ? "#2E8B65" : "#D8432E"; botGoal.tint = 0.16; eye = c.ok ? "#7FE0B0" : "#FF7A5C";
        them.pose(c.ok ? (c.did === "refuse" ? "idle" : "cheer") : "shrug"); done();
      });
      if (still()) settle();
    }
    const firstTry = i => !seen.has(i);
    function watch(i, again) {
      const c = served[i], mine = ++run; at = i; busy = !again || busy; cards();
      moves(["Skip to the end", settle, true]);
      act(c, false, () => {
        if (mine !== run) return;
        if (!again && firstTry(i)) { seen.add(i); if (c.ask) misses[c.ask] = (misses[c.ask] || 0) + 1; }
        tell(c.what, c.ask, c.ok ? "ok" : "bad");
        const more = !again && i + 1 < served.length; if (!more) busy = false;
        cards(); [...$("wall").children].forEach((li, n) => li.classList.toggle("look", c.wall === n));
        const list = [];
        if (more) list.push(["Next customer", () => { watch(i + 1); up(); }]); else if (!again || seen.size === served.length) list.push(...after());
        if (c.line && misses[c.ask] > 1) list.push(["Show me a line that would help", () => { $("ask").textContent = `For example: “${c.line}”`; }, true]);
        moves(...list); $("open").disabled = busy;
      });
      if (!still()) up();
    }
    const up = () => { const r = $("stage").getBoundingClientRect(); if (r.top < 0 || r.top > innerHeight * 0.5) $("title").scrollIntoView({ behavior: still() ? "auto" : "smooth" }); };

    // ---- after a group ----
    function after() {
      const all = served.every(c => c.ok);
      if (!all) return [["Change the note", () => { $("note").focus(); $("paper").scrollIntoView({ block: "center", behavior: still() ? "auto" : "smooth" }); }]];
      if (place.group === "surprise") return [["Open for the whole day", onward]];
      if (place.group === "day") return [["See your two notes", finish]];
      return [["Next customer", onward]];
    }
    const onward = () => { place.group = nextGroup(place.group, true); open(); };
    async function open() {
      if (busy) return;
      place.note = $("note").value; if (place.group === "done") place.group = "day"; save();
      const mine = ++run, note = place.note.trim(); busy = true; at = -1; served = []; seen = new Set(); $("end").hidden = true; $("open").disabled = true; cards(); clear(); moves();
      $("talk").textContent = ""; tell("The AI reads your note.", ""); Object.assign(botGoal, { note: 1, arm: -30, tilt: 8 }); if (still()) settle(); up();
      const ending = words => { busy = false; $("open").disabled = false; clear(); draw(); tell(words, "", "bad"); };
      let r, d;
      try {
        r = await fetch("../desk/open", { method: "POST", headers: { "Content-Type": "application/json", ...(token ? { "X-Demo-Token": token } : {}) }, body: JSON.stringify({ note, group: place.group }) });
        d = await r.json();
      } catch (e) { return ending("The shop couldn't reach the AI. Your note is still here. Try again."); }
      if (mine !== run) return;
      if (!r.ok) return ending(d.message || "Something went wrong. Your note is still here. Try again.");
      served = d.customers; place.last = { note, score: score(served), group: d.group };
      if (!place.first) place.first = place.last;
      save(); botGoal.note = 0;
      if (d.group === "day") day(0); else watch(0);
    }
    function day(i) { // six people, one after another, and the cards fill up
      at = i; cards(); moves();
      act(served[i], true, () => {
        const c = served[i]; seen.add(i); if (c.ask) misses[c.ask] = (misses[c.ask] || 0) + 1; cards();
        later(0.7, () => {
          if (i + 1 < served.length) return day(i + 1);
          busy = false; at = -1; $("open").disabled = false; cards();
          const all = served.every(x => x.ok);
          tell(all ? "All six went right, and your AI had never met them." : `${score(served)}. Press a customer to see what happened.`, "", all ? "ok" : "bad"); moves(...after());
        });
        if (still()) settle();
      });
      if (seen.size < served.length) tell("A busy day. Six customers your AI has never met.", "");
    }
    function finish() {
      place.group = "done"; save(); const box = $("end"); box.textContent = ""; box.hidden = false; $("cards").hidden = true;
      const part = (head, n) => { const s = document.createElement("section"), h = document.createElement("h2"), a = document.createElement("p"), p = document.createElement("p"); h.textContent = head; a.className = "score"; a.textContent = n.score; p.textContent = n.note || "(empty)"; s.append(h, a, p); return s; };
      const two = document.createElement("div"); two.className = "notes"; two.append(part("Your first note", place.first), part("Your note now", place.last));
      const ul = document.createElement("ul"); ul.className = "learned";
      ["An AI can't follow a rule you never wrote down.", "Tell it what to ask, because customers leave things out.", "Give it a way out, such as calling you, for what you didn't plan."].forEach(w => { const li = document.createElement("li"); li.textContent = w; ul.appendChild(li); });
      box.append(two, ul); tell("You taught an AI a job with one note.", "", "ok");
      moves(["Start again with a new note", () => { Object.assign(place, { note: START, group: "first", first: null, last: null }); save(); $("note").value = START; served = []; seen = new Set(); Object.keys(misses).forEach(k => delete misses[k]); box.hidden = true; clear(); draw(); cards(); $("talk").textContent = ""; hello(); $("note").focus(); }, true]);
      box.scrollIntoView({ block: "nearest", behavior: still() ? "auto" : "smooth" });
    }
    function hello() {
      if (place.group === "done" && place.first && place.last) return finish();
      if (place.group === "first") tell("You own this cake shop. The AI at the desk takes the orders.", "Write it a note, open the shop, and watch what it does with three customers.");
      else tell(place.group === "day" ? "Your note is ready for a whole day." : "Three went right. One more customer is at the door.", "Open the shop when your note is ready.");
      moves();
    }

    $("note").value = place.note;
    $("note").addEventListener("input", () => { place.note = $("note").value; save(); });
    $("paper").addEventListener("submit", e => { e.preventDefault(); open(); });
    clear(); hello(); draw();
    if (still()) small.addEventListener("change", draw); else requestAnimationFrame(tick);
  }

  return { cake, hasNuts, cantBake, orderLine, score, nextGroup, mount, START };
});
