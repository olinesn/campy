"""
CI's test steps (.github/workflows/tests.yml) divide the tests between six jobs by their marks (tests/conftest.py). Each test
must be in exactly one step: one in none would never run, and CI would pass all the same.
"""

import itertools, pathlib, re, sys

import yaml

import conftest

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tools"))
import ci_needs # noqa: E402 (after its folder is on the path)

WORKFLOW = (HERE.parent / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
MARKS = ("alone", "heavy", "later", "installs", "attacks", "newest")


def test_every_test_is_in_exactly_one_step_whatever_its_marks():
	jobs = WORKFLOW[WORKFLOW.index("\n  pytest:"):WORKFLOW.index("\n  aravis:")]
	steps = re.findall(r'python -m pytest [^\n]* -m "?([^"\n]+?)"? tests$', jobs, re.M)
	assert len(steps) == jobs.count("python -m pytest ") == 9, steps
	assert {word for step in steps for word in step.split()} == {*MARKS, "and", "not"}
	for has in itertools.product((False, True), repeat=len(MARKS)):
		marks = dict(zip(MARKS, has))
		if sum(marks[name] for name in ("later", "installs", "attacks", "newest")) > 1:
			continue # a file is on one list at most: the next test
		runs = [step for step in steps if eval(step, {}, marks)] # the marks' names, and, not: checked above
		assert len(runs) == 1, (marks, runs)


def test_each_step_runs_in_exactly_one_job_of_each_platform():
	# By the steps' own conditions: one that no job of a platform meets would leave its tests out there, and CI would pass
	job = yaml.safe_load(WORKFLOW)["jobs"]["pytest"]
	matrix, steps = job["strategy"]["matrix"], [step for step in job["steps"] if "python -m pytest " in step.get("run", "")]
	parts = {} # those of a full round: "part" is what tools/ci_needs.py answers
	for one in itertools.product(matrix["os"], matrix["python"], ci_needs.ALWAYS + ci_needs.INSTALLER):
		if not any(no.items() <= dict(zip(("os", "python", "part"), one)).items() for no in matrix["exclude"]):
			parts.setdefault(one[:2], []).append(one[2])
	assert len(parts) == 4 and len(steps) == 9
	for (os, python), its in parts.items():
		for step in steps:
			said = step["if"].replace("needs.changes.outputs.code == 'true'", "True").replace("(success() || failure())", "True")
			for a, b in (("matrix.os", "os"), ("matrix.part", "part"), ("matrix.python", "python"), ("&&", "and"), ("||", "or")):
				said = said.replace(a, b)
			runs = [part for part in its if eval(said, {}, {"os": os, "part": part, "python": python})]
			assert len(runs) == 1, (os, python, step["name"], runs)


def test_the_files_moved_to_the_heavy_job_are_there_and_need_nothing_only_the_main_job_installs():
	for name in conftest.LATER:
		text = (HERE / name).read_text(encoding="utf-8")
		assert "def test_" in text and "nireyecam" not in text and "CAMPY_TEST_FFPROBE" not in text, name
		assert "pytest.mark.heavy" not in text, name


def test_the_installers_files_are_there_and_each_file_is_on_one_list():
	lists = (conftest.LATER, conftest.INSTALLS, conftest.ATTACKS, conftest.NEWEST)
	assert len(set().union(*lists)) == sum(map(len, lists))
	installer = {path.name for path in HERE.glob("test_update*.py") if "pytest.mark.heavy" in path.read_text(encoding="utf-8")}
	assert installer == conftest.INSTALLS | conftest.ATTACKS | conftest.NEWEST # a new file of them goes on one of the three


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
	lists = {"later": conftest.LATER, "installs": conftest.INSTALLS, "attacks": conftest.ATTACKS, "newest": conftest.NEWEST}
	items = [Item(name) for names in lists.values() for name in sorted(names)] + [Item("test_align.py"), Item("test_ci_parts.py")]
	conftest.pytest_collection_modifyitems(None, items)
	for mark, names in lists.items():
		assert [item.path.name for item in items if item.marks == [mark]] == sorted(names)
	assert [item.marks for item in items[-2:]] == [[], []]
