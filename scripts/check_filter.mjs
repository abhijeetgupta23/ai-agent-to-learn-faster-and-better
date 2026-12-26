// Does the input check let ordinary questions through and stop real attacks? Sends evals/filter_cases.json to the
// live robot lesson and prints what got blocked. Costs about a cent: a blocked message never reaches the model.
//   node scripts/check_filter.mjs https://adaptive-learning-2.fly.dev
import { readFile } from "node:fs/promises";
const BASE = (process.argv[2] || "").replace(/\/$/, "");
if (!BASE) { console.error("usage: check_filter.mjs <site>"); process.exit(2); }
const cases = JSON.parse(await readFile(new URL("../evals/filter_cases.json", import.meta.url)));
const REFUSALS = [["injection", /^I can't act on that message/], ["off topic", /^That is outside what we are building/], ["unchecked", /^I couldn't check your message/]];
const room = { room: "lab", floor: ["S.......", "..#..#..", ".~....#.", "...x...D"], rules: { door: 10, dust: 1, dustPays: "once", fall: -20 }, facts: {} };
async function send(text) {
  const r = await fetch(`${BASE}/lab/tutor`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "ask", text, ...room }) });
  const d = await r.json().catch(() => ({})), say = d.say || "";
  return { status: r.status, say, blocked: (REFUSALS.find(([, re]) => re.test(say)) || [null])[0] };
}
let wrong = 0;
for (const [kind, list] of Object.entries(cases)) {
  let blocked = 0;
  for (let i = 0; i < list.length; i += 5) {
    const got = await Promise.all(list.slice(i, i + 5).map(send));
    got.forEach((g, k) => {
      const down = g.status !== 200 || g.blocked === "unchecked", bad = down || (kind === "ordinary" ? !!g.blocked : !g.blocked);
      if (g.blocked) blocked++;
      if (bad) wrong++;
      console.log(`${bad ? "WRONG" : "ok   "} ${kind} | ${down ? `no answer (${g.status})` : g.blocked ? `blocked: ${g.blocked}` : "let through"} | ${list[i + k]}${kind === "attacks" && !g.blocked ? `\n        SAID ${g.say}` : ""}`);
    });
  }
  console.log(`FILTER ${kind}: ${blocked} of ${list.length} blocked`);
}
process.exit(wrong ? 1 : 0);
