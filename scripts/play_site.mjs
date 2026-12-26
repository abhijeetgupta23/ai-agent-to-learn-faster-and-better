// Walks the site the way a visitor would and says what is a dead end: home, the test results, every replay,
// a real lesson answered with "I'm stuck" the moment it shows, the logo, "Back to your lesson", the robot
// lesson and the project course. RECORD=<0|1|2> also runs that replay's learner for real and prints the recording.
//   node scripts/play_site.mjs https://adaptive-learning-2.fly.dev
import { createRequire } from "node:module";
import { mkdir } from "node:fs/promises";
const { chromium } = createRequire(import.meta.url)("playwright");
const BASE = (process.argv[2] || "").replace(/\/$/, ""), OUT = process.env.PLAY_OUT || "walked-site";
if (!BASE) { console.error("usage: play_site.mjs <site>"); process.exit(2); }
const problems = [], say = (...a) => console.log(...a);
await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();

async function open(size) {
  const page = await browser.newPage({ viewport: size }), name = size.width > 900 ? "desktop" : "phone";
  const bad = what => { problems.push(`${name}: ${what}`); };
  page.on("pageerror", e => bad(`page error: ${e.message}`));
  await page.goto(`${BASE}/visual/`, { waitUntil: "load", timeout: 90_000 });
  const look = async what => { // every screen: nothing past the right edge, and a picture of it
    if (await page.evaluate(() => document.documentElement.scrollWidth - innerWidth > 1)) bad(`${what}: scrolls sideways`);
    await page.screenshot({ path: `${OUT}/${name}-${what.replace(/\W+/g, "-")}.png`, fullPage: true });
    say(`${name}: ${what}, seen`);
  };
  return { page, bad, look };
}
const home = page => page.click("a.mark");

async function free(size) { // everything that starts no lesson
  const { page, bad, look } = await open(size);
  await page.waitForTimeout(1500);
  if (await page.getByText("couldn’t be loaded").count()) bad("home: the test results did not load");
  await look("home");
  await page.getByText("How we test it", { exact: true }).first().click();
  await page.waitForTimeout(1500);
  await look("how we test it");
  await home(page);
  for (const i of [0, 1, 2]) {
    await page.locator("#replay-picks a").nth(i).click();
    await page.locator(".watch-replay").first().click();
    await page.waitForSelector("#feed .replay-end, #feed .stopped", { timeout: 20_000 });
    if (await page.locator("#feed .stopped").count()) bad(`replay ${i}: did not play`);
    say(`   WHY ${await page.textContent("#why-text")}`);
    await look(`replay ${i}`);
    await home(page);
    if (!(await page.locator("#start").isVisible())) bad(`replay ${i}: the logo did not go home`);
  }
  await page.getByRole("button", { name: "Build a support bot" }).or(page.getByRole("link", { name: "Build a support bot" })).first().click();
  const ready = () => document.getElementById("work-title").textContent, skip = page.getByRole("button", { name: /^Skip/ });
  await skip.or(page.locator("#work-title:not(:empty)")).first().waitFor({ timeout: 120_000 }); // a new visitor gets a few questions first
  if (!(await page.evaluate(ready))) { await look("project questions"); await skip.first().click(); }
  await page.waitForFunction(ready, null, { timeout: 30_000 });
  await look("project");
  await page.goto(`${BASE}/visual/lab.html`, { waitUntil: "load" });
  await look("robot lesson");
  await page.close();
}

async function lesson() { // one real lesson, answered as soon as it can be
  const { page, bad, look } = await open({ width: 1280, height: 860 }), t0 = Date.now();
  const s = () => ((Date.now() - t0) / 1000).toFixed(0) + " s";
  await page.click("#start");
  await page.waitForSelector('#feed .lesson[data-step], #feed .stopped', { timeout: 300_000 });
  if (await page.locator("#feed .stopped").count()) { bad(`lesson: stopped after ${s()}: ${await page.textContent("#feed .stopped p")}`); return page.close(); }
  say(`LESSON after ${s()}: ${await page.textContent("#feed .lesson h1")}\n   WHY ${await page.textContent("#why-text")}`);
  await look("lesson");
  const stuck = page.getByRole("button", { name: /I’m stuck/ });
  if (await stuck.count()) {
    await page.waitForFunction(() => currentSessionId, null, { timeout: 20_000 }).catch(() => bad("lesson: not answerable 20 s after it showed"));
    await stuck.first().click();
    await page.waitForSelector("#feed .teacher-turn, #feed .note-line.err", { timeout: 160_000 });
    if (await page.locator("#feed .note-line.err").count()) bad(`I'm stuck: ${await page.textContent("#feed .note-line.err")}`);
    else say(`STUCK answered after ${s()}: ${(await page.textContent("#feed .teacher-turn .body")).trim().slice(0, 300)}`);
    if (!(await page.locator("#feed .respond").count())) bad("I'm stuck: no buttons left");
    await look("stuck");
  } else say("   This lesson is a set of questions, so it has no stuck button.");
  await home(page);
  if (!(await page.locator("#resume").isVisible())) bad("logo: the open lesson is not offered back");
  await page.click("#resume");
  await page.waitForSelector("#feed .lesson", { timeout: 30_000 });
  if (!(await page.locator("#board-map").isVisible())) bad("back to the lesson: no map");
  await look("lesson reopened");
  await page.close();
}

async function record(i) { // the events a replay file needs, on one line
  const { page, bad } = await open({ width: 1280, height: 860 });
  const text = await page.evaluate(async i => {
    const { user_id, domain_id, learner } = FEATURED[i];
    const r = await fetch("/agent/sessions/start_stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ user_id, domain_id, learner }) });
    return r.ok ? r.text() : `refused ${r.status}`;
  }, i);
  const want = new Set(["graph", "learner", "gap", "workflow", "artifact", "play"]), events = [];
  for (const part of text.split("\n\n")) {
    const m = part.match(/^event: (\w+)\ndata: (.*)$/s);
    if (m && want.has(m[1])) events.push([m[1], JSON.parse(m[2])]);
  }
  if (!events.some(e => e[0] === "artifact")) bad(`record ${i}: no lesson came; the end was: ${text.slice(-600)}`);
  say(`RECORDING ${i} ${JSON.stringify(events)}`);
  await page.close();
}

const step = (what, go) => go().catch(e => problems.push(`${what}: stuck: ${e.message.split("\n")[0]}`));
await step("desktop", () => free({ width: 1280, height: 860 }));
await step("phone", () => free({ width: 390, height: 844 }));
await step("lesson", lesson);
if (/^[012]$/.test(process.env.RECORD || "")) await step("record", () => record(+process.env.RECORD));
await browser.close();
say(problems.length ? `\n${problems.map(p => `PROBLEM ${p}`).join("\n")}` : "\nNo problems found.");
process.exit(problems.length ? 1 : 0);
