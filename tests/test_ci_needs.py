"""
tools/ci_needs.py, which decides which of CI's jobs a pull request needs, and .github/workflows/tests.yml, which asks it: the jobs
that test campy's installer start only when something changed that can affect them.
"""

import ast, itertools, json, os, pathlib, re, subprocess, sys, types

import pytest
import yaml

import conftest

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tools"))
import ci_needs # noqa: E402 (after its folder is on the path)

WORKFLOW = yaml.safe_load((HERE.parent / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8"))["jobs"]
ALL = ["main", "heavy", "installs", "attacks", "newest", "solo"]
# GitHub's own answer for pull request 896, an alignment change: [name, the name before a rename], a line each
REAL = b"""["campy/align.py",null]
["campy/replug.py",null]
["campy/triggercheck.py",null]
["docs/sync.md",null]
["tests/test_align_replug_late.py",null]
["tests/test_align_replug_properties.py",null]
["tests/test_trigger_start.py",null]
"""
# The checks that the branch rules ask of a pull request (read on 2 January 2027), but for ruff
REQUIRED = {"Python 3.12", "Python 3.12 on Windows", "Python 3.12 on ARM", "Python 3.13", "Python 3.12, CPU-heavy tests",
	"Python 3.12 on Windows, CPU-heavy tests", "Python 3.12 on ARM, CPU-heavy tests", "Python 3.13, CPU-heavy tests"}


def decide(monkeypatch, answer, count, **env):
	"""The jobs of a pull request, from what GitHub answers; answer: bytes, or an error."""
	def run(command, **more):
		assert command[:2] == ["gh", "api"] and "pulls/7/files" in command[2]
		if isinstance(answer, Exception):
			raise answer
		return types.SimpleNamespace(stdout=answer)
	monkeypatch.setattr(ci_needs.subprocess, "run", run)
	return ci_needs.Decide(dict({"EVENT": "pull_request", "BASE": "dev", "PR": "7", "CHANGED": str(count), "GITHUB_REPOSITORY": "a/b"}, **env))


@pytest.mark.parametrize("files", [["campy/updater.py"], ["campy/installerpage.py"], ["campy/align.py", "campy/update.py"],
	["setup.py"], [".github/workflows/tests.yml"], [".github/apt_install.sh"], ["tools/ci_needs.py"], ["tests/conftest.py"],
	["tests/test_updater.py"], ["tests/test_update_redteam6.py"], ["tests/test_session.py"], ["configs/campy_config.yaml"],
	["docs/install.md"], ["campy/session.py"], ["campy/campy.py"], ["campy/live.py"], ["campy/panelpage.py"], ["campy/configschema.py"], ["campy/a_new_module.py"], ["something_new.toml"], [".gitattributes"]])
def test_what_can_affect_the_installer_runs_its_jobs(files):
	assert ci_needs.Needs(files)[:2] == (True, ALL)


@pytest.mark.parametrize("files", [["campy/align.py", "tests/test_align.py", "docs/sync.md"], ["campy/writer.py"], ["tests/test_match.py"],
	["tools/ci_time.py"], ["bench/bench_3d.py"], ["docs/quickstart.md"], ["docs/getting-started.md"]])
def test_what_cannot_does_not(files):
	assert ci_needs.Needs(files)[:2] == (True, ["main", "heavy"])


def test_docs_only_skips_the_other_jobs_steps_too():
	assert ci_needs.Needs(["docs/sync.md", "README.md", "docs/updates/hardware-guide/x.html"])[:2] == (False, ["main", "heavy"])


def test_an_alignment_change_as_github_lists_it(monkeypatch):
	code, parts, why = decide(monkeypatch, REAL, 7)
	assert (code, parts) == (True, ["main", "heavy"]) and "don't run" in why
	# A file moved out of the installer's way is one of its files all the same
	moved = REAL.replace(b'sync.md",null', b'sync.md","campy/updater.py"')
	assert decide(monkeypatch, moved, 7)[1] == ALL


@pytest.mark.parametrize("answer, count", [(subprocess.CalledProcessError(1, "gh"), 7), (FileNotFoundError("gh"), 7),
	(subprocess.TimeoutExpired("gh", 120), 7), (b"", 0), (b"", 7), (REAL, 3001), (REAL, ""), (b"<html>", 7), (b'{"message": "x"}\n', 1)])
def test_a_list_that_cannot_be_read_or_is_cut_short_runs_everything(monkeypatch, answer, count):
	assert decide(monkeypatch, answer, count)[:2] == (True, ALL)


def test_everything_runs_on_dev_by_hand_and_on_a_pull_request_to_master(monkeypatch):
	for env in ({"EVENT": "push"}, {"EVENT": "workflow_dispatch"}, {"EVENT": ""}, {"BASE": "master"}):
		assert decide(monkeypatch, REAL, 7, **env)[:2] == (True, ALL)


# ------------------------------------------------------------------ the workflow

def value(expression, **known):
	"""What GitHub makes of an expression in the workflow: this file's few kinds of them, which read the same in Python."""
	text = expression.replace("&&", " and ").replace("||", " or ").replace("success()", "True").replace("failure()", "False")
	return eval(re.sub(r"!(?!=)", " not ", text), {}, known)


def jobs(parts, code="true"):
	"""The test jobs that start: {name: what its expressions read}."""
	job, out = WORKFLOW["pytest"], {}
	needs = types.SimpleNamespace(changes=types.SimpleNamespace(outputs=types.SimpleNamespace(code=code, parts=json.dumps(parts))))
	axes = dict(job["strategy"]["matrix"])
	exclude = axes.pop("exclude")
	axes["part"] = value(re.fullmatch(r"\$\{\{(.*)\}\}", axes["part"])[1], needs=needs, fromJSON=json.loads)
	for values in itertools.product(*axes.values()):
		one = dict(zip(axes, values))
		if any(all(one[k] == v for k, v in no.items()) for no in exclude):
			continue
		known = {"matrix": types.SimpleNamespace(**one), "needs": needs}
		out[re.sub(r"\$\{\{(.*?)\}\}", lambda m: str(value(m[1].strip(), **known)), job["name"])] = known
	return out


def test_a_change_that_cannot_affect_the_installer_starts_the_required_jobs_and_none_of_the_installers():
	assert set(jobs(ci_needs.ALWAYS)) == REQUIRED
	full = set(jobs(ALL))
	assert REQUIRED < full and len(full) == 21 and len([name for name in full if "installer" in name]) == 13


def test_docs_only_runs_no_step_of_tests():
	# (That a full round runs each of them once on every platform: tests/test_ci_parts.py)
	steps = [step for step in WORKFLOW["pytest"]["steps"] if "-m pytest" in step.get("run", "")]
	assert steps and not any(value(step["if"], **known) for step in steps for known in jobs(ci_needs.ALWAYS, code="false").values())


@pytest.mark.skipif(sys.platform == "win32", reason="the step runs on Linux")
@pytest.mark.parametrize("broken", [False, True])
def test_the_step_writes_what_the_jobs_read_even_when_the_program_fails(tmp_path, broken):
	step, = [s for s in WORKFLOW["changes"]["steps"] if s.get("id") == "files"]
	assert WORKFLOW["changes"]["outputs"] == {name: "${{ steps.files.outputs." + name + " }}" for name in ("code", "parts")}
	python = tmp_path / "python3"
	python.write_text("#!/bin/sh\n" + ("exit 1\n" if broken else 'exec "{}" "$@"\n'.format(sys.executable)))
	python.chmod(0o755)
	out = tmp_path / "out"
	env = dict(os.environ, PATH="{}{}{}".format(tmp_path, os.pathsep, os.environ["PATH"]), GITHUB_OUTPUT=str(out), EVENT="push")
	subprocess.run(["bash", "-e", "-c", step["run"]], check=True, cwd=str(HERE.parent), env=env)
	said = dict(line.split("=", 1) for line in out.read_text().splitlines())
	assert said["code"] == "true" and json.loads(said["parts"]) == ALL


# ------------------------------------------------------------------ the lists

def imports(path):
	"""The modules that a file names in an import, wherever in it."""
	for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
		if isinstance(node, ast.Import):
			yield from (alias.name for alias in node.names)
		elif isinstance(node, ast.ImportFrom):
			yield from ["{}.{}".format(node.module, alias.name) for alias in node.names] + [node.module]


def test_the_files_that_the_installers_tests_take_helpers_from_are_on_the_list():
	own = conftest.INSTALLS | conftest.ATTACKS | conftest.NEWEST
	used = {name + ".py" for test in own for name in imports(HERE / test) if name and (HERE / (name + ".py")).exists()}
	assert "test_panel.py" in used and used <= own | ci_needs.HELPERS
	assert all(ci_needs.Affects("tests/" + name) for name in own)


def test_the_modules_said_not_to_matter_are_there_and_neither_use_the_installer_nor_are_used_by_it():
	root, lists = HERE.parent, (ci_needs.LOADED_ONLY, ci_needs.IN_A_PROGRAM)
	said = lists[0] | lists[1]
	assert len(said) == len(lists[0]) + len(lists[1]) and all((root / name).is_file() for name in said)
	installer = {"campy.updater", "campy.update"}
	for name in said: # one that starts to ask the installer something comes off the list
		assert not installer & set(imports(root / name)), name
	for name in ("updater", "update", "installerpage", "children", "strictjson"): # and one that it starts to use
		assert not said & {module.replace(".", "/") + ".py" for module in imports(root / "campy" / (name + ".py")) if module}, name
