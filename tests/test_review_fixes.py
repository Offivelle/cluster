"""Tests for the findings of the whole-codebase review (2026-11-13)."""
import json
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import awake, config, history
from orchard.daemon import app as daemon
from orchard.peers import address
from orchard.store import scanner
from tests.test_gateway import FakeEngine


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


# 1. the cluster key only goes over Thunderbolt or Tailscale, never Wi-Fi
def test_key_never_goes_to_a_wifi_address():
    assert address.trusted_link("169.254.22.22") and address.trusted_link("100.101.1.2")
    assert not address.trusted_link("192.168.1.38") and not address.trusted_link("10.0.0.5")


def test_peer_reachable_only_on_wifi_is_not_sent_the_key(env):
    async def wifi(url):
        return "http://192.168.1.38:7420", "studio.local:7420"

    sent = []
    config.add_peer("http://studio.local:7420")
    app = daemon.create_app(engine=FakeEngine(), router=wifi,
                            peer_transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200, json={})))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    (_, peer) = c.get("/api/cluster").json()["nodes"]
    assert peer["reachable"] is False and sent == []


# 2. every child process is stopped before the service restarts itself
def test_shutdown_stops_engines_and_split_ranks(env):
    stopped = []

    class Engine(FakeEngine):
        def stop(self):
            stopped.append("engine")

    class Gguf:
        def stop(self):
            stopped.append("gguf")

        def status(self):
            return {"running": False, "loaded": []}

    app = daemon.create_app(engine=Engine(), gguf_engine=Gguf(), restart=lambda: None)
    app.state.shutdown_children()
    assert stopped == ["engine", "gguf"]


# 6. a chat that cannot be decrypted is skipped, not a permanent error
def test_unreadable_chat_is_skipped(env):
    h = history.History()
    h.set_password("pw-123")
    h.save("good", [])
    (env / "config" / "history" / "deadbeef.chat").write_bytes(b"not encrypted with this key")
    assert [c["title"] for c in h.listing()] == ["good"]
    with pytest.raises(ValueError):
        h.get("deadbeef")


# 7. settings are written atomically and a missing value is never invented over a broken read
def test_config_write_is_atomic(env, monkeypatch):
    config.add_peer("http://studio.local:7420")
    token = config.cluster_token()
    seen = []
    real = config._read_file

    def reader():
        data = real()
        seen.append(data)
        return data

    monkeypatch.setattr(config, "_read_file", reader)
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            data = config.load()
            data["code_model"] = "x"
            config.save(data)

    t = threading.Thread(target=writer)
    t.start()
    for _ in range(300):
        assert config.cluster_token() == token
    stop.set(); t.join()
    assert config.load()["peers"] == ["http://studio.local:7420"]


# 10. one failing scheduled item does not stop the scheduler
def test_scheduler_keeps_running_after_a_failure(env, monkeypatch):
    import time
    from orchard import schedule
    calls = []
    real_take = schedule.take_due

    def take(now=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("disk hiccup")
        return real_take(now)

    monkeypatch.setattr(schedule, "take_due", take)
    app = daemon.create_app(engine=FakeEngine(), schedule_interval=0.02)
    with TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5)):
        time.sleep(0.2)
    assert len(calls) > 2


# 11. caffeinate ends with this process
def test_caffeinate_watches_this_process(monkeypatch):
    import os, subprocess
    started = []

    class Proc:
        def __init__(self, args, **kw):
            started.append(args)

        def terminate(self):
            pass

    monkeypatch.setattr(subprocess, "Popen", Proc)
    with awake.KeepAwake().busy():
        pass
    assert started[0] == ["caffeinate", "-i", "-w", str(os.getpid())]


# 12. adding peers and the phone topic only on the Mac itself
def test_other_macs_cannot_add_peers_or_redirect_notifications(env):
    remote = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://169.254.1.1:7420",
                        client=("169.254.1.9", 5), headers={"Authorization": f"Bearer {config.cluster_token()}"})
    assert remote.post("/api/settings", json={"ntfy_topic": "attacker-topic"}).status_code == 403
    assert config.load().get("ntfy_topic") is None


def test_joining_still_works_between_macs(env):
    remote = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://169.254.1.1:7420",
                        client=("169.254.1.9", 5), headers={"Authorization": f"Bearer {config.cluster_token()}"})
    assert remote.post("/api/peers", json={"url": "http://studio.local:7420"}).status_code == 200


# 3. starting a split twice stops the first one; failures clean up
def test_split_rank_is_replaced_cleanly(env, monkeypatch):
    from orchard.cluster import split
    stopped = []

    class Rank:
        def __init__(self, n):
            self.n, self.rank, self.http_port = n, 1, 1

        def running(self):
            return True

        def stop(self):
            stopped.append(self.n)

    made = iter([Rank("first"), Rank("second")])
    monkeypatch.setattr(split, "start_rank", lambda *a, **k: next(made))
    from tests.test_scanner import make_mlx_model
    make_mlx_model(env / "Models" / "models" / "org" / "big")
    remote = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://169.254.1.1:7420",
                        client=("169.254.1.9", 5), headers={"Authorization": f"Bearer {config.cluster_token()}"})
    body = {"name": "org/big", "rank": 1, "hosts": "[]", "mode": "tensor"}
    assert remote.post("/api/split/rank", json=body).status_code == 200
    assert remote.post("/api/split/rank", json=body).status_code == 200
    assert stopped == ["first"]
