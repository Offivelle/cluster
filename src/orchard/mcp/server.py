"""Let Claude Code hand work to a local model, and use Offivelle Cluster's tools (Model Context Protocol, over stdio).

Claude plans and reviews; the local model writes. ``delegate_code`` reads the
files it is given and returns the model's proposed code as text. It never
writes to disk: applying the change stays with Claude and the person.

Offivelle Cluster's own tools (web search, reading pages in a real browser, crawling a site, video
transcripts, code projects, memory) are offered too: whichever are switched on and installed.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

from orchard import __version__

MAX_FILE_BYTES = 200_000

TOOLS = [
    {
        "name": "list_local_models",
        "description": "List the AI models available on the user's own Macs (via Offivelle Cluster), "
                       "with the Mac each one is on.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ask_local_model",
        "description": "Send a prompt to a model running on the user's own Macs and return its "
                       "answer. Use for routine writing or code generation that does not need "
                       "your full ability. Free and private.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string", "description": "Model id from list_local_models. "
                          "Optional when ORCHARD_CODE_MODEL is set."},
                "system": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 4096},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "delegate_code",
        "description": "Hand a well-specified coding task to a local model. Give a precise task "
                       "and the project files it needs; the files are read and sent with the "
                       "task. Returns the proposed code as text. Nothing is written to disk: "
                       "review the result and apply it yourself.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Exactly what to write or change."},
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Paths inside the project to include as context."},
                "model": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 8192},
            },
            "required": ["task"],
        },
    },
]

_CODER = ("You are a careful programmer. Do exactly the task you are given. Reply with the "
          "complete new contents of each file you change, each in its own fenced code block "
          "preceded by a line 'FILE: <path>'. No explanations unless something is unclear.")


class OrchardService:
    """Talks to the Offivelle Cluster service on this Mac."""

    def __init__(self, url: str | None = None) -> None:
        self.url = (url or os.environ.get("ORCHARD_URL") or "http://127.0.0.1:7420").rstrip("/")

    def models(self) -> list[dict]:
        return httpx.get(f"{self.url}/v1/models", timeout=20).json()["data"]

    def default_model(self) -> str | None:
        try:
            return httpx.get(f"{self.url}/api/settings", timeout=5).json().get("code_model")
        except (httpx.HTTPError, ValueError):
            return None

    def tools(self) -> list[dict]:
        """Offivelle Cluster's tools switched on and installed on this Mac, as MCP tools."""
        try:
            rows = httpx.get(f"{self.url}/api/tools/offered", timeout=10).json()["tools"]
        except (httpx.HTTPError, ValueError, KeyError):
            return []
        return [{"name": r["name"], "description": r["description"], "inputSchema": r["parameters"]} for r in rows]

    def run_tool(self, name: str, arguments: dict) -> str:
        reply = httpx.post(f"{self.url}/api/tools/run", json={"name": name, "arguments": arguments},
                           timeout=httpx.Timeout(360, connect=10))
        data = reply.json()
        if reply.status_code != 200:
            error = data.get("error", data)
            raise RuntimeError(error.get("message", str(error)) if isinstance(error, dict) else str(error))
        return data["text"]

    def chat(self, model: str, messages: list[dict], max_tokens: int) -> str:
        reply = httpx.post(f"{self.url}/v1/chat/completions", timeout=httpx.Timeout(None, connect=10),
                           json={"model": model, "messages": messages, "max_tokens": max_tokens})
        data = reply.json()
        if reply.status_code != 200:
            error = data.get("error", data)
            raise RuntimeError(error.get("message", str(error)) if isinstance(error, dict) else str(error))
        return answer_text(data)


def answer_text(data: dict) -> str:
    """The model's answer. Thinking models put their notes elsewhere; those are not the answer."""
    choice = data["choices"][0]
    content = choice.get("message", {}).get("content") or ""
    if not content.strip() and choice.get("finish_reason") == "length":
        raise RuntimeError("the model used all its allowance thinking and gave no answer; "
                           "call again with a larger max_tokens")
    return content


def _pick_model(arguments: dict, service=None) -> str:
    model = (arguments.get("model")
             or (service.default_model() if hasattr(service, "default_model") else None)
             or os.environ.get("ORCHARD_CODE_MODEL"))
    if not model:
        raise RuntimeError("no model chosen: call list_local_models and pass one as 'model'")
    return model


def _read_project_file(cwd: Path, relative: str) -> str:
    path = (cwd / relative).resolve()
    if not path.is_relative_to(cwd.resolve()):
        raise RuntimeError(f"{relative} is outside the project folder")
    if not path.is_file():
        raise RuntimeError(f"{relative} does not exist")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise RuntimeError(f"{relative} is too large to send to a local model")
    return path.read_text(errors="replace")


def _call(name: str, arguments: dict, service, cwd: Path) -> str:
    if name == "list_local_models":
        models = service.models()
        if not models:
            return "No local models are installed."
        return "\n".join(f"{m['id']}  (on {m.get('owned_by', '?')})" for m in models)
    if name == "ask_local_model":
        messages = [{"role": "system", "content": arguments["system"]}] if arguments.get("system") else []
        messages.append({"role": "user", "content": arguments["prompt"]})
        return service.chat(_pick_model(arguments, service), messages, int(arguments.get("max_tokens", 4096)))
    if name == "delegate_code":
        parts = [f"TASK:\n{arguments['task']}"]
        for relative in arguments.get("files") or []:
            parts.append(f"FILE: {relative}\n```\n{_read_project_file(cwd, relative)}\n```")
        messages = [{"role": "system", "content": _CODER},
                    {"role": "user", "content": "\n\n".join(parts)}]
        return service.chat(_pick_model(arguments, service), messages, int(arguments.get("max_tokens", 8192)))
    if hasattr(service, "run_tool"):
        return service.run_tool(name, arguments)
    raise RuntimeError(f"unknown tool: {name}")


def _handle(message: dict, service, cwd: Path) -> dict | None:
    method, msg_id = message.get("method"), message.get("id")
    if msg_id is None:
        return None  # a notification
    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion", "2025-06-18")
        result = {"protocolVersion": version, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "offivelle-cluster", "version": __version__}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        own = {t["name"] for t in TOOLS}
        extra = service.tools() if hasattr(service, "tools") else []
        result = {"tools": TOOLS + [t for t in extra if t["name"] not in own]}
    elif method == "tools/call":
        params = message.get("params") or {}
        try:
            text, failed = _call(params.get("name", ""), params.get("arguments") or {}, service, cwd), False
        except Exception as err:  # reported to the model as a tool error
            text, failed = str(err) or type(err).__name__, True
        result = {"content": [{"type": "text", "text": text}], "isError": failed}
    else:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def serve(stdin=None, stdout=None, service=None, cwd: Path | None = None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    service = service or OrchardService()
    cwd = Path(cwd or os.getcwd())
    for line in stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = _handle(message, service, cwd) if isinstance(message, dict) else None
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
