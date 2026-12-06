from pathlib import Path

import tracing


def test_tracing_is_off_without_langfuse_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert not tracing.enabled()


def test_disabled_session_has_no_trace_id_and_accepts_updates(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    with tracing.session() as session, tracing.generation("m", []) as gen, tracing.tool_span("t", {}) as span:
        gen.update(output=[])
        span.update(output="x", is_error=True)
        assert session.trace_id is None


def test_placeholder_keys_from_env_example_are_not_set():
    # A copied .env.example must not switch tracing on with invalid keys.
    env_example = (Path(__file__).resolve().parent.parent / ".env.example").read_text()
    active = [line for line in env_example.splitlines() if line.startswith("LANGFUSE_")]
    assert active == []


def test_session_tags_the_trace(langfuse):
    metadata = {"task": "01_fix_empty_list", "model": "m", "trial": "2"}
    with tracing.session(trace_name="01_fix_empty_list", tags=["m", "01_fix_empty_list"], metadata=metadata) as s:
        assert s.trace_id == "trace-1"
    [attributes] = langfuse.attributes
    assert attributes.pop("session_id")
    assert attributes == {"trace_name": "01_fix_empty_list", "tags": ["m", "01_fix_empty_list"], "metadata": metadata}


def test_session_without_attributes_sets_only_the_session_id(langfuse):
    with tracing.session():
        pass
    assert list(langfuse.attributes[0]) == ["session_id"]


def test_score_is_posted_to_the_trace(langfuse):
    tracing.score("trace-1", "passed", 1, "BOOLEAN")
    assert langfuse.scores == [
        {"trace_id": "trace-1", "name": "passed", "value": 1, "data_type": "BOOLEAN", "comment": None}
    ]


def test_score_without_a_trace_does_nothing(langfuse):
    tracing.score(None, "passed", 1, "BOOLEAN")
    assert langfuse.scores == []


def test_score_does_nothing_when_tracing_is_off(no_tracing, monkeypatch):
    def fail():
        raise AssertionError("the Langfuse client must not be created when tracing is off")

    monkeypatch.setattr(tracing, "_client", fail)
    tracing.score("trace-1", "passed", 1, "BOOLEAN")
