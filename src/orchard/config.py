"""Per-user settings: store folders, other Macs, this Mac's id and the cluster key."""

from __future__ import annotations

import json
import os
import secrets
import threading
import uuid
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("ORCHARD_CONFIG_DIR")
    if override:
        return Path(override)
    support = Path.home() / "Library" / "Application Support"
    old = support / "Orchard"  # Macs set up before the name was Offivelle Cluster
    new = support / "Offivelle Cluster"
    # Never moved: the engines installed inside it hold their own full paths.
    return old if old.is_dir() and not new.exists() else new


def move_old_folders() -> None:
    """Macs set up while the app was called Orchard: give their folders the new name.

    The engines inside hold their own full paths (in their scripts' first lines), so the old
    name stays behind as a link to the new folder and those paths keep working."""
    if os.environ.get("ORCHARD_CONFIG_DIR"):
        return
    library = Path.home() / "Library"
    for parent in (library / "Application Support", library / "Logs"):
        old, new = parent / "Orchard", parent / "Offivelle Cluster"
        if old.is_symlink() or not old.is_dir() or new.exists():
            continue
        old.rename(new)
        old.symlink_to(new, target_is_directory=True)


def _read_file() -> dict | None:
    """The settings as stored, or None if there are none yet."""
    try:
        return json.loads((config_dir() / "config.json").read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}


def load() -> dict:
    data = _read_file() or {}
    if not isinstance(data, dict):
        data = {}
    for key in ("stores", "peers"):
        items = data.get(key)
        data[key] = [s for s in items if isinstance(s, str)] if isinstance(items, list) else []
    return data


def save(data: dict) -> None:
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.json"
    # Written to a temporary file and moved into place, so a reader never sees half a file.
    # The file holds the cluster key, so only this user may read it.
    temp = directory / f".config.{os.getpid()}.{threading.get_ident()}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    os.replace(temp, path)


def add_store(root: Path) -> None:
    data = load()
    if str(root) not in data["stores"]:
        data["stores"].append(str(root))
        save(data)


def add_peer(url: str) -> None:
    data = load()
    url = url.rstrip("/")
    if url not in data["peers"]:
        data["peers"].append(url)
        save(data)


def _value(key: str, make) -> str:
    data = load()
    value = data.get(key)
    if not isinstance(value, str) or not value:
        value = make()
        data[key] = value
        save(data)
    return value


def node_id() -> str:
    """This Mac's id in the cluster, created once."""
    return _value("node_id", lambda: str(uuid.uuid4()))


def cluster_token() -> str:
    """The shared key Macs in one cluster use to talk to each other."""
    return _value("cluster_token", lambda: secrets.token_urlsafe(32))


def set_cluster_token(token: str) -> None:
    data = load()
    data["cluster_token"] = token
    save(data)


def uv_binary() -> str:
    """uv, which installs the engines and tools: on PATH, or where its installer and Homebrew put it.

    The background service starts with macOS's short PATH, which lacks ~/.local/bin."""
    import shutil

    found = shutil.which("uv")
    if found:
        return found
    for candidate in (Path.home() / ".local" / "bin" / "uv", Path("/opt/homebrew/bin/uv"), Path("/usr/local/bin/uv")):
        if candidate.exists():
            return str(candidate)
    return "uv"
