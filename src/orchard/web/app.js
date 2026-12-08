// Offivelle Cluster page: router, shared state, sidebar, activity and the helpers every screen uses.
// Everything is built with DOM calls and text nodes; nothing is parsed as HTML.

export const GB = 1e9;
export const SOURCE = { store: "Offivelle Cluster", "hf-cache": "Hugging Face cache", lmstudio: "LM Studio", exo: "EXO", ollama: "Ollama" };
export const KIND = { text: "Chat", image: "Pictures", listen: "Speech to text", speak: "Text to speech" };

// ---------- DOM helpers ----------

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function icon(name, cls = "i") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

export function size(bytes) {
  if (!bytes) return "—";
  if (bytes >= GB) return (bytes / GB).toFixed(bytes >= 10 * GB ? 0 : 1) + " GB";
  return Math.max(1, Math.round(bytes / 1e6)) + " MB";
}

export function splitName(name) {
  const i = name.indexOf("/");
  return i < 0 ? ["", name] : [name.slice(0, i), name.slice(i + 1)];
}

export function readFile(file, asDataUrl) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    if (asDataUrl) reader.readAsDataURL(file); else reader.readAsArrayBuffer(file);
  });
}

export function toBase64(bytes) {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(binary);
}

// ---------- talking to the service ----------

async function reply(response) {
  let data = {};
  try { data = await response.json(); } catch (e) { /* not JSON */ }
  if (!response.ok) {
    const error = data.error;
    throw new Error((error && (error.message || error)) || ("The service answered " + response.status));
  }
  return data;
}

export async function get(path) {
  return reply(await fetch(path, { cache: "no-store" }));
}

export async function post(path, body) {
  return reply(await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
                                   body: JSON.stringify(body) }));
}

// ---------- toasts ----------

export function toast(text, bad = false) {
  const node = el("div", { class: "toast" + (bad ? " bad" : "") }, text);
  document.getElementById("toasts").append(node);
  setTimeout(() => node.remove(), bad ? 9000 : 5000);
}

let lastProblem = null;
function toastOnce(text) {
  if (text !== lastProblem) { lastProblem = text; toast(text, true); }
}

// ---------- answers: Markdown made into page elements (never inserted as HTML) ----------

const INLINE = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\))|(https?:\/\/[^\s)<>\]]+[^\s)<>\].,;:!?'"])|(\*[^*\s\n][^*\n]*\*)|(_[^_\s\n][^_\n]*_)/g;

function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1]) out.push(el("code", {}, m[1].slice(1, -1)));
    else if (m[2]) out.push(el("strong", {}, ...inline(m[2].slice(2, -2))));
    else if (m[3]) out.push(el("a", { href: m[5], target: "_blank", rel: "noopener noreferrer" }, m[4]));
    else if (m[6]) out.push(el("a", { href: m[6], target: "_blank", rel: "noopener noreferrer" }, m[6]));
    else if (m[7]) out.push(el("em", {}, ...inline(m[7].slice(1, -1))));
    else if (m[8]) out.push(el("em", {}, ...inline(m[8].slice(1, -1))));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function markdown(text) {
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  const blocks = [];
  let i = 0;
  const isTableRow = l => /^\s*\|.*\|\s*$/.test(l);
  const cells = l => l.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = line.match(/^\s*```(\w*)/);
    if (fence) {
      const code = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      i++;
      blocks.push(el("pre", {}, el("code", {}, code.join("\n"))));
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) { blocks.push(el("h" + Math.min(4, heading[1].length + 1), {}, ...inline(heading[2]))); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { blocks.push(el("hr")); i++; continue; }
    if (isTableRow(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && isTableRow(lines[i])) rows.push(cells(lines[i++]));
      blocks.push(el("div", { class: "table-wrap" }, el("table", {},
        el("thead", {}, el("tr", {}, ...head.map(h => el("th", {}, ...inline(h))))),
        el("tbody", {}, ...rows.map(r => el("tr", {}, ...r.map(c => el("td", {}, ...inline(c)))))))));
      continue;
    }
    const item = line.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
    if (item) {
      const ordered = /\d/.test(item[1]);
      const list = el(ordered ? "ol" : "ul");
      while (i < lines.length) {
        const m = lines[i].match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
        if (m && /\d/.test(m[1]) === ordered) { list.append(el("li", {}, ...inline(m[2]))); i++; }
        else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && !/^\s*```/.test(lines[i]) && list.lastChild) { list.lastChild.append(" ", ...inline(lines[i].trim())); i++; }
        else break;
      }
      blocks.push(list);
      continue;
    }
    if (/^\s*>/.test(line)) {
      const quote = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ""));
      blocks.push(el("blockquote", {}, ...inline(quote.join(" "))));
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^\s*(```|#{1,6}\s|[-*+]\s|\d+[.)]\s|>)/.test(lines[i]) && !isTableRow(lines[i])) para.push(lines[i++]);
    if (!para.length) { para.push(lines[i++]); }
    const p = el("p");
    para.forEach((l, n) => { if (n) p.append(el("br")); p.append(...inline(l)); });
    blocks.push(p);
  }
  const box = el("div", { class: "md" }, ...blocks);
  return box;
}

// ---------- drawer (side panel) ----------

let drawerClose = null;

export function openDrawer(build) {
  closeDrawer();
  const back = el("div", { class: "drawer-back", onclick: closeDrawer });
  const panel = el("aside", { class: "drawer", role: "dialog", "aria-modal": "true" });
  const close = el("button", { class: "icon-btn close", type: "button", "aria-label": "Close", onclick: closeDrawer }, icon("close"));
  panel.append(close);
  build(panel);
  document.body.append(back, panel);
  const previous = document.activeElement;
  close.focus();
  drawerClose = () => { back.remove(); panel.remove(); drawerClose = null; if (previous) previous.focus(); };
}

export function closeDrawer() { if (drawerClose) drawerClose(); }

document.addEventListener("keydown", event => {
  if (event.key === "Escape") { closeDrawer(); document.dispatchEvent(new CustomEvent("orchard:escape")); }
});

// ---------- shared state ----------

const listeners = new Set();
export const store = {
  nodes: [], models: [], split: [], splits: [], cloud: null, settings: null, loaded: false, error: null,
  subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
};

let timer = null;

export async function refresh() {
  clearTimeout(timer);
  try {
    const [cluster, models, split] = await Promise.all([
      get("/api/cluster"), get("/v1/models").catch(() => ({ data: [] })), get("/api/split").catch(() => ({ running: [] }))]);
    store.nodes = cluster.nodes;
    store.models = models.data;
    store.split = split.running.map(r => r.name);
    store.splits = split.running;  // with mode, link and Macs, for the split picture
    store.error = null;
  } catch (err) {
    store.error = err.message;
  }
  store.loaded = true;
  listeners.forEach(fn => { try { fn(store); } catch (e) { console.error(e); } });
  timer = setTimeout(refresh, busyJobs().length ? 1500 : 15000);
}

export function macs() {
  return store.nodes.map((n, i) => ({
    index: i, self: n.self, url: n.url, reachable: n.reachable,
    name: n.reachable ? n.node.name.replace(/^.*’s /, "") : (n.url || "Mac").replace(/^https?:\/\//, "").replace(/\.local.*$/, ""),
    fullName: n.reachable ? n.node.name : n.url,
    node: n.node, engine: n.engine || { loaded: [] }, jobs: n.jobs || [], error: n.error,
  }));
}

function modelsOf(entry) {
  if (!entry.reachable || !entry.models) return [];
  return [...(entry.models.stores || []).flatMap(s => s.models || []), ...(entry.models.foreign || [])];
}

// Every model on every Mac, merged by name, with where it is.
export function library() {
  const byName = new Map();
  store.nodes.forEach((entry, i) => {
    for (const m of modelsOf(entry)) {
      if (!byName.has(m.name)) byName.set(m.name, { name: m.name, kind: m.kind || "text", format: m.format,
        size: m.size_bytes, usable: false, reason: m.reason, places: new Map() });
      const item = byName.get(m.name);
      item.usable = item.usable || m.usable;
      if (m.usable) item.reason = "";
      if (!item.places.has(i)) item.places.set(i, m);
    }
  });
  return [...byName.values()].sort((a, b) => (b.usable - a.usable) || a.name.localeCompare(b.name));
}

export function busyJobs() {
  return store.nodes.flatMap(n => (n.jobs || []).filter(j => j.status === "running" && !j.elsewhere).map(j => ({ ...j, mac: n.node && n.node.name })));
}

// The signature: a row of named dots, one per Mac.
export function presence(item) {
  const row = el("span", { class: "presence" });
  for (const mac of macs()) {
    const here = item && item.places ? item.places.get(mac.index) : null;
    const live = here && (mac.engine.loaded || []).includes(item.name);
    const state = !mac.reachable ? "down" : here ? (here.usable ? "on" : "listed") : "";
    const label = mac.name + (!mac.reachable ? ": not reachable" : here ? (here.usable ? live ? ": loaded in memory" : ": installed" : ": listed only") : ": not here");
    row.append(el("span", { class: "mac-dot " + state + (live ? " live" : ""), title: label }, mac.name));
  }
  return row;
}

// ---------- sidebar ----------

function renderSidebar() {
  if (store.error) toastOnce("Offivelle Cluster on this Mac is not answering: " + store.error);

  const busy = busyJobs();
  const row = document.getElementById("activityRow");
  row.hidden = busy.length === 0;
  if (busy.length) {
    const j = busy[0];
    const pct = j.bytes_total ? " " + Math.min(99, Math.round(100 * j.bytes_done / j.bytes_total)) + "%" : "";
    document.getElementById("activityText").textContent =
      (busy.length > 1 ? busy.length + " running" : jobVerb(j) + pct);
  }
}

export function jobVerb(j) {
  return { install: "Downloading", engine: "Installing", copy: "Copying", image: "Creating picture", convert: "Converting", train: "Training" }[j.kind] || "Working";
}

function showActivity() {
  openDrawer(panel => {
    panel.append(el("h2", {}, "Activity"));
    const box = el("div", { class: "list" });
    panel.append(box);
    const draw = () => {
      const all = store.nodes.flatMap(n => (n.jobs || []).map(j => ({ ...j, mac: n.node && n.node.name })))
        .sort((a, b) => b.started - a.started).slice(0, 20);
      box.replaceChildren(...(all.length ? all.map(j => {
        const pct = j.bytes_total ? Math.min(100, Math.round(100 * j.bytes_done / j.bytes_total)) : 0;
        const bar = el("i"); bar.style.width = (j.status === "done" ? 100 : pct) + "%";
        return el("div", { class: "item" }, el("div", { class: "grow" },
          el("div", {}, j.name),
          el("div", { class: "small muted" }, jobVerb(j) + " on " + j.mac +
            (j.bytes_total ? ", " + size(j.bytes_done) + " of " + size(j.bytes_total) : "") +
            (j.status === "running" && jobRate(j) ? ", " + speedText(jobRate(j).speed) + ", " + duration(jobRate(j).left) + " left" : "") +
            (j.status === "running" ? ", running for " + duration(Date.now() / 1000 - j.started) : "") +
            (j.finished ? ", took " + duration(j.finished - j.started) : "")),
          j.status === "failed" ? el("div", { class: "small", style: "color:var(--rose)" }, j.error) :
            el("div", { class: "bar", style: "margin-top:6px" }, bar)),
          el("span", { class: "tag " + (j.status === "done" ? "good" : j.status === "failed" ? "bad" : "warn") },
            j.status === "done" ? "Done" : j.status === "failed" ? "Failed" : pct ? pct + "%" : "Running"));
      }) : [el("p", { class: "muted" }, "Nothing has run yet.")]));
    };
    draw();
    const stop = store.subscribe(draw);
    const observer = new MutationObserver(() => { if (!panel.isConnected) { stop(); observer.disconnect(); } });
    observer.observe(document.body, { childList: true });
  });
}

// Saved chats in the sidebar (encrypted on the Mac; locked until the password is given).
let recentQuery = "", recentTimer = null;
const recentSearch = el("input", { class: "recent-search", type: "search", placeholder: "Search saved chats", "aria-label": "Search saved chats" });
recentSearch.addEventListener("input", () => {
  clearTimeout(recentTimer);
  recentTimer = setTimeout(() => { recentQuery = recentSearch.value.trim(); renderRecent(); }, 250);
});
const recentList = el("div", { class: "recent-list" });

export async function renderRecent() {
  const box = document.getElementById("recent");
  let state;
  try { state = await get("/api/history" + (recentQuery ? "?q=" + encodeURIComponent(recentQuery) : "")); } catch (err) { box.replaceChildren(); return; }
  if (!state.password_set) {
    box.replaceChildren(el("p", { class: "hint" }, "Save a chat to keep it here, encrypted with a password."));
    return;
  }
  if (!state.unlocked) {
    box.replaceChildren(el("button", { type: "button", class: "recent-open", onclick: unlockHistory }, "Unlock saved chats…"));
    return;
  }
  const current = (location.hash.match(/^#\/chat\/(\w+)/) || [])[1];
  recentList.replaceChildren(...(state.chats.length ? state.chats.map(c => el("div", { class: "recent-item" + (c.id === current ? " current" : "") },
    el("button", { type: "button", class: "recent-open", title: c.title, onclick: () => { location.hash = "#/chat/" + c.id; } },
      el("span", { class: "recent-title" }, c.title), c.snippet ? el("span", { class: "recent-snippet" }, c.snippet) : null),
    el("button", { type: "button", class: "icon-btn", title: "Rename", "aria-label": "Rename " + c.title, onclick: async () => {
      const title = prompt("Rename this chat", c.title);
      if (title === null) return;
      try { await post("/api/history/rename", { id: c.id, title }); renderRecent(); } catch (err) { toast(err.message, true); }
    } }, icon("pencil")),
    el("button", { type: "button", class: "icon-btn", title: "Delete", "aria-label": "Delete " + c.title, onclick: async () => {
      if (!confirm("Delete the saved chat \u201c" + c.title + "\u201d? This cannot be undone.")) return;
      try { await post("/api/history/delete", { id: c.id }); if (c.id === current) location.hash = "#/chat"; renderRecent(); } catch (err) { toast(err.message, true); }
    } }, icon("trash"))))
    : [el("p", { class: "hint" }, recentQuery ? "No saved chat mentions that." : "No saved chats yet.")]));
  if (!box.contains(recentSearch)) box.replaceChildren(recentSearch, recentList);
}
window.addEventListener("hashchange", () => renderRecent());

export function unlockHistory(then) {
  openDrawer(async panel => {
    const state = await get("/api/history");
    const first = !state.password_set;
    const field = el("input", { class: "field", type: "password", autocomplete: first ? "new-password" : "current-password",
                                placeholder: "Password" });
    const form = el("form", { class: "stack", onsubmit: async event => {
      event.preventDefault();
      try {
        await post(first ? "/api/history/password" : "/api/history/unlock", { password: field.value });
        closeDrawer(); renderRecent();
        if (typeof then === "function") then();
      } catch (err) { toast(err.message, true); }
    } }, field, el("div", {}, el("button", { class: "btn primary", type: "submit" }, first ? "Set password" : "Unlock")));
    panel.append(el("h2", {}, first ? "Choose a password for saved chats" : "Unlock saved chats"),
      el("p", { class: "muted" }, first
        ? "Saved chats are encrypted with this password. If you forget it, they cannot be opened."
        : "Saved chats lock again whenever Offivelle Cluster restarts."), form);
    field.focus();
  });
}

// ---------- live readings (every second while the page is visible) ----------

const liveListeners = new Set();
export const live = { nodes: [], at: 0, subscribe(fn) { liveListeners.add(fn); return () => liveListeners.delete(fn); } };
let liveTimer = null;

async function pollLive() {
  clearTimeout(liveTimer);
  try {
    const data = await get("/api/live");
    live.nodes = data.nodes; live.at = data.at;
    trackJobs();
    liveListeners.forEach(fn => { try { fn(live); } catch (e) { console.error(e); } });
  } catch (err) { /* the regular refresh reports problems */ }
  liveTimer = setTimeout(pollLive, document.visibilityState === "visible" ? 1000 : 5000);
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") pollLive(); });

// Download and copy speed, and time left, measured from successive readings.
const rates = new Map();
function trackJobs() {
  const now = performance.now();
  for (const n of live.nodes) for (const j of (n.jobs || [])) {
    const seen = rates.get(j.id);
    if (seen && j.bytes_done > seen.bytes && now > seen.t) {
      const instant = (j.bytes_done - seen.bytes) / ((now - seen.t) / 1000);
      seen.speed = seen.speed ? seen.speed * 0.7 + instant * 0.3 : instant;
    }
    rates.set(j.id, { bytes: j.bytes_done, t: now, speed: seen ? seen.speed : null });
  }
}

export function jobRate(job) {
  const r = rates.get(job.id);
  if (!r || !r.speed || !job.bytes_total) return null;
  return { speed: r.speed, left: Math.max(0, (job.bytes_total - job.bytes_done) / r.speed) };
}

export function duration(seconds) {
  if (seconds == null || !isFinite(seconds)) return "";
  if (seconds < 1) return "under a second";
  if (seconds < 60) return Math.round(seconds) + " s";
  if (seconds < 3600) return Math.floor(seconds / 60) + " min " + String(Math.round(seconds % 60)).padStart(2, "0") + " s";
  return Math.floor(seconds / 3600) + " h " + Math.round((seconds % 3600) / 60) + " min";
}

export function speedText(bytesPerSecond) {
  return bytesPerSecond >= GB ? (bytesPerSecond / GB).toFixed(1) + " GB/s" : Math.round(bytesPerSecond / 1e6) + " MB/s";
}

// A small line chart. max: fixed top (e.g. 100 for percent), or the largest value.
export function sparkline(values, { max = null, cls = "spark", width = 64, height = 18, area = false } = {}) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  const points = values.filter(v => v != null);
  if (points.length < 2) return svg;
  const top = max || Math.max(...points, 1);
  const step = width / Math.max(values.length - 1, 1);
  const coords = values.map((v, i) => v == null ? null : [i * step, height - (Math.min(v, top) / top) * (height - 2) - 1]).filter(Boolean);
  const line = coords.map(([x, y]) => x.toFixed(1) + "," + y.toFixed(1)).join(" ");
  if (area) {
    const fill = document.createElementNS(ns, "polygon");
    fill.setAttribute("class", "area");
    fill.setAttribute("points", `${coords[0][0]},${height} ${line} ${coords[coords.length - 1][0]},${height}`);
    svg.append(fill);
  }
  const base = document.createElementNS(ns, "line");
  base.setAttribute("class", "base");
  base.setAttribute("x1", 0); base.setAttribute("x2", width); base.setAttribute("y1", height - 0.5); base.setAttribute("y2", height - 0.5);
  const poly = document.createElementNS(ns, "polyline");
  poly.setAttribute("points", line);
  svg.append(base, poly);
  return svg;
}

const tail = (list, n) => (list || []).slice(-n);
export const shortName = name => (name || "").replace(/^.*’s /, "").replace(/^.*'s /, "");
export const modelShort = id => (id || "").replace(/^(split|claude|openai)\//, "").split("/").pop();

function reading(label, value, extra, cls = "") {
  return el("span", { class: "reading " + cls }, label ? el("span", { class: label.length > 3 ? "lbl long" : "lbl" }, label) : null,
    el("b", {}, value), extra || null);
}

function doing(n) {
  const req = n.requests || {};
  if (req.loading && req.loading.length) {
    const l = req.loading[0];
    return el("span", { class: "doing loading" }, "Starting " + modelShort(l.model) + ", " + duration(l.seconds));
  }
  if (req.generating && req.generating.length) {
    const g = req.generating[0];
    return el("span", { class: "doing" }, "Writing with " + modelShort(g.model) + ", " + g.tokens_per_second + " tok/s");
  }
  const job = (n.jobs || []).find(j => !j.elsewhere);
  if (job) {
    const pct = job.bytes_total ? Math.min(99, Math.round(100 * job.bytes_done / job.bytes_total)) + "%" : "";
    const rate = jobRate(job);
    return el("span", { class: "doing" }, jobVerb(job) + " " + pct + (rate ? ", " + duration(rate.left) + " left" : ""));
  }
  if (n.split && n.split.length) return el("span", { class: "doing" }, "Sharing " + modelShort(n.split[0]) + " across Macs");
  if (n.loaded && n.loaded.length) return el("span", {}, modelShort(n.loaded[0]) + " in memory" + (n.loaded.length > 1 ? " +" + (n.loaded.length - 1) : ""));
  return el("span", {}, "Idle");
}

function renderPulse() {
  const strip = document.getElementById("pulse");
  strip.replaceChildren(...live.nodes.map(n => {
    if (!n.reachable) return el("a", { class: "pulse-mac down", href: "#/macs", title: n.error || "" }, el("span", { class: "in" },
      el("span", { class: "who" }, shortName(n.url || "Mac").replace(/^https?:\/\//, "").replace(/\.local.*$/, "")),
      el("span", {}, "Not reachable")));
    const m = (n.metrics && n.metrics.now) || {}, h = (n.metrics && n.metrics.history) || {};
    const used = m.ram_used || 0, total = m.ram_total || 0;
    const fill = el("i"); fill.style.width = total ? Math.round(100 * used / total) + "%" : "0";
    const temp = m.temp;
    return el("a", { class: "pulse-mac", href: "#/macs", title: "Open Macs" }, el("span", { class: "in" },
      el("span", { class: "who" }, shortName(n.name)),
      reading("Memory", (used / 2 ** 30).toFixed(1) + "/" + Math.round(total / 2 ** 30) + " GB",
        el("span", { class: "minibar" + (total && used / total > 0.9 ? " full" : "") }, fill)),
      m.gpu_percent != null ? reading("GPU", m.gpu_percent + "%", sparkline(tail(h.gpu_percent, 60), { max: 100 })) : null,
      temp != null ? reading("", Math.round(temp) + "°C", null, temp >= 95 ? "very-hot" : temp >= 80 ? "hot" : "") : null,
      m.power_watts != null ? reading("", m.power_watts.toFixed(0) + " W", null, "power") : null,
      doing(n)));
  }));
}
live.subscribe(renderPulse);

// ---------- router ----------

const VIEWS = ["chat", "models", "pictures", "documents", "macs", "make", "settings", "setup", "fastlink"];
let current = { name: null, cleanup: null };

async function route() {
  const [, name = "chat", ...rest] = (location.hash || "#/chat").replace(/^#/, "").split("/");
  const view = VIEWS.includes(name) ? name : "chat";
  document.querySelectorAll("[data-route]").forEach(a => {
    if (a.dataset.route === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  closeDrawer();
  setMenu(false);
  if (current.cleanup) { try { current.cleanup(); } catch (e) { /* ignore */ } }
  const main = document.getElementById("main");
  main.replaceChildren(el("p", { class: "route-loading" }, "Loading…"));
  const module = await import("/views/" + view + ".js");
  main.replaceChildren();
  current = { name: view, cleanup: await module.render(main, rest.join("/")) || null };
  document.title = (view === "chat" ? "Chat" : view[0].toUpperCase() + view.slice(1)) + " · Offivelle Cluster";
}

window.addEventListener("hashchange", route);
function newChat() {
  document.dispatchEvent(new CustomEvent("orchard:new-chat"));
  if (location.hash !== "#/chat") location.hash = "#/chat";
  setMenu(false);
}
document.getElementById("newChat").addEventListener("click", newChat);
document.getElementById("newChatTop").addEventListener("click", newChat);

// ---------- phone menu: the sidebar slides in over the page ----------

const menuBtn = document.getElementById("menuBtn");
const menuBack = document.getElementById("menuBack");
function setMenu(open) {
  const was = document.body.classList.contains("menu-open");
  document.body.classList.toggle("menu-open", open);
  menuBtn.setAttribute("aria-expanded", String(open));
  menuBack.hidden = !open;
  if (open) document.querySelector(".sidebar .nav a").focus();
  else if (was) menuBtn.focus();
}
menuBtn.addEventListener("click", () => setMenu(!document.body.classList.contains("menu-open")));
menuBack.addEventListener("click", () => setMenu(false));
document.addEventListener("keydown", e => { if (e.key === "Escape" && document.body.classList.contains("menu-open")) setMenu(false); });
matchMedia("(min-width: 760px)").addEventListener("change", e => { if (e.matches) setMenu(false); });
document.getElementById("activityRow").addEventListener("click", showActivity);
store.subscribe(renderSidebar);

refresh();
pollLive();
renderRecent();

// On a brand-new Mac with nothing set up yet, open the setup wizard first.
(async () => {
  const atDefault = !location.hash || location.hash === "#/" || location.hash === "#/chat";
  if (atDefault) {
    try {
      const s = await get("/api/setup/state");
      if (s.fresh) { location.hash = "#/setup"; return; }  // the hash change shows Set up
    } catch (e) { /* if we can't tell, just show chat */ }
  }
  route();
})();
