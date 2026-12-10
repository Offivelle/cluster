"""Find models on this Mac: in Offivelle Cluster store folders and in other tools' folders.

Everything here is read-only except ``init_store``. A scan never creates a
missing folder, so an unplugged external drive is reported as offline instead
of being recreated as an empty directory on the boot disk.
"""

from __future__ import annotations

import json
import os
import struct
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

MARKER = ".orchard-store.json"
SCHEMA = 1
# A safetensors header is JSON; anything larger than this is not one we want to parse.
_MAX_HEADER = 100 * 1024 * 1024


@dataclass(frozen=True)
class FoundModel:
    name: str
    path: Path
    source: str  # store | hf-cache | lmstudio | exo | ollama
    format: str  # mlx | safetensors | gguf | unknown
    usable: bool
    reason: str  # why it cannot be used; empty when usable
    size_bytes: int
    revision: str | None = None
    kind: str = "text"  # text | image | listen | speak


@dataclass(frozen=True)
class StoreScan:
    root: Path
    status: str  # online | offline | not-a-store
    store_id: str | None = None
    models: tuple[FoundModel, ...] = ()


@dataclass(frozen=True)
class ScanResult:
    stores: tuple[StoreScan, ...]
    foreign: tuple[FoundModel, ...]


@dataclass(frozen=True)
class Locations:
    stores: tuple[Path, ...] = ()
    hf_cache: Path | None = None
    lmstudio: tuple[Path, ...] = ()
    exo: Path | None = None
    ollama: Path | None = None

    @classmethod
    def default(
        cls,
        env: Mapping[str, str] | None = None,
        home: Path | None = None,
        stores: tuple[Path, ...] = (),
    ) -> "Locations":
        env = os.environ if env is None else env
        home = Path.home() if home is None else home
        if env.get("HF_HUB_CACHE"):
            hf = Path(env["HF_HUB_CACHE"])
        elif env.get("HF_HOME"):
            hf = Path(env["HF_HOME"]) / "hub"
        else:
            hf = home / ".cache" / "huggingface" / "hub"
        return cls(
            stores=stores,
            hf_cache=hf,
            lmstudio=(home / ".lmstudio" / "models", home / ".cache" / "lm-studio" / "models"),
            exo=home / ".exo" / "models",
            ollama=home / ".ollama" / "models",
        )


def _safetensors_format(path: Path) -> str | None:
    """Return the ``format`` recorded in a safetensors header, if any."""
    try:
        with path.open("rb") as f:
            raw = f.read(8)
            if len(raw) < 8:
                return None
            (length,) = struct.unpack("<Q", raw)
            if length > _MAX_HEADER:
                return None
            header = json.loads(f.read(length))
    except (OSError, ValueError):
        return None
    meta = header.get("__metadata__") if isinstance(header, dict) else None
    fmt = meta.get("format") if isinstance(meta, dict) else None
    return fmt if isinstance(fmt, str) else None


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _files(path: Path) -> list[Path]:
    """Regular files under ``path`` (symlinks followed), skipping our own metadata."""
    found = []
    for dirpath, dirnames, filenames in os.walk(path, followlinks=True):
        dirnames[:] = [d for d in dirnames if d != ".orchard"]
        found.extend(Path(dirpath) / name for name in filenames)
    return found


def _size(files: list[Path]) -> int:
    total = 0
    for f in files:
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


def classify_model_dir(path: Path) -> tuple[str, bool, str]:
    """Decide what kind of model a folder holds: (format, usable, reason)."""
    return _classify(_files(path), path)


# Model types oMLX runs as speech models rather than chat models.
LISTEN_TYPES = {"whisper", "qwen3_asr", "parakeet", "qwen2_audio"}
SPEAK_TYPES = {"kokoro", "qwen3_tts", "chatterbox", "vibevoice", "vibevoice_streaming", "kugelaudio",
               "audiodit"}


def _kind(files: list[Path], path: Path) -> str:
    if _is_image_model(files, path):
        return "image"
    cfg = _read_json(path / "config.json")
    model_type = str(cfg.get("model_type", "")).lower()
    # NVIDIA NeMo models (Parakeet) name their class in "target" instead of a model_type.
    if model_type in LISTEN_TYPES or ".asr." in str(cfg.get("target", "")):
        return "listen"
    # Kokoro's config has no model_type; its "istftnet" section identifies it.
    if model_type in SPEAK_TYPES or "istftnet" in cfg:
        return "speak"
    return "text"


def kind_of(path: Path) -> tuple[str, str]:
    """(kind, format) of the model in ``path``: kind is text, image, listen or speak."""
    files = _files(path)
    return _kind(files, path), _classify(files, path)[0]


def _is_image_model(files: list[Path], path: Path) -> bool:
    """mflux layout: weights in transformer/ and vae/ folders, no config.json at the top."""
    parts = {f.relative_to(path).parts[0] for f in files
             if f.suffix == ".safetensors" and len(f.relative_to(path).parts) > 1}
    return {"transformer", "vae"} <= parts


def _classify(files: list[Path], path: Path) -> tuple[str, bool, str]:
    weights = sorted(f for f in files if f.suffix == ".safetensors")
    if weights and _is_image_model(files, path):
        return "mlx", True, ""
    if _kind(files, path) in ("listen", "speak"):
        if weights:
            return "mlx", True, ""  # speech models run through mlx-audio, whatever their weights say
        if any(f.suffix == ".npz" for f in files):
            return "npz", False, "older .npz weights; the engine needs a .safetensors version of this model"
    if weights:
        if not (path / "config.json").exists():
            return "safetensors", False, "no config.json next to the weights"
        fmt = _safetensors_format(weights[0])
        # mlx-lm records format=mlx in the weights and a "quantization" block in the
        # config; either one identifies an MLX conversion.
        if fmt == "mlx" or "quantization" in _read_json(path / "config.json"):
            return "mlx", True, ""
        if fmt == "pt":
            return "safetensors", False, "PyTorch weights, not converted to MLX"
        return "safetensors", False, "weights are not marked as MLX"
    if any(f.suffix == ".gguf" for f in files):
        return "gguf", False, "GGUF format (llama.cpp / Ollama), not MLX"
    return "unknown", False, "no model weights found"


def _found(name: str, path: Path, source: str, revision: str | None = None) -> FoundModel:
    files = _files(path)
    fmt, usable, reason = _classify(files, path)
    kind = _kind(files, path)
    return FoundModel(name, path, source, fmt, usable, reason, _size(files), revision, kind)


def _foreign(name: str, path: Path, source: str, revision: str | None = None) -> list[FoundModel]:
    """A model found in another tool's folder; folders holding no weights are not models."""
    model = _found(name, path, source, revision)
    return [] if model.format == "unknown" else [model]


def _holds_weights(path: Path) -> bool:
    try:
        return any(p.suffix in (".safetensors", ".gguf") for p in path.iterdir())
    except OSError:
        return False


def _subdirs(path: Path) -> list[Path]:
    try:
        return sorted(p for p in path.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []


def init_store(root: Path) -> str:
    """Mark ``root`` as a store folder and return its id. Safe to repeat."""
    root = Path(root)
    if not root.parent.is_dir():
        raise FileNotFoundError(f"{root.parent} does not exist (is the drive connected?)")
    marker = root / MARKER
    existing = _read_json(marker).get("store_id")
    if isinstance(existing, str):
        store_id = existing
    else:
        store_id = str(uuid.uuid4())
        root.mkdir(exist_ok=True)
        marker.write_text(json.dumps({"store_id": store_id, "schema": SCHEMA}, indent=2) + "\n")
    (root / "models").mkdir(exist_ok=True)
    (root / ".incoming").mkdir(exist_ok=True)
    return store_id


def scan_store(root: Path) -> StoreScan:
    root = Path(root)
    if not root.is_dir():
        return StoreScan(root, "offline")
    store_id = _read_json(root / MARKER).get("store_id")
    if not isinstance(store_id, str):
        return StoreScan(root, "not-a-store")
    models = []
    for org in _subdirs(root / "models"):
        for model in _subdirs(org):
            revision = _read_json(model / ".orchard" / "manifest.json").get("revision")
            models.append(
                _found(f"{org.name}/{model.name}", model, "store",
                       revision if isinstance(revision, str) else None)
            )
    return StoreScan(root, "online", store_id, tuple(models))


def scan_hf_cache(cache: Path) -> list[FoundModel]:
    """Hugging Face cache: ``models--org--name/snapshots/<sha>/``."""
    found = []
    for repo in _subdirs(Path(cache)):
        if not repo.name.startswith("models--"):
            continue
        snapshots = _subdirs(repo / "snapshots")
        if not snapshots:
            continue
        try:
            main = (repo / "refs" / "main").read_text().strip()
        except OSError:
            main = ""
        snapshot = next((s for s in snapshots if s.name == main), None)
        if snapshot is None:
            snapshot = max(snapshots, key=lambda s: s.stat().st_mtime)
        name = repo.name[len("models--"):].replace("--", "/")
        found += _foreign(name, snapshot, "hf-cache", snapshot.name)
    return found


def scan_lmstudio(root: Path) -> list[FoundModel]:
    """LM Studio: ``<publisher>/<model>/``.

    A top-level folder that holds weights itself is a model too: EXO writes
    ``<org>--<name>/`` there when it is pointed at LM Studio's folder.
    """
    found: list[FoundModel] = []
    for publisher in _subdirs(Path(root)):
        if _holds_weights(publisher):
            found += _foreign(publisher.name.replace("--", "/", 1), publisher, "lmstudio")
            continue
        for model in _subdirs(publisher):
            found += _foreign(f"{publisher.name}/{model.name}", model, "lmstudio")
    return found


def scan_exo(root: Path) -> list[FoundModel]:
    """EXO: ``<org>--<name>/``; its ``caches`` folder only holds file lists."""
    found: list[FoundModel] = []
    for model in _subdirs(Path(root)):
        if model.name != "caches":
            found += _foreign(model.name.replace("--", "/", 1), model, "exo")
    return found


def scan_ollama(root: Path) -> list[FoundModel]:
    """Ollama keeps GGUF blobs behind manifests, so its models are listed only."""
    found = []
    manifests = Path(root) / "manifests"
    for registry in _subdirs(manifests):
        for namespace in _subdirs(registry):
            for model in _subdirs(namespace):
                for tag in sorted(p for p in model.iterdir() if p.is_file()):
                    layers = _read_json(tag).get("layers")
                    if not isinstance(layers, list):
                        continue
                    size = sum(
                        layer.get("size", 0) for layer in layers
                        if isinstance(layer, dict) and isinstance(layer.get("size", 0), int)
                    )
                    prefix = "" if namespace.name == "library" else f"{namespace.name}/"
                    found.append(FoundModel(
                        f"{prefix}{model.name}:{tag.name}", tag, "ollama", "gguf", False,
                        "Ollama model (GGUF format), not MLX", size,
                    ))
    return found


def scan_all(locations: Locations) -> ScanResult:
    foreign: list[FoundModel] = []
    if locations.hf_cache:
        foreign += scan_hf_cache(locations.hf_cache)
    for root in locations.lmstudio:
        foreign += scan_lmstudio(root)
    if locations.exo:
        foreign += scan_exo(locations.exo)
    if locations.ollama:
        foreign += scan_ollama(locations.ollama)
    return ScanResult(tuple(scan_store(root) for root in locations.stores), tuple(foreign))
