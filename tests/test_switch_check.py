"""
chronicrecord/switch_check.py: the four switch cases driven through a real panel, on the emulated rig of
tests/test_devices.py (emulated cameras, the stand-in Pico, the fake SpikeGLX). The fake SpikeGLX's OneBox files are
placeholders, so photometry_snapshots.py is stood in for by rows made from what each session ran (its own tests read
real-format files); everything else, the panel and the recordings' files, is the real thing.
"""

import json, os, socket, sys, types

import pytest
import yaml

from test_devices import FAKE_SDK, GateBoard, chronic_config, sglx_state, state # noqa: F401 (sglx_state: a fixture)
from test_session import home # noqa: F401 (a fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "chronicrecord"))
import switch_check as sc # noqa: E402

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="the emulated rig's panel, as tests/test_devices.py's")


class ProbeBoard(GateBoard):
	"""The stand-in Pico, whose SpikeGLX also writes a probe file at each gate while its devices have a probe."""

	def Gate(self):
		super().Gate()
		with open(self.sglx_path) as f:
			s = json.load(f)
		if s.get("running") and s.get("enabled") and "(20,1,1)" in str(s.get("devices")):
			with open(os.path.join(s["dir"], "{}_g0_t{}.imec0.ap.bin".format(s["run"], self.opened - 1)), "wb") as f:
				f.write(b"\0" * 16)


def snapshot_rows(args):
	# photometry_snapshots.Main's rows for the recording, as a real OneBox would give them for what the Pico ran
	folder = args[0]
	with open(os.path.join(folder, "launcher.json")) as f:
		launcher = json.load(f)
	settings = launcher["devices"]["settings"]["settings"]
	bouts = launcher["devices"]["plan"]["bouts"]
	video, leds = int(settings.get("CAMERA", 1)), int(settings.get("LEDS", 1))
	pulses = 20 if video else 0
	rows = [{"file": "blink", "camera_pulses": 0, "note": "no camera pulses and no LED flash (the gate check's blink?)"}]
	for n in range(bouts):
		r = {"bout": n + 1, "video": "on" if video else "off", "camera_pulses": pulses}
		if leds:
			r.update(green_V=0.5, red_V=0.4)
		else:
			r["note"] = "blue: 0 rises and 0 falls, not one flash"
		if video:
			r.update(Camera0_frames=pulses, Camera1_frames=pulses)
		rows.append(r)
	return rows


def free_port():
	# A port the system hands out: the four cases' panels, on different xdist workers, never ask for the same one
	with socket.socket() as s:
		s.bind(("127.0.0.1", 0))
		return s.getsockname()[1]


def run_cases(keys, tmp_path, home, sglx_state, monkeypatch): # noqa: F811 (fixtures)
	"""switch_check.Main with these cases, one after another in one panel, on the emulated rig: its exit code, the
	readout's calls, the sessions' folder, the config file and --out."""
	board = ProbeBoard(sglx_state)
	try:
		config, clips = chronic_config(tmp_path, home, board)
		data = yaml.safe_load(config.read_text())
		data["spikeglx"]["devices"] = "(20,1,1)(20,obx)"
		data["panel"] = {"led_power": ["Blue LED (465 nm)", "Yellow LED (560 nm)"]}
		config.write_text(yaml.safe_dump(data, sort_keys=False))
		for k, v in dict(PYTHONPATH=REPO, PYTHONUNBUFFERED="1", HOME=str(home), USERPROFILE=str(home),
				CAMPY_STATUS_DIR=str(home / "status"), FAKE_SGLX_STATE=str(sglx_state),
				CAMPY_EMU_FAULTS="*:stall@2+6").items():
			monkeypatch.setenv(k, v)
		for k in ("IMAGEIO_FFMPEG_EXE", "CAMPY_LIVE_PYTHON"):
			monkeypatch.delenv(k, raising=False)
		seen = []
		monkeypatch.setattr(sc, "Snapshots", lambda: types.SimpleNamespace(Main=lambda args: seen.append(args) or
			snapshot_rows(args)))
		out = tmp_path / "out"
		code = sc.Main([str(config), "--out", str(out), "--port", str(free_port()), "--cases", ",".join(keys)])
	finally:
		board.close()
	return code, seen, clips, config, out


# The cases each test records, one after another in its own panel, so a second session in the same panel is checked:
# its switches set anew, its own folder read, the Pico started again. Each switch is turned off after a session that had
# it on, and back on after a session that had it off: video off after all on ("video"); video back on with probe off
# after video off ("probe"); photometry back on with all on after photometry off ("all"); the probe back on with
# photometry off after probe off ("photometry"). The four run beside each other on pytest-xdist's workers
RUNS = {"all": ["photometry", "all"], "photometry": ["probe", "photometry"], "probe": ["video", "probe"],
	"video": ["all", "video"]}

# Each case's own checks, beyond every check passing
WANTED = {
	"all": [("all on", "SpikeGLX: probe files present"), ("all on", "bout 2: each camera's frames = the Pico's pulses"),
		("all on", "the Pico ran CAMERA=1 LEDS=1"), ("all on", "the Pico's log: each LED on and off once a bout"),
		("all on", "bout 1: both flashes read (green_V, red_V)")],
	"photometry": [("photometry off", "bout 1: no LED flash"), ("photometry off", "the Pico's log: no LED edge"),
		("photometry off", "SpikeGLX: probe files present")],
	"probe": [("probe off", "SpikeGLX: probe files none"), ("probe off", "camera folders present"),
		("probe off", "the Pico ran CAMERA=1 LEDS=1"), ("probe off", "bout 1: camera pulses present"),
		("probe off", "bout 2: each camera's frames = the Pico's pulses")],
	"video": [("video off", "camera folders none"), ("video off", "the Pico ran CAMERA=0 LEDS=1"),
		("video off", "the Pico's log: each LED on and off once a bout")],
}


@POSIX
@pytest.mark.parametrize("key", list(sc.CASES))
def test_each_case_on_the_emulated_rig(key, tmp_path, home, sglx_state, monkeypatch): # noqa: F811 (fixtures)
	keys = RUNS[key]
	code, seen, clips, config, out = run_cases(keys, tmp_path, home, sglx_state, monkeypatch)
	result = json.loads((out / "switch_check.json").read_text())
	failed = [r for r in result["results"] if not r["ok"]]
	assert code == 0 and not failed, failed
	assert {r["case"] for r in result["results"]} == {sc.CASES[k][0] for k in keys}
	checks = {(r["case"], r["check"]) for r in result["results"]}
	assert {p for k in keys for p in WANTED[k]} <= checks, sorted(checks)
	# The readout was asked with --campy where there was video, into --out (never the recording's folder)
	assert [("--campy" in a) for a in seen] == [k != "video" for k in keys]
	assert all(a[a.index("--csv") + 1].startswith(str(out)) for a in seen)
	# Each case's own session, its switches in its session.json, each read from its own folder; the panel closed; the
	# config unchanged
	folders = [d for d in clips.iterdir() if d.is_dir() and (d / "session.json").is_file()]
	assert len(folders) == len(keys)
	assert len({a[0] for a in seen}) == len(keys)
	# Each session's session.json has its own case's switches: off where the case turns one off, on again after
	for k, a in zip(keys, seen):
		with open(os.path.join(a[0], "session.json")) as f:
			switches = json.load(f)["experiment"]["fields"]["switches"]
		assert all(switches[name] == (k != name) for name in ("video", "photometry", "probe")), (k, switches)
	assert "switches" not in config.read_text()
	log = (out / "switch_check.log").read_text()
	assert "0 failed" in log and "panel open:" in log


def test_the_cases_cover_every_case():
	# The four tests above are switch_check's four cases, each after another case in the same panel: video off after
	# video on, and each switch on again after a session that had it off. Their checks name each case as it records it
	assert set(RUNS) == set(WANTED) == set(sc.CASES) == {"all", "photometry", "probe", "video"}
	assert all(k == keys[-1] for k, keys in RUNS.items()) and max(len(keys) for keys in RUNS.values()) == 2
	assert RUNS["video"] == ["all", "video"] and RUNS["probe"] == ["video", "probe"]
	assert RUNS["all"] == ["photometry", "all"] and RUNS["photometry"] == ["probe", "photometry"]
	# Every switch comes back on: some test's first case turns it off, and its second case has it on
	assert {keys[0] for keys in RUNS.values() if keys[1] != keys[0]} >= {"video", "photometry", "probe"}
	assert {sc.CASES[k][0] for k in WANTED} == {"all on", "photometry off", "probe off", "video off"}
	assert all(case == sc.CASES[k][0] for k, pairs in WANTED.items() for case, _ in pairs)
