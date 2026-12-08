// Chat: one calm conversation, any model on any Mac, the cloud or your own subscription.
import { el, icon, get, post, toast, store, library, presence, readFile, toBase64, renderRecent,
         unlockHistory, splitName, macs, duration, shortName, live, size, markdown } from "/app.js";
import { splitDiagram } from "/views/diagram.js";

const SUBSCRIPTIONS = { "subscription/claude": "Claude Code (your subscription)", "subscription/codex": "Codex (your subscription)" };

// Kept between visits to other screens.
const state = { model: null, compare: [], history: [], chatId: null, attached: null, busy: false,
                think: true, use: { web: false, documents: false, python: false, connectors: false },
                runOn: {} };  // model -> "local" or a Mac's address, when the person picked one
try { state.model = localStorage.getItem("orchard.model"); } catch (e) { /* private window */ }
try { Object.assign(state, JSON.parse(localStorage.getItem("orchard.chatTools")) || {}); } catch (e) { /* defaults */ }

function choices() {
  // Largest first: on a home setup the biggest chat model is usually the most capable.
  const lib = library().filter(m => m.usable && m.kind === "text" && !/embed/i.test(m.name))
    .sort((a, b) => (b.size || 0) - (a.size || 0));
  const local = new Set(lib.map(m => m.name));
  const extra = store.models.filter(m => !local.has(m.id) && !/embed/i.test(m.id));
  const groups = [
    { title: "On your Macs", items: lib.map(m => ({ id: m.name, item: m })) },
    { title: "Run across Macs", items: extra.filter(m => m.id.startsWith("split/")).map(m => ({ id: m.id, meta: "all your Macs" })) },
    { title: "Other models on your Macs", items: extra.filter(m => !m.id.startsWith("split/") && !m.id.startsWith("claude/") && !m.id.startsWith("openai/")).map(m => ({ id: m.id, meta: m.owned_by })) },
    { title: "Cloud", items: extra.filter(m => m.id.startsWith("claude/")).map(m => ({ id: m.id, meta: "your API key" })) },
    { title: "Your subscriptions", items: Object.entries(SUBSCRIPTIONS).map(([id, label]) => ({ id, label, meta: "on this Mac" })) },
  ];
  return groups.filter(g => g.items.length);
}

// Which Mac will answer: the one the person chose, else one with the model in memory, else the first.
function whereRuns(id) {
  if (id.startsWith("split/")) return "all your Macs";
  if (id.startsWith("claude/") || id.startsWith("openai/")) return "the cloud";
  if (SUBSCRIPTIONS[id]) return "this Mac";
  const item = library().find(m => m.name === id);
  if (!item) return null;
  const list = macs().filter(m => m.reachable && item.places.has(m.index));
  const chosen = list.find(m => (m.self ? "local" : m.url) === state.runOn[id]);
  const loaded = list.find(m => (m.engine.loaded || []).includes(id));
  return shortName((chosen || loaded || list[0] || {}).fullName || "");
}

const CHARS_PER_TOKEN = 4;  // a fair estimate until the engine reports its exact count
const count = (n, word) => n + " " + word + (n === 1 ? "" : "s");

function speedOf(name) {
  for (const n of store.nodes) if (n.reachable && n.node.speeds && n.node.speeds[name]) return n.node.speeds[name];
  return null;
}

function label(id) {
  if (SUBSCRIPTIONS[id]) return SUBSCRIPTIONS[id];
  const [org, name] = splitName(id.replace(/^(split|claude|openai)\//, ""));
  return (id.startsWith("split/") ? "Across Macs: " : "") + (name || org);
}

export async function render(root, chatId) {
  try { state.model = localStorage.getItem("orchard.model") || state.model; } catch (e) { /* ignore */ }
  const thread = el("div", { class: "thread-inner" });
  const threadBox = el("div", { class: "thread", "aria-live": "polite" }, thread);
  const pickerBox = el("div", { class: "picker" });
  const where = el("div", { class: "model-state", "aria-live": "polite" });
  const top = el("header", { class: "chat-top" }, pickerBox, where, el("span", { class: "spacer" }));
  const compareBtn = el("button", { class: "icon-btn", type: "button", title: "Compare models side by side",
                                    "aria-pressed": "false" }, icon("columns"));
  const saveBtn = el("button", { class: "icon-btn", type: "button", title: "Save this chat (encrypted)" }, icon("save"));
  top.append(compareBtn, saveBtn);

  const input = el("textarea", { rows: "1", placeholder: "Ask anything", "aria-label": "Message" });
  const file = el("input", { type: "file", hidden: true,
    accept: "image/*,.pdf,.docx,.pptx,.xlsx,.xls,.epub,.odt,.txt,.md,.markdown,.csv,.json,.html,.htm,.py,.js,.ts,.swift,.rtf,.xml,.yaml,.yml,.log" });
  const attachedBox = el("div", { class: "attached", hidden: true });
  const send = el("button", { class: "send", type: "submit", "aria-label": "Send" }, icon("send"));
  const mic = el("button", { class: "icon-btn", type: "button", title: "Speak instead of typing" }, icon("mic"));
  const tools = el("div", { class: "tools" },
    el("button", { class: "icon-btn", type: "button", title: "Attach a document, or a picture for models that can see", onclick: () => file.click() }, icon("clip")),
    el("button", { class: "icon-btn", type: "button", title: "Read a scanned page", onclick: () => {
      input.value = "Write out all the text in this picture exactly as it appears, keeping its layout. Write it once and stop.";
      file.click();
    } }, icon("scan")),
    mic, el("span", { class: "tool-row" }), el("span", { class: "spacer" }), send);
  const form = el("form", { class: "composer" }, attachedBox, input, tools, file);
  const note = el("p", { class: "foot-note" });
  const composer = el("div", { class: "composer-wrap" }, form, note);

  // While a model runs across the Macs: a small picture of who holds what and the link.
  const splitBox = el("div", { class: "split-mini", hidden: true });
  root.append(el("div", { class: "chat" }, top, splitBox, threadBox, composer));

  // ----- thinking, web and tools for the next answer -----
  let toolSettings = { web: true, documents: true, python: false, mcp: true, mcp_servers: [] };
  let toolsOpen = false;
  const toolRow = tools.querySelector(".tool-row");
  const keepChoices = () => { try { localStorage.setItem("orchard.chatTools", JSON.stringify({ think: state.think, use: state.use })); } catch (e) { /* ignore */ } };
  function drawToolChips() {
    const can = { web: toolSettings.web, documents: toolSettings.documents, python: toolSettings.python,
                  connectors: toolSettings.mcp && toolSettings.mcp_servers.some(x => x.enabled) };
    const toggle = (key, iconName, text, title) => el("button", { class: "tool-chip", type: "button", title: can[key] === false ? title + " (switched off in Settings)" : title,
      "aria-pressed": String(Boolean(state.use[key] && can[key])), disabled: can[key] === false,
      onclick: () => { state.use[key] = !state.use[key]; keepChoices(); drawToolChips(); } }, icon(iconName), el("span", {}, text));
    const thinkChip = el("button", { class: "tool-chip", type: "button", "aria-pressed": String(state.think),
      title: state.think ? "The model thinks before answering (slower, better for hard questions)" : "Answers straight away, without thinking first",
      onclick: () => { state.think = !state.think; keepChoices(); drawToolChips(); } }, icon("bulb"), el("span", {}, "Think"));
    const extra = ["documents", "python", "connectors"].filter(k => state.use[k] && can[k]).length;
    const pop = el("div", { class: "popover tool-pop", hidden: !toolsOpen });
    if (toolsOpen) {
      const row = (key, title, text) => el("label", { class: "tool-option" + (can[key] ? "" : " off") },
        el("input", { type: "checkbox", checked: Boolean(state.use[key] && can[key]), disabled: !can[key],
          onchange: e => { state.use[key] = e.target.checked; keepChoices(); drawToolChips(); } }),
        el("span", {}, el("b", {}, title), el("span", { class: "meta" }, can[key] ? text : "Switched off in Settings, Tools and connectors.")));
      pop.append(el("h3", {}, "Tools for the next answer"),
        row("documents", "Your documents", "Looks things up in your Documents collections."),
        row("python", "Run Python", "Writes and runs small programs for maths and data, locked away from the internet and your files."),
        row("connectors", "Connectors", toolSettings.mcp_servers.length ? toolSettings.mcp_servers.filter(x => x.enabled).map(x => x.name).join(", ") : "None added yet."),
        el("a", { class: "small", href: "#/settings", onclick: () => { try { localStorage.setItem("orchard.settingsTab", "tools"); } catch (e) { /* ignore */ } } }, "Tools and connectors settings"));
    }
    const toolsBtn = el("button", { class: "tool-chip", type: "button", "aria-expanded": String(toolsOpen), "aria-pressed": String(extra > 0),
      onclick: () => { toolsOpen = !toolsOpen; drawToolChips(); } }, icon("sliders"), el("span", {}, extra ? "Tools, " + extra : "Tools"));
    toolRow.replaceChildren(thinkChip, toggle("web", "globe", "Web", "Search the web and read pages, with sources"),
      el("span", { class: "tool" }, toolsBtn, pop));
  }
  const outsideTools = e => { if (toolsOpen && !e.composedPath().includes(toolRow)) { toolsOpen = false; drawToolChips(); } };
  document.addEventListener("click", outsideTools);
  get("/api/tools").then(t => { toolSettings = t; drawToolChips(); }).catch(() => drawToolChips());
  drawToolChips();

  // ----- model picker and its state (where it runs, in memory or not, loading) -----
  let open = false, query = "";
  const loading = new Map();  // model -> time we asked a Mac to load it
  const btn = el("button", { class: "picker-btn", type: "button", "aria-haspopup": "listbox", "aria-expanded": "false",
                             onclick: () => setOpen(!open) });
  const pop = el("div", { class: "popover picker-pop", role: "listbox", hidden: true });
  const search = el("input", { type: "search", class: "picker-search", placeholder: "Find a model", "aria-label": "Find a model" });
  search.addEventListener("input", () => { query = search.value.trim().toLowerCase(); drawList(); });
  search.addEventListener("keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); const first = pop.querySelector("button[role=option]"); if (first) first.click(); }
    if (e.key === "ArrowDown") { e.preventDefault(); pop.querySelector("button[role=option]")?.focus(); }
  });
  pop.addEventListener("keydown", e => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = [...pop.querySelectorAll("button[role=option]")];
    const i = items.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    (items[i + (e.key === "ArrowDown" ? 1 : -1)] || (e.key === "ArrowUp" ? search : items[i])).focus();
  });
  const list = el("div", {});
  pop.append(search, list);
  pickerBox.replaceChildren(btn, pop);

  function setOpen(value) {
    open = value;
    btn.setAttribute("aria-expanded", String(open));
    pop.hidden = !open;
    if (open) { search.value = ""; query = ""; drawList(); search.focus(); }
  }

  // Each Mac's live state (memory, loading, answering) for a model.
  function liveOf(mac) { return live.nodes.find(n => (mac.self && n.self) || (!mac.self && n.url === mac.url)); }
  function modelState(id) {
    const item = library().find(m => m.name === id);
    if (!item) return { kind: id.startsWith("claude/") || id.startsWith("openai/") ? "cloud" : SUBSCRIPTIONS[id] ? "subscription" : id.startsWith("split/") ? "split" : "other" };
    const holders = macs().filter(m => m.reachable && item.places.has(m.index) && item.places.get(m.index).usable);
    for (const mac of holders) {
      const n = liveOf(mac) || {}, req = n.requests || {};
      const gen = (req.generating || []).find(g => g.model === id);
      if (gen) return { kind: "answering", mac, speed: gen.tokens_per_second, item };
      const load = (req.loading || []).find(l => l.model === id);
      if (load) return { kind: "loading", mac, seconds: load.seconds, item };
    }
    const inMemory = holders.find(mac => macKey(mac) === state.runOn[id] && inMemoryOn(mac, id)) ||
      holders.find(mac => inMemoryOn(mac, id));
    if (inMemory) return { kind: "ready", mac: inMemory, item };
    if (loading.has(id) && Date.now() - loading.get(id) < 600000)
      return { kind: "loading", mac: holders.find(m => macKey(m) === state.runOn[id]) || holders[0],
               seconds: (Date.now() - loading.get(id)) / 1000, item };
    return { kind: "idle", mac: holders[0], item };
  }

  function drawList() {
    const groups = choices();
    const rows = [];
    for (const g of groups) {
      const items = g.items.filter(c => !query || (c.label || c.id).toLowerCase().includes(query));
      if (!items.length) continue;
      rows.push(el("h3", {}, g.title));
      for (const choice of items) {
        const speed = speedOf(choice.id);
        const st = choice.item ? modelState(choice.id) : null;
        const tag = st && st.kind === "ready" ? el("span", { class: "tag good" }, "In memory")
          : st && st.kind === "loading" ? el("span", { class: "tag warn" }, "Loading") : null;
        rows.push(el("button", { type: "button", role: "option", "aria-selected": String(choice.id === state.model),
          onclick: () => pick(choice.id) },
          el("span", { class: "opt-main" },
            el("span", { class: "name", title: choice.id }, choice.label || label(choice.id)),
            el("span", { class: "opt-sub" },
              choice.item ? presence(choice.item) : el("span", { class: "meta" }, choice.meta || ""),
              choice.item && choice.item.size ? el("span", { class: "meta" }, size(choice.item.size)) : null,
              speed ? el("span", { class: "meta" }, speed + " tok/s") : null)),
          tag));
      }
    }
    if (!rows.length) rows.push(el("p", { class: "muted small", style: "padding:10px" },
      groups.length ? "No model matches." : "No chat model is installed. Find one under Models."));
    list.replaceChildren(...rows);
  }

  // ----- where a model runs: one Mac, chosen automatically or by hand, or all Macs together -----
  const macKey = mac => mac.self ? "local" : mac.url;
  const gpuOf = mac => (mac.node && mac.node.hardware && mac.node.hardware.gpu_memory_bytes) || 0;
  const fits = (mac, item) => !item.size || gpuOf(mac) >= item.size * 1.15;
  const macSpeed = (mac, id) => (mac.node && mac.node.speeds && mac.node.speeds[id]) || null;
  const holdersOf = item => macs().filter(m => m.reachable && item.places.has(m.index) && item.places.get(m.index).usable);
  const inMemoryOn = (mac, id) => ((liveOf(mac) || {}).loaded || mac.engine.loaded || []).includes(id);

  // Best single Mac: has it in memory, else the fastest measured, else the most memory for models.
  function bestMac(item) {
    const ok = holdersOf(item).filter(m => fits(m, item));
    ok.sort((a, b) => (inMemoryOn(b, item.name) - inMemoryOn(a, item.name)) ||
      ((macSpeed(b, item.name) || 0) - (macSpeed(a, item.name) || 0)) || (gpuOf(b) - gpuOf(a)));
    return ok[0] || null;
  }

  async function loadModel(id, mac) {
    const item = library().find(m => m.name === id);
    mac = mac || (item && bestMac(item));
    if (!mac) return;
    state.runOn[id] = macKey(mac);
    loading.set(id, Date.now());
    drawState();
    try {
      const r = await post("/api/load", { name: id, node: mac.self ? null : mac.url });
      toast(label(id) + " is ready on " + mac.name + " (" + duration(r.seconds) + ").");
      import("/app.js").then(({ refresh }) => refresh());
    } catch (err) { toast("Could not load " + label(id) + " on " + mac.name + ": " + err.message, true); }
    loading.delete(id);
    drawState();
  }

  async function runTogether(id) {
    loading.set("split/" + id, Date.now());
    state.model = "split/" + id;
    try { localStorage.setItem("orchard.model", state.model); } catch (e) { /* ignore */ }
    drawPicker();
    try {
      const r = await post("/api/split", { name: id });
      toast("Starting " + label(id) + " across " + r.macs + " Macs over " + r.link + ".");
      import("/app.js").then(({ refresh }) => refresh());
    } catch (err) {
      toast("Could not run it across Macs: " + err.message, true);
      state.model = id; drawPicker();
    }
    loading.delete("split/" + id);
    drawState();
  }

  async function stopTogether(id) {
    const name = id.replace(/^split\//, "");
    try { await post("/api/split/stop", { name }); toast("Stopped running it across Macs."); }
    catch (err) { toast(err.message, true); return; }
    state.model = name;
    import("/app.js").then(({ refresh }) => refresh());
    drawPicker();
  }

  // The "Run on" menu beside the model's state.
  const runBtn = el("button", { class: "btn quiet small", type: "button", "aria-haspopup": "menu", "aria-expanded": "false" }, "Run on", icon("down"));
  const runPop = el("div", { class: "popover run-pop", role: "menu", hidden: true });
  const runBox = el("span", { class: "run-on" }, runBtn, runPop);
  runBtn.addEventListener("click", () => { runPop.hidden = !runPop.hidden; runBtn.setAttribute("aria-expanded", String(!runPop.hidden)); if (!runPop.hidden) drawRunMenu(); });
  const closeRun = () => { runPop.hidden = true; runBtn.setAttribute("aria-expanded", "false"); };
  const outsideRun = e => { if (!runPop.hidden && !e.composedPath().includes(runBox)) closeRun(); };
  document.addEventListener("click", outsideRun);

  function drawRunMenu() {
    const id = state.model.replace(/^split\//, "");
    const item = library().find(m => m.name === id);
    if (!item) { runPop.replaceChildren(); return; }
    const holders = holdersOf(item);
    const option = (title, sub, onclick, { selected = false, disabled = false, tag = null } = {}) =>
      el("button", { type: "button", role: "menuitemradio", "aria-checked": String(selected), disabled,
        onclick: () => { closeRun(); onclick(); } },
        el("span", { class: "opt-main" }, el("span", { class: "name" }, title), el("span", { class: "meta" }, sub)), tag);
    const chosen = state.model.startsWith("split/") ? "split" : state.runOn[id] || "auto";
    const best = bestMac(item);
    const rows = [el("h3", {}, "Run " + label(id) + " on"),
      option("Automatic", best ? "Now: " + best.name + ". The fastest Mac that fits; across Macs only when it is too big for one."
                                : "Across your Macs: it is too big for any one of them.",
        () => { delete state.runOn[id]; if (state.model.startsWith("split/")) stopTogether(state.model); else pick(id); },
        { selected: chosen === "auto", tag: el("span", { class: "tag good" }, "Recommended") })];
    for (const mac of macs().filter(m => m.reachable)) {
      const has = holders.some(h => h.index === mac.index);
      const speed = macSpeed(mac, id);
      const sub = !has ? "Not on this Mac. Copy it there under Models."
        : !fits(mac, item) ? "Too big for its memory (" + size(item.size) + " of about " + size(gpuOf(mac)) + ")"
        : (inMemoryOn(mac, id) ? "In memory" : "Fits, " + size(item.size) + " of about " + size(gpuOf(mac))) + (speed ? ", " + speed + " tok/s measured" : "");
      rows.push(option(mac.name, sub, () => loadModel(id, mac), { selected: chosen === macKey(mac), disabled: !has || !fits(mac, item) }));
    }
    if (holders.length > 1) {
      const together = holders.reduce((n, m) => n + gpuOf(m), 0);
      const fastLink = holders.every(h => ((h.node && h.node.hardware && h.node.hardware.rdma) || {}).active_devices?.length);
      rows.push(option("All Macs together", "Splits the model across " + holders.length + " Macs over " +
        (fastLink ? "the fast link (RDMA). " : "the Thunderbolt cable. ") +
        (best ? "Slower for a model that fits on one Mac, since every word crosses the cable; best for models too big for one."
              : "Needed here: together they have about " + size(together) + " for models."),
        () => runTogether(id), { selected: chosen === "split" }));
    } else {
      rows.push(el("p", { class: "small muted", style: "padding:6px 10px;margin:0" },
        "To run it on all Macs together, copy it to another Mac first (Models, then the model, then Copy here)."));
    }
    runPop.replaceChildren(...rows);
  }

  async function freeModel(id, mac) {
    try { await post("/api/unload", { name: id, node: mac.self ? null : mac.url }); toast("Memory freed on " + mac.name + ".");
          import("/app.js").then(({ refresh }) => refresh()); }
    catch (err) { toast(err.message, true); }
  }

  function drawState() {
    const id = state.model;
    if (!id) { where.replaceChildren(); return; }
    if (id.startsWith("split/")) {
      const running = store.split.includes(id.slice(6)) || store.models.some(m => m.id === id);
      const starting = loading.has(id);
      where.className = "model-state " + (starting || !running ? "loading" : "ready");
      // replaceChildren would print an empty slot as the word "null", so drop them.
      where.replaceChildren(...[el("span", { class: "dot " + (running ? "ok" : "busy") }),
        starting || !running ? "Starting on all Macs that have it, " + duration((Date.now() - (loading.get(id) || Date.now())) / 1000) : "Running across your Macs",
        starting || !running ? el("span", { class: "load-bar" }, el("i")) : null, runBox,
        running ? el("button", { class: "btn quiet small", type: "button", onclick: () => stopTogether(id) }, "Stop") : null].filter(Boolean));
      const info = (store.splits || []).find(r => r.rank === 0 && r.macs && r.name === id.slice(6));
      splitBox.hidden = !(running && info);
      if (running && info) splitBox.replaceChildren(splitDiagram(info, live.nodes));
      return;
    }
    splitBox.hidden = true;
    const st = modelState(id);
    const small = (text, onclick) => el("button", { class: "btn quiet small", type: "button", onclick }, text);
    const parts = {
      ready: () => [el("span", { class: "dot ok" }), "Ready on " + st.mac.name + (macSpeed(st.mac, id) ? ", " + macSpeed(st.mac, id) + " tok/s" : ""),
                    runBox, small("Free memory", () => freeModel(id, st.mac))],
      loading: () => [el("span", { class: "dot busy" }), "Loading on " + (st.mac ? st.mac.name : "your Mac") + ", " + duration(st.seconds),
                      el("span", { class: "load-bar" }, el("i"))],
      answering: () => [el("span", { class: "dot ok" }), "Answering on " + st.mac.name + ", " + st.speed + " tok/s"],
      idle: () => [el("span", { class: "dot" }), (st.mac ? "On " + st.mac.name + ", not in memory" : "Not reachable right now") +
                   (st.item && st.item.size ? " (" + size(st.item.size) + ")" : ""), st.mac ? small("Load", () => loadModel(id)) : null, runBox],
      cloud: () => ["Answers in the cloud with your key"],
      subscription: () => ["Your subscription, on this Mac"],
      split: () => ["Runs across your Macs"],
      other: () => [],
    }[st.kind]();
    where.className = "model-state " + st.kind;
    where.replaceChildren(...parts.filter(Boolean));
  }

  function drawPicker() {
    const all = choices().flatMap(g => g.items.map(i => i.id));
    // Wait until the Macs have answered before choosing for the person; prefer a model on a Mac.
    if (store.loaded && (!state.model || !all.includes(state.model))) state.model = all[0] || null;
    btn.replaceChildren(el("span", { class: "name-text" }, state.model ? label(state.model) : "No model yet"), icon("down"));
    if (open) drawList();
    drawState();
    send.disabled = state.busy || !state.model;
  }

  function pick(id) {
    state.model = id;
    try { localStorage.setItem("orchard.model", id); } catch (e) { /* ignore */ }
    setOpen(false);
    drawPicker();
    input.focus();
    // Start loading it straight away on the best Mac, so the first answer does not wait for it.
    // A model too big for any one Mac runs across the Macs that have it.
    const st = modelState(id);
    const item = library().find(m => m.name === id);
    if (st.kind !== "idle" || !item) return;
    const best = bestMac(item);
    if (best) loadModel(id, best);
    else if (holdersOf(item).length > 1) { toast(label(id) + " is too big for one Mac: running it across your Macs."); runTogether(id); }
    else toast(label(id) + " is too big for this Mac's memory. Copy it to another Mac and run it across your Macs.", true);
  }

  const closePicker = () => { if (open) { setOpen(false); btn.focus(); } if (!runPop.hidden) { closeRun(); runBtn.focus(); } };
  document.addEventListener("orchard:escape", closePicker);
  // composedPath: the click's own path, so a part redrawn meanwhile still counts as inside.
  const outside = event => { if (open && !event.composedPath().includes(pickerBox)) setOpen(false); };
  document.addEventListener("click", outside);
  const stopLive = live.subscribe(() => { drawState(); if (open) drawList(); });

  // ----- compare -----
  compareBtn.addEventListener("click", () => {
    if (state.compare.length) { state.compare = []; compareBtn.setAttribute("aria-pressed", "false"); compareBtn.classList.remove("on"); note.textContent = ""; return; }
    const ids = choices().flatMap(g => g.items.map(i => i.id)).filter(id => id !== state.model && !SUBSCRIPTIONS[id]);
    if (!ids.length) { toast("Install a second model to compare."); return; }
    const pickers = [0, 1].map(i => el("select", { class: "field" }, el("option", { value: "" }, i ? "(no third model)" : "Choose a model"),
      ...ids.map(id => el("option", { value: id }, label(id)))));
    pickers[0].value = ids[0];
    import("/app.js").then(({ openDrawer, closeDrawer }) => openDrawer(panel => {
      panel.append(el("h2", {}, "Compare models"),
        el("p", { class: "muted" }, "Your next question goes to " + label(state.model) + " and these, side by side."),
        el("div", { class: "stack" }, ...pickers,
          el("div", {}, el("button", { class: "btn primary", type: "button", onclick: () => {
            state.compare = pickers.map(p => p.value).filter(Boolean);
            compareBtn.setAttribute("aria-pressed", "true"); compareBtn.classList.add("on");
            note.textContent = "Comparing with " + state.compare.map(label).join(" and ") + ".";
            closeDrawer(); input.focus();
          } }, "Compare"))));
    }));
  });

  // ----- messages -----
  function userBubble(text, image, docName) {
    thread.append(el("div", { class: "msg-user" }, docName ? el("span", { class: "doc-chip" }, icon("doc"), docName) : null,
      text, image ? el("img", { src: image, alt: "Attached picture" }) : null));
  }

  function modelBlock(model) {
    const body = el("div", {});
    const block = el("div", { class: "msg-model" }, el("span", { class: "who" }, label(model)), body);
    thread.append(block);
    return { block, body };
  }

  function actions(block, text, retry) {
    block.append(el("div", { class: "msg-actions" },
      el("button", { class: "icon-btn", type: "button", title: "Copy", onclick: () => navigator.clipboard.writeText(text).then(() => toast("Copied.")) }, icon("copy")),
      el("button", { class: "icon-btn", type: "button", title: "Read aloud", onclick: () => readAloud(text) }, icon("speaker")),
      retry ? el("button", { class: "icon-btn", type: "button", title: "Try again", onclick: retry }, icon("retry")) : null));
  }

  const hasChatModel = () => library().some(m => m.usable && m.kind === "text" && !/embed/i.test(m.name));
  function showGreeting() {
    const none = store.loaded && !hasChatModel();
    thread.replaceChildren(el("div", { class: "greeting" }, el("h1", {}, "What shall we work on?"),
      el("p", {}, "Your models answer here, on your own Macs."),
      ...(none ? [el("p", { class: "small", style: "margin-top:12px" }, "There is no chat model on your Macs yet. ",
        el("a", { href: "#/models" }, "Choose one in Models"), " (the suggestions fit your Macs), or follow ",
        el("a", { href: "#/setup" }, "Set up"), ".")] : [])));
  }

  function redraw() {
    thread.replaceChildren();
    if (!state.history.length) return showGreeting();
    for (const m of state.history) {
      if (m.role === "user") {
        const text = m.display || (typeof m.content === "string" ? m.content : (m.content.find(p => p.type === "text") || {}).text);
        const img = typeof m.content === "string" ? null : (m.content.find(p => p.type === "image_url") || {}).image_url;
        userBubble(text, img && img.url, m.doc);
      } else {
        const { block, body } = modelBlock(m.model || state.model);
        body.replaceChildren(
          m.steps && m.steps.length ? el("div", { class: "tool-steps" }, ...m.steps.map(st => el("div", { class: "tool-step" + (st.bad ? " bad" : "") }, el("span", {}, st.text)))) : "",
          markdown(m.content),
          m.sources && m.sources.length ? el("div", { class: "sources" }, el("span", { class: "small muted" }, "Sources"),
            ...m.sources.map((src, i) => src.url ? el("a", { class: "tag source", href: src.url, target: "_blank", rel: "noopener noreferrer" }, "[" + (i + 1) + "] " + (src.title || src.url).slice(0, 60))
              : el("span", { class: "tag source" }, "[" + (i + 1) + "] " + (src.title || "").slice(0, 60)))) : "");
        actions(block, m.content);
        if (m.meta) block.append(el("div", { class: "answer-meta" }, m.meta));
      }
    }
    threadBox.scrollTop = threadBox.scrollHeight;
  }

  // Your own models answer through Offivelle Cluster's tool route (thinking switch, web, documents, Python,
  // connectors). Cloud models and subscriptions keep their own path.
  async function streamTools(model, messages, body) {
    const started = performance.now();
    const place = whereRuns(model);
    const steps = el("div", { class: "tool-steps" });
    const textEl = el("div", { class: "answer-text" });
    const waiting = el("span", { class: "waiting" });
    body.replaceChildren(steps, waiting, textEl);
    const tick = () => {
      const s = (performance.now() - started) / 1000;
      waiting.textContent = s < 1.5 ? "Asking " + label(model) + "…" : "Starting " + label(model) + (place ? " on " + place : "") + ", " + duration(s);
    };
    tick();
    let ticker = setInterval(tick, 250);
    const use = Object.fromEntries(Object.entries(state.use).filter(([, v]) => v));
    const response = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model, messages, think: state.think, tools: use, mac: state.runOn[model] || null, collection: state.collection || null }) });
    if (!response.ok) {
      clearInterval(ticker);
      let message = "The service answered " + response.status;
      try { const d = await response.json(); message = d.error || message; } catch (e) { /* keep */ }
      throw new Error(message);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "", text = "", firstAt = null, thinkStart = null, thinkEnd = null, thoughts = "", done = null, lastNote = 0, chars = 0, lastDraw = 0;
    let thinkRow = null;
    const rows = new Map();
    const words = (name, args) => name === "web_search" ? "Searching the web for \u201c" + (args.query || "") + "\u201d"
      : name === "read_page" ? "Reading " + ((args.url || "").replace(/^https?:\/\//, "").split("/")[0] || "a page")
      : name === "search_documents" ? "Looking in your documents for \u201c" + (args.query || "") + "\u201d"
      : name === "crawl_site" ? "Reading the site " + ((args.url || "").replace(/^https?:\/\//, "").split("/")[0] || "")
      : name === "video_transcript" ? "Getting the video's transcript"
      : name === "read_code_project" ? "Reading the code of " + ((args.url || "").replace(/^https?:\/\/[^/]+\//, "") || "a project")
      : name === "remember" ? "Remembering \u201c" + (args.fact || "") + "\u201d"
      : name === "run_python" ? "Running Python" : "Using " + name.replace("__", ": ");
    const stepIcon = name => icon(["web_search", "read_page", "crawl_site", "video_transcript"].includes(name) ? "globe"
      : name === "search_documents" ? "doc" : name === "run_python" || name === "read_code_project" ? "code" : name === "remember" ? "bulb" : "plug");
    for (;;) {
      const { done: finished, value } = await reader.read();
      if (finished) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        let e;
        try { e = JSON.parse(line.slice(5)); } catch (err) { continue; }
        if (e.type !== "delta" && e.type !== "done") { clearInterval(ticker); waiting.remove(); }
        if (e.type === "thinking") {
          if (thinkStart === null) thinkStart = performance.now();
          thoughts += e.content; chars += e.content.length;
          if (!thinkRow) { thinkRow = el("div", { class: "tool-step running" }, icon("bulb"), el("span", {})); steps.append(thinkRow); }
          thinkRow.lastChild.textContent = "Thinking, " + duration((performance.now() - thinkStart) / 1000);
        } else if (e.type === "tool") {
          if (thinkRow && thinkStart !== null && thinkEnd === null) thinkEnd = performance.now();
          const row = el("div", { class: "tool-step running" }, stepIcon(e.name), el("span", {}, words(e.name, e.args) + "…"));
          rows.set(e.id, row); steps.append(row);
          threadBox.scrollTop = threadBox.scrollHeight;
        } else if (e.type === "tool_result") {
          const row = rows.get(e.id);
          if (row) {
            row.className = "tool-step" + (e.error ? " bad" : "");
            row.lastChild.textContent = e.summary + (e.seconds >= 1 ? ", " + duration(e.seconds) : "");
            if (e.detail && e.detail.code) row.after(el("details", { class: "tool-detail" }, el("summary", {}, "Code and output"),
              el("pre", {}, e.detail.code), el("pre", { class: e.detail.errors ? "bad" : "" }, (e.detail.output || "") + (e.detail.errors ? "\n" + e.detail.errors : ""))));
          }
        } else if (e.type === "notice") {
          steps.append(el("div", { class: "tool-step bad" }, icon("plug"), el("span", {}, e.message)));
        } else if (e.type === "delta") {
          if (firstAt === null) { clearInterval(ticker); waiting.remove(); firstAt = performance.now(); if (thinkStart !== null && thinkEnd === null) thinkEnd = firstAt; }
          text += e.content; chars += e.content.length;
          if (performance.now() - lastDraw > 100) { lastDraw = performance.now(); textEl.replaceChildren(markdown(text.trimStart())); }
          textEl.classList.add("cursor");
          threadBox.scrollTop = threadBox.scrollHeight;
          const now = performance.now(), secs = (now - (thinkStart ?? firstAt)) / 1000;
          if (secs > 0.5 && now - lastNote > 500) { lastNote = now; note.textContent = "Writing at about " + Math.round(chars / CHARS_PER_TOKEN / secs) + " tokens a second"; }
        } else if (e.type === "done") {
          done = e;
        } else if (e.type === "error") {
          clearInterval(ticker);
          throw new Error(e.message);
        }
      }
    }
    clearInterval(ticker);
    waiting.remove();
    textEl.classList.remove("cursor");
    if (text) textEl.replaceChildren(markdown(text.trim()));
    if (thinkRow) {
      thinkRow.className = "tool-step";
      thinkRow.lastChild.textContent = "Thought for " + duration(((thinkEnd || performance.now()) - thinkStart) / 1000);
      if (thoughts.trim()) thinkRow.after(el("details", { class: "tool-detail" }, el("summary", {}, "Show thinking"), el("p", { class: "thoughts" }, thoughts.trim())));
    }
    if (!text) textEl.replaceChildren(el("span", { class: "thinking" }, thoughts ? "The model used all its room thinking. Ask again, or switch Think off." : "No answer came back."));
    const sources = (done && done.sources) || [];
    if (sources.length) body.append(el("div", { class: "sources" }, el("span", { class: "small muted" }, "Sources"),
      ...sources.map((src, i) => src.url ? el("a", { class: "tag source", href: src.url, target: "_blank", rel: "noopener noreferrer", title: src.url }, "[" + (i + 1) + "] " + (src.title || src.url).slice(0, 60))
        : el("span", { class: "tag source" }, "[" + (i + 1) + "] " + (src.title || "").slice(0, 60)))));
    const end = performance.now();
    const usage = (done && done.usage) || {};
    const tokens = usage.completion_tokens || Math.round(chars / CHARS_PER_TOKEN);
    const seconds = (end - (thinkStart ?? firstAt ?? end)) / 1000;
    return { text: text.trim(), tokens, exact: Boolean(usage.completion_tokens), thinkingTokens: usage.reasoning_tokens || 0,
             speed: done && done.tokens_per_second ? Math.round(done.tokens_per_second) : seconds > 0.2 ? Math.round(tokens / seconds) : null,
             wait: firstAt ? (firstAt - started) / 1000 : null, total: (end - started) / 1000, place,
             thought: thinkStart ? (thinkEnd || end) - thinkStart : null, tools: rows.size,
             steps: [...steps.querySelectorAll(".tool-step")].map(r => ({ text: r.textContent, bad: r.classList.contains("bad") })),
             sources };
  }

  async function stream(model, messages, body, onFirst) {
    if (!SUBSCRIPTIONS[model] && !model.startsWith("claude/") && !model.startsWith("openai/")) return streamTools(model, messages, body);
    if (SUBSCRIPTIONS[model]) {
      const last = messages[messages.length - 1];
      const prompt = typeof last.content === "string" ? last.content : last.content[0].text;
      body.replaceChildren(el("span", { class: "thinking" }, "Asking " + SUBSCRIPTIONS[model] + "…"));
      const r = await post("/api/subscription-chat", { tool: model.split("/")[1], prompt });
      body.textContent = r.answer;
      return { text: r.answer };
    }
    const started = performance.now();
    const place = whereRuns(model);
    const waiting = el("span", { class: "waiting" });
    body.replaceChildren(waiting);
    const tick = () => {
      const s = (performance.now() - started) / 1000;
      waiting.textContent = (s < 1.5 ? "Asking " : "Starting " + label(model) + (place ? " on " + place : "") + ", ") +
        (s < 1.5 ? label(model) + "…" : duration(s));
    };
    tick();
    const ticker = setInterval(tick, 250);
    let response;
    try {
      const chosenMac = state.runOn[model];
      response = await fetch("/v1/chat/completions", { method: "POST",
        headers: { "Content-Type": "application/json", ...(chosenMac ? { "X-Orchard-Mac": chosenMac } : {}) },
        // Engines send several tokens per piece, so ask for their exact count at the end.
        body: JSON.stringify({ model, messages, stream: true,
          ...(model.startsWith("claude/") || SUBSCRIPTIONS[model] ? {} : { stream_options: { include_usage: true } }) }) });
    } finally { if (!response || !response.ok) clearInterval(ticker); }
    if (!response.ok) {
      let message = "The service answered " + response.status;
      try { const d = await response.json(); message = (d.error && (d.error.message || d.error)) || message; } catch (e) { /* keep */ }
      throw new Error(message);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "", text = "", thinking = 0, firstAt = null, thinkStart = null, chars = 0, usage = null, lastNote = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (!payload || payload === "[DONE]") continue;
        let event;
        try { event = JSON.parse(payload); } catch (e) { continue; }
        if (event.usage) usage = event.usage;
        const delta = event.choices && event.choices[0] && event.choices[0].delta;
        if (!delta) continue;
        chars += (delta.content || "").length + (delta.reasoning_content || delta.reasoning || "").length;
        if ((delta.reasoning_content || delta.reasoning) && !text) {
          clearInterval(ticker);
          thinking += 1;
          if (thinkStart === null) thinkStart = performance.now();
          body.replaceChildren(el("span", { class: "thinking" }, "Thinking, " + duration((performance.now() - thinkStart) / 1000)));
        }
        if (delta.content) {
          if (firstAt === null) { clearInterval(ticker); firstAt = performance.now(); if (onFirst) onFirst(); }
          text += delta.content;
          body.replaceChildren(markdown(text.trimStart()));  // models often open with blank lines after thinking
          body.classList.add("cursor");
          threadBox.scrollTop = threadBox.scrollHeight;
          const now = performance.now(), secs = (now - (thinkStart ?? firstAt)) / 1000;
          if (secs > 0.5 && now - lastNote > 500) {
            lastNote = now;
            note.textContent = "Writing at about " + Math.round(chars / CHARS_PER_TOKEN / secs) + " tokens a second";
          }
        }
      }
    }
    clearInterval(ticker);
    body.classList.remove("cursor");
    if (!text) body.replaceChildren(el("span", { class: "thinking" },
      thinking ? "The model used all its room thinking. Ask again, or ask for a shorter answer." : "No answer came back."));
    const end = performance.now();
    const seconds = (end - (thinkStart ?? firstAt ?? end)) / 1000;
    const exact = usage && usage.completion_tokens;
    const tokens = exact || Math.round(chars / CHARS_PER_TOKEN);
    const speed = usage && usage.generation_tokens_per_second ? Math.round(usage.generation_tokens_per_second)
      : seconds > 0.2 ? Math.round(tokens / seconds) : null;
    text = text.trim();
    return { text, speed, tokens, exact: Boolean(exact),
             thinkingTokens: (usage && usage.completion_tokens_details && usage.completion_tokens_details.reasoning_tokens) || 0,
             wait: firstAt ? (firstAt - started) / 1000 : null,
             total: (end - started) / 1000, place, thought: thinkStart ? (firstAt || end) - thinkStart : null };
  }

  async function ask(text) {
    if (!state.model || state.busy) return;
    const doc = state.doc;
    let said = text;
    if (doc && !doc.truncated) said = text + "\n\n<file name=\"" + doc.name + "\">\n" + doc.text + "\n</file>";
    if (doc && doc.truncated) {
      // Too long to paste whole: index it, and let the model search it for this and later messages.
      const collection = ("Chat: " + doc.name).slice(0, 80);
      note.textContent = "Indexing " + doc.name + " so the model can search it…";
      try { await post("/api/documents", { collection, filename: doc.name, data: doc.data }); state.collection = collection; }
      catch (err) { toast("Could not index " + doc.name + ": " + err.message, true); return; }
      note.textContent = "";
    }
    const content = state.attached ? [{ type: "text", text: said }, { type: "image_url", image_url: { url: state.attached } }] : said;
    if (!state.history.length) thread.replaceChildren();
    state.history.push({ role: "user", content, display: text, doc: doc ? doc.name : null });
    userBubble(text, state.attached, doc ? doc.name : null);
    clearAttachment();
    const messages = state.history.map(m => ({ role: m.role, content: m.content }));
    const targets = [state.model, ...state.compare];
    state.busy = true; drawPicker();
    let grid = null;
    if (targets.length > 1) { grid = el("div", { class: "compare-grid" }); thread.append(grid); }
    const results = await Promise.all(targets.map(async model => {
      const { block, body } = modelBlock(model);
      if (grid) { block.classList.add("compare-col"); grid.append(block); }
      try {
        const r = await stream(model, messages, body);
        actions(block, r.text, grid ? null : () => retryLast());
        const meta = r.wait == null ? null : (r.place ? "On " + r.place + ". " : "") + (r.tools ? count(r.tools, "tool") + " used. " : "") + "First word after " + duration(r.wait) +
          (r.thought ? " (thought for " + duration(r.thought / 1000) + ")" : "") +
          ". " + (r.exact ? "" : "About ") + count(r.tokens, "token") +
          (r.thinkingTokens ? ", " + r.thinkingTokens + " of them thinking," : "") +
          (r.speed ? " at " + r.speed + " a second" : "") + ". " + duration(r.total) + " in all.";
        if (meta) block.append(el("div", { class: "answer-meta" }, meta));
        if (!grid) note.textContent = "";
        return { model, text: r.text, steps: r.steps || [], sources: r.sources || [], meta };
      } catch (err) {
        // Keep the steps it took; add the problem under them.
        const steps = body.querySelector(".tool-steps");
        if (steps && steps.childElementCount) body.append(el("p", { class: "msg-model problem" }, err.message));
        else { block.classList.add("problem"); body.textContent = err.message; }
        return { model, text: null };
      }
    }));
    const main = results[0];
    if (main.text) {
      state.history.push({ role: "assistant", content: main.text, model: main.model, steps: main.steps, sources: main.sources, meta: main.meta });
      // A chat that was saved once keeps itself saved.
      if (state.chatId) post("/api/history", { id: state.chatId, messages: state.history })
        .then(() => renderRecent()).catch(() => { /* locked meanwhile: the Save button asks */ });
    } else state.history.pop();
    state.busy = false; drawPicker();
    input.focus();
  }

  function retryLast() {
    const lastUser = [...state.history].reverse().find(m => m.role === "user");
    if (!lastUser) return;
    while (state.history.length && state.history[state.history.length - 1] !== lastUser) state.history.pop();
    state.history.pop();
    redraw();
    const text = lastUser.display || (typeof lastUser.content === "string" ? lastUser.content : lastUser.content[0].text);
    ask(text);
  }

  // ----- composer -----
  function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 240) + "px"; }
  input.addEventListener("input", grow);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); form.requestSubmit(); }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = ""; grow();
    ask(text);
  });

  function clearAttachment() { state.attached = null; state.doc = null; attachedBox.hidden = true; attachedBox.replaceChildren(); file.value = ""; }
  async function attach(f) {
    if (!f) return;
    clearAttachment();
    if (f.type.startsWith("image/")) {
      state.attached = await readFile(f, true);
      attachedBox.hidden = false;
      attachedBox.replaceChildren(el("img", { src: state.attached, alt: "" }), f.name + " (for models that can see, such as Qwen3-VL)",
        el("button", { class: "icon-btn", type: "button", title: "Remove picture", onclick: clearAttachment }, icon("close")));
    } else {
      attachedBox.hidden = false;
      attachedBox.replaceChildren(icon("doc"), "Reading " + f.name + "…");
      try {
        const data = toBase64(new Uint8Array(await readFile(f, false)));
        const r = await post("/api/documents/read", { filename: f.name, data });
        state.doc = { name: r.filename, text: r.text, truncated: r.truncated, data };
        attachedBox.replaceChildren(icon("doc"), el("span", {}, r.filename + ", " + r.chars.toLocaleString() + " characters" +
          (r.truncated ? ". Long, so Offivelle Cluster indexes it and the model searches it." : ". The model reads all of it.")),
          el("button", { class: "icon-btn", type: "button", title: "Remove the file", onclick: clearAttachment }, icon("close")));
      } catch (err) { clearAttachment(); toast(err.message, true); }
    }
    input.focus();
  }
  file.addEventListener("change", () => attach(file.files[0]));
  form.addEventListener("dragover", e => { e.preventDefault(); form.classList.add("over"); });
  form.addEventListener("dragleave", () => form.classList.remove("over"));
  form.addEventListener("drop", e => { e.preventDefault(); form.classList.remove("over"); attach(e.dataTransfer.files[0]); });

  // ----- voice -----
  let recorder = null, chunks = [];
  mic.addEventListener("click", async () => {
    if (recorder) { recorder.stop(); return; }
    try {
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      recorder = new MediaRecorder(media); chunks = [];
      recorder.ondataavailable = e => chunks.push(e.data);
      recorder.onstop = async () => {
        media.getTracks().forEach(t => t.stop());
        recorder = null; mic.classList.remove("on"); mic.replaceChildren(icon("mic"));
        note.textContent = "Turning your words into text…";
        try {
          const audio = await new AudioContext().decodeAudioData(await new Blob(chunks).arrayBuffer());
          const r = await post("/api/voice/transcribe", { audio: toBase64(wav(audio)) });
          input.value = (input.value ? input.value + " " : "") + r.text.trim(); grow(); input.focus();
          note.textContent = "";
        } catch (err) { note.textContent = ""; toast("Could not understand the recording: " + err.message, true); }
      };
      recorder.start(); mic.classList.add("on"); mic.replaceChildren(icon("stop"));
      note.textContent = "Listening… press the button again when you are done.";
    } catch (err) { toast("The microphone is not available: " + err.message, true); }
  });

  // ----- save -----
  saveBtn.addEventListener("click", async () => {
    if (!state.history.length) { toast("There is nothing to save yet."); return; }
    const s = await get("/api/history");
    if (!s.unlocked) { unlockHistory(() => saveBtn.click()); return; }
    const first = state.history.find(m => m.role === "user");
    const title = (first.display || (typeof first.content === "string" ? first.content : first.content[0].text)).slice(0, 60);
    try { state.chatId = (await post("/api/history", { id: state.chatId, title, messages: state.history })).id;
          toast("Saved, encrypted with your password."); renderRecent(); }
    catch (err) { toast(err.message, true); }
  });

  // ----- new chat, saved chat -----
  const fresh = () => { state.history = []; state.chatId = null; state.collection = null; state.compare = []; compareBtn.classList.remove("on"); note.textContent = ""; showGreeting(); input.focus(); };
  document.addEventListener("orchard:new-chat", fresh);

  if (chatId) {
    try { const chat = await get("/api/history/" + encodeURIComponent(chatId));
          state.history = chat.messages; state.chatId = chat.id; }
    catch (err) { toast(err.message, true); }
  }
  redraw();
  drawPicker();
  const unsubscribe = store.subscribe(() => { drawPicker(); if (!state.history.length) showGreeting(); });
  input.focus();

  return () => {
    unsubscribe();
    stopLive();
    document.removeEventListener("orchard:escape", closePicker);
    document.removeEventListener("click", outside);
    document.removeEventListener("click", outsideRun);
    document.removeEventListener("click", outsideTools);
    document.removeEventListener("orchard:new-chat", fresh);
    if (recorder) recorder.stop();
  };
}

export async function readAloud(text) {
  try {
    const response = await fetch("/api/voice/speak", { method: "POST", headers: { "Content-Type": "application/json" },
                                                         body: JSON.stringify({ text }) });
    if (!response.ok) throw new Error((await response.json()).error);
    new Audio(URL.createObjectURL(await response.blob())).play();
  } catch (err) { toast("Could not read it aloud: " + err.message, true); }
}

// A 16 kHz mono WAV file from a recording, the format the speech model expects.
function wav(buffer) {
  const rate = 16000, data = buffer.getChannelData(0);
  const ratio = buffer.sampleRate / rate, length = Math.floor(data.length / ratio);
  const out = new DataView(new ArrayBuffer(44 + length * 2));
  const text = (o, s) => [...s].forEach((c, i) => out.setUint8(o + i, c.charCodeAt(0)));
  text(0, "RIFF"); out.setUint32(4, 36 + length * 2, true); text(8, "WAVEfmt ");
  out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
  out.setUint32(24, rate, true); out.setUint32(28, rate * 2, true); out.setUint16(32, 2, true);
  out.setUint16(34, 16, true); text(36, "data"); out.setUint32(40, length * 2, true);
  for (let i = 0; i < length; i++) {
    const v = Math.max(-1, Math.min(1, data[Math.floor(i * ratio)]));
    out.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
  }
  return new Uint8Array(out.buffer);
}
