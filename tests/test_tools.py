"""Chat tools: web search, reading pages safely, Python in a sandbox, settings, and the tool loop."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config, tools
from orchard.daemon import app as daemon
from orchard.tools import agent, sandbox, web
from tests.test_gateway import FakeEngine
from tests.test_live import FakeSampler, env  # noqa: F401  (fixture)


# ---------- web ----------

def test_search_uses_searxng_when_set():
    def handler(request):
        assert request.url.path == "/search" and request.url.params["format"] == "json"
        return httpx.Response(200, json={"results": [{"title": "Apples", "url": "https://a.example/x", "content": "Red."}]})
    found = web.search("apples", searxng_url="http://searx.test", transport=httpx.MockTransport(handler))
    assert found == [{"title": "Apples", "url": "https://a.example/x", "snippet": "Red."}]


def test_search_without_searxng_uses_ddgs(monkeypatch):
    class Fake:
        def text(self, query, **kw):
            return [{"title": "T", "href": "https://b.example/", "body": "S"}]
    monkeypatch.setattr(web, "DDGS", Fake)
    assert web.search("q") == [{"title": "T", "url": "https://b.example/", "snippet": "S"}]


def test_several_engines_race_and_the_first_with_results_wins(monkeypatch):
    import time as _time

    class Fake:
        def text(self, query, backend="auto", **kw):
            if backend == "bing":
                _time.sleep(0.2)
                return [{"title": "From Bing", "href": "https://bing.example/", "body": "ok"}]
            if backend == "brave":
                _time.sleep(3)
                return [{"title": "Too slow", "href": "https://slow.example/", "body": ""}]
            raise RuntimeError("No results found.")
    monkeypatch.setattr(web, "DDGS", Fake)
    started = _time.time()
    assert web.search("q")[0]["title"] == "From Bing"
    assert _time.time() - started < 2  # does not wait for the slow engine


def test_no_results_is_an_empty_answer(monkeypatch):
    class Fake:
        def text(self, query, **kw):
            raise RuntimeError("No results found.")
    monkeypatch.setattr(web, "DDGS", Fake)
    assert web.search("q") == []


@pytest.mark.parametrize("url", ["http://127.0.0.1:7420/api/settings", "http://192.168.1.1/", "http://169.254.22.22/",
                                 "file:///etc/passwd", "ftp://x.example/", "http://localhost/"])
def test_pages_on_this_mac_or_home_network_are_never_read(url):
    with pytest.raises(ValueError):
        web.read_page(url, resolve=lambda host: ["127.0.0.1"] if host == "localhost" else [host])


def test_redirects_to_private_addresses_are_refused():
    def handler(request):
        return httpx.Response(302, headers={"location": "http://10.0.0.5/admin"})
    with pytest.raises(ValueError):
        web.read_page("https://public.example/", resolve=lambda h: ["93.184.216.34"] if h == "public.example" else [h],
                      transport=httpx.MockTransport(handler))


def test_reading_a_page_returns_its_text():
    html = "<html><head><title>Orchards</title></head><body><nav>menu</nav><article><p>" + "Apple trees need pruning in winter. " * 20 + "</p></article></body></html>"
    page = web.read_page("https://public.example/a", resolve=lambda h: ["93.184.216.34"],
                         transport=httpx.MockTransport(lambda r: httpx.Response(200, text=html, headers={"content-type": "text/html"})))
    assert page["title"] == "Orchards" and "pruning in winter" in page["text"]


# ---------- Python sandbox ----------

def test_python_runs_and_prints():
    result = sandbox.run("print(sum(range(10)))")
    assert result["stdout"].strip() == "45" and result["exit"] == 0


def test_python_cannot_reach_the_network_or_your_files():
    code = ("import socket, os\n"
            "try:\n socket.create_connection(('1.1.1.1', 80), timeout=3); print('net open')\nexcept OSError: print('net blocked')\n"
            "try:\n open(os.path.expanduser('~/.zshrc')).read(); print('home open')\nexcept OSError: print('home blocked')\n"
            "try:\n open('/tmp/orchard-sandbox-test', 'w').write('x'); print('write open')\nexcept OSError: print('write blocked')\n"
            "open('scratch.txt', 'w').write('ok'); print('scratch ok')\n")
    out = sandbox.run(code)["stdout"].split()
    assert out == ["net", "blocked", "home", "blocked", "write", "blocked", "scratch", "ok"]


def test_python_is_stopped_when_it_runs_too_long():
    result = sandbox.run("while True: pass", timeout=2)
    assert result["timed_out"] and "stopped after" in result["stderr"]


# ---------- settings ----------

def test_tool_settings_have_safe_defaults(env):  # noqa: F811
    s = tools.settings()
    assert s["web"] and s["documents"] and s["mcp"] and not s["python"]


def test_tool_settings_change_only_on_this_mac(env):  # noqa: F811
    app = daemon.create_app(engine=FakeEngine(), sampler=FakeSampler())
    mac = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    r = mac.post("/api/tools", json={"python": True, "mcp_servers": [{"name": "files", "command": "npx -y some-server"}]})
    assert r.status_code == 200 and r.json()["python"] is True
    assert mac.get("/api/tools").json()["mcp_servers"][0]["name"] == "files"
    other = TestClient(app, base_url="http://169.254.1.1:7420", client=("169.254.1.9", 5),
                       headers={"authorization": "Bearer " + config.cluster_token()})
    assert other.post("/api/tools", json={"python": False}, headers={"origin": "http://169.254.1.1:7420"}).status_code == 403
    bad = mac.post("/api/tools", json={"mcp_servers": [{"name": "x y!", "command": ""}]})
    assert bad.status_code == 400


# ---------- the tool loop ----------

def sse(*events):
    return "".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n"


def test_the_model_calls_a_tool_then_answers():
    rounds = []

    def handler(request):
        body = json.loads(request.content)
        rounds.append(body)
        if len(rounds) == 1:
            assert any(t["function"]["name"] == "web_search" for t in body["tools"])
            text = sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "web_search", "arguments": "{\"query\": "}}]}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"apples\"}"}}]}, "finish_reason": "tool_calls"}]})
        else:
            assert body["messages"][-1]["role"] == "tool" and "Red apples" in body["messages"][-1]["content"]
            text = sse({"choices": [{"delta": {"content": "Apples are red [1]."}}]},
                       {"choices": [], "usage": {"completion_tokens": 6}})
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})

    async def fake_search(args):
        return {"text": "[1] Red apples (https://a.example)", "sources": [{"title": "Red apples", "url": "https://a.example"}],
                "summary": "Searched the web for apples"}

    events = []

    async def go():
        async for event in agent.run("http://gw.test/v1/chat/completions", {"model": "m", "messages": [{"role": "user", "content": "colour?"}]},
                                     {"web_search": (agent.WEB_SEARCH, fake_search)}, transport=httpx.MockTransport(handler)):
            events.append(event)

    import asyncio
    asyncio.run(go())
    kinds = [e["type"] for e in events]
    assert kinds.index("tool") < kinds.index("tool_result") < kinds.index("delta")
    assert events[kinds.index("tool")]["args"] == {"query": "apples"}
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "Apples are red [1]."
    assert kinds[-1] == "done" and len(rounds) == 2


def test_two_tools_asked_for_at_once_both_run():
    rounds = []

    def handler(request):
        body = json.loads(request.content)
        rounds.append(body)
        if len(rounds) == 1:
            text = sse({"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "a", "function": {"name": "web_search", "arguments": "{\"query\": \"one\"}"}},
                {"index": 1, "id": "b", "function": {"name": "web_search", "arguments": "{\"query\": \"two\"}"}}]}, "finish_reason": "tool_calls"}]})
        else:
            assert [m.get("tool_call_id") for m in body["messages"] if m["role"] == "tool"] == ["a", "b"]
            text = sse({"choices": [{"delta": {"content": "Done."}}]})
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})

    async def fake(args):
        return {"text": "result " + args["query"], "summary": "searched"}

    async def go():
        return [e async for e in agent.run("http://gw.test/v1/chat/completions", {"model": "m", "messages": [{"role": "user", "content": "x"}]},
                                           {"web_search": (agent.WEB_SEARCH, fake)}, transport=httpx.MockTransport(handler))]

    import asyncio
    events = asyncio.run(go())
    assert [e["type"] for e in events].count("tool_result") == 2 and events[-1]["type"] == "done"


def test_the_last_round_answers_from_what_was_found():
    rounds = []

    def handler(request):
        body = json.loads(request.content)
        rounds.append(body)
        if "tools" in body:  # keeps asking for tools while it may
            text = sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"c{len(rounds)}", "function": {"name": "web_search", "arguments": "{\"query\": \"x\"}"}}]}, "finish_reason": "tool_calls"}]})
        else:
            assert "answer now" in body["messages"][-1]["content"].lower()
            text = sse({"choices": [{"delta": {"content": "Best I found."}}]})
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})

    async def fake(args):
        return {"text": "nothing useful", "summary": "searched"}

    async def go():
        return [e async for e in agent.run("http://gw.test/v1/chat/completions", {"model": "m", "messages": [{"role": "user", "content": "x"}]},
                                           {"web_search": (agent.WEB_SEARCH, fake)}, transport=httpx.MockTransport(handler))]

    import asyncio
    events = asyncio.run(go())
    assert events[-1]["type"] == "done" and len(rounds) == agent.MAX_ROUNDS
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "Best I found."


# ---------- security review fixes ----------

def test_connector_secrets_are_never_sent_out(env):  # noqa: F811
    app = daemon.create_app(engine=FakeEngine(), sampler=FakeSampler())
    mac = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    mac.post("/api/tools", json={"mcp_servers": [{"name": "gh", "command": "gh-mcp", "env": {"GITHUB_TOKEN": "ghp_secret"}}]})
    shown = mac.get("/api/tools").json()["mcp_servers"][0]["env"]
    assert shown == {"GITHUB_TOKEN": tools.HIDDEN} and "ghp_secret" not in mac.get("/api/tools").text
    # Saving the list back from the page (with hidden values) keeps the real secret.
    mac.post("/api/tools", json={"mcp_servers": [{"name": "gh", "command": "gh-mcp", "env": shown, "enabled": False}]})
    assert tools.settings()["mcp_servers"][0]["env"]["GITHUB_TOKEN"] == "ghp_secret"


def test_python_cannot_start_other_programs():
    code = ("import subprocess\n"
            "for cmd in (['/bin/echo', 'hi'], ['/usr/bin/osascript', '-e', 'return 1']):\n"
            "    try:\n        subprocess.run(cmd, capture_output=True, timeout=5, check=True); print('ran')\n"
            "    except Exception: print('blocked')\n")
    assert sandbox.run(code)["stdout"].split() == ["blocked", "blocked"]


def test_pages_are_fetched_from_the_address_that_was_checked():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname")))
        return httpx.Response(200, text="<html><title>T</title><body><p>Hello there, this is a page.</p></body></html>",
                              headers={"content-type": "text/html"})
    answers = iter([["93.184.216.34"], ["10.0.0.5"]])  # a second lookup would be rebound to a private address
    web.read_page("https://public.example/a", resolve=lambda h: next(answers), transport=httpx.MockTransport(handler))
    assert seen == [("93.184.216.34", "public.example", "public.example")]



def test_only_one_system_message_reaches_the_model():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["messages"])
        return httpx.Response(200, text=sse({"choices": [{"delta": {"content": "ok"}}]}), headers={"content-type": "text/event-stream"})

    async def go():
        return [e async for e in agent.run("http://gw.test/v1/chat/completions",
                                           {"model": "m", "messages": [{"role": "system", "content": "Use the notes."}, {"role": "user", "content": "x"}]},
                                           {}, transport=httpx.MockTransport(handler))]

    import asyncio
    asyncio.run(go())
    roles = [m["role"] for m in seen[0]]
    assert roles == ["system", "user"] and "Use the notes." in seen[0][0]["content"] and "Today is" in seen[0][0]["content"]


# ---------- Make models: live progress from the training and conversion tools ----------

def test_training_lines_become_progress():
    from orchard.engines import tools as engine_tools
    assert engine_tools.parse_progress_line("Iter 40: Train loss 2.315, Learning Rate 1.000e-05, It/sec 1.832, Tokens/sec 612.4, Trained Tokens 13532, Peak mem 6.112 GB") == \
        {"step": 40, "loss": 2.315, "per_second": 1.832, "peak_gb": 6.112}
    assert engine_tools.parse_progress_line("Iter 200: Val loss 1.905, Val took 3.1s") == {"step": 200, "val_loss": 1.905}
    assert engine_tools.parse_progress_line("[INFO] Quantizing") == {"stage": "Shrinking the weights"}
    assert engine_tools.parse_progress_line("Loading pretrained model") == {"stage": "Loading the model"}
    assert engine_tools.parse_progress_line("nothing to see") is None
    # The newer table format, with colours
    assert engine_tools.parse_progress_line("\x1b[38;5;244m  20\x1b[0m    \x1b[1;32m0.618 \u25bc\x1b[0m    \x1b[1m  905\x1b[0m    \x1b[38;5;244m  0.9k\x1b[0m") == \
        {"step": 20, "loss": 0.618, "tokens_per_second": 905.0}
    assert engine_tools.parse_progress_line("\x1b[38;5;244m  30\x1b[0m    \x1b[1;35mval\x1b[0m \x1b[1m0.520\x1b[0m    \x1b[38;5;244m0.03s\x1b[0m") == \
        {"step": 30, "val_loss": 0.52}


def test_tool_runs_report_each_line(tmp_path):
    from orchard.engines import tools as engine_tools
    seen = []
    engine_tools.run(["/bin/sh", "-c", "echo 'Iter 10: Train loss 3.0, It/sec 2.0'; printf 'Iter 20: Train loss 2.5\\r'"],
                     tmp_path / "log.txt", on_line=seen.append)
    assert seen == ["Iter 10: Train loss 3.0, It/sec 2.0", "Iter 20: Train loss 2.5"]
    assert "Iter 10" in (tmp_path / "log.txt").read_text()


def test_ipv4_is_tried_first_and_an_unreachable_address_is_skipped():
    tried = []

    def handler(request):
        tried.append(request.url.host)
        if ":" in request.url.host:
            raise httpx.ConnectError("no route to host")
        return httpx.Response(200, text="hello", headers={"content-type": "text/plain"})
    resolve = lambda host: ["2606:4700::1", "93.184.216.34"]
    assert web._check("https://public.example/", resolve) == "2606:4700::1"  # the order given is kept for checks
    page = web.read_page("https://public.example/", resolve=lambda h: ["2606:4700::1", "93.184.216.34"],
                         transport=httpx.MockTransport(handler))
    assert page["text"] == "hello" and len(tried) == 2 and tried[-1] == "93.184.216.34"


def test_the_resolver_puts_ipv4_first(monkeypatch):
    monkeypatch.setattr(web.socket, "getaddrinfo", lambda host, port: [
        (0, 0, 0, "", ("2606:4700::1", 0, 0, 0)), (0, 0, 0, "", ("93.184.216.34", 0)), (0, 0, 0, "", ("93.184.216.34", 0))])
    assert web._resolve("x") == ["93.184.216.34", "2606:4700::1"]
