// A picture of your Macs working together: what part of the model each one holds, how busy
// it is, and the link between them. Not a screen of its own; the Macs and Chat screens use it.
import { size } from "/app.js";

const NS = "http://www.w3.org/2000/svg";
const TILES = 12;  // the model drawn as a row of layers

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value != null && value !== false) node.setAttribute(key, value);
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const short = name => (name || "Mac").replace(/^.*’s /, "");
const liveByName = (liveNodes, name) => (liveNodes || []).find(n => n.name === name) || null;

// What part of the model Mac `index` of `count` holds, as filled tiles.
function tilesFor(mode, index, count) {
  if (mode === "tensor") return { from: 0, to: TILES, half: true };  // a slice of every layer
  const each = TILES / count;
  return { from: Math.round(index * each), to: Math.round((index + 1) * each), half: false };
}

function holdsText(mode, index, count, sizeBytes) {
  // Short enough for the box; the tiles below show which layers.
  const part = sizeBytes ? ", about " + size(sizeBytes / count) : "";
  if (mode === "tensor") return (count === 2 ? "Half" : "A slice") + " of every layer" + part;
  if (count === 2) return (index === 0 ? "First" : "Second") + " half of layers" + part;
  return "Layers part " + (index + 1) + " of " + count + part;
}

/** The drawing: the Macs in a row, each linked to the next (the order the model's layers run
 * in). `boxes`: [{name, line, used, total, gpu, tiles}]; `link`: {label, kind, rate, flowing}. */
const BW = 236, BH = 168;

function drawBox(parts, b, x, y) {
    const bw = BW, h = BH;
    parts.push(svg("rect", { class: "box", x, y, width: bw, height: h, rx: 12 }));
    parts.push(svg("text", { class: "name", x: x + 16, y: y + 28 }, short(b.name)));
    parts.push(svg("text", { class: "muted", x: x + 16, y: y + 48 }, b.line || ""));
    // the model's layers, filled where this Mac holds them
    const tw = (bw - 32) / TILES;
    for (let t = 0; t < TILES; t++) {
      const on = b.tiles && t >= b.tiles.from && t < b.tiles.to;
      const th = on && b.tiles.half ? 9 : 18;
      parts.push(svg("rect", { class: "tile" + (on ? "" : " off"), x: x + 16 + t * tw + 1, y: y + 60 + (18 - th),
        width: Math.max(1, tw - 2), height: th, rx: 2 }));
    }
    // memory in use
    const share = b.total ? Math.min(1, b.used / b.total) : 0;
    parts.push(svg("text", { class: "muted", x: x + 16, y: y + 104 }, "Memory"));
    // Same units as the strip at the top of the page (what macOS shows for memory).
    parts.push(svg("text", { class: "muted", x: x + bw - 16, y: y + 104, "text-anchor": "end" },
      b.total ? (b.used / 2 ** 30).toFixed(1) + " of " + Math.round(b.total / 2 ** 30) + " GB" : "…"));
    parts.push(svg("rect", { class: "track", x: x + 16, y: y + 112, width: bw - 32, height: 6, rx: 3 }));
    parts.push(svg("rect", { class: "fill", x: x + 16, y: y + 112, width: (bw - 32) * share, height: 6, rx: 3 }));
    parts.push(svg("text", { class: "muted", x: x + 16, y: y + 146 }, "Graphics"));
    parts.push(svg("text", { class: "value", x: x + bw - 16, y: y + 146, "text-anchor": "end" },
      b.gpu == null ? "…" : Math.round(b.gpu) + "%"));
}

function wide(boxes, link) {
  const n = Math.max(1, boxes.length);
  const bw = BW, gap = 148, y = 14, h = BH, H = 196;
  const W = 20 + n * bw + (n - 1) * gap;
  const xs = boxes.map((_, i) => 10 + i * (bw + gap));
  const parts = [];
  boxes.forEach((b, i) => drawBox(parts, b, xs[i], y));
  // the links between neighbours
  const ly = y + h / 2;
  for (let i = 0; i + 1 < boxes.length; i++) {
    const lx1 = xs[i] + bw, lx2 = xs[i + 1], mid = (lx1 + lx2) / 2;
    parts.push(svg("line", { class: "link " + link.kind + (link.flowing ? " flowing" : ""), x1: lx1, y1: ly, x2: lx2, y2: ly }));
    parts.push(svg("text", { class: "link-label", x: mid, y: ly - 14, "text-anchor": "middle" }, link.label));
    parts.push(svg("text", { class: "link-rate", x: mid, y: ly + 24, "text-anchor": "middle" }, link.rate));
  }
  // With more than two Macs, keep the text readable and let the row scroll sideways.
  const style = n > 2 ? `max-width:${n * 380}px;min-width:${n * 200}px` : null;
  return svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": titleOf(boxes, link), class: "diagram wide", style },
    svg("title", {}, titleOf(boxes, link)), parts);
}

// Phones: the same picture stacked top to bottom, so the text stays a readable size.
function tall(boxes, link) {
  const gap = 86, x = 10, W = BW + 20;
  const ys = boxes.map((_, i) => 10 + i * (BH + gap));
  const H = 20 + boxes.length * BH + (boxes.length - 1) * gap;
  const parts = [];
  boxes.forEach((b, i) => drawBox(parts, b, x, ys[i]));
  for (let i = 0; i + 1 < boxes.length; i++) {
    const ly1 = ys[i] + BH, ly2 = ys[i + 1], lx = 54;
    parts.push(svg("line", { class: "link " + link.kind + (link.flowing ? " flowing" : ""), x1: lx, y1: ly1, x2: lx, y2: ly2 }));
    parts.push(svg("text", { class: "link-label", x: lx + 18, y: (ly1 + ly2) / 2 - 4 }, link.label));
    parts.push(svg("text", { class: "link-rate", x: lx + 18, y: (ly1 + ly2) / 2 + 14 }, link.rate));
  }
  return svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": titleOf(boxes, link), class: "diagram tall" },
    svg("title", {}, titleOf(boxes, link)), parts);
}

const titleOf = (boxes, link) => boxes.map(b => short(b.name)).join(", ") + ". " + link.label + ", " + link.rate;

/** Both layouts; the style sheet shows the one that fits the screen. */
function draw(boxes, link) {
  const pair = document.createElement("div");
  pair.className = "diagram-pair";
  pair.append(wide(boxes, link), tall(boxes, link));
  return pair;
}

function linkFor(backend, rate, flowing) {
  const rdma = backend === "jaccl" || backend === "rdma";
  return { label: rdma ? "Fast link (RDMA)" : "Thunderbolt cable", kind: rdma ? "rdma" : "cable",
           rate, flowing };
}

/** A model running across Macs. `info` comes from GET /api/split (rank 0); `liveNodes` from /api/live. */
export function splitDiagram(info, liveNodes) {
  const names = info.macs || [];
  let rate = 0, busy = false;
  const boxes = names.map((name, i) => {
    const n = liveByName(liveNodes, name);
    const now = (n && n.metrics && n.metrics.now) || {};
    const req = (n && n.requests) || {};
    rate = Math.max(rate, req.tokens_per_second_now || 0);
    busy = busy || (req.in_progress || 0) > 0;
    return { name, line: holdsText(info.mode, i, names.length, info.size_bytes),
             used: now.ram_used || 0, total: now.ram_total || (info.memory || [])[i] || 0,
             gpu: now.gpu_percent, tiles: tilesFor(info.mode, i, names.length) };
  });
  const words = rate ? Math.round(rate) + " tokens a second" : busy ? "Answering…" : "Waiting for a question";
  return draw(boxes, linkFor(info.backend, words, rate > 0 || busy));
}

/** Macs that are connected but not sharing a model right now. `macList` from macs().
 * The fast link is only used between exactly two Macs (as split.transport() decides). */
export function connectionDiagram(macList, liveNodes) {
  const all = macList.filter(m => m.reachable);
  const rdma = all.length === 2 && all.every(m => (((m.node || {}).hardware || {}).rdma || {}).active_devices?.length);
  const boxes = all.map(m => {
    const n = liveByName(liveNodes, m.fullName);
    const now = (n && n.metrics && n.metrics.now) || {};
    return { name: m.fullName, line: ((m.node || {}).hardware || {}).chip || "",
             used: now.ram_used || 0, total: now.ram_total || 0, gpu: now.gpu_percent, tiles: null };
  });
  return draw(boxes, linkFor(rdma ? "jaccl" : "ring", "Ready to share a model", false));
}
