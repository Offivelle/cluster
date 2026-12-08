"""Turn what a person pastes into a Hugging Face repository and revision."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

_PART = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_REPO = re.compile(rf"^{_PART}/{_PART}$")
_HOSTS = ("huggingface.co", "www.huggingface.co", "hf.co")


@dataclass(frozen=True)
class Link:
    repo_id: str
    revision: str | None = None


def parse_link(text: str) -> Link:
    text = text.strip()
    if not text:
        raise ValueError("paste a Hugging Face link or an org/name")
    if "://" not in text and text.split("/", 1)[0] in _HOSTS:
        text = "https://" + text
    if "://" in text:
        url = urlsplit(text)
        if url.hostname not in _HOSTS:
            raise ValueError("that is not a Hugging Face link")
        parts = [p for p in url.path.split("/") if p]
        if parts[:1] == ["datasets"]:
            raise ValueError("that is a dataset, not a model")
        if parts[:1] == ["spaces"]:
            raise ValueError("that is a Space, not a model")
        if len(parts) < 2:
            raise ValueError("the link must point to a model: org/name")
        repo = "/".join(parts[:2])
        revision = parts[3] if len(parts) >= 4 and parts[2] in ("tree", "blob", "resolve") else None
    else:
        repo, _, revision = text.partition("@")
        revision = revision or None
    if not _REPO.match(repo) or ".." in repo:
        raise ValueError("expected a model as org/name")
    return Link(repo, revision)
