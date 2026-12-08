// Fast link (RDMA) on a Thunderbolt 4 Mac: a guided, honest walk-through of the unlock.
// Offivelle Cluster does every step a program can (developer tools, checking Apple's kit, building and
// installing the helper, turning it on); the person does what only they can: the Apple
// download, the Recovery screens, a password in Terminal, and moving the cable. Each step is
// watched live and turns green by itself.
import { el, get, post, toast } from "/app.js";

const yes = "good", no = "warn";
const check = (state, labelYes, labelNo, labelUnknown) =>
  el("span", { class: "tag " + (state === true ? yes : state === false ? no : "") },
    state === true ? labelYes : state === false ? labelNo : (labelUnknown || "not checked here"));

async function inTerminal(step, what) {
  try { await post("/api/fastlink/run", { step }); toast("Terminal is opening: " + what); }
  catch (err) { toast(err.message, true); }
}

export async function render(root) {
  let alive = true;
  const page = el("div", { class: "page" });
  root.append(page);

  async function load() {
    try { return await get("/api/fastlink/status"); }
    catch { return null; }
  }

  const doc = text => el("p", { class: "small muted" }, text);
  const guide = () => el("p", { class: "small muted" }, "The full written guide, including the way out if the Mac will not start: ",
    el("a", { href: "/guide/fastlink", target: "_blank", rel: "noopener" }, "open the guide"), ".");
  const button = (text, onclick, cls = "btn small") => el("button", { class: cls, type: "button", onclick }, text);

  function draw(s) {
    if (!alive) return;
    const head = el("div", { class: "page-head" }, el("div", {},
      el("h1", {}, "Fast link (RDMA)"),
      doc("A direct, very low-delay link between two Macs over Thunderbolt. Apple allows it only on " +
          "Thunderbolt 5 Macs; Offivelle Cluster can unlock it on a Thunderbolt 4 Mac. Experimental, and reversible.")));

    if (!s) { page.replaceChildren(head, doc("Checking this Mac…")); return; }
    const p = s.parts || {};

    if (!s.applicable) {
      const msg = s.generation === 5
        ? (p.active ? "This Mac has Thunderbolt 5 and the fast link is active. Nothing to do."
                    : "This Mac has Thunderbolt 5: the fast link works without any unlock. It turns on when both Macs are connected with RDMA.")
        : s.generation == null ? "Checking this Mac's Thunderbolt ports…"
        : "The fast link needs a Thunderbolt Mac. This Mac does not report one.";
      page.replaceChildren(head, el("div", { class: "panel" }, doc(msg)));
      return;
    }

    if (s.stage === "active") {
      page.replaceChildren(head, el("div", { class: "panel" },
        el("p", {}, el("span", { class: "tag good" }, "Active"), "  The fast link is unlocked and running on this Thunderbolt 4 Mac."),
        doc("If it is not active after this Mac restarts: turn it on again, then move the cable to another port that had nothing plugged in since the restart."),
        el("div", { class: "row" },
          button("Turn it on again", () => inTerminal("activate", "type your password there, then move the cable.")),
          button("Undo the unlock", () => {
            if (confirm("Remove the unlock from this Mac? Terminal opens and asks for your password. Afterwards, restore Full Security in Recovery (see the guide)."))
              inTerminal("undo", "type your password there.");
          }, "btn small danger")),
        guide()));
      return;
    }

    const step = (title, status, ...content) => el("li", { class: "step" },
      el("div", { class: "step-head" }, el("h3", {}, title), status), ...content);
    const kitName = "Kernel Debug Kit" + (s.macos ? " for macOS " + s.macos : "") + (s.build ? " (build " + s.build + ")" : "");

    const steps = el("ol", { class: "steps" },
      step("Apple's developer tools", check(p.xcode, "installed", "needed"),
        doc("Offivelle Cluster uses them to build its small helper. macOS opens its own window: click Install (a few minutes)."),
        p.xcode ? null : el("div", { class: "row" }, button("Install them", async () => {
          try { await post("/api/fastlink/xcode", {}); toast("macOS is asking: click Install in its window."); }
          catch (err) { toast(err.message, true); }
        }, "btn small primary"))),
      step("Apple's Kernel Debug Kit", check(p.kit, "in Downloads", "needed"),
        doc("A free download from Apple (sign in with your Apple ID). Look for: " + kitName + ". " +
            "Leave the downloaded .dmg in Downloads: this step turns green by itself, and Offivelle Cluster checks the kit is signed by Apple before using it."),
        p.kit ? null : el("div", { class: "row" }, el("a", { class: "btn small primary", href: s.kit_url, target: "_blank", rel: "noopener" }, "Open Apple's download page"))),
      step("Lower startup security (at this Mac, in Recovery)", check(p.security_lowered, "done", "to do", "checked in the next step"),
        doc("About 10 minutes, with this Mac's screen and keyboard. It lets this Mac load Apple's driver, signed here. Only this Mac changes."),
        el("ol", { class: "small", style: "margin:6px 0 0 18px" },
          el("li", {}, "Shut down. Press and hold the power button until “Loading startup options” appears. Click Options, then Continue, and sign in."),
          el("li", {}, "Menu bar: Utilities, Startup Security Utility. Choose the disk, Security Policy, Reduced Security, and tick “Allow user management of kernel extensions from identified developers”. Click OK."),
          el("li", {}, "Menu bar: Utilities, Terminal. Type  csrutil enable --without kext  and press Return; answer y. If it is refused, stop and restart."),
          el("li", {}, "Apple menu, Restart. Then come back to this page."))),
      step("Check and install", check(p.installed, "installed", "to do"),
        doc("Terminal opens and Offivelle Cluster checks everything first (this Mac, Apple's kit, the Recovery step). If anything is not ready it stops and changes nothing. " +
            "Then it asks for your password and installs. If macOS says system software was blocked: System Settings, Privacy & Security, click Allow, then restart."),
        p.installed ? null : el("div", { class: "row" }, button("Check and install in Terminal", () => inTerminal("install", "type your password there when it asks."), "btn small primary"))),
      step("Turn it on", check(p.active, "on", p.installed ? "to do" : "after install"),
        doc("After the restart: Terminal asks for your password once more and gives this Mac's free Thunderbolt ports the memory setup Apple's driver expects."),
        p.installed && !p.active ? el("div", { class: "row" }, button("Turn it on in Terminal", () => inTerminal("activate", "type your password there."), "btn small primary")) : null),
      step("Move the cable", check(p.active, "active", "waiting"),
        doc("Plug the Thunderbolt cable into a different port on this Mac, one that had nothing plugged in since it started. " +
            "This page turns green the moment the fast link is active.")));

    page.replaceChildren(head,
      el("div", { class: "panel" },
        el("h3", {}, "What this does, and what it costs"),
        doc("It adds Apple's own RDMA driver (from Apple's Kernel Debug Kit) and a small Offivelle Cluster helper, so the fast link runs on this Thunderbolt 4 Mac. " +
            "It needs this Mac's startup security lowered: Apple Pay and some iPhone and iPad apps may stop working on it, so do this on a Mac used mainly for AI. " +
            "Only this Mac changes, it is reversible, and after a macOS update it has to be redone. Nothing leaves your Macs.")),
      steps, guide());
  }

  draw(await load());
  // Poll so the page reflects each step as the person completes it.
  const timer = setInterval(async () => { const s = await load(); if (alive) draw(s); }, 4000);
  return () => { alive = false; clearInterval(timer); };
}
