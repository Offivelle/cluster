"""Which Thunderbolt cable joins which Macs, worked out from each Mac's own port IDs.

Every Thunderbolt port has an ID, and macOS also reports the ID of the port at the
other end of its cable. Matching those across Macs gives the cables. A model split
over MLX's "ring" needs the Macs in a loop: each Mac listens on its own end of the
cable from the Mac before it, and connects to the Mac after it. This is the same
reasoning as MLX's own ``mlx.distributed_config``, without changing any network
setting: the addresses are the ones macOS gave each cable by itself.

Pure functions over the hardware dicts the Macs already share (``/api/node``).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cable:
    a: int
    b: int
    a_device: str | None
    b_device: str | None
    a_address: str | None
    b_address: str | None

    def end(self, mac: int) -> tuple[str | None, str | None]:
        """(device, address) of ``mac``'s end of this cable."""
        return (self.a_device, self.a_address) if mac == self.a else (self.b_device, self.b_address)


@dataclass(frozen=True)
class Ring:
    order: list[int]  # Macs in loop order; order[0] is the first Mac given (this one)
    addresses: list[str]  # per rank: its end of the cable from the rank before it
    devices: list[str | None]  # per rank: the network device of that same cable end


def cables(macs: list[dict]) -> list[Cable]:
    owner: dict[str, tuple[int, dict]] = {}
    for i, hw in enumerate(macs):
        for p in (hw or {}).get("thunderbolt_ports") or []:
            if p.get("uuid"):
                owner[p["uuid"]] = (i, p)
    found, seen = [], set()
    for i, hw in enumerate(macs):
        for p in (hw or {}).get("thunderbolt_ports") or []:
            other = owner.get(p.get("peer_uuid") or "")
            if not p.get("uuid") or other is None or other[0] == i:
                continue
            key = frozenset((p["uuid"], other[1]["uuid"]))
            if key in seen:
                continue
            seen.add(key)
            found.append(Cable(i, other[0], p.get("device"), other[1].get("device"),
                               p.get("address"), other[1].get("address")))
    return found


def _usable(found: list[Cable]) -> dict[tuple[int, int], Cable]:
    """(i, j) -> the first cable joining Macs i and j that has an address at both ends."""
    links: dict[tuple[int, int], Cable] = {}
    for c in found:
        if c.a_address and c.b_address:
            links.setdefault((c.a, c.b), c)
            links.setdefault((c.b, c.a), c)
    return links


def _loop(n: int, links: dict) -> list[int] | None:
    if n == 2:
        return [0, 1] if (0, 1) in links else None

    def walk(path: list[int]) -> list[int] | None:
        if len(path) == n:
            return path if (path[-1], 0) in links else None
        for j in range(n):
            if j not in path and (path[-1], j) in links:
                found = walk(path + [j])
                if found:
                    return found
        return None

    return walk([0])


def ring(macs: list[dict]) -> Ring | None:
    """The loop for MLX's ring, or None when the Macs are not cabled in one (or can't say)."""
    if len(macs) < 2:
        return None
    links = _usable(cables(macs))
    order = _loop(len(macs), links)
    if order is None:
        return None
    ends = [links[(order[k], order[k - 1])].end(order[k]) for k in range(len(order))]
    return Ring(order, [address for _, address in ends], [device for device, _ in ends])
