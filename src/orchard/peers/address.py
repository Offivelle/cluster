"""Pick the address to use for another Mac.

A ``.local`` name often resolves to many addresses: a Thunderbolt link, Wi-Fi,
Ethernet, and Apple's wireless peer-to-peer links that may not reach the other
Mac at all. Trying them one after another can hang on a dead address, so they
are tried side by side and the first one that accepts a connection wins, with
a direct cable (169.254.x.x) preferred because it is by far the fastest.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from urllib.parse import urlsplit, urlunsplit

# How long to wait before giving later (slower) candidates a turn.
_HEAD_START = 0.25

# A Mac that is switched off: macOS can take 5 s to give up on its name, and remembers that only
# for a few seconds. So a name lookup gets a short limit, and once a Mac did not answer it is
# reported as off at once (apps such as Offivelle Bots wait only 1.5 s for the model list), while
# a check in the background, at most every few seconds, notices when it is back.
_LOOKUP_LIMIT = 1.0
_RECHECK_EVERY = 5.0
_down: dict[str, float] = {}  # url -> when it last did not answer (time.monotonic)
_rechecks: dict[str, asyncio.Task] = {}
_rechecked: dict[str, float] = {}  # url -> when its last background check started


def _rank(addr: str) -> int:
    ip = ipaddress.ip_address(addr)
    if ip.version == 4 and ip.is_link_local:
        return 0  # direct cable, e.g. Thunderbolt
    if ip.version == 4:
        return 1
    return 2


_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def trusted_link(addr: str) -> bool:
    """Links the cluster key may travel over: a direct cable (169.254.x.x), Tailscale, or this Mac.

    The key is sent as a plain bearer token, so Wi-Fi and Ethernet addresses are never used:
    another device on the same network could answer for a Mac's name and capture it.
    """
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or (ip.version == 4 and ip.is_link_local) or ip in _TAILSCALE


def _route_interface(addr: str) -> str | None:
    """The network device macOS would send ``addr``'s packets out of (read-only: ``route get``)."""
    import subprocess

    try:
        out = subprocess.run(["route", "-n", "get", addr], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if line.strip().startswith("interface:"):
            return line.split(":", 1)[1].strip()
    return None


_tb_cache: dict = {}


def _thunderbolt_interfaces() -> set[str]:
    """This Mac's Thunderbolt network devices, and bridges built from them (re-read every 30 s)."""
    import time

    from orchard.node import interfaces

    if _tb_cache.get("at", 0) > time.monotonic() - 30:
        return _tb_cache["names"]
    devices = set(interfaces.thunderbolt_devices(interfaces.parse_hardware_ports(
        interfaces._run("networksetup", "-listallhardwareports"))))
    names = set(devices)
    current = None
    for line in interfaces._run("ifconfig").splitlines():
        if line and not line[0].isspace():
            current = line.split(":", 1)[0]
        elif current and current.startswith("bridge") and line.strip().startswith("member:"):
            if line.split()[1] in devices:
                names.add(current)
    _tb_cache.update(at=time.monotonic(), names=names)
    return names


def over_the_cable(addr: str, *, interface_of=_route_interface, cable_interfaces=_thunderbolt_interfaces) -> bool:
    """A 169.254 address counts only if macOS sends it out of a Thunderbolt port.

    Any network can carry 169.254 addresses: on this Mac they go out of Wi-Fi unless the
    other Mac was seen on the cable. Someone on the Wi-Fi could answer for a Mac's name
    with such an address and be sent the cluster key."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if not (ip.version == 4 and ip.is_link_local):
        return True  # other kinds are judged by trusted_link alone
    return interface_of(addr) in cable_interfaces()


def order_candidates(addresses: list[str]) -> list[str]:
    """Usable addresses, best first. Link-local IPv6 is dropped: it needs an interface scope."""
    seen: list[str] = []
    for addr in addresses:
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            continue
        if ip.version == 6 and ip.is_link_local:
            continue
        text = str(ip)
        if text not in seen:
            seen.append(text)
    return sorted(seen, key=_rank)


def resolve(host: str) -> list[str]:
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return order_candidates([info[4][0] for info in infos])


async def _try(host: str, port: int, timeout: float) -> str:
    _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return host


async def first_reachable(candidates: list[str], port: int, timeout: float = 2.0) -> str | None:
    """The first candidate that accepts a TCP connection; earlier ones get a head start."""
    tasks: list[asyncio.Task] = []
    try:
        for index, host in enumerate(candidates):
            tasks.append(asyncio.create_task(_try(host, port, timeout)))
            done, _ = await asyncio.wait(tasks, timeout=_HEAD_START,
                                         return_when=asyncio.FIRST_COMPLETED)
            for task in sorted(done, key=tasks.index):
                if not task.exception():
                    return task.result()
            tasks = [t for t in tasks if not t.done()]
        while tasks:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.exception():
                    return task.result()
            tasks = list(pending)
        return None
    finally:
        for task in tasks:
            task.cancel()


async def route(url: str, timeout: float = 2.0) -> tuple[str, str] | None:
    """Rewrite ``url`` to the best reachable address of its host.

    Returns the rewritten URL and the original ``host:port`` for the Host header,
    or None when no address answers. A Mac that did not answer gets None at once from then on,
    and is checked again in the background until it answers.
    """
    if url in _down:
        now = time.monotonic()
        running = url in _rechecks and not _rechecks[url].done()
        if not running and now - _rechecked.get(url, float("-inf")) >= _RECHECK_EVERY:
            _rechecked[url] = now
            _rechecks[url] = asyncio.get_running_loop().create_task(_route_and_remember(url, timeout))
        return None
    return await _route_and_remember(url, timeout)


async def _route_and_remember(url: str, timeout: float) -> tuple[str, str] | None:
    found = await _route_now(url, timeout)
    if found is None:
        _down[url] = time.monotonic()
    else:
        _down.pop(url, None)
    return found


async def _route_now(url: str, timeout: float) -> tuple[str, str] | None:
    parts = urlsplit(url)
    if not parts.hostname:
        return None
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        found = await asyncio.wait_for(asyncio.to_thread(resolve, parts.hostname), _LOOKUP_LIMIT)
    except asyncio.TimeoutError:
        return None
    candidates = [c for c in found if trusted_link(c) and await asyncio.to_thread(over_the_cable, c)]
    chosen = await first_reachable(candidates, port, timeout)
    if chosen is None:
        return None
    netloc = f"[{chosen}]:{port}" if ":" in chosen else f"{chosen}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)), parts.netloc
