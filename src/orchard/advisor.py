"""Will this model fit, and roughly how fast? Decided from each Mac's own hardware."""

from __future__ import annotations

import re

GB = 10**9
# Memory bandwidth in GB/s, the main limit on generation speed for Apple silicon.
_BANDWIDTH = {
    ("M1", ""): 68, ("M1", "Pro"): 200, ("M1", "Max"): 400, ("M1", "Ultra"): 800,
    ("M2", ""): 100, ("M2", "Pro"): 200, ("M2", "Max"): 400, ("M2", "Ultra"): 800,
    ("M3", ""): 100, ("M3", "Pro"): 150, ("M3", "Max"): 300, ("M3", "Ultra"): 800,
    ("M4", ""): 120, ("M4", "Pro"): 273, ("M4", "Max"): 546,
    ("M5", ""): 153,
}


def bandwidth_gb_s(chip: str) -> int | None:
    match = re.search(r"\b(M\d)(?:\s+(Pro|Max|Ultra))?\b", chip or "")
    return _BANDWIDTH.get((match.group(1), match.group(2) or "")) if match else None


def memory_needed(size_bytes: int) -> int:
    """Weights plus room for the conversation and the engine itself."""
    return int(size_bytes * 1.15) + 1 * GB


_SPARSE = re.compile(r"(\d+(?:\.\d+)?)B-A(\d+(?:\.\d+)?)B", re.I)


# Sparse families whose names do not say how much is active (total and active, in billions).
_KNOWN_SPARSE = {"gpt-oss-20b": (21, 3.6), "gpt-oss-120b": (117, 5.1)}


def _active_share(name: str) -> float | None:
    sparse = _SPARSE.search(name)
    if sparse and float(sparse.group(1)) > 0:
        return float(sparse.group(2)) / float(sparse.group(1))
    lowered = name.lower()
    for key, (total, active) in _KNOWN_SPARSE.items():
        if key in lowered:
            return active / total
    return None


def estimate_tokens_per_second(chip: str, size_bytes: int, name: str | None = None) -> int | None:
    """A rough figure: each word reads the model's weights once, so speed follows memory bandwidth.

    Sparse ("mixture of experts") models such as 35B-A3B read only their active part for each word,
    plus shared parts; 1.6 times the active share matches what was measured on these Macs.
    """
    bandwidth = bandwidth_gb_s(chip)
    if not bandwidth or size_bytes <= 0:
        return None
    read = size_bytes
    share = _active_share(name or "")
    if share:
        read = size_bytes * min(1.0, share * 1.6)
    return max(1, round(bandwidth / (read / GB) * 0.7))


_MIXTURE = re.compile(r"\d+x\d+(?:\.\d+)?B", re.I)  # e.g. Mixtral-8x7B
TENSOR_MIN = 28 * GB   # below this, tensor splitting has not paid off in measurements


def split_group(need: int, macs: list[dict]) -> list[dict] | None:
    """The fewest Macs that can share a model, or None.

    A split gives every Mac an equal share (mlx-lm's default), so the smallest Mac in the group
    must hold its share; fewer Macs also means less waiting on links. So try the biggest two,
    then the biggest three, and so on. ``need`` already includes headroom (see ``memory_needed``).
    """
    ranked = sorted(macs, key=lambda m: m.get("gpu_memory_bytes", 0), reverse=True)
    for k in range(2, len(ranked) + 1):
        if need / k <= ranked[k - 1].get("gpu_memory_bytes", 0):
            return ranked[:k]
    return None


def fits_split(need: int, macs: list[dict]) -> bool:
    return split_group(need, macs) is not None


def is_mixture_of_experts(name: str | None) -> bool:
    return bool(name) and (_active_share(name) is not None or bool(_MIXTURE.search(name)))


def plan(size_bytes: int, macs: list[dict], name: str | None = None) -> dict:
    """How to run a model on these Macs, from measured results with two Macs:

    a model that fits on one Mac is always faster there than split, so it runs alone on the
    fastest Mac that fits; a model too big for any one Mac is split by layers ("pipeline"),
    each Mac taking an equal share; tensor splitting is only worth trying for large dense
    models (mixture-of-experts models gain memory, not speed, from splitting).
    """
    need = memory_needed(size_bytes)
    fitting = [m for m in macs if need <= m.get("gpu_memory_bytes", 0)]
    if fitting:
        def speed(m):
            return (estimate_tokens_per_second(m.get("chip", ""), size_bytes, name) or 0,
                    m.get("gpu_memory_bytes", 0))
        best = max(fitting, key=speed)
        return {"mode": "solo", "mac": best.get("name"),
                "reason": "Fits on one Mac. Running it there is faster than splitting it across Macs."}
    group = split_group(need, macs)
    if group:
        shares = [{"name": m.get("name"), "share": 1 / len(group)} for m in group]
        moe = is_mixture_of_experts(name)
        try_tensor = not moe and size_bytes >= TENSOR_MIN
        reason = "Too big for any one Mac, so it is split by layers, an equal share on each Mac."
        if moe:
            reason += " Splitting gives this mixture-of-experts model room to run, not extra speed."
        elif try_tensor:
            reason += " For a large model like this, splitting each layer (tensor mode) may be faster: worth a quick test."
        return {"mode": "pipeline", "shares": shares, "try_tensor": try_tensor, "reason": reason}
    if len(macs) < 2:
        return {"mode": "too_big", "reason": "Too big for this Mac. Try a smaller version (fewer bits), or add a second Mac."}
    return {"mode": "too_big", "reason": "Too big even for all your Macs together. Try a smaller version (fewer bits)."}


def advise(size_bytes: int, macs: list[dict], name: str | None = None) -> dict:
    need = memory_needed(size_bytes)
    rows = []
    for mac in macs:
        fits = need <= mac.get("gpu_memory_bytes", 0)
        rows.append({
            "name": mac.get("name"), "url": mac.get("url"),
            "verdict": "fits" if fits else "too big",
            "tokens_per_second": estimate_tokens_per_second(mac.get("chip", ""), size_bytes, name) if fits else None,
        })
    if any(r["verdict"] == "fits" for r in rows):
        together = None
    elif len(macs) < 2:
        together = "too big for this Mac"
    elif fits_split(need, macs):
        together = "fits across your Macs together (slower, experimental)"
    else:
        together = "too big for all your Macs together"
    return {"size_bytes": size_bytes, "memory_needed_bytes": need, "macs": rows, "together": together,
            "plan": plan(size_bytes, macs, name)}
