# CLI and configuration reference

## `agent-bench`: the interactive agent

```
agent-bench [--root DIR] [--model ID] [--yes] [--nav-tools]
```

(`python agent.py` takes the same flags.)

| Flag | Default | What it does |
|---|---|---|
| `--root DIR` | current folder | The project folder the agent works in. File tools can't leave it |
| `--model ID` | `LLM_MODEL`, else the `DEFAULT_MODEL` in `agent.py` | Model id at the provider. It must support tool calling |
| `--yes` | off | Run `write_file`, `edit_file` and `run_shell` without asking |
| `--nav-tools` | off | Also offer the paged `read_file` and the `search` tool |

At the `>` prompt, type a task. The conversation carries over between tasks until you type `exit` or `quit`, or
press Ctrl-D.

## `agent-bench-eval`: the benchmark runner

```
agent-bench-eval --validate [--tasks T ...]
agent-bench-eval --model ID [--trials N] [--tasks T ...] [--nav-tools] [--loop-guard] [--sandbox {host,docker}]
```

(`python evals/run_evals.py` takes the same flags.)

| Flag | Default | What it does |
|---|---|---|
| `--validate` | | Check the tasks themselves, with no model calls. Exits 1 if any task is broken |
| `--model ID` | required unless `--validate` | Model to evaluate |
| `--trials N` | 1 | Runs per task. Use 3 or more for numbers you want to compare |
| `--tasks T ...` | all | Only some tasks. A number selects by task number (`1` and `01` both mean task 01, not 10); any other text matches part of the folder name (`csv`, `rename`) |
| `--nav-tools` | off | Offer the paged `read_file` and `search` |
| `--loop-guard` | off | Nudge, then stop, a model that is looping (see [Architecture](architecture.md#loop-guard-opt-in---loop-guard)) |
| `--sandbox` | `host` | `docker` runs shell commands in the locked-down container (build it first: `docker build -t agent-bench-sandbox evals/sandbox`) |

### Results files

Results go to `evals/results/<model>.json`, where `<model>` is the model id with every run of characters other than
letters and digits replaced by `-`. Each non-default option adds a suffix, so runs with different settings never
mix and the default file stays comparable with published results:

| Options | File |
|---|---|
| none | `nvidia-nemotron-3-5-lightning-free.json` |
| `--nav-tools` | `nvidia-nemotron-3-5-lightning-free+nav-tools.json` |
| `--loop-guard --sandbox docker` | `nvidia-nemotron-3-5-lightning-free+loop-guard+docker.json` |

Running the same command again resumes: finished trials (pass or fail) are kept, and trials that ended in an API
error are run again. To start over, delete the file. The format is described in [Results file format](results-format.md).

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Finished (or `--validate` found every task valid) |
| 1 | `--validate` found a broken task, or a start-up check failed (no free requests left, Docker sandbox unavailable) |
| 2 | Stopped early at OpenRouter's daily free-request limit. Rerun the same command later to resume |

Invalid arguments (for example no `--model` without `--validate`) also exit with 2, from argparse.

## Environment variables

Read from the shell, then from `.env` in the repository folder (shell values win).

| Variable | Default | Used by |
|---|---|---|
| `OPENROUTER_API_KEY` | none, required | The API key for the provider at `LLM_BASE_URL`, whichever provider that is |
| `LLM_BASE_URL` | `https://openrouter.ai/api/v1` | Any OpenAI-compatible chat completions endpoint |
| `LLM_MODEL` | `DEFAULT_MODEL` in `agent.py` | Default `--model` for `agent-bench` only |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | unset | Both set: tracing on |
| `LANGFUSE_HOST` | Langfuse SDK default | Langfuse server, e.g. `https://cloud.langfuse.com` |

`OPENROUTER_API_KEY` and both Langfuse keys are removed from the environment of `run_shell` commands.

## Limits (constants in the code)

These are deliberately not flags: changing them changes what every model sees, so results before and after are
not comparable. Edit them only for experiments, and keep those results apart.

| Constant | Value | Where | What it limits |
|---|---|---|---|
| `MAX_TOKENS` | 8,000 | `agent.py` | Output tokens per model reply, reasoning included |
| `MAX_TURNS` | 40 | `agent.py` | Model calls per user message (per trial in the benchmark) |
| `CALL_RETRIES` | 5 | `agent.py` | In-place retries of one model call |
| `RETRY_MAX_WAIT` | 120 s | `agent.py` | Longest wait before a retry; a longer requested wait fails instead |
| `REPEAT_LIMIT`, `REWRITE_LIMIT` | 3, 6 | `agent.py` | Loop guard thresholds |
| `MAX_OUTPUT_CHARS` | 20,000 | `tools.py` | Characters of tool output returned to the model |
| `SHELL_TIMEOUT` | 120 s | `tools.py` | One `run_shell` command |
| `SANDBOX_CPUS`, `SANDBOX_MEMORY`, `SANDBOX_PIDS` | 2, 2 GB, 256 | `tools.py` | Docker sandbox resources |
| `CHECK_TIMEOUT` | 60 s | `evals/run_evals.py` | One grader run |
| `RATE_LIMIT_RETRIES` | 3 | `evals/run_evals.py` | Whole-trial reruns after a rate limit |
