# Roadmap

Where agent-bench is going next. This is a plan, not a promise: items move as results come in. Ideas and
proposals are welcome as issues; see [CONTRIBUTING.md](CONTRIBUTING.md).

The rule behind every item: **published results must stay comparable.** Anything that changes what the model sees
by default is either an opt-in flag with its own results file, or a new task. Existing tasks aren't changed after
their results are published.

## Done

- Agent loop, tools, ten validated tasks and a resumable benchmark runner.
- Published results for three free OpenRouter models, with a failure analysis of every failed trial.
- Langfuse tracing with a `trace_id`, task, model and trial on every benchmark trial, and the grade posted as scores.
- Rate limits retried in place instead of rerunning whole trials; requests counted per trial.
- Opt-in `--nav-tools` (paged `read_file`, `search`), `--loop-guard` and `--sandbox docker`.
- Packaging with `pyproject.toml` and `uv.lock`; CI on Python 3.11 and 3.13.

## Now

- **Replace the default model.** As of 2026-12-07, none of the three benchmarked models is free on OpenRouter
  any more, including `poolside/laguna-s-2.1:free`, the default in `agent.py`. A fresh install fails on its
  first model call until `--model` or `LLM_MODEL` is set.
- **Rerun the benchmark on models that are free today**, 3 trials per task, on the current harness, so the results
  include trace ids and request counts. Keep the 2026-10-16 results as they are, labelled with their date.

## Next: experiments the published results point to

Each runs as an opt-in flag against the default on the same models, so the difference can be measured.

- **"Stop when the tests pass."** Two of the ten failures were runaway loops that kept going after the work was
  done. Try one line in the system prompt.
- **Measure `--loop-guard` and `--nav-tools`.** Both exist; neither has published results yet.
- **A larger output budget for reasoning models.** One failure was a reply that spent all 8,000 output tokens
  (`MAX_TOKENS`) on reasoning. Measure how often that happens and what a bigger budget changes.
- **Weak self-checks.** 7 of 10 failures ended with the model reporting success after a check it ran itself.
  Try asking the model to test with inputs other than the sample it was given.

## Next: tasks

- **A clarified task 10.** Task 10's grader requires something its instruction doesn't say. Add a new task with
  the requirement stated, and keep task 10 as it is for comparison.
- **Tasks the current ten don't cover**, for example: a bug that only shows in a traceback from another module, a
  change that needs searching a project too large to read file by file (where `--nav-tools` should matter), and
  a fix to configuration or packaging rather than code.

## Later

- Bigger, multi-folder projects, to see how models handle code they can't read in full.
- The Docker sandbox for the interactive agent, not only for benchmark runs.
- Results over time: the same models rerun on a schedule, to see how free models change.
- A comparison with a few paid models, as a reference point for the free ones.
