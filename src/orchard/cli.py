"""The ``orchard`` command."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx

from orchard import config
from orchard.node.identity import local_url
from orchard.peers.address import route
from orchard.store import scanner
from orchard.store.scanner import FoundModel, Locations, ScanResult
from orchard.store.serialize import scan_to_dict

SOURCE_LABELS = {
    "hf-cache": "Hugging Face cache",
    "lmstudio": "LM Studio",
    "exo": "EXO",
    "ollama": "Ollama",
}


def human_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.1f} TB"


def _print_models(models) -> None:
    width = max(len(m.name) for m in models)
    for m in models:
        status = "ready" if m.usable else f"listed only: {m.reason}"
        print(f"  {m.name:<{width}}  {human_size(m.size_bytes):>9}  {status}")


def _print_scan(result: ScanResult) -> None:
    for store in result.stores:
        print(f"Store {store.root}  [{store.status}]")
        if store.models:
            _print_models(store.models)
    by_source: dict[str, list[FoundModel]] = {}
    for m in result.foreign:
        by_source.setdefault(m.source, []).append(m)
    for source, models in by_source.items():
        print(f"{SOURCE_LABELS.get(source, source)}")
        _print_models(models)
    if not result.foreign and not any(store.models for store in result.stores):
        print("No models found on this Mac.")


def cmd_scan(args: argparse.Namespace) -> int:
    stores = tuple(Path(s) for s in config.load()["stores"])
    result = scanner.scan_all(Locations.default(stores=stores))
    if args.json:
        print(json.dumps(scan_to_dict(result), indent=2))
    else:
        _print_scan(result)
    return 0


def cmd_store_init(args: argparse.Namespace) -> int:
    root = Path(args.path).expanduser().resolve()
    try:
        store_id = scanner.init_store(root)
    except OSError as err:
        print(f"cluster: {err}", file=sys.stderr)
        return 1
    config.add_store(root)
    print(f"Store ready at {root} (id {store_id})")
    return 0


DEFAULT_PORT = 7420


def serve_hosts(thunderbolt: bool, thunderbolt_addresses: list[str],
                tailscale_addresses: list[str] | None = None) -> list[str]:
    """Addresses to listen on. Wi-Fi and Ethernet are never included for now: the
    service has no encryption yet, so only this Mac and Thunderbolt cables may reach it."""
    hosts = ["127.0.0.1", *(thunderbolt_addresses if thunderbolt else [])]
    # Tailscale is encrypted end to end between your own devices, so it may be used;
    # requests arriving that way still need a key.
    return hosts + list(tailscale_addresses or [])


def addresses_changed(bound: list[str], thunderbolt_now: list[str]) -> bool:
    """True when a cable was plugged, unplugged or got a new address since we started."""
    return set(bound) - {"127.0.0.1"} != set(thunderbolt_now)


def cmd_serve(args: argparse.Namespace) -> int:
    import socket

    import uvicorn

    from orchard.daemon.app import create_app
    from orchard.node.interfaces import current_thunderbolt_addresses

    from orchard.node.interfaces import current_tailscale_addresses

    remote = bool(config.load().get("remote_access"))
    hosts = serve_hosts(args.thunderbolt, current_thunderbolt_addresses() if args.thunderbolt else [],
                        current_tailscale_addresses() if remote else [])
    sockets = []
    for host in hosts:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, args.port))
        sockets.append(sock)
    print("Listening on " + ", ".join(f"{h}:{args.port}" for h in hosts), flush=True)
    app = create_app(port=args.port)
    if args.thunderbolt:
        import os
        import threading
        import time

        def watch() -> None:
            # A listening address cannot be changed while running, so stop and let
            # the background service start us again on the new addresses.
            while True:
                time.sleep(5)
                now = current_thunderbolt_addresses() + (current_tailscale_addresses() if remote else [])
                if addresses_changed(hosts, now):
                    print("Thunderbolt addresses changed; restarting.", flush=True)
                    app.state.shutdown_children()
                    os._exit(0)

        threading.Thread(target=watch, daemon=True).start()
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=sockets)
    return 0


def cmd_key(args: argparse.Namespace) -> int:
    print(config.cluster_token())
    return 0


def route_url(url: str) -> tuple[str, str] | None:
    return asyncio.run(route(url))


def cmd_join(args: argparse.Namespace) -> int:
    other = args.url.rstrip("/")
    routed = route_url(other)
    if routed is None:
        print(f"cluster: could not reach {other}: no address answered", file=sys.stderr)
        return 1
    target, host = routed
    try:
        reply = httpx.post(f"{target}/api/peers", json={"url": local_url(args.port)},
                           headers={"Authorization": f"Bearer {args.key}", "Host": host},
                           timeout=10)
        reply.raise_for_status()
    except httpx.HTTPError as err:
        print(f"cluster: could not reach {other}: {err}", file=sys.stderr)
        return 1
    config.set_cluster_token(args.key)
    config.add_peer(other)
    print(f"Joined. This Mac and {other} now see each other.")
    return 0


def install_engine(which: str) -> bool:
    from orchard.engines import images, parts
    from orchard.node import metrics

    if which in ("readings", "all"):
        print(f"Installing live readings (macmon {metrics.MACMON_VERSION}, about 1 MB)...", flush=True)
        try:
            metrics.install_macmon(config.config_dir() / "engines")
        except (httpx.HTTPError, OSError, ValueError) as err:
            print(f"cluster: live readings could not be installed ({err}); memory is still shown", file=sys.stderr)
        if which == "readings":
            return True

    # The chat engine's git and source-only pieces come as ready wheels with each release
    # (engines/parts.py), so no Mac needs Apple's developer tools for git or a compiler.
    packages = {"text": (parts.text_engine(), "omlx"), "images": (images.PINNED, "mflux")}
    for name in (["text", "images"] if which == "all" else [which]):
        package, folder = packages[name]
        target = config.config_dir() / "engines" / folder
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"Installing the {name} engine into {target} (about 1 GB)...", flush=True)
        # uv gives up on a download after 30 seconds; big packages on a slow line need longer.
        env = {**os.environ, "UV_HTTP_TIMEOUT": os.environ.get("UV_HTTP_TIMEOUT", "300")}
        venv = [config.uv_binary(), "venv", "--allow-existing", "--python", "3.12", str(target)]
        overrides = target.parent / "parts-overrides.txt"
        overrides.write_text(parts.overrides())
        pip = [config.uv_binary(), "pip", "install", "--python", str(target / "bin" / "python"),
               "--override", str(overrides), package]
        done = subprocess.run(venv, env=env).returncode == 0
        for attempt in range(2 if done else 0):
            done = subprocess.run(pip, env=env).returncode == 0
            if done:
                break
            if attempt == 0:
                print(f"The {name} engine download stopped; trying once more...", flush=True)
        if not done:
            print(f"cluster: the {name} engine could not be installed", file=sys.stderr)
            return False
    if which == "all":
        from orchard.engines import gguf

        if gguf.find_server() is None:
            print("Installing llama.cpp, for GGUF models from LM Studio and Ollama (about 17 MB)...", flush=True)
            try:
                gguf.install()
            except (RuntimeError, OSError) as err:  # an extra: the rest works without it
                print(f"cluster: llama.cpp could not be installed ({err}); the Models page has a button "
                      f"to try again", file=sys.stderr)
        from orchard.tools import kits

        # The models' tools: a real browser and site crawl, any file, video transcripts, code projects.
        failed = kits.install_missing(log=lambda line: print(line, flush=True))
        if failed:  # extras too: Chat works without them, and Set up offers to try again
            print(f"cluster: not installed: " + ", ".join(kits.KITS[k].label for k in failed)
                  + "; Set up has a button to try again", file=sys.stderr)
    return True


def cmd_engine(args: argparse.Namespace) -> int:
    if not install_engine(args.which):
        return 1
    print("Engine installed.")
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    from orchard.daemon import service

    config.move_old_folders()  # a Mac set up as Orchard: its folders take the new name
    kept = config.load()["stores"]
    if args.models_folder or not kept:  # a new Mac, or a folder asked for; an update keeps its folders
        folder = Path(args.models_folder or Path.home() / "Models").expanduser().resolve()
        try:
            scanner.init_store(folder)
        except OSError as err:
            print(f"cluster: {err}", file=sys.stderr)
            return 1
        config.add_store(folder)
        print(f"Models will be kept in {folder}")
    else:
        print(f"Models stay in {', '.join(kept)}")
    # Even when an engine fails, the service still starts, so the page (with its retry button) works.
    engines_ok = args.skip_engines or install_engine("all")
    service.install(Path(sys.executable).parent / "cluster")
    print("Offivelle Cluster is running in the background and starts at login.")
    print("macOS may ask whether it may accept incoming connections and find devices on your")
    print("local network: click Allow for both, or other Macs cannot reach this one.")
    if args.join:
        if not args.key:
            print(f"cluster: --join needs --key (both are in the Add a Mac line)", file=sys.stderr)
            return 1
        wait_for_service(DEFAULT_PORT)
        if cmd_join(argparse.Namespace(url=args.join, key=args.key, port=DEFAULT_PORT)) != 0:
            print("Offivelle Cluster is installed, but joining failed. Check the cable, then try again from the "
                  "Set up page, which is opening now.", file=sys.stderr)
    if not args.no_open:
        subprocess.run(["open", f"http://127.0.0.1:{DEFAULT_PORT}/#/setup"])
    if not engines_ok:
        print("cluster: some engines did not install (a download stopped). Offivelle Cluster is running: "
              "the Set up page has a button to try again.", file=sys.stderr)
        return 1
    return 0


def wait_for_service(port: int, seconds: int = 60) -> bool:
    """Until the background service answers (it starts a moment after launchd loads it)."""
    import time

    for _ in range(seconds):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/node", timeout=2).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(1)
    return False


def cmd_uninstall(args: argparse.Namespace) -> int:
    import shutil

    from orchard.daemon import service

    service.uninstall()
    print("Background service removed.")
    if service.uninstall_menu():
        subprocess.run(["pkill", "-x", "OffivelleClusterMenu"], capture_output=True)
        shutil.rmtree(Path.home() / "Applications" / "Offivelle Cluster.app", ignore_errors=True)
        print("Menu-bar app removed.")
    engines = config.config_dir() / "engines"
    shutil.rmtree(engines, ignore_errors=True)
    print(f"Removed {engines}")
    helper = Path.home() / ".omlx" / "bin" / "omlx-cluster-python"  # written by oMLX on each start
    if helper.exists():
        helper.unlink()
        for folder in (helper.parent, helper.parent.parent):
            try:
                folder.rmdir()  # only if empty: a separate oMLX install keeps its files
            except OSError:
                break
        print(f"Removed {helper}")
    stores = config.load()["stores"]
    if args.all:
        shutil.rmtree(config.config_dir(), ignore_errors=True)
        print(f"Removed settings, keys and saved chats in {config.config_dir()}")
    else:
        print(f"Settings, keys and saved chats kept in {config.config_dir()} (use --all to remove them)")
    print("Models kept in: " + (", ".join(stores) or "(none)") + ". Delete those folders yourself if you want.")
    return 0


def cmd_rdma_unlock(args: argparse.Namespace) -> int:
    """The Thunderbolt 4 fast-link (RDMA) unlock: status, or run a step's script.

    The real work lives in spikes/rdma_*.sh (proven, and what the guide documents). This
    command shows where the Mac stands and runs those scripts, so people do not have to know
    the script paths. The guided page in the dashboard explains the Recovery steps.
    """
    from orchard import kit
    from orchard.node import hardware, rdma_unlock

    repo = kit.root()
    if args.action == "status":
        hw = hardware.detect()
        rdma = hw.get("rdma") or {}
        s = rdma_unlock.detect(config.config_dir(), repo, hw.get("thunderbolt_generation"),
                               bool(rdma.get("active_devices")),
                               build=hw.get("macos_build", ""), privileged=True)
        if not s["applicable"]:
            print("This Mac does not need the unlock (it is " +
                  ("Thunderbolt 5" if s["generation"] == 5 else "not Thunderbolt 4") + ").")
            return 0
        print(f"Stage: {s['stage']}")
        for name, done in s["parts"].items():
            mark = "yes" if done else ("—" if done is None else "no")
            print(f"  {name.replace('_', ' ')}: {mark}")
        print("\nGuide: docs/tb4-rdma-unlock.md. The dashboard has a guided page under the Macs screen.")
        return 0

    if args.action == "activate":
        # After install and a restart: give the unused Thunderbolt controllers Apple's
        # fixed-address allocator (the call Apple's driver makes itself on Thunderbolt 5 Macs).
        # macOS refuses it on a controller already in use, which is why the cable then moves.
        tool = repo / "spikes" / "results" / "rdma_helper_cmd"
        if not tool.is_file():
            tool.parent.mkdir(parents=True, exist_ok=True)
            built = subprocess.run(["clang", "-O1", "-o", str(tool), str(repo / "spikes" / "rdma_helper_cmd.c"),
                                    "-framework", "IOKit", "-framework", "CoreFoundation"])
            if built.returncode != 0:
                print(f"cluster: building the helper's command tool needs Xcode's command line tools",
                      file=sys.stderr)
                return 1
        print("Asking for your password to send one command to Offivelle Cluster's helper…")
        result = subprocess.run(["sudo", str(tool), "install-unused"])
        if result.returncode == 0:
            print("\nDone. Now plug the Thunderbolt cable into a different port on this Mac, one that"
                  "\nhad nothing plugged in since it started. The Macs page shows when the fast link is active.")
        return result.returncode

    if args.action == "undo":
        return subprocess.run(["zsh", str(repo / "spikes" / "rdma_undo.sh")], cwd=str(repo)).returncode

    # check and install: Apple's kit from Downloads, the helper built, then the check
    # (changes nothing). install goes on only when every check passes.
    build = rdma_unlock._run("sw_vers", "-buildVersion").strip()
    dmg = rdma_unlock.kit_file(Path.home() / "Downloads", build)
    if dmg is None:
        print(f"cluster: Apple's Kernel Debug Kit for this macOS (build {build}) is not in Downloads.\n"
              f"Download it (free, with an Apple ID) from {rdma_unlock.KIT_DOWNLOAD}\n"
              f"and leave the .dmg in Downloads, then run this again.", file=sys.stderr)
        return 1
    helper = repo / "rdma-unlock" / "build" / "OrchardRDMAUnlock.kext"
    if not helper.is_dir():
        print("Building Offivelle Cluster's helper…", flush=True)
        if subprocess.run(["sh", str(repo / "rdma-unlock" / "build.sh")]).returncode != 0:
            print(f"cluster: building the helper needs Apple's developer tools: run  xcode-select --install",
                  file=sys.stderr)
            return 1
    print(f"Checking this Mac with {dmg.name} (changes nothing)…", flush=True)
    if subprocess.run(["zsh", str(repo / "spikes" / "rdma_dryrun.sh"), str(dmg)], cwd=str(repo)).returncode != 0:
        print(f"cluster: a check failed (see FAIL above). Nothing was changed.", file=sys.stderr)
        return 1
    if args.action == "check":
        print("\nAll checks passed. Next: cluster rdma-unlock install")
        return 0
    # Apple's own signed copy is silently left out of the added-extensions collection
    # (found on the first real install), so it is always signed locally.
    return subprocess.run(["zsh", str(repo / "spikes" / "rdma_install.sh"), "--resign"], cwd=str(repo)).returncode


def prebuilt_menu_app() -> Path | None:
    """The menu-bar app a release carries inside the package (scripts/release.sh puts it there)."""
    app = Path(__file__).parent / "_menubar_app" / "Offivelle Cluster.app"
    return app if (app / "Contents" / "MacOS" / "OffivelleClusterMenu").is_file() else None


def cmd_menubar(args: argparse.Namespace) -> int:
    """Put the menu-bar app in ~/Applications and open it: the one the release ships, ready
    built, or, run from the project's own folder, built here from its source."""
    import shutil

    built = prebuilt_menu_app()
    if built is None:
        from orchard import kit

        source = kit.root() / "menubar"
        if not (source / "build.sh").is_file():
            print(f"cluster: the menu-bar app is not available in this installation", file=sys.stderr)
            return 1
        if subprocess.run(["sh", str(source / "build.sh")]).returncode != 0:
            print(f"cluster: building needs the Xcode command line tools (xcode-select --install)", file=sys.stderr)
            return 1
        built = source / "build" / "Offivelle Cluster.app"
    target = Path.home() / "Applications" / "Offivelle Cluster.app"
    target.parent.mkdir(exist_ok=True)
    old = Path.home() / "Applications" / "Orchard Menu.app"  # the same icon before the rename
    if old.exists():
        subprocess.run(["pkill", "-x", "OrchardMenu"], capture_output=True)
        shutil.rmtree(old, ignore_errors=True)
    subprocess.run(["pkill", "-x", "OffivelleClusterMenu"], capture_output=True)  # an older copy of this one
    import time
    for _ in range(50):  # it takes a moment to quit; opening the new one meanwhile fails (macOS error -600)
        if subprocess.run(["pgrep", "-x", "OffivelleClusterMenu"], capture_output=True).returncode != 0:
            break
        time.sleep(0.1)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(built, target)
    from orchard.daemon import service

    service.install_menu(target)  # opens it now, and at every login
    subprocess.run(["open", str(target)])
    print(f"Installed {target}. It is in the menu bar (the robot) and opens at every login.")
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    """How fast the cable to each of your Macs is (the background service measures it)."""
    peers = [args.url] if args.url else config.load()["peers"]
    if not peers:
        print("cluster: no other Mac is linked yet (Set up, Add a Mac)", file=sys.stderr)
        return 1
    failed = 0
    for url in peers:
        print(f"{url}: measuring (about 10 seconds)...", flush=True)
        try:
            reply = httpx.post(f"http://127.0.0.1:{DEFAULT_PORT}/api/link/measure", json={"node": url}, timeout=180)
            found = reply.json()
        except (httpx.HTTPError, ValueError) as err:
            print(f"cluster: the service did not answer ({err}); is Offivelle Cluster running?", file=sys.stderr)
            return 1
        if reply.status_code != 200:
            print(f"cluster: {found.get('error', reply.status_code)}", file=sys.stderr)
            failed += 1
            continue
        where = ", ".join(str(x) for x in (found.get("interface"), found.get("service") and f"“{found['service']}”",
                                           found.get("mtu") and f"MTU {found['mtu']}", found.get("address")) if x)
        print(f"  Path:        {where}")
        if found.get("ping_ms"):
            print(f"  Round trip:  {found['ping_ms']['min']} ms (average {found['ping_ms']['avg']})")
        if found.get("one_stream_gbps") is not None:
            print(f"  Speed:       {found['one_stream_gbps']} Gbit/s in one stream, "
                  f"{found['four_streams_gbps']} Gbit/s with four at once")
        for line in [found.get("note")] + found.get("advice", []):
            if line:
                print(f"  To do:       {line}")
    return 1 if failed else 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from orchard.mcp.server import serve

    serve()
    return 0


def cmd_service(args: argparse.Namespace) -> int:
    from orchard.daemon import service

    if args.action == "install":
        path = service.install(Path(sys.executable).parent / "cluster")
        print(f"Background service installed ({path}). It starts at login and restarts if it stops.")
        print("If macOS asks whether it may find devices on your local network, or accept "
              "incoming connections, click Allow.")
    elif service.uninstall():
        print("Background service stopped and removed.")
    else:
        print("The background service is not installed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    from orchard import __version__

    parser = argparse.ArgumentParser(prog="cluster")
    parser.add_argument("--version", action="version", version=f"Offivelle Cluster {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="list every model found on this Mac")
    scan.add_argument("--json", action="store_true", help="print machine-readable output")
    scan.set_defaults(func=cmd_scan)

    store = commands.add_parser("store", help="manage model folders")
    store_commands = store.add_subparsers(dest="store_command", required=True)
    init = store_commands.add_parser("init", help="make a folder an Offivelle Cluster model store")
    init.add_argument("path")
    init.set_defaults(func=cmd_store_init)

    serve = commands.add_parser("serve", help="run the background service and dashboard")
    serve.add_argument("--thunderbolt", action="store_true",
                       help="also let Macs on a Thunderbolt cable connect (never Wi-Fi)")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.set_defaults(func=cmd_serve)

    key = commands.add_parser("key", help="print this cluster's key, for joining another Mac")
    key.set_defaults(func=cmd_key)

    measure = commands.add_parser("link", help="measure how fast the cable to your other Macs is")
    measure.add_argument("url", nargs="?", help="one Mac's address; all of them when left out")
    measure.set_defaults(func=cmd_link)

    join = commands.add_parser("join", help="join this Mac to another Mac's cluster")
    join.add_argument("url", help="the other Mac's address, e.g. http://Studio.local:7420")
    join.add_argument("key", help="the key printed by 'cluster key' on that Mac")
    join.add_argument("--port", type=int, default=DEFAULT_PORT, help="this Mac's service port")
    join.set_defaults(func=cmd_join)

    eng = commands.add_parser("engine", help="install the AI engines")
    eng.add_argument("action", choices=["install"])
    eng.add_argument("which", nargs="?", choices=["text", "images", "readings", "all"], default="all")
    eng.set_defaults(func=cmd_engine)

    setup = commands.add_parser("setup", help="set up this Mac: model folder, engines, background service")
    setup.add_argument("--models-folder", help="where models are kept (a new Mac: ~/Models; an update keeps its folders)")
    setup.add_argument("--skip-engines", action="store_true")
    setup.add_argument("--no-open", action="store_true", help="do not open the Set up page in the browser")
    setup.add_argument("--join", metavar="URL", help="also join the Mac at this address (from its Add a Mac line)")
    setup.add_argument("--key", help="that Mac's key, for --join")
    setup.set_defaults(func=cmd_setup)

    remove = commands.add_parser("uninstall", help="remove the service and engines (models are kept)")
    remove.add_argument("--all", action="store_true", help="also remove settings, keys and saved chats")
    remove.set_defaults(func=cmd_uninstall)

    menu = commands.add_parser("menubar", help="install the menu-bar icon")
    menu.set_defaults(func=cmd_menubar)

    rdma = commands.add_parser("rdma-unlock", help="Thunderbolt 4 fast-link (RDMA) unlock (experimental)")
    rdma.add_argument("action", choices=["status", "check", "install", "activate", "undo"], nargs="?", default="status")
    rdma.add_argument("--resign", action="store_true", help=argparse.SUPPRESS)  # now always on; kept so old notes still work
    rdma.set_defaults(func=cmd_rdma_unlock)

    mcp = commands.add_parser("mcp", help="let Claude Code hand work to your local models")
    mcp.set_defaults(func=cmd_mcp)

    svc = commands.add_parser("service", help="run Offivelle Cluster in the background at login")
    svc.add_argument("action", choices=["install", "uninstall"])
    svc.set_defaults(func=cmd_service)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
