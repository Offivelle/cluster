import time

import pytest
from fastapi.testclient import TestClient

from orchard import config, pending
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine
from tests.test_scanner import make_mlx_model


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return root


def wait_done(c):
    for _ in range(300):
        jobs = c.get("/api/jobs").json()["jobs"]
        if jobs and all(j["status"] != "running" for j in jobs):
            return jobs
        time.sleep(0.01)
    raise AssertionError("jobs did not finish")


def test_install_is_written_down_and_removed_when_done(env):
    seen = {}

    def hub(repo, rev, dest, on_total):
        seen["pending"] = pending.load()
        make_mlx_model(dest)
        return "sha"

    with TestClient(daemon.create_app(engine=FakeEngine(), hub_fetch=hub), base_url="http://127.0.0.1:7420",
                    client=("127.0.0.1", 5)) as c:
        c.post("/api/install", json={"link": "org/new"})
        wait_done(c)
    assert seen["pending"][0]["kind"] == "install" and seen["pending"][0]["link"] == "org/new"
    assert pending.load() == []


def test_interrupted_download_resumes_in_the_same_folder_after_restart(env):
    incoming = env / ".incoming" / "install-old"
    incoming.mkdir(parents=True)
    (incoming / "config.json").write_text("{}")  # part already downloaded
    pending.add({"kind": "install", "name": "org/new", "link": "org/new", "incoming": str(incoming),
                 "root": str(env)})
    stray = env / ".incoming" / "copy-forgotten"
    stray.mkdir()
    used = {}

    def hub(repo, rev, dest, on_total):
        used["dest"] = dest
        used["kept"] = (dest / "config.json").exists()
        make_mlx_model(dest)
        return "sha"

    with TestClient(daemon.create_app(engine=FakeEngine(), hub_fetch=hub), base_url="http://127.0.0.1:7420",
                    client=("127.0.0.1", 5)) as c:
        jobs = wait_done(c)
    assert jobs[0]["status"] == "done"
    assert used == {"dest": incoming, "kept": True}
    assert not stray.exists()
    assert (env / "models" / "org" / "new").is_dir()
    assert pending.load() == []


def test_a_resumed_download_still_fetches_only_its_chosen_files(env):
    incoming = env / ".incoming" / "install-part"
    stale = incoming / ".cache" / "huggingface" / "download" / "abc.123.incomplete"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x" * 100)  # a partial copy from before the restart, which is never reused
    pending.add({"kind": "install", "name": "numz/SeedVR2_comfyUI", "link": "numz/SeedVR2_comfyUI",
                 "files": ["seedvr2_ema_3b_fp16.safetensors", "ema_vae_fp16.safetensors"],
                 "incoming": str(incoming), "root": str(env)})
    used = {}

    def hub(repo, rev, dest, on_total, files=None):
        used["files"] = files
        (dest / "x").write_text("x")
        return "sha"

    with TestClient(daemon.create_app(engine=FakeEngine(), hub_fetch=hub), base_url="http://127.0.0.1:7420",
                    client=("127.0.0.1", 5)) as c:
        wait_done(c)
    assert used["files"] == ["seedvr2_ema_3b_fp16.safetensors", "ema_vae_fp16.safetensors"]
    assert not stale.exists()
