import json
import sys
from pathlib import Path

import pytest

from orchard import cli
from orchard.store import scanner
from tests.test_scanner import make_hf_snapshot, make_mlx_model


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    return home


def test_store_init_creates_store_and_remembers_it(home, tmp_path, capsys):
    root = tmp_path / "Models"
    assert cli.main(["store", "init", str(root)]) == 0
    assert (root / scanner.MARKER).exists()
    config = json.loads((tmp_path / "config" / "config.json").read_text())
    assert config["stores"] == [str(root)]
    # A second init must not register the folder twice.
    assert cli.main(["store", "init", str(root)]) == 0
    config = json.loads((tmp_path / "config" / "config.json").read_text())
    assert config["stores"] == [str(root)]


def test_store_init_on_missing_drive_fails_cleanly(home, tmp_path, capsys):
    assert cli.main(["store", "init", str(tmp_path / "Gone" / "Models")]) == 1
    assert "does not exist" in capsys.readouterr().err
    assert not (tmp_path / "config" / "config.json").exists()


def test_scan_json_reports_stores_and_other_tools(home, tmp_path, capsys):
    root = tmp_path / "Models"
    cli.main(["store", "init", str(root)])
    make_mlx_model(root / "models" / "org" / "in-store")
    make_hf_snapshot(home / ".cache" / "huggingface" / "hub", "org/in-cache", "d" * 40)
    capsys.readouterr()

    assert cli.main(["scan", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    (store,) = out["stores"]
    assert store["status"] == "online"
    assert store["models"][0]["name"] == "org/in-store"
    assert store["models"][0]["path"] == str(root / "models" / "org" / "in-store")
    (foreign,) = out["foreign"]
    assert foreign["name"] == "org/in-cache"
    assert foreign["source"] == "hf-cache"
    assert foreign["usable"] is True


def test_scan_text_shows_offline_store_and_empty_result(home, tmp_path, capsys):
    root = tmp_path / "Models"
    cli.main(["store", "init", str(root)])
    root.rename(tmp_path / "Unplugged")
    capsys.readouterr()

    assert cli.main(["scan"]) == 0
    out = capsys.readouterr().out
    assert "offline" in out
    assert "No models found" in out


def test_scan_text_lists_model_with_size_and_reason(home, tmp_path, capsys):
    lm = home / ".lmstudio" / "models" / "pub" / "Some-GGUF"
    lm.mkdir(parents=True)
    (lm / "m.gguf").write_bytes(b"\0" * 2_500_000)
    assert cli.main(["scan"]) == 0
    out = capsys.readouterr().out
    assert "pub/Some-GGUF" in out
    assert "2.5 MB" in out
    assert "GGUF" in out


def test_settings_file_is_private(home, tmp_path):
    from orchard import config
    config.cluster_token()
    mode = (tmp_path / "config" / "config.json").stat().st_mode & 0o777
    assert mode == 0o600


def test_key_prints_cluster_key(home, capsys):
    from orchard import config
    assert cli.main(["key"]) == 0
    assert capsys.readouterr().out.strip() == config.cluster_token()


def test_join_copies_key_adds_peer_and_registers_back(home, monkeypatch, capsys):
    from orchard import config
    calls = []

    class Reply:
        status_code = 200
        def raise_for_status(self):
            pass

    def fake_post(url, json, headers, timeout):
        calls.append((url, json, headers))
        return Reply()

    monkeypatch.setattr(cli.httpx, "post", fake_post)
    monkeypatch.setattr(cli, "local_url", lambda port: "http://This-Mac.local:7420")
    monkeypatch.setattr(cli, "route_url", lambda url: (url, url.split("//", 1)[1]))
    assert cli.main(["join", "http://Other-Mac.local:7420/", "secret-key"]) == 0
    assert config.cluster_token() == "secret-key"
    assert config.load()["peers"] == ["http://Other-Mac.local:7420"]
    (url, body, headers) = calls[0]
    assert url == "http://Other-Mac.local:7420/api/peers"
    assert body == {"url": "http://This-Mac.local:7420"}
    assert headers["Authorization"] == "Bearer secret-key"
    assert headers["Host"] == "Other-Mac.local:7420"


def test_join_reports_unreachable_mac(home, monkeypatch, capsys):
    import httpx

    def fake_post(url, json, headers, timeout):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(cli.httpx, "post", fake_post)
    monkeypatch.setattr(cli, "local_url", lambda port: "http://This-Mac.local:7420")
    monkeypatch.setattr(cli, "route_url", lambda url: (url, url.split("//", 1)[1]))
    assert cli.main(["join", "http://Gone.local:7420", "k"]) == 1
    assert "could not reach" in capsys.readouterr().err


def test_serve_hosts_default_is_this_mac_only():
    assert cli.serve_hosts(thunderbolt=False, thunderbolt_addresses=["169.254.1.2"]) == ["127.0.0.1"]


def test_serve_hosts_thunderbolt_adds_cable_addresses_only():
    assert cli.serve_hosts(thunderbolt=True, thunderbolt_addresses=["169.254.1.2"]) == [
        "127.0.0.1", "169.254.1.2"]


def test_serve_hosts_thunderbolt_without_cable_listens_locally():
    assert cli.serve_hosts(thunderbolt=True, thunderbolt_addresses=[]) == ["127.0.0.1"]


def test_addresses_changed_detects_replug():
    assert cli.addresses_changed(["127.0.0.1", "169.254.1.2"], ["169.254.9.9"]) is True
    assert cli.addresses_changed(["127.0.0.1", "169.254.1.2"], []) is True
    assert cli.addresses_changed(["127.0.0.1"], ["169.254.1.2"]) is True
    assert cli.addresses_changed(["127.0.0.1", "169.254.1.2"], ["169.254.1.2"]) is False
    assert cli.addresses_changed(["127.0.0.1"], []) is False


def test_service_install_uses_this_environments_orchard(home, monkeypatch, capsys):
    from orchard.daemon import service
    seen = {}
    monkeypatch.setattr(service, "install", lambda program: seen.setdefault("program", program) or "/p.plist")
    assert cli.main(["service", "install"]) == 0
    assert seen["program"].name == "cluster"
    assert seen["program"].parent == Path(sys.executable).parent
    assert "Allow" in capsys.readouterr().out


def test_service_uninstall_when_not_installed(home, monkeypatch, capsys):
    from orchard.daemon import service
    monkeypatch.setattr(service, "uninstall", lambda: False)
    assert cli.main(["service", "uninstall"]) == 0
    assert "not installed" in capsys.readouterr().out


def test_engine_install_builds_both_engines(home, tmp_path, monkeypatch, capsys):
    from orchard.engines import gguf
    from orchard.node import metrics
    from orchard.tools import kits

    # Only the two engines are under test: the extras ("all" adds them) would download for real
    # (the tool kits hold the real subprocess.run), which made this test slow and flaky.
    monkeypatch.setattr(metrics, "install_macmon", lambda engines: engines / "macmon")
    monkeypatch.setattr(gguf, "find_server", lambda: "/usr/local/bin/llama-server")
    monkeypatch.setattr(kits, "install_missing", lambda **kw: [])
    ran = []
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or type("R", (), {"returncode": 0})())
    assert cli.main(["engine", "install", "all"]) == 0
    flat = [" ".join(c) for c in ran]
    assert any("omlx[audio] @ https://offivelle.com/cluster/parts/omlx-0.7.3-py3-none-any.whl#sha256=" in f for f in flat)
    assert any("mflux==0.24.0" in f for f in flat)
    assert all(str(tmp_path / "config" / "engines") in f for f in flat)


def test_uninstall_removes_only_what_orchard_created(home, tmp_path, monkeypatch, capsys):
    from orchard.daemon import service
    monkeypatch.setattr(service, "uninstall", lambda: True)
    engines = tmp_path / "config" / "engines" / "omlx"
    engines.mkdir(parents=True)
    helper = home / ".omlx" / "bin" / "omlx-cluster-python"
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/sh")
    other = home / ".omlx" / "settings.json"
    other.write_text("{}")  # belongs to a separate oMLX install: keep it
    models = tmp_path / "Models"
    cli.main(["store", "init", str(models)])
    assert cli.main(["uninstall"]) == 0
    assert not engines.exists() and not helper.exists() and other.exists()
    assert models.exists()  # models are kept unless asked
    assert "kept" in capsys.readouterr().out


def _setup(monkeypatch, tmp_path, *extra):
    import argparse
    from orchard import cli
    from orchard.daemon import service
    seen = {"engines": [], "joined": None, "opened": []}
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(cli, "install_engine", lambda which: seen["engines"].append(which) or True)
    monkeypatch.setattr(service, "install", lambda program: None)
    monkeypatch.setattr(cli, "wait_for_service", lambda port: True)
    monkeypatch.setattr(cli, "cmd_join", lambda a: seen.__setitem__("joined", (a.url, a.key)) or 0)
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: seen["opened"].append(cmd))
    args = cli.build_parser().parse_args(["setup", "--models-folder", str(tmp_path / "Models"), *extra])
    return cli.cmd_setup(args), seen


def _setup_without_folder(monkeypatch, tmp_path, stores):
    from orchard import config
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    for folder in stores:
        folder.mkdir(parents=True)
        config.add_store(folder)
    from orchard import cli
    from orchard.daemon import service
    monkeypatch.setattr(cli, "install_engine", lambda which: True)
    monkeypatch.setattr(service, "install", lambda program: None)
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: None)
    return cli.cmd_setup(cli.build_parser().parse_args(["setup"])), config.load()["stores"]


def test_setup_again_keeps_the_models_folder_the_mac_already_has(monkeypatch, tmp_path):
    big = tmp_path / "BigDrive" / "Models"
    code, stores = _setup_without_folder(monkeypatch, tmp_path, [big])
    assert code == 0 and stores == [str(big)]
    assert not (tmp_path / "home" / "Models").exists()


def test_setup_on_a_new_mac_keeps_models_in_the_home_folder(monkeypatch, tmp_path):
    code, stores = _setup_without_folder(monkeypatch, tmp_path, [])
    home_models = (tmp_path / "home" / "Models").resolve()
    assert code == 0 and stores == [str(home_models)] and home_models.is_dir()


def test_setup_installs_everything_and_opens_set_up(monkeypatch, tmp_path):
    code, seen = _setup(monkeypatch, tmp_path)
    assert code == 0 and seen["engines"] == ["all"] and seen["joined"] is None
    assert seen["opened"][-1] == ["open", "http://127.0.0.1:7420/#/setup"]


def test_setup_can_join_the_first_mac_in_the_same_step(monkeypatch, tmp_path):
    code, seen = _setup(monkeypatch, tmp_path, "--join", "http://Mini.local:7420", "--key", "k123")
    assert code == 0 and seen["joined"] == ("http://Mini.local:7420", "k123")


def test_install_everything_includes_llama_cpp(monkeypatch, tmp_path):
    from orchard import cli
    from orchard.engines import gguf
    from orchard.node import metrics
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    got = []
    monkeypatch.setattr(metrics, "install_macmon", lambda d: None)
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: type("R", (), {"returncode": 0})())
    monkeypatch.setattr(gguf, "find_server", lambda: None)
    monkeypatch.setattr(gguf, "install", lambda progress=None, transport=None: got.append(1) or "/x")
    assert cli.install_engine("all") is True and got == [1]
    # A failed llama.cpp download does not fail the install: GGUF is an extra.
    monkeypatch.setattr(gguf, "install", lambda progress=None, transport=None: (_ for _ in ()).throw(RuntimeError("offline")))
    assert cli.install_engine("all") is True


def test_engine_downloads_wait_longer_and_try_twice(monkeypatch, tmp_path):
    # A 30-second download limit failed a real update on a slow line (a 39 MB package).
    from orchard.node import metrics
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("UV_HTTP_TIMEOUT", raising=False)
    monkeypatch.setattr(metrics, "install_macmon", lambda d: None)
    runs = []

    def run(cmd, **kw):
        runs.append((cmd, (kw.get("env") or {}).get("UV_HTTP_TIMEOUT")))
        failed_once = sum(1 for c, _ in runs if "pip" in c) == 1
        return type("R", (), {"returncode": 1 if "pip" in cmd and failed_once else 0})()

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.install_engine("text") is True
    pips = [r for r in runs if "pip" in r[0]]
    assert len(pips) == 2 and all(timeout == "300" for _, timeout in runs)


def test_the_chat_engine_installs_from_served_wheels_without_git_or_a_compiler(monkeypatch, tmp_path):
    # A Mac without Apple's developer tools has no git and no compiler: omlx's git pieces and
    # the two source-only packages come as ready wheels from the release's parts/ folder.
    from orchard.engines import parts
    from orchard.node import metrics
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ORCHARD_SITE", "https://example.test/cluster")
    monkeypatch.setattr(metrics, "install_macmon", lambda d: None)
    pips = []

    def run(cmd, **kw):
        if "pip" in cmd:
            override = Path(cmd[cmd.index("--override") + 1])
            pips.append((cmd, override.read_text()))
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.install_engine("text") is True
    cmd, overrides = pips[0]
    assert cmd[-1] == f"omlx[audio] @ https://example.test/cluster/parts/{parts.TEXT_ENGINE}#sha256={parts.WHEELS[parts.TEXT_ENGINE]}"
    assert "git+" not in " ".join(cmd) + overrides
    for name in ("mlx-lm @", "mlx-vlm @", "mlx-audio[sts,stt,tts] @", "mlx-embeddings @", "webrtcvad @", "docopt @"):
        assert name + " https://example.test/cluster/parts/" in overrides
    assert overrides.count("#sha256=") == 6
    assert set(parts.STANDS_IN.values()) | {parts.TEXT_ENGINE} == set(parts.WHEELS)


def test_setup_still_starts_the_service_and_menu_when_an_engine_fails(monkeypatch, tmp_path, capsys):
    from orchard.daemon import service
    started, opened = [], []
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(cli, "install_engine", lambda which: False)
    monkeypatch.setattr(service, "install", lambda program: started.append(program))
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: opened.append(cmd))
    args = cli.build_parser().parse_args(["setup", "--models-folder", str(tmp_path / "Models")])
    assert cli.cmd_setup(args) == 1  # honest about it...
    assert started and opened[-1] == ["open", "http://127.0.0.1:7420/#/setup"]  # ...but running, with a retry button
    assert "Set up" in capsys.readouterr().err


def test_setup_moves_old_folders_before_anything_else(monkeypatch, tmp_path):
    from orchard import config
    from orchard.daemon import service
    order = []
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "move_old_folders", lambda: order.append("move"))
    monkeypatch.setattr(cli, "install_engine", lambda which: order.append("engines") or True)
    monkeypatch.setattr(service, "install", lambda program: order.append("service"))
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: None)
    cli.cmd_setup(cli.build_parser().parse_args(["setup", "--models-folder", str(tmp_path / "Models")]))
    assert order == ["move", "engines", "service"]


def test_menubar_installs_the_app_the_release_ships_without_building(home, tmp_path, monkeypatch):
    # People's Macs have no compiler: the release carries the app ready built.
    from orchard.daemon import service
    shipped = tmp_path / "pkg" / "Offivelle Cluster.app"
    (shipped / "Contents" / "MacOS").mkdir(parents=True)
    (shipped / "Contents" / "MacOS" / "OffivelleClusterMenu").write_text("binary")
    monkeypatch.setattr(cli, "prebuilt_menu_app", lambda: shipped)
    ran, menus = [], []
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or type("R", (), {"returncode": 1})())
    monkeypatch.setattr(service, "install_menu", lambda app: menus.append(app))
    assert cli.main(["menubar"]) == 0
    target = home / "Applications" / "Offivelle Cluster.app"
    assert (target / "Contents" / "MacOS" / "OffivelleClusterMenu").read_text() == "binary"
    assert menus == [target]
    assert not any("build.sh" in " ".join(map(str, c)) for c in ran)
