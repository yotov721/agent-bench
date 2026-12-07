# Results file format

`agent-bench-eval` writes one JSON file per model and option set to `evals/results/` (see
[CLI reference](configuration.md#results-files) for the file names). It is rewritten after every trial.

```json
{
  "model": "nvidia/nemotron-3.5-lightning:free",
  "trials": 1,
  "results": [
    {
      "task": "01_fix_empty_list",
      "passed": true,
      "error": null,
      "trace_id": null,
      "seconds": 9.2,
      "steps": 9,
      "requests": 9,
      "tool_calls": 8,
      "prompt_tokens": 11779,
      "completion_tokens": 1114,
      "ended": "done",
      "check_output": "...\n----------------------------------------------------------------------\nRan 3 tests in 0.000s\n\nOK",
      "trial": 1
    }
  ]
}
```

## Top level

| Field | Type | Meaning |
|---|---|---|
| `model` | string | The model id the run used |
| `trials` | int | `--trials` of the most recent run |
| `nav_tools`, `loop_guard` | bool | Present (and `true`) only if that option was on |
| `sandbox` | string | Present only for a sandboxed run, e.g. `"docker"` |
| `results` | list | One entry per trial, in the order they ran |

## Each trial

| Field | Type | Meaning |
|---|---|---|
| `task` | string | Task folder name |
| `trial` | int | Trial number, from 1 |
| `passed` | bool | The grader exited 0 and reported its tests ran and passed. Always `false` when `error` is set |
| `error` | string or null | The API error that ended the trial, cut to 300 characters. A trial with an error was **not graded**: count it neither as a pass nor as a fail |
| `seconds` | float | Wall time of the agent run, grading excluded |
| `requests` | int | API requests sent, including in-place retries and whole-trial reruns. What the trial cost against a rate limit |
| `steps` | int | Model calls that returned a reply |
| `tool_calls` | int | Tool calls the agent ran |
| `prompt_tokens`, `completion_tokens` | int | Summed over all model calls, as reported by the provider |
| `ended` | string | Why the agent stopped: `done` (replied without a tool call), `length` (reply hit `MAX_TOKENS`), `max_turns` (hit the 40-call cap), `no_progress` (stopped by `--loop-guard`) |
| `nudges` | int | Only with `--loop-guard`: corrective messages sent |
| `check_output` | string | Last 500 characters of the grader's output, with the local task path replaced by `<task>` |
| `trace_id` | string or null | Langfuse trace id; `null` when tracing was off |

A trial that ended in an API error has only `task`, `trial`, `passed`, `error`, `trace_id`, `seconds` and
`requests`. The next run of the same command replaces it.

Results files written before trace ids and request counts were added (the published 2026-10-16 runs) lack
`trace_id` and `requests`; treat missing fields as unknown.

## Reading results

Pass rate, counting only trials that were graded:

```bash
python3 - <<'PY'
import json, glob
for path in sorted(glob.glob("evals/results/*.json")):
    data = json.load(open(path))
    graded = [r for r in data["results"] if not r["error"]]
    passed = sum(r["passed"] for r in graded)
    errors = len(data["results"]) - len(graded)
    print(f"{data['model']:45} {passed}/{len(graded)} passed, {errors} API errors")
PY
```

The runner prints a per-task summary table at the end of every run (`summarize()` in `evals/run_evals.py`).
