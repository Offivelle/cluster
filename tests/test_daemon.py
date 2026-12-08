import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_scanner import make_mlx_model

FAKE_HARDWARE = {"model": "Mac16,11", "chip": "Apple M4 Pro", "memory_bytes": 24 * 2**30}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware", lambda: FAKE_HARDWARE)
    monkeypatch.setattr(daemon, "computer_name", lambda: "Test Mac")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    make_mlx_model(root / "models" / "org" / "tiny")
    return tmp_path


def local_client(app):
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))


def remote_client(app, headers=None):
    return TestClient(app, base_url="http://192.168.1.10:7420", client=("192.168.1.20", 50000),
                      headers=headers or {})


def test_node_identity_is_stable(env):
    first = local_client(daemon.create_app()).get("/api/node").json()
    second = local_client(daemon.create_app()).get("/api/node").json()
    assert first["id"] == second["id"]
    assert first["name"] == "Test Mac"
    assert first["hardware"] == FAKE_HARDWARE


def test_models_lists_store_models(env):
    data = local_client(daemon.create_app()).get("/api/models").json()
    (store,) = data["stores"]
    assert store["status"] == "online"
    assert [m["name"] for m in store["models"]] == ["org/tiny"]


def test_loopback_needs_no_key(env):
    assert local_client(daemon.create_app()).get("/api/node").status_code == 200


def test_network_request_without_key_is_refused(env):
    assert remote_client(daemon.create_app()).get("/api/node").status_code == 401


def test_network_request_with_cluster_key_is_allowed(env):
    token = config.cluster_token()
    client = remote_client(daemon.create_app(), {"Authorization": f"Bearer {token}"})
    assert client.get("/api/node").status_code == 200


def test_network_request_with_wrong_key_is_refused(env):
    client = remote_client(daemon.create_app(), {"Authorization": "Bearer nope"})
    assert client.get("/api/node").status_code == 401


def test_foreign_host_name_is_refused(env):
    # A web page on the internet must not reach the service through DNS tricks.
    client = TestClient(daemon.create_app(), base_url="http://evil.example.com:7420",
                        client=("127.0.0.1", 50000))
    assert client.get("/api/node").status_code == 403


def test_dot_local_host_name_is_allowed(env):
    client = TestClient(daemon.create_app(self_url="http://my-mac-mini.local:7420"), base_url="http://my-mac-mini.local:7420",
                        client=("127.0.0.1", 50000))
    assert client.get("/api/node").status_code == 200


def test_dashboard_page_is_served(env):
    response = local_client(daemon.create_app()).get("/")
    assert response.status_code == 200
    assert "<html" in response.text.lower()


def fake_peer(token, *, fail=False):
    def handler(request: httpx.Request) -> httpx.Response:
        if fail:
            raise httpx.ConnectError("unreachable", request=request)
        assert request.headers["authorization"] == f"Bearer {token}"
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"id": "peer-1", "name": "Peer Mac", "hardware": {}})
        if request.url.path == "/api/models":
            return httpx.Response(200, json={"stores": [], "foreign": [{"name": "org/remote"}]})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


async def same_url(url):
    # The real router always answers with an address; use a cable address here.
    return "http://169.254.1.2:7420", url.split("//", 1)[1]


async def no_route(url):
    return None


def test_cluster_includes_this_mac_and_peers(env):
    config.add_peer("http://peer.local:7420")
    app = daemon.create_app(peer_transport=fake_peer(config.cluster_token()), router=same_url)
    nodes = local_client(app).get("/api/cluster").json()["nodes"]
    assert [n["node"]["name"] for n in nodes] == ["Test Mac", "Peer Mac"]
    assert nodes[0]["self"] is True
    assert nodes[1]["reachable"] is True
    assert nodes[1]["models"]["foreign"][0]["name"] == "org/remote"


def test_cluster_reports_unreachable_peer(env):
    config.add_peer("http://gone.local:7420")
    app = daemon.create_app(peer_transport=fake_peer("x", fail=True), router=same_url)
    nodes = local_client(app).get("/api/cluster").json()["nodes"]
    assert nodes[1]["reachable"] is False
    assert nodes[1]["url"] == "http://gone.local:7420"
    assert nodes[1]["error"]


def test_peer_can_register_itself_with_the_key(env):
    token = config.cluster_token()
    client = remote_client(daemon.create_app(), {"Authorization": f"Bearer {token}"})
    response = client.post("/api/peers", json={"url": "http://studio.local:7420"})
    assert response.status_code == 200
    assert config.load()["peers"] == ["http://studio.local:7420"]


def test_peer_registration_rejects_bad_url(env):
    response = local_client(daemon.create_app()).post("/api/peers", json={"url": "file:///etc"})
    assert response.status_code == 400


def test_cluster_reports_peer_with_no_answering_address(env):
    config.add_peer("http://gone.local:7420")
    app = daemon.create_app(router=no_route)
    (_, peer) = local_client(app).get("/api/cluster").json()["nodes"]
    assert peer["reachable"] is False
    assert "no address" in peer["error"]


def test_peer_requests_keep_the_mac_name_as_host(env):
    seen = []

    def handler(request):
        seen.append(request.headers["host"])
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"id": "p", "name": "Peer", "hardware": {}})
        return httpx.Response(200, json={"stores": [], "foreign": []})

    async def to_ip(url):
        return "http://169.254.1.2:7420", "studio.local:7420"

    config.add_peer("http://studio.local:7420")
    app = daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_ip)
    (_, peer) = local_client(app).get("/api/cluster").json()["nodes"]
    assert peer["via"] == "http://169.254.1.2:7420"
    assert set(seen) == {"studio.local:7420"}


# --- security: another website must not be able to add a peer or steal the key ---


def test_peer_registration_from_another_website_is_refused(env):
    client = local_client(daemon.create_app())
    response = client.post("/api/peers", json={"url": "http://studio.local:7420"},
                           headers={"Origin": "https://evil.example.com"})
    assert response.status_code == 403
    assert config.load()["peers"] == []


def test_peer_registration_as_plain_text_is_refused(env):
    # A browser can send text/plain across sites without asking first; JSON it cannot.
    client = local_client(daemon.create_app())
    response = client.post("/api/peers", content='{"url": "http://studio.local:7420"}',
                           headers={"Content-Type": "text/plain"})
    assert response.status_code == 415
    assert config.load()["peers"] == []


def test_peer_registration_from_the_dashboard_itself_is_allowed(env):
    client = local_client(daemon.create_app())
    response = client.post("/api/peers", json={"url": "http://studio.local:7420"},
                           headers={"Origin": "http://127.0.0.1:7420"})
    assert response.status_code == 200


def test_peer_registration_rejects_public_internet_host(env):
    client = local_client(daemon.create_app())
    for url in ("http://evil.example.com:7420", "http://8.8.8.8:7420"):
        assert client.post("/api/peers", json={"url": url}).status_code == 400
    assert config.load()["peers"] == []


def test_peer_registration_accepts_private_and_link_local_ips(env):
    client = local_client(daemon.create_app())
    for url in ("http://169.254.22.22:7420", "http://192.168.1.38:7420"):
        assert client.post("/api/peers", json={"url": url}).status_code == 200


def test_key_is_never_sent_to_a_public_address(env):
    sent = []

    def handler(request):
        sent.append(request.headers.get("authorization"))
        return httpx.Response(200, json={})

    async def to_public(url):
        return "http://8.8.8.8:7420", "studio.local:7420"

    data = config.load()
    data["peers"] = ["http://studio.local:7420"]
    config.save(data)
    app = daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_public)
    (_, peer) = local_client(app).get("/api/cluster").json()["nodes"]
    assert peer["reachable"] is False
    assert sent == []


def test_change_from_a_different_local_address_is_refused(env):
    client = local_client(daemon.create_app())
    for origin in ("http://192.168.1.50", "http://169.254.9.9:7420", "http://127.0.0.1:9999"):
        reply = client.post("/api/peers", json={"url": "http://studio.local:7420"}, headers={"Origin": origin})
        assert reply.status_code == 403, origin
    assert config.load()["peers"] == []


def test_public_ip_in_host_header_is_refused(env):
    client = TestClient(daemon.create_app(), base_url="http://8.8.8.8:7420", client=("127.0.0.1", 5))
    assert client.get("/api/node").status_code == 403
    ok = TestClient(daemon.create_app(), base_url="http://[::1]:7420", client=("127.0.0.1", 5))
    assert ok.get("/api/node").status_code == 200
