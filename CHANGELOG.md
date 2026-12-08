# Changelog

All notable changes to agent-bench are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

A change that alters what the model sees by default (system prompt, tool definitions, token or turn limits) makes
new benchmark results incomparable with earlier ones, so it is called out under **Benchmark** and gets at least a
minor version bump.

## [Unreleased]

## [0.1.1] - 2026-12-08

### Fixed

- The default model is now `nvidia/nemotron-3.5-lightning:free`. The previous default,
  `poolside/laguna-s-2.1:free`, is no longer free on OpenRouter, so a fresh install failed on its first model call
  unless `--model` or `LLM_MODEL` was set.

## [0.1.0] - 2026-12-07

First release.

### Added

- Coding agent (`agent-bench`): a tool-use loop over any OpenAI-compatible API, with `list_dir`, `read_file`,
  `write_file`, `edit_file` and `run_shell`, all confined to the project folder. Writes, edits and shell commands
  ask for approval unless `--yes` is given.
- Benchmark runner (`agent-bench-eval`) with ten graded tasks, hidden graders, and `--validate` to prove each task
  fails untouched and passes with its reference solution.
- Results saved after every trial, resumable runs, and a clean stop at OpenRouter's daily free-request limit.
- Rate-limited model calls are retried in place, honouring `Retry-After` and `X-RateLimit-Reset`; API errors are
  reported separately and never scored as failures.
- Optional Langfuse tracing: one trace per session or trial, named after the task and tagged with the model, with
  `passed` and `ended` scores posted after grading. A `trace_id` is recorded for every trial.
- Opt-in `--nav-tools`: a paged `read_file` and a read-only regex `search` tool.
- Opt-in `--loop-guard`: nudges, then stops, a model that repeats a tool call, keeps rewriting a file or sends
  empty replies.
- Opt-in `--sandbox docker`: each shell command runs in a fresh container with only the work folder, no network,
  a read-only root filesystem and capped resources.
- Each non-default option saves to its own results file, so default results stay comparable.
- Packaging with `pyproject.toml` and a `uv.lock`; CI runs ruff, pytest and task validation on Python 3.11 and 3.13.
- Published results for three free OpenRouter models, with a failure analysis of every failed trial.

### Security

- API keys from `.env` are removed from the environment of `run_shell` commands.
- `run_shell` closes stdin and kills the whole process group afterwards, so nothing it starts outlives it.
- Local checkout paths are kept out of grader output and committed results.

[Unreleased]: https://github.com/yotov721/agent-bench/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/yotov721/agent-bench/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/yotov721/agent-bench/releases/tag/v0.1.0
