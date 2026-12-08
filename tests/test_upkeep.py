import json

import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine
from tests.test_scanner import make_hf_snapshot, make_mlx_model


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    for name, rev in (("old", "sha-1"), ("current", "sha-9")):
        m = root / "models" / "org" / name
        make_mlx_model(m)
        (m / ".orchard").mkdir()
        (m / ".orchard" / "manifest.json").write_text(json.dumps({"repo_id": f"org/{name}", "revision": rev}))
    return tmp_path


def client(info):
    app = daemon.create_app(engine=FakeEngine(), hub_info=info)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def test_update_check_finds_newer_versions(env):
    latest = {"org/old": "sha-2", "org/current": "sha-9"}
    reply = client(lambda repo, rev: {"sha": latest[repo], "size_bytes": 1}).get("/api/updates").json()
    assert reply["updates"] == [{"name": "org/old", "have": "sha-1", "latest": "sha-2"}]
    assert reply["checked"] == 2


def test_update_check_survives_missing_repos(env):
    def info(repo, rev):
        raise LookupError("gone")
    assert client(info).get("/api/updates").json()["updates"] == []


def test_cleanup_finds_duplicates_and_leftovers(env):
    make_hf_snapshot(env / "home" / ".cache" / "huggingface" / "hub", "org/old", "a" * 40, payload=2000)
    (env / "Models" / ".incoming" / "stale").mkdir(parents=True)
    (env / "Models" / ".incoming" / "stale" / "part").write_bytes(b"0" * 500)
    data = client(lambda r, v: {}).get("/api/cleanup").json()
    (dup,) = data["duplicates"]
    assert dup["name"] == "org/old" and sorted(c["source"] for c in dup["copies"]) == ["hf-cache", "store"]
    assert data["leftover_bytes"] == 500
    assert data["pictures_bytes"] == 0
