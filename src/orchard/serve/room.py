"""Room in the GPU for the next model, across both engines on this Mac.

The MLX engine (oMLX) and llama.cpp each manage their own memory and know nothing of each other.
Before one of them loads a model, Offivelle Cluster checks that it fits next to what the other holds, and
frees the other engine's models if not. Without this, a GGUF model and an MLX model loaded together
can pass the GPU's limit, and the GPU stops the engine mid-answer (it happened on a 32 GB Studio:
a 19 GB GGUF and a 20 GB MLX model).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

log = logging.getLogger("orchard.room")

HEADROOM_BYTES = 2 * 10**9  # for each model's working memory (its context), at the least
HEADROOM_SHARE = 0.10
LOADING_SECONDS = 180  # an MLX model asked for this recently may still be loading: count it as held


class Room:
    def __init__(self, *, budget: Callable[[], int | None], mlx, gguf,
                 mlx_size: Callable[[str], int | None]) -> None:
        self.budget = budget        # bytes the GPU may use on this Mac (None: unknown, never free anything)
        self.mlx = mlx              # .status() -> {"loaded": [...]}, .unload(name)
        self.gguf = gguf            # .status(), .stop(), .loaded_bytes
        self.mlx_size = mlx_size    # size of an MLX model on this Mac, by name
        self._lock = threading.Lock()  # one check at a time, so two loads cannot both pass
        self._asked: dict[str, float] = {}  # MLX models asked for recently, by name

    def _mlx_held(self) -> set[str]:
        """MLX models in memory, plus ones asked for moments ago that the engine may still be loading."""
        now = time.monotonic()
        self._asked = {n: t for n, t in self._asked.items() if now - t < LOADING_SECONDS}
        return set(self.mlx.status().get("loaded") or []) | set(self._asked)

    def _fits(self, total: int) -> bool:
        budget = self.budget()
        if not budget:
            return True
        return total <= budget - max(HEADROOM_BYTES, int(budget * HEADROOM_SHARE))

    def before_mlx(self, name: str) -> None:
        """An MLX model is about to answer: stop llama.cpp first if the two would not fit together."""
        with self._lock:
            loaded = set(self.mlx.status().get("loaded") or [])
            if name not in loaded:
                self._asked[name] = time.monotonic()
            held = self.gguf.status().get("loaded") or []
            if not held:
                return
            mlx_bytes = sum(self.mlx_size(n) or 0 for n in self._mlx_held() | {name})
            if not self._fits(mlx_bytes + (getattr(self.gguf, "loaded_bytes", 0) or 0)):
                log.info("freeing %s (llama.cpp) to make room for %s", held[0], name)
                self.gguf.stop()

    def before_gguf(self, name: str, size: int) -> None:
        """A GGUF model is about to load: free the MLX models if they would not fit next to it."""
        with self._lock:
            if name in (self.gguf.status().get("loaded") or []):
                return
            held = self._mlx_held()
            if held and not self._fits(size + sum(self.mlx_size(n) or 0 for n in held)):
                for model in held:
                    log.info("freeing %s (MLX) to make room for %s", model, name)
                    self.mlx.unload(model)  # does nothing for one still loading; its request then waits behind this
                    self._asked.pop(model, None)
