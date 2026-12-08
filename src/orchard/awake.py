"""Keep the Mac from sleeping while it is working (downloads, copies, answers, pictures)."""

from __future__ import annotations

import contextlib
import os
import subprocess
import threading


class KeepAwake:
    def __init__(self) -> None:
        self._count = 0
        self._lock = threading.Lock()
        self.process: subprocess.Popen | None = None

    @contextlib.contextmanager
    def busy(self):
        with self._lock:
            self._count += 1
            if self._count == 1:
                try:
                    # -i: no idle sleep; -w: ends by itself when this service exits.
                    self.process = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
                except OSError:
                    self.process = None
        try:
            yield
        finally:
            with self._lock:
                self._count -= 1
                if self._count == 0 and self.process is not None:
                    self.process.terminate()
                    self.process = None
