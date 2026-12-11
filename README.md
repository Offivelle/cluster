<p align="center"><img src="src/orchard/web/icons/icon-512.png" width="128" height="128" alt=""></p>
<h1 align="center">Offivelle Cluster</h1>
<p align="center"><b>Run AI privately on the Macs you already own: one Mac, or several linked by a cable working as one.</b></p>
<p align="center">
  <a href="https://offivelle.com/cluster.html">Website</a> ·
  <a href="#install">Install</a> ·
  <a href="docs/">Guides</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="https://github.com/Offivelle/bots">Offivelle Bots</a>
</p>

One page in your browser to install, manage and use local AI on all your Apple Silicon
Macs: one Mac or a group of them, from a Mac mini to several 512 GB Mac Studios. Built on
Apple's MLX. Everything runs on your own Macs; cloud AI is optional.

**New: the fast link (RDMA) on Thunderbolt 4 Macs.** Apple's low-delay link between Macs
officially needs Thunderbolt 5. Offivelle Cluster's experimental unlock makes it work on a
Thunderbolt 4 Mac too (shown working on an M2 Max Mac Studio, 2026-11-13). If you have an
older Mac Studio or MacBook Pro, you can join it to a newer Mac at full speed:
[how it works and how to do it](docs/tb4-rdma-unlock.md).

## Install

1. On the Mac, open **Terminal** (Applications, Utilities), paste this line and press Return:

   ```
   curl -fsSL https://offivelle.com/cluster/install.sh | sh
   ```

   In about a minute, without questions or a password, it installs Offivelle Cluster, starts it in
   the background, adds the robot to the menu bar and opens its **Set up** page in your browser.
   The download is small: the engines come later, when you choose them.
2. On the Set up page, choose what to install (chat, pictures, the models' tools) and pick a first
   model (Offivelle Cluster suggests ones that fit your Mac). An engine you skip installs itself the
   first time a model needs it. To install the chat engine (about 1.4 GB) or everything (about
   4 GB) straight away instead, add `-s -- --chat` or `-s -- --everything` after `sh`.
3. **More Macs:** connect them with a Thunderbolt cable. Set up shows one line to paste on
   each new Mac: it installs Offivelle Cluster there and joins it to your first Mac.
4. **Fast link on a Thunderbolt 4 Mac:** Set up offers it when it applies, and guides you
   through it step by step ([what it does and costs](docs/tb4-rdma-unlock.md)).

**Everyday use: the robot in the menu bar.** After installing, click the robot at the top of the
screen. It shows whether Offivelle Cluster is running (Start, Stop, Restart), your linked Macs and
their Thunderbolt link (**Measure link** shows its real speed and what would make it faster), the
models in memory (load or unload one) and which tools models may use. It opens at every login; the
full page is one click away.

**Updates install themselves.** Each Mac checks offivelle.com every few hours and installs a new
version at a quiet moment (never while a model is answering or a download runs). It installs only a
release signed with Offivelle's key. The menu bar has **Update to …** to do it at once, and a switch
to turn automatic updates off.

macOS asks whether Offivelle Cluster may **accept incoming connections** and **find devices on your
local network**. Click Allow for both, or your other Macs cannot reach this one.

Running the same line again also updates Offivelle Cluster. From a downloaded copy of this project, run
`sh install.sh` in its folder instead. To remove Offivelle Cluster: `cluster uninstall` (your models
are kept).

## What you need

- A Mac with Apple Silicon (M1 or later) and macOS 14 Sonoma or later. Intel Macs are not
  supported.
- Enough memory for the models you want: a 16 GB Mac runs small models; 24 GB or more for
  medium ones (the popular 7 to 14 billion parameter models).
- For more than one Mac: a Thunderbolt cable between them. Wi-Fi is never used between
  Macs, so your models and conversations stay on the cable.
- For the fast link (RDMA): Thunderbolt 5 on both Macs, or the
  [Thunderbolt 4 unlock](docs/tb4-rdma-unlock.md) on the older one.

## What it does

**Models**
- Every model on every Mac in one list, and which Mac has which.
- Install from a pasted Hugging Face link or a search inside the app, onto the Mac you choose.
- "Will it fit?": before downloading, which Macs can run a model and roughly how fast.
- Copy a model to another Mac with one click (about 1.3 GB/s over Thunderbolt), checked
  file by file with SHA-256.
- Finds models that LM Studio, Ollama, EXO and the Hugging Face cache downloaded.
- Convert any Hugging Face model to MLX and shrink it (3 to 8 bits); train a model on your
  own examples (LoRA, then merged into a new model).
- Delete, free memory, speed tests, update alerts, a report of space you can win back.
- Downloads survive a restart and continue where they stopped.

**Using models**
- Chat with any model from one place, whichever Mac it is on; compare up to three side by side.
- One private address for other apps, in both OpenAI and Claude API styles; requests go to
  the Mac that has the model, and are shared out when several Macs have it.
- Pictures from a description (Z-Image Turbo, FLUX.2 klein), and editing a photo with words;
  choose which Mac makes each picture, so two Macs can work on different pictures at once.
- Pictures in chat for models that can see; "read a scanned page".
- Chat with your documents (PDF, text, code), answered with sources, all on your Macs.
- Voice: speak instead of typing (Parakeet), and hear answers read aloud (Kokoro).
- Tools for the models, installed with Offivelle Cluster, all free and open source: web search; a real
  browser for pages that need JavaScript and reading a whole site (Crawl4AI, Playwright); any
  file, online or attached (MarkItDown: Word, Excel, PowerPoint, PDF); video transcripts
  (yt-dlp); a whole code project (Gitingest); and memory across chats, kept on your Mac. A
  site crawl follows each site's robots.txt unless you switch that off; sites that block AI
  with bot checks or CAPTCHAs stay blocked.
- Claude Code can hand coding work to your local models, and use the same tools (`cluster mcp`).
- Claude and OpenAI models with your own API keys (kept in the Keychain), and your own
  Claude Code / Codex subscription from the page, the way their rules allow.
- One model across several Macs (experimental), with RDMA between two Macs when they
  support it, and a live picture of which Mac holds which part. Three or more Macs are
  cabled in a loop; Offivelle Cluster finds which cable joins which Mac (not yet tested on real
  hardware with more than two). For each model, Offivelle Cluster says whether it is
  best on one Mac or needs several; [what splitting does and doesn't buy](docs/splitting.md).

**Around it**
- Each Mac's hardware detected: memory for models, Thunderbolt generation, RDMA, heat, memory pressure.
- Keys for apps and people, each with usage counts and a switch-off button.
- Saved chats encrypted with your password; encrypted backup and restore.
- Plan work for later (overnight); notifications on the Mac and, if you want, your phone (ntfy).
- Use it from anywhere through Tailscale; plug-ins; a menu-bar app to start, stop and update it.

## Set up a Mac, in more detail

On the Mac itself, logged in at its screen:

```
sh install.sh            # or: sh install.sh --models-folder /Volumes/BigDrive/Models
```

It installs [uv](https://docs.astral.sh/uv/) if needed, installs Offivelle Cluster, creates the
model folder and starts the background service and the menu-bar app; `--chat` or `--everything`
also installs engines. What it did is in `~/Library/Logs/Offivelle Cluster install.log`. It never
changes network settings and never needs an administrator password or Apple's developer tools: the
menu-bar app and the chat engine's pieces ship ready built (`scripts/build-parts.sh`).

## Join more Macs

Connect them with a Thunderbolt cable and set Offivelle Cluster up on each one. Then, on the **Set
up** page of one Mac, type the address and key shown on the other Mac's Set up page. Or in
Terminal:

```
cluster key                                      # on the first Mac: prints the cluster key
cluster join http://First-Mac.local:7420 <key>   # on each other Mac
```

Any number of Macs can join. The Macs page then shows them all, and a picture of them
working together when a model is split across them.

## Use it from other apps

- **Claude Code:** `claude mcp add --scope user offivelle-cluster -- cluster mcp`. Claude gets tools to
  list your local models, ask one, and delegate a coding task, plus Offivelle Cluster's web, crawl,
  video, code-project and memory tools. The local model never writes to your files; Claude
  reviews and applies.
- **Any OpenAI- or Claude-compatible app:** base URL `http://127.0.0.1:7420/v1` (OpenAI style)
  or `http://127.0.0.1:7420` (Claude style). No key is needed on the Mac itself.

## Works with Offivelle Bots

[Offivelle Bots](https://github.com/Offivelle/bots), its sister project, runs a team of AI
helpers on your computer. It can use Offivelle Cluster as their brain: choose it during
Bots' setup, and Bots finds Offivelle Cluster on your Mac, adds models through it, and by
default puts a model on whichever of your Macs has the most free memory.

## Optional extras

- **GGUF models** (LM Studio, Ollama): they run with llama.cpp. Open the model on the Models
  page and press **Install llama.cpp** on the Mac that has it: Offivelle Cluster fetches llama.cpp's
  official Mac build (about 17 MB, checked against its published checksum), no Homebrew or
  password needed. A llama.cpp already installed with Homebrew is used as is. Each GGUF model
  runs whole on one Mac (one at a time per Mac) and can be used from any of your Macs; it
  cannot be split across Macs.
- **SearXNG and Firecrawl** (need Docker Desktop, which Offivelle Cluster does not install): in
  Settings, Tools and connectors, Offivelle Cluster starts SearXNG for you (a private search engine,
  reachable only from the Mac), or uses a Firecrawl you run from its own guide for reading and
  crawling. Both are AGPL programs Offivelle Cluster only talks to; none of their code ships with it.
- **English voice for reading aloud:** Kokoro needs spaCy's small English model in the engine.
- **Access from anywhere:** pair your phone through Tailscale. Step by step: [Tailscale guide](docs/tailscale-guide.md), or Settings, Use from anywhere.
- **Menu-bar app:** the installer adds it; `cluster menubar` puts it back.
- **Cable speed:** `cluster link` measures each linked Mac (one stream and four at once, round trip)
  and warns, naming the network service, when a raised MTU does not cross the cable whole. The
  standard MTU of 1500 is right: 9000 measured no faster between two Macs.

## Safety

- Listens on the Mac itself and Thunderbolt cables only (and Tailscale, if you switch it on).
  Nothing on Wi-Fi or the internet can reach it.
- Other Macs need the cluster key; apps need their own key, which can only use the AI routes.
- Changes are accepted only from the dashboard's own address (no cross-site requests), and
  outside domain names are refused (no DNS rebinding).
- Cloud keys live in the Keychain; subscriptions are never stored, proxied or offered to
  other apps.
- Never changes network settings, never needs an administrator password.
- Found a security problem? Please report it privately: [SECURITY.md](SECURITY.md).

More: [features](docs/features.md) · [splitting models across Macs](docs/splitting.md) ·
[RDMA guide](docs/rdma-guide.md) · [Thunderbolt 4 unlock](docs/tb4-rdma-unlock.md) ·
[Tailscale guide](docs/tailscale-guide.md)

## Run it from the source

```
git clone https://github.com/Offivelle/cluster
cd cluster
sh install.sh                # installs this copy, as the one-line installer would
```

To work on it: `uv sync`, then `uv run cluster serve` (the page is at
http://127.0.0.1:7420) and `uv run pytest` for the tests.

## Contributing

Reports from other Macs are the most useful thing right now, especially the Thunderbolt 4
unlock on Macs other than an M2 Max Mac Studio. Please include the Mac model, the macOS
build, and what the Macs page says under "Fast link (RDMA)". For code changes, run
`uv run pytest` first. The web page has a few rules the tests enforce: no `innerHTML`, and
every screen built from DOM elements. How it works, and the contributor licence agreement:
[CONTRIBUTING.md](CONTRIBUTING.md).

## Thanks

Offivelle Cluster stands on [MLX](https://github.com/ml-explore/mlx) and
[mlx-lm](https://github.com/ml-explore/mlx-lm) from Apple, [mflux](https://github.com/filipstrand/mflux)
for pictures, and [uv](https://docs.astral.sh/uv/). The Thunderbolt 4 unlock builds on ideas
first published by [tb4-rdma-enabler](https://github.com/zhaofengli/tb4-rdma-enabler),
reverse-engineering notes from [tbaccel](https://github.com/phhusson/tbaccel), and the
Hellas AI Thunderbolt RDMA write-ups; details in the [unlock guide](docs/tb4-rdma-unlock.md#credits).

## Remove it

`cluster uninstall` removes the background service and engines and keeps your models and
settings; `cluster uninstall --all` also removes settings, keys and saved chats.

## Licence

Offivelle Cluster is free and open source under the GNU Affero General Public License,
version 3 ([AGPL-3.0-only](LICENSE)). You may use it, change it and share it. If you share a
changed copy, or let other people use a changed copy over a network, you must publish your
changes under the same licence.

For a company that wants to build it into a product without those terms, a commercial
licence is available: see [offivelle.com](https://offivelle.com/cluster.html).

Contributions are welcome. Before a first pull request is merged, you will be asked to sign
a short [contributor licence agreement](CLA.md) (CLA), so the project can keep offering both
licences.
