"""Big model files come from the other Mac in four parts at once (a single stream is slow)."""
import hashlib
import re

import httpx

from orchard.store import fetch


def server(data: bytes, ranges=True, seen=None):
    def handler(request):
        wanted = request.headers.get("range")
        if seen is not None:
            seen.append(wanted)
        if wanted and ranges:
            start, end = map(int, re.match(r"bytes=(\d+)-(\d+)", wanted).groups())
            return httpx.Response(206, content=data[start:end + 1])
        return httpx.Response(200, content=data)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_a_big_file_arrives_in_four_parts_and_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "PARALLEL_FROM", 1000)
    data = bytes(range(256)) * 40 + b"tail"  # 10244 bytes: the last part is shorter
    seen, progress = [], []
    sha = fetch.fetch(server(data, seen=seen), "http://mac/api/model-file", {}, tmp_path / "w", len(data),
                      progress.append)
    assert (tmp_path / "w").read_bytes() == data and sha == hashlib.sha256(data).hexdigest()
    assert sorted(seen) == sorted(["bytes=0-2560", "bytes=2561-5121", "bytes=5122-7682", "bytes=7683-10243"])
    assert sum(progress) == len(data)


def test_a_mac_that_sends_whole_files_only_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "PARALLEL_FROM", 1000)
    data = b"x" * 5000
    progress = []
    sha = fetch.fetch(server(data, ranges=False), "http://mac/f", {}, tmp_path / "w", len(data), progress.append)
    assert (tmp_path / "w").read_bytes() == data and sha == hashlib.sha256(data).hexdigest()
    assert sum(progress) == len(data)  # the abandoned parts were taken back off


def test_small_files_come_in_one_stream(tmp_path):
    seen = []
    fetch.fetch(server(b"small", seen=seen), "http://mac/f", {}, tmp_path / "w", 5)
    assert seen == [None] and (tmp_path / "w").read_bytes() == b"small"
