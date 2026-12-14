"""
Avisoft RECORDER USGH around a recording (campy/avisoft.py, the avisoft: section), with a stand-in RECORDER
(tests/fake_recorder/rec_usgh.py): started into <recording>/audio before the cameras, the cameras waiting for its .wav
file to grow, closed after them; what happens when it doesn't start, shows a dialog, dies or won't close; and
campy-session post's audio step (campy/post.py), which puts every frame on the audio's clock with campy-syncmatch.
"""

import csv, json, os, signal, stat, subprocess, sys, time, types, wave

import pytest

from campy import avisoft, devices, post, session
from test_session import emu_session, start, the_folder, write_config, home # noqa: F401 (home: a fixture)
from test_syncmatch import SYNC, wav_with_sync

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE = os.path.join(REPO, "tests", "fake_recorder", "rec_usgh.py")
WINDOWS = sys.platform == "win32"
POSIX = pytest.mark.skipif(WINDOWS, reason="the stand-in RECORDER runs as a program of its own on Linux and macOS")


def popen_fake(args, **kwargs):
	# The stand-in, given RECORDER's arguments; in a process group of its own on Windows, so Ctrl-Break reaches it alone
	if WINDOWS:
		kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
	return subprocess.Popen([sys.executable, FAKE] + list(args[1:]), **kwargs)


def close_fake(proc):
	# As WM_CLOSE to RECORDER's window: the stand-in finishes its file and exits
	proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
	return True


def recorder(tmp_path, name="lab416.ini", dialogs=None, **given):
	ini = tmp_path / name
	ini.write_text("[Configuration]\ntypech0=11\n")
	section = session.Section("avisoft", dict({"config": str(ini), "exe": FAKE, "start_timeout_s": 10}, **given),
		avisoft.KEYS)
	return avisoft.Avisoft(section, say=lambda text: None, popen=popen_fake, dialogs=dialogs or (lambda pid: []),
		close=close_fake, running=lambda exe: False, config_folder=str(tmp_path / "configurations"))


def frames_in(path):
	with wave.open(str(path)) as w:
		return w.getnframes()


# ------------------------------------------------------------------ RECORDER itself

def test_recorder_records_into_the_recordings_audio_folder_and_is_closed(tmp_path):
	a = recorder(tmp_path)
	rec = tmp_path / "2026-12-10_14-37-34"
	said = a.Start(str(rec))
	audio = rec / "audio"
	assert said.startswith("recording into {} (campylab416.ini)".format(audio)) and a.Running()
	# Its configuration copied into RECORDER's folder (so /CFG= finds it) and beside the audio; what ran, written down
	assert (tmp_path / "configurations" / "campylab416.ini").exists() and (audio / "campylab416.ini").exists()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["args"] == ["/CFG=campylab416.ini", "/DIR={}".format(audio), "/AUT"]
	assert record["started"] and record["stopped"] is None and record["sync_channel"] == 1
	time.sleep(0.5)
	said = a.Stop()
	assert said.startswith("closed ") and not a.Running()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["stopped"] >= record["started"] and list(record["files"]) == [os.path.join("ch1", "campylab416_00001.wav")]
	if not WINDOWS: # Ctrl-Break may end it before it finishes the header there
		assert frames_in(audio / "ch1" / "campylab416_00001.wav") >= 2500 * 5 # at least the 0.5 s, plus its start
	assert a.Stop() == "not running"


def test_recorder_that_writes_nothing_is_closed_and_the_reason_said(tmp_path):
	a = recorder(tmp_path, name="silent.ini", start_timeout_s=1.5)
	with pytest.raises(avisoft.AvisoftError, match=r"wrote no growing \.wav file .* within 1\.5 s .*UltraSoundGate plugged in"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None # closed, not left holding the UltraSoundGate
	assert "it wrote no audio" in json.loads((tmp_path / "rec" / "audio" / "avisoft.json").read_text())["end"]


def test_recorder_that_closes_at_once_says_its_exit_code(tmp_path):
	# Seen soon, not at once: the fake RECORDER is a Python process, looked at every 0.25 s, and on a busy Windows
	# runner it took over half a second to start and end ("closed 1 s after it started", 14 December 2026)
	with pytest.raises(avisoft.AvisoftError, match=r"closed [0-2] s after it started \(exit code 3\), writing no audio"):
		recorder(tmp_path, name="quits.ini").Start(str(tmp_path / "rec"))


def test_recorder_showing_a_dialog_is_closed_and_the_dialog_read_out(tmp_path):
	a = recorder(tmp_path, dialogs=lambda pid: ["Avisoft-RECORDER USGH No UltraSoundGate device found!"])
	with pytest.raises(avisoft.AvisoftError, match=r"showed a dialog instead of recording: .*No UltraSoundGate device"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None


def test_recorder_that_died_during_the_recording_is_said(tmp_path):
	a = recorder(tmp_path, name="dies.ini")
	a.Start(str(tmp_path / "rec"))
	time.sleep(2)
	assert not a.Running()
	assert a.Stop() == "it had closed by itself during the recording (exit code 4)"


def test_recorder_that_wont_close_is_killed_and_said(tmp_path):
	a = recorder(tmp_path, name="stubborn.ini", stop_timeout_s=1)
	a.Start(str(tmp_path / "rec"))
	assert a.Stop().startswith("killed: it didn't close within 1 s (avisoft.stop_timeout_s)")
	assert not a.Running()


def test_the_section_is_checked(tmp_path):
	with pytest.raises(avisoft.AvisoftError, match=r"avisoft\.config: give RECORDER's configuration"):
		avisoft.Avisoft(session.Section("avisoft", {}, avisoft.KEYS))
	a = avisoft.Avisoft(session.Section("avisoft", {"config": "lab.ini", "exe": FAKE}, avisoft.KEYS),
		config_folder=str(tmp_path), running=lambda exe: False)
	with pytest.raises(avisoft.AvisoftError, match=r"no lab\.ini in RECORDER's configurations folder"):
		a.Check()
	(tmp_path / "lab.ini").write_text("")
	a.Check() # a name in RECORDER's folder is used as it is
	assert a.ConfigName() == ("lab.ini", str(tmp_path / "lab.ini"))
	# RECORDER USGH fails to record with a configuration whose name has an underscore (the camera PC, 10 December):
	# such a name is refused, and a path's copy is named in letters and digits only
	(tmp_path / "lab_416.ini").write_text("")
	a.section = dict(a.section, config="lab_416.ini")
	with pytest.raises(avisoft.AvisoftError, match=r"lab_416\.ini has an underscore in its name"):
		a.Check()
	a.section = dict(a.section, config=str(tmp_path / "lab_416 v2.ini"))
	(tmp_path / "lab_416 v2.ini").write_text("")
	assert a.ConfigName()[0] == "campylab416v2.ini"
	a.section = dict(a.section, config="lab.ini")
	a.running = lambda exe: True
	with pytest.raises(avisoft.AvisoftError, match=r"open already: close it"):
		a.Check()
	a.section = dict(a.section, exe=str(tmp_path / "rec_usgh.exe"))
	with pytest.raises(avisoft.AvisoftError, match=r"isn't at .*rec_usgh\.exe \(avisoft\.exe\)"):
		a.Check()


# ------------------------------------------------------------------ with the other devices (campy/devices.py)

def the_devices(tmp_path, name="lab416.ini", **given):
	ini = tmp_path / name
	ini.write_text("")
	config = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "videoFolder": str(tmp_path)},
		avisoft=dict({"config": str(ini), "exe": FAKE, "start_timeout_s": 1.5}, **given))), [])
	d = devices.Devices(config, say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid: []
	problems = []
	s = types.SimpleNamespace(folder=str(tmp_path / "rec"), Problem=problems.append)
	return d, s, problems


def test_devices_start_recorder_before_the_cameras_and_close_it_after(tmp_path, home):
	d, s, problems = the_devices(tmp_path)
	assert d.Enabled()
	assert any(level == "ok" and text.startswith("RECORDER USGH is there and not open") for level, text, _ in d.Checks())
	d.Before(s)
	assert d.audio == "recording" and d.avisoft.Running()
	d.After(s, 0)
	steps = {step["name"]: step for step in d.steps}
	assert steps["Audio"]["state"] == "done" and steps["Audio"]["text"].startswith("RECORDER USGH closed")
	# No Pico here: the cameras wait for the trigger's pulses (it said the Pico's, on a rig with none)
	assert steps["Cameras"]["text"] == "campy is starting them: each one waits for the trigger's pulses once it's ready"
	assert not d.avisoft.Running() and problems == []


def test_no_recording_without_audio_unless_it_isnt_required(tmp_path, home):
	d, s, problems = the_devices(tmp_path, name="silent.ini")
	with pytest.raises(session.SessionError, match=r"RECORDER USGH didn't start: .*wrote no growing"):
		d.Before(s)
	d, s, problems = the_devices(tmp_path, name="silent.ini", required=False)
	d.Before(s) # the cameras record without audio
	assert d.audio == "none" and problems and problems[0].startswith("No audio: RECORDER USGH wrote no growing")
	assert {step["name"]: step["state"] for step in d.steps}["Audio"] == "failed"
	d.After(s, 0)


def test_the_panels_checks_block_or_warn(tmp_path, home):
	d, _, _ = the_devices(tmp_path, exe=str(tmp_path / "nowhere.exe"))
	assert [level for level, text, _ in d.Checks() if "RECORDER" in text] == ["block"]
	d, _, _ = the_devices(tmp_path, exe=str(tmp_path / "nowhere.exe"), required=False)
	assert [level for level, text, _ in d.Checks() if "RECORDER" in text] == ["warn"]


def test_a_required_part_that_fails_ends_what_the_devices_started(tmp_path, home, monkeypatch):
	# campy-live required and not starting stopped the session without ending what Devices.Before started (SpikeGLX's
	# run, and now RECORDER): Devices.After is called, as for a Ctrl-C before the recording
	config, clips = emu_session(tmp_path, home, 2, live={"model": "none", "required": True})
	calls = []
	fake = types.SimpleNamespace(Before=lambda s: calls.append("before"), After=lambda s, code: calls.append(("after", code)),
		Status=lambda: None)
	monkeypatch.setattr(session, "CheckLiveEnv", lambda python, env=None: {})
	monkeypatch.setattr(session, "LiveEnvProblem", lambda python, found, model: None)
	monkeypatch.setattr(session.Session, "StartLive", lambda self, part, wait=False: False)
	s = session.Session(session.Config(str(config), []), lock=False, devices=fake)
	assert s.Steps() == 1
	assert calls == ["before", ("after", 1)]
	assert "No recording: campy-live did not start" in " ".join(text for _, text in s.problems)


# ------------------------------------------------------------------ whole recordings (campy-session run)

def a_program(tmp_path):
	# The stand-in as a program of its own, as RECORDER's rec_usgh.exe is
	exe = tmp_path / "rec_usgh"
	exe.write_text("#!{}\nimport runpy, sys\nsys.argv[0] = {!r}\nrunpy.run_path({!r}, run_name='__main__')\n".format(
		sys.executable, FAKE, FAKE))
	exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
	return str(exe)


@POSIX
def test_a_recording_with_audio(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 3)
	(tmp_path / "lab416.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}}}\n".format(json.dumps(str(tmp_path / "lab416.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	assert (folder / "Camera0" / "emuclip.mp4").exists()
	wav = folder / "audio" / "ch1" / "campylab416_00001.wav"
	assert frames_in(wav) >= 3 * 25000 # from before the cameras' first frame to after their last
	record = json.loads((folder / "audio" / "avisoft.json").read_text())
	assert record["started"] < record["stopped"] and record["end"].startswith("closed ")
	assert "Audio: recording into {}".format(folder / "audio") in out and "Audio: RECORDER USGH closed" in out
	# No trigger with a sync line here (emulated cameras): the audio step says so
	steps = json.loads((folder / "logs" / "post.json").read_text())["steps"]
	assert steps["audio"]["state"] == "skipped" and "no sync.json" in steps["audio"]["message"]


@POSIX
def test_no_recording_when_recorder_doesnt_start(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 2)
	(tmp_path / "silent.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}, start_timeout_s: 1.5}}\n".format(json.dumps(str(tmp_path / "silent.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 1, out
	assert "RECORDER USGH didn't start: RECORDER USGH wrote no growing .wav file" in out
	assert not (the_folder(clips) / "Camera0").exists()


# ------------------------------------------------------------------ campy-session post's audio step

class Log:
	def __init__(self):
		self.lines = []

	def Say(self, text):
		self.lines.append(text)


def a_recording(tmp_path, channels=("sync",), sync_channel=1, own_folder=True):
	folder = tmp_path / "2026-12-10_14-37-34"
	audio = folder / "audio"
	(audio / "ch{}".format(sync_channel) if own_folder else audio).mkdir(parents=True)
	wav = (audio / "ch{}".format(sync_channel) if own_folder else audio) / "audio_00001.wav"
	n = wav_with_sync(wav, SYNC, list(channels))
	(audio / "avisoft.json").write_text(json.dumps({"sync_channel": sync_channel}))
	(folder / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	(folder / "alignment.json").write_text(json.dumps({"cameras": {"Camera0": {"last_trigger": 100.0},
		"Camera1": {"last_trigger": 99.0}}}))
	return folder, wav, n


def test_the_audio_step_puts_every_frame_on_the_audios_clock(tmp_path):
	folder, wav, n = a_recording(tmp_path)
	log = Log()
	state, text = post.StepAudio(str(folder), {}, log)
	assert state == "done", text
	matched = json.loads(open(str(wav)[:-4] + "_syncmatch.json").read())
	assert abs(matched["drift_ppm"] - 100) < 1 # the made-up recorder's clock runs 100 ppm fast
	assert text == ("{}: {} of {} pulses matched, {:+.1f} ppm, residuals {:.1f} us at most (100 frames on the audio's "
		"clock in each _frames.csv)".format(os.path.join("audio", "ch1", "audio_00001.wav"), n, n, matched["drift_ppm"],
		matched["residual_us_max"]))
	with open(str(wav)[:-4] + "_frames.csv") as f:
		rows = list(csv.DictReader(f))
	assert len(rows) == 100 # alignment.json's last trigger
	assert abs(float(rows[10]["recorder_s"]) - (2.0 + 1.0001 * 0.105)) < 1 / 25000 # frame 10: trigger 11, at 105 ms
	assert any("matched to the board's plan" in line for line in log.lines)


def test_the_audio_step_reads_a_file_with_every_channel(tmp_path):
	# One .wav file with two channels, the sync line on channel 2's digital input (avisoft.sync_channel: 2)
	folder, _, n = a_recording(tmp_path, channels=("high", "sync"), sync_channel=2, own_folder=False)
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done" and "{} of {} pulses matched".format(n, n) in text, text


def test_the_audio_step_skips_or_fails_with_its_reason(tmp_path):
	assert post.StepAudio(str(tmp_path), {}, Log()) == ("skipped", "no audio in this recording")
	folder, _, _ = a_recording(tmp_path / "a")
	assert post.StepAudio(str(folder), {"audio": False}, Log()) == ("skipped", "audio is off")
	os.remove(folder / "sync.json")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "skipped" and text.startswith("no sync.json: the trigger had no sync line (syncPin)")
	# The sync line not wired to the UltraSoundGate's digital input: bit 0 reads 1 throughout
	folder, _, _ = a_recording(tmp_path / "b", channels=("high",))
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "failed" and "has no whole pulse (it is 1 throughout)" in text and "unwired" in text
	assert "audio" in post.STEPS and post.STEPS.index("audio") > post.STEPS.index("align") # it reads alignment.json


def test_a_device_that_refuses_ends_the_session_cleanly_when_run_as_a_module(tmp_path, home):
	# python -m campy.session ran it as __main__ while campy/devices.py imported campy.session: two copies of the module,
	# so a device's SessionError (RECORDER's refusal on the camera PC, 10 December) wasn't caught by Steps and campy-session
	# crashed with a traceback instead of saying "no recording"
	ini = tmp_path / "lab416.ini"
	ini.write_text("")
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu", "videoFolder": str(tmp_path / "v")},
		avisoft={"config": str(ini), "exe": str(tmp_path / "no-recorder.exe")}, view=False)
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home))
	out = subprocess.run([sys.executable, "-m", "campy.session", "run", str(config)], capture_output=True, text=True,
		env=env, cwd=str(tmp_path), timeout=120)
	said = out.stdout + out.stderr
	assert out.returncode == 1, said
	assert "Traceback" not in said and "RECORDER USGH didn't start: RECORDER USGH isn't at" in said
