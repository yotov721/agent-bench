# Contributing to agent-bench

Thanks for helping. agent-bench is small on purpose: one agent loop, a handful of tools, ten graded tasks. The
most useful contributions keep it that way and keep the benchmark honest.

## Ways to help

- **Report a bug** in the agent, the tools, the runner or a grader. Use the bug report template.
- **Propose or add an eval task.** New tasks are welcome if they test something the current ten don't.
- **Run the benchmark on a model** and share the results file.
- **Fix the docs** wherever they disagree with the code.

For anything larger than a small fix, open an issue first so we can agree on the approach before you write it.

## Set up

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/). An OpenRouter key is only needed to call a model;
the tests and the task validation make no API calls.

```bash
git clone https://github.com/yotov721/agent-bench.git
cd agent-bench
uv sync --extra dev
```

## Before you open a pull request

Run what CI runs (on Python 3.11 and 3.13):

```bash
uv run ruff check .
uv run pytest -q
uv run agent-bench-eval --validate
```

All three must pass. The unit tests use a scripted fake model (`tests/fake_llm.py`), so a change to the agent loop
can be tested without a key. The Docker sandbox tests are skipped when Docker isn't available.

## Code guidelines

- **Keep it small and readable.** Prefer the standard library. A new dependency needs a reason in the PR.
- **Keep published results comparable.** A change that alters what the model sees (system prompt, tool
  definitions, `MAX_TOKENS`, `MAX_TURNS`) changes every result. Put new behaviour behind an opt-in flag, as
  `--nav-tools`, `--loop-guard` and `--sandbox` are, and save it to its own results file (see `results_path` in
  `evals/run_evals.py`).
- **Errors go back to the model, not up the stack.** A bad tool call must produce a tool error the model can read,
  never a crash of the loop.
- **Test the behaviour you change.** Add or update a test in `tests/`.
- Ruff is pinned to its classic rule set (`E4`, `E7`, `E9`, `F`); `evals/tasks/` is excluded on purpose, because
  those files are buggy by design.

## Adding an eval task

Each task lives in `evals/tasks/NN_short_name/`:

| Path | What it holds |
|---|---|
| `task.md` | The instruction the agent receives, written as a user would write it |
| `project/` | The starting files. The agent works on a copy of this folder |
| `solution/` | A reference fix, copied over `project/` to prove the task can be passed |
| `check.py` | The hidden grader. It runs with the work folder as its current directory |

Rules for a task:

1. **It must fail untouched and pass with its solution.** `uv run agent-bench-eval --validate` checks both, and CI
   runs it on every pull request.
2. **The grader uses `unittest` and calls `unittest.main()`.** A pass needs exit code 0 *and* unittest's
   `Ran N tests ... OK` summary, so a solution that exits early can't pass by accident.
3. **The grader tests the behaviour the instruction asks for, nothing more.** If `task.md` doesn't say it, the
   grader shouldn't require it. Task 10 shows what happens otherwise (see the README).
4. **No network, no randomness, under 60 seconds.** Grading must give the same answer every time.
5. **Graders stay hidden.** Never copy `check.py` or anything derived from it into `project/`.
6. **Don't change a task after seeing model results.** That fits the benchmark to the answers. Add a new task
   instead, and say why in the PR.

## Sharing benchmark results

- Run at least 2 trials per task (`--trials 2`, ideally 3+), with default flags unless you are testing a flag.
- Commit the results file from `evals/results/` as the runner wrote it. Don't edit it by hand.
- In the PR, give the date of the run and the commit you ran it on. Free models change often.
- Trials that hit API errors are reported separately and are not failures. Don't count them either way.

## Commits and pull requests

- One logical change per pull request.
- Write commit subjects in the imperative, describing the effect: "Retry a rate-limited model call in place", not
  "fixed retries".
- Fill in the pull request template. Say how you tested the change.
- Never commit `.env` or any API key. `run_shell` already keeps keys out of the agent's shell; keep them out of
  the repository too.

## Reporting a security problem

If you find a way for the agent to escape its work folder or the Docker sandbox, or to read keys it shouldn't,
please don't open a public issue. Use GitHub's private vulnerability reporting on this repository instead
(Security tab, "Report a vulnerability").
