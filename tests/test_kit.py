"""The fast-link unlock and menu-bar sources travel inside a normal install, and run from a
writable copy, so people who install with the one line can use them too."""
import zipfile
import subprocess
from pathlib import Path

from orchard import kit

REPO = Path(__file__).resolve().parents[1]


def test_a_checkout_uses_its_own_files():
    assert kit.root() == REPO


def test_an_installed_copy_unpacks_its_kit_where_it_can_write(tmp_path, monkeypatch):
    bundled = tmp_path / "bundled"
    (bundled / "spikes").mkdir(parents=True)
    (bundled / "spikes" / "rdma_install.sh").write_text("new")
    (bundled / "rdma-unlock").mkdir()
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(kit, "_checkout", lambda: None)
    monkeypatch.setattr(kit, "_bundled", lambda: bundled)
    root = kit.root()
    assert root == tmp_path / "config" / "kit"
    assert (root / "spikes" / "rdma_install.sh").read_text() == "new"
    # Results written by an earlier run stay: undo needs to know what install added.
    (root / "spikes" / "results").mkdir()
    (root / "spikes" / "results" / "stage.txt").write_text("kept")
    (bundled / "spikes" / "rdma_install.sh").write_text("newer")
    kit.root()
    assert (root / "spikes" / "rdma_install.sh").read_text() == "newer"
    assert (root / "spikes" / "results" / "stage.txt").read_text() == "kept"


def test_the_wheel_carries_the_kit(tmp_path):
    out = subprocess.run(["uv", "build", "--wheel", "--out-dir", str(tmp_path), str(REPO)],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    (wheel,) = tmp_path.glob("*.whl")
    names = set(zipfile.ZipFile(wheel).namelist())
    for needed in ("orchard/_kit/spikes/rdma_install.sh", "orchard/_kit/spikes/rdma_undo.sh",
                   "orchard/_kit/spikes/rdma_dryrun.sh", "orchard/_kit/spikes/rdma_helper_cmd.c",
                   "orchard/_kit/rdma-unlock/build.sh", "orchard/_kit/rdma-unlock/kext/OrchardRDMAUnlock.cpp",
                   "orchard/_kit/menubar/build.sh", "orchard/_kit/menubar/OffivelleClusterMenu.swift",
                   "orchard/_kit/docs/tb4-rdma-unlock.md", "orchard/web/index.html"):
        assert needed in names, needed
    assert not [n for n in names if "/build/" in n or "/results/" in n]
