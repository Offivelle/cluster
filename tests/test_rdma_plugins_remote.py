import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from orchard import config, plugins
from orchard.cluster import split
from orchard.daemon import app as daemon
from orchard.node import interfaces
from orchard.store import scanner
from tests.test_gateway import FakeEngine


# --- automatic fast mode (RDMA) ---

def node(active, gen=5):
    return {"thunderbolt_generation": gen, "rdma": {"capable": gen == 5, "active_devices": active}}


def test_fast_mode_when_every_mac_has_an_active_rdma_link():
    assert split.transport([node(["rdma_en2"]), node(["rdma_en3"])]) == "jaccl"
    assert split.transport([node(["rdma_en2"]), node([])]) == "ring"  # the other end is not active
    # A Thunderbolt 4 Mac with the Orchard unlock has an active device, so it counts too.
    assert split.transport([node(["rdma_en5"], gen=4), node(["rdma_en4"], gen=5)]) == "jaccl"
    assert split.transport([node(["rdma_en2"], gen=4), node([], gen=4)]) == "ring"  # unlocked but no link up
    assert split.transport([node(["rdma_en2"]), node(["rdma_en3"]), node(["rdma_en4"])]) == "ring"  # 3+ needs a mapped mesh


def test_jaccl_settings_for_two_macs():
    env = split.jaccl_env([["rdma_en2"], ["rdma_en3"]], "169.254.1.1", rank=1, port=7440)
    assert json.loads(env["MLX_IBV_DEVICES"]) == [[None, "rdma_en2"], ["rdma_en3", None]]
    assert env["MLX_JACCL_COORDINATOR"] == "169.254.1.1:7440" and env["MLX_RANK"] == "1"


# --- plug-ins ---

class FakeEntryPoint:
    name = "hello"
    value = "hello_plugin:register"

    def load(self):
        def register(app, context):
            @app.get("/api/plugins/hello")
            async def hello():
                return {"hello": context["mac_name"]()}
        return register


class BrokenEntryPoint(FakeEntryPoint):
    name = "broken"

    def load(self):
        raise ImportError("missing dependency")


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


def test_plugins_add_routes_and_a_broken_one_does_not_stop_the_service(env, monkeypatch):
    monkeypatch.setattr(plugins, "entry_points", lambda group: [FakeEntryPoint(), BrokenEntryPoint()])
    c = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert c.get("/api/plugins/hello").json() == {"hello": "Mini"}
    listed = {p["name"]: p for p in c.get("/api/plugins").json()["plugins"]}
    assert listed["hello"]["loaded"] is True
    assert listed["broken"]["loaded"] is False and "missing dependency" in listed["broken"]["error"]


# --- access from anywhere (Tailscale) ---

IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en1: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.1.36 netmask 0xffffff00 broadcast 192.168.1.255
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.101.102.103 --> 100.101.102.103 netmask 0xffffffff
"""


def test_tailscale_address_is_found():
    assert interfaces.tailscale_addresses(IFCONFIG) == ["100.101.102.103"]
    assert interfaces.tailscale_addresses("lo0: x\n\tinet 127.0.0.1\n") == []


def test_tailscale_requests_need_a_key(env):
    app = daemon.create_app(engine=FakeEngine())
    c = TestClient(app, base_url="http://100.101.102.103:7420", client=("100.70.1.2", 5))
    assert c.get("/v1/models").status_code == 401
