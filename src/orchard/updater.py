"""Updates: each Mac checks the website now and then and installs a newer release by itself.

Only a release whose latest.txt carries Offivelle's signature (latest.txt.sig, see release.py)
is installed, and only by a copy installed with the one-line installer: one run from the
project's own folder is updated with git, never by this.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import httpx

from orchard import config, release

CHECK_EVERY = 6 * 3600   # seconds between checks
FIRST_CHECK = 120        # after the service starts
RETRY_BUSY = 600         # a model was answering: look again this much later
RETRY_FAILED = 3600      # the website could not be read, or a release was refused: try again sooner


def next_check(state: str) -> int:
    """Seconds until the service looks for a new release again, after a check that ended in `state`."""
    return {"waiting": RETRY_BUSY, "failed": RETRY_FAILED}.get(state, CHECK_EVERY)


class UpdateError(RuntimeError):
    """Why an update was not installed, in words people can act on."""


def version_of(wheel: str) -> str | None:
    """offivelle_cluster-0.0.5-py3-none-any.whl -> 0.0.5"""
    parts = wheel.split("-")
    if len(parts) < 3 or parts[0] != "offivelle_cluster" or not wheel.endswith(".whl"):
        return None
    return parts[1]


def newer(a: str, b: str) -> bool:
    def key(version: str) -> tuple:
        return tuple(int(x) if x.isdigit() else 0 for x in version.split("."))
    return key(a) > key(b)


def _get(url: str):
    return httpx.get(url, timeout=30, follow_redirects=True)


def latest(get=None, site: str | None = None) -> dict:
    """The release the website names: {"wheel", "sha256", "version"}, once its signature checks out."""
    get, site = get or _get, (site or release.site()).rstrip("/")
    text = get(f"{site}/latest.txt")
    if text.status_code != 200:
        raise UpdateError(f"could not read {site}/latest.txt")
    signature = get(f"{site}/latest.txt.sig")
    if signature.status_code != 200 or not release.verify(text.content, signature.text):
        raise UpdateError("the release on the website is not signed with Offivelle's key, so it was not installed")
    first = (text.text.splitlines() or [""])[0].split()
    if len(first) != 2 or version_of(first[0]) is None:
        raise UpdateError("the website's latest.txt does not name a release")
    return {"wheel": first[0], "sha256": first[1], "version": version_of(first[0])}


def download(info: dict, get=None, site: str | None = None, folder: Path | None = None) -> Path:
    get, site = get or _get, (site or release.site()).rstrip("/")
    folder = folder or config.config_dir() / "updates"
    folder.mkdir(parents=True, exist_ok=True)
    reply = get(f"{site}/{info['wheel']}")
    if reply.status_code != 200:
        raise UpdateError(f"the download of {info['wheel']} failed")
    if hashlib.sha256(reply.content).hexdigest() != info["sha256"]:
        raise UpdateError("the download does not match its signed checksum, so it was not installed")
    path = folder / info["wheel"]
    path.write_bytes(reply.content)
    return path


def installed_as_app(executable: str) -> bool:
    """True for the copy the one-line installer made (uv's tools folder), not a copy run from source."""
    return "/uv/tools/offivelle-cluster/" in str(executable)


def start(wheel: Path, log: Path, uid: int | None = None, popen=subprocess.Popen) -> None:
    """Install the release in a process of its own: it restarts the service that started it, last."""
    uid = os.getuid() if uid is None else uid
    cluster = Path.home() / ".local" / "bin" / "cluster"
    script = (f'"{config.uv_binary()}" tool install --force --python 3.12 "{wheel}" && '
              f'{{ "{cluster}" menubar; launchctl kickstart -k gui/{uid}/com.offivelle.cluster; }}')
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as out:
        popen(["/bin/sh", "-c", script], stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
              env={**os.environ, "UV_HTTP_TIMEOUT": os.environ.get("UV_HTTP_TIMEOUT", "300")})


class Updates:
    """What the service uses to update this Mac (tests hand it their own)."""

    def allowed(self) -> bool:
        import sys
        return installed_as_app(sys.executable)

    def latest(self) -> dict:
        return latest()

    def download(self, info: dict) -> Path:
        return download(info)

    def start(self, wheel: Path) -> None:
        from orchard.daemon import service
        start(wheel, service.default_logs_dir() / "update.log")  # where the menu bar's Show update log looks
