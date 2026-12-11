"""Keep CI and local snapshot renders independent of terminal defaults."""

import os

import pytest

from burrow.notifications import Notifier, runtime

os.environ.setdefault("TERM", "xterm-256color")


@pytest.fixture(autouse=True)
def quiet_notifications(monkeypatch):
    monkeypatch.setenv("BURROW_NOTIFY", "0")
    monkeypatch.setattr(
        runtime,
        "notifier",
        lambda toast, session, ring, write: Notifier((toast,), session),
    )
