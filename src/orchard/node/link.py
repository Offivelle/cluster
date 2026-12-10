"""How fast the cable to another Mac really is, and what would make it faster.

The route to the other Mac's address names the network interface that carries it (en4, say),
and System Settings calls that interface by a service name of its own ("Thunderbolt Bridge" on
most Macs, but not all: one Mac here calls it "EXO Thunderbolt 3"). Advice names that service.
"""

from __future__ import annotations

import re
import subprocess

JUMBO = 9000  # the MTU a direct Thunderbolt link should use: 1500 makes every packet tiny


def _out(run, *cmd: str) -> str:
    try:
        return run(list(cmd), capture_output=True, text=True, timeout=10).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def interface_for(ip: str, run=subprocess.run) -> str | None:
    found = re.search(r"interface:\s*(\S+)", _out(run, "route", "-n", "get", ip))
    return found.group(1) if found else None


def service_for(device: str, run=subprocess.run) -> str | None:
    """The name System Settings shows for a network interface."""
    lines = _out(run, "networksetup", "-listnetworkserviceorder").splitlines()
    for before, line in zip(lines, lines[1:]):
        if re.search(rf"Device:\s*{re.escape(device)}\)", line):
            name = re.match(r"\(\*?\d+\)\s*(.+)", before.strip())
            return name.group(1).strip() if name else None
    return None


def mtu_of(device: str, run=subprocess.run) -> int | None:
    found = re.search(r"\bmtu (\d+)", _out(run, "ifconfig", device))
    return int(found.group(1)) if found else None


def ping(ip: str, run=subprocess.run) -> dict | None:
    """Round trip in milliseconds: {"min", "avg"}."""
    found = re.search(r"= ([\d.]+)/([\d.]+)/", _out(run, "ping", "-c", "5", "-i", "0.2", "-q", ip))
    return {"min": float(found.group(1)), "avg": float(found.group(2))} if found else None


def advice(service: str | None, mtu: int | None) -> list[str]:
    tips = []
    if mtu is not None and mtu < JUMBO:
        where = f"“{service}”" if service else "the Thunderbolt connection"
        tips.append(f"Set the MTU of {where} to {JUMBO} on both Macs: System Settings, Network, {where}, "
                    f"Details, Hardware, MTU: Custom, {JUMBO}. It is now {mtu}, which keeps every packet small.")
    return tips


def describe(ip: str, run=subprocess.run) -> dict:
    """Everything about the path to ``ip`` that does not need the other Mac's help."""
    device = interface_for(ip, run)
    service = service_for(device, run) if device else None
    mtu = mtu_of(device, run) if device else None
    return {"address": ip, "interface": device, "service": service, "mtu": mtu,
            "ping_ms": ping(ip, run), "advice": advice(service, mtu)}
