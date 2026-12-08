"""One address for every model on every Mac.

A request names a model. The Macs that have it are the candidates; the one
with the fewest requests in progress gets it (this Mac first on a tie), so the
same model installed on several Macs shares the work. A request passed to
another Mac is marked so it is never passed on again. If the local engine has
crashed it is started again and the request retried once.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import Counter

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from orchard.engines.omlx import engine_id
from orchard.serve.activity import Activity

ROUTES = ("/v1/chat/completions", "/v1/completions", "/v1/messages", "/v1/embeddings",
          "/v1/responses")
_PASS_HEADERS = ("anthropic-version", "anthropic-beta", "accept")
_NO_READ_LIMIT = httpx.Timeout(None, connect=10.0)
_PEER_CACHE_SECONDS = 10
_KEEP_FOR_USAGE = 2_000_000
LOCAL = "local"


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": "orchard_error"}}, status_code=status)


def _speed(raw: bytes) -> float | None:
    """Generation speed reported by the engine in a JSON answer, if any."""
    try:
        usage = json.loads(raw).get("usage") or {}
    except (ValueError, AttributeError):
        return None
    value = usage.get("generation_tokens_per_second")
    # A one-word answer (such as loading a model) says nothing about speed.
    if (usage.get("completion_tokens") or 0) < 32:
        return None
    return float(value) if isinstance(value, (int, float)) else None


def add_gateway(app: FastAPI, *, engine, local_models, peers, peer_target, auth, engine_models=None,
                transport, my_name, awake=None, on_speed=None, extra_routes=None,
                extra_models=None, activity: Activity | None = None, before_local=None) -> None:
    cache: dict[str, tuple[float, dict]] = {}
    in_flight: Counter = Counter()
    keep = awake.busy if awake is not None else contextlib.nullcontext

    async def peer_info(url: str) -> dict:
        """{"name": Mac name, "models": [usable text model names]} for a peer, briefly cached."""
        hit = cache.get(url)
        if hit and time.time() - hit[0] < _PEER_CACHE_SECONDS:
            return hit[1]
        info = {"name": url, "models": [], "loaded": []}
        try:
            target, host = await peer_target(url)
            async with httpx.AsyncClient(transport=transport, timeout=5) as client:
                headers = auth() | {"Host": host}
                models_r, node_r, engine_r = await asyncio.gather(
                    client.get(f"{target}/api/models", headers=headers),
                    client.get(f"{target}/api/node", headers=headers),
                    client.get(f"{target}/api/engine", headers=headers))
            data = models_r.json()
            found = [m for s in data.get("stores", []) for m in s.get("models", [])]
            found += data.get("foreign", [])
            loaded = engine_r.json().get("loaded", []) if engine_r.status_code == 200 else []
            info = {"name": node_r.json().get("name", url),
                    "models": [m["name"] for m in found
                               if m.get("usable") and m.get("kind", "text") == "text"],
                    "loaded": loaded if isinstance(loaded, list) else []}
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        cache[url] = (time.time(), info)
        return info

    async def open_stream(url: str, body: dict, headers: dict):
        client = httpx.AsyncClient(transport=transport, timeout=_NO_READ_LIMIT)
        try:
            upstream = await client.send(client.build_request("POST", url, json=body, headers=headers),
                                         stream=True)
        except httpx.HTTPError:
            await client.aclose()
            raise
        return client, upstream

    def respond(client, upstream, slot: str, name: str) -> StreamingResponse:
        is_json = (upstream.headers.get("content-type") or "").startswith("application/json")
        key = activity.start(name) if activity is not None and slot == LOCAL else None

        async def chunks():
            kept = bytearray()
            with keep():
                try:
                    async for chunk in upstream.aiter_raw():
                        if is_json and len(kept) < _KEEP_FOR_USAGE:
                            kept.extend(chunk)
                        if key is not None:
                            activity.chunk(key, chunk)
                        yield chunk
                finally:
                    in_flight[slot] -= 1
                    if key is not None:
                        activity.finish(key, bytes(kept) if is_json else None)
                    await upstream.aclose()
                    await client.aclose()
            if is_json and on_speed is not None and slot == LOCAL:
                on_speed(name, _speed(bytes(kept)))

        return StreamingResponse(chunks(), status_code=upstream.status_code,
                                 media_type=upstream.headers.get("content-type"))

    async def to_local(name: str, body: dict, path: str, passed: dict, usable):
        if before_local is not None:
            try:
                await asyncio.to_thread(before_local, name)  # make room in memory if another engine holds a model
            except Exception:  # never block an answer on the check itself
                pass
        for attempt in (1, 2):
            try:
                url, key = await asyncio.to_thread(engine.ensure, engine_models() if engine_models else usable)
            except (RuntimeError, httpx.HTTPError) as err:
                return _fail(503, str(err))
            headers = passed | {"Authorization": f"Bearer {key}", "x-api-key": key}
            try:
                client, upstream = await open_stream(url + path, body | {"model": engine_id(name)},
                                                     headers)
            except httpx.HTTPError as err:
                if attempt == 1:
                    # Restart only an engine that has really stopped: stopping a running one
                    # would cut off every other answer in progress.
                    if not getattr(engine, "running", lambda: False)():
                        await asyncio.to_thread(engine.stop)
                    continue
                return _fail(502, f"the local engine did not answer: {err}")
            in_flight[LOCAL] += 1
            return respond(client, upstream, LOCAL, name)

    async def to_peer(peer: str, body: dict, path: str, passed: dict, name: str):
        try:
            target, host = await peer_target(peer)
            client, upstream = await open_stream(
                target + path, body, passed | auth() | {"Host": host, "X-Orchard-Hop": "1"})
        except ValueError as err:
            return _fail(502, str(err))
        except httpx.HTTPError as err:
            return _fail(502, f"could not reach {peer}: {err}")
        in_flight[peer] += 1
        return respond(client, upstream, peer, name)

    async def handle(request: Request):
        try:
            body = await request.json()
        except ValueError:
            return _fail(400, "the request body is not JSON")
        name = body.get("model") if isinstance(body, dict) else None
        if not isinstance(name, str) or not name:
            return _fail(400, "the request must name a model")
        passed = {h: request.headers[h] for h in _PASS_HEADERS if h in request.headers}
        if extra_routes is not None:
            handled = await extra_routes(name, body, request.url.path, passed)
            if handled is not None:
                return handled
        usable = await asyncio.to_thread(local_models)
        holders = [LOCAL] if any(m.name == name for m in usable) else []
        in_memory = set()
        if LOCAL in holders and name in (await asyncio.to_thread(engine.status)).get("loaded", []):
            in_memory.add(LOCAL)
        if "x-orchard-hop" not in request.headers:
            known = list(peers())  # read once: the list may change while the Macs are asked
            infos = await asyncio.gather(*(peer_info(p) for p in known))
            for p, info in zip(known, infos):
                if name in info["models"]:
                    holders.append(p)
                    if name in info.get("loaded", []):
                        in_memory.add(p)
        if not holders:
            return _fail(404, f"model {name} is not on any of your Macs")
        # The Mac the person picked. Otherwise weigh it: loading a second copy costs about as much
        # as waiting for one answer, so a Mac with the model in memory wins unless it is busy.
        wanted = request.headers.get("x-orchard-mac")
        wanted = LOCAL if wanted == "local" else wanted
        if wanted in holders:
            chosen = wanted
        else:
            chosen = min(holders, key=lambda h: (2 * in_flight[h] + (0 if h in in_memory else 2), h != LOCAL))
        if chosen == LOCAL:
            return await to_local(name, body, request.url.path, passed, usable)
        return await to_peer(chosen, body, request.url.path, passed, name)

    for route in ROUTES:
        app.add_api_route(route, handle, methods=["POST"])

    @app.get("/v1/models")
    async def list_models(request: Request) -> dict:
        usable = await asyncio.to_thread(local_models)
        owner = await asyncio.to_thread(my_name)
        data = {m.name: owner for m in usable}
        if "x-orchard-hop" not in request.headers:
            for info in await asyncio.gather(*(peer_info(p) for p in peers())):
                for name in info["models"]:
                    data.setdefault(name, info["name"])
        for name, owned in (extra_models() if extra_models else []):
            data.setdefault(name, owned)
        return {"object": "list", "data": [
            {"id": name, "object": "model", "owned_by": owned} for name, owned in sorted(data.items())]}

    app.state.in_flight = in_flight
