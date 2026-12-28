// Plays the games the agent writes (#242), the way a learner would, at desktop and phone sizes.
//
//   node scripts/play_games.mjs https://adaptive-learning-2.fly.dev ai psychology saved:training
//
// A topic (an id from the home page) starts ONE real lesson, which costs a few cents, and plays the
// game that comes with it, in the lesson's own order (#321): the first scene, picked wrong, then "See why" and the
// explanation, then the new scenes. "saved:<name>" plays evals/golden/scenes/<name>.json and costs nothing.
// "then:<topic>" also asks the tutor about that wrong pick, and goes on to
// the next lesson, so its log shows whether the tutor and the next game know what was picked (#298). Two lessons, two costs.
// In every scene it takes each wrong choice, tries again, then takes the right one, to the end.
// Fails on: no game, an explanation shown before the first scene, no new scenes after it, a button that doesn't work, two choices that end in the same picture with the
// words hidden, words over words or outside the frame, sideways scroll, or an error on the page.
// Screenshots and the games go to PLAY_OUT (default played-games/); each game is printed too.

import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const { chromium } = createRequire(import.meta.url)("playwright");
const [url, ...topics] = process.argv.slice(2);
if (!url || !topics.length) { console.error("usage: play_games.mjs <site> <topic or saved:name> ..."); process.exit(2); }
const BASE = url.replace(/\/$/, ""), OUT = process.env.PLAY_OUT || "played-games";
const LESSON_MS = 420_000, STEP_MS = 20_000;
const SIZES = [{ name: "desktop", width: 1280, height: 900 }, { name: "phone", width: 390, height: 844 }];

// A saved game, filled in and checked by the same form the server uses (src/schemas.py), so it needs Python and pydantic.
const saved = (name) => JSON.parse(execFileSync(process.env.PYTHON || "python3", ["-c",
  "import sys; from src.schemas import Play; print(Play.model_validate_json(open(f'evals/golden/scenes/{sys.argv[1]}.json').read()).model_dump_json())",
  name.replace(/\W/g, "")], { cwd: fileURLToPath(new URL("..", import.meta.url)), encoding: "utf8" }));

async function open(browser, size, problems) {
  const ctx = await browser.newContext({ viewport: { width: size.width, height: size.height } });
  await ctx.addInitScript(() => {
    localStorage.setItem("lf_owner", JSON.stringify({ who: 1, name: "" }));
    localStorage.setItem("lf_learner_id", "games-check-" + Date.now()); // so these lessons can be told from real ones
  });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => problems.push(`${size.name}: page error: ${e.message}`));
  await page.goto(BASE + "/", { waitUntil: "load", timeout: 90_000 });
  return page;
}

// One real lesson: the game the agent wrote for it, how long both took, and what the lesson cost.
async function writtenFor(browser, topic, problems, goOn = false) {
  const page = await open(browser, SIZES[0], problems);
  try {
    if (!(await page.evaluate((t) => DOMAINS.some((d) => d.id === t), topic))) throw new Error(`no topic called ${topic} on the home page`);
    // The page hands every event of the lesson to dispatch(); listen there.
    await page.evaluate(() => {
      window.seen = { play: null, playAt: 0, nextAt: 0, noNext: "", lessonAt: 0, cost: null, error: "", why: "", took: [], tools: [] };
      const t0 = Date.now(), before = window.dispatch;
      window.dispatch = (event, p) => {
        if (event === "play") {
          seen.why = [seen.why, ...(p.refused || [])].filter(Boolean).join("; ").slice(0, 900); seen.fromMap = !!p.from_map; seen.took.push(...(p.took || []));
          if (!seen.play) { seen.play = p.play; seen.first = p.part === 1; seen.kept = !!p.kept; seen.playAt = Date.now() - t0; }
          else { seen.play = { ...seen.play, beats: [...seen.play.beats, ...p.play.beats] }; seen.nextAt = Date.now() - t0; } // both parts as one game
        }
        if (event === "error") seen.error = `${p.type || "Error"}: ${p.message || p.detail || "no reason given"}`.slice(0, 200); // after a game, this changes nothing else on the page
        if (event === "tool_result" && p.ok === false) seen.tools.push(`${p.tool}: ${p.error}`.slice(0, 400));
        if (event === "no_play") { const why = (p.why || []).join("; ").slice(0, 900); if (p.part === 2) seen.noNext = why || "no reason given"; else seen.why = why; seen.took.push(...(p.took || [])); }
        if (p && p.cost) seen.cost = p.cost.session_usd;
        if (event === "artifact" && !seen.lessonAt) seen.lessonAt = Date.now() - t0;
        return before(event, p);
      };
    });
    await page.evaluate((t) => { document.getElementById("domain").value = t; startSession(); }, topic);
    const t0 = Date.now();
    let seen = null, tried = false;
    while (Date.now() - t0 < LESSON_MS) {
      seen = await page.evaluate(() => {
        const refused = /^error/.test(document.getElementById("status").textContent); // the request itself failed
        return { ...window.seen, over: !document.getElementById("start").disabled, error: window.seen.error || (refused ? document.querySelector("#feed .note-line.err")?.textContent.trim().slice(0, 200) || "no reason given" : "") };
      });
      if (seen.first && !tried) { tried = true; await inOrder(page, topic, seen.play, problems); }
      if (seen.over || seen.error) break; // not at the first cost: that comes with the lesson, and its game can take another minute
      await page.waitForTimeout(1000);
    }
    // A game is still played when its lesson failed, but the run is never called clean.
    if (seen.error) problems.push(`the lesson failed: ${seen.error}`);
    else if (!seen.over) problems.push(`the lesson did not finish in ${LESSON_MS / 60_000} minutes`);
    else if (!seen.lessonAt) problems.push(`the turn ended without a lesson on the page: ${seen.tools.join("; ") || "no reason given"}`);
    if (seen.first && !seen.error && !seen.nextAt) problems.push(`no new scenes after the explanation: ${seen.noNext || "no reason given"}`);
    if (seen.nextAt && !(await page.locator("#feed .lesson section.play[data-part='2']").count())) problems.push("the new scenes are not on the page after the explanation");
    await page.screenshot({ path: `${OUT}/${topic}-lesson.png`, fullPage: true });
    if (goOn && seen.play && !seen.error) seen.after = await wentOn(page, topic, seen.play, problems, seen.first);
    return seen;
  } finally { await page.context().close(); }
}

// The lesson's own order, as its learner meets it: the first scene, a wrong pick, "See why", the explanation.
async function inOrder(page, topic, play, problems) {
  const box = page.locator("#feed section.play[data-part='1']"), lesson = page.locator("#feed .lesson[data-step]");
  try {
    await page.waitForTimeout(2000);
    await page.screenshot({ path: `${OUT}/${topic}-first-scene.png` });
    await box.getByRole("button", { name: play.beats[0].options.find((o) => !o.right).text, exact: true }).click({ timeout: STEP_MS });
    await box.locator(".play-next").waitFor({ timeout: STEP_MS });
    if (await lesson.count()) problems.push("the explanation was on the page before the first scene was over");
    await box.locator(".play-next").click(); // "See why"
    await lesson.first().waitFor({ timeout: 120_000 }); // it may still be being written
    await page.waitForTimeout(1500);
    await page.screenshot({ path: `${OUT}/${topic}-explanation.png` });
  } catch (e) { problems.push(`the first scene: ${e.message.split("\n")[0]}`); }
}

const IN_MY_WORDS = {
  ai: "If it only knew single letters, every message would turn into a very long string of tiny bits, so it would be slow and I would pay for each bit. " +
    "If it had to know every whole word, the list would never end, and a new name or a typo would not be in it at all. " +
    "So it keeps a limited list of common chunks: a common word can be one chunk, and a rare word is put together from a few.",
};

// The same lesson, one wrong pick later: what the tutor says about it, and the game of the next lesson.
async function wentOn(page, topic, play, problems, opener) { // opener: there was a first scene, and `inOrder` picked wrong in it
  const first = play.beats[0], wrong = first.options.find((o) => !o.right), said = [];
  await page.evaluate(() => { const before = window.dispatch; window.turn = null; window.dispatch = (event, p) => {
    if (event === "teacher_turn") turn.said.push(p.text);
    if (event === "play") turn.play = turn.play ? { ...turn.play, beats: [...turn.play.beats, ...p.play.beats] } : p.play;
    if (event === "artifact") turn.lesson = p.artifact;
    if (event === "turn_done" || event === "error") Object.assign(turn, { done: true, cost: p.cost?.session_usd ?? null, error: event === "error" ? p.message : "" });
    return before(event, p);
  }; });
  const answer = async (correct, words) => { // through the page's own answer, so the picks go along the way they do for a learner
    await page.evaluate(([c, w]) => { window.turn = { said: [], done: false }; submitResponse(c, w, Boolean(w)); }, [correct, words]);
    await page.waitForFunction(() => turn.done, null, { timeout: LESSON_MS });
    const turn = await page.evaluate(() => window.turn);
    if (turn.error) throw new Error(`the tutor did not answer: ${turn.error}`);
    said.push(`LEARNER: ${words || "(I've got it)"}`, ...turn.said.map((t) => `TUTOR: ${t}`));
    return turn;
  };
  try {
    if (opener) {
      said.push(`PICKED, wrong: ${wrong.text}`);
      await answer(false, "I picked wrong in the first scene of the game. What did I miss?");
    }
    const asked = await answer(true, "");
    let next = asked;
    // Up to two tries at the check question. The tutor refuses an answer copied from the lesson, so ai has one in plain words.
    const seenIt = play.beats.map((b) => b.options.find((o) => o.right).happens).join(" ");
    for (let n = 0; n < 2 && !next.lesson; n++) next = await answer(true, IN_MY_WORDS[topic] || seenIt);
    if (!next.play) problems.push(`no second game to compare: ${next.lesson ? "the next lesson had none" : "the check question was not passed"}`);
    return { said, play: next.play ?? null, cost: next.cost };
  } catch (e) { problems.push(`after the game: ${e.message.split("\n")[0]}`); return { said, play: null, cost: null }; }
}

// Words the learner can't read right now, and a page that scrolls sideways.
const look = (page) => page.evaluate(() => {
  const svg = document.querySelector("#game .play-stage svg"), frame = svg.getBoundingClientRect(), bad = [];
  const words = [...svg.querySelectorAll("text")].filter((t) => {
    for (let e = t; e !== svg; e = e.parentElement) if (Number(e.getAttribute("opacity") ?? 1) < 0.3) return false;
    return t.textContent.trim();
  }).map((t) => ({ text: t.textContent.trim(), r: t.getBoundingClientRect() }));
  words.forEach(({ text, r }, i) => {
    if (r.left < frame.left - 2 || r.right > frame.right + 2 || r.top < frame.top - 2 || r.bottom > frame.bottom + 2) bad.push(`“${text}” leaves the frame`);
    for (const o of words.slice(i + 1)) {
      const w = Math.min(r.right, o.r.right) - Math.max(r.left, o.r.left), h = Math.min(r.bottom, o.r.bottom) - Math.max(r.top, o.r.top);
      if (o.text !== text && w > 4 && h > 5) bad.push(`“${text}” and “${o.text}” cover each other`);
    }
  });
  if (document.documentElement.scrollWidth - innerWidth > 1) bad.push("the page scrolls sideways");
  return bad;
});

async function playAt(browser, size, name, play, problems) {
  const page = await open(browser, size, problems), note = (where, what) => problems.push(`${size.name}, ${where}: ${what}`);
  const shot = (what) => page.locator("#game").screenshot({ path: `${OUT}/${name}-${size.name}-${what}.png` });
  try {
    await page.evaluate((p) => {
      document.getElementById("home").hidden = true; // the live page's own styles and scripts, with only the game on it
      const box = document.createElement("section"); box.id = "game"; document.getElementById("main").prepend(box);
      window.Play.mount(box, p);
    }, play);
    for (const [i, beat] of play.beats.entries()) {
      const pictures = [];
      for (const o of [...beat.options].sort((a, b) => a.right - b.right)) { // wrong ones first
        const where = `scene ${i + 1}, “${o.text}”`;
        const button = page.locator("#game .play-do:not([disabled]):not(.play-next)", { hasText: o.text }).and(page.getByRole("button", { name: o.text, exact: true }));
        await button.waitFor({ timeout: STEP_MS });
        await page.waitForTimeout(1200); // let them finish walking in and talking
        for (const b of await look(page)) note(`scene ${i + 1}, the question`, b);
        if (!pictures.length) await shot(`${i + 1}-start`);
        await button.click();
        const next = page.locator("#game .play-next");
        await next.waitFor({ timeout: STEP_MS });
        await page.waitForTimeout(500);
        for (const b of await look(page)) note(where, b);
        await shot(`${i + 1}-${o.right ? "right" : "wrong" + (pictures.length + 1)}`);
        const drawn = await page.evaluate(([stage, after]) => { // the finished drawing, words hidden
          const box = document.createElement("div");
          box.innerHTML = `<svg>${Stages.draw(stage, Stages.begin(stage), after, 1, { mute: true, person: (who, mood) => `<i class="${who}${mood}"></i>` })}</svg>`;
          box.querySelectorAll("text").forEach((t) => t.remove());
          return box.innerHTML + (stage.kind === "bond" ? JSON.stringify(after) : "");
        }, [beat.stage, o.after]);
        if (pictures.includes(drawn)) note(where, "ends in the same picture as another choice");
        pictures.push(drawn);
        const says = await next.textContent(), wanted = !o.right ? "Try again" : i + 1 < play.beats.length ? "Next" : "Finish";
        if (says !== wanted) note(where, `the button says “${says}”, not “${wanted}”`);
        await next.click();
      }
    }
    await page.getByRole("button", { name: "Play again" }).waitFor({ timeout: STEP_MS });
    for (const b of await look(page)) note("the ending", b);
    await shot("ending");
  } catch (e) {
    note("stuck", e.message.split("\n")[0]);
    await page.screenshot({ path: `${OUT}/${name}-${size.name}-stuck.png` }).catch(() => {});
  } finally { await page.context().close(); }
}

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch(process.env.PLAY_BROWSER ? { executablePath: process.env.PLAY_BROWSER } : {});
const rows = [];
await Promise.all(topics.map(async (topic, i) => {
  const problems = [], name = topic.replace(/[^\w-]/g, "_");
  let play = null, seen = {};
  try {
    if (topic.startsWith("saved:")) play = saved(topic.slice(6));
    else {
      await new Promise((r) => setTimeout(r, i * 5000)); // real lessons start one after another
      seen = await writtenFor(browser, topic.replace(/^then:/, ""), problems, topic.startsWith("then:"));
      play = seen.play;
    }
    if (play) {
      await writeFile(`${OUT}/${name}.json`, JSON.stringify(play, null, 1));
      await Promise.all(SIZES.map((size) => playAt(browser, size, name, play, problems)));
    } else problems.push(`no game came with the lesson: ${seen.why || "no reason given"}`);
  } catch (e) { problems.push(e.message.split("\n")[0]); }
  rows.push({ topic, play, why: seen.why || "", kept: !!seen.kept, took: seen.took || [], tools: seen.tools || [], after: seen.after ?? null, fromMap: !!seen.fromMap, problems: [...new Set(problems)], game: seen.playAt ? seen.playAt / 1000 : null, next: seen.nextAt ? seen.nextAt / 1000 : null, lesson: seen.lessonAt ? seen.lessonAt / 1000 : null, cost: seen.cost ?? null });
}));
await browser.close();

rows.sort((a, b) => topics.indexOf(a.topic) - topics.indexOf(b.topic));
const or = (v, unit) => v === null ? "–" : unit === "$" ? `$${v.toFixed(4)}` : `${v.toFixed(0)} s`;
const table = ["| Topic | Game | Stages | First scene after | Explanation ready after | New scenes after | Cost, before the game's last steps | Problems |", "|---|---|---|---|---|---|---|---|",
  ...rows.map((r) => `| ${r.topic} | ${r.play ? r.play.title : "none"} | ${r.play ? r.play.beats.map((b) => b.stage.kind).join(", ") : "–"} | ${or(r.game)} | ${or(r.lesson)} | ${or(r.next)} | ${or(r.cost, "$")} | ${r.problems.length} |`)].join("\n");
for (const r of rows) {
  if (r.play && !r.topic.startsWith("saved:")) console.log(`GAME ${r.topic} ${JSON.stringify(r.play)}`);
  if (r.play && r.fromMap) console.log(`NOTE ${r.topic}: planned with the course map`);
  if (r.kept) console.log(`NOTE ${r.topic}: the first scene was a kept one`);
  if (r.tools.length) console.log(`NOTE ${r.topic}: steps of the tutor that failed: ${r.tools.join("; ")}`);
  if (r.took.length) console.log(`TIMES ${r.topic}, in seconds from the start of its game: ${r.took.join(", ")}`);
  if (r.play && r.why) console.log(`NOTE ${r.topic}: before this game was shown: ${r.why}`);
  if (r.after) {
    r.after.said.forEach((line) => console.log(`AFTER ${r.topic}: ${line}`));
    if (r.after.play) console.log(`NEXT GAME ${r.topic} ${JSON.stringify(r.after.play)}`);
    if (r.after.cost !== null) console.log(`AFTER ${r.topic}: the session cost $${r.after.cost.toFixed(4)} in all`);
  }
  r.problems.forEach((p) => console.log(`PROBLEM ${r.topic}: ${p}`));
}
console.log("\n" + table);
const bad = rows.flatMap((r) => r.problems.map((p) => `- **${r.topic}**: ${p}`));
if (process.env.GITHUB_STEP_SUMMARY) await writeFile(process.env.GITHUB_STEP_SUMMARY, `## Games played on ${new Date().toISOString().slice(0, 10)}\n\n${table}\n\n${bad.join("\n") || "No problems found."}\n`, { flag: "a" });
process.exit(bad.length ? 1 : 0);
