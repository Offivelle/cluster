import json
import time

import pytest

from orchard import jobs
from orchard.store import install, scanner
from tests.test_scanner import make_mlx_model


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "Models"
    scanner.init_store(r)
    return r


def test_finalize_moves_model_into_place_with_manifest(root):
    incoming = install.new_incoming(root, "job1")
    make_mlx_model(incoming)
    (incoming / ".cache" / "huggingface").mkdir(parents=True)
    dest = install.finalize(root, incoming, "org/name", {"repo_id": "org/name", "revision": "abc"})
    assert dest == root / "models" / "org" / "name"
    assert not incoming.exists()
    assert not (dest / ".cache").exists()
    assert json.loads((dest / ".orchard" / "manifest.json").read_text())["revision"] == "abc"
    (m,) = scanner.scan_store(root).models
    assert (m.name, m.usable, m.revision) == ("org/name", True, "abc")


def test_finalize_refuses_to_overwrite(root):
    make_mlx_model(root / "models" / "org" / "name")
    incoming = install.new_incoming(root, "job2")
    make_mlx_model(incoming)
    with pytest.raises(FileExistsError):
        install.finalize(root, incoming, "org/name", {})
    assert incoming.exists()


@pytest.mark.parametrize("bad", ["name", "../x/y", "org/../y", "/abs/x", "org/na me", "a/b/c"])
def test_bad_model_names_are_rejected(root, bad):
    with pytest.raises(ValueError):
        install.model_dir(root, bad)


def test_new_incoming_refuses_offline_store(tmp_path):
    with pytest.raises(FileNotFoundError):
        install.new_incoming(tmp_path / "Unplugged", "j")
    assert not (tmp_path / "Unplugged").exists()


def test_list_files_skips_our_metadata(root):
    m = root / "models" / "org" / "name"
    make_mlx_model(m)
    (m / ".orchard").mkdir()
    (m / ".orchard" / "manifest.json").write_text("{}")
    (m / "sub").mkdir()
    (m / "sub" / "x.bin").write_bytes(b"12345")
    files = {f["path"]: f["size"] for f in install.list_files(m)}
    assert set(files) == {"config.json", "model.safetensors", "sub/x.bin"}
    assert files["sub/x.bin"] == 5


@pytest.mark.parametrize("bad", ["../secret", "/etc/passwd", "sub/../../x", "", ".orchard/manifest.json"])
def test_resolve_file_blocks_escapes(root, bad):
    m = root / "models" / "org" / "name"
    make_mlx_model(m)
    (root / "models" / "org" / "secret").write_text("s")
    assert install.resolve_file(m, bad) is None


def test_resolve_file_finds_real_file(root):
    m = root / "models" / "org" / "name"
    make_mlx_model(m)
    assert install.resolve_file(m, "config.json") == m / "config.json"


def wait(manager, job_id):
    for _ in range(200):
        job = manager.get(job_id)
        if job["status"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def test_job_success_and_progress(tmp_path):
    manager = jobs.Jobs()
    watch = tmp_path / "w"
    watch.mkdir()

    def work(job):
        job["bytes_total"] = 4
        (watch / "f").write_bytes(b"abcd")

    job = manager.start("install", "org/name", work, watch=watch)
    done = wait(manager, job["id"])
    assert done["status"] == "done"
    assert done["bytes_done"] == 4
    assert done["error"] is None
    assert "_watch" not in manager.list()[0]


def test_job_failure_keeps_message():
    manager = jobs.Jobs()

    def work(job):
        raise RuntimeError("disk full")

    done = wait(manager, manager.start("copy", "org/name", work)["id"])
    assert done["status"] == "failed"
    assert done["error"] == "disk full"
