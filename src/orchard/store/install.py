"""Put a downloaded or copied model into a store folder, and read one back out."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from orchard.store.scanner import MARKER

_PART = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_NAME = re.compile(rf"^{_PART}/{_PART}$")
_HIDDEN = (".orchard", ".cache")


def model_dir(root: Path, name: str) -> Path:
    if not _NAME.match(name) or ".." in name:
        raise ValueError(f"not a model name: {name!r} (expected org/name)")
    org, model = name.split("/")
    return Path(root) / "models" / org / model


def new_incoming(root: Path, job_id: str) -> Path:
    """A fresh folder for a model in progress. Never creates a missing store."""
    root = Path(root)
    if not (root / MARKER).is_file():
        raise FileNotFoundError(f"model folder {root} is not available (is the drive connected?)")
    path = root / ".incoming" / job_id
    path.mkdir(parents=True)
    return path


def finalize(root: Path, incoming: Path, name: str, manifest: dict) -> Path:
    dest = model_dir(root, name)
    if dest.exists():
        raise FileExistsError(f"{name} is already in {root}")
    shutil.rmtree(incoming / ".cache", ignore_errors=True)
    (incoming / ".orchard").mkdir(exist_ok=True)
    (incoming / ".orchard" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    dest.parent.mkdir(parents=True, exist_ok=True)
    incoming.rename(dest)
    return dest


def list_files(model_path: Path) -> list[dict]:
    files = []
    for dirpath, dirnames, filenames in os.walk(model_path, followlinks=True):
        dirnames[:] = [d for d in dirnames if d not in _HIDDEN]
        for filename in filenames:
            path = Path(dirpath) / filename
            files.append({"path": path.relative_to(model_path).as_posix(),
                          "size": path.stat().st_size})
    return sorted(files, key=lambda f: f["path"])


def resolve_file(model_path: Path, relative: str) -> Path | None:
    """The file inside the model folder, or None for anything that tries to leave it."""
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or ".." in parts or parts[0] in _HIDDEN:
        return None
    path = Path(model_path).joinpath(*parts)
    return path if path.is_file() else None


def dir_size(path: Path) -> int:
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for filename in filenames:
            try:
                total += (Path(dirpath) / filename).stat().st_size
            except OSError:
                pass
    return total
