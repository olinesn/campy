"""tools/ci_time.py, the weekly look at how long CI's test runs on dev take."""

import json, pathlib, sys

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tools"))
import ci_time # noqa: E402 (after its folder is on the path)

# GitHub's own answer for a run of dev's (52352369089, the 2.14.0 release, 28 December 2026), less the keys nothing here reads
REAL = json.loads((HERE / "ci_time_jobs.json").read_text())["jobs"]


def test_a_real_run_s_jobs_and_the_longest_wait_for_a_runner():
	jobs, wait = ci_time.Jobs({}, REAL)
	assert len(jobs) == 11 and {"Python 3.12", "Python 3.12 on Windows", "Aravis fake camera", "ruff"} <= set(jobs)
	assert 5 < jobs["Python 3.12"] < 20 and jobs["ruff"] < 1 and 0 <= wait < 20
	# A job that was skipped or cancelled says nothing of how long it takes
	assert "ruff" not in ci_time.Jobs({}, [dict(j, conclusion="skipped") if j["name"] == "ruff" else j for j in REAL])[0]


def test_the_middle_run_decides_not_one_slow_one():
	def Run(windows, wait=0.1):
		return {"Python 3.12": 8.0, "Python 3.12 on Windows": windows, "ruff": 0.1}, wait
	lines, over = ci_time.Report([Run(9.0), Run(9.5), Run(19.0)], limit=10)
	assert not over and "9.5 min (limit 10; 9.0 to 19.0)" in lines[0]
	lines, over = ci_time.Report([Run(9.0), Run(10.5), Run(11.0, wait=6.0)], limit=10)
	assert over and "10.5 min" in lines[0] and lines[1].endswith("0.1 min.") and "Over the limit" in lines[-1]
	# The jobs, the slowest first: where to look
	assert [line.split("min  ")[1] for line in lines if line.startswith("  ")] == ["Python 3.12 on Windows", "Python 3.12", "ruff"]


def test_with_no_run_to_go_by_it_says_so_and_does_not_fail():
	assert ci_time.Report([], limit=10) == (["No finished test run on dev to go by."], False)
