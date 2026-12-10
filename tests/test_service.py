import plistlib
from pathlib import Path

from orchard.daemon import service


def test_plist_runs_the_service_at_login_and_keeps_it_alive(tmp_path):
    data = plistlib.loads(service.plist_bytes(Path("/x/.venv/bin/orchard"), tmp_path / "logs"))
    assert data["Label"] == service.LABEL
    assert data["ProgramArguments"] == ["/x/.venv/bin/orchard", "serve", "--thunderbolt"]
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] is True
    assert data["StandardOutPath"] == str(tmp_path / "logs" / "serve.log")
    assert data["StandardErrorPath"] == str(tmp_path / "logs" / "serve.log")
    assert data["ProcessType"] == "Interactive"


def test_plist_never_runs_as_root(tmp_path):
    data = plistlib.loads(service.plist_bytes(Path("/x/orchard"), tmp_path))
    assert "UserName" not in data
    assert "GroupName" not in data


def test_install_writes_plist_and_starts_it(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_launchctl", lambda *args: calls.append(args) or (0, ""))
    agents = tmp_path / "LaunchAgents"
    path = service.install(Path("/x/orchard"), agents_dir=agents, logs_dir=tmp_path / "logs", uid=501)
    assert path == agents / f"{service.LABEL}.plist"
    assert plistlib.loads(path.read_bytes())["Label"] == service.LABEL
    assert calls[-1] == ("bootstrap", "gui/501", str(path))
    assert (tmp_path / "logs").is_dir()


def test_install_replaces_a_running_copy_first(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    monkeypatch.setattr(service, "_launchctl", lambda *args: calls.append(args) or (0, ""))
    agents = tmp_path / "LaunchAgents"
    service.install(Path("/x/orchard"), agents_dir=agents, logs_dir=tmp_path, uid=501)
    service.install(Path("/x/orchard"), agents_dir=agents, logs_dir=tmp_path, uid=501)
    assert ("bootout", f"gui/501/{service.LABEL}") in calls


def test_uninstall_stops_and_removes(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_launchctl", lambda *args: calls.append(args) or (0, ""))
    agents = tmp_path / "LaunchAgents"
    path = service.install(Path("/x/orchard"), agents_dir=agents, logs_dir=tmp_path, uid=501)
    assert service.uninstall(agents_dir=agents, uid=501) is True
    assert not path.exists()
    assert calls[-1] == ("bootout", f"gui/501/{service.LABEL}")
    assert service.uninstall(agents_dir=agents, uid=501) is False


def test_replacing_waits_for_the_old_copy_to_unload_and_retries_the_start(tmp_path, monkeypatch):
    # Found on the Studio: launchd unloads the old copy a moment after bootout returns, and a
    # bootstrap in that moment fails with "5: Input/output error", leaving Orchard stopped.
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / f"{service.LABEL}.plist").write_bytes(b"old")
    answers = {"print": [(0, "loaded"), (0, "loaded"), (113, "not found")],
               "bootstrap": [(5, "Bootstrap failed: 5: Input/output error"), (0, "")]}
    calls = []

    def launchctl(*args):
        calls.append(args[0])
        queue = answers.get(args[0])
        return queue.pop(0) if queue else (0, "")

    monkeypatch.setattr(service, "_launchctl", launchctl)
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    service.install(Path("/bin/orchard"), agents_dir=tmp_path / "agents", logs_dir=tmp_path / "logs", uid=501)
    assert calls == ["bootout", "print", "print", "print", "bootstrap", "bootstrap"]


def test_the_service_can_find_uv_homebrew_and_docker():
    import plistlib
    from pathlib import Path as P

    from orchard.daemon import service as svc
    data = plistlib.loads(svc.plist_bytes(P("/x/orchard"), P("/tmp/logs")))
    path = data["EnvironmentVariables"]["PATH"].split(":")
    assert str(P.home() / ".local" / "bin") in path and "/opt/homebrew/bin" in path and "/usr/bin" in path


def test_uv_is_found_outside_path(tmp_path, monkeypatch):
    from orchard import config
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    (tmp_path / ".local" / "bin" / "uv").write_text("")
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: tmp_path))
    assert config.uv_binary() == str(tmp_path / ".local" / "bin" / "uv")


def test_the_menu_bar_app_starts_at_login_and_quit_means_quit(tmp_path, monkeypatch):
    import plistlib
    calls = []
    monkeypatch.setattr(service, "_launchctl", lambda *args: calls.append(args) or (0, ""))
    app = Path("/Users/x/Applications/Offivelle Cluster.app")
    path = service.install_menu(app, agents_dir=tmp_path / "agents", uid=501)
    data = plistlib.loads(path.read_bytes())
    assert data["Label"] == service.MENU_LABEL == "com.offivelle.cluster.menu"
    assert data["ProgramArguments"] == ["/usr/bin/open", "-a", str(app)]
    assert data["RunAtLoad"] is True and "KeepAlive" not in data  # Quit in the menu is not undone
    assert ("bootstrap", "gui/501", str(path)) in calls
    assert service.uninstall_menu(agents_dir=tmp_path / "agents", uid=501) is True and not path.exists()
