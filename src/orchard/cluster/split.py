"""Run one model across several Macs with MLX's own distributed support (experimental).

Every Mac runs the same mlx-lm server with a rank number and a small file
listing every Mac's address ("ring" backend, plain networking). Rank 0 answers
requests; the others take part. Splitting lets a model too big for one Mac run
at all; it does not make a model that fits on one Mac faster.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]


def engine_python() -> Path | None:
    from orchard import config

    for candidate in (config.config_dir() / "engines" / "omlx" / "bin" / "python",
                      _REPO_ROOT / ".engines" / "omlx" / "bin" / "python"):
        if candidate.is_file():
            return candidate
    return None


def supported_modes(models_dir: Path, model_type: str) -> list[str]:
    """Which split modes mlx-lm supports for a model type: "pipeline", "tensor", both or none."""
    source = models_dir / f"{model_type}.py"
    try:
        text = source.read_text()
    except OSError:
        return []
    modes = []
    if "PipelineMixin" in text:
        modes.append("pipeline")
    if "def shard" in text:
        modes.append("tensor")
    return modes


def mlx_lm_models_dir(python: Path) -> Path | None:
    for site in (python.parent.parent / "lib").glob("python3*/site-packages/mlx_lm/models"):
        return site
    return None


def hostfile(addresses: list[str], first_port: int = 7431) -> str:
    return json.dumps([[f"{addr}:{first_port + rank}"] for rank, addr in enumerate(addresses)])


def command(python: Path, model_path: Path, http_port: int, mode: str) -> list[str]:
    cmd = [str(python), "-m", "mlx_lm.server", "--model", str(model_path),
           "--host", "127.0.0.1", "--port", str(http_port)]
    if mode == "pipeline":
        cmd.append("--pipeline")
    return cmd


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Rank:
    name: str
    rank: int
    http_port: int
    process: subprocess.Popen | None = None
    files: list[Path] = field(default_factory=list)

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def stop(self) -> None:
        if self.running():
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        for f in self.files:
            f.unlink(missing_ok=True)


def start_rank(name: str, model_path: Path, rank: int, hosts_json: str, mode: str,
               log_dir: Path, launcher=subprocess.Popen, extra_env: dict | None = None) -> Rank:
    python = engine_python()
    if python is None:
        raise RuntimeError("the engine is not installed on this Mac")
    handle, path = tempfile.mkstemp(prefix="orchard-hosts-", suffix=".json")
    with os.fdopen(handle, "w") as f:
        f.write(hosts_json)
    port = free_port()
    log_dir.mkdir(parents=True, exist_ok=True)
    log = (log_dir / f"split-rank{rank}.log").open("ab")
    process = launcher(command(python, model_path, port, mode), stdout=log, stderr=subprocess.STDOUT,
                       env=os.environ | {"MLX_RANK": str(rank), "MLX_HOSTFILE": path,
                                         "HF_HUB_OFFLINE": "1"} | (extra_env or {}),
                       start_new_session=True)
    return Rank(name, rank, port, process, [Path(path)])


def keep_for_split(need: int, memories: list[int]) -> list[int]:
    """Which Macs take part (indices into ``memories``; index 0 is this Mac and always stays).

    Each Mac gets an equal share, so with three or more Macs a partner too small for its share
    would make the whole split fail. Leave the smallest such partners out while at least two
    Macs remain. ``need`` is the model's memory need (see advisor.memory_needed).
    """
    kept = list(range(len(memories)))
    while len(kept) > 2:
        smallest = min(kept[1:], key=lambda i: memories[i])
        if memories[smallest] >= need / len(kept):
            break
        kept.remove(smallest)
    return kept


def transport(nodes: list[dict], cable_devices: list | None = None) -> str:
    """ "jaccl" (RDMA, fast) when both Macs have a live RDMA link, else "ring".

    What matters is that each Mac actually has an active RDMA device, not its Thunderbolt
    generation: a Thunderbolt 4 Mac with Offivelle Cluster's unlock has one too. When the cable that
    joins the two Macs is known (``cable_devices``, e.g. ["en4", "en3"]), RDMA must be live
    on that very cable. RDMA is used between two Macs only: with three or more, MLX needs a
    cable between every pair and a meeting point all of them reach, so they use the ring.
    """
    if len(nodes) != 2:
        return "ring"
    for i, n in enumerate(nodes):
        active = (n.get("rdma") or {}).get("active_devices") or []
        if not active:
            return "ring"
        if cable_devices and cable_devices[i] and f"rdma_{cable_devices[i]}" not in active:
            return "ring"
    return "jaccl"


def jaccl_env(devices: list[list[str]], coordinator_ip: str, rank: int, port: int = 7440) -> dict:
    """MLX's RDMA settings for two Macs: each uses its own active device to reach the other."""
    matrix = [[None, devices[0][0]], [devices[1][0], None]]
    return {"MLX_IBV_DEVICES": json.dumps(matrix), "MLX_JACCL_COORDINATOR": f"{coordinator_ip}:{port}",
            "MLX_RANK": str(rank)}
