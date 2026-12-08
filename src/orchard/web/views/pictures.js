// Pictures: a studio laid out like the chat. Results above, the description box below, and small
// buttons for shape, size, quality, count, seed and more. Each model offers only what it supports.
import { el, icon, get, post, toast, store, macs, readFile, refresh, splitName, duration, size, openDrawer, closeDrawer } from "/app.js";

const SAVED = "orchard.pictures";
const prefs = Object.assign({ model: null, node: null, ratio: "1:1", tier: "Standard", quality: "balanced", steps: null, count: 1,
                              seed: "", negative: "", guidance: null, mode: "edit", strength: 0.6 },
                            (() => { try { return JSON.parse(localStorage.getItem(SAVED)) || {}; } catch (e) { return {}; } })());
const save = () => { try { localStorage.setItem(SAVED, JSON.stringify(prefs)); } catch (e) { /* private window */ } };
const pending = new Map();  // job id -> what was asked, until its pictures are in the gallery

export async function render(root) {
  let models = [], gallery = [], source = null, loaded = false;

  // ----- layout: the same frame as Chat -----
  const pickBtn = el("button", { class: "picker-btn", type: "button", "aria-haspopup": "listbox", "aria-expanded": "false" });
  const pickPop = el("div", { class: "popover picker-pop", role: "listbox", hidden: true });
  const pickBox = el("div", { class: "picker" }, pickBtn, pickPop);
  const about = el("div", { class: "model-state" });
  const feed = el("div", { class: "thread-inner studio-feed" });
  const feedBox = el("div", { class: "thread" }, feed);
  const prompt = el("textarea", { rows: "1", placeholder: "Describe a picture", "aria-label": "Describe a picture" });
  const file = el("input", { type: "file", accept: "image/*", hidden: true });
  const attached = el("div", { class: "attached-photo", hidden: true });
  const tools = el("div", { class: "tools studio-tools" });
  const create = el("button", { class: "send", type: "submit", "aria-label": "Create" }, icon("send"));
  const form = el("form", { class: "composer" }, attached, prompt, tools, file);
  const note = el("p", { class: "foot-note" });
  root.append(el("div", { class: "chat studio" },
    el("header", { class: "chat-top" }, pickBox, about, el("span", { class: "spacer" })),
    feedBox, el("div", { class: "composer-wrap" }, form, note)));

  // Picture models from every Mac; each picture is made whole on the Mac you choose (never split).
  const sameMac = x => (x.node || null) === (prefs.node || null);
  const here = () => models.filter(sameMac);
  const model = () => models.find(m => m.name === prefs.model && sameMac(m)) || null;
  const manyMacs = () => new Set(models.map(m => m.node || "")).size > 1;
  async function loadModels() {
    const lists = [get("/api/images/models").then(r => r.models.map(m => ({ ...m, node: null, mac: "this Mac" })))];
    for (const mac of macs().filter(m => m.reachable && !m.self && m.url)) {
      lists.push(get("/api/images/models?node=" + encodeURIComponent(mac.url))
        .then(r => r.models.map(m => ({ ...m, node: mac.url, mac: mac.name }))).catch(() => []));
    }
    const all = await Promise.all(lists.map(l => l.catch(err => { toast(err.message, true); return []; })));
    models = all.flat();
    if (!model()) { const first = models[0]; prefs.model = first ? first.name : null; prefs.node = first ? first.node : null; }
  }
  const sizesFor = m => (m ? m.sizes : []);
  function current() {
    const m = model();
    const shape = sizesFor(m).find(s => s.ratio === prefs.ratio) || sizesFor(m)[0];
    const tier = shape && (shape.tiers.find(t => t.name === prefs.tier) ||
      shape.tiers.find(t => t.name === "Standard") || shape.tiers[0]);
    return { m, shape, tier };
  }
  function stepsFor(m, quality = prefs.quality) {
    if (!m) return null;
    if (prefs.steps && quality === "custom") return Math.max(m.steps.min, Math.min(m.steps.max, prefs.steps));
    const { default: d, min, max } = m.steps;
    return quality === "fast" ? Math.max(min, Math.round(d * 0.6)) : quality === "best" ? Math.min(max, Math.round(d * 1.5)) : d;
  }

  // ----- model picker -----
  function setPick(open) {
    pickPop.hidden = !open;
    pickBtn.setAttribute("aria-expanded", String(open));
    if (open) drawPick();
  }
  pickBtn.addEventListener("click", () => setPick(pickPop.hidden));
  function drawPick() {
    const groups = [...new Set(models.map(m => m.node || ""))];
    pickPop.replaceChildren(...(models.length ? groups.map(g => {
      const list = models.filter(m => (m.node || "") === g);
      const title = g ? "On " + list[0].mac : manyMacs() ? "On this Mac" : "Picture models on this Mac";
      return el("div", {}, el("h3", {}, title), ...list.map(m => el("button", { type: "button", role: "option",
        "aria-selected": String(m.name === prefs.model && sameMac(m)),
        onclick: () => { prefs.model = m.name; prefs.node = m.node; save(); setPick(false); drawAll(); } },
        el("span", { class: "opt-main" }, el("span", { class: "name" }, splitName(m.name)[1] || m.name),
          el("span", { class: "opt-sub" }, el("span", { class: "meta" }, m.family), el("span", { class: "meta" }, size(m.size)),
            el("span", { class: "meta" }, m.sizes.length === 1 || m.sizes[0].tiers[0].name === "Native" ? "fixed native sizes" : "up to " + m.max_side + " px"))),
        m.edit ? el("span", { class: "tag good" }, "Edits photos") : null)));
    }) : [el("div", {}, el("h3", {}, "Picture models"),
      el("p", { class: "muted small", style: "padding:10px" }, "None yet. Install one under Models."))]));
  }

  function drawTop() {
    const m = model();
    pickBtn.replaceChildren(el("span", { class: "name-text" }, m ? (splitName(m.name)[1] || m.name) + (manyMacs() ? " · " + (m.node ? m.mac : "this Mac") : "")
      : loaded ? "No picture model" : "Loading…"), icon("down"));
    about.replaceChildren(m ? (m.node ? "Made on " + m.mac + ". " : "") + m.family + ". " + (m.sizes[0].tiers[0].name === "Native" ? "Draws at its own native sizes" :
      "Any shape, up to " + m.max_side + " pixels a side") + (m.edit ? "; edits photos." : ".") : "");
  }

  // ----- small tool buttons, each with a popover that opens upward -----
  let openTool = null;
  function tool(key, iconName, value, title, build) {
    const pop = el("div", { class: "popover tool-pop", hidden: openTool !== key });
    const button = el("button", { class: "tool-chip", type: "button", title, "aria-expanded": String(openTool === key),
      onclick: () => { openTool = openTool === key ? null : key; drawTools(); } }, icon(iconName), el("span", {}, value));
    if (openTool === key) build(pop);
    return el("span", { class: "tool" }, button, pop);
  }
  const radio = (selected, onclick, ...children) => el("button", { type: "button", class: "choice", "aria-pressed": String(selected), onclick }, ...children);

  function drawTools() {
    const { m, shape, tier } = current();
    if (!m) { tools.replaceChildren(el("button", { class: "icon-btn", type: "button", title: "Start from a photo", onclick: () => file.click() }, icon("clip")),
      el("span", { class: "spacer" }), create); create.disabled = true; return; }
    const steps = stepsFor(m);
    const qualityName = { fast: "Fast", balanced: "Balanced", best: "Best", custom: steps + " steps" }[prefs.quality] || "Balanced";
    tools.replaceChildren(
      el("button", { class: "icon-btn", type: "button", title: "Start from a photo, or change one with words", onclick: () => file.click() }, icon("clip")),
      tool("shape", "shape", shape.ratio, "Shape", pop => pop.append(el("h3", {}, "Shape"),
        el("div", { class: "ratios" }, ...m.sizes.map(s => {
          const [a, b] = s.ratio.split(":").map(Number);
          return radio(s.ratio === shape.ratio, () => { prefs.ratio = s.ratio; save(); openTool = null; drawTools(); },
            el("span", { class: "ratio-box", style: `aspect-ratio:${a}/${b};${a >= b ? "width:30px" : "height:30px"}` }), s.ratio);
        })))),
      tool("size", "size", tier.name === "Native" ? tier.width + "×" + tier.height : tier.name, "Size", pop => pop.append(el("h3", {}, "Size"),
        el("div", { class: "stack-choices" }, ...shape.tiers.map(t => radio(t.name === tier.name,
          () => { prefs.tier = t.name; save(); openTool = null; drawTools(); },
          el("span", { class: "name" }, t.name), el("span", { class: "meta" }, t.width + " × " + t.height + ", " + (t.width * t.height / 1e6).toFixed(1) + " MP")))),
        el("p", { class: "small muted" }, shape.tiers[0].name === "Native"
          ? "This model is made for these sizes; others look worse."
          : "Bigger takes longer: 2K takes about four times as long as Standard. 4K is beyond what this model draws; a separate upscaling step can come later."))),
      tool("quality", "sliders", qualityName, "Quality", pop => {
        const slider = el("input", { type: "range", min: String(m.steps.min), max: String(m.steps.max), value: String(steps), "aria-label": "Steps" });
        const shown = el("b", {}, steps + " steps");
        slider.addEventListener("input", () => { prefs.quality = "custom"; prefs.steps = Number(slider.value); shown.textContent = slider.value + " steps"; save(); });
        slider.addEventListener("change", () => drawTools());
        pop.append(el("h3", {}, "Quality"),
          el("div", { class: "segmented" }, ...[["fast", "Fast"], ["balanced", "Balanced"], ["best", "Best"]].map(([k, n]) =>
            radio(prefs.quality === k, () => { prefs.quality = k; prefs.steps = null; save(); drawTools(); }, n + " (" + stepsFor(m, k) + ")"))),
          el("div", { class: "slider-row" }, slider, shown),
          el("p", { class: "small muted" }, "Steps are how many passes the model makes. " + m.family + " is made for " + m.steps.default +
            "; more takes longer and helps less than you might expect."));
      }),
      tool("count", "stack", prefs.count === 1 ? "1 picture" : prefs.count + " pictures", "How many", pop => pop.append(el("h3", {}, "How many"),
        el("div", { class: "segmented" }, ...[1, 2, 3, 4].map(n => radio(prefs.count === n, () => { prefs.count = n; save(); openTool = null; drawTools(); }, String(n)))),
        el("p", { class: "small muted" }, "Each one uses the next seed, so you get variations of the same idea."))),
      tool("seed", "dice", prefs.seed === "" ? "Random" : "Seed " + prefs.seed, "Seed", pop => {
        const field = el("input", { class: "field", type: "number", min: "0", placeholder: "Random", value: prefs.seed, "aria-label": "Seed" });
        field.addEventListener("input", () => { prefs.seed = field.value.trim(); save(); });
        field.addEventListener("change", () => drawTools());
        pop.append(el("h3", {}, "Seed"), field,
          el("div", { class: "row", style: "margin-top:8px" }, el("button", { class: "btn small", type: "button",
            onclick: () => { prefs.seed = ""; save(); drawTools(); } }, "Random each time")),
          el("p", { class: "small muted" }, "The same seed, words and settings make the same picture again. Every picture shows its seed."));
      }),
      tool("more", "sparkle", "More", "Avoid and guidance", pop => {
        pop.append(el("h3", {}, "More"));
        if (m.negative) {
          const avoid = el("textarea", { class: "field", rows: "2", placeholder: "What to avoid, for example: blurry, extra fingers, text", value: prefs.negative });
          avoid.addEventListener("input", () => { prefs.negative = avoid.value; save(); });
          pop.append(el("label", { class: "small muted" }, "Avoid"), avoid);
        } else pop.append(el("p", { class: "small muted" }, m.family + " does not use a list of things to avoid; describe what you want instead."));
        if (m.guidance) {
          const g = prefs.guidance ?? m.guidance.default;
          const slider = el("input", { type: "range", min: "1", max: "10", step: "0.5", value: String(g), "aria-label": "Guidance" });
          const shown = el("b", {}, String(g));
          slider.addEventListener("input", () => { prefs.guidance = Number(slider.value); shown.textContent = slider.value; save(); });
          pop.append(el("label", { class: "small muted", style: "margin-top:10px;display:block" }, "Follow the words"),
            el("div", { class: "slider-row" }, slider, shown),
            el("p", { class: "small muted" }, "Higher sticks closer to your words; lower is freer. " + m.guidance.default + " is the model's own setting."));
        } else pop.append(el("p", { class: "small muted" }, m.family + " is tuned to follow your words without a guidance setting."));
      }),
      el("span", { class: "spacer" }), create);
    create.disabled = !prompt.value.trim();
  }

  // ----- a photo to start from, or to change with words -----
  function drawAttached() {
    attached.hidden = !source;
    if (!source) { attached.replaceChildren(); return; }
    const m = model();
    const canEdit = here().some(x => x.edit);
    if (prefs.mode === "edit" && !canEdit) prefs.mode = "start";
    const strength = el("input", { type: "range", min: "0.1", max: "0.9", step: "0.05", value: String(prefs.strength), "aria-label": "How much to change" });
    const shown = el("b", {}, Math.round(prefs.strength * 100) + "%");
    strength.addEventListener("input", () => { prefs.strength = Number(strength.value); shown.textContent = Math.round(prefs.strength * 100) + "%"; save(); });
    attached.replaceChildren(el("img", { src: source.url, alt: "" }),
      el("div", { class: "stack", style: "gap:6px" },
        el("div", { class: "segmented" },
          radio(prefs.mode === "edit", () => { prefs.mode = "edit"; save(); drawAttached(); },
            "Change it with words", canEdit ? null : el("span", { class: "meta" }, " (needs an editing model)")),
          radio(prefs.mode === "start", () => { prefs.mode = "start"; save(); drawAttached(); }, "Start from it")),
        prefs.mode === "start" ? el("div", { class: "slider-row" }, el("span", { class: "small muted" }, "How much to change"), strength, shown)
          : el("span", { class: "small muted" }, m && m.edit ? "Say what to change, for example: make it night time." :
            "Uses " + ((here().find(x => x.edit) || {}).family || "an editing model") + ", which can edit photos.")),
      el("button", { class: "icon-btn", type: "button", title: "Remove the photo", onclick: () => { source = null; file.value = ""; drawAttached(); } }, icon("close")));
    drawTools();
  }
  async function attach(blobOrFile, name) {
    source = { url: await readFile(blobOrFile, true), name };
    drawAttached();
    prompt.focus();
  }
  file.addEventListener("change", () => file.files[0] && attach(file.files[0], file.files[0].name));
  form.addEventListener("dragover", e => { e.preventDefault(); form.classList.add("over"); });
  form.addEventListener("dragleave", () => form.classList.remove("over"));
  form.addEventListener("drop", e => { e.preventDefault(); form.classList.remove("over"); if (e.dataTransfer.files[0]) attach(e.dataTransfer.files[0], e.dataTransfer.files[0].name); });
  prompt.addEventListener("input", () => { prompt.style.height = "auto"; prompt.style.height = Math.min(prompt.scrollHeight, 200) + "px"; create.disabled = !prompt.value.trim() || !model(); });
  prompt.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });

  // ----- make pictures -----
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const text = prompt.value.trim();
    const { m, tier } = current();
    if (!text || !m) return;
    let use = m;
    if (source && prefs.mode === "edit" && !m.edit) use = here().find(x => x.edit) || m;
    const body = { prompt: text, model: use.name, count: prefs.count, steps: stepsFor(use),
                   seed: prefs.seed === "" ? null : Number(prefs.seed) };
    if (use.node) body.node = use.node;
    if (!source || prefs.mode === "start") { body.width = tier.width; body.height = tier.height; }
    if (use.negative && prefs.negative.trim()) body.negative = prefs.negative.trim();
    if (use.guidance && prefs.guidance != null) body.guidance = prefs.guidance;
    let shape = { width: body.width || 1024, height: body.height || 1024 };
    if (source) {
      body.image = source.url; body.mode = prefs.mode;
      if (prefs.mode === "start") body.strength = prefs.strength;
      else shape = await new Promise(done => { const img = new Image(); img.onload = () => done({ width: img.naturalWidth, height: img.naturalHeight });
                                                img.onerror = () => done(shape); img.src = source.url; });
    }
    create.disabled = true;
    try {
      const r = await post("/api/images", body);
      pending.set(r.job.id, { prompt: text, model: use.name, mac: use.node ? use.mac : null, width: shape.width, height: shape.height,
                              count: prefs.count, started: Date.now(), source: source && source.url });
      prompt.value = ""; prompt.style.height = "auto";
      source = null; file.value = ""; drawAttached();
      refresh();
      drawFeed(true);
    } catch (err) { toast("Could not start: " + err.message, true); }
    create.disabled = false;
  });

  // ----- the feed: what was asked, and the pictures, oldest first like a chat -----
  function myJobs() {
    const me = store.nodes.find(n => n.self);
    return (me && me.jobs || []).filter(j => j.kind === "image");
  }
  function turns() {
    const groups = [];
    for (const p of [...gallery].reverse()) {
      const last = groups[groups.length - 1];
      const big = Boolean(p.upscaled_from);
      if (last && last.big === big && last.prompt === p.prompt && last.model === p.model && Math.abs((p.created || 0) - last.created) < 900) last.pictures.push(p);
      else groups.push({ prompt: p.prompt, model: p.model, created: p.created || 0, big, pictures: [p] });
    }
    return groups;
  }
  function settingsLine(p) {
    if (p.upscaled_from) return "Made 4K, " + p.width + " × " + p.height + ", seed " + p.seed + (p.seconds ? ", took " + duration(p.seconds) : "");
    const m = models.find(x => x.name === p.model);
    return [(m ? m.family : splitName(p.model)[1]), p.width && p.height ? p.width + " × " + p.height : null, p.steps ? p.steps + " steps" : null,
            "seed " + p.seed, p.seconds ? "took " + duration(p.seconds) : null, p.made_on ? "made on " + p.made_on.replace(/^.*(’|')s /, "") : null].filter(Boolean).join(", ");
  }
  function pictureCard(p) {
    const name = p.url.split("/").pop();
    const act = (iconName, title, onclick) => el("button", { class: "icon-btn", type: "button", title, "aria-label": title, onclick }, icon(iconName));
    return el("figure", { class: "pic" },
      el("button", { class: "pic-open", type: "button", title: "Open", onclick: () => details(p) },
        el("img", { src: p.url, alt: p.prompt, loading: "lazy", width: p.width || 1024, height: p.height || 1024 })),
      el("figcaption", {}, el("span", { class: "small muted" }, "Seed " + p.seed),
        el("span", { class: "pic-actions" },
          act("download", "Download", () => { const a = el("a", { href: p.url, download: "orchard-" + p.seed + ".png" }); document.body.append(a); a.click(); a.remove(); }),
          act("retry", "Make it again with a new seed", () => again(p, true)),
          p.upscaled_from ? null : act("size", "Make it 4K", () => makeBig(p)),
          act("dice", "Use this seed", () => { prefs.seed = String(p.seed); save(); drawTools(); toast("Seed " + p.seed + " set. Change the words to vary this picture."); }),
          act("image", "Start from this picture", () => fromPicture(p, "start")),
          act("pencil", "Change it with words", () => fromPicture(p, "edit")),
          act("trash", "Delete", async () => {
            if (!confirm("Delete this picture? It cannot be undone.")) return;
            try { await post("/api/images/delete", { name }); gallery = gallery.filter(x => x.url !== p.url); drawFeed(); }
            catch (err) { toast(err.message, true); }
          }))));
  }
  // 4K: enlarge with the upscaler (installed once, after asking).
  async function makeBig(p) {
    let up;
    try { up = await get("/api/images/upscaler"); } catch (err) { toast(err.message, true); return; }
    if (!up.installed) {
      if (up.installing) { toast("The 4K upscaler is still downloading. Progress is at the bottom of the sidebar."); return; }
      if (!confirm("Make it 4K uses an upscaler model (SeedVR2), a one-time " + up.size + " download. Download it now?")) return;
      try { await post("/api/images/upscaler", {}); refresh();
            toast("Downloading the 4K upscaler (" + up.size + "). When it finishes, press Make it 4K again."); }
      catch (err) { toast(err.message, true); }
      return;
    }
    const name = p.url.split("/").pop();
    const short = Math.min(p.width || 1024, p.height || 1024), scale = 2160 / short;
    try {
      const r = await post("/api/images/upscale", { name });
      pending.set(r.job.id, { prompt: p.prompt, model: p.model, width: Math.round((p.width || 1024) * scale), height: Math.round((p.height || 1024) * scale),
                              count: 1, started: Date.now(), source: p.url, upscale: true });
      refresh(); drawFeed(true);
    } catch (err) { toast("Could not make it 4K: " + err.message, true); }
  }

  function details(p) {
    openDrawer(panel => panel.append(el("img", { src: p.url, alt: p.prompt, class: "drawer-img" }),
      el("p", { class: "msg-model", style: "margin:14px 0" }, p.prompt),
      el("dl", { class: "facts-grid" },
        el("dt", {}, "Model"), el("dd", { class: "mono" }, p.model),
        el("dt", {}, "Size"), el("dd", {}, (p.width || "?") + " × " + (p.height || "?")),
        el("dt", {}, "Steps"), el("dd", {}, String(p.steps || "")),
        el("dt", {}, "Seed"), el("dd", {}, String(p.seed)),
        p.guidance ? el("dt", {}, "Follow the words") : null, p.guidance ? el("dd", {}, String(p.guidance)) : null,
        p.negative ? el("dt", {}, "Avoid") : null, p.negative ? el("dd", {}, p.negative) : null,
        p.seconds ? el("dt", {}, "Took") : null, p.seconds ? el("dd", {}, duration(p.seconds)) : null),
      el("div", { class: "row", style: "margin-top:16px" },
        el("a", { class: "btn", href: p.url, target: "_blank", rel: "noopener" }, "Full size"),
        el("button", { class: "btn", type: "button", onclick: () => { closeDrawer(); again(p, false); } }, "Same settings"),
        el("button", { class: "btn primary", type: "button", onclick: () => { closeDrawer(); fromPicture(p, "edit"); } }, "Change it"))));
  }
  function again(p, newSeed) {
    const found = models.find(m => m.name === p.model && sameMac(m)) || models.find(m => m.name === p.model);
    if (found) { prefs.model = found.name; prefs.node = found.node; }
    const m = model();
    if (m && p.width && p.height) {
      for (const s of m.sizes) for (const t of s.tiers) if (t.width === p.width && t.height === p.height) { prefs.ratio = s.ratio; prefs.tier = t.name; }
    }
    if (p.steps && m) { prefs.quality = "custom"; prefs.steps = p.steps; }
    prefs.seed = newSeed ? "" : String(p.seed);
    if (p.negative) prefs.negative = p.negative;
    if (p.guidance) prefs.guidance = p.guidance;
    save();
    prompt.value = p.prompt;
    drawAll();
    form.requestSubmit();
  }
  async function fromPicture(p, mode) {
    prefs.mode = mode; save();
    const blob = await (await fetch(p.url)).blob();
    await attach(blob, "picture");
    prompt.value = mode === "edit" ? "" : p.prompt;
    prompt.focus();
  }

  function drawFeed(scroll) {
    const nearBottom = feedBox.scrollHeight - feedBox.scrollTop - feedBox.clientHeight < 80;
    const rows = [];
    if (!models.length && loaded) {
      rows.push(el("div", { class: "greeting" }, el("h1", {}, "Make pictures on your Mac"),
        el("p", {}, "Install a picture model first. Good starts: Z-Image Turbo (about 6 GB, fast) or FLUX.2 klein (about 5 GB, also edits photos)."),
        el("p", { style: "margin-top:14px" }, el("a", { class: "btn primary", href: "#/models" }, "Find one in Models"))));
    } else if (!gallery.length && !pending.size) {
      rows.push(el("div", { class: "greeting" }, el("h1", {}, "What shall we make?"),
        el("p", {}, "Describe a picture below. Drop a photo on the box to start from it or change it.")));
    }
    for (const t of turns()) {
      rows.push(el("div", { class: "msg-user" }, t.big ? "Make it 4K: " + t.prompt : t.prompt),
        el("div", { class: "pic-turn" }, el("div", { class: "pic-grid" + (t.pictures.length > 1 ? " many" : "") }, ...t.pictures.map(pictureCard)),
          el("div", { class: "answer-meta" }, settingsLine(t.pictures[0]) + (t.pictures.length > 1 ? " (" + t.pictures.length + " pictures, seeds " + t.pictures.map(p => p.seed).join(", ") + ")" : "") + ".")));
    }
    const jobs = myJobs();
    for (const [id, ask] of pending) {
      const job = jobs.find(j => j.id === id);
      if (job && job.status === "done") { pending.delete(id); continue; }
      if (job && job.status === "failed") { pending.delete(id); toast("The picture failed: " + job.error, true); continue; }
      const done = job ? job.done || 0 : 0;
      const seconds = (Date.now() - ask.started) / 1000;
      const tiles = Array.from({ length: ask.count }, (_, i) => {
        const finished = job && job.pictures && job.pictures[i];
        if (finished) return pictureCard(finished);
        const now = i === done;
        const pct = now && job && job.steps ? Math.round(100 * job.step / job.steps) : 0;
        const bar = el("i"); bar.style.width = pct + "%";
        return el("figure", { class: "pic pic-wait", style: `aspect-ratio:${ask.width}/${ask.height}` },
          el("div", { class: "pic-progress" },
            el("span", {}, now ? (job && job.steps ? "Step " + job.step + " of " + job.steps : "Getting the model ready") : "Waiting its turn"),
            now ? el("span", { class: "bar" }, bar) : null));
      });
      rows.push(el("div", { class: "msg-user" }, ask.source ? el("img", { src: ask.source, alt: "Starting photo" }) : null, (ask.upscale ? "Make it 4K: " : "") + ask.prompt),
        el("div", { class: "pic-turn" }, el("div", { class: "pic-grid" + (ask.count > 1 ? " many" : "") }, ...tiles),
          el("div", { class: "answer-meta" }, (ask.upscale ? "Making it 4K" : "Making " + (ask.count > 1 ? ask.count + " pictures" : "the picture")) + " on " + (ask.mac || "this Mac") + ", " + duration(seconds) +
            (done ? ", " + done + " done" : "") + ". Chat models " + (ask.mac ? "on " + ask.mac + " " : "") + "step out of memory meanwhile.")));
    }
    feed.replaceChildren(...rows);
    if (scroll || nearBottom) feedBox.scrollTop = feedBox.scrollHeight;
  }

  async function loadGallery() {
    try { gallery = (await get("/api/images")).pictures; } catch (err) { /* empty gallery */ }
  }

  function drawAll() { drawTop(); drawTools(); drawAttached(); drawFeed(); }

  // A finished job brings its pictures into the gallery.
  let lastDone = "";
  async function onStore() {
    const finished = myJobs().filter(j => j.status !== "running").map(j => j.id).join(",");
    if (finished !== lastDone) { lastDone = finished; await loadGallery(); }
    drawFeed();
    const running = myJobs().some(j => j.status === "running");
    note.textContent = running ? "Pictures are made one at a time on each Mac." : "";
  }

  const outside = e => {
    const path = e.composedPath();
    if (!pickPop.hidden && !path.includes(pickBox)) setPick(false);
    if (openTool && !path.some(n => n.classList && n.classList.contains("tool"))) { openTool = null; drawTools(); }
  };
  const escape = () => { if (!pickPop.hidden) setPick(false); if (openTool) { openTool = null; drawTools(); } };
  document.addEventListener("click", outside);
  document.addEventListener("orchard:escape", escape);

  if (!store.loaded) await new Promise(done => { const stop = store.subscribe(() => { stop(); done(); }); });
  await loadModels();
  loaded = true;
  await loadGallery();
  drawAll();
  feedBox.scrollTop = feedBox.scrollHeight;
  prompt.focus();
  const tick = setInterval(() => { if (pending.size) drawFeed(); }, 1000);
  const stop = store.subscribe(onStore);
  return () => { stop(); clearInterval(tick); document.removeEventListener("click", outside); document.removeEventListener("orchard:escape", escape); };
}
