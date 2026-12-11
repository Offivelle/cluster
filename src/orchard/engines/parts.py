"""Engine parts served with each release, so no Mac needs Apple's developer tools.

The chat engine (omlx) and four of its pieces are published only as git sources, and two
more only as source that needs building. scripts/build-parts.sh builds them into wheels once;
each release serves them from <site>/parts/, and an install takes them from there, checked
against the checksums below, instead of cloning and compiling on the Mac.

The website keeps the parts forever at downloads.offivelle.com/cluster/parts/ (<site>/parts/
redirects there), because every release already out pins each checksum. A part rebuilt with
different bytes must therefore get a new file name (a new version, or a build tag such as
-1- in the wheel name): the deploy refuses a different file under a name already published.
"""

from __future__ import annotations

from orchard import release

WHEELS = {
    "docopt-0.6.2-py2.py3-none-any.whl": "b809467927b474ddab5866f8ef2e711cb8396b9e97b971e06916695bb3dbc5be",
    "mlx_audio-0.6.3-py3-none-any.whl": "0d638c1ed3e62ebee2db7a6db41097921878e2ffbb1d5ff121cf7405037e5f66",
    "mlx_embeddings-0.1.0-py2.py3-none-any.whl": "ef5775a3a9562724e96967f7fb302d69fb62020fb8e96e50e1ab24b095ca692b",
    "mlx_lm-0.32.3.dev8-py3-none-any.whl": "9c1a99b3115b27388ae46044af4bcf7777b9ac06bef555441f4422aba83936e9",
    "mlx_vlm-0.7.11-py3-none-any.whl": "0450d726598c9b1f4116d7b69c55994d587bdfcb828c8b4741301fe8296b644e",
    "omlx-0.7.3-py3-none-any.whl": "a4d6f1ce762410a955dbff174de659a674201f4ef6a09394334fe39d8abc0192",
    "webrtcvad-2.0.10-cp312-cp312-macosx_14_0_arm64.whl": "80959f0502dc33b70e0b917b8a1e6773c235b5a049d1a723c5e369a57e7a2a6c",
}

# What each one stands in for. mlx-audio keeps the extras omlx[audio] asks for: an override
# replaces every requirement on the package, extras included.
STANDS_IN = {
    "mlx-lm": "mlx_lm-0.32.3.dev8-py3-none-any.whl",
    "mlx-vlm": "mlx_vlm-0.7.11-py3-none-any.whl",
    "mlx-audio[sts,stt,tts]": "mlx_audio-0.6.3-py3-none-any.whl",
    "mlx-embeddings": "mlx_embeddings-0.1.0-py2.py3-none-any.whl",
    "webrtcvad": "webrtcvad-2.0.10-cp312-cp312-macosx_14_0_arm64.whl",
    "docopt": "docopt-0.6.2-py2.py3-none-any.whl",
}

TEXT_ENGINE = "omlx-0.7.3-py3-none-any.whl"


def url(wheel: str, site: str | None = None) -> str:
    """Where a part is served, with its checksum: uv refuses a file that does not match."""
    return f"{(site or release.site()).rstrip('/')}/parts/{wheel}#sha256={WHEELS[wheel]}"


def text_engine(site: str | None = None) -> str:
    return f"omlx[audio] @ {url(TEXT_ENGINE, site)}"


def overrides(site: str | None = None) -> str:
    """A requirements file for uv's --override: every git or source piece becomes a served wheel."""
    return "".join(f"{name} @ {url(wheel, site)}\n" for name, wheel in STANDS_IN.items())
