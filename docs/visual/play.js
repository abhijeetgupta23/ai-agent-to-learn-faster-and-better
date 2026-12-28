// A scene the agent wrote for one lesson, on any topic (#242, D-058). The learner is the main character:
// someone comes to them, they decide, and the thing being learned moves because of it (play-stages.js).
// The agent sends words and choices only (src/schemas.py Play); every drawing here is ours and general.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./shop-art.js"), require("./people.js"), require("./play-stages.js"));
  else root.Play = factory(SHOP_ART, People, Stages);
})(typeof window !== "undefined" ? window : globalThis, function (ART, People, Stages) {
  "use strict";
  const { clamp, n1, Person, bubble, faceOf, OWNERS, OWNER_KEY, NAME_MAX, readOwner, still } = People;
  const PLACES = ["counter", "office", "workshop", "classroom"];
  const DOOR = 40, GUEST = 232, ME = 920, ACT = 1.7, DRAWN = 3, RED = "#D8432E", GREEN = "#2E8B65";
  const INK = "#1C2523", PALE = "#F3EDE1", WOOD_D = "#6B482D";

  // Two lines of about `max` letters each, for a bubble.
  function wrap(text, max = 30) {
    const lines = ["", ""];
    let n = 0;
    for (const w of String(text).split(/\s+/)) {
      if (n === 0 && lines[0] && (lines[0] + " " + w).length > max) n = 1;
      lines[n] = lines[n] ? lines[n] + " " + w : w;
    }
    return lines;
  }
  // The agent tends to write the right choice first, so the page shuffles: the same lesson always gets the same order.
  function order(beat, i) {
    let h = 7 + i;
    for (const c of beat.says + beat.options.map(o => o.text).join("")) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    const idx = beat.options.map((o, n) => n);
    for (let k = idx.length - 1; k > 0; k--) { h = (h * 1103515245 + 12345) >>> 0; const j = (h >>> 8) % (k + 1); [idx[k], idx[j]] = [idx[j], idx[k]]; }
    return idx;
  }

  // ---- places: the same evening palette, different rooms ----
  const box = (x, y, w, h, fill) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}"/>`;
  const ROOMS = {
    counter: () => box(866, 150, 204, 9, ART.sign) + box(866, 232, 204, 9, ART.sign)
      + [[874, 108, 26, 42], [962, 92, 20, 58], [1000, 100, 34, 50], [874, 196, 30, 36], [1012, 186, 20, 46], [1040, 200, 22, 32]].map((r, i) => box(...r, i % 2 ? "#A9684A" : "#4F6470")).join(""),
    office: () => box(130, 60, 96, 150, "#36505E") + box(236, 60, 96, 150, "#36505E") + box(130, 170, 30, 40, "#2B414D") + box(180, 130, 46, 80, "#2B414D") + box(252, 150, 34, 60, "#2B414D") + box(296, 112, 36, 98, "#2B414D")
      + box(1010, 330, 40, 70, "#A9684A") + `<path d="M1030 330C1000 290 996 250 1008 226C1020 256 1026 290 1030 330C1034 286 1046 250 1066 236C1068 276 1050 306 1030 330Z" fill="#4F7D66"/>`,
    workshop: () => box(120, 52, 210, 112, ART.sign) + `<g stroke="${ART.shell2}" stroke-width="8" fill="none"><path d="M150 72V140M150 72H168"/><circle cx="206" cy="82" r="11"/><path d="M206 94V142"/><path d="M250 72V142M238 72H262"/><path d="M296 72L306 142"/></g>`
      + `<path d="M990 0V56" stroke="${ART.sign}" stroke-width="5"/><path d="M952 92C956 66 974 56 990 56C1006 56 1024 66 1028 92Z" fill="${ART.signon}"/>`,
    classroom: () => box(120, 300, 84, 8, WOOD_D) + box(128, 308, 6, 92, WOOD_D) + box(190, 308, 6, 92, WOOD_D)
      + `<circle cx="226" cy="98" r="40" fill="${PALE}"/><path d="M226 98V72M226 98L244 108" stroke="${INK}" stroke-width="5" stroke-linecap="round"/>`
      + box(1000, 120, 70, 8, ART.sign) + [[1004, 78, 12, 42], [1018, 70, 14, 50], [1034, 82, 10, 38], [1046, 74, 16, 46]].map((r, i) => box(...r, i % 2 ? "#A9684A" : "#4F7D66")).join(""),
  };
  const room = place => box(0, 0, 1100, 400, ART.wall) + (ROOMS[place] || ROOMS.office)() + box(0, 400, 1100, 60, ART.floor);
  // The browser's own voice (as Listen uses, #154): nothing is downloaded, and every spoken word is also on the page.
  const SOUND_KEY = "lf_game_sound";
  function readSound(fallback) { try { const kept = localStorage.getItem(SOUND_KEY); return kept ? kept === "on" : fallback; } catch (e) { return fallback; } }

  // Draws `play` into `host`. `onPick(scene, choice)` hears every pick, by position in `play`. Returns { stop, lessonReady } for the page.
  // With `onWhy`, this is the one scene before the explanation (#321): once a choice has played out, "See why" asks the page for it.
  // `onWhy` returns false while the explanation is still being written.
  function mount(host, play, { sound: soundFirst = false, onPick = () => {}, onWhy = null } = {}) {
    const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
    const kept = readOwner();
    let owner = kept || { who: 0, name: "" }, beat = 0, now = 0, queue = [], alive = true, busy = false, tries = 0, firstTry = 0;
    const me = new Person(ME, -1), them = new Person(DOOR, 1);
    let from, to, k = 0, running = false, fall = 0, tint = GREEN, glow = { a: 0, to: 0 };
    host.textContent = ""; host.className = "play";
    const title = el("h2", "play-title", play.title), role = el("p", "play-role", play.role);
    const stage = el("div", "play-stage"), say = el("p", "play-say"), choices = el("div", "play-choices"), toLesson = el("button", "play-do play-lesson", "Read the lesson"), step = el("p", "play-step"), pick = el("form", "play-pick"), bar = el("div", "play-bar"), soundButton = el("button", "play-sound");
    say.setAttribute("role", "status"); say.tabIndex = -1; choices.setAttribute("role", "group"); choices.setAttribute("aria-label", "What do you do?");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("preserveAspectRatio", "xMidYMid slice"); svg.setAttribute("aria-hidden", "true"); // the words below say it all
    stage.appendChild(svg); toLesson.type = "button"; toLesson.hidden = true;
    bar.append(step, soundButton); host.append(title, role, stage, bar, say, choices, pick, toLesson);

    const voice = "speechSynthesis" in window ? window.speechSynthesis : null;
    let sound = readSound(soundFirst), line = "", mine = null, playing = false; // mine: what the game is saying now
    // One line at a time: a new one, or turning sound off, stops the last. Until the learner
    // presses something here, and again after `quiet`, the game never talks over the lesson being read aloud.
    function speak(text) {
      line = text;
      if (!voice || !sound || (!playing && (voice.speaking || voice.pending))) return;
      voice.cancel();
      const words = new SpeechSynthesisUtterance(text);
      words.lang = document.documentElement.lang || "en"; mine = words;
      words.onend = words.onerror = () => { if (mine === words) mine = null; };
      voice.speak(words);
    }
    const hush = () => { if (mine) voice.cancel(); mine = null; }; // only its own words: the voice is shared with the lesson
    const showSound = () => { soundButton.textContent = sound ? "Turn sound off" : "Turn sound on"; };
    soundButton.type = "button"; soundButton.hidden = true; showSound();
    soundButton.addEventListener("click", () => {
      sound = !sound; playing = true; showSound();
      try { localStorage.setItem(SOUND_KEY, sound ? "on" : "off"); } catch (e) { /* storage off: this visit only */ }
      if (sound) { if (line) speak(line); } else hush();
    });
    const haveVoice = () => { if (voice && voice.getVoices().length) soundButton.hidden = false; };
    haveVoice(); if (voice) voice.addEventListener("voiceschanged", haveVoice); // some browsers load voices late

    const at = (s, fn) => { queue.push([now + s, fn]); queue.sort((a, b) => a[0] - b[0]); };
    // With reduced motion nothing moves: each step lands at once.
    const settle = () => { while (queue.length) { const [t, fn] = queue.shift(); now = Math.max(now, t); fn(); } [me, them].forEach(p => { Object.assign(p.cur, p.goal); p.walk = null; }); if (running) k = 1; glow.a = glow.to; draw(); };
    const go = () => { if (still()) settle(); };

    // A person the agent put inside its own drawing: smaller, standing on the spot it chose.
    const standIn = (who, mood) => { const p = new Person(0, -1); Object.assign(p.cur, p.goal, Stages.MOOD[mood], { dir: 1 }); return `<g transform="scale(.42) translate(0 -421)">${p.draw(ART.people[who], now)}</g>`; };
    function draw() {
      const small = (svg.clientWidth || 999) < 600;
      svg.setAttribute("viewBox", small ? "160 6 830 450" : "108 12 980 442");
      const b = play.beats[Math.min(beat, play.beats.length - 1)], mx = me.x(now), tx = them.x(now), shadow = x => `<ellipse cx="${n1(x)}" cy="421" rx="56" ry="7" fill="#0E1A22" opacity=".18"/>`;
      let o = room(play.place) + `<rect width="1100" height="400" fill="${tint}" opacity="${n1(glow.a * 100) / 100}"/>`;
      if (from) o += Stages.draw(b.stage, from, to, k, { big: small, person: standIn });
      o += (fall ? "" : shadow(mx)) + `<g transform="translate(0 ${n1(fall * 190)}) rotate(${n1(-fall * 38)} ${n1(mx)} 300)">${me.draw(ART.owners[owner.who], now)}</g>`;
      if (fall) o += `<rect x="350" y="414" width="468" height="60" fill="#0E171C"/>`;
      o += shadow(tx) + them.draw(ART.people[b.who], now);
      svg.innerHTML = o + bubble(n1(tx > 520 ? tx - 58 : tx + 54), them.line[1] ? 104 : 92, them.line, them.cur.bubble, tx > 520, false);
    }
    let last = Date.now();
    const tick = () => {
      if (!alive || !host.isConnected) return;
      const t = Date.now(), dt = Math.min(0.05, (t - last) / 1000);
      last = t; now += dt;
      while (queue.length && queue[0][0] <= now) queue.shift()[1]();
      me.step(dt); them.step(dt);
      if (running) k = Math.min(1, k + dt / span());
      glow.a += (glow.to - glow.a) * (1 - Math.exp(-9 * dt));
      if (svg.getBoundingClientRect().bottom > 0) draw(); // off screen it costs nothing to draw
      requestAnimationFrame(tick);
    };

    const span = () => play.beats[beat].stage.kind === "drawn" ? DRAWN : ACT; // a drawing can have three steps, about a second each
    const reset = () => { const st = play.beats[beat].stage; from = to = Stages.begin(st); k = 0; running = false; fall = 0; glow.to = 0; me.put(ME, -1); };
    function arrive() {
      const b = play.beats[beat], near = b.stage.kind === "bond" ? Stages.near(b.stage.start.distance) : GUEST;
      tries = 0; busy = true; choices.textContent = ""; reset();
      step.textContent = onWhy ? "Try it first" : `${beat + 1} of ${play.beats.length}`;
      them.pose("ask"); them.put(DOOR, 1); them.go(near, now, 1.2);
      me.pose("watch"); say.textContent = `${b.name} walks in.`;
      at(1.3, ask); go();
    }
    function ask() {
      const b = play.beats[beat];
      them.pose("ask", b.stage.kind === "bond" ? Stages.MOOD[b.stage.start.mood] : {});
      them.line = wrap(b.says); them.goal.bubble = 1; them.talk = still() ? 0 : 1; at(1.4, () => { them.talk = 0; });
      say.textContent = `${b.name}: “${b.says}” ${b.situation}`; speak(`${b.says} ${b.situation}`); busy = false; choices.textContent = "";
      order(b, beat).forEach(n => {
        const o = b.options[n], button = el("button", "play-do", o.text);
        button.type = "button"; button.addEventListener("click", () => { if (!busy) { onPick(beat, n); choose(o, button); } });
        choices.appendChild(button);
      });
    }
    // The choice moves the stage first; the words come once it has been seen.
    function choose(o, button) {
      busy = true; playing = true; tries++; them.goal.bubble = 0; them.talk = 0;
      [...choices.children].forEach(c => { c.disabled = true; }); button.classList.add(o.right ? "good" : "bad");
      if (o.right && tries === 1) firstTry++;
      act(o);
    }
    function act(o) {
      const b = play.beats[beat], kind = b.stage.kind;
      say.textContent = `You: ${o.text}`; to = o.after; k = 0; running = true; me.pose("point");
      let seen = span();
      speak(o.happens); // heard while it moves, read once it has
      if (kind === "bond") {
        me.pose(o.right ? "ask" : "point"); them.pose("idle", Stages.MOOD[to.mood]);
        const x = Stages.near(to.distance), there = them.x(now);
        if (Math.abs(x - there) > 12) { at(0.3, () => { them.go(x, now, 1.1); if (x < there) at(1.2, () => { them.goal.dir = to.distance >= 5 ? -1 : 1; }); }); }
      } else if (kind === "bridge") {
        const end = Stages.crossing(b.stage, to);
        at(0.7, () => { me.pose("idle"); me.go(end.x, now, 0.5 + (ME - end.x) / 300); });
        seen = 1.3 + (ME - end.x) / 300;
        if (!end.across) at(seen, () => { me.pose("cheer", { smile: 0, brow: -1 }); const t0 = now, drop = () => { fall = still() ? 1 : Math.min(1, ((now - t0) / 0.5) ** 2); if (fall < 1) at(0.02, drop); }; drop(); });
        if (!end.across) seen += 0.6;
      }
      at(seen, () => {
        tint = o.right ? GREEN : RED; glow.to = 0.1;
        if (kind !== "bond") them.pose(o.right ? "idle" : "shrug", o.right ? { smile: 1, head: 8 } : {});
        if (!fall) me.pose(o.right ? "watch" : "shrug", o.right ? { smile: 1 } : {});
        say.textContent = o.happens;
        const next = el("button", "play-do play-next", onWhy ? "See why" : !o.right ? "Try again" : beat + 1 < play.beats.length ? "Next" : "Finish");
        next.type = "button"; choices.appendChild(next);
        next.addEventListener("click", onWhy ? () => { hush(); if (!onWhy()) { next.textContent = "Writing down why"; next.disabled = true; } } : o.right ? leave : again);
        if (onWhy && !o.right) { const retry = el("button", "play-do", "Try again"); retry.type = "button"; retry.addEventListener("click", again); choices.appendChild(retry); }
        if (!still()) { const more = el("button", "play-do", "Watch again"); more.type = "button"; more.addEventListener("click", () => watch(o)); choices.appendChild(more); }
        if (host.contains(document.activeElement)) next.focus({ preventScroll: true });
      });
      go();
    }
    // A short scene is gone before everyone has followed it, so it can be seen again.
    function watch(o) {
      const b = play.beats[beat]; playing = true;
      [...choices.children].slice(b.options.length).forEach(c => c.remove());
      reset(); me.pose("watch"); them.pose("ask"); if (b.stage.kind === "bond") them.put(Stages.near(b.stage.start.distance), 1);
      at(0.6, () => act(o)); say.focus({ preventScroll: true });
    }
    function again() {
      const b = play.beats[beat]; playing = true;
      reset(); me.pose("watch"); if (b.stage.kind === "bond") them.go(Stages.near(b.stage.start.distance), now, 0.7); at(0.8, () => { them.goal.dir = 1; });
      ask(); go(); choices.querySelector("button").focus({ preventScroll: true });
    }
    function leave() {
      playing = true; choices.textContent = ""; glow.to = 0; them.goal.dir = -1;
      at(0.2, () => them.go(DOOR - 90, now, 0.8)); at(1.05, () => { beat++; if (beat < play.beats.length) arrive(); else finish(); });
      go();
    }
    function finish() {
      beat = play.beats.length - 1; them.put(DOOR - 90, 1); me.pose("cheer"); step.textContent = `${firstTry} of ${play.beats.length} right first time`;
      say.textContent = play.ending; speak(play.ending); choices.textContent = "";
      const b = el("button", "play-do play-next", "Play again"); b.type = "button"; b.addEventListener("click", () => { beat = 0; firstTry = 0; playing = true; arrive(); }); choices.appendChild(b);
      go();
    }
    function chooseCharacter() {
      say.textContent = "Who are you?"; them.put(DOOR - 90, 1); reset();
      const row = el("div", "play-owners"), start = el("button", "play-do", "This is me"); row.setAttribute("role", "group"); row.setAttribute("aria-label", "Your character");
      OWNERS.forEach((label, i) => {
        const b = el("button", "play-owner"), face = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        b.type = "button"; b.setAttribute("aria-label", label); b.setAttribute("aria-pressed", String(i === owner.who));
        face.setAttribute("viewBox", "-96 -28 170 170"); face.setAttribute("aria-hidden", "true"); face.innerHTML = faceOf(ART.owners[i]); b.appendChild(face);
        b.addEventListener("click", () => { owner.who = i; [...row.children].forEach((x, n) => x.setAttribute("aria-pressed", String(n === i))); if (still()) draw(); });
        row.appendChild(b);
      });
      start.type = "submit"; pick.append(row, start);
      pick.addEventListener("submit", e => {
        e.preventDefault(); pick.hidden = true; playing = true;
        try { localStorage.setItem(OWNER_KEY, JSON.stringify(owner)); } catch (err) { /* storage off: this visit only */ }
        arrive();
      });
    }
    if (kept) { pick.hidden = true; arrive(); } else chooseCharacter();
    if (still()) draw(); else requestAnimationFrame(tick);
    return {
      stop() { alive = false; queue = []; if (voice) { voice.removeEventListener("voiceschanged", haveVoice); hush(); } },
      quiet() { playing = false; mine = null; }, // the lesson is being read aloud: silent until they press something here
      whyReady() { const b = choices.querySelector(".play-next:disabled"); if (b) { b.textContent = "See why"; b.disabled = false; } },
      lessonReady(open) { toLesson.hidden = false; toLesson.onclick = open; },
    };
  }
  return { PLACES, wrap, order, mount };
});
