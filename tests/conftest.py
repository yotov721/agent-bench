from contextlib import contextmanager
from types import SimpleNamespace as NS

import pytest

import tracing


class FakeLangfuse:
    """Records what tracing.py sends to Langfuse, in place of the real client."""

    def __init__(self):
        self.attributes = []  # one dict per propagate_attributes() call
        self.scores = []

    @contextmanager
    def propagate_attributes(self, **attributes):
        self.attributes.append(attributes)
        yield

    @contextmanager
    def start_as_current_observation(self, **_):
        yield NS(trace_id="trace-1", update=lambda **fields: None)

    def create_score(self, **score):
        self.scores.append(score)

    def flush(self):
        pass


@pytest.fixture
def no_tracing(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)


@pytest.fixture
def langfuse(monkeypatch):
    """Switch tracing on, with a fake Langfuse that records every call."""
    import langfuse as sdk

    fake = FakeLangfuse()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setattr(tracing, "_client", lambda: fake)
    monkeypatch.setattr(sdk, "propagate_attributes", fake.propagate_attributes)
    return fake
