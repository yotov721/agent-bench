import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

import run_evals

TASKS = run_evals.TASKS_DIR


def workdir(tmp_path, task, solved=True):
    work = tmp_path / "p"
    shutil.copytree(TASKS / task / "project", work)
    if solved:
        shutil.copytree(TASKS / task / "solution", work, dirs_exist_ok=True)
    return work


@pytest.mark.parametrize(
    "task, module",
    [
        ("01_fix_empty_list", "stats.py"),
        ("03_fix_rounding", "cart.py"),
        ("07_pagination", "paginate.py"),
        ("08_parse_duration", "duration.py"),
        ("10_shared_state", "config.py"),
    ],
)
def test_module_that_exits_at_import_fails_the_grader(tmp_path, task, module):
    work = workdir(tmp_path, task)
    (work / module).write_text("import sys\nsys.exit(0)\n")
    passed, _ = run_evals.grade(TASKS / task, work)
    assert not passed


def test_reference_solution_passes_the_grader(tmp_path):
    passed, detail = run_evals.grade(TASKS / "01_fix_empty_list", workdir(tmp_path, "01_fix_empty_list"))
    assert passed, detail
