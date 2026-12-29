"""
campy-encode-check: does this computer record each camera's video with the
right levels and colours? Run it once when setting a computer up
(docs/install.md), and again after updating ffmpeg or a graphics driver.

campy's default colorRange is "limited" (16-235), which every video reader
handles. "full" (0-255) keeps every gray level of the camera, but only works
where the encoder, ffmpeg and the video's tags all get it right, and on a new
computer that is not known until it is tried: before ffmpeg 8, Quick Sync
and VA-API made mono video green in full range, and NVENC given RGB can't
make full range at all. A video whose levels come out squeezed, stretched or
tinted can't be put right afterwards.

For each encoder the config's cameras use (or --encoder), this records a
short video of a 0-255 gray ramp exactly as a recording would (the writer's
own command), in full range and in limited range, and reads it back with
ffmpeg, following the video's own tags. A range passes when every gray level
comes back within RAMP_TOLERANCE, black as black, white as white and gray
without a tint, and the video says the range and colour tags campy writes
(writer.ColourTags). For a colour camera it also records colour patches and
checks they come back in their colours.

The results go to encodecheck.json beside the capacity table (default
~/.campy/), which campy-acquire's launch check reads: a camera set to
colorRange "full" whose encoder and ffmpeg this computer has not checked
gets a WARN, and one whose check failed a FAIL.

  campy-encode-check --config ~/.campy/configs/myrig.yaml
  campy-encode-check --encoder cpu --encoder nvidia --pixelFormatInput rgb24
"""

import os, re, sys, socket, argparse, datetime, tempfile, functools, subprocess
import numpy as np

from campy import writer, configurator, configschema, strictjson

# ------------------------------------------------------------------ test pictures
# (shared with tools/colour_matrix_check.py)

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
	"""An RGB picture as the camera sends it, in pixelFormatInput (gray: its luma)"""
	if pix_fmt_in == "gray":
		return Gray(img)
	if pix_fmt_in == "rgb24":
		return img
	if pix_fmt_in == "bgr24":
		return img[..., ::-1].copy()
	if pix_fmt_in == "rgb0":
		return np.dstack([img, np.zeros(img.shape[:2], np.uint8)])
	if pix_fmt_in == "bgr0":
		return np.dstack([img[..., ::-1], np.zeros(img.shape[:2], np.uint8)])
	m = re.fullmatch(r"bayer_([rgb]{4})8", pix_fmt_in)
	if m:
		# The 2x2 pattern, row by row: "rggb" is R G / G B
		out = np.empty(img.shape[:2], np.uint8)
		for i, colour in enumerate(m.group(1)):
			dy, dx = divmod(i, 2)
			out[dy::2, dx::2] = img[dy::2, dx::2, "rgb".index(colour)]
		return out
	raise ValueError("campy-encode-check has no test frames for pixelFormatInput \"{}\"".format(pix_fmt_in))


def Ramp(width=512, height=256):
	"""A gray ramp as an RGB picture, every level 0-255 in a band width // 256 wide, and each level's band middle"""
	band = width // 256
	levels = np.repeat(np.arange(256, dtype=np.uint8), band)
	img = np.repeat(np.tile(levels, (height, 1))[..., None], 3, axis=2)
	boxes = [(height // 4, 3 * height // 4, k * band, (k + 1) * band) for k in range(256)]
	return img, boxes


def Encode(cam_params, frame, frames, path):
	"""Writes frames copies of frame to path with the writer's own command (EncoderArgs, as OpenWriter
	runs it); None, or why it failed"""
	from imageio_ffmpeg import write_frames
	enc = writer.EncoderArgs(cam_params)
	if "gst" in enc: # a Jetson: GStreamer encodes, ffmpeg writes the file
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
	"""What ffmpeg reads from the file: {pix_fmt, range, matrix, primaries, transfer}, as it prints them"""
	err = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True, text=True).stderr
	tags = {"pix_fmt": "?", "range": "unknown", "matrix": "unknown", "primaries": "unknown", "transfer": "unknown"}
	m = re.search(r"Video: .*?, (\w+)\(([^)]*)\)", err)
	if not m:
		m2 = re.search(r"Video: [^,]*, (\w+)", err)
		tags["pix_fmt"] = m2.group(1) if m2 else "?"
		return tags
	tags["pix_fmt"] = m.group(1)
	for part in [p.strip() for p in m.group(2).split(",")]:
		if part in ("tv", "pc"):
			tags["range"] = part
		elif "/" in part:
			bits = part.split("/")
			tags["matrix"], tags["primaries"], tags["transfer"] = (bits + ["unknown"] * 3)[:3]
		elif part not in ("progressive", "top first", "bottom first") and not part.startswith("unknown"):
			tags["matrix"] = tags["primaries"] = tags["transfer"] = part # ffmpeg prints one name when all three agree
	if tags["pix_fmt"].startswith("yuvj") and tags["range"] == "unknown":
		tags["range"] = "pc" # full range by the format's own name
	return tags


def Decode(ffmpeg, path, width, height, frame_no, matrix=None):
	"""One frame as RGB, decoded in software as the file's tags say (or with matrix forced), rounded accurately"""
	scale = "scale=out_range=full:flags=accurate_rnd+full_chroma_int"
	if matrix:
		scale = "scale=in_color_matrix={}:out_range=full:flags=accurate_rnd+full_chroma_int".format(matrix)
	vf = "select=eq(n\\,{}),{},format=rgb24".format(frame_no, scale)
	p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path, "-vf", vf, "-frames:v", "1",
		"-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
	if p.returncode or len(p.stdout) < width * height * 3:
		raise RuntimeError(p.stderr.decode(errors="replace").strip()[-300:] or "no frame")
	return np.frombuffer(p.stdout[:width * height * 3], np.uint8).reshape(height, width, 3)


def Means(rgb, boxes):
	"""Each box's mean RGB"""
	return np.array([rgb[y0:y1, x0:x1].reshape(-1, 3).mean(0) for y0, y1, x0, x1 in boxes])


def Errors(rgb, boxes, gray=False):
	"""Each patch's middle, averaged, against what was sent: mean and largest error, in levels of 255. Gray:
	against the patch's gray level in all three channels, so that a tint (chroma off 128) counts too."""
	got = Means(rgb, boxes)
	sent = np.array(PATCHES, float)
	if gray:
		sent = np.repeat(Gray(sent[None])[0][:, None], 3, axis=1).astype(float)
	diff = np.abs(got - sent)
	return float(diff.mean()), float(diff.max())


# ------------------------------------------------------------------ the check

# How far a level of the ramp, or a colour patch, may come back from what was
# sent, in levels of 255, at the check's near-lossless quality. A right video
# comes back within about 1 (limited range's rounding of 256 levels to 220
# included); the failures this is for are 10-30 off: levels squeezed to
# 16-235 in a video tagged full range (black as 16), stretched in one tagged
# limited (16 as black), or gray tinted green (chroma 0 instead of 128).
RAMP_TOLERANCE = 3.0
TINT_TOLERANCE = 2.0
COLOUR_TOLERANCE = 2.0 # mean over the patches
# A quantizer (or CRF) that keeps flat areas within about a level; AV1's
# quantizer index (0-255) on the GPU paths
QUALITY = {"av1": 40}
QUALITY_DEFAULT = 12
SIZE = (512, 256)
FRAMES = 6
# The primaries and transfer campy tags (writer.COLOUR_TAGS), as ffmpeg prints them; the matrix as ffmpeg prints
# writer.COLOUR_MATRIX, or bt470bg (the same matrix), which NVENC writes for RGB frames
EXPECTED_MATRICES = ("smpte170m", "bt470bg")


@functools.lru_cache(maxsize=None)
def FfmpegVersionLine(exe):
	"""The first line of ffmpeg -version: which ffmpeg a check was made with"""
	try:
		return subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=30).stdout.splitlines()[0]
	except Exception:
		return None


def FfmpegExe():
	import imageio_ffmpeg
	return imageio_ffmpeg.get_ffmpeg_exe()


def Run(cmd, timeout=15):
	"""A command's output, or "" if it would not run"""
	try:
		return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
	except Exception:
		return ""


# The graphics driver a check was made with, by encoder make: a driver update
# can change what the encoder writes as much as a new ffmpeg can, so a check
# made with another driver no longer counts (the launch check WARNs until it
# is run again). Windows (Quick Sync, AMF, NVENC): the GPU's driver version as
# Windows lists it. NVIDIA elsewhere: nvidia-smi's. VA-API on Linux: the kernel
# (amdgpu, i915 and xe are in it) and the VA driver package (Mesa's, Intel's).
# A Jetson: its L4T release. The CPU's encoders have none.
GPU_NAMES = {"nvidia": ("nvidia",), "intel": ("intel",), "amd": ("amd", "radeon"), "vaapi": ("amd", "radeon", "intel")}
VA_PACKAGES = ("mesa-va-drivers", "intel-media-va-driver", "intel-media-va-driver-non-free")


def WindowsDrivers(names):
	"""Each display adapter Windows lists whose name has one of names (lower case): "<name> <driver version>" """
	out = Run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
		"Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name + ' | ' + $_.DriverVersion }"])
	found = []
	for line in out.splitlines():
		name, _, version = line.strip().partition(" | ")
		if version and any(n in name.lower() for n in names):
			found.append("{} {}".format(name.strip(), version.strip()))
	return "; ".join(found) or None


@functools.lru_cache(maxsize=None)
def DriverVersion(gpu_make, gpu=True, platform=sys.platform):
	"""The graphics driver a camera's encoder runs on, as text, or None (the CPU, or one that can't be read)"""
	if not gpu:
		return None
	if platform.startswith("win") and gpu_make in GPU_NAMES:
		return WindowsDrivers(GPU_NAMES[gpu_make])
	if gpu_make == "nvidia":
		version = Run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"]).strip().splitlines()
		return "NVIDIA {}".format(version[0].strip()) if version else None
	if gpu_make == "jetson":
		try:
			with open("/etc/nv_tegra_release") as f:
				return f.readline().strip().lstrip("# ") or None
		except OSError:
			return None
	if gpu_make == "vaapi" or (gpu_make in ("intel", "amd") and platform.startswith("linux")):
		kernel = os.uname().release if hasattr(os, "uname") else "?"
		packages = Run(["dpkg-query", "-W", "-f", "${db:Status-Abbrev} ${Package} ${Version}\n"] + list(VA_PACKAGES))
		# once each: dpkg lists a package once per architecture installed (amd64, i386)
		installed = list(dict.fromkeys(" ".join(line.split()[1:]) for line in packages.splitlines()
			if line.startswith("ii")))
		return "; ".join(["kernel " + kernel] + installed)
	return None


def CameraDriver(cam):
	return DriverVersion(str(cam.get("gpuMake")), cam.get("gpuID", -1) != -1)


def CheckParams(cam, color_range, path):
	"""The camera's encoder settings for one check video: its encoder, codec, pixel formats and options; the
	check's own size, quality, range and file"""
	params = dict(cam)
	params.update(frameWidth=SIZE[0], frameHeight=SIZE[1], frameRate=30, colorRange=color_range,
		quality=QUALITY.get(str(cam["codec"]), QUALITY_DEFAULT), keyframeInterval="None", denoise="None",
		videoFilename=os.path.basename(path), videoFolder=os.path.dirname(path), ffmpegLogLevel="error",
		cameraMake="emu") # a RatCam's 2-pixel padding rule has no say here
	return params


def Identity(cam):
	"""What a check result is for: the encoder configuration (writer.EncoderArgs' key) and pixel formats"""
	return writer.EncoderArgs(cam)["key"], str(cam["pixelFormatInput"]), str(cam["pixelFormatOutput"])


def RangeApplies(cam, color_range):
	"""Whether colorRange makes a difference to this camera's video: not with NVENC given RGB, which makes
	limited range itself; a Jetson's encoder is always full range"""
	enc = writer.EncoderArgs(dict(cam, colorRange=color_range))
	if "gst" in enc:
		return color_range == "full"
	return writer.TaggedRange(enc["output_params"]) == ("pc" if color_range == "full" else "tv")


def CheckRange(cam, color_range, folder, ffmpeg):
	"""
	Records the ramp (and, for a colour camera, the patches) with this
	camera's encoder in color_range, reads them back, and returns
	{"ok": bool, "problems": [...], "levels": {...}, "colour": mean error or None, "tags": {...}}.
	"""
	result = {"ok": False, "problems": [], "levels": None, "colour": None, "tags": None}
	pix_fmt_in = str(cam["pixelFormatInput"])
	path = os.path.join(folder, "{}_{}_{}.mp4".format(Identity(cam)[0].replace("/", "-"), pix_fmt_in, color_range))
	params = CheckParams(cam, color_range, path)
	img, boxes = Ramp(*SIZE)
	why = Encode(params, Frame(img, pix_fmt_in) if pix_fmt_in != "gray" else img[..., 0].copy(), FRAMES, path)
	if why:
		result["problems"].append("the encoder did not record: {}".format(why))
		return result
	try:
		got = Means(Decode(ffmpeg, path, SIZE[0], SIZE[1], FRAMES // 2), boxes)
	except RuntimeError as e:
		result["problems"].append("ffmpeg could not read it back: {}".format(e))
		return result
	luma = got.mean(1)
	error = np.abs(luma - np.arange(256))
	tint = float(np.abs(got - luma[:, None]).max())
	result["levels"] = {"largest_error": round(float(error.max()), 2), "black": round(float(luma[0]), 1),
		"white": round(float(luma[255]), 1), "tint": round(tint, 2)}
	if error.max() > RAMP_TOLERANCE:
		result["problems"].append("gray levels came back up to {:.0f} off (black as {:.0f}, white as {:.0f}){}".format(
			error.max(), luma[0], luma[255], ": squeezed into 16-235" if luma[0] > 8 and luma[255] < 247 else
			": stretched" if luma[16] < 8 and luma[235] > 247 else ""))
	if tint > TINT_TOLERANCE:
		result["problems"].append("gray came back tinted (up to {:.0f} levels off gray)".format(tint))
	tags = Tags(ffmpeg, path)
	result["tags"] = tags
	want_range = "pc" if color_range == "full" else "tv"
	if tags["range"] != want_range:
		result["problems"].append("the video is tagged range {}, not {}".format(tags["range"], want_range))
	if tags["matrix"] not in EXPECTED_MATRICES or tags["primaries"] != "bt709" or \
			tags["transfer"] != writer.COLOUR_TRANSFER:
		result["problems"].append("the video is tagged {}/{}/{}, not {}/bt709/{}".format(tags["matrix"],
			tags["primaries"], tags["transfer"], writer.COLOUR_MATRIX, writer.COLOUR_TRANSFER))
	if pix_fmt_in != "gray":
		patches, pboxes = Picture(*SIZE)
		ppath = path.replace(".mp4", "_colour.mp4")
		why = Encode(CheckParams(cam, color_range, ppath), Frame(patches, pix_fmt_in), FRAMES, ppath)
		if why:
			result["problems"].append("the encoder did not record the colour patches: {}".format(why))
		else:
			mean, largest = Errors(Decode(ffmpeg, ppath, SIZE[0], SIZE[1], FRAMES // 2), pboxes)
			result["colour"] = round(mean, 2)
			if mean > COLOUR_TOLERANCE:
				result["problems"].append("colours came back {:.1f} levels off on average (up to {:.0f})".format(
					mean, largest))
	result["ok"] = not result["problems"]
	return result


def Cameras(params):
	"""Each camera's params, one per encoder configuration and pixel formats (the first camera with it)"""
	seen, out = set(), []
	for n in range(int(params["numCams"])):
		cam = configurator.CameraParams(params, n)
		ident = Identity(cam)
		if ident not in seen:
			seen.add(ident)
			out.append(cam)
	return out


def Entry(cam, color_range, result, ffmpeg):
	key, pix_fmt_in, pix_fmt_out = Identity(cam)
	return dict({"key": key, "pix_fmt_in": pix_fmt_in, "pix_fmt_out": pix_fmt_out, "colorRange": color_range,
		"ffmpeg": ffmpeg, "ffmpeg_version": FfmpegVersionLine(ffmpeg), "driver": CameraDriver(cam),
		"date": datetime.datetime.now().isoformat(timespec="seconds")}, **result)


def Same(a, b):
	# The same encoder, pixel formats, range, ffmpeg and graphics driver. A check saved before the driver was
	# recorded (no "driver") is for an unknown driver: it counts for none, so it is run again once
	fields = ("key", "pix_fmt_in", "pix_fmt_out", "colorRange", "ffmpeg_version", "driver")
	return all(a.get(f) == b.get(f) for f in fields) and "driver" in a and "driver" in b


def TablePath(params):
	"""encodecheck.json, beside the capacity table (capacityFile, default ~/.campy/capacity.json)"""
	from campy import preflight
	return os.path.join(os.path.dirname(os.path.abspath(preflight.CapacityPath(params))), "encodecheck.json")


def LoadTable(path):
	try:
		with open(path) as f:
			table = strictjson.load(f)
	except (OSError, ValueError):
		return None
	# A table copied from another computer says nothing about this one
	if table.get("hostname") != socket.gethostname():
		return None
	return table


def SaveEntries(path, entries):
	"""Merges entries into the table: a new result replaces the one for the same encoder, pixel formats, range,
	ffmpeg and graphics driver"""
	table = LoadTable(path) or {"version": 1, "entries": []}
	table["hostname"] = socket.gethostname()
	# and one saved before the driver was recorded, for the same encoder, pixel formats, range and ffmpeg
	legacy = lambda e, n: "driver" not in e and all(e.get(f) == n.get(f) for f in
		("key", "pix_fmt_in", "pix_fmt_out", "colorRange", "ffmpeg_version"))
	table["entries"] = [e for e in table["entries"] if not any(Same(e, n) or legacy(e, n) for n in entries)] + entries
	os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
	with open(path, "w") as f:
		strictjson.dump(table, f, indent=1)
	return table


def FindEntry(table, cam, color_range, ffmpeg):
	"""The newest check of this camera's encoder and pixel formats in color_range with this ffmpeg and graphics
	driver, or None"""
	if not table:
		return None
	want = Entry(cam, color_range, {}, ffmpeg)
	found = [e for e in table.get("entries", []) if Same(e, want)]
	return max(found, key=lambda e: e.get("date", "")) if found else None


# ------------------------------------------------------------------ CLI

def ParseArgs(argv=None):
	parser = argparse.ArgumentParser(prog="campy-encode-check", description=__doc__,
		formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("--config", help="campy config .yaml: every camera's encoder is checked")
	parser.add_argument("--encoder", action="append", dest="encoders",
		help="cpu, nvidia, intel, amd, vaapi or jetson, instead of the config's. Repeat to check several.")
	parser.add_argument("--codec", choices=configschema.BY_NAME["codec"].choices)
	parser.add_argument("--pixelFormatInput", help="default: the config's, else gray")
	parser.add_argument("--pixelFormatOutput", help="default: the config's, else yuv420p")
	parser.add_argument("--ranges", nargs="+", default=["full", "limited"],
		choices=configschema.BY_NAME["colorRange"].choices, help="the ranges to check (default: both)")
	parser.add_argument("--ffmpegPath", help="default: the config's, else campy's (imageio-ffmpeg's)")
	parser.add_argument("--vaapiDevice")
	parser.add_argument("--out", help="results table to update (default: encodecheck.json beside the capacity "
		"table, ~/.campy/)")
	parser.add_argument("--keep", help="keep the test videos in this folder (default: a temporary one, removed)")
	parser.add_argument("--no-save", action="store_true", help="print only")
	return parser.parse_args(argv)


def BaseParams(args):
	params = configurator.DefaultParams()
	params.update(pixelFormatInput="gray", pixelFormatOutput="yuv420p")
	if args.config:
		try:
			params.update(configurator.ReadCheckedConfig(args.config))
		except configurator.ConfigError as e:
			sys.exit(str(e))
	params = configurator.FillCameraLists(params)
	for key in ("codec", "pixelFormatInput", "pixelFormatOutput", "ffmpegPath", "vaapiDevice"):
		value = getattr(args, key)
		if value is not None:
			params[key] = value
	if str(params.get("ffmpegPath", "None")) != "None":
		os.environ["IMAGEIO_FFMPEG_EXE"] = params["ffmpegPath"]
	return params


def Main(argv=None):
	from campy import sweep
	args = ParseArgs(argv)
	params = BaseParams(args)
	cams = Cameras(params)
	if args.encoders:
		cams = [sweep.EncoderParams(cams[0], spec) for spec in args.encoders]
	ffmpeg = FfmpegExe()
	print("ffmpeg: {}\n  {}".format(ffmpeg, FfmpegVersionLine(ffmpeg)), flush=True)
	folder = args.keep or tempfile.mkdtemp(prefix="campy_encodecheck_")
	os.makedirs(folder, exist_ok=True)
	entries, failed = [], 0
	try:
		for cam in cams:
			key, pix_fmt_in, pix_fmt_out = Identity(cam)
			for color_range in args.ranges:
				name = "{} ({} -> {}), colorRange {}".format(key, pix_fmt_in, pix_fmt_out, color_range)
				if not RangeApplies(cam, color_range):
					print("  ----  {}: this encoder makes {} range whatever colorRange says".format(name,
						"limited" if color_range == "full" else "full"), flush=True)
					continue
				result = CheckRange(cam, color_range, folder, ffmpeg)
				entries.append(Entry(cam, color_range, result, ffmpeg))
				if result["ok"]:
					levels = result["levels"]
					print("  OK    {}: every gray level back within {:.1f}{}".format(name, levels["largest_error"],
						"" if result["colour"] is None else ", colours within {:.1f}".format(result["colour"])),
						flush=True)
				else:
					failed += 1
					print("  FAIL  {}: {}".format(name, "; ".join(result["problems"])), flush=True)
	finally:
		if not args.keep:
			import shutil
			shutil.rmtree(folder, ignore_errors=True)
	if failed and "full" in args.ranges:
		print("\nWhere full range failed, record with colorRange: \"limited\" (campy's default), or update ffmpeg "
			"or the graphics driver and check again.")
	if not args.no_save and entries:
		path = args.out or TablePath(params)
		SaveEntries(path, entries)
		print("Saved to {} (campy-acquire's launch check reads it).".format(path))
	return 1 if failed else 0


if __name__ == "__main__":
	sys.exit(Main())
