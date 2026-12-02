"""Colour tags: every video says which matrix and range it was made with (writer.ColourTags), and colour
frames come out in the right colours (writer.BayerToRgb). docs/encoding.md, "Colour tags"."""

import os, sys, json, shutil, struct, subprocess, importlib.util

import numpy as np
import pytest
import imageio_ffmpeg

from campy import writer
from test_writer import cam, FRAMES, LIMITED, FULL

# tools/colour_matrix_check.py: its test picture, and how it reads a video back
_spec = importlib.util.spec_from_file_location("colour_matrix_check",
	os.path.join(os.path.dirname(__file__), "..", "tools", "colour_matrix_check.py"))
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

MAKES = {
	"cpu": {},
	"nvidia": {"gpuID": 0, "gpuMake": "nvidia"},
	"amd": {"gpuID": 0, "gpuMake": "amd"},
	"intel": {"gpuID": 0, "gpuMake": "intel"},
	"vaapi": {"gpuID": 0, "gpuMake": "vaapi"},
	}


def Vf(params):
	return params[params.index("-vf") + 1] if "-vf" in params else None


@pytest.mark.parametrize("make", MAKES)
@pytest.mark.parametrize("codec", ["h264", "h265", "av1"])
@pytest.mark.parametrize("pix_fmt_out", ["rgb0", "yuv420p"])
@pytest.mark.parametrize("pix_fmt_in", ["gray", "rgb24", "bayer_rggb8"])
@pytest.mark.parametrize("color_range", ["limited", "full"])
def test_every_path_is_tagged(make, codec, pix_fmt_out, pix_fmt_in, color_range):
	enc = writer.EncoderArgs(cam(codec=codec, pixelFormatOutput=pix_fmt_out, pixelFormatInput=pix_fmt_in,
		colorRange=color_range, **MAKES[make]))
	params = enc["output_params"]
	nvenc_rgb = make == "nvidia" and pix_fmt_out == "rgb0"
	# The range the video is in: NVENC given RGB makes limited-range video whatever colorRange says
	full = color_range == "full" and not nvenc_rgb
	assert params[-len(LIMITED):] == (FULL if full else LIMITED)
	for option in ("-color_range", "-colorspace", "-color_primaries", "-color_trc"):
		assert params.count(option) == 1, option
	assert writer.TaggedRange(params) == ("pc" if full else "tv")
	# One filter chain (ffmpeg keeps only the last -vf), whose frames are labelled with the primaries and
	# transfer too, except NVENC's given RGB (ffmpeg 8.1 then tagged its video RGB, full range)
	assert params.count("-vf") <= 1
	if nvenc_rgb:
		assert FRAMES not in " ".join(params)
		# its stream's primaries and transfer come from a bitstream filter (writer.NvencRgbFilter)
		bsf = params[params.index("-bsf:v") + 1]
		assert bsf.split("=")[0] == {"h264": "h264_metadata", "h265": "hevc_metadata", "av1": "av1_metadata"}[codec]
		assert bsf.endswith("_primaries=1:transfer_characteristics=13")
	else:
		assert "-bsf:v" not in params
	if not nvenc_rgb:
		assert FRAMES in Vf(params).split(",")
		if make == "vaapi":
			assert Vf(params).endswith(FRAMES + ",format=nv12,hwupload")
		# the chain pads frames itself, as imageio-ffmpeg's own -vf would be replaced
		assert enc["macro_block_size"] == 1


def test_the_tags_are_bt601s():
	# What every encoder path measured (tools/colour_matrix_check.py): BT.601's matrix. Primaries and transfer
	# sRGB's: with BT.709's transfer Chrome drew gray 7.4 levels brighter (docs/encoding.md, "Colour tags")
	assert writer.COLOUR_MATRIX == "smpte170m"
	assert writer.ColourTags(False) == ["-color_range", "tv", "-colorspace", "smpte170m",
		"-color_primaries", "bt709", "-color_trc", "iec61966-2-1"]
	assert writer.ColourTags(True)[:2] == ["-color_range", "pc"]
	# The same numbers in an H.264 or H.265 stream: primaries 1 (BT.709), transfer 13 (sRGB), matrix 6 (SMPTE 170M)
	assert writer.COLOUR_VUI == "colour_primaries=1:transfer_characteristics=13:matrix_coefficients=6"


@pytest.mark.parametrize("codec, bsf", [("h264", "h264_metadata"), ("h265", "hevc_metadata")])
def test_jetson_marks_its_stream_and_file(codec, bsf):
	enc = writer.EncoderArgs(cam(gpuID=0, gpuMake="jetson", codec=codec, frameWidth=1280, frameHeight=1024))
	params = enc["output_params"]
	assert params[params.index("-bsf:v") + 1] == bsf + "=video_full_range_flag=1:" + writer.COLOUR_VUI
	i = params.index("-color_range")
	assert params[i:i + len(FULL)] == FULL # always full range


@pytest.mark.parametrize("make", MAKES)
@pytest.mark.parametrize("color_range", ["limited", "full"])
@pytest.mark.parametrize("pattern", ["bayer_rggb8", "bayer_bggr8", "bayer_gbrg8", "bayer_grbg8"])
def test_bayer_frames_go_through_rgb(make, color_range, pattern):
	# ffmpeg's own Bayer-to-YUV conversion gets the colours wrong (writer.BayerToRgb): every path that makes
	# YUV in ffmpeg makes the frames RGB first, first in the chain
	enc = writer.EncoderArgs(cam(pixelFormatInput=pattern, pixelFormatOutput="rgb0", colorRange=color_range,
		**MAKES[make]))
	if make == "nvidia":
		assert "format=rgb24" not in str(Vf(enc["output_params"])) # NVENC is given RGB: ffmpeg demosaics to it
	else:
		assert Vf(enc["output_params"]).startswith("format=rgb24,")
	nv = writer.EncoderArgs(cam(pixelFormatInput=pattern, pixelFormatOutput="yuv420p", colorRange=color_range,
		**MAKES["nvidia"]))
	assert Vf(nv["output_params"]).startswith("format=rgb24,")
	# Gray and RGB frames: as they were
	for pix_fmt_in in ("gray", "rgb24"):
		assert "format=rgb24" not in str(Vf(writer.EncoderArgs(cam(pixelFormatInput=pix_fmt_in, **MAKES[make]))
			["output_params"]))


def test_bayer_and_denoise():
	# The conversion comes before the denoiser, which then sees what it is given elsewhere (RGB)
	enc = writer.EncoderArgs(cam(pixelFormatInput="bayer_rggb8", denoise="atadenoise", frameWidth=330, frameHeight=250))
	assert Vf(enc["output_params"]) == "format=rgb24,atadenoise=s=5,scale=336:256," + FRAMES


# A real encode with libx264 and libx265, as a recording: the tags in the file, and the colours read back

def Colr(path):
	"""The MP4's colr box (nclx): (primaries, transfer, matrix, full range), or None"""
	data = open(path, "rb").read()
	i = data.find(b"colrnclx")
	if i < 0:
		return None
	primaries, transfer, matrix, flags = struct.unpack(">HHHB", data[i + 8:i + 15])
	return primaries, transfer, matrix, bool(flags & 0x80)


def Ffprobe(path):
	exe = shutil.which("ffprobe")
	if exe is None:
		if os.environ.get("CAMPY_TEST_FFPROBE"):
			pytest.fail("CAMPY_TEST_FFPROBE is set, but there is no ffprobe on the PATH")
		return None
	out = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries",
		"stream=color_range,color_space,color_primaries,color_transfer", "-of", "json", path],
		capture_output=True, text=True, check=True).stdout
	return json.loads(out)["streams"][0]


def Record(tmp_path, codec, pix_fmt_in, color_range, width=320, height=256):
	img, boxes = check.Picture(width, height)
	params = cam(codec=codec, pixelFormatInput=pix_fmt_in, pixelFormatOutput="rgb0", colorRange=color_range,
		quality=10, frameRate=10, frameWidth=width, frameHeight=height, videoFolder=str(tmp_path),
		videoFilename="{}_{}_{}.mp4".format(codec, pix_fmt_in, color_range))
	ffmpeg, _, _ = writer.OpenWriter(params, [], new=True)
	frame = check.Frame(img, pix_fmt_in)
	for _ in range(4):
		ffmpeg.send(frame)
	ffmpeg.close()
	return os.path.join(str(tmp_path), "Camera0", params["videoFilename"]), img, boxes


def ReadBack(path, width, height):
	"""The second frame as RGB, decoded as the file's tags say (scale's matrix and range from the frames),
	rounded accurately: a reader that follows the tags"""
	out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", path, "-vf",
		"select=eq(n\\,1),scale=out_range=full:flags=accurate_rnd+full_chroma_int,format=rgb24", "-frames:v", "1",
		"-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
	return np.frombuffer(out, np.uint8).reshape(height, width, 3)


@pytest.mark.parametrize("codec", ["h264", "h265"])
@pytest.mark.parametrize("pix_fmt_in", ["gray", "rgb24", "bayer_rggb8"])
@pytest.mark.parametrize("color_range", ["limited", "full"])
def test_a_real_video_is_tagged_and_its_colours_come_back(tmp_path, codec, pix_fmt_in, color_range):
	path, img, boxes = Record(tmp_path, codec, pix_fmt_in, color_range)
	full = color_range == "full"
	# The file's colr box: primaries 1 (BT.709), transfer 13 (sRGB), matrix 6 (SMPTE 170M, BT.601), the range
	assert Colr(path) == (1, 13, 6, full)
	# What ffmpeg reads from the stream
	tags = check.Tags(imageio_ffmpeg.get_ffmpeg_exe(), path)
	assert (tags["range"], tags["matrix"], tags["primaries"], tags["transfer"]) == \
		("pc" if full else "tv", "smpte170m", "bt709", "iec61966-2-1")
	# and another ffmpeg's ffprobe, where there is one (CI's Linux job installs Ubuntu's)
	probe = Ffprobe(path)
	if probe is not None:
		assert probe == {"color_range": "pc" if full else "tv", "color_space": "smpte170m",
			"color_primaries": "bt709", "color_transfer": "iec61966-2-1"}
	# A reader that follows the tags gets the patches back: colours within a level on average, gray with
	# neutral chroma
	mean, largest = check.Errors(ReadBack(path, *img.shape[1::-1]), boxes, gray=pix_fmt_in == "gray")
	assert mean < 1.5 and largest < 5, (mean, largest)


def test_a_bayer_video_was_off_without_the_rgb_step(tmp_path, monkeypatch):
	# The control: ffmpeg's direct Bayer-to-YUV conversion, which writer.BayerToRgb avoids
	monkeypatch.setattr(writer, "BayerToRgb", lambda cam_params, pix_fmt_out: [])
	path, img, boxes = Record(tmp_path, "h264", "bayer_rggb8", "limited")
	mean, largest = check.Errors(ReadBack(path, *img.shape[1::-1]), boxes)
	assert mean > 5 and largest > 30, (mean, largest)
