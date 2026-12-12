// Opens the live home page in a real browser at desktop (1280px) and phone (390px) sizes,
// saves a screenshot of each, and fails if the page breaks. Run after every deploy
// (see .github/workflows/deploy.yml):
//
//   node scripts/smoke_screens.mjs https://adaptive-learning-2.fly.dev
//
// Fails on: a JS error or console error, a failed same-origin request, the home heading or
// Start button not visible, or the page scrolling sideways. Never clicks Start (no API cost).
// Screenshots go to SMOKE_OUT (default smoke-screens/).

import { chromium } from "playwright";
import { mkdir } from "node:fs/promises";

const BASE = (process.argv[2] || "https://adaptive-learning-2.fly.dev").replace(/\/$/, "");
const OUT = process.env.SMOKE_OUT || "smoke-screens";
const NAV_TIMEOUT = Number(process.env.SMOKE_NAV_TIMEOUT_MS || 90_000);
const SIZES = [
  { name: "desktop-1280", width: 1280, height: 880 },
  { name: "phone-390", width: 390, height: 844 },
];

const failures = [];
// page.evaluate has no timeout of its own and waits forever on a page that never loaded.
const within = (ms, promise) =>
  Promise.race([promise, new Promise((_, reject) => setTimeout(() => reject(new Error(`timed out after ${ms}ms`)), ms))]);
const check = (name, ok, detail = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  " + detail : ""}`);
  if (!ok) failures.push(`${name}${detail ? ": " + detail : ""}`);
};

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();
const origin = new URL(BASE).origin;

for (const size of SIZES) {
  const ctx = await browser.newContext({ viewport: { width: size.width, height: size.height } });
  const page = await ctx.newPage();
  const errors = new Set();
  // A bad request shows up as a response, a failed request and a console error; report it once.
  page.on("pageerror", (e) => errors.add(`JS error: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) errors.add(`console: ${m.text()}`);
  });
  page.on("response", (r) => { if (r.url().startsWith(origin) && r.status() >= 400) errors.add(`HTTP ${r.status()} ${new URL(r.url()).pathname}`); });
  page.on("requestfailed", (r) => {
    const path = new URL(r.url()).pathname;
    if (r.url().startsWith(origin) && ![...errors].some((e) => e.endsWith(" " + path))) errors.add(`failed ${path}`);
  });

  // A failure at one size is recorded, and the screenshot is still attempted, so a broken
  // deploy always leaves visual evidence for both sizes.
  try {
    const res = await page.goto(BASE + "/", { waitUntil: "networkidle", timeout: NAV_TIMEOUT });
    check(`${size.name}: page loads`, !!res && res.ok(), `status ${res && res.status()}`);
  } catch (e) {
    check(`${size.name}: page loads`, false, e.message.split("\n")[0]);
  }
  try {
    check(`${size.name}: heading visible`, await within(10_000, page.locator("#hero-h").isVisible()));
    check(`${size.name}: Start button visible`, await within(10_000, page.locator("#start").isVisible()));
    const sideways = await within(10_000, page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth));
    check(`${size.name}: no sideways scroll`, sideways <= 1, `${sideways}px too wide`);
  } catch (e) {
    check(`${size.name}: page checks ran`, false, e.message.split("\n")[0]);
  }
  check(`${size.name}: no errors on load`, errors.size === 0, [...errors].join(" | "));

  try {
    await within(40_000, page.screenshot({ path: `${OUT}/${size.name}.png`, fullPage: true, timeout: 30_000 }));
    console.log(`saved ${OUT}/${size.name}.png`);
  } catch (e) {
    check(`${size.name}: screenshot saved`, false, e.message.split("\n")[0]);
  }
  await within(10_000, ctx.close()).catch(() => {});
}

await within(10_000, browser.close()).catch(() => {});
if (failures.length) {
  console.log(`\n${failures.length} check(s) failed:`);
  failures.forEach((f) => console.log(`  - ${f}`));
  process.exit(1);
}
console.log("\nAll browser checks passed.");
