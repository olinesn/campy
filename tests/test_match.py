"""
campy-match (campy/match.py): copies of a recording's videos in which frame i is the same trigger in every camera.

Every picture here says its own trigger, as black and white squares along its top (Number, ReadNumber), so what the copies
hold is read from their pixels, never from the tables that made them. The end-to-end test records with campy-acquire
itself, plants one missed trigger in one emulated camera, and runs campy-align and campy-match on what campy wrote.
"""

import csv, functools, json, os, re, shutil, subprocess, sys, tempfile, types

import numpy as np
import pytest

from campy import align, configurator, match, newfiles, pose3d, post, segments

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H, BITS, SIDE = 320, 240, 12, 24
FPS = 20


# ------------------------------------------------------------------ pictures that say their trigger

def Number(picture, n):
	for b in range(BITS):
		picture[4:4 + SIDE, 8 + b * SIDE:8 + (b + 1) * SIDE] = 235 if n >> b & 1 else 20
	return picture


def ReadNumber(picture):
	return sum(1 << b for b in range(BITS) if picture[10:22, 14 + b * SIDE:2 + (b + 1) * SIDE].mean() > 128)


def Picture(n, spot=None, seed=0):
	rng = np.random.default_rng([seed, n])
	picture = 90 + rng.normal(0, 3, (H, W))
	if spot is not None:
		y, x = np.mgrid[0:H, 0:W]
		picture += 140 * np.exp(-((x - spot[0]) ** 2 + (y - spot[1]) ** 2) / 32)
	return Number(np.clip(picture, 0, 255).astype(np.uint8), n)


def Encode(path, pictures, *args):
	out = subprocess.run([segments.FfmpegExe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s",
		"{}x{}".format(W, H), "-r", str(FPS), "-i", "-", *(args or GPU), str(path)],
		input=b"".join(p.tobytes() for p in pictures), capture_output=True)
	assert out.returncode == 0, out.stderr


# As campy's GPU encoders write: no B-frames; and as its CPU path does, with them (forced: in these noisy pictures libx264
# finds a new scene in every frame, and uses none)
GPU = ("-c:v", "libx264", "-qp", "18", "-bf", "0", "-g", "10", "-pix_fmt", "yuv420p")
CPU = ("-c:v", "libx264", "-crf", "18", "-bf", "4", "-x264-params", "b-adapt=0:scenecut=0", "-g",
	"10", "-pix_fmt", "yuv420p")


def Decode(path):
	out = subprocess.run([segments.FfmpegExe(), "-v", "error", "-i", str(path), "-fps_mode", "passthrough", "-f", "rawvideo",
		"-pix_fmt", "gray", "-"], capture_output=True)
	assert out.returncode == 0 and not out.stderr, out.stderr
	return np.frombuffer(out.stdout, np.uint8).reshape(-1, H, W)


def Numbers(path):
	return [ReadNumber(p) for p in Decode(path)]


# ------------------------------------------------------------------ made-up recordings, aligned by campy-align

def Camera(root, name, triggers, args=GPU, video="0.mp4", lag_ms=6.0, seed=0, encode=True, **meta):
	"""A camera's folder as campy leaves it, with a frame for each of triggers."""
	folder = root / name
	folder.mkdir(parents=True)
	t = np.array([(k - 1) / FPS for k in triggers])
	np.save(folder / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t - t[0]]))
	np.save(folder / "hosttimes.npy", (1e18 + t * 1e9 + lag_ms * 1e6).astype(np.int64))
	if encode:
		(folder / video).write_bytes(Encoded(tuple(triggers), seed, tuple(args), os.path.splitext(video)[1]))
	values = dict(cameraName=name, cameraMake="flir", frameRate=FPS, cameraTrigger="Line0", videoFilename=video,
		keyframeInterval=0.5, framesWritten=len(t))
	values.update(meta)
	with open(folder / "metadata.csv", "w", newline="") as f:
		csv.writer(f, quoting=csv.QUOTE_ALL).writerows((k, v) for k, v in values.items() if v is not None)
	return folder


@functools.lru_cache(maxsize=32)
def Encoded(triggers, seed, args, ext):
	# A camera's video of these triggers, made once: most of these recordings have the same cameras, and differ in one
	with tempfile.TemporaryDirectory() as folder:
		path = os.path.join(folder, "0" + ext)
		Encode(path, [Picture(k, seed=seed) for k in triggers], *args)
		with open(path, "rb") as f:
			return f.read()


def All(n, *without):
	return [k for k in range(1, n + 1) if k not in without]


def Aligned(root):
	return align.Run(str(root), log=lambda *a: None)


def Match(root, **options):
	said = []
	text, made = match.Run(str(root), log=said.append, **options)
	return text, made, said


def Files(root):
	# Every file of the recording but matched/'s: its bytes
	return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and
		"matched" not in p.relative_to(root).parts}


def Table(root):
	with open(root / "matched" / "frames.csv", newline="") as f:
		return list(csv.DictReader(f))


@pytest.mark.parametrize("args", [GPU, CPU], ids=["no B-frames", "B-frames"])
def test_every_frame_is_the_same_trigger_in_every_copy(tmp_path, args):
	Camera(tmp_path, "Camera0", All(60), args)
	Camera(tmp_path, "Camera1", All(61, 21), args, seed=1) # as many frames as the others: only the pictures tell
	Camera(tmp_path, "Camera2", All(60, 33, 34), args, seed=2)
	Aligned(tmp_path)
	before = Files(tmp_path)
	assert Numbers(tmp_path / "Camera0" / "0.mp4")[30] != Numbers(tmp_path / "Camera1" / "0.mp4")[30] # why it is needed
	text, made, said = Match(tmp_path)
	expected = All(60, 21, 33, 34)
	for name in ("Camera0", "Camera1", "Camera2"):
		assert Numbers(tmp_path / "matched" / name / "0.matched.mp4") == expected
	assert Files(tmp_path) == before # the recording is as it was
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]
	# The table leads back to the recording: the video frame it names shows that trigger
	rows = Table(tmp_path)
	assert [int(r["trigger"]) for r in rows] == expected and [int(r["matched_frame"]) for r in rows] == list(range(57))
	for name in ("Camera0", "Camera1", "Camera2"):
		shown = Numbers(tmp_path / name / "0.mp4")
		assert [shown[int(r["video_frame:" + name])] for r in rows] == expected
		assert [int(r["frame:" + name]) for r in rows] == [int(r["video_frame:" + name]) + 1 for r in rows]
	assert float(rows[-1]["t_s"]) == pytest.approx(59 / FPS, abs=1e-5)
	assert made["triggers_left_out"] == 4 and made["left_out_ranges"] == [[21, 21], [33, 34], [61, 61]]
	assert made["left_out_because_of"] == {"Camera0": 1, "Camera1": 1, "Camera2": 3}
	assert made == json.loads((tmp_path / "matched" / "matched.json").read_text())


def test_nothing_to_take_out_is_copied_packet_for_packet(tmp_path):
	Camera(tmp_path, "Camera0", All(40), CPU)
	Camera(tmp_path, "Camera1", All(40), GPU)
	Aligned(tmp_path)
	text, made, said = Match(tmp_path)
	assert [c["how"] for c in made["cameras"].values()] == ["copied", "copied"] and made["triggers_left_out"] == 0
	for name in ("Camera0", "Camera1"):
		assert np.array_equal(Decode(tmp_path / name / "0.mp4"), Decode(tmp_path / "matched" / name / "0.matched.mp4"))


def test_a_camera_that_stopped_later_is_cut_without_re_encoding(tmp_path):
	Camera(tmp_path, "Camera0", All(43))
	Camera(tmp_path, "Camera1", All(40))
	Aligned(tmp_path)
	text, made, said = Match(tmp_path)
	assert [c["how"] for c in made["cameras"].values()] == ["copied", "copied"]
	assert np.array_equal(Decode(tmp_path / "Camera0" / "0.mp4")[:40], Decode(tmp_path / "matched/Camera0/0.matched.mp4"))


def test_with_b_frames_a_cut_no_packet_boundary_allows_is_re_encoded(tmp_path):
	# Each possible end of a video with B-frames: whatever way it was made, the copy ends on the right frame
	ways = set()
	for last in range(41, 46):
		root = tmp_path / str(last)
		Camera(root, "Camera0", All(46), CPU)
		Camera(root, "Camera1", All(last), GPU)
		Aligned(root)
		pts = match.Packets(segments.FfmpegExe(), str(root / "Camera0/0.mp4"))[1]
		assert np.any(np.diff(pts) < 0) # stored in another order than shown
		_, made, _ = Match(root)
		ways.add(made["cameras"]["Camera0"]["how"])
		assert Numbers(root / "matched/Camera0/0.matched.mp4") == All(last)
	assert ways == {"copied", "re-encoded"}


@pytest.mark.parametrize("extent", ["pc", "tv"])
def test_a_re_encoded_copy_keeps_the_gray_levels_and_colour_tags(tmp_path, extent):
	tags = ("-vf", "scale=out_range={},setparams=color_primaries=bt709:color_trc=iec61966-2-1".format(
		"full" if extent == "pc" else "limited"), "-color_range", extent, "-colorspace", "smpte170m", "-color_primaries",
		"bt709", "-color_trc", "iec61966-2-1")
	Camera(tmp_path, "Camera0", All(30), GPU + tags)
	Camera(tmp_path, "Camera1", All(30, 11), GPU + tags)
	Aligned(tmp_path)
	_, made, _ = Match(tmp_path)
	assert made["cameras"]["Camera0"]["how"] == "re-encoded"
	was, now = Decode(tmp_path / "Camera0/0.mp4"), Decode(tmp_path / "matched/Camera0/0.matched.mp4")
	off = np.delete(was, 10, axis=0).astype(float) - now
	assert abs(off.mean()) < 0.3 and np.sqrt((off ** 2).mean()) < 2.5
	a, b = (match.videoread.VideoInfo(str(tmp_path / p)) for p in ("Camera0/0.mp4", "matched/Camera0/0.matched.mp4"))
	assert match.Colour(a.details) == match.Colour(b.details) == (extent, "smpte170m", "bt709", "iec61966-2-1")
	assert a.fullRange == b.fullRange == (extent == "pc")


def test_frames_campy_dropped_itself_are_taken_out_too(tmp_path):
	folder = Camera(tmp_path, "Camera0", All(40, 15, 16))
	frames = np.load(folder / "frametimes.npy")
	frames[0] = All(40, 15, 16) # campy numbered the two it dropped
	np.save(folder / "frametimes.npy", frames)
	Camera(tmp_path, "Camera1", All(40))
	Aligned(tmp_path)
	Match(tmp_path)
	for name in ("Camera0", "Camera1"):
		assert Numbers(tmp_path / "matched" / name / "0.matched.mp4") == All(40, 15, 16)
	assert [int(r["frame:Camera0"]) for r in Table(tmp_path)] == All(40, 15, 16)


def test_a_pause_of_the_trigger_is_no_loss(tmp_path):
	# No camera has a frame for triggers 20 to 29, nor is it for a whole number of periods
	for name in ("Camera0", "Camera1"):
		folder = Camera(tmp_path, name, All(50, *range(20, 30)))
		for file, more in (("frametimes.npy", 0.4 / FPS), ("hosttimes.npy", int(0.4e9 / FPS))):
			a = np.load(folder / file)
			a[..., 19:] += more if a.ndim == 1 else np.array([[0], [more]])
			np.save(folder / file, a)
	summary = Aligned(tmp_path)
	assert len(summary["trigger_pauses"]) == 1
	_, made, _ = Match(tmp_path)
	assert made["triggers_left_out"] == 0 and made["frames"] == 40


# ------------------------------------------------------------------ videos in several files, and other cameras

def test_a_camera_whose_ffmpeg_was_restarted(tmp_path):
	folder = Camera(tmp_path, "Camera0", All(40), encode=False)
	Encode(folder / "0.mp4", [Picture(k) for k in range(1, 21)])
	Encode(folder / "0.part2.mp4", [Picture(k) for k in range(21, 41)])
	segments.Write(str(folder), [dict(file="0.mp4", first_frame=1, last_frame=20, frames=20, lost=0, ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", first_frame=21, last_frame=40, frames=20, lost=0, ended="recording ended")])
	Camera(tmp_path, "Camera1", All(40, 30))
	Aligned(tmp_path)
	with pytest.raises(match.MatchError, match="--only join"):
		Match(tmp_path)
	assert not (tmp_path / "matched").exists()
	post.Join(str(folder), segments.FfmpegExe())
	Match(tmp_path)
	for name in ("Camera0", "Camera1"):
		assert Numbers(tmp_path / "matched" / name / "0.matched.mp4") == All(40, 30)


def test_a_ratcam_and_an_untriggered_camera_are_left_out_and_said(tmp_path):
	for name in ("Camera0", "Camera1"):
		Camera(tmp_path, name, All(30))
	Camera(tmp_path, "Free", All(30), cameraTrigger="None")
	eye = Camera(tmp_path, "Eye", All(30), cameraMake="ratcam")
	with open(eye / "ratcam_frames.csv", "w") as f:
		f.write("frame,t_us\n" + "".join("{},{}\n".format(k, k * 50000 + 7000) for k in All(30)))
	with open(eye / "ratcam_sync.csv", "w") as f:
		f.write("pulse,t_us,host_ns\n" + "".join("{},{},{}\n".format(k, k * 50000, int(1e18 + (k - 1) * 5e7)) for k in All(30)))
	Aligned(tmp_path)
	text, made, said = Match(tmp_path)
	assert sorted(made["cameras"]) == ["Camera0", "Camera1"]
	assert "own clock" in made["cameras_not_matched"]["Eye"] and "wasn't triggered" in made["cameras_not_matched"]["Free"]
	assert "not matched: Eye, Free" in text


def test_one_camera_alone_has_nothing_to_match(tmp_path):
	Camera(tmp_path, "Camera0", All(10))
	with pytest.raises(match.NothingToMatch, match="only one camera"):
		Match(tmp_path)


# ------------------------------------------------------------------ refused

def Three(root):
	for name in ("Camera0", "Camera1", "Camera2"):
		Camera(root, name, All(30))


@pytest.mark.parametrize("change, why", [
	({"trigger_check": "unconfirmed", "trigger_check_why": "a pulse apart"}, "may not have kept to the trigger .a pulse apart"),
	({"trigger_check": "refused", "aligned": False}, "did not keep to the trigger"),
	({"start_unsure": True}, "off by one"),
	({"start_from": "assumed"}, "only assumed"),
	({"irregular_steps": 2}, "2 steps"),
	({"trigger_check": None}, "earlier campy"),
	({"irregular_steps": None}, "earlier campy"),
	({"frames": 29}, "not of this alignment.json"),
	({"last_trigger": 31}, "not of this alignment.json"),
])
def test_where_campy_align_is_unsure_nothing_is_written(tmp_path, change, why):
	Three(tmp_path)
	summary = Aligned(tmp_path)
	said = summary["cameras"]["Camera1"]
	for key, value in change.items():
		said.pop(key) if value is None else said.update({key: value})
	(tmp_path / "alignment.json").write_text(json.dumps(summary))
	with pytest.raises(match.MatchError, match="Camera1: .*" + why):
		Match(tmp_path)
	assert not (tmp_path / "matched").exists() and not (tmp_path / match.WRITING).exists()
	_, made, _ = Match(tmp_path, leave_out=["Camera1"])
	assert sorted(made["cameras"]) == ["Camera0", "Camera2"]


def test_a_slow_camera_is_refused_by_campy_aligns_own_word(tmp_path):
	# 14 of 20 frames a second for a minute: campy-align doesn't align it
	for name in ("Camera0", "Camera1"):
		Camera(tmp_path, name, All(1200), encode=False)
	folder = Camera(tmp_path, "Camera2", All(840), encode=False)
	t = np.arange(840) / 14.0
	np.save(folder / "frametimes.npy", np.array([np.arange(1, 841), t]))
	np.save(folder / "hosttimes.npy", (1e18 + t * 1e9 + 6e6).astype(np.int64))
	Aligned(tmp_path)
	with pytest.raises(match.MatchError, match="Camera2: it did not keep to the trigger"):
		Match(tmp_path)


def test_steps_off_the_beat_are_said_by_campy_align(tmp_path):
	Three(tmp_path)
	folder = tmp_path / "Camera1"
	frames = np.load(folder / "frametimes.npy")
	frames[1, 12] += 0.4 / FPS
	np.save(folder / "frametimes.npy", frames)
	assert Aligned(tmp_path)["cameras"]["Camera1"]["irregular_steps"] == 2
	with pytest.raises(match.MatchError, match="Camera1: 2 steps"):
		Match(tmp_path)


def test_files_that_are_not_of_this_alignment(tmp_path):
	Three(tmp_path)
	with pytest.raises(match.MatchError, match="no alignment.json: run campy-align"):
		Match(tmp_path)
	Aligned(tmp_path)
	frames = np.load(tmp_path / "Camera1" / "frametimes.npy")
	np.save(tmp_path / "Camera1" / "frametimes.npy", frames[:, :-1])
	with pytest.raises(match.MatchError, match="Camera1: its aligned.csv is not of these frame times"):
		Match(tmp_path)
	np.save(tmp_path / "Camera1" / "frametimes.npy", frames)
	table = (tmp_path / "Camera1" / "aligned.csv").read_text()
	(tmp_path / "Camera1" / "aligned.csv").write_text(table.replace("\n12,", "\n13,", 1))
	with pytest.raises(match.MatchError, match="Camera1: its aligned.csv is not of this frametimes.npy"):
		Match(tmp_path)
	(tmp_path / "Camera1" / "aligned.csv").write_text(table)
	Encode(tmp_path / "Camera1" / "0.mp4", [Picture(k) for k in All(29)]) # a frame short of its rows
	with pytest.raises(match.MatchError, match="Camera1: its video has 29 frames, and aligned.csv has 30 rows"):
		Match(tmp_path)
	assert not (tmp_path / "matched").exists() and not (tmp_path / match.WRITING).exists()


def test_a_camera_that_did_not_close_its_recording(tmp_path):
	Camera(tmp_path, "Camera0", All(30))
	Camera(tmp_path, "Camera1", All(30), framesWritten=None)
	Aligned(tmp_path)
	with pytest.raises(match.MatchError, match="Camera1: it did not close its recording"):
		Match(tmp_path)


def test_a_long_loss_is_refused_until_allowed(tmp_path):
	gone = range(101, 221) # 6 s of 20
	Camera(tmp_path, "Camera0", All(400))
	Camera(tmp_path, "Camera1", All(400, *gone))
	Camera(tmp_path, "Camera2", All(400))
	Aligned(tmp_path)
	with pytest.raises(match.MatchError, match=r"120 of 400 triggers \(30.0 %, 6 s\).*Camera1 lacks 120.*--max-lost 30"):
		Match(tmp_path)
	_, made, _ = Match(tmp_path, leave_out=["Camera1"])
	assert made["frames"] == 400
	_, made, _ = Match(tmp_path, max_lost=30, force=True)
	assert made["frames"] == 280
	assert Numbers(tmp_path / "matched/Camera0/0.matched.mp4") == All(400, *gone)


@pytest.mark.parametrize("case, why", [("no frame times", "Camera1: it has no frame times"), ("never opened", "Camera1: "
	"session.json names it, and it recorded nothing"), ("two frames", "Camera1: it has only 2 frames")])
def test_a_camera_that_took_no_frames_is_said(tmp_path, case, why):
	# Passed over without a word (red team, 28 December 2026)
	Camera(tmp_path, "Camera0", All(30))
	Camera(tmp_path, "Camera2", All(30))
	if case != "never opened":
		folder = Camera(tmp_path, "Camera1", All(2) if case == "two frames" else All(30))
	Aligned(tmp_path)
	if case == "no frame times":
		os.remove(folder / "frametimes.npy")
	(tmp_path / "session.json").write_text(json.dumps({"cameras": [{"name": "Camera{}".format(k)} for k in range(3)]}))
	with pytest.raises(match.MatchError, match=why):
		Match(tmp_path)
	_, made, _ = Match(tmp_path, leave_out=["Camera1"])
	assert made["cameras_not_matched"] == {"Camera1": "left out as asked (--leave-out)"}


def test_a_calibration_recording(tmp_path):
	# Its videos are in calibration_images/, and calibrat3 pairs them by frame number
	for name, triggers in (("Camera0", All(30)), ("Camera1", All(30, 11))):
		folder = Camera(tmp_path, name, triggers, video="0-calibration.mp4")
		(folder / "calibration_images").mkdir()
		os.replace(folder / "0-calibration.mp4", folder / "calibration_images" / "0-calibration.mp4")
	Aligned(tmp_path)
	Match(tmp_path)
	for name in ("Camera0", "Camera1"):
		assert Numbers(tmp_path / "matched" / name / "0-calibration.matched.mp4") == All(30, 11)


def test_names_that_could_share_a_column_and_triggers_nobody_has(tmp_path):
	Camera(tmp_path, "Top", All(30, 11, 12))
	Camera(tmp_path, "Top_video", All(30, 11, 12, 20))
	Aligned(tmp_path)
	_, made, said = Match(tmp_path)
	assert made["triggers_no_camera_has"] == 2 and made["triggers_left_out"] == 1 and "2 more had no frame in any" in said[0]
	rows = Table(tmp_path)
	assert len(rows[0]) == 7 # none lost to another of the same name
	assert [int(r["video_frame:Top"]) for r in rows] == [i for i in range(28) if i != 17]
	assert [int(r["video_frame:Top_video"]) for r in rows] == list(range(27))


# ------------------------------------------------------------------ never half a set, never the wrong frames

def test_a_picture_that_is_not_its_own_is_found(tmp_path, monkeypatch):
	# An encoder that repeats a frame and loses the next: as many frames as it should have, one wrong
	Camera(tmp_path, "Camera0", All(30))
	Camera(tmp_path, "Camera1", All(30, 11))
	Aligned(tmp_path)
	real, calls = match.Pixels.Next, []

	def next_picture(self):
		picture = real(self)
		if self.path.endswith(match.os.path.join("Camera0", "0.matched.mp4")):
			calls.append(None if picture is None else bytes(picture))
			if picture is not None and len(calls) > 1:
				return memoryview(calls[-2]) # each frame a frame late
		return picture
	monkeypatch.setattr(match.Pixels, "Next", next_picture)
	with pytest.raises(match.MatchError, match="Camera0: the copy's frame"):
		Match(tmp_path)
	assert not (tmp_path / "matched").exists() and not (tmp_path / match.WRITING).exists()


def test_stopped_or_failed_part_way_nothing_is_left(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)
	asked = []
	with pytest.raises(match.MatchError, match="stopped"):
		Match(tmp_path, stop=lambda: asked.append(1) or len(asked) > 2)
	assert not (tmp_path / "matched").exists() and not (tmp_path / match.WRITING).exists()
	free = [1e6]
	monkeypatch.setattr(match.shutil, "disk_usage", lambda p: match.shutil._ntuple_diskusage(1, 1, free[0]))
	with pytest.raises(match.MatchError, match="not enough free space"):
		Match(tmp_path)
	# Room at first, and then less than what a recording on the same disk needs
	free[0] = 1e12
	monkeypatch.setattr(match, "LOOK_EVERY_S", 0)

	def log(text):
		if text.startswith("Camera0: "):
			free[0] = 2.9e9
	with pytest.raises(match.MatchError, match="less than 3 GB free: nothing kept"):
		match.Run(str(tmp_path), log=log)
	assert not (tmp_path / "matched").exists() and not (tmp_path / match.WRITING).exists()


def test_copies_made_without_re_encoding_leave_3_gb_free_too(tmp_path, monkeypatch):
	# A recording writes to the same disk meanwhile: room for only half of the last copy is left above the 3 GB (red team, 30
	# December 2026)
	Three(tmp_path)
	Aligned(tmp_path)
	videos, written = [os.path.getsize(tmp_path / "Camera{}".format(k) / "0.mp4") for k in range(3)], [0]

	def Used():
		return sum(p.stat().st_size for p in tmp_path.rglob("*") if p.is_file())
	size = Used() + match.KEEP_FREE_BYTES + sum(videos) + 10 ** 6

	def Free():
		return size - Used() - written[0]
	monkeypatch.setattr(match.shutil, "disk_usage", lambda p: match.shutil._ntuple_diskusage(size, size - Free(), Free()))

	def log(text):
		if text.startswith("Camera1: "):
			written[0] += Free() - match.KEEP_FREE_BYTES - videos[2] // 2
	with pytest.raises(match.MatchError, match="less than 3 GB free: nothing kept"):
		match.Run(str(tmp_path), log=log)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json"]


def test_a_disk_that_fills_while_ffmpeg_copies_a_video_stops_it(tmp_path, monkeypatch):
	# An hour's video takes minutes to copy. Here ffmpeg has written a third of it when a recording has filled the rest
	Three(tmp_path)
	Aligned(tmp_path)
	free, real, started = [1e12], subprocess.Popen, []
	size = os.path.getsize(tmp_path / "Camera0" / "0.mp4")

	def popen(command, **k):
		if "+faststart" not in command:
			return real(command, **k)
		free[0] = match.KEEP_FREE_BYTES + size // 2
		started.append(real([sys.executable, "-c", "import sys, time\nwith open(sys.argv[1], 'wb') as f:\n\tf.write(bytes({}))\n"
			"time.sleep(20)".format(size // 3), command[-1]], **k))
		return started[-1]
	monkeypatch.setattr(match.shutil, "disk_usage", lambda p: match.shutil._ntuple_diskusage(1, 1, free[0]))
	monkeypatch.setattr(match.subprocess, "Popen", popen)
	monkeypatch.setattr(match, "LOOK_EVERY_S", 0.05)
	with pytest.raises(match.MatchError, match="less than 3 GB free: nothing kept"):
		Match(tmp_path)
	assert len(started) == 1 and started[0].poll() is not None # ended, and not re-encoded in its place
	assert not (tmp_path / "matched").exists() and not (tmp_path / match.WRITING).exists()


@pytest.mark.parametrize("reading", ["the recorded video", "the copy's packets", "the copy's times"])
def test_the_disk_is_looked_at_while_a_whole_video_is_read_too(tmp_path, monkeypatch, reading):
	# That takes minutes for a long one, and a recording can fill the disk meanwhile (red team, 1 January 2027)
	Three(tmp_path)
	Aligned(tmp_path)
	free, real, started = [1e12], subprocess.Popen, []
	path = os.path.join("Camera1", "0.mp4" if reading == "the recorded video" else "0.matched.mp4")

	def popen(command, **k):
		if not any(str(c).endswith(path) for c in command) or ("framecrc" if "times" in reading else "framemd5") not in command:
			return real(command, **k)
		free[0] = 2.9e9
		started.append(real([sys.executable, "-c", "import time; time.sleep(20)", *command[1:]], **k))
		return started[-1]
	monkeypatch.setattr(match.shutil, "disk_usage", lambda p: match.shutil._ntuple_diskusage(1, 1, free[0]))
	monkeypatch.setattr(match.subprocess, "Popen", popen)
	monkeypatch.setattr(match, "LOOK_EVERY_S", 0.05)
	with pytest.raises(match.MatchError, match="less than 3 GB free: nothing kept"):
		Match(tmp_path)
	assert len(started) == 1 and started[0].wait(10) != 0 # at once: ended before its read was done
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json"]


def test_what_ffmpeg_has_written_already_is_not_asked_for_again(tmp_path, monkeypatch):
	# Two thirds of the first copy are there, and room for half of it is left: enough
	Three(tmp_path)
	Aligned(tmp_path)
	real, looks = subprocess.Popen, []
	size = os.path.getsize(tmp_path / "Camera0" / "0.mp4")

	go = tmp_path / "go"

	def popen(command, **k): # it writes two thirds, and waits with the rest until the disk was looked at twice
		if "+faststart" not in command or looks:
			return real(command, **k)
		looks.append(0)
		return real([sys.executable, "-c", "import os, subprocess, sys, time\nwith open(sys.argv[-1], 'wb') as f:\n\tf.write(bytes({}))\n"
			"for _ in range(2000):\n\tif not os.path.exists(sys.argv[1]):\n\t\ttime.sleep(0.01)\n"
			"sys.exit(subprocess.call(sys.argv[2:]))".format(size * 2 // 3),
			str(go), *command], **k)

	def usage(path):
		there = tmp_path / match.WRITING / "Camera0" / "0.matched.mp4"
		if looks and looks[0] < 2 and there.exists() and there.stat().st_size >= size * 2 // 3: # at those two looks only
			looks[0] += 1
			if looks[0] == 2:
				go.touch()
			return match.shutil._ntuple_diskusage(1, 1, match.KEEP_FREE_BYTES + size // 2)
		return match.shutil._ntuple_diskusage(1, 1, 1e12)
	monkeypatch.setattr(match.shutil, "disk_usage", usage)
	monkeypatch.setattr(match.subprocess, "Popen", popen)
	monkeypatch.setattr(match, "LOOK_EVERY_S", 0.05)
	Match(tmp_path)
	assert looks == [2] and Numbers(tmp_path / "matched" / "Camera0" / "0.matched.mp4") == All(30)


def test_a_video_that_is_re_encoded_may_get_larger_and_room_is_asked_for_that(tmp_path, monkeypatch):
	Camera(tmp_path, "Camera0", All(30))
	Camera(tmp_path, "Camera1", All(30, 11))
	Aligned(tmp_path)
	size = sum(os.path.getsize(tmp_path / name / "0.mp4") for name in ("Camera0", "Camera1"))
	monkeypatch.setattr(match.shutil, "disk_usage", lambda p: match.shutil._ntuple_diskusage(1, 1, match.KEEP_FREE_BYTES + size * 1.3))
	with pytest.raises(match.MatchError, match="not enough free space"):
		Match(tmp_path)


def test_what_a_killed_run_left_does_not_keep_the_next_one_out_of_the_disk(tmp_path, monkeypatch):
	# Measured before it was removed, 5 GB of a killed run's copies kept every later run out (red team, 30 December 2026)
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	proc = subprocess.Popen([sys.executable, "-c", "pass"])
	proc.wait()
	left, replaced = tmp_path / match.WRITING, tmp_path / match.REPLACED
	for folder in (left, replaced):
		(folder / "Camera0").mkdir(parents=True)
		(folder / "Camera0" / "0.matched.mp4").write_bytes(b"half")
	(left / match.OWNER).write_text(json.dumps({"host": match.platform.node(), "pid": proc.pid, "started": 1.0}))
	(replaced / "matched.json").write_text(json.dumps({"cameras": {"Camera0": {"file": "Camera0/0.matched.mp4"}}}))

	def usage(path):
		stays = any(p.read_bytes() == b"half" for p in tmp_path.rglob("0.matched.mp4"))
		return match.shutil._ntuple_diskusage(1, 1, 2e9 if stays else 7e9)
	monkeypatch.setattr(match.shutil, "disk_usage", usage)
	Match(tmp_path, force=True)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]


def test_made_again_only_when_asked(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	first = os.stat(tmp_path / "matched/Camera0/0.matched.mp4").st_mtime_ns
	assert Match(tmp_path)[0].startswith("matched already")
	assert os.stat(tmp_path / "matched/Camera0/0.matched.mp4").st_mtime_ns == first
	with pytest.raises(match.MatchError, match="--force"):
		Match(tmp_path, leave_out=["Camera2"])
	Match(tmp_path, leave_out=["Camera2"], force=True)
	assert sorted(p.name for p in (tmp_path / "matched").iterdir()) == ["Camera0", "Camera1", "frames.csv", "matched.json"]


def test_a_new_alignment_with_as_many_frames_is_not_taken_for_the_old_one(tmp_path):
	# The same video, frame count and first and last trigger, but campy-align now puts the miss elsewhere
	Three(tmp_path)
	folder = Camera(tmp_path, "Camera3", All(30, 11))
	Aligned(tmp_path)
	Match(tmp_path)
	t = np.array([(k - 1) / FPS for k in All(30, 21)])
	np.save(folder / "frametimes.npy", np.array([np.arange(1, 30), t]))
	Aligned(tmp_path)
	with pytest.raises(match.MatchError, match="--force"):
		Match(tmp_path)
	assert [int(r["trigger"]) for r in Table(tmp_path)] == All(30, 11)
	Match(tmp_path, force=True)
	assert [int(r["trigger"]) for r in Table(tmp_path)] == All(30, 21)


@pytest.mark.parametrize("refused", ["matched", "matched.being-written"])
def test_a_set_that_can_not_be_replaced_stays_whole(tmp_path, monkeypatch, refused):
	# Windows refuses to rename a folder while a program has a file in it open
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	whole = {str(p.relative_to(tmp_path)): p.read_bytes() for p in (tmp_path / "matched").rglob("*") if p.is_file()}
	real = os.replace

	def replace(src, dst):
		if os.path.basename(src) == refused:
			raise PermissionError(13, "in use", str(src))
		real(src, dst)
	monkeypatch.setattr(post.os, "replace", replace)
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	with pytest.raises(match.MatchError, match="PermissionError"):
		Match(tmp_path, leave_out=["Camera2"], force=True)
	assert {str(p.relative_to(tmp_path)): p.read_bytes() for p in (tmp_path / "matched").rglob("*") if p.is_file()} == whole
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]


def test_an_earlier_recordings_alignment_is_never_used_for_this_one(tmp_path):
	# sessionFolder: false records into the same folder again once the first recording's files are moved away, and campy-align's
	# can stay behind. Both number their frames 1 to 60; in the second, Camera1 missed a trigger. The
	# steps after a recording align it again first, though post.json says the earlier one's align is done (red team, 28
	# December 2026)
	for name in ("Camera0", "Camera1"):
		Camera(tmp_path, name, All(60))
	assert post.Run(str(tmp_path), {}, only=["align"], keep_awake=False)["align"][0] == "done"
	for name, triggers in (("Camera0", All(60)), ("Camera1", All(61, 21))):
		old = tmp_path / (name + "-old")
		os.rename(tmp_path / name, old)
		Camera(tmp_path, name, triggers)
		if name == "Camera0": # (a recording's frame times are never those of another to the nanosecond)
			np.save(tmp_path / name / "hosttimes.npy", np.load(tmp_path / name / "hosttimes.npy") + 12345)
		shutil.copy(old / "aligned.csv", tmp_path / name)
		shutil.rmtree(old)
	with pytest.raises(match.MatchError, match="Camera0: its aligned.csv is not of these frame times"):
		Match(tmp_path)
	results = post.Run(str(tmp_path), {"match": True}, only=["align", "match"], keep_awake=False)
	assert not results["align"][1].startswith("done already") and results["match"][0] == "done"
	for name in ("Camera0", "Camera1"):
		assert Numbers(tmp_path / "matched" / name / "0.matched.mp4") == All(60, 21)


@pytest.mark.parametrize("how", ["campy-match", "campy-session post"])
def test_files_saved_beside_the_copies_are_never_removed(tmp_path, how):
	# The docs have the user open matched/ in LUC3D, so a project can be saved there (red team, 28 December 2026)
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	(tmp_path / "matched" / "labels.slp").write_bytes(b"a week of labels")
	(tmp_path / "matched" / ".DS_Store").write_bytes(b"Finder's") # not in the way
	if how == "campy-match":
		with pytest.raises(match.MatchError, match="didn't make .labels.slp.*move them"):
			Match(tmp_path, force=True)
	else:
		results = post.Run(str(tmp_path), {"match": True}, only=["match"], force=True, keep_awake=False)
		assert results["match"][0] == "failed" and "labels.slp" in results["match"][1]
	assert (tmp_path / "matched" / "labels.slp").read_bytes() == b"a week of labels"
	os.remove(tmp_path / "matched" / "labels.slp")
	Match(tmp_path, force=True)


def test_a_file_saved_beside_the_copies_while_new_ones_are_made(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)

	def log(text):
		if text.startswith("Camera2: "):
			(tmp_path / "matched" / "labels.slp").write_bytes(b"labels")
	with pytest.raises(match.MatchError, match="labels.slp"):
		match.Run(str(tmp_path), log=log, force=True)
	assert (tmp_path / "matched" / "labels.slp").read_bytes() == b"labels" and not (tmp_path / match.WRITING).exists()


def Saves(monkeypatch, name, at, folder):
	"""
	Another program saves name in folder as campy-match renames its folder at. Before: Windows refuses to rename a folder with an
	open file in it, post.ReplaceRetry tries for 5 s, and by then the file is saved.
	"""
	real, saved = os.replace, []

	def replace(src, dst):
		if os.path.basename(src) == at and not saved:
			saved.append(src)
			(folder / name).write_bytes(b"a week of labels")
			if os.path.basename(src) == folder.name:
				raise PermissionError(13, "in use", str(src))
		real(src, dst)
	monkeypatch.setattr(post.os, "replace", replace)
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	return saved


def test_a_file_saved_beside_the_copies_as_they_are_replaced_stops_it(tmp_path, monkeypatch):
	# Saved after the last look, it was deleted with the earlier copies (red team, 30 December 2026)
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	before = {p: p.read_bytes() for p in (tmp_path / "matched").rglob("*") if p.is_file()}
	assert Saves(monkeypatch, "labels.slp", "matched", tmp_path / "matched") == []
	with pytest.raises(match.MatchError, match="didn't make .labels.slp"):
		Match(tmp_path, force=True)
	assert (tmp_path / "matched" / "labels.slp").read_bytes() == b"a week of labels"
	assert {p: p.read_bytes() for p in before} == before
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]


def test_a_file_saved_in_the_earlier_copies_once_they_are_moved_aside_is_kept_and_said(tmp_path, monkeypatch):
	# By a program that has that folder open (it goes along with it)
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	aside = tmp_path / match.REPLACED
	Saves(monkeypatch, "labels.slp", match.WRITING, aside)
	for run in range(2): # the second run clears what was left: not that file
		text, _, said = Match(tmp_path, force=True)
		assert sorted(p.name for p in aside.iterdir()) == ["labels.slp"]
		assert (aside / "labels.slp").read_bytes() == b"a week of labels"
		assert any("labels.slp" in s and "kept there" in s and str(aside) in s for s in said)
		assert ("labels.slp" in text) == (run == 0)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched", match.REPLACED]
	assert Numbers(tmp_path / "matched" / "Camera2" / "0.matched.mp4") == All(30)


def test_a_folder_that_gets_the_name_while_the_copies_are_made_is_not_removed(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)

	def log(text):
		if text.startswith("Camera2: "):
			(tmp_path / "matched").mkdir()
			(tmp_path / "matched" / "notes.txt").write_text("mine")
	with pytest.raises(match.MatchError):
		match.Run(str(tmp_path), log=log)
	assert (tmp_path / "matched" / "notes.txt").read_text() == "mine" and not (tmp_path / match.WRITING).exists()


@pytest.mark.parametrize("when", ["before", "as the copies are replaced"])
def test_a_table_that_a_person_wrote_into_is_never_deleted(tmp_path, monkeypatch, when):
	# frames.csv has a row for each frame: the natural place for a column of scored behaviour. It went by its name alone (red
	# team, 1 January 2027)
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	table = tmp_path / "matched" / "frames.csv"
	scored = b"".join(line + b",grooming\r\n" for line in table.read_bytes().splitlines())
	if when == "before":
		table.write_bytes(scored)
		with pytest.raises(match.MatchError, match="didn't make .frames.csv .changed since"):
			Match(tmp_path, force=True)
		assert table.read_bytes() == scored
		return
	real = os.replace

	def replace(src, dst):
		if os.path.basename(src) == match.WRITING:
			(tmp_path / match.REPLACED / "frames.csv").write_bytes(scored)
		real(src, dst)
	monkeypatch.setattr(post.os, "replace", replace)
	text, _, said = Match(tmp_path, force=True)
	assert (tmp_path / match.REPLACED / "frames.csv").read_bytes() == scored
	assert "frames.csv (changed since" in text and any("kept there" in s for s in said)


@pytest.mark.skipif(sys.platform == "win32" or getattr(os, "geteuid", lambda: 0)() == 0, reason="a folder it can't list")
@pytest.mark.parametrize("what", ["a private folder", "a link"])
def test_what_cannot_be_looked_into_beside_the_copies_stops_it(tmp_path, what):
	Three(tmp_path / "rec")
	Aligned(tmp_path / "rec")
	Match(tmp_path / "rec")
	labels = tmp_path / "labels"
	labels.mkdir()
	(labels / "project.slp").write_bytes(b"a week of labels")
	there = tmp_path / "rec" / "matched" / "labels"
	if what == "a link":
		there.symlink_to(labels)
	else:
		labels.rename(there)
		there.chmod(0)
	try:
		with pytest.raises(match.MatchError, match="didn't make .labels."):
			Match(tmp_path / "rec", force=True)
	finally:
		there.chmod(0o755)
	assert (there / "project.slp").read_bytes() == b"a week of labels"


@pytest.mark.parametrize("what", ["the whole folder", "one copy"])
def test_what_gets_the_name_is_the_set_this_run_made(tmp_path, what):
	# A recording on a share: at a second computer campy-match says that matched.being-written is there, and to delete it if
	# none is running, as none seems to there; and it is begun again. The first then named the second's empty folder matched, and
	# said that all was well (red team, 1 January 2027)
	root, second = tmp_path / "rec", []
	Three(root)
	Aligned(root)

	def log(text):
		if text.startswith("Camera2: "): # its last copy is made
			if what == "one copy":
				return os.remove(root / match.WRITING / "Camera0" / "0.matched.mp4")
			shutil.rmtree(root / match.WRITING)
			second.append(subprocess.Popen([sys.executable, "-c", SECOND, str(root), "0"], stdin=subprocess.PIPE,
				stdout=subprocess.PIPE, text=True, env=dict(os.environ, PYTHONPATH=REPO, CAMPY_STATUS_DIR=str(tmp_path / "second"))))
			assert second[0].stdout.readline() == "writing\n"
	try:
		with pytest.raises(match.MatchError, match="isn't the folder this run made" if what == "the whole folder" else
				"Camera0/0.matched.mp4 was deleted"):
			match.Run(str(root), log=log)
		assert not (root / "matched").exists()
		assert (root / match.WRITING / match.OWNER).exists() == (what == "the whole folder") # the other's is left alone
	finally:
		for p in second:
			p.communicate("\n\n", timeout=60)


@pytest.mark.parametrize("since", ["deleted", "another run's", "another run's, and one of this run's copies got in"])
def test_a_run_whose_folder_was_taken_away_writes_nothing_more(tmp_path, since):
	# It made the folder again, or put its copies among the other's; and that one named them matched with its own (red team, 1
	# January 2027)
	Three(tmp_path)
	Aligned(tmp_path)
	writing = tmp_path / match.WRITING

	def log(text):
		if text.startswith("Camera1: "):
			shutil.rmtree(writing)
			if since != "deleted": # by a campy-match at another computer, with two of the cameras
				writing.mkdir()
				(writing / match.OWNER).write_text(json.dumps({"host": "another"}))
	with pytest.raises(match.MatchError, match="isn't the folder this run made any more"):
		match.Run(str(tmp_path), log=log)
	assert writing.exists() == (since != "deleted")
	if since == "deleted":
		return
	assert sorted(p.name for p in writing.iterdir()) == [match.OWNER]
	if since.endswith("got in"):
		shutil.rmtree(writing)

		def late(text):
			if text.startswith("Camera1: "):
				(writing / "Camera2").mkdir()
				(writing / "Camera2" / "0.matched.mp4").write_bytes(b"another run's")
		with pytest.raises(match.MatchError, match="didn't make .Camera2/0.matched.mp4"):
			match.Run(str(tmp_path), leave_out=["Camera2"], log=late)
		assert not (tmp_path / "matched").exists()


def test_a_folder_that_cannot_be_read_for_a_moment_is_still_this_runs(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)
	real, refused = match.strictjson.load, []

	def load(f, **k):
		if os.path.basename(str(getattr(f, "name", ""))) == match.OWNER and len(refused) < 3:
			refused.append(1)
			raise PermissionError(13, "in use")
		return real(f, **k)
	monkeypatch.setattr(match.strictjson, "load", load)
	monkeypatch.setattr(match.time, "sleep", lambda s: None)
	Match(tmp_path)
	assert len(refused) == 3


def test_the_table_of_a_set_that_does_not_say_what_it_was_stops_it(tmp_path):
	# One made on dev between 29 December 2026 and 2 January 2027: whether somebody wrote into it isn't known
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	path = tmp_path / "matched" / "matched.json"
	made = json.loads(path.read_text())
	del made["frames_csv_sha256"]
	path.write_text(json.dumps(made))
	with pytest.raises(match.MatchError, match="didn't make .frames.csv"):
		Match(tmp_path, force=True)


def test_a_disk_that_is_full_as_it_begins_leaves_nothing_behind(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)

	def full(content, f, **k):
		if isinstance(content, dict) and "run" in content:
			raise OSError(28, "No space left on device")
		return dump(content, f, **k)
	dump = match.strictjson.dump
	with monkeypatch.context() as m:
		m.setattr(match.strictjson, "dump", full)
		with pytest.raises(match.MatchError, match="No space left"):
			Match(tmp_path)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json"]
	Match(tmp_path)


def test_something_else_called_matched_as_the_copies_are_replaced_is_said_with_where_they_are(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	real = os.replace

	def replace(src, dst):
		if os.path.basename(src) == match.WRITING:
			(tmp_path / "matched").mkdir()
			(tmp_path / "matched" / "notes.txt").write_text("mine")
			raise OSError(39, "Directory not empty", str(dst))
		real(src, dst)
	monkeypatch.setattr(post.os, "replace", replace)
	with pytest.raises(match.MatchError, match="they are in .*" + re.escape(match.REPLACED)):
		Match(tmp_path, force=True)
	assert (tmp_path / match.REPLACED / "Camera0" / "0.matched.mp4").exists() and (tmp_path / "matched" / "notes.txt").exists()


@pytest.mark.parametrize("words", ["No space left on device", "Disk quota exceeded"])
def test_no_room_by_ffmpegs_own_word_is_that_and_no_reason_to_re_encode(tmp_path, monkeypatch, words):
	# A quota, say, which the disk's free space doesn't show
	Three(tmp_path)
	Aligned(tmp_path)
	real = subprocess.Popen

	def popen(command, **k):
		if "+faststart" in command:
			command = [sys.executable, "-c", "import sys; sys.exit('av_interleaved_write_frame(): {}')".format(words)]
		return real(command, **k)
	monkeypatch.setattr(match.subprocess, "Popen", popen)
	said = []
	with pytest.raises(match.NoRoom, match=words):
		match.Run(str(tmp_path), log=said.append)
	assert not any("re-encoding" in s for s in said)


def test_every_ffmpeg_is_started_by_the_thread_that_called(tmp_path, monkeypatch):
	# One started in another waited for good, when a Ctrl-C had come just as the main thread started one (red team)
	import threading
	Three(tmp_path)
	Camera(tmp_path, "Camera3", All(30, 11))
	Aligned(tmp_path)
	real, threads = subprocess.Popen, set()

	def popen(*a, **k):
		threads.add(threading.current_thread())
		return real(*a, **k)
	monkeypatch.setattr(subprocess, "Popen", popen)
	Match(tmp_path)
	assert threads == {threading.current_thread()}


def test_ctrl_c_as_the_new_copies_wait_for_their_name_keeps_the_earlier_set(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	real = os.replace

	def replace(src, dst):
		if os.path.basename(src) == match.WRITING:
			raise KeyboardInterrupt
		real(src, dst)
	with monkeypatch.context() as m:
		m.setattr(post.os, "replace", replace)
		with pytest.raises(KeyboardInterrupt):
			Match(tmp_path, force=True)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]
	assert Numbers(tmp_path / "matched" / "Camera2" / "0.matched.mp4") == All(30)


def test_a_run_killed_between_the_two_renames_is_finished_by_the_next_one(tmp_path, monkeypatch):
	# The earlier set is moved aside, and the new one hasn't its name yet. Until another set is there, that one isn't removed
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	os.rename(tmp_path / "matched", tmp_path / match.REPLACED)
	with pytest.raises(match.MatchError, match="stopped"):
		Match(tmp_path, stop=lambda: True)
	assert (tmp_path / match.REPLACED / "Camera0" / "0.matched.mp4").exists()
	Match(tmp_path)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]


def test_a_lock_that_cannot_be_written_is_let_go(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)

	def full(self):
		raise OSError(28, "No space left on device")
	with monkeypatch.context() as m:
		m.setattr(post.CopyLock, "_Write", full)
		with pytest.raises(match.MatchError, match="No space left"):
			Match(tmp_path)
	Match(tmp_path)


# A second campy-match, in a process of its own, that this test's first one starts and lets go on. argv: the recording; a
# number of seconds by which the computer's clock was set since the first began: Linux works out when a process started from the
# time the computer did, which moves with the clock, so psutil says another start for it than it said itself; whether to wait
# once it has judged a killed run's folder
SECOND = """
import os, sys
import psutil
from campy import match, post
real, start, held = os.replace, psutil.Process.create_time, []
psutil.Process.create_time = lambda self: start(self) + float(sys.argv[2])
def replace(src, dst):
	if sys.argv[3:] and os.path.basename(str(src)) == match.WRITING and not held:
		held.append(1)
		print("judged it dead", flush=True)
		sys.stdin.readline()
	real(src, dst)
os.replace = replace
def stop(): # asked once it has the folder: it is at work until the test says so
	print("writing", flush=True)
	sys.stdin.readline()
	return True
try:
	match.Run(sys.argv[1], log=lambda *a: None, stop=stop)
except match.MatchError as e:
	print("refused: {}".format(e), flush=True)
"""


def Second(root, *args):
	return subprocess.Popen([sys.executable, "-c", SECOND, str(root), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
		text=True, env=dict(os.environ, PYTHONPATH=REPO))


def test_a_clock_set_during_a_run_does_not_let_a_second_one_take_its_folder(tmp_path):
	# The second took the first for dead, and the first named the half that it had written since matched, and said that all
	# was well (red team, 30 December 2026)
	Three(tmp_path)
	Aligned(tmp_path)
	second, said = [], []

	def log(text):
		if text.startswith("Camera1: "): # two of the three copies are made
			second.append(Second(tmp_path, "60"))
			said.append(second[0].stdout.readline())
	try:
		match.Run(str(tmp_path), log=log)
	finally:
		for p in second:
			p.communicate("\n\n", timeout=60)
	assert said == ["refused: another campy-match is making them now (process {})\n".format(os.getpid())]
	for name in ("Camera0", "Camera1", "Camera2"):
		assert Numbers(tmp_path / "matched" / name / "0.matched.mp4") == All(30)


def test_two_runs_that_take_over_what_a_killed_one_left(tmp_path):
	# Both found it dead; the slower then moved the faster one's new folder away
	Three(tmp_path)
	Aligned(tmp_path)
	proc = subprocess.Popen([sys.executable, "-c", "pass"])
	proc.wait()
	left = tmp_path / match.WRITING
	left.mkdir()
	(left / match.OWNER).write_text(json.dumps({"host": match.platform.node(), "pid": proc.pid, "started": 1.0}))
	slower = Second(tmp_path, "0", "waits")
	assert slower.stdout.readline() == "judged it dead\n"
	try:
		with pytest.raises(match.MatchError, match="another campy-match is making them now"):
			Match(tmp_path)
		slower.stdin.write("\n")
		slower.stdin.flush()
		assert slower.stdout.readline() == "writing\n"
	finally:
		slower.communicate("\n\n", timeout=60)
	Match(tmp_path)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]


def test_another_users_run_on_this_computer_is_left_alone(tmp_path, monkeypatch):
	# Their lock is in their own folder, where this one doesn't see it: then a process of that number is enough to refuse
	Three(tmp_path)
	Aligned(tmp_path)
	said = []

	def log(text):
		if text.startswith("Camera1: "):
			with monkeypatch.context() as m:
				m.setenv("CAMPY_STATUS_DIR", str(tmp_path.parent / "another user's"))
				with pytest.raises(match.MatchError) as e:
					Match(tmp_path)
			said.append(str(e.value))
	match.Run(str(tmp_path), log=log)
	assert "(process {})".format(os.getpid()) in said[0] and "delete " in said[0]
	assert sorted(os.listdir(tmp_path / "matched")) == ["Camera0", "Camera1", "Camera2", "frames.csv", "matched.json"]


def test_a_second_run_leaves_the_first_ones_copies_alone(tmp_path):
	# Red team, 28 December 2026: a second run, stopped, took the first one's finished copies away, and the first named
	# what was left matched
	Three(tmp_path)
	Aligned(tmp_path)
	second = []

	def log(text):
		if text.startswith("Camera1: "):
			with pytest.raises(match.MatchError) as e:
				match.Run(str(tmp_path), log=lambda *a: None, stop=lambda: True)
			second.append(str(e.value))
	match.Run(str(tmp_path), log=log)
	assert "another campy-match is making them now (process {})".format(os.getpid()) in second[0]
	for name in ("Camera0", "Camera1", "Camera2"):
		assert Numbers(tmp_path / "matched" / name / "0.matched.mp4") == All(30)
	assert sorted(os.listdir(tmp_path / "matched")) == ["Camera0", "Camera1", "Camera2", "frames.csv", "matched.json"]


@pytest.mark.parametrize("who, refused", [("a killed run", None), ("another computer", "on another computer"),
	("nobody known", "delete that folder"), ("a number used again", None), ("a number used again since the lock", None)])
def test_what_a_stopped_run_left(tmp_path, who, refused):
	Three(tmp_path)
	Aligned(tmp_path)
	left = tmp_path / match.WRITING
	(left / "Camera7").mkdir(parents=True)
	(left / "Camera7" / "0.matched.mp4").write_bytes(b"half a copy")
	proc = subprocess.Popen([sys.executable, "-c", "pass"])
	proc.wait()
	owner = {"host": match.platform.node(), "pid": proc.pid, "started": 1.0}
	if who == "another computer":
		owner["host"] = "another"
	if who.startswith("a number used again"):
		owner["pid"] = os.getpid()
	if who.endswith("the lock"): # as campy-match writes it since 1 January 2027: what it held is free, so that run has ended
		owner.update(lock=post.CopyLockPath(str(tmp_path)) + ".match", started=match.psutil.Process().create_time())
	if who != "nobody known":
		(left / match.OWNER).write_text(json.dumps(owner))
	if refused:
		with pytest.raises(match.MatchError, match=refused):
			Match(tmp_path)
		assert (left / "Camera7" / "0.matched.mp4").exists() and not (tmp_path / "matched").exists()
	else:
		Match(tmp_path)
		assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]
		assert not (tmp_path / "matched" / "Camera7").exists()


def test_a_copy_that_is_gone_is_not_matched_already(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	os.remove(tmp_path / "matched/Camera1/0.matched.mp4")
	with pytest.raises(match.MatchError, match="lacks a copy: --force"):
		Match(tmp_path)
	Match(tmp_path, force=True)
	assert (tmp_path / "matched/Camera1/0.matched.mp4").exists()


def test_a_copy_that_is_longer_than_it_was_made_is_not_whole(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	with open(tmp_path / "matched/Camera1/0.matched.mp4", "ab") as f:
		f.write(b"more")
	with pytest.raises(match.MatchError, match="lacks a copy: --force"):
		Match(tmp_path)


def test_what_macos_and_windows_leave_there_by_themselves_stops_nothing(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	for name in (".DS_Store", "Camera0/._0.matched.mp4", "Camera1/Thumbs.db", "desktop.ini"):
		(tmp_path / "matched" / name).write_bytes(b"a picture of it")
	Match(tmp_path, force=True)
	assert sorted(os.listdir(tmp_path)) == ["Camera0", "Camera1", "Camera2", "alignment.json", "matched"]
	assert sorted(os.listdir(tmp_path / "matched")) == ["Camera0", "Camera1", "Camera2", "frames.csv", "matched.json"]


def test_copies_that_cannot_be_removed_yet_are_still_known_for_ours_later(tmp_path, monkeypatch):
	# A program plays one of them (Windows): matched.json stays with it, as it says which are campy-match's
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	real, aside = os.remove, tmp_path / match.REPLACED

	def remove(path, **k):
		if str(path) == str(aside / "Camera1" / "0.matched.mp4"):
			raise PermissionError(13, "in use", str(path))
		real(path, **k)
	with monkeypatch.context() as m:
		m.setattr(os, "remove", remove)
		_, _, said = Match(tmp_path, force=True)
	assert any("delete it by hand" in s for s in said)
	assert sorted(p.relative_to(aside).as_posix() for p in aside.rglob("*") if p.is_file()) == ["Camera1/0.matched.mp4", "matched.json"]
	Match(tmp_path, force=True)
	assert not aside.exists()


def test_what_a_person_put_into_a_stopped_runs_folders_is_kept(tmp_path):
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	proc = subprocess.Popen([sys.executable, "-c", "pass"])
	proc.wait()
	left, replaced = tmp_path / match.WRITING, tmp_path / match.REPLACED
	(left / "Camera0").mkdir(parents=True)
	(left / match.OWNER).write_text(json.dumps({"host": match.platform.node(), "pid": proc.pid, "started": 1.0}))
	(left / "Camera0" / "0.matched.mp4").write_bytes(b"half a copy")
	(left / "clip.matched.mp4").write_bytes(b"a person's, cut from a copy")
	replaced.mkdir()
	(replaced / "frames.csv").write_bytes(b"scored") # its matched.json went last, so this isn't campy-match's
	Match(tmp_path, force=True)
	aside = tmp_path / (match.WRITING + ".left")
	assert [p.name for p in aside.rglob("*")] == ["clip.matched.mp4"] and [p.name for p in replaced.rglob("*")] == ["frames.csv"]


def test_a_stop_as_the_encoder_finishes_its_file_ends_it(tmp_path, monkeypatch):
	# It moves the whole file once more then: a minute or more for a long one
	Camera(tmp_path, "Camera0", All(30))
	Camera(tmp_path, "Camera1", All(30, 11))
	Aligned(tmp_path)
	real, read, encoders = subprocess.Popen, tmp_path / "all read", []

	def popen(command, **k):
		if "pipe:0" not in command:
			return real(command, **k)
		encoders.append(real([sys.executable, "-c", "import sys, time\nsys.stdin.buffer.read()\nopen(sys.argv[1], 'w').close()\n"
			"time.sleep(20)", str(read)], **k))
		return encoders[-1]
	monkeypatch.setattr(match.subprocess, "Popen", popen)
	monkeypatch.setattr(match, "LOOK_EVERY_S", 0.05)
	with pytest.raises(match.Stopped):
		Match(tmp_path, stop=read.exists)
	assert [p.returncode != 0 for p in encoders] == [True]


def test_a_disk_that_fails_is_no_verdict_on_the_recording(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)

	def failed(*a):
		raise OSError(5, "Input/output error")
	monkeypatch.setattr(match, "WriteFrames", failed)
	with pytest.raises(match.NotNow, match="Input/output error"):
		Match(tmp_path)


def test_a_process_that_cannot_be_looked_at_is_not_taken_for_ended(tmp_path, monkeypatch):
	Three(tmp_path)
	Aligned(tmp_path)
	left = tmp_path / match.WRITING
	left.mkdir()
	(left / match.OWNER).write_text(json.dumps({"host": match.platform.node(), "pid": os.getpid(), "started": 1.0}))

	def denied(self):
		raise match.psutil.AccessDenied(self.pid)
	with monkeypatch.context() as m:
		m.setattr(match.psutil.Process, "create_time", denied)
		with pytest.raises(match.MatchError, match="another campy-match is making them now"):
			Match(tmp_path)
	assert (left / match.OWNER).exists()


def test_a_folder_of_that_name_that_is_not_ours_is_never_touched(tmp_path):
	Three(tmp_path)
	Camera(tmp_path, "matched", All(30)) # a camera of that name
	Aligned(tmp_path)
	before = Files(tmp_path), (tmp_path / "matched" / "0.mp4").read_bytes()
	with pytest.raises(match.MatchError, match="not touched"):
		Match(tmp_path, force=True)
	assert (Files(tmp_path), (tmp_path / "matched" / "0.mp4").read_bytes()) == before


def test_the_command(tmp_path, capsys):
	Three(tmp_path)
	assert match.Main([str(tmp_path)]) == 1 and "run campy-align" in capsys.readouterr().err
	Aligned(tmp_path)
	assert match.Main([str(tmp_path), "--leave-out", "Camera9"]) == 1 and "no camera Camera9" in capsys.readouterr().err
	assert match.Main([str(tmp_path)]) == 0 and "frame i the same trigger in all" in capsys.readouterr().out


@pytest.mark.parametrize("names", [("00", "01", "02"), ("1_1", "1_2", "1_10"), ("0x1", "1e3", "007")])
def test_a_cameras_name_is_never_taken_for_a_number(tmp_path, names):
	# "00" became 0: that camera was said to have recorded nothing, and with --leave-out 00 it was matched all the same, while
	# matched.json said that it was left out (red team, 30 December 2026)
	for name in names:
		Camera(tmp_path, name, All(30))
	(tmp_path / "session.json").write_text(json.dumps({"schema": 1, "cameras": [{"name": n} for n in names]}))
	assert sorted(Aligned(tmp_path)["cameras"]) == sorted(names)
	assert sorted(Match(tmp_path)[1]["cameras"]) == sorted(names)
	_, made, _ = Match(tmp_path, leave_out=[names[0]], force=True)
	assert sorted(made["cameras"]) == sorted(names[1:]) and list(made["cameras_not_matched"]) == [names[0]]
	assert not (tmp_path / "matched" / names[0]).exists()


@pytest.mark.parametrize("closed", [True, False])
def test_a_calibration_video_in_two_files_is_matched_once_joined_as_told(tmp_path, closed):
	# Its ffmpeg was restarted. The files are in calibration_images/, and segments.csv, in the camera's folder, has their names
	# only: the join that campy-match told people to run never found them (red team, 30 December 2026)
	root = tmp_path / "rec"
	for name in ("Camera0", "Camera1"):
		folder = Camera(root, name, All(30), video="0-calibration.mp4", encode=False, **({} if closed else {"framesWritten": None}))
		images = folder / "calibration_images"
		images.mkdir()
		parts = [All(30)] if name == "Camera0" else [All(15), All(30)[15:]]
		for k, part in enumerate(parts):
			Encode(images / ("0-calibration.mp4" if not k else "0-calibration.part2.mp4"), [Picture(n) for n in part])
	segments.Write(str(root / "Camera1"), [dict(file="0-calibration.mp4", first_frame=1, last_frame=15, frames=15, lost=0,
		ended="ffmpeg stopped"), dict(file="0-calibration.part2.mp4", first_frame=16, last_frame=30, frames=15 if closed else None,
		lost=0, ended="the recording ended")])
	Aligned(root)
	if closed:
		with pytest.raises(match.MatchError, match="--only join"):
			Match(root)
	assert post.Run(str(root), {}, only=["join"], force=not closed, keep_awake=False)["join"][0] == "done" # as it says
	joined = root / "Camera1" / "calibration_images" / "0-calibration.joined.mp4"
	assert Numbers(joined) == All(30)
	from campy import calibrate, videoread
	assert calibrate.CalibrationVideos(str(root))["Camera1"] == str(joined)
	assert videoread.FindVideos([str(root / "Camera1")]) == [str(joined)] # not its parts beside it
	if closed:
		Match(root)
		assert Numbers(root / "matched" / "Camera1" / "0-calibration.matched.mp4") == All(30)


# ------------------------------------------------------------------ the step after a recording

def test_the_step_is_off_unless_asked_and_its_copies_go_with_the_recording(tmp_path):
	rec = tmp_path / "rec"
	Camera(rec, "Camera0", All(30))
	Camera(rec, "Camera1", All(30, 11))
	copy = {"to": str(tmp_path / "share")}
	results = post.Run(str(rec), {"copy": copy}, only=["align", "match"], keep_awake=False)
	assert results["match"] == ("skipped", "match is off") and not (rec / "matched").exists()
	results = post.Run(str(rec), {"match": True, "copy": copy}, only=["align", "match", "copy"], keep_awake=False)
	assert results["match"][0] == "done" and results["copy"][0] == "done", results
	there = tmp_path / "share" / "rec" / "matched"
	assert Numbers(there / "Camera0" / "0.matched.mp4") == Numbers(there / "Camera1" / "0.matched.mp4") == All(30, 11)
	checked = {f["file"].replace("\\", "/"): f["result"] for f in post.Load(str(rec))["steps"]["copy"]["files"]}
	assert checked["matched/Camera0/0.matched.mp4"] == "verified" and checked["matched/frames.csv"] == "verified"
	# None of campy's other steps takes the copies for the recording's videos, or matched/ for a camera
	assert [os.path.relpath(v, rec).replace(os.sep, "/") for v in post.Videos(str(rec))] == ["Camera0/0.mp4", "Camera1/0.mp4"]
	assert sorted(post.Cameras(str(rec))) == ["Camera0", "Camera1"]
	assert [os.path.basename(v) for v in match.videoread.FindVideos([str(rec)])] == ["0.mp4", "0.mp4"]


def test_the_step_fails_where_campy_align_is_unsure_and_skips_one_camera(tmp_path):
	rec = tmp_path / "rec"
	Three(rec)
	frames = np.load(rec / "Camera1" / "frametimes.npy")
	frames[1, 12] += 0.4 / FPS
	np.save(rec / "Camera1" / "frametimes.npy", frames)
	results = post.Run(str(rec), {"match": True}, only=["align", "match"], keep_awake=False)
	assert results["match"][0] == "failed" and "Camera1: 2 steps" in results["match"][1]
	one = tmp_path / "one"
	Camera(one, "Camera0", All(30))
	assert post.Run(str(one), {"match": True}, only=["align", "match"], keep_awake=False)["match"][0] == "skipped"


# ------------------------------------------------------------------ a recording made by campy itself

def Ring(k, radius=600.0, f=420.0):
	# A camera on a ring round the box, looking at its middle (mm)
	a = 2 * np.pi * k / 3 + 0.3
	centre = np.array([radius * np.cos(a), radius * np.sin(a), 350.0])
	z = -centre / np.linalg.norm(centre)
	x = np.cross(z, [0, 0, 1.0])
	x /= np.linalg.norm(x)
	R = np.stack([x, np.cross(z, x), z])
	return pose3d.Camera("Camera{}".format(k), [[f, 0, W / 2], [0, f, H / 2 + 14], [0, 0, 1]], np.zeros(5), R, -R @ centre)


def Path3D(n):
	# Where the animal is at trigger n (from 0): a circle of 60 mm at 300 mm/s
	a = 300.0 / 60.0 * n / FPS
	return np.array([60 * np.cos(a), 60 * np.sin(a), 0.0])


def Spot(picture):
	# The middle of the bright spot, below the squares
	p = picture[36:].astype(float) - 120
	p[p < 0] = 0
	y, x = np.mgrid[36:H, 0:W]
	return np.array([(p * x).sum(), (p * y).sum()]) / p.sum()


def Error3D(videos, cameras):
	"""
	The videos paired by frame number, as LUC3D pairs them: each frame's 3D error (mm) against where the animal was at the
	trigger the first camera's picture says.
	"""
	pictures = [Decode(v) for v in videos]
	n = min(len(p) for p in pictures)
	out = []
	for i in range(n):
		xy = np.stack([c.Normalize(Spot(p[i])) for c, p in zip(cameras, pictures)])
		out.append(np.linalg.norm(pose3d.Triangulate(xy[:, None], cameras)[0] - Path3D(ReadNumber(pictures[0][i]))))
	return np.array(out)


def test_one_missed_trigger_in_a_recording_campy_made(tmp_path):
	# Camera1 takes no frame for one trigger (the emulated fault "miss"). Without campy-match its video is a trigger off
	# from there on; the copies are not, in the pictures themselves and in 3D
	cameras = [Ring(k) for k in range(3)]
	for k, camera in enumerate(cameras):
		(tmp_path / camera.name).mkdir()
		Encode(tmp_path / camera.name / "clip.mp4", [Picture(n, camera.Project(Path3D(n)), seed=k) for n in range(90)],
			"-c:v", "libx264", "-crf", "8", "-g", "10", "-pix_fmt", "yuv420p")
	(tmp_path / "config.yaml").write_text("\n".join(["numCams: 3", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(
		tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"', "frameRate: {}".format(FPS), "recTimeInSec: 3",
		"chunkLengthInSec: 1", "displayFrameRate: 0", 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1",
		'codec: "h264"', 'cameraTrigger: "Line0"', 'preflight: "off"', ""]))
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", CAMPY_EMU_FAULTS="1:miss@20")
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "config.yaml")], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	assert out.returncode == 0, out.stdout + out.stderr
	rec, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]

	own = [rec / c.name / "emuclip.mp4" for c in cameras]
	shown = [Numbers(v) for v in own]
	assert shown[0] == shown[2] == list(range(60)) # pictures count from 0
	assert shown[1] == [n for n in range(61) if n != 20] # the miss
	before = Error3D(own, cameras)

	summary = Aligned(rec)
	assert summary["cameras"]["Camera1"]["missed_by_camera"] == 1
	_, made, _ = Match(rec)
	copies = [rec / "matched" / c.name / "emuclip.matched.mp4" for c in cameras]
	for copy in copies:
		assert Numbers(copy) == [n for n in range(60) if n != 20]
	after = Error3D(copies, cameras)
	print("3D error, mm: before, median {:.2f} up to the miss and {:.2f} after it (worst {:.2f}); in the copies, median "
		"{:.2f}, worst {:.2f}".format(np.median(before[:20]), np.median(before[20:]), before.max(), np.median(after),
		after.max()))
	assert np.median(before[:20]) < 0.5 < 3 < np.median(before[20:])
	assert after.max() < 1.0


def test_copies_left_from_an_earlier_recording_stop_the_next_one_in_the_folder(tmp_path):
	# What a run really makes, the recording's own files and campy-align's moved away (sessionFolder: false)
	Three(tmp_path)
	Aligned(tmp_path)
	Match(tmp_path)
	for path in list(tmp_path.iterdir()):
		if path.name != "matched":
			shutil.rmtree(path) if path.is_dir() else path.unlink()
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path), numCams=1,
		cameraNames=["Camera0"], videoFilename="0.mp4", sessionFolder=False))
	with pytest.raises(newfiles.WouldOverwrite) as e:
		newfiles.Check(p)
	assert "These files are there:\n  matched{}\n".format(os.sep) in str(e.value)
	(tmp_path / "matched" / "matched.json").unlink() # a folder of that name that isn't campy-match's
	newfiles.Check(p)


# ------------------------------------------------------------------ what none of the tests noticed: bugs planted before 2.15.0

def test_one_step_between_frames_that_is_no_whole_number_of_periods_is_a_doubt():
	said = {"aligned": True, "trigger_check": "passed", "start_unsure": False, "frames": 300, "irregular_steps": 0, "frame_times_sha256": "x"}
	assert match.Doubt(said) is None
	assert match.Doubt(dict(said, irregular_steps=1)).startswith("1 steps between its frames are not a whole number")


def test_two_frames_on_one_trigger_are_refused(tmp_path):
	from test_align import run, triggered_camera
	triggered_camera(tmp_path, "CamA", 1, 50)
	said = run(tmp_path)[0]["cameras"]["CamA"]
	cam = types.SimpleNamespace(name="CamA", folder=str(tmp_path / "CamA"))
	match.ReadRows(cam, said)
	path = tmp_path / "CamA" / "aligned.csv"
	lines = path.read_text().splitlines()
	head = lines[0].split(",").index("trigger")
	row, before = lines[21].split(","), lines[20].split(",")
	row[head] = before[head]
	path.write_text("\n".join(lines[:21] + [",".join(row)] + lines[22:]) + "\n")
	with pytest.raises(match.MatchError, match="two frames on one trigger"):
		match.ReadRows(cam, said)


@pytest.mark.parametrize("off, which", [(1, "after"), (-1, "before"), (0, None)])
def test_a_copy_one_frame_off_is_noticed_in_a_scene_that_hardly_changes(monkeypatch, off, which):
	# Each frame is 3 gray levels from the next: one frame off stays within what a re-encoded picture may be off by
	n, places = 20, np.arange(16)
	was = np.repeat(np.arange(n)[:, None] * 3 + 50, 16, axis=1).astype(np.uint8)
	info = types.SimpleNamespace(width=4, height=4, pixfmt="yuv420p")

	class Pixels:
		def __init__(self, *a):
			self.left = [was[min(max(i + off, 0), n - 1)].tobytes() for i in range(n)]

		def Next(self):
			return self.left.pop(0) if self.left else None

		def Close(self):
			pass
	monkeypatch.setattr(match, "Pixels", Pixels)
	monkeypatch.setattr(match.videoread, "VideoInfo", lambda *a: info)
	check = lambda: match.CheckPictures(None, types.SimpleNamespace(name="CamA"), info, "copy.mp4", was, places)
	if which is None:
		assert check()["rms_levels"] == 0
	else:
		with pytest.raises(match.MatchError, match="fit the ones just {} better".format(which)):
			check()
