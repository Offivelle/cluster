"""Where Offivelle Cluster's one-line installer lives, and the lines people paste.

The website hosts ``install.sh``, the latest wheel and ``latest.txt`` ("<wheel name>
<sha256>"); ``scripts/release.sh`` makes those three files. ``install.sh`` carries the same
address (a test checks they match).
"""

from __future__ import annotations

import shlex

SITE = "https://offivelle.com/cluster"


def site() -> str:
    """The configured site, so a test copy or a mirror can be used without a new release."""
    from orchard import config

    return str(config.load().get("install_site") or SITE).rstrip("/")


def install_line() -> str:
    return f"curl -fsSL {site()}/install.sh | sh"


def join_line(url: str, key: str) -> str:
    """The line for another Mac: installs Offivelle Cluster there and joins it to this Mac."""
    return f"{install_line()} -s -- --join {shlex.quote(url)} {shlex.quote(key)}"
