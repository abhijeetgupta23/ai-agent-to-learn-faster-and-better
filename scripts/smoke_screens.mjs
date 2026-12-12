// Opens the live home page in a real browser at desktop (1280px) and phone (390px) sizes,
// saves a screenshot of each, and fails if the page breaks. Run after every deploy
// (see .github/workflows/deploy.yml):
//
//   node scripts/smoke_screens.mjs https://adaptive-learning-2.fly.dev
//
// Fails on: a JS error or console error, a failed same-origin request, the home heading or
// Start button not visible, or the page scrolling sideways. Never clicks Start (no API cost).
// Screenshots go to SMOKE_OUT (default smoke-screens/). When a check fails at a size, that
// size's screenshot gets numbered red boxes around the culprits (element sticking out, broken
// image, hidden heading or button) and a red banner naming every failed check. Passing
// screenshots stay clean.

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

// Runs inside the page. Draws numbered red boxes (document coordinates, so they line up in a
// full-page screenshot) around the culprits, plus a banner listing what failed.
function drawFailureMarks({ hidden, overflow, notes }) {
  const font = "600 14px/1.25 -apple-system,'Segoe UI',Roboto,Arial,sans-serif";
  // The banner goes in first, in the normal flow, so it pushes the page down instead of
  // covering it; boxes are measured after that.
  const banner = document.createElement("div");
  banner.textContent = `Smoke check failed: ${notes.map((n) => `✗ ${n}`).join("  ")}`.slice(0, 400);
  banner.style.cssText = `display:block;position:static;margin:0;width:${document.documentElement.clientWidth}px;box-sizing:border-box;background:#E5484D;color:#fff;font:${font};padding:10px 14px;word-break:break-word`;
  document.body.prepend(banner);

  const boxes = [];
  const box = (el, label) => {
    const r = el.getBoundingClientRect();
    if (r.width * r.height === 0) return;
    boxes.push({ x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height, label });
  };
  for (const [sel, label] of hidden) {
    const el = document.querySelector(sel);
    if (el) box(el, `${label} not visible`);
  }
  if (overflow) {
    const vw = document.documentElement.clientWidth;
    // An element inside a scrolling or clipped box can't widen the page, so skip those.
    const clipped = (el) => {
      for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
        if (/(hidden|auto|scroll|clip)/.test(getComputedStyle(a).overflowX)) return true;
      }
      return false;
    };
    const out = [...document.body.querySelectorAll("*")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > vw + 1 || r.left < -1) && !clipped(el);
    });
    // Box the outermost offenders: their children usually stick out only because they do.
    out.filter((el) => !out.includes(el.parentElement)).slice(0, 4).forEach((el) => box(el, "sticks out"));
  }
  [...document.images]
    .filter((img) => img.complete && img.naturalWidth === 0)
    .slice(0, 4)
    .forEach((img) => box(img, "image failed"));

  const layer = document.createElement("div");
  layer.setAttribute("data-smoke-marks", "");
  layer.style.cssText = "position:absolute;left:0;top:0;width:0;height:0;overflow:visible;z-index:2147483647;pointer-events:none";
  boxes.slice(0, 6).forEach((b, i) => {
    const pad = 6;
    const d = document.createElement("div");
    d.style.cssText = `position:absolute;box-sizing:border-box;left:${b.x - pad}px;top:${b.y - pad}px;width:${b.w + 2 * pad}px;height:${b.h + 2 * pad}px;border:4px solid #E5484D;border-radius:6px;box-shadow:0 0 0 2px #fff`;
    const t = document.createElement("div");
    t.textContent = `${i + 1} · ${b.label}`;
    t.style.cssText = `position:absolute;left:${Math.max(b.x - pad, 0)}px;top:${b.y - pad >= 30 ? b.y - pad - 28 : b.y + 4}px;background:#E5484D;color:#fff;font:${font};padding:5px 8px;border-radius:5px;white-space:nowrap`;
    layer.append(d, t);
  });
  document.body.append(layer);
  return boxes.length;
}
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
  const failedBefore = failures.length;
  const hidden = [];
  let overflow = false;
  try {
    const res = await page.goto(BASE + "/", { waitUntil: "networkidle", timeout: NAV_TIMEOUT });
    check(`${size.name}: page loads`, !!res && res.ok(), `status ${res && res.status()}`);
  } catch (e) {
    check(`${size.name}: page loads`, false, e.message.split("\n")[0]);
  }
  try {
    for (const [sel, label] of [["#hero-h", "Heading"], ["#start", "Start button"]]) {
      const visible = await within(10_000, page.locator(sel).isVisible());
      check(`${size.name}: ${label} visible`, visible);
      if (!visible) hidden.push([sel, label]);
    }
    const sideways = await within(10_000, page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth));
    overflow = sideways > 1;
    check(`${size.name}: no sideways scroll`, !overflow, `${sideways}px too wide`);
  } catch (e) {
    check(`${size.name}: page checks ran`, false, e.message.split("\n")[0]);
  }
  check(`${size.name}: no errors on load`, errors.size === 0, [...errors].join(" | "));

  const failedHere = failures.slice(failedBefore).map((f) => f.replace(`${size.name}: `, ""));
  if (failedHere.length) {
    try {
      const n = await within(10_000, page.evaluate(drawFailureMarks, { hidden, overflow, notes: failedHere }));
      console.log(`marked ${n} culprit(s) on ${size.name}`);
    } catch (e) {
      console.log(`could not mark the screenshot: ${e.message.split("\n")[0]}`);
    }
  }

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
