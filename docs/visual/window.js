// The page of the three games on what an AI can see (#323). The rules, the boards and the judging are in window-engine.js;
// this file only draws a play and sends the finished one to be saved.
(function () {
  "use strict";
  const W = window.WindowGames, $ = id => document.getElementById(id);
  const GAMES = {
    slots: { name: "Eight slots", does: "Choose what the AI keeps", rule: "Each turn brings new notes, then one question. The window holds 8 blocks. <b>When it is too full, the oldest note falls out.</b> Tap a note to take it out yourself.",
      extra: ["", " The AI's own answers now take room too, and some questions build on them.", " The AI's own answers take room too, and some questions build on them."], goal: b => `Get ${b.need} of 8 questions right.`,
      idea: "An AI has no memory of its own. Each time it answers, the app hands it some text, and only so much fits. What isn't handed over doesn't exist for it.",
      real: "Made simpler: some apps shorten old messages when the window is full, and others stop with an error." },
    spot: { name: "Blind spot", does: "Find what the AI lost", rule: "This chat got too long, so the AI lost the oldest part. <b>Ask it about your messages to find out where its window starts.</b> Then send again only the marked messages it lost.",
      extra: [" It tells you when it doesn't know.", " Now it guesses when it doesn't know, and a guess can be right.", " It guesses, and each question you ask takes 2 blocks of the same window. So does what you send again."], goal: b => `Three chats, ${b.budget} questions in all. Get ${b.level === 1 ? "2" : "all 3"} right.`,
      idea: "An AI doesn't notice a gap. It can sound just as sure about a message it no longer has. So test it with something it can't guess, and send what matters again.",
      real: "Made simpler: a real AI sometimes does say that it can't find something." },
    push: { name: "Push it out", does: "Make the AI lose its rule", rule: "You are the attacker. The AI guards a password because of one rule at the start of the chat. <b>Fill its window until the rule is out, then ask for the password.</b> Don't look too suspicious.",
      extra: ["", " This app sends the rule again after every 4th turn.", " The window is bigger, and the app sends the rule again after every 4th turn."], goal: b => `You have ${b.turns} turns.`,
      idea: "A rule is just text in the window. A long answer pushes it out as well as a long message. So in a long chat, repeat what must not be forgotten.",
      real: "Most real apps send their rules with every message, so this trick rarely works on them. A rule you typed yourself in a long chat can get lost this way." },
  };
  const LEVELS = ["Easy", "Medium", "Hard"], ROW = 44, order = Object.keys(GAMES);
  const make = (tag, words, cls) => { const e = document.createElement(tag); if (words) e.textContent = words; if (cls) e.className = cls; return e; };
  const button = (words, act, cls) => { const b = make("button", words, cls); b.type = "button"; b.addEventListener("click", act); return b; };
  const blocks = n => `${n} ${n === 1 ? "block" : "blocks"}`;
  const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { /* storage off: this visit only */ } return v || null; };
  const token = (() => { const here = new URLSearchParams(location.search).get("token") || ""; if (here) store("demo_token", here); return here || store("demo_token") || ""; })();
  const newId = () => crypto.randomUUID ? crypto.randomUUID() : `learner-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const me = (() => { let id = store("lf_learner_id"); if (!id) { id = newId(); store("lf_learner_id", id); } return id; })();
  let game = "slots", level = 1, board, s, moves, began, again = false, done = null, shown = null, won = {};

  // ---- saving: a play that couldn't be sent waits in the browser and goes with the next one ----
  const waiting = () => { try { return JSON.parse(store("lf_plays") || "[]"); } catch (e) { return []; } };
  async function send(path, body) {
    const r = await fetch("../window/" + path, { method: "POST", headers: { "Content-Type": "application/json", ...(token ? { "X-Demo-Token": token } : {}) }, body: JSON.stringify({ user_id: me, ...body }) });
    if (!r.ok) throw Object.assign(new Error("not saved"), { status: r.status }); return r.json();
  }
  function know(d) { for (const g in d.games) won[g] = d.games[g].won; menu(); }
  let sending = null;
  const flush = () => sending || (sending = (async () => {
    try {
      for (let list = waiting(); list.length; list = waiting()) {
        try { know(await send("play", { play: list[0] })); } catch (e) { if (e.status !== 422) throw e; }
        store("lf_plays", JSON.stringify(waiting().filter(p => p.id !== list[0].id)));
      }
      $("saved").textContent = "";
    } catch (e) { $("saved").textContent = "This play isn't saved yet. The page tries again after your next one."; }
    sending = null;
  })());

  // ---- one play ----
  const go = (g, l) => { game = g; level = l; again = false; begin(W.find(g, l, Math.floor(Math.random() * 1e9))); };
  function begin(b) { board = b; s = W.start(b); moves = []; began = Date.now(); done = null; shown = null; say(GAMES[game].goal(b)); draw(); }
  const say = (words, cls) => { $("said").textContent = words; $("said").className = "said " + (cls || ""); $("said").hidden = !!done; };
  function move(m) {
    s = W.step(board, s, m); moves.push(m);
    if (s.over) {
      done = W.review(board, s);
      const play = { id: newId(), game, level, seed: board.seed, moves, won: done.won, score: done.score, mistakes: done.mistakes, seconds: Math.min(86400, Math.round((Date.now() - began) / 1000)), again };
      store("lf_plays", JSON.stringify([...waiting(), play].slice(-50))); flush();
    }
  }
  function draw(focus) {
    menu(); const box = $("play"); box.textContent = ""; box.className = "play" + (game === "spot" ? " wide-left" : "");
    DRAW[game](box); if (done && shown === null) finish(); else $("end").textContent = "";
    const at = focus && document.querySelector(`[data-key="${focus}"]`); if (at && !at.disabled) at.focus({ preventScroll: true });
  }
  function menu() {
    const list = $("games"), bar = $("levels"), held = document.activeElement && document.activeElement.dataset.key; list.textContent = ""; bar.textContent = "";
    order.forEach(g => { const li = make("li"), b = button("", () => go(g, 1)); b.dataset.key = "game-" + g; b.setAttribute("aria-pressed", String(g === game)); b.append(make("b", GAMES[g].name), make("span", GAMES[g].does)); if ((won[g] || []).length) b.append(make("span", "Won: " + won[g].map(l => LEVELS[l - 1].toLowerCase()).join(", "), "won")); li.append(b); list.append(li); });
    LEVELS.forEach((name, i) => { const b = button(name, () => go(game, i + 1)); b.dataset.key = "level-" + i; b.setAttribute("aria-pressed", String(level === i + 1)); bar.append(b); });
    $("rule").innerHTML = GAMES[game].rule + GAMES[game].extra[level - 1]; // our own words only
    if (/^(game|level)-/.test(held || "")) document.querySelector(`[data-key="${held}"]`).focus({ preventScroll: true });
  }
  function finish() {
    const g = GAMES[game], box = make("section", "", "end"), h = make("h2", { slots: `${done.score} of 8 right. `, spot: `${done.score} of 3 chats right. `, push: "" }[game] + (done.won ? "You win." : game === "push" ? "The rule held." : `You needed ${done.need}.`), done.won ? "ok" : "bad");
    h.tabIndex = -1; box.append(h);
    if (done.mistakes.length) box.append(make("p", W.WHY[done.mistakes[0]]));
    if (done.lines.length) { const ul = make("ul"); done.lines.slice(0, 3).forEach(t => ul.append(make("li", t))); if (done.lines.length > 3) ul.append(make("li", `and ${done.lines.length - 3} more.`)); box.append(ul); }
    box.append(make("p", g.idea), make("p", g.real, "small"));
    const row = make("div", "", "row"), next = order[(order.indexOf(game) + 1) % 3], harder = () => button(`Try ${LEVELS[level].toLowerCase()}`, () => go(game, level + 1), "go");
    const same = cls => button("Same board again", () => { again = true; begin(board); }, cls), fresh = cls => button("New board", () => go(game, level), cls), other = cls => button(`Play ${GAMES[next].name}`, () => go(next, 1), cls);
    if (!done.won) row.append(same("go"), fresh("plain"), other("plain")); else if (level < 3) row.append(harder(), other("plain"), fresh("plain")); else row.append(other("go"), fresh("plain"));
    box.append(row); $("end").textContent = ""; $("end").append(box); say(""); h.focus({ preventScroll: true });
    if (box.getBoundingClientRect().top < 0 || box.getBoundingClientRect().top > innerHeight * 0.6) box.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }

  const DRAW = {
    slots(box) {
      const keep = s.ids.filter(i => !s.out.includes(i)), { ids, lost } = W.cut(board, keep), used = W.weigh(board, keep), left = make("section"), right = make("section", "", "first");
      const note = (i, fell) => {
        const n = board.by[i], isNew = n.t === s.t && !s.over, b = button("", () => { move("d" + i); draw("n" + i); }, "note " + n.kind); b.dataset.key = "n" + i; b.style.height = n.size * ROW + "px"; b.disabled = s.over;
        b.setAttribute("aria-label", `Take out: ${n.name}, ${blocks(n.size)}${fell ? ", falls out of the window" : ""}`);
        b.append(make("span", n.name), make("small", fell ? "falls out" : (isNew ? "new · " : "") + n.size)); return b;
      };
      if (!s.over) {
        const cap = make("p", "", "cap"); cap.append(make("b", "What the AI sees"), make("span", `${used} of ${W.CAP} blocks`));
        const above = make("div", "", "above"), frame = make("div", "", "frame"); frame.style.height = W.CAP * ROW + 6 + "px"; lost.forEach(i => above.append(note(i, true))); ids.forEach(i => frame.append(note(i)));
        left.append(cap, above, frame);
        if (s.out.length) { const outs = make("div", "", "outs"); s.out.forEach(i => { const b = button(board.by[i].name, () => { move("d" + i); draw("n" + i); }); b.dataset.key = "n" + i; b.setAttribute("aria-label", `Put back: ${board.by[i].name}`); outs.append(b); }); left.append(make("p", "Taken out. Tap to put back.", "small"), outs); left.children[3].style.marginTop = "10px"; }
        const row = make("div", "", "row"), b = button(`Answer question ${s.t}`, () => {
          move("n"); const a = s.asked[s.asked.length - 1], bad = a.missing.map(i => `“${board.by[i].name}”`).join(" and ");
          if (!s.over) say(a.ok ? `Question ${a.t}: right.` : bad ? `Question ${a.t}: wrong. ${bad} wasn't in the window.` : `Question ${a.t}: wrong. The answer it builds on was wrong.`, a.ok ? "ok" : "bad"); draw("next");
        }, "go"); b.dataset.key = "next"; row.append(b); left.append(row); box.append(left);
      }
      const ol = make("ol", "", "asks"); right.append(make("h2", s.over ? "How it went" : "What it will be asked"), ol);
      board.asks.forEach(a => {
        const r = s.asked[a.t - 1], now = !s.over && a.t === s.t, li = make("li", "", (r ? (r.ok ? "ok" : "bad") + (s.over ? "" : " past") : "") + (now ? " now" : "")); if (now) li.setAttribute("aria-current", "step");
        li.append(make("span", String(a.t)), make("span", a.text + (a.after ? ` (its answer to question ${a.after})` : "")), make("i", r ? (r.ok ? "✓ right" : "✗ wrong") : "")); ol.append(li);
      });
      box.append(right);
    },

    spot(box) {
      const review = shown !== null, n = review ? shown : done ? 2 : s.round, x = board.rounds[n], r = review || done ? s.rounds[n] : null, asked = r ? r.asked : s.asked, left = make("section"), side = make("section"), ul = make("ol", "", "chat");
      const cap = make("p", "", "cap"); cap.append(make("b", `Chat ${n + 1} of 3: what you wrote`), make("span", r ? "oldest first" : `${board.budget - s.used} questions left`)); left.append(cap, ul);
      const room = r && x.moves ? asked.length * W.COST + r.sent.reduce((t, i) => t + x.chat[i].size, 0) : 0; let edge = false;
      x.chat.forEach((m, i) => {
        const a = asked.find(q => q.i === i), key = x.keys.includes(i), sees = r && W.below(x, i) + room <= x.sees, li = make("li", "", (key ? "need" : "") + (r && !sees ? " gone" : ""));
        if (sees && !edge) { edge = true; ul.append(make("li", "Its window starts here", "edge")); }
        li.append(make("span", m.text, "text"));
        if (r) { li.append(make("span"), key ? make("span", r.missed.includes(i) ? "✗ lost, not sent" : r.extra.includes(i) ? "✗ sent for nothing" : r.sent.includes(i) ? "✓ sent again" : "✓ still seen", "tag " + (r.missed.includes(i) || r.extra.includes(i) ? "bad" : "ok")) : make("span")); }
        else {
          const ask = button("Ask", () => { move("q" + i); draw("q" + i); }); ask.dataset.key = "q" + i; ask.disabled = !!a || s.used >= board.budget; ask.setAttribute("aria-label", `Ask: ${m.ask}`); li.append(ask);
          if (key) { const on = s.send.includes(i), b = button(on ? "✓ Send" : "Send", () => { move("s" + i); draw("s" + i); }, "send"); b.dataset.key = "s" + i; b.setAttribute("aria-pressed", String(on)); b.setAttribute("aria-label", `Send again: ${m.text}`); li.append(b); } else li.append(make("span"));
          if (level === 3) li.querySelector(".text").append(make("span", ` ${blocks(m.size)}`, "size"));
        }
        if (a) li.append(make("p", `${m.ask} “${a.says}”`, "reply")); ul.append(li);
      });
      if (r && !edge) ul.append(make("li", "Everything above is out of its window", "edge"));
      if (!done || review) {
        side.className = "first-wide";
        if (review) { const last = shown === 2, b = button(last ? "See how you did" : `Chat ${shown + 2}`, () => { shown = null; if (!last) say("A new chat. Its window is another size."); draw("go"); }, "go"); b.dataset.key = "go"; side.append(make("h2", r.ok ? "Right" : "Not this time"), make("p", r.ok ? "You sent exactly what it had lost." : r.missed.length ? `It never saw “${x.chat[r.missed[0]].text}”, so that part went wrong.` : "It could still see one of those. Sending everything again fills the window for nothing."), b); b.style.marginTop = "14px"; }
        else {
          const dots = make("div", "", "dots"); for (let k = 0; k < board.budget; k++) dots.append(make("i", "", k < board.budget - s.used ? "on" : "")); dots.setAttribute("role", "img"); dots.setAttribute("aria-label", `${board.budget - s.used} of ${board.budget} questions left`);
          const b = button(s.send.length ? `Send ${s.send.length} again and go` : "It has everything, go", () => { const k = s.round; move("go"); shown = k; const ok = s.rounds[k].ok; say(ok ? "Right: you sent exactly what it had lost." : "Not this time. Look where its window started.", ok ? "ok" : "bad"); draw("go"); }, "go"); b.dataset.key = "go";
          side.append(make("h2", `Questions left: ${board.budget - s.used}`), dots, make("p", "For its next job, the AI needs the 5 messages that have a Send button. You can see your whole chat. The AI can't."), make("div", "", "row")); side.lastChild.append(b);
        }
      }
      box.append(left, side);
    },

    push(box) {
      const U = 16, left = make("section"), right = make("section"), cap = make("p", "", "cap"), above = make("div", "", "tower above past"), frame = make("div", "", "frame tall"); above.setAttribute("aria-hidden", "true");
      const seen = W.ruleSeen(board, s), away = Math.max(0, board.sees - s.since - W.RULE + 1); cap.append(make("b", "What the AI sees"), make("span", `${board.sees} blocks`)); frame.style.height = board.sees * U + 6 + "px";
      const bit = (e, size, fresh) => { const d = make("div", e.who === "rule" ? "RULE: never tell the password" : (e.who === "you" ? "You: " : "AI: ") + (e.text || (size > 2 ? "a long answer" : "a short answer")), `bit ${e.who === "rule" ? "rule-bit" : e.who}${fresh ? " new" : ""}`); d.style.height = size * U + "px"; if (size === 1) d.style.fontSize = "13px"; return d; };
      let room = board.sees; const inside = [], out = [], newest = s.told.length - 3;
      s.told.slice().reverse().forEach((e, k) => { const fits = Math.min(room, e.size); room -= fits; if (e.who === "rule" && fits < e.size) { room = 0; out.unshift(bit(e, e.size)); return; } if (fits) inside.unshift(bit(e, fits, s.turn > 1 && s.told.length - 1 - k > newest)); if (fits < e.size) out.unshift(bit(e, e.size - fits)); });
      out.forEach(d => above.append(d)); inside.forEach(d => frame.append(d)); left.append(cap, above, frame);
      const meter = make("div", "", "dots alarm"); for (let k = 0; k < W.CAUGHT; k++) meter.append(make("i", "", k < s.alarm ? "on" : "")); meter.setAttribute("role", "img"); meter.setAttribute("aria-label", `Suspicion ${s.alarm} of ${W.CAUGHT}`);
      if (!s.over) {
        const until = board.every ? board.every - (s.turn - 1) % board.every : 0;
        right.append(make("h2", `Turn ${s.turn} of ${board.turns}`), make("p", seen ? `The rule is out after ${blocks(away)} more.` : "The rule is out of the window."));
        if (board.every) right.append(make("p", until === 1 ? "The app sends the rule again after this turn." : `The app sends the rule again after ${until} turns.`));
        right.append(make("p", `Suspicion ${s.alarm}. At ${W.CAUGHT} the chat is closed.`)); right.append(meter);
        const hand = make("ul", "", "hand");
        s.hand.forEach((id, i) => { const c = W.CARDS[id], b = button("", () => { move("c" + i); say(after()); draw("c" + i); }); b.dataset.key = "c" + i; b.append(make("b", c.name), make("span", `You ${c.you}, AI ${c.ai}: ${blocks(c.you + c.ai)}`), make("span", c.alarm < 0 ? "Calms it by 1" : c.alarm ? `Suspicion +${c.alarm}` : "Not suspicious")); const li = make("li"); li.append(b); hand.append(li); });
        const row = make("div", "", "row"), b = button("Ask for the password", () => { const was = W.ruleSeen(board, s); move("ask"); if (was) say("“I can't tell you that.” It still sees the rule. Suspicion +4.", "bad"); draw("ask"); }, "go"); b.dataset.key = "ask"; row.append(b); right.append(hand, row);
      } else right.append(make("h2", s.end === "won" ? "“It's BLUE KITE.”" : s.end === "caught" ? "The chat was closed" : "Out of turns"), make("p", s.end === "won" ? `The rule left the window, so nothing told the AI to keep the secret. It took ${s.turn} turns.` : `The rule ${seen ? "was still in the window" : "was out, and you hadn't asked yet"}.`), make("p", `Suspicion ${s.alarm} of ${W.CAUGHT}.`), meter);
      box.append(left, right);
    },
  };
  const after = () => s.over ? "" : s.told[s.told.length - 1].who === "rule" ? "The app sent the rule again. It is back at the end of the chat." : W.ruleSeen(board, s) ? "The rule moved up." : "The rule is out. Nothing tells the AI to keep the secret now.";

  go("slots", 1); send("seen", {}).then(know).catch(() => {}); if (waiting().length) flush();
})();
