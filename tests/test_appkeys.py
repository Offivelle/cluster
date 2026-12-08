import pytest
from fastapi.testclient import TestClient

from orchard import appkeys, config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine, network


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return tmp_path


def test_key_is_shown_once_and_stored_only_as_fingerprint(env):
    entry, key = appkeys.create("Cursor")
    assert key.startswith("orch_") and "hash" not in entry
    assert key not in (env / "config" / "app-keys.json").read_text()
    assert appkeys.check(key)["name"] == "Cursor"
    assert appkeys.listing()[0]["requests"] == 1
    assert appkeys.check("orch_wrong") is None
    assert appkeys.revoke(entry["id"]) and appkeys.check(key) is None


def client(addr):
    app = daemon.create_app(engine=FakeEngine(), peer_transport=network([]))
    return TestClient(app, base_url="http://169.254.1.1:7420", client=(addr, 5))


def test_app_key_reaches_ai_routes_only(env):
    _, key = appkeys.create("phone")
    c = client("169.254.1.9")
    c.headers["Authorization"] = f"Bearer {key}"
    assert c.get("/v1/models").status_code == 200
    assert c.get("/api/models").status_code == 403
    assert c.post("/api/delete", json={"name": "org/x"}).status_code == 403


def test_keys_are_managed_only_on_this_mac(env):
    local = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420",
                       client=("127.0.0.1", 5))
    made = local.post("/api/app-keys", json={"name": "Cursor"}).json()
    assert made["key"].startswith("orch_") and made["entry"]["name"] == "Cursor"
    assert [k["name"] for k in local.get("/api/app-keys").json()["keys"]] == ["Cursor"]
    remote = client("169.254.1.9")
    remote.headers["Authorization"] = f"Bearer {config.cluster_token()}"
    assert remote.post("/api/app-keys", json={"name": "x"}).status_code == 403
    assert local.post("/api/app-keys/revoke", json={"id": made["entry"]["id"]}).json() == {"revoked": True}
