// Documents: a conversation with a collection of your files. Answers search the files first and show
// the passages they used. Files are read and indexed on this Mac.
import { el, icon, get, post, toast, store, library, readFile, toBase64, splitName, duration, markdown,
         openDrawer } from "/app.js";

const KEEP = "orchard.documents";
const saved = (() => { try { return JSON.parse(localStorage.getItem(KEEP)) || {}; } catch (e) { return {}; } })();
const prefs = Object.assign({ collection: null, model: null, think: false }, saved);
const keep = () => { try { localStorage.setItem(KEEP, JSON.stringify(prefs)); } catch (e) { /* private window */ } };
const talks = new Map();  // collection -> [{role, content, sources?}]
const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.xls,.epub,.odt,.txt,.md,.markdown,.csv,.json,.html,.htm,.py,.js,.ts,.swift,.rtf,.xml,.yaml,.yml,.log";

export async function render(root) {
  let collections = [], files = [], busy = false;

  const pickBtn = el("button", { class: "picker-btn", type: "button", "aria-haspopup": "listbox", "aria-expanded": "false" });
  const pickPop = el("div", { class: "popover picker-pop", role: "listbox", hidden: true });
  const pickBox = el("div", { class: "picker" }, pickBtn, pickPop);
  const modelSel = el("select", { class: "field compact", "aria-label": "Answer with" });
  const filesBtn = el("button", { class: "btn quiet small", type: "button", onclick: showFiles }, icon("doc"), el("span", {}, "Files"));
  const feed = el("div", { class: "thread-inner" });
  const feedBox = el("div", { class: "thread" }, feed);
  const input = el("textarea", { rows: "1", placeholder: "Ask about these documents", "aria-label": "Question" });
  const file = el("input", { type: "file", multiple: true, hidden: true, accept: ACCEPT });
  const think = el("button", { class: "tool-chip", type: "button", "aria-pressed": String(prefs.think), title: "Think before answering: slower, better for hard questions",
    onclick: () => { prefs.think = !prefs.think; keep(); think.setAttribute("aria-pressed", String(prefs.think)); } }, icon("bulb"), el("span", {}, "Think"));
  const send = el("button", { class: "send", type: "submit", "aria-label": "Ask" }, icon("send"));
  const form = el("form", { class: "composer" }, input,
    el("div", { class: "tools" }, el("button", { class: "icon-btn", type: "button", title: "Add files to this collection", onclick: () => file.click() }, icon("clip")),
      el("span", { class: "tool-row" }, think), el("span", { class: "spacer" }), send), file);
  const note = el("p", { class: "foot-note" });
  root.append(el("div", { class: "chat" },
    el("header", { class: "chat-top" }, pickBox, filesBtn, el("span", { class: "spacer" }), el("span", { class: "small muted" }, "Answer with"), modelSel),
    feedBox, el("div", { class: "composer-wrap" }, form, note)));

  // ----- collections -----
  function setPick(open) { pickPop.hidden = !open; pickBtn.setAttribute("aria-expanded", String(open)); if (open) drawPick(); }
  pickBtn.addEventListener("click", () => setPick(pickPop.hidden));
  function drawPick() {
    const name = el("input", { class: "field", placeholder: "New collection, e.g. Contracts", "aria-label": "New collection name" });
    pickPop.replaceChildren(el("div", {}, el("h3", {}, "Your collections"),
      ...collections.map(c => el("button", { type: "button", role: "option", "aria-selected": String(c.name === prefs.collection),
        onclick: () => choose(c.name) },
        el("span", { class: "opt-main" }, el("span", { class: "name" }, c.name),
          el("span", { class: "opt-sub" }, el("span", { class: "meta" }, plural(c.files, "file") + ", " + plural(c.passages, "passage")))))),
      el("form", { class: "row", style: "padding:8px 10px", onsubmit: e => { e.preventDefault(); if (name.value.trim()) choose(name.value.trim().slice(0, 80)); } },
        el("div", { class: "grow" }, name), el("button", { class: "btn small", type: "submit" }, "Create"))));
  }
  function choose(name) {
    prefs.collection = name; keep(); setPick(false);
    refreshFiles().then(drawAll);
    input.focus();
  }

  async function refreshCollections() {
    try { collections = (await get("/api/documents")).collections; } catch (err) { toast(err.message, true); }
    if (!prefs.collection && collections.length) prefs.collection = collections[0].name;
  }
  let embedder = null;
  async function refreshFiles() {
    files = [];
    if (!prefs.collection) return;
    try { const r = await get("/api/documents/files?collection=" + encodeURIComponent(prefs.collection)); files = r.files; embedder = r.embed_model || r.default_embedder; }
    catch (err) { toast(err.message, true); }
  }

  // ----- chat models for answers (largest first) -----
  function fillModels() {
    const names = library().filter(m => m.usable && m.kind === "text" && !/embed/i.test(m.name)).sort((a, b) => (b.size || 0) - (a.size || 0)).map(m => m.name);
    if (modelSel.dataset.key === names.join("|")) return;
    modelSel.dataset.key = names.join("|");
    modelSel.replaceChildren(...names.map(n => el("option", { value: n }, splitName(n)[1] || n)));
    if (prefs.model && names.includes(prefs.model)) modelSel.value = prefs.model;
    else if (names.length) { prefs.model = names[0]; keep(); }
  }
  modelSel.addEventListener("change", () => { prefs.model = modelSel.value; keep(); });

  // ----- adding files -----
  async function addFiles(list) {
    if (!prefs.collection) { toast("Create a collection first: press the name at the top, then Create.", true); return; }
    for (const f of list) {
      const row = el("div", { class: "tool-step running" }, icon("doc"), el("span", {}, "Reading and indexing " + f.name + "…"));
      feed.append(row); feedBox.scrollTop = feedBox.scrollHeight;
      const started = performance.now();
      try {
        const r = await post("/api/documents", { collection: prefs.collection, filename: f.name, data: toBase64(new Uint8Array(await readFile(f, false))) });
        row.className = "tool-step";
        row.lastChild.textContent = f.name + ": " + plural(r.passages, "passage") + " indexed in " + duration((performance.now() - started) / 1000) + ".";
      } catch (err) { row.className = "tool-step bad"; row.lastChild.textContent = f.name + ": " + err.message; }
    }
    await refreshCollections(); await refreshFiles(); drawTop();
    if (!(talks.get(prefs.collection) || []).length) drawFeed();
  }
  file.addEventListener("change", () => { addFiles([...file.files]); file.value = ""; });
  form.addEventListener("dragover", e => { e.preventDefault(); form.classList.add("over"); });
  form.addEventListener("dragleave", () => form.classList.remove("over"));
  form.addEventListener("drop", e => { e.preventDefault(); form.classList.remove("over"); addFiles([...e.dataTransfer.files]); });
  feedBox.addEventListener("dragover", e => e.preventDefault());
  feedBox.addEventListener("drop", e => { e.preventDefault(); addFiles([...e.dataTransfer.files]); });

  function showFiles() {
    openDrawer(panel => {
      const list = el("div", { class: "list" });
      const draw = () => list.replaceChildren(...(files.length ? files.map(f => el("div", { class: "item" },
        el("div", { class: "grow" }, el("div", {}, f.source), el("div", { class: "small muted" }, plural(f.passages, "passage") +
          (f.added ? ", added " + new Date(f.added * 1000).toLocaleDateString() : ""))),
        el("button", { class: "btn small danger", type: "button", onclick: async () => {
          if (!confirm("Remove " + f.source + " from " + prefs.collection + "? The file itself stays where it is.")) return;
          try { await post("/api/documents/remove-file", { collection: prefs.collection, source: f.source }); await refreshFiles(); await refreshCollections(); draw(); drawTop(); }
          catch (err) { toast(err.message, true); }
        } }, "Remove"))) : [el("p", { class: "muted" }, "No files yet.")]));
      draw();
      panel.append(el("h2", {}, prefs.collection || "No collection"),
        el("p", { class: "muted small" }, embedder ? "Indexed with " + (splitName(embedder)[1] || embedder) + ", on this Mac." : "Needs an embedding model, for example mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ."),
        el("div", { class: "row", style: "margin:12px 0" }, el("button", { class: "btn primary", type: "button", onclick: () => file.click() }, "Add files"),
          prefs.collection ? el("button", { class: "btn quiet danger", type: "button", onclick: async () => {
            if (!confirm("Remove the whole collection " + prefs.collection + "? The files themselves stay where they are.")) return;
            await post("/api/documents/remove", { collection: prefs.collection }); talks.delete(prefs.collection); prefs.collection = null; keep();
            await refreshCollections(); await refreshFiles(); drawAll(); import("/app.js").then(m => m.closeDrawer());
          } }, "Remove collection") : null),
        list);
    });
  }

  // ----- the conversation -----
  function sourcesRow(sources) {
    if (!sources || !sources.length) return null;
    return el("div", { class: "sources" }, el("span", { class: "small muted" }, "Sources"),
      ...sources.map((s, i) => el("button", { class: "tag source", type: "button", title: (s.text || "").slice(0, 200),
        onclick: () => openDrawer(panel => panel.append(el("p", { class: "muted small", style: "margin:0" }, "Source [" + (i + 1) + "]"),
          el("h2", {}, s.file || s.title), s.collection ? el("p", { class: "muted small" }, "In " + s.collection) : null,
          el("div", { class: "passage" }, s.text || ""))) }, "[" + (i + 1) + "] " + (s.file || s.title || "").slice(0, 48))));
  }

  function drawFeed() {
    const talk = talks.get(prefs.collection) || [];
    // Documents are found by meaning, which needs a small embedding model; offer it in one click.
    const EMBEDDER = "mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ";
    const hasEmbedder = () => library().some(m => m.usable && /embed/i.test(m.name));
    const embedderHint = () => {
      const btn = el("button", { class: "btn small", type: "button", onclick: async () => {
        btn.disabled = true;
        try { await post("/api/install", { link: EMBEDDER }); toast("Downloading the embedding model (about 0.4 GB)."); }
        catch (err) { toast("Could not install: " + err.message, true); btn.disabled = false; }
      } }, "Install it (about 0.4 GB)");
      return el("p", { class: "small", style: "margin-top:10px" }, "You also need a small embedding model, which finds the parts of your files that match a question. ", btn);
    };
    const rows = [];
    if (!collections.length && !prefs.collection) {
      rows.push(el("div", { class: "greeting" }, el("h1", {}, "Ask your documents"),
        el("p", {}, "Make a collection (press the name at the top), then drop PDFs, notes or code on the box below."),
        embedder || hasEmbedder() ? null : embedderHint()));
    } else if (!talk.length) {
      rows.push(el("div", { class: "greeting" }, el("h1", {}, prefs.collection ? "Ask about " + prefs.collection : "Choose a collection"),
        el("p", {}, files.length ? plural(files.length, "file") + ": " + files.slice(0, 4).map(f => f.source).join(", ") + (files.length > 4 ? " and " + (files.length - 4) + " more" : "") + "."
          : "No files yet. Drop PDFs, notes or code on the box below, or press the paperclip.")));
    }
    for (const m of talk) {
      if (m.role === "user") rows.push(el("div", { class: "msg-user" }, m.content));
      else rows.push(el("div", { class: "msg-model" }, el("span", { class: "who" }, splitName(m.model || "")[1] || ""),
        m.steps && m.steps.length ? el("div", { class: "tool-steps" }, ...m.steps.map(t => el("div", { class: "tool-step" }, icon("doc"), el("span", {}, t)))) : null,
        markdown(m.content), sourcesRow(m.sources),
        m.meta ? el("div", { class: "answer-meta" }, m.meta) : null));
    }
    feed.replaceChildren(...rows);
    feedBox.scrollTop = feedBox.scrollHeight;
  }

  form.addEventListener("submit", ask);
  input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 200) + "px"; });

  async function ask(event) {
    event.preventDefault();
    const question = input.value.trim();
    if (!question || busy) return;
    if (!prefs.collection || !files.length) { toast("Add some files to a collection first.", true); return; }
    if (!prefs.model) { toast("Install a chat model first, under Models.", true); return; }
    const talk = talks.get(prefs.collection) || [];
    talks.set(prefs.collection, talk);
    talk.push({ role: "user", content: question });
    input.value = ""; input.style.height = "auto";
    drawFeed();
    busy = true; send.disabled = true;
    const steps = el("div", { class: "tool-steps" });
    const text = el("div", { class: "answer-text" });
    const block = el("div", { class: "msg-model" }, el("span", { class: "who" }, splitName(prefs.model)[1]), steps, text);
    feed.append(block);
    const started = performance.now();
    let answer = "", done = null, firstAt = null, lastDraw = 0;
    const rows = new Map();
    try {
      const response = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: prefs.model, think: prefs.think, collection: prefs.collection,
                               messages: talk.map(m => ({ role: m.role, content: m.content })) }) });
      if (!response.ok) { let m = "the service answered " + response.status; try { m = (await response.json()).error || m; } catch (e) { /* keep */ } throw new Error(m); }
      const reader = response.body.getReader(), decoder = new TextDecoder();
      let buffer = "";
      steps.append(el("div", { class: "tool-step running" }, icon("doc"), el("span", {}, "Starting " + (splitName(prefs.model)[1] || prefs.model) + "…")));
      for (;;) {
        const { done: end, value } = await reader.read();
        if (end) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          if (!line.startsWith("data:")) continue;
          let e; try { e = JSON.parse(line.slice(5)); } catch (err) { continue; }
          if (steps.firstChild && steps.firstChild.textContent.startsWith("Starting")) steps.firstChild.remove();
          if (e.type === "tool") {
            const row = el("div", { class: "tool-step running" }, icon("doc"), el("span", {}, "Looking in " + prefs.collection + " for “" + (e.args.query || "") + "”…"));
            rows.set(e.id, row); steps.append(row);
          } else if (e.type === "tool_result") {
            const row = rows.get(e.id);
            if (row) { row.className = "tool-step" + (e.error ? " bad" : ""); row.lastChild.textContent = e.summary; }
          } else if (e.type === "thinking") {
            if (!rows.has("think")) { const row = el("div", { class: "tool-step running" }, icon("bulb"), el("span", {}, "Thinking…")); rows.set("think", row); steps.append(row); }
          } else if (e.type === "delta") {
            if (firstAt === null) { firstAt = performance.now(); const t = rows.get("think"); if (t) { t.className = "tool-step"; t.lastChild.textContent = "Thought it through"; } }
            answer += e.content;
            if (performance.now() - lastDraw > 100) { lastDraw = performance.now(); text.replaceChildren(markdown(answer)); }
            feedBox.scrollTop = feedBox.scrollHeight;
          } else if (e.type === "done") done = e;
          else if (e.type === "error") throw new Error(e.message);
        }
      }
      text.replaceChildren(markdown(answer.trim()));
      const sources = (done && done.sources || []).filter(s => !s.url);
      const usage = (done && done.usage) || {};
      const meta = "First word after " + duration(((firstAt || performance.now()) - started) / 1000) +
        (usage.completion_tokens ? ", " + plural(usage.completion_tokens, "token") : "") +
        (done && done.tokens_per_second ? " at " + Math.round(done.tokens_per_second) + " a second" : "") + ", " + duration((performance.now() - started) / 1000) + " in all.";
      const stepsDone = [...steps.querySelectorAll(".tool-step")].map(r => r.textContent).filter(t => !t.startsWith("Starting"));
      talk.push({ role: "assistant", content: answer.trim() || "(no answer)", sources, model: prefs.model, meta, steps: stepsDone });
      drawFeed();
    } catch (err) {
      talk.pop();
      block.append(el("p", { class: "msg-model problem" }, err.message));
    }
    busy = false; send.disabled = false; input.focus();
  }

  function drawTop() {
    pickBtn.replaceChildren(el("span", { class: "name-text" }, prefs.collection || "Choose a collection"), icon("down"));
    filesBtn.lastChild.textContent = files.length ? plural(files.length, "file") : "Files";
    note.textContent = prefs.collection ? "Answers search " + prefs.collection + " first and show the passages they used." : "";
  }
  function drawAll() { drawTop(); fillModels(); drawFeed(); }

  const outside = e => { if (!pickPop.hidden && !e.composedPath().includes(pickBox)) setPick(false); };
  document.addEventListener("click", outside);
  await refreshCollections();
  await refreshFiles();
  drawAll();
  input.focus();
  const stop = store.subscribe(fillModels);
  return () => { stop(); document.removeEventListener("click", outside); };
}
