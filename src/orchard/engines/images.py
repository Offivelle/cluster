"""Make pictures with mflux (MLX), one command per picture.

Image models are installed into the store like any other model. Each picture
runs mflux's command-line tool for that model family, so a crash or a memory
problem cannot take the service down, and memory is fully freed afterwards.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from orchard import config

PINNED = "mflux==0.24.0"
_REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class Family:
    """What one family of picture models can do, from its official model card."""
    key: str  # looked for in the model's name
    label: str
    command: str
    steps: int  # the model card's default
    steps_range: tuple[int, int] = (1, 50)
    guidance: float | None = None  # None: the model ignores guidance (distilled "turbo" models)
    negative: bool = False  # understands "avoid this" text
    max_side: int = 2048
    presets: tuple[tuple[str, int, int], ...] = ()  # fixed native sizes, if the model has them
    edit_command: str | None = None  # can change an existing photo from words
    img2img: bool = True  # can start from a photo with --image-path
    extra: tuple[str, ...] = ()


# Most specific first: "z-image-turbo" must win over "z-image", "qwen-image-edit" over "qwen-image".
FAMILIES = (
    # Z-Image Turbo (Tongyi-MAI): 8 to 9 steps, no guidance, 512 to 2048 pixels a side at any shape.
    Family("z-image-turbo", "Z-Image Turbo", "mflux-generate-z-image-turbo", 9, (4, 16)),
    Family("z-image", "Z-Image", "mflux-generate-z-image", 30, (10, 60), guidance=4.0, negative=True),
    # FLUX.2 klein (Black Forest Labs): distilled to 4 steps, up to 4 megapixels, edits photos.
    Family("flux2-klein", "FLUX.2 klein", "mflux-generate-flux2", 4, (2, 8),
           edit_command="mflux-generate-flux2-edit"),
    Family("qwen-image-edit", "Qwen-Image Edit", "mflux-generate-qwen-edit", 30, (10, 60), guidance=4.0,
           negative=True, edit_command="mflux-generate-qwen-edit", img2img=False),
    # Qwen-Image: tested native sizes, true guidance 4 with a negative prompt, 40 to 50 steps on the card.
    Family("qwen-image", "Qwen-Image", "mflux-generate-qwen", 30, (10, 60), guidance=4.0, negative=True,
           presets=(("1:1", 1328, 1328), ("16:9", 1664, 928), ("9:16", 928, 1664), ("4:3", 1472, 1104),
                    ("3:4", 1104, 1472), ("3:2", 1584, 1056), ("2:3", 1056, 1584))),
)

RATIOS = (("1:1", 1, 1), ("4:3", 4, 3), ("3:4", 3, 4), ("3:2", 3, 2), ("2:3", 2, 3),
          ("16:9", 16, 9), ("9:16", 9, 16), ("21:9", 21, 9), ("9:21", 9, 21))
# Named by the long side, as people say "2K".
TIERS = (("Fast", 768), ("Standard", 1024), ("Large", 1536), ("2K", 2048))


def can_edit(name: str) -> bool:
    fam = family(name)
    return fam is not None and fam.edit_command is not None


def family(name: str) -> Family | None:
    lowered = name.lower().replace("_", "-").replace("flux-2", "flux2").replace("qwen-image-2", "qwen-image")
    return next((f for f in FAMILIES if f.key in lowered), None)


def _multiple(value: float) -> int:
    return max(256, int(round(value / 16)) * 16)


def capabilities(name: str) -> dict | None:
    """Sizes, quality range and options for the picture page, for one model."""
    fam = family(name)
    if fam is None:
        return None
    sizes = []
    if fam.presets:
        for ratio, width, height in fam.presets:
            sizes.append({"ratio": ratio, "tiers": [{"name": "Native", "width": width, "height": height}]})
    else:
        for ratio, a, b in RATIOS:
            tiers = []
            for tier, long_side in TIERS:
                if long_side > fam.max_side:
                    continue
                short = long_side * min(a, b) / max(a, b)
                width, height = (long_side, short) if a >= b else (short, long_side)
                tiers.append({"name": tier, "width": _multiple(width), "height": _multiple(height)})
            sizes.append({"ratio": ratio, "tiers": tiers})
    return {"family": fam.label, "steps": {"default": fam.steps, "min": fam.steps_range[0], "max": fam.steps_range[1]},
            "guidance": None if fam.guidance is None else {"default": fam.guidance, "min": 1.0, "max": 10.0},
            "negative": fam.negative, "edit": fam.edit_command is not None, "img2img": fam.img2img,
            "edit_only": fam.command == fam.edit_command, "max_side": fam.max_side, "sizes": sizes}


def clean_size(width: int, height: int, max_side: int = 2048) -> tuple[int, int]:
    """Sizes the models accept: multiples of 16 between 256 and the family's largest side."""
    def fix(value: int) -> int:
        return max(256, min(max_side, int(value) // 16 * 16))
    return fix(width), fix(height)


_PROGRESS = re.compile(r"(\d+)/(\d+) \[")


def parse_progress(text: str) -> tuple[int, int] | None:
    """The step counter in the engine's progress bar, such as '4/9 ['."""
    found = _PROGRESS.findall(text)
    return (int(found[-1][0]), int(found[-1][1])) if found else None


def png_size(path: Path) -> tuple[int | None, int | None]:
    """Width and height from a PNG's header (an edit keeps the photo's own size)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(24)
    except OSError:
        return None, None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None, None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


# 4K: SeedVR2 3B (Apache-2.0), a dedicated upscaler. Only its two weight files are downloaded.
UPSCALER_REPO = "numz/SeedVR2_comfyUI"
UPSCALER_FILES = ("seedvr2_ema_3b_fp16.safetensors", "ema_vae_fp16.safetensors")
UPSCALER_SIZE = "7.3 GB"


def upscale(model_path: Path, source: Path, output: Path, *, resolution: int, on_progress=None) -> None:
    """Enlarge a picture so its short side is ``resolution`` pixels (2160 makes 16:9 into 3840 x 2160)."""
    bin_dir = find_bin()
    if bin_dir is None:
        raise RuntimeError("the image engine is not installed on this Mac")
    # 4K needs more memory than a 24 GB Mac has free at full precision: 8-bit weights and the low-memory
    # mode (as the upscaler's own guide advises for large sizes) keep it inside memory instead of swapping.
    cmd = [str(bin_dir / "mflux-upscale-seedvr2"), "--model", str(model_path), "--image-path", str(source),
           "--resolution", str(resolution), "--output", str(output), "--quantize", "8", "--low-ram"]
    _run_engine(cmd, output, on_progress)


def _run_engine(cmd: list[str], output: Path, on_progress) -> None:
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env=os.environ | {"HF_HUB_OFFLINE": "1"})
    tail = b""
    # The progress bar redraws with carriage returns: read raw pieces and look for "step/total [".
    while True:
        piece = process.stdout.read1(4096) if hasattr(process.stdout, "read1") else process.stdout.read(4096)
        if not piece:
            break
        tail = (tail + piece)[-4000:]
        if on_progress is not None:
            found = parse_progress(tail[-300:].decode("utf-8", "replace"))
            if found:
                on_progress(*found)
    process.wait()
    if process.returncode != 0 or not output.is_file():
        lines = [l for l in tail.decode("utf-8", "replace").replace("\r", "\n").splitlines() if l.strip()][-3:]
        raise RuntimeError("the image engine failed: " + " | ".join(lines))


def find_bin(extra: list[Path] | None = None) -> Path | None:
    candidates = [config.config_dir() / "engines" / "mflux" / "bin"]
    candidates += extra if extra is not None else [_REPO_ROOT / ".engines" / "mflux" / "bin"]
    return next((p for p in candidates if (p / "mflux-generate-z-image-turbo").is_file()), None)


def command(bin_dir: Path, name: str, model_path: Path, prompt: str, output: Path, *,
            width: int | None, height: int | None, steps: int | None, seed: int | None,
            source: Path | None = None, guidance: float | None = None, negative: str | None = None,
            strength: float | None = None, edit: bool = True) -> list[str]:
    """The engine command. With a photo: edit it from words if the family can, else start from it."""
    fam = family(name)
    if fam is None:
        raise RuntimeError(f"{name} is not an image model family this version can run")
    editing = source is not None and edit and fam.edit_command is not None
    if source is not None and not editing and not fam.img2img:
        raise RuntimeError(f"{name} cannot start from a photo")
    if source is not None and strength is None and fam.edit_command is None:
        raise RuntimeError(f"{name} cannot edit photos; use a FLUX.2 klein model")
    program = fam.edit_command if editing else fam.command
    low, high = fam.steps_range
    cmd = [str(bin_dir / program), "--model", str(model_path), "--prompt", prompt,
           "--steps", str(max(low, min(high, int(steps))) if steps else fam.steps), "--output", str(output), *fam.extra]
    if editing:
        cmd += ["--image-paths", str(source)]
    elif source is not None:
        cmd += ["--image-path", str(source), "--image-strength", str(round(float(strength), 2))]
    if width and height:  # an edit keeps the photo's own size unless told otherwise
        cmd += ["--width", str(width), "--height", str(height)]
    if seed is not None:
        cmd += ["--seed", str(seed)]
    if fam.guidance is not None:
        cmd += ["--guidance", str(round(float(guidance if guidance is not None else fam.guidance), 2))]
    if fam.negative and negative:
        cmd += ["--negative-prompt", negative]
    return cmd


def run(name: str, model_path: Path, prompt: str, output: Path, *, width: int | None = 1024,
        height: int | None = 1024, steps: int | None = None, seed: int | None = None,
        source: Path | None = None, guidance: float | None = None, negative: str | None = None,
        strength: float | None = None, edit: bool = True, on_progress=None) -> None:
    bin_dir = find_bin()
    if bin_dir is None:
        raise RuntimeError("the image engine is not installed on this Mac")
    cmd = command(bin_dir, name, model_path, prompt, output, width=width, height=height, steps=steps, seed=seed,
                  source=source, guidance=guidance, negative=negative, strength=strength, edit=edit)
    _run_engine(cmd, output, on_progress)
