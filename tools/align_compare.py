#!/usr/bin/env python3
"""
Two versions of campy-align on real recordings: does the new one refuse or doubt a good camera, or move a frame?

    python tools/align_compare.py D:/data/2026-11-12_14-09-13 --base ../campy-dev
    python tools/align_compare.py <recording> <recording> ... --base <another checkout of campy>

For a change to which cameras campy-align puts on the trigger's timeline (campy/triggercheck.py), before its pull request
is marked ready: on each rig's longest recordings. Made-up cameras pass because they are made like the ones the check was
written for; a good real camera that this names as refused or unconfirmed blocks the merge.

It copies each recording's small files (frame times, arrival times, metadata and the trigger's records, never a video) to
a temporary folder and runs both versions there, so the recording itself is only read. Then the same copies once more with
one camera, and with every camera, made slow (its real clock and arrival delays kept, its frames at a rate of its own):
the new version has to say so. Without a record of the trigger, every camera slow by the same little is a known limit.

Exit status: 0 when no camera is worse off and every slow one was said, else 1. Needs numpy; both versions run in this
Python. On a rig PC, hold its lock: any Python there counts as in use.
"""

import argparse, csv, glob, json, os, shutil, subprocess, sys, tempfile

import numpy as np

SMALL = ("trigger.json", "sync.json", "session.json", "box/campy-box.cameras.json", "box/campy-box.events.jsonl",
	"pico/*/timestamps.txt", "*/metadata.csv", "*/frametimes.npy", "*/hosttimes.npy", "*/replugs.csv", "*/segments.csv", "*/ratcam_frames.csv",
	"*/ratcam_sync.csv")
RUN = "import json, sys; from campy import align; print(json.dumps(align.Run(sys.argv[1], log=lambda *_: None)))"
SLOW = {"at two thirds of the trigger's rate": 0.677, "4 % slow": 0.96}


def Copy(recording, to):
	for pattern in SMALL:
		for path in glob.glob(os.path.join(glob.escape(recording), *pattern.split("/"))):
			out = os.path.join(to, os.path.relpath(path, recording))
			os.makedirs(os.path.dirname(out), exist_ok=True)
			shutil.copyfile(path, out)


def Align(checkout, folder):
	"""alignment.json's content from the campy-align of a checkout, and each camera's triggers; or its error's last line."""
	run = subprocess.run([sys.executable, "-c", RUN, folder], capture_output=True, text=True, cwd=checkout,
		env=dict(os.environ, PYTHONPATH=checkout))
	if run.returncode:
		return (run.stderr.strip().splitlines() or ["exit code {}".format(run.returncode)])[-1], {}
	triggers = {}
	for path in glob.glob(os.path.join(glob.escape(folder), "*", "aligned.csv")):
		with open(path, newline="") as f:
			triggers[os.path.basename(os.path.dirname(path))] = np.array([float(r["trigger"]) for r in csv.DictReader(f)])
		os.remove(path)
	return json.loads(run.stdout), triggers


def Triggered(folder):
	out = []
	for path in sorted(glob.glob(os.path.join(glob.escape(folder), "*", "metadata.csv"))):
		with open(path, newline="") as f:
			meta = dict(r for r in csv.reader(f) if len(r) == 2)
		if meta.get("cameraMake") != "ratcam" and meta.get("cameraTrigger", "None") != "None" and os.path.isfile(os.path.join(
				os.path.dirname(path), "frametimes.npy")):
			out.append((meta.get("cameraName", os.path.basename(os.path.dirname(path))), os.path.dirname(path)))
	return out


def MakeSlow(folder, share):
	"""A camera's frames at share of its rate, evenly, in each stretch between the trigger's pauses."""
	t = np.load(os.path.join(folder, "frametimes.npy"))[1]
	period = float(np.median(np.diff(t)))
	ends = np.flatnonzero(np.diff(t) > 0.5)
	new = np.concatenate([np.arange(t[a], t[b] + period / 2, period / share) for a, b in zip([0, *(ends + 1)], [*ends, len(t) -
		1])])
	host = os.path.join(folder, "hosttimes.npy")
	if os.path.exists(host):
		h = np.load(host)
		n = min(len(h), len(t))
		np.save(host, (np.interp(new, t[:n], h[:n] / 1e9 - t[:n]) * 1e9 + new * 1e9).astype(np.int64))
	np.save(os.path.join(folder, "frametimes.npy"), np.array([np.arange(1, len(new) + 1), new - new[0]]))


def Compare(recording, base, new, say=print):
	"""True when nothing is worse with new."""
	well = True
	with tempfile.TemporaryDirectory() as temp:
		copy = os.path.join(temp, "as-recorded")
		Copy(recording, copy)
		cams = Triggered(copy)
		say("{}: {} triggered cameras, {} frames at most".format(os.path.basename(os.path.normpath(recording)), len(cams),
			max((np.load(os.path.join(f, "frametimes.npy"), mmap_mode="r").shape[1] for _, f in cams), default=0)))
		was, before = Align(base, copy)
		now, after = Align(new, copy)
		if isinstance(was, str) or isinstance(now, str):
			say("  before: {}\n  now:    {}".format(*(x if isinstance(x, str) else "runs" for x in (was, now))))
			return isinstance(was, str)
		record = now.get("trigger_record") or {}
		say("  the trigger's record: {} by {} ({})".format(record.get("evidence"), record.get("by"), record.get("from_file")))
		for name, c in now["cameras"].items():
			check, folder = c.get("trigger_check"), next((os.path.basename(f) for n, f in cams if n == name), name)
			a, b = before.get(folder), after.get(folder)
			moved = "not aligned before" if a is None else "not aligned now" if b is None else "same triggers" if len(a) == len(b) \
				and np.abs(a - b).max(initial=0) < 0.01 else "{} frames on other triggers".format(int(np.sum(np.abs(a - b) >= 0.01))
				if len(a) == len(b) else "all")
			bad = was["cameras"].get(name, {}).get("aligned") and check != "passed"
			well = well and not bad
			say("  {}{}: {}, {}{}".format("LOOK: " if bad else "", name, check, moved, "" if not c.get("trigger_check_why") else
				" ({})".format(c["trigger_check_why"])))
		for words, share in SLOW.items():
			for who, some in (("one camera", cams[-1:]), ("every camera", cams)):
				slow = os.path.join(temp, "slow")
				shutil.rmtree(slow, ignore_errors=True)
				Copy(recording, slow)
				for _, folder in some:
					MakeSlow(os.path.join(slow, os.path.basename(folder)), share)
				said, _ = Align(new, slow)
				checks = said if isinstance(said, str) else {n: said["cameras"][n].get("trigger_check") for n, _ in some}
				missed = isinstance(checks, str) or "passed" in checks.values()
				well = well and not missed
				say("  {}{} made {}: {}".format("LOOK: " if missed else "", who, words, checks if isinstance(checks, str) else
					", ".join(sorted(set(checks.values())))))
	return well


def Main(argv=None):
	p = argparse.ArgumentParser(description="Two versions of campy-align on real recordings (see the top of this file).")
	p.add_argument("recordings", nargs="+", help="recordings' folders (only read)")
	p.add_argument("--base", required=True, help="the checkout of campy to compare with")
	p.add_argument("--new", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), help="the other one (this)")
	args = p.parse_args(argv)
	return 0 if all([Compare(r, os.path.abspath(args.base), os.path.abspath(args.new)) for r in args.recordings]) else 1


if __name__ == "__main__":
	sys.exit(Main())
