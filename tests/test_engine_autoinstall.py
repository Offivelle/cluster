"""A new Mac has no engines (the installer is small): the first model that needs one installs it."""
import time

from orchard.daemon import app as daemon
from orchard.engines import omlx
from orchard.engines.omlx import OmlxEngine
from orchard.store import install
from tests.test_gateway import env, make  # noqa: F401  (env is a fixture)
from tests.test_scanner import make_mlx_model


def no_engines_yet(monkeypatch, installed: list):
    """This Mac has no engine; installing one 'works' and is written down."""
    present: set[str] = set()
    monkeypatch.setattr(daemon, "_engine_present", lambda which: which in present)
    monkeypatch.setattr(omlx, "find_binary", lambda extra=None: None)

    def fake_install(which):
        time.sleep(0.2)
        installed.append(which)
        present.add(which)
        return True

    monkeypatch.setattr(daemon, "_install_engine", fake_install)
    return present


def wait(client, job_id):
    for _ in range(100):
        job = next((j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == job_id), None)
        if job and job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job still running")


def engine_jobs(client):
    return [j for j in client.get("/api/jobs").json()["jobs"] if j["kind"] == "engine"]


def test_chat_without_the_engine_starts_its_install_and_says_so_plainly(env, tmp_path, monkeypatch):
    installed = []
    no_engines_yet(monkeypatch, installed)
    client = make([], engine=OmlxEngine(home=tmp_path / "engine"))
    reply = client.post("/v1/chat/completions", json={"model": "org/local", "messages": []})
    assert reply.status_code == 503
    error = reply.json()["error"]["message"] if isinstance(reply.json().get("error"), dict) else reply.json()["error"]
    assert "chat engine is being installed" in error and "Try again in a few minutes" in error
    [job] = engine_jobs(client)
    assert job["name"] == "the chat engine"
    # asking again while it installs does not start a second install
    client.post("/v1/chat/completions", json={"model": "org/local", "messages": []})
    assert len(engine_jobs(client)) == 1
    assert wait(client, job["id"])["status"] == "done" and installed == ["text"]


def test_loading_a_model_without_the_engine_starts_its_install(env, tmp_path, monkeypatch):
    installed = []
    no_engines_yet(monkeypatch, installed)
    client = make([], engine=OmlxEngine(home=tmp_path / "engine"))
    reply = client.post("/api/load", json={"name": "org/local"})
    assert reply.status_code >= 500 and "chat engine is being installed" in reply.json()["error"]
    assert [j["name"] for j in engine_jobs(client)] == ["the chat engine"]


def test_installing_a_chat_model_installs_the_chat_engine_in_the_same_job(env, tmp_path, monkeypatch):
    installed = []
    no_engines_yet(monkeypatch, installed)

    def hub_fetch(repo_id, revision, target, total=None, files=None):
        make_mlx_model(target)
        return "abc123"

    app = daemon.create_app(hub_fetch=hub_fetch, engine=OmlxEngine(home=tmp_path / "engine"))
    from fastapi.testclient import TestClient
    client = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    job = client.post("/api/install", json={"link": "https://huggingface.co/org/new"}).json()["job"]
    assert wait(client, job["id"])["status"] == "done"
    assert installed == ["text"]
    assert install.model_dir(env, "org/new").is_dir()


def test_a_picture_without_the_picture_engine_starts_its_install(env, tmp_path, monkeypatch):
    installed = []
    no_engines_yet(monkeypatch, installed)
    monkeypatch.setattr(daemon, "_image_models", lambda: [type("M", (), {"name": "Tongyi-MAI/Z-Image-Turbo"})()])
    client = make([])
    reply = client.post("/api/images", json={"prompt": "a lighthouse at night"})
    assert reply.status_code == 503 and "picture engine is being installed" in reply.json()["error"]
    assert [j["name"] for j in engine_jobs(client)] == ["the picture engine"]
