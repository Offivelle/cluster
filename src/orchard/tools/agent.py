"""The tool loop: the model asks for tools, Offivelle Cluster runs them, the model writes its answer.

Everything the person sees streams as events: thinking, each tool used and what came back, the answer
text, and the exact token counts.
"""

from __future__ import annotations

import json
import time

import httpx

MAX_ROUNDS = 8

WEB_SEARCH = {"type": "function", "function": {
    "name": "web_search", "description": "Search the web. Use for anything recent, factual or that you are unsure of.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "What to search for"}},
                   "required": ["query"]}}}
READ_PAGE = {"type": "function", "function": {
    "name": "read_page", "description": "Read the text of a web page, such as a search result, to answer from it.",
    "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}}
SEARCH_DOCUMENTS = {"type": "function", "function": {
    "name": "search_documents", "description": "Search the person's own document collections on this Mac.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"}, "collection": {"type": "string", "description": "Collection name; leave out to search all"}},
        "required": ["query"]}}}
RUN_PYTHON = {"type": "function", "function": {
    "name": "run_python", "description": "Run Python 3 code and get what it prints. For maths, data and checking work. "
    "No internet and no access to the person's files; print the results you need.",
    "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}}


def system_note(tool_names: list[str], extra: str = "") -> str:
    note = f"Today is {time.strftime('%A %d %B %Y')}. "
    if tool_names:
        note += ("You can use tools. Use them when they help, and answer directly when they do not. "
                 "When you use web results or documents, cite them as [1], [2] matching the sources you were given.")
    return note + ("\n\n" + extra if extra else "")


def _sse_events(text: str):
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
            try:
                yield json.loads(line[5:])
            except ValueError:
                continue


async def run(url: str, request: dict, tools: dict, *, headers: dict | None = None,
              transport: httpx.AsyncBaseTransport | None = None, note: str = ""):
    """Yield events. tools: {name: (schema, async call(args) -> {text, summary, sources?})}."""
    messages = list(request["messages"])
    names = list(tools)
    # One system message at the start (some chat templates refuse two): the note joins any given one.
    if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
        messages[0] = {"role": "system", "content": system_note(names, note) + "\n\n" + messages[0]["content"]}
    else:
        messages.insert(0, {"role": "system", "content": system_note(names, note)})
    totals = {"completion_tokens": 0, "reasoning_tokens": 0}
    speed = None
    async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(None, connect=10)) as client:
        for round_number in range(MAX_ROUNDS):
            body = {k: v for k, v in request.items() if k != "messages"} | {
                "messages": messages, "stream": True, "stream_options": {"include_usage": True}}
            last = round_number == MAX_ROUNDS - 1
            if names and not last:
                body["tools"] = [tools[n][0] for n in names]
            if names and last:  # out of tool rounds: answer from what was found, and say what is missing
                body["messages"] = messages + [{"role": "user", "content":
                    "You have used all your tool turns. Answer now from what you found, say plainly what you could not find, and cite sources."}]
            calls: dict[int, dict] = {}
            content, finish = "", None
            async with client.stream("POST", url, json=body, headers=headers or {}) as reply:
                if reply.status_code != 200:
                    detail = (await reply.aread()).decode("utf-8", "replace")[:400]
                    yield {"type": "error", "message": f"the model answered {reply.status_code}: {detail}"}
                    return
                buffer = ""
                async for piece in reply.aiter_text():
                    buffer += piece
                    *lines, buffer = buffer.split("\n")
                    for event in _sse_events("\n".join(lines)):
                        usage = event.get("usage")
                        if usage:
                            totals["completion_tokens"] += usage.get("completion_tokens") or 0
                            totals["reasoning_tokens"] += (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
                            speed = usage.get("generation_tokens_per_second") or speed
                        for choice in event.get("choices") or []:
                            delta = choice.get("delta") or {}
                            finish = choice.get("finish_reason") or finish
                            thought = delta.get("reasoning_content") or delta.get("reasoning")
                            if thought:
                                yield {"type": "thinking", "content": thought}
                            if delta.get("content"):
                                content += delta["content"]
                                yield {"type": "delta", "content": delta["content"]}
                            for call in delta.get("tool_calls") or []:
                                slot = calls.setdefault(call.get("index", 0), {"id": None, "name": "", "arguments": ""})
                                slot["id"] = call.get("id") or slot["id"]
                                fn = call.get("function") or {}
                                slot["name"] += fn.get("name") or ""
                                slot["arguments"] += fn.get("arguments") or ""
            if not calls or (names and last):  # on the last round, tool calls are ignored: what was written is the answer
                yield {"type": "done", "usage": totals, "tokens_per_second": speed, "rounds": round_number + 1}
                return
            ordered = [calls[i] for i in sorted(calls)]
            asked = {"role": "assistant", "content": content or None, "tool_calls": [
                {"id": c["id"] or f"call_{round_number}_{i}", "type": "function",
                 "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for i, c in enumerate(ordered)]}
            messages.append(asked)
            for i, c in enumerate(ordered):
                call_id = asked["tool_calls"][i]["id"]
                try:
                    args = json.loads(c["arguments"] or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be an object")
                except ValueError:
                    args = {}
                yield {"type": "tool", "id": call_id, "name": c["name"], "args": args}
                started = time.time()
                if c["name"] not in tools:
                    result = {"text": f"There is no tool named {c['name']}.", "summary": f"Asked for an unknown tool, {c['name']}", "error": True}
                else:
                    try:
                        result = await tools[c["name"]][1](args)
                    except Exception as err:  # the model is told, and can try another way
                        what = {"web_search": "Search", "read_page": "Could not read the page", "search_documents": "Documents search",
                                "run_python": "Python", "crawl_site": "Could not read the site",
                                "video_transcript": "No transcript", "read_code_project": "Could not read the code",
                                "remember": "Not remembered"}.get(c["name"], c["name"].replace("__", ": "))
                        result = {"text": f"The tool failed: {err}", "summary": f"{what}: {err}", "error": True}
                yield {"type": "tool_result", "id": call_id, "name": c["name"], "summary": result.get("summary", c["name"]),
                       "sources": result.get("sources", []), "detail": result.get("detail"), "error": bool(result.get("error")),
                       "seconds": round(time.time() - started, 1)}
                messages.append({"role": "tool", "tool_call_id": call_id, "content": result.get("text", "")[:16000]})
        yield {"type": "error", "message": "the model kept asking for tools without answering"}
