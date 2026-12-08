import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.engines import gguf
from orchard.store import scanner
from tests.test_gateway import FakeEngine


def test_weights_file_for_lm_studio_skips_vision_projector(tmp_path):
    m = tmp_path / "pub" / "Model-GGUF"
    m.mkdir(parents=True)
    (m / "mmproj-model.gguf").write_bytes(b"0" * 500)
    (m / "model-Q4_K_M.gguf").write_bytes(b"0" * 100)
    assert gguf.weights_file(m, "lmstudio").name == "model-Q4_K_M.gguf"


def test_weights_file_for_ollama_follows_the_manifest(tmp_path):
    tag = tmp_path / "manifests" / "registry.ollama.ai" / "user" / "model" / "q5"
    tag.parent.mkdir(parents=True)
    tag.write_text(json.dumps({"layers": [
        {"mediaType": "application/vnd.ollama.image.template", "digest": "sha256:aaa"},
        {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:bbb"}]}))
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / "sha256-bbb").write_bytes(b"GGUF")
    assert gguf.weights_file(tag, "ollama") == tmp_path / "blobs" / "sha256-bbb"


def test_command_is_local_only():
    cmd = gguf.command("/bin/llama-server", Path("/m.gguf"), 9000, "k")
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1" and cmd[cmd.index("--api-key") + 1] == "k"


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    lm = home / ".lmstudio" / "models" / "pub" / "Muse-GGUF"
    lm.mkdir(parents=True)
    (lm / "muse-Q4.gguf").write_bytes(b"GGUF" + b"0" * 100)
    return tmp_path


class FakeGguf:
    def __init__(self):
        self.started = []

    def ensure(self, name, path, log):
        self.started.append((name, path.name))
        return "http://gguf.test", "gk"

    def stop(self):
        pass

    def status(self):
        return {"running": False, "loaded": []}


def network(seen):
    def handler(request):
        seen.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(b'{"from":"llama.cpp"}'),
                              headers={"content-type": "application/json"})
    return httpx.MockTransport(handler)


def test_gguf_models_are_offered_and_served_when_llama_cpp_is_installed(env, monkeypatch):
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: "/bin/llama-server")
    seen, engine = [], FakeGguf()
    app = daemon.create_app(engine=FakeEngine(), gguf_engine=engine, peer_transport=network(seen))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert "pub/Muse-GGUF" in [m["id"] for m in c.get("/v1/models").json()["data"]]
    reply = c.post("/v1/chat/completions", json={"model": "pub/Muse-GGUF", "messages": []})
    assert reply.json() == {"from": "llama.cpp"}
    assert engine.started == [("pub/Muse-GGUF", "muse-Q4.gguf")]
    assert seen[0].headers["authorization"] == "Bearer gk"


def test_gguf_models_stay_listed_only_without_llama_cpp(env, monkeypatch):
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: None)
    app = daemon.create_app(engine=FakeEngine(), gguf_engine=FakeGguf())
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert c.get("/v1/models").json()["data"] == []


# --- getting llama.cpp: the official Mac build, checked against GitHub's checksum ---------

import hashlib
import io
import tarfile


def release(tag, digest="sha256:" + "0" * 64, mac=True):
    assets = [{"name": f"llama-{tag}-bin-ubuntu-x64.tar.gz", "browser_download_url": "https://x/ubuntu", "digest": "sha256:1"}]
    if mac:
        assets.append({"name": f"llama-{tag}-bin-macos-arm64.tar.gz", "size": 10,
                       "browser_download_url": f"https://github.com/dl/{tag}.tar.gz", "digest": digest})
    # llama.cpp marks every numbered build as a pre-release; its only full release has no files.
    return {"tag_name": tag, "draft": False, "prerelease": True, "assets": assets}


def test_the_newest_release_with_a_mac_build_is_picked():
    build = gguf.pick_build([{"tag_name": "v1.0.0", "assets": []}, release("b12377"), release("b12376")])
    assert build["tag"] == "b12377" and build["url"].endswith("b12377.tar.gz")
    assert build["sha256"] == "0" * 64
    assert gguf.pick_build([release("b1", mac=False)]) is None
    assert gguf.pick_build([release("b1", digest=None)]) is None  # never without a checksum
    assert gguf.pick_build([release("b1") | {"draft": True}]) is None


def fake_build(tag="b12377"):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        script = b"#!/bin/sh\necho 'version: 1 (build 12377)'\n"
        info = tarfile.TarInfo(f"llama-{tag}/llama-server")
        info.size, info.mode = len(script), 0o755
        tar.addfile(info, io.BytesIO(script))
    return data.getvalue()


def github(archive, digest=None):
    digest = digest or hashlib.sha256(archive).hexdigest()

    def handler(request):
        if "api.github.com" in request.url.host:
            return httpx.Response(200, json=[release("b12377", "sha256:" + digest)])
        return httpx.Response(200, content=archive)
    return httpx.MockTransport(handler)


def test_install_puts_llama_cpp_in_orchards_own_folder(env, monkeypatch):
    monkeypatch.setattr(gguf.shutil, "which", lambda name: None)
    monkeypatch.setattr(gguf, "SYSTEM_PATHS", ())
    assert gguf.find_server() is None
    seen = []
    server = gguf.install(transport=github(fake_build()), progress=lambda done, total: seen.append(done))
    assert server == gguf.find_server()
    assert server.endswith("engines/llama.cpp/b12377/llama-server")
    assert seen and seen[-1] > 0


def test_install_refuses_a_download_that_does_not_match_its_checksum(env, monkeypatch):
    monkeypatch.setattr(gguf.shutil, "which", lambda name: None)
    monkeypatch.setattr(gguf, "SYSTEM_PATHS", ())
    with pytest.raises(RuntimeError, match="checksum"):
        gguf.install(transport=github(fake_build(), digest="f" * 64))
    assert gguf.find_server() is None


def test_gguf_models_show_as_runnable_once_llama_cpp_is_there(env, monkeypatch):
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: None)
    app = daemon.create_app(engine=FakeEngine(), gguf_engine=FakeGguf())
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    (m,) = [m for m in c.get("/api/models").json()["foreign"] if m["format"] == "gguf"]
    assert m["usable"] is False and "llama.cpp" in m["reason"]
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: "/bin/llama-server")
    (m,) = [m for m in c.get("/api/models").json()["foreign"] if m["format"] == "gguf"]
    assert m["usable"] is True and m["reason"] == "" and m["engine"] == "llama.cpp"


def test_the_install_button_starts_a_job(env, monkeypatch):
    calls = []
    monkeypatch.setattr(daemon.gguf, "install", lambda progress=None, transport=None: calls.append(1) or "/x/llama-server")
    app = daemon.create_app(engine=FakeEngine(), gguf_engine=FakeGguf())
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    reply = c.post("/api/gguf/install", json={})
    assert reply.status_code == 200 and reply.json()["job"]


class LoadedGguf(FakeGguf):
    def __init__(self):
        super().__init__()
        self.loaded = None

    def ensure(self, name, path, log):
        self.loaded = name
        return super().ensure(name, path, log)

    def stop(self):
        self.loaded = None

    def status(self):
        return {"running": bool(self.loaded), "loaded": [self.loaded] if self.loaded else []}


def test_load_and_free_memory_work_for_gguf_models(env, monkeypatch):
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: "/bin/llama-server")
    engine = LoadedGguf()
    app = daemon.create_app(engine=FakeEngine(), gguf_engine=engine, peer_transport=network([]))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert c.post("/api/load", json={"name": "pub/Muse-GGUF"}).status_code == 200
    assert engine.loaded == "pub/Muse-GGUF"
    assert c.post("/api/unload", json={"name": "pub/Muse-GGUF"}).status_code == 200
    assert engine.loaded is None
