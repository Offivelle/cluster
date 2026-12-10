"""The public name is Offivelle Cluster; Macs set up while it was called Orchard keep working."""
import plistlib
import tomllib
from pathlib import Path

from orchard import config
from orchard.daemon import service

REPO = Path(__file__).resolve().parents[1]


def test_a_new_mac_keeps_its_settings_in_an_offivelle_cluster_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHARD_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert config.config_dir() == tmp_path / "Library" / "Application Support" / "Offivelle Cluster"


def test_a_mac_set_up_as_orchard_keeps_using_its_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHARD_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    old = tmp_path / "Library" / "Application Support" / "Orchard"
    old.mkdir(parents=True)
    assert config.config_dir() == old  # its engines' folders hold their own full paths: never moved


def test_the_service_has_the_new_name_and_replaces_the_old_one(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_launchctl", lambda *args: calls.append(args) or (0, ""))
    agents = tmp_path / "LaunchAgents"
    agents.mkdir()
    old = agents / f"{service.OLD_LABEL}.plist"
    old.write_bytes(b"old")
    path = service.install(Path("/x/cluster"), agents_dir=agents, logs_dir=tmp_path / "logs", uid=501)
    assert service.LABEL == "com.offivelle.cluster"
    assert ("bootout", f"gui/501/{service.OLD_LABEL}") in calls and not old.exists()
    assert plistlib.loads(path.read_bytes())["ProgramArguments"][0] == "/x/cluster"


def test_the_package_and_commands_carry_the_new_name():
    project = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]
    assert project["name"] == "offivelle-cluster"
    assert project["scripts"] == {"cluster": "orchard.cli:main"}  # no "orchard" command for people to trip on
    assert project["license"] == "AGPL-3.0-only"


def test_what_people_see_says_offivelle_cluster():
    web = REPO / "src" / "orchard" / "web"
    assert "<title>Offivelle Cluster</title>" in (web / "index.html").read_text()
    for page in [web / "index.html", web / "app.js", *sorted((web / "views").glob("*.js"))]:
        assert "Orchard" not in page.read_text().replace("X-Orchard-", ""), page.name  # a header name, not shown
    build = (REPO / "menubar" / "build.sh").read_text()
    assert "Offivelle Cluster.app" in build and "Orchard" not in build


def test_cluster_version_names_the_app(capsys):
    import pytest

    from orchard import __version__, cli
    with pytest.raises(SystemExit) as done:
        cli.main(["--version"])
    assert done.value.code == 0
    assert capsys.readouterr().out.strip() == f"Offivelle Cluster {__version__}"


def test_setup_moves_an_orchard_folder_to_the_new_name_and_old_paths_still_work(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHARD_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    support, logs = tmp_path / "Library" / "Application Support", tmp_path / "Library" / "Logs"
    (support / "Orchard" / "engines" / "omlx" / "bin").mkdir(parents=True)
    (support / "Orchard" / "config.json").write_text("{}")
    (logs / "Orchard").mkdir(parents=True)
    (logs / "Orchard" / "serve.log").write_text("old log")

    config.move_old_folders()

    new = support / "Offivelle Cluster"
    assert config.config_dir() == new and (new / "config.json").read_text() == "{}"
    # The engines' own files name their full old path: the old name stays as a link to the new folder.
    assert (support / "Orchard").is_symlink() and (support / "Orchard" / "engines" / "omlx" / "bin").is_dir()
    assert service.default_logs_dir() == logs / "Offivelle Cluster"
    assert (logs / "Offivelle Cluster" / "serve.log").read_text() == "old log"
    config.move_old_folders()  # again: nothing to do, nothing breaks
    assert config.config_dir() == new


def test_moving_leaves_a_mac_alone_when_both_folders_exist_or_a_folder_is_chosen(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    support = tmp_path / "Library" / "Application Support"
    (support / "Orchard").mkdir(parents=True)
    (support / "Offivelle Cluster").mkdir()
    monkeypatch.delenv("ORCHARD_CONFIG_DIR", raising=False)
    config.move_old_folders()
    assert (support / "Orchard").is_dir() and not (support / "Orchard").is_symlink()
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "chosen"))
    (support / "Offivelle Cluster").rmdir()
    config.move_old_folders()
    assert not (support / "Offivelle Cluster").exists()
