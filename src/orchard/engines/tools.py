"""Convert, shrink and train models with Apple's mlx-lm (run in the engine's environment)."""

from __future__ import annotations

import json
import os
import re
import random
import subprocess
from pathlib import Path


def convert_command(python: Path, source: str, out: Path, bits: int | None) -> list[str]:
    cmd = [str(python), "-m", "mlx_lm.convert", "--hf-path", source, "--mlx-path", str(out)]
    if bits:
        cmd += ["-q", "--q-bits", str(bits)]
    return cmd


def lora_command(python: Path, model: Path, data: Path, adapters: Path, iters: int) -> list[str]:
    return [str(python), "-m", "mlx_lm.lora", "--model", str(model), "--train", "--data", str(data),
            "--iters", str(iters), "--batch-size", "1", "--adapter-path", str(adapters)]


def fuse_command(python: Path, model: Path, adapters: Path, out: Path) -> list[str]:
    return [str(python), "-m", "mlx_lm.fuse", "--model", str(model), "--adapter-path", str(adapters),
            "--save-path", str(out)]


def prepare_training_data(text: str, folder: Path, seed: int = 0) -> tuple[int, int]:
    """Check JSON-lines examples and split them 90/10 into train.jsonl and valid.jsonl.

    Each line is one example: {"messages": [...]} (a conversation), {"prompt", "completion"}
    or {"text"}.
    """
    examples = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            raise ValueError(f"line {number} is not valid JSON") from None
        if not isinstance(item, dict) or not ({"messages"} <= item.keys() or {"prompt", "completion"} <= item.keys()
                                             or "text" in item):
            raise ValueError(f"line {number} needs 'messages', 'prompt'+'completion' or 'text'")
        examples.append(line.strip())
    if len(examples) < 10:
        raise ValueError("at least 10 examples are needed")
    random.Random(seed).shuffle(examples)
    valid = max(1, len(examples) // 10)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "valid.jsonl").write_text("\n".join(examples[:valid]) + "\n")
    (folder / "train.jsonl").write_text("\n".join(examples[valid:]) + "\n")
    return len(examples) - valid, valid


def run(cmd: list[str], log: Path, env: dict | None = None, on_line=None) -> None:
    """Run a tool, keeping everything it prints in ``log``; ``on_line`` sees each line as it comes."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=os.environ | (env or {}))
        pending = b""
        while True:
            piece = process.stdout.read1(4096) if hasattr(process.stdout, "read1") else process.stdout.read(4096)
            if not piece:
                break
            out.write(piece)
            out.flush()
            pending += piece
            *lines, pending = re.split(rb"[\r\n]", pending)
            for line in lines:
                if line.strip() and on_line is not None:
                    on_line(line.decode("utf-8", "replace").strip())
        if pending.strip() and on_line is not None:
            on_line(pending.decode("utf-8", "replace").strip())
        process.wait()
    if process.returncode != 0:
        tail = log.read_text(errors="replace").strip().splitlines()[-3:]
        raise RuntimeError(" | ".join(tail) or "the tool failed")


_TRAIN = re.compile(r"Iter (\d+): Train loss ([\d.]+)(?:.*?It/sec ([\d.]+))?(?:.*?Peak mem ([\d.]+) GB)?")
_VAL = re.compile(r"Iter (\d+): Val loss ([\d.]+)")
_STAGES = (("Loading pretrained model", "Loading the model"), ("[INFO] Loading", "Loading the model"),
           ("Fetching", "Downloading the original"), ("[INFO] Quantizing", "Shrinking the weights"),
           ("[INFO] Saving", "Saving"), ("Starting training", "Training"), ("Fusing", "Merging what it learned"),
           ("Loading datasets", "Reading your examples"))


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Newer mlx-lm prints a table: "  20    0.618 \u25bc    905    0.9k" and "  30    val 0.520    0.03s".
_TABLE_TRAIN = re.compile(r"^\s*(\d+)\s+([\d.]+)\s*[\u25bc\u25b2=\u2192-]?\s+([\d.]+)\s+[\d.]+k?\s*$")
_TABLE_VAL = re.compile(r"^\s*(\d+)\s+val\s+([\d.]+)")


def parse_progress_line(line: str) -> dict | None:
    """What a line from mlx-lm's training or conversion says about progress, in plain words."""
    line = _ANSI.sub("", line)
    if m := _TABLE_VAL.search(line):
        return {"step": int(m.group(1)), "val_loss": float(m.group(2))}
    if m := _TABLE_TRAIN.search(line):
        return {"step": int(m.group(1)), "loss": float(m.group(2)), "tokens_per_second": float(m.group(3))}
    if m := _TRAIN.search(line):
        found = {"step": int(m.group(1)), "loss": float(m.group(2))}
        if m.group(3):
            found["per_second"] = float(m.group(3))
        if m.group(4):
            found["peak_gb"] = float(m.group(4))
        return found
    if m := _VAL.search(line):
        return {"step": int(m.group(1)), "val_loss": float(m.group(2))}
    for marker, stage in _STAGES:
        if marker in line:
            return {"stage": stage}
    return None
