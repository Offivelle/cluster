// Models: every model on every Mac, like a hub; search Hugging Face from the same box (press Enter).
import { el, icon, get, post, toast, store, library, macs, presence, size, splitName, openDrawer, closeDrawer,
         refresh, KIND, SOURCE, jobRate, duration, speedText, jobVerb } from "/app.js";

const UPSCALER = "numz/SeedVR2_comfyUI";  // the 4K upscaler, used by Pictures
let suggestions = null, suggestGroup = "chat", suggestProblem = null;

const FILTERS = [["all", "All"], ["text", "Chat"], ["image", "Pictures"], ["voice", "Voice"], ["embed", "Embedding"], ["listed", "Not usable yet"]];
const view = { filter: "all", mac: null, query: "" };

function matches(item) {
  const q = view.query.toLowerCase();
  if (q && !item.name.toLowerCase().includes(q)) return false;
  if (view.mac !== null && !item.places.has(view.mac)) return false;
  const embed = /embed/i.test(item.name);
  switch (view.filter) {
    case "text": return item.usable && item.kind === "text" && !embed;
    case "image": return item.kind === "image";
    case "voice": return item.kind === "listen" || item.kind === "speak";
    case "embed": return embed;
    case "listed": return !item.usable;
    default: return true;
  }
}

function looksLikeLink(text) {
  return /huggingface\.co\/|hf\.co\//.test(text) || /^[\w.-]+\/[\w.-]+(@\S+)?$/.test(text.trim());
}

export async function render(root) {
  const input = el("input", { type: "search", placeholder: "Search your models, or Hugging Face (press Enter), or paste a link",
                              "aria-label": "Search models", value: view.query });
  const search = el("form", { class: "search", role: "search" }, icon("search"), input,
    el("button", { class: "btn primary small", type: "submit" }, "Search Hugging Face"));
  const filters = el("div", { class: "filters" });
  const cards = el("div", { class: "cards" });
  const hub = el("section", {});
  const downloading = el("section", {});
  const suggested = el("section", {});
  root.append(el("div", { class: "page wide" },
    el("div", { class: "page-head" }, el("div", {}, el("h1", {}, "Models"),
      el("p", {}, "Everything on your Macs, and anything on Hugging Face. The dots show which Mac has each model."))),
    search, hub, downloading, filters, cards, suggested));

  function drawFilters() {
    const chips = FILTERS.map(([key, name]) => el("button", { class: "chip", type: "button", "aria-pressed": String(view.filter === key),
      onclick: () => { view.filter = key; draw(); } }, name));
    const macChips = macs().length > 1 ? macs().map(m => el("button", { class: "chip", type: "button",
      "aria-pressed": String(view.mac === m.index), onclick: () => { view.mac = view.mac === m.index ? null : m.index; draw(); } }, "On " + m.name)) : [];
    filters.replaceChildren(...chips, ...(macChips.length ? [el("span", { style: "width:12px" })] : []), ...macChips);
  }

  // Copy a model to a Mac that does not have it yet, where it fits: one click.
  function copyTargets(item) {
    if (item.name === UPSCALER || !item.usable) return [];
    const all = macs();
    const source = all.find(m => item.places.has(m.index) && m.reachable && item.places.get(m.index).source !== "ollama");
    if (!source) return [];
    return all.filter(m => m.reachable && !item.places.has(m.index) && (m.self || source.self) &&
      (!item.size || ((m.node && m.node.hardware && m.node.hardware.gpu_memory_bytes) || 0) >= item.size * 1.15 + 1e9))
      .map(target => ({ target, source }));
  }
  async function copyTo(item, target, source) {
    try {
      await post("/api/copy", target.self ? { name: item.name, source: source.url } : { name: item.name, target: target.url });
      toast("Copying " + splitName(item.name)[1] + " to " + target.name + " over the cable.");
      refresh();
    } catch (err) { toast("Could not copy: " + err.message, true); }
  }

  function card(item) {
    const [org, name] = splitName(item.name);
    const upscaler = item.name === UPSCALER;
    const status = upscaler ? el("span", { class: "tag good" }, "Used by Pictures for 4K")
      : item.usable ? null : el("span", { class: "tag warn", title: item.reason }, "Not usable yet");
    const copies = copyTargets(item);
    return el("div", { class: "card" },
      el("button", { class: "card-open", type: "button", onclick: () => details(item) },
        el("span", { class: "title" }, org ? el("span", { class: "org" }, org) : null, el("span", { class: "name", title: item.name }, name)),
        el("span", { class: "facts" }, el("span", { class: "tag" }, upscaler ? "4K upscaler" : /embed/i.test(item.name) ? "Embedding" : (KIND[item.kind] || "Chat")),
          size(item.size), item.format && item.format !== "mlx" ? el("span", { class: "tag" }, item.format.toUpperCase()) : null, status)),
      el("div", { class: "card-foot" }, presence(item),
        ...copies.map(({ target, source }) => el("button", { class: "btn quiet small", type: "button", title: "Copy over the Thunderbolt cable",
          onclick: () => copyTo(item, target, source) }, "Copy to " + target.name))));
  }

  // ----- downloads and copies in progress, with speed and time left -----
  function drawDownloading() {
    const running = store.nodes.flatMap(n => (n.jobs || []).filter(j => (j.kind === "install" || j.kind === "copy") && j.status === "running")
      .map(j => ({ ...j, mac: n.node && n.node.name ? n.node.name.replace(/^.*’s /, "") : "a Mac" })));
    if (!running.length) { downloading.replaceChildren(); return; }
    downloading.replaceChildren(el("h2", { class: "section-title" }, running.length === 1 ? "Downloading" : "Downloading and copying"),
      el("div", { class: "cards" }, ...running.map(j => {
        const pct = j.bytes_total ? Math.min(100, Math.round(100 * j.bytes_done / j.bytes_total)) : 0;
        const bar = el("i"); bar.style.width = pct + "%";
        const rate = jobRate(j);
        const [org, name] = splitName(j.name);
        return el("div", { class: "card busy" },
          el("span", { class: "title" }, org ? el("span", { class: "org" }, org) : null, el("span", { class: "name" }, name)),
          el("div", { class: "bar" }, bar),
          el("span", { class: "facts" }, jobVerb(j) + " to " + j.mac + ", " + (j.bytes_total ? size(Math.min(j.bytes_done, j.bytes_total)) + " of " + size(j.bytes_total) + " (" + pct + "%)" : "starting") +
            (rate ? ", " + speedText(rate.speed) + ", " + duration(rate.left) + " left" : "")));
      })));
  }

  // ----- suggested for your Macs -----
  async function loadSuggestions(fresh) {
    suggestProblem = null;
    try { suggestions = await get("/api/suggestions" + (fresh ? "?fresh=true" : "")); }
    catch (err) { suggestProblem = err.message; }
    drawSuggested();
  }
  function drawSuggested() {
    if (view.query || view.filter !== "all") { suggested.replaceChildren(); return; }
    const head = el("div", { class: "row", style: "margin-top:34px" }, el("h2", { class: "section-title", style: "margin:0" }, "Suggested for your Macs"),
      el("span", { class: "grow" }), el("button", { class: "btn quiet small", type: "button", onclick: () => loadSuggestions(true) }, "Check again"));
    if (suggestProblem) { suggested.replaceChildren(head, el("p", { class: "muted" }, suggestProblem)); return; }
    if (!suggestions) { suggested.replaceChildren(head, el("p", { class: "muted" }, "Asking Hugging Face what is popular, and checking what fits your Macs…")); return; }
    const groups = suggestions.groups.filter(g => g.items.length);
    const group = groups.find(g => g.key === suggestGroup) || groups[0];
    if (!group) { suggested.replaceChildren(head, el("p", { class: "muted" }, "Nothing to suggest right now.")); return; }
    const have = new Set(library().map(m => m.name));
    suggested.replaceChildren(head,
      el("p", { class: "muted small", style: "margin:6px 0 12px" }, "Popular on Hugging Face now, one of each family, with how each would run on your Macs. Speeds are estimates."),
      el("div", { class: "filters" }, ...groups.map(g => el("button", { class: "chip", type: "button", "aria-pressed": String(g.key === group.key),
        onclick: () => { suggestGroup = g.key; drawSuggested(); } }, g.title))),
      el("p", { class: "small muted", style: "margin:0 0 12px" }, group.about),
      el("div", { class: "cards" }, ...group.items.map(item => suggestionCard(item, group, have.has(item.repo_id)))));
  }
  // How Offivelle Cluster would run this model on your Macs (solo, split by layers, or too big).
  function planLine(plan) {
    if (!plan) return null;
    const short = n => (n || "").replace(/^.*’s /, "");
    if (plan.mode === "solo") return el("p", { class: "small muted plan", title: plan.reason, style: "margin:0" },
      "Best on " + short(plan.mac) + ": fastest on one Mac.");
    if (plan.mode === "pipeline") {
      const parts = (plan.shares || []).map(s => short(s.name) + " " + Math.round(s.share * 100) + "%").join(", ");
      return el("p", { class: "small plan", title: plan.reason, style: "margin:0" },
        el("span", { class: "tag warn" }, (plan.shares || []).length > 2 ? "Needs " + plan.shares.length + " Macs" : "Needs both Macs"), " Split by layers: " + parts + ".",
        plan.try_tensor ? el("span", { class: "muted" }, " Splitting each layer may be faster; worth a quick test.") : null);
    }
    return el("p", { class: "small plan", title: plan.reason, style: "margin:0" },
      el("span", { class: "tag bad" }, "Too big"), " " + plan.reason);
  }

  function suggestionCard(item, group, installed) {
    const [org, name] = splitName(item.repo_id);
    const fitting = item.macs.filter(m => m.verdict === "fits").sort((a, b) => (b.tokens_per_second || 0) - (a.tokens_per_second || 0));
    const where = el("select", { class: "field compact", "aria-label": "Install on" },
      ...macs().filter(m => m.reachable).map(m => el("option", { value: m.url || "" }, "On " + m.name)));
    if (fitting[0]) where.value = fitting[0].url || "";
    const install = el("button", { class: "btn primary small", type: "button", onclick: async () => {
      install.disabled = true;
      try { await post("/api/install", { link: item.repo_id, node: where.value || null }); toast("Downloading " + name + "."); refresh(); }
      catch (err) { toast("Could not install: " + err.message, true); install.disabled = false; }
    } }, "Install");
    return el("div", { class: "card" },
      el("span", { class: "title" }, el("span", { class: "org" }, org), el("span", { class: "name", title: item.repo_id }, name)),
      el("span", { class: "facts" }, size(item.size_bytes), installed ? el("span", { class: "tag good" }, "Installed") : null),
      el("div", { class: "fit-list" }, ...item.macs.map(m => el("span", { class: "mac-dot " + (m.verdict === "fits" ? "on" : "listed"),
        title: m.verdict === "fits" ? "Fits in its memory" : "Too big for its memory" },
        (m.name || "").replace(/^.*’s /, "") + (m.verdict === "fits" ? (m.tokens_per_second ? ", about " + m.tokens_per_second + " tok/s" : ", fits") : ", too big")))),
      item.plan ? planLine(item.plan)
        : item.together ? el("p", { class: "small muted", style: "margin:0" }, "Too big for one Mac: runs across your Macs, more slowly.") : null,
      installed ? null : el("div", { class: "row card-foot" }, where, install));
  }

  function draw() {
    drawFilters();
    drawDownloading();
    drawSuggested();
    const items = library().filter(matches);
    const noFolder = () => { const me = store.nodes.find(n => n.self); return !!me && !((me.models || {}).stores || []).length; };
    if (!store.loaded) {
      cards.replaceChildren(...Array.from({ length: 6 }, () => el("div", { class: "skeleton", "aria-hidden": "true" },
        el("div", { class: "skeleton-line", style: "width:40%" }), el("div", { class: "skeleton-line", style: "width:70%" }),
        el("div", { class: "skeleton-line", style: "width:55%" }))));
      return;
    }
    cards.replaceChildren(...(items.length ? items.map(card) :
      [el("p", { class: "empty", style: "grid-column:1/-1" }, view.query
        ? "None of your models match. Press Enter to search Hugging Face."
        : noFolder() ? el("span", {}, "First choose where models are kept: ", el("a", { href: "#/setup" }, "Set up"), ".")
        : "No models here yet. Pick one from Suggested for your Macs below, or search Hugging Face above.")]));
  }

  input.addEventListener("input", () => { view.query = input.value.trim(); draw(); });
  search.addEventListener("submit", event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    if (looksLikeLink(text) && text.includes("/") && !text.includes(" ")) searchHub(text, true);
    else searchHub(text, false);
  });

  async function searchHub(text, direct) {
    hub.replaceChildren(el("h2", { class: "section-title" }, "From Hugging Face"), el("p", { class: "muted" }, "Searching…"));
    let results;
    try {
      results = direct ? [{ repo_id: text, downloads: null }] : (await get("/api/search?q=" + encodeURIComponent(text))).results;
    } catch (err) { hub.replaceChildren(el("p", { class: "toast bad" }, err.message)); return; }
    const rows = results.map(r => hubRow(r));
    hub.replaceChildren(el("h2", { class: "section-title" }, "From Hugging Face"),
      rows.length ? el("div", {}, ...rows) : el("p", { class: "muted" }, "Nothing found. Try a shorter name, for example qwen coder."));
    if (direct && rows.length) rows[0].querySelector("button").click();
  }

  function hubRow(r) {
    const fit = el("div", { class: "fit-line" });
    const check = el("button", { class: "btn small", type: "button" }, "Will it fit?");
    const row = el("div", { class: "hub-result" },
      el("div", { class: "grow" }, el("div", { class: "id", title: r.repo_id }, r.repo_id),
        el("div", { class: "small muted" }, r.downloads != null ? r.downloads.toLocaleString() + " downloads" : "From your link"), fit),
      check);
    check.addEventListener("click", async () => {
      check.disabled = true; fit.replaceChildren(el("span", { class: "muted" }, "Checking…"));
      try {
        const d = await get("/api/preview?link=" + encodeURIComponent(r.repo_id));
        const verdicts = d.macs.map(m => el("span", { class: "mac-dot " + (m.verdict === "fits" ? "on" : "listed"),
          title: m.verdict === "fits" ? "Fits" : "Too big for this Mac" },
          m.name.replace(/^.*’s /, "") + (m.verdict === "fits" ? (m.tokens_per_second ? ", about " + m.tokens_per_second + " tok/s" : ", fits") : ", too big")));
        // Empty slots are dropped: replaceChildren would print them as the word "null".
        fit.replaceChildren(...[el("span", { class: "muted" }, size(d.size_bytes)), ...verdicts,
          d.mlx ? null : el("span", { class: "tag warn" }, d.gguf ? "GGUF, needs llama.cpp" : "Not MLX"),
          d.gated ? el("span", { class: "tag warn" }, "Accept its terms on Hugging Face first") : null,
          d.plan ? null : d.together ? el("span", { class: "muted" }, d.together) : null,
          planLine(d.plan)].filter(Boolean));
        const where = el("select", { class: "field", style: "width:auto" }, ...macs().filter(m => m.reachable)
          .map(m => el("option", { value: m.url || "" }, "On " + m.name)));
        const fitting = d.macs.find(m => m.verdict === "fits");
        if (fitting) where.value = fitting.url || "";
        const install = el("button", { class: "btn primary small", type: "button", onclick: async () => {
          install.disabled = true;
          try { await post("/api/install", { link: r.repo_id, node: where.value || null });
                toast("Downloading " + r.repo_id + ". Progress is at the bottom of the sidebar."); refresh(); }
          catch (err) { toast("Could not install: " + err.message, true); install.disabled = false; }
        } }, "Install");
        check.replaceWith(el("div", { class: "row" }, where, install));
      } catch (err) { fit.replaceChildren(el("span", { style: "color:var(--rose)" }, err.message)); check.disabled = false; }
    });
    return row;
  }

  function details(item) {
    openDrawer(panel => {
      const [org, name] = splitName(item.name);
      panel.append(el("p", { class: "mono muted", style: "margin:0 0 4px" }, org), el("h2", {}, name), presence(item));
      const first = [...item.places.values()][0];
      panel.append(el("dl", { class: "facts-grid", style: "margin-top:18px" },
        el("dt", {}, "Kind"), el("dd", {}, /embed/i.test(item.name) ? "Embedding (for documents)" : (KIND[item.kind] || "Chat")),
        el("dt", {}, "Size"), el("dd", {}, size(item.size)),
        el("dt", {}, "Format"), el("dd", {}, ((item.format || "").toUpperCase() || "—") +
          (item.format === "gguf" ? " (runs with llama.cpp, whole on one Mac; it cannot be split across Macs)" : "")),
        item.usable ? null : el("dt", {}, "Why not usable"), item.usable ? null : el("dd", {}, item.reason),
        first && first.revision ? el("dt", {}, "Version") : null, first && first.revision ? el("dd", { class: "mono" }, first.revision.slice(0, 12)) : null));

      panel.append(el("h3", {}, "On each Mac"));
      const list = el("div", { class: "list" });
      panel.append(list);
      const allMacs = macs();
      for (const mac of allMacs) {
        const here = item.places.get(mac.index);
        const actions = el("div", { class: "row" });
        const body = el("div", { class: "grow" }, el("div", {}, mac.fullName),
          el("div", { class: "small muted" }, !mac.reachable ? "Not reachable right now" :
            here ? (SOURCE[here.source] || here.source) + " folder" : "Not on this Mac"));
        list.append(el("div", { class: "item" }, body, actions));
        if (!mac.reachable) continue;
        const target = mac.url || null;
        const act = (text, fn, cls = "btn small") => actions.append(el("button", { class: cls, type: "button", onclick: async e => {
          e.currentTarget.disabled = true;
          try { await fn(); } catch (err) { toast(err.message, true); }
          e.currentTarget.disabled = false; refresh();
        } }, text));
        if (here) {
          if ((mac.engine.loaded || []).includes(item.name))
            act("Free memory", async () => { await post("/api/unload", { name: item.name, node: target }); toast("Memory freed on " + mac.name + "."); });
          const gguf = here.format === "gguf";
          if (gguf && !here.usable)
            act("Install llama.cpp", async () => {
              await post("/api/gguf/install", { node: target });
              toast("Getting llama.cpp for " + mac.name + " (about 17 MB, from its official GitHub releases). The model can be used in a minute.");
            }, "btn small primary");
          if (here.usable && !gguf && item.kind === "text" && !/embed/i.test(item.name))
            act("Speed test", async () => { const r = await post("/api/benchmark", { name: item.name, node: target });
                                            toast(item.name + " on " + mac.name + ": " + r.tokens_per_second + " tokens per second."); });
          if (mac.self && here.usable && !gguf && item.kind === "text" && allMacs.length > 1)
            act(store.split.includes(item.name) ? "Stop running across Macs" : "Run across Macs", async () => {
              if (store.split.includes(item.name)) { await post("/api/split/stop", { name: item.name }); toast("Stopped."); }
              else { toast("Starting on every Mac that has it…"); const r = await post("/api/split", { name: item.name });
                     toast("Running across " + r.macs + " Macs over " + r.link + ". Pick it in Chat."); }
            });
          if (here.source === "store")
            act("Delete", async () => {
              if (!confirm("Delete " + item.name + " from " + mac.fullName + "? This cannot be undone.")) return;
              await post("/api/delete", { name: item.name, node: target }); toast("Deleted from " + mac.name + "."); closeDrawer();
            }, "btn small danger");
        } else {
          const source = allMacs.find(m => item.places.has(m.index) && m.reachable && item.places.get(m.index).source !== "ollama");
          if (source && (mac.self || source.self))
            act("Copy here", async () => {
              await post("/api/copy", mac.self ? { name: item.name, source: source.url } : { name: item.name, target: mac.url });
              toast("Copying to " + mac.name + ". About 1.3 GB a second over the cable.");
            }, "btn small primary");
        }
      }
      if (item.usable && item.kind === "text" && !/embed/i.test(item.name)) {
        panel.append(el("h3", {}, "Use it"),
          el("div", { class: "row" }, el("a", { class: "btn primary", href: "#/chat", onclick: () => {
            try { localStorage.setItem("orchard.model", item.name); } catch (e) { /* ignore */ }
          } }, "Chat with it")),
          el("p", { class: "small muted" }, "Other apps can use it as model ", el("span", { class: "mono" }, item.name), " at http://127.0.0.1:7420/v1."));
      }
    });
  }

  draw();
  if (!suggestions) loadSuggestions(false);
  if (view.query && looksLikeLink(view.query)) searchHub(view.query, true);
  input.focus();
  return store.subscribe(draw);
}
