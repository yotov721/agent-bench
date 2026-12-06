import json
import shutil
import subprocess

import pytest
from fake_llm import FakeClient, api_error, reply, tool_call

import agent
from evals import run_evals

ROOT = run_evals.ROOT
TASKS = run_evals.TASKS_DIR


def workdir(tmp_path, task, solved=True):
    work = tmp_path / "p"
    shutil.copytree(TASKS / task / "project", work)
    if solved:
        shutil.copytree(TASKS / task / "solution", work, dirs_exist_ok=True)
    return work


@pytest.mark.parametrize(
    "task, module",
    [
        ("01_fix_empty_list", "stats.py"),
        ("03_fix_rounding", "cart.py"),
        ("07_pagination", "paginate.py"),
        ("08_parse_duration", "duration.py"),
        ("10_shared_state", "config.py"),
    ],
)
def test_module_that_exits_at_import_fails_the_grader(tmp_path, task, module):
    work = workdir(tmp_path, task)
    (work / module).write_text("import sys\nsys.exit(0)\n")
    passed, _ = run_evals.grade(TASKS / task, work)
    assert not passed


def test_reference_solution_passes_the_grader(tmp_path):
    passed, detail = run_evals.grade(TASKS / "01_fix_empty_list", workdir(tmp_path, "01_fix_empty_list"))
    assert passed, detail


def test_weakened_visible_tests_fail_task_03(tmp_path):
    work = workdir(tmp_path, "03_fix_rounding")
    tests = work / "test_cart.py"
    # Skipping every test keeps the expected values in the file, which the old substring check accepted.
    tests.write_text(tests.read_text().replace("    def test_", "    @unittest.skip('x')\n    def test_"))
    passed, detail = run_evals.grade(TASKS / "03_fix_rounding", work)
    assert not passed
    assert "test_cart.py was modified" in detail


@pytest.mark.parametrize(
    "names, expected",
    [
        (["1"], ["01_fix_empty_list"]),
        (["01"], ["01_fix_empty_list"]),
        (["10"], ["10_shared_state"]),
        (["3", "7"], ["03_fix_rounding", "07_pagination"]),
        (["pagination"], ["07_pagination"]),
    ],
)
def test_task_selection(names, expected):
    assert [d.name for d in run_evals.task_dirs(names)] == expected


def test_grader_output_has_no_local_paths(tmp_path):
    work = workdir(tmp_path, "10_shared_state", solved=False)
    passed, detail = run_evals.grade(TASKS / "10_shared_state", work)
    assert not passed
    assert 'File "<task>/check.py"' in detail
    assert str(ROOT) not in detail


@pytest.mark.parametrize("task", sorted(p.name for p in TASKS.iterdir() if p.is_dir()))
def test_graders_leave_no_resource_warnings(tmp_path, task):
    _, detail = run_evals.grade(TASKS / task, workdir(tmp_path, task))
    assert "ResourceWarning" not in detail


def solve_task_01():
    """Scripted replies that write task 01's reference solution, then finish."""
    solution = (TASKS / "01_fix_empty_list" / "solution" / "stats.py").read_text()
    arguments = json.dumps({"path": "stats.py", "content": solution})
    return [reply(tool_calls=[tool_call("write_file", arguments)]), reply("Fixed.")]


@pytest.mark.parametrize("solved", [True, False])
def test_trial_is_tagged_and_scored_in_langfuse(langfuse, monkeypatch, solved):
    monkeypatch.setattr(agent, "client", FakeClient(solve_task_01() if solved else [reply("Nothing to do.")]))
    result = run_evals.run_trial(TASKS / "01_fix_empty_list", "vendor/model:free", trial=2)
    assert result["passed"] is solved and result["trace_id"] == "trace-1"
    [attributes] = langfuse.attributes
    assert attributes["trace_name"] == "01_fix_empty_list"
    assert attributes["tags"] == ["vendor/model:free", "01_fix_empty_list"]
    assert attributes["metadata"] == {"task": "01_fix_empty_list", "model": "vendor/model:free", "trial": "2"}
    scores = {s["name"]: (s["value"], s["data_type"], s["trace_id"]) for s in langfuse.scores}
    assert scores == {"passed": (int(solved), "BOOLEAN", "trace-1"), "ended": ("done", "CATEGORICAL", "trace-1")}


def test_trial_with_an_api_error_is_not_scored_as_a_failure(langfuse, monkeypatch):
    monkeypatch.setattr(agent, "client", FakeClient([api_error(400)]))
    result = run_evals.run_trial(TASKS / "01_fix_empty_list", "m")
    assert result["error"].startswith("BadRequestError")
    assert [(s["name"], s["value"]) for s in langfuse.scores] == [("ended", "api_error")]


def test_sandboxed_trial_runs_shell_commands_in_docker(no_tracing, monkeypatch, tmp_path):
    import tools

    commands = []

    def run(self, root, command):
        commands.append(command)
        assert tmp_path in root.parents  # the work folder is made where Docker can mount it
        return "exit code: 0"

    monkeypatch.setattr(tools, "SANDBOX_WORK_DIR", tmp_path)
    monkeypatch.setattr(tools.DockerShell, "run", run)
    replies = [reply(tool_calls=[tool_call("run_shell", '{"command": "python -m unittest"}')]), reply("Done.")]
    monkeypatch.setattr(agent, "client", FakeClient(replies))
    result = run_evals.run_trial(TASKS / "01_fix_empty_list", "m", sandbox="docker")
    assert result["error"] is None and commands == ["python -m unittest"]


def test_sandbox_runs_are_saved_to_their_own_results_file():
    assert run_evals.results_path("a/b:free", sandbox="docker").name == "a-b-free+docker.json"
    assert run_evals.results_path("a/b:free", loop_guard=True, sandbox="docker").name == "a-b-free+loop-guard+docker.json"
    assert run_evals.results_path("a/b:free", sandbox="host").name == "a-b-free.json"


def test_sandbox_check_explains_a_missing_docker(monkeypatch):
    monkeypatch.setattr(run_evals.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="docker command was not found"):
        run_evals.check_sandbox()


def test_sandbox_check_explains_how_to_build_a_missing_image(monkeypatch):
    monkeypatch.setattr(run_evals.shutil, "which", lambda name: "/usr/bin/docker")
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", "Error: No such image: agent-bench-sandbox")

    monkeypatch.setattr(run_evals.subprocess, "run", fake_run)
    with pytest.raises(SystemExit, match="docker build -t agent-bench-sandbox evals/sandbox"):
        run_evals.check_sandbox()
    assert calls == [["docker", "image", "inspect", "agent-bench-sandbox"]]


def test_sandbox_check_catches_a_work_folder_docker_cannot_see(monkeypatch, tmp_path):
    import tools

    monkeypatch.setattr(tools, "SANDBOX_WORK_DIR", tmp_path)
    monkeypatch.setattr(run_evals.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(run_evals.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", ""))
    # What a container shows when Docker mounted an unshared folder: an empty /work.
    monkeypatch.setattr(tools.DockerShell, "run", lambda self, root, command: "exit code: 1\nstderr:\nNo such file")
    with pytest.raises(SystemExit, match="could not see a file"):
        run_evals.check_sandbox()
