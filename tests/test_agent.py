import json

import pytest
from fake_llm import FakeClient, reply, tool_call

import agent
from evals import run_evals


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


# The tool definitions every request carried when the published results were made (tools.py on main before the
# opt-in navigation tools). Default runs must send exactly these, or new results stop being comparable.
PUBLISHED_TOOLS = [
    ("list_dir", "List files and directories at a path (relative to the workspace root).",
     {"path": {"type": "string", "description": "Directory path, '.' for the root."}}, ["path"]),
    ("read_file", "Read a text file and return its contents.", {"path": {"type": "string"}}, ["path"]),
    ("write_file", "Create or overwrite a file with the given content. Creates parent directories.",
     {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    ("edit_file", "Replace one exact occurrence of old_string with new_string in a file. Fails if old_string is "
                  "missing or appears more than once, so include enough context to be unique.",
     {"path": {"type": "string"}, "old_string": {"type": "string"}, "new_string": {"type": "string"}},
     ["path", "old_string", "new_string"]),
    ("run_shell", "Run a shell command in the workspace root and return exit code, stdout and stderr. The user must "
                  "approve each command. stdin is closed; background processes are stopped when the command returns.",
     {"command": {"type": "string"}}, ["command"]),
]


def test_default_tools_are_the_ones_the_published_results_used():
    expected = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object", "properties": properties, "required": required, "additionalProperties": False
                },
            },
        }
        for name, description, properties, required in PUBLISHED_TOOLS
    ]
    assert agent.OPENAI_TOOLS == expected
    assert json.dumps(agent.OPENAI_TOOLS) == json.dumps(expected)  # same key order too, so the same request bytes


def test_requests_carry_the_nav_tools_only_when_asked(root, monkeypatch):
    for nav_tools, expected in [(False, agent.OPENAI_TOOLS), (True, agent.NAV_OPENAI_TOOLS)]:
        fake = FakeClient([reply("Done.")])
        monkeypatch.setattr(agent, "client", fake)
        agent.respond("fake", [{"role": "user", "content": "go"}], root, auto_approve=True, nav_tools=nav_tools)
        assert fake.requests[0]["tools"] == expected
    assert "search" in [t["function"]["name"] for t in agent.NAV_OPENAI_TOOLS]


def test_search_is_unknown_without_nav_tools(root):
    msg = agent.run_tool(root, tool_call("search", '{"pattern": "x"}'), auto_approve=True)
    assert msg["content"] == "Error: Unknown tool 'search'."
    msg = agent.run_tool(root, tool_call("search", '{"pattern": "x"}'), auto_approve=True, nav_tools=True)
    assert msg["content"] == "No matches."


def test_nav_tools_runs_are_saved_to_their_own_results_file():
    assert run_evals.results_path("poolside/laguna-s-2.1:free").name == "poolside-laguna-s-2-1-free.json"
    assert run_evals.results_path("poolside/laguna-s-2.1:free", nav_tools=True).name == (
        "poolside-laguna-s-2-1-free+nav-tools.json"
    )


def run(monkeypatch, root, replies, loop_guard):
    monkeypatch.setattr(agent, "client", FakeClient(replies))
    messages = [{"role": "user", "content": "go"}]
    stats = agent.respond("fake", messages, root, auto_approve=True, loop_guard=loop_guard)
    nudges = [m["content"] for m in messages[1:] if m["role"] == "user"]
    return stats, messages, nudges


def assert_valid_history(messages):
    """Every tool call has a result, so the history can be sent to the API again."""
    for i, m in enumerate(messages):
        for call in m.get("tool_calls", []):
            assert any(r.get("tool_call_id") == call["id"] for r in messages[i + 1:])


def same_call(times, name="list_dir", arguments='{"path": "."}'):
    return [reply(tool_calls=[tool_call(name, arguments, id=f"c{i}")]) for i in range(times)]


def test_loop_guard_is_off_by_default(root, monkeypatch):
    stats, _, nudges = run(monkeypatch, root, same_call(8) + [reply("")], loop_guard=False)
    assert stats["ended"] == "done" and stats["steps"] == 9
    assert nudges == [] and "nudges" not in stats


def test_repeated_tool_call_gets_one_nudge_then_ends_the_run(root, monkeypatch):
    # The arguments are the same call written differently: key order and spacing must not matter.
    replies = same_call(3) + same_call(2) + same_call(1, arguments='{ "path" : "." }')
    stats, messages, nudges = run(monkeypatch, root, replies, loop_guard=True)
    assert stats["ended"] == "no_progress" and stats["steps"] == 6 and stats["nudges"] == 1
    assert len(nudges) == 1 and "same tool call" in nudges[0]
    assert messages[7]["content"] == nudges[0]  # sent right after the third call's result
    assert_valid_history(messages)


def test_model_that_recovers_after_the_nudge_finishes_normally(root, monkeypatch):
    stats, _, nudges = run(monkeypatch, root, same_call(3) + [reply("Done.")], loop_guard=True)
    assert stats["ended"] == "done" and stats["nudges"] == 1 and len(nudges) == 1


def test_different_calls_are_not_repeats(root, monkeypatch):
    replies = [
        reply(tool_calls=[tool_call("list_dir", '{"path": "."}')]),
        reply(tool_calls=[tool_call("read_file", '{"path": "a.txt"}')]),
    ] * 3 + [reply("Done.")]
    stats, _, nudges = run(monkeypatch, root, replies, loop_guard=True)
    assert stats["ended"] == "done" and nudges == []


def test_rewriting_the_same_file_gets_a_nudge_then_ends_the_run(root, monkeypatch):
    def write(i, path="a.py"):
        return reply(tool_calls=[tool_call("write_file", json.dumps({"path": path, "content": f"v{i}"}), id=f"w{i}")])

    replies = [write(i, path="a.py" if i % 2 else "./a.py") for i in range(agent.REWRITE_LIMIT)]
    replies += [write(i) for i in range(agent.REWRITE_LIMIT, 2 * agent.REWRITE_LIMIT)]
    stats, messages, nudges = run(monkeypatch, root, replies, loop_guard=True)
    assert len(nudges) == 1 and f"changed a.py {agent.REWRITE_LIMIT} times" in nudges[0]
    assert stats["ended"] == "no_progress" and stats["steps"] == 2 * agent.REWRITE_LIMIT
    assert_valid_history(messages)


def test_empty_reply_gets_a_continue_nudge_then_ends_the_run(root, monkeypatch):
    stats, messages, nudges = run(monkeypatch, root, [reply(""), reply("  ")], loop_guard=True)
    assert stats["ended"] == "no_progress" and stats["steps"] == 2
    assert nudges == [agent.NUDGE_EMPTY]


def test_reply_cut_off_with_nothing_usable_is_nudged_to_continue(root, monkeypatch):
    cut_off = reply("", tool_calls=[tool_call("list_dir", '{"path": "."}')], finish_reason="length")
    stats, messages, nudges = run(monkeypatch, root, [cut_off, reply("Done.")], loop_guard=True)
    assert stats["ended"] == "done" and nudges == [agent.NUDGE_EMPTY]
    assert_valid_history(messages)


def test_loop_guard_reaches_the_agent_from_an_eval_trial(root, monkeypatch):
    monkeypatch.setattr(agent, "client", FakeClient([reply(""), reply("")]))
    result = run_evals.run_trial(run_evals.TASKS_DIR / "01_fix_empty_list", "fake", loop_guard=True)
    assert result["ended"] == "no_progress" and result["nudges"] == 1


def test_loop_guard_runs_are_saved_to_their_own_results_file():
    assert run_evals.results_path("poolside/laguna-s-2.1:free").name == "poolside-laguna-s-2-1-free.json"
    assert run_evals.results_path("poolside/laguna-s-2.1:free", loop_guard=True).name == (
        "poolside-laguna-s-2-1-free+loop-guard.json"
    )
    assert run_evals.results_path("a/b", nav_tools=True, loop_guard=True).name == "a-b+nav-tools+loop-guard.json"
