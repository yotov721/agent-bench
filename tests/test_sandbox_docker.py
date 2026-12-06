"""The Docker sandbox, run for real. Skipped unless a Docker daemon is running and the sandbox image is built:
    docker build -t agent-bench-sandbox evals/sandbox
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fake_llm import FakeClient, reply, tool_call

import agent
import tools
from evals import run_evals


def docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        inspect = ["docker", "image", "inspect", tools.SANDBOX_IMAGE]
        return subprocess.run(inspect, capture_output=True, timeout=20).returncode == 0
    except subprocess.TimeoutExpired:
        return False


pytestmark = pytest.mark.skipif(not docker_ready(), reason=f"needs a Docker daemon and the {tools.SANDBOX_IMAGE} image")


@pytest.fixture
def root():
    tools.SANDBOX_WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tools.SANDBOX_WORK_DIR) as tmp:
        yield Path(tmp).resolve()


def sh(root, command):
    return tools.execute(root, "run_shell", {"command": command}, shell=tools.DockerShell())


def test_container_sees_and_writes_only_the_work_folder(root):
    (root / "hello.txt").write_text("from the host")
    out = sh(root, f"pwd; cat hello.txt; echo made > made.txt; ls {run_evals.TASKS_DIR} {Path.home()}")
    assert out.startswith("exit code: 2") and "/work\nfrom the host" in out
    assert "No such file or directory" in out  # neither the hidden graders nor the home folder exist in there
    assert (root / "made.txt").read_text() == "made\n"
    assert (root / "made.txt").stat().st_uid == os.getuid()


def test_container_has_no_network(root):
    out = sh(root, "python -c \"import socket; socket.create_connection(('1.1.1.1', 53), timeout=5)\"")
    assert out.startswith("exit code: 1") and "Network is unreachable" in out


def test_container_gets_no_host_environment(root, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-DOCKER-TEST")
    monkeypatch.setenv("AGENT_BENCH_HOST_ONLY", "host-value")
    out = sh(root, "env")
    assert "sk-or-DOCKER-TEST" not in out and "host-value" not in out
    assert "HOME=/tmp" in out


def test_container_is_locked_down(root):
    out = sh(root, "touch /etc/x; cat /sys/fs/cgroup/pids.max /sys/fs/cgroup/memory.max /sys/fs/cgroup/cpu.max")
    assert "Read-only file system" in out
    assert f"{tools.SANDBOX_PIDS}\n{2 * 1024**3}\n200000 100000" in out


def test_timeout_kills_the_container(root, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_TIMEOUT", 3)
    started = time.monotonic()
    with pytest.raises(tools.ToolError, match="timed out"):
        sh(root, "sleep 60")
    assert time.monotonic() - started < 30
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        ps = ["docker", "ps", "-aq", "--filter", "name=agent-bench-"]
        if not subprocess.run(ps, capture_output=True, text=True).stdout.strip():
            break
        time.sleep(0.5)
    else:
        pytest.fail("the timed-out container is still there")


def test_scripted_trial_runs_end_to_end_in_the_sandbox(no_tracing, monkeypatch):
    run_evals.check_sandbox()  # the preflight passes: the work folder is visible to containers
    solution = (run_evals.TASKS_DIR / "01_fix_empty_list" / "solution" / "stats.py").read_text()
    fake = FakeClient([
        reply(tool_calls=[tool_call("write_file", json.dumps({"path": "stats.py", "content": solution}))]),
        reply(tool_calls=[tool_call("run_shell", json.dumps({"command": "python -c 'import stats; print(stats.mean([]))'; hostname"}))]),
        reply("Fixed."),
    ])
    monkeypatch.setattr(agent, "client", fake)
    result = run_evals.run_trial(run_evals.TASKS_DIR / "01_fix_empty_list", "fake", sandbox="docker")
    assert result["error"] is None and result["passed"], result.get("check_output")
    shell_result = fake.requests[2]["messages"][-1]["content"]
    assert shell_result.startswith("exit code: 0\nstdout:\nNone\n")
    assert os.uname().nodename not in shell_result  # it ran in a container, not on this machine
