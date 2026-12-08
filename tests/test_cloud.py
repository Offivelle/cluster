import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.cloud import providers, subscriptions
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine
from tests.test_scanner import make_mlx_model


class FakeMessage:
    def __init__(self, data):
        self.data = data

    def to_dict(self):
        return self.data


class FakeMessages:
    def __init__(self, log):
        self.log = log

    async def create(self, *, model, messages, max_tokens, system=None, stop_sequences=None,
                     extra_body=None, betas=None, fallbacks=None, **rest):
        self.log.append({"model": model, "messages": messages, "system": system,
                         "extra_body": extra_body, "betas": betas, "fallbacks": fallbacks})
        return FakeMessage({"id": "msg_1", "content": [{"type": "text", "text": "hi from claude"}],
                            "stop_reason": "end_turn", "usage": {"input_tokens": 3, "output_tokens": 4}})


class FakeAnthropic:
    def __init__(self, log):
        self.log = log
        self.messages = FakeMessages(log)
        self.beta = type("B", (), {"messages": FakeMessages(log)})()

    async def close(self):
        self.log.append("closed")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    make_mlx_model(root / "models" / "org" / "local")
    return root


def make(keys, log=None, transport=None, client=("127.0.0.1", 5)):
    cloud = providers.Cloud(lambda p: keys.get(p), anthropic_client=lambda k: FakeAnthropic(log if log is not None else []),
                            transport=transport)
    app = daemon.create_app(engine=FakeEngine(), cloud=cloud)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=client)


def test_translation_to_claude_and_back():
    params = providers.to_claude_request({"messages": [
        {"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]}, "claude-opus-5-5")
    assert params == {"model": "claude-opus-5-5", "messages": [{"role": "user", "content": "hi"}],
                      "max_tokens": 16000, "system": "be brief"}
    answer = providers.to_openai_response({"content": [{"type": "text", "text": "yo"}],
                                           "stop_reason": "max_tokens", "usage": {}}, "claude/x")
    assert answer["choices"][0] == {"index": 0, "finish_reason": "length",
                                    "message": {"role": "assistant", "content": "yo"}}


def test_openai_style_chat_to_claude_uses_fallbacks_on_opus(env):
    log = []
    reply = make({"anthropic": "k"}, log).post("/v1/chat/completions", json={
        "model": "claude/claude-opus-5-5", "messages": [{"role": "user", "content": "hi"}]})
    assert reply.json()["choices"][0]["message"]["content"] == "hi from claude"
    assert log[0]["model"] == "claude-opus-5-5"
    assert log[0]["fallbacks"] == "default" and log[0]["betas"] == ["server-side-fallback-2026-07-01"]


def test_claude_style_request_passes_through(env):
    log = []
    reply = make({"anthropic": "k"}, log).post("/v1/messages", json={
        "model": "claude/claude-haiku-5-5", "max_tokens": 50, "messages": [{"role": "user", "content": "hi"}],
        "some_new_field": 1})
    assert reply.json()["content"][0]["text"] == "hi from claude"
    assert log[0]["model"] == "claude-haiku-5-5" and log[0]["extra_body"] == {"some_new_field": 1}


def test_cloud_models_listed_only_with_a_key(env):
    ids = lambda c: [m["id"] for m in c.get("/v1/models").json()["data"]]
    assert "claude/claude-opus-5-5" not in ids(make({}))
    assert "claude/claude-opus-5-5" in ids(make({"anthropic": "k"}))


def test_missing_key_is_explained(env):
    reply = make({}).post("/v1/chat/completions", json={"model": "claude/claude-opus-5-5", "messages": []})
    assert reply.status_code == 400 and "API key" in reply.json()["error"]["message"]


def test_openai_models_pass_through_with_the_key(env):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(b'{"ok":1}'), headers={"content-type": "application/json"})

    reply = make({"openai": "sk-1"}, transport=httpx.MockTransport(handler)).post(
        "/v1/chat/completions", json={"model": "openai/gpt-x", "messages": []})
    assert reply.json() == {"ok": 1}
    assert seen[0].url == "https://api.openai.com/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer sk-1"
    assert json.loads(seen[0].content)["model"] == "gpt-x"


def test_keys_can_only_be_set_from_this_mac(env, monkeypatch):
    stored = {}
    monkeypatch.setattr(daemon.cloud_keys, "set_key", lambda p, k: stored.__setitem__(p, k))
    local = make({})
    assert local.post("/api/cloud-keys", json={"provider": "anthropic", "key": "sk-ant"}).status_code == 200
    assert stored == {"anthropic": "sk-ant"}
    remote = make({}, client=("169.254.1.9", 5))
    remote.headers["Authorization"] = f"Bearer {config.cluster_token()}"
    assert remote.post("/api/cloud-keys", json={"provider": "anthropic", "key": "x"}).status_code == 403
    assert local.post("/api/cloud-keys", json={"provider": "bad", "key": "x"}).status_code == 400


def test_cloud_status_never_reveals_keys(env):
    data = make({"anthropic": "sk-ant-secret"}).get("/api/cloud").json()
    assert data["keys"] == {"anthropic": True, "openai": False}
    assert "secret" not in json.dumps(data)


# --- subscriptions ---


def test_subscription_commands_have_no_tools(tmp_path):
    claude = subscriptions.command("claude", "hi", tmp_path / "o")
    assert claude[:2] == ["claude", "-p"] and claude[claude.index("--tools") + 1] == ""
    assert claude[-2:] == ["--", "hi"]
    codex = subscriptions.command("codex", "hi", tmp_path / "o")
    assert codex[:4] == ["codex", "exec", "-s", "read-only"] and codex[-2:] == ["--", "hi"]


def test_question_starting_with_a_dash_stays_text(tmp_path):
    cmd = subscriptions.command("claude", "--dangerously-skip-permissions", tmp_path / "o")
    assert cmd.index("--") < cmd.index("--dangerously-skip-permissions")


def test_subscription_parse(tmp_path):
    assert subscriptions.parse("claude", json.dumps({"result": "ok", "is_error": False}), tmp_path / "x") == "ok"
    with pytest.raises(RuntimeError):
        subscriptions.parse("claude", json.dumps({"result": "nope", "is_error": True}), tmp_path / "x")
    (tmp_path / "x").write_text("from codex")
    assert subscriptions.parse("codex", "", tmp_path / "x") == "from codex"


def test_subscription_chat_from_the_page(env, monkeypatch):
    monkeypatch.setattr(daemon.subscriptions, "run", lambda tool, prompt: f"{tool}: {prompt}")
    c = make({})
    reply = c.post("/api/subscription-chat", json={"tool": "claude", "prompt": "hi"},
                   headers={"Origin": "http://127.0.0.1:7420"})
    assert reply.json() == {"answer": "claude: hi"}


def test_subscription_chat_is_not_a_service_for_other_apps_or_macs(env, monkeypatch):
    monkeypatch.setattr(daemon.subscriptions, "run", lambda tool, prompt: "x")
    c = make({})
    assert c.post("/api/subscription-chat", json={"tool": "claude", "prompt": "hi"}).status_code == 403
    # A page on another device on the network is not this page.
    assert c.post("/api/subscription-chat", json={"tool": "claude", "prompt": "hi"},
                  headers={"Origin": "http://192.168.1.50"}).status_code == 403
    remote = make({}, client=("169.254.1.9", 5))
    remote.headers["Authorization"] = f"Bearer {config.cluster_token()}"
    assert remote.post("/api/subscription-chat", json={"tool": "claude", "prompt": "hi"},
                       headers={"Origin": "http://127.0.0.1:7420"}).status_code == 403
    assert "subscription" not in json.dumps(c.get("/v1/models").json())


def test_cloud_key_change_from_another_page_is_refused(env, monkeypatch):
    stored = {}
    monkeypatch.setattr(daemon.cloud_keys, "set_key", lambda p, k: stored.__setitem__(p, k))
    reply = make({}).post("/api/cloud-keys", json={"provider": "anthropic", "key": "evil"},
                          headers={"Origin": "http://192.168.1.50:8080"})
    assert reply.status_code == 403 and stored == {}


def test_claude_client_is_closed_after_each_request(env):
    log = []
    make({"anthropic": "k"}, log).post("/v1/chat/completions", json={
        "model": "claude/claude-haiku-5-5", "messages": [{"role": "user", "content": "hi"}]})
    assert log[-1] == "closed"
