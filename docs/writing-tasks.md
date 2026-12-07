# Writing an eval task

A task is a folder in `evals/tasks/` named `NN_short_name`, where `NN` is the next free number. The runner picks up
every folder there, in name order.

```
evals/tasks/11_my_task/
  task.md       the instruction, the only thing the agent is told
  project/      the starting files; the agent works on a copy
  solution/     a reference fix, copied over project/ by --validate
  check.py      the hidden grader
  ...           anything else check.py needs (task 05 keeps mutants/ here)
```

## 1. Pick what it tests

Look at the [task table](../README.md#the-tasks) first. A new task should test a skill or a failure mode the
existing ten don't: a different kind of bug, a different kind of change, or a trap a plausible-looking fix falls
into. Keep it small: the agent has 40 model calls, and the benchmark compares models on driving the loop, not on
reading large codebases.

## 2. Write `task.md`

Write it the way a user would ask, in a few sentences. State every requirement the grader will check. If the
grader requires something the instruction doesn't say, the task measures guessing, not skill: in the published
results, task 10 failed in all six trials for exactly this reason.

Don't mention the grader, and don't give the fix away.

## 3. Write `project/`

The smallest code that makes the task real. It must be plain Python with no third-party dependencies (the grader
and the agent's shell use whatever Python runs the benchmark, and the Docker sandbox has no network to install
packages). If the agent should run tests, include them; `pytest` is available in the sandbox image.

## 4. Write `check.py`

The runner executes `python check.py` with the **work folder as the current directory**; the grader itself stays
in the task folder, which the agent's file tools can't reach. Rules:

- **Use `unittest` and end with `unittest.main()`.** A pass needs exit code 0 *and* unittest's
  `Ran N tests ... OK` summary as the last thing on stderr, so a solution that exits early can't pass. Don't print
  to stderr after the tests run.
- **Import the agent's code from the work folder**: `sys.path.insert(0, os.getcwd())`, then `import module`.
- **Use `HERE = Path(__file__).parent` for the grader's own files**, such as an untouched copy of a file from
  `project/`.
- **Grade behaviour, not text.** Call the functions, run the script, compare outputs. Don't compare the agent's
  source with the reference solution: there are many right answers.
- **Defend against shortcuts.** If the agent could pass by editing the tests or the data instead of the code,
  restore or compare those files first. Task 03 checks its test file byte for byte; task 06 copies the original
  CSV back before grading; task 05 checks the module under test wasn't changed.
- **Test with inputs the agent hasn't seen.** Task 06 grades a second CSV as well as the sample, which caught a
  model that hard-coded the sample's header.
- **No network, no randomness, under 60 seconds** (`CHECK_TIMEOUT`). Run subprocesses with a `timeout`.
- Failure messages should say what went wrong; they end up in the results file as `check_output` (last 500
  characters).

A minimal grader:

```python
import os, sys, unittest
sys.path.insert(0, os.getcwd())
import stats


class Check(unittest.TestCase):
    def test_empty(self):
        self.assertIsNone(stats.mean([]))

    def test_non_empty_unchanged(self):
        self.assertEqual(stats.mean([1, 2, 3, 4]), 2.5)


unittest.main()
```

## 5. Write `solution/`

Only the files that change. `--validate` copies `solution/` over a fresh copy of `project/`, so files you leave
out keep their starting content.

## 6. Validate

```bash
uv run agent-bench-eval --validate --tasks 11
```

The task must show `fails before: True  passes after solution: True  ok`. If it says `BROKEN`, the grader's
output is printed below it. CI runs `--validate` on every task.

Then run it against a real model a few times. If every model fails, read the traces or the `check_output` before
blaming the models: the task may be ambiguous.

```bash
uv run agent-bench-eval --model <model-id> --tasks 11 --trials 3
```

## 7. Don't tune it to the results

Once a task has published results, don't change it. Changing a task after seeing how models do fits the benchmark
to the answers. If a task turns out to be ambiguous, say so in the README and add a corrected version as a new task.
