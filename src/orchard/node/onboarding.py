"""What this Mac still needs before it is fully set up.

The first-run wizard asks for this to decide which steps are left. Pure functions over
config and a few file checks, so they are easy to test; ``state()`` wires them together.
"""

from __future__ import annotations

from pathlib import Path


def engine_installed(engines_dir: Path, folder: str) -> bool:
    """An engine is installed once its Python (or binary) is in ``engines/<folder>``."""
    return (engines_dir / folder / "bin" / "python").is_file()


def readings_installed(engines_dir: Path) -> bool:
    return (engines_dir / "macmon" / "macmon").is_file()


def steps_left(engines_dir: Path, stores: list[str], peers: list[str], model_count: int,
               dev_engines: Path | None = None) -> dict:
    """Each part of setup, done or not. ``dev_engines`` is the in-repo .engines used in development."""
    def has_engine(folder: str) -> bool:
        if engine_installed(engines_dir, folder):
            return True
        return dev_engines is not None and (dev_engines / folder / "bin" / "python").is_file()

    text = has_engine("omlx")
    parts = {
        "store": bool(stores),
        "text_engine": text,
        "images_engine": has_engine("mflux"),
        "readings": readings_installed(engines_dir) or (
            dev_engines is not None and (dev_engines / "macmon" / "macmon").is_file()),
        "model": model_count > 0,
        "second_mac": bool(peers),
    }
    # "Fresh" means the essentials are missing: no engine or no model or no folder. Adding a
    # second Mac is optional, so it never by itself makes a Mac look unfinished.
    fresh = not (parts["store"] and parts["text_engine"] and parts["model"])
    return {"parts": parts, "fresh": fresh}


def state(engines_dir: Path, stores: list[str], peers: list[str], model_count: int,
          dev_engines: Path | None = None) -> dict:
    return steps_left(engines_dir, stores, peers, model_count, dev_engines)
