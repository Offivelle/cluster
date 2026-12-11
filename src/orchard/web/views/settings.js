// Settings: everything that is set up once, grouped in tabs.
import { el, get, post, toast, store, library, size, toBase64 } from "/app.js";

const TABS = [["apps", "Apps and keys"], ["tools", "Tools and connectors"], ["cloud", "Cloud AI"], ["notify", "Notifications"], ["later", "Do it later"],
              ["upkeep", "Upkeep"], ["backup", "Backup"], ["remote", "Use from anywhere"], ["plugins", "Plug-ins"]];
let tab = "apps";

export async function render(root) {
  try { const wanted = localStorage.getItem("orchard.settingsTab"); if (wanted) { tab = wanted; localStorage.removeItem("orchard.settingsTab"); } } catch (e) { /* ignore */ }
  const tabs = el("div", { class: "tabs", role: "tablist" });
  const body = el("div", { class: "stack" });
  root.append(el("div", { class: "page" },
    el("div", { class: "page-head" }, el("div", {}, el("h1", {}, "Settings"))), tabs, body));

  function drawTabs() {
    tabs.replaceChildren(...TABS.map(([key, name]) => el("button", { type: "button", role: "tab", "aria-selected": String(tab === key),
      onclick: () => { tab = key; drawTabs(); show(); } }, name)));
  }

  async function show() {
    body.replaceChildren();
    try { await PAGES[tab](body); } catch (err) { body.append(el("p", { class: "toast bad" }, err.message)); }
  }

  drawTabs();
  show();
}

const panel = (title, text, ...children) => el("section", { class: "panel" }, el("h2", {}, title), text ? el("p", {}, text) : null, ...children);
const code = text => el("div", { class: "code" }, text);
const clear = node => { node.replaceChildren(); return node; };

// Offivelle Cluster itself: the version here, and whether it installs new versions by itself.
const UPDATE_WORDS = {
  idle: "Looks for a new version a few minutes after the Mac starts, then every 6 hours.",
  checking: "Looking for a new version…", current: "This is the newest version.",
  updating: null, waiting: null, failed: null,
  source: "This copy runs from its project folder, so it is updated with git, not here.",
};

async function appUpdates() {
  const [u, settings] = await Promise.all([get("/api/update"), get("/api/settings")]);
  const section = panel("Offivelle Cluster updates", null);
  const draw = u => {
    const state = el("p", { class: "small" + (u.state === "failed" ? "" : " muted"), style: u.state === "failed" ? "color:var(--rose)" : null },
      u.message || UPDATE_WORDS[u.state] || "");
    const head = el("p", {}, "Version " + u.version + (u.latest && u.latest !== u.version ? ". Newest: " + u.latest + "." : "."));
    if (!settings.this_mac) {
      section.replaceChildren(el("h2", {}, "Offivelle Cluster updates"), head, state,
        el("p", { class: "small muted" }, "Updates are changed on the Mac itself."));
      return;
    }
    const box = el("input", { type: "checkbox", checked: u.auto, disabled: !u.can });
    box.addEventListener("change", async () => {
      try { draw(await post("/api/update", { auto: box.checked }));
            toast(box.checked ? "New versions install by themselves." : "New versions wait until you update."); }
      catch (err) { toast(err.message, true); box.checked = !box.checked; }
    });
    const now = el("button", { class: "btn", type: "button", disabled: !u.can || u.state === "updating" || u.state === "checking", onclick: async () => {
      now.disabled = true; state.textContent = "Looking for a new version…";
      try { draw(await post("/api/update/now", {})); } catch (err) { toast(err.message, true); now.disabled = false; }
    } }, "Update now");
    section.replaceChildren(el("h2", {}, "Offivelle Cluster updates"), head,
      el("label", { class: "row", style: "gap:10px;cursor:pointer" }, box,
        el("span", {}, "Install new versions by itself, when no model is busy")),
      el("p", { class: "small muted" }, "Only versions signed by Offivelle are installed. The service restarts for about a minute; models and settings stay."),
      el("div", { class: "row", style: "margin-top:8px" }, now), state);
  };
  draw(u);
  return section;
}

const PAGES = {
  async apps(body) {
    const [connect, settings, keys] = await Promise.all([get("/api/connect"), get("/api/settings"), get("/api/app-keys")]);
    const names = library().filter(m => m.usable && m.kind === "text" && !/embed/i.test(m.name)).map(m => m.name);
    const model = el("select", { class: "field", style: "max-width:420px" }, el("option", { value: "" }, "Not set"),
      ...names.map(n => el("option", { value: n }, n)));
    model.value = settings.code_model || "";
    model.addEventListener("change", async () => {
      try { await post("/api/settings", { code_model: model.value || null }); toast("Claude Code will use " + (model.value || "no default") + "."); }
      catch (err) { toast(err.message, true); }
    });
    const keyName = el("input", { class: "field grow", placeholder: "Who or what it is for, e.g. Cursor or My iPad" });
    const list = el("div", { class: "list" });
    const drawKeys = items => list.replaceChildren(...(items.length ? items.map(k => el("div", { class: "item" },
      el("div", { class: "grow" }, el("div", {}, k.name), el("div", { class: "small muted" },
        k.requests + " requests" + (k.last_used ? ", last used " + new Date(k.last_used * 1000).toLocaleString() : ", never used"))),
      el("button", { class: "btn small danger", type: "button", onclick: async () => {
        await post("/api/app-keys/revoke", { id: k.id }); drawKeys((await get("/api/app-keys")).keys); toast("Switched off.");
      } }, "Switch off"))) : [el("p", { class: "small muted" }, "No keys yet.")]));
    drawKeys(keys.keys);
    body.append(
      panel("Claude Code", "Lets Claude hand coding work to your local models. Run this once in Terminal, then start a new Claude Code session.",
        code(connect.claude_code_command),
        el("div", { class: "row", style: "margin-top:12px" }, el("span", { class: "small muted" }, "Model it uses when it does not name one"), model)),
      panel("Other apps", "Anything that works with ChatGPT's or Claude's API can use your models here. No key is needed on this Mac; use any model name from the Models screen.",
        el("div", { class: "stack" }, el("div", {}, el("div", { class: "small muted" }, "OpenAI style"), code(connect.openai_base_url)),
          el("div", {}, el("div", { class: "small muted" }, "Claude style"), code(connect.base_url)))),
      panel("Keys for apps and people", "Anything reaching Offivelle Cluster from another device needs a key. A key can chat and create, never manage models, and can be switched off at any time.",
        el("form", { class: "row", onsubmit: async e => {
          e.preventDefault();
          try { const r = await post("/api/app-keys", { name: keyName.value.trim() || "Unnamed" });
                keyName.value = ""; drawKeys((await get("/api/app-keys")).keys);
                list.prepend(el("div", { class: "item" }, el("div", { class: "grow" },
                  el("div", { class: "small" }, "Copy this key now; it is shown only once."), code(r.key)))); }
          catch (err) { toast(err.message, true); }
        } }, keyName, el("button", { class: "btn", type: "submit" }, "Create key")), list));
  },

  async cloud(body) {
    const status = await get("/api/cloud");
    const keyRow = (provider, label, placeholder) => {
      const field = el("input", { class: "field grow", type: "password", autocomplete: "off", placeholder });
      return el("form", { class: "stack", onsubmit: async e => {
        e.preventDefault();
        try { await post("/api/cloud-keys", { provider, key: field.value.trim() || null }); toast(field.value ? "Saved in the Keychain." : "Removed."); body.replaceChildren(); PAGES.cloud(body); }
        catch (err) { toast(err.message, true); }
      } }, el("div", { class: "row" }, el("strong", {}, label), status.keys[provider] ? el("span", { class: "tag good" }, "Key saved") : el("span", { class: "tag" }, "No key")),
        el("div", { class: "row" }, field, el("button", { class: "btn", type: "submit" }, "Save"),
          status.keys[provider] ? el("button", { class: "btn quiet danger", type: "button", onclick: async () => {
            await post("/api/cloud-keys", { provider, key: null }); toast("Removed."); body.replaceChildren(); PAGES.cloud(body);
          } }, "Remove") : null));
    };
    const subs = status.subscriptions || {};
    body.append(
      panel("Your API keys", "Kept in this Mac's Keychain, never in a file and never sent to your other Macs. Claude models then appear in Chat; for OpenAI, type a model such as openai/<name> in another app.",
        el("div", { class: "stack" }, keyRow("anthropic", "Anthropic", "sk-ant-…"), keyRow("openai", "OpenAI", "sk-…"))),
      panel("Your subscriptions", "Chat can ask the Claude Code or Codex app you installed and signed into yourself. It runs with no tools in an empty folder, so it can only answer. Your login is never read or shared, and this works only from this page.",
        el("div", { class: "row" }, el("span", { class: "tag " + (subs.claude ? "good" : "") }, subs.claude ? "Claude Code found" : "Claude Code not installed"),
          el("span", { class: "tag " + (subs.codex ? "good" : "") }, subs.codex ? "Codex found" : "Codex not installed"))));
  },

  async notify(body) {
    const settings = await get("/api/settings");
    const topic = el("input", { class: "field grow", placeholder: "Topic name you invent, e.g. my-cluster-7f3k", value: settings.ntfy_topic || "" });
    body.append(panel("Phone notifications", "Install the free ntfy app on your phone, subscribe to a topic name only you know, and enter it here. You get a short message when a download, copy, picture or training finishes or fails. This Mac always shows its own notification too.",
      el("form", { class: "row", onsubmit: async e => {
        e.preventDefault();
        try { await post("/api/settings", { ntfy_topic: topic.value.trim() || null }); toast(topic.value ? "Phone messages go to " + topic.value.trim() + "." : "Phone messages are off."); }
        catch (err) { toast(err.message, true); }
      } }, topic, el("button", { class: "btn", type: "submit" }, "Save"))));
  },

  async later(body) {
    const action = el("select", { class: "field", style: "width:auto" }, el("option", { value: "install" }, "Install a model"),
      el("option", { value: "convert" }, "Convert a model to 4 bits"), el("option", { value: "image" }, "Create a picture"));
    const what = el("input", { class: "field grow", placeholder: "Hugging Face link, or the picture's description" });
    const when = el("input", { class: "field", type: "datetime-local", style: "width:auto" });
    const list = el("div", { class: "list" });
    const draw = async () => {
      const { items } = await get("/api/schedule");
      list.replaceChildren(...(items.length ? items.map(i => el("div", { class: "item" },
        el("div", { class: "grow" }, el("div", {}, i.body.link || i.body.source || i.body.prompt),
          el("div", { class: "small muted" }, { install: "Install", convert: "Convert", image: "Picture" }[i.action] + " at " + new Date(i.at * 1000).toLocaleString())),
        el("button", { class: "btn small", type: "button", onclick: async () => { await post("/api/schedule/cancel", { id: i.id }); draw(); } }, "Cancel")))
        : [el("p", { class: "small muted" }, "Nothing planned.")]));
    };
    body.append(panel("Do it later", "Plan big downloads, conversions or pictures for the night. The Mac stays awake while it works.",
      el("form", { class: "row", onsubmit: async e => {
        e.preventDefault();
        if (!what.value.trim() || !when.value) { toast("Fill in what to do and when.", true); return; }
        const b = action.value === "install" ? { link: what.value.trim() } : action.value === "convert" ? { source: what.value.trim(), bits: 4 } : { prompt: what.value.trim() };
        try { await post("/api/schedule", { action: action.value, at: new Date(when.value).getTime() / 1000, body: b }); what.value = ""; toast("Planned."); draw(); }
        catch (err) { toast(err.message, true); }
      } }, action, what, when, el("button", { class: "btn", type: "submit" }, "Plan it")), list));
    draw();
  },

  async upkeep(body) {
    const updates = el("div", {});
    const space = el("div", {});
    body.append(await appUpdates(),
      panel("Model updates", "Checks Hugging Face for newer versions of the models you installed from there.",
        el("button", { class: "btn", type: "button", onclick: async e => {
          e.currentTarget.disabled = true; updates.replaceChildren(el("p", { class: "small muted" }, "Asking Hugging Face…"));
          try { const r = await get("/api/updates");
                updates.replaceChildren(r.updates.length ? el("div", { class: "list" }, ...r.updates.map(u => el("div", { class: "item" }, el("div", { class: "grow mono" }, u.name),
                  el("span", { class: "small muted" }, "Newer version available: delete it and install again")))) : el("p", { class: "small muted" }, "All " + r.checked + " are up to date.")); }
          catch (err) { updates.replaceChildren(el("p", { class: "small", style: "color:var(--rose)" }, err.message)); }
          e.currentTarget.disabled = false;
        } }, "Check now"), updates),
      panel("Space", "Models stored twice on this Mac, unfinished downloads and pictures.",
        el("button", { class: "btn", type: "button", onclick: async () => {
          const r = await get("/api/cleanup");
          space.replaceChildren(el("p", { class: "small" }, "Unfinished downloads: " + size(r.leftover_bytes) + ". Pictures made here: " + size(r.pictures_bytes) + "."),
            r.duplicates.length ? el("div", { class: "list" }, ...r.duplicates.map(d => el("div", { class: "item" }, el("div", { class: "grow" },
              el("div", { class: "mono" }, d.name), el("div", { class: "small muted" }, "Stored " + d.copies.length + " times: " + d.copies.map(c => c.source + " " + size(c.size_bytes)).join(", "))))))
              : el("p", { class: "small muted" }, "No model is stored twice."));
        } }, "Look"), space));
  },

  async backup(body) {
    const password = el("input", { class: "field grow", type: "password", placeholder: "Backup password, 6 characters or more", autocomplete: "new-password" });
    const file = el("input", { type: "file", hidden: true });
    file.addEventListener("change", async () => {
      const f = file.files[0];
      if (!f || !confirm("Restore " + f.name + "? This replaces this Mac's Offivelle Cluster settings, keys and saved chats.")) return;
      try { await post("/api/restore", { backup: toBase64(new Uint8Array(await f.arrayBuffer())), password: password.value }); toast("Restored. Reload the page."); }
      catch (err) { toast("Could not restore: " + err.message, true); }
      file.value = "";
    });
    body.append(panel("Backup", "One file with your settings, keys, saved chats, document index and planned work, encrypted with a password. Models are not included; they can be downloaded again.",
      el("div", { class: "row" }, password,
        el("button", { class: "btn primary", type: "button", onclick: async () => {
          try { const r = await post("/api/backup", { password: password.value });
                const a = el("a", { href: URL.createObjectURL(new Blob([Uint8Array.from(atob(r.backup), c => c.charCodeAt(0))])),
                                    download: "orchard-backup-" + new Date().toISOString().slice(0, 10) + ".orchard" });
                document.body.append(a); a.click(); a.remove(); toast("Backup saved. Without the password it cannot be opened."); }
          catch (err) { toast(err.message, true); }
        } }, "Download backup"),
        el("button", { class: "btn", type: "button", onclick: () => file.click() }, "Restore from file…"), file)));
  },

  async remote(body) {
    const settings = await get("/api/settings");
    const port = settings.port || 7420;
    const address = (settings.tailscale || [])[0];
    const installed = settings.tailscale_installed || Boolean(address);
    const ext = (href, text) => el("a", { href, target: "_blank", rel: "noopener" }, text);
    const state = (ok, yes, no) => el("span", { class: "tag " + (ok ? "good" : "warn") }, ok ? yes : no);
    const step = (title, status, ...content) => el("li", { class: "step" },
      el("div", { class: "step-head" }, el("h3", {}, title), status), ...content);

    body.append(panel("Use Offivelle Cluster from your phone, anywhere",
      "Tailscale is a free app that links your own devices into a private network, encrypted end to end. " +
      "With it, your phone reaches this Mac from home, work or mobile data, and nobody else can. Offivelle Cluster never opens to Wi-Fi or the internet. " +
      "It takes about five minutes, once."));

    if (!settings.this_mac) {
      body.append(panel("Set this up on the Mac", "Pairing and remote access are managed on the Mac itself, in this same tab."));
      return;
    }

    const box = el("input", { type: "checkbox", checked: settings.remote_access });
    box.addEventListener("change", async () => {
      try { await post("/api/settings", { remote_access: box.checked });
            toast(box.checked ? "Switched on. Offivelle Cluster is restarting; this page reloads in a few seconds." : "Switched off. Offivelle Cluster is restarting.");
            setTimeout(() => location.reload(), 5000); }
      catch (err) { toast(err.message, true); box.checked = !box.checked; }
    });

    const pairBox = el("div", { class: "stack" });
    const ready = Boolean(address) && settings.remote_access;
    const pairBtn = el("button", { class: "btn primary", type: "button", disabled: !ready, onclick: makeCode }, "Pair a phone or computer");
    let timer = null;
    async function makeCode() {
      clearInterval(timer);
      pairBtn.disabled = true;
      try {
        const r = await post("/api/pair", {});
        const left = el("span", { class: "muted" });
        const ends = Date.now() + r.expires_in * 1000;
        const tick = () => {
          const s = Math.max(0, Math.round((ends - Date.now()) / 1000));
          left.textContent = s ? "Works once, for " + Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") + " more." : "This code has run out. Make a new one.";
          if (!s) { clearInterval(timer); pairBox.querySelector("img")?.classList.add("spent"); }
        };
        tick(); timer = setInterval(tick, 1000);
        pairBox.replaceChildren(el("div", { class: "pair" },
          el("img", { src: r.qr, alt: "Pairing code for " + r.link, width: "220", height: "220" }),
          el("div", { class: "stack" },
            el("p", { style: "margin:0" }, "On the phone, open the Camera, point it at the code, and tap the link that appears. Offivelle Cluster opens on the phone, already signed in."),
            el("p", { class: "small muted", style: "margin:0" }, "On a computer, or if the camera does not offer a link, type this address into its browser:"),
            el("div", { class: "code" }, r.link), left)));
      } catch (err) { toast(err.message, true); }
      pairBtn.disabled = !ready;
      drawDevices();
    }

    const deviceList = el("div", { class: "list" });
    async function drawDevices() {
      let list = [];
      try { list = (await get("/api/devices")).devices; } catch (err) { /* shown empty */ }
      const when = t => new Date(t * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
      deviceList.replaceChildren(...(list.length ? list.map(d => el("div", { class: "item" },
        el("div", { class: "grow" }, el("div", {}, d.name), el("div", { class: "small muted" }, "Paired " + when(d.created) + ", last used " + when(d.last_seen))),
        el("button", { class: "btn small danger", type: "button", onclick: async () => {
          if (!confirm("Remove " + d.name + "? It stops working at once; you can pair it again later.")) return;
          try { await post("/api/devices/remove", { id: d.id }); toast(d.name + " removed."); drawDevices(); }
          catch (err) { toast(err.message, true); }
        } }, "Remove"))) : [el("p", { class: "small muted", style: "margin:0" }, "No phone or computer is paired yet.")]));
    }

    body.append(el("section", { class: "panel" }, el("h2", {}, "Set it up"),
      el("ol", { class: "steps" },
        step("Install Tailscale on this Mac", state(installed, "Installed", "Not installed"),
          el("p", {}, "Download it from ", ext("https://tailscale.com/download/mac", "tailscale.com/download/mac"),
            " or the Mac App Store, and open it. A Tailscale icon appears in the menu bar at the top of the screen. If macOS asks to allow a VPN configuration or a system extension, allow it.")),
        step("Sign in on this Mac", state(Boolean(address), "Signed in", "Not signed in"),
          el("p", {}, "Click the Tailscale icon in the menu bar and choose Log in. Sign in with Google, Apple, Microsoft or GitHub. ",
            "Remember which account: the phone must use the same one."),
          address ? el("p", { class: "small muted" }, "This Mac's Tailscale address is ", el("span", { class: "mono" }, address), ". It stays the same.") :
            el("button", { class: "btn small", type: "button", onclick: () => PAGES.remote(clear(body)) }, "Check again")),
        step("Install Tailscale on your phone", el("span", { class: "tag" }, "On the phone"),
          el("p", {}, "iPhone or iPad: ", ext("https://apps.apple.com/app/tailscale/id1470499037", "App Store"),
            ". Android: ", ext("https://play.google.com/store/apps/details?id=com.tailscale.ipn", "Google Play"),
            ". Open it, sign in with the same account as the Mac, and allow it to add a VPN configuration. ",
            "Turn its switch on; it shows Connected, and this Mac appears in its list of devices.")),
        step("Let Offivelle Cluster answer through Tailscale", state(settings.remote_access, "On", "Off"),
          el("label", { class: "check" }, box, "Use from anywhere"),
          el("p", { class: "small muted" }, "Offivelle Cluster then also listens on this Mac's Tailscale address. It still never listens on Wi-Fi.")),
        step("Pair your phone", null,
          el("p", {}, "Each phone or computer is paired once and gets its own key. The key only works through Tailscale, and you can remove it here at any time."),
          el("div", { class: "row" }, pairBtn, ready ? null : el("span", { class: "small muted" }, "Finish the steps above first.")),
          pairBox),
        step("Put Offivelle Cluster on the phone's home screen", el("span", { class: "tag" }, "Optional"),
          el("p", {}, "iPhone: in Safari, tap Share, then Add to Home Screen. Android: in Chrome, tap the ⋮ menu, then Add to Home screen. ",
            "The icon opens Offivelle Cluster like an app.")))));

    body.append(panel("Paired phones and computers", null, deviceList));
    drawDevices();

    const faq = (q, ...a) => el("details", { class: "faq" }, el("summary", {}, q), ...a.map(t => el("p", {}, t)));
    body.append(el("section", { class: "panel" }, el("h2", {}, "If something does not work"),
      faq("The phone cannot open the page, or it loads forever",
        "Open Tailscale on the phone: its switch must be on and it must say Connected.",
        "Both devices must be signed in to the same Tailscale account. This Mac should be listed in the phone's Tailscale app.",
        "This Mac must be awake. A Mac that sleeps drops off the network. In System Settings, Energy (or Battery, Options), turn on Prevent automatic sleeping when the display is off.",
        "Check step 4 above is on, and that the address on the phone starts with http:// (not https://)."),
      faq("The phone says: This device is not paired yet",
        "Make a new pairing code in step 5 and scan it. If you added Offivelle Cluster to the home screen before pairing, delete that icon, pair in the browser, then add it again."),
      faq("The phone says: This pairing link no longer works",
        "Each code works once, for ten minutes. Press Pair a phone or computer again for a fresh one."),
      faq("I lost a phone, or gave it away",
        "Remove it in Paired phones and computers above; its key stops working at once.",
        "Also remove it from your Tailscale account at login.tailscale.com, under Machines."),
      faq("I want other apps on my laptop to use my models from anywhere",
        "Apps that are not a browser use an app key: make one in Apps and keys. Their address is http://" + (address || "100.x.y.z") + ":" + port + "/v1, with the key as the API key."),
      faq("Is this safe?",
        "Everything between your devices is encrypted by Tailscale. Offivelle Cluster answers only devices you paired, and only through Tailscale; it never listens on Wi-Fi or the internet.",
        "Pairing, removing devices and switching this on or off can only be done here on the Mac. To stop it entirely, switch off step 4.")));
  },

  async tools(body) {
    let t = await get("/api/tools");
    const save = async change => {
      try { t = await post("/api/tools", change); toast("Saved."); }
      catch (err) { toast(err.message, true); }
      body.replaceChildren(); PAGES.tools(body);
    };
    const switchRow = (key, title, text) => el("label", { class: "tool-option" },
      el("input", { type: "checkbox", checked: t[key], onchange: e => save({ [key]: e.target.checked }) }),
      el("span", {}, el("b", {}, title), el("span", { class: "meta" }, text)));
    body.append(panel("What chat models may use",
      "Switch a tool on here to offer it in Chat, under the message box. Each answer then shows which tools it used.",
      switchRow("web", "Web search and pages", "Searches the web with ddgs, an open-source library that asks several search engines at once, no account needed. Pages are read as text; Offivelle Cluster never opens pages on this Mac or your home network. Also turns the reading tools below on or off together."),
      switchRow("documents", "Your documents", "Looks things up in your Documents collections on this Mac."),
      switchRow("python", "Run Python", "Lets the model write and run small Python programs for maths and data. They run in macOS's own sandbox: no internet, no access to your files, 30 seconds at most."),
      switchRow("mcp", "Connectors", "Outside tools through MCP, the standard Claude uses too. Add them below."),
      switchRow("memory", "Memory across chats", "When you ask a model to remember something, it is saved on this Mac and every later chat starts with it. You can see and remove each fact below.")));

    // The extra tools Offivelle Cluster installs: each free and open source, in its own folder on this Mac.
    let k = null;
    try { k = await get("/api/tools/kits"); } catch { /* shown as unknown */ }
    const kitNote = el("p", { class: "small muted" }, "");
    const kitRow = (key, title, text) => {
      const kit = k && k.kits[key];
      const installBtn = kit && !kit.installed ? el("button", { class: "btn small primary", type: "button", onclick: async e => {
        const btn = e.currentTarget;
        btn.disabled = true; kitNote.style.color = ""; kitNote.textContent = "Installing " + kit.label + " (" + kit.size + ")… you can keep using Offivelle Cluster.";
        try {
          const { job } = await post("/api/tools/kits/install", { which: key });
          for (;;) {  // follow the install, then show the result
            await new Promise(r => setTimeout(r, 3000));
            const now = ((await get("/api/jobs").catch(() => null)) || { jobs: [] }).jobs.find(j => j.id === job.id);
            if (!now || now.status === "running") { if (!body.isConnected) return; continue; }
            if (now.status === "failed") { kitNote.textContent = "Not installed: " + now.error; kitNote.style.color = "var(--rose)"; btn.disabled = false; return; }
            toast("Installed."); body.replaceChildren(); PAGES.tools(body); return;
          }
        } catch (err) { toast(err.message, true); btn.disabled = false; kitNote.textContent = ""; }
      } }, "Install") : null;
      return el("div", { class: "item" },
        el("label", { class: "tool-option grow", style: "margin:0" },
          el("input", { type: "checkbox", checked: t[key], onchange: e => save({ [key]: e.target.checked }) }),
          el("span", {}, el("b", {}, title), el("span", { class: "meta" }, text + (kit ? " " + kit.what : "")))),
        kit ? el("span", { class: "tag " + (kit.installed ? "good" : "warn") }, kit.installed ? "installed" : "not installed") : null,
        installBtn);
    };
    body.append(panel("Reading the web, files, videos and code",
      "Free, open-source tools Offivelle Cluster installs for its models (Set up installs them all). They are offered in Chat when the Web button is on, and to Claude Code and other apps through Offivelle Cluster's MCP connection.",
      el("div", { class: "list" },
        kitRow("browser", "Real browser and site crawl", "Opens pages that need JavaScript, and reads a whole site by following its links."),
        kitRow("files", "Read any file", "Word, Excel, PowerPoint and more: online documents, and files you attach in Chat or Documents."),
        kitRow("video", "Video transcripts", "What is said in a YouTube or other video, from its captions."),
        kitRow("code", "Read a code project", "A GitHub, GitLab or Codeberg project's files and code.")),
      kitNote,
      el("label", { class: "tool-option", style: "margin-top:10px" },
        el("input", { type: "checkbox", checked: t.obey_robots, onchange: e => save({ obey_robots: e.target.checked }) }),
        el("span", {}, el("b", {}, "Follow each site's rules when crawling"),
          el("span", { class: "meta" }, "A whole-site crawl skips pages the site asks robots not to read (its robots.txt). Reading one page you asked for works like a normal visit. Sites that block AI with bot checks or CAPTCHAs stay blocked: Offivelle Cluster never gets around those.")))));

    // Memory: every fact, with a way to remove it.
    let facts = [];
    try { facts = (await get("/api/memory")).facts; } catch { /* only on the Mac itself */ }
    const forget = async id => { try { await post("/api/memory", { forget: id }); toast("Forgotten."); } catch (err) { toast(err.message, true); }
                                 body.replaceChildren(); PAGES.tools(body); };
    const factField = el("input", { class: "field", placeholder: "Add a fact, e.g. I prefer short answers" });
    body.append(panel("What models remember",
      "Each chat starts with these facts. Models add to them when you ask them to remember something.",
      facts.length ? el("div", { class: "list" }, ...facts.map(f => el("div", { class: "item" },
        el("div", { class: "grow" }, f.text), el("button", { class: "btn small", type: "button", onclick: () => forget(f.id) }, "Forget"))))
        : el("p", { class: "small muted", style: "margin:0" }, "Nothing remembered yet."),
      el("div", { class: "row", style: "margin-top:10px" }, el("div", { class: "grow" }, factField),
        el("button", { class: "btn", type: "button", onclick: async () => {
          try { await post("/api/memory", { text: factField.value }); } catch (err) { toast(err.message, true); return; }
          body.replaceChildren(); PAGES.tools(body);
        } }, "Add"))));

    // Optional add-ons in Docker.
    const docker = k ? k.docker : "missing";
    const searx = el("input", { class: "field", placeholder: "Leave empty to use ddgs, for example http://localhost:8888", value: t.searxng_url || "" });
    const searxBtn = el("button", { class: "btn small primary", type: "button", onclick: async e => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try { await post("/api/addons/searxng", { on: true }); toast("Starting SearXNG in Docker; the first time downloads it (about 200 MB)."); }
      catch (err) { toast(err.message, true); btn.disabled = false; }
    } }, "Start SearXNG in Docker");
    const firecrawl = el("input", { class: "field", placeholder: "for example http://localhost:3002", value: t.firecrawl_url || "" });
    body.append(panel("Add-ons for people with Docker (optional)",
      docker === "running" ? "Docker is running on this Mac." : docker === "stopped"
        ? "Docker is installed but not running: open Docker Desktop to use these." : "These need Docker Desktop, which Offivelle Cluster does not install. Everything above works without them.",
      el("h3", { style: "font:600 14px var(--ui);margin:6px 0 4px" }, "SearXNG: your own search engine"),
      el("p", { class: "small muted", style: "margin:0 0 8px" }, "Searches 70+ engines from this Mac, never rate-limited. Offivelle Cluster can start it for you, reachable only from this Mac."),
      el("div", { class: "row" }, docker === "running" && !t.searxng_url ? searxBtn : null,
        t.searxng_url ? el("button", { class: "btn small", type: "button", onclick: async () => {
          try { await post("/api/addons/searxng", { on: false }); } catch (err) { toast(err.message, true); }
          t = await get("/api/tools"); body.replaceChildren(); PAGES.tools(body);
        } }, "Stop using SearXNG") : null),
      el("div", { class: "row", style: "margin-top:8px" }, el("div", { class: "grow" }, searx),
        el("button", { class: "btn", type: "button", onclick: () => save({ searxng_url: searx.value.trim() || null }) }, "Save")),
      el("h3", { style: "font:600 14px var(--ui);margin:16px 0 4px" }, "Firecrawl: a crawler service"),
      el("p", { class: "small muted", style: "margin:0 0 8px" }, "If you run Firecrawl yourself (",
        el("a", { href: (k && k.firecrawl_guide) || "https://docs.firecrawl.dev/contributing/self-host", target: "_blank", rel: "noopener" }, "its self-host guide"),
        "), enter its address and Offivelle Cluster uses it in place of its own browser for reading and crawling."),
      el("div", { class: "row" }, el("div", { class: "grow" }, firecrawl),
        el("button", { class: "btn", type: "button", onclick: () => save({ firecrawl_url: firecrawl.value.trim() || null }) }, "Save"))));

    const list = el("div", { class: "list" });
    for (const server of t.mcp_servers) {
      const found = el("div", { class: "small muted" });
      list.append(el("div", { class: "item" },
        el("div", { class: "grow" }, el("div", {}, server.name, server.enabled ? null : el("span", { class: "tag", style: "margin-left:8px" }, "Off")),
          el("div", { class: "small muted mono" }, server.command || server.url),
          Object.keys(server.env || {}).length ? el("div", { class: "small muted" }, "Settings kept on this Mac: " + Object.keys(server.env).join(", ")) : null, found),
        el("button", { class: "btn small", type: "button", onclick: async e => {
          const btn = e.currentTarget;  // gone from the event once it has been handled
          btn.disabled = true; found.textContent = "Starting it…"; found.style.color = "";
          try { const r = await post("/api/tools/check", { name: server.name });
                found.textContent = r.tools.length ? "Works. Offers: " + r.tools.map(x => x.name).join(", ") : "Works, but offers no tools."; }
          catch (err) { found.textContent = err.message; found.style.color = "var(--rose)"; }
          btn.disabled = false;
        } }, "Check"),
        el("button", { class: "btn small", type: "button", onclick: () => save({ mcp_servers: t.mcp_servers.map(x => x.name === server.name ? { ...x, enabled: !x.enabled } : x) }) },
          server.enabled ? "Switch off" : "Switch on"),
        el("button", { class: "btn small danger", type: "button", onclick: () => {
          if (confirm("Remove the connector " + server.name + "?")) save({ mcp_servers: t.mcp_servers.filter(x => x.name !== server.name) });
        } }, "Remove")));
    }
    if (!t.mcp_servers.length) list.append(el("p", { class: "small muted", style: "margin:0" }, "No connectors yet."));

    const name = el("input", { class: "field", placeholder: "Short name, e.g. files" });
    const target = el("input", { class: "field mono", placeholder: "Command, e.g. npx -y @modelcontextprotocol/server-filesystem ~/Documents, or a link" });
    const env = el("textarea", { class: "field mono", rows: "2", placeholder: "Settings it needs, one per line, e.g. GITHUB_TOKEN=…" });
    const examples = [
      ["files", "npx -y @modelcontextprotocol/server-filesystem ~/Documents", "Read and write files in one folder (needs Node.js)."],
      ["memory", "npx -y @modelcontextprotocol/server-memory", "A notebook the model keeps between chats."],
      ["time", "uvx mcp-server-time", "Current time in any time zone."],
    ];
    body.append(panel("Connectors (MCP)",
      "A connector is a small program or a web link that gives models new tools: your files, GitHub, Notion, calendars and many more. Most are listed at github.com/modelcontextprotocol/servers. A connector runs with your permissions, so add only ones you trust.",
      list,
      el("h3", { style: "font:600 14px var(--ui);margin:18px 0 8px" }, "Add a connector"),
      el("div", { class: "stack" }, name, target, env,
        el("div", { class: "row" }, el("button", { class: "btn primary", type: "button", onclick: () => {
          const value = target.value.trim();
          const vars = Object.fromEntries(env.value.split("\n").map(l => l.trim()).filter(l => l.includes("=")).map(l => [l.slice(0, l.indexOf("=")).trim(), l.slice(l.indexOf("=") + 1).trim()]));
          save({ mcp_servers: [...t.mcp_servers, { name: name.value.trim(), ...(/^https?:\/\//.test(value) ? { url: value } : { command: value }), env: vars, enabled: true }] });
        } }, "Add"))),
      el("p", { class: "small muted", style: "margin:14px 0 6px" }, "Examples, click to fill in:"),
      el("div", { class: "list" }, ...examples.map(([n, c, d]) => el("button", { class: "item example", type: "button",
        onclick: () => { name.value = n; target.value = c; target.focus(); } },
        el("div", { class: "grow" }, el("div", { class: "mono small" }, c), el("div", { class: "small muted" }, d)))))));
  },

  async plugins(body) {
    const { plugins } = await get("/api/plugins");
    body.append(panel("Plug-ins", "Python packages that add features to Offivelle Cluster. Install one into Offivelle Cluster's environment and restart Offivelle Cluster.",
      plugins.length ? el("div", { class: "list" }, ...plugins.map(p => el("div", { class: "item" },
        el("div", { class: "grow" }, el("div", {}, p.name), p.error ? el("div", { class: "small", style: "color:var(--rose)" }, p.error) : el("div", { class: "small muted mono" }, p.value)),
        el("span", { class: "tag " + (p.loaded ? "good" : "bad") }, p.loaded ? "On" : "Failed"))))
        : el("p", { class: "small muted" }, "None installed.")));
  },
};
