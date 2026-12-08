"""Pairing a phone over Tailscale: one-time codes, a key per phone, and the limits on both."""

import time

import pytest
from fastapi.testclient import TestClient

from orchard import config, devices
from orchard.daemon import app as daemon
from tests.test_gateway import FakeEngine
from tests.test_live import FakeSampler, env  # noqa: F401  (fixture)

PHONE = ("100.101.102.103", 50000)
TS_HOST = "100.64.0.7:7420"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"


@pytest.fixture
def app(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(daemon, "current_tailscale_addresses", lambda: ["100.64.0.7"])
    data = config.load()
    data["remote_access"] = True
    config.save(data)
    return daemon.create_app(engine=FakeEngine(), sampler=FakeSampler())


def mac(app):
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def phone(app):
    return TestClient(app, client=PHONE, base_url="http://" + TS_HOST, headers={"user-agent": IPHONE})


def pair(app) -> str:
    r = mac(app).post("/api/pair", json={})
    assert r.status_code == 200, r.text
    return r.json()["link"].split(TS_HOST, 1)[1]


def test_pairing_gives_a_tailscale_link_and_qr_code(app):
    r = mac(app).post("/api/pair", json={}).json()
    assert r["link"].startswith("http://100.64.0.7:7420/pair/")
    assert r["qr"].startswith("data:image/svg+xml") and r["expires_in"] == 600


def test_pairing_needs_tailscale_and_the_switch(app, monkeypatch):
    monkeypatch.setattr(daemon, "current_tailscale_addresses", lambda: [])
    r = mac(app).post("/api/pair", json={})
    assert r.status_code == 409 and "Tailscale" in r.json()["error"]
    monkeypatch.setattr(daemon, "current_tailscale_addresses", lambda: ["100.64.0.7"])
    data = config.load()
    data["remote_access"] = False
    config.save(data)
    r = mac(app).post("/api/pair", json={})
    assert r.status_code == 409 and "Use from anywhere" in r.json()["error"]


def test_phone_pairs_once_and_then_uses_orchard(app):
    path = pair(app)
    p = phone(app)
    assert p.get("/api/node").status_code == 401
    first = p.get(path, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"] == "/"
    cookie = first.headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert p.get("/api/node").status_code == 200
    assert p.get("/").status_code == 200
    assert [d["name"] for d in mac(app).get("/api/devices").json()["devices"]] == ["iPhone"]
    again = phone(app).get(path, follow_redirects=False)  # a used code does not work twice
    assert again.status_code == 410 and "Pair" in again.text


def test_phone_key_only_works_over_tailscale(app):
    p = phone(app)
    p.get(pair(app), follow_redirects=False)
    token = p.cookies.get(devices.COOKIE)
    wifi = TestClient(app, client=("192.168.1.50", 50000), base_url="http://192.168.1.36:7420")
    wifi.cookies.set(devices.COOKIE, token)
    assert wifi.get("/api/node").status_code == 401


def test_phone_cannot_pair_others_or_change_access(app):
    p = phone(app)
    p.get(pair(app), follow_redirects=False)
    origin = {"origin": "http://" + TS_HOST}
    assert p.post("/api/pair", json={}, headers=origin).status_code == 403
    assert p.post("/api/settings", json={"remote_access": False}, headers=origin).status_code == 403
    assert p.get("/api/devices").status_code == 403


def test_removed_phone_is_locked_out(app):
    p = phone(app)
    p.get(pair(app), follow_redirects=False)
    device = mac(app).get("/api/devices").json()["devices"][0]
    assert mac(app).post("/api/devices/remove", json={"id": device["id"]}).status_code == 200
    assert p.get("/api/node").status_code == 401


def test_unpaired_phone_sees_how_to_pair(app):
    r = phone(app).get("/")
    assert r.status_code == 401 and "text/html" in r.headers["content-type"]
    assert "Use from anywhere" in r.text


def test_expired_and_made_up_codes_are_refused(app, monkeypatch):
    path = pair(app)
    real = time.time
    monkeypatch.setattr(devices.time, "time", lambda: real() + 601)
    assert phone(app).get(path, follow_redirects=False).status_code == 410
    assert phone(app).get("/pair/not-a-real-code", follow_redirects=False).status_code == 410
