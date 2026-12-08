import time

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config, notify, schedule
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
    monkeypatch.setattr(notify, "mac_notification", lambda text: None)
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return root


def test_schedule_take_due(env):
    schedule.add("install", 100, {"link": "org/a"})
    schedule.add("image", 300, {"prompt": "x"})
    assert [i["action"] for i in schedule.take_due(now=200)] == ["install"]
    assert [i["action"] for i in schedule.load()] == ["image"]
    with pytest.raises(ValueError):
        schedule.add("delete-everything", 0, {})


def test_scheduled_install_runs_when_due(env):
    def hub(repo, rev, dest, on_total):
        make_mlx_model(dest)
        return "sha"

    app = daemon.create_app(engine=FakeEngine(), hub_fetch=hub, schedule_interval=0.05)
    with TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5)) as c:
        reply = c.post("/api/schedule", json={"action": "install", "at": time.time() - 1, "body": {"link": "org/later"}})
        assert reply.status_code == 200
        for _ in range(200):
            if (env / "models" / "org" / "later").exists():
                break
            time.sleep(0.02)
    assert (env / "models" / "org" / "later").exists()
    assert schedule.load() == []


def test_schedule_api_lists_and_cancels(env):
    c = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    item = c.post("/api/schedule", json={"action": "image", "at": time.time() + 3600, "body": {"prompt": "x"}}).json()
    assert [i["id"] for i in c.get("/api/schedule").json()["items"]] == [item["id"]]
    assert c.post("/api/schedule/cancel", json={"id": item["id"]}).json() == {"cancelled": True}
    assert c.post("/api/schedule", json={"action": "nope", "at": 0, "body": {}}).status_code == 400


def test_notification_text_and_phone(env, monkeypatch):
    import importlib
    real = importlib.reload(notify)  # undo the test-wide silencing for this one test
    monkeypatch.setattr(real, "mac_notification", lambda text: None)
    assert real.message({"kind": "install", "status": "done", "name": "org/a"}, "Mini") == "Download finished on Mini: org/a"
    sent = []
    transport = httpx.MockTransport(lambda r: sent.append((str(r.url), r.content)) or httpx.Response(200))
    data = config.load(); data["ntfy_topic"] = "my-secret-topic"; config.save(data)
    real.job_finished({"kind": "image", "status": "failed", "name": "fox", "error": "no memory"}, "Mini", transport)
    assert sent == [("https://ntfy.sh/my-secret-topic", b"Picture failed on Mini: fox (no memory)")]


def test_phone_topic_setting(env):
    c = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert c.post("/api/settings", json={"ntfy_topic": "abc-123"}).json()["ntfy_topic"] == "abc-123"
    assert c.post("/api/settings", json={"ntfy_topic": "bad topic!"}).status_code == 400



def test_schedule_is_managed_only_on_the_mac_itself(env):
    app = daemon.create_app(engine=FakeEngine())
    remote = TestClient(app, base_url="http://169.254.1.1:7420", client=("169.254.1.9", 5),
                        headers={"Authorization": f"Bearer {config.cluster_token()}"})
    assert remote.get("/api/schedule").status_code == 403
    assert remote.post("/api/schedule/cancel", json={"id": "x"}).status_code == 403
