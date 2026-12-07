# Architecture

The README covers the overview: [the agent loop and its tools](../README.md#the-agent-loop),
[how the benchmark grades a trial](../README.md#the-benchmark), [retries and resuming](../README.md#keeping-the-benchmark-honest),
the [loop guard](../README.md#failure-analysis), [tracing](../README.md#tracing) and the
[Docker sandbox](../README.md#limitations). This page adds the details behind them that you need when changing
the code. The exact limits are in the [configuration reference](configuration.md#limits-constants-in-the-code).

## How a run ends

`agent.respond()` handles one user message and returns run statistics, including `ended`:

| `ended` | When |
|---|---|
| `done` | The model replied without a tool call |
| `length` | The reply was cut off at `MAX_TOKENS` |
| `max_turns` | `MAX_TURNS` model calls were made |
| `no_progress` | `--loop-guard` had already sent its corrective message and the model was still stuck |

## Keeping the conversation valid

- **Errors go to the model, not up the stack.** Invalid JSON arguments, arguments that aren't an object, a
  missing file, a non-unique `old_string`, a timeout, or any unexpected exception in a tool becomes a tool message
  starting with `Error:`. A bad tool call never crashes the loop.
- **A cut-off reply isn't acted on.** When a reply hits the length limit, its tool calls are dropped, so the
  history never holds a tool call without its result.
- **A failed turn is removed.** In interactive mode, a turn that ends in an API error is deleted from the history
  before the next prompt.
- **A refused approval** goes back to the model as "The user declined this action."

## Retries (`call_model`)

The OpenAI SDK's own retries are off, so every request is counted in `requests`. `call_model` decides per error:

- **Rate limit (429):** wait as long as `Retry-After`, `Retry-After-Ms` or `X-RateLimit-Reset` asks, or an
  exponential backoff if none is given. Give up at once if the wait is over `RETRY_MAX_WAIT` or the error is
  OpenRouter's daily free-request limit.
- **Connection error or 5xx:** exponential backoff.
- **Anything else** (bad request, auth, unknown model): raise immediately.

Only a rate limit that survives these retries makes the runner rerun the whole trial (`RATE_LIMIT_RETRIES`).

## What `run_shell` does on the host

File tools are confined to the project folder. `run_shell` isn't: it runs any command with your user's
permissions, which is why it needs approval. `HostShell` limits the damage:

- it removes `OPENROUTER_API_KEY` and the Langfuse keys from the command's environment,
- it closes stdin, so a command that prompts can't wait on your terminal,
- it runs the command in its own process group and kills the group afterwards, so nothing it starts outlives it.
  This uses `os.killpg`, which is why native Windows isn't supported.

## The Docker sandbox, beyond the README

On top of what the README lists, `DockerShell` drops all Linux capabilities, sets `no-new-privileges`, leaves
only `/work` and a `/tmp` tmpfs writable, and runs as your user ID so files the agent creates stay yours. Each
command gets a new container, named so it can be killed on timeout. The file tools and grading still run on the
host.

## Tool definitions

`tool_definitions()` returns the default tools unless `--nav-tools` is on, which swaps in the paged `read_file`
and adds `search`. The definitions go with every request, so changing them changes what every model sees; see
"Keep published results comparable" in [CONTRIBUTING.md](../CONTRIBUTING.md#code-guidelines).
