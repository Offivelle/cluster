"""Cloud AI beside the local models, with the person's own API keys.

Model names say where a request goes: ``claude/<model>`` (Anthropic, through
the official SDK) and ``openai/<model>`` (OpenAI). Claude-style requests to
Claude pass through unchanged. OpenAI-style requests to Claude are translated
here into a Messages API call and back.
"""

from __future__ import annotations

import inspect
import json
import time
import uuid

import httpx
from fastapi.responses import JSONResponse, StreamingResponse

CLAUDE_PREFIX = "claude/"
OPENAI_PREFIX = "openai/"
CLAUDE_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")
# Server-side fallback when a request is declined: the API retries on a suitable model.
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
PROVIDERS_NOTE = ("Requests to claude/ models are billed to your Anthropic API key; chat requests to "
                  "Claude Opus 5.5 and Sonnet 5.5 ask Anthropic to retry on another model if one declines.")


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": "orchard_error"}}, status_code=status)


def to_claude_request(body: dict, model: str) -> dict:
    """An OpenAI-style chat request as Messages API parameters."""
    system_parts, messages = [], []
    for message in body.get("messages") or []:
        role, content = message.get("role"), message.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if role == "system":
            system_parts.append(content or "")
        elif role in ("user", "assistant"):
            messages.append({"role": role, "content": content or ""})
    params = {"model": model, "messages": messages,
              "max_tokens": int(body.get("max_tokens") or body.get("max_completion_tokens") or 16000)}
    if system_parts:
        params["system"] = "\n\n".join(system_parts)
    if body.get("stop"):
        params["stop_sequences"] = body["stop"] if isinstance(body["stop"], list) else [body["stop"]]
    return params


def to_openai_response(message: dict, model_name: str) -> dict:
    text = "".join(b.get("text", "") for b in message.get("content", []) if b.get("type") == "text")
    usage = message.get("usage") or {}
    finish = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length",
              "refusal": "content_filter"}.get(message.get("stop_reason"), "stop")
    return {
        "id": message.get("id") or f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion",
        "created": int(time.time()), "model": model_name,
        "choices": [{"index": 0, "finish_reason": finish,
                     "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": usage.get("input_tokens", 0),
                  "completion_tokens": usage.get("output_tokens", 0),
                  "total_tokens": usage.get("input_tokens", 0) + usage.get("output_tokens", 0)},
    }


def _as_stream(openai_response: dict) -> bytes:
    """A complete answer sent as a short OpenAI-style event stream."""
    choice = openai_response["choices"][0]
    base = {k: openai_response[k] for k in ("id", "created", "model")} | {"object": "chat.completion.chunk"}
    events = [
        base | {"choices": [{"index": 0, "delta": {"role": "assistant", "content": choice["message"]["content"]},
                             "finish_reason": None}]},
        base | {"choices": [{"index": 0, "delta": {}, "finish_reason": choice["finish_reason"]}]},
    ]
    return b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in events) + b"data: [DONE]\n\n"


def _split_params(create, params: dict) -> dict:
    """Known parameters as arguments; anything newer goes in extra_body unchanged."""
    known = set(inspect.signature(create).parameters)
    args = {k: v for k, v in params.items() if k in known}
    extra = {k: v for k, v in params.items() if k not in known}
    if extra:
        args["extra_body"] = extra
    return args


async def _close(client) -> None:
    close = getattr(client, "close", None)
    if close is not None:
        await close()


class Cloud:
    def __init__(self, get_key, anthropic_client=None, transport=None) -> None:
        self.get_key = get_key
        self._client_factory = anthropic_client
        self.transport = transport

    def _claude(self, key: str):
        if self._client_factory is not None:
            return self._client_factory(key)
        import anthropic

        return anthropic.AsyncAnthropic(api_key=key)

    def models(self) -> list[tuple[str, str]]:
        found = []
        if self.get_key("anthropic"):
            found += [(CLAUDE_PREFIX + m, "Anthropic (your API key)") for m in CLAUDE_MODELS]
        return found

    async def handle(self, name: str, body: dict, path: str, passed: dict):
        if name.startswith(CLAUDE_PREFIX):
            return await self._to_claude(name, body, path)
        if name.startswith(OPENAI_PREFIX):
            return await self._to_openai(name, body, path)
        return None

    async def _to_claude(self, name: str, body: dict, path: str):
        import anthropic

        key = self.get_key("anthropic")
        if not key:
            return _fail(400, "no Anthropic API key is set on this Mac (add one on the page)")
        model = name[len(CLAUDE_PREFIX):]
        client = self._claude(key)
        streaming = False
        try:
            if path == "/v1/messages":
                params = dict(body, model=model)
                stream = bool(params.pop("stream", False))
                if not stream:
                    message = await client.messages.create(**_split_params(client.messages.create, params))
                    return JSONResponse(message.to_dict())
                manager = client.messages.with_streaming_response.create(
                    **_split_params(client.messages.create, params), stream=True)
                response = await manager.__aenter__()

                async def relay():
                    try:
                        async for chunk in response.iter_bytes():
                            yield chunk
                    finally:
                        await manager.__aexit__(None, None, None)
                        await _close(client)

                streaming = True
                return StreamingResponse(relay(), media_type="text/event-stream")
            if path == "/v1/chat/completions":
                params = to_claude_request(body, model)
                if model in _FALLBACK_MODELS:
                    message = await client.beta.messages.create(
                        **params, betas=[_FALLBACK_BETA], fallbacks="default")
                else:
                    message = await client.messages.create(**params)
                answer = to_openai_response(message.to_dict(), name)
                if body.get("stream"):
                    return StreamingResponse(iter([_as_stream(answer)]), media_type="text/event-stream")
                return JSONResponse(answer)
        except anthropic.APIStatusError as err:
            return _fail(err.status_code, f"Anthropic: {err.message}")
        except anthropic.APIConnectionError:
            return _fail(502, "could not reach Anthropic; check the internet connection")
        finally:
            if not streaming:
                await _close(client)
        return _fail(400, f"{path} is not available for Claude models")

    async def _to_openai(self, name: str, body: dict, path: str):
        key = self.get_key("openai")
        if not key:
            return _fail(400, "no OpenAI API key is set on this Mac (add one on the page)")
        if path not in ("/v1/chat/completions", "/v1/embeddings", "/v1/responses"):
            return _fail(400, f"{path} is not available for OpenAI models")
        client = httpx.AsyncClient(transport=self.transport, timeout=httpx.Timeout(None, connect=10))
        request = client.build_request("POST", "https://api.openai.com" + path,
                                       json=dict(body, model=name[len(OPENAI_PREFIX):]),
                                       headers={"Authorization": f"Bearer {key}"})
        try:
            upstream = await client.send(request, stream=True)
        except httpx.HTTPError as err:
            await client.aclose()
            return _fail(502, f"could not reach OpenAI: {err}")

        async def relay():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(relay(), status_code=upstream.status_code,
                                 media_type=upstream.headers.get("content-type"))
