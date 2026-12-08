"""Long-running work (downloads, copies) with progress the page can show."""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from orchard.store.install import dir_size


class Jobs:
    def __init__(self, awake=None, on_finish=None) -> None:
        self._awake = awake
        self._on_finish = on_finish
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def start(self, kind: str, name: str, work: Callable[[dict], None],
              watch: Path | None = None) -> dict:
        """Run ``work(job)`` in the background. ``watch`` is a folder whose size is the progress."""
        job = {"id": uuid.uuid4().hex[:12], "kind": kind, "name": name, "status": "running",
               "bytes_done": 0, "bytes_total": 0, "error": None, "result": None,
               "started": time.time(),
               "_watch": watch}
        with self._lock:
            self._jobs[job["id"]] = job
        threading.Thread(target=self._run, args=(job, work), daemon=True).start()
        return self._public(job)

    def _run(self, job: dict, work: Callable[[dict], None]) -> None:
        stop = threading.Event()

        def measure() -> None:
            if job["_watch"] is not None and Path(job["_watch"]).exists():
                # The downloader keeps partial copies while it works, so the folder can briefly be
                # larger than the download: never report more than the total.
                done = dir_size(job["_watch"])
                job["bytes_done"] = min(done, job["bytes_total"]) if job["bytes_total"] else done

        def poll() -> None:
            while not stop.wait(0.5):
                measure()

        poller = threading.Thread(target=poll, daemon=True)
        poller.start()
        keep = self._awake.busy() if self._awake is not None else contextlib.nullcontext()
        try:
            with keep:
                work(job)
            measure()
            if job["bytes_total"]:
                job["bytes_done"] = max(job["bytes_done"], job["bytes_total"])
            job["status"] = "done"
        except Exception as err:  # the message is shown to the person
            job["error"] = str(err) or type(err).__name__
            job["status"] = "failed"
        finally:
            stop.set()
            job["finished"] = time.time()
            if self._on_finish is not None:
                try:
                    self._on_finish(self._public(job))
                except Exception:
                    pass  # a failed notification never fails the job

    @staticmethod
    def _public(job: dict) -> dict:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def running(self, kind: str) -> dict | None:
        """A job of this kind still running, if any (so the same install is not started twice)."""
        with self._lock:
            found = next((j for j in self._jobs.values() if j["kind"] == kind and j["status"] == "running"), None)
        return self._public(found) if found else None

    def get(self, job_id: str) -> dict | None:
        job = self._jobs.get(job_id)
        return self._public(job) if job else None

    def list(self) -> list[dict]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j["started"], reverse=True)
        return [self._public(j) for j in jobs[:30]]
