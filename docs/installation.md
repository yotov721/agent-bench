# Installation

This guide covers installing agent-bench, configuring a model provider, checking the install, and the optional
extras (Langfuse tracing and the Docker sandbox). The short version is in the README's
[Quick start](../README.md#quick-start).

## Requirements

| What | Needed for | Notes |
|---|---|---|
| Python 3.11 or newer | everything | `python3 --version`. With uv you don't need to install it yourself: uv downloads a matching Python |
| [uv](https://docs.astral.sh/uv/) (recommended) | installing with the locked dependency versions | pip works too, see [Without uv](#without-uv) |
| Git | getting the code | |
| An API key for an OpenAI-compatible provider | calling a model | A free [OpenRouter key](https://openrouter.ai/keys) is enough. Not needed for the tests or `--validate` |
| Docker | only `--sandbox docker` | Docker Desktop, colima, or Docker Engine on Linux |
| A Langfuse project | only tracing | [cloud.langfuse.com](https://cloud.langfuse.com) or self-hosted |

macOS and Linux are supported. On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install): the
`run_shell` tool relies on POSIX process groups (`os.killpg`), which native Windows Python doesn't have.

## 1. Get the code

```bash
git clone https://github.com/yotov721/agent-bench.git
cd agent-bench
```

## 2. Install

### With uv (recommended)

```bash
uv sync --extra dev
```

This creates `.venv/` with the exact dependency versions from `uv.lock` (the ones the published results used), and
installs two commands into it:

- `agent-bench`: the interactive coding agent
- `agent-bench-eval`: the benchmark runner

Run them with `uv run agent-bench ...`, or activate the environment first (`source .venv/bin/activate`) and call
them directly. Leave out `--extra dev` if you don't need pytest and ruff.

To install uv itself: `curl -LsSf https://astral.sh/uv/install.sh | sh` on macOS and Linux, `brew install uv` with
Homebrew, or see the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/) for Windows.

### Without uv

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

This installs the same two commands, but with the newest dependency versions `pyproject.toml` allows, not the
locked ones. If pip reports `No matching distribution found for openai>=3.0`, your Python is older than 3.11.

## 3. Configure

```bash
cp .env.example .env
```

Then edit `.env`. The agent reads it from the repository folder, whatever folder you run it from.

| Variable | Required | What it does |
|---|---|---|
| `OPENROUTER_API_KEY` | yes | The API key sent to the provider. It is used for any provider, not only OpenRouter |
| `LLM_MODEL` | no | Default model id for `agent-bench` (`--model` overrides it). `agent-bench-eval` always needs `--model` |
| `LLM_BASE_URL` | no | The OpenAI-compatible endpoint. Default: `https://openrouter.ai/api/v1` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | no | Turn on tracing; see [Tracing](#optional-langfuse-tracing) |

Variables already set in your shell take precedence over `.env`.

### Choosing a model

The model must support tool calling. Free models on OpenRouter come and go, so the default in `agent.py` may no
longer be free when you read this. List the tool-calling models that are free right now:

```bash
curl -s "https://openrouter.ai/api/v1/models?supported_parameters=tools" \
  | python3 -c "import json,sys; [print(m['id']) for m in json.load(sys.stdin)['data'] if float(m['pricing']['prompt'])==0]"
```

Then pass one with `--model`, or set it as `LLM_MODEL` in `.env`.

### Other providers

Any OpenAI-compatible chat completions endpoint with tool calling works. Set `LLM_BASE_URL`, and put that
provider's key in `OPENROUTER_API_KEY` (the variable name is historical). For example:

```bash
# Groq
LLM_BASE_URL=https://api.groq.com/openai/v1
OPENROUTER_API_KEY=gsk_...

# Ollama on this machine (no key needed, but the variable must not be empty)
LLM_BASE_URL=http://localhost:11434/v1
OPENROUTER_API_KEY=ollama
```

The free-request quota check before an eval run only happens for `:free` models on OpenRouter.

## 4. Check the install

None of these call a model:

```bash
uv run agent-bench-eval --validate    # every task: "fails before: True  passes after solution: True  ok"
uv run pytest -q                      # unit tests (Docker sandbox tests are skipped without Docker)
uv run ruff check .                   # lint
```

Then try a real model call. Point the agent at any folder you don't mind it editing:

```bash
uv run agent-bench --root /path/to/project --model <model-id>
```

It prints `Coding agent in ... (model: ..., tracing: off)` and waits for a task. Type `exit` to quit.

## Optional: Langfuse tracing

Uncomment the three `LANGFUSE_*` lines in `.env` and fill them in from your Langfuse project's settings (API keys).
The agent's start-up line then says `tracing: on`. Leave them commented out to run without tracing: a placeholder
value would switch tracing on with invalid keys.

## Optional: Docker sandbox

`--sandbox docker` runs each of the agent's shell commands in a locked-down container. Build the image once, from
the repository root:

```bash
docker build -t agent-bench-sandbox evals/sandbox
uv run agent-bench-eval --model <model-id> --tasks 1 --sandbox docker
```

Before the run starts, the runner checks that Docker answers, that the image exists, and that a container can see
files in `~/.cache/agent-bench/work`, where sandboxed work folders are made. Docker Desktop and colima share your
home folder by default. If yours doesn't, share that folder (Docker Desktop: Settings > Resources > File sharing;
colima: `mounts` in its config).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Set OPENROUTER_API_KEY (free key at https://openrouter.ai/keys).` | `.env` is missing or the key is empty. It must be in `.env` in the repository folder, or exported in your shell |
| `Error code: 400 ... is not a valid model ID` | The model id is misspelled or the model was removed. Pick one from the list above |
| `Error code: 429 ... rate-limited upstream` | The free model is busy. The agent retries on its own; if it keeps failing, try another model or later |
| `No free requests left today` | OpenRouter's daily free-request limit, shared by all free models on your account. Rerun the same command tomorrow: finished trials are kept |
| `could not check free-request quota` | Advisory only. The run continues |
| `--sandbox docker: the agent-bench-sandbox image is not available` | Start Docker and run the `docker build` command above |
| `a container could not see a file in ~/.cache/agent-bench/work` | Share that folder with your Docker VM (see above) |
| `uv: command not found` | Install uv, or follow [Without uv](#without-uv) |
