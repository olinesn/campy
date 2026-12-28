#!/usr/bin/env python3
"""
How long CI's test runs on dev take, and which jobs hold them up: python tools/ci_time.py [--limit-min 10] [--runs 10]

Exits 1 when the slowest job of a run takes longer than --limit-min, in the middle (median) run of the latest --runs that
passed. The workflow ci-time.yml runs it every Monday, so that tests growing slower is seen when it starts: each time CI was
made faster in November and December 2026, new tests used it up again within weeks, unnoticed (5.2 to 7.6 minutes of tests
in the three weeks to 28 December). A median, so one slow runner or a slow download says nothing. The wait for a free
runner is given apart: it isn't the tests'.

Reads GitHub with its gh program (GH_TOKEN in a workflow). Only Python's standard library.
"""

import argparse, datetime, json, statistics, subprocess, sys


def Api(path):
	return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def Minutes(a, b):
	"""From a to b, two of GitHub's times, in minutes."""
	t = [datetime.datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (a, b)]
	return (t[1] - t[0]).total_seconds() / 60


def Jobs(run, jobs):
	"""{job: minutes} of a run, and the longest wait for a runner, from GitHub's answers for them. Not the jobs that were skipped."""
	jobs = [j for j in jobs if j.get("started_at") and j.get("completed_at") and j.get("conclusion") == "success"]
	return {j["name"]: Minutes(j["started_at"], j["completed_at"]) for j in jobs}, \
		max((Minutes(j["created_at"], j["started_at"]) for j in jobs if j.get("created_at")), default=0.0)


def Report(runs, limit):
	"""(lines to print, whether the runs are over the limit), from [({job: minutes}, wait)], the latest first."""
	if not runs:
		return ["No finished test run on dev to go by."], False
	slowest = [max(jobs.values()) for jobs, _ in runs if jobs]
	middle = statistics.median(slowest)
	names = sorted({n for jobs, _ in runs for n in jobs}, key=lambda n: -statistics.median(jobs[n] for jobs, _ in runs if n in jobs))
	lines = ["The slowest job of a run, in the middle one of dev's latest {}: {:.1f} min (limit {:g}; {:.1f} to {:.1f}).".format(
		len(runs), middle, limit, min(slowest), max(slowest)), "The longest wait for a runner, in the middle run: {:.1f} min.".format(
		statistics.median(wait for _, wait in runs)), "", "Each job, in its middle run:"]
	lines += ["  {:5.1f} min  {}".format(statistics.median(jobs[n] for jobs, _ in runs if n in jobs), n) for n in names]
	if middle > limit:
		lines += ["", "Over the limit. The log of the first job above ends with its slowest tests (\"slowest durations\"). Shorten those, "
			"or move work to a job that finishes sooner; docs/development.md says how the tests are divided."]
	return lines, middle > limit


def main():
	parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
	parser.add_argument("--repo", default="olinesn/campy")
	parser.add_argument("--limit-min", type=float, default=10)
	parser.add_argument("--runs", type=int, default=10)
	args = parser.parse_args()
	base = "repos/{}/actions".format(args.repo)
	found = Api("{}/workflows/tests.yml/runs?branch=dev&event=push&status=success&per_page={}".format(base, args.runs))["workflow_runs"]
	lines, over = Report([Jobs(run, Api("{}/runs/{}/jobs?per_page=50".format(base, run["id"]))["jobs"]) for run in found], args.limit_min)
	print("\n".join(lines))
	return 1 if over else 0


if __name__ == "__main__":
	sys.exit(main())
