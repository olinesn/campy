"""
campy-match: copies of a recording's videos that match frame by frame.

	campy-match ./test/2026-10-18_17-30-05        # the recording's folder, after campy-align

campy keeps every good frame of every camera and puts nothing in a missing one's place. So when one camera misses a
trigger, its video is a frame shorter than the others', and from there on frame i is another moment in it. A tool that
pairs the videos by frame number (LUC3D, calibrat3) then pairs different moments. The copies made here are all equally
long, and frame i is the same trigger in every one of them: a trigger that any camera has no frame for is in none.

The recording's own files are only read. The copies go into a folder of their own:

  <recording>/matched/<camera>/<the video's name>.matched.mp4
  <recording>/matched/frames.csv     each matched frame's trigger and time (t_s, as in aligned.csv), and for each camera
                                     campy's number of that frame (frame:<camera>) and its place in the recording's own
                                     video (video_frame:<camera>). Places count from 0, campy's numbers from 1
  <recording>/matched/matched.json   how each copy was made, the triggers that are in none, the cameras left out and why

Which frame is which trigger is campy-align's to say, and only its (aligned.csv, alignment.json). Where it isn't sure,
nothing is matched: a camera that did not keep to the trigger or may not have (trigger_check), one whose first trigger
could be off by one or was assumed, or whose frames did not come in whole periods; nor when a camera of the recording took
no frame at all. The message names the camera; --leave-out matches the others without it. A RatCam runs on its own clock, with no frame per trigger, so it is always
left out (its aligned.csv still places it), and so is a camera that wasn't triggered.

A camera that was gone for long would cost every other camera those frames: when the matching leaves out more than
MAX_LOST_PERCENT of the triggers, and more than MAX_LOST_S seconds of them, nothing is written either (--max-lost).

How each copy is made
---------------------
- The frames kept are the video's first n (nothing taken out, or only from its end): copied without re-encoding, and
  checked packet by packet.
- Anything else is re-encoded, the whole video: a frame inside a video can't be taken out without that, as the frames
  after it are stored as changes from it. libx264, preset veryfast, CRF 14 (--crf), no B-frames, at the video's own
  size and colour tags. Measured on 1280x1024 noisy frames with 16 threads (docs/recordings.md): 330 frames/s, 45 dB
  against the recorded video, about its size; several times its size when it was recorded strongly compressed.

Checked before anything is kept: the video has a frame for each of aligned.csv's rows; the copy has the frames it should,
evenly timed; and in a re-encoded one, every frame is decoded again and held against the frame it was made from, by
SAMPLES of its pixels. The folder gets its name only once every camera's copy has passed: never half a set. One run at a time
writes it (Claim), and --force replaces only what campy-match itself made (Strangers, Clear).
"""

import argparse, csv, glob, hashlib, os, platform, re, shutil, subprocess, sys, tempfile, threading, time, uuid

import numpy as np
import psutil

from campy import align, newfiles, segments, strictjson, triggercheck, videoread

MATCHED = "matched"                # the copies' folder, in the recording's
WRITING = "matched.being-written"  # its name until every copy has been checked
REPLACED = "matched.being-removed" # an earlier one's, once --force has a new one to put in its place
OWNER = "campy-match.json"         # in WRITING: the process that is writing it
LITTER = (".ds_store", "thumbs.db", "desktop.ini") # what macOS and Windows leave in a folder somebody looked at
FRAMES_CSV, MATCHED_JSON = "frames.csv", "matched.json"
SCHEMA = "campy-matched/1"
MAX_LOST_PERCENT, MAX_LOST_S = 1.0, 5.0
CRF, PRESET = 14, "veryfast"
SAMPLES = 64           # pixels of each frame a re-encoded copy is checked by
WORST_LEVELS = 12.0    # a copy's frame further than this from its original (rms gray levels) is not that frame
KEEP_FREE_BYTES = 3 * 1000 ** 3 # left on the disk, always: a recording on it stops itself at 2 GB (watch.py)
LOOK_EVERY_S = 2.0     # at the disk's free space, while the copies are written: a recording may be filling it meanwhile
SAID_EVERY_S = 10.0
LOOKS = 5              # at who is writing in WRITING, when that can't be read
# Bytes per pixel of the pixel formats an 8-bit H.264, H.265 or AV1 video decodes to (the brightness plane comes first)
BYTES = {"yuv420p": 1.5, "yuvj420p": 1.5, "yuv422p": 2, "yuvj422p": 2, "yuv444p": 3, "yuvj444p": 3}


class MatchError(Exception):
	"""Not matched, and why."""


class NotNow(MatchError):
	"""Not matched now, for a reason that says nothing of the recording: no room, stopped, another run at it, a file in the way."""


class NothingToMatch(MatchError):
	"""No two cameras a trigger's frames could be matched between."""


# ------------------------------------------------------------------ campy-align's result

class Camera:
	"""One camera to match: its folder, its video, and its rows of aligned.csv (one per video frame)."""

	def __init__(self, name, folder, meta):
		self.name, self.folder, self.meta = name, folder, meta
		self.video = None # its path
		self.frame = self.trigger = None # campy's frame numbers, triggers (int64)
		self.t_s = None # as aligned.csv has it, text
		self.keep = None # the video frames kept, in order


def ReadAlignment(folder):
	path = os.path.join(folder, "alignment.json")
	try:
		with open(path) as f:
			alignment = strictjson.load(f)
	except FileNotFoundError:
		raise MatchError("no alignment.json: run campy-align {} first".format(Quoted(folder))) from None
	except (OSError, ValueError) as e:
		raise MatchError("alignment.json can't be read ({}): run campy-align {} again".format(e, Quoted(folder))) from None
	if not isinstance(alignment, dict) or not isinstance(alignment.get("cameras"), dict) or not all(
			isinstance(c, dict) for c in alignment["cameras"].values()):
		raise MatchError("alignment.json isn't campy-align's: run campy-align {} again".format(Quoted(folder)))
	return alignment


def Quoted(folder):
	return '"{}"'.format(folder) if " " in str(folder) else str(folder)


def Doubt(said):
	"""Why campy-align's word on a camera (its part of alignment.json) isn't sure enough to match its frames, or None."""
	if not said.get("aligned") and "trigger_check" not in said and isinstance(said.get("frames"), int) and said["frames"] < 3:
		return "it has only {} frames".format(said["frames"])
	if "trigger_check" not in said or said.get("aligned") and not {"irregular_steps", "frame_times_sha256"} <= set(said):
		return "alignment.json is from an earlier campy, which didn't check it as this one does: run campy-align again"
	why = said.get("trigger_check_why")
	if not said.get("aligned") or said["trigger_check"] == triggercheck.REFUSED:
		return "it did not keep to the trigger{}".format(" ({})".format(why) if why else "")
	if said["trigger_check"] != triggercheck.PASSED:
		return "it may not have kept to the trigger{}".format(" ({})".format(why) if why else "")
	if said.get("start_unsure") is not False:
		return "its first trigger could be off by one"
	if said.get("start_from") == "assumed":
		return "its first trigger is only assumed (no arrival times)"
	if said["irregular_steps"] != 0:
		return "{} steps between its frames are not a whole number of trigger periods, outside the trigger's pauses".format(
			said["irregular_steps"])
	return None


def ReadRows(cam, said):
	"""cam's rows of aligned.csv, held against alignment.json's word on it and against frametimes.npy."""
	stale = "{}: its aligned.csv is not of {}: run campy-align again"
	if align.TimesSha256(cam.folder) != said["frame_times_sha256"]:
		raise MatchError(stale.format(cam.name, "these frame times (an earlier recording's, in the same folder?)"))
	try:
		with open(os.path.join(cam.folder, align.ALIGNED), newline="") as f:
			rows = list(csv.DictReader(f))
		cam.frame = np.array([int(r["frame"]) for r in rows], np.int64)
		cam.trigger = np.array([int(r["trigger"]) for r in rows], np.int64)
		cam.t_s = [r["t_s"] for r in rows]
	except (OSError, KeyError, TypeError, ValueError) as e:
		raise MatchError("{}: its aligned.csv can't be read ({}): run campy-align again".format(cam.name, e)) from None
	if len(rows) != said.get("frames") or len(rows) and (cam.trigger[0] != said.get("first_trigger") or
			cam.trigger[-1] != said.get("last_trigger")):
		raise MatchError(stale.format(cam.name, "this alignment.json"))
	if np.any(np.diff(cam.trigger) < 1):
		raise MatchError("{}: its aligned.csv has two frames on one trigger, or out of order".format(cam.name))
	try:
		frames = np.load(os.path.join(cam.folder, "frametimes.npy"))[0].astype(np.int64)
	except (OSError, ValueError, IndexError) as e:
		raise MatchError("{}: its frametimes.npy can't be read ({})".format(cam.name, e)) from None
	frames = frames[segments.KeepRows(frames, segments.LostFrames(cam.folder))]
	if not np.array_equal(frames, cam.frame):
		raise MatchError(stale.format(cam.name, "this frametimes.npy"))


def FindVideo(cam):
	"""The one video file with cam's frames: metadata.csv's, or its files joined (campy-session post's join)."""
	if not segments.Closed(cam.folder):
		raise MatchError("{}: it did not close its recording (campy killed, a power cut), so which of its frames its "
			"video holds isn't certain".format(cam.name))
	name = str(cam.meta.get("videoFilename", ""))
	if name and newfiles.CalibrationNames(name) and not os.path.isfile(os.path.join(cam.folder, name)):
		name = os.path.join(newfiles.CALIBRATION_FOLDER, name) # where a calibration recording's videos are
	try:
		video = os.path.join(cam.folder, segments.VideoFor(cam.folder, name)) if name else ""
	except segments.NeedsJoin as e:
		raise MatchError(str(e)) from None
	if not os.path.isfile(video):
		raise MatchError("{}: its video ({}) isn't there".format(cam.name, name or "none named in metadata.csv"))
	return video


def ReadCameras(folder, leave_out=()):
	"""
	The cameras to match, from campy-align's result, and the others: {name: why it is left out}. MatchError when
	campy-align isn't sure of one, naming all of them.
	"""
	cams, out, doubts = [], {}, []
	found = {}
	for name in sorted(os.listdir(folder)):
		path = os.path.join(folder, name)
		if os.path.isfile(os.path.join(path, "metadata.csv")):
			meta = align.ReadMetadata(os.path.join(path, "metadata.csv"))
			called = str(meta.get("cameraName", name)) # as campy-align names it
			if called in found:
				raise MatchError("two camera folders are named {} in their metadata.csv".format(called))
			found[called] = Camera(called, path, meta)
	if not found:
		raise MatchError("no camera folders (with metadata.csv) in {}".format(folder))
	named = SessionCameras(folder)
	unknown = sorted(set(leave_out) - set(found) - named)
	if unknown:
		raise MatchError("--leave-out: no camera {} in the recording (it has {})".format(", ".join(unknown),
			", ".join(sorted(set(found) | named))))
	for name in sorted(named - set(found)):
		if name in leave_out:
			out[name] = "left out as asked (--leave-out)"
		else:
			doubts.append("{}: session.json names it, and it recorded nothing".format(name))
	for name, cam in found.items():
		if name in leave_out:
			out[name] = "left out as asked (--leave-out)"
		elif str(cam.meta.get("cameraMake", "")) == "ratcam":
			out[name] = "a RatCam runs on its own clock: it has no frame per trigger (its aligned.csv places its frames)"
		elif str(cam.meta.get("cameraTrigger", "None")) == "None":
			out[name] = "it wasn't triggered: nothing ties its frames to the others'"
		else:
			cams.append(cam)
	if len(cams) + len(doubts) < 2:
		raise NothingToMatch("{} on the trigger, and matching takes two{}".format("no camera" if not cams else
			"only one camera ({})".format(cams[0].name), "".join("; {}: {}".format(n, why) for n, why in out.items())))
	alignment = ReadAlignment(folder)
	for cam in cams:
		said = alignment["cameras"].get(cam.name)
		if not os.path.isfile(os.path.join(cam.folder, "frametimes.npy")):
			doubt = "it has no frame times (no frametimes.npy): it took no frame"
		else:
			doubt = "alignment.json doesn't have it: run campy-align again" if said is None else Doubt(said)
		if doubt:
			doubts.append("{}: {}".format(cam.name, doubt))
	if doubts:
		raise MatchError("campy-align isn't sure which trigger each frame is. {}. To match the other cameras without "
			"one: --leave-out <camera>".format("; ".join(doubts)))
	for cam in cams:
		ReadRows(cam, alignment["cameras"][cam.name])
		cam.video = FindVideo(cam)
	return cams, out, alignment


def SessionCameras(folder):
	"""The cameras session.json says were to record (none without one): one that never opened leaves no folder."""
	try:
		with open(os.path.join(folder, newfiles.SESSION_FILE), encoding="utf-8") as f:
			return {str(c["name"]) for c in strictjson.load(f)["cameras"] if c.get("name")}
	except (OSError, ValueError, KeyError, TypeError, AttributeError):
		return set()


# ------------------------------------------------------------------ which frames

class Plan:
	"""
	What the copies hold. trigger: the triggers every camera has a frame for. lost: how many that some camera has are in
	no copy; without: {camera: how many of the triggers some camera has it lacks}.
	"""

	def __init__(self, cams):
		common, some = cams[0].trigger, cams[0].trigger
		for cam in cams[1:]:
			common = np.intersect1d(common, cam.trigger, assume_unique=True)
			some = np.union1d(some, cam.trigger)
		self.trigger, self.some = common, some
		self.lost = len(some) - len(common)
		self.nobodys = int(some[-1] - some[0] + 1 - len(some)) if len(some) else 0 # no camera has a frame: a pause, usually
		self.without = {cam.name: len(some) - len(cam.trigger) for cam in cams}
		for cam in cams:
			cam.keep = np.searchsorted(cam.trigger, common)
			if not np.array_equal(cam.trigger[cam.keep], common): # (keep's places are then the common triggers', in order)
				raise MatchError("{}: its frames could not be picked".format(cam.name))
		self.t_s = [cams[0].t_s[i] for i in cams[0].keep]
		for cam in cams[1:]:
			if any(cam.t_s[i] != t for i, t in zip(cam.keep, self.t_s)):
				raise MatchError("{}'s aligned.csv has other times (t_s) for the same triggers than {}'s: run campy-align "
					"again".format(cam.name, cams[0].name))

	def Check(self, period_s, max_lost=None):
		"""MatchError when matching would leave out too much. max_lost: percent, as asked."""
		if not len(self.trigger):
			raise MatchError("no trigger that every camera has a frame for")
		percent = 100.0 * self.lost / len(self.some)
		over = percent > max_lost if max_lost is not None else percent > MAX_LOST_PERCENT and \
			self.lost * period_s > MAX_LOST_S
		if over:
			raise MatchError("matching would take {:,} of {:,} triggers ({:.1f} %, {:.0f} s) out of every camera's copy, as "
				"some camera has no frame for them: {}. Match the others without a camera (--leave-out <camera>), or "
				"allow it (--max-lost {:.0f})".format(self.lost, len(self.some), percent, self.lost * period_s,
				", ".join("{} lacks {:,}".format(n, k) for n, k in self.without.items() if k), np.ceil(percent)))

	def LostRanges(self):
		"""The triggers in no copy that some camera has, as [first, last] ranges."""
		lost = np.setdiff1d(self.some, self.trigger, assume_unique=True)
		if not len(lost):
			return []
		edge = np.flatnonzero(np.diff(lost) > 1)
		return [[int(a), int(b)] for a, b in zip(lost[np.r_[0, edge + 1]], lost[np.r_[edge, len(lost) - 1]])]


# ------------------------------------------------------------------ the copies

class Stopped(NotNow):
	pass


class NoRoom(NotNow):
	pass


def Wait(proc, tick):
	"""Until proc ends, tick() asked every LOOK_EVERY_S."""
	while True:
		try:
			return proc.wait(max(LOOK_EVERY_S, 0.01))
		except subprocess.TimeoutExpired:
			tick()


def Watched(read, path, tick):
	"""
	read()'s result: it has an ffmpeg read the whole video path, which takes minutes for a long one. tick() is asked every
	LOOK_EVERY_S meanwhile, in a thread of its own, and ends that ffmpeg when it raises. (Every ffmpeg is started in the calling
	thread: a Ctrl-C as one is, is lost in Python's own locks, and would leave one started in another thread waiting for good.)
	"""
	done, failed = threading.Event(), []

	def watch():
		while not done.wait(max(LOOK_EVERY_S, 0.01)):
			try:
				if not failed:
					tick()
					continue
			except Exception as e:
				failed.append(e)
			for child in psutil.Process().children(recursive=True): # again, should it be just about to start
				try:
					if path in child.cmdline():
						child.kill()
				except psutil.Error:
					pass
	thread = threading.Thread(target=watch, name="campy-match watching", daemon=True)
	thread.start()
	try:
		out = read()
	except Exception:
		done.set()
		thread.join()
		if failed: # it read no further because it was ended
			raise failed[0] from None
		raise
	finally:
		done.set()
		thread.join()
	if failed:
		raise failed[0]
	return out


def Unwritten(text, errors):
	"""What to raise when an ffmpeg couldn't write: no room is nothing against the video (a quota, which the free space doesn't show)."""
	said = Tail(errors)
	full = re.search("no space left|not enough space|quota exceeded", said, re.I)
	return (NoRoom if full else MatchError)("{}: {}".format(text, said))


def Packets(ffmpeg, path):
	"""(the codec header's line, each video packet's timestamp, each one's MD5), in the file's order: nothing decoded."""
	header, pts, digest = None, [], bytearray()
	with tempfile.TemporaryFile() as errors:
		proc = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-c", "copy", "-f",
			"framemd5", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, **segments.LowPriority())
		with proc:
			for line in proc.stdout:
				if line.startswith(b"#extradata 0"):
					header = b" ".join(line.split(b",", 1)[1].split()).decode()
				elif not line.startswith(b"#") and line.strip():
					fields = line.split(b",")
					pts.append(int(fields[2]))
					digest += bytes.fromhex(fields[5].strip().decode())
		if proc.returncode != 0:
			raise MatchError("ffmpeg could not read {}: {}".format(path, Tail(errors)))
	return header, np.array(pts, np.int64), np.frombuffer(bytes(digest), "V16")


def Tail(errors):
	errors.seek(0)
	return errors.read()[-500:].decode("utf-8", "replace").strip()


def EvenlyTimed(ffmpeg, path, rate, frames, tick=lambda: None):
	"""MatchError unless the video at path has exactly frames frames, one every 1/rate s from 0."""
	try:
		held = Watched(lambda: segments.CountFrames(path, rate, frames, ffmpeg=ffmpeg, timeout=3600), path, tick)
	except segments.Uncounted as e:
		raise MatchError("the copy's frames are not the ones it should have ({})".format(e)) from None
	if len(held) != frames or not all(held):
		raise MatchError("the copy {} lacks {} of its {} frames".format(path, frames - sum(held), frames))


def CopyFirst(ffmpeg, source, packets, frames, dst, tick=lambda done, coming=None: None):
	"""
	The video's first frames frames into dst, without re-encoding, checked packet by packet. tick(frames written so far, about;
	how many bytes are still to come), before it begins and every LOOK_EVERY_S.
	"""
	command = [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", source, "-map", "0:v:0", "-c", "copy"]
	if frames < len(packets[1]):
		command += ["-frames:v", str(frames)]
	size = os.path.getsize(source)
	tick(0, size)
	with tempfile.TemporaryFile() as errors:
		proc = subprocess.Popen(command + ["-movflags", "+faststart", "-f", "mp4", dst], stdin=subprocess.DEVNULL,
			stdout=subprocess.DEVNULL, stderr=errors, **segments.LowPriority())
		def look():
			put = min(size, Taken(dst))
			tick(int(frames * put / max(size, 1)), size - put)
		try:
			Wait(proc, look)
		finally:
			End(proc)
		if proc.returncode != 0:
			raise Unwritten("ffmpeg could not copy {}".format(source), errors)
	header, pts, digest = Watched(lambda: Packets(ffmpeg, dst), dst, lambda: tick(frames))
	if header != packets[0] or not np.array_equal(digest, packets[2][:frames]):
		raise MatchError("the copy of {} doesn't hold the same packets".format(source))


def Taken(path):
	# The room a file takes on the disk so far (some file systems set more aside than is written yet)
	try:
		stat = os.stat(path)
	except OSError:
		return 0
	return max(stat.st_size, getattr(stat, "st_blocks", 0) * 512)


def CutsClean(pts, frames):
	"""Whether the video's first frames packets are its first frames frames (B-frames: a later one can be stored first)."""
	return frames == len(pts) or pts[:frames].max() < pts[frames:].min()


class Pixels:
	"""A video's raw frames, one after another, from an ffmpeg that decodes it, in its own pixel format (nothing converted)."""

	def __init__(self, ffmpeg, path, info):
		self.path = path
		self.size = int(info.width * info.height * BYTES[info.pixfmt])
		self.errors = tempfile.TemporaryFile()
		self.proc = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-fps_mode",
			"passthrough", "-f", "rawvideo", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self.errors,
			**segments.LowPriority())
		self.buffer = bytearray(self.size)
		self.view = memoryview(self.buffer)

	def Next(self):
		"""The next frame's bytes (this buffer's, until the next call), or None at the end."""
		got = 0
		while got < self.size:
			n = self.proc.stdout.readinto(self.view[got:])
			if not n:
				break
			got += n
		if got == self.size:
			return self.view
		if self.proc.wait() != 0 or got:
			raise MatchError("ffmpeg could not decode {} to its end: {}".format(self.path, Tail(self.errors)))
		return None

	def Close(self):
		End(self.proc)
		self.errors.close()


def End(proc):
	if proc.poll() is None:
		proc.kill()
	for pipe in (proc.stdin, proc.stdout):
		if pipe is not None:
			try:
				pipe.close()
			except OSError:
				pass
	proc.wait()


def SamplePlaces(info):
	# SAMPLES pixels of the brightness plane, the same in every frame, all over the picture
	return np.random.default_rng(0).choice(info.width * info.height, min(SAMPLES, info.width * info.height), replace=False)


def Colour(details):
	"""
	(range, matrix, primaries, transfer) from the words ffmpeg puts after a video's pixel format, as
	"pc, smpte170m/bt709/iec61966-2-1, progressive"; None for each it doesn't say.
	"""
	extent, names = None, [None] * 3
	for word in details:
		if word in ("tv", "pc"):
			extent = word
		elif word.count("/") == 2:
			names = [None if n in ("unknown", "reserved") else n for n in word.split("/")]
		elif word in ("bt709", "smpte170m", "bt470bg"): # one name for all three
			names = [word] * 3
	return (extent, *names)


def EncodeCommand(ffmpeg, info, rate, gop, crf, dst):
	extent, matrix, primaries, transfer = Colour(info.details)
	if info.pixfmt.startswith("yuvj"):
		extent = "pc"
	pixfmt = info.pixfmt.replace("yuvj", "yuv")
	tags, frames = [], []
	for value, option, name in ((extent, "-color_range", "range"), (matrix, "-colorspace", "colorspace"),
			(primaries, "-color_primaries", "color_primaries"), (transfer, "-color_trc", "color_trc")):
		if value:
			tags += [option, value]
			frames.append("{}={}".format(name, value)) # the frames too, as ffmpeg takes some tags from them (writer.COLOUR_FRAMES)
	return [ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", pixfmt, "-s", "{}x{}".format(info.width,
		info.height), "-r", str(rate)] + (["-color_range", extent] if extent else []) + ["-i", "pipe:0", "-an"] + \
		(["-vf", "setparams=" + ":".join(frames)] if frames else []) + ["-c:v", "libx264", "-preset", PRESET, "-crf",
		str(crf), "-bf", "0", "-g", str(gop), "-pix_fmt", pixfmt] + tags + ["-movflags", "+faststart", "-f", "mp4", dst]


def Reencode(ffmpeg, cam, info, rate, dst, crf=CRF, tick=lambda done: None):
	"""
	cam's kept frames into dst, re-encoded; then dst decoded, and each of its frames held against the one it was made from.
	tick(frames read so far, of both passes). Returns {rms_levels, worst_frame_rms_levels}.
	"""
	if info.pixfmt not in BYTES:
		raise MatchError("{}: its video's pixel format ({}) isn't one campy-match re-encodes ({})".format(cam.name,
			info.pixfmt, ", ".join(BYTES)))
	interval = str(cam.meta.get("keyframeInterval", "None"))
	gop = max(1, int(round(rate * (1.0 if interval == "None" else float(interval)))))
	places = SamplePlaces(info)
	keep, rows = cam.keep, len(cam.trigger)
	was = np.empty((len(keep), len(places)), np.uint8)
	source, errors = Pixels(ffmpeg, cam.video, info), tempfile.TemporaryFile()
	encoder = None
	try:
		encoder = subprocess.Popen(EncodeCommand(ffmpeg, info, rate, gop, crf, dst), stdin=subprocess.PIPE,
			stdout=subprocess.DEVNULL, stderr=errors, **segments.LowPriority())
		at = put = 0
		while True:
			picture = source.Next()
			if picture is None:
				break
			if put < len(keep) and keep[put] == at:
				try:
					encoder.stdin.write(picture)
				except OSError:
					encoder.wait()
					raise Unwritten("ffmpeg could not write {}".format(dst), errors) from None
				was[put] = np.frombuffer(picture, np.uint8)[places]
				put += 1
			at += 1
			tick(at)
		if at != rows or put != len(keep):
			raise MatchError("{}: its video decodes to {} frames, and aligned.csv has {} rows".format(cam.name, at, rows))
		try:
			encoder.stdin.close()
		except OSError:
			pass # it ended before it took the last of them: its exit code says so
		if Wait(encoder, lambda: tick(at)) != 0: # (it moves the whole file by its index once more)
			raise Unwritten("ffmpeg could not write {}".format(dst), errors)
	finally:
		source.Close()
		if encoder is not None:
			End(encoder)
		errors.close()
	return CheckPictures(ffmpeg, cam, info, dst, was, places, lambda done: tick(rows + done))


def CheckPictures(ffmpeg, cam, info, dst, was, places, tick=lambda done: None):
	"""Each of dst's frames against was, the sampled pixels of the frame it was made from."""
	made = videoread.VideoInfo(dst, ffmpeg)
	if (made.width, made.height) != (info.width, info.height) or made.pixfmt not in BYTES:
		raise MatchError("{}: the copy is {}, not {}".format(cam.name, made, info))
	now = np.empty_like(was)
	copy = Pixels(ffmpeg, dst, made)
	try:
		n = 0
		while True:
			picture = copy.Next()
			if picture is None:
				break
			if n < len(was):
				now[n] = np.frombuffer(picture, np.uint8)[places]
			n += 1
			tick(n)
	finally:
		copy.Close()
	if n != len(was):
		raise MatchError("{}: the copy decodes to {} frames, not {}".format(cam.name, n, len(was)))
	off = SquaredOff(now, was)
	worst = int(np.argmax(off))
	if off[worst] > WORST_LEVELS ** 2:
		raise MatchError("{}: the copy's frame {} is not the picture it was made from ({:.0f} gray levels off)".format(cam.name,
			worst, np.sqrt(off[worst])))
	# One frame off, in a still scene, stays within that: its neighbours' pictures must not fit it better
	for a, b, which in ((now[1:], was[:-1], "before"), (now[:-1], was[1:], "after")):
		if len(a) and SquaredOff(a, b).mean() < off.mean() * 0.9 - 0.1:
			raise MatchError("{}: the copy's frames fit the ones just {} better than their own".format(cam.name, which))
	return {"rms_levels": round(float(np.sqrt(off.mean())), 2), "worst_frame_rms_levels": round(float(np.sqrt(off[worst])), 2)}


def SquaredOff(a, b):
	# Each frame's mean squared difference (a block of frames at a time: a day's are 5 million)
	out = np.empty(len(a))
	for i in range(0, len(a), 100000):
		out[i:i + 100000] = ((a[i:i + 100000].astype(np.float32) - b[i:i + 100000]) ** 2).mean(1)
	return out


# ------------------------------------------------------------------ all of it

def MadeFrom(cams):
	"""What the copies are made from, to tell whether a matched folder is of this recording and alignment."""
	out = {}
	for cam in cams:
		stat = os.stat(cam.video)
		out[cam.name] = {"video": os.path.basename(cam.folder) + "/" + os.path.relpath(cam.video, cam.folder).replace(os.sep,
			"/"), "bytes": stat.st_size, "modified_ns": stat.st_mtime_ns, "frames": len(cam.trigger),
			"first_trigger": int(cam.trigger[0]), "last_trigger": int(cam.trigger[-1]),
			"alignment_sha256": hashlib.sha256(np.stack([cam.frame, cam.trigger]).astype("<i8").tobytes() +
				"\n".join(cam.t_s).encode()).hexdigest()}
	return out


def Existing(folder):
	"""matched/'s matched.json, None when there is no matched/. MatchError when matched/ isn't campy-match's."""
	path = os.path.join(folder, MATCHED)
	if not os.path.lexists(path):
		return None
	try:
		with open(os.path.join(path, MATCHED_JSON)) as f:
			made = strictjson.load(f)
	except (OSError, ValueError):
		made = None
	if not isinstance(made, dict) or made.get("schema") != SCHEMA:
		raise MatchError("{} is there and isn't campy-match's (no {} of its own): not touched".format(path, MATCHED_JSON))
	return made


def Lacks(path, made):
	"""Which files of a finished set its folder lacks, by its matched.json (made): every copy, each of its size, and frames.csv."""
	lacks = [] if os.path.isfile(os.path.join(path, FRAMES_CSV)) else [FRAMES_CSV]
	for c in made["cameras"].values():
		try:
			if os.path.getsize(os.path.join(path, c["file"])) != c["bytes"]:
				lacks.append(c["file"])
		except OSError:
			lacks.append(c["file"])
	return lacks


def Whole(path, made):
	try:
		return not Lacks(path, made)
	except (KeyError, TypeError, AttributeError):
		return False


def Sha256(path):
	with open(path, "rb") as f:
		return hashlib.file_digest(f, "sha256").hexdigest()


def Ours(path, made):
	"""
	Which files of the finished set in path are campy-match's, by its matched.json (made): a function of a file's path in there,
	"/" between. Not a frames.csv that was changed since, or can have been, in a set that doesn't say what it was (made before 2
	January 2027): somebody can have scored behaviour in it.
	"""
	names = {FRAMES_CSV, MATCHED_JSON, OWNER} | {c.get("file") for c in made.get("cameras", {}).values()}

	def ours(name):
		if name == FRAMES_CSV:
			try:
				return Sha256(os.path.join(path, name)) == made.get("frames_csv_sha256")
			except FileNotFoundError:
				return True
			except OSError:
				return False
		return name in names
	return ours


def Files(path):
	"""
	(what is in the folder path, "/" between; and what macOS and Windows left there by themselves). A folder that can't be looked
	into, or a link to one, is in it by its own name.
	"""
	found, litter = [], []

	def Name(full):
		return os.path.relpath(full, path).replace(os.sep, "/")
	for root, folders, names in os.walk(path, onerror=lambda e: found.append(Name(e.filename))):
		found += [Name(os.path.join(root, n)) for n in folders if os.path.islink(os.path.join(root, n)) or os.path.isjunction(
			os.path.join(root, n))]
		for n in names:
			(litter if n.lower() in LITTER or n.startswith("._") else found).append(Name(os.path.join(root, n)))
	return sorted(found), litter


def Strangers(path, made):
	"""MatchError when the set in path holds anything campy-match didn't make (a project saved there): it is never removed."""
	ours = Ours(path, made)
	others = [n for n in Files(path)[0] if not ours(n)]
	if others:
		raise NotNow("matched/ also holds files that campy-match didn't make ({}), and making the copies again would "
			"remove them: move them elsewhere first".format(Few(others)))


def Few(names):
	names = [n + " (changed since, as far as is known)" if n == FRAMES_CSV else n for n in names]
	return ", ".join(names[:5]) + (", and {} more".format(len(names) - 5) if len(names) > 5 else "")


def Clear(path, ours, log):
	"""
	Removes a folder of copies that is no longer wanted, file by file: only those that ours(its path in there) says are
	campy-match's. Another program can have saved something there at any moment, up to now: that stays. Its matched.json goes
	last, as it says which are whose. What stayed that isn't campy-match's.
	"""
	found, litter = Files(path)
	kept, left = [n for n in found if not ours(n)], False
	for name in litter + sorted((n for n in found if ours(n)), key=lambda n: n == MATCHED_JSON):
		if name == MATCHED_JSON and left:
			continue
		try:
			os.remove(os.path.join(path, *name.split("/")))
		except FileNotFoundError:
			pass
		except OSError:
			left = True
	for root, _, _ in os.walk(path, topdown=False):
		try:
			os.rmdir(root) # (refused when there is anything in it)
		except OSError:
			pass
	if os.path.isdir(path):
		kept = [n for n in Files(path)[0] if not ours(n)] # (one saved meanwhile too)
	if kept:
		log("{} holds files that campy-match didn't make ({}): they are kept there. Move them elsewhere, then delete that "
			"folder.".format(path, Few(kept)))
	elif os.path.lexists(path):
		log("Could not remove all of {}, copies from before: delete it by hand.".format(path))
	return kept


def Unfinished(name):
	# Ours, for a folder that was being written when its run was stopped: nothing in it says what was made yet
	return name in (OWNER, FRAMES_CSV, MATCHED_JSON) or name.count("/") == 1 and name.endswith(".matched.mp4")


def Replaced(folder):
	return sorted(glob.glob(glob.escape(os.path.join(folder, REPLACED)) + "*"))


def ClearReplaced(folder, log):
	"""The sets that a run stopped as it replaced them left (PutInPlace): what campy-match made of them."""
	for path in Replaced(folder):
		try:
			with open(os.path.join(path, MATCHED_JSON)) as f:
				ours = Ours(path, strictjson.load(f))
		except (OSError, ValueError, AttributeError):
			ours = lambda name: False # it goes last: what is still there isn't campy-match's # noqa: E731
		Clear(path, ours, log)


class Claim:
	"""
	The folder the copies are written in, made by this run and by no other: two at once (one by hand beside the panel's) would
	clear each other's. Whether another one is at work is known by a lock that it holds to its end, which the system lets go of
	with it, however it ends (post.CopyLock). Not by its process's number and start: a number is used again, and on Linux the
	start moves when the computer's clock is set. A folder that a killed run left is moved out of the way and cleared.
	"""

	def __init__(self, folder, log):
		from campy import post
		self.path, self.log = os.path.join(folder, WRITING), log
		self.made = self.placed = False # the folder is there, and ours; it has got its name, matched
		self.owner = None # what OWNER says in it, once it does
		self.lock = post.CopyLock(folder)
		self.lock.path += ".match" # one of its own beside that of the recording's copies: a copy can run meanwhile
		try:
			if not self.lock.Take("campy-match", stop=lambda: True):
				pid = self.lock.Read()[1].get("pid")
				raise NotNow("another campy-match is making them now{}".format(" (process {})".format(pid) if pid else ""))
			while True:
				try:
					os.mkdir(self.path)
					self.made = True
					break
				except FileExistsError:
					self.Refuse()
				aside = Free(self.path + ".left")
				try:
					os.replace(self.path, aside)
				except FileNotFoundError:
					continue # deleted just now
				Clear(aside, Unfinished, log)
			owner = {"host": platform.node(), "pid": os.getpid(), "started": psutil.Process().create_time(),
				"lock": self.lock.path, "run": uuid.uuid4().hex}
			with open(os.path.join(self.path, OWNER), "w") as f:
				strictjson.dump(owner, f)
			self.owner = owner # (there, whole: until then the folder is known for this run's without)
		except BaseException:
			self.Leave()
			raise

	def Refuse(self):
		# MatchError unless the run that made it is known to have ended. This one has the lock: no other of this user's is at work
		try:
			with open(os.path.join(self.path, OWNER)) as f:
				owner = strictjson.load(f)
			host, pid, started, lock = owner["host"], int(owner["pid"]), float(owner["started"]), owner.get("lock")
		except FileNotFoundError:
			if not os.path.isdir(self.path):
				return # gone meanwhile
			host = None
		except (OSError, ValueError, KeyError, TypeError, AttributeError):
			host = None
		if host != platform.node():
			raise NotNow("{} is there: another campy-match is writing it{}, or was stopped as it did. If none is running, "
				"delete that folder".format(self.path, " on another computer" if host else ""))
		if lock == self.lock.path:
			return
		try: # another user's on this computer, with a lock where this one can't see it; or an earlier campy's, without any
			running = psutil.pid_exists(pid) if lock else abs(psutil.Process(pid).create_time() - started) < 2
		except psutil.NoSuchProcess:
			running = False
		except psutil.Error:
			running = True
		if running:
			raise NotNow("another campy-match is making them now (process {}). If that process is another program by now, "
				"delete {}".format(pid, self.path))

	def Mine(self):
		"""
		Whether the folder is still the one this run made. A person at another computer, where no campy-match is seen running, can
		have deleted it, as they are told to when one was stopped, and started another.
		"""
		for attempt in range(LOOKS):
			try:
				with open(os.path.join(self.path, OWNER)) as f:
					return strictjson.load(f) == self.owner
			except (FileNotFoundError, NotADirectoryError, ValueError):
				return False
			except OSError: # a virus scanner has it open, a share didn't answer just then: no reason to give up hours of work
				if attempt < LOOKS - 1:
					time.sleep(0.5)
		return False

	def Check(self):
		if not self.Mine():
			raise NotNow("{} isn't the folder this run made any more: it was deleted, or another campy-match, on another computer maybe, "
				"has it now. Nothing kept of this run".format(self.path))

	def Leave(self):
		if self.made and not self.placed and (self.owner is None or self.Mine()):
			Clear(self.path, Unfinished, self.log)
		self.lock.Release()


def Free(path):
	# path, or path-2, path-3, ...: the first that isn't there
	n, free = 1, path
	while os.path.lexists(free):
		n += 1
		free = "{}-{}".format(path, n)
	return free


def WriteFrames(path, cams, plan):
	with open(path, "w", newline="", encoding="utf-8") as f:
		w = csv.writer(f)
		w.writerow(["matched_frame", "trigger", "t_s"] + [what + cam.name for cam in cams for what in ("frame:",
			"video_frame:")]) # the camera's name last: cameras "Top" and "Top_video" get columns of their own
		columns = [c.tolist() for cam in cams for c in (cam.frame[cam.keep], cam.keep)]
		w.writerows(zip(range(len(plan.trigger)), plan.trigger.tolist(), plan.t_s, *columns))


def Run(folder, leave_out=(), max_lost=None, crf=CRF, force=False, log=print, progress=None, stop=None, ffmpeg=None):
	"""
	Writes <folder>/matched (see the top of this file). progress(text, fraction). stop(): True ends it, nothing kept.
	Returns (what it did, in a sentence, matched.json's content). MatchError: nothing was written, and why.
	"""
	folder = os.path.abspath(folder)
	ffmpeg = ffmpeg or segments.FfmpegExe()
	before = Existing(folder)
	cams, out, alignment = ReadCameras(folder, leave_out)
	period = float(alignment["trigger_period_s"])
	plan = Plan(cams)
	plan.Check(period, max_lost)
	made_from = MadeFrom(cams)
	if before is not None and not force:
		if before.get("made_from") == made_from and before.get("crf") == crf and Whole(os.path.join(folder, MATCHED),
				before):
			return "matched already ({:,} frames in each of {} cameras)".format(len(plan.trigger), len(cams)), before
		raise MatchError("matched/ is there already, made from other videos, cameras or settings, or lacks a copy: --force "
			"makes it again in its place")
	if before is not None:
		Strangers(os.path.join(folder, MATCHED), before)
	rates = set(float(cam.meta["frameRate"]) for cam in cams)
	if len(rates) != 1: # campy-align refuses those
		raise MatchError("the cameras have different frame rates ({})".format(", ".join("{:g}".format(r) for r in rates)))
	rate = rates.pop()

	n = len(plan.trigger)
	log("{:,} triggers that all {} cameras have a frame for: the copies' frames.".format(n, len(cams)) + (" {:,} more that "
		"some camera lacks are in none ({}).".format(plan.lost, ", ".join("{} lacks {:,}".format(c, k) for c, k in
		plan.without.items() if k)) if plan.lost else "") + (" {:,} more had no frame in any camera (the trigger paused, or "
		"they all missed it).".format(plan.nobodys) if plan.nobodys else ""))
	for name, why in out.items():
		log("{}: not matched: {}.".format(name, why))

	table = n * (30 + 20 * len(cams)) # frames.csv's bytes, at most about
	need = KEEP_FREE_BYTES + table
	for cam in cams:
		cam.first = np.array_equal(cam.keep, np.arange(n)) # its video's first n frames
		need += os.path.getsize(cam.video) * (1 if cam.first else 2)

	made = {"schema": SCHEMA, "what": "Copies of the recording's videos, all equally long: frame i is the same trigger in "
		"every camera (frames.csv). The recording's own videos, with every frame, are in ../<camera>.",
		"campy": Version(), "frames": n, "frame_rate": rate, "trigger_period_s": period, "crf": crf,
		"triggers_left_out": plan.lost, "left_out_because_of": {c: k for c, k in plan.without.items() if k},
		"left_out_ranges": plan.LostRanges(), "triggers_no_camera_has": plan.nobodys, "cameras": {}, "cameras_not_matched": out, "made_from": made_from}
	whole = sum(len(cam.trigger) + n for cam in cams)
	did, said, looked = [0], [time.monotonic()], [time.monotonic()]
	t0 = time.monotonic()
	claim = None
	try:
		claim = Claim(folder, log)
		writing = claim.path
		if Existing(folder) != before:
			raise NotNow("another campy-match has just made matched/")
		if before is not None: # (else what is there can be the only whole set: until this one is)
			ClearReplaced(folder, log)
		free = shutil.disk_usage(folder).free # once what stopped runs left is gone
		if free < need:
			raise NoRoom("not enough free space: about {:.1f} GB needed, {:.0f} of them to stay free, and {:.1f} GB "
				"free{}".format(need / 1e9, KEEP_FREE_BYTES / 1e9, free / 1e9, ". {} takes some of it: copies from before, which go once new "
				"ones are made. Look what else is in it before you delete it".format(left[0]) if (left := Replaced(folder)) else ""))

		def Room(coming):
			# Looked at again all along, with what is still to be written: a recording can fill the disk meanwhile
			looked[0] = time.monotonic()
			claim.Check()
			if shutil.disk_usage(folder).free - coming < KEEP_FREE_BYTES:
				raise NoRoom("stopped, as the disk {} less than {:.0f} GB free: nothing kept".format("would have" if coming else
					"has", KEEP_FREE_BYTES / 1e9))
		for cam in cams:
			def tick(done, coming=None, cam=cam):
				if stop and stop():
					raise Stopped("stopped (Ctrl-C): nothing kept")
				if coming is not None or time.monotonic() - looked[0] > LOOK_EVERY_S: # (None: how large a re-encoded copy
					Room(coming or 0) # gets isn't known beforehand)
				if progress and time.monotonic() - said[0] > SAID_EVERY_S:
					said[0] = time.monotonic()
					progress("matching {}: {:.0f} %".format(cam.name, 100 * done / (len(cam.trigger) + n)), (did[0] + done) / whole)
			tick(0)
			claim.Check()
			where = os.path.join(writing, os.path.basename(cam.folder))
			os.mkdir(where) # (never the folder it is in: that is there, or this run has none any more)
			stem = os.path.splitext(os.path.basename(cam.video))[0]
			name = (stem[:-len(".joined")] if stem.endswith(".joined") else stem) + ".matched.mp4"
			record = {"file": os.path.basename(cam.folder) + "/" + name, "recorded_frames": len(cam.trigger),
				"left_out_frames": len(cam.trigger) - n}
			record.update(MakeCopy(ffmpeg, cam, rate, n, os.path.join(where, name), crf, tick, log))
			record["bytes"] = os.path.getsize(os.path.join(where, name))
			made["cameras"][cam.name] = record
			did[0] += len(cam.trigger) + n
			log("{}: {}".format(cam.name, "copied without re-encoding" if record["how"] == "copied" else "re-encoded, "
				"{:.1f} gray levels from the recorded video on average".format(record["rms_levels"])) + (", {:,} of its "
				"{:,} frames left out".format(record["left_out_frames"], len(cam.trigger)) if record["left_out_frames"] else ""))
		if MadeFrom(cams) != made_from:
			raise MatchError("a video changed while it was copied: nothing kept")
		Room(table)
		made["seconds"] = round(time.monotonic() - t0, 1)
		WriteFrames(os.path.join(writing, FRAMES_CSV), cams, plan)
		made["frames_csv_sha256"] = Sha256(os.path.join(writing, FRAMES_CSV))
		with open(os.path.join(writing, MATCHED_JSON), "w") as f:
			strictjson.dump(made, f, indent=1)
		kept = PutInPlace(folder, claim, before, made, log)
	except OSError as e:
		raise NotNow("{}: {}".format(type(e).__name__, e)) from e
	except NotNow:
		raise
	except MatchError as e: # in a terminal Ctrl-C reaches ffmpeg too, and ends it first
		if stop and stop():
			raise Stopped("stopped (Ctrl-C): nothing kept") from e
		raise
	finally:
		if claim is not None:
			claim.Leave()
	copied = sum(c["how"] == "copied" for c in made["cameras"].values())
	return "{} cameras' copies in matched/, {:,} frames in each, frame i the same trigger in all; {} without re-encoding, " \
		"{} re-encoded{}{}".format(len(cams), n, copied, len(cams) - copied, "; {:,} triggers some camera lacks left out".format(
		plan.lost) if plan.lost else "", "; not matched: {}".format(", ".join(out)) if out else "") + ("; {} saved in the earlier "
		"copies' folder as it was replaced, and kept: {}".format(Few(kept[1]), kept[0]) if kept else ""), made


def PutInPlace(folder, claim, before, made, log):
	"""
	The finished folder takes the name matched, once it is seen to be this run's still, and whole (made: its matched.json). An
	earlier set (before: its) is moved aside first, whole, and cleared last, so matched is at every moment one whole set or not
	there; it is moved back when the new one doesn't get its name, whatever the reason, and when another program has saved a
	file in it since. (where, what) such a file was still saved there after that, and is kept.
	"""
	from campy import post
	matched, replaced = os.path.join(folder, MATCHED), Free(os.path.join(folder, REPLACED))
	try:
		if before is not None:
			Strangers(matched, before) # saved there while the copies were made
			post.ReplaceRetry(matched, replaced) # (refused on Windows while a program has a file in it open, and tried for 5 s)
			Strangers(replaced, before) # and during those
		claim.Check()
		lacks, ours = Lacks(claim.path, made), Ours(claim.path, made)
		if lacks:
			raise NotNow("{} was deleted from {} before all was done: nothing kept".format(Few(lacks), claim.path))
		others = [n for n in Files(claim.path)[0] if not ours(n)]
		if others: # another run's copy, say, which began there and didn't see in time that it is this one's now
			raise NotNow("{} holds files that this run didn't make ({}): nothing kept".format(claim.path, Few(others)))
		post.ReplaceRetry(claim.path, matched)
		claim.placed = True
	except BaseException as e: # Ctrl-C too
		if before is not None and os.path.lexists(replaced):
			try:
				if os.path.lexists(matched):
					raise OSError("something else has it by now")
				post.ReplaceRetry(replaced, matched)
			except OSError as back:
				raise NotNow("{}. And the earlier copies could not get their name back ({}): they are in {}, with everything else "
					"that was in matched/".format(str(e) or type(e).__name__, back, replaced)) from e
		raise
	try:
		os.remove(os.path.join(matched, OWNER))
	except OSError:
		pass # it is known for campy-match's (Ours)
	if before is None:
		ClearReplaced(folder, log)
		return None
	kept = Clear(replaced, Ours(replaced, before), log)
	return (replaced, kept) if kept else None


def MakeCopy(ffmpeg, cam, rate, n, dst, crf, tick, log):
	"""One camera's copy, checked; how it was made, for matched.json."""
	packets = Watched(lambda: Packets(ffmpeg, cam.video), cam.video, lambda: tick(0))
	if len(packets[1]) != len(cam.trigger):
		raise MatchError("{}: its video has {} frames, and aligned.csv has {} rows".format(cam.name, len(packets[1]),
			len(cam.trigger)))
	if cam.first and CutsClean(packets[1], n):
		try:
			CopyFirst(ffmpeg, cam.video, packets, n, dst, tick)
			EvenlyTimed(ffmpeg, dst, rate, n, lambda: tick(n))
			return {"how": "copied"}
		except NotNow:
			raise
		except MatchError as e: # a container or codec an MP4 doesn't take as it is
			log("{}: not copied as it is ({}): re-encoding it".format(cam.name, e))
	info = videoread.VideoInfo(cam.video, ffmpeg)
	how = Reencode(ffmpeg, cam, info, rate, dst, crf, tick)
	EvenlyTimed(ffmpeg, dst, rate, n, lambda: tick(len(cam.trigger) + n))
	return dict(how, how="re-encoded", encoder="libx264 {} crf {}".format(PRESET, crf))


def Version():
	from campy import manifest
	return manifest.SetupVersion(manifest.CampyRoot()) or manifest.PackageVersion("campy")


def Main(argv=None):
	parser = argparse.ArgumentParser(prog="campy-match", description="Copies of a campy recording's videos, all equally "
		"long, frame i the same trigger in every camera, into <folder>/{}. The recording itself is only read. Run "
		"campy-align first.".format(MATCHED))
	parser.add_argument("folder", help="the recording's folder: videoFolder/<date_time> (sessionFolder), or videoFolder")
	parser.add_argument("--leave-out", action="append", default=[], metavar="CAMERA",
		help="match the other cameras without this one (give it again for another)")
	parser.add_argument("--max-lost", type=float, metavar="PERCENT", help="how much of the triggers may be left out because "
		"some camera has no frame for them (default: {:g} percent, or {:g} s if that is more)".format(MAX_LOST_PERCENT,
		MAX_LOST_S))
	parser.add_argument("--crf", type=int, default=CRF, help="libx264's quality for the videos that must be re-encoded: "
		"lower is nearer to the recorded video and larger (default: %(default)s)")
	parser.add_argument("--force", action="store_true", help="make the copies again in place of the ones there")
	args = parser.parse_args(argv)
	if not 0 <= args.crf <= 51:
		parser.error("--crf: 0 to 51")
	try:
		text, _ = Run(args.folder, args.leave_out, args.max_lost, args.crf, args.force,
			progress=lambda text, fraction: print("{} ({:.0f} % of all)".format(text, 100 * fraction), flush=True))
	except (MatchError, OSError) as e:
		print("campy-match: not matched: {}".format(e), file=sys.stderr)
		return 1
	print(text[0].upper() + text[1:] + ".")
	return 0


if __name__ == "__main__":
	sys.exit(Main())
