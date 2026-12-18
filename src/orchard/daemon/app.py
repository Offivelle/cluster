"""The background service each Mac runs: describes this Mac and reaches the others.

Security: a request from this Mac itself needs no key; any request arriving over
the network needs the cluster key. Requests whose Host header names an outside
domain are refused, so a web page on the internet cannot reach the service by
pointing a domain name at a local address.
"""

from __future__ import annotations

import asyncio
import base64
import io
import zipfile
import contextlib
import hashlib
import json
import os
import re
import threading
import time
import ipaddress
import secrets
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

from orchard import __version__, advisor, appkeys, config, devices, documents, suggest, notify, pending, plugins, schedule, secure, stats, updater
from orchard.history import History
from orchard.awake import KeepAwake
from orchard.cloud import keys as cloud_keys
from orchard.cluster import split, topology
from orchard.node.interfaces import current_tailscale_addresses
from orchard import tools as toolbox
from orchard.tools import addons, agent, catalog, connectors, kits, memory, sandbox, web
from orchard.node.interfaces import current_thunderbolt_addresses as thunderbolt_addresses
from orchard.cloud import subscriptions
from orchard.cloud.providers import PROVIDERS_NOTE, Cloud
from orchard.engines import gguf, images, tools
from orchard.engines import omlx
from orchard.engines.omlx import OmlxEngine, engine_id
from orchard.install.hub import hub_fetch as default_hub_fetch
from orchard.install.hub import hub_info as default_hub_info
from orchard.install.hub import hub_search as default_hub_search
from orchard.install.links import parse_link
from orchard.jobs import Jobs
from orchard.node.identity import local_url
from orchard.node import health, link, metrics, onboarding, rdma_unlock
from orchard.node.metrics import Sampler
from orchard.serve.activity import Activity
from orchard.node.hardware import detect as detect_hardware
from orchard.peers.address import route as route_peer
from orchard.peers.address import trusted_link
from orchard.serve.room import Room
from orchard.serve.gateway import add_gateway
from orchard.store import fetch, install, scanner
from orchard.store.scanner import Locations
from orchard.store.serialize import scan_to_dict

WEB = Path(__file__).parent.parent / "web"
PEER_TIMEOUT = httpx.Timeout(4.0, connect=3.0)


def computer_name() -> str:
    try:
        name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        name = ""
    return name or "This Mac"


def _is_loopback(host: str | None) -> bool:
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _allowed_host(host_header: str) -> bool:
    host = host_header.rsplit(":", 1)[0].strip("[]").lower() if host_header else ""
    if host in ("localhost", "") or host.endswith(".local"):
        return True
    # Only this Mac's own kinds of address; a public address or outside domain is refused,
    # which also defeats DNS rebinding (the attacker's domain would be in the Host header).
    return _private_ip(host)


def _allowed_local_host(host_header: str, own_names: set[str]) -> bool:
    """For a request from this Mac itself: only this Mac's own names.

    A page on another .local name (an attacker on the same network can answer mDNS for any
    name, then point it at 127.0.0.1) or a private address (Docker's host proxy arrives from
    127.0.0.1) would otherwise count as this Mac, and could change settings or run programs."""
    host = host_header.rsplit(":", 1)[0].strip("[]").lower() if host_header else ""
    if host in ("localhost", "", "127.0.0.1", "::1") or host in own_names:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")
# The page's own files: the browser may keep them, but must check for a newer one each time.
_FRESH = {"Cache-Control": "no-cache"}


def _on_tailscale(host: str | None) -> bool:
    try:
        return host is not None and ipaddress.ip_address(host) in _TAILSCALE
    except ValueError:
        return False


def _note_page(title: str, *lines: str) -> str:
    """A small self-contained page for a phone that is not paired (no scripts, nothing loaded)."""
    import html
    body = "".join(f"<p>{html.escape(line)}</p>" for line in lines)
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width, initial-scale=1'>"
            f"<title>{html.escape(title)}</title><body style='margin:0;background:#111318;color:#F1ECE3;"
            "font:16px/1.55 -apple-system,system-ui,sans-serif'><main style='max-width:34em;padding:40px 22px'>"
            f"<h1 style='font:500 26px/1.2 ui-serif,Georgia,serif;margin:0 0 14px'>{html.escape(title)}</h1>"
            f"<div style='color:#9CA1AC'>{body}</div></main></body></html>")


_NOT_PAIRED = _note_page(
    "This device is not paired yet",
    "Offivelle Cluster only opens on devices you have paired with your Mac.",
    "On the Mac, open Offivelle Cluster, then Settings, then Use from anywhere, and press Pair a phone or computer.",
    "Scan the code it shows with this device's camera, or open the link it shows here. The link works once, for ten minutes.")
_CODE_USED = _note_page(
    "This pairing link no longer works",
    "Each pairing link works once, for ten minutes.",
    "On the Mac, open Offivelle Cluster, then Settings, then Use from anywhere, and press Pair a phone or computer to make a new one.")


def _private_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text.strip("[]").split("%")[0])
    except ValueError:
        return False
    # 100.64.0.0/10 is where Tailscale puts your own devices.
    return ip.is_private or ip.is_link_local or ip.is_loopback or ip in _TAILSCALE


def allowed_peer_host(host: str | None) -> bool:
    """Other Macs are reached by .local name or a private address, never the internet."""
    if not host:
        return False
    return host.lower().endswith(".local") or _private_ip(host)


def _same_origin(origin: str | None, host_header: str) -> bool:
    """No Origin (not a browser), or exactly the address this page was loaded from."""
    if origin is None:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in ("http", "https") and parsed.netloc.lower() == host_header.lower()


def _scan() -> dict:
    stores = tuple(Path(s) for s in config.load()["stores"])
    return scan_to_dict(scanner.scan_all(Locations.default(stores=stores)))


def _stores() -> tuple[Path, ...]:
    return tuple(Path(s) for s in config.load()["stores"])


def _target_store() -> Path | None:
    """The first model folder that is connected right now."""
    return next((root for root in _stores() if (root / scanner.MARKER).is_file()), None)


def _usable_models(kinds=("text",)) -> list:
    result = scanner.scan_all(Locations.default(stores=_stores()))
    found = [m for store in result.stores for m in store.models] + list(result.foreign)
    return [m for m in found if m.usable and m.kind in kinds]


def _engine_models() -> list:
    """Everything the text engine serves: chat, embedding and speech models."""
    return _usable_models(("text", "listen", "speak"))


def _image_models() -> list:
    result = scanner.scan_all(Locations.default(stores=_stores()))
    found = [m for store in result.stores for m in store.models] + list(result.foreign)
    return [m for m in found if m.usable and m.kind == "image"]


def _find_model(name: str):
    result = scanner.scan_all(Locations.default(stores=_stores()))
    found = [m for store in result.stores for m in store.models] + list(result.foreign)
    return next((m for m in found if m.name == name and m.source != "ollama"), None)


def documents_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


FREE_MARGIN = 2 * 10**9
COPY_TIMEOUT = httpx.Timeout(60.0, connect=5.0)


def _install_engine(which: str) -> bool:
    from orchard.cli import install_engine  # lazy: cli imports the daemon
    return install_engine(which)


def _engine_present(which: str) -> bool:
    return (omlx.find_binary() if which == "text" else images.find_bin()) is not None


# Which engine a model needs, by its kind (GGUF files use llama.cpp instead).
ENGINE_FOR_KIND = {"text": "text", "listen": "text", "speak": "text", "image": "images"}
ENGINE_NAMES = {"text": "the chat engine", "images": "the picture engine",
                "readings": "live readings", "all": "the AI engines"}
ENGINE_SIZES = {"text": "about 1.4 GB", "images": "about 1.1 GB"}


def create_app(peer_transport=None, router=route_peer, hub_fetch=default_hub_fetch,
               self_url: str | None = None, port: int = 7420, engine=None,
               hub_info=default_hub_info, hub_search=default_hub_search,
               image_run=images.run, upscale_run=images.upscale, cloud=None, embed=None, chat=None,
               split_launcher=subprocess.Popen, split_ready=None, tool_run=None,
               gguf_engine=None, schedule_interval: float = 30, restart=None, sampler=None, updates=None,
               update_first: float = updater.FIRST_CHECK, link_run=subprocess.run) -> FastAPI:
    engine = engine or OmlxEngine()
    activity = Activity()
    own_sampler = sampler is None
    sampler = sampler or Sampler()
    gguf_engine = gguf_engine or gguf.GgufEngine()

    def mlx_size(name: str) -> int | None:
        return next((m.size_bytes for m in _engine_models() if m.name == name), None)

    room = Room(budget=lambda: (hardware_cache or node_info()["hardware"]).get("gpu_memory_bytes"),
                mlx=engine, gguf=gguf_engine, mlx_size=mlx_size)
    cloud = cloud or Cloud(cloud_keys.get)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        if own_sampler:
            sampler.start()
        await asyncio.to_thread(resume_unfinished)
        for item in pending_copies:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://127.0.0.1") as client:
                await client.post("/api/copy", json={"name": item["name"], "source": item.get("source")})

        async def run_schedule():
            while True:
                try:
                    due = await asyncio.to_thread(schedule.take_due)
                except Exception:
                    due = []
                for item in due:
                    try:
                        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                     base_url="http://127.0.0.1") as client:
                            await client.post(schedule.ACTIONS[item["action"]], json=item["body"])
                    except Exception:
                        pass  # one failed item never stops the others
                await asyncio.sleep(schedule_interval)

        async def run_updates():
            await asyncio.sleep(update_first)
            while True:
                if config.load().get("auto_update", True):
                    try:
                        await update_now(automatic=True)
                    except Exception:
                        pass  # the next check tries again
                await asyncio.sleep(updater.next_check(update_state["state"]))

        scheduler = asyncio.create_task(run_schedule())
        updates_task = asyncio.create_task(run_updates())
        yield
        scheduler.cancel()
        updates_task.cancel()
        await asyncio.to_thread(shutdown_children)
        sampler.stop()

    app = FastAPI(title="Offivelle Cluster", version=__version__, docs_url=None, redoc_url=None,
                  lifespan=lifespan)
    app.state.engine = engine
    hardware_cache: dict = {}
    awake = KeepAwake()
    jobs = Jobs(awake, on_finish=lambda job: notify.job_finished(job, computer_name()))

    # --- engines that install themselves --------------------------------------------------
    # A new Mac starts with none (the installer is small): the first model that needs one
    # starts its install, and whoever asked is told, plainly, to try again in a few minutes.
    engine_lock = threading.Lock()

    def install_engine_job(which: str) -> tuple[dict, bool]:
        """Install an engine in the background unless one is being installed already: (job, already)."""
        with engine_lock:
            busy = jobs.running("engine")
            if busy is not None:  # follow that one rather than install twice at once
                return busy, True

            def work(job: dict) -> None:
                if not _install_engine(which):
                    raise RuntimeError("the install did not finish; Set up has a button to try again")

            return jobs.start("engine", ENGINE_NAMES[which], work), False

    def engine_on_the_way(which: str) -> str:
        install_engine_job(which)
        return (f"{ENGINE_NAMES[which][0].upper()}{ENGINE_NAMES[which][1:]} is being installed on this Mac "
                f"({ENGINE_SIZES[which]}). Try again in a few minutes: Set up shows its progress.")

    def engine_for(job: dict, name: str, path: Path) -> None:
        """In a model's install job: its engine too, if this Mac does not have it yet."""
        kind, fmt = scanner.kind_of(path)
        which = ENGINE_FOR_KIND.get(kind)
        if which is None or fmt == "gguf" or _engine_present(which):
            return
        job["stage"] = f"Installing {ENGINE_NAMES[which]} ({ENGINE_SIZES[which]})"
        for _ in range(2):  # a different engine may be installing first: then this one
            engine_job, _ = install_engine_job(which)
            while (jobs.get(engine_job["id"]) or {}).get("status") == "running":
                time.sleep(1)
            if _engine_present(which):
                job.pop("stage", None)
                return
        raise RuntimeError(f"{name} is on this Mac, but {ENGINE_NAMES[which]} did not install: "
                           "Set up has a button to try again")

    if isinstance(engine, OmlxEngine):
        engine.on_missing = lambda: engine_on_the_way("text")

    # Updates: a newer signed release on the website is installed by itself, at a quiet moment.
    updates = updates or updater.Updates()
    update_state: dict = {"state": "idle", "message": None, "latest": None}
    app.state.busy = lambda: (activity.snapshot()["in_progress"] > 0
                              or any(job.get("status") == "running" for job in jobs.list()))

    async def update_now(automatic: bool) -> dict:
        if not updates.allowed():
            update_state.update(state="source", message="This copy runs from its project folder: update it with git.")
            return update_state
        if update_state["state"] == "updating":
            return update_state
        update_state.update(state="checking", message=None)
        try:
            found = await asyncio.to_thread(updates.latest)
        except (updater.UpdateError, httpx.HTTPError, OSError) as err:
            update_state.update(state="failed", message=str(err))
            return update_state
        update_state["latest"] = found["version"]
        if not updater.newer(found["version"], __version__):
            update_state.update(state="current", message=None)
            return update_state
        if automatic and app.state.busy():
            update_state.update(state="waiting", message="A model or a download is busy; the update waits for a quiet moment.")
            return update_state
        try:
            wheel = await asyncio.to_thread(updates.download, found)
        except (updater.UpdateError, httpx.HTTPError, OSError) as err:
            update_state.update(state="failed", message=str(err))
            return update_state
        update_state.update(state="updating", message=f"Installing {found['version']}: Offivelle Cluster restarts in about a minute.")
        await asyncio.to_thread(updates.start, wheel)
        return update_state

    app.state.update_now = update_now
    app.state.awake = awake

    split_ranks: dict[str, split.Rank] = {}
    split_info: dict[str, dict] = {}  # for the page: mode, link, which Macs, model size

    def shutdown_children() -> None:
        """Stop every process this service started: they hold a lot of memory."""
        for stop in (engine.stop, gguf_engine.stop):
            try:
                stop()
            except Exception:
                pass
        for rank in list(split_ranks.values()):
            rank.stop()
        split_ranks.clear()

    def restart_service() -> None:
        shutdown_children()
        os._exit(0)  # launchd starts the service again

    app.state.shutdown_children = shutdown_children
    app.state.restart = restart or (lambda: threading.Timer(1.0, restart_service).start())

    async def relay_to(url: str, body: dict, headers: dict | None = None, track: str | None = None):
        """Pass an answer straight through. ``track`` names the model when the answer should
        count as this Mac's activity (live speed, "last answer"), as local answers do."""
        client = httpx.AsyncClient(transport=peer_transport, timeout=httpx.Timeout(None, connect=10))
        try:
            upstream = await client.send(client.build_request("POST", url, json=body, headers=headers or {}),
                                         stream=True)
        except httpx.HTTPError as err:
            await client.aclose()
            return _error(f"the model did not answer: {err}", 502)
        is_json = (upstream.headers.get("content-type") or "").startswith("application/json")
        key = activity.start(track) if track else None

        async def relay():
            kept = bytearray()
            try:
                async for chunk in upstream.aiter_raw():
                    if key is not None:
                        if is_json and len(kept) < 1 << 20:
                            kept.extend(chunk)
                        activity.chunk(key, chunk)
                    yield chunk
            finally:
                if key is not None:
                    activity.finish(key, bytes(kept) if is_json else None)
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(relay(), status_code=upstream.status_code,
                                 media_type=upstream.headers.get("content-type"))

    def split_is_ready(port: int) -> bool:
        if split_ready is not None:
            return split_ready(port)
        try:
            return httpx.get(f"http://127.0.0.1:{port}/v1/models", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def gguf_models() -> list:
        """GGUF models from other tools, usable when llama.cpp is installed."""
        if gguf.find_server() is None:
            return []
        result = scanner.scan_all(Locations.default(stores=_stores()))
        found = [m for store in result.stores for m in store.models] + list(result.foreign)
        return [m for m in found if m.format == "gguf"]

    async def gguf_route(name: str, body: dict, path: str):
        model = next((m for m in await asyncio.to_thread(gguf_models) if m.name == name), None)
        if model is None:
            return None
        weights = await asyncio.to_thread(gguf.weights_file, model.path, model.source)
        if weights is None:
            return _error(f"the GGUF file for {name} was not found", 404)
        try:
            await asyncio.to_thread(room.before_gguf, name, weights.stat().st_size)
            url, key = await asyncio.to_thread(gguf_engine.ensure, name, weights,
                                               config.config_dir() / "logs" / "llama.cpp.log")
        except RuntimeError as err:
            return _error(str(err), 503)
        return await relay_to(url + path, body, {"Authorization": f"Bearer {key}"})

    async def split_routes(name: str, body: dict, path: str, passed: dict):
        """split/<model> goes to rank 0 here; GGUF models to llama.cpp; the rest to cloud or local."""
        if not name.startswith("split/"):
            handled = await gguf_route(name, body, path)
            if handled is not None:
                return handled
            return await cloud.handle(name, body, path, passed)
        rank = split_ranks.get(name[len("split/"):])
        if rank is None or not rank.running():
            return _error(f"{name} is not running; start it from the page", 404)
        if path != "/v1/chat/completions" and path != "/v1/completions":
            return _error("a split model answers OpenAI-style chat only", 400)
        body = {k: v for k, v in body.items() if k != "model"}
        return await relay_to(f"http://127.0.0.1:{rank.http_port}{path}", body, track=name)

    def auth() -> dict:
        return {"Authorization": f"Bearer {config.cluster_token()}"}

    def from_this_mac(request: Request) -> bool:
        return _is_loopback(request.client.host if request.client else None)

    async def peer_target(url: str) -> tuple[str, str]:
        """Address and Host header for a known Mac; raises ValueError with the reason."""
        if url not in config.load()["peers"]:
            raise ValueError(f"{url} is not one of your Macs")
        routed = await router(url)
        if routed is None:
            raise ValueError(f"{url} did not answer")
        target, host = routed
        if not trusted_link(urlparse(target).hostname or ""):
            raise ValueError(f"{url} is only reachable over Wi-Fi or Ethernet; connect a Thunderbolt "
                             "cable or use Tailscale (the cluster key is never sent over Wi-Fi)")
        return target, host

    async def forward(url: str, path: str, body: dict) -> JSONResponse:
        try:
            target, host = await peer_target(url)
        except ValueError as err:
            return _error(str(err))
        try:
            async with httpx.AsyncClient(transport=peer_transport, timeout=COPY_TIMEOUT) as client:
                reply = await client.post(target + path, json=body, headers=auth() | {"Host": host})
            return JSONResponse(reply.json(), status_code=reply.status_code)
        except (httpx.HTTPError, ValueError) as err:
            return _error(f"{url}: {err}", 502)

    def start_into_store(kind: str, name: str, fill, record: dict | None = None,
                         resume: tuple[Path, Path] | None = None) -> JSONResponse:
        """Start a job that fills a folder and then moves it into the store.

        The job is written down first, so after a restart it is started again in
        the same folder (a download then continues from the files it already has).
        """
        if resume is not None:
            root, incoming = resume
        else:
            root = _target_store()
            if root is None:
                return _error("no model folder is available on this Mac (is the drive connected?)")
            try:
                if install.model_dir(root, name).exists():
                    return _error(f"{name} is already on this Mac", 409)
            except ValueError as err:
                return _error(str(err))
            incoming = install.new_incoming(root, f"{kind}-{secrets.token_hex(6)}")
        pending.add({"kind": kind, "name": name, "incoming": str(incoming), "root": str(root),
                     **(record or {})})

        def work(job: dict) -> None:
            try:
                manifest = fill(job, incoming, root)
                path = install.finalize(root, incoming, name, manifest)
            except BaseException:
                shutil.rmtree(incoming, ignore_errors=True)
                raise
            finally:
                pending.done(str(incoming))
            engine_for(job, name, path)

        return JSONResponse({"job": jobs.start(kind, name, work, watch=incoming)})

    def install_fill(repo_id: str, revision: str | None, files: list[str] | None = None):
        def fill(job: dict, incoming: Path, root: Path) -> dict:
            total = lambda size: job.__setitem__("bytes_total", size)
            sha = hub_fetch(repo_id, revision, incoming, total, files) if files else hub_fetch(repo_id, revision, incoming, total)
            return {"repo_id": repo_id, "revision": sha, "source": "huggingface"}
        return fill

    def resume_unfinished() -> None:
        """After a restart: continue written-down jobs, remove folders nobody owns."""
        wanted = set()
        for item in pending.load():
            incoming, root = Path(item.get("incoming", "")), Path(item.get("root", ""))
            if item.get("kind") == "install" and incoming.is_dir() and (root / scanner.MARKER).is_file():
                wanted.add(incoming)
                try:
                    link = parse_link(item.get("link") or item["name"])
                except (ValueError, KeyError):
                    pending.done(str(incoming))
                    continue
                # Partial copies from before the restart are not picked up again by the downloader;
                # left behind they would only inflate the progress shown.
                for stale in (incoming / ".cache" / "huggingface" / "download").glob("*.incomplete"):
                    stale.unlink(missing_ok=True)
                files = item.get("files") if isinstance(item.get("files"), list) else None
                start_into_store("install", link.repo_id, install_fill(link.repo_id, link.revision, files),
                                 {"link": item.get("link"), **({"files": files} if files else {})}, resume=(root, incoming))
            elif item.get("kind") == "copy" and (root / scanner.MARKER).is_file():
                # A copy is fast over the cable: start it again from the beginning.
                shutil.rmtree(incoming, ignore_errors=True)
                pending.done(str(incoming))
                pending_copies.append(item)
            else:
                pending.done(str(incoming))
        for root in _stores():
            folder = root / ".incoming"
            if folder.is_dir():
                for leftover in folder.iterdir():
                    if leftover not in wanted:
                        shutil.rmtree(leftover, ignore_errors=True)

    pending_copies: list[dict] = []

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not _allowed_host(request.headers.get("host", "")):
            return JSONResponse({"error": "unknown host name"}, status_code=403)
        local_client = _is_loopback(request.client.host if request.client else None)
        if local_client and not _allowed_local_host(request.headers.get("host", ""), own_names()):
            return JSONResponse({"error": "open Offivelle Cluster at http://127.0.0.1:7420 on this Mac"}, status_code=403)
        request.state.via = "mac" if local_client else None
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # A browser on another website can send a plain-text POST without asking
            # first, but not a JSON one, and it always names its own Origin.
            if not _same_origin(request.headers.get("origin"), request.headers.get("host", "")):
                return JSONResponse({"error": "request from another website"}, status_code=403)
            content_type = request.headers.get("content-type", "").split(";")[0].strip()
            # Apps (no Origin header) may upload audio files; web pages may not.
            audio_upload = (request.url.path == "/v1/audio/transcriptions"
                            and content_type == "multipart/form-data"
                            and request.headers.get("origin") is None)
            if content_type != "application/json" and not audio_upload:
                return JSONResponse({"error": "send JSON"}, status_code=415)
        client = request.client.host if request.client else None
        if not _is_loopback(client):
            # A paired phone or computer: its own key, accepted only over Tailscale (encrypted).
            if _on_tailscale(client):
                if request.method == "GET" and request.url.path.startswith("/pair/"):
                    return await call_next(request)
                token = request.cookies.get(devices.COOKIE)
                if token and await asyncio.to_thread(devices.check, token):
                    request.state.via = "device"
                    return await call_next(request)
            sent = (request.headers.get("authorization", "").removeprefix("Bearer ").strip()
                    or request.headers.get("x-api-key", ""))
            if not secrets.compare_digest(sent.encode(), config.cluster_token().encode()):
                app_key = await asyncio.to_thread(appkeys.check, sent) if sent else None
                if app_key is None:
                    if _on_tailscale(client) and request.method == "GET" and request.url.path == "/":
                        return HTMLResponse(_NOT_PAIRED, status_code=401)
                    return JSONResponse({"error": "a key is required"}, status_code=401)
                if not request.url.path.startswith("/v1/"):
                    return JSONResponse({"error": "app keys can only use the AI routes"}, status_code=403)
        return await call_next(request)

    try:  # this Mac's own .local name, as the browser on it may use it
        _own_host = (urlparse(self_url or local_url(port)).hostname or "").lower()
    except Exception:  # unknown: only localhost and 127.0.0.1 then
        _own_host = ""
    _own_names = {_own_host} if _own_host and _own_host != "localhost.local" else set()

    def own_names() -> set[str]:
        return _own_names

    def node_info() -> dict:
        # Re-read now and then, so a change like turning RDMA on (the Thunderbolt 4 unlock)
        # shows on the page without restarting the service. The chip and memory never change.
        now = time.monotonic()
        if not hardware_cache or now - hardware_cache.get("_detected_at", 0) > 15:
            # Read into a new record, then swap: other pages keep seeing the last one meanwhile.
            fresh = detect_hardware() | {"_detected_at": now}
            for key in [k for k in hardware_cache if k not in fresh]:
                del hardware_cache[key]
            hardware_cache.update(fresh)
        hardware = {k: v for k, v in hardware_cache.items() if k != "_detected_at"}
        return {"id": config.node_id(), "name": computer_name(), "version": __version__,
                "hardware": hardware, "health": health.current(), "speeds": stats.speeds(),
                "settings": {"code_model": config.load().get("code_model")}}

    @app.get("/api/node")
    async def node() -> dict:
        return await asyncio.to_thread(node_info)

    @app.get("/api/models")
    async def models() -> dict:
        return gguf.mark_runnable(await asyncio.to_thread(_scan), await asyncio.to_thread(gguf.find_server))

    @app.post("/api/gguf/install")
    async def gguf_install(request: Request) -> JSONResponse:
        """Get llama.cpp's official Mac build, here or on the Mac the request names."""
        body = await request.json()
        node = (body or {}).get("node") if isinstance(body, dict) else None
        if node:
            return await forward(str(node), "/api/gguf/install", {})

        def work(job: dict) -> None:
            def progress(done: int, total: int) -> None:
                job.update(bytes_done=done, bytes_total=total)
            job["result"] = gguf.install(progress=progress)

        return JSONResponse({"job": jobs.start("engine", "llama.cpp", work)})

    @app.post("/api/peers")
    async def add_peer(request: Request) -> JSONResponse:
        # Not from a paired phone or computer: adding its own address as a "Mac" would make this
        # Mac send it the cluster key. Only the Mac itself, or another Mac with the key, may.
        if getattr(request.state, "via", None) == "device":
            return _error("Macs can only be added on a Mac", 403)
        body = await request.json()
        url = body.get("url") if isinstance(body, dict) else None
        parsed = urlparse(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme not in ("http", "https") or not parsed.hostname:
            return JSONResponse({"error": "url must be http(s)://host:port"}, status_code=400)
        if not allowed_peer_host(parsed.hostname):
            return JSONResponse({"error": "use a .local name or a private address"},
                                status_code=400)
        config.add_peer(url)
        return JSONResponse({"peers": config.load()["peers"]})

    @app.get("/api/jobs")
    async def list_jobs() -> dict:
        return {"jobs": jobs.list()}

    @app.get("/api/model-files")
    async def model_files(name: str):
        model = await asyncio.to_thread(_find_model, name)
        if model is None:
            return _error(f"{name} is not on this Mac", 404)
        files = await asyncio.to_thread(install.list_files, model.path)
        return {"name": name, "revision": model.revision, "files": files}

    @app.get("/api/model-file")
    async def model_file(name: str, path: str):
        model = await asyncio.to_thread(_find_model, name)
        file = install.resolve_file(model.path, path) if model else None
        if file is None:
            return _error("no such file", 404)
        return FileResponse(file)

    @app.get("/api/link/zeros")
    async def link_zeros(mb: int = 256):
        """Nothing but bytes, for another Mac to time the cable with (no disk is read)."""
        block = bytes(1 << 20)

        async def stream():
            for _ in range(max(1, min(mb, 4096))):
                yield block

        return StreamingResponse(stream(), media_type="application/octet-stream")

    @app.post("/api/link/measure")
    async def link_measure(request: Request):
        """How fast the cable to one of your Macs is, and what would make it faster."""
        if not from_this_mac(request):
            return _error("measure the link from the Mac itself", 403)
        url = str(((await request.json()) or {}).get("node") or "")
        try:
            target, host = await peer_target(url)
        except ValueError as err:
            return _error(str(err))
        found = await asyncio.to_thread(link.describe, urlparse(target).hostname or "", link_run)

        async def streams(count: int, mb: int) -> float | None:
            """Gbit/s with ``count`` downloads of ``mb`` MB each at once."""
            async def one(client: httpx.AsyncClient) -> int:
                received = 0
                async with client.stream("GET", f"{target}/api/link/zeros", params={"mb": mb},
                                         headers=auth() | {"Host": host}) as reply:
                    if reply.status_code == 404:
                        raise LookupError
                    reply.raise_for_status()
                    async for chunk in reply.aiter_raw():
                        received += len(chunk)
                return received

            async with httpx.AsyncClient(transport=peer_transport, timeout=httpx.Timeout(120, connect=5)) as client:
                started = time.perf_counter()
                total = sum(await asyncio.gather(*(one(client) for _ in range(count))))
                return round(total * 8 / (time.perf_counter() - started) / 1e9, 2)

        try:
            found["one_stream_gbps"] = await streams(1, 1024)
            found["four_streams_gbps"] = await streams(4, 256)
        except LookupError:
            found["note"] = "the other Mac runs an older Offivelle Cluster; measure again once it has updated"
        except httpx.HTTPError as err:
            return _error(f"{url}: {err}", 502)
        return {"node": url, **found}

    @app.get("/api/model-file-sha256")
    async def model_file_sha256(name: str, path: str):
        model = await asyncio.to_thread(_find_model, name)
        file = install.resolve_file(model.path, path) if model else None
        if file is None:
            return _error("no such file", 404)

        def digest() -> str:
            h = hashlib.sha256()
            with file.open("rb") as f:
                while chunk := f.read(1 << 22):
                    h.update(chunk)
            return h.hexdigest()

        return {"sha256": await asyncio.to_thread(digest)}

    @app.post("/api/install")
    async def install_model(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        if body.get("node"):
            return await forward(body["node"], "/api/install", {"link": body.get("link")})
        try:
            link = parse_link(str(body.get("link") or ""))
        except ValueError as err:
            return _error(str(err))

        return start_into_store("install", link.repo_id, install_fill(link.repo_id, link.revision),
                                {"link": str(body.get("link"))})

    @app.post("/api/copy")
    async def copy_model(request: Request) -> JSONResponse:
        body = await request.json()
        name = body.get("name") if isinstance(body, dict) else None
        if not isinstance(name, str):
            return _error("name is required")
        if body.get("target"):
            me = self_url or local_url(port)
            return await forward(body["target"], "/api/copy", {"name": name, "source": me})
        source = body.get("source")
        if not isinstance(source, str) or source not in config.load()["peers"]:
            return _error("source must be one of your Macs")

        def fill(job: dict, incoming: Path, root: Path) -> dict:
            target, host = asyncio.run(peer_target(source))
            headers = auth() | {"Host": host}
            with httpx.Client(transport=peer_transport, headers=headers,
                              timeout=COPY_TIMEOUT) as client:
                listing = client.get(f"{target}/api/model-files", params={"name": name})
                listing.raise_for_status()
                data = listing.json()
                files = data.get("files") or []
                total = sum(int(f["size"]) for f in files)
                job["bytes_total"] = total
                if shutil.disk_usage(root).free < total + FREE_MARGIN:
                    raise OSError(f"not enough free space in {root}")
                # Progress is counted here: a big file arrives in parts at once, written into place,
                # so the folder's size would jump ahead of what has really arrived.
                job["_watch"] = None
                counted = threading.Lock()

                def advance(n: int) -> None:
                    with counted:
                        job["bytes_done"] += n

                for entry in files:
                    relative = Path(entry["path"])
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ValueError(f"unsafe file path from the other Mac: {entry['path']}")
                    dest = incoming / relative
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    received = fetch.fetch(client, f"{target}/api/model-file",
                                           {"name": name, "path": entry["path"]}, dest, int(entry["size"]), advance)
                    if dest.stat().st_size != int(entry["size"]):
                        raise OSError(f"{entry['path']}: size does not match the other Mac's copy")
                    # The other Mac reads the whole file before answering: a large file takes minutes.
                    theirs = client.get(f"{target}/api/model-file-sha256", timeout=httpx.Timeout(None, connect=5),
                                        params={"name": name, "path": entry["path"]})
                    theirs.raise_for_status()
                    if theirs.json().get("sha256") != received:
                        raise OSError(f"{entry['path']} arrived damaged (fingerprints differ)")
            return {"repo_id": name, "revision": data.get("revision"), "source": source,
                    "files": files}

        return start_into_store("copy", name, fill, {"source": source})


    async def fetch_peer(client: httpx.AsyncClient, url: str) -> dict:
        unreachable = {"url": url, "self": False, "reachable": False, "node": None, "models": None}
        routed = await router(url)
        if routed is None:
            return unreachable | {"error": "no address of this Mac answered"}
        target, host = routed
        if not trusted_link(urlparse(target).hostname or ""):
            # The key travels only over a Thunderbolt cable or Tailscale, never Wi-Fi.
            return unreachable | {"error": f"only reachable over Wi-Fi ({target}); connect a Thunderbolt cable"}
        try:
            node_r, models_r, jobs_r = await asyncio.gather(
                client.get(f"{target}/api/node", headers={"Host": host}),
                client.get(f"{target}/api/models", headers={"Host": host}),
                client.get(f"{target}/api/jobs", headers={"Host": host}))
            node_r.raise_for_status()
            models_r.raise_for_status()
            peer_jobs = jobs_r.json().get("jobs", []) if jobs_r.status_code == 200 else []
            engine_r = await client.get(f"{target}/api/engine", headers={"Host": host})
            peer_engine = engine_r.json() if engine_r.status_code == 200 else None
            return {"url": url, "self": False, "reachable": True, "error": None, "via": target,
                    "node": node_r.json(), "models": models_r.json(), "jobs": peer_jobs,
                    "engine": peer_engine}
        except (httpx.HTTPError, ValueError) as err:
            return unreachable | {"error": str(err) or type(err).__name__}

    @app.get("/api/cluster")
    async def cluster() -> dict:
        own_node, own_models = await asyncio.gather(
            asyncio.to_thread(node_info), asyncio.to_thread(_scan))
        headers = {"Authorization": f"Bearer {config.cluster_token()}"}
        async with httpx.AsyncClient(transport=peer_transport, headers=headers,
                                     timeout=PEER_TIMEOUT) as client:
            peers = await asyncio.gather(
                *(fetch_peer(client, url) for url in config.load()["peers"]))
        me = {"url": None, "self": True, "reachable": True, "error": None,
              "node": own_node, "models": own_models, "jobs": jobs.list(),
              "engine": await asyncio.to_thread(engine.status)}
        return {"nodes": [me, *peers]}

    async def cluster_macs() -> list[dict]:
        """Name, address, chip and model memory of every reachable Mac, this one first."""
        own = await asyncio.to_thread(node_info)
        macs = [{"name": own["name"], "url": None, **own["hardware"]}]

        async def one(client: httpx.AsyncClient, url: str) -> dict | None:
            try:
                target, host = await peer_target(url)
                reply = await client.get(f"{target}/api/node", headers=auth() | {"Host": host})
                data = reply.json()
                return {"name": data.get("name", url), "url": url, **(data.get("hardware") or {})}
            except (httpx.HTTPError, ValueError):
                return None

        async with httpx.AsyncClient(transport=peer_transport, timeout=PEER_TIMEOUT) as client:
            others = await asyncio.gather(*(one(client, u) for u in config.load()["peers"]))
        return macs + [m for m in others if m]

    @app.get("/api/preview")
    async def preview(link: str):
        try:
            parsed = parse_link(link)
        except ValueError as err:
            return _error(str(err))
        try:
            info = await asyncio.to_thread(hub_info, parsed.repo_id, parsed.revision)
        except LookupError as err:
            return _error(str(err), 404)
        return info | advisor.advise(info["size_bytes"], await cluster_macs(), parsed.repo_id)

    suggestions_cache: dict = {}

    @app.get("/api/suggestions")
    async def suggestions(fresh: bool = False):
        """Popular models for these Macs, with fit and speed for each; checked again every 12 hours."""
        macs = await cluster_macs()
        key = json.dumps([(m.get("name"), m.get("gpu_memory_bytes"), m.get("chip")) for m in macs])
        hit = suggestions_cache.get(key)
        if hit and not fresh and time.time() - hit[0] < 12 * 3600:
            return hit[1]
        try:
            groups = await asyncio.to_thread(suggest.build, macs, set())
        except Exception as err:  # no internet, Hugging Face down
            return _error(f"suggestions need Hugging Face, which did not answer: {err}", 502)
        result = {"groups": groups, "at": time.time()}
        suggestions_cache[key] = (time.time(), result)
        return result

    @app.get("/api/search")
    async def search(q: str = ""):
        if not q.strip():
            return {"results": []}
        try:
            return {"results": await asyncio.to_thread(hub_search, q.strip(), 20)}
        except Exception as err:  # network problems are shown to the person, not raised
            return _error(f"Hugging Face search failed: {err}", 502)

    async def body_and_forward(request: Request, path: str):
        """The JSON body, or the other Mac's answer when the request names one."""
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("name"), str):
            return None, _error("name is required")
        if body.get("node"):
            return None, await forward(body["node"], path, {"name": body["name"]})
        return body, None

    @app.post("/api/delete")
    async def delete_model(request: Request) -> JSONResponse:
        body, answered = await body_and_forward(request, "/api/delete")
        if answered is not None:
            return answered
        name = body["name"]
        model = await asyncio.to_thread(_find_model, name)
        if model is None:
            return _error(f"{name} is not on this Mac", 404)
        if model.source != "store":
            owner = {"lmstudio": "LM Studio", "hf-cache": "the Hugging Face cache",
                     "exo": "EXO"}.get(model.source, model.source)
            return _error(f"{name} belongs to {owner}; delete it there")
        await asyncio.to_thread(getattr(engine, "unload", lambda n: None), name)
        await asyncio.to_thread(shutil.rmtree, model.path)
        return JSONResponse({"deleted": name})

    @app.post("/api/unload")
    async def unload_model(request: Request) -> JSONResponse:
        body, answered = await body_and_forward(request, "/api/unload")
        if answered is not None:
            return answered
        if body["name"] in gguf_engine.status().get("loaded", []):
            await asyncio.to_thread(gguf_engine.stop)  # llama.cpp holds one model; stopping frees it
        else:
            await asyncio.to_thread(engine.unload, body["name"])
        return JSONResponse({"unloaded": body["name"]})

    def images_dir() -> Path:
        path = config.config_dir() / "images"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def prepare_image(body: dict):
        """Validate a picture request; returns (model, options) or an error response."""
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return _error("describe the picture you want")
        available = _image_models()
        if available and not _engine_present("images"):
            return _error(engine_on_the_way("images"), 503)
        editing = bool(body.get("image"))
        # With a photo: "edit" changes it from words (needs an editing model); "start" uses it as a
        # starting point (picture to picture), which most models can do.
        start_from = editing and body.get("mode") == "start"
        if start_from:
            available = [m for m in available if (images.capabilities(m.name) or {}).get("img2img")]
        elif editing:
            available = [m for m in available if images.can_edit(m.name)]
            if not available:
                return _error("editing a photo needs a FLUX.2 klein model, for example "
                              "mflux-community/flux2-klein-4b-mflux-q4")
        if not available:
            return _error("no image model is on this Mac yet; install one, for example "
                          "mflux-community/z-image-turbo-mflux-q4")
        wanted = body.get("model")
        model = next((m for m in available if m.name == wanted), None) if wanted else available[0]
        if model is None or images.family(model.name) is None:
            return _error(f"{wanted or model.name} is not an image model this Mac can run")
        fam = images.family(model.name)
        size = str(body.get("size") or "")
        if "x" in size:
            try:
                body["width"], body["height"] = (int(v) for v in size.split("x", 1))
            except ValueError:
                return _error("size must look like 1024x1024")
        source = None
        if editing:
            raw = str(body["image"]).split(",", 1)[-1]
            try:
                data = base64.b64decode(raw, validate=True)
            except ValueError:
                return _error("the photo could not be read")
            if len(data) > 30 * 1024 * 1024:
                return _error("the photo is larger than 30 MB")
            source = images_dir() / f"source-{secrets.token_hex(8)}.png"
            source.write_bytes(data)
        try:
            if editing and not start_from and not body.get("width"):
                width = height = None
            else:
                width, height = images.clean_size(int(body.get("width") or 1024), int(body.get("height") or 1024),
                                                  fam.max_side)
            steps = int(body["steps"]) if body.get("steps") else None
            seed = int(body["seed"]) if body.get("seed") not in (None, "") else None
            guidance = float(body["guidance"]) if body.get("guidance") not in (None, "") else None
            strength = min(0.95, max(0.05, float(body.get("strength") or 0.6))) if start_from else None
            count = max(1, min(4, int(body.get("count") or 1)))
        except (TypeError, ValueError):
            return _error("width, height, steps, seed, guidance and count must be numbers")
        options = {"width": width, "height": height, "steps": steps, "seed": seed}
        if guidance is not None:
            options["guidance"] = guidance
        negative = str(body.get("negative") or "").strip()[:1000]
        if negative:
            options["negative"] = negative
        if source is not None:
            options["source"] = source
        if start_from:
            options["strength"] = strength
            options["edit"] = False
        options["count"] = count
        return model, prompt, options

    picture_lock = threading.Lock()  # one picture at a time: each needs most of the memory

    def make_image(model, prompt: str, options: dict) -> Path:
        with picture_lock:
            # Pictures need most of the memory: move chat models (MLX and llama.cpp) out of the way first.
            for loaded in engine.status().get("loaded", []):
                getattr(engine, "unload", lambda n: None)(loaded)
            gguf_engine.stop()
            options = {k: v for k, v in options.items() if k != "count"}
            output = images_dir() / f"{secrets.token_hex(8)}.png"
            image_run(model.name, model.path, prompt, output, **options)
            return output

    def is_other_mac(node) -> bool:
        return bool(node) and node != (self_url or local_url(port))

    @app.get("/api/images/models")
    async def image_models(node: str | None = None):
        """Picture models on this Mac (or on ``node``, another of your Macs), each with the sizes,
        quality range and options it supports."""
        if is_other_mac(node):
            try:
                target, host = await peer_target(node)
                async with httpx.AsyncClient(transport=peer_transport, timeout=PEER_TIMEOUT) as client:
                    reply = await client.get(f"{target}/api/images/models", headers=auth() | {"Host": host})
                return JSONResponse(reply.json(), status_code=reply.status_code)
            except ValueError as err:
                return _error(str(err))
            except httpx.HTTPError as err:
                return _error(f"{node}: {err}", 502)
        found = await asyncio.to_thread(_image_models)
        return {"models": [{"name": m.name, "size": m.size_bytes, **images.capabilities(m.name)}
                           for m in found if images.capabilities(m.name)]}

    def image_elsewhere(node: str, body: dict) -> JSONResponse:
        """Have another of your Macs make the picture, then bring it into this Mac's gallery.

        The job here mirrors the other Mac's progress, so the page shows it like any picture.
        Pictures are never split across Macs: each one is made whole on one Mac.
        """
        if node not in config.load()["peers"]:
            return _error(f"{node} is not one of your Macs")
        ask = {k: v for k, v in body.items() if k != "node"}
        image = ask.get("image")
        if isinstance(image, str) and image.startswith("/api/images/"):  # a picture from this gallery
            local = images_dir() / image.rsplit("/", 1)[-1]
            if not _PICTURE.fullmatch(local.name) or not local.is_file():
                return _error("that picture is not on this Mac")
            ask["image"] = "data:image/png;base64," + base64.b64encode(local.read_bytes()).decode()

        def work(job: dict) -> None:
            job["elsewhere"] = node  # the other Mac does the work; pages count it there, not here
            target, host = asyncio.run(peer_target(node))
            with httpx.Client(transport=peer_transport, headers=auth() | {"Host": host},
                              timeout=COPY_TIMEOUT) as client:
                try:
                    made_on = client.get(f"{target}/api/node").json().get("name") or node
                except (httpx.HTTPError, ValueError):
                    made_on = urlparse(node).hostname or node
                job["made_on"] = made_on
                reply = client.post(f"{target}/api/images", json=ask)
                if reply.status_code != 200:
                    raise RuntimeError(f"{made_on}: " + str(reply.json().get("error") or reply.text[:200]))
                theirs_id = reply.json()["job"]["id"]
                while True:
                    theirs = next((j for j in client.get(f"{target}/api/jobs").json().get("jobs", [])
                                   if j.get("id") == theirs_id), None)
                    if theirs is None:
                        raise RuntimeError(f"{made_on} lost track of the picture")
                    for key in ("count", "done", "step", "steps"):
                        if key in theirs:
                            job[key] = theirs[key]
                    if theirs.get("status") == "failed":
                        raise RuntimeError(f"{made_on}: {theirs.get('error')}")
                    if theirs.get("status") == "done":
                        break
                    time.sleep(1)
                brought = []
                for picture in theirs.get("pictures") or []:
                    name = str(picture.get("url", "")).rsplit("/", 1)[-1]
                    if not _PICTURE.fullmatch(name):
                        continue
                    data = client.get(f"{target}/api/images/{name}")
                    data.raise_for_status()
                    output = images_dir() / name
                    if output.exists():
                        output = images_dir() / f"{secrets.token_hex(8)}.png"
                    output.write_bytes(data.content)
                    picture = picture | {"url": f"/api/images/{output.name}", "made_on": made_on,
                                         "created": round(time.time())}
                    output.with_suffix(".json").write_text(json.dumps(picture))
                    brought.append(picture)
                job["pictures"] = brought
                job["result"] = brought[0] if brought else None

        return JSONResponse({"job": jobs.start("image", str(ask.get("prompt") or "")[:80], work)})

    @app.post("/api/images")
    async def create_image(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        if is_other_mac(body.get("node")):
            return await asyncio.to_thread(image_elsewhere, str(body["node"]), body)
        prepared = await asyncio.to_thread(prepare_image, body)
        if isinstance(prepared, JSONResponse):
            return prepared
        model, prompt, options = prepared

        count = options.get("count", 1)
        first_seed = options.get("seed")
        if first_seed is None:
            first_seed = secrets.randbelow(2**31 - 8)  # chosen here so it is shown and can be reused

        def work(job: dict) -> None:
            job.update({"count": count, "done": 0, "step": 0, "steps": 0, "pictures": []})

            def progress(step: int, steps: int) -> None:
                job["step"], job["steps"] = step, steps

            for i in range(count):
                started = time.time()
                one = options | {"seed": first_seed + i}
                output = make_image(model, prompt, one | {"on_progress": progress})
                picture = {"url": f"/api/images/{output.name}", "prompt": prompt, "model": model.name,
                           "seed": first_seed + i, "width": one.get("width"), "height": one.get("height"),
                           "steps": one.get("steps") or images.family(model.name).steps,
                           "guidance": one.get("guidance"), "negative": one.get("negative"),
                           "seconds": round(time.time() - started, 1)}
                if not picture["width"]:
                    picture["width"], picture["height"] = images.png_size(output)
                picture["created"] = round(time.time())
                # Kept beside the picture, so the gallery and "make it again" survive restarts.
                output.with_suffix(".json").write_text(json.dumps(picture))
                job["pictures"] = job["pictures"] + [picture]
                job["done"] = i + 1
                job["result"] = job["pictures"][0]

        return JSONResponse({"job": jobs.start("image", prompt[:80], work)})

    _PICTURE = re.compile(r"[0-9a-f]{16}\.png")

    @app.get("/api/images")
    async def list_images() -> dict:
        """Pictures made on this Mac, newest first, with the settings that made them."""
        def read() -> list[dict]:
            found = []
            for meta in sorted(images_dir().glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:200]:
                try:
                    picture = json.loads(meta.read_text())
                except (OSError, ValueError):
                    continue
                if isinstance(picture, dict) and meta.with_suffix(".png").is_file():
                    found.append(picture)
            return found
        return {"pictures": await asyncio.to_thread(read)}

    @app.post("/api/images/delete")
    async def delete_image(request: Request):
        body = await request.json()
        name = str((body or {}).get("name") or "") if isinstance(body, dict) else ""
        if not _PICTURE.fullmatch(name):
            return _error("name a picture, such as 0123456789abcdef.png")
        path = images_dir() / name
        if not path.is_file():
            return _error("no such picture", 404)
        path.unlink()
        path.with_suffix(".json").unlink(missing_ok=True)
        return {"deleted": name}

    # ---------- 4K: enlarge a finished picture with SeedVR2 ----------

    def upscaler_path() -> Path | None:
        for root in _stores():
            try:
                folder = install.model_dir(root, images.UPSCALER_REPO)
            except ValueError:
                continue
            if all((folder / f).is_file() for f in images.UPSCALER_FILES):
                return folder
        return None

    @app.get("/api/images/upscaler")
    async def upscaler_state() -> dict:
        return {"installed": await asyncio.to_thread(upscaler_path) is not None, "size": images.UPSCALER_SIZE,
                "installing": any(j["kind"] == "install" and j["name"] == images.UPSCALER_REPO and j["status"] == "running"
                                  for j in jobs.list())}

    @app.post("/api/images/upscaler")
    async def install_upscaler(request: Request):
        if not from_this_mac(request):
            return _error("the upscaler is installed from the Mac itself", 403)
        if await asyncio.to_thread(upscaler_path) is not None:
            return _error("the 4K upscaler is already installed")
        return start_into_store("install", images.UPSCALER_REPO,
                                install_fill(images.UPSCALER_REPO, None, list(images.UPSCALER_FILES)),
                                {"link": images.UPSCALER_REPO, "files": list(images.UPSCALER_FILES)})

    @app.post("/api/images/upscale")
    async def upscale_image(request: Request):
        body = await request.json()
        name = str((body or {}).get("name") or "") if isinstance(body, dict) else ""
        if not _PICTURE.fullmatch(name) or not (images_dir() / name).is_file():
            return _error("name a picture made here, such as 0123456789abcdef.png")
        model_path = await asyncio.to_thread(upscaler_path)
        if model_path is None:
            return _error(f"4K needs the upscaler first: a one-time {images.UPSCALER_SIZE} download "
                          "(Pictures, then Make it 4K on any picture)", 409)
        source = images_dir() / name
        try:
            original = json.loads(source.with_suffix(".json").read_text())
        except (OSError, ValueError):
            original = {}
        resolution = 2160

        def work(job: dict) -> None:
            job.update({"count": 1, "done": 0, "step": 0, "steps": 0, "pictures": []})
            for loaded in engine.status().get("loaded", []):
                getattr(engine, "unload", lambda n: None)(loaded)
            started = time.time()
            output = images_dir() / f"{secrets.token_hex(8)}.png"
            upscale_run(model_path, source, output, resolution=resolution,
                        on_progress=lambda step, steps: job.update(step=step, steps=steps))
            width, height = images.png_size(output)
            picture = {**{k: original.get(k) for k in ("prompt", "model", "seed", "steps", "guidance", "negative")},
                       "url": f"/api/images/{output.name}", "width": width, "height": height,
                       "upscaled_from": name, "seconds": round(time.time() - started, 1), "created": round(time.time())}
            output.with_suffix(".json").write_text(json.dumps(picture))
            job["pictures"] = [picture]
            job["done"] = 1
            job["result"] = picture

        return JSONResponse({"job": jobs.start("image", "4K: " + str(original.get("prompt") or name)[:70], work)})

    @app.get("/api/images/{name}")
    async def get_image(name: str):
        path = images_dir() / name
        if "/" in name or ".." in name or not name.endswith(".png") or not path.is_file():
            return _error("no such picture", 404)
        return FileResponse(path, media_type="image/png")

    @app.post("/v1/images/generations")
    async def openai_image(request: Request) -> JSONResponse:
        body = await request.json()
        prepared = await asyncio.to_thread(prepare_image, body if isinstance(body, dict) else {})
        if isinstance(prepared, JSONResponse):
            return prepared
        try:
            output = await asyncio.to_thread(make_image, *prepared)
        except RuntimeError as err:
            return _error(str(err), 500)
        data = base64.b64encode(output.read_bytes()).decode()
        return JSONResponse({"created": int(output.stat().st_mtime), "data": [{"b64_json": data}]})

    @app.get("/api/connect")
    async def connect() -> dict:
        """What other apps need in order to use this Mac's models."""
        program = str(Path(sys.executable).parent / "cluster")
        return {
            "base_url": f"http://127.0.0.1:{port}",
            "openai_base_url": f"http://127.0.0.1:{port}/v1",
            "claude_code_command": f"claude mcp add --scope user offivelle-cluster -- {program} mcp",
            "mcp_program": program,
        }

    def live_self() -> dict:
        return {"name": computer_name(), "metrics": sampler.snapshot(), "requests": activity.snapshot(),
                "loaded": engine.status().get("loaded", []) + gguf_engine.status().get("loaded", []),
                "split": [n for n, r in split_ranks.items() if r.running()],
                "jobs": [j for j in jobs.list() if j["status"] == "running"]}

    @app.get("/api/live/self")
    async def live_this_mac() -> dict:
        return await asyncio.to_thread(live_self)

    @app.get("/api/live")
    async def live_all() -> dict:
        """Every Mac's live readings, fetched side by side with a short timeout."""
        async def peer(client: httpx.AsyncClient, url: str) -> dict:
            try:
                target, host = await peer_target(url)
                reply = await client.get(f"{target}/api/live/self", headers=auth() | {"Host": host})
                if reply.status_code == 404:
                    return {"url": url, "self": False, "reachable": False,
                            "error": "this Mac runs an older Offivelle Cluster; update it to see live readings"}
                return {"url": url, "self": False, "reachable": True, **reply.json()}
            except (ValueError, httpx.HTTPError) as err:
                return {"url": url, "self": False, "reachable": False, "error": str(err) or type(err).__name__}

        async with httpx.AsyncClient(transport=peer_transport, timeout=httpx.Timeout(2.5, connect=1.5)) as client:
            own, *peers = await asyncio.gather(asyncio.to_thread(live_self),
                                               *(peer(client, u) for u in config.load()["peers"]))
        return {"nodes": [{"url": None, "self": True, "reachable": True, **own}, *peers], "at": time.time()}

    @app.get("/api/engine")
    async def engine_status() -> dict:
        return await asyncio.to_thread(engine.status)

    # --- first-run setup -----------------------------------------------------
    def setup_state() -> dict:
        data = config.load()
        models = _usable_models() + _usable_models(("image",))
        dev_engines = Path(__file__).resolve().parents[3] / ".engines"
        found = onboarding.state(config.config_dir() / "engines", data["stores"], data["peers"],
                                 len(models), dev_engines=dev_engines)
        found["parts"]["llama_cpp"] = gguf.find_server() is not None
        found["parts"]["readings"] = metrics.find_macmon() is not None  # Offivelle Cluster's copy or Homebrew's
        found["parts"]["tools"] = all(kits.installed(k) for k in kits.KITS)
        return found

    @app.get("/api/setup/state")
    async def api_setup_state() -> dict:
        return await asyncio.to_thread(setup_state)

    @app.post("/api/setup/store")
    async def api_setup_store(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("set up this Mac from its own page", 403)
        folder = str(((await request.json()) or {}).get("folder") or "").strip()
        if not folder:
            return _error("choose a folder for your models")
        path = Path(folder).expanduser()
        try:
            await asyncio.to_thread(scanner.init_store, path)
        except OSError as err:
            return _error(f"that folder cannot be used: {err}")
        await asyncio.to_thread(config.add_store, path)
        return JSONResponse({"folder": str(path)})

    @app.post("/api/setup/engine-install")
    async def api_setup_engine_install(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("set up this Mac from its own page", 403)
        which = str(((await request.json()) or {}).get("which") or "all")
        if which not in ("text", "images", "readings", "all"):
            return _error("unknown engine")
        job, already = install_engine_job(which)
        return JSONResponse({"job": job, "already": True} if already else {"job": job})

    @app.get("/api/fastlink/status")
    async def api_fastlink_status() -> dict:
        # Read-only: where this Mac stands on the Thunderbolt 4 RDMA unlock. The actual
        # install needs Recovery + a password and is run by hand (cluster rdma-unlock).
        # Reads the hardware already cached by node_info (kept warm by the page's own
        # polling), without forcing a fresh probe — a fresh RDMA probe can block for seconds.
        rdma = hardware_cache.get("rdma") or {}
        gen = hardware_cache.get("thunderbolt_generation")
        active = bool(rdma.get("active_devices"))
        build = hardware_cache.get("macos_build", "")

        def work() -> dict:
            from orchard import kit
            found = rdma_unlock.detect(config.config_dir(), kit.root(), gen, active, build=build)
            return found | {"build": build, "macos": hardware_cache.get("macos", ""),
                            "kit_url": rdma_unlock.KIT_DOWNLOAD}
        return await asyncio.to_thread(work)

    # The fast-link steps that need the administrator password run in Terminal, where the
    # person types it; these open Terminal with the right command, from the Mac itself only.
    FASTLINK_STEPS = {"check": "rdma-unlock check", "install": "rdma-unlock install",
                      "activate": "rdma-unlock activate", "undo": "rdma-unlock undo"}

    @app.post("/api/fastlink/run")
    async def api_fastlink_run(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("run the fast-link steps at the Mac itself", 403)
        step = str(((await request.json()) or {}).get("step") or "")
        if step not in FASTLINK_STEPS:
            return _error("unknown step")
        program = Path(sys.executable).parent / "cluster"
        script = config.config_dir() / f"fastlink-{step}.command"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("#!/bin/zsh\n"
                          f"clear; echo 'Offivelle Cluster fast link: {step}'; echo\n"
                          f"{shlex.quote(str(program))} {FASTLINK_STEPS[step]}\n"
                          "echo; echo 'You can close this window. The Offivelle Cluster page updates by itself.'\n")
        script.chmod(0o700)
        await asyncio.to_thread(subprocess.run, ["open", "-a", "Terminal", str(script)], check=False)
        return JSONResponse({"opened": step})

    @app.post("/api/cable/fix")
    async def api_cable_fix(request: Request) -> JSONResponse:
        """A cable in a port macOS gives no network connection: open Terminal with the fix (it needs the password)."""
        if not from_this_mac(request):
            return _error("fix the cable's network at the Mac itself", 403)
        from orchard.node import interfaces

        missing = await asyncio.to_thread(interfaces.current_ports_without_network)
        if not missing:
            return JSONResponse({"opened": False})
        script = config.config_dir() / "cable-network.command"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(interfaces.cable_fix_script(missing))
        script.chmod(0o700)
        await asyncio.to_thread(subprocess.run, ["open", "-a", "Terminal", str(script)], check=False)
        return JSONResponse({"opened": True, "ports": [number for number, _, _ in missing]})

    @app.post("/api/fastlink/xcode")
    async def api_fastlink_xcode(request: Request) -> JSONResponse:
        """Apple's developer tools (to build the helper): macOS shows its own install window."""
        if not from_this_mac(request):
            return _error("install the developer tools at the Mac itself", 403)
        await asyncio.to_thread(subprocess.run, ["xcode-select", "--install"], check=False,
                                capture_output=True)
        return JSONResponse({"asked": True})

    @app.get("/guide/fastlink")
    async def fastlink_guide() -> Response:
        from orchard import kit
        guide = kit.root() / "docs" / "tb4-rdma-unlock.md"
        if not guide.is_file():
            return _error("the guide is not in this installation", 404)
        return Response(guide.read_text(), media_type="text/plain; charset=utf-8")

    @app.get("/api/setup/key")
    async def api_setup_key(request: Request) -> JSONResponse:
        # The cluster key, to type into a second Mac. Only ever shown on this Mac's own page.
        if not from_this_mac(request):
            return _error("the key is shown only on the Mac itself", 403)
        from orchard import release
        url = self_url or local_url(port)
        key = config.cluster_token()
        return JSONResponse({"key": key, "url": url, "name": computer_name(),
                             "install_line": release.install_line(), "join_line": release.join_line(url, key)})

    @app.post("/api/setup/join")
    async def api_setup_join(request: Request) -> JSONResponse:
        # Run on the NEW Mac: take the first Mac's address + key, join its cluster.
        if not from_this_mac(request):
            return _error("join from this Mac's own page", 403)
        body = (await request.json()) or {}
        url = str(body.get("url") or "").strip()
        key = str(body.get("key") or "").strip()
        parsed = urlparse(url) if url else None
        if not parsed or parsed.scheme not in ("http", "https") or not parsed.hostname:
            return _error("the other Mac's address should look like http://Name.local:7420")
        if not allowed_peer_host(parsed.hostname):
            return _error("use the other Mac's .local name or a private address")
        if not key:
            return _error("paste the key from the other Mac")
        # Joining replaces this Mac's cluster key. Harmless on a fresh Mac, but if it is
        # already connected to a cluster, replacing the key would quietly cut it off from the
        # Macs it knows. Refuse unless the person explicitly asked to replace it.
        if config.load()["peers"] and not bool(body.get("replace")):
            return _error("This Mac is already connected to other Macs. Replacing the key would "
                          "disconnect them. Send it again to replace anyway.", 409)
        await asyncio.to_thread(config.set_cluster_token, key)
        await asyncio.to_thread(config.add_peer, url)
        return JSONResponse({"peers": config.load()["peers"]})

    add_gateway(app, engine=engine, local_models=_usable_models, engine_models=_engine_models,
                peers=lambda: config.load()["peers"], peer_target=peer_target, auth=auth,
                transport=peer_transport, my_name=computer_name, awake=awake,
                on_speed=stats.record, extra_routes=split_routes, activity=activity, before_local=room.before_mlx,
                extra_models=lambda: cloud.models() + [(m.name, f"{computer_name()} (GGUF, llama.cpp)")
                                                        for m in gguf_models()] + [
                    (f"split/{n}", "all your Macs together (split)")
                    for n, r in split_ranks.items() if r.rank == 0 and r.running()])

    @app.get("/api/cloud")
    async def cloud_status() -> dict:
        return {"keys": {p: bool(await asyncio.to_thread(cloud.get_key, p)) for p in cloud_keys.PROVIDERS},
                "subscriptions": subscriptions.available(), "note": PROVIDERS_NOTE}

    @app.post("/api/cloud-keys")
    async def set_cloud_key(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("keys can only be changed on the Mac itself", 403)
        body = await request.json()
        provider = body.get("provider") if isinstance(body, dict) else None
        if provider not in cloud_keys.PROVIDERS:
            return _error("provider must be anthropic or openai")
        key = body.get("key")
        if key is not None and (not isinstance(key, str) or len(key) > 500):
            return _error("that does not look like an API key")
        await asyncio.to_thread(cloud_keys.set_key, provider, (key or "").strip() or None)
        return JSONResponse({"provider": provider, "set": bool(key)})

    async def own_api(path: str, body: dict) -> dict:
        """Call this service's own AI routes, so routing to other Macs and cloud models applies."""
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=5)) as client:
            reply = await client.post(f"http://127.0.0.1:{port}{path}", json=body)
        data = reply.json()
        if reply.status_code != 200:
            error = data.get("error", data)
            raise RuntimeError(error.get("message", str(error)) if isinstance(error, dict) else str(error))
        return data

    async def embed_texts(model: str, texts: list[str]) -> list[list[float]]:
        if embed is not None:
            return embed(model, texts)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 32):
            data = await own_api("/v1/embeddings", {"model": model, "input": texts[start:start + 32]})
            vectors += [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        return vectors

    async def chat_once(model: str, messages: list[dict]) -> str:
        if chat is not None:
            return chat(model, messages)
        data = await own_api("/v1/chat/completions", {"model": model, "messages": messages,
                                                      "max_tokens": 4096})
        return data["choices"][0]["message"].get("content") or ""

    def voice_model(kind: str, wanted: str | None):
        found = [m for m in _usable_models((kind,)) if not wanted or m.name == wanted]
        return found[0] if found else None

    async def engine_call(path: str, **kwargs) -> httpx.Response:
        url, key = await asyncio.to_thread(engine.ensure, _engine_models())
        async with httpx.AsyncClient(transport=peer_transport, timeout=httpx.Timeout(600, connect=10)) as client:
            return await client.post(url + path, headers={"Authorization": f"Bearer {key}"}, **kwargs)

    @app.post("/api/voice/transcribe")
    async def transcribe(request: Request):
        body = await request.json()
        model = await asyncio.to_thread(voice_model, "listen", (body or {}).get("model"))
        if model is None:
            return _error("no speech-to-text model is on this Mac; install "
                          "mlx-community/whisper-large-v3-turbo-q4")
        try:
            audio = base64.b64decode(str((body or {}).get("audio", "")).split(",", 1)[-1], validate=True)
        except ValueError:
            return _error("the recording could not be read")
        try:
            reply = await engine_call("/v1/audio/transcriptions", data={"model": engine_id(model.name)},
                                      files={"file": ("recording.wav", audio, "audio/wav")})
            data = reply.json()
            if reply.status_code != 200:
                error = data.get("error", data)
                message = error.get("message", str(error)) if isinstance(error, dict) else str(error)
                return _error(f"could not turn the recording into text: {message}", 502)
            return JSONResponse({"text": data.get("text", "")})
        except (RuntimeError, httpx.HTTPError, ValueError) as err:
            return _error(f"could not turn the recording into text: {err}", 502)

    @app.post("/api/voice/speak")
    async def speak(request: Request):
        body = await request.json()
        text = str((body or {}).get("text") or "").strip()
        model = await asyncio.to_thread(voice_model, "speak", (body or {}).get("model"))
        if model is None:
            return _error("no text-to-speech model is on this Mac; install mlx-community/Kokoro-82M-bf16")
        if not text:
            return _error("nothing to say")
        try:
            reply = await engine_call("/v1/audio/speech", json={
                "model": engine_id(model.name), "input": text[:4000],
                "voice": (body or {}).get("voice") or "af_heart", "response_format": "wav"})
        except (RuntimeError, httpx.HTTPError) as err:
            return _error(f"could not speak: {err}", 502)
        if reply.status_code != 200:
            return _error(f"could not speak: {reply.text[:300]}", 502)
        return Response(reply.content, media_type="audio/wav")

    @app.post("/v1/audio/transcriptions")
    async def app_transcribe(request: Request):
        form = await request.form()
        upload, name = form.get("file"), str(form.get("model") or "")
        model = await asyncio.to_thread(voice_model, "listen", name or None)
        if model is None or upload is None:
            return _error(f"no speech-to-text model {name} on this Mac", 404)
        try:
            reply = await engine_call("/v1/audio/transcriptions", data={"model": engine_id(model.name)},
                                      files={"file": (upload.filename, await upload.read(), upload.content_type)})
        except (RuntimeError, httpx.HTTPError) as err:
            return _error(str(err), 502)
        return Response(reply.content, status_code=reply.status_code, media_type=reply.headers.get("content-type"))

    @app.post("/v1/audio/speech")
    async def app_speech(request: Request):
        body = await request.json()
        model = await asyncio.to_thread(voice_model, "speak", (body or {}).get("model"))
        if model is None:
            return _error("no text-to-speech model on this Mac", 404)
        try:
            reply = await engine_call("/v1/audio/speech", json=dict(body, model=engine_id(model.name)))
        except (RuntimeError, httpx.HTTPError) as err:
            return _error(str(err), 502)
        return Response(reply.content, status_code=reply.status_code, media_type=reply.headers.get("content-type"))

    def split_mode(model) -> str | None:
        python = split.engine_python()
        models_dir = split.mlx_lm_models_dir(python) if python else None
        model_type = str(documents_json(model.path / "config.json").get("model_type", ""))
        modes = split.supported_modes(models_dir, model_type) if models_dir else []
        return "pipeline" if "pipeline" in modes else ("tensor" if modes else None)

    @app.post("/api/split")
    async def start_split(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("start a split from the Mac's own page", 403)
        body = await request.json()
        name = str((body or {}).get("name") or "")
        model = next((m for m in await asyncio.to_thread(_usable_models) if m.name == name), None)
        if model is None:
            return _error(f"{name} is not on this Mac", 404)
        mode = await asyncio.to_thread(split_mode, model)
        if mode is None:
            return _error(f"MLX cannot split this kind of model ({name}) across Macs")
        mine = await asyncio.to_thread(thunderbolt_addresses)
        if not mine:
            return _error("splitting needs a Thunderbolt cable between the Macs (Wi-Fi is not used yet)")
        partners = []
        async with httpx.AsyncClient(transport=peer_transport, timeout=PEER_TIMEOUT) as client:
            for peer in config.load()["peers"]:
                try:
                    target, host = await peer_target(peer)
                    data = (await client.get(f"{target}/api/models", headers=auth() | {"Host": host})).json()
                except (ValueError, httpx.HTTPError):
                    continue
                names = [m["name"] for s in data.get("stores", []) for m in s.get("models", [])]
                names += [m["name"] for m in data.get("foreign", [])]
                if name in names:
                    partners.append((peer, target, host))
        if not partners:
            return _error(f"{name} is only on this Mac. Copy it to another Mac first, then split it.")
        hardware = [node_info()["hardware"]]
        mac_names = [computer_name()]
        async with httpx.AsyncClient(transport=peer_transport, timeout=PEER_TIMEOUT) as client:
            for peer, target, host in partners:
                try:
                    node = (await client.get(f"{target}/api/node", headers=auth() | {"Host": host})).json()
                    hardware.append(node.get("hardware") or {})
                    mac_names.append(node.get("name") or peer)
                except (httpx.HTTPError, ValueError):
                    hardware.append({})
                    mac_names.append(peer)
        # With three or more Macs, leave out any too small for an equal share.
        kept = split.keep_for_split(advisor.memory_needed(model.size_bytes or 0),
                                    [h.get("gpu_memory_bytes", 0) for h in hardware])
        partners = [partners[i - 1] for i in kept[1:]]
        hardware = [hardware[i] for i in kept]
        mac_names = [mac_names[i] for i in kept]
        # Which cable joins which Macs, from each Mac's port IDs: the ring runs around that loop.
        loop = topology.ring(hardware)
        if loop is None and len(hardware) > 2:
            return _error(f"To run one model across {len(hardware)} Macs, connect them in a loop with "
                          "Thunderbolt cables: each Mac to the next, and the last one back to this Mac. "
                          "The Macs page shows what each Mac is connected to.")
        if loop is not None:
            partners = [partners[i - 1] for i in loop.order[1:]]
            hardware = [hardware[i] for i in loop.order]
            mac_names = [mac_names[i] for i in loop.order]
            addresses = loop.addresses
        else:  # two Macs, one of them running an Offivelle Cluster that does not report port IDs yet
            addresses = [mine[0]] + [urlparse(t).hostname for _, t, _ in partners]
        hosts = split.hostfile(addresses)
        cable_devices = loop.devices if loop is not None else None
        backend = split.transport(hardware, cable_devices)
        rdma_devices = ([[f"rdma_{d}"] for d in cable_devices] if backend == "jaccl" and cable_devices
                        else [list((h.get("rdma") or {}).get("active_devices") or []) for h in hardware])
        coordinator = addresses[0]
        if name in split_ranks:
            await asyncio.to_thread(split_ranks.pop(name).stop)
        await asyncio.to_thread(engine.stop)  # free memory for the split
        await asyncio.to_thread(gguf_engine.stop)
        started: list[tuple[str, str]] = []

        async def undo(message: str, status: int):
            """Stop the parts already started, so nothing keeps holding memory."""
            rank0 = split_ranks.pop(name, None)
            if rank0 is not None:
                await asyncio.to_thread(rank0.stop)
            async with httpx.AsyncClient(transport=peer_transport, timeout=PEER_TIMEOUT) as client:
                for target, host in started:
                    try:
                        await client.post(f"{target}/api/split/stop", json={"name": name},
                                          headers=auth() | {"Host": host})
                    except httpx.HTTPError:
                        pass
            return _error(message, status)

        async with httpx.AsyncClient(transport=peer_transport, timeout=COPY_TIMEOUT) as client:
            for rank, (peer, target, host) in enumerate(partners, start=1):
                try:
                    reply = await client.post(f"{target}/api/split/rank", headers=auth() | {"Host": host},
                                              json={"name": name, "rank": rank, "hosts": hosts, "mode": mode,
                                                    "backend": backend, "rdma": rdma_devices,
                                                    "coordinator": coordinator})
                except httpx.HTTPError as err:
                    return await undo(f"{peer} could not start its part: {err}", 502)
                if reply.status_code != 200:
                    return await undo(f"{peer} could not start its part: {reply.text[:200]}", 502)
                started.append((target, host))
        try:
            extra = split.jaccl_env(rdma_devices, coordinator, 0) if backend == "jaccl" else {}
            rank0 = split.start_rank(name, model.path, 0, hosts, mode, config.config_dir() / "logs",
                                     launcher=split_launcher, extra_env=extra)
        except RuntimeError as err:
            return await undo(str(err), 503)
        split_ranks[name] = rank0
        for _ in range(240):
            if not rank0.running():
                return await undo("the split stopped while starting; see logs/split-rank0.log", 502)
            if await asyncio.to_thread(split_is_ready, rank0.http_port):
                break
            await asyncio.sleep(1)
        else:
            return await undo("the split did not become ready in 4 minutes", 504)
        split_info[name] = {"mode": mode, "backend": backend, "macs": mac_names,
                            "size_bytes": model.size_bytes,
                            "memory": [h.get("gpu_memory_bytes", 0) for h in hardware]}
        return JSONResponse({"model": f"split/{name}", "mode": mode, "macs": len(addresses),
                             "link": "the Thunderbolt cable with RDMA" if backend == "jaccl" else "the Thunderbolt cable (without RDMA)"})

    @app.post("/api/split/rank")
    async def start_split_rank(request: Request) -> JSONResponse:
        body = await request.json()
        name = str((body or {}).get("name") or "")
        model = next((m for m in await asyncio.to_thread(_usable_models) if m.name == name), None)
        if model is None:
            return _error(f"{name} is not on this Mac", 404)
        await asyncio.to_thread(engine.stop)
        await asyncio.to_thread(gguf_engine.stop)
        try:
            rank = int(body["rank"])
            if name in split_ranks:
                await asyncio.to_thread(split_ranks.pop(name).stop)
            extra = (split.jaccl_env(body["rdma"], str(body["coordinator"]), rank)
                     if body.get("backend") == "jaccl" else {})
            split_ranks[name] = split.start_rank(name, model.path, rank, str(body["hosts"]),
                                                 str(body.get("mode", "tensor")), config.config_dir() / "logs",
                                                 launcher=split_launcher, extra_env=extra)
        except (RuntimeError, KeyError, ValueError) as err:
            return _error(str(err), 503)
        return JSONResponse({"started": name})

    @app.post("/api/split/stop")
    async def stop_split(request: Request) -> JSONResponse:
        body = await request.json()
        name = str((body or {}).get("name") or "")
        rank = split_ranks.pop(name, None)
        split_info.pop(name, None)
        if rank is not None:
            await asyncio.to_thread(rank.stop)
        if from_this_mac(request):
            async with httpx.AsyncClient(transport=peer_transport, timeout=PEER_TIMEOUT) as client:
                for peer in config.load()["peers"]:
                    try:
                        target, host = await peer_target(peer)
                        await client.post(f"{target}/api/split/stop", json={"name": name},
                                          headers=auth() | {"Host": host})
                    except (ValueError, httpx.HTTPError):
                        pass
        return JSONResponse({"stopped": name})

    @app.get("/api/split")
    async def split_status() -> dict:
        return {"running": [{"name": n, "rank": r.rank, **(split_info.get(n, {}) if r.rank == 0 else {})}
                            for n, r in split_ranks.items() if r.running()]}

    run_tool = tool_run or tools.run

    def follow(job: dict):
        """Turn the tool's lines into progress the page shows: stage, step, loss over time."""
        def on_line(line: str) -> None:
            found = tools.parse_progress_line(line)
            if not found:
                return
            if "stage" in found:
                job["stage"] = found["stage"]
            if "loss" in found:
                job.update(stage="Training", step=found["step"], loss=found["loss"])
                job["losses"] = (job.get("losses") or [])[-199:] + [[found["step"], found["loss"]]]
                first = job.setdefault("_first", (found["step"], time.time()))
                if found.get("per_second"):
                    job["per_second"] = found["per_second"]
                elif found["step"] > first[0] and time.time() > first[1]:
                    job["per_second"] = round((found["step"] - first[0]) / (time.time() - first[1]), 2)
                if "peak_gb" in found:
                    job["peak_gb"] = found["peak_gb"]
            if "val_loss" in found:
                job["val_loss"] = found["val_loss"]
        return on_line

    @app.post("/api/convert")
    async def convert_model(request: Request) -> JSONResponse:
        body = await request.json()
        source = str((body or {}).get("source") or "").strip()
        bits = (body or {}).get("bits")
        if bits not in (None, 3, 4, 5, 6, 8):
            return _error("bits must be 3, 4, 5, 6 or 8")
        python = split.engine_python()
        if python is None:
            return _error("the engine is not installed on this Mac", 503)
        local = await asyncio.to_thread(_find_model, source)
        if local is not None:
            hf_source, base = str(local.path), source.split("/")[-1]
        else:
            try:
                link = parse_link(source)
            except ValueError as err:
                return _error(str(err))
            hf_source, base = link.repo_id, link.repo_id.split("/")[-1]
        name = f"converted/{base}-{bits}bit" if bits else f"converted/{base}"

        def fill(job: dict, incoming: Path, root: Path) -> dict:
            out, cache = incoming / "model", incoming / "hf-cache"
            job["stage"] = "Starting"
            run_tool(tools.convert_command(python, hf_source, out, bits), config.config_dir() / "logs" / "convert.log",
                     {"HF_HUB_CACHE": str(cache)}, on_line=follow(job))
            job["stage"] = "Saving"
            shutil.rmtree(cache, ignore_errors=True)
            for item in out.iterdir():
                item.rename(incoming / item.name)
            out.rmdir()
            job["result"] = {"repo_id": name}
            return {"repo_id": name, "source": hf_source, "converted_bits": bits}

        return start_into_store("convert", name, fill)

    @app.post("/api/train")
    async def train_model(request: Request) -> JSONResponse:
        body = await request.json()
        base_name = str((body or {}).get("base") or "")
        label = re.sub(r"[^A-Za-z0-9._-]+", "-", str((body or {}).get("name") or "")).strip("-.")[:60]
        iters = int((body or {}).get("iters") or 600)
        base = await asyncio.to_thread(_find_model, base_name)
        if base is None or not label:
            return _error("choose a model on this Mac and a name for the new one")
        python = split.engine_python()
        if python is None:
            return _error("the engine is not installed on this Mac", 503)
        scratch = config.config_dir() / "training" / label
        try:
            counts = tools.prepare_training_data(str(body.get("data") or ""), scratch / "data")
        except ValueError as err:
            return _error(str(err))

        def fill(job: dict, incoming: Path, root: Path) -> dict:
            await_free = getattr(engine, "stop", lambda: None)
            await_free()  # training needs the memory
            log = config.config_dir() / "logs" / f"train-{label}.log"
            job.update(stage="Getting ready", step=0, steps=iters, base=base_name, examples=counts[0])
            run_tool(tools.lora_command(python, base.path, scratch / "data", scratch / "adapters", iters), log, None,
                     on_line=follow(job))
            job.update(stage="Merging what it learned", step=iters)
            out = incoming / "model"
            run_tool(tools.fuse_command(python, base.path, scratch / "adapters", out), log, None, on_line=follow(job))
            for item in out.iterdir():
                item.rename(incoming / item.name)
            out.rmdir()
            job["result"] = {"repo_id": f"trained/{label}"}
            return {"repo_id": f"trained/{label}", "base": base_name, "examples": counts[0], "iters": iters}

        return start_into_store("train", f"trained/{label}", fill)

    @app.get("/api/documents")
    async def list_documents() -> dict:
        return {"collections": await asyncio.to_thread(documents.collections)}

    @app.post("/api/documents")
    async def add_document(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("documents can only be changed on the Mac itself", 403)
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        collection = str(body.get("collection") or "").strip()[:80]
        filename = Path(str(body.get("filename") or "")).name[:200]
        model = (body.get("embed_model") or await asyncio.to_thread(documents.embed_model_of, collection)
                 or await asyncio.to_thread(default_embedder))
        if not collection or not filename or not model:
            return _error("collection, filename and an embedding model are needed")
        try:
            # Office files are read by a separate program: never on the service's own thread.
            text = await asyncio.to_thread(documents.extract_text, filename,
                                           base64.b64decode(str(body.get("data") or ""), validate=True))
        except (ValueError, TypeError) as err:
            return _error(f"could not read {filename}: {err}")
        except Exception as err:  # damaged PDF files raise many kinds of errors
            return _error(f"could not read {filename}: {err}")
        passages = documents.split(text)
        if not passages:
            return _error(f"no text found in {filename} (scanned pages need 'Read a scanned page' first)")
        try:
            vectors = await embed_texts(model, passages)
        except (RuntimeError, httpx.HTTPError, KeyError, ValueError) as err:
            return _error(f"the embedding model failed: {err}", 502)
        count = await asyncio.to_thread(documents.add, collection, filename, passages, vectors, model)
        return JSONResponse({"collection": collection, "file": filename, "passages": count})

    def default_embedder() -> str | None:
        """The embedding model to use when none was chosen: the smallest one installed on this Mac."""
        found = [m for m in _usable_models() if re.search(r"embed", m.name, re.I)]
        return min(found, key=lambda m: m.size_bytes or 0).name if found else None

    @app.get("/api/documents/files")
    async def collection_files(collection: str = "") -> dict:
        return {"collection": collection, "files": await asyncio.to_thread(documents.files, collection),
                "embed_model": await asyncio.to_thread(documents.embed_model_of, collection),
                "default_embedder": await asyncio.to_thread(default_embedder)}

    @app.post("/api/documents/remove-file")
    async def remove_document_file(request: Request):
        if not from_this_mac(request):
            return _error("documents can only be changed on the Mac itself", 403)
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        removed = await asyncio.to_thread(documents.remove_source, str(body.get("collection") or ""), str(body.get("source") or ""))
        if not removed:
            return _error("no such file in that collection", 404)
        return {"removed": body.get("source"), "passages": removed}

    CHAT_FILE_CHARS = 60_000  # longer files are indexed and searched instead of pasted whole

    @app.post("/api/documents/read")
    async def read_for_chat(request: Request):
        """The text of a file attached to a chat message."""
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        filename = Path(str(body.get("filename") or "")).name[:200]
        try:
            text = await asyncio.to_thread(documents.extract_text, filename, base64.b64decode(str(body.get("data") or ""), validate=True))
        except Exception as err:  # broken PDFs and odd encodings raise many kinds of errors
            return _error(f"could not read {filename}: {err}")
        text = text.strip()
        if not text:
            return _error(f"no text found in {filename}; for a scanned page, attach it as a picture and use Read a scanned page")
        return {"filename": filename, "text": text[:CHAT_FILE_CHARS], "chars": len(text), "truncated": len(text) > CHAT_FILE_CHARS}

    @app.post("/api/documents/ask")
    async def ask_documents(request: Request) -> JSONResponse:
        body = await request.json()
        collection = str((body or {}).get("collection") or "")
        question = str((body or {}).get("question") or "").strip()
        model = (body or {}).get("model")
        embed_model = await asyncio.to_thread(documents.embed_model_of, collection)
        if embed_model is None:
            return _error(f"there is no collection named {collection!r}", 404)
        if not question or not model:
            return _error("a question and a chat model are needed")
        try:
            (vector,) = await embed_texts(embed_model, [question])
            found = await asyncio.to_thread(documents.search, collection, vector)
            answer = await chat_once(model, documents.prompt(question, found))
        except (RuntimeError, httpx.HTTPError, KeyError, ValueError) as err:
            return _error(str(err), 502)
        return JSONResponse({"answer": answer, "sources": found})

    # ---------- chat with tools: web, documents, Python, connectors ----------

    @app.get("/api/tools")
    async def tool_settings() -> dict:
        return await asyncio.to_thread(toolbox.public_settings)

    @app.post("/api/tools")
    async def change_tool_settings(request: Request):
        if not from_this_mac(request):
            return _error("tools and connectors can only be changed on the Mac itself", 403)
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        try:
            return await asyncio.to_thread(toolbox.change, body)
        except ValueError as err:
            return _error(str(err))

    @app.post("/api/tools/check")
    async def check_connector(request: Request):
        """Connect to one connector and list what it offers (from Settings)."""
        if not from_this_mac(request):
            return _error("connectors can only be checked on the Mac itself", 403)
        body = await request.json()
        server = next((s for s in toolbox.settings()["mcp_servers"] if s["name"] == (body or {}).get("name")), None)
        if server is None:
            return _error("no connector has that name", 404)
        try:
            found = await asyncio.wait_for(connectors.list_tools(server), timeout=90)
        except Exception as err:
            return _error(f"{server['name']} did not start: {err}", 502)
        return {"name": server["name"], "tools": found}

    # --- the extra tools: install, run for other apps, memory, Docker add-ons -------------------
    @app.get("/api/tools/kits")
    async def tool_kits() -> dict:
        allowed = toolbox.settings()
        return {"kits": await asyncio.to_thread(kits.status), "docker": await asyncio.to_thread(addons.docker_state),
                "searxng_url": allowed["searxng_url"], "firecrawl_url": allowed["firecrawl_url"],
                "firecrawl_guide": addons.FIRECRAWL_GUIDE}

    @app.post("/api/tools/kits/install")
    async def install_tool_kits(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("tools can only be installed on the Mac itself", 403)
        which = str(((await request.json()) or {}).get("which") or "all")
        if which != "all" and which not in kits.KITS:
            return _error("unknown tool")

        def work(job: dict) -> None:
            if which == "all":
                failed = kits.install_missing()
                if failed:
                    raise RuntimeError("not installed: " + ", ".join(kits.KITS[k].label for k in failed))
            else:
                kits.install(which)

        label = "the AI tools" if which == "all" else kits.KITS[which].label
        busy = jobs.running("engine")
        if busy is not None:
            return JSONResponse({"job": busy, "already": True})
        return JSONResponse({"job": jobs.start("engine", label, work)})

    TOOL_RESULT_CHARS = 60_000  # other apps (Claude Code) have room for more than a small local model

    @app.post("/api/tools/run")
    async def run_tool_for_an_app(request: Request):
        """One of Offivelle Cluster's tools, for an app on this Mac (Offivelle Cluster's MCP server for Claude Code)."""
        if not from_this_mac(request):
            return _error("Offivelle Cluster's tools can only be used by apps on this Mac", 403)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("name"), str):
            return _error("send a tool name and its arguments")
        sources: list = []
        offered = catalog.build(toolbox.settings(), sources, limit=TOOL_RESULT_CHARS)
        if body["name"] not in offered:
            return _error(f"{body['name']} is switched off or not installed on this Mac", 404)
        try:
            result = await offered[body["name"]][1](body.get("arguments") if isinstance(body.get("arguments"), dict) else {})
        except Exception as err:  # the app is told, and can try another way
            return _error(str(err) or type(err).__name__, 502)
        return {"text": result.get("text", ""), "summary": result.get("summary"), "sources": result.get("sources", [])}

    @app.get("/api/tools/offered")
    async def tools_offered() -> dict:
        offered = catalog.build(toolbox.settings(), [])
        return {"tools": [{"name": name, "description": schema["function"]["description"],
                           "parameters": schema["function"]["parameters"]} for name, (schema, _) in offered.items()]}

    @app.get("/api/memory")
    async def memory_list(request: Request):
        if not from_this_mac(request):
            return _error("memory is shown only on the Mac itself", 403)
        return {"facts": await asyncio.to_thread(memory.facts)}

    @app.post("/api/memory")
    async def memory_change(request: Request):
        if not from_this_mac(request):
            return _error("memory can only be changed on the Mac itself", 403)
        body = (await request.json()) or {}
        try:
            if body.get("forget"):
                await asyncio.to_thread(memory.forget, str(body["forget"]))
            elif body.get("text"):
                await asyncio.to_thread(memory.remember, str(body["text"]), source="settings")
        except ValueError as err:
            return _error(str(err))
        return {"facts": await asyncio.to_thread(memory.facts)}

    @app.post("/api/addons/searxng")
    async def searxng_addon(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("add-ons can only be changed on the Mac itself", 403)
        on = bool(((await request.json()) or {}).get("on"))
        if not on:
            await asyncio.to_thread(addons.stop_searxng)
            return JSONResponse({"stopped": True})
        if await asyncio.to_thread(addons.docker_state) != "running":
            return _error("Docker is not running on this Mac: open Docker Desktop first", 409)

        def work(job: dict) -> None:
            addons.start_searxng()

        return JSONResponse({"job": jobs.start("engine", "SearXNG", work)})

    def chat_tools(chosen: dict, sources: list, *, local: bool = False) -> dict:
        """The built-in tools switched on both in Settings and for this chat."""
        allowed = toolbox.settings()
        found: dict = {}

        found.update(catalog.build(allowed, sources, web_on=bool(chosen.get("web")), memory_on=local))
        if allowed["documents"] and (chosen.get("documents") or chosen.get("collection")):
            async def search_documents(args):
                query = str(args.get("query") or "")
                wanted = chosen.get("collection") or args.get("collection")
                rows = []
                for c in await asyncio.to_thread(documents.collections):
                    if wanted and c["name"] != wanted:
                        continue
                    (vector,) = await embed_texts(c["embed_model"], [query])
                    rows += [r | {"collection": c["name"]} for r in await asyncio.to_thread(documents.search, c["name"], vector, 4)]
                rows.sort(key=lambda r: -r["score"])
                lines = []
                for r in rows[:6]:
                    sources.append({"title": f"{r['source']} ({r['collection']})", "url": None, "text": r["text"][:1500],
                                    "file": r["source"], "collection": r["collection"]})
                    lines.append(f"[{len(sources)}] {r['source']} in {r['collection']}:\n{r['text']}")
                return {"text": "\n\n".join(lines) or "Nothing matching in your documents.", "sources": sources[-len(lines):] if lines else [],
                        "summary": f"Looked in your documents for \u201c{query}\u201d, {len(lines)} passages"}
            found["search_documents"] = (agent.SEARCH_DOCUMENTS, search_documents)
        if allowed["python"] and chosen.get("python"):
            async def run_python(args):
                code = str(args.get("code") or "")
                result = await asyncio.to_thread(sandbox.run, code)
                text = f"exit code {result['exit']}\n--- output ---\n{result['stdout']}\n--- errors ---\n{result['stderr']}"
                return {"text": text, "summary": "Ran Python" if result["exit"] == 0 else "Python stopped with an error",
                        "detail": {"code": code, "output": result["stdout"], "errors": result["stderr"]}, "error": result["exit"] != 0}
            found["run_python"] = (agent.RUN_PYTHON, run_python)
        return found

    @app.post("/api/chat")
    async def chat_with_tools(request: Request):
        """A chat answer that may use tools, streamed as events (thinking, tools, text, usage)."""
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not isinstance(body.get("messages"), list):
            return _error("send a model and messages")
        chosen = body.get("tools") if isinstance(body.get("tools"), dict) else {}
        sources: list = []
        if isinstance(body.get("collection"), str) and body["collection"]:
            chosen = chosen | {"collection": body["collection"]}
        local = from_this_mac(request)  # memories are used and added only in chats on the Mac itself
        built_in = chat_tools(chosen, sources, local=local)
        request_body = {"model": body["model"], "messages": body["messages"]}
        question = next((m.get("content") for m in reversed(body["messages"])
                         if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        if body.get("think") is not None:
            request_body["chat_template_kwargs"] = {"enable_thinking": bool(body["think"])}
        if isinstance(body.get("max_tokens"), int):
            request_body["max_tokens"] = body["max_tokens"]
        headers = {"X-Orchard-Mac": str(body["mac"])} if body.get("mac") else {}
        url = f"http://127.0.0.1:{request.url.port or 7420}/v1/chat/completions"
        allowed = toolbox.settings()
        servers = allowed["mcp_servers"] if allowed["mcp"] and chosen.get("connectors") else []

        async def events():
            try:
                if chosen.get("collection") and "search_documents" in built_in:
                    # A documents chat always starts from the passages that match the question, so the
                    # answer is grounded even if the model would not have searched on its own.
                    yield "data: " + json.dumps({"type": "tool", "id": "first", "name": "search_documents", "args": {"query": question[:200]}}) + "\n\n"
                    found = await built_in["search_documents"][1]({"query": question})
                    yield "data: " + json.dumps({"type": "tool_result", "id": "first", "name": "search_documents",
                                                 "summary": found["summary"], "sources": found.get("sources", []), "error": False}) + "\n\n"
                    request_body["messages"] = [{"role": "system", "content":
                        f"The person is asking about their document collection \"{chosen['collection']}\". Answer from these "
                        "passages and cite them like [1]. You may search again with search_documents for more. If the "
                        "passages do not answer the question, say so plainly.\n\n" + found["text"]}] + list(body["messages"])
                async with connectors.connect(servers) as (linked, problems):
                    for problem in problems:
                        yield "data: " + json.dumps({"type": "notice", "message": f"Connector not available: {problem}"}) + "\n\n"
                    note = memory.note() if allowed.get("memory") and local else ""
                    async for event in agent.run(url, request_body, built_in | linked, headers=headers, transport=peer_transport,
                                                 note=note):
                        if event["type"] == "done":
                            event["sources"] = sources
                        yield "data: " + json.dumps(event) + "\n\n"
            except Exception as err:
                yield "data: " + json.dumps({"type": "error", "message": str(err) or type(err).__name__}) + "\n\n"

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/documents/remove")
    async def remove_documents(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("documents can only be changed on the Mac itself", 403)
        body = await request.json()
        await asyncio.to_thread(documents.remove, str((body or {}).get("collection") or ""))
        return JSONResponse({"removed": True})

    @app.get("/api/app-keys")
    async def list_app_keys(request: Request):
        if not from_this_mac(request):
            return _error("keys can only be managed on the Mac itself", 403)
        return {"keys": await asyncio.to_thread(appkeys.listing)}

    @app.post("/api/app-keys")
    async def create_app_key(request: Request):
        if not from_this_mac(request):
            return _error("keys can only be managed on the Mac itself", 403)
        body = await request.json()
        name = str(body.get("name") or "") if isinstance(body, dict) else ""
        entry, key = await asyncio.to_thread(appkeys.create, name)
        return {"entry": entry, "key": key}

    @app.post("/api/app-keys/revoke")
    async def revoke_app_key(request: Request):
        if not from_this_mac(request):
            return _error("keys can only be managed on the Mac itself", 403)
        body = await request.json()
        return {"revoked": await asyncio.to_thread(appkeys.revoke, str((body or {}).get("id", "")))}

    @app.post("/api/subscription-chat")
    async def subscription_chat(request: Request) -> JSONResponse:
        # Only the person, on this Mac, from this page: never a service for other apps or Macs.
        if not from_this_mac(request) or not request.headers.get("origin"):
            return _error("subscriptions can only be used from this Mac's own page", 403)
        body = await request.json()
        tool, prompt = (body.get("tool"), str(body.get("prompt") or "").strip()) if isinstance(body, dict) else (None, "")
        if tool not in subscriptions.TOOLS or not prompt:
            return _error("choose claude or codex and write a question")
        try:
            answer = await asyncio.to_thread(subscriptions.run, tool, prompt)
        except (RuntimeError, OSError, subprocess.SubprocessError) as err:
            return _error(str(err), 502)
        return JSONResponse({"answer": answer})

    BENCH_PROMPT = ("Explain in about 150 words how a refrigerator keeps food cold.")

    @app.post("/api/load")
    async def load_model(request: Request) -> JSONResponse:
        """Put a model in memory on this Mac (or the Mac named by node), so the first answer is quick."""
        body, answered = await body_and_forward(request, "/api/load")
        if answered is not None:
            return answered
        name = body["name"]
        usable = await asyncio.to_thread(_usable_models)
        if not any(m.name == name for m in usable):
            found = next((m for m in await asyncio.to_thread(gguf_models) if m.name == name), None)
            if found is None:
                return _error(f"{name} is not on this Mac", 404)
            weights = await asyncio.to_thread(gguf.weights_file, found.path, found.source)
            if weights is None:
                return _error(f"the GGUF file for {name} was not found", 404)
            started = time.time()
            key = activity.start(name)
            try:
                await asyncio.to_thread(room.before_gguf, name, weights.stat().st_size)
                await asyncio.to_thread(gguf_engine.ensure, name, weights,
                                        config.config_dir() / "logs" / "llama.cpp.log")
            except RuntimeError as err:
                return _error(f"could not load {name}: {err}", 503)
            finally:
                activity.finish(key, answered=False)
            return JSONResponse({"loaded": name, "seconds": round(time.time() - started, 1)})
        started = time.time()
        key = activity.start(name)  # shows as "Starting" in the live readings on every screen
        try:
            await asyncio.to_thread(room.before_mlx, name)
            url, engine_key = await asyncio.to_thread(engine.ensure, usable)
            async with httpx.AsyncClient(transport=peer_transport, timeout=httpx.Timeout(900, connect=10)) as c:
                reply = await c.post(f"{url}/v1/chat/completions", headers={"Authorization": f"Bearer {engine_key}"},
                                     json={"model": engine_id(name), "max_tokens": 1,
                                           "messages": [{"role": "user", "content": "Hi"}]})
            reply.raise_for_status()
        except (RuntimeError, httpx.HTTPError, ValueError) as err:
            return _error(f"could not load {name}: {err}", 502)
        finally:
            activity.finish(key, answered=False)
        return JSONResponse({"loaded": name, "seconds": round(time.time() - started, 1)})

    @app.post("/api/benchmark")
    async def benchmark(request: Request) -> JSONResponse:
        body, answered = await body_and_forward(request, "/api/benchmark")
        if answered is not None:
            return answered
        name = body["name"]
        usable = await asyncio.to_thread(_usable_models)
        if not any(m.name == name for m in usable):
            return _error(f"{name} is not on this Mac", 404)
        try:
            await asyncio.to_thread(room.before_mlx, name)
            url, key = await asyncio.to_thread(engine.ensure, usable)
            async with httpx.AsyncClient(transport=peer_transport, timeout=httpx.Timeout(600, connect=10)) as c:
                reply = await c.post(f"{url}/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                                     json={"model": engine_id(name), "max_tokens": 200,
                                           "messages": [{"role": "user", "content": BENCH_PROMPT}]})
            speed = (reply.json().get("usage") or {}).get("generation_tokens_per_second")
        except (RuntimeError, httpx.HTTPError, ValueError) as err:
            return _error(f"speed test failed: {err}", 502)
        stats.record(name, speed)
        return JSONResponse({"name": name, "tokens_per_second": round(speed) if speed else None})

    @app.post("/api/settings")
    async def change_settings(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return _error("send a JSON object")
        data = config.load()
        if "ntfy_topic" in body:
            if not from_this_mac(request):
                return _error("notifications can only be changed on the Mac itself", 403)
            topic = body["ntfy_topic"] or None
            if topic is not None and not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", str(topic)):
                return _error("a topic name uses letters, digits, - and _ (4 to 64 characters)")
            data["ntfy_topic"] = topic
        restart_needed = False
        if "remote_access" in body:
            if not from_this_mac(request):
                return _error("remote access can only be switched on the Mac itself", 403)
            restart_needed = bool(body["remote_access"]) != bool(data.get("remote_access"))
            data["remote_access"] = bool(body["remote_access"])
        if "code_model" in body:
            value = body["code_model"]
            if value is not None and not isinstance(value, str):
                return _error("code_model must be a model name")
            data["code_model"] = value or None
        config.save(data)
        if restart_needed:
            # The listening addresses are chosen at start: let launchd start the service again.
            app.state.restart()
        return JSONResponse({"code_model": data.get("code_model"), "ntfy_topic": data.get("ntfy_topic"),
                             "remote_access": bool(data.get("remote_access"))})

    @app.get("/api/settings")
    async def read_settings(request: Request) -> dict:
        data = config.load()
        return {"code_model": data.get("code_model"), "ntfy_topic": data.get("ntfy_topic"),
                "remote_access": bool(data.get("remote_access")),
                "tailscale": await asyncio.to_thread(current_tailscale_addresses),
                "tailscale_installed": any(Path(p).exists() for p in (
                    "/Applications/Tailscale.app", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale")),
                "this_mac": from_this_mac(request), "port": request.url.port or 7420}

    # ---------- pairing phones and computers over Tailscale ----------

    pairing = devices.Pairing()

    @app.post("/api/pair")
    async def start_pairing(request: Request):
        if not from_this_mac(request):
            return _error("phones and computers can only be paired on the Mac itself", 403)
        addresses = await asyncio.to_thread(current_tailscale_addresses)
        if not addresses:
            return _error("Tailscale is not running on this Mac: open Tailscale and sign in first", 409)
        if not config.load().get("remote_access"):
            return _error("switch on Use from anywhere first", 409)
        import segno
        link = f"http://{addresses[0]}:{request.url.port or 7420}/pair/{pairing.new()}"
        qr = segno.make(link, error="m").svg_data_uri(scale=6, border=3, dark="#111318", light="#FFFFFF")
        return {"link": link, "qr": qr, "expires_in": devices.CODE_SECONDS}

    @app.get("/pair/{code}")
    async def finish_pairing(code: str, request: Request):
        client = request.client.host if request.client else None
        if not _on_tailscale(client):
            return HTMLResponse(_note_page("Open this link through Tailscale",
                "Pairing links only work on a device that is connected to Tailscale."), status_code=403)
        if not pairing.use(code):
            return HTMLResponse(_CODE_USED, status_code=410)
        token, _ = await asyncio.to_thread(devices.add, devices.name_from(request.headers.get("user-agent", "")))
        response = RedirectResponse("/", status_code=303)
        # Lax, not Strict: a link opened from the camera counts as coming from another app.
        # Forged requests are still stopped by the same-origin and JSON checks in the guard.
        response.set_cookie(devices.COOKIE, token, max_age=devices.KEY_DAYS * 86400, httponly=True,
                            samesite="lax", path="/")
        return response

    @app.get("/api/devices")
    async def paired_devices(request: Request):
        if not from_this_mac(request):
            return _error("paired devices are managed on the Mac itself", 403)
        return {"devices": await asyncio.to_thread(devices.list_devices)}

    @app.post("/api/devices/remove")
    async def remove_device(request: Request):
        if not from_this_mac(request):
            return _error("paired devices are managed on the Mac itself", 403)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            return _error("send the id of the device to remove")
        if not await asyncio.to_thread(devices.remove, body["id"]):
            return _error("no paired device has that id", 404)
        return {"removed": body["id"]}

    @app.get("/api/updates")
    async def check_updates() -> dict:
        """Models installed from Hugging Face whose repository has changed since."""
        result = await asyncio.to_thread(scanner.scan_all, Locations.default(stores=_stores()))
        installed = []
        for store in result.stores:
            for m in store.models:
                manifest = documents_json(m.path / ".orchard" / "manifest.json")
                if manifest.get("source") in (None, "huggingface") and manifest.get("revision") and "/" in str(manifest.get("repo_id", "")):
                    installed.append((m.name, manifest["repo_id"], manifest["revision"]))

        def latest(repo: str) -> str | None:
            try:
                return hub_info(repo, None).get("sha")
            except (LookupError, Exception):
                return None

        found = await asyncio.gather(*(asyncio.to_thread(latest, repo) for _, repo, _ in installed))
        updates = [{"name": name, "have": have, "latest": new}
                   for (name, _, have), new in zip(installed, found) if new and new != have]
        return {"updates": updates, "checked": len(installed)}

    def update_report() -> dict:
        return {"version": __version__, "auto": bool(config.load().get("auto_update", True)),
                "can": updates.allowed(), **update_state}

    @app.get("/api/update")
    async def update_status() -> dict:
        return update_report()

    @app.post("/api/update")
    async def update_settings(request: Request):
        if not from_this_mac(request):
            return _error("updates can only be changed on the Mac itself", 403)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("auto"), bool):
            return _error("send {\"auto\": true} or {\"auto\": false}")
        data = config.load()
        data["auto_update"] = body["auto"]
        config.save(data)
        return update_report()

    @app.post("/api/update/now")
    async def update_this_mac(request: Request):
        if not from_this_mac(request):
            return _error("a Mac can only be updated from itself", 403)
        await update_now(automatic=False)
        return update_report()

    @app.get("/api/cleanup")
    async def cleanup_report() -> dict:
        """Space that can be won back on this Mac: duplicate copies, unfinished downloads, pictures."""
        result = await asyncio.to_thread(scanner.scan_all, Locations.default(stores=_stores()))
        found = [m for store in result.stores for m in store.models] + list(result.foreign)
        by_name: dict[str, list] = {}
        for m in found:
            by_name.setdefault(m.name, []).append(m)
        duplicates = [{"name": name, "copies": [{"source": m.source, "path": str(m.path), "size_bytes": m.size_bytes}
                                                for m in copies]}
                      for name, copies in sorted(by_name.items()) if len(copies) > 1]
        leftover = sum(install.dir_size(root / ".incoming") for root in _stores()
                       if (root / ".incoming").is_dir() and not pending.load())
        pictures = install.dir_size(images_dir())
        return {"duplicates": duplicates, "leftover_bytes": leftover, "pictures_bytes": pictures}

    chats = History()
    BACKUP_FILES = ("config.json", "app-keys.json", "speeds.json", "schedule.json", "documents.sqlite")

    def only_here(request: Request):
        return None if from_this_mac(request) else _error("only on the Mac itself", 403)

    @app.get("/api/history")
    async def history_list(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        query = request.query_params.get("q", "").strip()
        if not chats.unlocked():
            listed = []
        else:
            listed = await asyncio.to_thread(chats.search, query) if query else await asyncio.to_thread(chats.listing)
        return {"password_set": chats.has_password(), "unlocked": chats.unlocked(), "chats": listed}

    @app.post("/api/history/rename")
    async def history_rename(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        body = await request.json() or {}
        try:
            await asyncio.to_thread(chats.rename, str(body.get("id") or ""), str(body.get("title") or ""))
        except PermissionError as err:
            return _error(str(err), 423)
        except (FileNotFoundError, ValueError) as err:
            return _error(str(err) if isinstance(err, ValueError) else "no such chat", 400 if isinstance(err, ValueError) else 404)
        return {"renamed": True}

    @app.post("/api/history/password")
    async def history_password(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        try:
            await asyncio.to_thread(chats.set_password, str((await request.json() or {}).get("password") or ""))
        except ValueError as err:
            return _error(str(err))
        return {"unlocked": True}

    @app.post("/api/history/unlock")
    async def history_unlock(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        try:
            await asyncio.to_thread(chats.unlock, str((await request.json() or {}).get("password") or ""))
        except (ValueError, OSError) as err:
            return _error(str(err))
        return {"unlocked": True}

    @app.post("/api/history/lock")
    async def history_lock(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        chats.lock()
        return {"unlocked": False}

    @app.post("/api/history")
    async def history_save(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        body = await request.json() or {}
        title = str(body.get("title") or "").strip()
        if not title and body.get("id"):
            try:  # saving again without a name keeps the name it has (it may have been renamed)
                title = (await asyncio.to_thread(chats.get, str(body["id"])))["title"]
            except (FileNotFoundError, ValueError, PermissionError):
                title = ""
        try:
            chat_id = await asyncio.to_thread(chats.save, title or "Chat",
                                              list(body.get("messages") or []), body.get("id"))
        except PermissionError as err:
            return _error(str(err), 423)
        return {"id": chat_id}

    @app.get("/api/history/{chat_id}")
    async def history_get(chat_id: str, request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        try:
            return await asyncio.to_thread(chats.get, chat_id)
        except PermissionError as err:
            return _error(str(err), 423)
        except (FileNotFoundError, ValueError):
            return _error("no such chat, or it was saved with another password", 404)

    @app.post("/api/history/delete")
    async def history_delete(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        try:
            await asyncio.to_thread(chats.delete, str((await request.json() or {}).get("id") or ""))
        except PermissionError as err:
            return _error(str(err), 423)
        return {"deleted": True}

    @app.post("/api/backup")
    async def make_backup(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        password = str((await request.json() or {}).get("password") or "")
        if len(password) < 6:
            return _error("use a password of at least 6 characters")

        def build() -> bytes:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for name in BACKUP_FILES:
                    path = config.config_dir() / name
                    if path.is_file():
                        archive.write(path, name)
                for path in (config.config_dir() / "history").glob("*"):
                    archive.write(path, f"history/{path.name}")
            return secure.seal(buffer.getvalue(), password)

        return {"backup": base64.b64encode(await asyncio.to_thread(build)).decode()}

    @app.post("/api/restore")
    async def restore_backup(request: Request):
        if (denied := only_here(request)) is not None:
            return denied
        body = await request.json() or {}
        try:
            data = secure.open_sealed(base64.b64decode(str(body.get("backup") or ""), validate=True),
                                      str(body.get("password") or ""))
            archive = zipfile.ZipFile(io.BytesIO(data))
        except (ValueError, zipfile.BadZipFile) as err:
            return _error(str(err))
        allowed = set(BACKUP_FILES)
        for name in archive.namelist():
            safe = name in allowed or (name.startswith("history/") and "/" not in name[8:] and ".." not in name)
            if not safe:
                continue
            target = config.config_dir() / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
            target.chmod(0o600)  # settings and keys stay readable by this user only
        chats.lock()
        return {"restored": True}

    @app.get("/api/schedule")
    async def list_schedule(request: Request):
        if not from_this_mac(request):
            return _error("planned work is only shown on the Mac itself", 403)
        return {"items": await asyncio.to_thread(schedule.load)}

    @app.post("/api/schedule")
    async def add_schedule(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("plan work from the Mac's own page", 403)
        body = await request.json()
        try:
            item = await asyncio.to_thread(schedule.add, str((body or {}).get("action")),
                                           float((body or {}).get("at")), dict((body or {}).get("body") or {}))
        except (ValueError, TypeError) as err:
            return _error(str(err))
        return JSONResponse(item)

    @app.post("/api/schedule/cancel")
    async def cancel_schedule(request: Request) -> JSONResponse:
        if not from_this_mac(request):
            return _error("plan work from the Mac's own page", 403)
        body = await request.json()
        return JSONResponse({"cancelled": await asyncio.to_thread(schedule.cancel, str((body or {}).get("id")))})

    plugin_list = plugins.load_all(app, {
        "config": config, "jobs": jobs, "engine": engine, "mac_name": computer_name,
        "usable_models": _usable_models, "error": _error,
    })

    @app.get("/api/plugins")
    async def list_plugins() -> dict:
        return {"plugins": plugin_list}

    @app.get("/")
    async def page() -> FileResponse:
        return FileResponse(WEB / "index.html", headers=_FRESH)

    @app.get("/app.css")
    async def page_styles() -> FileResponse:
        return FileResponse(WEB / "app.css", media_type="text/css", headers=_FRESH)

    @app.get("/app.js")
    async def page_script() -> FileResponse:
        return FileResponse(WEB / "app.js", media_type="text/javascript", headers=_FRESH)

    @app.get("/icons/{name}")
    async def page_icon(name: str):
        """The app icon (browser tab, home screen); only the files in web/icons."""
        path = WEB / "icons" / name
        if not re.fullmatch(r"icon(-\d+)?\.(png|svg)", name) or not path.is_file():
            return _error("no such icon", 404)
        kind = "image/svg+xml" if name.endswith(".svg") else "image/png"
        return FileResponse(path, media_type=kind, headers={"Cache-Control": "max-age=86400"})

    @app.get("/views/{name}.js")
    async def page_view(name: str):
        path = WEB / "views" / f"{name}.js"
        if not re.fullmatch(r"[a-z]+", name) or not path.is_file():
            return _error("no such screen", 404)
        return FileResponse(path, media_type="text/javascript", headers=_FRESH)

    return app
