"""Which of this Mac's network addresses belong to Thunderbolt cables.

macOS names its hardware ports ("Wi-Fi", "Thunderbolt 1", ...) in
``networksetup -listallhardwareports``; the addresses come from ``ifconfig``.
Only interfaces macOS calls Thunderbolt count: other interfaces can also have
169.254.x.x addresses (an Ethernet port with no router, an attached iPad).
Read-only: nothing here changes a network setting.
"""

from __future__ import annotations

import re
import subprocess


def parse_hardware_ports(text: str) -> dict[str, str]:
    """Device name -> hardware port name, e.g. {"en2": "Thunderbolt 1"}."""
    ports: dict[str, str] = {}
    port = None
    for line in text.splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port:
            ports[line.split(":", 1)[1].strip()] = port
            port = None
    return ports


def thunderbolt_devices(ports: dict[str, str]) -> list[str]:
    return sorted(dev for dev, name in ports.items()
                  if re.fullmatch(r"Thunderbolt \d+", name))


def parse_ifconfig(text: str) -> dict[str, list[str]]:
    """Interface -> its IPv4 addresses."""
    addresses: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        if line and not line[0].isspace():
            current = line.split(":", 1)[0]
            addresses.setdefault(current, [])
        elif current and (m := re.match(r"\s+inet (\d+\.\d+\.\d+\.\d+)", line)):
            addresses[current].append(m.group(1))
    return addresses


def thunderbolt_addresses(hardware_ports_text: str, ifconfig_text: str) -> list[str]:
    devices = thunderbolt_devices(parse_hardware_ports(hardware_ports_text))
    addrs = parse_ifconfig(ifconfig_text)
    return [a for dev in devices for a in addrs.get(dev, []) if a.startswith("169.254.")]


def port_links(hardware_ports_text: str, ifconfig_text: str) -> dict[str, tuple[str, str | None]]:
    """Thunderbolt port number -> (network device, its cable address or None), e.g. {"3": ("en4", "169.254.1.2")}.

    macOS names the device of port N "Thunderbolt N", the same N ``system_profiler`` gives the port.
    """
    addrs = parse_ifconfig(ifconfig_text)
    found = {}
    for dev, name in parse_hardware_ports(hardware_ports_text).items():
        if m := re.fullmatch(r"Thunderbolt (\d+)", name):
            local = [a for a in addrs.get(dev, []) if a.startswith("169.254.")]
            found[m.group(1)] = (dev, local[0] if local else None)
    return found


def parse_services(service_order_text: str) -> dict[str, tuple[str, bool]]:
    """Network device -> (service name, switched on), from ``networksetup -listnetworkserviceorder``."""
    found: dict[str, tuple[str, bool]] = {}
    lines = service_order_text.splitlines()
    for before, line in zip(lines, lines[1:]):
        head = re.match(r"\((\*?)\d+\)\s*(.+)", before.strip())
        dev = re.search(r"Device:\s*([^)\s]+)\)", line)
        if head and dev:
            found.setdefault(dev.group(1), (head.group(2).strip(), head.group(1) != "*"))
    return found


def bridge_members(ifconfig_text: str) -> dict[str, list[str]]:
    """Bridge -> the devices in it, e.g. {"bridge0": ["en2", "en3"]}."""
    members: dict[str, list[str]] = {}
    current = None
    for line in ifconfig_text.splitlines():
        if line and not line[0].isspace():
            current = line.split(":", 1)[0]
        elif current and (m := re.match(r"\s+member: (\S+)", line)):
            members.setdefault(current, []).append(m.group(1))
    return members


def ports_without_network(hardware_ports_text: str, service_order_text: str,
                          ifconfig_text: str) -> list[tuple[str, str, str | None]]:
    """Thunderbolt ports macOS gives no network connection: (port number, device, its switched-off service or None).

    A cable in such a port carries nothing, so the Mac at the other end cannot be reached. A port
    has a connection when a switched-on service uses its device, or a bridge it belongs to.
    """
    services = parse_services(service_order_text)
    bridged = {dev for bridge, devs in bridge_members(ifconfig_text).items()
               if services.get(bridge, ("", False))[1] for dev in devs}
    missing = []
    for dev, name in parse_hardware_ports(hardware_ports_text).items():
        if not (m := re.fullmatch(r"Thunderbolt (\d+)", name)):
            continue
        own = services.get(dev)
        if dev in bridged or (own and own[1]):
            continue
        missing.append((m.group(1), dev, own[0] if own else None))
    return sorted(missing)


def current_ports_without_network() -> list[tuple[str, str, str | None]]:
    return ports_without_network(_run("networksetup", "-listallhardwareports"),
                                 _run("networksetup", "-listnetworkserviceorder"), _run("ifconfig"))


def cable_fix_script(missing: list[tuple[str, str, str | None]]) -> str:
    """A Terminal script that gives each port a network connection: turns a switched-off one on, or adds one."""
    import shlex

    lines = ["#!/bin/zsh", "clear",
             "echo 'Offivelle Cluster: give the Thunderbolt cable its network connection'", "echo",
             "echo \"Type this Mac's login password and press Return (nothing shows while you type).\"", "echo"]
    for number, dev, off in missing:
        if off:
            lines.append(f"sudo networksetup -setnetworkserviceenabled {shlex.quote(off)} on")
        else:
            name = shlex.quote(f"Thunderbolt {number}")
            lines.append(f"sudo networksetup -createnetworkservice {name} {shlex.quote(dev)} && "
                         f"sudo networksetup -setdhcp {name}")
    lines += ["echo", "echo 'Done. You can close this window: the Offivelle Cluster page updates by itself.'"]
    return "\n".join(lines) + "\n"


def _run(*args: str) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def current_thunderbolt_addresses() -> list[str]:
    return thunderbolt_addresses(_run("networksetup", "-listallhardwareports"), _run("ifconfig"))


def tailscale_addresses(ifconfig_text: str) -> list[str]:
    """This Mac's Tailscale addresses (100.64.0.0/10): a private, encrypted network of your devices."""
    import ipaddress

    network = ipaddress.ip_network("100.64.0.0/10")
    found = []
    for addrs in parse_ifconfig(ifconfig_text).values():
        found += [a for a in addrs if ipaddress.ip_address(a) in network]
    return found


def current_tailscale_addresses() -> list[str]:
    return tailscale_addresses(_run("ifconfig"))
