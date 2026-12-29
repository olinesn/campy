"""
A rig whose cameras send frames of different sizes (frameWidth and frameHeight
per camera), in the tools that used one camera's size for all:
campy-encode-sweep measures each frame shape, campy-encode-quality says whose
size it measures, and the launch check reads the size an emulated camera's
clip or a Basler camera's settings file gives it, as the camera will.
"""

import os

import imageio_ffmpeg
import numpy as np
import pytest
import yaml

from campy import configurator, preflight, quality, sweep
from campy.cameras import emu
from campy.preflight import OK, WARN

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Two cameras of 64x48 and one of 96x64
NAMES = ["Small1", "Small2", "Large"]
WIDTHS, HEIGHTS = [64, 64, 96], [48, 48, 64]


def write_config(tmp_path, **values):
	config = {"numCams": 3, "cameraMake": "emu", "cameraNames": NAMES, "frameWidth": WIDTHS,
		"frameHeight": HEIGHTS, "frameRate": 30, "pixelFormatInput": "gray", "videoFolder": str(tmp_path),
		"videoFilename": "emuclip.mp4"}
	config.update(values)
	path = tmp_path / "rig.yaml"
	path.write_text(yaml.safe_dump(config))
	return str(path)


def write_clip(path, width, height, frames=3):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	writer = imageio_ffmpeg.write_frames(path, (width, height), pix_fmt_in="gray", pix_fmt_out="yuv420p",
		codec="libx264", fps=30, macro_block_size=1, output_params=["-qp", "0"])
	writer.send(None)
	for i in range(frames):
		writer.send(np.full((height, width), 40 * i, np.uint8))
	writer.close()


def emu_params(tmp_path, clips=None, **values):
	# The config's cameras, as campy-acquire reads them; clips: {camera name: (width, height)} to write
	for name, size in (clips or {}).items():
		write_clip(str(tmp_path / name / "clip.mp4"), *size)
	p = configurator.DefaultParams()
	p.update(yaml.safe_load(open(write_config(tmp_path))))
	p.update(values)
	return configurator.FillCameraLists(p)


# ------------------------------------------------------------------ campy-encode-sweep

def test_sweep_reads_each_cameras_size(tmp_path):
	cams = sweep.CameraParamsList(sweep.ParseArgs(["--config", write_config(tmp_path)]))
	assert [(c["frameWidth"], c["frameHeight"]) for c in cams] == list(zip(WIDTHS, HEIGHTS))
	groups = sweep.ShapeGroups(cams)
	assert [[sweep.CameraLabel(c) for c in g] for g in groups] == [["Small1", "Small2"], ["Large"]]
	# The first camera's, as before, for campy-encode-quality
	assert sweep.BaseParams(sweep.ParseArgs(["--config", write_config(tmp_path)]))["frameWidth"] == 64


def test_width_and_height_replace_every_cameras(tmp_path):
	args = sweep.ParseArgs(["--config", write_config(tmp_path), "--width", "80", "--height", "60"])
	groups = sweep.ShapeGroups(sweep.CameraParamsList(args))
	assert len(groups) == 1 and len(groups[0]) == 3
	assert (groups[0][0]["frameWidth"], groups[0][0]["frameHeight"]) == (80, 60)


def test_sweep_measures_each_shape_into_the_table(tmp_path, monkeypatch, capsys):
	# Each shape is swept with as many streams of it as --streams says, and saved as its own entry
	swept = []
	def fake_sweep(cam_params, encoders, counts, settings, keep_going=False, log=print):
		swept.append(((cam_params["frameWidth"], cam_params["frameHeight"]), list(encoders), list(counts)))
		return [{"key": "libx264/ultrafast", "codec": "libx264", "width": cam_params["frameWidth"],
			"height": cam_params["frameHeight"], "fps": float(cam_params["frameRate"]), "pix_fmt_in": "gray",
			"pix_fmt_out": "yuv420p", "max_streams": 2, "max_tested": 2, "error": None}]
	monkeypatch.setattr(sweep, "Sweep", fake_sweep)
	monkeypatch.setattr(sweep, "HostInfo", lambda params: {"hostname": "here"})
	out = tmp_path / "capacity.json"
	sweep.Main(["--config", write_config(tmp_path), "--encoder", "cpu:ultrafast", "--streams", "1,2",
		"--out", str(out)])
	assert swept == [((64, 48), ["cpu:ultrafast"], [1, 2]), ((96, 64), ["cpu:ultrafast"], [1, 2])]
	text = capsys.readouterr().out
	assert "The config's cameras have 2 frame shapes" in text
	assert "64x48 gray at 30 fps, h264: Small1, Small2" in text and "96x64 gray at 30 fps, h264: Large" in text
	table = preflight.LoadCapacity(str(out))
	assert sorted((e["width"], e["height"]) for e in table["entries"]) == [(64, 48), (96, 64)]


def test_one_shape_says_nothing_more(tmp_path, monkeypatch, capsys):
	monkeypatch.setattr(sweep, "Sweep", lambda *a, **k: [])
	sweep.Main(["--config", write_config(tmp_path, frameWidth=64, frameHeight=48), "--no-save"])
	assert "frame shapes" not in capsys.readouterr().out


def test_each_shape_gets_its_cameras_encoder(tmp_path):
	# Without --encoder: the encoders of the cameras of that shape, once each
	path = write_config(tmp_path, gpuID=[-1, -1, -1], preset=["veryfast", "ultrafast", "veryfast"])
	groups = sweep.ShapeGroups(sweep.CameraParamsList(sweep.ParseArgs(["--config", path])))
	assert [sweep.GroupEncoders(g, None) for g in groups] == [["cpu:veryfast", "cpu:ultrafast"], ["cpu:veryfast"]]
	assert [sweep.GroupEncoders(g, ["vaapi"]) for g in groups] == [["vaapi"], ["vaapi"]]


# ------------------------------------------------------------------ campy-encode-quality

def test_quality_says_whose_size_it_measures(tmp_path, monkeypatch, capsys):
	measured = []
	monkeypatch.setattr(quality, "Measure", lambda base, *a, **k: measured.append(
		(base["frameWidth"], base["frameHeight"])) or [])
	quality.Main(["--config", write_config(tmp_path), "--seconds", "0.1", "--encoder", "cpu:ultrafast"])
	assert measured == [(64, 48)]
	text = capsys.readouterr().out
	assert "The config's cameras have 2 frame sizes. This measures the first camera's, 64x48 (Small1, Small2)" in text
	assert "--width 96 --height 64   (Large)" in text


def test_quality_size_note_only_when_sizes_differ(tmp_path):
	same = sweep.CameraParamsList(sweep.ParseArgs(["--config", write_config(tmp_path, frameWidth=64, frameHeight=48)]))
	assert quality.SizeNote(same) is None
	chosen = sweep.CameraParamsList(quality.ParseArgs(["--config", write_config(tmp_path),
		"--width", "96", "--height", "64"]))
	assert quality.SizeNote(chosen) is None


# ------------------------------------------------------------------ launch check

def test_emulated_cameras_sizes_from_their_clips(tmp_path):
	# The config says 64x48 for all three; the clips are 64x48 and 96x64
	p = emu_params(tmp_path, {"Small1": (64, 48), "Small2": (64, 48), "Large": (96, 64)},
		frameWidth=64, frameHeight=48)
	cams = preflight.CameraList({"emu": {"serials": ["emu0", "emu1", "emu2"]}}, p)
	assert [(c["frameWidth"], c["frameHeight"]) for c in cams] == [(64, 48), (64, 48), (96, 64)]
	report = preflight.Report()
	preflight.CheckFrameSizes(cams, report)
	assert report.lines == [(OK, "size", "Large: sends 96x64 frames, from its clip clip.mp4, not the config's "
		"frameWidth x frameHeight 64x48; these checks use 96x64.")]
	# The data rate the USB and capacity checks use is the clip's
	assert preflight.PixelRate(cams[2]) == 96 * 64 * 30


def test_clip_size_matches_the_camera(tmp_path):
	path = str(tmp_path / "c" / "clip.mp4")
	write_clip(path, 96, 64)
	assert emu.ClipSize(path) == (96, 64)
	clip = emu.Clip(path, gray=True)
	assert (clip.width, clip.height) == emu.ClipSize(path)
	clip.close()


def test_unreadable_clip_keeps_the_configs_size_and_says_so(tmp_path):
	p = emu_params(tmp_path, {"Small1": (64, 48), "Small2": (64, 48)}) # no clip for Large
	cams = preflight.CameraList({"emu": {"serials": ["emu0", "emu1", "emu2"]}}, p)
	assert (cams[2]["frameWidth"], cams[2]["frameHeight"]) == (96, 64)
	report = preflight.Report()
	preflight.CheckFrameSizes(cams, report)
	assert len(report.lines) == 1
	status, check, text = report.lines[0]
	assert (status, check) == (WARN, "size")
	assert text.startswith("Large: could not read its frame size from its clip (")
	assert text.endswith("so these checks use the config's frameWidth x frameHeight, 96x64, which it may not send.")


def test_capacity_check_uses_the_clips_sizes(tmp_path):
	# Three cameras of one encoder, 2 x 64x48 + 1 x 96x64: estimated from their pixel rate, as a mixed group
	p = emu_params(tmp_path, {"Small1": (64, 48), "Small2": (64, 48), "Large": (96, 64)},
		frameWidth=64, frameHeight=48, gpuID=-1, preset="ultrafast", pixelFormatOutput="yuv420p")
	cams = preflight.CameraList({"emu": {"serials": ["emu0", "emu1", "emu2"]}}, p)
	entry = {"key": "libx264/ultrafast", "width": 64, "height": 48, "fps": 30.0, "pix_fmt_in": "gray",
		"pix_fmt_out": "yuv420p", "headroom": 1.25, "max_streams": 8, "max_tested": 8, "max_mpx_s": 0.7}
	report = preflight.Report()
	preflight.CheckCapacity(cams, {"host": {}, "entries": [entry]}, report, "capacity.json")
	text = [t for s, c, t in report.lines if c == "capacity"][0]
	need = (2 * 64 * 48 + 96 * 64) * 30 / 1e6
	assert "3 cameras need {:.0f} Mpx/s".format(need) in text and "cameras of 2 frame shapes" in text


def test_pfs_frame_size():
	assert preflight.PfsFrameSize(os.path.join(REPO, "configs", "mono8.pfs")) == (1152, 1024)


def test_pfs_last_value_and_missing(tmp_path):
	pfs = tmp_path / "a.pfs"
	pfs.write_text("# {05D8C294}\n# Width 1\nWidth\t640\nHeight\t480\nOffsetX\t0\nWidth\t320\n")
	assert preflight.PfsFrameSize(str(pfs)) == (320, 480)
	pfs.write_text("Width\t640\n")
	with pytest.raises(ValueError, match="it sets no Height"):
		preflight.PfsFrameSize(str(pfs))


def test_basler_size_from_its_settings_file(tmp_path):
	p = configurator.DefaultParams()
	p.update(numCams=2, cameraMake="basler", cameraNames=["B1", "B2"], frameWidth=1280, frameHeight=1024,
		cameraSettings=[os.path.join(REPO, "configs", "mono8.pfs"), str(tmp_path / "missing.pfs")])
	p = configurator.FillCameraLists(p)
	cams = preflight.CameraList({"basler": {"serials": ["1", "2"]}}, p)
	assert (cams[0]["frameWidth"], cams[0]["frameHeight"]) == (1152, 1024)
	assert (cams[1]["frameWidth"], cams[1]["frameHeight"]) == (1280, 1024)
	report = preflight.Report()
	preflight.CheckFrameSizes(cams, report)
	(s1, _, t1), (s2, _, t2) = report.lines
	assert s1 == OK and "B1: sends 1152x1024 frames, from its cameraSettings mono8.pfs" in t1
	assert s2 == WARN and t2.startswith("B2: could not read its frame size from its cameraSettings (")


def test_other_makes_keep_the_configs_size():
	p = configurator.DefaultParams()
	p.update(numCams=1, cameraMake="flir", frameWidth=1280, frameHeight=1024)
	cams = preflight.CameraList({"flir": {"serials": ["1"]}}, configurator.FillCameraLists(p))
	assert (cams[0]["frameWidth"], cams[0]["frameHeight"]) == (1280, 1024) and "sizeNote" not in cams[0]
