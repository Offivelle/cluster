import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.cluster import split
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine
from tests.test_scanner import make_mlx_model


def test_modes_are_read_from_mlx_lm(tmp_path):
    (tmp_path / "qwen3_moe.py").write_text("class Model(nn.Module, PipelineMixin):\n    def shard(self): pass")
    (tmp_path / "llama.py").write_text("def shard(self, group): pass")
    (tmp_path / "bert.py").write_text("pass")
    assert split.supported_modes(tmp_path, "qwen3_moe") == ["pipeline", "tensor"]
    assert split.supported_modes(tmp_path, "llama") == ["tensor"]
    assert split.supported_modes(tmp_path, "bert") == []
    assert split.supported_modes(tmp_path, "missing") == []


def test_hostfile_and_command():
    assert json.loads(split.hostfile(["169.254.1.1", "169.254.2.2"])) == [["169.254.1.1:7431"], ["169.254.2.2:7432"]]
    cmd = split.command(Path("/py"), Path("/m"), 9000, "pipeline")
    assert cmd[:3] == ["/py", "-m", "mlx_lm.server"] and "--pipeline" in cmd
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"
    assert "--pipeline" not in split.command(Path("/py"), Path("/m"), 9000, "tensor")


PEER = "http://peer.local:7420"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    make_mlx_model(root / "models" / "org" / "big")  # model_type qwen3
    config.add_peer(PEER)
    return root


class FakeProcess:
    def __init__(self, *a, **kw):
        self.env = kw.get("env")
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0


async def to_cable(url):
    return "http://169.254.22.22:7420", url.split("//", 1)[1]


def peer_network(seen, has_model=True):
    def handler(request):
        seen.append((request.url.path, request.read()))
        if request.url.path == "/api/models":
            models = [{"name": "org/big", "usable": True, "kind": "text"}] if has_model else []
            return httpx.Response(200, json={"stores": [{"models": models}], "foreign": []})
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"name": "Studio"})
        if request.url.path in ("/api/split/rank", "/api/split/stop"):
            return httpx.Response(200, json={"ok": True})
        if request.url.host == "127.0.0.1":
            return httpx.Response(200, stream=httpx.ByteStream(b'{"from":"rank0"}'),
                                  headers={"content-type": "application/json"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def make(seen, monkeypatch, has_model=True):
    monkeypatch.setattr(daemon, "thunderbolt_addresses", lambda: ["169.254.11.11"])
    monkeypatch.setattr(daemon.split, "engine_python", lambda: Path("/py"))
    monkeypatch.setattr(daemon.split, "mlx_lm_models_dir", lambda p: Path(__file__).parent / "fixtures" / "mlx_models")
    app = daemon.create_app(engine=FakeEngine(), router=to_cable, peer_transport=peer_network(seen, has_model),
                            split_launcher=FakeProcess, split_ready=lambda port: True)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def test_split_starts_rank_one_on_the_other_mac_and_serves_from_rank_zero(env, monkeypatch):
    seen = []
    c = make(seen, monkeypatch)
    reply = c.post("/api/split", json={"name": "org/big"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["model"] == "split/org/big"
    (path, body) = [s for s in seen if s[0] == "/api/split/rank"][0]
    sent = json.loads(body)
    assert sent["rank"] == 1 and sent["name"] == "org/big" and sent["mode"] in ("pipeline", "tensor")
    assert json.loads(sent["hosts"]) == [["169.254.11.11:7431"], ["169.254.22.22:7432"]]
    assert "split/org/big" in [m["id"] for m in c.get("/v1/models").json()["data"]]
    # The page draws the split from this: mode, link, and both Macs by name.
    running = c.get("/api/split").json()["running"]
    info = next(r for r in running if r["name"] == "org/big")
    assert info["mode"] in ("pipeline", "tensor") and info["backend"] in ("ring", "jaccl")
    assert len(info["macs"]) == 2 and info["macs"][0] == "Mini"
    answer = c.post("/v1/chat/completions", json={"model": "split/org/big", "messages": []})
    assert answer.json() == {"from": "rank0"}
    # Answers from a split model count as this Mac's activity, so the page shows them.
    assert (c.get("/api/live/self").json()["requests"]["last"] or {}).get("model") == "split/org/big"
    assert c.post("/api/split/stop", json={"name": "org/big"}).status_code == 200
    assert "split/org/big" not in [m["id"] for m in c.get("/v1/models").json()["data"]]


def test_split_needs_the_model_on_another_mac(env, monkeypatch):
    reply = make([], monkeypatch, has_model=False).post("/api/split", json={"name": "org/big"})
    assert reply.status_code == 400 and "Copy" in reply.json()["error"]


def test_split_needs_a_thunderbolt_link(env, monkeypatch):
    c = make([], monkeypatch)
    monkeypatch.setattr(daemon, "thunderbolt_addresses", lambda: [])
    reply = c.post("/api/split", json={"name": "org/big"})
    assert reply.status_code == 400 and "Thunderbolt" in reply.json()["error"]


def test_a_mac_too_small_for_its_share_is_left_out_of_a_big_split():
    GB = 10**9
    # This Mac (first) always stays; with three, a tiny partner would cap every equal share.
    assert split.keep_for_split(30 * GB, [24 * GB, 24 * GB, 4 * GB]) == [0, 1]
    assert split.keep_for_split(30 * GB, [24 * GB, 24 * GB, 24 * GB]) == [0, 1, 2]
    assert split.keep_for_split(30 * GB, [24 * GB, 4 * GB]) == [0, 1]  # two is the minimum


GB = 2**30


def tb(uuid, peer, device, address):
    return {"uuid": uuid, "peer_uuid": peer, "connected": True, "device": device, "address": address}


def three_macs(seen, monkeypatch, loop=True):
    """This Mac (A) plus B and C. Cables A-B, B-C, and C-A when ``loop``."""
    ports = {"A": [tb("A-B", "B-A", "en2", "169.254.1.2")],
             "B": [tb("B-A", "A-B", "en2", "169.254.2.1"), tb("B-C", "C-B", "en3", "169.254.2.3")],
             "C": [tb("C-B", "B-C", "en2", "169.254.3.2")]}
    if loop:
        ports["A"].append(tb("A-C", "C-A", "en3", "169.254.1.3"))
        ports["C"].append(tb("C-A", "A-C", "en3", "169.254.3.1"))
    hw = {m: {"gpu_memory_bytes": 24 * GB, "thunderbolt_ports": p} for m, p in ports.items()}
    monkeypatch.setattr(daemon, "detect_hardware", lambda: hw["A"])
    monkeypatch.setattr(daemon, "thunderbolt_addresses", lambda: ["169.254.1.2"])
    monkeypatch.setattr(daemon.split, "engine_python", lambda: Path("/py"))
    monkeypatch.setattr(daemon.split, "mlx_lm_models_dir", lambda p: Path(__file__).parent / "fixtures" / "mlx_models")
    config.add_peer("http://c.local:7420")

    def handler(request):
        who = "B" if request.headers["host"].startswith("peer") else "C"
        seen.append((who, request.url.path, request.read()))
        if request.url.path == "/api/models":
            return httpx.Response(200, json={"stores": [{"models": [{"name": "org/big"}]}], "foreign": []})
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"name": who, "hardware": hw[who]})
        return httpx.Response(200, json={"ok": True})

    async def router(url):
        host = url.split("//", 1)[1]
        return ("http://169.254.2.1:7420" if host.startswith("peer") else "http://169.254.3.1:7420"), host

    app = daemon.create_app(engine=FakeEngine(), router=router, peer_transport=httpx.MockTransport(handler),
                            split_launcher=FakeProcess, split_ready=lambda port: True)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def test_three_macs_in_a_loop_each_listen_on_the_cable_from_the_mac_before(env, monkeypatch):
    seen = []
    reply = three_macs(seen, monkeypatch).post("/api/split", json={"name": "org/big"})
    assert reply.status_code == 200, reply.text
    ranks = {who: json.loads(body) for who, path, body in seen if path == "/api/split/rank"}
    assert {ranks["B"]["rank"], ranks["C"]["rank"]} == {1, 2}
    hosts = [h[0].rsplit(":", 1)[0] for h in json.loads(ranks["B"]["hosts"])]
    # Loop A -> B -> C -> A: each Mac's own end of the cable from the Mac before it.
    if ranks["B"]["rank"] == 1:
        assert hosts == ["169.254.1.3", "169.254.2.1", "169.254.3.2"]
    else:
        assert hosts == ["169.254.1.2", "169.254.3.1", "169.254.2.3"]
    assert reply.json()["macs"] == 3


def test_three_macs_in_a_line_are_asked_to_close_the_loop(env, monkeypatch):
    seen = []
    reply = three_macs(seen, monkeypatch, loop=False).post("/api/split", json={"name": "org/big"})
    assert reply.status_code == 400
    assert "loop" in reply.json()["error"]
    assert not [s for s in seen if s[1] == "/api/split/rank"]  # nothing was started


def test_rdma_only_when_live_on_the_cable_that_joins_the_two_macs():
    live = [{"rdma": {"active_devices": ["rdma_en4"]}}, {"rdma": {"active_devices": ["rdma_en5"]}}]
    assert split.transport(live) == "jaccl"
    assert split.transport(live, ["en4", "en5"]) == "jaccl"
    assert split.transport(live, ["en4", "en3"]) == "ring"  # RDMA is live on another port
    assert split.transport(live + live[:1]) == "ring"
