from pathlib import Path

from orchard.node import onboarding


def make_engine(root: Path, folder: str) -> None:
    (root / folder / "bin").mkdir(parents=True, exist_ok=True)
    (root / folder / "bin" / "python").write_text("")


def test_fresh_mac_has_everything_left(tmp_path):
    s = onboarding.state(tmp_path / "engines", stores=[], peers=[], model_count=0)
    assert s["fresh"] is True
    assert s["parts"] == {"store": False, "text_engine": False, "images_engine": False,
                          "readings": False, "model": False, "second_mac": False}


def test_a_set_up_mac_is_not_fresh(tmp_path):
    engines = tmp_path / "engines"
    make_engine(engines, "omlx")
    s = onboarding.state(engines, stores=["/Models"], peers=[], model_count=3)
    assert s["fresh"] is False
    assert s["parts"]["text_engine"] and s["parts"]["store"] and s["parts"]["model"]
    assert s["parts"]["images_engine"] is False  # optional, still shown as not done
    assert s["parts"]["second_mac"] is False


def test_second_mac_alone_does_not_finish_setup(tmp_path):
    s = onboarding.state(tmp_path / "engines", stores=[], peers=["http://other"], model_count=0)
    assert s["parts"]["second_mac"] is True
    assert s["fresh"] is True  # still missing engine, folder and model


def test_dev_engines_folder_counts(tmp_path):
    dev = tmp_path / ".engines"
    make_engine(dev, "omlx")
    s = onboarding.state(tmp_path / "engines", stores=["/m"], peers=[], model_count=1, dev_engines=dev)
    assert s["parts"]["text_engine"] is True
    assert s["fresh"] is False
