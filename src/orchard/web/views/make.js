// Make models: convert and shrink, or train on your own examples.
import { el, post, toast, store, library, refresh, duration, sparkline, splitName } from "/app.js";

const SAMPLE = [
  { prompt: "Write a one-line product description for: walnut desk organiser", completion: "Warm walnut, clean lines: a home for every pen, card and cable." },
  { prompt: "Write a one-line product description for: linen tea towel", completion: "Soft stonewashed linen that dries fast and only gets better with age." },
  { prompt: "Write a one-line product description for: ceramic pour-over set", completion: "Hand-glazed and slow by design, for the morning cup worth waiting for." },
].map(x => JSON.stringify(x)).join("\n") + "\n";

export async function render(root) {
  const source = el("input", { class: "field grow", placeholder: "Hugging Face link or a model on this Mac, e.g. Qwen/Qwen3-4B" });
  const bits = el("select", { class: "field", style: "width:auto" },
    el("option", { value: "4" }, "4 bits, smallest"), el("option", { value: "6" }, "6 bits"),
    el("option", { value: "8" }, "8 bits, closest to the original"), el("option", { value: "" }, "Keep full size"));
  const base = el("select", { class: "field", "aria-label": "Starting model" });
  const label = el("input", { class: "field", placeholder: "Name for the new model, e.g. my-writing-style" });
  const steps = el("input", { class: "field", type: "number", min: "10", max: "10000", value: "600", style: "width:110px", "aria-label": "Training steps" });
  const file = el("input", { type: "file", accept: ".jsonl,.json,.txt", hidden: true });
  const chosen = el("span", { class: "small muted" }, "No examples chosen");
  let examples = null;

  const running = el("section", {});
  const sampleLink = el("a", { href: URL.createObjectURL(new Blob([SAMPLE], { type: "application/jsonl" })), download: "examples-sample.jsonl" }, "a sample file");
  root.append(el("div", { class: "page" },
    el("div", { class: "page-head" }, el("div", {}, el("h1", {}, "Make models"),
      el("p", {}, "Turn any model into one your Macs can run, make it smaller, or teach it with your own examples."))),
    running,
    el("div", { class: "stack" },
      el("form", { class: "panel", onsubmit: convert },
        el("h2", {}, "Convert and shrink"),
        el("p", {}, "Converts a Hugging Face model to MLX, or shrinks one you have. 4 bits is about a quarter of the original size with a small loss in quality."),
        el("div", { class: "row" }, source, bits, el("button", { class: "btn primary", type: "submit" }, "Convert"))),
      el("form", { class: "panel", onsubmit: train },
        el("h2", {}, "Train on your examples"),
        el("p", {}, "A file with one example per line, such as {\"prompt\": \"…\", \"completion\": \"…\"} (see ", sampleLink,
          "). At least 10 examples; a few hundred is better. Takes minutes to hours and uses most of the Mac's memory; chat models step out meanwhile."),
        el("div", { class: "stack" },
          el("div", { class: "row" }, el("span", { class: "small muted", style: "width:120px" }, "Start from"), el("div", { class: "grow" }, base)),
          el("div", { class: "row" }, el("span", { class: "small muted", style: "width:120px" }, "New name"), el("div", { class: "grow" }, label)),
          el("div", { class: "row" }, el("span", { class: "small muted", style: "width:120px" }, "Steps"), steps,
            el("button", { class: "btn", type: "button", onclick: () => file.click() }, "Choose examples…"), chosen, file),
          el("div", {}, el("button", { class: "btn primary", type: "submit" }, "Train")))))));

  file.addEventListener("change", async () => {
    const f = file.files[0];
    if (!f) return;
    examples = await f.text();
    chosen.textContent = f.name + ": " + examples.split("\n").filter(l => l.trim()).length + " examples";
  });

  // ----- what is being made right now, and what was made recently -----
  function drawRunning() {
    const me = store.nodes.find(n => n.self);
    const jobs = ((me && me.jobs) || []).filter(j => j.kind === "convert" || j.kind === "train").slice(0, 6);
    if (!jobs.length) { running.replaceChildren(); return; }
    running.replaceChildren(el("h2", { class: "section-title", style: "margin-top:0" }, "Running and recent"),
      el("div", { class: "stack", style: "margin-bottom:28px" }, ...jobs.map(job)));
  }
  function job(j) {
    const [, name] = splitName(j.name);
    const live = j.status === "running";
    const elapsed = ((j.finished || Date.now() / 1000) - j.started);
    const train = j.kind === "train";
    const pct = train && j.steps ? Math.min(100, Math.round(100 * (j.step || 0) / j.steps)) : null;
    const bar = el("i");
    bar.style.width = (j.status === "done" ? 100 : pct || 0) + "%";
    const left = live && train && j.per_second && j.steps ? (j.steps - (j.step || 0)) / j.per_second : null;
    const losses = (j.losses || []).map(x => x[1]);
    const facts = [];
    if (live) facts.push((j.stage || "Starting") + (train && j.steps ? ", step " + (j.step || 0) + " of " + j.steps : ""));
    if (train && j.loss != null) facts.push("loss " + j.loss.toFixed(2) + (losses.length > 1 ? " (from " + losses[0].toFixed(2) + ")" : "") +
      (j.val_loss != null ? ", on unseen examples " + j.val_loss.toFixed(2) : ""));
    if (live && j.per_second) facts.push(j.per_second.toFixed(1) + " steps a second");
    if (left) facts.push(duration(left) + " left");
    if (j.peak_gb) facts.push(j.peak_gb.toFixed(1) + " GB of memory at most");
    facts.push(live ? "running for " + duration(elapsed) : (j.status === "done" ? "took " : "stopped after ") + duration(elapsed));
    const madeName = j.result && j.result.repo_id;
    return el("div", { class: "panel make-job" },
      el("div", { class: "row" }, el("div", { class: "grow" }, el("h2", { style: "margin:0" }, (train ? "Training " : "Converting ") + name)),
        el("span", { class: "tag " + (j.status === "done" ? "good" : j.status === "failed" ? "bad" : "warn") },
          j.status === "done" ? "Done" : j.status === "failed" ? "Failed" : pct != null ? pct + "%" : "Running")),
      j.status === "failed" ? el("p", { class: "small", style: "color:var(--rose);margin:8px 0 0" }, j.error) :
        el("div", { class: "bar" + (live && pct == null ? " sliding" : ""), style: "margin:10px 0" }, bar),
      losses.length > 1 ? el("div", { class: "chart loss" }, el("div", { class: "label" }, el("span", {}, "Loss: lower means it is learning your examples")),
        sparkline(losses, { cls: "", width: 300, height: 44, area: true })) : null,
      el("p", { class: "small muted", style: "margin:6px 0 0" }, facts.join(", ") + "."),
      j.status === "done" && madeName ? el("div", { class: "row", style: "margin-top:10px" },
        el("a", { class: "btn primary small", href: "#/chat", onclick: () => { try { localStorage.setItem("orchard.model", madeName); } catch (e) { /* ignore */ } } }, "Chat with it"),
        el("span", { class: "small muted mono" }, madeName)) : null);
  }

  function draw() {
    drawRunning();
    const me = store.nodes.findIndex(n => n.self);
    const names = library().filter(m => m.usable && m.format !== "gguf" && m.kind === "text" && !/embed/i.test(m.name) && m.places.has(me)).map(m => m.name);
    if (base.dataset.key === names.join("|")) return;
    base.dataset.key = names.join("|");
    base.replaceChildren(...(names.length ? names.map(n => el("option", { value: n }, n))
      : [el("option", { value: "" }, "No chat model on this Mac yet: get one from Models first")]));
  }

  async function convert(event) {
    event.preventDefault();
    try { await post("/api/convert", { source: source.value.trim(), bits: bits.value ? Number(bits.value) : null });
          toast("Converting. The new model appears under Models when it is done."); source.value = ""; refresh(); }
    catch (err) { toast("Could not convert: " + err.message, true); }
  }

  async function train(event) {
    event.preventDefault();
    if (!examples) { toast("Choose a file of examples first.", true); return; }
    try { await post("/api/train", { base: base.value, name: label.value.trim(), data: examples, iters: Number(steps.value) || 600 });
          toast("Training started. The new model appears under Models as trained/" + label.value.trim() + "."); refresh(); }
    catch (err) { toast("Could not start training: " + err.message, true); }
  }

  draw();
  return store.subscribe(draw);
}
