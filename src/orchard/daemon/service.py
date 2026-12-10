"""Run the service in the background as a login item of the user (a LaunchAgent).

It must run inside the user's login session: macOS only asks for Local Network
permission there, and silently blocks local-network connections ("No route to
host") from programs left running after a remote login ends. No root, no
system folders.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import time
from pathlib import Path

LABEL = "com.offivelle.cluster"
OLD_LABEL = "dev.orchard.daemon"  # before the name was Offivelle Cluster
MENU_LABEL = "com.offivelle.cluster.menu"  # opens the menu-bar app at login


def default_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def default_logs_dir() -> Path:
    logs = Path.home() / "Library" / "Logs"
    new = logs / "Offivelle Cluster"
    return logs / "Orchard" if (logs / "Orchard").is_dir() and not new.exists() else new


def plist_bytes(program: Path, logs_dir: Path) -> bytes:
    log = str(logs_dir / "serve.log")
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(program), "serve", "--thunderbolt"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Interactive",
        # macOS's default PATH for services lacks where uv, Homebrew and Docker live.
        "EnvironmentVariables": {"PATH": f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })


def _launchctl(*args: str) -> tuple[int, str]:
    result = subprocess.run(["launchctl", *args], capture_output=True, text=True)
    return result.returncode, (result.stderr or result.stdout).strip()


def install(program: Path, agents_dir: Path | None = None, logs_dir: Path | None = None,
            uid: int | None = None) -> Path:
    agents_dir = agents_dir or default_agents_dir()
    logs_dir = logs_dir or default_logs_dir()
    uid = os.getuid() if uid is None else uid
    old = agents_dir / f"{OLD_LABEL}.plist"
    if old.exists():  # the same service under its old name: stop it, so only one runs
        _launchctl("bootout", f"gui/{uid}/{OLD_LABEL}")
        old.unlink()
    path = agents_dir / f"{LABEL}.plist"
    if path.exists():
        _launchctl("bootout", f"gui/{uid}/{LABEL}")
        # launchd finishes unloading a moment after bootout returns; starting the new copy in
        # that moment fails ("5: Input/output error") and would leave it stopped.
        for _ in range(40):
            if _launchctl("print", f"gui/{uid}/{LABEL}")[0] != 0:
                break
            time.sleep(0.25)
    agents_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plist_bytes(program, logs_dir))
    for attempt in range(5):
        code, message = _launchctl("bootstrap", f"gui/{uid}", str(path))
        if code == 0:
            return path
        time.sleep(1 + attempt)
    raise RuntimeError(f"launchctl could not start the service: {message}")


def uninstall(agents_dir: Path | None = None, uid: int | None = None) -> bool:
    agents_dir = agents_dir or default_agents_dir()
    uid = os.getuid() if uid is None else uid
    path = agents_dir / f"{LABEL}.plist"
    if not path.exists():
        return False
    _launchctl("bootout", f"gui/{uid}/{LABEL}")
    path.unlink()
    return True


def install_menu(app: Path, agents_dir: Path | None = None, uid: int | None = None) -> Path:
    """Open the menu-bar app at every login. Not kept alive: Quit in its menu stays quit until next login."""
    agents_dir = agents_dir or default_agents_dir()
    uid = os.getuid() if uid is None else uid
    path = agents_dir / f"{MENU_LABEL}.plist"
    if path.exists():
        _launchctl("bootout", f"gui/{uid}/{MENU_LABEL}")
    agents_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({"Label": MENU_LABEL, "ProgramArguments": ["/usr/bin/open", "-a", str(app)],
                                     "RunAtLoad": True, "ProcessType": "Interactive"}))
    _launchctl("bootstrap", f"gui/{uid}", str(path))
    return path


def uninstall_menu(agents_dir: Path | None = None, uid: int | None = None) -> bool:
    agents_dir = agents_dir or default_agents_dir()
    uid = os.getuid() if uid is None else uid
    path = agents_dir / f"{MENU_LABEL}.plist"
    if not path.exists():
        return False
    _launchctl("bootout", f"gui/{uid}/{MENU_LABEL}")
    path.unlink()
    return True
