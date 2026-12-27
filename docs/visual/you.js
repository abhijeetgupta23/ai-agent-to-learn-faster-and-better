// The learner's own graph (#304): GET /learner/graph draws it, and a "yes" or "no" to a reason goes back.
(function (root, factory) {
  if (typeof module !== "undefined") module.exports = factory();
  else { root.You = factory(); root.You.mount(); }
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";
  const STATE = { alone: "Right, on your own", helped: "Right, with help", missed: "Not yet", met: "Not met yet" };
  const PROOF = { told: "You told us", seen: "We saw it more than once", guess: "Our guess" };

  // An idea stands one row under the lowest idea it builds on. A loop in the data can't hang the page.
  function rows(ideas) {
    const by = new Map(ideas.map(i => [i.idea, i])), depth = new Map();
    const deep = (id, path) => {
      if (depth.has(id)) return depth.get(id);
      const under = Object.keys(by.get(id).needs).filter(n => by.has(n) && !path.includes(n));
      const d = under.length ? 1 + Math.max(...under.map(n => deep(n, [...path, id]))) : 0;
      if (!path.length) depth.set(id, d);
      return d;
    };
    const out = [];
    ideas.forEach(i => { const d = deep(i.idea, []); (out[d] = out[d] || []).push(i); });
    return out.filter(Boolean);
  }
  const day = iso => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long" });

  function mount() {
    const $ = id => document.getElementById(id);
    const make = (tag, words, cls) => { const e = document.createElement(tag); if (words) e.textContent = words; if (cls) e.className = cls; return e; };
    let user = "", token = "", ideas = [], open = "";
    try { user = localStorage.getItem("lf_learner_id") || ""; token = new URLSearchParams(location.search).get("token") || localStorage.getItem("demo_token") || ""; } catch (e) { /* storage off: no graph to show */ }
    const headers = { "Content-Type": "application/json", ...(token ? { "X-Demo-Token": token } : {}) };

    function lines() {
      const box = $("map"), at = box.getBoundingClientRect(), svg = box.querySelector("svg");
      svg.textContent = "";
      const place = id => { const e = [...box.querySelectorAll(".idea")].find(b => b.dataset.idea === id); return e && e.getBoundingClientRect(); };
      ideas.forEach(i => Object.keys(i.needs).forEach(n => {
        const a = place(n), b = place(i.idea); if (!a || !b) return;
        const p = document.createElementNS("http://www.w3.org/2000/svg", "path"), x1 = a.left + a.width / 2 - at.left, y1 = a.bottom - at.top, x2 = b.left + b.width / 2 - at.left, y2 = b.top - at.top, m = (y2 - y1) / 2;
        p.setAttribute("d", `M${x1} ${y1}C${x1} ${y1 + m} ${x2} ${y2 - m} ${x2} ${y2}`);
        if (i.idea === open || n === open) p.setAttribute("class", "on");
        svg.appendChild(p);
      }));
    }
    function map() {
      const box = $("map"); box.textContent = ""; box.appendChild(document.createElementNS("http://www.w3.org/2000/svg", "svg")).setAttribute("aria-hidden", "true");
      rows(ideas).forEach(row => {
        const tier = make("div", "", "tier");
        row.forEach(i => {
          const b = make("button", "", `idea ${i.state}`); b.type = "button"; b.dataset.idea = i.idea; b.setAttribute("aria-pressed", String(i.idea === open));
          b.append(make("b", i.name), make("span", STATE[i.state])); b.onclick = () => { open = i.idea; box.querySelectorAll(".idea").forEach(o => o.setAttribute("aria-pressed", String(o === b))); lines(); part(); };
          tier.appendChild(b);
        });
        box.appendChild(tier);
      });
      lines();
    }
    function part(said) {
      const box = $("part"), i = ideas.find(x => x.idea === open); box.textContent = ""; if (!i) return;
      box.appendChild(make("h2", i.name));
      if (i.state === "met") { box.appendChild(make("p", "Another idea builds on this one. You haven't met it in a lesson yet.")); return; }
      box.append(make("h3", "What happened"), make("p", i.did[0].text), make("p", [i.did[0].where, day(i.did[0].at)].filter(Boolean).join(", "), "proof"));
      if (i.reasons.length) {
        box.appendChild(make("h3", "Why it went wrong"));
        i.reasons.forEach(r => {
          const p = make("div", "", "reason"), yn = make("div", "", "yn"); p.append(make("p", r.text), make("p", PROOF[r.proof], "proof"));
          const says = [["No, that's not why", false]]; if (r.proof !== "told") says.unshift(["Yes, that's it", true]);
          says.forEach(([w, right]) => { const b = make("button", w); b.type = "button"; b.onclick = () => tell(r.id, right, yn); yn.appendChild(b); });
          p.appendChild(yn);
          box.appendChild(p);
        });
      }
      if (i.cleared) box.append(make("h3", "It went right after"), make("p", i.cleared.charAt(0).toUpperCase() + i.cleared.slice(1)));
      if (i.check_at) box.append(make("h3", "Worth another go"), make("p", `Around ${day(i.check_at)}, to see if it stuck.`));
      if (said) { const p = make("p", said, "proof"); p.setAttribute("role", "status"); p.style.marginTop = "18px"; box.appendChild(p); }
    }
    async function tell(id, right, yn) {
      yn.querySelectorAll("button").forEach(b => { b.disabled = true; });
      try {
        const r = await fetch("../learner/graph/answer", { method: "POST", headers, body: JSON.stringify({ user_id: user, reason_id: id, right }) });
        if (!r.ok) throw new Error(r.status);
        ideas = (await r.json()).ideas; part(right ? "Thanks. The tutor now takes this as certain." : "Removed. The tutor won't use it again.");
      } catch (e) { part("That didn't save. Try again in a minute."); }
      $("part").querySelector("h2").tabIndex = -1; $("part").querySelector("h2").focus({ preventScroll: true });
    }
    async function load() {
      if (user) {
        try {
          const r = await fetch(`../learner/graph?user_id=${encodeURIComponent(user)}`, { headers }); if (!r.ok) throw new Error(r.status);
          ideas = (await r.json()).ideas;
        } catch (e) { $("wait").textContent = "Your graph couldn't be opened. Reload the page in a minute."; return; }
      }
      $("wait").hidden = true;
      if (!ideas.length) { $("empty").hidden = false; return; }
      open = ideas[0].idea; $("split").hidden = false; map(); part();
      addEventListener("resize", lines); if (document.fonts) document.fonts.ready.then(lines);
    }
    load();
  }
  return { rows, mount, STATE, PROOF };
});
