import json
import struct
from pathlib import Path

import pytest

from orchard.store import scanner
from orchard.store.scanner import Locations


def write_safetensors(path: Path, fmt: str | None = "mlx", payload: int = 0) -> None:
    header: dict = {}
    if fmt is not None:
        header["__metadata__"] = {"format": fmt}
    raw = json.dumps(header).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0" * payload)


def make_mlx_model(path: Path, payload: int = 100) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.json").write_text(json.dumps({"model_type": "qwen3"}))
    write_safetensors(path / "model.safetensors", "mlx", payload)


# --- classify_model_dir ---------------------------------------------------


def test_classify_mlx_by_safetensors_metadata(tmp_path):
    make_mlx_model(tmp_path / "m")
    assert scanner.classify_model_dir(tmp_path / "m") == ("mlx", True, "")


def test_classify_mlx_by_quantization_key_when_metadata_missing(tmp_path):
    m = tmp_path / "m"
    m.mkdir()
    (m / "config.json").write_text(json.dumps({"quantization": {"bits": 4}}))
    write_safetensors(m / "model.safetensors", None)
    assert scanner.classify_model_dir(m) == ("mlx", True, "")


def test_classify_pytorch_safetensors_is_not_usable(tmp_path):
    m = tmp_path / "m"
    m.mkdir()
    (m / "config.json").write_text("{}")
    write_safetensors(m / "model.safetensors", "pt")
    fmt, usable, reason = scanner.classify_model_dir(m)
    assert (fmt, usable) == ("safetensors", False)
    assert "MLX" in reason


def test_classify_gguf_is_listed_only(tmp_path):
    m = tmp_path / "m"
    m.mkdir()
    (m / "model-q4.gguf").write_bytes(b"GGUF")
    fmt, usable, reason = scanner.classify_model_dir(m)
    assert (fmt, usable) == ("gguf", False)
    assert "GGUF" in reason


def test_classify_dir_without_weights(tmp_path):
    m = tmp_path / "m"
    m.mkdir()
    (m / "config.json").write_text("{}")
    fmt, usable, reason = scanner.classify_model_dir(m)
    assert (fmt, usable) == ("unknown", False)
    assert reason


def test_classify_survives_corrupt_safetensors_header(tmp_path):
    m = tmp_path / "m"
    m.mkdir()
    (m / "config.json").write_text("{}")
    (m / "model.safetensors").write_bytes(b"\xff" * 4)
    fmt, usable, _ = scanner.classify_model_dir(m)
    assert (fmt, usable) == ("safetensors", False)


# --- stores ---------------------------------------------------------------


def test_init_store_writes_marker_and_layout(tmp_path):
    root = tmp_path / "Models"
    store_id = scanner.init_store(root)
    marker = json.loads((root / ".orchard-store.json").read_text())
    assert marker["store_id"] == store_id
    assert (root / "models").is_dir()
    assert (root / ".incoming").is_dir()


def test_init_store_is_idempotent(tmp_path):
    root = tmp_path / "Models"
    assert scanner.init_store(root) == scanner.init_store(root)


def test_init_store_refuses_when_parent_is_missing(tmp_path):
    # An unplugged drive: /Volumes/Gone does not exist, so we must not create it.
    with pytest.raises(FileNotFoundError):
        scanner.init_store(tmp_path / "Gone" / "Models")
    assert not (tmp_path / "Gone").exists()


def test_scan_store_lists_models(tmp_path):
    root = tmp_path / "Models"
    store_id = scanner.init_store(root)
    make_mlx_model(root / "models" / "mlx-community" / "Tiny-4bit", payload=1000)
    result = scanner.scan_store(root)
    assert result.status == "online"
    assert result.store_id == store_id
    (m,) = result.models
    assert m.name == "mlx-community/Tiny-4bit"
    assert m.source == "store"
    assert m.usable
    assert m.size_bytes > 1000


def test_scan_store_reads_revision_from_manifest(tmp_path):
    root = tmp_path / "Models"
    scanner.init_store(root)
    model = root / "models" / "org" / "name"
    make_mlx_model(model)
    (model / ".orchard").mkdir()
    (model / ".orchard" / "manifest.json").write_text(json.dumps({"revision": "abc123"}))
    (m,) = scanner.scan_store(root).models
    assert m.revision == "abc123"


def test_scan_store_offline_when_root_missing_and_does_not_create_it(tmp_path):
    root = tmp_path / "Unplugged" / "Models"
    result = scanner.scan_store(root)
    assert result.status == "offline"
    assert result.models == ()
    assert not root.exists()


def test_scan_store_reports_folder_without_marker(tmp_path):
    root = tmp_path / "Models"
    root.mkdir()
    assert scanner.scan_store(root).status == "not-a-store"


# --- other tools' folders -------------------------------------------------


def make_hf_snapshot(cache: Path, repo: str, sha: str, payload: int = 500) -> Path:
    repo_dir = cache / ("models--" + repo.replace("/", "--"))
    blobs = repo_dir / "blobs"
    snap = repo_dir / "snapshots" / sha
    blobs.mkdir(parents=True)
    snap.mkdir(parents=True)
    (blobs / "cfg").write_text(json.dumps({"quantization": {"bits": 4}}))
    write_safetensors(blobs / "weights", "mlx", payload)
    (snap / "config.json").symlink_to(blobs / "cfg")
    (snap / "model.safetensors").symlink_to(blobs / "weights")
    return repo_dir


def test_scan_hf_cache_follows_snapshot_symlinks(tmp_path):
    repo_dir = make_hf_snapshot(tmp_path, "mlx-community/Tiny-4bit", "f" * 40)
    (repo_dir / "refs").mkdir()
    (repo_dir / "refs" / "main").write_text("f" * 40)
    (m,) = scanner.scan_hf_cache(tmp_path)
    assert m.name == "mlx-community/Tiny-4bit"
    assert m.source == "hf-cache"
    assert m.revision == "f" * 40
    assert m.usable
    assert m.size_bytes > 500


def test_scan_hf_cache_prefers_refs_main_over_other_snapshots(tmp_path):
    repo_dir = make_hf_snapshot(tmp_path, "org/name", "a" * 40)
    (repo_dir / "snapshots" / ("b" * 40)).mkdir()
    (repo_dir / "refs").mkdir()
    (repo_dir / "refs" / "main").write_text("a" * 40 + "\n")
    (m,) = scanner.scan_hf_cache(tmp_path)
    assert m.revision == "a" * 40


def test_scan_hf_cache_ignores_datasets_and_missing_dir(tmp_path):
    (tmp_path / "datasets--org--data" / "snapshots" / "x").mkdir(parents=True)
    assert scanner.scan_hf_cache(tmp_path) == []
    assert scanner.scan_hf_cache(tmp_path / "nope") == []


def test_scan_lmstudio_lists_gguf_as_not_usable(tmp_path):
    m = tmp_path / "lmstudio-community" / "Qwen-GGUF"
    m.mkdir(parents=True)
    (m / "qwen-q4.gguf").write_bytes(b"GGUF" + b"\0" * 100)
    make_mlx_model(tmp_path / "mlx-community" / "Qwen-4bit")
    found = {f.name: f for f in scanner.scan_lmstudio(tmp_path)}
    assert found["lmstudio-community/Qwen-GGUF"].usable is False
    assert found["mlx-community/Qwen-4bit"].usable is True
    assert all(f.source == "lmstudio" for f in found.values())


def test_scan_lmstudio_ignores_folders_without_weights(tmp_path):
    # Seen on a real Mac: EXO pointed at LM Studio's folder leaves a "caches"
    # directory of file lists there, which are not models.
    junk = tmp_path / "caches" / "mlx-community--GLM-5"
    junk.mkdir(parents=True)
    (junk / "mlx-community--GLM-5--main--file_list.json").write_text("[]")
    make_mlx_model(tmp_path / "mlx-community" / "Real-4bit")
    assert [f.name for f in scanner.scan_lmstudio(tmp_path)] == ["mlx-community/Real-4bit"]


def test_scan_lmstudio_finds_model_stored_directly_at_top_level(tmp_path):
    # EXO writes "<org>--<name>/" one level deep, whichever folder it is pointed at.
    make_mlx_model(tmp_path / "mlx-community--Qwen3.6-27B-4bit")
    (m,) = scanner.scan_lmstudio(tmp_path)
    assert m.name == "mlx-community/Qwen3.6-27B-4bit"
    assert m.usable


def test_scan_exo_ignores_folders_without_weights(tmp_path):
    empty = tmp_path / "mlx-community--whisper-large-v3-turbo"
    empty.mkdir()
    (empty / "config.json").write_text("{}")
    assert scanner.scan_exo(tmp_path) == []


def test_scan_hf_cache_ignores_snapshot_without_weights(tmp_path):
    snap = tmp_path / "models--org--tokenizer-only" / "snapshots" / ("e" * 40)
    snap.mkdir(parents=True)
    (snap / "tokenizer.json").write_text("{}")
    assert scanner.scan_hf_cache(tmp_path) == []


def test_scan_exo_reads_double_dash_names_and_skips_caches(tmp_path):
    make_mlx_model(tmp_path / "mlx-community--Qwen3.6-27B-4bit")
    (tmp_path / "caches" / "mlx-community--Other").mkdir(parents=True)
    (m,) = scanner.scan_exo(tmp_path)
    assert m.name == "mlx-community/Qwen3.6-27B-4bit"
    assert m.source == "exo"
    assert m.usable


def test_scan_ollama_lists_models_from_manifests(tmp_path):
    tag = tmp_path / "manifests" / "registry.ollama.ai" / "vaultbox" / "qwen3.5" / "4b"
    tag.parent.mkdir(parents=True)
    tag.write_text(json.dumps({"layers": [{"size": 3000}, {"size": 400}]}))
    lib = tmp_path / "manifests" / "registry.ollama.ai" / "library" / "llama3" / "latest"
    lib.parent.mkdir(parents=True)
    lib.write_text(json.dumps({"layers": [{"size": 10}]}))
    found = {f.name: f for f in scanner.scan_ollama(tmp_path)}
    assert found["vaultbox/qwen3.5:4b"].size_bytes == 3400
    assert "llama3:latest" in found
    assert all(not f.usable and f.source == "ollama" for f in found.values())


def test_scan_ollama_skips_unreadable_manifest(tmp_path):
    tag = tmp_path / "manifests" / "r" / "ns" / "model" / "tag"
    tag.parent.mkdir(parents=True)
    tag.write_text("not json")
    assert scanner.scan_ollama(tmp_path) == []


# --- everything together --------------------------------------------------


def test_locations_default_honours_hf_environment(tmp_path):
    home = tmp_path / "home"
    loc = Locations.default(env={"HF_HUB_CACHE": "/x/hub"}, home=home)
    assert loc.hf_cache == Path("/x/hub")
    loc = Locations.default(env={"HF_HOME": "/y"}, home=home)
    assert loc.hf_cache == Path("/y/hub")
    loc = Locations.default(env={}, home=home)
    assert loc.hf_cache == home / ".cache" / "huggingface" / "hub"
    assert loc.exo == home / ".exo" / "models"
    assert loc.ollama == home / ".ollama" / "models"


def test_scan_all_combines_stores_and_foreign_models(tmp_path):
    root = tmp_path / "Models"
    scanner.init_store(root)
    make_mlx_model(root / "models" / "org" / "in-store")
    hf = tmp_path / "hub"
    make_hf_snapshot(hf, "org/in-cache", "c" * 40)
    loc = Locations(stores=(root, tmp_path / "Unplugged"), hf_cache=hf)
    result = scanner.scan_all(loc)
    assert [s.status for s in result.stores] == ["online", "offline"]
    assert [m.name for m in result.stores[0].models] == ["org/in-store"]
    assert [m.name for m in result.foreign] == ["org/in-cache"]
