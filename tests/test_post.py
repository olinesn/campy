"""
The steps after a recording (campy/post.py): remux, align, export, copy, run, after
a clean stop only, and again by hand (campy-session post).
"""

import csv
import functools
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np
import pytest

import yaml

from campy import avisoft, endsummary, keepawake, post, session
from test_emu import write_clip

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAMERAS = ["Camera0", "Camera1"]


def ffmpeg():
	import imageio_ffmpeg
	return imageio_ffmpeg.get_ffmpeg_exe()


def fragmented_clip(path, frames=12):
	# As campy writes them (writer.EncoderArgs): fragmented, an empty moov
	with open(str(path), "wb") as f:
		f.write(fragmented_bytes(frames, os.path.splitext(str(path))[1]))


@functools.lru_cache(maxsize=None)
def fragmented_bytes(frames, ext): # made once for each length, as test_emu.clip_bytes
	with tempfile.TemporaryDirectory() as folder:
		plain, path = os.path.join(folder, "plain.mp4"), os.path.join(folder, "clip" + ext)
		write_clip(plain, frames=frames)
		subprocess.run([ffmpeg(), "-v", "error", "-y", "-i", plain, "-c", "copy", "-movflags",
			"+frag_keyframe+empty_moov+delay_moov+default_base_moof", "-frag_duration", "200000", path], check=True)
		with open(path, "rb") as f:
			return f.read()


def write_metadata(path, **values):
	with open(str(path), "w", newline="") as f:
		w = csv.writer(f, quoting=csv.QUOTE_ALL)
		for row in dict({"cameraName": path.parent.name, "frameRate": 20}, **values).items():
			w.writerow(row)


def recording(tmp_path, clean=True, launcher_code=0):
	folder = tmp_path / "2026-10-23_10-00-00"
	for name in CAMERAS:
		(folder / name).mkdir(parents=True)
		fragmented_clip(folder / name / "0.mp4")
		write_metadata(folder / name / "metadata.csv", **({"framesWritten": 12} if clean else {}))
	if launcher_code is not None:
		(folder / "launcher.json").write_text(json.dumps({"parts": {"acquire": {"state": "ended",
			"exit_code": launcher_code}}}))
	return folder


def lines(out):
	return out.getvalue() if hasattr(out, "getvalue") else ""


# ------------------------------------------------------------------ remux

def test_a_fragmented_video_is_told_from_a_plain_one(tmp_path):
	fragmented_clip(tmp_path / "f.mp4")
	write_clip(str(tmp_path / "p.mp4"))
	assert post.Fragmented(str(tmp_path / "f.mp4"))
	assert not post.Fragmented(str(tmp_path / "p.mp4"))
	assert not post.Fragmented(str(tmp_path / "missing.mp4"))


def test_remux_gives_the_same_packets_in_a_plain_mp4(tmp_path):
	path = tmp_path / "0.mp4"
	fragmented_clip(path)
	before = post.Packets(ffmpeg(), str(path))
	said = post.Remux(str(path), ffmpeg())
	assert "12 packets, the same bit for bit" in said
	assert not post.Fragmented(str(path))
	assert post.Packets(ffmpeg(), str(path)) == before
	assert os.listdir(str(tmp_path)) == ["0.mp4"]


def test_remux_keep_leaves_the_fragmented_one_beside_it(tmp_path):
	path = tmp_path / "0.mp4"
	fragmented_clip(path)
	post.Remux(str(path), ffmpeg(), keep=True)
	assert sorted(os.listdir(str(tmp_path))) == ["0.fragmented.mp4", "0.mp4"]
	assert post.Fragmented(str(tmp_path / "0.fragmented.mp4")) and not post.Fragmented(str(path))


def test_a_copy_that_differs_is_never_put_in_place(tmp_path, monkeypatch):
	path = tmp_path / "0.mp4"
	fragmented_clip(path)
	original = path.read_bytes()
	real = post.Packets
	monkeypatch.setattr(post, "Packets", lambda ff, p: real(ff, p) + (["0, 99, 99, 1, 1, deadbeef"] if "remux-tmp" in p else []))
	with pytest.raises(post.PostError, match="is not the same video .* the fragmented video is kept as it was"):
		post.Remux(str(path), ffmpeg())
	assert path.read_bytes() == original and os.listdir(str(tmp_path)) == ["0.mp4"]


def test_no_room_for_the_copy_skips_the_video(tmp_path, monkeypatch):
	path = tmp_path / "0.mp4"
	fragmented_clip(path)
	original = path.read_bytes()
	monkeypatch.setattr(post.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100, 100, 1000))
	with pytest.raises(post.PostError, match="not enough free space"):
		post.Remux(str(path), ffmpeg())
	assert path.read_bytes() == original


def test_a_failed_ffmpeg_leaves_no_copy(tmp_path):
	path = tmp_path / "0.mp4"
	path.write_bytes(b"not a video")
	with pytest.raises(post.PostError, match="could not remux"):
		post.Remux(str(path), ffmpeg())
	assert os.listdir(str(tmp_path)) == ["0.mp4"]


def refused(monkeypatch, refuse, times=None):
	# os.replace as Windows does when another program (an antivirus scanner, an indexer, a viewer) holds a file:
	# PermissionError for the renames refuse(src, dst) picks, every time or the first `times` tries
	real, tries = os.replace, {"n": 0}
	def replace(src, dst):
		if refuse(str(src), str(dst)) and (times is None or tries["n"] < times):
			tries["n"] += 1
			raise PermissionError(32, "The process cannot access the file because it is being used by another process",
				str(src))
		return real(src, dst)
	monkeypatch.setattr(post.os, "replace", replace)
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	return tries


def test_a_rename_refused_for_a_moment_is_tried_again(tmp_path, monkeypatch):
	path = tmp_path / "0.mp4"
	fragmented_clip(path)
	tries = refused(monkeypatch, lambda src, dst: ".remux-tmp" in src, times=3)
	post.Remux(str(path), ffmpeg(), keep=True)
	assert tries["n"] == 3
	assert sorted(os.listdir(str(tmp_path))) == ["0.fragmented.mp4", "0.mp4"] and not post.Fragmented(str(path))


@pytest.mark.parametrize("keep", [True, False])
def test_a_rename_always_refused_leaves_the_original_under_its_name(tmp_path, monkeypatch, keep):
	# remux: keep moved the original aside first: it is moved back, so the camera never ends up with no 0.mp4
	path = tmp_path / "0.mp4"
	fragmented_clip(path)
	original = path.read_bytes()
	refused(monkeypatch, lambda src, dst: ".remux-tmp" in src)
	with pytest.raises(post.PostError, match="could not put the remuxed copy .* the original is kept as it was"):
		post.Remux(str(path), ffmpeg(), keep=keep)
	assert os.listdir(str(tmp_path)) == ["0.mp4"] and path.read_bytes() == original


def test_one_camera_refused_does_not_stop_the_others(tmp_path, monkeypatch):
	folder = recording(tmp_path)
	refused(monkeypatch, lambda src, dst: "Camera0" in dst)
	said = []
	class Log:
		def Say(self, text):
			said.append(text)
	state, why = post.StepRemux(str(folder), {"remux": True}, Log(), ffmpeg=ffmpeg())
	assert state == "failed" and "1 of 2 videos not remuxed (Camera0)" in why
	assert post.Fragmented(str(folder / "Camera0" / "0.mp4")) and not post.Fragmented(str(folder / "Camera1" / "0.mp4"))
	assert any("Camera0" in line and "could not put the remuxed copy" in line for line in said)


def test_every_camera_video_is_found_calibration_ones_too(tmp_path):
	folder = recording(tmp_path)
	(folder / "Camera0" / "calibration_images").mkdir()
	fragmented_clip(folder / "Camera0" / "calibration_images" / "0-calibration.mp4")
	(folder / "Camera1" / "0.fragmented.mp4").write_bytes(b"kept from before")
	videos = [os.path.relpath(v, str(folder)) for v in post.Videos(str(folder))]
	assert videos == [os.path.join("Camera0", "0.mp4"), os.path.join("Camera0", "calibration_images", "0-calibration.mp4"),
		os.path.join("Camera1", "0.mp4")]


# ------------------------------------------------------------------ a clean stop

def test_a_recording_with_a_camera_that_got_no_frame_is_processed_and_says_so(tmp_path):
	# campy-acquire with two emulated cameras, the second without a single trigger pulse (CAMPY_EMU_FAULTS), stopped as the
	# panel stops it. Both closed, and campy found nothing wrong (exit code 0), but campy-session post skipped every step: the
	# second "stopped without closing", it said
	for name in ("Camera0", "Camera1"):
		(tmp_path / name).mkdir()
		write_clip(str(tmp_path / name / "clip.mp4"))
	config, stop = tmp_path / "config.yaml", tmp_path / "stop"
	config.write_text("\n".join(["numCams: 2", 'cameraMake: "emu"', "cameraNames: [Camera0, Camera1]",
		'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"', "frameRate: 20", "recTimeInSec: 600",
		"displayFrameRate: 0", 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', "alerts: False", 'stopFile: "{}"'.format(stop.as_posix()), ""]))
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", CAMPY_EMU_FAULTS="1:stop@0")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	with open(tmp_path / "said.txt", "w+") as said:
		acquire = subprocess.Popen([sys.executable, "-c", "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy "
			"import Main; Main()", str(config)], cwd=str(tmp_path), env=env, stdout=said, stderr=subprocess.STDOUT)
		try:
			deadline = time.monotonic() + 60
			while not any(p.stat().st_size for p in tmp_path.glob("2*/Camera0/hosttimes.npy")):
				assert acquire.poll() is None and time.monotonic() < deadline, open(said.name).read()
				time.sleep(0.05)
			stop.touch()
			code = acquire.wait(60)
		finally:
			acquire.kill()
			acquire.wait()
		out = open(said.name).read()
	assert code == 0 and "Camera1 saved no frames." in out, out
	folder, = tmp_path.glob("2*")
	assert [c["framesWritten"] for c in json.loads((folder / "session.json").read_text())["end"]["cameras"]][1] == 0
	post_log = io.StringIO()
	results = post.Run(str(folder), {"remux": True, "export": False}, out=post_log)
	text = post_log.getvalue()
	assert results["remux"][0] == "done" and "stopped without closing" not in text, text
	assert "WARNING: Camera1 saved no frames in the whole recording" in text and "Camera0 saved" not in text
	assert ("bad", "Camera1 saved no frames") in endsummary.CameraLines(endsummary.Cameras(str(folder)))


def test_what_a_clean_stop_is(tmp_path):
	assert post.CleanStop(str(recording(tmp_path / "a"))) == (True, "")
	assert post.CleanStop(str(recording(tmp_path / "b", launcher_code=None))) == (True, "") # campy-acquire alone
	ok, why = post.CleanStop(str(recording(tmp_path / "c", launcher_code=1)))
	assert not ok and why == "campy-acquire ended with exit code 1"
	ok, why = post.CleanStop(str(recording(tmp_path / "d", clean=False, launcher_code=None)))
	assert not ok and "Camera0 stopped without closing" in why
	folder = recording(tmp_path / "e", launcher_code=None)
	write_metadata(folder / "Camera1" / "metadata.csv", framesWritten=5, videoError="ffmpeg stopped after taking 5 frames")
	ok, why = post.CleanStop(str(folder))
	assert not ok and why == "Camera1: ffmpeg stopped after taking 5 frames"
	folder = recording(tmp_path / "g", launcher_code=None)
	write_metadata(folder / "Camera0" / "metadata.csv", framesWritten=12, frameTimesError="could not write all its "
		"frame times: frametimes.npy and hosttimes.npy have 8 of the video's 12 frames")
	ok, why = post.CleanStop(str(folder))
	assert not ok and why.startswith("Camera0: could not write all its frame times")
	(tmp_path / "f").mkdir()
	assert post.CleanStop(str(tmp_path / "f"))[0] is False


def failed_start(folder, problem="RECORDER USGH didn't start: RECORDER USGH closed 5 s after it started (exit code "
		"3221225477), writing no audio."):
	# What a start that failed before campy-acquire ran leaves, as on the Dell Pro Tower Plus on 2026-12-17 (its
	# launcher.json's keys as campy-session wrote them, the folder's files by name): logs and RECORDER's settings only
	for name in ("logs/session-config.yaml", "logs/campy-acquire.yaml", "logs/session-config.original.yaml",
			"audio/avisoft.json", "audio/campytwomics.ini", "audio/ch1/ch1.log", "audio/ch1/filenumber.txt"):
		(folder / name).parent.mkdir(parents=True, exist_ok=True)
		(folder / name).write_text("x")
	(folder / "launcher.json").write_text(json.dumps({"schema": 1, "state": "failed", "folder": str(folder), "parts": {},
		"problems": [{"time": "2026-12-17T16:16:24.963-05:00", "text": problem}], "video": True,
		"recording": {"started": None, "elapsed_s": None, "planned_s": 30000.0, "stop_asked": 0}}))
	return folder


def test_a_start_that_never_ran_campy_acquire_says_nothing_was_recorded(tmp_path):
	# Not "campy-acquire had not ended ... (campy-session stopped while it recorded?)": it never started, and the folder
	# holds no recording. The panel keeps such a folder off the share (two were taken for lost videos, 2026-12-17)
	folder = failed_start(tmp_path / "2026-12-17_16-16-19")
	why = "nothing was recorded: campy-acquire never started (RECORDER USGH didn't start: RECORDER USGH closed 5 s " \
		"after it started (exit code 3221225477), writing no audio.)"
	assert post.NothingRecorded(str(folder)) == why
	assert post.CleanStop(str(folder)) == (False, why)


@pytest.mark.parametrize("recorded", ["audio/ch1/campytwomics_00001.wav", "Camera0/0.mp4", "spikeglx/run_g0_t0.imec0.ap.bin",
	"campy-live.npy"])
def test_a_folder_with_anything_recorded_in_it_is_never_said_empty(tmp_path, recorded):
	# RECORDER wrote audio before the cameras failed, a camera's file, SpikeGLX's, campy-live's: something was recorded
	folder = failed_start(tmp_path / "2026-12-17_16-16-19")
	(folder / recorded).parent.mkdir(parents=True, exist_ok=True)
	(folder / recorded).write_bytes(b"\0" * 10)
	assert post.NothingRecorded(str(folder)) == ""


def test_ready_and_stop_files_and_campy_boxs_logs_are_no_recording(tmp_path):
	# campy-live's and campy-box's ready files, the stop files campy-session writes them, and campy-box's logs (its task
	# starts at the first camera frame, so with no campy-acquire it never ran) are nothing recorded. Before, a start stopped
	# as campy-box set its board up left campy-box.stop (campy-box doesn't remove it) and campy-box's logs, and its folder
	# was taken for a recording, copied to the share (December 2026)
	folder = failed_start(tmp_path / "2026-12-20_23-10-00", problem="Stopped (the page's Stop) before the recording "
		"started: nothing was recorded.")
	for name in ("logs/campy-live.ready", "logs/campy-live.stop", "logs/campy-box.ready", "logs/campy-box.stop",
			"logs/campy-watch.stop", "box/campy-box.events.jsonl", "box/campy-box.board.txt", "box/campy-box.task.yaml"):
		(folder / name).parent.mkdir(parents=True, exist_ok=True)
		(folder / name).write_text("x")
	assert post.NothingRecorded(str(folder)) == "nothing was recorded: campy-acquire never started (Stopped (the " \
		"page's Stop) before the recording started: nothing was recorded.)"
	(folder / "boxes").mkdir() # only campy-box's own folder
	(folder / "boxes" / "events.jsonl").write_text("x")
	assert post.NothingRecorded(str(folder)) == ""


def test_only_a_start_with_no_campy_acquire_is_said_empty(tmp_path):
	# campy-acquire started (cut short or ended), the Video switch off (the Pico and SpikeGLX record), no or an unreadable
	# launcher.json: never "nothing was recorded"
	cases = {"started": {"parts": {"acquire": {"state": "running", "pid": 4}}}, "video off": {"parts": {}, "video": False}}
	for name, status in cases.items():
		folder = failed_start(tmp_path / name)
		(folder / "launcher.json").write_text(json.dumps(status))
		assert post.NothingRecorded(str(folder)) == "", name
	folder = failed_start(tmp_path / "unreadable")
	(folder / "launcher.json").write_text("{")
	assert post.NothingRecorded(str(folder)) == ""
	(folder / "launcher.json").unlink()
	assert post.NothingRecorded(str(folder)) == ""
	assert post.NothingRecorded(str(tmp_path / "not there")) == ""
	# No problem written: said without a reason
	folder = failed_start(tmp_path / "no reason")
	status = json.loads((folder / "launcher.json").read_text())
	(folder / "launcher.json").write_text(json.dumps(dict(status, problems=[])))
	assert post.NothingRecorded(str(folder)) == "nothing was recorded: campy-acquire never started"


def test_square_brackets_in_the_recordings_path_are_part_of_its_name(tmp_path):
	# A lab folder such as "M12 [ChR2]": its cameras are found, so a clean stop is one and its steps run
	folder = recording(tmp_path / "data" / "M12 [ChR2]")
	assert sorted(post.Cameras(str(folder))) == CAMERAS
	assert post.CleanStop(str(folder)) == (True, "")
	dest = tmp_path / "nas"
	results = post.Run(str(folder), {"copy": {"to": str(dest)}}, only=["copy"], out=open(os.devnull, "w"))
	assert results["copy"][0] == "done", results
	assert (dest / folder.name / "Camera0" / "0.mp4").read_bytes() == (folder / "Camera0" / "0.mp4").read_bytes()


def test_square_brackets_in_the_recordings_path_find_its_videos_and_live_logs(tmp_path):
	# The steps after the clean-stop check look in the folder too: remux for the videos, join and export for
	# campy-live's logs. "[ChR2]" is part of the name, not a pattern that matches none of them
	plain = recording(tmp_path / "data" / "M12")
	folder = recording(tmp_path / "data" / "M12 [ChR2]")
	names = lambda f: [os.path.relpath(v, str(f)) for v in post.Videos(str(f))]
	assert names(folder) == names(plain) and names(folder)
	for name in ("campy-live.npy", "campy-live.part2.npy", "campy-live.part3.npy"):
		(folder / name).write_bytes(b"")
	assert [os.path.basename(p) for p in post.LivePartLogs(str(folder))] == [
		"campy-live.npy", "campy-live.part2.npy", "campy-live.part3.npy"]


def test_after_a_crash_nothing_runs_and_the_command_is_said(tmp_path, capsys):
	folder = recording(tmp_path, launcher_code=1)
	results = post.Run(str(folder), {"remux": True, "export": True})
	assert {s: r[0] for s, r in results.items()} == {s: "skipped" for s in post.STEPS}
	out = capsys.readouterr().out
	assert "Post-steps skipped: the recording did not stop cleanly: campy-acquire ended with exit code 1." in out
	assert "campy-session post {} --force".format(folder) in out
	assert all(post.Fragmented(v) for v in post.Videos(str(folder))) # readable as they are, up to their last second
	results = post.Run(str(folder), {"remux": True, "export": False}, force=True, only=["remux"])
	assert results["remux"][0] == "done" and not any(post.Fragmented(v) for v in post.Videos(str(folder)))


def test_running_again_does_only_what_is_not_done(tmp_path, capsys):
	folder = recording(tmp_path)
	first = post.Run(str(folder), {"remux": True, "export": True, "run": ["exit 3"]})
	assert first["remux"][0] == "done" and first["export"] == ("skipped", "campy-live did not run (no campy-live.npy)")
	assert first["run"] == ("failed", "1 of 1 commands failed")
	again = post.Run(str(folder), {"remux": True, "export": True, "run": ["exit 0"]})
	assert again["remux"][0] == "done" and again["remux"][1].startswith("done already")
	assert again["run"] == ("done", "1 commands")
	state = json.loads((folder / "logs" / "post.json").read_text())
	assert state["steps"]["run"]["state"] == "done"
	log = (folder / "logs" / "post.log").read_text()
	assert "remux: done already" in log and "ended with exit code 3" in log


# ------------------------------------------------------------------ align

def test_running_again_mends_a_wav_file_recorder_still_held(tmp_path, monkeypatch):
	# RECORDER, stuck after its kill, still has its .wav file open as the steps run: the audio step fails, saying so.
	# campy-session post again, once RECORDER has gone, puts the file's header back and matches it
	from test_avisoft import hold, killed_recording # here: it imports test_session, which imports this file
	folder, wav, n = killed_recording(tmp_path)
	(folder / "launcher.json").write_text(json.dumps({"parts": {"acquire": {"state": "ended", "exit_code": 0}}}))
	(folder / "Camera0").mkdir()
	write_metadata(folder / "Camera0" / "metadata.csv", framesWritten=100)
	was = wav.read_bytes()
	with hold(wav):
		monkeypatch.setattr(avisoft.time, "sleep", lambda s: None)
		state, text = post.Run(str(folder), {}, only=["audio"], out=io.StringIO())["audio"]
	assert state == "failed" and "Another program may have it open: once none has, campy-session post" in text, text
	assert wav.read_bytes() == was
	state, text = post.Run(str(folder), {}, only=["audio"], out=io.StringIO())["audio"]
	assert state == "done" and "{0} of {0} pulses matched".format(n) in text and "campy put back the header" in text, text
	with wave.open(str(wav)) as w:
		assert (w.getframerate(), 2 * w.getnframes()) == (25000, len(was) - 44)
	record = avisoft.Recorded(str(folder)) # channel 2's was mended the first time
	assert sorted(m["file"] for m in record["mended"]) == [os.path.join(ch, "audio_00001.wav") for ch in ("ch1", "ch2")]
	assert "not_mended" not in record


def frame_times(folder, missed=(), frames=12, rate=20):
	# frametimes.npy for frames triggers apart from the missed ones, and arrival times, as campy writes them
	k = np.array([k for k in range(1, frames + 1 + len(missed)) if k not in missed])
	np.save(str(folder / "frametimes.npy"), np.array([np.arange(1, len(k) + 1), (k - 1) / rate]))
	np.save(str(folder / "hosttimes.npy"), (10 ** 12 + (k - 1) * 10 ** 9 / rate + 5 * 10 ** 6).astype(np.int64))


def test_align_says_where_the_trigger_paused(tmp_path):
	folder = recording(tmp_path)
	for name in CAMERAS:
		write_metadata(folder / name / "metadata.csv", framesWritten=40, cameraTrigger="Line3", cameraMake="flir")
		frame_times(folder / name, missed=range(20, 25), frames=40)
	(folder / "trigger.json").write_text(json.dumps({"triggerStarted": True, "readyBeforeTrigger": CAMERAS}))
	results = post.Run(str(folder), {"remux": False}, only=["align"])
	assert results["align"] == ("done", "2 of 2 cameras on the trigger's timeline (alignment.json, aligned.csv); the "
		"trigger paused 1 time, 5 pulses (0.25 s) with no frame in any camera")
	summary = json.loads((folder / "alignment.json").read_text())
	assert summary["trigger_pauses"] == [{"first_trigger": 20, "triggers": 5, "seconds": 0.25, "at_s": 0.95}]
	assert (folder / "Camera0" / "aligned.csv").is_file()
	assert "The trigger paused 1 time" in (folder / "logs" / "post.log").read_text()


def test_align_names_the_cameras_that_did_not_keep_to_the_trigger(tmp_path):
	# A 20 Hz trigger that campy set, a camera at 13.5 frames a second and one 1 % slow; then only the first
	folder = recording(tmp_path)
	(folder / "Camera2").mkdir(exist_ok=True)
	for name, rate in (("Camera0", 20), ("Camera1", 13.5), ("Camera2", 19.8)):
		write_metadata(folder / name / "metadata.csv", framesWritten=400, cameraTrigger="Line3", cameraMake="flir",
			cameraName=name)
		frame_times(folder / name, frames=int(20 * rate), rate=rate)
	(folder / "trigger.json").write_text(json.dumps({"triggerStarted": True, "readyBeforeTrigger": CAMERAS}))
	state, text = post.Run(str(folder), {}, only=["align"])["align"]
	assert state == "done" and "2 of 3 cameras on the trigger's timeline" in text
	assert "did not keep to the trigger, so not aligned: Camera1 (13.50 frames/s)" in text
	assert "may not have kept to the trigger (alignment.json says why): " in text and "Camera2" in text.split("says why): ")[1]
	for name in ("Camera0", "Camera2"):
		(folder / name / "metadata.csv").unlink()
	assert post.Run(str(folder), {}, only=["align"], force=True)["align"] == ("failed", "no camera could be put on the "
		"trigger's timeline; not aligned, as it did not keep to the trigger: Camera1 (13.50 frames/s)")


def test_align_with_nothing_wrong_and_with_nothing_to_align(tmp_path):
	folder = recording(tmp_path)
	for name in CAMERAS:
		write_metadata(folder / name / "metadata.csv", framesWritten=40, cameraTrigger="Line3", cameraMake="flir")
		frame_times(folder / name, frames=40)
	assert post.Run(str(folder), {}, only=["align"])["align"] == ("done", "2 of 2 cameras on the trigger's timeline "
		"(alignment.json, aligned.csv); no trigger pulse without a frame")
	free = recording(tmp_path / "free") # free-running cameras: no trigger to align to
	for name in CAMERAS:
		frame_times(free / name)
	state, message = post.Run(str(free), {}, only=["align"])["align"]
	assert state == "skipped" and message.startswith("nothing to align: ")
	assert post.Run(str(free), {"align": False}, only=["align"])["align"] == ("skipped", "align is off")


# ------------------------------------------------------------------ export

def live_log(path, frames, with_summary=True, cameras=2):
	dtype = np.dtype([("frame", "<i8"), ("keypoints", "<f4", (cameras, 2, 3, 2))])
	rows = np.zeros(len(frames), dtype)
	rows["frame"] = frames
	np.save(str(path), rows)
	if with_summary:
		with open(str(path)[:-4] + ".json", "w") as f:
			json.dump({"sets": len(frames), "cameras": CAMERAS, "nodes": ["a", "b", "c"]}, f)
	return rows


def test_campy_lives_runs_are_joined_in_order(tmp_path):
	live_log(tmp_path / "campy-live.npy", [1, 3, 5], with_summary=False) # killed: no summary
	live_log(tmp_path / "campy-live.part2.npy", [40, 41])
	live_log(tmp_path / "campy-live.part10.npy", [90])
	logs = post.LivePartLogs(str(tmp_path))
	assert [os.path.basename(p) for p in logs] == ["campy-live.npy", "campy-live.part2.npy", "campy-live.part10.npy"]
	out = str(tmp_path / "joined.npy")
	assert post.JoinLogs(logs, out) == (6, True)
	assert list(np.load(out)["frame"]) == [1, 3, 5, 40, 41, 90]
	summary = json.loads(open(out[:-4] + ".json").read())
	assert summary["sets"] == 6 and summary["cameras"] == CAMERAS
	assert summary["parts"] == ["campy-live.npy", "campy-live.part2.npy", "campy-live.part10.npy"]


def test_runs_that_do_not_fit_together_are_refused(tmp_path):
	live_log(tmp_path / "a.npy", [1, 50])
	live_log(tmp_path / "b.npy", [40])
	with pytest.raises(post.PostError, match="starts at frame 40, not after the frame 50"):
		post.JoinLogs([str(tmp_path / "a.npy"), str(tmp_path / "b.npy")], str(tmp_path / "j.npy"))
	live_log(tmp_path / "c.npy", [60], cameras=3)
	with pytest.raises(post.PostError, match="another model, or another camera count"):
		post.JoinLogs([str(tmp_path / "a.npy"), str(tmp_path / "c.npy")], str(tmp_path / "j.npy"))


def test_export_runs_campy_live_export_in_its_environment(tmp_path, monkeypatch):
	folder = recording(tmp_path)
	live_log(folder / "campy-live.npy", [1, 2])
	live_log(folder / "campy-live.part2.npy", [9])
	(folder / "logs").mkdir()
	ran = []
	def run(command, **kwargs):
		ran.append(command)
		log = command[command.index("--log") + 1]
		assert list(np.load(log)["frame"]) == [1, 2, 9] # the joined log, while it is there
		return subprocess.CompletedProcess(command, 0, "Wrote campy-live.slp\n", "")
	monkeypatch.setattr(post.subprocess, "run", run)
	log = post.Log(str(folder))
	assert post.StepExport(str(folder), {"export": True}, log, live_python="/live/python") == \
		("done", "LUC3D's files written (campy-live.slp)")
	command, = ran
	assert command[:4] == ["/live/python", "-m", "campy.liveexport", str(folder)]
	assert not (folder / "logs" / "campy-live.joined.npy").exists() # the joined copy removed
	assert post.StepExport(str(folder), {"export": True}, log, live_python=None)[0] == "failed"


# ------------------------------------------------------------------ cage

def calibrated(tmp_path):
	# A calibration of test_cagegrid's made-up box, in a calibration recording's folder as campy-calibrate leaves it
	import test_cagegrid
	path = tmp_path / "calibrations" / "2026-11-20_09-00-00" / "calibration.toml"
	path.parent.mkdir(parents=True)
	cams = test_cagegrid.rig()
	test_cagegrid.write_calibration(str(path), cams)
	return path, cams


def tracked(tmp_path, calibration, cage=True, name="rec"):
	# A recording campy-live tracked in 3D with calibration (campy-live-session.json, as it writes it)
	from campy import manifest, pose3d
	folder = recording(tmp_path / name)
	pose = {"animals": 2, "cage": pose3d.CagePath(str(calibration)) if cage else None}
	(folder / manifest.LIVE_FILE).write_text(json.dumps({"calibration": manifest.FileRecord(str(calibration)),
		"pose3d": pose}))
	return folder


def clicked_cage(path, cams, off_px=0.0):
	# A cage drawn by hand: its corners clicked where each camera sees them (off_px: as if on another calibration)
	from campy import pose3d
	import test_cagegrid
	corners = test_cagegrid.TRUE_CORNERS
	clicks = {c.name: [(c.Project(X) + off_px).tolist() for X in corners] for c in cams}
	pose3d.Cage(corners, [0, 0, 1], 200.0, 30.0, clicks, 0.0).Save(str(path))
	return open(str(path)).read()


def fake_campy_cage(code=0, lines=(), meanwhile=None):
	# campy-cage as RunCage runs it: its --out written (a cage made from the grid) when it ends with 0
	from campy import pose3d
	import test_cagegrid
	ran = []

	def run(command, log, stop=None):
		ran.append(command)
		out = command[command.index("--out") + 1]
		if code == 0:
			pose3d.Cage(test_cagegrid.TRUE_CORNERS, [0, 0, 1], 305.0, 30.0, {}, 0.0).Save(out, made="grid", grid={},
				fit={"floor_mm": [458.4, 254.2], "squares": [18.05, 10.01]}, identity={"swaps": {}, "weak": []})
		if meanwhile:
			meanwhile()
		for line in lines:
			log.Say(line)
		return code, list(lines)
	return run, ran


def test_the_cage_steps_options():
	assert post.CageOptions(None) is None and post.CageOptions({}) is None and post.CageOptions(False) is None
	assert post.CageOptions(True) == {"size": None, "height": None, "percentile": 50.0}
	assert post.CageOptions({"size": [18, 10], "height": 305, "percentile": 25}) == {"size": [18.0, 10.0],
		"height": 305.0, "percentile": 25.0}
	assert post.CageOptions({"size": "18x10"})["size"] == [18.0, 10.0]
	for bad, said in (({"size": [18]}, "size: \\[18\\] is not the floor's width and depth"),
			({"size": [18, True]}, "is not the floor's"), ({"height": -1}, "height: -1"),
			({"percentile": 0}, "percentile: 0"), ({"sise": [18, 10]}, "only, not sise"), ("yes", "or true")):
		with pytest.raises(ValueError, match=said):
			post.CageOptions(bad)


def test_the_cage_step_finds_the_calibration_campy_live_used(tmp_path):
	from campy import manifest
	calibration, _ = calibrated(tmp_path)
	folder = tracked(tmp_path, calibration)
	used = post.UsedCalibration(str(folder))
	assert used["calibration"] == str(calibration) and used["sha256"] == manifest.Sha256(str(calibration))
	assert used["cage"] == str(calibration)[:-5] + ".cage.json"
	assert post.UsedCalibration(str(tracked(tmp_path, calibration, cage=False, name="off")))["cage"] is False
	# Only campy-live's summary (no campy-live-session.json): its calibration, and the cage it looked at
	summary = recording(tmp_path / "summary")
	live_log(summary / "campy-live.npy", [1, 2])
	(summary / "campy-live.json").write_text(json.dumps({"calibration": str(calibration), "cage": [
		{"from_frame": None, "path": "/x/c.cage.json", "cage": None, "refused": None}]}))
	assert post.UsedCalibration(str(summary)) == {"calibration": str(calibration), "sha256": None,
		"cage": "/x/c.cage.json", "known": True}
	os.remove(str(summary / "campy-live.json"))
	assert post.UsedCalibration(str(summary))["known"] is False # campy-live killed before its summary
	assert post.UsedCalibration(str(recording(tmp_path / "none"))) is None


def test_the_cage_step_skips_what_it_must_not_touch(tmp_path):
	from campy import pose3d
	calibration, cams = calibrated(tmp_path)
	folder = tracked(tmp_path, calibration)
	log = post.Log(str(folder))
	on = {"cage": {"size": [12, 8]}}
	run, ran = fake_campy_cage()
	step = lambda where, settings=on: post.StepCage(str(where), settings, log, run=run)
	assert step(folder, {}) == ("skipped", "cage is off (post: cage: {size: [W, D]} turns it on, for a box with a "
		"1-inch grid)")
	assert step(recording(tmp_path / "plain")) == ("skipped", "campy-live did not run (no campy-live.npy)")
	assert step(tracked(tmp_path, calibration, cage=False, name="off")) == ("skipped", "campy-live ran with --cage off")
	two_d = recording(tmp_path / "2d")
	live_log(two_d / "campy-live.npy", [1])
	(two_d / "campy-live.json").write_text(json.dumps({"calibration": None, "cage": None}))
	assert step(two_d) == ("skipped", "campy-live tracked in 2D only (no calibration)")
	calib_rec = tracked(tmp_path, calibration, name="calib")
	(calib_rec / "Camera0" / "calibration_images").mkdir()
	write_clip(str(calib_rec / "Camera0" / "calibration_images" / "0-calibration.mp4"))
	assert step(calib_rec) == ("skipped", "a calibration recording: its board would stay in the pictures")
	# A cage drawn by hand, or made from the grid: never replaced
	cage = pose3d.CagePath(str(calibration))
	drawn = clicked_cage(cage, cams)
	assert step(folder) == ("skipped", "the calibration has a cage already (drawn by hand: {})".format(cage))
	assert open(cage).read() == drawn
	# One drawn on another calibration: not replaced either, but said, as campy-live doesn't use it
	clicked_cage(cage, cams, off_px=40.0)
	state, said = step(folder)
	assert state == "skipped" and "isn't used: its corners land 57 px from where they were clicked" in said
	assert "Not replaced" in said
	os.remove(cage)
	# The calibration changed since the recording was tracked with it
	with open(str(calibration), "a") as f:
		f.write("\n")
	state, said = step(folder)
	assert state == "skipped" and "changed since this recording was tracked with it" in said
	assert not ran and not os.path.exists(cage)


def test_the_cage_step_makes_the_cage_beside_the_calibration(tmp_path):
	from campy import cagegrid, pose3d
	calibration, cams = calibrated(tmp_path)
	folder = tracked(tmp_path, calibration)
	run, ran = fake_campy_cage()
	state, said = post.StepCage(str(folder), {"cage": {"size": [18, 10], "height": 300}}, post.Log(str(folder)),
		run=run)
	assert state == "done", said
	cage = pose3d.CagePath(str(calibration))
	assert said.startswith("the cage from the box's grid, floor 458 x 254 mm (18.05 x 10.01 squares), 305 mm high, "
		"beside {}: every recording with this calibration uses it; every camera's picture matches its own "
		"calibration. The check's pictures: {} (".format(calibration, os.path.join(cagegrid.CheckFolder(
		str(calibration)), "sheet.jpg")))
	command, = ran
	out = command[command.index("--out") + 1]
	assert command[:5] == [sys.executable, "-m", "campy.cagegrid", str(calibration), str(folder)]
	assert command[7:] == ["--size", "18,10", "--height", "300"] # the median: no --percentile
	assert out != cage and not os.path.exists(out) and os.path.dirname(out) == os.path.dirname(cage)
	assert json.load(open(cage))["made"] == "grid" and cagegrid.LoadGrid(cage) == {}
	# The next recording with this calibration has its cage
	assert post.StepCage(str(tracked(tmp_path, calibration, name="next")), {"cage": True}, post.Log(str(folder)),
		run=run) == ("skipped", "the calibration has a cage already (made from the grid: {})".format(cage))
	assert len(ran) == 1


def test_a_cage_drawn_while_campy_cage_ran_is_kept(tmp_path):
	# campy-live-view, kept open after the recording, saved a cage drawn by hand while campy-cage ran
	from campy import pose3d
	calibration, cams = calibrated(tmp_path)
	folder = tracked(tmp_path, calibration)
	cage = pose3d.CagePath(str(calibration))
	drawn = []
	run, _ = fake_campy_cage(meanwhile=lambda: drawn.append(clicked_cage(cage, cams)))
	state, said = post.StepCage(str(folder), {"cage": True}, post.Log(str(folder)), run=run)
	assert (state, said) == ("skipped", "a cage was drawn while campy-cage ran ({}): that one is kept, and "
		"campy-cage's not saved".format(cage))
	assert open(cage).read() == drawn[0]
	assert sorted(os.listdir(os.path.dirname(cage))) == ["calibration.cage.json", "calibration.toml"]


def test_campy_cages_refusals_are_the_steps_result_and_the_steps_after_run(tmp_path):
	from campy import cagegrid, pose3d
	calibration, _ = calibrated(tmp_path)
	folder = tracked(tmp_path, calibration)
	sheet = os.path.join(cagegrid.CheckFolder(str(calibration)), "sheet.jpg")
	swapped = "CAMERA NAMES SWAPPED? Each of these pictures matches another camera's calibration better than its own " \
		"(picture -> calibration): left -> top, top -> left. Check the cameras' order (cameraSerials) before tracking."
	run, _ = fake_campy_cage(3, ["ridge maps (1.0 s)", swapped, "Not saved: the pictures don't match their cameras' "
		"calibrations (--force saves it anyway)."])
	state, said = post.StepCage(str(folder), {"cage": True}, post.Log(str(folder)), run=run)
	assert state == "skipped" and said == "not saved: {} This recording's 3D is wrong for those cameras. The check's " \
		"pictures: {}. The next recording with this calibration tries again.".format(swapped, sheet)
	run, _ = fake_campy_cage(4, ["Not saved: the grid lands on most cameras' lines by less than x2"])
	state, said = post.StepCage(str(folder), {"cage": True}, post.Log(str(folder)), run=run)
	assert state == "skipped" and said.startswith("not saved: the grid lands on most cameras' lines by less than x2, "
		"so the fit found something else") and sheet in said
	run, _ = fake_campy_cage(1, ["3 cameras' pictures", "No cage: no wall with a grid found", ""])
	assert post.StepCage(str(folder), {"cage": True}, post.Log(str(folder)), run=run) == ("failed",
		"campy-cage ended with exit code 1: No cage: no wall with a grid found")
	assert sorted(os.listdir(os.path.dirname(str(calibration)))) == ["calibration.toml"] # nothing left behind
	# In post.Run: the step's result, and the steps after it run
	run, _ = fake_campy_cage(4)
	real = post.StepCage
	post_step = lambda *a, **k: real(*a, run=run, **k)
	import unittest.mock
	with unittest.mock.patch.object(post, "StepCage", post_step):
		results = post.Run(str(folder), {"cage": True, "run": ["exit 0"]}, only=["cage", "run"],
			out=open(os.devnull, "w"))
	assert results["cage"][0] == "skipped" and results["run"] == ("done", "1 commands")
	state = json.loads((folder / "logs" / "post.json").read_text())
	assert state["steps"]["cage"]["state"] == "skipped" and "not saved" in state["steps"]["cage"]["message"]


def test_campy_cages_lines_go_into_post_log_with_how_far_it_has_got(tmp_path):
	folder = recording(tmp_path)
	log = post.Log(str(folder), out=open(os.devnull, "w"))
	seen = []
	log.on_line = lambda text, fraction: seen.append((text, fraction))
	py = "import sys; print('5 cameras\\' pictures from x (1.0 s)'); print('ridge maps (0.5 s)'); print('Saved'); " \
		"sys.exit(0)"
	code, lines = post.RunCage([sys.executable, "-c", py], log)
	assert code == 0 and lines == ["5 cameras' pictures from x (1.0 s)", "ridge maps (0.5 s)", "Saved"]
	assert [f for _, f in seen if f is not None] == [0.35, 0.4]
	assert "  ridge maps (0.5 s)" in (folder / "logs" / "post.log").read_text()
	code, _ = post.RunCage([sys.executable, "-c", "print('a'); print('b')"], log, stop=lambda: True)
	assert code is None # stopped (Ctrl-C) at its first line


def test_the_cage_step_end_to_end_with_campy_cage(tmp_path, monkeypatch):
	# campy-cage itself, on a recording of the made-up box: each camera's video, a bright mouse going round the floor
	# (gone in the median of its frames); the cage made once, then used by the next recording
	import cv2
	from campy import pose3d, videoread
	import test_cagegrid
	monkeypatch.setenv("PYTHONPATH", REPO)
	calibration, cams = calibrated(tmp_path)
	folder = tmp_path / "2026-11-20_10-00-00"
	n = 40
	for i, cam in enumerate(cams):
		camera = folder / "Camera{}_{}".format(i, cam.name)
		camera.mkdir(parents=True)
		write_metadata(camera / "metadata.csv", framesWritten=n)
		still = test_cagegrid.render(cam, seed=i)
		frames = []
		for k in range(n):
			X = np.array([100 * np.cos(2 * np.pi * k / n), 60 * np.sin(2 * np.pi * k / n), 20.0])
			frame = still.copy()
			u, v = cam.Project(X)
			cv2.circle(frame, (int(u), int(v)), 18, 250, -1)
			frames.append(frame)
		h, w = still.shape
		subprocess.run([videoread.FfmpegExe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s",
			"{}x{}".format(w, h), "-r", "20", "-i", "-", "-c:v", "libx264", "-g", "10", "-crf", "8", "-pix_fmt",
			"yuv420p", str(camera / "0.mp4")], input=np.stack(frames).tobytes(), check=True)
	from campy import manifest
	(folder / manifest.LIVE_FILE).write_text(json.dumps({"calibration": manifest.FileRecord(str(calibration)),
		"pose3d": {"animals": 1, "cage": pose3d.CagePath(str(calibration))}}))
	results = post.Run(str(folder), {"cage": {"size": [12, 8]}}, only=["cage"], out=open(os.devnull, "w"))
	state, said = results["cage"]
	assert state == "done", (folder / "logs" / "post.log").read_text()
	assert said.startswith("the cage from the box's grid, floor ") and "mm high, beside {}".format(calibration) in said
	cage = pose3d.Cage.Load(pose3d.CagePath(str(calibration)))
	for X in test_cagegrid.TRUE_CORNERS:
		assert test_cagegrid.nearest(cage.corners, X) < 3.0
	assert cage.Check(cams) is None # campy-live uses it on this calibration
	log = (folder / "logs" / "post.log").read_text()
	assert "campy-cage: " in log and "  ridge maps (" in log and "Every camera's picture matches its own calibration" \
		in log
	assert os.path.isfile(os.path.join(str(calibration)[:-5] + ".cage_check", "sheet.jpg"))

def test_copy_puts_the_whole_folder_under_copy_to(tmp_path):
	folder = recording(tmp_path / "rec")
	(folder / "logs").mkdir()
	(folder / "logs" / "campy-acquire.log").write_text("its log\n")
	dest = tmp_path / "nas"
	state, message = post.StepCopy(str(folder), {"copy": {"to": str(dest)}}, post.Log(str(folder)))
	assert state == "done", message
	copied = dest / folder.name
	for name in CAMERAS:
		assert (copied / name / "0.mp4").read_bytes() == (folder / name / "0.mp4").read_bytes()
	assert (copied / "logs" / "campy-acquire.log").read_text() == "its log\n"
	assert (folder / "Camera0" / "0.mp4").exists() # nothing deleted


def test_a_folder_with_none_of_the_recordings_files_is_not_said_copied_and_checked(tmp_path):
	# Moved away or deleted since: only post's own logs in it (post.Log makes them), or not there at all. A check of no
	# files is no check: failed, not "every file checked byte for byte (0 files)", and nothing copied
	folder = tmp_path / "rec" / "2026-10-23_10-00-00"
	log = post.Log(str(folder))
	log.Say("copy...")
	dest = tmp_path / "nas"
	state, message = post.StepCopy(str(folder), {"copy": {"to": str(dest)}}, log)
	assert state == "failed" and "holds none of the recording's files" in message, message
	gone = tmp_path / "rec" / "2026-10-23_11-00-00"
	state, message = post.StepCopy(str(gone), {"copy": {"to": str(dest)}}, log)
	assert state == "failed" and "isn't there" in message, message
	assert not gone.exists() and not dest.exists()


@pytest.mark.skipif(sys.platform != "win32" and not shutil.which("rsync"), reason="no copy program: shutil copies")
def test_copy_says_which_process_copies(tmp_path):
	# The panel follows how much it has written (copyqueue.Written)
	folder = recording(tmp_path / "rec")
	seen = []
	state, message = post.StepCopy(str(folder), {"copy": {"to": str(tmp_path / "nas")}}, post.Log(str(folder)),
		started=seen.append)
	assert state == "done", message
	proc, = seen
	assert proc.pid > 0 and proc.returncode is not None # ended by the time the step returns


def test_a_copy_that_takes_a_while_is_done_though_post_json_changed_after_it(tmp_path, monkeypatch):
	# As on Windows, where robocopy takes over the half second between post.json's saves: the copy step's own lines
	# after the copy save post.json again, so the copied one is older; only post's own files may differ like that
	folder = recording(tmp_path / "rec")
	real = post.RunCopier

	def slow(command, *args, **kwargs):
		time.sleep(0.7)
		return real(command, *args, **kwargs)
	monkeypatch.setattr(post, "RunCopier", slow)
	dest = tmp_path / "nas"
	results = post.Run(str(folder), {"copy": {"to": str(dest)}}, only=["copy"], out=open(os.devnull, "w"))
	assert results["copy"][0] == "done", results
	assert (dest / folder.name / "Camera0" / "0.mp4").read_bytes() == (folder / "Camera0" / "0.mp4").read_bytes()


def test_run_replaces_folder_and_goes_on_after_a_failure(tmp_path):
	folder = recording(tmp_path)
	(folder / "logs").mkdir()
	marker = tmp_path / "marker.txt"
	py = '"{}"'.format(sys.executable) if sys.platform == "win32" else sys.executable
	commands = ["{} -c \"import sys; open(sys.argv[1], 'w').write(sys.argv[2])\" {} {{folder}}".format(py, marker),
		"{} -c \"raise SystemExit(4)\"".format(py),
		"{} -c \"print('third')\"".format(py)]
	state, message = post.StepRun(str(folder), {"run": commands}, post.Log(str(folder)))
	assert (state, message) == ("failed", "1 of 3 commands failed")
	assert marker.read_text() == str(folder)
	assert "third" in (folder / "logs" / "post.log").read_text()


# ------------------------------------------------------------------ keepAwake while the steps run

class FakeAwake:
	# Stands in for keepawake.KeepAwake: how post made it, and whether it is held now
	def __init__(self, made, enabled=True, whole=True, reason=keepawake.REASON):
		self.enabled, self.whole, self.reason = enabled, whole, reason
		self.held, self.starts, self.stops = False, 0, 0
		self.how = self.problem = None
		made.append(self)

	def Start(self):
		self.starts += 1
		if self.enabled:
			self.held, self.how = True, "a stand-in request"
		return self

	def Stop(self):
		self.stops += 1
		self.held = False


@pytest.fixture
def awakes(monkeypatch):
	# Every keepAwake request made, in order (none held for real)
	made = []
	monkeypatch.setattr(keepawake, "KeepAwake", lambda *a, **k: FakeAwake(made, *a, **k))
	return made


def held_in(awakes):
	return [a.held for a in awakes]


def test_the_computer_is_kept_awake_while_the_steps_run(tmp_path, monkeypatch, awakes):
	# campy-acquire's request ends with the recording: a PC whose sleep timeout isn't Never slept through the steps
	# after it (a Dell Pro Tower Plus with Modern Standby, 12 December 2026: they finished 21 hours later)
	folder = recording(tmp_path)
	during = {}

	def step(name):
		def run(folder_, settings, log, stop=None):
			during[name] = held_in(awakes)
			return "done", name
		return run
	monkeypatch.setattr(post, "StepAlign", step("align"))
	monkeypatch.setattr(post, "StepRun", step("run"))
	out = io.StringIO()
	results = post.Run(str(folder), {}, only=["align", "run"], out=out)
	assert results == {"align": ("done", "align"), "run": ("done", "run")}
	assert during == {"align": [True], "run": [True]} # one request, held from the first step to the last
	(awake,) = awakes
	assert not awake.held and awake.starts == 1 and awake.stops == 1 # let go once they have ended
	# The recording's request, screen included, under a name of its own
	assert awake.enabled and awake.whole and awake.reason == post.AWAKE_REASON
	said = "Keeping this computer awake for the steps after the recording (keepAwake): a stand-in request."
	assert "[post] " + said in out.getvalue()
	assert said in (folder / "logs" / "post.log").read_text()


def ctrl_c(folder, settings, log, stop=None):
	raise KeyboardInterrupt


def broken(folder, settings, log, stop=None):
	raise RuntimeError("the step broke")


@pytest.mark.parametrize("align, save, raised", [
	(broken, None, None), # a step that fails: the next one runs, and post returns
	(ctrl_c, None, KeyboardInterrupt), # Ctrl-C in a step: said, then raised
	(None, OSError("post.json can't be written"), OSError), # an error of post's own, between the steps
], ids=["a step fails", "ctrl-c", "post's own error"])
def test_the_request_is_let_go_however_the_steps_end(tmp_path, monkeypatch, awakes, align, save, raised):
	folder = recording(tmp_path)
	during = []

	def held_then(step):
		def run(*args, **kwargs):
			during.append(held_in(awakes))
			return step(*args, **kwargs)
		return run
	monkeypatch.setattr(post, "StepAlign", held_then(align or (lambda *a, **k: ("done", "aligned"))))
	if save is not None:
		saves = []
		real = post.Save

		def save_then_fail(folder_, state):
			saves.append(held_in(awakes))
			if state.get("running"):
				raise save
			real(folder_, state)
		monkeypatch.setattr(post, "Save", save_then_fail)
	run = lambda: post.Run(str(folder), {}, only=["align", "run"], out=io.StringIO())
	if raised is None:
		results = run()
		assert results == {"align": ("failed", "RuntimeError: the step broke"), "run": ("skipped", "no commands")}
	else:
		with pytest.raises(raised):
			run()
	if save is None:
		assert during == [[True]] # held while the step ran
	else:
		assert during == [] and saves[-1] == [True] # held when post's own error came
	assert held_in(awakes) == [False] and awakes[0].stops == 1


def test_off_or_after_an_unclean_stop_nothing_is_held(tmp_path, awakes):
	out = io.StringIO()
	post.Run(str(recording(tmp_path / "off")), {}, only=["run"], out=out, keep_awake=False)
	assert [a.enabled for a in awakes] == [False] and held_in(awakes) == [False]
	assert "keepAwake" not in out.getvalue()
	# Not a clean stop: no step runs, and no request is started for them
	out = io.StringIO()
	post.Run(str(recording(tmp_path / "crashed", launcher_code=1)), {}, out=out)
	assert awakes[1].enabled and awakes[1].starts == 0 and "keepAwake" not in out.getvalue()


@pytest.mark.parametrize("config, keep", [
	(None, True), # a recording by campy-acquire alone: keepAwake's default
	({"numCams": 2}, True),
	({"numCams": 2, "keepAwake": False}, False),
], ids=["no config", "default", "off"])
def test_campy_session_post_by_hand_follows_the_recordings_keep_awake(tmp_path, monkeypatch, awakes, config, keep):
	folder = recording(tmp_path)
	if config is not None:
		# What campy-session ran, profiles and command line combined, which campy-session post reads again
		(folder / "logs").mkdir()
		(folder / "logs" / "session-config.yaml").write_text(yaml.safe_dump(config))
	monkeypatch.setattr(post, "StepAlign", lambda *a, **k: ("done", "aligned"))
	assert post.Main([str(folder), "--only", "align"]) == 0
	assert [a.enabled for a in awakes] == [keep] and held_in(awakes) == [False]


@pytest.mark.parametrize("config, args, keep", [
	({"numCams": 1}, [], True),
	({"numCams": 1, "keepAwake": False}, [], False),
	({"numCams": 1}, ["--keepAwake", "False"], False), # campy-session run c.yaml --keepAwake False
], ids=["default", "off in the config", "off on the command line"])
def test_campy_sessions_steps_follow_its_keep_awake(tmp_path, monkeypatch, config, args, keep):
	path = tmp_path / "c.yaml"
	path.write_text(yaml.safe_dump(config))
	s = session.Session(session.Config(str(path), args))
	s.folder = str(tmp_path)
	monkeypatch.setattr(s, "Status", lambda: None)
	seen = {}
	monkeypatch.setattr(post, "Run", lambda *a, **k: seen.update(k) or {})
	s.Post()
	assert seen["keep_awake"] is keep


# ------------------------------------------------------------------ campy-session post, by hand

def test_campy_session_post_by_hand(tmp_path):
	folder = recording(tmp_path, launcher_code=None) # recorded by campy-acquire alone
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(tmp_path), USERPROFILE=str(tmp_path))
	env.pop("CAMPY_LIVE_PYTHON", None)
	def campy_session(*args):
		return subprocess.run([sys.executable, "-m", "campy.session", "post", str(folder)] + list(args),
			capture_output=True, text=True, env=env, timeout=120)
	out = campy_session("--only", "remux")
	assert out.returncode == 0, out.stdout + out.stderr
	assert "remux: done, 2 videos remuxed to plain MP4" in out.stdout
	# The computer kept awake while it ran, for real: or where it can't be (no logind on a CI runner), said why
	assert "[post] Keeping this computer awake for the steps after the recording (keepAwake): " in out.stdout or \
		"[post] Could not keep this computer awake for the steps after the recording: " in out.stdout, out.stdout
	assert not any(post.Fragmented(v) for v in post.Videos(str(folder)))
	out = campy_session("--only", "remux")
	assert "remux: done already" in out.stdout
	out = campy_session("--only", "rmux")
	assert out.returncode == 1 and "--only takes remux, join, align, calibrate, moved, cage, audio, export, match, copy, run" in out.stderr

	crashed = recording(tmp_path / "crashed", clean=False, launcher_code=None)
	out = subprocess.run([sys.executable, "-m", "campy.session", "post", str(crashed)], capture_output=True, text=True,
		env=env, timeout=120)
	assert out.returncode == 1 and "did not stop cleanly" in out.stdout


def test_while_the_steps_run_post_json_says_which_and_how_far(tmp_path, monkeypatch):
	# For the panel's progress bar: the plan, the running step, its latest line and progress, written as it goes
	folder = recording(tmp_path)
	seen = {}

	def align(folder_, settings, log, stop=None):
		log.Say("lining up the cameras")
		seen["during"] = json.load(open(os.path.join(folder_, "logs", post.POST_JSON)))
		log.Progress("half way", 0.5)
		seen["progress"] = json.load(open(os.path.join(folder_, "logs", post.POST_JSON)))
		return "done", "aligned"
	monkeypatch.setattr(post, "StepAlign", align)
	post.Run(str(folder), {"remux": False, "join": False, "export": False}, only=["remux", "align", "run"])
	during = seen["during"]
	assert during["plan"] == ["remux", "align", "run"] and during["running"] == "align"
	assert during["steps"]["align"]["state"] == "running" and during["steps"]["remux"]["state"] == "skipped"
	assert seen["progress"]["steps"]["align"]["fraction"] == 0.5
	assert seen["progress"]["steps"]["align"]["message"] == "half way"
	after = json.load(open(os.path.join(str(folder), "logs", post.POST_JSON)))
	assert after["running"] is None and after["steps"]["align"] == dict(after["steps"]["align"], state="done",
		message="aligned")
	assert "fraction" not in after["steps"]["align"]


def opened_refused(monkeypatch, times):
	# open as Windows does for a moment while another program (an antivirus scanner, an indexer) holds post.json:
	# PermissionError for its first `times` opens
	real, tries = open, {"n": 0}
	def refusing(path, *args, **kwargs):
		if os.path.basename(str(path)) == post.POST_JSON and tries["n"] < times:
			tries["n"] += 1
			raise PermissionError(13, "Permission denied", str(path))
		return real(path, *args, **kwargs)
	monkeypatch.setattr(post, "open", refusing, raising=False) # post's own open, ahead of the builtin
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	return tries


@pytest.mark.parametrize("windows", [True, False])
def test_a_post_json_refused_for_a_moment_keeps_the_recordings_id(tmp_path, monkeypatch, windows):
	# Windows: a post.json that can't be opened for a moment is read again, not taken for none. Taken for none, Id
	# gave the recording a new id and Save tried to write it over the post.json there, steps and all (copy check
	# scenario 7, GitHub's Windows runner, 30 November to 2 December 2026). Elsewhere a refusal is a lasting one
	folder = recording(tmp_path)
	(folder / "logs").mkdir()
	post.Save(str(folder), {"schema": 1, "steps": {"remux": {"state": "done"}}, "id": "the-recordings-own"})
	before = (folder / "logs" / post.POST_JSON).read_bytes()
	monkeypatch.setattr(post, "READ_RETRY", windows)
	tries = opened_refused(monkeypatch, times=3)
	if windows:
		assert post.Id(str(folder)) == "the-recordings-own" and tries["n"] == 3
		assert (folder / "logs" / post.POST_JSON).read_bytes() == before
	else:
		assert post.Load(str(folder)) == {"schema": 1, "steps": {}} and tries["n"] == 1
	# None there: none, at once (no waiting for a file that isn't there)
	tries = opened_refused(monkeypatch, times=0)
	assert post.Load(str(tmp_path / "none")) == {"schema": 1, "steps": {}}


def test_post_json_replaced_while_another_program_holds_it_for_a_moment(tmp_path, monkeypatch):
	folder = recording(tmp_path)
	(folder / "logs").mkdir()
	tries = refused(monkeypatch, lambda src, dst: os.path.basename(dst) == post.POST_JSON, times=3)
	post.Save(str(folder), {"schema": 1, "steps": {}, "id": "x"})
	assert tries["n"] == 3 and post.Load(str(folder))["id"] == "x"
	assert sorted(os.listdir(str(folder / "logs"))) == [post.POST_JSON]


def test_a_copy_that_cant_take_its_lock_says_why(tmp_path, monkeypatch):
	# Its failure said, as every step's is, never an exit code alone: campy-session post ended with exit code 1 and
	# not a word (copy check scenario 7)
	import io
	folder = recording(tmp_path)
	def take(self, *args, **kwargs):
		raise PermissionError(13, "Access is denied", "post.json")
	monkeypatch.setattr(post.CopyLock, "Take", take)
	out = io.StringIO()
	results = post.Run(str(folder), {"copy": {"to": str(tmp_path / "nas")}}, only=["copy"], out=out)
	assert results["copy"][0] == "failed"
	assert "[post] copy: failed, not copied: couldn't take the lock that keeps two copies of it apart" in \
		out.getvalue(), out.getvalue()
	assert not (tmp_path / "nas").exists()


def test_the_copy_check_holds_its_copy_at_the_lock_while_its_file_is_there(tmp_path, monkeypatch):
	# campy-session copycheck's scenario 7: its first copy, holding the lock, waits while the check's file is there
	import threading
	monkeypatch.delenv(post.COPY_HOLD_ENV, raising=False)
	t0 = time.monotonic()
	post.HeldForCheck() # unset (every real copy): no wait
	hold = tmp_path / "hold"
	hold.write_text("")
	monkeypatch.setenv(post.COPY_HOLD_ENV, str(hold))
	threading.Timer(0.3, hold.unlink).start()
	post.HeldForCheck()
	assert 0.25 < time.monotonic() - t0 < 5
	hold.write_text("")
	post.HeldForCheck(stop=lambda: True) # Ctrl-C meanwhile: it stops waiting
	assert hold.exists()


def test_robocopy_copies_unbuffered_not_restartable():
	# /Z (restartable) copied a 4 GB file to the lab's share at 25.6 MB/s on the Dell Pro Max Slim FCS1250, /J at 114.8 MB/s
	# (30 November 2026); the copy tests on GitHub's Windows runner run this command end to end
	command = post.Robocopy(r"D:\data\gatetest\2026-11-30_22-56-54", r"\\server\share\x")
	assert command[:3] == ["robocopy", r"D:\data\gatetest\2026-11-30_22-56-54", r"\\server\share\x"]
	assert "/J" in command and "/Z" not in command and "/ZB" not in command and "/E" in command


# ------------------------------------------------------------------ another recording in the same folder

def triggered(folder, **times):
	for name in CAMERAS:
		write_metadata(folder / name / "metadata.csv", framesWritten=40, cameraTrigger="Line3", cameraMake="flir")
		frame_times(folder / name, frames=40, **times)


def test_another_recordings_steps_are_not_taken_for_this_ones(tmp_path):
	# sessionFolder false: the earlier recording's files moved away, its logs/post.json, alignment.json and aligned.csv not.
	# "align" and "copy" were then done already for the new one: aligned by the earlier frames, and never copied
	folder, nas = recording(tmp_path), tmp_path / "nas"
	triggered(folder)
	settings, only = {"copy": {"to": str(nas)}}, ["align", "copy"]
	first = post.Run(str(folder), settings, only=only)
	assert [first[s][0] for s in only] == ["done", "done"]
	earlier, id_ = (nas / folder.name / "Camera0" / "frametimes.npy").read_bytes(), post.Load(str(folder))["id"]
	assert all(r[1].startswith("done already") for r in post.Run(str(folder), settings, only=only).values())
	triggered(folder, missed=[21]) # another recording, as many frames
	again = post.Run(str(folder), settings, only=only)
	assert again["align"][0] == "done" and "pulses" in again["align"][1]
	rows = list(csv.DictReader(open(folder / "Camera0" / "aligned.csv", newline="")))
	assert [int(r["trigger"]) for r in rows] == [k for k in range(1, 42) if k != 21]
	# The earlier recording's copy, perhaps its only one, is not written over
	assert again["copy"][0] == "failed" and "already holds another recording's files" in again["copy"][1]
	assert (nas / folder.name / "Camera0" / "frametimes.npy").read_bytes() == earlier
	assert post.Load(str(folder))["id"] != id_
	assert "another recording's" in (folder / "logs" / "post.log").read_text()
	assert post.Run(str(folder), settings, only=["align"])["align"][1].startswith("done already") # it is this one's now


def test_another_recording_that_did_not_stop_cleanly_does_not_keep_the_earlier_ones_id(tmp_path):
	folder = recording(tmp_path)
	triggered(folder)
	post.Run(str(folder), {}, only=["align"])
	id_ = post.Load(str(folder))["id"]
	triggered(folder, missed=[21])
	(folder / "launcher.json").write_text(json.dumps({"parts": {"acquire": {"state": "ended", "exit_code": 1}}}))
	assert post.Run(str(folder), {}, only=["align"])["align"][0] == "skipped"
	assert post.Load(str(folder))["id"] != id_


def test_an_older_campys_steps_stay_done_and_it_is_said_that_they_cannot_be_told(tmp_path):
	# post.json and alignment.json as campy 2.14.0 left them: neither says of which frame times. A recording's
	# alignment doesn't change because campy was updated
	folder = recording(tmp_path)
	triggered(folder)
	post.Run(str(folder), {"run": ["exit 0"]}, only=["align", "run"])
	state = post.Load(str(folder))
	del state["frame_times_sha256"]
	post.Save(str(folder), state)
	summary = json.loads((folder / "alignment.json").read_text())
	for c in summary["cameras"].values():
		del c["frame_times_sha256"]
	(folder / "alignment.json").write_text(json.dumps(summary))
	before = (folder / "alignment.json").read_bytes()
	again = post.Run(str(folder), {"run": ["exit 0"]}, only=["align", "run"])
	assert all(r[1].startswith("done already") for r in again.values()) and post.Load(str(folder))["id"] == state["id"]
	assert (folder / "alignment.json").read_bytes() == before
	assert "doesn't say which frame times it is of" in (folder / "logs" / "post.log").read_text()


def test_a_camera_deleted_from_a_recording_leaves_it_the_same_recording(tmp_path):
	folder = recording(tmp_path)
	triggered(folder)
	post.Run(str(folder), {"run": ["exit 0"]}, only=["run"])
	shutil.rmtree(folder / "Camera1")
	assert post.Run(str(folder), {"run": ["exit 0"]}, only=["run"])["run"][1].startswith("done already")


def test_the_plain_files_beside_the_cameras_are_not_waited_for(tmp_path, monkeypatch):
	# Every recording has some (session.json). Linux and macOS call session.json/frametimes.npy NotADirectoryError, which was
	# tried again for 5 s as if another program held it: at the start of the steps after every recording, and of its copy
	folder = recording(tmp_path)
	triggered(folder)
	for name in ("session.json", "trigger.json"):
		(folder / name).write_text("{}")
	slept = []
	monkeypatch.setattr(post.time, "sleep", slept.append)
	assert sorted(post.FrameTimes(str(folder))) == sorted(p.parent.name for p in folder.glob("*/frametimes.npy")) != []
	assert slept == []


def test_frame_times_held_by_another_program_run_no_step_and_change_nothing(tmp_path, monkeypatch):
	folder = recording(tmp_path)
	triggered(folder)
	post.Run(str(folder), {"run": ["exit 0"]}, only=["run"])
	id_ = post.Load(str(folder))["id"]

	def held(path):
		raise PermissionError(13, "Permission denied")
	monkeypatch.setattr(post.align, "TimesSha256", held)
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	before = (folder / "logs" / "post.json").read_bytes()
	state, why = post.Run(str(folder), {"run": ["exit 0"]}, only=["run"], force=True)["run"]
	assert state == "failed" and "can't be read" in why and "can't be read" in (folder / "logs" / "post.log").read_text()
	assert (folder / "logs" / "post.json").read_bytes() == before and post.Load(str(folder))["id"] == id_


def test_a_video_files_packets_end_when_its_last_frame_does(tmp_path):
	# Where the next file of a joined video begins: at when the last frame began, it would start a frame too early
	from test_emu import write_clip
	write_clip(str(tmp_path / "clip.mp4"), frames=10) # at 20 fps
	header, packets, end = post.PacketList(post.Ffmpeg(), str(tmp_path / "clip.mp4"))
	assert len(packets) == 10 and end == pytest.approx(0.5)
