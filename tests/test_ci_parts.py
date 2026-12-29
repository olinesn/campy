"""
CI's test steps (.github/workflows/tests.yml) divide the tests between two jobs by their marks (tests/conftest.py). Each test
must be in exactly one step: one in none would never run, and CI would pass all the same.
"""

import itertools, pathlib, re

import conftest

HERE = pathlib.Path(__file__).parent
WORKFLOW = (HERE.parent / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
MARKS = ("alone", "heavy", "later")


def test_every_test_is_in_exactly_one_step_whatever_its_marks():
	jobs = WORKFLOW[WORKFLOW.index("\n  pytest:"):WORKFLOW.index("\n  aravis:")]
	steps = re.findall(r'python -m pytest [^\n]* -m "?([^"\n]+?)"? tests$', jobs, re.M)
	assert len(steps) == jobs.count("python -m pytest ") == 4, steps
	assert {word for step in steps for word in step.split()} == {*MARKS, "and", "not"}
	for has in itertools.product((False, True), repeat=len(MARKS)):
		marks = dict(zip(MARKS, has))
		runs = [step for step in steps if eval(step, {}, marks)] # the marks' names, and, not: checked above
		assert len(runs) == 1, (marks, runs)


def test_the_files_moved_to_the_heavy_job_are_there_and_need_nothing_only_the_main_job_installs():
	for name in conftest.LATER:
		text = (HERE / name).read_text(encoding="utf-8")
		assert "def test_" in text and "nireyecam" not in text and "CAMPY_TEST_FFPROBE" not in text, name
		assert "pytest.mark.heavy" not in text, name


class Item:
	"""A collected test, as far as conftest.pytest_collection_modifyitems looks at one."""

	def __init__(self, name):
		self.path, self.marks = HERE / name, []

	def add_marker(self, mark):
		self.marks.append(mark)

	def get_closest_marker(self, name):
		return None


def test_only_the_moved_files_tests_get_the_mark(monkeypatch):
	monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
	items = [Item(name) for name in (*sorted(conftest.LATER), "test_align.py", "test_ci_parts.py")]
	conftest.pytest_collection_modifyitems(None, items)
	assert [item.path.name for item in items if item.marks == ["later"]] == sorted(conftest.LATER)
	assert [item.marks for item in items[-2:]] == [[], []]
