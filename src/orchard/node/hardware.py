"""What this Mac is: chip, memory, Thunderbolt ports and RDMA state.

The parsers are pure functions over the text and JSON that macOS tools print,
so they are tested against output captured from real Macs. ``detect()`` runs
the tools. Nothing here changes any system setting.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ThunderboltPort:
    receptacle: str
    connected: bool
    speed_gbps: int | None  # current link speed when connected
    max_gbps: int | None  # port capability, only reported while nothing is connected
    peer_name: str | None = None  # e.g. "Mac Studio"
    peer_model: str | None = None  # e.g. "Mac14,13"
    uuid: str | None = None  # this port's ID
    peer_uuid: str | None = None  # the ID of the port at the other end of the cable
    device: str | None = None  # its network device, e.g. "en4"
    address: str | None = None  # the address macOS gave that device for the cable


@dataclass(frozen=True)
class RdmaDevice:
    name: str
    state: str  # PORT_ACTIVE, PORT_DOWN, ...


@dataclass(frozen=True)
class RdmaStatus:
    capable: bool  # this Mac's hardware can do RDMA over Thunderbolt
    enabled: bool | None  # rdma_ctl setting; None if unknown
    active_devices: tuple[str, ...]
    summary: str


def _gbps(text: object) -> int | None:
    match = re.search(r"(\d+)\s*Gb/s", text) if isinstance(text, str) else None
    return int(match.group(1)) if match else None


def parse_thunderbolt(data: object) -> list[ThunderboltPort]:
    """Ports from ``system_profiler -json SPThunderboltDataType``."""
    buses = data.get("SPThunderboltDataType") if isinstance(data, dict) else None
    ports = []
    for bus in buses if isinstance(buses, list) else []:
        if not isinstance(bus, dict):
            continue
        receptacle = next(
            (v for k, v in bus.items() if k.startswith("receptacle") and isinstance(v, dict)), None
        )
        if receptacle is None:
            continue
        speed = receptacle.get("current_speed_key")
        connected = receptacle.get("receptacle_status_key") == "receptacle_connected"
        peers = [p for p in bus.get("_items", []) if isinstance(p, dict)]
        peer = peers[0] if peers else {}
        is_max = isinstance(speed, str) and speed.startswith("Up to")
        ports.append(ThunderboltPort(
            receptacle=str(receptacle.get("receptacle_id_key", "?")),
            connected=connected,
            speed_gbps=None if is_max else _gbps(speed),
            max_gbps=_gbps(speed) if is_max else None,
            peer_name=peer.get("_name"),
            peer_model=peer.get("device_name_key"),
            uuid=bus.get("domain_uuid_key"),
            peer_uuid=peer.get("domain_uuid_key") if connected else None,
        ))
    return sorted(ports, key=lambda p: p.receptacle)


def thunderbolt_generation(ports: list[ThunderboltPort]) -> int | None:
    """5 for ports rated above 40 Gb/s, 4 for 40 Gb/s; None when nothing says."""
    rated = [p.max_gbps for p in ports if p.max_gbps]
    if not rated:
        return None
    return 5 if max(rated) > 40 else 4


def parse_rdma_ctl(text: str) -> bool | None:
    word = text.strip().lower()
    if word.startswith("enabled"):
        return True
    if word.startswith("disabled"):
        return False
    return None


def parse_ibv_devinfo(text: str) -> list[RdmaDevice]:
    devices = []
    name = None
    for line in text.splitlines():
        if m := re.match(r"hca_id:\s*(\S+)", line):
            name = m.group(1)
        elif name and (m := re.match(r"\s*state:\s*(\S+)", line)):
            devices.append(RdmaDevice(name, m.group(1)))
            name = None
    return devices


def rdma_status(
    enabled: bool | None, devices: list[RdmaDevice], ports: list[ThunderboltPort]
) -> RdmaStatus:
    gen = thunderbolt_generation(ports)
    active = tuple(d.name for d in devices if d.state == "PORT_ACTIVE")
    # A live RDMA device is the real proof it works, on Thunderbolt 4 (with Offivelle Cluster's
    # unlock) as much as on Thunderbolt 5. Without one, only Thunderbolt 5 is ready as it
    # stands; Thunderbolt 4 can be unlocked.
    capable = bool(active) or gen == 5 or (gen is None and bool(devices))
    if active:
        summary = f"RDMA is active on {', '.join(active)}."
    elif gen == 4:
        summary = (
            "This Mac has Thunderbolt 4. Apple limits RDMA to Thunderbolt 5, but Offivelle Cluster can "
            "unlock it (experimental): run 'cluster rdma-unlock'. Until then, models split "
            "across Macs over the Thunderbolt cable without RDMA."
        )
    elif not capable:
        summary = (
            "This Mac cannot use RDMA. Models can still be split across Macs over the "
            "Thunderbolt cable, without RDMA."
        )
    elif enabled is False:
        summary = (
            "This Mac supports RDMA but it is switched off. Turn it on with "
            "'rdma_ctl enable' from the Recovery Terminal, then restart."
        )
    else:
        summary = (
            "RDMA is on but not active on any port. It needs a Thunderbolt cable to another "
            "Mac with RDMA active at both ends."
        )
    return RdmaStatus(capable, enabled, active, summary)


def gpu_memory_bytes(memory_bytes: int, wired_limit_mb: int) -> tuple[int, bool]:
    """Memory the GPU may use for models, and whether that figure is an estimate.

    macOS allows about three quarters of RAM by default; ``iogpu.wired_limit_mb``
    overrides it when set.
    """
    if wired_limit_mb > 0:
        return wired_limit_mb * 2**20, False
    return memory_bytes * 3 // 4, True


_SYSCTL_FIELDS = (
    ("model", str), ("chip", str), ("memory_bytes", int), ("performance_cores", int),
    ("efficiency_cores", int), ("wired_limit_mb", int), ("macos", str),
)


def parse_sysctl_block(text: str) -> dict:
    """Values printed one per line in ``_SYSCTL_FIELDS`` order."""
    values = text.splitlines()
    info = {}
    for (key, kind), raw in zip(_SYSCTL_FIELDS, values):
        raw = raw.strip()
        if kind is int:
            info[key] = int(raw) if raw.isdigit() else 0
        else:
            info[key] = raw
    return info


def _run(*args: str) -> str:
    if shutil.which(args[0]) is None:
        return ""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _sysctl(name: str) -> str:
    return _run("sysctl", "-n", name).strip()


def detect() -> dict:
    """Describe this Mac, as plain data the service can send to other Macs."""
    info = parse_sysctl_block("\n".join([
        _sysctl("hw.model"), _sysctl("machdep.cpu.brand_string"), _sysctl("hw.memsize"),
        _sysctl("hw.perflevel0.physicalcpu"), _sysctl("hw.perflevel1.physicalcpu"),
        _sysctl("iogpu.wired_limit_mb"), _run("sw_vers", "-productVersion").strip(),
    ]))
    try:
        tb_json = json.loads(_run("system_profiler", "-json", "SPThunderboltDataType") or "{}")
    except ValueError:
        tb_json = {}
    ports = parse_thunderbolt(tb_json)
    from orchard.node.interfaces import port_links

    from orchard.node.interfaces import ports_without_network

    hardware_ports, ifconfig = _run("networksetup", "-listallhardwareports"), _run("ifconfig")
    links = port_links(hardware_ports, ifconfig)
    ports = [replace(p, device=links.get(p.receptacle, (None, None))[0],
                     address=links.get(p.receptacle, (None, None))[1]) for p in ports]
    no_network = {number for number, _, _ in
                  ports_without_network(hardware_ports, _run("networksetup", "-listnetworkserviceorder"), ifconfig)}
    rdma = rdma_status(
        parse_rdma_ctl(_run("rdma_ctl", "status")), parse_ibv_devinfo(_run("ibv_devinfo")), ports
    )
    gpu_bytes, estimated = gpu_memory_bytes(info.get("memory_bytes", 0), info.get("wired_limit_mb", 0))
    return {
        **info,
        "macos_build": _run("sw_vers", "-buildVersion").strip(),
        "gpu_memory_bytes": gpu_bytes,
        "gpu_memory_estimated": estimated,
        "thunderbolt_generation": thunderbolt_generation(ports),
        "thunderbolt_ports": [p.__dict__ for p in ports],
        # Ports with a cable in but no network connection in macOS: nothing crosses them.
        "cable_without_network": sorted(p.receptacle for p in ports if p.connected and p.receptacle in no_network),
        "rdma": rdma.__dict__ | {"active_devices": list(rdma.active_devices)},
    }
