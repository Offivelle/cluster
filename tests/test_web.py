import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from orchard.daemon import app as daemon
from tests.test_gateway import FakeEngine

WEB = Path(daemon.__file__).parent.parent / "web"
VIEWS = ["chat", "models", "pictures", "documents", "macs", "make", "settings", "setup", "fastlink"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    return TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420",
                      client=("127.0.0.1", 5))


def test_shell_styles_and_scripts_are_served(client):
    assert client.get("/").headers["content-type"].startswith("text/html")
    assert client.get("/app.css").headers["content-type"].startswith("text/css")
    assert client.get("/app.js").headers["content-type"].startswith("text/javascript")
    for view in VIEWS:
        reply = client.get(f"/views/{view}.js")
        assert reply.status_code == 200, view
        assert reply.headers["content-type"].startswith("text/javascript")


def test_only_real_view_files_are_served(client):
    for bad in ("/views/nothing.js", "/views/..%2fapp.js", "/views/Chat.js", "/views/chat.css"):
        assert client.get(bad).status_code == 404, bad


def test_no_inline_handlers_and_no_inner_html():
    shell = (WEB / "index.html").read_text()
    assert not re.search(r"\son[a-z]+=", shell), "inline event handler in the shell"
    for script in [WEB / "app.js", *sorted((WEB / "views").glob("*.js"))]:  # screens and shared modules
        text = script.read_text()
        assert "innerHTML" not in text and "outerHTML" not in text, script.name
        assert "insertAdjacentHTML" not in text, script.name


def test_colours_follow_the_logo_not_the_old_orchard_green():
    # The logo is slate night with gold light; the old Orchard leaf green must not creep back.
    css = (WEB / "app.css").read_text()
    assert "--gold: #F2BD57" in css and "--ground: #111318" in css
    for old in ("--leaf", "--amber", "#8FC48C", "#1B1D1A", "143, 196, 140"):
        assert old not in css, old
    page = daemon._note_page("Title", "line")
    assert "#111318" in page and "#1B1D1A" not in page


def test_page_files_are_always_checked_for_updates(client):
    # Without this, browsers keep running an old copy of a screen after Orchard is updated.
    for path in ("/", "/app.css", "/app.js", "/views/chat.js"):
        assert "no-cache" in client.get(path).headers.get("cache-control", ""), path


def test_setup_state_reports_a_fresh_mac(client):
    s = client.get("/api/setup/state").json()
    assert set(s["parts"]) == {"store", "text_engine", "images_engine", "readings", "llama_cpp", "tools", "model", "second_mac"}
    assert s["fresh"] is True  # the test Mac has nothing installed


def test_setup_store_sets_the_model_folder(client, tmp_path):
    folder = tmp_path / "Models"
    r = client.post("/api/setup/store", json={"folder": str(folder)})
    assert r.status_code == 200 and r.json()["folder"] == str(folder)
    assert client.get("/api/setup/state").json()["parts"]["store"] is True


def test_setup_store_rejects_an_empty_folder(client):
    assert client.post("/api/setup/store", json={"folder": ""}).status_code == 400


def test_setup_key_is_shown_on_this_mac(client):
    r = client.get("/api/setup/key").json()
    assert r["key"] and r["url"].startswith("http")


def test_setup_join_needs_a_valid_address(client):
    assert client.post("/api/setup/join", json={"url": "nope", "key": "k"}).status_code == 400
    r = client.post("/api/setup/join", json={"url": "http://Other.local:7420", "key": "shared-key"})
    assert r.status_code == 200 and "http://Other.local:7420" in r.json()["peers"]


def test_setup_join_will_not_silently_replace_an_existing_cluster(client):
    # First join sets a cluster; a second, different one must not quietly overwrite the key.
    assert client.post("/api/setup/join", json={"url": "http://One.local:7420", "key": "k1"}).status_code == 200
    blocked = client.post("/api/setup/join", json={"url": "http://Two.local:7420", "key": "k2"})
    assert blocked.status_code == 409
    forced = client.post("/api/setup/join", json={"url": "http://Two.local:7420", "key": "k2", "replace": True})
    assert forced.status_code == 200


def _direct_args(text: str, start: int) -> str:
    """The argument list of a call starting at ``start``, with nested brackets blanked out."""
    i, depth, out = start, 1, []
    while depth and i < len(text):
        ch = text[i]
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(ch, 0)
        out.append(ch if depth == 1 else " ")
        i += 1
    return "".join(out)


def test_replace_children_never_gets_an_empty_slot():
    # element.replaceChildren(..., null) prints the word "null" on the page; el() skips empty
    # children but the browser's replaceChildren does not. Spread a filtered list instead.
    for script in [WEB / "app.js", *sorted((WEB / "views").glob("*.js"))]:
        text = script.read_text()
        for m in re.finditer(r"\.replaceChildren\(", text):
            args = _direct_args(text, m.end())
            line = text[:m.start()].count("\n") + 1
            assert not re.search(r"[:?]\s*null\b", args), f"{script.name}:{line} may print 'null'"


def test_hardware_stays_readable_while_it_is_being_re_read(tmp_path, monkeypatch):
    # The page polls the fast-link status while the hardware is re-read every 15 s; it must see
    # the last known hardware then, not an empty record ("This Mac does not report Thunderbolt").
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    seen, calls = [], []

    def detect():
        calls.append(1)
        if len(calls) > 1:
            seen.append(c.get("/api/fastlink/status").json()["generation"])
        return {"thunderbolt_generation": 5}
    monkeypatch.setattr(daemon, "detect_hardware", detect)
    c = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    c.get("/api/node")
    real = daemon.time.monotonic
    monkeypatch.setattr(daemon.time, "monotonic", lambda: real() + 100)  # now stale: re-read
    c.get("/api/node")
    assert seen == [5]


def test_the_add_a_mac_line_installs_and_joins_this_mac(client):
    r = client.get("/api/setup/key").json()
    assert r["join_line"].startswith("curl -fsSL ") and "| sh -s -- --join" in r["join_line"]
    assert r["url"] in r["join_line"] and r["key"] in r["join_line"]
    assert r["install_line"].endswith("/install.sh | sh")


def test_setup_state_says_whether_llama_cpp_is_here(client, monkeypatch):
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: None)
    assert client.get("/api/setup/state").json()["parts"]["llama_cpp"] is False
    monkeypatch.setattr(daemon.gguf, "find_server", lambda: "/x/llama-server")
    assert client.get("/api/setup/state").json()["parts"]["llama_cpp"] is True


def test_a_fast_link_step_opens_in_terminal_with_this_macs_orchard(client, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(daemon.subprocess, "run", lambda cmd, **kw: opened.append(cmd) or type("R", (), {"returncode": 0})())
    assert client.post("/api/fastlink/run", json={"step": "install"}).status_code == 200
    (cmd,) = opened
    assert cmd[:3] == ["open", "-a", "Terminal"]
    script = Path(cmd[3]).read_text()
    assert "rdma-unlock install" in script and "/cluster" in script
    assert client.post("/api/fastlink/run", json={"step": "rm -rf /"}).status_code == 400


def test_fast_link_steps_run_only_from_the_mac_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    other = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420",
                       client=("169.254.9.9", 5))
    assert other.post("/api/fastlink/run", json={"step": "install"}).status_code in (401, 403)
    assert other.post("/api/fastlink/xcode", json={}).status_code in (401, 403)


def test_the_fast_link_guide_is_served(client):
    r = client.get("/guide/fastlink")
    assert r.status_code == 200 and "Recovery" in r.text


def test_readings_count_as_installed_wherever_macmon_is(client, monkeypatch):
    monkeypatch.setattr(daemon.metrics, "find_macmon", lambda extra=None: "/opt/homebrew/bin/macmon")
    assert client.get("/api/setup/state").json()["parts"]["readings"] is True


def test_an_install_already_running_is_followed_not_started_twice(client, monkeypatch):
    import threading
    release = threading.Event()
    monkeypatch.setattr(daemon, "_install_engine", lambda which: release.wait(5) or True)
    first = client.post("/api/setup/engine-install", json={"which": "all"}).json()
    second = client.post("/api/setup/engine-install", json={"which": "all"}).json()
    tools = client.post("/api/tools/kits/install", json={"which": "all"}).json()
    release.set()
    assert second["already"] is True and second["job"]["id"] == first["job"]["id"] == tools["job"]["id"]


def test_from_this_mac_only_its_own_names_count(tmp_path, monkeypatch):
    # An attacker's .local name pointed at 127.0.0.1, or Docker's host proxy (a private address
    # arriving from 127.0.0.1), must not pass as "this Mac".
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    app = daemon.create_app(engine=FakeEngine(), self_url="http://Mini.local:7420")
    for base, ok in (("http://127.0.0.1:7420", True), ("http://localhost:7420", True), ("http://mini.local:7420", True),
                     ("http://evil.local:7420", False), ("http://192.168.65.254:7420", False)):
        c = TestClient(app, base_url=base, client=("127.0.0.1", 5))
        assert (c.get("/api/setup/key").status_code == 200) is ok, base


def test_a_paired_device_cannot_add_a_mac(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon.devices, "check", lambda token: True)
    phone = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://100.100.1.2:7420", client=("100.100.1.9", 5))
    phone.cookies.set(daemon.devices.COOKIE, "t")
    assert phone.post("/api/peers", json={"url": "http://100.100.1.9:7420"}).status_code == 403
    assert phone.get("/api/node").status_code == 200  # the phone still works for everything else


def test_the_app_icon_is_served_and_linked(client):
    assert client.get("/icons/icon.svg").headers["content-type"].startswith("image/svg+xml")
    for size in (16, 32, 180, 512):
        reply = client.get(f"/icons/icon-{size}.png")
        assert reply.status_code == 200 and reply.headers["content-type"] == "image/png", size
    for bad in ("/icons/nothing.png", "/icons/..%2findex.html", "/icons/icon.js"):
        assert client.get(bad).status_code == 404, bad
    shell = (WEB / "index.html").read_text()
    assert 'rel="icon"' in shell and 'rel="apple-touch-icon"' in shell


def test_the_page_has_the_update_switch_and_measures_the_cable_not_only_the_menu_bar():
    settings = (WEB / "views" / "settings.js").read_text()
    assert '"/api/update"' in settings and '"/api/update/now"' in settings
    assert "Install new versions by itself" in settings
    assert '"/api/link/measure"' in (WEB / "views" / "macs.js").read_text()


def test_a_cable_with_no_network_is_fixed_in_terminal_and_only_what_is_missing(client, monkeypatch):
    from orchard.node import interfaces
    opened = []
    monkeypatch.setattr(daemon.subprocess, "run", lambda cmd, **kw: opened.append(cmd) or type("R", (), {"returncode": 0})())
    monkeypatch.setattr(interfaces, "current_ports_without_network", lambda: [])
    assert client.post("/api/cable/fix", json={}).json() == {"opened": False}
    assert opened == []
    monkeypatch.setattr(interfaces, "current_ports_without_network", lambda: [("1", "en2", None)])
    assert client.post("/api/cable/fix", json={}).json() == {"opened": True, "ports": ["1"]}
    (cmd,) = opened
    assert cmd[:3] == ["open", "-a", "Terminal"]
    assert "-createnetworkservice 'Thunderbolt 1' en2" in Path(cmd[3]).read_text()


def test_the_cable_fix_runs_only_from_the_mac_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    other = TestClient(daemon.create_app(engine=FakeEngine()), base_url="http://127.0.0.1:7420",
                       client=("169.254.9.9", 5))
    assert other.post("/api/cable/fix", json={}).status_code in (401, 403)
