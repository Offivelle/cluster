// Set up: what the one-line installer did, and the few steps only a person can choose:
// a first model, more Macs (one line each), and the fast link on a Thunderbolt 4 Mac.
import { el, get, post, toast, store, macs, shortName, refresh } from "/app.js";

const tag = (done, labelDone, labelTodo) =>
  el("span", { class: "tag " + (done ? "good" : "warn") }, done ? labelDone : (labelTodo || "to do"));

function copyLine(text) {
  const button = el("button", { class: "btn small", type: "button" }, "Copy");
  button.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(text); button.textContent = "Copied"; setTimeout(() => { button.textContent = "Copy"; }, 2000); }
    catch { toast("Select the line and copy it with Command-C.", true); }
  });
  return el("div", { class: "copy-line" }, el("div", { class: "code" }, text), button);
}

// Where each Mac stands on the fast link (RDMA), from the hardware every Mac reports.
function fastLinkOf(mac) {
  const hw = (mac.node && mac.node.hardware) || {};
  const rdma = hw.rdma || {};
  if (rdma.active_devices && rdma.active_devices.length) return "active";
  if (hw.thunderbolt_generation === 4) return "unlockable";
  if (hw.thunderbolt_generation === 5) return "ready";
  return "unknown";
}

export async function render(root) {
  let alive = true;
  let mine = null;
  let manualOpen = false;
  let installJob = null;
  const page = el("div", { class: "page" });
  root.append(page);

  async function loadState() {
    try { return (await get("/api/setup/state")); }
    catch { return { parts: {}, fresh: true }; }
  }

  function stepEl(title, done, labelDone, labelTodo, ...content) {
    return el("li", { class: "step" },
      el("div", { class: "step-head" }, el("h3", {}, title), tag(done, labelDone, labelTodo)),
      ...content);
  }

  async function draw() {
    const s = await loadState();
    if (!mine) { try { mine = await get("/api/setup/key"); } catch { mine = {}; } }
    if (!alive) return;
    const p = s.parts || {};
    const allDone = p.store && p.text_engine && p.model;

    const head = el("div", { class: "page-head" }, el("div", {},
      el("h1", {}, allDone ? "Offivelle Cluster is ready" : "Welcome to Offivelle Cluster"),
      el("p", {}, allDone
        ? "Everything essential is set up. Add more Macs or the fast link below, or head to Chat."
        : "Offivelle Cluster runs AI on your own Macs: chat, pictures, voice and documents, with nothing leaving your machines. A few quick steps and you're going.")));

    // 1. What is installed on this Mac (the installer does all of it).
    const engines = [["Chat and voice", p.text_engine], ["Pictures", p.images_engine],
                     ["Live readings", p.readings], ["GGUF models (llama.cpp)", p.llama_cpp],
                     ["Web, file, video and code tools", p.tools]];
    const missing = engines.filter(([, ok]) => !ok).length;
    // The install runs as a job on this Mac: its state survives redraws, and a failure is shown.
    const me = macs().find(m => m.self);
    const myJobs = (me && me.jobs) || [];
    const running = myJobs.find(j => j.kind === "engine" && j.status === "running");
    const failed = installJob && myJobs.find(j => j.id === installJob && j.status === "failed");
    if (installJob && myJobs.some(j => j.id === installJob && j.status === "done")) { installJob = null; toast("Installed."); }
    const installBtn = el("button", { class: "btn primary", type: "button", style: "align-self:flex-start", disabled: Boolean(running) },
      running ? "Installing…" : "Install what is missing");
    const engineNote = el("p", { class: "small muted" }, running
      ? "Installing " + running.name + ": this takes a few minutes (up to about 4 GB). You can keep using Offivelle Cluster."
      : failed ? "The install stopped: " + failed.error : "");
    if (failed) engineNote.style.color = "var(--rose)";
    installBtn.addEventListener("click", async () => {
      installBtn.disabled = true;
      engineNote.textContent = "Starting…";
      try {
        const r = await post("/api/setup/engine-install", { which: "all" });
        installJob = r.job && r.job.id;
        refresh();  // the page now checks this Mac's jobs every 1.5 s until the install ends
      } catch (err) { toast(err.message, true); installBtn.disabled = false; engineNote.textContent = ""; }
    });
    const engineStep = stepEl("On this Mac", !missing, "all installed", missing + " missing",
      el("div", { class: "engine-tags" }, ...engines.map(([name, ok]) => el("span", { class: "tag " + (ok ? "good" : "warn") }, name))),
      missing ? el("div", { class: "stack" }, installBtn, engineNote) : null);

    // 2. Model folder (the installer chooses ~/Models; changeable here).
    const folderField = el("input", { class: "field", type: "text", placeholder: "~/Models", style: "max-width:28rem" });
    const saveFolder = el("button", { class: "btn primary", type: "button" }, "Use this folder");
    saveFolder.addEventListener("click", async () => {
      saveFolder.disabled = true;
      try { const r = await post("/api/setup/store", { folder: folderField.value || "~/Models" });
            toast("Models will be kept in " + r.folder); draw(); }
      catch (err) { toast(err.message, true); saveFolder.disabled = false; }
    });
    const folderStep = stepEl("Where your models live", p.store, "chosen", "to do",
      el("p", { class: "small muted" }, "A folder on this Mac for the models you download. You can add more folders in Settings."),
      p.store ? null : el("div", { class: "row" }, folderField, saveFolder));

    // 3. A first model.
    const modelStep = stepEl("Your first model", p.model, "installed", "to do",
      el("p", { class: "small muted" }, "Pick a model to download. The Models page suggests ones that fit your Macs, with how fast each would run."),
      p.model ? null : el("a", { class: "btn primary", href: "#/models" }, "Choose a model"));

    page.replaceChildren(...[head, el("ol", { class: "steps" }, engineStep, folderStep, modelStep, macsStep(p), fastLinkStep()),
      allDone ? el("a", { class: "btn primary", href: "#/chat", style: "margin-top:8px" }, "Start chatting") : null].filter(Boolean));
  }

  // 4. More Macs: one line on the new Mac installs Offivelle Cluster there and joins it to this one.
  function macsStep(p) {
    const others = macs().filter(m => !m.self);
    const manual = el("details", { class: "small", open: manualOpen || null }, el("summary", {}, "Offivelle Cluster is already on the other Mac?"), manualJoin());
    manual.addEventListener("toggle", () => { manualOpen = manual.open; });
    return stepEl("More Macs (optional)", p.second_mac, others.length ? others.length + 1 + " Macs" : "connected", "optional",
      el("p", { class: "small muted" }, "Two or more Macs share their models, and can run a model too big for one Mac across them. " +
        "Connect them with a Thunderbolt cable first (Wi-Fi is never used between Macs)."),
      el("p", { class: "small", style: "margin:10px 0 6px" }, "On the other Mac, open Terminal (Applications, Utilities), paste this line and press Return. " +
        "It installs Offivelle Cluster there and joins it to " + (shortName(mine && mine.name) || "this Mac") + ":"),
      mine && mine.join_line ? copyLine(mine.join_line) : el("p", { class: "small muted" }, "…"),
      el("p", { class: "small muted" }, "The line holds this group's key: share it only with your own Macs. It takes a few minutes; the other Mac then appears on the Macs page."),
      manual);
  }

  function manualJoin() {
    const url = el("input", { class: "field", type: "text", placeholder: "http://Other-Mac.local:7420" });
    const key = el("input", { class: "field", type: "text", placeholder: "the key from the other Mac" });
    const join = el("button", { class: "btn", type: "button" }, "Connect to that Mac");
    join.addEventListener("click", async () => {
      join.disabled = true;
      try { await post("/api/setup/join", { url: url.value, key: key.value });
            toast("Connected. Your Macs can now share models and split big ones."); draw(); }
      catch (err) {
        // Already in a group of Macs: ask before replacing its key.
        if (/already connected/i.test(err.message) &&
            confirm("This Mac is already connected to other Macs. Replace that connection with the new one?")) {
          try { await post("/api/setup/join", { url: url.value, key: key.value, replace: true });
                toast("Connected to the new Mac."); draw(); return; }
          catch (e2) { toast(e2.message, true); }
        } else { toast(err.message, true); }
        join.disabled = false;
      }
    });
    return el("div", { class: "pair-cols", style: "margin-top:10px" },
      el("div", { class: "stack" }, el("h4", {}, "This Mac"),
        el("p", { class: "small muted", style: "margin:0" }, "On the other Mac's Set up page, type this address and key:"),
        el("div", { class: "code" }, (mine && mine.url) || "…"), el("div", { class: "code" }, (mine && mine.key) || "…")),
      el("div", { class: "stack" }, el("h4", {}, "Connect to another Mac"),
        el("p", { class: "small muted", style: "margin:0" }, "Enter the other Mac's address and key:"), url, key, join));
  }

  // 5. The fast link (RDMA), when a Mac could use it.
  function fastLinkStep() {
    const all = macs().filter(m => m.reachable);
    const states = all.map(m => ({ mac: m, state: fastLinkOf(m) }));
    const unlockable = states.filter(x => x.state === "unlockable");
    if (all.length < 2 && !unlockable.length) return null;
    const active = states.length >= 2 && states.every(x => x.state === "active");
    const lines = states.map(({ mac, state }) => el("div", { class: "item" },
      el("div", { class: "grow" }, el("div", {}, mac.fullName),
        el("div", { class: "small muted" }, {
          active: "Fast link active", ready: "Thunderbolt 5: ready by itself",
          unknown: "No Thunderbolt 4 or 5 reported",
          unlockable: "Thunderbolt 4: can be unlocked (experimental)" }[state])),
      state !== "unlockable" ? null : mac.self
        ? el("a", { class: "btn small primary", href: "#/fastlink" }, "Set it up")
        : el("span", { class: "small muted", style: "max-width:16rem" }, "Do this at that Mac: open Offivelle Cluster there (127.0.0.1:7420 in its browser), then Set up.")));
    return stepEl("Fast link between Macs (optional)", active, "active", unlockable.length ? "can be unlocked" : "optional",
      el("p", { class: "small muted" }, "A direct, very low-delay link over the Thunderbolt cable (RDMA). It helps big models split across Macs. " +
        "Apple allows it on Thunderbolt 5 Macs; Offivelle Cluster can unlock it on a Thunderbolt 4 Mac. That needs a one-time visit to the Mac's Recovery screen " +
        "and lowers that Mac's startup security, so do it on a Mac used mainly for AI. It is reversible."),
      all.length < 2 ? el("p", { class: "small muted" }, "It needs a second Mac on a Thunderbolt cable: add one above first.") : null,
      el("div", { class: "list" }, ...lines));
  }



  await draw();
  // Redraw as Macs join or the fast link turns on, but never while the person is typing.
  const unsubscribe = store.subscribe(() => { if (alive && !page.contains(document.activeElement)) draw(); });
  return () => { alive = false; unsubscribe(); };
}
