import socket

import pytest

from tests.fake_tasmota import FakePlug

# Fixtures shared across files. Each lives beside the tests it was written for; importing it
# here makes it available to every test file without an import of its own.
from tests.test_actions_web import live  # noqa: F401
from tests.test_agent_tools import tools  # noqa: F401
from tests.test_app import client  # noqa: F401
from tests.test_jobs import app  # noqa: F401
from tests.test_plan_web import home  # noqa: F401
from tests.test_settings_web import signed_in  # noqa: F401


@pytest.fixture(autouse=True)
def no_api_key(monkeypatch):
    """Tests never reach the real model, even when run with the key in the environment."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


LOCAL = ("127.0.0.1", "::1", "localhost")
_connect = socket.socket.connect


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests reach only this machine. A call to anywhere else fails at once, so a test that
    forgets a fake fails fast instead of waiting out a timeout."""

    def connect(self, address):  # a UDP connect sends nothing: it only finds this machine's IP
        if self.type == socket.SOCK_STREAM and address[0] not in LOCAL:
            raise OSError(f"Tests do not use the network: {address[0]}")
        return _connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture
def plug():
    """A running fake plug; stopped after the test."""
    p = FakePlug(power_w=10.0)
    p.start()
    yield p
    p.stop()


@pytest.fixture
def quiet_jobs(monkeypatch):
    """The slow job passes (watch, look, learn, change check) do nothing: for tests of when
    another job runs, not of what these do."""
    from wattsitter import jobs

    for name in ("watch_pass", "look_pass", "learn_pass", "change_check", "timer_check"):
        monkeypatch.setattr(jobs, name, lambda *a, **k: [])
