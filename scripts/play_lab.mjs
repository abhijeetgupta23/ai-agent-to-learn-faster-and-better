// Plays "Train a robot" on a site the way a learner would: every room breaks, gets fixed and is won, and the
// tutor answers after each miss and runs one experiment per room. Prints what the tutor said and how long it took.
//   node scripts/play_lab.mjs https://adaptive-learning-2.fly.dev
import { createRequire } from "node:module";
import { mkdir } from "node:fs/promises";
const { chromium } = createRequire(import.meta.url)("playwright");
const BASE = (process.argv[2] || "").replace(/\/$/, ""), OUT = process.env.PLAY_OUT || "played-lab";
if (!BASE) { console.error("usage: play_lab.mjs <site>"); process.exit(2); }
const FIX = { pay: [["dustPays", "once"]], explore: [["curiosity", 0.7]], ahead: [["learns", "ahead"]], edge: [["method", "actual"]],
  alone: [["dustPays", "once"], ["learns", "ahead"], ["patience", 0.9], ["curiosity", 0.6]] };
const problems = [], say = (...a) => console.log(...a);
await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();

async function play(size, withTutor) {
  const page = await browser.newPage({ viewport: size }), name = size.width > 900 ? "desktop" : "phone";
  const bad = what => problems.push(`${name}: ${what}`), shot = n => page.screenshot({ path: `${OUT}/${name}-${n}.png`, fullPage: true });
  page.on("pageerror", e => bad(`page error: ${e.message}`));
  if (!withTutor) await page.route("**/lab/tutor", r => r.fulfill({ status: 502, contentType: "application/json", body: "{}" }));
  const tutor = async (what, act) => { // the tutor's next words, and the seconds they took
    if (!withTutor) return act();
    const t0 = Date.now(), reply = page.waitForResponse(r => r.url().endsWith("/lab/tutor"), { timeout: 60_000 });
    await act();
    const r = await reply, d = await r.json().catch(() => ({})), sent = r.request().postDataJSON();
    if (sent.kind === "result" && !Object.keys(sent.before).length) bad(`${what}: the tutor had no earlier run to compare with`);
    if (sent.kind === "result" && JSON.stringify(sent.before) === JSON.stringify(sent.facts)) say(`   NOTE ${what}: the experiment and the earlier run have the same numbers`);
    say(`TUTOR ${what} (${((Date.now() - t0) / 1000).toFixed(1)} s, ${r.status()}): ${d.say || d.message || JSON.stringify(d.detail)}${d.experiment ? `\n   EXPERIMENT ${JSON.stringify(d.experiment)}` : ""}`);
    if (/[a-z]_[a-z]|dustPays|\[\d+, ?\d+\]/.test(d.say || "")) bad(`${what}: the tutor used a code name`);
    if (what.startsWith("lab") && sent.kind === "result" && JSON.stringify(sent.before) === JSON.stringify(sent.facts)) bad(`${what}: the new room changed nothing`);
    if (!r.ok()) bad(`${what}: the tutor failed with ${r.status()}`);
    return d;
  };
  const skip = () => page.click("#skip");
  const t0 = Date.now();
  await page.goto(`${BASE}/visual/lab.html`, { waitUntil: "load", timeout: 90_000 });
  await page.click('[data-who="1"]');
  say(`${name}: ready to play after ${((Date.now() - t0) / 1000).toFixed(1)} s`);
  for (const [room, fix] of Object.entries(FIX)) {
    await page.click(`nav [data-room="${room}"]`);
    const start = async () => { await page.click(room === "alone" ? "[data-do=train]" : '[data-guess="0"]'); await skip(); };
    if (room === "alone") await start(); else await tutor(`${room}, after the miss`, start);
    await shot(`${room}-miss`);
    if (withTutor && room !== "alone") {
      await tutor(`${room}, stuck`, () => page.click("[data-do=stuck]"));
      const idea = page.locator("#ideas button").nth(room === "pay" ? 2 : 0), words = await idea.getAttribute("data-idea") || await idea.textContent();
      const d = await tutor(`${room}, “${words}”`, () => idea.click());
      if (d.experiment) { await tutor(`${room}, its own experiment`, skip); await page.waitForTimeout(300); await shot(`${room}-experiment`); await page.click("#back"); }
      else bad(`${room}: “${words}” got no experiment`);
    }
    for (const [knob, value] of fix) {
      if (typeof value === "string") await page.click(`[data-knob="${knob}"][data-value="${value}"]`);
      else await page.locator(`input[data-knob="${knob}"]`).fill(String(value));
    }
    await page.click("[data-do=train]"); await page.waitForTimeout(700);
    if (await page.evaluate(() => document.getElementById("stage").getBoundingClientRect().top < -5)) bad(`${room}: the training plays off screen`);
    await skip(); await page.waitForTimeout(300);
    if (!(await page.locator(`nav [data-room="${room}"].done`).count())) bad(`${room}: the fix did not win the room`);
    if (await page.evaluate(() => document.documentElement.scrollWidth - innerWidth > 1)) bad(`${room}: scrolls sideways`);
    await shot(`${room}-won`);
  }
  if (withTutor) {
    await page.click('nav [data-room="lab"]');
    for (const i of [0, 1, 2]) {
      const idea = page.locator("#ideas button").nth(i), words = await idea.getAttribute("data-idea") || await idea.textContent();
      const d = await tutor(`lab, “${words}”`, () => idea.click());
      if (d.experiment) { await tutor("lab, what happened", skip); await page.waitForTimeout(300); say(`   PAGE SAYS ${await page.textContent("#says")}`); await shot(`lab-${i}`); }
      else bad(`lab: “${words}” built nothing`);
    }
  }
  await page.close();
}
for (const [size, tutor] of [[{ width: 1280, height: 860 }, true], [{ width: 390, height: 844 }, false]])
  await play(size, tutor).catch(e => problems.push(`stuck at ${size.width}px: ${e.message.split("\n")[0]}`));
await browser.close();
say(problems.length ? `\n${problems.map(p => `PROBLEM ${p}`).join("\n")}` : "\nNo problems found.");
process.exit(problems.length ? 1 : 0);
