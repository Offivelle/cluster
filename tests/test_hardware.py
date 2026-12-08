import json
from pathlib import Path

from orchard.node import hardware

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_json(name):
    return json.loads((FIXTURES / name).read_text())


def rdma_parts(name):
    # sys-*.txt: sysctl values, then "---", rdma_ctl output, "---", ibv_devinfo output
    _, rdma_ctl, ibv = (FIXTURES / name).read_text().split("---\n")
    return rdma_ctl, ibv


# --- Thunderbolt -------------------------------------------------------------


def test_thunderbolt_ports_of_mac_mini():
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-mini.json"))
    assert [p.receptacle for p in ports] == ["1", "2", "3"]
    connected = [p for p in ports if p.connected]
    assert len(connected) == 1
    (port,) = connected
    assert port.receptacle == "3"
    assert port.speed_gbps == 40
    assert port.peer_model == "Mac14,13"
    assert port.peer_name == "Mac Studio"
    assert {p.max_gbps for p in ports if not p.connected} == {120}


def test_thunderbolt_ports_of_mac_studio():
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-studio.json"))
    assert len(ports) == 4
    (port,) = [p for p in ports if p.connected]
    assert port.receptacle == "2"
    assert port.peer_model == "Mac16,11"
    assert {p.max_gbps for p in ports if not p.connected} == {40}


def test_thunderbolt_generation():
    mini = hardware.parse_thunderbolt(fixture_json("thunderbolt-mini.json"))
    studio = hardware.parse_thunderbolt(fixture_json("thunderbolt-studio.json"))
    assert hardware.thunderbolt_generation(mini) == 5
    assert hardware.thunderbolt_generation(studio) == 4
    # A Mac whose every port is in use reports no "Up to" speed: unknown.
    assert hardware.thunderbolt_generation([p for p in mini if p.connected]) is None
    assert hardware.thunderbolt_generation([]) is None


def test_thunderbolt_tolerates_unexpected_shapes():
    assert hardware.parse_thunderbolt({}) == []
    assert hardware.parse_thunderbolt({"SPThunderboltDataType": [{"_name": "bus"}]}) == []


# --- RDMA --------------------------------------------------------------------


def test_rdma_ctl_status():
    assert hardware.parse_rdma_ctl("enabled\n") is True
    assert hardware.parse_rdma_ctl("disabled\n") is False
    assert hardware.parse_rdma_ctl("") is None


def test_ibv_devinfo_on_mac_mini():
    _, ibv = rdma_parts("sys-mini.txt")
    devices = hardware.parse_ibv_devinfo(ibv)
    assert [d.name for d in devices] == ["rdma_en2", "rdma_en3", "rdma_en4"]
    assert all(d.state == "PORT_DOWN" for d in devices)


def test_ibv_devinfo_on_mac_studio_has_no_devices():
    _, ibv = rdma_parts("sys-studio.txt")
    assert hardware.parse_ibv_devinfo(ibv) == []


def test_rdma_verdict_mac_studio_needs_the_unlock():
    rdma_ctl, ibv = rdma_parts("sys-studio.txt")
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-studio.json"))
    v = hardware.rdma_status(hardware.parse_rdma_ctl(rdma_ctl), hardware.parse_ibv_devinfo(ibv), ports)
    assert v.capable is False  # not active and not Thunderbolt 5, so not ready as it stands
    assert v.enabled is True
    assert v.active_devices == ()
    assert "unlock" in v.summary.lower()  # but the Thunderbolt 4 unlock is offered, not a flat "cannot"


def test_rdma_verdict_tb4_unlocked_and_active():
    # A Thunderbolt 4 Mac with the Orchard unlock: gen 4 ports but a live RDMA device.
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-studio.json"))
    devices = [hardware.RdmaDevice("rdma_en5", "PORT_ACTIVE")]
    v = hardware.rdma_status(True, devices, ports)
    assert v.capable is True
    assert v.active_devices == ("rdma_en5",)
    assert "active" in v.summary


def test_rdma_verdict_mac_mini_capable_but_no_active_port():
    rdma_ctl, ibv = rdma_parts("sys-mini.txt")
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-mini.json"))
    v = hardware.rdma_status(hardware.parse_rdma_ctl(rdma_ctl), hardware.parse_ibv_devinfo(ibv), ports)
    assert v.capable is True
    assert v.enabled is True
    assert v.active_devices == ()
    assert "not active" in v.summary


def test_rdma_verdict_disabled():
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-mini.json"))
    v = hardware.rdma_status(False, [], ports)
    assert v.capable is True
    assert v.enabled is False
    assert "Recovery" in v.summary


def test_rdma_verdict_active():
    ports = hardware.parse_thunderbolt(fixture_json("thunderbolt-mini.json"))
    devices = [hardware.RdmaDevice("rdma_en4", "PORT_ACTIVE")]
    v = hardware.rdma_status(True, devices, ports)
    assert v.active_devices == ("rdma_en4",)
    assert "active" in v.summary


# --- memory and chip ---------------------------------------------------------


def test_gpu_memory_uses_wired_limit_when_set():
    assert hardware.gpu_memory_bytes(64 * 2**30, wired_limit_mb=50_000) == (50_000 * 2**20, False)


def test_gpu_memory_estimates_three_quarters_by_default():
    assert hardware.gpu_memory_bytes(32 * 2**30, wired_limit_mb=0) == (24 * 2**30, True)


def test_parse_sysctl_block():
    text = (FIXTURES / "sys-mini.txt").read_text().split("---\n")[0]
    info = hardware.parse_sysctl_block(text)
    assert info == {
        "model": "Mac16,11",
        "chip": "Apple M4 Pro",
        "memory_bytes": 25769803776,
        "performance_cores": 8,
        "efficiency_cores": 4,
        "wired_limit_mb": 0,
        "macos": "27.2",
    }


def test_each_port_knows_what_is_on_the_other_end():
    # The mini's port 3 and the Studio's port 2 are the two ends of the same cable.
    mini = hardware.parse_thunderbolt(fixture_json("thunderbolt-mini.json"))
    studio = hardware.parse_thunderbolt(fixture_json("thunderbolt-studio.json"))
    (m,) = [p for p in mini if p.connected]
    (s,) = [p for p in studio if p.connected]
    assert m.peer_uuid == s.uuid and s.peer_uuid == m.uuid
    assert all(p.peer_uuid is None for p in mini if not p.connected)
