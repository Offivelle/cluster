"""Measuring the cable to another Mac, and advice that names the right network service."""
import httpx
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.node import link
from tests.test_gateway import FakeEngine, env, to_cable  # noqa: F401  (env is a fixture)

PEER = "http://peer.local:7420"

ROUTE = "   route to: 169.254.1.2\ndestination: 169.254.1.2\n  interface: en4\n      flags: <UP,HOST>\n"
SERVICES = """An asterisk (*) denotes that a network service is disabled.
(1) Ethernet
(Hardware Port: Ethernet, Device: en0)
(5) EXO Thunderbolt 3
(Hardware Port: Thunderbolt 3, Device: en4)
(6) Thunderbolt Bridge
(Hardware Port: Thunderbolt Bridge, Device: bridge0)
"""
IFCONFIG = "en4: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n\tether 36:0e:...\n"
PING = "--- 169.254.1.2 ping statistics ---\n5 packets transmitted, 5 packets received, 0.0% packet loss\n" \
       "round-trip min/avg/max/stddev = 0.175/0.550/0.820/0.200 ms\n"


def fake_run(cmd, **kw):
    out = {"route": ROUTE, "networksetup": SERVICES, "ifconfig": IFCONFIG, "ping": PING}[cmd[0]]
    return type("R", (), {"stdout": out})()


def with_mtu(mtu, big_packets_cross=True):
    """This Mac's cable at ``mtu``; a ping that may not fragment crosses whole or not at all."""
    def run(cmd, **kw):
        if cmd[0] == "ifconfig":
            return type("R", (), {"stdout": IFCONFIG.replace("mtu 1500", f"mtu {mtu}")})()
        if cmd[0] == "ping" and "-D" in cmd:
            got = 1 if big_packets_cross else 0
            return type("R", (), {"stdout": f"1 packets transmitted, {got} packets received\n"})()
        return fake_run(cmd)
    return run


def test_the_path_names_the_service_that_carries_the_route_not_a_fixed_name():
    found = link.describe("169.254.1.2", fake_run)
    assert found["interface"] == "en4" and found["service"] == "EXO Thunderbolt 3" and found["mtu"] == 1500
    assert found["ping_ms"] == {"min": 0.175, "avg": 0.55}


def test_no_advice_to_raise_the_mtu():
    # Measured on two Macs: MTU 9000 was no faster than 1500 (13 against 12-13 Gbit/s in one stream).
    assert link.describe("169.254.1.2", fake_run)["advice"] == []
    assert link.describe("169.254.1.2", with_mtu(9000))["advice"] == []


def test_a_big_mtu_the_cable_does_not_carry_whole_is_named_with_the_fix():
    # Seen here: both Macs said 9000, but nothing over 8212 bytes crossed, which can stall copies.
    [tip] = link.describe("169.254.1.2", with_mtu(9000, big_packets_cross=False))["advice"]
    assert "“EXO Thunderbolt 3”" in tip and "1500" in tip and "Thunderbolt Bridge" not in tip


def test_measure_times_one_stream_and_four_from_the_other_mac(env, monkeypatch):
    config.add_peer(PEER)
    asked = []

    def handler(request):
        if request.url.path == "/api/link/zeros":
            asked.append(int(request.url.params["mb"]))
            return httpx.Response(200, stream=httpx.ByteStream(bytes(1000)))
        return httpx.Response(404)

    app = daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_cable,
                            engine=FakeEngine(), link_run=fake_run)
    client = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    result = client.post("/api/link/measure", json={"node": PEER}).json()
    assert result["service"] == "EXO Thunderbolt 3" and result["address"] == "169.254.1.2"
    assert result["one_stream_gbps"] > 0 and result["four_streams_gbps"] > 0
    assert sorted(asked) == [256, 256, 256, 256, 1024]


def test_the_other_mac_serves_zeros_with_its_key_only(env):
    app = daemon.create_app(engine=FakeEngine())
    own = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert len(own.get("/api/link/zeros", params={"mb": 2}).content) == 2 << 20
    stranger = TestClient(app, base_url="http://169.254.1.2:7420", client=("169.254.1.9", 5))
    assert stranger.get("/api/link/zeros").status_code == 401
