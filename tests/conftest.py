import pytest


@pytest.fixture(autouse=True)
def no_real_notifications(monkeypatch):
    """Tests must never pop up notifications on the developer's Mac or send them anywhere."""
    from orchard import notify

    monkeypatch.setattr(notify, "mac_notification", lambda text: None)
    monkeypatch.setattr(notify, "phone_notification", lambda text, topic, transport=None: None)
