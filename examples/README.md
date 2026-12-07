# Examples

Ways to use agent-bench, each tested against the code in this repository. Commands assume you are in the
repository folder and have run `uv sync` (see [Installation](../docs/installation.md)).

- [1. Fix a bug with the agent](#1-fix-a-bug-with-the-agent)
- [2. More tasks to try on the demo project](#2-more-tasks-to-try-on-the-demo-project)
- [3. Benchmark a model on a few tasks](#3-benchmark-a-model-on-a-few-tasks)
- [4. Compare models](#4-compare-models)
- [5. Use another provider](#5-use-another-provider)
- [6. Run the benchmark in the Docker sandbox](#6-run-the-benchmark-in-the-docker-sandbox)

## 1. Fix a bug with the agent

[`demo-project/`](demo-project/) is a small temperature-conversion module whose tests fail for two different
reasons. The agent edits the files it works on, so give it a copy:

```bash
cp -r examples/demo-project /tmp/demo-project
uv run agent-bench --root /tmp/demo-project --model <model-id>
```

Without `--yes`, the agent asks before every edit and shell command (`Allow edit_file: temperature.py? [y/N]`).
A real session, run with `--yes` on `nvidia/nemotron-3.5-lightning:free`:

```text
$ uv run agent-bench --root /tmp/demo-project --model nvidia/nemotron-3.5-lightning:free --yes
Coding agent in /tmp/demo-project  (model: nvidia/nemotron-3.5-lightning:free, tracing: off)
Type a task, or 'exit' to quit.

> The tests in test_temperature.py fail. Find and fix the bugs in temperature.py without changing the tests, then run the tests.
  -> list_dir: .
  -> read_file: temperature.py
  -> read_file: test_temperature.py

Let me run the tests to see the failures:

  -> run_shell: python -m pytest test_temperature.py -v 2>&1 || python -m unittest test_temperature.py -v 2>&1
  -> run_shell: python3 -m unittest test_temperature.py -v 2>&1

I can see 4 failing tests related to 2 bugs:

1. **`f_to_c` operator precedence**: `fahrenheit - 32 * 5 / 9` should be `(fahrenheit - 32) * 5 / 9`
2. **`parse` case-insensitivity**: lowercase "f" is rejected, but the test expects it to work and return uppercase "F"

Let me fix both bugs:

  -> edit_file: temperature.py
  -> edit_file: temperature.py
  -> run_shell: python3 -m unittest test_temperature.py -v 2>&1

All 7 tests pass. Here's a summary of the two bugs fixed:

1. **`f_to_c` operator precedence** (`temperature.py:12`): `fahrenheit - 32 * 5 / 9` was evaluating as `fahrenheit - (32 * 5 / 9)` due to operator precedence. Fixed to `(fahrenheit - 32) * 5 / 9`.

2. **`parse` case-insensitivity** (`temperature.py:17`): `text[-1]` preserved the original case, so lowercase `"f"` failed the `("C", "F")` check. Fixed by adding `.upper()` to normalize the unit to uppercase before validation.
> exit
```

Run `python3 -m unittest` in `/tmp/demo-project` to check the result yourself.

## 2. More tasks to try on the demo project

Start from a fresh copy each time. These go from easy to harder:

- `Add a k_to_c function and support readings in kelvin, like "300K", in parse and to_celsius. Add tests.`
- `Add a command-line interface: python temperature.py 70F should print 21.1C. Keep the module importable.`
- `parse accepts "C" with no number and crashes with a confusing error. Make it raise ValueError with a clear message for any reading without a number, and add tests.`
- `Write a README.md for this module with usage examples, and check every example by running it.`

The conversation carries over between tasks in one session, so you can follow up ("now add type hints").

## 3. Benchmark a model on a few tasks

A quick run on three tasks uses roughly 20 to 40 free requests, depending on the model:

```bash
uv run agent-bench-eval --model <model-id> --tasks 1 7 9
```

`--tasks` takes task numbers (`1` means task 01 only) or parts of task names (`csv`, `rename`). For numbers you
want to compare, run every task with `--trials 3`. Results go to `evals/results/<model>.json`; rerunning the same
command resumes where it stopped.

## 4. Compare models

[`compare_results.py`](compare_results.py) reads results files and prints a model summary and passes per task, as
Markdown tables. It only counts graded trials. With no arguments it reads every file in `evals/results/`:

```bash
python3 examples/compare_results.py
python3 examples/compare_results.py evals/results/a.json evals/results/b.json
```

On the published results:

```text
| Model | Passed | API errors | Avg steps | Avg tokens | Avg seconds |
|---|---|---|---|---|---|
| `nvidia/nemotron-3-super-120b-a12b:free` | 18/20 | 0 | 13.2 | 38,010 | 127 |
| `poolside/laguna-s-2.1:free` | 17/20 | 0 | 6.2 | 10,290 | 55 |
| `cohere/north-mini-code:free` | 15/20 | 0 | 15.1 | 40,031 | 51 |
```

## 5. Use another provider

Any OpenAI-compatible endpoint with tool calling works. Set it in `.env`; the key always goes in
`OPENROUTER_API_KEY`, whatever the provider:

```bash
# Groq
LLM_BASE_URL=https://api.groq.com/openai/v1
OPENROUTER_API_KEY=gsk_...
LLM_MODEL=<a Groq model with tool calling>

# Ollama on this machine (any non-empty key)
LLM_BASE_URL=http://localhost:11434/v1
OPENROUTER_API_KEY=ollama
LLM_MODEL=<a local model with tool calling>
```

`LLM_MODEL` sets the default for `agent-bench`; `agent-bench-eval` always needs `--model`.

## 6. Run the benchmark in the Docker sandbox

For unattended runs, run the agent's shell commands in a locked-down container (no network, only the work folder):

```bash
docker build -t agent-bench-sandbox evals/sandbox
uv run agent-bench-eval --model <model-id> --tasks 1 --sandbox docker
```

Sandboxed results are saved to `evals/results/<model>+docker.json`, apart from host runs.
