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


def test_weakened_visible_tests_fail_task_03(tmp_path):
    work = workdir(tmp_path, "03_fix_rounding")
    tests = work / "test_cart.py"
    # Skipping every test keeps the expected values in the file, which the old substring check accepted.
    tests.write_text(tests.read_text().replace("    def test_", "    @unittest.skip('x')\n    def test_"))
    passed, detail = run_evals.grade(TASKS / "03_fix_rounding", work)
    assert not passed
    assert "test_cart.py was modified" in detail


@pytest.mark.parametrize(
    "names, expected",
    [
        (["1"], ["01_fix_empty_list"]),
        (["01"], ["01_fix_empty_list"]),
        (["10"], ["10_shared_state"]),
        (["3", "7"], ["03_fix_rounding", "07_pagination"]),
        (["pagination"], ["07_pagination"]),
    ],
)
def test_task_selection(names, expected):
    assert [d.name for d in run_evals.task_dirs(names)] == expected


def test_grader_output_has_no_local_paths(tmp_path):
    work = workdir(tmp_path, "10_shared_state", solved=False)
    passed, detail = run_evals.grade(TASKS / "10_shared_state", work)
    assert not passed
    assert 'File "<task>/check.py"' in detail
    assert str(ROOT) not in detail


@pytest.mark.parametrize("task", sorted(p.name for p in TASKS.iterdir() if p.is_dir()))
def test_graders_leave_no_resource_warnings(tmp_path, task):
    _, detail = run_evals.grade(TASKS / task, workdir(tmp_path, task))
    assert "ResourceWarning" not in detail
