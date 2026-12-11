"""Updates: every Mac installs a newer release by itself, but only one signed with Offivelle's key."""
import base64
import hashlib
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from orchard import release, updater

WHEEL = "offivelle_cluster-9.9.9-py3-none-any.whl"


def keypair():
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                 serialization.NoEncryption())).decode()
    public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                            serialization.PublicFormat.Raw)).decode()
    return private, public


class Reply:
    def __init__(self, status, content=b""):
        self.status_code, self.content = status, content
        self.text = content.decode(errors="replace")


def site(files):
    return lambda url: Reply(200, files[url.rsplit("/", 1)[1]]) if url.rsplit("/", 1)[1] in files else Reply(404)


def signed_site(private, wheel=WHEEL, data=b"the new release"):
    latest = f"{wheel} {hashlib.sha256(data).hexdigest()}\n".encode()
    return {"latest.txt": latest, "latest.txt.sig": release.sign(latest, private).encode(), wheel: data}


def test_a_signature_checks_out_only_for_the_same_text_and_the_same_key():
    private, public = keypair()
    signature = release.sign(b"offivelle_cluster-0.0.5 abc\n", private)
    assert release.verify(b"offivelle_cluster-0.0.5 abc\n", signature, public)
    assert not release.verify(b"offivelle_cluster-6.6.6 abc\n", signature, public)  # tampered text
    assert not release.verify(b"offivelle_cluster-0.0.5 abc\n", signature, keypair()[1])  # someone else's key
    assert not release.verify(b"anything", "not base64 at all!", public)


def test_the_apps_key_is_offivelles():
    assert len(base64.b64decode(release.PUBLIC_KEY)) == 32


def test_the_newest_release_is_read_only_when_signed(monkeypatch):
    private, public = keypair()
    monkeypatch.setattr(release, "PUBLIC_KEY", public)
    found = updater.latest(get=site(signed_site(private)), site="https://site.test")
    assert found == {"wheel": WHEEL, "sha256": hashlib.sha256(b"the new release").hexdigest(), "version": "9.9.9"}
    unsigned = signed_site(private)
    del unsigned["latest.txt.sig"]
    with pytest.raises(updater.UpdateError, match="signed"):
        updater.latest(get=site(unsigned), site="https://site.test")
    forged = signed_site(keypair()[0])  # a hacked website signing with its own key
    with pytest.raises(updater.UpdateError, match="signed"):
        updater.latest(get=site(forged), site="https://site.test")


def test_versions_compare_as_numbers():
    assert updater.newer("0.0.10", "0.0.9") and updater.newer("0.1.0", "0.0.99")
    assert not updater.newer("0.0.4", "0.0.4") and not updater.newer("0.0.3", "0.0.4")
    assert updater.version_of(WHEEL) == "9.9.9" and updater.version_of("orchard_mlx-1.0-py3-none-any.whl") is None


def test_a_failed_check_tries_again_within_the_hour_not_six_hours_later():
    # A deploy in progress or a short network cut must not leave "failed" on the menu for six hours.
    assert updater.next_check("failed") <= 3600 < updater.next_check("current")
    assert updater.next_check("waiting") == updater.RETRY_BUSY
    assert updater.next_check("current") == updater.next_check("source") == updater.CHECK_EVERY


def test_the_download_must_match_the_signed_checksum(tmp_path, monkeypatch):
    private, public = keypair()
    monkeypatch.setattr(release, "PUBLIC_KEY", public)
    files = signed_site(private)
    info = updater.latest(get=site(files), site="https://site.test")
    path = updater.download(info, get=site(files), site="https://site.test", folder=tmp_path)
    assert path.read_bytes() == b"the new release"
    files[WHEEL] = b"something else"
    with pytest.raises(updater.UpdateError, match="checksum"):
        updater.download(info, get=site(files), site="https://site.test", folder=tmp_path)


def test_only_the_installed_app_updates_itself_never_a_copy_run_from_source():
    assert updater.installed_as_app("/Users/x/.local/share/uv/tools/offivelle-cluster/bin/python")
    assert not updater.installed_as_app("/Users/x/code/offivelle-cluster/.venv/bin/python")


def test_the_update_runs_on_its_own_and_restarts_the_service_last(tmp_path):
    started = []
    updater.start(tmp_path / WHEEL, tmp_path / "update.log", uid=501,
                  popen=lambda cmd, **kw: started.append((cmd, kw)))
    (cmd, kw), = started
    script = cmd[-1]
    assert kw["start_new_session"] is True  # survives the service it replaces being restarted
    assert script.index("tool install --force") < script.index("menubar") < script.index("kickstart -k gui/501/com.offivelle.cluster")
    assert f'"{tmp_path / WHEEL}"' in script
    assert "&&" in script.split("menubar")[0]  # a failed install never restarts into a broken copy


class FakeUpdates:
    def __init__(self, version="9.9.9", allowed=True, problem=None):
        self.version, self.is_allowed, self.problem, self.started = version, allowed, problem, []

    def allowed(self):
        return self.is_allowed

    def latest(self):
        if self.problem:
            raise updater.UpdateError(self.problem)
        return {"wheel": f"offivelle_cluster-{self.version}-py3-none-any.whl", "sha256": "x", "version": self.version}

    def download(self, info):
        return Path("/tmp") / info["wheel"]

    def start(self, path):
        self.started.append(path)


def service(tmp_path, monkeypatch, updates):
    from fastapi.testclient import TestClient

    from orchard.daemon import app as daemon
    from tests.test_gateway import FakeEngine
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    app = daemon.create_app(engine=FakeEngine(), updates=updates)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def test_update_now_installs_a_newer_signed_release(tmp_path, monkeypatch):
    updates = FakeUpdates()
    client = service(tmp_path, monkeypatch, updates)
    state = client.post("/api/update/now", json={}).json()
    assert state["state"] == "updating" and state["latest"] == "9.9.9"
    assert updates.started == [Path("/tmp/offivelle_cluster-9.9.9-py3-none-any.whl")]


def test_nothing_happens_when_this_mac_is_current_or_the_release_is_not_signed(tmp_path, monkeypatch):
    from orchard import __version__
    current = FakeUpdates(version=__version__)
    assert service(tmp_path, monkeypatch, current).post("/api/update/now", json={}).json()["state"] == "current"
    unsigned = FakeUpdates(problem="the release on the website is not signed with Offivelle's key")
    state = service(tmp_path / "b", monkeypatch, unsigned).post("/api/update/now", json={}).json()
    assert state["state"] == "failed" and "signed" in state["message"]
    assert current.started == [] and unsigned.started == []


def test_a_copy_run_from_source_never_updates_itself(tmp_path, monkeypatch):
    updates = FakeUpdates(allowed=False)
    client = service(tmp_path, monkeypatch, updates)
    assert client.get("/api/update").json()["can"] is False  # the menu bar hides its switch
    state = client.post("/api/update/now", json={}).json()
    assert state["state"] == "source" and updates.started == []


def test_updating_by_itself_is_on_by_default_and_can_be_switched_off(tmp_path, monkeypatch):
    client = service(tmp_path, monkeypatch, FakeUpdates())
    assert client.get("/api/update").json()["auto"] is True
    assert client.get("/api/update").json()["can"] is True
    assert client.post("/api/update", json={"auto": False}).json()["auto"] is False
    assert client.get("/api/update").json()["auto"] is False


def test_only_this_mac_can_update_or_change_it(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    client = service(tmp_path, monkeypatch, FakeUpdates())
    from orchard import config
    stranger = TestClient(client.app, base_url="http://169.254.1.2:7420", client=("169.254.1.9", 5))
    assert stranger.post("/api/update/now", json={}).status_code == 401  # no key: not even asked
    other_mac = TestClient(client.app, base_url="http://169.254.1.2:7420", client=("169.254.1.9", 5),
                           headers={"Authorization": f"Bearer {config.cluster_token()}"})
    assert other_mac.post("/api/update/now", json={}).status_code == 403  # the key, but not this Mac
    assert other_mac.post("/api/update", json={"auto": False}).status_code == 403


def test_an_automatic_update_waits_while_a_model_is_answering(tmp_path, monkeypatch):
    import asyncio
    updates = FakeUpdates()
    client = service(tmp_path, monkeypatch, updates)
    client.app.state.busy = lambda: True
    asyncio.run(client.app.state.update_now(automatic=True))
    assert client.get("/api/update").json()["state"] == "waiting" and updates.started == []
