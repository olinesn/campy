"""
Which colour matrix each of campy's encoder paths writes colour video with.

A colour video stores YUV, made from the camera's RGB with a matrix: BT.601
or BT.709. A reader has to undo it with the same matrix, which it takes from
the file's tags (or guesses, when there are none). If the two differ, every
colour is off: saturated red by tens of levels. Gray is the same in both, so
mono cameras are not affected.

For each encoder path campy has (campy/writer.py: libx264, libx265, NVENC,
AMF, Quick Sync, VA-API, and a Jetson's GStreamer encoders for gray frames), this encodes a still picture of coloured patches
the way a recording would: the command comes from campy's own EncoderArgs,
and the frames go through imageio-ffmpeg as campy sends them (rgb24 and
bayer_rggb8, as a colour FLIR camera sends them). It then decodes the video with ffmpeg's
software decoder twice, as BT.601 and as BT.709 (in the range the file is
tagged with), and reports how far each is from the patches it sent. The
matrix with the smaller error is the one the encoder actually used; the tags
ffmpeg reads from the file are printed beside it, and the last column says
whether they agree. A smallest error of more than a few levels means the
levels are off too: the file's range tag doesn't match its pixels.

  python tools/colour_matrix_check.py                   # every path whose encoder this ffmpeg has
  python tools/colour_matrix_check.py --paths libx264 hevc_nvenc
  python tools/colour_matrix_check.py --gpu-id 1 --json nvenc.json
  python tools/colour_matrix_check.py --vaapi-device /dev/dri/renderD128

A path whose encoder this ffmpeg lacks, or whose GPU is not there, is listed
as skipped or failed with ffmpeg's reason. The ffmpeg is campy's (imageio-
ffmpeg's, or IMAGEIO_FFMPEG_EXE), or --ffmpeg. The videos are written to
--out (a new temporary folder by default) and kept, for a look in other
readers.
"""
import os, re, sys, json, shutil, argparse, tempfile, subprocess
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.isfile(os.path.join(HERE, "..", "campy", "writer.py")) and "PYTHONPATH" not in os.environ:
	sys.path.insert(0, os.path.join(HERE, "..")) # campy from this checkout, unless PYTHONPATH names another

# (name, gpuMake, codec, pixelFormatOutput): every encoder path in writer.py.
# pixelFormatOutput matters only on NVENC: there "rgb0" hands the encoder RGB
# and it converts to YUV itself; every other path converts in ffmpeg first.
PATHS = [
	("libx264", None, "h264", "rgb0"),
	("libx265", None, "h265", "rgb0"),
	("h264_nvenc/rgb0", "nvidia", "h264", "rgb0"),
	("h264_nvenc/yuv420p", "nvidia", "h264", "yuv420p"),
	("hevc_nvenc/rgb0", "nvidia", "h265", "rgb0"),
	("hevc_nvenc/yuv420p", "nvidia", "h265", "yuv420p"),
	("av1_nvenc/rgb0", "nvidia", "av1", "rgb0"),
	("av1_nvenc/yuv420p", "nvidia", "av1", "yuv420p"),
	("h264_amf", "amd", "h264", "rgb0"),
	("hevc_amf", "amd", "h265", "rgb0"),
	("h264_qsv", "intel", "h264", "rgb0"),
	("hevc_qsv", "intel", "h265", "rgb0"),
	("av1_qsv", "intel", "av1", "rgb0"),
	("h264_vaapi", "vaapi", "h264", "rgb0"),
	("hevc_vaapi", "vaapi", "h265", "rgb0"),
	("av1_vaapi", "vaapi", "av1", "rgb0"),
	# NVIDIA Jetson: GStreamer encodes (gray frames only), ffmpeg tags the stream as it copies it
	("nvv4l2h264enc", "jetson", "h264", "rgb0"),
	("nvv4l2h265enc", "jetson", "h265", "rgb0"),
	]
RANGES = ("limited", "full")
MATRICES = ("bt601", "bt709")
# A quantizer (or CRF) that keeps flat patches within about a level; AV1's
# quantizer index (0-255) on the GPU paths
QUALITY = {"av1": "40"}
QUALITY_DEFAULT = "16"

# 8 x 4 patches: primaries and secondaries at full and three-quarter strength,
# grays, and mixed colours, where BT.601 and BT.709 differ by 5-60 levels
PATCHES = [
	(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255), (255, 255, 255), (0, 0, 0),
	(191, 0, 0), (0, 191, 0), (0, 0, 191), (191, 191, 0), (0, 191, 191), (191, 0, 191), (191, 191, 191), (64, 64, 64),
	(220, 160, 120), (120, 80, 60), (60, 120, 200), (40, 160, 80), (200, 60, 120), (250, 200, 40), (128, 128, 128), (16, 16, 16),
	(180, 30, 30), (30, 180, 30), (30, 30, 180), (240, 120, 0), (0, 120, 240), (120, 0, 240), (235, 235, 235), (100, 50, 150),
	]
COLS, ROWS = 8, 4


def Picture(width, height):
	"""The patches as an RGB picture, and each patch's (y0, y1, x0, x1): its middle half, where it is flat."""
	img = np.zeros((height, width, 3), np.uint8)
	boxes = []
	ph, pw = height // ROWS, width // COLS
	for i, rgb in enumerate(PATCHES):
		r, c = divmod(i, COLS)
		img[r * ph:(r + 1) * ph, c * pw:(c + 1) * pw] = rgb
		boxes.append((r * ph + ph // 4, r * ph + 3 * ph // 4, c * pw + pw // 4, c * pw + 3 * pw // 4))
	return img, boxes


def Gray(img):
	"""The picture as a mono camera would see it: each patch's luma, as gray"""
	return np.round(img.astype(float) @ [0.299, 0.587, 0.114]).astype(np.uint8)


def Frame(img, pix_fmt_in):
	"""The picture as the camera sends it, in pixelFormatInput"""
	if pix_fmt_in == "gray":
		return Gray(img)
	if pix_fmt_in == "rgb24":
		return img
	if pix_fmt_in == "rgb0":
		return np.dstack([img, np.zeros(img.shape[:2], np.uint8)])
	if pix_fmt_in == "bgr0":
		return np.dstack([img[..., ::-1], np.zeros(img.shape[:2], np.uint8)])
	if pix_fmt_in == "bayer_rggb8":
		out = np.empty(img.shape[:2], np.uint8)
		out[0::2, 0::2] = img[0::2, 0::2, 0] # R
		out[0::2, 1::2] = img[0::2, 1::2, 1] # G
		out[1::2, 0::2] = img[1::2, 0::2, 1] # G
		out[1::2, 1::2] = img[1::2, 1::2, 2] # B
		return out
	raise ValueError("pixel format {}".format(pix_fmt_in))


def CamParams(gpu_make, codec, pix_fmt_out, pix_fmt_in, color_range, args, path):
	return {
		"cameraName": "colourcheck", "cameraMake": "flir",
		"videoFilename": os.path.basename(path), "videoFolder": os.path.dirname(path),
		"frameWidth": args.width, "frameHeight": args.height, "frameRate": args.fps,
		"pixelFormatInput": pix_fmt_in, "pixelFormatOutput": pix_fmt_out,
		"codec": codec, "quality": QUALITY.get(codec, QUALITY_DEFAULT) if args.quality is None else args.quality,
		"preset": "None", "gpuID": -1 if gpu_make is None else args.gpu_id, "gpuMake": gpu_make or "nvidia",
		"vaapiDevice": args.vaapi_device, "colorRange": color_range, "keyframeInterval": "None",
		"denoise": "None", "fragmentedVideo": True, "ffmpegLogLevel": "error",
		}


def Encode(cam_params, frame, frames, path):
	"""Writes the video as OpenWriter would; None, or why it failed"""
	from imageio_ffmpeg import write_frames
	from campy import writer
	enc = writer.EncoderArgs(cam_params)
	if "gst" in enc:
		try:
			w = writer.GstWriteFrames(path, cam_params, enc)
			w.send(None)
			for _ in range(frames):
				w.send(frame)
			w.close()
		except Exception as e:
			return " ".join(str(e).split())[-600:]
		return None
	saved = {k: os.environ.get(k) for k in enc["env"]}
	os.environ.update(enc["env"])
	try:
		w = write_frames(path, [cam_params["frameWidth"], cam_params["frameHeight"]], fps=cam_params["frameRate"],
			quality=None, codec=enc["codec"], pix_fmt_in=cam_params["pixelFormatInput"], pix_fmt_out=enc["pix_fmt_out"],
			bitrate=None, ffmpeg_log_level="error", input_params=enc["input_params"], output_params=enc["output_params"],
			macro_block_size=enc["macro_block_size"])
		w.send(None)
		for _ in range(frames):
			w.send(frame)
		w.close()
	except Exception as e:
		return " ".join(str(e).split())[-600:]
	finally:
		for k, v in saved.items():
			if v is None:
				os.environ.pop(k, None)
			else:
				os.environ[k] = v
	return None


def Tags(ffmpeg, path):
	"""What ffmpeg reads from the file: (pix_fmt, range, matrix, primaries, transfer) as it prints them"""
	err = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True, text=True).stderr
	m = re.search(r"Video: .*?, (\w+)\(([^)]*)\)", err)
	if not m:
		m2 = re.search(r"Video: [^,]*, (\w+)", err)
		return {"pix_fmt": m2.group(1) if m2 else "?", "range": "unknown", "matrix": "unknown",
			"primaries": "unknown", "transfer": "unknown"}
	tags = {"pix_fmt": m.group(1), "range": "unknown", "matrix": "unknown", "primaries": "unknown", "transfer": "unknown"}
	for part in [p.strip() for p in m.group(2).split(",")]:
		if part in ("tv", "pc"):
			tags["range"] = part
		elif "/" in part:
			bits = part.split("/")
			tags["matrix"], tags["primaries"], tags["transfer"] = (bits + ["unknown"] * 3)[:3]
		elif part not in ("progressive", "top first", "bottom first") and not part.startswith("unknown"):
			tags["matrix"] = tags["primaries"] = tags["transfer"] = part # ffmpeg prints one name when all three agree
	return tags


def Decode(ffmpeg, path, matrix, width, height, frame_no):
	"""One frame as RGB, decoded in software with the given matrix, in the range the file says. (A
	range given to scale would not hold: a full-range H.264 decodes to yuvj420p, full by its name.)"""
	vf = "select=eq(n\\,{}),scale=in_color_matrix={}:out_range=full:flags=accurate_rnd+full_chroma_int,format=rgb24".format(frame_no, matrix)
	p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path, "-vf", vf, "-frames:v", "1",
		"-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
	if p.returncode or len(p.stdout) < width * height * 3:
		raise RuntimeError(p.stderr.decode(errors="replace").strip()[-300:] or "no frame")
	return np.frombuffer(p.stdout[:width * height * 3], np.uint8).reshape(height, width, 3)


def Errors(rgb, boxes, gray=False):
	"""Each patch's middle, averaged, against what was sent: mean and largest error, in levels of 255. Gray:
	against the patch's gray level in all three channels, so that a tint (chroma off 128) counts too."""
	got = np.array([rgb[y0:y1, x0:x1].reshape(-1, 3).mean(0) for y0, y1, x0, x1 in boxes])
	sent = np.array(PATCHES, float)
	if gray:
		sent = np.repeat(Gray(sent[None])[0][:, None], 3, axis=1).astype(float)
	diff = np.abs(got - sent)
	return float(diff.mean()), float(diff.max())


# Mean error, in levels, above which the levels are off (the range tag is wrong):
# a right decode of these patches is within about 0.5
LEVELS_OK = 3.0
TAG_MATRIX = {"bt470bg": "bt601", "smpte170m": "bt601", "bt709": "bt709"}


def Check(name, gpu_make, codec, pix_fmt_out, pix_fmt_in, color_range, args, ffmpeg, img, boxes):
	path = os.path.join(args.out, "{}_{}_{}.mp4".format(name.replace("/", "-"), pix_fmt_in, color_range))
	if os.path.exists(path):
		os.remove(path)
	row = {"path": name, "input": pix_fmt_in, "colorRange": color_range}
	why = Encode(CamParams(gpu_make, codec, pix_fmt_out, pix_fmt_in, color_range, args, path),
		Frame(img, pix_fmt_in), args.frames, path)
	if why:
		row["failed"] = why
		return row
	row["tags"] = Tags(ffmpeg, path)
	errs = {m: Errors(Decode(ffmpeg, path, m, args.width, args.height, args.frames // 2), boxes, pix_fmt_in == "gray")
		for m in MATRICES}
	row["errors"] = errs
	best = min(errs, key=lambda k: errs[k][0])
	# Gray decodes the same with either matrix (unless its chroma is off)
	row["encoded"] = best if abs(errs["bt601"][0] - errs["bt709"][0]) > 0.5 or pix_fmt_in != "gray" else "either"
	row["levels_ok"] = errs[best][0] <= LEVELS_OK
	row["range_tag"] = {"tv": "limited", "pc": "full"}.get(row["tags"]["range"], "unknown")
	# NVENC given RGB makes limited-range video whatever colorRange says (campy warns); the Jetson's is
	# always full range
	expected_range = "limited" if pix_fmt_out in ("rgb0", "bgr0") and gpu_make == "nvidia" else color_range
	if gpu_make == "jetson":
		expected_range = "full"
	# and the primaries and transfer campy writes (sRGB's): Chrome ignores a matrix if either is unknown
	row["tags_agree"] = TAG_MATRIX.get(row["tags"]["matrix"]) in (best, row["encoded"] == "either" and "bt601") \
		and row["range_tag"] == expected_range \
		and (row["tags"]["primaries"], row["tags"]["transfer"]) == ("bt709", "iec61966-2-1") \
		and row["levels_ok"]
	row["file"] = path
	return row


def Available(ffmpeg):
	out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
	return set(re.findall(r"^\s*V\S*\s+(\S+)", out, re.M))


def Table(rows):
	lines = ["| path | input | colorRange | matrix used | mean error decoded as 601 / 709 (levels of 255) | tags in file (range matrix/primaries/transfer) | tags right |",
		"|---|---|---|---|---|---|---|"]
	for r in rows:
		if "failed" in r or "skipped" in r:
			lines.append("| {} | {} | {} | {} | | | |".format(r["path"], r["input"], r["colorRange"],
				"skipped: " + r["skipped"] if "skipped" in r else "failed: " + r["failed"][:160].replace("|", "/")))
			continue
		e601, e709 = r["errors"]["bt601"][0], r["errors"]["bt709"][0]
		t = r["tags"]
		lines.append("| {} | {} | {} | {}{} | {:.1f} / {:.1f} | {} {}/{}/{} | {} |".format(r["path"], r["input"],
			r["colorRange"], r["encoded"].upper().replace("BT", "BT.").replace("EITHER", "either (gray)"), "" if r["levels_ok"] else ", levels off",
			e601, e709, t["range"], t["matrix"], t["primaries"], t["transfer"], "yes" if r["tags_agree"] else "NO"))
	return "\n".join(lines)


def main(argv=None):
	ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip(),
		formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
	ap.add_argument("--paths", nargs="+", help="paths to check (default: all): " + " ".join(p[0] for p in PATHS))
	ap.add_argument("--inputs", nargs="+", default=["rgb24", "bayer_rggb8"],
		help="pixelFormatInput of the frames: rgb24 and bayer_rggb8 (default; what a colour FLIR camera sends), "
			"gray (a mono camera: each patch's luma; checks the levels and that the chroma stays neutral), rgb0, bgr0")
	ap.add_argument("--ranges", nargs="+", default=list(RANGES), choices=RANGES)
	ap.add_argument("--ffmpeg", help="the ffmpeg to use (default: campy's: IMAGEIO_FFMPEG_EXE, or imageio-ffmpeg's)")
	ap.add_argument("--out", help="folder for the videos (default: a new temporary one)")
	ap.add_argument("--gpu-id", type=int, default=0, help="gpuID for the GPU paths (default 0)")
	ap.add_argument("--vaapi-device", default="/dev/dri/renderD128")
	ap.add_argument("--width", type=int, default=1280)
	ap.add_argument("--height", type=int, default=1024)
	ap.add_argument("--fps", type=float, default=30)
	ap.add_argument("--frames", type=int, default=10)
	ap.add_argument("--quality", help="quality for every path (default: 16, AV1 40)")
	ap.add_argument("--json", help="also write the results here")
	args = ap.parse_args(argv)

	if args.ffmpeg:
		os.environ["IMAGEIO_FFMPEG_EXE"] = args.ffmpeg
	import imageio_ffmpeg
	ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
	args.out = args.out or tempfile.mkdtemp(prefix="colourcheck_")
	os.makedirs(args.out, exist_ok=True)
	version = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True).stdout.splitlines()[0]
	from campy import writer
	print("campy: {}\nffmpeg: {}\n  {}\nvideos: {}\n".format(os.path.dirname(writer.__file__), ffmpeg, version, args.out),
		flush=True)

	have = Available(ffmpeg)
	wanted = set(args.paths or [p[0] for p in PATHS])
	unknown = wanted - {p[0] for p in PATHS}
	if unknown:
		ap.error("unknown paths: {}".format(" ".join(sorted(unknown))))
	img, boxes = Picture(args.width, args.height)
	rows = []
	for name, gpu_make, codec, pix_fmt_out in PATHS:
		if name not in wanted:
			continue
		encoder = name.split("/")[0]
		for pix_fmt_in in args.inputs:
			for color_range in args.ranges:
				skip = None
				if gpu_make == "jetson":
					if pix_fmt_in != "gray":
						skip = "the Jetson path takes gray frames only"
					elif shutil.which("gst-launch-1.0") is None:
						skip = "no gst-launch-1.0 here (a Jetson's GStreamer)"
				elif encoder not in have:
					skip = "this ffmpeg has no {}".format(encoder)
				if skip:
					row = {"path": name, "input": pix_fmt_in, "colorRange": color_range, "skipped": skip}
				else:
					row = Check(name, gpu_make, codec, pix_fmt_out, pix_fmt_in, color_range, args, ffmpeg, img, boxes)
				rows.append(row)
				print(Table([row]).splitlines()[-1], flush=True)
	print("\n" + Table(rows))
	if args.json:
		with open(args.json, "w") as f:
			json.dump({"ffmpeg": ffmpeg, "version": version, "rows": rows}, f, indent=1)
	return 0


if __name__ == "__main__":
	sys.exit(main())
