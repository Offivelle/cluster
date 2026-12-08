"""Where this Mac stands on the Thunderbolt 4 fast-link (RDMA) unlock.

Apple limits RDMA over Thunderbolt to Thunderbolt 5 Macs. Offivelle Cluster can unlock it on a
Thunderbolt 4 Mac (experimental), but a few steps need the person: a Kernel Debug Kit from
Apple, Recovery-mode security changes, and a password. This module reports which of those
are done, so the guided page and the ``cluster rdma-unlock`` command can show what is left.
It never changes anything; the scripts in ``spikes/`` do the actual work.

The parsers are pure functions over the text the tools print, so they are tested against
captured output; ``detect()`` runs the tools.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def kext_signing_disabled(csrutil_status: str) -> bool:
    """True once Recovery has turned off the signed-extension check (what the unlock needs)."""
    for line in csrutil_status.splitlines():
        if "kext signing" in line.lower():
            return "disabled" in line.lower()
    return False


def manifest_present(config_dir: Path) -> bool:
    """The install writes this manifest; its presence means the pieces are installed."""
    return (config_dir / "rdma-unlock.json").is_file()


KIT_DOWNLOAD = "https://developer.apple.com/download/all/?q=Kernel%20Debug%20Kit"


def kit_file(downloads: Path, build: str) -> Path | None:
    """Apple's Kernel Debug Kit for this exact macOS build, in Downloads (newest if several)."""
    if not build or not downloads.is_dir():
        return None
    found = [p for p in downloads.glob("*.dmg") if build in p.name and "Kernel_Debug_Kit" in p.name]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def kit_present(downloads: Path, build: str) -> bool:
    return kit_file(downloads, build) is not None


def steps(*, generation: int | None, active: bool, csrutil_status: str, config_dir: Path,
          downloads: Path, build: str, helper_built: bool, xcode: bool) -> dict:
    """The whole picture: whether the unlock applies, and each step done or not."""
    applicable = generation == 4
    parts = {
        "kit": kit_present(downloads, build),
        "xcode": xcode,
        "security_lowered": kext_signing_disabled(csrutil_status),
        "helper_built": helper_built,
        "installed": manifest_present(config_dir),
        "active": active,
    }
    if active:
        stage = "active"
    elif not applicable:
        stage = "not_needed" if generation == 5 else "unknown"
    elif parts["installed"]:
        stage = "installed_waiting"  # installed, but the cable is not on an unlocked port yet
    else:
        stage = "ready_to_set_up"
    return {"applicable": applicable, "generation": generation, "stage": stage, "parts": parts}


def _run(*args: str, timeout: float = 4) -> str:
    # Short timeout on purpose: these run from the background service, where a blocked tool
    # must not stall the page. A timeout just leaves that check reading "unknown".
    if shutil.which(args[0]) is None:
        return ""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def xcode_present() -> bool:
    """Checked by looking for the tools, not by running them: the background service runs in
    a sandbox where spawning some system binaries blocks."""
    return (Path("/Applications/Xcode.app").exists()
            or Path("/Library/Developer/CommandLineTools/usr/bin/clang").exists())


def detect(config_dir: Path, repo_root: Path, generation: int | None, active: bool,
           build: str = "", privileged: bool = False) -> dict:
    """``privileged=True`` only from the interactive ``cluster rdma-unlock`` command, which
    may run ``csrutil``; the background service may not (spawning some system binaries blocks
    under its sandbox), so it passes False and only checks files. The build string is passed
    in from already-detected hardware rather than running ``sw_vers`` here."""
    if privileged and not build:
        build = _run("sw_vers", "-buildVersion").strip()
    csrutil = _run("csrutil", "status") if privileged else ""
    helper = (repo_root / "rdma-unlock" / "build" / "OrchardRDMAUnlock.kext").is_dir()
    downloads = Path.home() / "Downloads"
    out = steps(generation=generation, active=active, csrutil_status=csrutil, config_dir=config_dir,
                downloads=downloads, build=build, helper_built=helper, xcode=xcode_present())
    if not privileged:
        out["parts"]["security_lowered"] = None  # the service cannot check this; the page asks
    return out
