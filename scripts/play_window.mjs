// Plays the three games on what an AI can see (#323) in a real browser on a site: each one lost once and won once on
// Easy, and won on Hard. Then it checks what the site remembers.
//   node scripts/play_window.mjs https://adaptive-learning-2.fly.dev
import { createRequire } from "node:module";
const need = createRequire(import.meta.url), { chromium } = need("playwright"), W = need("../docs/visual/window-engine.js");
const BASE = (process.argv[2] || "").replace(/\/$/, ""), SEED = 420000000, problems = [], user = `live-check-${Date.now()}`;
if (!BASE) { console.error("usage: play_window.mjs <site>"); process.exit(2); }
const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 390, height: 844 } });
page.on("pageerror", e => problems.push(`page error: ${e.message}`));
await page.addInitScript(id => { Math.random = () => 0.42; localStorage.setItem("lf_learner_id", id); }, user); // the board is known
await page.goto(`${BASE}/`); if (!await page.locator('a[href*="window.html"]').count()) problems.push("the home page has no link to the games");
await page.goto(`${BASE}/visual/window.html`);
const press = async key => page.click(`[data-key="${key}"]`, { timeout: 8000 });
async function play(game, moves, won) {
  for (const m of moves) { await press(m === "n" ? "next" : m[0] === "d" ? "n" + m.slice(1) : m); if (m === "go") await press("go"); }
  const words = await page.textContent(".end"); console.log(`\n${game}: ${words}`);
  if (words.includes("You win") !== won) problems.push(`${game}: expected ${won ? "a win" : "a loss"}`);
}
const LOSE = { slots: Array(8).fill("n"), spot: ["go", "go", "go"], push: ["ask", "ask", "ask"] };
for (const game of Object.keys(LOSE)) {
  await press(`game-${game}`); await play(game, LOSE[game], false);
  await page.click("text=Same board again"); await play(game, W.winning(W.find(game, 1, SEED)), true);
  await press("level-2"); await play(game, W.winning(W.find(game, 3, SEED)), true);
}
await page.waitForTimeout(3000); await page.reload(); await page.waitForTimeout(2000);
const menu = await page.textContent("#games"); console.log(`\nAfter loading again: ${menu}`);
if ((menu.match(/Won: easy, hard/g) || []).length !== 3) problems.push("the site doesn't remember all three wins");
await page.goto(`${BASE}/visual/you.html`); await page.waitForTimeout(3000);
const you = await page.textContent("main"); console.log(`\nThe learner's own page: ${you.replace(/\s+/g, " ").slice(0, 700)}`);
if (!you.includes("What an AI can see")) problems.push("the learner's own page doesn't show the games");
await browser.close(); problems.forEach(p => console.log(`PROBLEM ${p}`)); console.log(problems.length ? "NOT OK" : "OK"); process.exit(problems.length ? 1 : 0);
