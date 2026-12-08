import json
import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.node import metrics
from orchard.store import scanner
from tests.test_gateway import FakeEngine

LINE = json.dumps({"all_power": 0.2, "cpu_usage_pct": 0.1, "ecpu_usage": [1650, 0.1], "gpu_power": 3.5,
                   "gpu_usage": [338, 0.42], "memory": {"ram_total": 25769803776, "ram_usage": 18482069504,
                   "swap_total": 6442450944, "swap_usage": 4658102272}, "pcpu_usage": [1618, 0.02],
                   "sys_power": 19.9, "temp": {"cpu_temp_avg": 48.98, "gpu_temp_avg": 51.2}})


def test_parse_macmon_line():
    s = metrics.parse_macmon(LINE)
    assert s["gpu_percent"] == 42 and s["cpu_percent"] == 10
    assert s["ram_used"] == 18482069504 and s["ram_total"] == 25769803776
    assert s["gpu_temp"] == 51.2 and s["cpu_temp"] == 49.0  # rounded
    assert s["power_watts"] == 19.9 and s["gpu_watts"] == 3.5
    assert metrics.parse_macmon("not json") is None
    assert metrics.parse_macmon(json.dumps({"memory": {}})) is not None  # partial data is fine


def test_sampler_keeps_a_short_history():
    sampler = metrics.Sampler(binary=None)
    for i in range(130):
        sampler.add({"gpu_percent": i, "ram_used": 1, "ram_total": 2, "power_watts": 1.0})
    snap = sampler.snapshot()
    assert snap["now"]["gpu_percent"] == 129
    assert len(snap["history"]["gpu_percent"]) == metrics.HISTORY == 120
    assert snap["history"]["gpu_percent"][-1] == 129


def test_basic_fallback_has_memory():
    snap = metrics.basic_sample()
    assert snap["ram_total"] > 0 and "gpu_percent" not in snap


def test_find_macmon_prefers_path_then_exo(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics.shutil, "which", lambda name: None)
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "cfg"))
    exo = tmp_path / "macmon"
    exo.write_text("")
    exo.chmod(0o755)
    assert metrics.find_macmon(extra=[str(exo)]) == str(exo)
    assert metrics.find_macmon(extra=[str(tmp_path / "none")]) is None


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {"chip": "Apple M4 Pro"})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return tmp_path


class FakeSampler:
    def snapshot(self):
        return {"now": {"gpu_percent": 42, "ram_used": 5, "ram_total": 10}, "history": {"gpu_percent": [1, 42]},
                "source": "macmon"}

    def stop(self):
        pass


async def to_cable(url):
    return "http://169.254.1.2:7420", url.split("//", 1)[1]


def test_live_reports_this_mac_and_peers(env):
    config.add_peer("http://studio.local:7420")

    def handler(request):
        assert request.url.path == "/api/live/self"
        return httpx.Response(200, json={"name": "Studio", "metrics": {"now": {"gpu_percent": 7}}})

    app = daemon.create_app(engine=FakeEngine(), sampler=FakeSampler(), router=to_cable,
                            peer_transport=httpx.MockTransport(handler))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    nodes = c.get("/api/live").json()["nodes"]
    assert nodes[0]["self"] is True and nodes[0]["metrics"]["now"]["gpu_percent"] == 42
    assert nodes[0]["name"] == "Mini" and "requests" in nodes[0] and "loaded" in nodes[0]
    assert nodes[1]["name"] == "Studio" and nodes[1]["metrics"]["now"]["gpu_percent"] == 7


def test_live_counts_generation_speed(env):
    from tests.test_scanner import make_mlx_model
    make_mlx_model(env / "Models" / "models" / "org" / "local")
    chunks = b"".join(b'data: {"choices":[{"delta":{"content":"abcd"}}]}\n\n' for _ in range(20))

    def handler(request):
        return httpx.Response(200, stream=httpx.ByteStream(chunks), headers={"content-type": "text/event-stream"})

    app = daemon.create_app(engine=FakeEngine(), sampler=FakeSampler(), peer_transport=httpx.MockTransport(handler))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    c.post("/v1/chat/completions", json={"model": "org/local", "stream": True})
    me = c.get("/api/live/self").json()
    assert me["requests"]["tokens_last_minute"] == 20
    assert me["requests"]["in_progress"] == 0
    assert me["requests"]["last"]["model"] == "org/local"
    assert me["requests"]["last"]["first_token_seconds"] is not None


def test_impossible_temperatures_are_ignored():
    line = json.dumps({"temp": {"cpu_temp_avg": 30.3, "gpu_temp_avg": 5.9}, "memory": {}})
    s = metrics.parse_macmon(line)
    assert "gpu_temp" not in s and s["cpu_temp"] == 30.3 and s["temp"] == 30.3


def test_chip_temperature_is_the_hottest_real_sensor():
    busy = metrics.parse_macmon(json.dumps({"temp": {"cpu_temp_avg": 33.0, "gpu_temp_avg": 41.5}, "memory": {}}))
    assert busy["temp"] == 41.5
    cool_gpu = metrics.parse_macmon(json.dumps({"temp": {"cpu_temp_avg": 36.0, "gpu_temp_avg": 30.2}, "memory": {}}))
    assert cool_gpu["temp"] == 36.0


def _archive(tmp_path, body=b"#!/bin/sh\necho macmon 0.11.0\n"):
    import io, tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in (("LICENSE", b"MIT"), ("macmon", body), ("../escape", b"x")):
            info = tarfile.TarInfo(name); info.size = len(data); info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_install_macmon_checks_the_checksum(tmp_path):
    import hashlib
    data = _archive(tmp_path)
    good = hashlib.sha256(data).hexdigest()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=data))
    target = metrics.install_macmon(tmp_path / "engines", sha256=good, transport=transport)
    assert target == tmp_path / "engines" / "macmon" / "macmon"
    assert target.read_bytes().startswith(b"#!/bin/sh") and os.access(target, os.X_OK)
    assert not (tmp_path / "engines" / "escape").exists()

    import pytest
    with pytest.raises(ValueError):
        metrics.install_macmon(tmp_path / "other", sha256="0" * 64, transport=transport)
    assert not (tmp_path / "other" / "macmon" / "macmon").exists()


def test_orchard_copy_of_macmon_comes_before_exo(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics.shutil, "which", lambda name: None)
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "cfg"))
    own = tmp_path / "cfg" / "engines" / "macmon" / "macmon"
    own.parent.mkdir(parents=True)
    own.write_text("#!/bin/sh\n"); own.chmod(0o755)
    exo = tmp_path / "exo-macmon"
    exo.write_text("#!/bin/sh\n"); exo.chmod(0o755)
    assert metrics.find_macmon(extra=[str(exo)]) == str(own)


def _sse(obj) -> bytes:
    return b"data: " + json.dumps(obj).encode() + b"\n\n"


def test_activity_counts_tokens_not_pieces():
    from orchard.serve.activity import Activity
    a = Activity()
    key = a.start("org/m")
    piece = _sse({"choices": [{"delta": {"reasoning_content": "x" * 40}}]})
    a.chunk(key, piece[:17])          # a line split across two reads still counts once
    a.chunk(key, piece[17:] + piece)
    a.chunk(key, _sse({"choices": [{"delta": {"content": "y" * 40}}]}))
    assert a.snapshot()["generating"][0]["tokens"] == 30   # about four characters a token
    a.chunk(key, _sse({"choices": [], "usage": {"completion_tokens": 37, "generation_tokens_per_second": 111.8}}) + b"data: [DONE]\n\n")
    a.finish(key)
    snap = a.snapshot()
    assert snap["last"]["tokens"] == 37 and snap["last"]["tokens_per_second"] == 112
    assert snap["tokens_last_minute"] == 37
