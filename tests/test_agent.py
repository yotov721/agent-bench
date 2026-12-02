import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import agent


def tool_call(name, arguments, id="c1"):
    return NS(id=id, type="function", function=NS(name=name, arguments=arguments))


def reply(content="", tool_calls=None, finish_reason=None):
    finish_reason = finish_reason or ("tool_calls" if tool_calls else "stop")
    message = NS(content=content, tool_calls=tool_calls, model_dump=lambda **kw: {"content": content})
    return NS(choices=[NS(message=message, finish_reason=finish_reason)], usage=None)


class FakeClient:
    """Replays a scripted list of replies in place of the OpenAI client."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.replies.pop(0)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    return tmp_path.resolve()


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("run_shell", '{"cmd": "ls"}'),  # misnamed argument
        ("read_file", '"stats.py"'),  # valid JSON, but not an object
        ("write_file", '["a.py"]'),
        ("edit_file", '{"path": "a.py"}'),  # missing arguments
    ],
)
@pytest.mark.parametrize("auto_approve", [True, False])
def test_malformed_tool_call_is_returned_as_an_error(root, monkeypatch, name, arguments, auto_approve):
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    msg = agent.run_tool(root, tool_call(name, arguments), auto_approve=auto_approve)
    assert msg["role"] == "tool" and msg["tool_call_id"] == "c1"
    assert msg["content"].startswith("Error:")


def test_malformed_tool_call_does_not_abort_an_eval_trial(root, monkeypatch):
    import run_evals

    fake = FakeClient([reply(tool_calls=[tool_call("run_shell", '{"cmd": "ls"}')]), reply("I give up.")])
    monkeypatch.setattr(agent, "client", fake)
    result = run_evals.run_trial(run_evals.TASKS_DIR / "01_fix_empty_list", "fake")
    assert result["error"] is None
    assert result["tool_calls"] == 1 and result["ended"] == "done"
    assert fake.requests[1]["messages"][-1]["content"].startswith("Error:")


def test_truncated_reply_with_tool_calls_leaves_a_valid_history(root, monkeypatch):
    cut_off = reply("partial", tool_calls=[tool_call("list_dir", '{"path": "."}')], finish_reason="length")
    monkeypatch.setattr(agent, "client", FakeClient([cut_off]))
    messages = [{"role": "user", "content": "go"}]
    stats = agent.respond("fake", messages, root, auto_approve=True)
    assert stats["ended"] == "length" and stats["tool_calls"] == 0
    assert messages[-1] == {"role": "assistant", "content": "partial"}
    assert all("tool_calls" not in m for m in messages)
