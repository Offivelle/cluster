import base64
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from orchard import config, history, secure
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine


def test_seal_round_trip_and_wrong_password():
    blob = secure.seal(b"secret stuff", "correct horse")
    assert b"secret stuff" not in blob
    assert secure.open_sealed(blob, "correct horse") == b"secret stuff"
    with pytest.raises(ValueError, match="wrong password"):
        secure.open_sealed(blob, "nope")
    with pytest.raises(ValueError, match="not an Offivelle Cluster backup"):
        secure.open_sealed(b"hello", "x")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return tmp_path


def test_history_is_encrypted_on_disk(env):
    h = history.History()
    h.set_password("pw-123")
    chat_id = h.save("Trip plans", [{"role": "user", "content": "Paris in May"}])
    raw = (env / "config" / "history" / f"{chat_id}.chat").read_bytes()
    assert b"Paris" not in raw and b"Trip" not in raw
    h.lock()
    with pytest.raises(PermissionError):
        h.listing()
    with pytest.raises(ValueError):
        h.unlock("wrong")
    h.unlock("pw-123")
    assert h.get(chat_id)["messages"][0]["content"] == "Paris in May"


def client(addr="127.0.0.1"):
    app = daemon.create_app(engine=FakeEngine())
    return TestClient(app, base_url="http://127.0.0.1:7420", client=(addr, 5))


def test_history_api(env):
    c = client()
    assert c.get("/api/history").json() == {"password_set": False, "unlocked": False, "chats": []}
    assert c.post("/api/history/password", json={"password": "pw-123"}).status_code == 200
    saved = c.post("/api/history", json={"title": "Hello", "messages": [{"role": "user", "content": "hi"}]}).json()
    assert [x["title"] for x in c.get("/api/history").json()["chats"]] == ["Hello"]
    assert c.get(f"/api/history/{saved['id']}").json()["messages"][0]["content"] == "hi"
    c.post("/api/history/lock", json={})
    assert c.post("/api/history", json={"title": "x", "messages": []}).status_code == 423
    assert c.post("/api/history/unlock", json={"password": "bad"}).status_code == 400
    assert c.post("/api/history/unlock", json={"password": "pw-123"}).status_code == 200


def test_history_never_leaves_this_mac(env):
    remote = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://169.254.1.1:7420",
                        client=("169.254.1.9", 5), headers={"Authorization": f"Bearer {config.cluster_token()}"})
    assert remote.get("/api/history").status_code == 403


def test_backup_and_restore(env):
    c = client()
    data = config.load(); data["code_model"] = "org/coder"; config.save(data)
    blob = c.post("/api/backup", json={"password": "pw-backup"}).json()["backup"]
    sealed = base64.b64decode(blob)
    assert b"org/coder" not in sealed
    names = zipfile.ZipFile(io.BytesIO(secure.open_sealed(sealed, "pw-backup"))).namelist()
    assert "config.json" in names
    data["code_model"] = "org/other"; config.save(data)
    assert c.post("/api/restore", json={"backup": blob, "password": "wrong"}).status_code == 400
    assert c.post("/api/restore", json={"backup": blob, "password": "pw-backup"}).status_code == 200
    assert config.load()["code_model"] == "org/coder"


def test_backup_only_on_this_mac(env):
    remote = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://169.254.1.1:7420",
                        client=("169.254.1.9", 5), headers={"Authorization": f"Bearer {config.cluster_token()}"})
    assert remote.post("/api/backup", json={"password": "x"}).status_code == 403


def test_saved_chats_can_be_searched_and_renamed(env):
    c = client()
    c.post("/api/history/password", json={"password": "pw-123"})
    trip = c.post("/api/history", json={"title": "Weekend", "messages": [
        {"role": "user", "content": "Plan apple picking at Hill Farm"},
        {"role": "assistant", "content": "Go early.", "steps": ["Searched the web"], "sources": [{"title": "Hill Farm", "url": "https://x.example"}]}]}).json()
    c.post("/api/history", json={"title": "Code review", "messages": [{"role": "user", "content": "Fix the parser"}]})
    found = c.get("/api/history", params={"q": "hill farm"}).json()["chats"]
    assert [x["title"] for x in found] == ["Weekend"] and "Hill Farm" in found[0]["snippet"]
    assert [x["title"] for x in c.get("/api/history", params={"q": "code"}).json()["chats"]] == ["Code review"]
    assert c.post("/api/history/rename", json={"id": trip["id"], "title": "Apple picking"}).status_code == 200
    chat = c.get(f"/api/history/{trip['id']}").json()
    assert chat["title"] == "Apple picking" and chat["messages"][1]["steps"] == ["Searched the web"]
    assert c.post("/api/history/rename", json={"id": trip["id"], "title": "   "}).status_code == 400
    c.post("/api/history", json={"id": trip["id"], "messages": [{"role": "user", "content": "more"}]})  # saved again, no name
    assert c.get(f"/api/history/{trip['id']}").json()["title"] == "Apple picking"
