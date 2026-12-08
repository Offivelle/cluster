"""Download a model from Hugging Face into a folder."""

from __future__ import annotations

from pathlib import Path
from typing import Callable


def hub_fetch(repo_id: str, revision: str | None, dest: Path,
              on_total: Callable[[int], None], files: list[str] | None = None) -> str:
    """Download the repository (or only ``files`` from it) into ``dest``; returns the exact revision."""
    from huggingface_hub import HfApi, snapshot_download

    info = HfApi().model_info(repo_id, revision=revision, files_metadata=True)
    wanted = [s for s in info.siblings or [] if files is None or s.rfilename in files]
    on_total(sum(s.size or 0 for s in wanted))
    snapshot_download(repo_id, revision=info.sha, local_dir=dest, allow_patterns=files)
    return info.sha


def hub_info(repo_id: str, revision: str | None) -> dict:
    """Size and kind of a model, without downloading it. LookupError if it does not exist."""
    from huggingface_hub import HfApi
    from huggingface_hub.errors import HfHubHTTPError, RepositoryNotFoundError, RevisionNotFoundError

    try:
        info = HfApi().model_info(repo_id, revision=revision, files_metadata=True)
    except (RepositoryNotFoundError, RevisionNotFoundError):
        raise LookupError(f"{repo_id} was not found on Hugging Face") from None
    except HfHubHTTPError as err:
        raise LookupError(f"Hugging Face did not answer for {repo_id}: {err}") from None
    files = [s.rfilename for s in info.siblings or []]
    tags = set(info.tags or [])
    return {
        "repo_id": repo_id,
        "sha": info.sha,
        "size_bytes": sum(s.size or 0 for s in info.siblings or []),
        "mlx": "mlx" in tags or info.library_name == "mlx",
        "gguf": any(f.endswith(".gguf") for f in files),
        "gated": bool(info.gated),
    }


def hub_search(query: str, limit: int = 20) -> list[dict]:
    """MLX models matching ``query``, most downloaded first."""
    from huggingface_hub import HfApi

    found = HfApi().list_models(search=query, filter="mlx", sort="downloads", limit=limit)
    return [{"repo_id": m.id, "downloads": m.downloads or 0, "likes": m.likes or 0} for m in found]
