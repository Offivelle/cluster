import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine
from tests.test_scanner import make_mlx_model

GB = 10**9
PEER = "http://peer.local:7420"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware",
                        lambda: {"chip": "Apple M4 Pro", "gpu_memory_bytes": 18 * GB})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return root


async def to_cable(url):
    return "http://169.254.1.2:7420", url.split("//", 1)[1]


def peer(seen=None):
    def handler(request):
        if seen is not None:
            seen.append((request.url.path, request.read()))
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"name": "Studio", "hardware": {
                "chip": "Apple M2 Max", "gpu_memory_bytes": 24 * GB}})
        return httpx.Response(200, json={"ok": True})
    return httpx.MockTransport(handler)


def info(size, mlx=True):
    return lambda repo, rev: {"repo_id": repo, "sha": "s", "size_bytes": size, "mlx": mlx, "gated": False}


def client(**kw):
    kw.setdefault("engine", FakeEngine())
    app = daemon.create_app(router=to_cable, **kw)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))


def test_preview_says_which_mac_fits(env):
    config.add_peer(PEER)
    data = client(peer_transport=peer(), hub_info=info(18 * GB)).get(
        "/api/preview", params={"link": "org/big"}).json()
    assert data["repo_id"] == "org/big"
    assert {m["name"]: m["verdict"] for m in data["macs"]} == {"Mini": "too big", "Studio": "fits"}
    assert data["macs"][1]["url"] == PEER
    assert data["mlx"] is True


def test_preview_flags_models_that_are_not_mlx(env):
    data = client(hub_info=info(1 * GB, mlx=False)).get("/api/preview", params={"link": "org/pt"}).json()
    assert data["mlx"] is False


def test_preview_bad_link_and_unknown_repo(env):
    def missing(repo, rev):
        raise LookupError("no such model on Hugging Face")

    assert client(hub_info=info(1)).get("/api/preview", params={"link": "x"}).status_code == 400
    reply = client(hub_info=missing).get("/api/preview", params={"link": "org/none"})
    assert reply.status_code == 404 and "no such model" in reply.json()["error"]


def test_search_returns_results_and_requires_text(env):
    c = client(hub_search=lambda q, limit: [{"repo_id": "mlx-community/" + q, "downloads": 5}])
    assert c.get("/api/search", params={"q": "qwen"}).json()["results"][0]["repo_id"] == "mlx-community/qwen"
    assert c.get("/api/search", params={"q": " "}).json() == {"results": []}


def test_delete_removes_a_store_model(env):
    make_mlx_model(env / "models" / "org" / "tiny")
    engine = FakeEngine()
    reply = client(engine=engine).post("/api/delete", json={"name": "org/tiny"})
    assert reply.status_code == 200
    assert not (env / "models" / "org" / "tiny").exists()
    assert (env / "models").exists()


def test_delete_never_touches_other_tools_folders(env, tmp_path):
    lm = tmp_path / "home" / ".lmstudio" / "models" / "pub" / "theirs"
    make_mlx_model(lm)
    reply = client().post("/api/delete", json={"name": "pub/theirs"})
    assert reply.status_code == 400 and "LM Studio" in reply.json()["error"]
    assert lm.exists()


def test_delete_unknown_and_bad_names(env):
    c = client()
    assert c.post("/api/delete", json={"name": "org/none"}).status_code == 404
    assert c.post("/api/delete", json={"name": "../../etc"}).status_code == 404


def test_delete_on_another_mac_is_forwarded(env):
    config.add_peer(PEER)
    seen = []
    client(peer_transport=peer(seen)).post("/api/delete", json={"name": "org/tiny", "node": PEER})
    assert seen[-1][0] == "/api/delete" and b"node" not in seen[-1][1]


def test_unload_calls_the_engine(env):
    class Engine(FakeEngine):
        def __init__(self):
            super().__init__()
            self.unloaded = []

        def unload(self, name):
            self.unloaded.append(name)

    engine = Engine()
    assert client(engine=engine).post("/api/unload", json={"name": "org/local"}).status_code == 200
    assert engine.unloaded == ["org/local"]


def test_connect_tells_apps_how_to_reach_this_mac(env):
    data = client().get("/api/connect").json()
    assert data["openai_base_url"] == "http://127.0.0.1:7420/v1"
    assert data["claude_code_command"].startswith("claude mcp add")
    assert data["claude_code_command"].endswith("cluster mcp")


def test_default_model_setting_round_trip(env):
    c = client()
    settings = c.get("/api/settings").json()
    assert (settings["code_model"], settings["ntfy_topic"], settings["remote_access"]) == (None, None, False)
    assert c.post("/api/settings", json={"code_model": "org/coder"}).json()["code_model"] == "org/coder"
    assert c.get("/api/node").json()["settings"]["code_model"] == "org/coder"
    assert c.post("/api/settings", json={"code_model": 5}).status_code == 400


def test_speed_test_measures_and_records(env):
    from orchard import stats
    make_mlx_model(env / "models" / "org" / "local")

    def handler(request):
        assert request.url.host == "engine.test"
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}],
                                         "usage": {"generation_tokens_per_second": 42.4}})

    reply = client(peer_transport=httpx.MockTransport(handler)).post("/api/benchmark", json={"name": "org/local"})
    assert reply.json() == {"name": "org/local", "tokens_per_second": 42}
    assert stats.speeds()["org/local"] == 42


def test_speed_test_unknown_model(env):
    assert client().post("/api/benchmark", json={"name": "org/none"}).status_code == 404


def test_switching_remote_access_restarts_the_service(env):
    restarts = []
    app = daemon.create_app(engine=FakeEngine(), router=to_cable, restart=lambda: restarts.append(1))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))
    assert c.post("/api/settings", json={"remote_access": True}).json()["remote_access"] is True
    assert restarts == [1]
    c.post("/api/settings", json={"remote_access": True})  # no change, no restart
    assert restarts == [1]


def test_load_puts_a_model_in_memory_on_this_mac(env):
    make_mlx_model(env / "models" / "org" / "local")
    asked = []

    def handler(request):
        import json as _json
        asked.append(_json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}], "usage": {"completion_tokens": 1}})

    reply = client(peer_transport=httpx.MockTransport(handler)).post("/api/load", json={"name": "org/local"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["loaded"] == "org/local" and reply.json()["seconds"] >= 0
    assert asked[0]["max_tokens"] == 1


def test_load_unknown_model(env):
    assert client().post("/api/load", json={"name": "org/none"}).status_code == 404
