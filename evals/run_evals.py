"""Run the coding agent on each task in evals/tasks and grade it with the task's hidden check.

Usage (after `uv sync` or `pip install -e .`; `python evals/run_evals.py` works the same):
  agent-bench-eval --validate                 # sanity-check the tasks themselves
  agent-bench-eval --model <id> [--trials 3]  # evaluate a model
"""

import argparse
import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TASKS_DIR = ROOT / "evals" / "tasks"
RESULTS_DIR = ROOT / "evals" / "results"
CHECK_TIMEOUT = 60
# The agent retries a rate-limited model call in place (agent.call_model). Rerunning the whole trial, which throws
# away the requests it already used, is the last resort when those retries are used up.
RATE_LIMIT_RETRIES = 3
# unittest's closing summary. Exit code 0 alone is not enough: a module that calls sys.exit(0) when the
# grader imports it would exit cleanly before any test ran.
UNITTEST_PASSED = re.compile(r"^Ran [1-9]\d* tests? in [^\n]*\n\nOK( \([^)\n]*\))?\s*\Z", re.M)


def matches(name: str, task: str) -> bool:
    """A number selects the task with that number ("1" is 01 only, not 10); any other text matches part of the name."""
    if name.isdigit():
        number = task.split("_", 1)[0]
        return number.isdigit() and int(number) == int(name)
    return name in task


def task_dirs(names: list[str] | None) -> list[Path]:
    dirs = sorted(p for p in TASKS_DIR.iterdir() if p.is_dir())
    if names:
        dirs = [d for d in dirs if any(matches(n, d.name) for n in names)]
    return dirs


def grade(task: Path, workdir: Path) -> tuple[bool, str]:
    """Run the hidden check against `workdir`. The check script never lives inside the workdir."""
    try:
        proc = subprocess.run(
            [sys.executable, str(task / "check.py")],
            cwd=workdir, capture_output=True, text=True, timeout=CHECK_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return False, "check timed out"
    passed = proc.returncode == 0 and UNITTEST_PASSED.search(proc.stderr) is not None
    # Results are committed, so keep the local checkout path out of the output (tracebacks and warnings name check.py).
    output = (proc.stderr or proc.stdout).replace(str(task), "<task>")
    return passed, output.strip()[-500:]


def validate(tasks: list[Path]) -> bool:
    """Every task must fail untouched and pass with its reference solution."""
    ok = True
    for task in tasks:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "p"
            shutil.copytree(task / "project", work)
            before, _ = grade(task, work)
            shutil.copytree(task / "solution", work, dirs_exist_ok=True)
            after, detail = grade(task, work)
        status = "ok" if (not before and after) else "BROKEN"
        if status == "BROKEN":
            ok = False
        print(f"{task.name:28} fails before: {not before!s:5}  passes after solution: {after!s:5}  {status}")
        if not after:
            print(f"    {detail}")
    return ok


def run_trial(
    task: Path, model: str, trial: int = 1, nav_tools: bool = False, loop_guard: bool = False, sandbox: str = "host"
) -> dict:
    import openai

    import agent
    import tools
    import tracing

    prompt = (task / "task.md").read_text().strip()
    result = {"task": task.name, "passed": False, "error": None}
    tmp_parent = None
    if sandbox == "docker":  # the work folder must be somewhere the Docker daemon can mount it
        tools.SANDBOX_WORK_DIR.mkdir(parents=True, exist_ok=True)
        tmp_parent = tools.SANDBOX_WORK_DIR
    with tempfile.TemporaryDirectory(dir=tmp_parent) as tmp:
        work = Path(tmp).resolve() / "p"
        shutil.copytree(task / "project", work)
        started = time.time()
        stats = {}
        trace_attributes = {
            "trace_name": task.name,
            "tags": [model, task.name],
            "metadata": {"task": task.name, "model": model, "trial": str(trial)},
        }
        try:
            with tracing.session(**trace_attributes) as session, contextlib.redirect_stdout(io.StringIO()):
                result["trace_id"] = session.trace_id  # None when tracing is off; links the trial to its Langfuse trace
                agent.respond(
                    model, [{"role": "user", "content": prompt}], work, auto_approve=True, nav_tools=nav_tools,
                    loop_guard=loop_guard, stats=stats, shell=tools.DockerShell() if sandbox == "docker" else None,
                )
        except openai.APIError as e:
            result["error"] = f"{type(e).__name__}: {e}"[:300]
        result["seconds"] = round(time.time() - started, 1)
        # A trial cut short by an API error keeps only its request count: the rest describes a run that never finished.
        result.update(stats if result["error"] is None else {"requests": stats.get("requests", 0)})
        if result["error"] is None:
            result["passed"], result["check_output"] = grade(task, work)
    # Post the grade to the trial's trace, so failed trials can be filtered in Langfuse. A trial that hit an API
    # error was never graded (it is not a failure), so it gets only the "ended" score.
    trace_id = result.get("trace_id")
    if result["error"] is None:
        tracing.score(trace_id, "passed", 1 if result["passed"] else 0, "BOOLEAN")
    tracing.score(trace_id, "ended", result.get("ended") or "api_error", "CATEGORICAL")
    return result


def check_sandbox() -> None:
    """--sandbox docker needs the docker CLI, a running daemon and the sandbox image; say how to get them if not."""
    import tools

    if not shutil.which("docker"):
        sys.exit("--sandbox docker needs Docker, and the docker command was not found.")
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", tools.SANDBOX_IMAGE], capture_output=True, text=True, timeout=60
        )
    except subprocess.TimeoutExpired:
        sys.exit("--sandbox docker: Docker did not answer within 60s. Is the Docker daemon running?")
    if proc.returncode != 0:
        sys.exit(
            f"--sandbox docker: the {tools.SANDBOX_IMAGE} image is not available ({proc.stderr.strip()}).\n"
            f"Start Docker and build it with: docker build -t {tools.SANDBOX_IMAGE} evals/sandbox"
        )
    # Docker mounts a folder its VM can't see as an empty directory, without an error; check that a file written
    # here shows up in the container.
    tools.SANDBOX_WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tools.SANDBOX_WORK_DIR) as tmp:
        root = Path(tmp).resolve()
        (root / "probe.txt").write_text("agent-bench-probe")
        try:
            out = tools.DockerShell().run(root, "cat probe.txt")
        except tools.ToolError as e:
            out = str(e)
    if "agent-bench-probe" not in out:
        sys.exit(
            f"--sandbox docker: a container could not see a file in {tools.SANDBOX_WORK_DIR}, so the work folder "
            f"would be empty inside it. Share that folder with Docker (Docker Desktop: Settings > Resources > File "
            f"sharing; colima: mounts in its config).\n{out}"
        )


def check_free_quota(model: str) -> None:
    """For free OpenRouter models, show today's remaining free requests and refuse to start at zero."""
    import json as _json
    import os
    import urllib.request

    import agent

    if not model.endswith(":free") or "openrouter.ai" not in agent.BASE_URL:
        return
    req = urllib.request.Request(
        f"{agent.BASE_URL}/key", headers={"Authorization": f"Bearer {os.environ.get('OPENROUTER_API_KEY', '')}"}
    )
    try:
        quota = _json.load(urllib.request.urlopen(req, timeout=15))["data"]["free_model_daily_requests"]
    except Exception as e:  # the check is advisory; never block a run because it failed
        print(f"(could not check free-request quota: {e})")
        return
    print(f"Free requests today: {quota['remaining']} of {quota['limit']} remaining")
    if quota["remaining"] <= 0:
        sys.exit("No free requests left today (the limit is per account, shared by all free models). Try again later.")
    if quota["remaining"] < 25:
        print("Warning: a single task can use 10+ requests, so this run may stop early. It can be resumed later.")


def results_path(model: str, nav_tools: bool = False, loop_guard: bool = False, sandbox: str = "host") -> Path:
    """Where a model's results go. A run with non-default harness options gets its own file, so resuming never
    mixes trials run under different settings, and the default file stays comparable with earlier runs."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", model).strip("-")
    if nav_tools:
        slug += "+nav-tools"
    if loop_guard:
        slug += "+loop-guard"
    if sandbox != "host":
        slug += f"+{sandbox}"
    return RESULTS_DIR / f"{slug}.json"


def summarize(results: list[dict]) -> str:
    """Pass rate counts only trials that ran; API errors are reported separately, not as failures."""
    rows = ["| Task | Passed | API errors | Avg steps | Avg tokens | Avg seconds |", "|---|---|---|---|---|---|"]
    for name in sorted({r["task"] for r in results}):
        rs = [r for r in results if r["task"] == name]
        ran = [r for r in rs if not r["error"]]
        n = len(ran) or 1

        def avg(key: str) -> float:
            return sum(r.get(key, 0) for r in ran) / n

        tokens = avg("prompt_tokens") + avg("completion_tokens")
        rows.append(
            f"| {name} | {sum(r['passed'] for r in ran)}/{len(ran)} | {len(rs) - len(ran)} "
            f"| {avg('steps'):.1f} | {tokens:,.0f} | {avg('seconds'):.0f} |"
        )
    ran_all = [r for r in results if not r["error"]]
    rows.append(f"| **total** | **{sum(r['passed'] for r in ran_all)}/{len(ran_all)}** | {len(results) - len(ran_all)} | | | |")
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--validate", action="store_true", help="check the tasks, no model calls")
    parser.add_argument("--model", help="OpenRouter model id")
    parser.add_argument("--trials", type=int, default=1, help="runs per task (models are flaky, use 3+)")
    parser.add_argument("--tasks", nargs="*", help="only these tasks: a number (1 or 01) or part of a name")
    parser.add_argument(
        "--nav-tools", action="store_true",
        help="also offer a paged read_file and a search tool (off by default, so every model sees the same tool "
             "definitions as the published results; saved to a separate results file)",
    )
    parser.add_argument(
        "--loop-guard", action="store_true",
        help="nudge, then stop, a model that repeats the same tool call, keeps rewriting a file or sends empty "
             "replies (off by default, so results stay comparable; saved to a separate results file)",
    )
    parser.add_argument(
        "--sandbox", choices=["host", "docker"], default="host",
        help="where the agent's shell commands run: on this machine (default), or in a locked-down container with "
             "only the work folder, no network and capped resources (needs the evals/sandbox image; saved to a "
             "separate results file)",
    )
    args = parser.parse_args()

    tasks = task_dirs(args.tasks)
    if args.validate:
        sys.exit(0 if validate(tasks) else 1)
    if not args.model:
        parser.error("--model is required (or use --validate)")

    import agent  # loads .env
    import tracing

    if args.sandbox == "docker":
        check_sandbox()
    check_free_quota(args.model)

    RESULTS_DIR.mkdir(exist_ok=True)
    out = results_path(args.model, nav_tools=args.nav_tools, loop_guard=args.loop_guard, sandbox=args.sandbox)
    options = {k: v for k, v in {"nav_tools": args.nav_tools, "loop_guard": args.loop_guard}.items() if v}
    if args.sandbox != "host":
        options["sandbox"] = args.sandbox

    def save() -> None:
        out.write_text(json.dumps({"model": args.model, "trials": args.trials, **options, "results": results}, indent=2))

    # Resume: keep trials that actually ran (pass or fail); redo the ones that hit API errors.
    results = []
    if out.exists():
        results = [r for r in json.loads(out.read_text())["results"] if not r["error"]]
        if results:
            print(f"Resuming from {out.relative_to(ROOT)}: {len(results)} finished trials kept")
    done = {(r["task"], r["trial"]) for r in results}

    stopped_early = False
    for task in tasks:
        for trial in range(1, args.trials + 1):
            if (task.name, trial) in done:
                continue
            requests = 0  # across every attempt, since a rerun trial still used up the requests before it
            for attempt in range(1, RATE_LIMIT_RETRIES + 2):
                r = run_trial(
                    task, args.model, trial, nav_tools=args.nav_tools, loop_guard=args.loop_guard, sandbox=args.sandbox
                )
                requests += r.get("requests", 0)
                err = r["error"] or ""
                if agent.DAILY_LIMIT_MARKER in err or not err.startswith("RateLimitError") or attempt > RATE_LIMIT_RETRIES:
                    break
                wait = 30 * attempt
                print(f"    rate-limited, retrying in {wait}s ({attempt}/{RATE_LIMIT_RETRIES})", flush=True)
                time.sleep(wait)
            r["trial"] = trial
            r["requests"] = requests
            mark = "PASS" if r["passed"] else ("ERROR" if r["error"] else "FAIL")
            print(f"{task.name:28} trial {trial}  {mark:5}  steps={r.get('steps', '-')}  {r['seconds']}s", flush=True)
            if r["error"]:
                print(f"    {r['error']}")
            if agent.DAILY_LIMIT_MARKER in (r["error"] or ""):
                stopped_early = True  # every further request would fail too; don't record this trial
                break
            results.append(r)
            save()  # persist after every trial so a crash or limit never loses finished work
        if stopped_early:
            break
    tracing.flush()
    save()

    print("\n" + summarize(results))
    print(f"\nSaved {out.relative_to(ROOT)}")
    if stopped_early:
        print("Stopped: daily free-request limit reached. Re-run the same command later to resume.")
        sys.exit(2)

if __name__ == "__main__":
    main()
