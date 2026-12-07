"""Compare models from their benchmark results files.

Prints two Markdown tables: one row per model (pass rate, average steps, tokens and seconds), and passes per task
for every model. Only graded trials count; trials that ended in an API error are shown separately, never as fails.

Usage:
  python examples/compare_results.py                          # every file in evals/results/
  python examples/compare_results.py evals/results/a.json b.json
"""

import json
import sys
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent.parent / "evals" / "results"


def load(paths: list[Path]) -> list[dict]:
    runs = []
    for path in paths:
        data = json.loads(path.read_text())
        options = [k for k in ("nav_tools", "loop_guard") if data.get(k)] + ([data["sandbox"]] if data.get("sandbox") else [])
        label = data["model"] + "".join(f" +{o.replace('_', '-')}" for o in options)
        runs.append({"label": label, "results": data["results"]})
    return runs


def average(trials: list[dict], *keys: str) -> float:
    return sum(sum(t.get(k, 0) for k in keys) for t in trials) / len(trials) if trials else 0.0


def summary_table(runs: list[dict]) -> str:
    rows = ["| Model | Passed | API errors | Avg steps | Avg tokens | Avg seconds |", "|---|---|---|---|---|---|"]
    for run in runs:
        graded = [t for t in run["results"] if not t["error"]]
        rows.append(
            f"| `{run['label']}` | {sum(t['passed'] for t in graded)}/{len(graded)} | {len(run['results']) - len(graded)} "
            f"| {average(graded, 'steps'):.1f} | {average(graded, 'prompt_tokens', 'completion_tokens'):,.0f} "
            f"| {average(graded, 'seconds'):.0f} |"
        )
    return "\n".join(rows)


def per_task_table(runs: list[dict]) -> str:
    tasks = sorted({t["task"] for run in runs for t in run["results"]})
    rows = ["| Task | " + " | ".join(f"`{run['label']}`" for run in runs) + " |", "|---" * (len(runs) + 1) + "|"]
    for task in tasks:
        cells = []
        for run in runs:
            graded = [t for t in run["results"] if t["task"] == task and not t["error"]]
            cells.append(f"{sum(t['passed'] for t in graded)}/{len(graded)}" if graded else "-")
        rows.append(f"| {task} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]] or sorted(RESULTS_DIR.glob("*.json"))
    if not paths:
        sys.exit(f"No results files in {RESULTS_DIR}. Run agent-bench-eval first.")
    # Most passes first, in both tables.
    runs = sorted(load(paths), key=lambda run: -sum(t["passed"] for t in run["results"] if not t["error"]))
    print(summary_table(runs))
    print()
    print(per_task_table(runs))


if __name__ == "__main__":
    main()
