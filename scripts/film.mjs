// Films a visitor clicking through the site; logs, frame by frame, what moved after every click.
import { chromium } from "playwright"; import fs from "node:fs";
const base = process.argv[2], out = process.argv[3] || "film", w = +(process.argv[4] || 1512), h = w < 500 ? 844 : 770, real = process.argv[5] === "real";
fs.mkdirSync(out, { recursive: true });
const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: w, height: h } });

await ctx.addInitScript(() => {
  const t0 = performance.timeOrigin; let last = "";
  const X = q => { const e = document.querySelector(q); if (!e || !e.getClientRects().length) return "-"; const r = e.getBoundingClientRect(); return Math.round(r.left) + "," + Math.round(r.top + scrollY); };
  const bgAt = (x, y) => { let e = document.elementFromPoint(x, y); while (e) { const c = getComputedStyle(e).backgroundColor; if (c !== "rgba(0, 0, 0, 0)") return c.replace(/[^\d,]/g, ""); e = e.parentElement; } return "none"; };
  const log = (k, v) => console.log("@@" + JSON.stringify([Math.round(t0 + performance.now()), k, v]));
  const tick = () => { if (document.body) { const s = JSON.stringify({ logo: X("header a"), learn: X("#nav-learn"), test: X("#nav-evals"), watch: X("#nav-replays"), topic: X("#change-topic"), h1: X("h1:not([hidden])"), y: Math.round(scrollY), H: document.documentElement.scrollHeight, bar: bgAt(innerWidth / 2, 20), left: bgAt(8, 400), mid: bgAt(innerWidth / 2, 400), right: bgAt(innerWidth - 12, 400), f: [...document.fonts].filter(f => f.status === "loaded").length }); if (s !== last) { last = s; log("s", JSON.parse(s)); } } requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
  new PerformanceObserver(l => l.getEntries().forEach(e => log("shift", [+e.value.toFixed(4), e.sources.slice(0, 4).map(s => { const n = s.node; return (n?.id || n?.className?.baseVal || n?.className || n?.nodeName) + ` ${Math.round(s.previousRect.left)},${Math.round(s.previousRect.top)}>${Math.round(s.currentRect.left)},${Math.round(s.currentRect.top)}`; })]))).observe({ type: "layout-shift", buffered: true });
});
const p = await ctx.newPage(); const ev = [];
p.on("console", m => { const t = m.text(); if (t.startsWith("@@")) ev.push(JSON.parse(t.slice(2))); });
p.on("pageerror", e => ev.push([Date.now(), "ERR", e.message]));
const cdp = await ctx.newCDPSession(p); let n = 0; const frames = [];
cdp.on("Page.screencastFrame", f => { const name = String(n++).padStart(5, "0") + ".jpg"; frames.push([Math.round(f.metadata.timestamp * 1000), name]); fs.writeFileSync(`${out}/${name}`, Buffer.from(f.data, "base64")); cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {}); });
await cdp.send("Page.startScreencast", { format: "jpeg", quality: 60, everyNthFrame: 1 });
const mark = (name) => ev.push([Date.now(), "CLICK", name]);
const step = async (name, sel, wait = 2500) => { const l = typeof sel === "string" ? p.locator(sel).first() : null; if (l) { if (!(await l.isVisible().catch(() => false))) { mark(name + " (not there)"); return; } await l.scrollIntoViewIfNeeded(); await p.waitForTimeout(400); mark(name); await l.click({ timeout: 8000 }).catch(e => mark("FAILED " + e.message.slice(0, 80))); } else { mark(name); await sel(); } await p.waitForTimeout(wait); };
await step("open home", () => p.goto(base + "/visual/"), 3000);
await step("subject: Game theory", ".chip:nth-child(3)", 1200);
await step("How we test it", "#nav-evals");
await step("open a test case", ".ev-case summary", 1200);
await step("Learn", "#nav-learn");
await step("Watch a lesson (menu)", "#nav-replays");
await step("pick another replay", ".pick li:nth-child(2) a", 1200);
await step("Watch this replay", ".watch-replay", 9000);
await step("Picture first", ".fmt-pill:nth-child(2)", 1500);
await step("logo from replay", "header a");
await step("Train a robot", ".lab-door a", 3000);
await step("back home first", "header a", 2000);
await step("Write the note", ".lab-door a[href='note.html']", 3000);
await step("logo from robot", "header a", 3000);
await step("Build a support bot", ".course-door", 4000);
if (await p.locator("#placement-skip").isVisible().catch(() => false)) await step("skip questions", "#placement-skip", 3000);
await step("How we test it from project", "#nav-evals");
await step("Learn from there", "#nav-learn");
await step("logo from project", "header a");
await step("Back to your project", "#resume", 3500);
await step("logo again", "header a");
if (real) {
  await step("Start learning", "#start", 6000);
  await p.locator("#feed .lesson .body, #feed .stopped").first().waitFor({ timeout: 60000 }).catch(() => mark("no lesson"));
  mark("the lesson is on the page"); await p.waitForTimeout(+process.env.LINGER || 60000);
  await step("I'm stuck", "#feed .respond button:has-text('stuck')", 25000);
  await step("logo from lesson", "header a");
}
await b.close();
fs.writeFileSync(`${out}/events.json`, JSON.stringify({ ev, frames }));
ev.sort((a, c) => a[0] - c[0]); let t = 0, prev = {};
for (const [at, k, v] of ev) {
  if (k === "CLICK") { t = at; console.log(`\n== ${v}`); continue; }
  if (k === "s") { const d = Object.keys(v).filter(x => v[x] !== prev[x]).map(x => `${x} ${prev[x] ?? "?"} > ${v[x]}`); prev = v; console.log(`  +${at - t}ms  ${d.join(" | ")}`); }
  else console.log(`  +${at - t}ms  ${k} ${JSON.stringify(v)}`);
}
