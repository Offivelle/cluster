from pathlib import Path

from orchard.engines import omlx
from orchard.store.scanner import FoundModel


def model(name, path, usable=True, source="store"):
    return FoundModel(name, Path(path), source, "mlx" if usable else "gguf", usable, "", 1)


def test_engine_id_round_trip():
    assert omlx.engine_id("mlx-community/Qwen3-0.6B-4bit") == "mlx-community--Qwen3-0.6B-4bit"
    assert omlx.model_name("mlx-community--Qwen3-0.6B-4bit") == "mlx-community/Qwen3-0.6B-4bit"


def test_sync_view_links_usable_models_only(tmp_path):
    a = tmp_path / "a"; a.mkdir()
    b = tmp_path / "b"; b.mkdir()
    view = tmp_path / "view"
    changed = omlx.sync_view(view, [model("org/a", a), model("org/b", b, usable=False)])
    assert changed is True
    assert [p.name for p in view.iterdir()] == ["org--a"]
    assert (view / "org--a").resolve() == a.resolve()


def test_sync_view_reports_no_change_and_removes_stale_links(tmp_path):
    a = tmp_path / "a"; a.mkdir()
    c = tmp_path / "c"; c.mkdir()
    view = tmp_path / "view"
    omlx.sync_view(view, [model("org/a", a)])
    assert omlx.sync_view(view, [model("org/a", a)]) is False
    assert omlx.sync_view(view, [model("org/c", c)]) is True
    assert [p.name for p in view.iterdir()] == ["org--c"]


def test_sync_view_repoints_moved_model_and_prefers_first_copy(tmp_path):
    a = tmp_path / "a"; a.mkdir()
    b = tmp_path / "b"; b.mkdir()
    view = tmp_path / "view"
    omlx.sync_view(view, [model("org/m", a)])
    assert omlx.sync_view(view, [model("org/m", b), model("org/m", a, source="hf-cache")]) is True
    assert (view / "org--m").resolve() == b.resolve()


def test_sync_view_never_deletes_real_folders(tmp_path):
    view = tmp_path / "view"
    (view / "real").mkdir(parents=True)
    (view / "real" / "keep.txt").write_text("x")
    omlx.sync_view(view, [])
    assert (view / "real" / "keep.txt").exists()


def test_command_binds_to_this_mac_only(tmp_path):
    cmd = omlx.command(Path("/e/omlx"), tmp_path / "view", tmp_path / "data", 7440, "k")
    assert cmd[:2] == ["/e/omlx", "serve"]
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"
    assert "--headless" in cmd
    assert cmd[cmd.index("--api-key") + 1] == "k"


def test_find_binary_prefers_configured_location(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "cfg"))
    assert omlx.find_binary(extra=[tmp_path / "nope"]) is None
    fallback = tmp_path / "fb" / "omlx"
    fallback.parent.mkdir(); fallback.write_text("")
    assert omlx.find_binary(extra=[fallback]) == fallback
    main = tmp_path / "cfg" / "engines" / "omlx" / "bin" / "omlx"
    main.parent.mkdir(parents=True); main.write_text("")
    assert omlx.find_binary(extra=[fallback]) == main
