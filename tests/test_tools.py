import os
import time

import pytest

import tools
from tools import MAX_OUTPUT_CHARS, NEEDS_APPROVAL, TOOLS, ToolError, describe_call, execute


@pytest.fixture
def root(tmp_path):
    return tmp_path.resolve()  # resolved so macOS /var -> /private/var symlinks don't confuse the path check


def test_write_then_read_roundtrip(root):
    assert "Wrote 5 chars" in execute(root, "write_file", {"path": "a.txt", "content": "hello"})
    assert execute(root, "read_file", {"path": "a.txt"}) == "hello"


def test_write_creates_parent_directories(root):
    execute(root, "write_file", {"path": "x/y/z.txt", "content": "deep"})
    assert (root / "x" / "y" / "z.txt").read_text() == "deep"


def test_write_overwrites_existing_file(root):
    execute(root, "write_file", {"path": "a.txt", "content": "one"})
    execute(root, "write_file", {"path": "a.txt", "content": "two"})
    assert (root / "a.txt").read_text() == "two"


def test_read_missing_file_errors(root):
    with pytest.raises(ToolError, match="not a file"):
        execute(root, "read_file", {"path": "nope.txt"})


def test_read_binary_file_errors(root):
    (root / "b.bin").write_bytes(b"\xff\xfe\x00\x80")
    with pytest.raises(ToolError, match="not a text file"):
        execute(root, "read_file", {"path": "b.bin"})


def test_edit_binary_file_errors(root):
    (root / "b.bin").write_bytes(b"\xff\xfe\x00\x80")
    with pytest.raises(ToolError, match="not a text file"):
        execute(root, "edit_file", {"path": "b.bin", "old_string": "a", "new_string": "b"})
    assert (root / "b.bin").read_bytes() == b"\xff\xfe\x00\x80"


def test_read_truncates_large_files(root):
    (root / "big.txt").write_text("x" * (MAX_OUTPUT_CHARS + 500))
    out = execute(root, "read_file", {"path": "big.txt"})
    assert len(out) < MAX_OUTPUT_CHARS + 100
    assert "truncated 500 chars" in out


def test_list_dir_sorts_directories_first(root):
    (root / "b.txt").write_text("")
    (root / "a.txt").write_text("")
    (root / "zdir").mkdir()
    assert execute(root, "list_dir", {"path": "."}).splitlines() == ["zdir/", "a.txt", "b.txt"]


def test_list_dir_empty_and_not_a_directory(root):
    assert execute(root, "list_dir", {"path": "."}) == "(empty)"
    (root / "f.txt").write_text("")
    with pytest.raises(ToolError, match="not a directory"):
        execute(root, "list_dir", {"path": "f.txt"})


def test_edit_replaces_single_occurrence(root):
    (root / "f.txt").write_text("hello world")
    execute(root, "edit_file", {"path": "f.txt", "old_string": "world", "new_string": "there"})
    assert (root / "f.txt").read_text() == "hello there"


def test_edit_missing_string_errors_and_leaves_file(root):
    (root / "f.txt").write_text("hello")
    with pytest.raises(ToolError, match="not found"):
        execute(root, "edit_file", {"path": "f.txt", "old_string": "zzz", "new_string": "x"})
    assert (root / "f.txt").read_text() == "hello"


def test_edit_ambiguous_string_errors_and_leaves_file(root):
    (root / "f.txt").write_text("aa aa")
    with pytest.raises(ToolError, match="2 times"):
        execute(root, "edit_file", {"path": "f.txt", "old_string": "aa", "new_string": "b"})
    assert (root / "f.txt").read_text() == "aa aa"


def test_edit_missing_file_errors(root):
    with pytest.raises(ToolError, match="not a file"):
        execute(root, "edit_file", {"path": "nope.txt", "old_string": "a", "new_string": "b"})


@pytest.mark.parametrize("path", ["../outside.txt", "a/../../outside.txt", "/etc/passwd"])
def test_paths_outside_workspace_are_rejected(root, path):
    for name, args in [
        ("read_file", {"path": path}),
        ("write_file", {"path": path, "content": "x"}),
        ("list_dir", {"path": path}),
    ]:
        with pytest.raises(ToolError, match="outside the workspace"):
            execute(root, name, args)
    assert not (root.parent / "outside.txt").exists()


def test_symlink_escaping_workspace_is_rejected(root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside").resolve()
    (outside / "secret.txt").write_text("secret")
    (root / "link").symlink_to(outside)
    with pytest.raises(ToolError, match="outside the workspace"):
        execute(root, "read_file", {"path": "link/secret.txt"})


def test_paths_inside_workspace_with_dotdot_are_allowed(root):
    (root / "sub").mkdir()
    execute(root, "write_file", {"path": "sub/../a.txt", "content": "ok"})
    assert (root / "a.txt").read_text() == "ok"


def test_shell_reports_exit_code_stdout_and_stderr(root):
    out = execute(root, "run_shell", {"command": "echo out; echo err >&2; exit 3"})
    assert "exit code: 3" in out
    assert "out" in out and "err" in out


def test_shell_runs_in_workspace_root(root):
    (root / "marker.txt").write_text("")
    assert "marker.txt" in execute(root, "run_shell", {"command": "ls"})


def test_shell_timeout_becomes_tool_error(root, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_TIMEOUT", 0.2)
    with pytest.raises(ToolError, match="timed out"):
        execute(root, "run_shell", {"command": "sleep 5"})


def test_unknown_tool_errors(root):
    with pytest.raises(ToolError, match="Unknown tool"):
        execute(root, "format_disk", {})


def test_describe_call_summaries():
    assert describe_call("run_shell", {"command": "ls"}) == "run_shell: ls"
    assert describe_call("edit_file", {"path": "a.py", "old_string": "x", "new_string": "y"}) == "edit_file: a.py"
    assert describe_call("write_file", {"path": "a.py", "content": "abc"}) == "write_file: a.py (3 chars)"
    assert describe_call("read_file", {"path": "a.py"}) == "read_file: a.py"


def test_only_state_changing_tools_need_approval():
    assert NEEDS_APPROVAL == {"write_file", "edit_file", "run_shell"}


@pytest.mark.parametrize("nav_tools", [False, True])
def test_every_tool_definition_is_wellformed_and_dispatchable(root, nav_tools):
    definitions = tools.tool_definitions(nav_tools)
    names = [t["name"] for t in definitions]
    assert len(names) == len(set(names))
    for tool in definitions:
        # agent.py sends only name, description and input_schema, so any other key would silently never reach the API.
        assert set(tool) == {"name", "description", "input_schema"}
        schema = tool["input_schema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"])
        # The name must be handled by execute(): any error other than "Unknown tool" is fine here.
        try:
            execute(root, tool["name"], {k: "" for k in schema["properties"]}, nav_tools=nav_tools)
        except ToolError as e:
            assert "Unknown tool" not in str(e)
        except (OSError, KeyError):
            pass


def test_shell_does_not_see_api_keys(root, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-TEST")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-TEST")
    monkeypatch.setenv("AGENT_BENCH_HARMLESS", "visible")
    out = execute(root, "run_shell", {"command": "env"})
    assert "sk-or-TEST" not in out and "sk-lf-TEST" not in out
    assert "AGENT_BENCH_HARMLESS=visible" in out


def _wait_until_gone(pid, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_shell_does_not_read_the_terminal(root):
    read_end, write_end = os.pipe()
    os.write(write_end, b"typed\n")
    os.close(write_end)
    saved_stdin = os.dup(0)
    try:
        os.dup2(read_end, 0)
        out = execute(root, "run_shell", {"command": 'read x; echo "got:[$x]"'})
    finally:
        os.dup2(saved_stdin, 0)
        os.close(saved_stdin)
        os.close(read_end)
    assert "got:[]" in out
    assert "typed" not in out


def test_shell_returns_without_waiting_for_background_processes(root, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_TIMEOUT", 5)
    out = execute(root, "run_shell", {"command": "sleep 30 & echo $! > bg.pid; echo started"})
    assert out.startswith("exit code: 0")
    assert "started" in out
    assert _wait_until_gone(int((root / "bg.pid").read_text()))


def test_shell_timeout_kills_background_processes(root, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_TIMEOUT", 1)
    with pytest.raises(ToolError, match="timed out"):
        execute(root, "run_shell", {"command": "sleep 30 & echo $! > bg.pid; sleep 30"})
    assert _wait_until_gone(int((root / "bg.pid").read_text()))


def test_shell_leaves_no_background_processes(root):
    out = execute(root, "run_shell", {"command": "sleep 30 > /dev/null 2>&1 & echo $! > bg.pid"})
    assert out.startswith("exit code: 0")
    assert _wait_until_gone(int((root / "bg.pid").read_text()))


def nav(root, name, args):
    return execute(root, name, args, nav_tools=True)


def numbered_file(root, count, name="long.txt"):
    (root / name).write_text("".join(f"line {i}\n" for i in range(1, count + 1)))


def test_read_without_offset_or_limit_is_unchanged(root):
    numbered_file(root, 3)
    assert nav(root, "read_file", {"path": "long.txt"}) == "line 1\nline 2\nline 3\n"


def test_without_nav_tools_read_file_and_search_behave_as_before(root):
    numbered_file(root, 3)
    assert execute(root, "read_file", {"path": "long.txt", "offset": 2, "limit": 1}) == "line 1\nline 2\nline 3\n"
    (root / "big.txt").write_text("x" * (MAX_OUTPUT_CHARS + 500))
    assert execute(root, "read_file", {"path": "big.txt"}).endswith("\n... [truncated 500 chars]")
    with pytest.raises(ToolError, match="Unknown tool 'search'"):
        execute(root, "search", {"pattern": "line"})


def test_nav_tools_replace_read_file_and_add_search():
    names = [t["name"] for t in tools.tool_definitions(nav_tools=True)]
    assert names == ["list_dir", "read_file", "search", "write_file", "edit_file", "run_shell"]
    assert tools.tool_definitions() is TOOLS
    assert tools.PAGED_READ_FILE in tools.tool_definitions(nav_tools=True)


def test_read_truncation_says_how_to_read_the_rest(root):
    (root / "big.txt").write_text("x" * (MAX_OUTPUT_CHARS + 10))
    assert nav(root, "read_file", {"path": "big.txt"}).endswith("read the rest with offset and limit]")


def test_read_a_page_with_line_numbers(root):
    numbered_file(root, 10)
    out = nav(root, "read_file", {"path": "long.txt", "offset": 4, "limit": 2})
    assert out.splitlines() == ["     4\tline 4", "     5\tline 5", "... [lines 4-5 of 10; continue with offset=6]"]


def test_read_from_offset_to_the_end(root):
    numbered_file(root, 5)
    out = nav(root, "read_file", {"path": "long.txt", "offset": "4"})  # a number sent as a string is accepted
    assert out.splitlines() == ["     4\tline 4", "     5\tline 5"]


def test_read_with_only_a_limit_starts_at_line_one(root):
    numbered_file(root, 5)
    assert nav(root, "read_file", {"path": "long.txt", "limit": 1}).splitlines()[0] == "     1\tline 1"


def test_paged_read_stops_at_a_line_boundary_within_the_output_cap(root):
    (root / "wide.txt").write_text(("y" * 1000 + "\n") * 100)
    out = nav(root, "read_file", {"path": "wide.txt", "offset": 1})
    assert len(out) <= MAX_OUTPUT_CHARS + 100
    *lines, footer = out.splitlines()
    assert all(line.endswith("y" * 1000) for line in lines)
    assert footer == f"... [lines 1-{len(lines)} of 100; continue with offset={len(lines) + 1}]"


@pytest.mark.parametrize("args", [{"offset": 0}, {"limit": -1}, {"offset": 2.5}, {"limit": "ten"}, {"offset": True}])
def test_read_rejects_bad_offset_or_limit(root, args):
    numbered_file(root, 3)
    with pytest.raises(ToolError, match="whole number"):
        nav(root, "read_file", {"path": "long.txt", **args})


def test_read_offset_past_the_end_errors(root):
    numbered_file(root, 3)
    with pytest.raises(ToolError, match="past the end"):
        nav(root, "read_file", {"path": "long.txt", "offset": 4})
    (root / "empty.txt").write_text("")
    assert nav(root, "read_file", {"path": "empty.txt", "offset": 1}) == "(empty file)"


def test_search_returns_path_line_and_text(root):
    (root / "pkg").mkdir()
    (root / "pkg" / "a.py").write_text("import os\n\ndef total(xs):\n    return sum(xs)\n")
    (root / "b.txt").write_text("total: 3\n")
    assert nav(root, "search", {"pattern": r"total\b"}).splitlines() == [
        "b.txt:1: total: 3",
        "pkg/a.py:3: def total(xs):",
    ]


def test_search_filters_by_path_and_glob(root):
    (root / "pkg").mkdir()
    (root / "pkg" / "a.py").write_text("needle\n")
    (root / "pkg" / "a.txt").write_text("needle\n")
    (root / "c.py").write_text("needle\n")
    assert nav(root, "search", {"pattern": "needle", "path": "pkg", "glob": "*.py"}) == "pkg/a.py:1: needle"
    assert nav(root, "search", {"pattern": "needle", "path": "c.py"}) == "c.py:1: needle"


def test_search_ignore_case_and_no_matches(root):
    (root / "a.py").write_text("Hello\n")
    assert nav(root, "search", {"pattern": "(?i)hello"}) == "a.py:1: Hello"
    assert nav(root, "search", {"pattern": "hello"}) == "No matches."


def test_search_skips_binary_files_and_tool_folders(root):
    (root / "b.bin").write_bytes(b"\xff\xfeneedle")
    (root / "z.dat").write_bytes(b"needle\x00")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "a.py").write_text("needle\n")
    (root / "ok.py").write_text("needle\n")
    assert nav(root, "search", {"pattern": "needle"}) == "ok.py:1: needle"


def test_search_caps_the_number_of_matches(root):
    (root / "many.txt").write_text("hit\n" * (tools.MAX_SEARCH_MATCHES + 5))
    out = nav(root, "search", {"pattern": "hit"}).splitlines()
    assert len(out) == tools.MAX_SEARCH_MATCHES + 1
    assert out[-1] == "... [5 more matches; narrow the pattern, path or glob]"


def test_search_bad_pattern_and_missing_path_error(root):
    with pytest.raises(ToolError, match="Invalid regular expression"):
        nav(root, "search", {"pattern": "("})
    with pytest.raises(ToolError, match="does not exist"):
        nav(root, "search", {"pattern": "x", "path": "nope"})


@pytest.mark.parametrize("path", ["..", "../outside.txt", "/etc"])
def test_search_is_confined_to_the_workspace(root, path):
    with pytest.raises(ToolError, match="outside the workspace"):
        nav(root, "search", {"pattern": "x", "path": path})


def test_search_does_not_follow_symlinks_out_of_the_workspace(root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside").resolve()
    (outside / "secret.txt").write_text("needle\n")
    (root / "linkdir").symlink_to(outside)
    (root / "linkfile.txt").symlink_to(outside / "secret.txt")
    assert nav(root, "search", {"pattern": "needle"}) == "No matches."


def test_search_needs_no_approval():
    assert "search" not in NEEDS_APPROVAL
    assert describe_call("search", {"pattern": "def f", "path": "src"}) == "search: 'def f' in src"


def option(argv, flag):
    """The value after a command-line flag."""
    return argv[argv.index(flag) + 1]


def test_docker_command_isolates_the_shell(root, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-TEST")
    argv = tools.DockerShell().argv(root, "pytest -q", "agent-bench-x")
    assert argv[:3] == ["docker", "run", "--rm"] and option(argv, "--name") == "agent-bench-x"
    assert argv[-4:] == [tools.SANDBOX_IMAGE, "sh", "-c", "pytest -q"]
    assert option(argv, "--network") == "none"
    assert option(argv, "--cpus") == tools.SANDBOX_CPUS
    assert option(argv, "--memory") == option(argv, "--memory-swap") == tools.SANDBOX_MEMORY
    assert option(argv, "--pids-limit") == str(tools.SANDBOX_PIDS)
    assert "--read-only" in argv and option(argv, "--cap-drop") == "ALL"
    # Only the workspace is mounted, and the only environment variable passed in is HOME.
    assert [option(argv[i:], "--volume") for i, a in enumerate(argv) if a == "--volume"] == [f"{root}:/work"]
    assert [argv[i + 1] for i, a in enumerate(argv) if a in ("--env", "-e")] == ["HOME=/tmp"]
    assert not any(a in ("--env-file", "--privileged", "-v", "--mount") for a in argv)
    assert "sk-or-TEST" not in " ".join(argv)
    assert option(argv, "--workdir") == "/work"
    assert option(argv, "--user") == f"{os.getuid()}:{os.getgid()}"


def test_docker_limits_are_configurable(root):
    argv = tools.DockerShell(image="img", cpus="0.5", memory="512m", pids=64).argv(root, "ls", "n")
    assert (option(argv, "--cpus"), option(argv, "--memory"), option(argv, "--pids-limit")) == ("0.5", "512m", "64")
    assert argv[-4] == "img"


@pytest.fixture
def fake_docker(tmp_path, monkeypatch):
    """A `docker` on PATH that logs its arguments and environment instead of starting containers."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    script = bin_dir / "docker"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        f'env > "{log}.env"\n'
        'if [ "$1" = run ]; then\n'
        '  case "$*" in *"sleep 30"*) sleep 30;; esac\n'
        '  echo "ran in container"; exit 4\n'
        "fi\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def test_docker_shell_runs_the_command_through_docker(root, fake_docker, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-TEST")
    out = execute(root, "run_shell", {"command": "echo hi"}, shell=tools.DockerShell())
    assert out.startswith("exit code: 4\nstdout:\nran in container")
    [logged] = fake_docker.read_text().splitlines()
    assert logged.startswith("run --rm --name agent-bench-") and logged.endswith(f"{tools.SANDBOX_IMAGE} sh -c echo hi")
    assert "sk-or-TEST" not in (fake_docker.parent / "docker.log.env").read_text()


def test_docker_shell_timeout_kills_the_container(root, fake_docker, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_TIMEOUT", 1)
    with pytest.raises(ToolError, match="timed out"):
        execute(root, "run_shell", {"command": "sleep 30"}, shell=tools.DockerShell())
    run_line, kill_line = fake_docker.read_text().splitlines()
    name = option(run_line.split(), "--name")
    assert kill_line == f"kill {name}"


def test_run_shell_uses_the_given_shell(root):
    class Recorder:
        def run(self, root, command):
            self.call = (root, command)
            return "recorded"

    shell = Recorder()
    assert execute(root, "run_shell", {"command": "make test"}, shell=shell) == "recorded"
    assert shell.call == (root, "make test")
