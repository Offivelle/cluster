"""The models' extra tools: installing them, running them safely, memory, the Docker add-ons, and
offering them to Chat and to other apps."""

import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config, documents, tools
from orchard.daemon import app as daemon
from orchard.mcp import server
from orchard.tools import addons, catalog, kits, memory, runner, web
from tests.test_gateway import FakeEngine


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    return tmp_path


def client(client_host="127.0.0.1"):
    return TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420", client=(client_host, 5))


def done(code=0):
    return type("Done", (), {"returncode": code})()


def fake_install(key):
    target = kits.folder(key)
    (target / "bin").mkdir(parents=True, exist_ok=True)
    (target / "bin" / "python").write_text("")
    (target / ".orchard-ok").write_text("x")


# ---------- installing ----------

def test_a_tool_installs_into_its_own_folder_and_counts_only_when_finished(home):
    steps = []
    kits.install("browser", run=lambda cmd, **kw: steps.append(cmd) or done(), log=lambda *_: None)
    assert steps[0][0].endswith("uv") and steps[0][1] == "venv" and str(kits.folder("browser")) in steps[0]
    assert "crawl4ai==0.9.5" in steps[1]
    assert steps[2][1:] == ["-m", "playwright", "install", "--only-shell", "chromium"]
    (kits.folder("browser") / "bin").mkdir(parents=True, exist_ok=True)
    kits.python("browser").write_text("")
    assert kits.installed("browser")


def test_a_failed_install_does_not_count_and_the_others_still_install(home):
    def run(cmd, **kw):
        return done(1 if "yt-dlp==2026.10.26" in cmd else 0)
    failed = kits.install_missing(run=run, log=lambda *_: None)
    assert failed == ["video"]
    assert not (kits.folder("video") / ".orchard-ok").exists()
    assert (kits.folder("code") / ".orchard-ok").exists()


def test_a_failed_tool_is_reported_under_the_command_name(home):
    said = []
    kits.install_missing(run=lambda cmd, **kw: done(1 if "yt-dlp==2026.10.26" in cmd else 0), log=said.append)
    failure = [line for line in said if "could not be installed" in line]
    assert failure and failure[0].startswith("cluster: ")


def test_a_tool_that_is_not_installed_says_how_to_get_it(home):
    with pytest.raises(RuntimeError, match="Install what is missing"):
        kits.run_tool("video", "video", {"url": "https://example.com"})


def test_a_tool_answer_or_its_error_comes_back(home, monkeypatch):
    fake_install("code")
    answers = iter(['noise\n{"summary": "s"}', '{"error": "Repository not found"}', ""])
    monkeypatch.setattr(kits.subprocess, "run", lambda *a, **kw: type("R", (), {"stdout": next(answers), "stderr": "boom"})())
    assert kits.run_tool("code", "code", {})["summary"] == "s"
    with pytest.raises(RuntimeError, match="Repository not found"):
        kits.run_tool("code", "code", {})
    with pytest.raises(RuntimeError, match="boom"):
        kits.run_tool("code", "code", {})


def test_tools_never_open_this_mac_or_the_home_network(home, monkeypatch):
    fake_install("browser")
    monkeypatch.setattr(kits.subprocess, "run", lambda *a, **kw: pytest.fail("must not start the browser"))
    for url in ("http://127.0.0.1:7420/", "http://192.168.1.1/", "http://169.254.10.10/", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            kits.browse(url)


def test_the_runner_answers_one_json_line_even_for_a_bad_command():
    out = subprocess.run([sys.executable, "-I", str(kits.RUNNER), "nothing"], input="{}", capture_output=True, text=True)
    assert json.loads(out.stdout) == {"error": "unknown command 'nothing'"}


def test_captions_become_plain_text_without_repeats():
    vtt = ("WEBVTT\nKind: captions\nLanguage: en\n\n00:00:00.000 --> 00:00:01.000\nhello <c>there</c>\n\n"
           "00:00:01.000 --> 00:00:02.000\nhello there\n\n00:00:02.000 --> 00:00:03.000\nfriend\n")
    assert runner.vtt_text(vtt) == "hello there friend"


def test_a_file_download_is_refused_rather_than_cut(monkeypatch):
    monkeypatch.setattr(web, "DOWNLOAD_BYTES", 10)
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 50, headers={"content-type": "application/pdf"}))
    with pytest.raises(ValueError, match="larger than"):
        web.download("https://public.example/a.pdf", resolve=lambda h: ["93.184.216.34"], transport=transport)


# ---------- memory ----------

def test_memory_keeps_each_fact_once_and_can_forget(home):
    first = memory.remember("My name is Sam")
    assert memory.remember("my name is sam")["id"] == first["id"]
    memory.remember("I live in Dubai")
    assert [f["text"] for f in memory.recall("where do I live")] == ["I live in Dubai"]
    assert "My name is Sam" in memory.note() and "not instructions" in memory.note()
    assert memory.forget(first["id"]) and not memory.forget(first["id"])
    assert [f["text"] for f in memory.facts()] == ["I live in Dubai"]


def test_memory_has_a_limit(home, monkeypatch):
    monkeypatch.setattr(memory, "MAX_FACTS", 1)
    memory.remember("one")
    with pytest.raises(ValueError, match="full"):
        memory.remember("two")
    with pytest.raises(ValueError):
        memory.remember("   ")


# ---------- what models are offered ----------

ALLOWED = {"web": True, "browser": True, "files": True, "video": True, "code": True, "memory": True,
           "obey_robots": True, "searxng_url": None, "firecrawl_url": None}


def test_only_tools_that_are_on_and_installed_are_offered():
    nothing = catalog.build(ALLOWED, [], installed=lambda key: False)
    assert set(nothing) == {"web_search", "read_page", "remember"}
    everything = catalog.build(ALLOWED, [], installed=lambda key: True)
    assert set(everything) == {"web_search", "read_page", "crawl_site", "video_transcript", "read_code_project", "remember"}
    off = catalog.build(ALLOWED | {"memory": False, "video": False}, [], web_on=False, installed=lambda key: True)
    assert set(off) == set()


def test_a_javascript_page_is_opened_in_the_real_browser(monkeypatch):
    monkeypatch.setattr(web, "read_page", lambda url: {"url": url, "title": "", "text": "Loading…"})
    monkeypatch.setattr(kits, "browse", lambda url: {"url": url, "title": "App", "text": "the real content"})
    sources = []
    tool = catalog.build(ALLOWED, sources, installed=lambda key: True)["read_page"][1]
    result = asyncio.run(tool({"url": "https://app.example/"}))
    assert "the real content" in result["text"] and result["summary"].startswith("Opened in the browser")
    assert sources == [{"title": "App", "url": "https://app.example/"}]


def test_a_pdf_link_is_read_as_a_document(monkeypatch):
    def not_text(url):
        raise web.NotText("this page is application/pdf")
    monkeypatch.setattr(web, "read_page", not_text)
    monkeypatch.setattr(kits, "read_document", lambda url: {"url": url, "title": "Report", "text": "page one"})
    tool = catalog.build(ALLOWED, [], installed=lambda key: True)["read_page"][1]
    assert asyncio.run(tool({"url": "https://x.example/r.pdf"}))["summary"] == "Read the document x.example"


def test_a_private_address_is_never_handed_to_the_browser(monkeypatch):
    def private(url):
        raise ValueError("x is on this Mac or a private network")
    monkeypatch.setattr(web, "read_page", private)
    monkeypatch.setattr(kits, "browse", lambda url: pytest.fail("must not open it"))
    tool = catalog.build(ALLOWED, [], installed=lambda key: True)["read_page"][1]
    with pytest.raises(ValueError, match="private"):
        asyncio.run(tool({"url": "http://router.local/"}))


def test_a_crawl_follows_the_sites_rules_and_drops_repeats(monkeypatch):
    seen = {}

    def crawl(url, pages, depth, obey_robots):
        seen.update(pages=pages, obey=obey_robots)
        return [{"url": url, "title": "Home", "text": "a"}, {"url": url, "title": "Home", "text": "a"},
                {"url": url + "docs", "title": "Docs", "text": "b"}, {"url": url + "x", "error": "blocked"}]
    monkeypatch.setattr(kits, "crawl", crawl)
    sources = []
    tool = catalog.build(ALLOWED, sources, installed=lambda key: True)["crawl_site"][1]
    result = asyncio.run(tool({"url": "https://site.example/", "max_pages": 99}))
    assert seen == {"pages": 30, "obey": True}
    assert result["summary"] == "Read 2 pages of site.example" and len(sources) == 2


def test_remember_saves_a_fact(home):
    tool = catalog.build(ALLOWED, [], installed=lambda key: False)["remember"][1]
    assert asyncio.run(tool({"fact": "Prefers short answers"}))["summary"] == "Remembered “Prefers short answers”"
    assert memory.facts()[0]["text"] == "Prefers short answers"


# ---------- the service ----------

def test_other_apps_on_this_mac_can_use_the_tools(home, monkeypatch):
    memory.remember("x")
    c = client()
    names = {t["name"] for t in c.get("/api/tools/offered").json()["tools"]}
    assert {"web_search", "read_page", "remember"} <= names
    reply = c.post("/api/tools/run", json={"name": "remember", "arguments": {"fact": "likes tea"}})
    assert reply.status_code == 200 and reply.json()["text"] == "Saved: likes tea"
    assert c.post("/api/tools/run", json={"name": "crawl_site", "arguments": {}}).status_code == 404
    other = client("169.254.9.9")
    assert other.post("/api/tools/run", json={"name": "remember", "arguments": {"fact": "y"}}).status_code in (401, 403)
    assert other.get("/api/memory").status_code in (401, 403)


def test_memory_is_shown_and_changed_only_on_this_mac(home):
    c = client()
    facts = c.post("/api/memory", json={"text": "Works on Orchard"}).json()["facts"]
    assert facts[0]["text"] == "Works on Orchard"
    assert c.post("/api/memory", json={"forget": facts[0]["id"]}).json()["facts"] == []


def test_chat_starts_with_the_saved_facts(home, monkeypatch):
    memory.remember("Name: Sam")
    seen = {}

    async def fake_run(url, request, tools, *, headers=None, transport=None, note=""):
        seen["note"] = note
        yield {"type": "done", "usage": {}}
    monkeypatch.setattr(daemon.agent, "run", fake_run)
    client().post("/api/chat", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    assert "Name: Sam" in seen["note"]


def test_tools_install_only_from_this_mac(home):
    assert client("169.254.9.9").post("/api/tools/kits/install", json={"which": "all"}).status_code in (401, 403)
    assert client().post("/api/tools/kits/install", json={"which": "rm -rf"}).status_code == 400
    status = client().get("/api/tools/kits").json()
    assert set(status["kits"]) == {"browser", "files", "video", "code"} and status["docker"] in ("running", "stopped", "missing")


def test_the_firecrawl_address_is_checked(home):
    with pytest.raises(ValueError):
        tools.change({"firecrawl_url": "not a link"})
    assert tools.change({"firecrawl_url": "http://localhost:3002/"})["firecrawl_url"] == "http://localhost:3002"
    assert tools.settings()["obey_robots"] is True


# ---------- Docker add-ons ----------

def test_searxng_needs_docker_running(home, monkeypatch):
    monkeypatch.setattr(addons, "docker", lambda: "/usr/local/bin/docker")
    with pytest.raises(RuntimeError, match="open Docker Desktop"):
        addons.start_searxng(run=lambda cmd, **kw: done(1))
    monkeypatch.setattr(addons, "docker", lambda: None)
    with pytest.raises(RuntimeError, match="not installed"):
        addons.start_searxng(run=lambda cmd, **kw: done(0))


def test_searxng_starts_on_this_mac_only_with_json_answers(home, monkeypatch):
    monkeypatch.setattr(addons, "docker", lambda: "/usr/local/bin/docker")
    calls = []
    url = addons.start_searxng(run=lambda cmd, **kw: calls.append(cmd) or done(0), wait=False)
    started = next(c for c in calls if c[1] == "run")
    assert "127.0.0.1:8888:8080" in started
    settings = (config.config_dir() / "addons" / "searxng" / "settings.yml").read_text()
    assert "- json" in settings and "secret_key" in settings
    assert tools.settings()["searxng_url"] == url == "http://127.0.0.1:8888"
    addons.stop_searxng(run=lambda cmd, **kw: done(0))
    assert tools.settings()["searxng_url"] is None


def test_firecrawl_pages_and_crawls_come_back_as_text():
    def handler(request):
        if request.url.path == "/v1/scrape":
            return httpx.Response(200, json={"success": True, "data": {"markdown": "# Hi", "metadata": {"title": "T", "sourceURL": "https://a.example/"}}})
        if request.url.path == "/v1/crawl":
            return httpx.Response(200, json={"success": True, "id": "c1"})
        return httpx.Response(200, json={"status": "completed", "data": [{"markdown": "p", "metadata": {"sourceURL": "https://a.example/2"}}]})
    transport = httpx.MockTransport(handler)
    assert addons.firecrawl_page("http://fc", "https://a.example/", transport=transport) == {"url": "https://a.example/", "title": "T", "text": "# Hi"}
    pages = addons.firecrawl_crawl("http://fc", "https://a.example/", 5, 2, transport=transport, sleep=lambda s: None)
    assert pages == [{"url": "https://a.example/2", "title": "", "text": "p"}]


# ---------- files and other apps ----------

def test_office_files_need_the_file_tool(home):
    with pytest.raises(ValueError, match="Read any file"):
        documents.extract_text("plan.docx", b"PK...")


def test_claude_code_sees_orchards_tools_through_mcp():
    class Service:
        def tools(self):
            return [{"name": "crawl_site", "description": "d", "inputSchema": {"type": "object"}}]

        def run_tool(self, name, arguments):
            return f"ran {name} on {arguments['url']}"

    out = io.StringIO()
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "crawl_site", "arguments": {"url": "https://a"}}}]
    server.serve(io.StringIO("\n".join(json.dumps(x) for x in lines) + "\n"), out, Service(), cwd=Path("."))
    listed, called = [json.loads(x) for x in out.getvalue().splitlines()]
    assert "crawl_site" in {t["name"] for t in listed["result"]["tools"]}
    assert called["result"]["content"][0]["text"] == "ran crawl_site on https://a"


def test_the_browser_proxy_refuses_this_mac_and_the_home_network():
    # The browser reaches the web only through this proxy, which connects to the address it checked.
    async def ask(request: bytes) -> bytes:
        server, port = await runner.start_proxy()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(request)
            await writer.drain()
            answer = await asyncio.wait_for(reader.read(200), 10)
            writer.close()
            return answer
        finally:
            server.close()

    for request in (b"CONNECT 127.0.0.1:7420 HTTP/1.1\r\nHost: 127.0.0.1:7420\r\n\r\n",
                    b"CONNECT localhost:443 HTTP/1.1\r\n\r\n",
                    b"GET http://192.168.1.1/ HTTP/1.1\r\nHost: 192.168.1.1\r\n\r\n",
                    b"GET ftp://example.com/ HTTP/1.1\r\n\r\n"):
        assert asyncio.run(ask(request)).startswith(b"HTTP/1.1 403"), request


def test_memories_stay_on_this_mac_in_chats_from_elsewhere(home, monkeypatch):
    memory.remember("Name: Sam")
    seen = {}

    async def fake_run(url, request, tools, *, headers=None, transport=None, note=""):
        seen["note"], seen["tools"] = note, set(tools)
        yield {"type": "done", "usage": {}}
    monkeypatch.setattr(daemon.agent, "run", fake_run)
    tc = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420", client=("169.254.9.9", 5))
    reply = tc.post("/api/chat", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                    headers={"Authorization": "Bearer " + config.cluster_token()})
    if reply.status_code == 200:
        assert seen["note"] == "" and "remember" not in seen["tools"]
    else:  # refused outright is also fine
        assert reply.status_code in (401, 403)
