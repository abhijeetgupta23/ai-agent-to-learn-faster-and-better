// A small fake browser for the course page (issue #189): no packages, just Node.
// stdin: {tree, script, server, scenario}; stdout: the JSON the scenario returns.
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf-8"));

class El {
  constructor(tag, attrs = {}) {
    this.tagName = String(tag).toUpperCase(); this.attrs = {}; this.kids = []; this.parentNode = null;
    this.listeners = {}; this.style = { setProperty() {}, removeProperty() {} }; this.dataset = {};
    this.value = ""; this.hidden = false; this.disabled = false; this.className = ""; this.id = "";
    const self = this;
    const names = () => self.className.split(/\s+/).filter(Boolean);
    this.classList = {
      add: (...c) => { self.className = [...new Set([...names(), ...c])].join(" "); },
      remove: (...c) => { self.className = names().filter(x => !c.includes(x)).join(" "); },
      contains: c => names().includes(c),
      toggle: (c, on) => { const want = on === undefined ? !names().includes(c) : on; self.classList[want ? "add" : "remove"](c); return want; },
    };
    for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v === null ? "" : v);
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "id") this.id = String(v);
    else if (k === "class") this.className = String(v);
    else if (k === "hidden") this.hidden = true;
    else if (k === "disabled") this.disabled = true;
    else if (k === "value") this.value = String(v);
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; if (k === "hidden") this.hidden = false; if (k === "disabled") this.disabled = false; }
  toggleAttribute(k, on) { const want = on === undefined ? !(k in this.attrs) : on; want ? this.setAttribute(k, "") : this.removeAttribute(k); return want; }
  appendChild(c) { if (c.parentNode) c.remove(); c.parentNode = this; this.kids.push(c); return c; }
  append(...cs) { cs.forEach(c => this.appendChild(typeof c === "string" ? text(c) : c)); }
  prepend(...cs) { cs.reverse().forEach(c => this.insertBefore(typeof c === "string" ? text(c) : c, this.kids[0] || null)); }
  insertBefore(c, ref) { if (!ref) return this.appendChild(c); if (c.parentNode) c.remove(); c.parentNode = this; this.kids.splice(this.kids.indexOf(ref), 0, c); return c; }
  remove() { if (!this.parentNode) return; this.parentNode.kids.splice(this.parentNode.kids.indexOf(this), 1); this.parentNode = null; }
  removeChild(c) { c.remove(); return c; }
  replaceChildren(...cs) { this.kids.slice().forEach(c => c.remove()); this.append(...cs); }
  before(c) { if (this.parentNode) this.parentNode.insertBefore(c, this); }
  replaceWith(c) { if (this.parentNode) { this.parentNode.insertBefore(c, this); this.remove(); } }
  get children() { return this.kids.filter(k => k.tagName !== "#TEXT"); }
  get childNodes() { return this.kids; }
  get firstChild() { return this.kids[0] || null; }
  get lastChild() { return this.kids[this.kids.length - 1] || null; }
  get lastElementChild() { return this.children.slice(-1)[0] || null; }
  get parentElement() { return this.parentNode; }
  get textContent() { return this.tagName === "#TEXT" ? this.data : this.kids.map(k => k.textContent).join(""); }
  set textContent(v) { if (this.tagName === "#TEXT") { this.data = String(v); return; } this.replaceChildren(); if (String(v) !== "") this.appendChild(text(v)); }
  get innerText() { return this.textContent; }
  set innerText(v) { this.textContent = v; }
  get innerHTML() { return this.textContent; }
  set innerHTML(v) { this.textContent = String(v).replace(/<[^>]*>/g, ""); }
  get type() { return this.attrs.type || (this.tagName === "BUTTON" ? "submit" : "text"); }
  set type(v) { this.attrs.type = String(v); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter(x => x !== f); }
  dispatchEvent(e) {
    e.target = e.target || this;
    for (let n = this; n; n = e.bubbles === false ? null : n.parentNode) {
      e.currentTarget = n;
      [...(n.listeners[e.type] || [])].forEach(f => f.call(n, e));
      if (n["on" + e.type]) n["on" + e.type](e);
    }
    return !e.defaultPrevented;
  }
  click() {
    if (this.disabled) return;
    const e = event("click"); this.dispatchEvent(e);
    const form = this.closest("form");
    if (!e.defaultPrevented && this.tagName === "BUTTON" && this.type === "submit" && form) form.requestSubmit();
  }
  requestSubmit() { this.dispatchEvent(event("submit")); }
  focus() {} blur() {} scrollIntoView() {} scrollTo() {} select() {} setSelectionRange() {}
  reportValidity() { return true; } checkValidity() { return true; } setCustomValidity() {}
  getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0, bottom: 0, right: 0 }; }
  matches(sel) {
    return sel.split(",").some(s => {
      const parts = s.trim().split(/\s+/);
      if (!simple(this, parts.pop())) return false;
      let n = this.parentNode;
      while (parts.length && n) { if (simple(n, parts[parts.length - 1])) parts.pop(); n = n.parentNode; }
      return !parts.length;
    });
  }
  closest(sel) { for (let n = this; n; n = n.parentNode) if (n.matches(sel)) return n; return null; }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  querySelectorAll(sel) { return this.all().filter(e => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  contains(o) { for (; o; o = o.parentNode) if (o === this) return true; return false; }
}
function simple(el, s) {
  const tag = (s.match(/^[a-zA-Z][\w-]*/) || [""])[0];
  if (tag && el.tagName !== tag.toUpperCase()) return false;
  for (const m of s.matchAll(/#([\w-]+)/g)) if (el.id !== m[1]) return false;
  for (const m of s.matchAll(/\.([\w-]+)/g)) if (!el.classList.contains(m[1])) return false;
  for (const m of s.matchAll(/\[([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]/g))
  {
    const data = m[1].startsWith("data-") ? el.dataset?.[m[1].slice(5).replace(/-(.)/g, (_, c) => c.toUpperCase())] : undefined; // set through .dataset
    const has = data !== undefined ? String(data) : el.hasAttribute(m[1]) ? el.getAttribute(m[1]) : null;
    if (has === null || (m[2] !== undefined && has !== m[2])) return false;
  }
  return true;
}
function text(v) { const t = new El("#text"); t.data = String(v); return t; }
function event(type) { return { type, bubbles: true, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.bubbles = false; } }; }
function build(node) {
  const el = new El(node.tag, node.attrs);
  if (node.text) el.appendChild(text(node.text));
  node.children.forEach(c => el.appendChild(build(c)));
  return el;
}

const root = build(input.tree);
const document = new El("document");
document.appendChild(root);
document.getElementById = id => document.all().find(e => e.id === id) || null;
document.createElement = tag => new El(tag);
document.createElementNS = (_, tag) => new El(tag);
document.createTextNode = text;
document.createDocumentFragment = () => new El("fragment");
document.body = document.querySelector("body") || root;
document.documentElement = root;

const storage = new Map(Object.entries(input.server.storage || {}));
const calls = [];
const server = input.server;
async function fetch(url, opts = {}) {
  const method = opts.method || "GET";
  const body = opts.body ? JSON.parse(opts.body) : null;
  calls.push({ url, method, body });
  if (server.routes) return routed(url, method);
  let status = 200, data = null;
  if (/\/(start_stream|respond_stream)$/.test(url) && server.stream) return streamed(server.stream, opts.signal);
  if (/\/agent\/checkins(\?|$)/.test(url)) data = server.checkins || { checkins: [] };  // #135
  else if (/\/agent\/checkins\/[^/]+\/question$/.test(url)) { data = server.checkin_question; status = server.checkin_question_status || 200; }
  else if (/\/agent\/checkins\/[^/]+\/answer$/.test(url)) { data = server.checkin_answer; status = server.checkin_answer_status || 200; }
  else if (/\/courses\/[^/]+\/placement\/questions$/.test(url)) {  // #209; default: already placed
    if (server.placement_hold) await new Promise(r => { sandbox.releasePlacement = r; });  // a slow grader
    data = server.placement_questions || { done: true, questions: [] };
    status = server.placement_questions_status || 200;
  }
  else if (/\/courses\/[^/]+\/placement\/answers$/.test(url)) { data = server.placement_answers; status = server.placement_answers_status || 200; }
  else if (/\/action$/.test(url)) {  // #132
    if (server.run_hold) await new Promise(r => { sandbox.releaseRun = r; });  // #131: a Run in progress
    data = Array.isArray(server.run) ? (server.run.length > 1 ? server.run.shift() : server.run[0]) : server.run;
    status = server.runStatus || 200;
  }
  else if (/\/tutor$/.test(url)) {
    const set = server.tutor || { feedback: "", action: "ask", rung: 1, text: "ok", cost: {} };
    data = Array.isArray(set) ? (set.length > 1 ? set.shift() : set[0]) : set;  // one reply per call
    const st = server.tutor_status || 200;
    status = Array.isArray(st) ? (st.length > 1 ? st.shift() : st[0]) : st;  // one status per call
  }
  else if (/\/dispute$/.test(url)) {  // #134
    if (server.dispute_hold) await new Promise(r => { sandbox.releaseDispute = r; });
    data = server.dispute; status = server.dispute_status || 200;
  }
  else if (/\/submit$/.test(url)) data = server.submit;
  else if (/\/rebuild$/.test(url)) data = { rebuild: { [body.milestone_id]: { active: body.action === "start" } }, built_alone: (server.session || {}).built_alone || [] };  // #133
  else if (method === "POST" && /\/courses\/[^/]+\/sessions$/.test(url)) data = server.course_session || { session_id: "sid1" };
  else if (/\/courses\/[^/]+$/.test(url)) data = server.view;
  else if (/\/courses$/.test(url)) data = { courses: server.courses || [] };
  else if (/\/agent\/sessions\/[^/]+$/.test(url)) data = server.session;
  else if (/^replays\/\d\.json$/.test(url)) { data = server.replay; status = data ? 200 : 404; }
  else status = 404;
  return { ok: status < 300, status, headers: { get: () => null }, json: async () => data || {}, text: async () => JSON.stringify(data || {}) };
}

// server.stream: {status, body, events: [[name, data], ...], breaks, hangs}. The reply arrives as server-sent events.
async function streamed({ status = 200, body = {}, events = [], breaks = false, hangs = false }, signal) {
  const chunks = events.map(([name, data]) => new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`));
  const read = async () => {
    if (chunks.length) return { value: chunks.shift(), done: false };
    if (hangs) await new Promise((_, no) => signal.addEventListener("abort", () => no(signal.reason)));
    if (breaks) throw new TypeError("network error");
    return { value: undefined, done: true };
  };
  return { ok: status < 300, status, headers: { get: () => null }, json: async () => body, body: { getReader: () => ({ read }) } };
}

// server.routes (#198, the admin page): [method, path regex, status, data], first match wins.
// The regex is matched against the path without its query; status 0 never answers.
async function routed(url, method) {
  const path = new URL(url, "http://localhost").pathname;
  const hit = server.routes.find(r => r[0] === method && new RegExp(r[1]).test(path));
  const status = hit ? hit[2] : 404, data = hit ? hit[3] : null;
  if (status === 0) return new Promise(() => {});
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => data || {}, text: async () => JSON.stringify(data || {}) };
}

const sandbox = {
  document, fetch, console: { log() {}, warn() {}, error() {}, info() {} },
  localStorage: { getItem: k => storage.has(k) ? storage.get(k) : null, setItem: (k, v) => storage.set(k, String(v)), removeItem: k => storage.delete(k) },
  setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {}, requestAnimationFrame: f => setTimeout(f, 0),
  URL, URLSearchParams, TextDecoder, TextEncoder, AbortController, crypto: require("crypto").webcrypto,
  location: { search: "", pathname: "/visual/", hash: "", href: "http://localhost/visual/", origin: "http://localhost" },
  history: { replaceState() {}, pushState() {} }, navigator: { userAgent: "test" },
  matchMedia: () => ({ matches: false, addEventListener() {}, addListener() {} }),
  addEventListener() {}, removeEventListener() {}, scrollTo() {},
  Event: function (type) { return event(type); },
};
sandbox.window = sandbox.self = sandbox.globalThis = sandbox;
vm.createContext(sandbox);
if (server.routes) {
  sandbox.location = { search: "", pathname: "/admin", hash: "", href: "http://localhost/admin", origin: "http://localhost", reload() {}, assign() {}, replace() {} };
}
vm.runInContext(input.script, sandbox);
if (server.routes) document.dispatchEvent(event("DOMContentLoaded"));

const tick = () => new Promise(r => setTimeout(r, 20));
// What a reader sees: text outside `hidden` and display:none elements.
const seen = n => n.hidden || n.style.display === "none" || /^(SCRIPT|STYLE)$/.test(n.tagName) ? ""
  : n.tagName === "#TEXT" ? n.data : n.kids.map(seen).join(" ");

const page = {
  calls, tick, document, event,
  release: async () => { sandbox.releaseDispute(); await tick(); },  // #134: let a held reply through
  releaseRun: async () => { if (sandbox.releaseRun) { sandbox.releaseRun(); sandbox.releaseRun = null; } await tick(); },  // #131
  releasePlacement: async () => { if (sandbox.releasePlacement) { sandbox.releasePlacement(); sandbox.releasePlacement = null; } await tick(); },  // #209
  storage: () => Object.fromEntries(storage),
  // the text a learner can see under #id: hidden branches left out (#133)
  visible: id => {
    if (id === undefined) return seen(document.body).replace(/\s+/g, " ").trim();
    const walk = n => n.hidden || n.style.display === "none" ? "" : n.tagName === "#TEXT" ? n.data : n.kids.map(walk).join("");
    return page.shown(id) ? walk(document.getElementById(id)) : "";
  },
  byId: id => document.getElementById(id),
  shown: id => {
    let n = document.getElementById(id);
    if (!n) return false;
    for (; n; n = n.parentNode) if (n.hidden || n.style.display === "none") return false;
    return true;
  },
  panel: () => document.querySelector(".work-side").textContent,
  click: async id => { const el = document.getElementById(id); if (!el) throw new Error("no element #" + id); el.click(); await tick(); },
  type: (id, v) => { const el = document.getElementById(id); if (!el) throw new Error("no element #" + id); el.value = v; el.dispatchEvent(event("input")); },
  open: async () => {
    await sandbox.openCourse("support_bot"); await tick();
    if (!document.getElementById("work-title").textContent) throw new Error("the course did not open");
  },
  title: () => document.getElementById("work-title").textContent,
};
sandbox.page = page;
(async () => {
  await tick();
  const out = await vm.runInContext(`(async () => { ${input.scenario} })()`, sandbox);
  process.stdout.write(JSON.stringify(out));
  process.exit(0);
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
