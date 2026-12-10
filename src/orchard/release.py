"""Where Offivelle Cluster's one-line installer lives, and the lines people paste.

The website hosts ``install.sh``, the latest wheel and ``latest.txt`` ("<wheel name>
<sha256>"); ``scripts/release.sh`` makes those three files. ``install.sh`` carries the same
address (a test checks they match).
"""

from __future__ import annotations

import base64
import binascii
import shlex

SITE = "https://offivelle.com/cluster"

# Offivelle's release key (Ed25519, public half). Every release's latest.txt is signed with the
# private half, which stays in the owner's Keychain ("Offivelle Cluster release signing"); a Mac
# installs an update only when latest.txt.sig checks out against this key, so a website that was
# broken into cannot push code to every Mac.
PUBLIC_KEY = "BXOQpFTMYxosdokkejzVZ54NtutVJ4GLtsQ4TioMXas="


def site() -> str:
    """The configured site, so a test copy or a mirror can be used without a new release.

    ORCHARD_SITE (what install.sh honours too) wins for one run; install_site in the settings
    lasts, and is what a background service started by launchd sees.
    """
    import os

    from orchard import config

    return str(os.environ.get("ORCHARD_SITE") or config.load().get("install_site") or SITE).rstrip("/")


def install_line() -> str:
    return f"curl -fsSL {site()}/install.sh | sh"


def join_line(url: str, key: str) -> str:
    """The line for another Mac: installs Offivelle Cluster there and joins it to this Mac."""
    return f"{install_line()} -s -- --join {shlex.quote(url)} {shlex.quote(key)}"


def sign(data: bytes, private_key: str) -> str:
    """The signature people's Macs check (scripts/release.sh signs latest.txt with it)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key))
    return base64.b64encode(key.sign(data)).decode()


def verify(data: bytes, signature: str, public_key: str | None = None) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key or PUBLIC_KEY))
        key.verify(base64.b64decode(signature.strip(), validate=True), data)
        return True
    except (InvalidSignature, ValueError, binascii.Error):
        return False
