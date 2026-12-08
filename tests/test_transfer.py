import hashlib
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_scanner import make_mlx_model

PEER = "http://peer.local:7420"
SELF = "http://me.local:7420"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Test Mac")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return root


async def to_cable(url):
    return "http://169.254.1.2:7420", url.split("//", 1)[1]


def client(app):
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))


def finish(c, job_id):
    for _ in range(300):
        job = next(j for j in c.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish")


# --- serving a model's files to another Mac ---


def test_model_files_lists_a_local_model(env):
    make_mlx_model(env / "models" / "org" / "tiny")
    data = client(daemon.create_app()).get("/api/model-files", params={"name": "org/tiny"}).json()
    assert [f["path"] for f in data["files"]] == ["config.json", "model.safetensors"]


def test_model_files_unknown_model_is_404(env):
    assert client(daemon.create_app()).get("/api/model-files", params={"name": "org/x"}).status_code == 404


def test_model_file_serves_content_and_blocks_escape(env):
    make_mlx_model(env / "models" / "org" / "tiny")
    c = client(daemon.create_app())
    ok = c.get("/api/model-file", params={"name": "org/tiny", "path": "config.json"})
    assert ok.status_code == 200 and "qwen3" in ok.text
    for bad in ("../../.orchard-store.json", "/etc/hosts", ".orchard/manifest.json"):
        assert c.get("/api/model-file", params={"name": "org/tiny", "path": bad}).status_code == 404


# --- install from Hugging Face ---


def fake_hub(repo_id, revision, dest, on_total):
    on_total(123)
    make_mlx_model(dest)
    return "sha-1"


def test_install_downloads_into_the_store(env):
    c = client(daemon.create_app(hub_fetch=fake_hub))
    reply = c.post("/api/install", json={"link": "https://huggingface.co/org/new"})
    assert reply.status_code == 200
    job = finish(c, reply.json()["job"]["id"])
    assert job["status"] == "done", job
    (m,) = scanner.scan_store(env).models
    assert (m.name, m.revision, m.usable) == ("org/new", "sha-1", True)
    assert list((env / ".incoming").iterdir()) == []


def test_install_failure_cleans_up(env):
    def broken(repo_id, revision, dest, on_total):
        (dest / "partial").write_text("x")
        raise RuntimeError("network down")

    c = client(daemon.create_app(hub_fetch=broken))
    job = finish(c, c.post("/api/install", json={"link": "org/new"}).json()["job"]["id"])
    assert (job["status"], job["error"]) == ("failed", "network down")
    assert list((env / ".incoming").iterdir()) == []


def test_install_rejects_bad_link_and_existing_model(env):
    make_mlx_model(env / "models" / "org" / "tiny")
    c = client(daemon.create_app(hub_fetch=fake_hub))
    bad = c.post("/api/install", json={"link": "https://example.com/a/b"})
    assert bad.status_code == 400 and "Hugging Face" in bad.json()["error"]
    assert c.post("/api/install", json={"link": "org/tiny"}).status_code == 409


def test_install_without_a_model_folder(env, tmp_path):
    env.rename(tmp_path / "Unplugged")
    reply = client(daemon.create_app(hub_fetch=fake_hub)).post("/api/install", json={"link": "org/new"})
    assert reply.status_code == 400 and "model folder" in reply.json()["error"]


# --- copy from another Mac ---


def source_mac(files, token, lie_about_size=False, corrupt=False):
    def handler(request):
        assert request.headers["authorization"] == f"Bearer {token}"
        assert request.headers["host"] == "peer.local:7420"
        if request.url.path == "/api/model-files":
            listed = [{"path": p, "size": len(b) + (1 if lie_about_size else 0)} for p, b in files.items()]
            return httpx.Response(200, json={"name": "org/tiny", "revision": "r1", "files": listed})
        if request.url.path == "/api/model-file":
            data = files[request.url.params["path"]]
            return httpx.Response(200, content=(b"X" + data[1:]) if corrupt and data else data)
        if request.url.path == "/api/model-file-sha256":
            digest = hashlib.sha256(files[request.url.params["path"]]).hexdigest()
            return httpx.Response(200, json={"sha256": digest})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def model_bytes(tmp_path):
    make_mlx_model(tmp_path / "src")
    return {p.name: p.read_bytes() for p in (tmp_path / "src").iterdir()}


def test_copy_pulls_a_model_from_a_peer(env, tmp_path):
    config.add_peer(PEER)
    files = model_bytes(tmp_path)
    app = daemon.create_app(peer_transport=source_mac(files, config.cluster_token()), router=to_cable)
    c = client(app)
    reply = c.post("/api/copy", json={"name": "org/tiny", "source": PEER})
    assert reply.status_code == 200, reply.text
    job = finish(c, reply.json()["job"]["id"])
    assert job["status"] == "done", job
    dest = env / "models" / "org" / "tiny"
    assert {p.name: p.read_bytes() for p in dest.iterdir() if p.is_file()} == files
    (m,) = scanner.scan_store(env).models
    assert (m.usable, m.revision) == (True, "r1")


def test_copy_fails_and_cleans_up_when_a_file_is_short(env, tmp_path):
    config.add_peer(PEER)
    app = daemon.create_app(router=to_cable, peer_transport=source_mac(
        model_bytes(tmp_path), config.cluster_token(), lie_about_size=True))
    c = client(app)
    job = finish(c, c.post("/api/copy", json={"name": "org/tiny", "source": PEER}).json()["job"]["id"])
    assert job["status"] == "failed" and "size" in job["error"]
    assert not (env / "models" / "org" / "tiny").exists()
    assert list((env / ".incoming").iterdir()) == []


def test_copy_only_from_known_macs(env):
    c = client(daemon.create_app(router=to_cable))
    reply = c.post("/api/copy", json={"name": "org/tiny", "source": "http://stranger.local:7420"})
    assert reply.status_code == 400


def test_copy_refuses_file_paths_that_leave_the_folder(env):
    config.add_peer(PEER)

    def handler(request):
        if request.url.path == "/api/model-files":
            return httpx.Response(200, json={"files": [{"path": "../../evil", "size": 1}]})
        return httpx.Response(200, content=b"x")

    c = client(daemon.create_app(peer_transport=httpx.MockTransport(handler), router=to_cable))
    job = finish(c, c.post("/api/copy", json={"name": "org/tiny", "source": PEER}).json()["job"]["id"])
    assert job["status"] == "failed"
    assert not (env.parent / "evil").exists()


# --- asking another Mac to do it ---


def recording_peer(seen):
    def handler(request):
        seen.append((request.url.path, request.headers["host"], request.read()))
        return httpx.Response(200, json={"job": {"id": "remote"}})
    return httpx.MockTransport(handler)


def test_install_on_another_mac_is_forwarded(env):
    config.add_peer(PEER)
    seen = []
    c = client(daemon.create_app(peer_transport=recording_peer(seen), router=to_cable))
    reply = c.post("/api/install", json={"link": "org/new", "node": PEER})
    assert reply.json() == {"job": {"id": "remote"}}
    (path, host, body) = seen[0]
    assert (path, host) == ("/api/install", "peer.local:7420")
    assert b'"org/new"' in body and b"node" not in body


def test_copy_to_another_mac_tells_it_to_pull_from_us(env):
    config.add_peer(PEER)
    make_mlx_model(env / "models" / "org" / "tiny")
    seen = []
    c = client(daemon.create_app(peer_transport=recording_peer(seen), router=to_cable, self_url=SELF))
    reply = c.post("/api/copy", json={"name": "org/tiny", "target": PEER})
    assert reply.status_code == 200
    (path, _, body) = seen[0]
    assert path == "/api/copy"
    assert b'"source":"http://me.local:7420"' in body.replace(b" ", b"")


def test_forwarding_only_to_known_macs(env):
    c = client(daemon.create_app(router=to_cable))
    assert c.post("/api/install", json={"link": "org/new", "node": "http://x.local:1"}).status_code == 400


def test_cluster_shows_jobs(env):
    c = client(daemon.create_app(hub_fetch=fake_hub))
    job_id = c.post("/api/install", json={"link": "org/new"}).json()["job"]["id"]
    finish(c, job_id)
    (me,) = c.get("/api/cluster").json()["nodes"]
    assert me["jobs"][0]["id"] == job_id


def test_copy_fails_when_a_file_arrives_damaged(env, tmp_path):
    config.add_peer(PEER)
    app = daemon.create_app(router=to_cable, peer_transport=source_mac(
        model_bytes(tmp_path), config.cluster_token(), corrupt=True))
    c = client(app)
    job = finish(c, c.post("/api/copy", json={"name": "org/tiny", "source": PEER}).json()["job"]["id"])
    assert job["status"] == "failed" and "damaged" in job["error"]
    assert not (env / "models" / "org" / "tiny").exists()


def test_file_fingerprint_endpoint(env):
    make_mlx_model(env / "models" / "org" / "tiny")
    c = client(daemon.create_app())
    expected = hashlib.sha256((env / "models" / "org" / "tiny" / "config.json").read_bytes()).hexdigest()
    reply = c.get("/api/model-file-sha256", params={"name": "org/tiny", "path": "config.json"})
    assert reply.json() == {"sha256": expected}
    assert c.get("/api/model-file-sha256", params={"name": "org/tiny", "path": "../x"}).status_code == 404
