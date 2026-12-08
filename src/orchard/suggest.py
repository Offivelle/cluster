"""Suggested models for your Macs: popular on Hugging Face now, one per family, with fit and speed.

Popularity is by downloads (mainstream models), not "trending" (which favours one-off experiments).
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from orchard import advisor

GROUPS = [
    {"key": "chat", "kind": "text", "title": "Chat", "about": "Everyday questions, writing and reasoning.",
     "query": {"author": "mlx-community", "pipeline_tag": "text-generation", "sort": "downloads"}},
    {"key": "code", "kind": "text", "title": "Coding", "about": "Writing and fixing code; good with Claude Code delegation.",
     "query": {"author": "mlx-community", "search": "Coder", "sort": "downloads"}},
    {"key": "vision", "kind": "text", "title": "Sees pictures", "about": "Reads photos, screenshots and scanned pages.",
     "query": {"author": "mlx-community", "pipeline_tag": "image-text-to-text", "sort": "downloads"}},
    {"key": "pictures", "kind": "image", "title": "Makes pictures", "about": "For the Pictures screen.",
     "query": {"author": "mflux-community", "sort": "downloads"}},
    {"key": "embed", "kind": "embed", "title": "For Documents", "about": "Indexes your files so Documents can search them.",
     "query": {"author": "mlx-community", "search": "Embedding", "sort": "downloads"}},
]

_VARIANT = re.compile(r"[-_.](\d+(\.\d+)?-?bits?|bf16|fp16|f16|fp8|mxfp\d+|nvfp\d+|q\d+|qat|dwq|optiq|mlx|mflux|oq\d+e?|mtp|ngram|mixed)", re.I)


def family(name: str) -> str:
    base = name.split("/", 1)[-1]
    while True:
        cleaned = _VARIANT.sub("", base)
        if cleaned == base:
            return base.lower().strip("-_.")
        base = cleaned


def _rank(name: str) -> int:
    lowered = name.lower()
    return 0 if re.search(r"(?<![\d.])4-?bit|q4", lowered) and "dwq" not in lowered and "qat" not in lowered else \
        1 if "4bit" in lowered or "q4" in lowered else 2


def one_per_family(names: list[str]) -> list[str]:
    """Keep popularity order of families; within one, a plain 4-bit build if there is one."""
    order, best = [], {}
    for name in names:
        key = family(name)
        if key not in best:
            order.append(key)
            best[key] = name
        elif _rank(name) < _rank(best[key]):
            best[key] = name
    return [best[k] for k in order]


def default_lister(group: dict) -> list[str]:
    from huggingface_hub import HfApi
    return [m.id for m in HfApi().list_models(limit=40, **group["query"])]


def default_sizer(repo_id: str) -> int:
    from huggingface_hub import HfApi
    info = HfApi().model_info(repo_id, files_metadata=True)
    return sum(s.size or 0 for s in info.siblings or [])


def build(macs: list[dict], installed: set[str], *, lister=default_lister, sizer=default_sizer,
          groups=GROUPS, per_group: int = 6) -> list[dict]:
    found = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        listed = list(pool.map(lambda g: (g, one_per_family(lister(g))[:14]), groups))
        everyone = sorted({n for _, names in listed for n in names})
        sizes = dict(zip(everyone, pool.map(lambda n: _safe(sizer, n), everyone)))
    for group, names in listed:
        items = []
        for name in names:
            size = sizes.get(name) or 0
            if not size:
                continue
            advice = advisor.advise(size, macs, name)
            text = group.get("kind", "text") == "text"
            if not text:  # speed in words a second means nothing for picture or embedding models
                advice["macs"] = [m | {"tokens_per_second": None} for m in advice["macs"]]
            fits_one = any(m["verdict"] == "fits" for m in advice["macs"])
            together = text and advice["together"] and "fits across" in advice["together"]  # only text models split
            if not fits_one and not together:
                continue
            items.append({"repo_id": name, "size_bytes": size, "installed": name in installed,
                          "macs": advice["macs"], "together": advice["together"] if not fits_one else None,
                          "plan": advice["plan"] if text else None})
            if len(items) >= per_group:
                break
        found.append({"key": group["key"], "kind": group.get("kind", "text"), "title": group["title"],
                      "about": group.get("about", ""), "items": items})
    return found


def _safe(sizer, name):
    try:
        return sizer(name)
    except Exception:  # one model failing to answer must not stop the list
        return 0
