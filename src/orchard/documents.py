"""Chat with your documents: split into passages, indexed locally, answered with sources.

Everything stays on the Mac: files are read here, passages are turned into
vectors by a local embedding model, and the answer comes from a local (or
chosen) chat model given only the most relevant passages.
"""

from __future__ import annotations

import io
import json
import math
import re
import sqlite3
import threading
import time
from pathlib import Path

from orchard import config

CHUNK = 1200
OVERLAP = 200
MAX_FILE_BYTES = 25 * 1024 * 1024
_lock = threading.Lock()


def _db() -> sqlite3.Connection:
    path = config.config_dir() / "documents.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS passages (collection TEXT, source TEXT, position INTEGER,"
               " text TEXT, vector TEXT, embed_model TEXT, added REAL)")
    return db


OFFICE_TYPES = (".docx", ".pptx", ".xlsx", ".xls", ".epub", ".msg", ".odt")


def _office_text(suffix: str, data: bytes) -> str:
    """Word, PowerPoint, Excel and the like, read by the "Read any file" tool (MarkItDown)."""
    import tempfile

    from orchard.tools import kits

    if not kits.installed("files"):
        raise ValueError("reading this kind of file needs the Read any file tool: Set up, Install what is missing")
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / f"file{suffix}"
        path.write_bytes(data)
        try:
            return kits.read_file(path)["text"]
        except RuntimeError as err:
            raise ValueError(str(err)) from None


def extract_text(filename: str, data: bytes) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"{filename} is larger than 25 MB")
    suffix = Path(filename).suffix.lower()
    if suffix in OFFICE_TYPES:
        return _office_text(suffix, data)
    if filename.lower().endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def split(text: str, size: int = CHUNK, overlap: int = OVERLAP) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
    if not text:
        return []
    passages, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end))
            if cut > start + size // 2:
                end = cut + 1
        passages.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [p for p in passages if p]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def add(collection: str, source: str, passages: list[str], vectors: list[list[float]], embed_model: str) -> int:
    with _lock, _db() as db:
        db.execute("DELETE FROM passages WHERE collection=? AND source=?", (collection, source))
        db.executemany("INSERT INTO passages VALUES (?,?,?,?,?,?,?)", [
            (collection, source, i, p, json.dumps(v), embed_model, time.time())
            for i, (p, v) in enumerate(zip(passages, vectors))])
    return len(passages)


def collections() -> list[dict]:
    with _db() as db:
        rows = db.execute("SELECT collection, COUNT(DISTINCT source), COUNT(*), MAX(embed_model)"
                          " FROM passages GROUP BY collection ORDER BY collection").fetchall()
    return [{"name": r[0], "files": r[1], "passages": r[2], "embed_model": r[3]} for r in rows]


def sources(collection: str) -> list[str]:
    with _db() as db:
        return [r[0] for r in db.execute(
            "SELECT DISTINCT source FROM passages WHERE collection=? ORDER BY source", (collection,))]


def files(collection: str) -> list[dict]:
    with _db() as db:
        rows = db.execute("SELECT source, COUNT(*), MAX(added) FROM passages WHERE collection=? GROUP BY source ORDER BY source",
                          (collection,)).fetchall()
    return [{"source": r[0], "passages": r[1], "added": r[2]} for r in rows]


def remove_source(collection: str, source: str) -> int:
    with _lock, _db() as db:
        return db.execute("DELETE FROM passages WHERE collection=? AND source=?", (collection, source)).rowcount


def remove(collection: str) -> None:
    with _lock, _db() as db:
        db.execute("DELETE FROM passages WHERE collection=?", (collection,))


def search(collection: str, vector: list[float], top: int = 6) -> list[dict]:
    with _db() as db:
        rows = db.execute("SELECT source, position, text, vector FROM passages WHERE collection=?",
                          (collection,)).fetchall()
    scored = sorted(((cosine(vector, json.loads(r[3])), r) for r in rows), key=lambda x: -x[0])
    return [{"source": r[0], "position": r[1], "text": r[2], "score": round(s, 3)} for s, r in scored[:top]]


def embed_model_of(collection: str) -> str | None:
    found = [c["embed_model"] for c in collections() if c["name"] == collection]
    return found[0] if found else None


def prompt(question: str, passages: list[dict]) -> list[dict]:
    context = "\n\n".join(f"[{i + 1}] ({p['source']})\n{p['text']}" for i, p in enumerate(passages))
    return [
        {"role": "system", "content": "Answer using only the numbered passages from the person's own "
         "documents. Cite passages like [1]. If they do not contain the answer, say so."},
        {"role": "user", "content": f"Passages:\n\n{context}\n\nQuestion: {question}"},
    ]
