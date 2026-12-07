# Architecture

agent-bench has three parts: a coding agent (`agent.py` and `tools.py`), a benchmark runner (`evals/run_evals.py`)
that drives the agent through graded tasks, and optional tracing (`tracing.py`). This page describes how they work
together. The README has diagrams of the [agent loop](../README.md#the-agent-loop) and
[the benchmark](../README.md#the-benchmark).

## The agent loop (`agent.py`)

`respond()` handles one user message:

1. Send the system prompt, the conversation so far and the tool definitions to the model
   (`client.chat.completions.create`, through the OpenAI SDK, to `LLM_BASE_URL`).
2. Append the reply to the conversation. If it contains tool calls, run each one and append its result as a
   `tool` message, then go back to step 1.
3. Stop when the model replies without a tool call (`ended: "done"`), when a reply is cut off by the
   `MAX_TOKENS` output limit (`"length"`), after `MAX_TURNS` model calls (`"max_turns"`), or when the loop guard
   gives up (`"no_progress"`).

`respond()` returns run statistics (model calls, API requests including retries, tool calls, token counts and the
reason it ended). The runner stores them in the results file.

Design rules the loop keeps:

- **Errors go to the model, not up the stack.** Invalid JSON arguments, a missing file, a non-unique
  `old_string`, a timeout or any unexpected exception in a tool becomes a tool message starting with `Error:`, so
  the model can recover. A bad tool call never crashes the loop.
- **History stays valid.** A reply cut off by the length limit is not acted on, and its tool calls are dropped, so
  the conversation never holds a tool call without its result. In interactive mode, a turn that ends in an API
  error is removed from the history.
- **Approvals.** `write_file`, `edit_file` and `run_shell` (`NEEDS_APPROVAL` in `tools.py`) ask
  `Allow ...? [y/N]` before running, unless `--yes` is given. A refusal goes back to the model as
  "The user declined this action." The benchmark always auto-approves.

### Retries (`call_model`)

The OpenAI SDK's own retries are switched off, so every request is counted. `call_model` retries a single model
call in place, up to `CALL_RETRIES` (5) times:

- **Rate limits (429):** waits as long as the `Retry-After`, `Retry-After-Ms` or `X-RateLimit-Reset` header asks,
  or 10 s doubled each retry if none is given. If the wait would be over `RETRY_MAX_WAIT` (120 s), or the error is
  OpenRouter's daily free-request limit, it gives up at once.
- **Connection errors and 5xx:** waits 1, 2, 4, ... seconds.
- **Anything else** (bad request, auth, unknown model) is raised immediately.

### Loop guard (opt-in, `--loop-guard`)

`LoopGuard` watches for a run that isn't making progress:

- the same tool call with identical arguments `REPEAT_LIMIT` (3) times in a row,
- the same file written or edited `REWRITE_LIMIT` (6) times,
- a reply with neither text nor a tool call.

The first time, the model gets one corrective user message. The next time, the run ends with
`ended: "no_progress"`. The number of corrective messages is stored as `nudges`.

## The tools (`tools.py`)

| Tool | Notes |
|---|---|
| `list_dir` | Directories first, with a trailing `/` |
| `read_file` | Whole file, truncated at `MAX_OUTPUT_CHARS` (20,000). Binary files are an error |
| `read_file` with `--nav-tools` | Also takes `offset` and `limit`. Returns numbered lines and the offset to continue from |
| `search` (`--nav-tools` only) | Python regex over file contents, optional `path` and `glob`. Returns `path:line: text`; skips `.git`, `.venv`, `node_modules` and other tool folders, binary files and files over 1 MB; at most 200 matches |
| `write_file` | Creates parent folders |
| `edit_file` | Replaces exactly one occurrence of `old_string`. Zero or several occurrences are an error |
| `run_shell` | Runs in the project folder, 120 s timeout, output truncated at 20,000 characters |

The navigation tools are off by default because tool definitions are sent with every request: a default run
sends exactly the definitions the published results used.

### Confinement

Every path is resolved and must stay inside the project root; `../` and absolute paths outside it are rejected,
and `search` skips symlinks that point outside. This confines the *file tools* only. `run_shell` runs whatever the
model asks, with your user's permissions, which is why it needs approval.

`run_shell` on the host (`HostShell`):

- removes `OPENROUTER_API_KEY` and the Langfuse keys from the command's environment,
- closes stdin, so a command that prompts can't wait on your terminal,
- runs the command in its own process group and kills the group afterwards, so nothing it starts outlives it.

### Docker sandbox (`--sandbox docker`, eval runner only)

`DockerShell` runs each command in a fresh `agent-bench-sandbox` container (built from `evals/sandbox/Dockerfile`)
with only the work folder mounted at `/work`, no network, a read-only root filesystem (plus a writable `/tmp`), all
capabilities dropped, `no-new-privileges`, no host environment variables, and limits of 2 CPUs, 2 GB of memory
and 256 processes. Commands run as your user ID, so files they create stay yours. The file tools and the grading
still run on the host.

## The benchmark runner (`evals/run_evals.py`)

For each selected task and trial:

1. Copy `project/` to a new temporary folder (under `~/.cache/agent-bench/work` with the Docker sandbox, so the
   Docker VM can mount it).
2. Run `agent.respond()` there with `task.md` as the only user message, tools auto-approved and output hidden.
3. Run the task's `check.py` with the temporary folder as its working directory. The grader lives outside that
   folder, so the agent can't read it through its file tools.
4. A trial passes only if `check.py` exits 0 **and** its output ends with unittest's `Ran N tests ... OK`
   summary, so code that calls `sys.exit(0)` on import can't pass.
5. Append the result to the results file and save it.

API errors are handled in two layers: `call_model` retries the single call in place, and if that gives up with a
rate limit, the runner reruns the whole trial up to 3 times (waiting 30, 60, 90 s). A trial that still ends in an
API error is saved with its `error` and is never counted as a pass or a fail. On the next run of the same command,
it is retried; finished trials are kept. If OpenRouter's daily free-request limit is hit, the run stops, doesn't
record that trial, and exits with code 2.

Before a run with a `:free` OpenRouter model, the runner shows the remaining free requests for the day and refuses
to start at zero.

`--validate` runs no model. For each task it grades the untouched `project/`, which must fail, then copies
`solution/` over it and grades again, which must pass. CI runs it on every pull request.

## Tracing (`tracing.py`)

Every function in `tracing.py` is a no-op unless both `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set.
When they are:

- `session()` opens one root observation (`agent-session`) per interactive session or per benchmark trial, with a
  new session id. Benchmark traces are named after the task, tagged with the model and the task, and carry `task`,
  `model` and `trial` metadata.
- `generation()` records each model call (`messages.create`): input messages, output and token usage.
- `tool_span()` records each tool call: arguments, output, and `level: ERROR` for errors.
- `score()` attaches the grade to a benchmark trace: a boolean `passed` and a categorical `ended` (`done`,
  `length`, `max_turns`, `no_progress`, or `api_error` for a trial that was never graded).

The trial's `trace_id` is stored in the results file, so a result can be opened in Langfuse directly.
