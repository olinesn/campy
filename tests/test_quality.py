"""campy-encode-quality: the settings it tries, synthetic frames, and a real (lossless) clip."""

import json, math, re

import imageio_ffmpeg
import numpy as np
import pytest

from campy import quality, sweep


def test_default_settings_bracket_the_configs():
	assert quality.Qualities(None, 21) == [15, 18, 21, 24, 27]
	assert quality.Qualities(None, 3) == [0, 3, 6, 9] # never below 0
	assert quality.Qualities("30,21", 21) == [30, 21] # as given


def test_codec_takes_the_configs_names_only(capsys):
	assert quality.ParseArgs(["--codec", "av1"]).codec == "av1"
	with pytest.raises(SystemExit):
		quality.ParseArgs(["--codec", "hevc"])
	assert "invalid choice: 'hevc'" in capsys.readouterr().err

def test_synthetic_frames(tmp_path, capsys):
	out = tmp_path / "q.json"
	quality.Main(["--width", "160", "--height", "128", "--frameRate", "30", "--seconds", "1",
		"--encoder", "cpu:ultrafast", "--quality", "15,35", "--json", str(out)])
	result = json.load(open(out))
	assert (result["width"], result["height"], result["fps"], result["frames"]) == (160, 128, 30.0, 30)
	fine, coarse = result["rows"]
	assert (fine["encoder"], fine["quality"], coarse["quality"]) == ("libx264/ultrafast", 15, 35)
	assert fine["mbps"] > coarse["mbps"] > 0
	assert math.isclose(fine["gb_per_hour"], fine["mbps"] * 3600 / 8 / 1000)
	for row in result["rows"]:
		for key in ("psnr_clean", "psnr_input"):
			assert 20 < row[key] < 99
		for key in ("ssim_clean", "ssim_input"):
			assert 0.5 < row[key] <= 1
	# The finer setting keeps more of what it was given: the noise included.
	assert fine["psnr_input"] > coarse["psnr_input"]
	assert "PSNR clean" in capsys.readouterr().out


def test_synthetic_scene_is_made_once(tmp_path, monkeypatch):
	# Noisy and clean in one pass: the scene was made twice, ~3 s each for 120 frames of 1280x1024
	made, calls = sweep.SyntheticFrames, []
	monkeypatch.setattr(sweep, "SyntheticFrames", lambda *a, **k: calls.append(k) or made(*a, **k))
	quality.Main(["--width", "64", "--height", "48", "--frameRate", "30", "--seconds", "0.5",
		"--encoder", "cpu:ultrafast", "--quality", "21"])
	assert calls == [{"seed": 0, "clean": True}]


def test_real_clip_is_read_at_its_own_size_and_rate(tmp_path):
	clip = str(tmp_path / "clip.mkv")
	frames = sweep.SyntheticFrames(96, 64, "gray", 50, noise=3.0, seed=4)
	w = imageio_ffmpeg.write_frames(clip, (96, 64), fps=25, codec="ffv1", pix_fmt_in="gray",
		pix_fmt_out="gray", macro_block_size=1, output_params=["-level", "3"])
	w.send(None)
	for fr in frames:
		w.send(fr)
	w.close()

	out = tmp_path / "q.json"
	quality.Main(["--input", clip, "--seconds", "1", "--encoder", "cpu:ultrafast", "--quality", "0,30",
		"--colorRange", "limited", "--json", str(out)])
	result = json.load(open(out))
	assert (result["width"], result["height"], result["fps"], result["frames"]) == (96, 64, 25.0, 25)
	lossless, lossy = result["rows"]
	# CRF 0 is lossless but for yuv420p's video range (256 gray levels -> 220), ~57 dB.
	# Frames scored out of step, or at the wrong size, would land near 20-35 dB.
	assert 52 < lossless["psnr_input"] < 62
	assert lossless["ssim_input"] > 0.998
	assert lossy["psnr_input"] < 50 and lossy["ssim_input"] < lossless["ssim_input"]
	assert not any(k.endswith("_clean") for k in lossless) # no clean scene for a real clip


def test_a_size_the_writer_stretches_is_scored(tmp_path, capsys):
	# 200x150 is not a multiple of 16: the writer stretches it to 208x160, and
	# ffmpeg's psnr and ssim gave NaN for inputs of two sizes, saying nothing
	out = tmp_path / "q.json"
	quality.Main(["--width", "200", "--height", "150", "--frameRate", "30", "--seconds", "1",
		"--encoder", "cpu:ultrafast", "--quality", "0,30", "--colorRange", "limited", "--json", str(out)])
	lossless, lossy = json.load(open(out))["rows"]
	for row in (lossless, lossy):
		assert all(math.isfinite(row[k]) for k in ("psnr_clean", "psnr_input", "ssim_clean", "ssim_input"))
	# Scored against the clip stretched as the writer did: about 53 dB lossless.
	# A crop of the video would compare shifted pixels (~36 dB), and the video
	# shrunk back would score the stretch too (~45 dB).
	assert lossless["psnr_input"] > 50 and lossless["ssim_input"] > 0.99
	assert lossy["psnr_input"] < lossless["psnr_input"]
	assert "stretches 200x150 frames to 208x160" in capsys.readouterr().out


def test_a_score_ffmpeg_cannot_give_is_said(tmp_path):
	base = sweep.BaseParams(quality.ParseArgs(["--width", "64", "--height", "48", "--frameRate", "30"]))
	base.update(pixelFormatInput="gray", videoFilename="quality.mp4", videoFolder=str(tmp_path))
	frames = sweep.SyntheticFrames(64, 48, "gray", 10, seed=0)
	logged = []
	[row] = quality.Measure(base, ["cpu:ultrafast"], [21], frames, {"input": str(tmp_path / "missing.gray")},
		log=logged.append)
	assert math.isnan(row["psnr_input"]) and math.isnan(row["ssim_input"])
	said = [line for line in logged if "no PSNR against the input frames" in line]
	assert len(said) == 1 and "No such file or directory" in said[0] # ffmpeg's reason


def test_psnr_and_ssim_come_from_one_ffmpeg_run(tmp_path, monkeypatch):
	# One pass per reference decodes the video once for both metrics: about 45%
	# quicker than a pass each, with the same numbers.
	base = sweep.BaseParams(quality.ParseArgs(["--width", "200", "--height", "150", "--frameRate", "30"]))
	base.update(pixelFormatInput="gray", videoFilename="quality.mp4", videoFolder=str(tmp_path))
	frames = sweep.SyntheticFrames(200, 150, "gray", 15, seed=0)
	ref = str(tmp_path / "input.gray")
	quality.WriteRaw(ref, frames)
	params = sweep.EncoderParams(base, "cpu:ultrafast")
	params.update(quality=21, cameraName="cam")
	video, _ = quality.Encode(params, frames)
	size, ffmpeg = quality.VideoSize(video), quality.FfmpegExe(base)
	assert size == (208, 160) # stretched by the writer
	real, runs = quality.subprocess.run, []
	def run(cmd, *a, **k):
		runs.append(cmd[cmd.index("-lavfi") + 1])
		return real(cmd, *a, **k)
	monkeypatch.setattr(quality.subprocess, "run", run)
	scores = quality.Score(ffmpeg, ref, video, 200, 150, 30.0, size)
	assert len(runs) == 1 and "psnr" in runs[0] and "ssim" in runs[0] and "scale=208:160" in runs[0]
	# Each metric scored in a pass of its own, as campy 2.5.1 did, gives the same numbers.
	for metric, pattern in (("psnr", r"average:(\d+(?:\.\d+)?|inf)"), ("ssim", r"All:(\d+(?:\.\d+)?)")):
		err = real([ffmpeg, "-hide_banner", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "200x150",
			"-r", "30.0", "-i", ref, "-i", video,
			"-lavfi", "[0:v]scale=208:160[r];[1:v]format=gray[d];[d][r]" + metric, "-f", "null", "-"],
			capture_output=True, text=True).stderr
		assert scores[metric] == float(re.search(pattern, err).group(1))
	assert 20 < scores["psnr"] < 99 and 0.5 < scores["ssim"] <= 1


def test_full_range_by_default_keeps_every_level(tmp_path):
	# colorRange "full" is the default since 2.9.1: quality 0 then gives every gray level back (inf dB), where
	# limited range rounds 256 levels to 220 (~57 dB). --colorRange picks one, as the config's would.
	assert sweep.BaseParams(quality.ParseArgs([]))["colorRange"] == "full"
	assert sweep.BaseParams(quality.ParseArgs(["--colorRange", "limited"]))["colorRange"] == "limited"
	assert sweep.BaseParams(sweep.ParseArgs(["--colorRange", "limited"]))["colorRange"] == "limited"
	out = tmp_path / "q.json"
	quality.Main(["--width", "96", "--height", "64", "--frameRate", "25", "--seconds", "1",
		"--encoder", "cpu:ultrafast", "--quality", "0", "--json", str(out)])
	[lossless] = json.load(open(out))["rows"]
	assert float(lossless["psnr_input"]) == math.inf and lossless["ssim_input"] == 1
