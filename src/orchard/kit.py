"""Where the fast-link unlock, menu-bar and guide sources are.

In a checkout of the project they are the project's own folders. A normal install carries a
copy inside the package (``orchard/_kit``); those files are copied to a folder Offivelle Cluster may
write to (the unlock's scripts keep their results next to themselves), refreshed on each use
so an update brings new versions, and never wiping results an earlier run left there.
"""

from __future__ import annotations

import shutil
from pathlib import Path


def _checkout() -> Path | None:
    repo = Path(__file__).resolve().parents[2]
    return repo if (repo / "rdma-unlock" / "kext").is_dir() and (repo / "spikes").is_dir() else None


def _bundled() -> Path:
    return Path(__file__).resolve().parent / "_kit"


def root() -> Path:
    found = _checkout()
    if found is not None:
        return found
    from orchard import config

    target = config.config_dir() / "kit"
    source = _bundled()
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
    return target
