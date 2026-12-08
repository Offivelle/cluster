from pathlib import Path

from orchard.node import rdma_unlock as ru


def test_kext_signing_read_from_csrutil():
    assert ru.kext_signing_disabled("System Integrity Protection status: enabled.\n\tKext Signing: disabled")
    assert not ru.kext_signing_disabled("Kext Signing: enabled")
    assert not ru.kext_signing_disabled("")


def test_kit_present_matches_this_build(tmp_path):
    (tmp_path / "Kernel_Debug_Kit_27.2_build_26B123.dmg").write_text("")
    assert ru.kit_present(tmp_path, "26B123")
    assert not ru.kit_present(tmp_path, "26B999")
    assert not ru.kit_present(tmp_path, "")


def test_manifest_means_installed(tmp_path):
    assert not ru.manifest_present(tmp_path)
    (tmp_path / "rdma-unlock.json").write_text("{}")
    assert ru.manifest_present(tmp_path)


def test_stage_not_needed_on_thunderbolt_5(tmp_path):
    s = ru.steps(generation=5, active=False, csrutil_status="", config_dir=tmp_path,
                 downloads=tmp_path, build="26B123", helper_built=False, xcode=True)
    assert s["applicable"] is False and s["stage"] == "not_needed"


def test_stage_ready_then_installed_then_active(tmp_path):
    base = dict(generation=4, csrutil_status="Kext Signing: disabled", config_dir=tmp_path,
                downloads=tmp_path, build="26B123", helper_built=True, xcode=True)
    assert ru.steps(active=False, **base)["stage"] == "ready_to_set_up"
    (tmp_path / "rdma-unlock.json").write_text("{}")
    assert ru.steps(active=False, **base)["stage"] == "installed_waiting"
    assert ru.steps(active=True, **base)["stage"] == "active"


def test_parts_report_each_prerequisite(tmp_path):
    (tmp_path / "Kernel_Debug_Kit_27.2_build_26B123.dmg").write_text("")
    s = ru.steps(generation=4, active=False, csrutil_status="Kext Signing: disabled",
                 config_dir=tmp_path, downloads=tmp_path, build="26B123", helper_built=True, xcode=True)
    assert s["parts"] == {"kit": True, "xcode": True, "security_lowered": True,
                          "helper_built": True, "installed": False, "active": False}


KIT = "Kernel_Debug_Kit_27.2_build_26B123.dmg"


def _cli_calls(monkeypatch, action, built=True, tmp=None, kit=True, fail=()):
    import argparse
    from orchard import cli
    calls = []
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or type(
        "R", (), {"returncode": 1 if any(f in " ".join(map(str, cmd)) for f in fail) else 0})())
    monkeypatch.setattr(cli.Path, "is_file", lambda self: built or not self.name == "rdma_helper_cmd")
    monkeypatch.setattr(cli.Path, "is_dir", lambda self: built or not self.name.endswith(".kext"))
    monkeypatch.setattr(ru, "kit_file", lambda downloads, build: Path("/Users/x/Downloads") / KIT if kit else None)
    monkeypatch.setattr(ru, "_run", lambda *a, **k: "26B123")
    code = cli.cmd_rdma_unlock(argparse.Namespace(action=action, resign=False))
    return calls, code


def test_install_checks_with_the_kit_from_downloads_then_installs(monkeypatch):
    calls, code = _cli_calls(monkeypatch, "install")
    assert code == 0
    check, install = calls[-2], calls[-1]
    assert check[1].endswith("rdma_dryrun.sh") and check[2].endswith(KIT)
    # The Apple-signed copy is silently left out of the added-extensions collection (found on
    # the Studio), so the command always signs Apple's driver locally.
    assert install[1].endswith("rdma_install.sh") and install[-1] == "--resign"


def test_install_stops_before_changing_anything_when_the_check_fails(monkeypatch):
    calls, code = _cli_calls(monkeypatch, "install", fail=("rdma_dryrun.sh",))
    assert code == 1 and not [c for c in calls if "rdma_install.sh" in " ".join(map(str, c))]


def test_install_builds_the_helper_first_when_needed(monkeypatch):
    calls, code = _cli_calls(monkeypatch, "install", built=False)
    assert code == 0 and calls[0][-1].endswith("rdma-unlock/build.sh")


def test_check_without_the_kit_says_where_to_get_it(monkeypatch, capsys):
    calls, code = _cli_calls(monkeypatch, "check", kit=False)
    assert code == 1 and not calls
    assert "developer.apple.com" in capsys.readouterr().err


def test_the_kit_for_this_exact_build_is_found(tmp_path):
    (tmp_path / "Kernel_Debug_Kit_27.1_build_26A100.dmg").write_text("")
    (tmp_path / KIT).write_text("")
    assert ru.kit_file(tmp_path, "26B123") == tmp_path / KIT
    assert ru.kit_file(tmp_path, "26C1") is None


def test_activate_installs_the_allocator_on_unused_ports(monkeypatch):
    calls, _ = _cli_calls(monkeypatch, "activate")
    assert calls[-1][0] == "sudo" and calls[-1][1].endswith("rdma_helper_cmd") and calls[-1][2] == "install-unused"


def test_activate_builds_the_command_tool_first_if_needed(monkeypatch):
    calls, _ = _cli_calls(monkeypatch, "activate", built=False)
    assert calls[0][0] == "clang" and calls[-1][2] == "install-unused"
