# Installation

Start with the README's [Quick start](../README.md#quick-start): it has the install commands, the `.env` setup and
the command that lists free models. This page covers what it leaves out. Every flag and environment variable is
listed in the [configuration reference](configuration.md).

## Requirements

| What | Needed for |
|---|---|
| Python 3.11+ | everything. uv downloads a matching Python if yours is older |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | the locked install (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh \| sh`). pip works too, as the Quick start shows |
| An API key | only to call a model. The tests and `--validate` make no API calls |
| Docker | only `--sandbox docker` |

**Windows:** use [WSL](https://learn.microsoft.com/windows/wsl/install). `run_shell` relies on POSIX process
groups (`os.killpg`), which native Windows Python doesn't have.

## Other providers

Any OpenAI-compatible chat completions endpoint with tool calling works. Set `LLM_BASE_URL` in `.env` and put that
provider's key in `OPENROUTER_API_KEY` (the name is historical; it's used for every provider):

```bash
# Groq
LLM_BASE_URL=https://api.groq.com/openai/v1
OPENROUTER_API_KEY=gsk_...

# Ollama on this machine (no key needed, but the variable must not be empty)
LLM_BASE_URL=http://localhost:11434/v1
OPENROUTER_API_KEY=ollama
```

The free-request quota check before an eval run only happens for `:free` models on OpenRouter.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `No matching distribution found for openai>=3.0` | Your Python is older than 3.11. Use uv, or a newer Python |
| `Set OPENROUTER_API_KEY (free key at https://openrouter.ai/keys).` | `.env` is missing or the key is empty. It must be in `.env` in the repository folder, or exported in your shell |
| `Error code: 400 ... is not a valid model ID` | The model id is misspelled, or the model was removed. Free models come and go; list the current ones with the command in the Quick start |
| `Error code: 429 ... rate-limited upstream` | The free model is busy. The agent retries on its own; if it keeps failing, try another model or later |
| `No free requests left today` | OpenRouter's daily free-request limit, shared by all free models on your account. Rerun the same command tomorrow: finished trials are kept |
| `could not check free-request quota` | Advisory only. The run continues |
| `the agent-bench-sandbox image is not available` | Start Docker and build the image: `docker build -t agent-bench-sandbox evals/sandbox` |
| `a container could not see a file in ~/.cache/agent-bench/work` | Your Docker VM doesn't share that folder. Docker Desktop: Settings > Resources > File sharing. colima: add it under `mounts` in its config |
| `uv: command not found` | Install uv (above), or use the pip commands in the Quick start |
