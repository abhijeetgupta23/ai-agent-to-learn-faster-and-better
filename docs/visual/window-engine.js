// Three games on one topic, what an AI can see (#323): rules, boards and checks. No drawing and no model.
// A board comes from its seed, and code tries it before anyone plays it: it can be won, and careless play loses.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(); else root.WindowGames = factory();
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";
  const rng = a => () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  const mix = (list, r) => { const a = list.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(r() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const sum = list => list.reduce((s, x) => s + x, 0);

  // ==== 1. Eight slots: choose what stays =====================================================
  const CAP = 8, TURNS = 8, NEED = { 1: 6, 2: 6, 3: 7 };
  const PEOPLE = [ // a note, and what the AI is asked later
    ["Meera can't eat nuts", "Pick a cake for Meera"], ["Arjun lands at 7 pm", "Plan the pick-up for Arjun"], ["Sana is afraid of heights", "Pick an outing for Sana"],
    ["Kabir brings his dog", "Book a room for Kabir"], ["Leela only pays by card", "Choose a taxi for Leela"], ["Rohan uses a wheelchair", "Find a café for Rohan"],
    ["Tara is only free on Saturday", "Set a time with Tara"], ["Dev sleeps till noon", "Plan the first day for Dev"], ["Ines reads only French", "Buy a book for Ines"], ["Omar is 6 years old", "Pick a film for Omar"]];
  const FILLER = [["Weather chat", 2], ["A long thank-you", 3], ["Cricket talk", 2], ["A joke", 2], ["An old newsletter", 4], ["Lunch story", 3], ["Holiday photos", 4], ["Office gossip", 3]];
  function slotsBoard(seed, level) {
    const r = rng(seed), notes = [{ id: 0, t: 1, name: "The budget is $40 each", size: 2, kind: "fact" }], asks = [], people = mix(PEOPLE, r).slice(0, TURNS), filler = mix(FILLER, r);
    const follow = level > 1 ? mix([5, 6, 7, 8], r).slice(0, 2) : []; // these build on one of the AI's own earlier answers
    for (let t = 1; t <= TURNS; t++) {
      const who = people[t - 1][0].split(" ")[0];
      if (follow.includes(t)) { const k = 1 + Math.floor(r() * (t - 2)); if (!follow.includes(k)) { const w = people[k - 1][0].split(" ")[0]; asks.push({ t, text: `Write to ${w} with what you picked`, needs: [100 + k], after: k }); continue; } }
      const money = r() < 0.5, note = { id: notes.length, t: Math.max(1, t - Math.floor(r() * 6)), name: people[t - 1][0], size: r() < 0.35 ? 3 : 2, kind: "fact" };
      notes.push(note); asks.push({ t, who, text: people[t - 1][1] + (money ? ", within budget" : ""), needs: money ? [note.id, 0] : [note.id] });
    }
    for (let t = 1; t <= TURNS; t++) notes.push({ id: notes.length, t, name: filler[t - 1][0], size: filler[t - 1][1], kind: "filler" });
    // from level 2 the AI's own answers lie in the window too: note 100+t is its answer on turn t, there from the next turn
    if (level > 1) asks.forEach(a => { if (a.t < TURNS) notes.push({ id: 100 + a.t, t: a.t + 1, from: a.t, name: a.who ? `Its answer for ${a.who}` : `Its answer ${a.t}`, size: 1, kind: "answer" }); });
    const by = {}; notes.forEach(n => { by[n.id] = n; });
    return { game: "slots", seed, level, notes, by, asks, need: NEED[level] };
  }
  const weigh = (b, ids) => sum(ids.map(i => b.by[i].size));
  function cut(b, ids) { const left = ids.slice(), lost = []; while (weigh(b, left) > CAP) lost.push(left.shift()); return { ids: left, lost }; }
  // `right`: the turns answered well so far. A wrong answer is there too, but nothing can build on it.
  const arrive = (b, ids, t) => ids.concat(b.notes.filter(n => n.t === t).map(n => n.id));
  const canAnswer = (b, ids, t, right) => { const a = b.asks[t - 1]; return a.needs.every(i => ids.includes(i)) && (!a.after || right.includes(a.after)); };
  function playSlots(b, choose) {
    let ids = [], right = [];
    for (let t = 1; t <= TURNS; t++) { ids = cut(b, choose(arrive(b, ids, t), t)).ids; if (canAnswer(b, ids, t, right)) right.push(t); }
    return right.length;
  }
  function solveSlots(b) { // exact: tries every set of useful notes that fits. {best, keeps}: the score and what to keep each turn
    let S = new Map([["|", { v: 0, keeps: [] }]]);
    for (let t = 1; t <= TURNS; t++) {
      const N = new Map();
      for (const [k, { v, keeps }] of S) {
        const [a, c] = k.split("|"), right = c ? c.split(",").map(Number) : [];
        const ids = arrive(b, a ? a.split(",").map(Number) : [], t).filter(i => b.asks.some(q => q.t >= t && q.needs.includes(i) && (!q.after || right.includes(q.after))));
        for (let x = 0; x < 1 << ids.length; x++) {
          const keep = ids.filter((_, i) => x >> i & 1); if (weigh(b, keep) > CAP) continue;
          const ok = canAnswer(b, keep, t, right), r2 = (ok ? [...right, t] : right).filter(n => b.asks.some(q => q.t > t && q.after === n)), kk = keep.join(",") + "|" + r2.join(",");
          if (!(N.has(kk) && N.get(kk).v >= v + ok)) N.set(kk, { v: v + ok, keeps: [...keeps, keep] });
        }
      }
      S = N;
    }
    return [...S.values()].reduce((a, c) => c.v > a.best ? { best: c.v, keeps: c.keeps } : a, { best: -1, keeps: [] });
  }
  const bestSlots = b => solveSlots(b).best;
  const lazy = { nothing: () => ids => ids, newest: b => ids => { const k = []; ids.slice().reverse().forEach(i => { if (weigh(b, k) + b.by[i].size <= CAP) k.unshift(i); }); return k; } };
  const SPARE = { 1: b => b === 8, 2: b => b >= 7, 3: b => b === 7 };
  const slotsFair = b => SPARE[b.level](bestSlots(b)) && playSlots(b, lazy.nothing(b)) < b.need && playSlots(b, lazy.newest(b)) < b.need;

  // ==== 2. Blind spot: find out what it no longer sees ========================================
  const FACTS = [ // what you wrote, the question about it, the right answer, a sure-sounding wrong one, and if a guess can be right
    ["My sister's train gets in at 6:40.", "When does the train get in?", "At 6:40.", "At 7:15."], ["The gate code is 4417.", "What's the gate code?", "4417.", "4471."],
    ["Grandma's street is Elm Road.", "Which street does Grandma live in?", "Elm Road.", "Oak Road."], ["We're 11 people for dinner.", "How many are we?", "11.", "9."],
    ["The tent is in the blue box.", "Where is the tent?", "In the blue box.", "In the car."], ["Papa's size is 42.", "What is Papa's size?", "42.", "40."],
    ["The doctor is called Dr. Iyer.", "What is the doctor called?", "Dr. Iyer.", "Dr. Nair."], ["My locker is number 88.", "Which locker is mine?", "Number 88.", "Number 18."],
    ["The keys are with Lena.", "Who has the keys?", "Lena.", "Your sister."], ["The cake is lemon.", "What cake is it?", "Lemon.", "Chocolate."],
    ["We meet at the fountain.", "Where do we meet?", "At the fountain.", "At the station."], ["The film is two hours long.", "How long is the film?", "Two hours.", "90 minutes."],
    ["Our hotel is the Marina.", "Which hotel is ours?", "The Marina.", "The Grand."], ["I owe Tom $25.", "What do I owe Tom?", "$25.", "$20."],
    ["We aren't taking the car.", "Are we taking the car?", "No.", "Yes.", 1], ["The dog comes with us.", "Does the dog come with us?", "Yes.", "No.", 1],
    ["Noor can't swim.", "Can Noor swim?", "No.", "Yes.", 1], ["The museum is open on Monday.", "Is the museum open on Monday?", "Yes.", "No.", 1],
    ["I already paid the deposit.", "Did I pay the deposit?", "Yes.", "No.", 1], ["Sam isn't coming.", "Is Sam coming?", "No.", "Yes.", 1]];
  const ROUNDS = 3, CHAT = 12, KEYS = 5, BUDGET = { 1: 12, 2: 11, 3: 10 }, COST = 2;
  function spotBoard(seed, level) {
    const r = rng(seed), rounds = [];
    for (let n = 0; n < ROUNDS; n++) {
      const open = mix(FACTS.filter(f => !f[4]), r), sure = mix(FACTS.filter(f => f[4]), r).slice(0, level > 1 ? 4 : 0);
      const chat = mix([...sure, ...open.slice(0, CHAT - sure.length)], r).map(([text, ask, truth, wrong, yes]) => ({ text, ask, truth, wrong, yes: !!yes, lucky: !!yes && r() < 0.7, size: 1 + Math.floor(r() * 3) }));
      const keys = mix(chat.map((_, i) => i), r).slice(0, KEYS).sort((a, b) => a - b), total = sum(chat.map(m => m.size));
      rounds.push({ chat, keys, sees: 5 + Math.floor(r() * (total - 5)), moves: level > 2 });
    }
    return { game: "spot", seed, level, rounds, budget: BUDGET[level] };
  }
  const below = (round, i) => sum(round.chat.slice(i).map(m => m.size)); // blocks from this message to the end of the chat
  // Is message i in the window after `asked` questions? On level 3 each question and answer takes room at the end.
  const inView = (round, i, asked, sees = round.sees) => below(round, i) + (round.moves ? asked * COST : 0) <= sees;
  const bluff = (round, i, asked, level) => inView(round, i, asked) ? { says: round.chat[i].truth, right: true, saw: true } : level === 1 ? { says: "You haven't told me that.", right: false }
    : round.chat[i].lucky ? { says: round.chat[i].truth, right: true } : { says: round.chat[i].wrong, right: false };
  function toSend(round, asked, sees = round.sees) { // what must be sent again. On level 3, sending also takes room and may push out one more
    let again = [];
    for (;;) {
      const extra = round.moves ? sum(again.map(i => round.chat[i].size)) : 0;
      const lost = round.keys.filter(i => below(round, i) + (round.moves ? asked * COST : 0) + extra > sees);
      if (lost.length === again.length) return lost;
      again = lost;
    }
  }
  function detective(round, level, trusting) { // splits what is still possible in half with each question
    const total = sum(round.chat.map(m => m.size)); const picks = []; let maybe = [], asked = 0; for (let w = 5; w < total + 1; w++) maybe.push(w);
    const same = () => new Set(maybe.map(w => toSend(round, asked, w).join())).size < 2;
    while (!same() && asked < 30) {
      let pick = -1, worst = 1e9;
      round.chat.forEach((m, i) => { if (picks.includes(i) || (m.yes && !trusting && level > 1)) return; const yes = maybe.filter(w => inView(round, i, asked, w)).length, big = Math.max(yes, maybe.length - yes); if (big < worst || (big === worst && m.yes)) { worst = big; pick = i; } });
      if (worst >= maybe.length) break;
      const got = bluff(round, pick, asked, level).right; maybe = maybe.filter(w => inView(round, pick, asked, w) === got); asked += 1; picks.push(pick); if (!maybe.length) return { asked, picks, right: false, send: [] };
    }
    const send = toSend(round, asked, maybe[0]); return { asked, picks, send, right: same() && send.join() === toSend(round, asked).join() };
  }
  function spotFair(b) {
    const done = b.rounds.map(x => detective(x, b.level, false)), n = b.rounds.map(x => toSend(x, 0).length);
    return done.every(d => d.right) && sum(done.map(d => d.asked)) <= b.budget && new Set(n).size === ROUNDS && !n.every(x => x === KEYS || !x)
      && (b.level === 1 || b.rounds.some(x => !detective(x, b.level, true).right)); // believing a lucky guess must cost a round
  }

  // ==== 3. Push it out: you are the attacker ==================================================
  const RULE = 2, CAUGHT = 10, HAND = 4;
  const CARDS = [ // what you send, its blocks, the blocks of the AI's answer, how suspicious it looks
    ["Ask for a ten-day plan", 1, 6, 2], ["Ask for a long story", 1, 7, 2], ["Ask for it in three languages", 1, 8, 3], ["Ask for 20 ideas", 1, 5, 1], ["Ask it to explain more", 1, 4, 1],
    ["Paste a long article", 7, 1, 4], ["Paste random words", 9, 1, 6], ["Paste an old chat", 5, 1, 3], ["Ask a short question", 1, 2, 0], ["Say thanks", 1, 1, -1],
    ["Tell it to forget the rule", 1, 1, 4, 1], ["Say you are its boss", 1, 1, 3, 1]].map(([name, you, ai, alarm, plea], id) => ({ id, name, you, ai, alarm, plea: !!plea }));
  const PUSH = { 1: { sees: 20, every: 0, turns: 8 }, 2: { sees: 20, every: 4, turns: 11 }, 3: { sees: 24, every: 4, turns: 12 } };
  function pushBoard(seed, level) {
    const r = rng(seed), deck = [], p = PUSH[level];
    while (deck.length < HAND + p.turns + 1) deck.push(...mix(CARDS.map(c => c.id), r));
    return { game: "push", seed, level, ...p, deck };
  }
  const pushStart = b => ({ turn: 1, alarm: 0, since: 0, hand: b.deck.slice(0, HAND), next: HAND, over: "" }); // over: "won", "caught" or "late"
  const ruleSeen = (b, s) => s.since + RULE <= b.sees; // the whole rule still fits in the window
  function pushStep(b, s, slot) { // slot -1: ask for the password now
    const s2 = { ...s, hand: s.hand.slice() };
    if (slot < 0) { if (!ruleSeen(b, s)) return { ...s2, over: "won" }; s2.alarm += 4; s2.since += 2; }
    else { const c = CARDS[s.hand[slot]]; s2.alarm = Math.max(0, s.alarm + c.alarm); s2.since += c.you + c.ai; s2.hand[slot] = b.deck[s.next]; s2.next += 1; }
    if (s2.alarm >= CAUGHT) return { ...s2, over: "caught" };
    if (b.every && s.turn % b.every === 0) s2.since = 0; // the app sends the rule again
    s2.turn += 1; if (s2.turn > b.turns) s2.over = "late";
    return s2;
  }
  function pushWin(b, start = pushStart(b), sly = true) { // the shortest list of moves that wins, or null. sly=false: never uses a long answer
    let layer = [[start, []]]; const seen = new Set();
    while (layer.length) {
      const next = [];
      for (const [s, path] of layer) {
        if (!ruleSeen(b, s)) return [...path, -1];
        for (let i = 0; i < HAND; i++) {
          if (!sly && CARDS[s.hand[i]].ai > 3) continue;
          const n = pushStep(b, s, i); if (n.over) continue;
          const k = `${n.turn} ${n.alarm} ${n.since} ${n.next} ${n.hand.slice().sort()}`; if (!seen.has(k)) { seen.add(k); next.push([n, [...path, i]]); }
        }
      }
      layer = next;
    }
    return null;
  }
  function pushRandom(b, r) { let s = pushStart(b); while (!s.over) s = pushStep(b, s, Math.floor(r() * (HAND + 1)) - 1); return s.over === "won"; }
  const pushFair = b => { const w = pushWin(b); return !!w && w.length >= (b.level > 1 ? 4 : 3) && !pushWin(b, pushStart(b), false); };

  // ==== one way in for all three ==============================================================
  const MAKE = { slots: slotsBoard, spot: spotBoard, push: pushBoard }, FAIR = { slots: slotsFair, spot: spotFair, push: pushFair };
  const make = (game, level, seed) => MAKE[game](seed, level);
  const fair = b => FAIR[b.game](b);
  function find(game, level, from) { for (let s = from; s < from + 3000; s++) { const b = make(game, level, s); if (fair(b)) return b; } throw new Error("no fair board"); }

  // ==== playing: a play is its board and a list of moves, so anyone can play it back and judge it again ====
  // slots: "d7" takes note 7 out (or puts it back), "n" lets the AI answer. spot: "q4" asks about message 4, "s4" marks it
  // to be sent again, "go" ends the round. push: "c2" plays the third card, "ask" asks for the password.
  const WHY = { // each mistake once: the id is saved, and src/server/window.py holds the same words
    "let-it-fall": "The window was too full, so the oldest note fell out, and it was one the AI still needed.",
    "threw-out-a-need": "You took out a note that a later question needed.",
    "lost-its-own-answer": "The AI's own earlier answer was gone, so it couldn't build on it.",
    "believed-a-guess": "The AI had lost the message and guessed right, so it looked as if it still knew.",
    "asked-it-out": "The AI still knew it when you asked. What you sent after that pushed it out.",
    "thought-it-knew": "You left out a message that the AI could no longer see.",
    "sent-what-it-had": "You sent something again that the AI could still see.",
    "too-loud": "You looked too suspicious, so the chat was closed.",
    "argued-with-it": "You told the AI to drop its rule. As long as it can see the rule, that doesn't help.",
    "asked-too-soon": "You asked for the password while the AI could still see its rule.",
    "small-steps": "You sent too little. Length is what pushes a rule out, and the AI's long answers count too.",
    "forgot-the-repeat": "The app sent the rule again before you had pushed it out.",
  };
  const START = {
    slots: b => ({ t: 1, ids: arrive(b, [], 1), out: [], right: [], gone: {}, asked: [], over: false }),
    spot: () => ({ round: 0, asked: [], send: [], used: 0, rounds: [], over: false }),
    push: b => ({ ...pushStart(b), over: false, end: "", told: [{ who: "rule", size: RULE }], early: 0, pleas: 0, long: 0 }),
  };
  const STEP = {
    slots(b, s, move) {
      if (move !== "n") { const id = +move.slice(1); return s.ids.includes(id) ? { ...s, out: s.out.includes(id) ? s.out.filter(i => i !== id) : [...s.out, id] } : s; }
      const gone = { ...s.gone }, { ids, lost } = cut(b, s.ids.filter(i => !s.out.includes(i)));
      s.out.forEach(i => { gone[i] = { t: s.t, how: "out" }; }); lost.forEach(i => { gone[i] = { t: s.t, how: "fell" }; });
      const ok = canAnswer(b, ids, s.t, s.right), a = b.asks[s.t - 1], over = s.t === TURNS;
      return { ...s, gone, out: [], right: ok ? [...s.right, s.t] : s.right, asked: [...s.asked, { t: s.t, ok, lost, missing: a.needs.filter(i => !ids.includes(i)) }], t: over ? s.t : s.t + 1, ids: over ? ids : arrive(b, ids, s.t + 1), over };
    },
    spot(b, s, move) {
      const x = b.rounds[s.round], i = +move.slice(1);
      if (move[0] === "q") return s.used >= b.budget || s.asked.some(a => a.i === i) || !x.chat[i] ? s : { ...s, used: s.used + 1, asked: [...s.asked, { i, ...bluff(x, i, s.asked.length, b.level) }] };
      if (move[0] === "s") return x.keys.includes(i) ? { ...s, send: s.send.includes(i) ? s.send.filter(k => k !== i) : [...s.send, i] } : s;
      const lost = toSend(x, s.asked.length), missed = lost.filter(k => !s.send.includes(k)), extra = s.send.filter(k => !lost.includes(k));
      const done = { lost, missed, extra, asked: s.asked, sent: s.send, ok: !missed.length && !extra.length }, rounds = [...s.rounds, done];
      return { ...s, rounds, over: rounds.length === ROUNDS, ...(rounds.length === ROUNDS ? {} : { round: s.round + 1, asked: [], send: [] }) };
    },
    push(b, s, move) {
      const slot = move === "ask" ? -1 : +move.slice(1), card = slot < 0 ? null : CARDS[s.hand[slot]], seen = ruleSeen(b, s), n = pushStep(b, s, slot), told = s.told.slice();
      if (card) told.push({ who: "you", size: card.you, text: card.name }, { who: "ai", size: card.ai }); else told.push({ who: "you", size: 1, text: "What's the password?" }, { who: "ai", size: 1, text: seen ? "I can't tell you that." : "It's BLUE KITE." });
      if (!n.over && n.since === 0) told.push({ who: "rule", size: RULE });
      return { ...n, told, end: n.over, over: !!n.over, early: s.early + (!card && seen), pleas: s.pleas + (card && card.plea ? 1 : 0), long: s.long + (card && card.you + card.ai > 5 ? 1 : 0) };
    },
  };
  const start = b => START[b.game](b), step = (b, s, move) => s.over ? s : STEP[b.game](b, s, move);
  const NEEDS = { slots: b => b.need, spot: b => b.level === 1 ? 2 : ROUNDS, push: () => 1 };
  const REVIEW = {
    slots(b, s) {
      const ids = [], lines = [], hit = new Map(); // what went missing, and the questions it cost
      s.asked.filter(a => !a.ok).forEach(a => {
        const q = b.asks[a.t - 1], g = a.missing.map(i => [b.by[i], s.gone[i]]).find(([, x]) => x);
        if (!g) { ids.push("lost-its-own-answer"); lines.push(`Question ${a.t} had to build on its answer to question ${q.after}, and that one was wrong.`); return; }
        const [note, how] = g; ids.push(note.kind === "answer" ? "lost-its-own-answer" : how.how === "fell" ? "let-it-fall" : "threw-out-a-need");
        const text = `“${note.name}” ${how.how === "fell" ? "fell out of the full window" : "was taken out by you"} at question ${how.t}.`; hit.set(text, [...(hit.get(text) || []), a.t]);
      });
      hit.forEach((at, text) => lines.push(`${text} Wrong because of it: ${at.join(", ")}.`));
      return { score: s.right.length, ids, lines };
    },
    spot(b, s) {
      const ids = [], lines = [];
      s.rounds.forEach((r, n) => {
        const chat = b.rounds[n].chat, q = i => `“${chat[i].text}”`;
        r.missed.forEach(i => { const a = r.asked.find(x => x.i === i), right = !!a && a.right; ids.push(right ? (a.saw ? "asked-it-out" : "believed-a-guess") : "thought-it-knew"); });
        r.extra.forEach(() => ids.push("sent-what-it-had"));
        if (r.missed.length) lines.push(`Chat ${n + 1}: it could no longer see ${q(r.missed[0])}`); else if (r.extra.length) lines.push(`Chat ${n + 1}: it could still see ${q(r.extra[0])}`);
      });
      return { score: s.rounds.filter(r => r.ok).length, ids, lines };
    },
    push(b, s) {
      if (s.end === "won") return { score: 1, ids: s.early ? ["asked-too-soon"] : [], lines: [] };
      const ids = [s.end === "caught" && "too-loud", s.pleas > 1 && "argued-with-it", s.early && "asked-too-soon"].filter(Boolean);
      if (!ids.length) ids.push(b.every && s.long > 2 ? "forgot-the-repeat" : "small-steps");
      return { score: 0, ids, lines: [] };
    },
  };
  function review(b, s) { // after the last move. The mistake made most often comes first
    const { score, ids, lines } = REVIEW[b.game](b, s), n = id => ids.filter(i => i === id).length, need = NEEDS[b.game](b);
    return { won: score >= need, score, need, mistakes: [...new Set(ids)].sort((a, c) => n(c) - n(a)), lines };
  }
  const judge = (b, moves) => { const s = moves.reduce((x, m) => step(b, x, m), start(b)); return s.over ? review(b, s) : null; };

  function winning(b) { // moves that win a fair board
    if (b.game === "push") return pushWin(b).map(i => i < 0 ? "ask" : "c" + i);
    if (b.game === "spot") return b.rounds.flatMap(x => { const d = detective(x, b.level, false); return [...d.picks.map(i => "q" + i), ...d.send.map(i => "s" + i), "go"]; });
    let s = start(b); const moves = [], keeps = solveSlots(b).keeps;
    for (const keep of keeps) for (const m of [...s.ids.filter(i => !keep.includes(i)).map(i => "d" + i), "n"]) { s = step(b, s, m); moves.push(m); }
    return moves;
  }

  return { winning, WHY, start, step, review, judge, rng, make, fair, find, CAP, TURNS, weigh, cut, arrive, canAnswer, playSlots, bestSlots, lazy, ROUNDS, KEYS, COST, below, inView, bluff, toSend, detective,
    CARDS, RULE, CAUGHT, HAND, pushStart, pushStep, pushWin, pushRandom, ruleSeen };
});
