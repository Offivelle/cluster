// Macs: each Mac's hardware and health in plain words.
import { el, get, store, macs, size, live, sparkline, duration, modelShort, library, post, toast, refresh, jobVerb } from "/app.js";
import { splitDiagram, connectionDiagram } from "/views/diagram.js";

// Models in a Mac's memory, each with a Free memory button; and what the Mac is working on.
function memoryList(mac) {
  const loaded = mac.engine.loaded || [];
  const free = async names => {
    try { for (const name of names) await post("/api/unload", { name, node: mac.self ? null : mac.url }); toast("Memory freed on " + mac.name + "."); refresh(); }
    catch (err) { toast(err.message, true); }
  };
  const sizes = Object.fromEntries(library().map(m => [m.name, m.size]));
  const jobs = (mac.jobs || []).filter(j => j.status === "running" && !j.elsewhere);
  return el("div", {},
    el("div", { class: "row", style: "margin:20px 0 6px" }, el("h3", { style: "margin:0" }, "In memory"), el("span", { class: "grow" }),
      loaded.length > 1 ? el("button", { class: "btn quiet small", type: "button", onclick: () => free(loaded) }, "Free all") : null),
    loaded.length ? el("div", { class: "list" }, ...loaded.map(name => el("div", { class: "item" },
      el("div", { class: "grow" }, el("div", {}, modelShort(name)), el("div", { class: "small muted" }, sizes[name] ? size(sizes[name]) : name)),
      el("button", { class: "btn small", type: "button", onclick: () => free([name]) }, "Free memory"))))
      : el("p", { class: "small muted", style: "margin:0" }, "Nothing. Models load when asked and stay until memory is needed."),
    jobs.length ? el("h3", {}, "Working on") : null,
    jobs.length ? el("div", { class: "list" }, ...jobs.map(j => el("div", { class: "item" },
      el("div", { class: "grow" }, el("div", {}, jobVerb(j) + " " + modelShort(j.name)),
        el("div", { class: "small muted" }, (j.stage ? j.stage + ", " : "") + "running for " + duration(Date.now() / 1000 - j.started)))))) : null);
}

function liveFor(mac) {
  return live.nodes.find(n => (mac.self && n.self) || (!mac.self && n.url === mac.url));
}

function chart(title, value, values, max) {
  return el("div", { class: "chart" }, el("div", { class: "label" }, el("span", {}, title), el("b", {}, value)),
    sparkline(values, { max, cls: "", width: 240, height: 44, area: true }));
}

function liveBlock(mac) {
  const n = liveFor(mac);
  if (!n || !n.metrics || !n.metrics.now || !Object.keys(n.metrics.now).length)
    return el("p", { class: "small muted" }, "Live readings appear here within a few seconds.");
  const m = n.metrics.now, h = n.metrics.history || {}, req = n.requests || {};
  const temp = m.temp;
  const last = req.last;
  return el("div", {},
    el("h3", {}, "Right now"),
    el("div", { class: "charts" },
      m.gpu_percent != null ? chart("GPU", m.gpu_percent + "%", h.gpu_percent || [], 100) : null,
      chart("Memory used", ((m.ram_used || 0) / 2 ** 30).toFixed(1) + " GB", (h.ram_used || []).map(v => v == null ? null : v / 2 ** 30), (m.ram_total || 0) / 2 ** 30),
      temp != null ? chart("Temperature", Math.round(temp) + "°C", h.temp || [], 110) : null,
      m.power_watts != null ? chart("Power", m.power_watts.toFixed(0) + " W", h.power_watts || [], null) : null),
    n.metrics.source === "basic" ? el("p", { class: "small muted" }, "To see GPU, temperature and power on this Mac, run: cluster engine install readings") : null,
    el("dl", { class: "facts-grid" },
      el("dt", {}, "Answering now"), el("dd", {}, (req.generating || []).length
        ? req.generating.map(g => modelShort(g.model) + " at " + g.tokens_per_second + " tok/s").join(", ")
        : (req.loading || []).length ? "Starting " + modelShort(req.loading[0].model) + ", " + duration(req.loading[0].seconds) : "Nothing"),
      el("dt", {}, "Last answer"), el("dd", {}, last ? modelShort(last.model) + ": first word after " + duration(last.first_token_seconds) +
        (last.tokens_per_second ? ", " + last.tokens_per_second + " tok/s" : "") : "None yet"),
      el("dt", {}, "Last minute"), el("dd", {}, (req.tokens_last_minute || 0) + " tokens written")));
}

function swapText(mac) {
  const n = liveFor(mac);
  const swap = n && n.metrics && n.metrics.now && n.metrics.now.swap_used;
  if (swap == null) return "unknown";
  if (swap < 2 ** 28) return "none";
  const pressure = (mac.node.health || {}).memory_pressure;
  return size(swap) + (pressure && pressure !== "normal" ? " (memory is tight: big jobs run slowly)"
    : swap > 2 ** 30 ? " (left from earlier heavy work; macOS clears it over time)" : "");
}

function memoryBar(hw) {
  const total = hw.memory_bytes || 0, models = hw.gpu_memory_bytes || 0;
  const fill = el("i");
  fill.style.width = total ? Math.round(100 * models / total) + "%" : "0";
  return el("div", { class: "meter" }, el("div", { class: "meter-label" }, el("span", {}, "Memory for models"),
    el("span", { class: "muted" }, "about " + Math.round(models / 2 ** 30) + " of " + Math.round(total / 2 ** 30) + " GB")),
    el("div", { class: "bar" }, fill));
}

function plain(value, good, words) {
  const cls = value === good ? "good" : value === "critical" ? "bad" : "warn";
  return el("span", { class: "tag " + cls }, words || value || "unknown");
}

// The cable to another Mac: measured on request (it takes about 10 seconds), kept while the page redraws.
const measured = {};  // url -> {busy} | {result} | {error}
let onThisMac = false;

function linkSpeed(mac, redraw) {
  const m = measured[mac.url] || {};
  const measure = async () => {
    measured[mac.url] = { busy: true }; redraw();
    try { measured[mac.url] = { result: await post("/api/link/measure", { node: mac.url }) }; }
    catch (err) { measured[mac.url] = { error: err.message }; }
    redraw();
  };
  const button = label => onThisMac ? el("button", { class: "btn quiet small", type: "button", onclick: measure }, label) : null;
  if (m.busy) return el("span", { class: "muted" }, "Measuring, about 10 seconds…");
  if (m.error) return [el("span", { style: "color:var(--rose)" }, m.error), " ", button("Try again")];
  if (!m.result) return onThisMac ? button("Measure") : el("span", { class: "muted" }, "Measure it on the Mac itself");
  const r = m.result;
  const speed = r.one_stream_gbps != null
    ? r.one_stream_gbps + " Gbit/s, " + r.four_streams_gbps + " Gbit/s with four copies at once"
    : (r.note || "not measured");
  const path = [r.service ? "through “" + r.service + "”" : null, r.ping_ms ? "round trip " + r.ping_ms.min + " ms" : null].filter(Boolean).join(", ");
  return el("div", {}, el("div", {}, speed, " ", button("Again")),
    path ? el("div", { class: "small muted" }, path) : null,
    ...(r.advice || []).map(tip => el("p", { class: "small", style: "color:var(--ember);margin:6px 0 0" }, tip)));
}

// A cable plugged into a port that macOS gives no network connection: nothing crosses it.
function cableWarning() {
  const self = macs().find(m => m.self && m.reachable);
  const ports = (self && self.node.hardware && self.node.hardware.cable_without_network) || [];
  if (!ports.length) return null;
  const fix = async () => {
    try {
      const r = await post("/api/cable/fix", {});
      toast(r.opened ? "Terminal is open: type this Mac's password there." : "Nothing to fix now: the cable has its network connection.");
    } catch (err) { toast(err.message, true); }
  };
  return el("div", { class: "row", style: "margin:10px 0 14px;gap:10px;align-items:flex-start" },
    el("p", { class: "small grow", style: "color:var(--ember);margin:0" },
      "The cable in this Mac's Thunderbolt port " + ports.join(", ") + " has no network connection in macOS, so nothing crosses it. " +
      (onThisMac ? "Fix adds it back; Terminal asks for this Mac's password once." : "Fix it on this Mac itself.")),
    onThisMac ? el("button", { class: "btn small", type: "button", onclick: fix }, "Fix") : null);
}

export async function render(root) {
  get("/api/settings").then(s => { onThisMac = !!s.this_mac; draw(); }).catch(() => {});
  const grid = el("div", { class: "macs" });
  const together = el("section", { class: "panel together", hidden: true });
  root.append(el("div", { class: "page wide" },
    el("div", { class: "page-head" }, el("div", {}, el("h1", {}, "Macs"),
      el("p", {}, "Each Mac's chip, memory and connections. ",
        el("a", { href: "#/setup" }, "Add a Mac"), " from Set up."))),
    together, grid));

  // Your Macs working together: a model split across them, or the link ready for one.
  function drawTogether() {
    const running = (store.splits || []).find(r => r.rank === 0 && r.macs);
    const reachable = macs().filter(m => m.reachable);
    if (!running && reachable.length < 2) { together.hidden = true; return; }
    together.hidden = false;
    if (running) {
      const modeWords = running.mode === "tensor" ? "each layer split across the Macs" : "its layers split across the Macs";
      together.replaceChildren(
        el("h2", {}, "Working together"),
        el("p", { class: "muted" }, modelShort(running.name) + ", " + modeWords + "."),
        splitDiagram(running, live.nodes));
    } else {
      together.replaceChildren(
        el("h2", {}, "Working together"),
        el("p", { class: "muted" }, "Your Macs are connected. A model too big for one Mac can run across them; choose All Macs together in Chat."),
        connectionDiagram(reachable, live.nodes));
    }
  }

  function draw() {
    drawTogether();
    grid.replaceChildren(...macs().map(mac => {
      if (!mac.reachable) {
        return el("section", { class: "panel mac" }, el("h2", {}, el("span", { class: "mac-dot down" }), mac.fullName),
          el("p", {}, "Not reachable. Is it awake, connected by the Thunderbolt cable, and running Offivelle Cluster? (" + mac.error + ")"),
          cableWarning());
      }
      const hw = mac.node.hardware || {}, health = mac.node.health || {}, rdma = hw.rdma || {};
      const links = (hw.thunderbolt_ports || []).filter(p => p.connected).map(p => (p.peer_name || "a device") + " at " + p.speed_gbps + " Gb/s");
      const stores = (store.nodes[mac.index].models.stores || []).map(s => s.root + (s.status === "online" ? "" : " (" + s.status + ")"));
      return el("section", { class: "panel mac" },
        el("h2", {}, el("span", { class: "mac-dot on" }), mac.fullName, mac.self ? el("span", { class: "tag" }, "this Mac") : null),
        el("p", {}, (hw.chip || "") + ", macOS " + (hw.macos || "?")),
        mac.self ? cableWarning() : null,
        memoryBar(hw),
        liveBlock(mac),
        memoryList(mac),
        el("h3", {}, "Hardware and connections"),
        el("dl", { class: "facts-grid" },
          el("dt", {}, "Thunderbolt"), el("dd", {}, hw.thunderbolt_generation ? String(hw.thunderbolt_generation) : "unknown"),
          el("dt", {}, "Connected to"), el("dd", {}, links.join(", ") || "nothing"),
          mac.self ? null : el("dt", {}, "Cable speed"), mac.self ? null : el("dd", {}, linkSpeed(mac, draw)),
          el("dt", {}, "Fast link (RDMA)"), el("dd", {}, rdma.active_devices && rdma.active_devices.length
            ? plain("ok", "ok", hw.thunderbolt_generation === 4 ? "Active (Thunderbolt 4, unlocked)" : "Active")
            : rdma.capable ? plain("x", "ok", "Possible, not active")
            : hw.thunderbolt_generation === 4 ? [plain("x", "ok", "Can be unlocked"), " ",
                mac.node.self ? el("a", { class: "btn quiet small", href: "#/fastlink" }, "Set up") : null]
            : plain("critical", "ok", "Not possible")),
          el("dt", {}, "Heat"), el("dd", {}, plain(health.thermal, "normal")),
          el("dt", {}, "Memory pressure"), el("dd", {}, plain(health.memory_pressure, "normal"),
            health.memory_free_percent != null ? el("span", { class: "muted small" }, "  " + health.memory_free_percent + "% free") : null),
          el("dt", {}, "Swap in use"), el("dd", {}, swapText(mac)),
          el("dt", {}, "Model folders"), el("dd", {}, stores.join(", ") || "none")),
        rdma.summary ? el("p", { class: "small muted", style: "margin:14px 0 0" }, rdma.summary) : null);
    }), ...(store.loaded && macs().length === 1 ? [el("section", { class: "panel mac add-mac" },
      el("h2", {}, "Have another Mac?"),
      el("p", { class: "muted" }, "Join it with a Thunderbolt cable and Offivelle Cluster shares your models between them, and can run a model too big for one Mac across both."),
      el("a", { class: "btn", href: "#/setup" }, "Add a Mac"))] : []));
  }

  draw();
  const a = store.subscribe(draw), b = live.subscribe(draw);
  return () => { a(); b(); };
}
