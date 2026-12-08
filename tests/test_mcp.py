import io
import json

import pytest

from orchard.mcp import server


class FakeService:
    def __init__(self):
        self.calls = []

    def models(self):
        return [{"id": "org/coder", "owned_by": "Studio"}, {"id": "org/tiny", "owned_by": "Mini"}]

    def chat(self, model, messages, max_tokens):
        self.calls.append((model, messages, max_tokens))
        return "def add(a, b):\n    return a + b"


def run(requests, service=None, cwd=None):
    out = io.StringIO()
    lines = "\n".join(json.dumps(r) for r in requests) + "\n"
    server.serve(io.StringIO(lines), out, service or FakeService(), cwd=cwd)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def call(name, arguments, **kw):
    (reply,) = run([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": name, "arguments": arguments}}], **kw)
    return reply["result"]


def test_initialize_and_tool_list():
    replies = run([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ])
    assert len(replies) == 2  # notifications get no reply
    assert replies[0]["result"]["serverInfo"]["name"] == "offivelle-cluster"
    assert replies[0]["result"]["protocolVersion"] == "2025-06-18"
    names = [t["name"] for t in replies[1]["result"]["tools"]]
    assert names == ["list_local_models", "ask_local_model", "delegate_code"]
    assert all(t["inputSchema"]["type"] == "object" for t in replies[1]["result"]["tools"])


def test_list_local_models():
    text = call("list_local_models", {})["content"][0]["text"]
    assert "org/coder" in text and "Studio" in text


def test_ask_local_model_uses_named_model():
    service = FakeService()
    result = call("ask_local_model", {"prompt": "hi", "model": "org/tiny"}, service=service)
    assert "def add" in result["content"][0]["text"]
    assert service.calls[0][0] == "org/tiny"
    assert service.calls[0][1][-1] == {"role": "user", "content": "hi"}


def test_ask_local_model_defaults_to_configured_model(monkeypatch):
    monkeypatch.setenv("ORCHARD_CODE_MODEL", "org/coder")
    service = FakeService()
    call("ask_local_model", {"prompt": "hi"}, service=service)
    assert service.calls[0][0] == "org/coder"


def test_delegate_code_sends_files_and_never_writes(tmp_path):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    pass\n")
    service = FakeService()
    result = call("delegate_code", {"task": "implement add", "files": ["calc.py"], "model": "org/coder"},
                  service=service, cwd=tmp_path)
    prompt = service.calls[0][1][-1]["content"]
    assert "implement add" in prompt and "def add(a, b):" in prompt and "calc.py" in prompt
    assert "def add" in result["content"][0]["text"]
    assert (tmp_path / "calc.py").read_text() == "def add(a, b):\n    pass\n"


def test_delegate_code_refuses_files_outside_the_project(tmp_path):
    secret = tmp_path.parent / "secret.txt"
    secret.write_text("s")
    result = call("delegate_code", {"task": "t", "files": ["../secret.txt"], "model": "m"}, cwd=tmp_path)
    assert result["isError"] is True
    assert "outside" in result["content"][0]["text"]


def test_tool_errors_are_reported_not_raised():
    class Broken(FakeService):
        def chat(self, model, messages, max_tokens):
            raise RuntimeError("model org/x is not on any of your Macs")

    result = call("ask_local_model", {"prompt": "hi", "model": "org/x"}, service=Broken())
    assert result["isError"] is True and "not on any" in result["content"][0]["text"]


def test_no_model_chosen_is_explained(monkeypatch):
    monkeypatch.delenv("ORCHARD_CODE_MODEL", raising=False)
    result = call("ask_local_model", {"prompt": "hi"})
    assert result["isError"] is True and "list_local_models" in result["content"][0]["text"]


def test_unknown_method_and_bad_json():
    out = io.StringIO()
    server.serve(io.StringIO('not json\n{"jsonrpc":"2.0","id":7,"method":"nope"}\n'), out, FakeService())
    (reply,) = [json.loads(l) for l in out.getvalue().splitlines()]
    assert reply["id"] == 7 and reply["error"]["code"] == -32601


def test_thinking_model_that_runs_out_is_explained():
    data = {"choices": [{"finish_reason": "length", "message": {"role": "assistant", "reasoning_content": "hmm"}}]}
    with pytest.raises(RuntimeError, match="larger max_tokens"):
        server.answer_text(data)


def test_answer_text_returns_content_and_ignores_thinking():
    data = {"choices": [{"finish_reason": "stop", "message": {"content": "42", "reasoning_content": "long"}}]}
    assert server.answer_text(data) == "42"


def test_default_model_comes_from_the_page_setting_first(monkeypatch):
    monkeypatch.setenv("ORCHARD_CODE_MODEL", "org/env")

    class WithSetting(FakeService):
        def default_model(self):
            return "org/page"

    service = WithSetting()
    call("ask_local_model", {"prompt": "hi"}, service=service)
    assert service.calls[0][0] == "org/page"
