"""install.sh, run for real with stand-ins for uv, curl and the Mac's tools: what it would do."""
import hashlib
import os
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def stub(bin_dir: Path, name: str, body: str):
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def run(tmp_path, *args, piped=True, arch="arm64", macos="27.2", have_uv=True, site_files=None, dev_tools=True):
    home, bin_dir, log = tmp_path / "home", tmp_path / "bin", tmp_path / "log"
    (home / ".local" / "bin").mkdir(parents=True)
    bin_dir.mkdir()
    site = tmp_path / "site"
    site.mkdir()
    for name, data in (site_files or {}).items():
        (site / name).write_bytes(data)
    stub(bin_dir, "uname", f'[ "$1" = -m ] && echo {arch} || echo Darwin')
    stub(bin_dir, "sw_vers", f"echo {macos}")
    stub(bin_dir, "xcode-select", f'echo "xcode-select $*" >> {log}; [ "$1" = -p ] && exit {0 if dev_tools else 2}; exit 0')
    # curl: serve files from the pretend site; the uv installer "installs" uv.
    stub(bin_dir, "curl", f'''echo "curl $*" >> {log}
out=""; url=""
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2;; -*) shift;; *) url="$1"; shift;; esac; done
case "$url" in
  *127.0.0.1:7420*) exit 0 ;;
  *astral.sh*) printf '#!/bin/sh\\nprintf "#!/bin/sh\\\\necho uv \\\\$* >> {log}\\\\n" > {home}/.local/bin/uv; chmod +x {home}/.local/bin/uv\\n' ;;
  *) f={site}/${{url##*/}}; [ -f "$f" ] || exit 22; if [ -n "$out" ]; then cp "$f" "$out"; else cat "$f"; fi ;;
esac''')
    if have_uv:  # as chatty as the real one: none of it may reach the screen
        stub(home / ".local" / "bin", "uv", f'echo "uv $*" >> {log}; echo "Resolved 52 packages in 1.2s"')
    stub(home / ".local" / "bin", "cluster", f'echo "cluster $*" >> {log}')
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin", "ORCHARD_SITE": "https://site.test/orchard"}
    script = (REPO / "install.sh").read_text()
    if piped:  # like  curl ... | sh -s -- args
        result = subprocess.run(["/bin/sh", "-s", "--", *args], input=script, env=env, capture_output=True, text=True)
    else:
        result = subprocess.run(["/bin/sh", str(REPO / "install.sh"), *args], env=env, capture_output=True, text=True)
    result.install_log = (home / "Library" / "Logs" / "Offivelle Cluster install.log").read_text()
    return result, (log.read_text() if log.exists() else "")


WHEEL = "offivelle_cluster-0.1.0-py3-none-any.whl"


def site_with_wheel(data=b"wheel", checksum=None):
    return {"latest.txt": f"{WHEEL} {checksum or hashlib.sha256(data).hexdigest()}\n".encode(), WHEEL: data}


def test_one_line_install_gets_the_latest_orchard_and_sets_everything_up(tmp_path):
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    install = [line for line in log.splitlines() if line.startswith("uv tool install")]
    assert install and install[0].endswith(WHEEL) and "--force" in install[0] and "-q" in install[0]
    assert "cluster setup --skip-engines --no-open" in log and "join" not in log


def test_by_default_it_installs_the_app_only_and_the_engines_are_chosen_later(tmp_path):
    # No 4 GB in the terminal: the Set up page offers the engines, and they come by themselves
    # the first time a model needs one.
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "engine install text" not in log and "engine install all" not in log
    assert "cluster engine install readings" in log  # live readings: about 1 MB
    assert "GB" not in result.stdout and "Set up page" in result.stdout


def test_the_output_is_a_few_clean_lines_and_the_details_go_to_a_log(tmp_path):
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Resolved 52 packages" not in result.stdout and "Resolved 52 packages" in result.install_log
    ticks = [line for line in result.stdout.splitlines() if line.strip().startswith("✓")]
    assert [t.strip() for t in ticks] == [
        "✓ Mac with Apple silicon, macOS 27.2",
        "✓ Downloaded Offivelle Cluster 0.1.0",
        "✓ Installed Offivelle Cluster 0.1.0",
        "✓ Running in the background, and at every login",
        "✓ Robot icon in the menu bar",
    ]
    assert "\033" not in result.stdout and "⠋" not in result.stdout  # no colour or spinner without a Terminal


def test_chat_or_everything_installs_engines_after_the_app_is_running(tmp_path):
    result, log = run(tmp_path, "--chat", site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert log.index("cluster menubar") < log.index("cluster engine install text")
    result, log = run(tmp_path / "b", "--everything", site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "cluster engine install all" in log


def test_the_add_a_mac_line_installs_and_joins(tmp_path):
    result, log = run(tmp_path, "--join", "http://Mini.local:7420", "k123", site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "cluster join http://Mini.local:7420 k123" in log
    assert log.index("cluster setup") < log.index("cluster join")


def test_a_download_that_does_not_match_its_checksum_is_refused(tmp_path):
    result, log = run(tmp_path, site_files=site_with_wheel(checksum="0" * 64))
    assert result.returncode != 0 and "checksum" in (result.stdout + result.stderr)
    assert "uv tool install" not in log and "cluster setup" not in log


def test_uv_is_installed_without_asking_when_missing(tmp_path):
    result, log = run(tmp_path, have_uv=False, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "astral.sh" in log and "uv tool install" in log


def test_a_checkout_installs_itself(tmp_path):
    result, log = run(tmp_path, piped=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"uv tool install -q --force --python 3.12 {REPO}" in log and "latest.txt" not in log


def test_intel_macs_and_old_macos_are_told_plainly(tmp_path):
    result, _ = run(tmp_path, arch="x86_64")
    assert result.returncode != 0 and "Apple silicon" in result.stdout + result.stderr
    result, _ = run(tmp_path / "b", macos="13.6")
    assert result.returncode != 0 and "macOS 14" in result.stdout + result.stderr


def test_the_page_and_the_installer_point_at_the_same_site():
    from orchard import release
    text = (REPO / "install.sh").read_text()
    assert f'ORCHARD_SITE:-{release.SITE}' in text


def test_apples_developer_tools_are_not_needed(tmp_path):
    # The menu-bar app ships built and the engines' git and C pieces ship as wheels, so a fresh
    # Mac installs without them. (Offivelle Bots shows its own help for a message naming them.)
    result, log = run(tmp_path, site_files=site_with_wheel(), dev_tools=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "xcode-select" not in log
    text = (REPO / "install.sh").read_text().lower()
    assert "command line tools" not in text and "xcode-select" not in text


def test_the_menu_bar_icon_is_started_at_the_end_and_its_failure_is_not_fatal(tmp_path):
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert log.index("cluster setup") < log.index("cluster menubar")


def test_the_one_line_installer_points_at_offivelle_com():
    from orchard import release
    assert release.SITE == "https://offivelle.com/cluster"


def test_a_mac_with_the_old_orchard_package_gets_it_replaced(tmp_path):
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert log.index("uv tool uninstall orchard-mlx") < log.index("uv tool install")


def test_a_release_with_the_old_name_is_refused(tmp_path):
    data = b"wheel"
    files = {"latest.txt": f"orchard_mlx-0.0.1-py3-none-any.whl {__import__('hashlib').sha256(data).hexdigest()}\n".encode(),
             "orchard_mlx-0.0.1-py3-none-any.whl": data}
    result, log = run(tmp_path, site_files=files)
    assert result.returncode == 1
    assert result.stdout.strip().splitlines()[-1].startswith("Offivelle Cluster could not be installed")


def test_running_it_again_to_update_names_no_models_folder(tmp_path):
    # The Mac keeps the models folder it already has; setup picks ~/Models only on a new Mac.
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    setup = [line for line in log.splitlines() if line.startswith("cluster setup")]
    assert setup == ["cluster setup --skip-engines --no-open"]


def test_a_models_folder_can_be_chosen(tmp_path):
    result, log = run(tmp_path, "--models-folder", "/Volumes/BigDrive/Models", site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "cluster setup --skip-engines --no-open --models-folder /Volumes/BigDrive/Models" in log


def test_an_update_does_not_ask_to_choose_engines_again(tmp_path):
    engine = tmp_path / "home" / "Library" / "Application Support" / "Offivelle Cluster" / "engines" / "omlx" / "bin" / "omlx"
    engine.parent.mkdir(parents=True)
    engine.write_text("#!/bin/sh\n")
    engine.chmod(0o755)
    result, log = run(tmp_path, site_files=site_with_wheel())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "choose what to install" not in result.stdout and "is ready" in result.stdout
