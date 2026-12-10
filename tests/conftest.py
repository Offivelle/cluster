import pytest


@pytest.fixture(autouse=True)
def no_real_notifications(monkeypatch):
    """Tests must never pop up notifications on the developer's Mac or send them anywhere."""
    from orchard import notify

    monkeypatch.setattr(notify, "mac_notification", lambda text: None)
    monkeypatch.setattr(notify, "phone_notification", lambda text, topic, transport=None: None)


@pytest.fixture(autouse=True)
def no_real_engine_installs(monkeypatch):
    """Tests see every engine as installed and never download one (about 1 GB each).

    A test about installing engines replaces these two with its own."""
    from orchard.daemon import app

    monkeypatch.setattr(app, "_engine_present", lambda which: True)
    monkeypatch.setattr(app, "_install_engine", lambda which: False)
