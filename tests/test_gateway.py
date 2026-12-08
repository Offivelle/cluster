import json

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_scanner import make_mlx_model

PEER = "http://peer.local:7420"


class FakeEngine:
    def __init__(self):
        self.ensured = []

    def ensure(self, models):
        self.ensured.append(sorted(m.name for m in models))
        return "http://engine.test", "engine-key"

    def status(self):
        return {"running": True, "loaded": ["org/local"]}

    def stop(self):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Test Mac")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    make_mlx_model(root / "models" / "org" / "local")
    return root


async def to_cable(url):
    return "http://169.254.1.2:7420", url.split("//", 1)[1]


def network(seen, peer_models=("org/remote",), peer_loaded=()):
    def handler(request):
        if request.url.path == "/api/engine":
            return httpx.Response(200, json={"running": True, "loaded": list(peer_loaded)})
        seen.append(request)
        if request.url.host == "engine.test":
            body = json.loads(request.content)
            reply = json.dumps({"from": "engine", "model": body["model"]}).encode()
            return httpx.Response(200, stream=httpx.ByteStream(reply),
                                  headers={"content-type": "application/json"})
        if request.url.path == "/api/models":
            return httpx.Response(200, json={"stores": [], "foreign": [
                {"name": n, "usable": True, "source": "store"} for n in peer_models]})
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"name": "Peer Mac"})
        if request.url.path.startswith("/v1/"):
            return httpx.Response(200, stream=httpx.ByteStream(b"data: one\n\ndata: two\n\n"),
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def make(seen, engine=None, **kw):
    app = daemon.create_app(peer_transport=network(seen, **kw), router=to_cable,
                            engine=engine or FakeEngine())
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))


def test_local_model_goes_to_the_engine_with_its_own_name_and_key(env):
    seen, engine = [], FakeEngine()
    reply = make(seen, engine).post("/v1/chat/completions", json={"model": "org/local", "messages": []})
    assert reply.json() == {"from": "engine", "model": "org--local"}
    (request,) = seen
    assert request.url.host == "engine.test"
    assert request.headers["authorization"] == "Bearer engine-key"
    assert engine.ensured == [["org/local"]]


def test_claude_style_request_reaches_the_engine_with_its_headers(env):
    seen = []
    make(seen).post("/v1/messages", json={"model": "org/local", "messages": []},
                    headers={"anthropic-version": "2023-06-01"})
    assert seen[0].url.path == "/v1/messages"
    assert seen[0].headers["x-api-key"] == "engine-key"
    assert seen[0].headers["anthropic-version"] == "2023-06-01"


def test_model_on_another_mac_is_forwarded_there(env):
    config.add_peer(PEER)
    seen = []
    reply = make(seen).post("/v1/chat/completions", json={"model": "org/remote", "stream": True})
    assert reply.text == "data: one\n\ndata: two\n\n"
    assert reply.headers["content-type"].startswith("text/event-stream")
    forwarded = [r for r in seen if r.url.path == "/v1/chat/completions"][0]
    assert forwarded.url.host == "169.254.1.2"
    assert forwarded.headers["host"] == "peer.local:7420"
    assert forwarded.headers["authorization"] == f"Bearer {config.cluster_token()}"
    assert forwarded.headers["x-orchard-hop"] == "1"
    assert json.loads(forwarded.content)["model"] == "org/remote"


def test_unknown_model_is_a_clear_404(env):
    config.add_peer(PEER)
    reply = make([]).post("/v1/chat/completions", json={"model": "org/none"})
    assert reply.status_code == 404
    assert "org/none" in reply.json()["error"]["message"]


def test_forwarded_request_is_never_forwarded_again(env):
    config.add_peer(PEER)
    seen = []
    reply = make(seen).post("/v1/chat/completions", json={"model": "org/remote"},
                            headers={"X-Orchard-Hop": "1"})
    assert reply.status_code == 404
    assert seen == []


def test_missing_model_field_is_rejected(env):
    assert make([]).post("/v1/chat/completions", json={"messages": []}).status_code == 400


def test_models_list_covers_every_mac(env):
    config.add_peer(PEER)
    data = make([]).get("/v1/models").json()["data"]
    assert {(m["id"], m["owned_by"]) for m in data} == {("org/local", "Test Mac"), ("org/remote", "Peer Mac")}


def test_engine_problem_is_reported_not_crashed(env):
    class Broken(FakeEngine):
        def ensure(self, models):
            raise RuntimeError("the oMLX engine is not installed on this Mac")

    reply = make([], Broken()).post("/v1/chat/completions", json={"model": "org/local"})
    assert reply.status_code == 503
    assert "not installed" in reply.json()["error"]["message"]


def test_network_request_may_use_x_api_key(env):
    app = daemon.create_app(peer_transport=network([]), router=to_cable, engine=FakeEngine())
    remote = TestClient(app, base_url="http://169.254.1.1:7420", client=("169.254.1.9", 5))
    assert remote.get("/v1/models").status_code == 401
    assert remote.get("/v1/models", headers={"x-api-key": config.cluster_token()}).status_code == 200


def test_cluster_reports_loaded_models(env):
    (me,) = make([]).get("/api/cluster").json()["nodes"]
    assert me["engine"] == {"running": True, "loaded": ["org/local"]}


def test_same_model_on_two_macs_shares_the_work(env):
    config.add_peer(PEER)
    seen = []
    app = daemon.create_app(peer_transport=network(seen, peer_models=("org/local",)),
                            router=to_cable, engine=FakeEngine())
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))
    app.state.in_flight["local"] = 3  # this Mac is busy
    c.post("/v1/chat/completions", json={"model": "org/local", "stream": True})
    assert any(r.url.host == "169.254.1.2" and r.url.path == "/v1/chat/completions" for r in seen)


def test_idle_local_mac_is_preferred_for_a_shared_model(env):
    config.add_peer(PEER)
    seen = []
    make(seen, peer_models=("org/local",)).post("/v1/chat/completions", json={"model": "org/local"})
    assert [r.url.host for r in seen if r.url.path == "/v1/chat/completions"] == ["engine.test"]


def test_crashed_engine_is_restarted_and_request_retried(env):
    class Flaky(FakeEngine):
        def __init__(self):
            super().__init__()
            self.stops = 0

        def stop(self):
            self.stops += 1

    calls = {"n": 0}

    def handler(request):
        if request.url.host == "engine.test":
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ConnectError("engine gone", request=request)
            return httpx.Response(200, stream=httpx.ByteStream(b'{"ok": true}'),
                                  headers={"content-type": "application/json"})
        return httpx.Response(404)

    engine = Flaky()
    app = daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_cable, engine=engine)
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))
    assert c.post("/v1/chat/completions", json={"model": "org/local"}).json() == {"ok": True}
    assert engine.stops == 1 and len(engine.ensured) == 2


def test_speed_from_the_engine_is_recorded(env):
    from orchard import stats

    def handler(request):
        body = json.dumps({"usage": {"completion_tokens": 200, "generation_tokens_per_second": 87.6}}).encode()
        return httpx.Response(200, stream=httpx.ByteStream(body), headers={"content-type": "application/json"})

    app = daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_cable, engine=FakeEngine())
    TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 1)).post(
        "/v1/chat/completions", json={"model": "org/local"})
    assert stats.speeds() == {"org/local": 88}



def test_a_running_engine_is_not_killed_by_one_failed_connection(env):
    class Alive(FakeEngine):
        def __init__(self):
            super().__init__()
            self.stops = 0

        def running(self):
            return True

        def stop(self):
            self.stops += 1

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    engine = Alive()
    app = daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_cable, engine=engine)
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))
    assert c.post("/v1/chat/completions", json={"model": "org/local"}).status_code == 502
    assert engine.stops == 0


class ColdEngine(FakeEngine):
    def status(self):
        return {"running": True, "loaded": []}


def test_the_mac_the_person_chose_answers(env):
    config.add_peer(PEER)
    seen = []
    make(seen, peer_models=("org/local",)).post("/v1/chat/completions", json={"model": "org/local"},
                                                headers={"X-Orchard-Mac": PEER})
    sent = [r for r in seen if r.url.path == "/v1/chat/completions"]
    assert [r.url.host for r in sent] == ["169.254.1.2"]
    assert "x-orchard-mac" not in sent[0].headers


def test_a_mac_with_the_model_in_memory_is_preferred(env):
    config.add_peer(PEER)
    seen = []
    make(seen, engine=ColdEngine(), peer_models=("org/local",), peer_loaded=("org/local",)).post(
        "/v1/chat/completions", json={"model": "org/local"})
    assert [r.url.host for r in seen if r.url.path == "/v1/chat/completions"] == ["169.254.1.2"]


def test_tiny_answers_do_not_count_as_a_speed():
    from orchard.serve import gateway
    assert gateway._speed(json.dumps({"usage": {"completion_tokens": 1, "generation_tokens_per_second": 5}}).encode()) is None
    assert gateway._speed(json.dumps({"usage": {"completion_tokens": 200, "generation_tokens_per_second": 105.2}}).encode()) == 105.2
