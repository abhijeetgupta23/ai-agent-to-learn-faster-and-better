// A scene the agent wrote for one lesson, on any topic (#242, D-058). The learner is the main character:
// people come to them, they decide, and the scene shows what that decision causes.
// The agent sends words and choices only (src/schemas.py Play); every drawing here is ours and general.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory(require("./shop-art.js"), require("./people.js"));
  else root.Play = factory(SHOP_ART, People);
})(typeof window !== "undefined" ? window : globalThis, function (ART, People) {
  "use strict";
  const { escape, clamp, lerp, n1, S, GY, legs, handAt, Person, bubble, faceOf, OWNERS, OWNER_KEY, NAME_MAX, readOwner, still } = People;
  const PLACES = ["counter", "office", "workshop", "classroom"], MOVES = ["give", "refuse", "show", "fail"];
  const DOOR = 40, GUEST = 262, ME = 905, RED = "#D8432E", GREEN = "#2E8B65";
  const INK = "#1C2523", PALE = "#F3EDE1", WOOD = "#8A5F3C", WOOD_D = "#6B482D";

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
    counter: () => box(806, 150, 264, 9, ART.sign) + box(806, 232, 264, 9, ART.sign)
      + [[816, 108, 26, 42], [848, 92, 20, 58], [1000, 100, 34, 50], [816, 196, 30, 36], [1012, 186, 20, 46], [1040, 200, 22, 32]].map((r, i) => box(...r, i % 2 ? "#A9684A" : "#4F6470")).join(""),
    office: () => box(130, 60, 96, 150, "#36505E") + box(236, 60, 96, 150, "#36505E") + box(130, 170, 30, 40, "#2B414D") + box(180, 130, 46, 80, "#2B414D") + box(252, 150, 34, 60, "#2B414D") + box(296, 112, 36, 98, "#2B414D")
      + box(1010, 330, 40, 70, "#A9684A") + `<path d="M1030 330C1000 290 996 250 1008 226C1020 256 1026 290 1030 330C1034 286 1046 250 1066 236C1068 276 1050 306 1030 330Z" fill="#4F7D66"/>`,
    workshop: () => box(120, 52, 210, 112, ART.sign) + `<g stroke="${ART.shell2}" stroke-width="8" fill="none"><path d="M150 72V140M150 72H168"/><circle cx="206" cy="82" r="11"/><path d="M206 94V142"/><path d="M250 72V142M238 72H262"/><path d="M296 72L306 142"/></g>`
      + `<path d="M990 0V56" stroke="${ART.sign}" stroke-width="5"/><path d="M952 92C956 66 974 56 990 56C1006 56 1024 66 1028 92Z" fill="${ART.signon}"/>`,
    classroom: () => box(120, 300, 84, 8, WOOD_D) + box(128, 308, 6, 92, WOOD_D) + box(190, 308, 6, 92, WOOD_D)
      + `<circle cx="226" cy="98" r="40" fill="${PALE}"/><path d="M226 98V72M226 98L244 108" stroke="${INK}" stroke-width="5" stroke-linecap="round"/>`
      + box(1000, 120, 70, 8, ART.sign) + [[1004, 78, 12, 42], [1018, 70, 14, 50], [1034, 82, 10, 38], [1046, 74, 16, 46]].map((r, i) => box(...r, i % 2 ? "#A9684A" : "#4F7D66")).join(""),
  };
  const room = place => box(0, 0, 1100, 400, ART.wall) + (ROOMS[place] || ROOMS.office)() + box(0, 400, 1100, 60, ART.floor);
  // The board on the wall is what a choice changes, so a consequence can be seen for any topic.
  function board(text, state, k) {
    const c = state === "good" ? "#1F5C47" : state === "bad" ? "#7A2A20" : ART.glass, w = clamp(String(text).length * 15.5 + 48, 230, 400);
    return `<g transform="translate(590 ${n1(184 - 5 * k)})">${box(-w / 2 - 6, -45, w + 12, 90, ART.sign)}${box(-w / 2, -39, w, 78, c)}<text y="10" text-anchor="middle" font-size="29" font-weight="700" fill="${PALE}">${escape(text)}</text></g>`;
  }
  const desk = box(424, 312, 332, 16, WOOD) + box(436, 328, 308, 94, WOOD_D) + box(436, 328, 308, 8, "#543722");
  // What is being talked about: a labelled card that people hand over, take back or see break.
  function card(x, y, label, broken) {
    const w = clamp(String(label).length * 9.6 + 26, 70, 180);
    const face = `${box(-w / 2, -24, w, 48, ART.bubc)}<text y="6" text-anchor="middle" font-size="18" font-weight="600" fill="${INK}">${escape(label)}</text>`;
    return `<g transform="translate(${n1(x)} ${n1(y)}) rotate(${broken ? 9 : -3})">${face}${broken ? `<path d="M${-w / 2} -4L${-w / 6} 8L${w / 8} -10L${w / 2} 6" stroke="${RED}" stroke-width="5" fill="none"/>` : ""}</g>`;
  }

  // Draws `play` into `host`. Returns { stop, lessonReady } for the page.
  function mount(host, play) {
    const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
    const kept = readOwner();
    let owner = kept || { who: 0, name: "" }, beat = 0, now = 0, queue = [], alive = true, busy = false, tries = 0, firstTry = 0;
    const me = new Person(ME, -1), them = new Person(DOOR, 1);
    let wall = { text: play.beats[0].board, state: "", k: 0 }, tint = GREEN, glow = { a: 0, to: 0 }, prop = { k: 0, to: 0, o: 0, broken: false, up: 0 };
    host.textContent = ""; host.className = "play";
    const title = el("h2", "play-title", play.title), role = el("p", "play-role", play.role);
    const stage = el("div", "play-stage"), say = el("p", "play-say"), choices = el("div", "play-choices"), toLesson = el("button", "play-do play-lesson", "Read the lesson"), step = el("p", "play-step"), pick = el("form", "play-pick");
    say.setAttribute("role", "status"); choices.setAttribute("role", "group"); choices.setAttribute("aria-label", "What do you do?");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("preserveAspectRatio", "xMidYMid slice"); svg.setAttribute("aria-hidden", "true"); // the words below say it all
    stage.appendChild(svg); toLesson.type = "button"; toLesson.hidden = true;
    host.append(title, role, stage, step, say, choices, pick, toLesson);

    const at = (s, fn) => { queue.push([now + s, fn]); queue.sort((a, b) => a[0] - b[0]); };
    // With reduced motion nothing moves: each step lands at once.
    const settle = () => { while (queue.length) { const [t, fn] = queue.shift(); now = Math.max(now, t); fn(); } [me, them].forEach(p => { Object.assign(p.cur, p.goal); p.walk = null; }); prop.k = prop.to; glow.a = glow.to; draw(); };
    const go = () => { if (still()) settle(); };

    function draw() {
      const small = (svg.clientWidth || 999) < 600;
      svg.setAttribute("viewBox", small ? "200 0 760 460" : "108 12 980 412");
      const b = play.beats[Math.min(beat, play.beats.length - 1)], mx = me.x(now), tx = them.x(now), shadow = x => `<ellipse cx="${n1(x)}" cy="421" rx="56" ry="7" fill="#0E1A22" opacity=".18"/>`;
      let o = room(play.place) + board(wall.text, wall.state, wall.k) + `<rect width="1100" height="400" fill="${tint}" opacity="${n1(glow.a * 100) / 100}"/>`;
      o += shadow(mx) + me.draw(ART.owners[owner.who], now) + desk + shadow(tx) + them.draw(ART.people[b.who], now);
      if (prop.o) {
        const h = handAt(them.cur, legs(them.walk, now)), d = them.cur.dir, k = clamp(prop.k, 0, 1);
        o += card(lerp(590, tx + d * h[0] * S + 12, k), lerp(286, GY + h[1] * S, k) - Math.sin(Math.PI * k) * 26, b.prop, prop.broken);
      }
      svg.innerHTML = o + bubble(316, 92, them.line, them.cur.bubble, false, false);
    }
    let last = Date.now();
    const tick = () => {
      if (!alive || !host.isConnected) return;
      const t = Date.now(), dt = Math.min(0.05, (t - last) / 1000);
      last = t; now += dt;
      while (queue.length && queue[0][0] <= now) queue.shift()[1]();
      me.step(dt); them.step(dt);
      prop.k += (prop.to - prop.k) * (1 - Math.exp(-7 * dt)); glow.a += (glow.to - glow.a) * (1 - Math.exp(-9 * dt)); wall.k *= Math.exp(-6 * dt);
      if (svg.getBoundingClientRect().bottom > 0) draw(); // off screen it costs nothing to draw
      requestAnimationFrame(tick);
    };

    function arrive() {
      const b = play.beats[beat];
      tries = 0; busy = true; choices.textContent = "";
      wall = { text: b.board, state: "", k: 1 }; glow.to = 0; prop = { k: 1, to: 1, o: 1, broken: false };
      step.textContent = `${beat + 1} of ${play.beats.length}`;
      them.pose("ask", { na: 34, nf: 30 }); them.put(DOOR, 1); them.go(GUEST, now, 1.2); them.hold = 1;
      me.pose("watch"); say.textContent = `${b.name} walks in.`;
      at(1.3, () => { prop.to = 0; them.hold = 0; them.pose("ask"); ask(); });
      go();
    }
    function ask() {
      const b = play.beats[beat];
      them.line = wrap(b.says); them.goal.bubble = 1; them.talk = still() ? 0 : 1; at(1.4, () => { them.talk = 0; });
      say.textContent = `${b.name}: “${b.says}” ${b.situation}`; busy = false; choices.textContent = "";
      order(b, beat).forEach(n => {
        const o = b.options[n], button = el("button", "play-do", o.text);
        button.type = "button"; button.addEventListener("click", () => { if (!busy) choose(o, button); });
        choices.appendChild(button);
      });
    }
    function choose(o, button) {
      const b = play.beats[beat];
      busy = true; tries++; them.goal.bubble = 0; them.talk = 0;
      [...choices.children].forEach(c => { c.disabled = true; }); button.classList.add(o.right ? "good" : "bad");
      if (o.right && tries === 1) firstTry++;
      if (o.move === "give") { me.pose("point"); prop.to = 1; them.hold = 1; them.pose("ask", { na: 20, nf: 16 }); }
      else if (o.move === "refuse") me.pose("point", { na: 70, nf: -30, brow: 0.4 });
      else if (o.move === "show") me.pose("point");
      else me.pose("fix");
      at(0.7, () => {
        wall = { text: o.board, state: o.right ? "good" : "bad", k: 1 }; tint = o.right ? GREEN : RED; glow.to = o.right ? 0.12 : 0.2;
        if (!o.right && o.move !== "give") prop.broken = true;
        them.pose(o.right ? "idle" : "shrug", o.right ? { smile: 1, head: 8, ...(o.move === "give" ? { na: 20, nf: 16 } : {}) } : {});
        me.pose(o.right ? "watch" : "shrug", o.right ? { smile: 1 } : {});
        say.textContent = o.happens;
        const next = el("button", "play-do play-next", !o.right ? "Try again" : beat + 1 < play.beats.length ? "Next" : "Finish");
        next.type = "button"; next.addEventListener("click", o.right ? leave : again); choices.appendChild(next); if (host.contains(document.activeElement)) next.focus({ preventScroll: true });
      });
      go();
    }
    function again() {
      glow.to = 0; prop.broken = false; prop.to = 0; them.hold = 0; wall = { text: play.beats[beat].board, state: "", k: 1 };
      them.pose("ask"); me.pose("watch"); ask(); go(); choices.querySelector("button").focus({ preventScroll: true });
    }
    function leave() {
      choices.textContent = ""; glow.to = 0; them.goal.dir = -1; if (prop.to === 0) prop.o = 0;
      at(0.2, () => them.go(DOOR - 90, now, 0.8)); at(1.05, () => { beat++; if (beat < play.beats.length) arrive(); else finish(); });
      go();
    }
    function finish() {
      beat = play.beats.length - 1; prop.o = 0; them.put(DOOR - 90, 1); me.pose("cheer"); step.textContent = `${firstTry} of ${play.beats.length} right first time`;
      say.textContent = play.ending; choices.textContent = "";
      const b = el("button", "play-do play-next", "Play again"); b.type = "button"; b.addEventListener("click", () => { beat = 0; firstTry = 0; arrive(); }); choices.appendChild(b);
      go();
    }
    function chooseCharacter() {
      say.textContent = "Who are you?"; them.put(DOOR - 90, 1);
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
        e.preventDefault(); pick.hidden = true;
        try { localStorage.setItem(OWNER_KEY, JSON.stringify(owner)); } catch (err) { /* storage off: this visit only */ }
        arrive();
      });
    }
    if (kept) { pick.hidden = true; arrive(); } else chooseCharacter();
    if (still()) draw(); else requestAnimationFrame(tick);
    return {
      stop() { alive = false; queue = []; },
      lessonReady(open) { toLesson.hidden = false; toLesson.onclick = open; },
    };
  }
  return { PLACES, MOVES, wrap, order, mount };
});
