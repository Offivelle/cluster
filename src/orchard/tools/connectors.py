"""MCP connectors: outside tools (GitHub, Notion, files, anything with an MCP server) for chat models."""

from __future__ import annotations

import contextlib
import os
import re
import shlex

TIMEOUT = 60


def _target(server: dict):
    from mcp import StdioServerParameters

    if server.get("url"):
        return server["url"]
    parts = [os.path.expanduser(part) for part in shlex.split(server["command"])]  # "~/Documents" works
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR")}
    env["PATH"] = env.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin"
    return StdioServerParameters(command=parts[0], args=parts[1:], env=env | (server.get("env") or {}))


def tool_name(server: str, tool: str) -> str:
    """Names models accept (letters, digits, _ and -, at most 64), unique per connector."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", f"{server}__{tool}")[:64]


@contextlib.asynccontextmanager
async def connect(servers: list[dict]):
    """Open every enabled connector for one answer. Yields ({tool name: (schema, call)}, problems)."""
    from mcp import Client

    tools, problems = {}, []
    async with contextlib.AsyncExitStack() as stack:
        for server in servers:
            if not server.get("enabled", True):
                continue
            try:
                client = await stack.enter_async_context(Client(_target(server), read_timeout_seconds=TIMEOUT))
                listed = (await client.list_tools()).tools
            except Exception as err:  # a broken connector must not stop the answer
                problems.append(f"{server['name']}: {err}")
                continue
            for tool in listed:
                name = tool_name(server["name"], tool.name)
                schema = {"type": "function", "function": {
                    "name": name, "description": f"[{server['name']}] {tool.description or tool.name}"[:1000],
                    "parameters": tool.input_schema or {"type": "object", "properties": {}}}}

                async def call(args, _client=client, _tool=tool.name, _server=server["name"]):
                    result = await _client.call_tool(_tool, args)
                    text = "\n".join(getattr(c, "text", "") or f"[{getattr(c, 'type', 'content')}]" for c in result.content)
                    return {"text": text[:12000] or "(no text)", "summary": f"Used {_server}: {_tool}",
                            "error": bool(result.is_error)}

                tools[name] = (schema, call)
        yield tools, problems


async def list_tools(server: dict) -> list[dict]:
    """For Settings: check a connector and show what it offers."""
    async with connect([server | {"enabled": True}]) as (tools, problems):
        if problems:
            raise RuntimeError(problems[0])
        return [{"name": schema["function"]["name"].split("__", 1)[-1], "description": schema["function"]["description"]}
                for schema, _ in tools.values()]
