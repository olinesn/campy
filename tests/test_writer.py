"""Encoder settings (writer.EncoderArgs) and the ffmpeg command they make."""

import os, platform, subprocess, types

import numpy as np
import pytest
import imageio_ffmpeg

from campy import configurator, preflight, writer


# Every .mp4 starts with these (fragmentedVideo; tests/test_fragmented_video.py)
FRAGMENTED = ["-movflags", "+frag_keyframe+empty_moov+delay_moov+default_base_moof",
	"-frag_duration", "1000000", "-flush_packets", "1"]
# and an H.265 one also this (Apple's decoders need hvc1)
HVC1 = ["-tag:v", "hvc1"]
# Every video ends with its colour tags (writer.ColourTags): range, BT.601's matrix, sRGB's primaries and transfer
LIMITED = ["-color_range", "tv", "-colorspace", "smpte170m", "-color_primaries", "bt709", "-color_trc", "iec61966-2-1"]
FULL = ["-color_range", "pc"] + LIMITED[2:]
# and the frames are labelled with the same primaries and transfer (writer.COLOUR_FRAMES)
FRAMES = "setparams=color_primaries=bt709:color_trc=iec61966-2-1"


def cam(**overrides):
	params = configurator.DefaultParams()
	params.update(cameraName="Camera0", frameWidth=320, frameHeight=240,
		pixelFormatInput="gray", pixelFormatOutput="yuv420p")
	params.update(overrides)
	return params


def test_cpu_args():
	enc = writer.EncoderArgs(cam(pixelFormatOutput="rgb0"))
	assert enc["codec"] == "libx264"
	assert enc["pix_fmt_out"] == "yuv420p" # rgb0 is mapped for the CPU path
	assert enc["output_params"] == FRAGMENTED + ["-preset", "fast", "-tune", "fastdecode", "-crf", "21",
		"-bufsize", "20M", "-maxrate", "10M", "-bf:v", "4", "-vf", FRAMES] + LIMITED
	assert enc["input_params"] == ["-an"]
	assert enc["macro_block_size"] == 1 # campy's -vf pads, if a frame needs it: imageio's would replace it
	assert enc["key"] == "libx264/fast"
	assert enc["device"] == "cpu"


def test_nvidia_amd_intel_args():
	nv = writer.EncoderArgs(cam(gpuID=1, gpuMake="nvidia", codec="h265"))
	assert nv["codec"] == "hevc_nvenc"
	assert nv["output_params"] == FRAGMENTED + HVC1 + ["-preset", "fast", "-qp", "21", "-bf:v", "0", "-gpu", "1",
		"-vf", FRAMES] + LIMITED
	assert nv["key"] == "hevc_nvenc/fast"

	amd = writer.EncoderArgs(cam(gpuID=0, gpuMake="amd"))
	assert amd["codec"] == "h264_amf"
	assert amd["output_params"] == FRAGMENTED + ["-usage", "lowlatency", "-rc", "cqp", "-qp_i", "21",
		"-qp_p", "21", "-qp_b", "21", "-bf:v", "0", "-vf", FRAMES] + LIMITED
	assert amd["key"] == "h264_amf"

	qsv = writer.EncoderArgs(cam(gpuID=0, gpuMake="intel", pixelFormatOutput="rgb0"))
	assert qsv["codec"] == "h264_qsv"
	assert qsv["pix_fmt_out"] == "nv12"
	assert qsv["output_params"] == FRAGMENTED + ["-bf:v", "0", "-preset", "faster", "-q", "22", "-vf", FRAMES] + LIMITED


# ffmpeg options that apply to an input only (OPT_INPUT in fftools/ffmpeg_opt.c).
# Among the output options, ffmpeg refuses the whole command: campy gave AMF
# "-hwaccel_device <gpuID>" there, and no AMF camera could start.
INPUT_ONLY = {"-hwaccel", "-hwaccel_device", "-hwaccel_output_format", "-itsoffset", "-re", "-stream_loop"}

# AMF's own encoder options, which an ffmpeg without AMF doesn't know
AMF_OWN = ("-usage", "-rc", "-qp_i", "-qp_p", "-qp_b")


@pytest.mark.parametrize("make", [None, "nvidia", "amd", "intel", "vaapi"])
@pytest.mark.parametrize("codec", ["h264", "h265", "av1"])
def test_no_input_option_among_the_output_options(make, codec):
	gpu = {"gpuID": 0, "gpuMake": make} if make else {}
	enc = writer.EncoderArgs(cam(codec=codec, **gpu))
	assert INPUT_ONLY.isdisjoint(enc["output_params"]), enc["output_params"]


@pytest.mark.parametrize("codec, stand_in", [("h264", "libx264"), ("h265", "libx265")])
def test_ffmpeg_accepts_the_amf_command(tmp_path, codec, stand_in):
	# No AMD GPU here, so a CPU encoder stands in for AMF: ffmpeg is given
	# campy's AMF input and output options, less AMF's own encoder options
	# (unknown to an ffmpeg built without AMF), and must encode two frames.
	# With "-hwaccel_device 0" it refused them: "Error parsing options for
	# output file".
	exe = imageio_ffmpeg.get_ffmpeg_exe()
	enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="amd", codec=codec))
	out = enc["output_params"]
	for option in AMF_OWN:
		assert option in out
	generic = [x for i, x in enumerate(out) if out[i - (i % 2)] not in AMF_OWN] # options come in pairs
	assert len(generic) == len(out) - 2 * len(AMF_OWN)
	def run(codec_name, output):
		return subprocess.run([exe, "-hide_banner", "-nostdin", "-v", "error"] + enc["input_params"]
			+ ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30", "-frames:v", "2"]
			+ ["-vcodec", codec_name, "-pix_fmt", enc["pix_fmt_out"]] + output
			+ ["-y", str(tmp_path / "amf.mp4")], capture_output=True, text=True)
	done = run(stand_in, generic)
	assert done.returncode == 0, done.stderr
	assert os.path.getsize(tmp_path / "amf.mp4") > 0
	# An ffmpeg with AMF parses the whole list; without an AMD GPU its encoder
	# then fails to open, after the options were accepted
	encoders = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
	if enc["codec"] in encoders.split():
		err = run(enc["codec"], out).stderr
		for refusal in ("Error parsing options", "Error splitting the argument list", "Unrecognized option"):
			assert refusal not in err, err


@pytest.mark.parametrize("codec", ["h264", "h265", "av1"])
def test_quick_sync_is_given_nv12_for_yuv420p(codec):
	# Quick Sync takes 8-bit frames as NV12 only. Given -pix_fmt yuv420p,
	# ffmpeg switched to NV12 itself and printed "Incompatible pixel format
	# 'yuv420p' for codec 'hevc_qsv', auto-selecting format 'nv12'"
	# (Dell Pro Max Slim FCS1250, 2026-10-16)
	qsv = writer.EncoderArgs(cam(gpuID=0, gpuMake="intel", codec=codec, pixelFormatOutput="yuv420p"))
	assert qsv["pix_fmt_out"] == "nv12"
	# Other encoders keep yuv420p
	for make in ("nvidia", "amd"):
		assert writer.EncoderArgs(cam(gpuID=0, gpuMake=make, pixelFormatOutput="yuv420p"))["pix_fmt_out"] == "yuv420p"
	assert writer.EncoderArgs(cam(pixelFormatOutput="yuv420p"))["pix_fmt_out"] == "yuv420p"


def test_vaapi_args():
	enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", vaapiDevice="/dev/dri/renderD129"))
	assert enc["codec"] == "h264_vaapi"
	assert enc["input_params"] == ["-an", "-init_hw_device", "vaapi=va:/dev/dri/renderD129",
		"-filter_hw_device", "va"]
	assert enc["output_params"] == FRAGMENTED + ["-vf", FRAMES + ",format=nv12,hwupload", "-rc_mode", "CQP", "-qp", "21",
		"-bf", "0"] + LIMITED
	assert enc["pix_fmt_out"] == "vaapi"
	assert enc["macro_block_size"] == 1 # no padding filter: it would replace -vf
	assert enc["key"] == "h264_vaapi"
	assert enc["device"] == "gpu"
	assert writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", codec="h265"))["codec"] == "hevc_vaapi"


def test_vaapi_av1_quantizer():
	# AV1's VA-API encoder ignores -qp: its quantizer index comes from -global_quality
	enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", codec="av1", quality=120))
	assert enc["codec"] == "av1_vaapi"
	params = enc["output_params"]
	assert params[params.index("-global_quality") + 1] == "120" and "-qp" not in params
	# H.264 and H.265 keep -qp
	h265 = writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", codec="h265", quality=24))["output_params"]
	assert h265[h265.index("-qp") + 1] == "24" and "-global_quality" not in h265


def test_av1_on_nvenc_and_quick_sync():
	# As on VA-API, quality is AV1's quantizer index (0-255), passed as it is
	nv = writer.EncoderArgs(cam(gpuID=0, gpuMake="nvidia", codec="av1", quality=88))
	assert nv["codec"] == "av1_nvenc"
	assert nv["output_params"] == FRAGMENTED + ["-preset", "fast", "-qp", "88", "-bf:v", "0", "-gpu", "0",
		"-vf", FRAMES] + LIMITED
	assert nv["key"] == "av1_nvenc/fast"

	qsv = writer.EncoderArgs(cam(gpuID=0, gpuMake="intel", codec="av1", quality=88))
	assert qsv["codec"] == "av1_qsv"
	assert qsv["output_params"] == FRAGMENTED + ["-bf:v", "0", "-preset", "faster", "-q", "88", "-vf", FRAMES] + LIMITED
	assert qsv["key"] == "av1_qsv/faster"

	# H.264 and H.265 on Quick Sync keep quality + 1
	for codec, name in (("h264", "h264_qsv"), ("h265", "hevc_qsv")):
		enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="intel", codec=codec, quality=24))
		tag = HVC1 if codec == "h265" else []
		assert enc["codec"] == name and enc["output_params"] == FRAGMENTED + tag + ["-bf:v", "0", "-preset", "faster", "-q", "25",
			"-vf", FRAMES] + LIMITED


def test_keyframe_interval_applies_to_vaapi():
	enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", frameRate=60, keyframeInterval=0.5))
	params = enc["output_params"]
	assert params[params.index("-g") + 1] == "30"


class Captured(Exception):
	pass


def test_vaapi_command_order(tmp_path, monkeypatch):
	# The hardware device must be set up before the input, and the upload
	# filter must follow -pix_fmt vaapi, which imageio-ffmpeg always adds.
	seen = {}
	real_popen = imageio_ffmpeg._io.subprocess.Popen
	monkeypatch.delenv("AMD_DEBUG", raising=False) # and restored after the test

	def fake_popen(cmd, *args, **kwargs):
		if "-vcodec" not in cmd: # imageio's own ffmpeg -version probe
			return real_popen(cmd, *args, **kwargs)
		seen["cmd"] = cmd
		seen["AMD_DEBUG"] = os.environ.get("AMD_DEBUG")
		raise Captured()

	monkeypatch.setattr(imageio_ffmpeg._io.subprocess, "Popen", fake_popen)
	params = cam(gpuID=0, gpuMake="vaapi", videoFolder=str(tmp_path), videoFilename="v.mp4")
	with pytest.raises(Captured):
		writer.OpenWriter(params, [])
	cmd = seen["cmd"]
	assert cmd.index("-init_hw_device") < cmd.index("-i")
	assert cmd[cmd.index("-pix_fmt", cmd.index("-i")) + 1] == "vaapi"
	assert cmd.index("-vf") > cmd.index("-i")
	assert cmd.count("-vf") == 1
	assert cmd[cmd.index("-vcodec", cmd.index("-i")) + 1] == "h264_vaapi"
	# ffmpeg starts with linear video surfaces (see the next tests)
	assert seen["AMD_DEBUG"] == "novideotiling"


def test_vaapi_linear_surfaces():
	# On by default: frames go straight into the surface, not through a GPU copy
	assert writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi"))["env"] == {"AMD_DEBUG": "novideotiling"}
	assert writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", vaapiLinearSurfaces=False))["env"] == {}
	# Nothing for the other encoders
	assert writer.EncoderArgs(cam())["env"] == {}
	assert writer.EncoderArgs(cam(gpuID=0, gpuMake="nvidia"))["env"] == {}


def test_set_environment_adds_to_amd_debug(monkeypatch):
	monkeypatch.delenv("AMD_DEBUG", raising=False)
	writer.SetEnvironment({"AMD_DEBUG": "novideotiling"})
	assert os.environ["AMD_DEBUG"] == "novideotiling"
	# A user's own Mesa flags are kept, and a flag already there is not repeated
	monkeypatch.setenv("AMD_DEBUG", "nodcc")
	writer.SetEnvironment({"AMD_DEBUG": "novideotiling"})
	assert os.environ["AMD_DEBUG"] == "nodcc,novideotiling"
	writer.SetEnvironment({"AMD_DEBUG": "novideotiling"})
	assert os.environ["AMD_DEBUG"] == "nodcc,novideotiling"


def test_cpu_writer_encodes(tmp_path):
	params = cam(videoFolder=str(tmp_path), videoFilename="v.mp4", frameRate=30)
	ffmpeg, writing, _ = writer.OpenWriter(params, [])
	assert writing
	for i in range(30):
		ffmpeg.send(np.full((240, 320), i * 8, dtype=np.uint8))
	ffmpeg.close()
	frames, _ = imageio_ffmpeg.count_frames_and_secs(str(tmp_path / "Camera0" / "v.mp4"))
	assert frames == 30


def test_cpu_h264_says_nothing_at_warning_level(tmp_path, capfd):
	# -x264-params nal-hrd=cbr made libx264 warn "CBR HRD requires constant
	# bitrate" on every CPU H.264 recording: CBR signalling cannot go with -crf
	params = cam(videoFolder=str(tmp_path), videoFilename="v.mp4", frameRate=30, ffmpegLogLevel="warning")
	ffmpeg, writing, _ = writer.OpenWriter(params, [])
	assert writing
	for i in range(10):
		ffmpeg.send(np.full((240, 320), i * 8, dtype=np.uint8))
	ffmpeg.close()
	assert capfd.readouterr().err == ""


# H.265 in an MP4 or MOV is tagged hvc1: Apple's decoders refuse ffmpeg's
# default, hev1 (MATLAB R2023b's VideoReader on a Mac: "Cannot Decode")

H265 = {None: "libx265", "nvidia": "hevc_nvenc", "amd": "hevc_amf", "intel": "hevc_qsv", "vaapi": "hevc_vaapi"}


@pytest.mark.parametrize("make", list(H265))
def test_h265_in_mp4_or_mov_is_tagged_hvc1(make):
	gpu = {} if make is None else {"gpuID": 0, "gpuMake": make}
	for name in ("0.mp4", "0.mov", "0.MP4"):
		for fragmented in (True, False):
			enc = writer.EncoderArgs(cam(codec="h265", videoFilename=name, fragmentedVideo=fragmented, **gpu))
			assert enc["codec"] == H265[make]
			params = enc["output_params"]
			assert params.count("-tag:v") == 1 and params[params.index("-tag:v") + 1] == "hvc1"
	# Not H.264 or AV1, nor H.265 in another container: Matroska has no such
	# tag, and .m4v (ffmpeg's ipod muxer) takes no H.265 at all
	for codec in ("h264", "av1"):
		assert "-tag:v" not in writer.EncoderArgs(cam(codec=codec, **gpu))["output_params"]
	for name in ("0.mkv", "0.avi", "0.m4v"):
		assert "-tag:v" not in writer.EncoderArgs(cam(codec="h265", videoFilename=name, **gpu))["output_params"]


def test_libx265_closes_its_gops(monkeypatch):
	# Open-GOP keyframes, libx265's default, made Apple's decoder fail and
	# seeks to the frame before a keyframe give the keyframe
	monkeypatch.setattr(platform, "machine", lambda: "x86_64")
	params = writer.EncoderArgs(cam(codec="h265"))["output_params"]
	assert params[params.index("-x265-params") + 1] == "open-gop=0"
	for make in (None, "nvidia", "amd", "intel", "vaapi"):
		gpu = {} if make is None else {"gpuID": 0, "gpuMake": make}
		for codec in ("h264", "h265", "av1"):
			if (make, codec) != (None, "h265"):
				assert "-x265-params" not in writer.EncoderArgs(cam(codec=codec, **gpu))["output_params"]


@pytest.mark.parametrize("machine, x265", [("aarch64", "open-gop=0:early-skip=0"), ("arm64", "open-gop=0:early-skip=0"),
	("ARM64", "open-gop=0:early-skip=0"), ("x86_64", "open-gop=0"), ("AMD64", "open-gop=0")])
def test_libx265_skips_no_block_early_on_arm(monkeypatch, machine, x265):
	# ARM64 and AMD64: Windows' names. Only libx265's command depends on the computer
	monkeypatch.setattr(platform, "machine", lambda: machine)
	params = writer.EncoderArgs(cam(codec="h265", preset="veryfast"))["output_params"]
	assert params.count("-x265-params") == 1 and params[params.index("-x265-params") + 1] == x265
	for other in ({}, {"codec": "h265", "gpuID": 0, "gpuMake": "nvidia"}, {"codec": "h265", "gpuID": 0, "gpuMake": "vaapi"}):
		assert not any("early-skip" in str(p) for p in writer.EncoderArgs(cam(**other))["output_params"])


def FlashingBlocks(seed, n):
	"""n frames with rows of 8x8 blocks side by side, each black or white, 5% of them changing at every frame, on a
	gray that changes too."""
	rng = np.random.default_rng(seed)
	frames = np.empty((n, 256, 320), np.uint8)
	on = rng.random((8, 40)) < 0.5
	for k in range(n):
		on ^= rng.random(on.shape) < 0.05
		frames[k] = (k + 1) * 7 % 200 + 20
		for r in range(8):
			frames[k, r * 32:r * 32 + 8] = np.repeat(on[r], 8) * 255
	return frames


@pytest.mark.parametrize("preset", ["None", "ultrafast", "superfast", "veryfast", "faster", "medium"])
def test_libx265_keeps_every_block_that_flashes(tmp_path, preset):
	# x265 4.3 on ARM left 16 to 257 of these blocks as they were a frame before, at every preset but None (fast):
	# white where the camera saw black
	exe = imageio_ffmpeg.get_ffmpeg_exe()
	if "libx265" not in (preflight.FfmpegEncoders(exe) or ()):
		pytest.skip("this ffmpeg has no libx265")
	frames = FlashingBlocks(5, 150)
	params = cam(codec="h265", preset=preset, colorRange="full", frameWidth=320, frameHeight=256, frameRate=60,
		videoFolder=str(tmp_path), videoFilename="v.mp4")
	ffmpeg, writing, _ = writer.OpenWriter(params, [])
	assert writing
	for f in frames:
		ffmpeg.send(f)
	ffmpeg.close()
	reader = imageio_ffmpeg.read_frames(str(tmp_path / "Camera0" / "v.mp4"), pix_fmt="gray", bits_per_pixel=8)
	next(reader)
	video = np.stack([np.frombuffer(f, np.uint8).reshape(256, 320) for f in reader])
	assert video.shape == frames.shape
	blocks = lambda v: v.reshape(len(v), 32, 8, 40, 8).mean((2, 4)) # noqa: E731
	wrong = np.argwhere(~(np.abs(blocks(video) - blocks(frames)) < 60))
	assert len(wrong) == 0, "{} blocks wrong, the first at frame {}, row {}, column {}".format(len(wrong), *wrong[0])


def test_libx265_video_is_hvc1_and_seeks_exactly(tmp_path):
	exe = imageio_ffmpeg.get_ffmpeg_exe()
	if "libx265" not in (preflight.FfmpegEncoders(exe) or ()):
		pytest.skip("this ffmpeg has no libx265")
	params = cam(codec="h265", videoFolder=str(tmp_path), videoFilename="v.mp4", frameRate=30, keyframeInterval=0.5)
	ffmpeg, writing, _ = writer.OpenWriter(params, [])
	assert writing
	for i in range(30):
		ffmpeg.send(np.full((240, 320), i * 8, dtype=np.uint8))
	ffmpeg.close()
	path = str(tmp_path / "Camera0" / "v.mp4")
	import subprocess
	err = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, text=True).stderr
	assert "hevc" in err and "(hvc1 / 0x31637668)" in err
	assert imageio_ffmpeg.count_frames_and_secs(path)[0] == 30
	# Keyframes at 0 and 15: a seek to 14 starts at 0, and gives frame 14
	for k in (13, 14, 15, 16):
		reader = imageio_ffmpeg.read_frames(path, pix_fmt="gray", bits_per_pixel=8,
			input_params=["-ss", "{:.4f}".format((k - 0.25) / 30)])
		next(reader)
		level = np.frombuffer(next(reader), np.uint8).mean()
		reader.close()
		assert abs(level - k * 8) <= 2, (k, level)


# colorRange: "full" keeps a camera's 0-255 levels (writer.EncoderArgs)

def test_limited_range_is_the_default_and_unchanged():
	for make in (None, "nvidia", "intel", "amd", "vaapi"):
		gpu = {} if make is None else {"gpuID": 0, "gpuMake": make}
		default = writer.EncoderArgs(cam(**gpu))
		assert writer.EncoderArgs(cam(colorRange="limited", **gpu)) == default
		assert default["output_params"][-len(LIMITED):] == LIMITED # tagged limited range (tv)


@pytest.fixture
def ffmpeg_version(monkeypatch):
	# Pins the ffmpeg version EncoderArgs sees (writer.FfmpegVersion)
	def pin(version):
		monkeypatch.setattr(writer, "FfmpegVersion", lambda exe=None: version)
	return pin


@pytest.mark.parametrize("make", [None, "nvidia", "intel", "amd"])
def test_full_range_args(make, ffmpeg_version):
	ffmpeg_version((8, 1))
	gpu = {} if make is None else {"gpuID": 0, "gpuMake": make}
	enc = writer.EncoderArgs(cam(colorRange="full", **gpu))
	assert enc["output_params"][-10:] == ["-vf", "scale=out_range=full," + FRAMES] + FULL
	assert enc["output_params"].count("-vf") == 1
	assert enc["macro_block_size"] == 1 # 320x240 needs no padding, and imageio's would replace -vf
	assert writer.EncoderArgs(cam(colorRange="FULL", **gpu)) == enc


def test_full_range_on_vaapi_scales_before_the_upload(ffmpeg_version):
	ffmpeg_version((8, 1))
	enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="vaapi", colorRange="full"))
	params = enc["output_params"]
	assert params[params.index("-vf") + 1] == "scale=out_range=full," + FRAMES + ",format=nv12,hwupload"
	assert params.count("-vf") == 1 and params[-len(FULL):] == FULL


# ffmpeg before 8 converts gray frames to full-range NV12 with chroma 0 (a
# green picture in any reader that shows colour): campy goes through yuv420p

DETOUR = "format=yuv420p,scale=in_range=full:out_range=full"


@pytest.mark.parametrize("version", [(7, 1), (7, 0), (6, 1), (4, 4), None])
def test_full_range_nv12_from_gray_goes_through_yuv420p_before_ffmpeg_8(version, ffmpeg_version):
	ffmpeg_version(version)
	def vf(**values):
		params = writer.EncoderArgs(cam(colorRange="full", **values))["output_params"]
		return params[params.index("-vf") + 1]
	assert vf(gpuID=0, gpuMake="intel") == "scale=out_range=full," + DETOUR + "," + FRAMES
	assert vf(gpuID=0, gpuMake="intel", frameWidth=330, frameHeight=250) == \
		"scale=336:256:out_range=full," + DETOUR + "," + FRAMES
	assert vf(gpuID=0, gpuMake="vaapi") == "scale=out_range=full," + DETOUR + "," + FRAMES + ",format=nv12,hwupload"
	# yuv420p (CPU, NVENC, AMF) and colour cameras' frames come out right as they are
	for gpu in ({}, {"gpuID": 0, "gpuMake": "nvidia"}, {"gpuID": 0, "gpuMake": "amd"}):
		assert vf(**gpu) == "scale=out_range=full," + FRAMES
	# (Bayer frames go through RGB first: test_bayer_frames_go_through_rgb)
	assert vf(gpuID=0, gpuMake="intel", pixelFormatInput="bayer_bggr8") == "format=rgb24,scale=out_range=full," + FRAMES
	assert vf(gpuID=0, gpuMake="vaapi", pixelFormatInput="rgb24") == \
		"scale=out_range=full," + FRAMES + ",format=nv12,hwupload"


@pytest.mark.parametrize("version", [(8, 0), (8, 1), (9, 0)])
def test_full_range_nv12_is_left_alone_from_ffmpeg_8(version, ffmpeg_version):
	ffmpeg_version(version)
	for make in ("intel", "vaapi"):
		params = writer.EncoderArgs(cam(colorRange="full", gpuID=0, gpuMake=make))["output_params"]
		assert DETOUR not in params[params.index("-vf") + 1]


def test_ffmpeg_version(monkeypatch):
	said = {
		"ffmpeg version 8.1.2 Copyright (c) 2000-2026 the FFmpeg developers": (8, 1),
		"ffmpeg version 6.1.1-3ubuntu5 Copyright (c) 2000-2023 the FFmpeg developers": (6, 1), # Ubuntu 24.04
		"ffmpeg version n8.1-11-g3c2b1a0-20260301 Copyright (c) 2000-2026 the FFmpeg developers": (8, 1), # BtbN
		"ffmpeg version N-121234-g0123abcd-20260301 Copyright (c) 2000-2026 the FFmpeg developers": None, # master
		"": None,
		}
	# each fake exe's name is the first line its -version prints
	monkeypatch.setattr(writer.subprocess, "run", lambda cmd, **kw: types.SimpleNamespace(stdout=cmd[0] + "\n"))
	for line, version in said.items():
		assert writer.FfmpegVersion(line) == version
	writer.FfmpegVersion.cache_clear()
	assert writer.FfmpegVersion("/nonexistent/ffmpeg") is None


@pytest.mark.parametrize("make", ["intel", "vaapi"])
def test_full_range_nv12_keeps_gray_chroma_neutral(make):
	# What campy's -vf makes of a gray ramp for Quick Sync and VA-API, with
	# this machine's ffmpeg: every level as it is, and both chroma planes 128
	exe = imageio_ffmpeg.get_ffmpeg_exe()
	params = writer.EncoderArgs(cam(gpuID=0, gpuMake=make, colorRange="full", frameWidth=256, frameHeight=16))["output_params"]
	vf = params[params.index("-vf") + 1].replace(",hwupload", "")
	ramp = np.tile(np.arange(256, dtype=np.uint8), (16, 1))
	out = subprocess.run([exe, "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "256x16", "-i", "-", "-vf", vf,
		"-f", "rawvideo", "-pix_fmt", "nv12", "-"], input=ramp.tobytes(), capture_output=True, check=True).stdout
	assert len(out) == 256 * 16 * 3 // 2
	assert (np.frombuffer(out[:256 * 16], np.uint8).reshape(16, 256) == ramp).all()
	assert set(out[256 * 16:]) == {128}


def test_full_range_pads_as_imageio_would():
	# imageio-ffmpeg scales 330x250 up to 336x256 with a -vf of its own; with
	# full range that scaling is in campy's -vf, and imageio adds none
	enc = writer.EncoderArgs(cam(colorRange="full", frameWidth=330, frameHeight=250))
	assert enc["output_params"][-10:-8] == ["-vf", "scale=336:256:out_range=full," + FRAMES]
	assert enc["macro_block_size"] == 1
	# A RatCam's sides only need to be even
	ratcam = writer.EncoderArgs(cam(colorRange="full", cameraMake="ratcam", frameWidth=160, frameHeight=120))
	assert ratcam["output_params"][-10:-8] == ["-vf", "scale=out_range=full," + FRAMES]


def test_full_range_leaves_nvenc_rgb_input_alone(tmp_path, monkeypatch, capsys):
	# NVENC given RGB converts it to YUV itself, in limited range: marking that
	# video full range would be wrong, so campy leaves it and says so
	params = cam(gpuID=0, gpuMake="nvidia", pixelFormatOutput="rgb0", colorRange="full",
		videoFolder=str(tmp_path), videoFilename="v.mp4")
	enc = writer.EncoderArgs(params)
	assert enc == writer.EncoderArgs(dict(params, colorRange="limited"))
	# tagged limited range, as NVENC makes it, and no filter: with its frames
	# labelled (COLOUR_FRAMES), ffmpeg 8.1 had NVENC tag the video RGB, full range
	assert enc["output_params"][-len(LIMITED):] == LIMITED and "-vf" not in enc["output_params"]
	# its stream gets the primaries and transfer from a bitstream filter instead
	assert enc["output_params"][enc["output_params"].index("-bsf:v") + 1] == \
		"h264_metadata=colour_primaries=1:transfer_characteristics=13"
	cmd = CapturedCommand(params, monkeypatch)
	assert 'colorRange "full" does nothing with pixelFormatOutput "rgb0"' in capsys.readouterr().out
	assert cmd[cmd.index("-color_range") + 1] == "tv"


def CapturedCommand(params, monkeypatch):
	# The ffmpeg command OpenWriter starts, without starting it
	seen = {}
	real_popen = imageio_ffmpeg._io.subprocess.Popen

	def fake_popen(cmd, *args, **kwargs):
		if "-vcodec" not in cmd: # imageio's own ffmpeg -version probe
			return real_popen(cmd, *args, **kwargs)
		seen["cmd"] = cmd
		raise Captured()

	monkeypatch.setattr(imageio_ffmpeg._io.subprocess, "Popen", fake_popen)
	with pytest.raises(Captured):
		writer.OpenWriter(params, [])
	return seen["cmd"]


def test_full_range_command(tmp_path, monkeypatch):
	params = cam(colorRange="full", frameWidth=330, frameHeight=250, videoFolder=str(tmp_path), videoFilename="v.mp4")
	cmd = CapturedCommand(params, monkeypatch)
	assert cmd.count("-vf") == 1 # campy's, which pads; not imageio's as well
	assert cmd[cmd.index("-vf") + 1] == "scale=336:256:out_range=full," + FRAMES
	assert cmd[cmd.index("-color_range") + 1] == "pc" and cmd.index("-color_range") > cmd.index("-i")


def RampVideo(tmp_path, color_range):
	# A gray ramp, every level 0-255, through campy's CPU writer losslessly (quality 0 = CRF 0)
	params = cam(videoFolder=str(tmp_path), videoFilename=color_range + ".mp4", frameRate=10, quality=0,
		frameWidth=512, frameHeight=64, colorRange=color_range)
	ramp = np.tile((np.arange(512) // 2).astype(np.uint8), (64, 1))
	ffmpeg, writing, _ = writer.OpenWriter(params, [])
	for _ in range(5):
		ffmpeg.send(ramp)
	ffmpeg.close()
	path = str(tmp_path / "Camera0" / (color_range + ".mp4"))
	reader = imageio_ffmpeg.read_frames(path, pix_fmt="gray", bits_per_pixel=8)
	next(reader)
	frame = np.frombuffer(next(reader), np.uint8).reshape(64, 512)
	reader.close()
	return ramp, frame, path


def ColorRangeTag(path):
	# What the file says, from ffmpeg's description of its video stream
	import subprocess
	err = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", path], capture_output=True, text=True).stderr
	line = next(l for l in err.splitlines() if "Video:" in l)
	return "pc" if ("(pc" in line or "yuvj" in line) else "tv"


def test_full_range_video_gives_back_every_gray_level(tmp_path):
	ramp, frame, path = RampVideo(tmp_path, "full")
	assert ColorRangeTag(path) == "pc"
	assert (frame == ramp).all()


def test_limited_range_video_rounds_the_levels(tmp_path):
	# The control: 256 levels squeezed into 220 do not all come back
	ramp, frame, path = RampVideo(tmp_path, "limited")
	assert ColorRangeTag(path) == "tv"
	assert not (frame == ramp).all() and np.abs(frame.astype(int) - ramp).max() <= 1


def test_a_bayer_pattern_goes_to_ffmpeg_as_configured(tmp_path, monkeypatch):
	# OpenWriter used to "flip blue and red" for FLIR bayer_bggr8 with a comparison
	# that changed nothing; the line is gone, and ffmpeg still gets the pattern the
	# config names, for every camera make
	for make in ("flir", "basler"):
		params = cam(cameraMake=make, pixelFormatInput="bayer_bggr8", videoFolder=str(tmp_path), videoFilename="v.mp4")
		cmd = CapturedCommand(params, monkeypatch)
		assert cmd[cmd.index("-pix_fmt") + 1] == "bayer_bggr8" and cmd.index("-pix_fmt") < cmd.index("-i")
		assert params["pixelFormatInput"] == "bayer_bggr8"
