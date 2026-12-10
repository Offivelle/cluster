"""One model file from another Mac, several parts at once when it is big.

A single HTTP stream over the Thunderbolt cable tops out near 4 Gbit/s; four at once reached
6.25 on the owner's two Macs (measured 10 Dec 2026). Small files gain nothing from it.
"""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import httpx

PARTS = 4
PARALLEL_FROM = 256 << 20  # bytes: below this one stream is as quick


class NoRanges(Exception):
    """The other Mac sends whole files only (it answered a part request with the whole file)."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def _whole(client: httpx.Client, url: str, params: dict, dest: Path, advance: Callable[[int], None]) -> str:
    h = hashlib.sha256()
    with client.stream("GET", url, params=params) as reply:
        reply.raise_for_status()
        with dest.open("wb") as out:
            for chunk in reply.iter_bytes(1 << 20):
                out.write(chunk)
                h.update(chunk)
                advance(len(chunk))
    return h.hexdigest()


def _in_parts(client: httpx.Client, url: str, params: dict, dest: Path, size: int,
              advance: Callable[[int], None], parts: int) -> str:
    step = -(-size // parts)
    with dest.open("wb") as out:
        out.truncate(size)
    fd = os.open(dest, os.O_WRONLY)

    def part(start: int) -> None:
        end = min(start + step, size) - 1
        with client.stream("GET", url, params=params, headers={"Range": f"bytes={start}-{end}"}) as reply:
            if reply.status_code == 200:
                raise NoRanges()
            reply.raise_for_status()
            offset = start
            for chunk in reply.iter_bytes(1 << 20):
                os.pwrite(fd, chunk, offset)
                offset += len(chunk)
                advance(len(chunk))
        if offset != end + 1:
            raise OSError(f"{dest.name}: a part stopped early")

    try:
        with ThreadPoolExecutor(parts) as pool:
            list(pool.map(part, range(0, size, step)))
    finally:
        os.close(fd)
    return sha256_file(dest)


def fetch(client: httpx.Client, url: str, params: dict, dest: Path, size: int,
          advance: Callable[[int], None] = lambda n: None, parts: int = PARTS) -> str:
    """Download one file into ``dest``; returns its sha256. ``advance`` hears each received chunk."""
    if size >= PARALLEL_FROM and parts > 1:
        received = 0

        def counted(n: int) -> None:
            nonlocal received
            received += n
            advance(n)

        try:
            return _in_parts(client, url, params, dest, size, counted, parts)
        except NoRanges:
            advance(-received)  # start again, whole: the progress shown goes back with it
    return _whole(client, url, params, dest, advance)
