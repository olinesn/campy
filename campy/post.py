"""
What runs after a recording has stopped cleanly (campy-session's post:
section), and again by hand:

  campy-session post <recording folder> [--only remux,export] [--force]

Each step is logged (<folder>/logs/post.log, shown as [post] lines) and its
result kept in <folder>/logs/post.json, so running them again does only what
is not done yet. post.json also keeps which frame times they ran on
(frame_times_sha256): when another recording was made in the same folder since
(sessionFolder false), none of them is done, and it gets an id of its own
(Another). In order:

remux    each fragmented MP4 (fragmentedVideo, campy's default: readable after
         a crash) becomes a plain MP4, faststart, without re-encoding:
         ffmpeg -i v.mp4 -map 0 -c copy -movflags +faststart. Fragmented
         files trip some readers and have no frame count in their header.
         The new file is checked before it replaces the old: ffmpeg's
         framemd5 of every packet of both (the same packets, timestamps and
         codec header, line for line), so it is the same video, bit for
         bit. Only then does it replace the fragmented one (remux: true), or
         the fragmented one stays beside it as <name>.fragmented.mp4
         (remux: keep). A check that fails leaves the original as it was,
         and so does a rename Windows refuses (an antivirus scanner or an
         indexer holding a file just closed): each is tried again for a few
         seconds, and in keep mode the original is moved back to its name
         if the copy cannot take it. One video that fails does not stop the
         others.
         Each needs free space for one more copy of the video it remuxes;
         without it, that video is skipped, and said.
join     each camera whose ffmpeg was restarted during the recording
         (restartFfmpeg: its video in several files, 0.mp4, 0.part2.mp4,
         ..., and a segments.csv) gets them joined into one plain MP4,
         0.joined.mp4, without re-encoding (ffmpeg's concat demuxer, -c
         copy, +faststart; auto_convert off, which would otherwise put the
         codec header into the first packet), for the tools that read one video per camera
         (campy-live-export, so LUC3D; campy-label-pack, campy-synctest).
         Checked before it is kept: every packet of the joined video is the
         files' packets in order (ffmpeg's framemd5: same size and hash),
         and their number is frametimes.npy's rows. For a camera that did
         not close its recording (a crash: run with --force), the rows of
         frames its files hold, read from their packets
         (segments.HeldRows): the frames still queued when it was cut short
         are left out, and said. Files whose codec
         headers differ are not joined (a lossless join keeps the first's
         only), and a file that holds no frame is left out. The files stay
         as they are. Needs free space for one more copy of the files.
align    campy-align (campy/align.py): every camera on the trigger's
         timeline, aligned.csv in each camera's folder and alignment.json
         in the recording's. It says where the trigger paused (no camera
         has a frame for some pulses: every frame after is later than its
         number says) and which camera missed pulses the others got.
         Skipped with no triggered camera and no RatCam (nothing to align
         to). Done is done even when the trigger paused: it is said, here
         and in alignment.json, and the recording watch said it as it
         happened.
audio    with RECORDER's audio (an avisoft: section, campy/avisoft.py: audio/)
         and the trigger's sync line (syncPin: sync.json): campy-syncmatch
         reads the sync pulses from bit 0 of each .wav file of the sync
         channel's folder (avisoft.sync_channel: audio/ch1/), the
         UltraSoundGate's digital input, and puts every camera frame on the
         audio's clock: <wav>_frames.csv (frame k, from 0, is aligned.csv's
         trigger k + 1), with <wav>_syncmatch.csv and .json (each pulse, the
         fit, the clock's drift). Each .wav file is matched on its own (RECORDER
         may split a long recording). It says each dropout RECORDER logged
         (its ch<n>.log): the audio's clock jumps there. Skipped without
         audio or sync.json. Before all that, with or without sync.json, a
         .wav file that RECORDER never finished (it was killed or crashed)
         gets the header it lacks (avisoft.Mended); one that can't fails
         the step, said why and what to do.
calibrate  a calibration recording's calibration.toml, by calibrat3 (StepCalibrate).
         When a camera lost a frame (align's result), from campy-match's copies,
         made first. A recording those can't be made for, or a calibration
         whose worst camera is over 1 px off, is refused: the step fails, and
         live tracking doesn't start with it, nor with an older one by itself
         (campy/calibrate.py's Newest). It says which cameras moved since the
         calibration before it.
         With post: store_calibrations:, it is then stored in that shared
         folder too (campy/calibrationstore.py), which the step waits for at
         most 10 s: what can't be stored yet is tried again by the panel.
moved    whether a camera moved since the calibration that campy-live tracked
         the recording in 3D with, by the animals themselves
         (campy/movedcameras.py): each camera is hidden in turn, and where
         the others put the animals is compared with where it saw them. The
         result goes into the folder (moved_cameras.json) and beside that
         calibration (<calibration>.moved.json), so that the next start
         asks about it (calibrate.DoubtOf); a later recording with every
         camera in place takes it back. A few seconds. Skipped without
         campy-live or 3D, and when it can't be told, said why (fewer than 3
         cameras, too few animals).
cage     the cage from the box's own 1-inch grid (campy-cage, campy/cagegrid.py),
         when campy-live tracked the recording in 3D and that calibration has
         no cage yet (post: cage: {size: [W, D]}, inches): so the first
         recording after a new (daily) calibration makes the cage every later
         one uses, with no clicking. Skipped for a calibration recording (its
         board stays in the pictures), and when the calibration has a cage
         already, clicked or made from the grid: a cage is never replaced.
         campy-cage writes it to a file of its own, put in place only if no
         cage was drawn meanwhile. Its refusals (camera names that look
         swapped: exit 3; a fit whose grid misses the cameras' lines: exit 4)
         are the step's result, skipped with why and its check pictures, and
         the next recording with that calibration tries again.
export   campy-live-export, in campy-live's environment, when campy-live ran
         (campy-live.npy in the folder). A campy-live started again during
         the recording (campy-session's live.restart) left one log per run
         (campy-live.part2.npy, ...): they are joined into one first, in
         logs/, and that copy removed once exported.
match    copies of the videos that match frame by frame (campy-match,
         campy/match.py), only with post: match: true: matched/<camera>/, all
         equally long, frame i the same trigger in every camera, for tools
         that pair videos by frame number. A trigger some camera has no
         frame for is in none of them; the recording's own videos stay as
         they are. From align's result only: where that isn't sure, nothing
         is written, and the step fails, said why.
copy     the whole folder to copy.to/<folder's name>: robocopy on Windows,
         rsync elsewhere (or a plain copy when there is no rsync), then every
         file checked byte for byte: read again on both sides and compared
         (campy/copycheck.py), each file's result and SHA-256 in post.json
         and post.log. One file that differs or is missing fails the step.
         A check stopped part way (Ctrl-C) fails it too, said as stopped and
         not finished: a file it didn't compare to its end is "stopped",
         counted neither the same nor not, and nothing is deleted.
         Never into another recording's copy: a copy.to/<folder's name>
         that holds files but not this recording's id (post.json's, put
         into the copy's folder first) is another recording of the same
         name (sessionFolder false, two rigs starting in the same second)
         or one not known to be this one's, and fails the step, nothing
         copied or deleted. This one's own copy from before is copied into.
         Then post's own logs, written after the check, are copied again
         and checked too. A step that fails or is stopped (Ctrl-C, the
         panel closing) puts its result into the copy's logs too, so the
         copy's post.json never stays at running once the step has ended,
         wherever the copy's folder can still be reached; one cut short by
         a kill says running, never done. To an rsync address ([user@]host:/path) the copy
         isn't read back. Nothing is deleted here, unless campy-session post
         is given --delete-after-verify (or the config's
         copy.delete_after_verify): then, once every file is the same in the
         copy, the recording's folder is deleted from this computer, if its
         copy is truly elsewhere (not on the recording's own disk: a share's
         empty mount point, the share not mounted, keeps it, said why, and
         so does this computer's own share, from localhost, a loopback
         address or its own name; a second local disk is elsewhere), no program has a file in it open
         and nothing in it changed since the check (copycheck.Delete): a
         recording is deleted only once its copy is checked in full and is
         on another disk. A recording that didn't stop cleanly
         is never deleted, even with --force. The panel's copies do the
         same with the page's box ticked. campy-session's own post-steps
         (campy-session run) never delete.
         One copy of a recording at a time, between processes (CopyLock: an
         OS lock that ends with its holder, kept in campy's status folder,
         not the recording's): a copy by hand beside the panel's waits for
         it, saying so once, then finds it done, or the folder deleted by it
         (CopiedMeanwhile), and says that, not that files are missing. The
         lock is the recording's folder's, whatever path reaches it (a link,
         a bind mount, another drive letter: CopyLockKey). A copy waiting
         never ends the other, but says when it seems stalled (nothing
         copied or checked for 15 minutes), who holds it and how to end it.
run      the config's own commands, each with {folder} replaced by the
         recording's folder, in a shell; one that fails is said, and the
         next runs.

They run only after a clean stop: campy-acquire ended with exit code 0
(campy-session's launcher.json says so), or, for a recording made without
campy-session, every camera's metadata.csv has its totals and no
cameraError, videoError or frameTimesError. Otherwise each is skipped, with why and the
command that runs them anyway (--force) once the recording has been looked
at. A crashed recording keeps its fragmented videos, which are readable up to
their last second.

While they run, the computer is kept out of sleep and standby (keepAwake, as
campy-acquire keeps it while it records: campy/keepawake.py), and it is let
go when they end, however they end. campy-acquire's request ends with the
recording, so a PC whose sleep timeout isn't Never, with nobody touching it,
would otherwise sleep through them: on a Dell Pro Tower Plus with Modern
Standby (12 December 2026), the steps after a 20-minute recording went into
standby 5 s into their audio step and finished 21 hours later, when the PC
next woke for long enough. The request is the recording's, screen included: Windows
lists it as "campy is running the steps after a recording" (powercfg
/requests, as administrator).
"""

import argparse, contextlib, csv, glob, hashlib, io, json, os, re, shlex, shutil, struct, subprocess, sys, threading, time, uuid
from datetime import datetime

from campy import align, avisoft, copycheck, keepawake, manifest, newfiles, segments, strictjson

POST_LOG, POST_JSON = "post.log", "post.json"
POST_OWN = ("logs/" + POST_LOG, "logs/" + POST_JSON, "logs/" + POST_JSON + ".tmp") # written to as the copy runs
STEPS = ("remux", "join", "align", "calibrate", "moved", "cage", "audio", "export", "match", "copy", "run")
# A recording with the panel's Video switch off (no cameras: the Pico and SpikeGLX): the steps that don't need videos
NO_VIDEO_STEPS = ("copy", "run")
VIDEO_EXTENSIONS = (".mp4", ".m4v", ".mov")
SPARE_BYTES = 200 * 1024 ** 2 # left free on the disk besides the remuxed copy
AWAKE_REASON = "campy is running the steps after a recording" # their keepAwake request, as Windows lists it


class PostError(Exception):
	pass


def Stamp(t=None):
	return datetime.fromtimestamp(time.time() if t is None else t).astimezone().isoformat(timespec="seconds")


class Log:
	"""post.log in the folder's logs/, each line also shown here as [post]."""

	def __init__(self, folder, out=None):
		self.path = os.path.join(folder, "logs", POST_LOG)
		os.makedirs(os.path.dirname(self.path), exist_ok=True)
		self.out = out or sys.stdout
		self.on_line = None # Run's: each line also becomes the running step's latest, for the panel

	def Say(self, text):
		for line in str(text).splitlines() or [""]:
			try:
				with open(self.path, "a", encoding="utf-8") as f:
					f.write("{} {}\n".format(Stamp(), line))
			except OSError:
				pass
			self.out.write("[post] {}\n".format(line))
			if self.on_line is not None:
				self.on_line(line.strip(), None)
		self.out.flush()

	def Progress(self, text, fraction):
		# How far the running step has got (0-1), with what it says: post.json, for the panel's progress bar
		self.Say(text)
		if self.on_line is not None:
			self.on_line(str(text).strip(), fraction)


# ------------------------------------------------------------------ clean stop

# FinishCopy's why, for a recording never deleted
UNCLEAN_KEPT = "kept here: the recording didn't stop cleanly:"
FRAMELESS_KEPT = "kept here: no frames in the whole recording from"
# The only files a start that failed before campy-acquire ran leaves (launcher.json, logs/, RECORDER's settings and
# logs in audio/): a file of any other kind is something recorded (a video, a .wav, SpikeGLX's .bin, campy-live's .npy)
# .ready and .stop: campy-live's and campy-box's ready files, and the stop files campy-session writes them (campy-box
# doesn't remove its own)
SETUP_ONLY = (".json", ".yaml", ".yml", ".log", ".ini", ".txt", ".ready", ".stop")


def ReadHeld(read, path, left=None):
	"""
	read(path). A file that can't be opened for a moment (Windows: an antivirus scanner or a copy program holds it) is tried
	again, for ~5 s; left: [the tries left], shared by several files. The steps after a recording were skipped for one held as
	it ended. One that isn't there is not waited for, nor one "in" a plain file (FrameTimes asks for session.json/frametimes.npy
	too, which Linux and macOS call NotADirectoryError, Windows FileNotFoundError).
	"""
	left = [REPLACE_TRIES] if left is None else left
	while True:
		try:
			return read(path)
		except (FileNotFoundError, NotADirectoryError):
			raise
		except OSError:
			left[0] -= 1
			if left[0] <= 0:
				raise
			time.sleep(REPLACE_WAIT_S)


def Refused(folder, left=None):
	"""manifest.NotStarted, its session.json tried again while another program holds it (ReadHeld); then OSError."""
	return ReadHeld(lambda path: manifest.NotStarted(path, held=True), folder, left)


def NothingRecorded(folder):
	"""
	Why nothing was recorded in folder, or "": a start that failed before
	campy-acquire ran (RECORDER didn't start, campy-live didn't when it was
	required), its launcher.json naming no campy-acquire and the folder holding
	only what campy-session writes before it (SETUP_ONLY), and campy-box's
	logs (newfiles.BOX_LOGS: its task starts at the first camera frame, so
	with no campy-acquire it never ran). Seen on the Dell Pro Tower Plus on
	2026-12-17: two such folders, copied to the share by the panel, were taken
	for recordings whose videos had been deleted. Never "" for a folder
	holding anything else, nor with the Video switch off (the Pico and
	SpikeGLX record then), nor when launcher.json or session.json can't be read. Also a
	recording that requireAllCameras kept from starting (manifest.NotStarted),
	whatever frames came meanwhile: "no recording was made" when some did. Before
	December 2026 a start stopped as campy-box set its board up (the page's
	Stop, Ctrl-C) was taken for a recording: its stop file and campy-box's
	logs counted as recorded files.
	"""
	try:
		refused = Refused(folder)
	except OSError:
		return "" # it can't be told
	if refused:
		why = "; ".join("{}: {}".format(name, why) for name, why in refused["missing"].items()) or refused["why"]
		return "{}: requireAllCameras is on, and not every camera was ready ({}){}".format("no recording was made" if
			refused["frames"] else "nothing was recorded", why, ", though {} frames came while campy waited".format(
			refused["frames"]) if refused["frames"] else "")
	try:
		with open(os.path.join(folder, "launcher.json")) as f:
			status = strictjson.load(f)
	except (OSError, ValueError):
		return ""
	if not isinstance(status, dict) or status.get("video") is False or (status.get("parts") or {}).get("acquire"):
		return ""
	box = os.path.normcase(os.path.join(os.path.abspath(folder), os.path.dirname(newfiles.BOX_LOGS)))
	for root, _, files in os.walk(folder):
		here = os.path.normcase(os.path.abspath(root))
		if here == box or here.startswith(box + os.sep):
			continue
		if any(os.path.splitext(name)[1].lower() not in SETUP_ONLY for name in files):
			return ""
	problems = [p.get("text") for p in status.get("problems") or [] if isinstance(p, dict) and p.get("text")]
	return "nothing was recorded: campy-acquire never started" + (" ({})".format(problems[0]) if problems else "")


def CleanStop(folder):
	"""(clean, why not): whether the recording in folder stopped cleanly."""
	left = [REPLACE_TRIES]

	def Read(read, path):
		return ReadHeld(read, path, left)

	def Launcher(path):
		with open(path) as f:
			return strictjson.load(f)

	try:
		refused = Refused(folder, left)
	except OSError as e:
		return False, "its session.json cannot be read ({})".format(e)
	if refused:
		return False, NothingRecorded(folder) or refused["why"] # the cameras that were ready closed cleanly: not a recording even so
	launcher = os.path.join(folder, "launcher.json")
	if os.path.isfile(launcher):
		try:
			status = Read(Launcher, launcher)
		except (OSError, ValueError) as e:
			return False, "its launcher.json cannot be read ({})".format(e)
		if status.get("video") is False:
			# The panel's Video switch off: no cameras; clean when the Pico finished its session and SpikeGLX stopped
			end = status.get("no_video_end") or {}
			if not end:
				return False, "the Pico's session had not ended when campy-session last wrote launcher.json"
			return bool(end.get("clean")), end.get("why")
		acquire = (status.get("parts") or {}).get("acquire") or {}
		code = acquire.get("exit_code")
		if not acquire:
			# Never started: not a recording stopped part way (the text said "campy-session stopped while it
			# recorded?" for a start RECORDER refused, 2026-12-17)
			return False, NothingRecorded(folder) or "campy-acquire never started"
		if acquire.get("state") != "ended":
			return False, "campy-acquire had not ended when campy-session last wrote launcher.json (campy-session " \
				"stopped while it recorded?)"
		if code != 0:
			return False, "campy-acquire ended with exit code {}".format(code)
	problems = []
	cameras = Cameras(folder)
	if not cameras:
		return False, "it has no camera folders with a metadata.csv"
	for name, meta in cameras.items():
		try:
			values = Read(Metadata, meta)
		except OSError as e:
			problems.append("whether {} closed its video can't be told: its metadata.csv can't be read ({})".format(name,
				e.strerror or e))
			continue
		if "framesWritten" not in values:
			problems.append("{} stopped without closing (no totals in its metadata.csv)".format(name))
		for key in ("cameraError", "videoError", "frameTimesError"):
			if values.get(key):
				problems.append("{}: {}".format(name, values[key]))
	return (not problems), "; ".join(problems)


def NoFrames(folder):
	"""
	The cameras that closed without having saved a single frame (framesWritten 0): their trigger's cable out, say. Not one
	whose metadata.csv can't be opened just now: CleanStop, asked first, calls that recording not cleanly stopped.
	"""
	empty = []
	for name, meta in Cameras(folder).items():
		try:
			if str(Metadata(meta).get("framesWritten")) == "0":
				empty.append(name)
		except OSError:
			pass
	return empty


def Cameras(folder):
	# camera name: its metadata.csv, for each camera folder of the recording
	found = {}
	for meta in sorted(glob.glob(os.path.join(glob.escape(folder), "*", "metadata.csv"))): # "M12 [ChR2]" is a name
		found[os.path.basename(os.path.dirname(meta))] = meta
	return found


def Metadata(path):
	# metadata.csv's key, value rows (campy writes one per line); none without the file. OSError when it is there and
	# can't be opened (another program holds it): that is not a camera without totals
	values = {}
	try:
		with newfiles.ReadMetadataText(path) as f:
			for row in csv.reader(f):
				if len(row) >= 2 and row[0]:
					values[row[0]] = row[1]
	except (FileNotFoundError, csv.Error):
		pass
	return values


# ------------------------------------------------------------------ remux

def Fragmented(path):
	"""Whether an MP4/MOV is fragmented: a moof box among its top-level boxes (read from their headers only)."""
	try:
		size = os.path.getsize(path)
		with open(path, "rb") as f:
			at = 0
			while at + 8 <= size:
				f.seek(at)
				head = f.read(16)
				n, kind = struct.unpack(">I4s", head[:8])
				if kind == b"moof":
					return True
				if n == 1 and len(head) == 16:
					n = struct.unpack(">Q", head[8:16])[0]
				elif n == 0:
					break
				if n < 8:
					break
				at += n
	except (OSError, struct.error):
		return False
	return False


def Videos(folder):
	# Every camera's videos: in its folder, and in calibration_images/
	videos = []
	for camera in sorted(Cameras(folder)):
		for sub in ("", "calibration_images"):
			for path in sorted(glob.glob(os.path.join(glob.escape(os.path.join(folder, camera, sub)), "*"))):
				name = os.path.basename(path)
				if os.path.isfile(path) and name.lower().endswith(VIDEO_EXTENSIONS) and not segments.NotTheVideo(name):
					videos.append(path)
	return videos


def Ffmpeg(path=None):
	if path:
		return path
	if os.environ.get("IMAGEIO_FFMPEG_EXE"):
		return os.environ["IMAGEIO_FFMPEG_EXE"]
	import imageio_ffmpeg
	return imageio_ffmpeg.get_ffmpeg_exe()


def Packets(ffmpeg, path):
	"""ffmpeg's framemd5 of every packet of every stream, as lines (its own version line left out)."""
	out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0", "-c", "copy", "-f", "framemd5", "-"],
		capture_output=True, text=True)
	if out.returncode != 0:
		raise PostError("ffmpeg could not read {}: {}".format(path, out.stderr.strip()[-500:]))
	return [line for line in out.stdout.splitlines() if not line.startswith("#software")]


REPLACE_TRIES = 50 # Windows: a rename an antivirus scanner or an indexer refuses is tried again, for ~5 s
REPLACE_WAIT_S = 0.1
READ_RETRY = sys.platform == "win32" # Load: a post.json Windows refuses to open for a moment is tried again


def ReplaceRetry(src, dst):
	# os.replace, tried again for a moment on Windows, where another program holding either file refuses it
	for attempt in range(REPLACE_TRIES):
		try:
			os.replace(src, dst)
			return
		except PermissionError:
			if attempt == REPLACE_TRIES - 1:
				raise
			time.sleep(REPLACE_WAIT_S)


def Remux(path, ffmpeg, keep=False, log=None):
	"""
	Remuxes one fragmented video into a plain one, checked packet by packet.
	Returns what it did, in a sentence. Raises PostError when it could not
	(the original is then as it was).
	"""
	stem, ext = os.path.splitext(path)
	tmp = "{}.remux-tmp{}".format(stem, ext)
	free = shutil.disk_usage(os.path.dirname(path)).free
	size = os.path.getsize(path)
	if free < size + SPARE_BYTES:
		raise PostError("not enough free space to remux {} ({:.1f} GB needed, {:.1f} GB free): skipped".format(
			path, (size + SPARE_BYTES) / 1e9, free / 1e9))
	if os.path.exists(tmp):
		os.remove(tmp) # left by a remux that was stopped: never the video itself
	t0 = time.monotonic()
	fmt = "mov" if ext.lower() == ".mov" else "mp4"
	out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0", "-c", "copy",
		"-movflags", "+faststart", "-f", fmt, tmp], capture_output=True, text=True)
	try:
		if out.returncode != 0:
			raise PostError("ffmpeg could not remux {}: {}".format(path, out.stderr.strip()[-500:]))
		before, after = Packets(ffmpeg, path), Packets(ffmpeg, tmp)
		if before != after:
			first = next((i for i, (a, b) in enumerate(zip(before, after)) if a != b), min(len(before), len(after)))
			raise PostError("the remuxed copy of {} is not the same video (packet lines differ from line {}: {} "
				"against {} lines): the fragmented video is kept as it was".format(path, first + 1, len(before), len(after)))
		if Fragmented(tmp):
			raise PostError("ffmpeg's copy of {} is still fragmented: the original is kept as it was".format(path))
		packets = sum(1 for line in after if not line.startswith("#"))
		if keep:
			kept = "{}.fragmented{}".format(stem, ext)
			try:
				ReplaceRetry(path, kept)
			except OSError as e:
				raise PostError("could not rename {} to {} ({}): the original is kept as it was".format(path,
					os.path.basename(kept), e)) from None
			try:
				ReplaceRetry(tmp, path)
			except OSError as e:
				try:
					ReplaceRetry(kept, path) # the original back under its own name
				except OSError:
					raise PostError("could not put the remuxed copy of {} in place ({}), nor move the original back: "
						"it is {}; rename it to {} by hand".format(path, e, kept, os.path.basename(path))) from None
				raise PostError("could not put the remuxed copy of {} in place ({}): the original is kept as it "
					"was".format(path, e)) from None
		else:
			try:
				ReplaceRetry(tmp, path)
			except OSError as e:
				raise PostError("could not put the remuxed copy of {} in place ({}): the original is kept as it "
					"was".format(path, e)) from None
	except BaseException:
		if os.path.exists(tmp):
			try:
				os.remove(tmp)
			except OSError:
				pass
		raise
	return "{}: {} packets, the same bit for bit, {:.1f} s{}".format(os.path.relpath(path, os.path.dirname(
		os.path.dirname(path))), packets, time.monotonic() - t0, " (the fragmented one kept beside it)" if keep else "")


def StepRemux(folder, settings, log, ffmpeg=None, stop=None):
	if settings.get("remux") in (False, None):
		return "skipped", "remux is off"
	keep = settings.get("remux") == "keep"
	ffmpeg = Ffmpeg(ffmpeg or settings.get("ffmpeg"))
	videos = Videos(folder)
	fragmented = [v for v in videos if Fragmented(v)]
	if not fragmented:
		return "done", "no fragmented video ({} plain already)".format(len(videos)) if videos else "no videos"
	failed = []
	for video in fragmented:
		if stop and stop():
			return "failed", "stopped (Ctrl-C) before {} of {} videos".format(len(fragmented) - fragmented.index(video),
				len(fragmented))
		try:
			log.Say(Remux(video, ffmpeg, keep=keep, log=log))
		except (PostError, OSError) as e: # one video's error never stops the others
			log.Say(str(e))
			failed.append(os.path.basename(os.path.dirname(video)))
	if failed:
		return "failed", "{} of {} videos not remuxed ({}); they stay fragmented and readable".format(len(failed),
			len(fragmented), ", ".join(failed))
	return "done", "{} videos remuxed to plain MP4, each checked packet by packet".format(len(fragmented))


# ------------------------------------------------------------------ export

def LivePartLogs(folder):
	# campy-live's logs in the folder, in the order they were written: campy-live.npy, campy-live.part2.npy, ...
	logs = [os.path.join(folder, "campy-live.npy")] if os.path.isfile(os.path.join(folder, "campy-live.npy")) else []
	parts = glob.glob(os.path.join(glob.escape(folder), "campy-live.part*.npy"))
	def Number(path):
		m = re.search(r"\.part(\d+)\.npy$", path)
		return int(m.group(1)) if m else 0
	return logs + sorted((p for p in parts if Number(p)), key=Number)


def JoinLogs(logs, out):
	"""
	One log from campy-live's runs, written a block at a time (a day's log
	is ~18 GB: never all in memory), and a summary: the first run's that has
	one, with the sets and skipped summed. Raises PostError when they do not
	fit together (another model, frames out of order).
	"""
	import numpy as np
	parts = [np.load(p, mmap_mode="r") for p in logs]
	dtype = parts[0].dtype
	for path, rows in zip(logs, parts):
		if rows.dtype != dtype:
			raise PostError("{} is not like {} (another model, or another camera count): export them one by one, "
				"with campy-live-export".format(path, logs[0]))
	last = None
	for path, rows in zip(logs, parts):
		if len(rows):
			if last is not None and int(rows["frame"][0]) <= last:
				raise PostError("{} starts at frame {}, not after the frame {} of the log before".format(
					path, int(rows["frame"][0]), last))
			last = int(rows["frame"][-1])
	total = sum(len(r) for r in parts)
	joined = np.lib.format.open_memmap(out, mode="w+", dtype=dtype, shape=(total,))
	at, block = 0, 100000
	for rows in parts:
		for i in range(0, len(rows), block):
			piece = rows[i:i + block]
			joined[at:at + len(piece)] = piece
			at += len(piece)
	joined.flush()
	del joined
	summaries = []
	for path in logs:
		try:
			with open(path[:-4] + ".json") as f:
				summaries.append(strictjson.load(f))
		except (OSError, ValueError):
			pass
	if summaries:
		summary = dict(summaries[0])
		summary["sets"] = total
		summary["parts"] = [os.path.basename(p) for p in logs]
		with open(out[:-4] + ".json", "w") as f:
			strictjson.dump(summary, f, indent=2)
	return total, bool(summaries)


# ------------------------------------------------------------------ join

# ffmpeg's input option that leaves out the packets it flags corrupt: the frame a file was cut in the middle of, its ffmpeg
# killed as it wrote it. No decoder gives it, and it has no row in frametimes.npy (segments.CountFrames), but a copy has it
# as a whole packet, which a player that counts packets takes for a frame
WHOLE = ("-fflags", "+discardcorrupt")


def PacketList(ffmpeg, path, whole=True):
	"""
	(the codec header's line, [(size, hash) of each video packet], when the last of them ends, s), from ffmpeg's framemd5
	of the video stream. Without the frame a file was cut in the middle of (WHOLE), unless whole is False.
	"""
	out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", *(WHOLE if whole else ()), "-i", path, "-map", "0:v:0", "-c",
		"copy", "-f", "framemd5", "-"], capture_output=True, text=True)
	if out.returncode != 0:
		raise PostError("ffmpeg could not read {}: {}".format(path, out.stderr.strip()[-500:]))
	header, packets, end, tick = None, [], 0, 0.0
	for line in out.stdout.splitlines():
		if line.startswith("#extradata 0"): # "#extradata 0,   44, <md5>": its size and hash
			header = " ".join(line.split(",", 1)[1].split())
		elif line.startswith("#tb 0:"): # "#tb 0: 1/12800": one tick of its times, s
			num, den = line.split(":", 1)[1].split("/")
			tick = int(num) / int(den)
		elif line and not line.startswith("#"):
			fields = [f.strip() for f in line.split(",")]
			packets.append((fields[4], fields[5]))
			end = max(end, int(fields[2]) + int(fields[3])) # its time and how long it is shown
	return header, packets, end * tick


def Join(camera, ffmpeg, log=None):
	"""
	Joins one camera folder's video files (segments.csv) into one, checked.
	Returns what it did, in a sentence. Raises PostError when it could not
	(nothing is then changed).
	"""
	rows = segments.Read(camera)
	files = [r["file"] for r in rows if r["frames"] != 0] # a file that holds no frame cannot be read
	rows_npy = os.path.join(camera, "frametimes.npy")
	held = None
	if os.path.isfile(rows_npy) and not segments.Closed(camera):
		# Its camera did not close its recording (campy killed, a power cut):
		# the last file ends at its last fragment written, and frametimes.npy
		# can have rows for frames that never reached it. Which rows the
		# files hold is read from their packets, and the others left out, as
		# campy does when a recording ends (and the tools that read it, too)
		import numpy as np
		try:
			held = segments.HeldRows(camera, np.load(rows_npy)[0])
		except segments.Uncounted as e:
			raise PostError("{}: it did not close its recording, and its video's frames could not be counted ({}): "
				"not joined".format(camera, e))
		empty = set(f for f, n in held.files if n == 0)
		files = [f for f in files if f not in empty]
		if not files:
			raise PostError("{}: none of its video files holds a frame: not joined".format(camera))
	joined = os.path.join(camera, segments.JoinedName(rows[0]["file"]))
	stem, ext = os.path.splitext(joined)
	tmp, listing = "{}.join-tmp{}".format(stem, ext), "{}.join-list.txt".format(stem)
	paths = [os.path.join(camera, f) for f in files]
	missing = [f for f, p in zip(files, paths) if not os.path.isfile(p)]
	if missing:
		raise PostError("{}: {} not there".format(camera, ", ".join(missing)))
	size = sum(os.path.getsize(p) for p in paths)
	free = shutil.disk_usage(camera).free
	if free < size + SPARE_BYTES:
		raise PostError("not enough free space to join {}'s video files ({:.1f} GB needed, {:.1f} GB free): "
			"skipped".format(camera, (size + SPARE_BYTES) / 1e9, free / 1e9))
	parts = [PacketList(ffmpeg, p) for p in paths]
	headers = set(h for h, _, _ in parts)
	if len(headers) > 1:
		raise PostError("{}: its video files' codec headers differ ({}), and a join without re-encoding keeps only "
			"the first's: not joined. Each file is whole on its own".format(camera, " against ".join(sorted(
			str(h) for h in headers))))
	expected = [packet for _, packets, _ in parts for packet in packets]
	cut = [len(PacketList(ffmpeg, p, whole=False)[1]) - len(packets) for p, (_, packets, _) in zip(paths, parts)]
	if held is not None:
		kept = int(held.keep.sum())
		# The packets: a frame for each row kept, and those past the last row
		if kept + held.beyond != len(expected):
			raise PostError("{}: its video files hold {} frames, and {} of frametimes.npy's rows are frames they "
				"hold{}: not joined".format(camera, len(expected), kept, " (and {} past the last row)".format(
				held.beyond) if held.beyond else ""))
	elif os.path.isfile(rows_npy):
		import numpy as np
		frames = np.load(rows_npy)[0]
		kept = int(segments.KeepRows(frames, segments.LostFrames(camera)).sum())
		if kept != len(expected):
			raise PostError("{}: its video files hold {} frames, and frametimes.npy has {} rows for them: not "
				"joined".format(camera, len(expected), kept))
	for path in (tmp, listing):
		if os.path.exists(path):
			os.remove(path) # left by a join that was stopped: never a video file
	t0 = time.monotonic()
	try:
		with open(listing, "w", encoding="utf-8") as f:
			for p, n, (_, _, end) in zip(paths, cut, parts):
				f.write("file '{}'\n".format(os.path.abspath(p).replace("'", "'\\''")))
				if n: # the next file starts where its last whole frame ends. Else the cut one leaves a gap, and what reads
					f.write("duration {:.6f}\n".format(end)) # a video by time is a frame off from there on
		fmt = "mov" if ext.lower() == ".mov" else "mp4"
		out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", *WHOLE, "-f", "concat", "-safe", "0", "-auto_convert", "0",
			"-i", listing, "-map", "0", "-c", "copy", "-movflags", "+faststart", "-f", fmt, tmp], capture_output=True,
			text=True)
		if out.returncode != 0:
			raise PostError("ffmpeg could not join {}'s video files: {}".format(camera, out.stderr.strip()[-500:]))
		header, packets, _ = PacketList(ffmpeg, tmp, whole=False)
		if packets != expected or header not in headers:
			first = next((i for i, (a, b) in enumerate(zip(expected, packets)) if a != b), min(len(expected),
				len(packets)))
			raise PostError("{}: the joined video is not its files' packets (from packet {}: {} against {}): not "
				"kept".format(camera, first + 1, len(packets), len(expected)))
		os.replace(tmp, joined)
	finally:
		for path in (tmp, listing):
			if os.path.exists(path):
				try:
					os.remove(path)
				except OSError:
					pass
	said = "{}: {} files joined into {}, {} frames, the same packets, {:.1f} s".format(os.path.basename(camera),
		len(files), os.path.basename(joined), len(expected), time.monotonic() - t0)
	if any(cut):
		said += ". Without {}, cut in the middle as its ffmpeg was killed".format("1 frame" if sum(cut) == 1 else
			"{} frames".format(sum(cut)))
	if held is not None and held.Details():
		said += ". It did not close its recording; {}. The tools that read it (campy-live-export, campy-label-pack) " \
			"leave those rows out too".format(held.Details())
	return said


def StepJoin(folder, settings, log, ffmpeg=None, stop=None):
	if settings.get("join", True) is False:
		return "skipped", "join is off"
	ffmpeg = Ffmpeg(ffmpeg or settings.get("ffmpeg"))
	cameras = [os.path.dirname(meta) for meta in Cameras(folder).values()]
	todo = [c for c in cameras if len(segments.Read(c)) > 1]
	if not todo:
		return "done", "no camera's video is in more than one file"
	failed, done = [], 0
	for camera in todo:
		if stop and stop():
			return "failed", "stopped (Ctrl-C) before {} of {} cameras".format(len(todo) - todo.index(camera), len(todo))
		joined = os.path.join(camera, segments.JoinedName(segments.Files(camera)[0]))
		if os.path.isfile(joined):
			log.Say("{}: joined already ({})".format(os.path.basename(camera), os.path.basename(joined)))
			done += 1
			continue
		try:
			log.Say(Join(camera, ffmpeg, log=log))
			done += 1
		except PostError as e:
			log.Say(str(e))
			failed.append(os.path.basename(camera))
	if failed:
		return "failed", "{} of {} cameras' video files not joined ({}); each file is whole on its own".format(
			len(failed), len(todo), ", ".join(failed))
	return "done", "{} video files joined into one, checked packet by packet".format("1 camera's" if done == 1 else
		"{} cameras'".format(done))


def StepAlign(folder, settings, log, stop=None):
	if settings.get("align", True) is False:
		return "skipped", "align is off"
	try:
		summary = align.Run(folder, log=lambda text: log.Say(text))
	except align.AlignError as e:
		return "skipped", "nothing to align: {}".format(e)
	cams = summary["cameras"]
	aligned = [name for name, c in cams.items() if c.get("aligned")]
	off = ["{} ({:.2f} frames/s)".format(name, c["frames_per_s"]) for name, c in cams.items() if "frames_per_s" in c]
	doubt = [name for name, c in cams.items() if c.get("trigger_check") == "unconfirmed"]
	if not aligned:
		return "failed", "no camera could be put on the trigger's timeline" + ("; not aligned, as {} did not keep to the "
			"trigger: {}".format("it" if len(off) == 1 else "they", ", ".join(off)) if off else "")
	pauses = summary.get("trigger_pauses") or []
	missed = {name: c["missed_by_camera"] for name, c in cams.items() if c.get("missed_by_camera")}
	empty = [name for name, c in cams.items() if c.get("frames") == 0 and not c.get("aligned")]
	text = "{} of {} cameras on the trigger's timeline (alignment.json, aligned.csv)".format(len(aligned), len(cams))
	if pauses:
		n = sum(p["triggers"] for p in pauses)
		text += "; the trigger paused {} time{}, {} pulses ({:.2f} s) with no frame in any camera".format(len(pauses),
			"" if len(pauses) == 1 else "s", n, sum(p["seconds"] for p in pauses))
	if missed:
		text += "; pulses missed by one camera: {}".format(", ".join("{} {}".format(k, v) for k, v in missed.items()))
	if empty:
		text += "; recorded no frame: {}".format(", ".join(empty))
	elif not pauses and not missed:
		text += "; no trigger pulse without a frame"
	if off:
		text += "; did not keep to the trigger, so not aligned: {}".format(", ".join(off))
	if doubt:
		text += "; may not have kept to the trigger (alignment.json says why): {}".format(", ".join(doubt))
	return "done", text


def StepMoved(folder, settings, log, stop=None, details=None):
	"""
	Which cameras aren't where the calibration campy-live tracked the recording with has them (campy/movedcameras.py). details: gets
	level "warn" when one isn't, or found next to none of the animals: the step is done, and what it says is to be read (Steps).
	"""
	if settings.get("moved", True) is False:
		return "skipped", "moved is off"
	used = UsedCalibration(folder)
	if used is None:
		return "skipped", "campy-live did not run (no campy-live.npy)"
	from campy import calibrate, movedcameras
	result = movedcameras.CheckRecording(folder)
	if result is None:
		return "skipped", "campy-live tracked in 2D only (no calibration)" if used["known"] else \
			"campy-live's files don't say which calibration it used"
	if not result["told"]:
		return "skipped", "whether a camera moved can't be told: {}".format(result["why"])
	moved = bool(result["moved"] or result["one_of"])
	if details is not None and (moved or result["blind"]):
		details["level"] = "warn"
	unkept = "" if not result["unkept"] else "The next start won't know it" if moved else \
		"The yellow box at the next start stays all the same" if movedcameras.Known(result["calibration"]) else ""
	return "done", movedcameras.Says(result) + (". {}: {}".format(unkept, result["unkept"]) if unkept else "")


def Triggers(folder):
	"""How many trigger pulses the cameras' frames reach: alignment.json's last trigger, else the most frames."""
	try:
		with open(os.path.join(folder, "alignment.json")) as f:
			cams = json.load(f).get("cameras") or {}
		last = [c["last_trigger"] for c in cams.values() if c.get("last_trigger") is not None]
		if last:
			return int(round(max(last)))
	except (OSError, ValueError, AttributeError):
		pass
	import numpy as np
	counts = []
	for meta in Cameras(folder).values():
		try:
			counts.append(np.load(os.path.join(os.path.dirname(meta), "frametimes.npy"), mmap_mode="r").shape[-1])
		except (OSError, ValueError):
			pass
	return max(counts) if counts else 0


def StepAudio(folder, settings, log, stop=None):
	audio = os.path.join(folder, avisoft.FOLDER)
	if not avisoft.Wavs(audio):
		return "skipped", "no audio in this recording"
	if settings.get("audio", True) is False:
		return "skipped", "audio is off"
	from campy import syncmatch
	mended, left = MendAudio(folder, audio, log)
	sync = os.path.join(folder, newfiles.SYNC_FILE)
	if not os.path.isfile(sync):
		return "failed" if left else "skipped", "no {}: the trigger had no sync line (syncPin), so the audio can't be put " \
			"on the frames' clock{}".format(newfiles.SYNC_FILE, "; " + mended if mended else "")
	channel = int((avisoft.Recorded(folder) or {}).get("sync_channel") or 1)
	# RECORDER writes each channel into a folder of its own (ch1, ch2, ...), mono; else one file with every channel
	own = os.path.join(audio, "ch{}".format(channel))
	wavs = sorted(avisoft.Wavs(own) if os.path.isdir(own) else (p for p in avisoft.Wavs(audio)
		if os.path.dirname(p) == audio))
	if not wavs:
		return "failed", "no .wav file of channel {} (avisoft.sync_channel) in {}".format(channel, audio)
	triggers = Triggers(folder)
	done, failed, pulses = [], [], None # pulses: the sync pulses' span on the audio's clock (s), of the last file matched
	for wav in wavs:
		if stop and stop():
			return "failed", "stopped (Ctrl-C)"
		if os.path.relpath(wav, audio) in left:
			continue # no program can open it: said in mended
		name = os.path.relpath(wav, folder)
		args = [wav, "--sync", sync, "--wav-channel", "1" if os.path.isdir(own) else str(channel)]
		if triggers:
			args += ["--frames", str(triggers)]
		out = io.StringIO()
		try:
			with contextlib.redirect_stdout(out):
				summary, rows = syncmatch.Run(args)
		except SystemExit as e: # campy-syncmatch's refusals: no pulse in bit 0, no match...
			for text in out.getvalue().splitlines():
				log.Say("  " + text)
			failed.append("{}: {}".format(name, e))
			continue
		for text in out.getvalue().splitlines():
			log.Say("  " + text)
		matched = [r["recorder_s"] for r in rows if r.get("pulse") is not None and r["pulse"] >= 0]
		pulses = (min(matched), max(matched)) if matched else None
		done.append("{}: {} of {} pulses matched, {:+.1f} ppm, residuals {:.1f} us at most".format(name,
			summary["matched"], summary["rises"], summary["drift_ppm"], summary["residual_us_max"]))
	text = "; ".join(done + failed)
	if triggers and done:
		text += " ({} frames on the audio's clock in each _frames.csv)".format(triggers)
	dropouts = avisoft.Dropouts(audio)
	if dropouts:
		text += ("; " if text else "") + DropoutsSaid(dropouts, pulses if len(done) == 1 else None)
		log.Say("  RECORDER logged {} dropout{} (its ch<n>.log)".format(len(dropouts), "s" if len(dropouts) > 1 else ""))
	return ("failed" if failed or left else "done"), "; ".join(t for t in (text, mended) if t)


def MendAudio(folder, audio, log):
	"""The .wav files RECORDER never finished given their header, written into avisoft.json: avisoft.Mended's (what to
	say, the files left without)."""
	record = avisoft.Recorded(folder)
	now = dict(record or {})
	said, left = avisoft.Mended(audio, now)
	if record is not None and now != record:
		path = os.path.join(audio, avisoft.RECORD)
		try:
			with open(path + ".tmp", "w") as f:
				strictjson.dump(now, f, indent=1)
			ReplaceRetry(path + ".tmp", path)
		except OSError as e:
			log.Say("  {} couldn't be written ({}): it doesn't say which .wav files campy mended".format(path, e))
	return said, left


def DropoutsSaid(dropouts, pulses=None):
	"""
	What the audio step says of RECORDER's dropouts (avisoft.Dropouts): where
	its clock jumps, so frames' times near one are off. With the sync pulses'
	span on the audio's clock (the first and last matched, s; one file matched),
	each before the first or after the last pulse, by more than a second (the
	log's clock against the audio's), is said to touch no frame.
	"""
	def Where(seconds):
		if pulses is None or seconds is None:
			return None
		if seconds < pulses[0] - 1:
			return "before the first frame"
		if seconds > pulses[1] + 1:
			return "after the last frame"
		return "during the frames"
	places = [Where(seconds) for _, _, seconds in dropouts]
	items = ", ".join("{} ({}{})".format(when, ", ".join(labels), "; " + where if where else "")
		for (when, labels, _), where in zip(dropouts, places))
	n = len(dropouts)
	if all(where in ("before the first frame", "after the last frame") for where in places):
		return "RECORDER logged {} dropout{}, outside the frames, so no frame's time is affected: {}".format(n,
			"s" if n > 1 else "", items)
	return "RECORDER logged {} dropout{}, where the audio's clock jumps, so the frames' times near {} are off: {}".format(
		n, "s" if n > 1 else "", "them" if n > 1 else "it", items)


def StepCalibrate(folder, settings, log, stop=None, ffmpeg=None, details=None):
	"""
	A calibration recording (its videos in <camera>/calibration_images/): calibrat3, headless in this computer's
	Chrome, makes calibration.toml (campy/calibrate.py), when the post: section asks for it (calibrate: {calibrat3:
	<checkout>, board: {...}, target: 300, browser: chrome}). Failed when there is none, and when it was refused: what to
	do is said with it.
	"""
	from campy import calibrate, calibrationstore
	videos = calibrate.CalibrationVideos(folder)
	if not videos:
		return "skipped", "not a calibration recording"
	options = settings.get("calibrate") or {}
	if not options or options is False:
		return "skipped", "calibrate is off (post: calibrate: {calibrat3: <checkout>} turns it on)"
	if stop and stop():
		return "failed", "stopped (Ctrl-C)"
	def say(text):
		# calibrat3's stages, as far as the step has got: opened, board found, positions, bundle adjustment done
		fraction = next((f for word, f in (("board found", 0.45), ("positions", 0.75), ("made ", 1.0), ("cameras (", 0.1))
			if word in text), None)
		log.Progress("  " + text, fraction)
	def shared(summary):
		# Into the shared folder: where it is there, or that it waits, the panel says as it is by then (InSteps). Only one that
		# doesn't even wait is said in the step's result
		text = calibrationstore.Keep(folder, summary, settings.get("store_calibrations"), log.Say)
		return "; " + text if text.startswith(calibrationstore.LOST) else ""
	try:
		summary = calibrate.Calibrate(folder, options.get("calibrat3"), board=options.get("board"),
			target=options.get("target", calibrate.DEFAULT_TARGET), browser=options.get("browser", "chrome"),
			say=say, force=True, stop=stop, ffmpeg=Ffmpeg(ffmpeg or settings.get("ffmpeg")))
	except Exception as e:
		lost = shared(e)
		if not isinstance(e, calibrate.CalibrateError):
			raise
		if calibrate.Stands(folder):
			return "failed", "not calibrated again: {}. The calibration made of this recording before is still there, and is " \
				"used".format(e)
		return "failed", "no calibration: {}. The recording may be fine: tell the person in charge of the rig. {}{}".format(e,
			AfterRefused(), lost)
	lost = shared(summary)
	untold = "whether a camera lost a frame couldn't be told: {}".format(summary["frames_untold"]) if summary.get(
		"frames_untold") else ""
	if not summary["ok"]:
		return "failed", "{}: {}{}. {}{}".format("refused" if summary.get("refused") else "incomplete", summary.get("why"), " (" +
			untold + ")" if untold else "", AfterRefused(), lost)
	cams, doubt, moved = summary["cameras"], calibrate.Doubt(summary), calibrate.MovedText(summary.get("moved_since"))
	worst = max(cams, key=lambda n: cams[n]["median_px"])
	if details is not None and (doubt or moved): # as StepMoved's
		details["level"] = "warn"
	return "done", "calibration.toml for {} cameras, by calibrat3{}: reprojection median {:.2f} px, worst {} {:.2f} px " \
		"({:.0f} s){}{}".format(len(cams), ", from matched copies of the videos, as {}".format(calibrate.LostText(summary[
		"lost_frames"])) if summary.get("videos") == "matched" else "", summary["median_px"], worst,
		cams[worst]["median_px"], summary["seconds"], "; " + untold if untold else "", lost + (". {} Record the calibration again"
		.format(doubt["says"]) if doubt else "") + (". " + moved if moved else ""))


def AfterRefused():
	return "Live tracking won't start with this recording's calibration, nor with an older one by itself: record the " \
		"calibration again (or, before the next live recording, choose an older one yourself, on the panel)"


# ------------------------------------------------------------------ cage

CAGE_KEYS = ("size", "height", "percentile")


def CageOptions(value):
	"""
	post: cage: as the step takes it: None when off (not given, false or {}); else {size: the floor's [W, D] in
	inches or None, height: mm or None, percentile: of the frames, per pixel}. true is on with campy-cage's defaults.
	ValueError says what is wrong.
	"""
	if value is None or value is False or value == {}:
		return None
	if value is True:
		value = {}
	if not isinstance(value, dict):
		raise ValueError("{!r} is not a section of keys ({{size: [W, D]}}) or true".format(value))
	extra = sorted(str(k) for k in value if k not in CAGE_KEYS)
	if extra:
		raise ValueError("it takes size: (the floor's [W, D], inches), height: (mm) and percentile: only, not "
			"{}".format(", ".join(extra)))
	number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
	size = value.get("size")
	if isinstance(size, str):
		try:
			size = [float(x) for x in re.split(r"[,x]", size)]
		except ValueError:
			pass
	if size is not None and not (isinstance(size, (list, tuple)) and len(size) == 2 and all(number(x) and x > 0
			for x in size)):
		raise ValueError("size: {!r} is not the floor's width and depth in inches, [W, D] (18, 10: [18, 10])".format(
			value.get("size")))
	height = value.get("height")
	if height is not None and not (number(height) and height > 0):
		raise ValueError("height: {!r} is not a number of mm above 0".format(height))
	percentile = value.get("percentile", 50)
	if not (number(percentile) and 0 < percentile <= 100):
		raise ValueError("percentile: {!r} is not a number from 1 to 100".format(percentile))
	return {"size": [float(x) for x in size] if size is not None else None,
		"height": float(height) if height is not None else None, "percentile": float(percentile)}


def UsedCalibration(folder):
	"""
	The calibration campy-live tracked the recording in 3D with, as it wrote it into the folder
	(campy-live-session.json, else its summary campy-live.json): {calibration: calibration.toml's path or None (2D
	only), sha256: its SHA-256 then (None when not known), cage: the cage file it looked at (None: not known, so the
	one beside the calibration; False: --cage off), known: False when neither file says}. None when campy-live did
	not run.
	"""
	from campy import manifest
	path = os.path.join(folder, manifest.LIVE_FILE)
	if os.path.isfile(path):
		try:
			with open(path, encoding="utf-8") as f:
				data = strictjson.load(f)
			record = data.get("calibration") or {}
			pose3d = data.get("pose3d") or {}
			return {"calibration": record.get("path"), "sha256": record.get("sha256"),
				"cage": (pose3d.get("cage") or False) if "cage" in pose3d else None, "known": True}
		except (OSError, ValueError, AttributeError):
			pass
	logs = LivePartLogs(folder)
	for log in logs:
		try:
			with open(log[:-4] + ".json", encoding="utf-8") as f:
				summary = strictjson.load(f)
		except (OSError, ValueError):
			continue
		cages = summary.get("cage") or []
		return {"calibration": summary.get("calibration"), "sha256": None,
			"cage": cages[0].get("path") if cages and isinstance(cages[0], dict) else None, "known": True}
	return {"calibration": None, "sha256": None, "cage": None, "known": False} if logs else None


def HasCage(cage, calibration):
	"""What the cage file there is, in words, and why it isn't replaced: (muted, text). muted False when campy-live
	refuses it on this calibration (drawn for another one), which the panel then shows."""
	from campy import pose3d
	try:
		with open(cage, encoding="utf-8") as f:
			made = json.load(f).get("made")
		_, refused, _ = pose3d.Cage.LoadFor(cage, pose3d.LoadCalibration(calibration))
	except Exception as e: # a cage campy-live can't read either
		made, refused = None, "it can't be read ({})".format(e)
	how = pose3d.CageMade(made, grid="made from the grid")
	if refused:
		return False, "the calibration's cage {} ({}) isn't used: {}. Not replaced: make a new one by hand " \
			"(campy-cage, or k in campy-live-view)".format(cage, how, refused)
	return True, "the calibration has a cage already ({}: {})".format(how, cage)


def PlaceNew(src, dst):
	"""
	src renamed to dst only if nothing is at dst, in one step, so a cage drawn meanwhile is never replaced: Windows'
	rename refuses an existing file; elsewhere a hard link does (then src is removed). True when it was put there.
	"""
	if sys.platform == "win32":
		try:
			os.rename(src, dst)
			return True
		except FileExistsError:
			return False
	try:
		os.link(src, dst)
	except FileExistsError:
		return False
	except OSError: # a file system without hard links: as close as it gets
		if os.path.exists(dst):
			return False
		os.replace(src, dst)
		return True
	os.remove(src)
	return True


# How far campy-cage has got, from its lines: the pictures (reading each camera's video is about a third of it), the
# ridge maps, the floor, the walls, the check
CAGE_STAGES = (("cameras' pictures from", 0.35), ("ridge maps (", 0.4), ("floor (wide)", 0.5), ("floor (coarse)", 0.55),
	("floor (fine)", 0.6), ("grid axes", 0.62), ("floor's grid ends", 0.68), ("walls along axis 0", 0.75),
	("walls along axis 1", 0.82), ("walls' grid goes up", 0.86), ("floor between the walls", 0.9),
	("grid projected into each camera", 0.93), ("picture \\ calibration", 0.97))


def RunCage(command, log, stop=None):
	"""
	campy-cage, its lines into post.log as it goes (and how far it has got, for the panel). Returns (its exit code,
	or None when stopped; its lines).
	"""
	env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
	lines = []
	with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
			errors="replace", env=env) as proc:
		try:
			for line in proc.stdout:
				line = line.rstrip()
				lines.append(line)
				log.Progress("  " + line, next((f for word, f in CAGE_STAGES if word in line), None))
				if stop and stop():
					proc.kill()
					proc.wait()
					return None, lines
			proc.wait()
		except BaseException:
			proc.kill()
			raise
	return proc.returncode, lines


def StepCage(folder, settings, log, stop=None, run=None):
	"""
	The cage from the box's grid for the calibration campy-live tracked this recording with, when it has none yet
	(post: cage: {size: [W, D]}): campy-cage on the recording's videos (the median of 31 frames from each: the animals,
	which move, are gone). run: RunCage's stand-in, for tests.
	"""
	try:
		options = CageOptions(settings.get("cage"))
	except ValueError as e:
		return "failed", "post.cage: {}".format(e)
	if options is None:
		return "skipped", "cage is off (post: cage: {size: [W, D]} turns it on, for a box with a 1-inch grid)"
	from campy import calibrate, cagegrid, manifest, pose3d
	if calibrate.CalibrationVideos(folder):
		return "skipped", "a calibration recording: its board would stay in the pictures"
	used = UsedCalibration(folder)
	if used is None:
		return "skipped", "campy-live did not run (no campy-live.npy)"
	calibration = used["calibration"]
	if not calibration:
		return ("skipped", "campy-live tracked in 2D only (no calibration)") if used["known"] else \
			("skipped", "campy-live's files don't say which calibration it used (no {} or campy-live.json)".format(
			manifest.LIVE_FILE))
	if used["cage"] is False:
		return "skipped", "campy-live ran with --cage off"
	if not os.path.isfile(calibration):
		return "failed", "this recording's calibration {} isn't there any more".format(calibration)
	if used["sha256"] and manifest.Sha256(calibration) != used["sha256"]:
		return "skipped", "{} changed since this recording was tracked with it: its pictures may not match it; no " \
			"cage made".format(calibration)
	cage = used["cage"] or pose3d.CagePath(calibration)
	if os.path.exists(cage):
		return "skipped", HasCage(cage, calibration)[1]
	if stop and stop():
		return "failed", "stopped (Ctrl-C)"
	# campy-cage writes into a file of its own; the cage goes in place only if none was drawn meanwhile (campy-live-view
	# saves one at the recording's end, and may still be open)
	out = os.path.splitext(cage)[0] + ".post-tmp.json"
	for path in (out, out + ".old"):
		if os.path.exists(path):
			os.remove(path) # left by a step that was stopped
	from campy import session
	command = [sys.executable] + session.AcquireOptions() + ["-m", "campy.cagegrid", calibration, folder, "--out", out]
	if options["size"]:
		command += ["--size", "{:g},{:g}".format(*options["size"])]
	if options["height"]:
		command += ["--height", "{:g}".format(options["height"])]
	if options["percentile"] != 50:
		command += ["--percentile", "{:g}".format(options["percentile"])]
	log.Say("campy-cage: {}".format(" ".join(command)))
	t0 = time.monotonic()
	try:
		code, lines = (run or RunCage)(command, log, stop)
		sheet = os.path.join(cagegrid.CheckFolder(calibration), "sheet.jpg")
		again = "The next recording with this calibration tries again."
		if code is None:
			return "failed", "stopped (Ctrl-C)"
		if code == 3:
			swapped = next((line.strip() for line in lines if line.startswith("CAMERA NAMES SWAPPED?")),
				"the pictures don't match their cameras' calibrations.")
			return "skipped", "not saved: {} This recording's 3D is wrong for those cameras. The check's pictures: {}. " \
				"{}".format(swapped, sheet, again)
		if code == 4:
			return "skipped", "not saved: the grid lands on most cameras' lines by less than x{:g}, so the fit found " \
				"something else (something stayed in most frames, as a mouse asleep in a corner?). The check's " \
				"pictures: {}. {}".format(cagegrid.GRID_RATIO_OK, sheet, again)
		if code != 0:
			last = next((line.strip() for line in reversed(lines) if line.strip()), "")
			return "failed", "campy-cage ended with exit code {}{}".format(code, ": " + last if last else "")
		if not os.path.isfile(out):
			return "failed", "campy-cage ended without writing {}".format(out)
		if not PlaceNew(out, cage):
			return "skipped", "a cage was drawn while campy-cage ran ({}): that one is kept, and campy-cage's not " \
				"saved".format(cage)
	finally:
		for path in (out, out + ".old"):
			if os.path.exists(path):
				try:
					os.remove(path)
				except OSError:
					pass
	return "done", CageText(cage, calibration, sheet, time.monotonic() - t0)


def CageText(cage, calibration, sheet, seconds):
	# The step's result: the cage made, from its file (what campy-cage kept of the fit)
	try:
		with open(cage, encoding="utf-8") as f:
			d = json.load(f)
		fit, identity = d.get("fit") or {}, d.get("identity") or {}
		box = "floor {:.0f} x {:.0f} mm ({:.2f} x {:.2f} squares), {:.0f} mm high".format(*(fit["floor_mm"] +
			fit["squares"] + [d["height"]]))
		names = "every camera's picture matches its own calibration" + ("; weakly: {}".format(", ".join(
			identity["weak"])) if identity.get("weak") else "")
	except (OSError, ValueError, KeyError, TypeError, IndexError):
		box, names = "made", None
	return "the cage from the box's grid, {}, beside {}: every recording with this calibration uses it{}. The " \
		"check's pictures: {} ({:.0f} s)".format(box, calibration, "; " + names if names else "", sheet, seconds)


def StepExport(folder, settings, log, live_python=None, force=False, stop=None):
	if not settings.get("export", True):
		return "skipped", "export is off"
	logs = LivePartLogs(folder)
	if not logs:
		return "skipped", "campy-live did not run (no campy-live.npy)"
	if not live_python:
		return "failed", "campy-live's environment is not known (live.python, CAMPY_LIVE_PYTHON or " \
			"campy-session register-live)"
	joined = None
	log_path = logs[0]
	if len(logs) > 1:
		joined = os.path.join(folder, "logs", "campy-live.joined.npy")
		total, summary = JoinLogs(logs, joined)
		log.Say("Joined campy-live's {} runs ({}) into one log of {:,} sets{}.".format(len(logs),
			", ".join(os.path.basename(p) for p in logs), total, "" if summary else " (none had a summary)"))
		log_path = joined
	command = [live_python, "-m", "campy.liveexport", folder, "--log", log_path] + (["--force"] if force else [])
	log.Say("campy-live-export: {}".format(" ".join(command)))
	try:
		out = subprocess.run(command, capture_output=True, text=True, cwd=folder)
	finally:
		if joined:
			for path in (joined, joined[:-4] + ".json"):
				if os.path.exists(path):
					os.remove(path)
	for line in (out.stdout + out.stderr).splitlines():
		log.Say("  " + line)
	if out.returncode != 0:
		return "failed", "campy-live-export ended with exit code {}".format(out.returncode)
	return "done", "LUC3D's files written (campy-live.slp)"


# ------------------------------------------------------------------ match

def StepMatch(folder, settings, log, ffmpeg=None, force=False, stop=None):
	if not settings.get("match"):
		return "skipped", "match is off"
	from campy import match
	try:
		text, _ = match.Run(folder, force=force, log=log.Say, progress=log.Progress, stop=stop,
			ffmpeg=Ffmpeg(ffmpeg or settings.get("ffmpeg")))
	except match.NothingToMatch as e:
		return "skipped", "nothing to match: {}".format(e)
	except match.MatchError as e:
		return "failed", "no matched copies: {}. The recording's own videos are as they were".format(e)
	return "done", text


# ------------------------------------------------------------------ copy

def RsyncAddress(to):
	"""
	Whether to is an rsync address, [user@]host:path, as rsync reads one: a colon before any slash (host:/path, the
	user from ~/.ssh/config, as much as user@host:/path). A folder with a colon in its name is written with a slash
	before it (./a:b, /mnt/a:b), as rsync has it. On Windows a drive's letter (D:\\data, D:/data) is a folder's.
	"""
	to = str(to)
	head = to.split(":", 1)[0]
	if ":" not in to or "/" in head:
		return False
	return sys.platform != "win32" or (len(head) > 1 and "\\" not in head)


def CopyDest(folder, to):
	"""(where the copy of folder goes in to, whether to is an rsync address [user@]host:/path: RsyncAddress)."""
	name = os.path.basename(os.path.normpath(folder))
	remote = RsyncAddress(to)
	return ("{}/{}".format(str(to).rstrip("/"), name) if remote else os.path.join(str(to), name)), remote


def Within(path, folder):
	"""
	Whether path is folder or inside it, both as they really are: links and junctions followed (os.path.realpath),
	case ignored where the system does, and the same folder reached another way (a network share of this computer's own
	disk, which realpath can't see through) found on path and each of its folders that exists: by os.path.samefile, and,
	since samefile compares device numbers and a share or other mount (CIFS, NFS, FUSE) has its own on Linux and macOS,
	by a file made in folder for the moment, found there through the other path.
	"""
	a = os.path.normcase(os.path.realpath(str(path)))
	b = os.path.normcase(os.path.realpath(str(folder)))
	if a == b or a.startswith(b.rstrip("\\/") + os.sep):
		return True
	if not os.path.isdir(folder):
		return False
	mark = ".campy-same-folder-{}".format(os.urandom(8).hex())
	try:
		os.close(os.open(os.path.join(str(folder), mark), os.O_WRONLY | os.O_CREAT | os.O_EXCL))
	except OSError:
		mark = None # folder can't be written to: samefile alone
	try:
		where = os.path.abspath(str(path))
		while True:
			try:
				if os.path.exists(where) and (os.path.samefile(where, folder) or
						mark and os.path.exists(os.path.join(where, mark))):
					return True
			except OSError:
				pass
			parent = os.path.dirname(where)
			if parent == where:
				return False
			where = parent
	finally:
		if mark:
			try:
				os.remove(os.path.join(str(folder), mark))
			except OSError:
				pass


def SelfCopy(folder, dest):
	"""Why folder can't be copied into dest, or None: dest is folder itself or inside it, or holds it (the same
	folder reached another way too: a link, a network share of this disk). Its files would be "checked" against
	themselves, and a recording deleted once its copy checks out would be deleted with its only copy."""
	if Within(dest, folder):
		return "{} is the recording's own folder, or inside it".format(dest)
	if Within(folder, dest):
		return "{} holds the recording's own folder".format(dest)
	return None


def Id(folder):
	"""The recording's id: random, made once and kept in its logs/post.json (Save), which its copy's folder gets
	first (Claim), so that folder says whose copy it holds (OtherCopy)."""
	state = Load(folder)
	if not state.get("id"):
		Save(folder, state)
	return state["id"]


def OtherCopy(folder, dest):
	"""Why folder can't be copied into dest, or None: dest already holds files, and not this recording's copy (its
	post.json has another recording's id, or none: a copy made by hand, or by a campy from before ids). The copy
	would replace that recording's files, perhaps its only copy, its own folder deleted once the copy was checked.
	This recording's own copy from before (cut short, failed, or made again) holds its id."""
	if not os.path.isdir(dest) or Load(dest).get("id") == Id(folder):
		return None
	if not any(files for _, _, files in os.walk(dest)):
		return None # nothing in it to replace
	return "{} already holds another recording's files (the same name), or files not known to be this " \
		"recording's copy".format(dest)


def Claim(folder, dest):
	# The recording's post.json, so its id, into the copy's folder before anything else: a copy cut short is still
	# known to be this recording's when it is made again (OtherCopy)
	Id(folder)
	os.makedirs(os.path.join(dest, "logs"), exist_ok=True)
	# Written beside it and moved into place, as Save does: a copy that fails part way (a full disk, a share dropping)
	# leaves the copy's post.json from before whole, its id with it, never a part of the new one
	path = os.path.join(dest, "logs", POST_JSON)
	tmp = path + ".tmp"
	try:
		shutil.copyfile(os.path.join(folder, "logs", POST_JSON), tmp)
		ReplaceRetry(tmp, path) # closed first (copyfile): Windows replaces only a closed file
	except BaseException:
		try:
			os.remove(tmp)
		except OSError:
			pass
		raise


COPY_LOCK_AT = 1 << 30 # the byte a copy's lock holds on Windows (msvcrt.locking): past its text, which stays readable
# A copy waiting for another copy of its recording (CopyLock) says that one seems stalled once it has copied or checked
# nothing for this long. Far longer than the page's stall (copyqueue.STALL_S, 15 s): the waiter only says so, never
# ends or takes over the other copy, which may still finish (a copy can take hours: 2.9 TB in 7 h at 115 MB/s, and its
# check after it about as long)
# campy-session copycheck (campy/copyrigcheck.py) shortens it for the copies it starts on its own fake sessions
# (CAMPY_TEST_COPY_WAIT_STALL_S, seconds), as tests shorten CopyLock.STALL_S; nothing else sets it
COPY_WAIT_STALL_S = float(os.environ.get("CAMPY_TEST_COPY_WAIT_STALL_S") or 15 * 60.0)
# campy-session copycheck's scenario 7 only (two paths to one session): its first copy, once it holds the lock, waits
# while the file this names is there, with no file of the recording open, so that a copy through the other path
# starts meanwhile and is seen to wait for it. Suspending that copy instead (as scenario 5 does) could stop it part
# way through Save's rename, which on Windows left post.json refused to the other copy. Nothing else sets it
COPY_HOLD_ENV = "CAMPY_TEST_COPY_HOLD"


def HeldForCheck(stop=None):
	"""Waits while the file COPY_HOLD_ENV names is there (stop: True to stop waiting); at once when it is unset."""
	path = os.environ.get(COPY_HOLD_ENV)
	while path and os.path.exists(path) and not (stop and stop()):
		time.sleep(0.02)


def CopyLockKey(folder):
	"""
	What names folder's copy lock (CopyLockPath): the folder itself, whatever path reaches it, so that two copies of a
	recording reaching it by different paths (a link, a bind mount, another drive letter, a share of this computer's
	own disk) get one lock. Its name (any case) and its file id (os.stat's st_ino: the inode, on Windows the file
	index), not its disk's id (st_dev), which a share of the same disk has its own of (Linux's cifs). Two recordings
	of the same name on two disks whose folders happen to have the same id then share a lock: one waits for the other,
	never two copies of one recording at once. Where no id can be read (st_ino 0: some network shares; the folder gone),
	the path with its links resolved, as before: then two paths to it that links don't explain get two locks.
	"""
	real = os.path.normcase(os.path.realpath(str(folder)))
	name = os.path.basename(real.rstrip("\\/")) or "recording"
	try:
		ino = os.stat(real).st_ino
	except OSError:
		ino = 0
	return name, ("id {}".format(ino) if ino else "path " + real)


def CopyLockPath(folder):
	"""Where the lock of folder's copies is kept (CopyLock): campy's status folder (~/.campy/status/copy-locks), not
	the recording's own, so it is never one of the recording's files: never copied, checked or deleted with them, and
	never an open file that keeps the folder."""
	from campy import session
	name, key = CopyLockKey(folder)
	digest = hashlib.sha256("{}\0{}".format(name.casefold(), key).encode("utf-8", "surrogatepass")).hexdigest()[:16]
	return os.path.join(session.StatusDir(), "copy-locks", "{}-{}.lock".format(name, digest))


def EndCommand(pid):
	# How to stop a process and the copy program it started (CopyLock's stalled holder)
	if sys.platform == "win32":
		return "taskkill /PID {} /T /F".format(pid)
	return "pkill -P {0}; kill {0}".format(pid)


def ProcessText(pid):
	# What process pid is, for a person to know it (its command line, shortened), or ""
	try:
		import psutil
		p = psutil.Process(pid)
		text = " ".join(" ".join(p.cmdline()).split()) or p.name() # on one line
	except Exception:
		return ""
	return text if len(text) <= 120 else text[:117] + "..."


class CopyLock:
	"""
	One copy of a recording at a time, between processes: the panel's (campy/copyqueue.py) and campy-session post's by
	hand. Held from before the copy to after the delete (Run, the panel's Copy), so one never deletes the recording
	while another copies or checks it. An OS lock on an open file (fcntl.flock; msvcrt.locking on Windows), so it ends
	with its holder: a holder killed, or a power cut, never leaves it held. Named by the recording's folder, not the
	path to it (CopyLockKey).

	The file says who holds it (its first line), and, on its second, a JSON line of how far the holder has got: its
	process, its count (bytes copied and checked, Moved), when that last grew and what it is doing (Doing). A copy
	waiting for it says once what it waits for, then, whenever the holder's count hasn't grown for STALL_S, that it
	seems stalled, since when, who it is and how to end it: it is never ended or taken over, only waited for.
	"""
	POLL_S = 0.5
	STALL_S = COPY_WAIT_STALL_S
	WRITE_S = 10.0 # the holder's progress into the file at most this often (and at once when it starts to move again)
	LOOK_S = 5.0 # how often the holder's count is measured (Follow)

	def __init__(self, folder):
		self.path = CopyLockPath(folder)
		self.fd = None
		self.who = ""
		self.count, self.moved, self.doing, self.written = 0, 0.0, "", 0.0
		self.guard = threading.Lock() # the file's writes (Moved, from Follow's thread) against Release
		self.follow = None # (its thread, its stop Event) while Follow measures the holder's count

	@staticmethod
	def _Lock(fd, take=True):
		if sys.platform == "win32":
			import msvcrt
			os.lseek(fd, COPY_LOCK_AT, os.SEEK_SET)
			msvcrt.locking(fd, msvcrt.LK_NBLCK if take else msvcrt.LK_UNLCK, 1)
		else:
			import fcntl
			fcntl.flock(fd, (fcntl.LOCK_EX | fcntl.LOCK_NB) if take else fcntl.LOCK_UN)

	def Read(self):
		# (who holds it, its progress: a dict, {} when not said), as its file says (("", {}) when it can't be read)
		try:
			with open(self.path, encoding="utf-8", errors="replace") as f:
				text = f.read(2000)
		except OSError:
			return "", {}
		lines = text.split("\n")
		progress = {}
		if len(lines) > 1:
			try:
				progress = json.loads(lines[1])
			except ValueError:
				progress = {} # being written just now
			if not isinstance(progress, dict):
				progress = {}
		return lines[0].strip(), progress

	def Holder(self):
		# Who holds it, as its file says ("" when it can't be read)
		return self.Read()[0]

	def _Write(self):
		# Under guard, held: who holds it, then its progress
		progress = {"pid": os.getpid(), "count": self.count, "moved": round(self.moved, 1), "doing": self.doing}
		text = "{}\n{}\n".format(self.who, strictjson.dumps(progress)).encode("utf-8")
		os.lseek(self.fd, 0, os.SEEK_SET)
		os.write(self.fd, text)
		os.ftruncate(self.fd, len(text)) # after the write: a reader never finds it empty
		self.written = time.time()

	def Moved(self, count, doing=None):
		"""The holder's progress: count, which grows as it copies and checks (bytes), and what it is doing now."""
		with self.guard:
			if self.fd is None:
				return
			now = time.time()
			grew = count > self.count
			was_still = now - self.moved > self.WRITE_S
			if grew:
				self.count, self.moved = count, now
			if doing is not None and doing != self.doing:
				self.doing, grew = doing, True
			if grew and (was_still or now - self.written >= self.WRITE_S):
				try:
					self._Write()
				except OSError:
					pass

	def Follow(self, measure, doing=None):
		"""While held: measure() (the holder's count) every LOOK_S, in a thread of its own, into Moved; doing() what
		it is doing then. Ends with Release."""
		if self.fd is None or self.follow is not None:
			return
		ended = threading.Event()

		def run():
			while not ended.wait(self.LOOK_S):
				try:
					self.Moved(measure(), doing() if doing is not None else None)
				except Exception:
					pass
		thread = threading.Thread(target=run, name="copy lock progress", daemon=True)
		self.follow = (thread, ended)
		thread.start()

	def Stalled(self, progress, now):
		"""The text a waiting copy says of a holder whose progress (Read) hasn't grown for STALL_S, or None."""
		moved, pid = progress.get("moved"), progress.get("pid")
		if not isinstance(moved, (int, float)) or not isinstance(pid, int) or now - moved < self.STALL_S:
			return None # a holder that says no progress (a campy from before): not known to be stalled
		what = ProcessText(pid)
		count = progress.get("count") or 0
		return "The other copy of this recording seems stalled: it has copied or checked nothing since {} ({:.0f} " \
			"min ago{}{}). It holds the recording as {}{}. This copy goes on waiting, as that one may still finish. " \
			"To end it, stop that process and the copy program it started ({}; or close the panel or campy-session " \
			"post that runs it): the lock ends with it, and this copy then goes on.".format(
			Stamp(moved), (now - moved) / 60,
			", {:.1f} GB done".format(count / 1e9) if count else "",
			", while {}".format(progress["doing"]) if progress.get("doing") else "",
			self.Holder() or "process {}".format(pid), " ({})".format(what) if what else "", EndCommand(pid))

	def Take(self, who, say=None, stop=None, stalled=None):
		"""
		The lock, once no other copy holds it: True. While another does, say(what it waits for) once, and stop() asked
		every POLL_S: False when it says to stop (not held then). Whenever the other has made no progress for STALL_S:
		stalled(what to say) once for that stall (default: say). Raises OSError when the lock can't be kept at all.
		"""
		if self.fd is not None:
			return True
		said, still = False, None # still: the holder's progress time already said stalled
		os.makedirs(os.path.dirname(self.path), exist_ok=True)
		while True:
			try:
				fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
			except PermissionError:
				fd = None # Windows: its holder removing it just now
			if fd is not None:
				try:
					self._Lock(fd)
					# Still the file of that name: its holder removes it as it lets go (Release), and one waiting may
					# have opened it just before
					mine, now = os.fstat(fd), os.stat(self.path)
					if (mine.st_dev, mine.st_ino) != (now.st_dev, now.st_ino):
						raise FileNotFoundError(self.path)
				except OSError:
					os.close(fd) # held by another (or gone meanwhile): a lock taken is let go with it
				else:
					with self.guard:
						self.fd = fd
						self.who = "{}, process {}, since {}".format(who, os.getpid(), Stamp())
						self.count, self.moved, self.doing = 0, time.time(), ""
						self._Write()
					return True
			if not said and say is not None:
				said = True
				holder = self.Holder()
				say("Another copy of this recording is running ({}): this one waits for it to end, then copies what "
					"is still to copy, or finds the recording copied and deleted.".format(holder or "its holder not said"))
			if say is not None or stalled is not None:
				progress = self.Read()[1]
				text = self.Stalled(progress, time.time())
				if text and progress.get("moved") != still:
					still = progress.get("moved") # once for this stall: again only once it has moved and stalled again
					(stalled or say)(text)
			if stop is not None and stop():
				return False
			time.sleep(self.POLL_S)

	def Release(self):
		if self.follow is not None:
			self.follow[1].set()
			self.follow = None
		with self.guard:
			fd, self.fd = self.fd, None
		if fd is None:
			return
		if sys.platform != "win32":
			try:
				os.remove(self.path) # while held: a copy waiting on this file finds it gone, and opens it again
			except OSError:
				pass
		try:
			self._Lock(fd, take=False)
		except OSError:
			pass
		os.close(fd)
		if sys.platform == "win32":
			try:
				os.remove(self.path) # refused while a copy waiting has it open: it is that one's then
			except OSError:
				pass


def CopyCount(folder, dest, copier, checked):
	"""
	How far a copy has got, for its lock (CopyLock.Moved): the bytes its copy program (a psutil.Process, or None) has
	written so far (copyqueue.Written), or where that isn't known (macOS; the program ended) the bytes really in its
	copy's folder dest (copyqueue.Copied); then the bytes its check has read back (checked) on top.
	"""
	from campy import copyqueue
	done = copyqueue.Written(copier)
	if done is None:
		try:
			done = copyqueue.Copied(folder, dest) if dest and os.path.isdir(dest) else 0
		except OSError:
			done = 0
	return done + checked


def Copier(proc):
	# The copy program's psutil.Process (CopyCount), or None
	try:
		import psutil
		return psutil.Process(proc.pid)
	except Exception:
		return None


def CopyTo(settings):
	# The post: section's copy.to ("" when none)
	copy = settings.get("copy")
	return (copy.get("to") if isinstance(copy, dict) else copy) or ""


def CopiedMeanwhile(folder, to, known):
	"""
	(state, message) of a copy whose recording's folder went while it waited for another copy of it (CopyLock): that
	copy deleted it, its copy checked byte for byte (its copy's post.json, with this recording's id known, says so),
	or it was moved or deleted some other way. Nothing is copied or deleted then.
	"""
	dest, remote = CopyDest(folder, to)
	if not remote:
		there = Load(dest)
		local = str(there.get("steps", {}).get("copy", {}).get("local") or "")
		if known and there.get("id") == known and "deleted from this computer, its copy in" in local:
			return "done", "already copied into {} and deleted from this computer by another copy of it, which " \
				"checked every file byte for byte first; nothing copied or deleted by this one".format(dest)
	aside = os.path.normpath(folder) + copycheck.DELETING
	return "failed", "not copied: {} isn't there any more (moved or deleted while its copy waited for another copy of " \
		"it{}); nothing was copied, and nothing deleted".format(folder, ", which left {} half deleted".format(aside)
		if os.path.isdir(aside) else "")


def Robocopy(folder, dest):
	"""
	The copy, on Windows: robocopy, every file of folder into dest. /J (unbuffered I/O, robocopy's for large files),
	not /Z (restartable mode): on the Dell Pro Max Slim FCS1250 (Windows 11, a gigabit link to the lab's share, 30 November
	2026) one 4 GB file copied at 25.6 MB/s with /Z and at 114.8 MB/s with /J, the link's own speed. A file cut short
	is copied again from its start (with /Z, from where it got to); unbuffered, the copy doesn't fill this computer's
	memory with what it read either.
	"""
	return ["robocopy", folder, dest, "/E", "/J", "/R:3", "/W:10", "/NP", "/NFL", "/NDL"]


def RunCopier(command, started=None):
	"""
	subprocess.run(command, capture_output=True, text=True), with started(the process) called once it runs: the
	panel follows how much it has written so far (copyqueue.Written).
	"""
	with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
		if started is not None:
			try:
				started(proc)
			except Exception:
				pass
		try:
			stdout, stderr = proc.communicate()
		except BaseException:
			proc.kill()
			raise
	return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)


# What the copy step's details put into logs/post.json's copy step (campy-session post's, and the panel's: copyqueue):
# its check's result, and how long the copy and its check took (bytes: the files checked, in all), for MB/s
COPY_DETAILS = ("dest", "verified", "mismatched", "read_back", "files", "bytes", "copy_seconds", "check_seconds")


def StepCopy(folder, settings, log, stop=None, details=None, progress=None, started=None):
	"""
	The copy (robocopy on Windows, rsync elsewhere), then every file checked byte for byte (copycheck.Check).
	started(the copy program's process), once it runs: the panel's copies follow how much it has written (copyqueue).
	details (a dict): filled with the check's dest, files (each one's result), snapshot and read_back, for FinishCopy,
	and bytes, copy_seconds and check_seconds (how long the copy program ran, and the check after it).
	progress(bytes checked, in all).
	"""
	copy = settings.get("copy")
	if not copy:
		return "skipped", "no copy.to"
	to = copy.get("to") if isinstance(copy, dict) else copy
	if not to:
		return "skipped", "no copy.to"
	dest, remote = CopyDest(folder, to)
	# Never onto itself (copy.to the recordings' own folder: dest is then the recording, or the same disk through a
	# share): every file would be compared with itself and pass. Nothing copied, nothing deleted
	same = None if remote else SelfCopy(folder, dest)
	if same:
		return "failed", "not copied: {}. Copy it somewhere else (nothing was copied, and nothing deleted)".format(same)
	# None of the recording's files to copy (moved away or deleted since: post's own logs at most): a check of no files
	# would pass, and say every file was checked
	if not copycheck.Files(folder, POST_OWN):
		return "failed", "not copied: {} {} (moved or deleted?); nothing was copied, and nothing deleted".format(folder,
			"holds none of the recording's files" if os.path.isdir(folder) else "isn't there")
	# Never into another recording's copy of the same name either (sessionFolder false records into the same folder
	# again; two rigs' recordings start in the same second): nothing copied, nothing deleted, that copy as it was
	other = None if remote else OtherCopy(folder, dest)
	if other:
		return "failed", "not copied: {}. Copy it somewhere else, or move that folder away first (nothing was " \
			"copied, and nothing deleted)".format(other)
	t0 = time.monotonic()
	if not remote:
		os.makedirs(dest, exist_ok=True) # rsync makes only the last folder of a path (GNU rsync, on Linux)
		Claim(folder, dest)
		if details is not None:
			details["dest"] = dest # its post.json there says the step is running until CopyResult or FinishCopy
	if sys.platform == "win32" and not remote:
		command = Robocopy(folder, dest)
		out = RunCopier(command, started)
		ok = out.returncode < 8 # robocopy: 0-7 copied (or nothing to copy), 8 and up failed
	elif shutil.which("rsync"):
		command = ["rsync", "-a", "--partial", folder.rstrip("/\\") + "/", dest + "/"]
		out = RunCopier(command, started)
		ok = out.returncode == 0
	elif not remote:
		command = ["copy", folder, dest]
		try:
			shutil.copytree(folder, dest, dirs_exist_ok=True)
			out, ok = None, True
		except OSError as e:
			out, ok = None, False
			log.Say(str(e))
	else:
		return "failed", "copying to {} needs rsync".format(to)
	log.Say("copy: {}".format(" ".join(command)))
	if out is not None:
		for line in (out.stdout + out.stderr).strip().splitlines()[-15:]:
			log.Say("  " + line)
	if not ok:
		return "failed", "the copy to {} failed (exit code {})".format(dest, out.returncode if out else "-")
	copied = time.monotonic() - t0
	if remote:
		return "done", "copied to {} in {:.0f} s; not checked byte for byte (an rsync address: only a folder this " \
			"computer reaches is read back)".format(dest, copied)
	# Every file read again on both sides and compared, byte for byte (post's own logs aside: written to as it copies;
	# FinishCopy copies and checks them once the step's result is in them)
	log.Say("Checking the copy: every file read again here and in {}, and compared byte for byte.".format(dest))
	said = [time.monotonic()]

	def checked(done, total):
		if progress is not None:
			progress(done, total)
		if time.monotonic() - said[0] > 10: # post.json for the panel, and a line in post.log, every 10 s
			said[0] = time.monotonic()
			log.Progress("checking the copy: {:.1f} of {:.1f} GB".format(done / 1e9, total / 1e9),
				done / total if total else None)
	t1 = time.monotonic()
	files, snapshot, total = copycheck.Check(folder, dest, skip=POST_OWN, progress=checked, stop=stop)
	for f in files:
		log.Say("  {:9s} {} ({:,} bytes){}".format(f["result"], f["file"], f["bytes"] or 0,
			", sha256 " + f["sha256"] if f["sha256"] else ": " + f["why"]))
	# A file the check was stopped on or before (Ctrl-C) is neither the same nor not: never counted as either
	stopped = [f for f in files if f["result"] == "stopped"]
	bad = [f for f in files if f["result"] not in ("verified", "stopped")]
	how = copycheck.ReadBackText(files)
	if details is not None:
		details.update(dest=dest, snapshot=snapshot, read_back=how, verified=len(files) - len(bad) - len(stopped),
			mismatched=len(bad), files=[{k: f[k] for k in ("file", "bytes", "sha256", "result", "why")} for f in files],
			bytes=total, copy_seconds=round(copied, 3), check_seconds=round(time.monotonic() - t1, 3))
	if stopped:
		return "failed", "stopped (Ctrl-C): the check of the copy ({}) was not finished ({} of {} files not checked to " \
			"their end){}; nothing deleted".format(dest, len(stopped), len(files), "; {} of {} files not the same in " \
			"the copy: {}".format(len(bad), len(files), ", ".join("{} {}".format(f["file"], f["why"] or f["result"])
			for f in bad[:5])) if bad else "")
	if bad:
		return "failed", "{} of {} files not the same in the copy ({}): {}".format(len(bad), len(files), dest,
			", ".join("{} {}".format(f["file"], f["why"] or f["result"]) for f in bad[:5]))
	return "done", "copied to {} in {:.0f} s; every file checked byte for byte ({} files, {:.1f} GB, in {:.0f} s; " \
		"the copy's side read {})".format(dest, copied, len(files), total / 1e9, time.monotonic() - t1, how)


def CopyResult(folder, dest):
	"""
	The copy step's result, once it is in post's logs, into the copy's folder too, for a step that ended without
	FinishCopy (failed, stopped, left): its post.json there, from Claim and the copy program, said the step was running.
	Only into dest when it is this recording's copy (its post.json has the recording's id), never another recording's;
	nothing when it can't be reached. A copy cut short by a kill keeps saying running, never done.
	"""
	try:
		if dest and os.path.isdir(dest) and Load(dest).get("id") and Load(dest).get("id") == Load(folder).get("id"):
			copycheck.CopyFiles(folder, dest, [f for f in POST_OWN if not f.endswith(".tmp")])
	except OSError:
		pass


def RecordLocal(folder, text, dest=False):
	"""What became of the recording's folder here (deleted, kept and why) into its post.json's copy step: the
	folder's own (dest False), or, once deleted, the copy's (dest: the copy's folder), with a line in its post.log."""
	where = dest or folder
	try:
		saved = Load(where)
		saved["steps"].setdefault("copy", {})["local"] = text
		saved["steps"]["copy"]["local_time"] = Stamp()
		Save(where, saved)
		if dest:
			with open(os.path.join(dest, "logs", POST_LOG), "a", encoding="utf-8") as f:
				f.write("{} {}\n".format(Stamp(), text))
	except (OSError, ValueError, KeyError):
		pass


def FinishCopy(folder, details, log, delete=False, busy=None):
	"""
	After a copy that every file of passed (StepCopy's details) and whose result is in post.json: post's own logs
	copied again and checked (copycheck.CopyFiles); then, with delete, the folder deleted from this computer, its copy
	being on another disk (copycheck.Delete; busy: why something still wants it, or ""). Returns (local: "deleted", "kept" or "here", what
	happened). Nothing is deleted when anything isn't so, nor when the recording didn't stop cleanly (CleanStop), nor when
	a camera saved no frames (NoFrames).
	"""
	dest = details["dest"]
	logs = [f for f in POST_OWN if not f.endswith(".tmp")]
	unclean = None
	if delete:
		# A recording that didn't stop cleanly (campy-acquire failed, a camera's error) stays here, its copy checked or
		# not: it is looked at where it was made, and a failed start's folder is small
		clean, why = CleanStop(folder)
		if not clean:
			unclean = "{} {}".format(UNCLEAN_KEPT, why)
		elif NoFrames(folder): # the owner's choice (1 January 2027): it is looked at where it was made, too
			unclean = "{} {}".format(FRAMELESS_KEPT, ", ".join(NoFrames(folder)))
		delete = unclean is None
	if delete:
		text = "every file the same in the copy: deleting {} from this computer once post's logs are copied and " \
			"checked too".format(folder)
		log.Say(text)
		RecordLocal(folder, text)
	ok, why, snap = copycheck.CopyFiles(folder, dest, logs)
	if not ok:
		text = "{}; post's logs didn't copy: {}".format(unclean, why) if unclean else \
			"kept here: post's logs didn't copy: {}".format(why) if delete else "post's logs didn't copy: {}".format(why)
		log.Say(text)
		RecordLocal(folder, text)
		return ("kept" if delete or unclean else "here"), text
	if unclean:
		log.Say(unclean)
		RecordLocal(folder, unclean)
		copycheck.CopyFiles(folder, dest, logs) # the copy's logs say it too
		return "kept", unclean
	if not delete:
		return "here", "kept here (deleting after the copy is off)"
	snapshot = dict(details["snapshot"], **snap)
	deleted, text = copycheck.Delete(folder, snapshot, dest, busy=busy)
	if deleted:
		text = "{} deleted from this computer, its copy in {} checked byte for byte".format(folder, dest)
		RecordLocal(folder, text, dest=dest)
		log.out.write("[post] {}\n".format(text))
		log.out.flush()
		return "deleted", text
	log.Say(text)
	RecordLocal(folder, text)
	copycheck.CopyFiles(folder, dest, logs) # the copy's logs say it too (not needed: nothing was deleted)
	return "kept", text


# ------------------------------------------------------------------ run

def StepRun(folder, settings, log, stop=None):
	commands = settings.get("run") or []
	if not commands:
		return "skipped", "no commands"
	failed = 0
	for text in commands:
		if stop and stop():
			return "failed", "stopped (Ctrl-C)"
		command = str(text).replace("{folder}", shlex.quote(folder) if sys.platform != "win32" else '"{}"'.format(folder))
		log.Say("run: {}".format(command))
		out = subprocess.run(command, shell=True, capture_output=True, text=True, cwd=folder)
		for line in (out.stdout + out.stderr).strip().splitlines()[-30:]:
			log.Say("  " + line)
		if out.returncode != 0:
			log.Say("  ended with exit code {}".format(out.returncode))
			failed += 1
	if failed:
		return "failed", "{} of {} commands failed".format(failed, len(commands))
	return "done", "{} commands".format(len(commands))


# ------------------------------------------------------------------ all of them

def Load(folder):
	# Windows: a post.json there that can't be opened for a moment (an antivirus scanner or an indexer holding it, as
	# ReplaceRetry's renames) is tried again for as long, not taken for none. Taken for none, Id gave the recording a
	# new id and Save tried to write it over the post.json there, steps and all; that refused too, the copy failed
	# without a word (copy check scenario 7, GitHub's Windows runner, 30 November to 2 December 2026)
	path = os.path.join(folder, "logs", POST_JSON)
	for attempt in range(REPLACE_TRIES):
		try:
			with open(path) as f:
				return strictjson.load(f)
		except PermissionError:
			if not READ_RETRY or attempt == REPLACE_TRIES - 1 or not os.path.exists(path):
				break
			time.sleep(REPLACE_WAIT_S)
		except (OSError, ValueError):
			break
	return {"schema": 1, "steps": {}}


def Save(folder, state):
	if not state.get("id"):
		state["id"] = uuid.uuid4().hex # the recording's own, from its first post.json on (Id)
	path = os.path.join(folder, "logs", POST_JSON)
	tmp = path + ".tmp"
	with open(tmp, "w") as f:
		strictjson.dump(state, f, indent=1)
	ReplaceRetry(tmp, path) # Windows: refused while another program has post.json open


def FrameTimes(folder, cameras=()):
	"""{camera's folder: its frame times' SHA-256 (align.TimesSha256)}: which recording this is. Raises OSError when they
	can't be read. A folder there that can't be looked into (a disk's lost+found) is left out, unless it is one of cameras,
	those known to be a camera's."""
	left, times = [REPLACE_TRIES], {}
	for name in sorted(os.listdir(folder)):
		path = os.path.join(folder, name)
		try:
			ReadHeld(os.stat, os.path.join(path, "frametimes.npy"), left)
		except (FileNotFoundError, NotADirectoryError):
			continue
		except OSError:
			if name in cameras:
				raise
			continue
		times[name] = ReadHeld(align.TimesSha256, path, left)
	return times


def Another(before, now):
	"""
	Whether post.json's steps are another recording's, made in the same folder: before, the FrameTimes they ran on, now, this
	one's. The same recording has no frame times that it hadn't then: fewer when a camera's folder was deleted since, under
	another name when one was renamed. With no camera left it can't be told from a recording without video, and counts as
	another: then its steps run again, and its own copy is refused, where the other mistake would replace a recording's copy.
	"""
	return before != now and (not now or not set(now.values()) <= set(before.values()))


def ReadAlignment(folder):
	"""alignment.json, or None when there is none to go by."""
	try:
		with open(os.path.join(folder, "alignment.json"), encoding="utf-8") as f:
			data = strictjson.load(f)
	except (OSError, ValueError, RecursionError): # the last: nested too deep
		return None
	return data if isinstance(data, dict) else None


def AlignedNow(folder):
	"""Whether the align step is still done: not when there is no alignment.json, or one made from other frame times. An
	earlier campy's names none: it stays as it is, so that a recording's alignment never changes without being asked to
	(ThisRecordings says it can't be told). When the frame times can't be read, what was done stays done."""
	data = ReadAlignment(folder)
	try:
		return data is not None and not align.OtherTimes(folder, data)
	except OSError:
		return True


# Said of a post.json with no frame_times_sha256
UNSAID = "logs/post.json doesn't say which frame times it is of (an earlier campy wrote it, or they couldn't be read then). If " \
	"another recording was made in this folder since, what it calls done is not this one's, and a copy of this one could " \
	"replace that one's copy: move logs/post.json away, and run the steps again."


def ThisRecordings(folder, state, log):
	"""
	(post.json's state for the recording in folder, None), or (state, why it can't be told whose it is). Another recording's,
	made in the same folder before, is replaced by an empty one, saved at once: Id and the copy step read it from the disk.
	"""
	before = state.get("frame_times_sha256")
	before = before if isinstance(before, dict) and all(isinstance(v, str) for v in before.values()) else None
	try:
		times = FrameTimes(folder, before or ())
		data = ReadAlignment(folder) if before is None else None
		another = bool(data and align.OtherTimes(folder, data)) if before is None else Another(before, times)
	except OSError as e:
		if before is None:
			if state.get("id") or state.get("steps"):
				log.Say(UNSAID)
			return state, None
		return state, "the cameras' frame times can't be read ({}), so it can't be told whether " \
			"logs/post.json, with what is done and which copy is this recording's, is this one's".format(e.strerror or e)
	if another:
		log.Say("logs/post.json is another recording's, made in this folder before: every step runs again for this one.")
		state = {"schema": 1, "steps": {}, "frame_times_sha256": times} # a new id, so never copied into the other's copy
		Save(folder, state)
	elif before is None and (state.get("id") or state.get("steps")):
		# Not stamped with these frame times: it would then say for good that it is this one's
		log.Say(UNSAID)
	elif before is None:
		state["frame_times_sha256"] = times
	return state, None


def StepLine(step, state, message):
	"""A step's result, as its line in post.log ("copy: done, ..."): post's own (Steps), and the panel's copies'
	(copyqueue)."""
	return "{}: {}, {}.".format(step, state, message)


def Run(folder, settings, live_python=None, only=None, force=False, ffmpeg=None, stop=None, out=None, delete=False,
		keep_awake=True, levels=None):
	"""
	Runs the post-steps on folder: those of only (all by default), each
	unless done already (force: again, and after an unclean stop too).
	settings: the post: section. Returns {step: (state, message)}.
	delete: once the copy step has copied and checked every file, and every
	other step has run, the folder is deleted from this computer
	(FinishCopy); results then has "local": (deleted or kept, why).
	The copy step, to its delete, holds the recording's CopyLock: another
	copy of it (the panel's, or one by hand) is waited for first, and found
	done, or the recording deleted by it (CopiedMeanwhile).
	keep_awake: the config's keepAwake. While the steps run, the computer is
	kept out of sleep and standby, as campy-acquire keeps it while it
	records; the request is let go when they end, fail or are stopped.
	levels: gets {step: "warn"} for each step that is done and says something to
	be read (a camera that moved): the page's tag for it is yellow, not green.
	"""
	folder = os.path.abspath(folder)
	lock = CopyLock(folder)
	awake = keepawake.KeepAwake(keep_awake, reason=AWAKE_REASON) # started by Steps, after a clean stop only
	try:
		return Steps(folder, settings, live_python, only, force, ffmpeg, stop, out, delete, lock, awake,
			{} if levels is None else levels)
	finally:
		try:
			lock.Release()
		finally:
			awake.Stop()


def Steps(folder, settings, live_python, only, force, ffmpeg, stop, out, delete, lock, awake, levels):
	# Run's, the copy step's lock (CopyLock) taken here and let go by Run, and the keepAwake request started here and
	# let go by Run
	log = Log(folder, out)
	state = Load(folder)
	state, untold = ThisRecordings(folder, state, log)
	if untold:
		log.Say("Post-steps not run: {}. Run them again once they can be read, or move logs/post.json away first to run every "
			"step anew.".format(untold))
		return {step: ("failed", untold) for step in STEPS if only is None or step in only} # post.json stays as it was
	results = {}
	copied = {} # the copy step's check (StepCopy's details)
	counts = {"copier": None, "checked": 0} # how far the copy step has got, for its lock (CopyCount)
	steps = [s for s in STEPS if only is None or s in only]
	# For the panel while they run: the steps in order (plan), the one running, and its latest line and progress
	state.update(plan=steps, running=None, started=Stamp())
	saved = [0.0]

	def line(text, fraction):
		step = state.get("running")
		if not step or not text:
			return
		entry = state["steps"].setdefault(step, {"state": "running"})
		entry["message"] = text
		if fraction is not None:
			entry["fraction"] = fraction
		if time.monotonic() - saved[0] > 0.5 or fraction is not None: # at most twice a second, but every stage
			saved[0] = time.monotonic()
			try:
				Save(folder, state)
			except OSError:
				pass
	log.on_line = line
	clean, why = CleanStop(folder)
	if not clean and not force:
		log.Say("Post-steps skipped: the recording did not stop cleanly: {}.".format(why))
		log.Say("Once you have looked at it, run them anyway: campy-session post {} --force".format(
			'"{}"'.format(folder) if " " in folder else folder))
		for step in steps:
			results[step] = ("skipped", "not a clean stop: {}".format(why))
			state["steps"][step] = {"state": "skipped", "message": results[step][1], "time": Stamp()}
		Save(folder, state)
		return results
	for name in NoFrames(folder): # a clean stop all the same: the other cameras' steps run
		log.Say("WARNING: {} saved no frames in the whole recording (did the trigger reach it?): the steps below are of the "
			"other cameras.".format(name))
	# The computer stays awake until the steps have ended (Run lets it go): campy-acquire's request ended with the
	# recording, and a PC whose sleep timeout isn't Never would otherwise sleep through them (12 December 2026: 21
	# hours, on a Dell Pro Tower Plus with Modern Standby). The screen too, as while recording: Windows' documents
	# don't say that the system's request alone keeps a Modern Standby PC out of standby once its screen is off
	awake.Start()
	if awake.how:
		log.Say("Keeping this computer awake for the steps after the recording (keepAwake): {}.".format(awake.how))
	elif awake.problem:
		log.Say("Could not keep this computer awake for the steps after the recording: {}. Set its sleep timeout to "
			"Never, or they may stop until it next wakes.".format(awake.problem))
	for step in steps:
		if step == "copy" and CopyTo(settings) and lock.fd is None:
			# One copy of a recording at a time (CopyLock): the panel's, or another by hand, may be copying it,
			# checking it or deleting it. Waited for, said once (not into post.log: that copy checked it), then
			# what it did is found here
			try:
				state["id"] = Id(folder) # the copy's post.json says whose it is (CopiedMeanwhile)
				held = lock.Take("campy-session post", stop=stop, say=lambda text: (log.out.write(
					"[post] {}\n".format(text)), log.out.flush()))
			except OSError as e:
				results[step] = ("failed", "not copied: couldn't take the lock that keeps two copies of it apart "
					"({}); nothing was copied, and nothing deleted".format(e))
				log.Say(StepLine(step, *results[step])) # said, as every step's result is: never an exit code alone
				continue
			if not held:
				results[step] = ("skipped", "stopped (Ctrl-C) while another copy of it ran")
				log.Say(StepLine(step, *results[step]))
				continue
			HeldForCheck(stop) # the copy check's scenario 7 only
			# How far it gets, into the lock's file: a copy of it waiting meanwhile says when this one seems stalled
			dest, remote = CopyDest(folder, CopyTo(settings))
			lock.Follow(lambda: CopyCount(folder, None if remote else dest, counts["copier"], counts["checked"]),
				doing=lambda: {"copy": "checking the copy" if counts["checked"] else "copying", "run": "running the "
				"config's commands (post: run)"}.get(state.get("running"), "finishing (post's logs, the delete)"))
			if not os.path.isdir(folder):
				results[step] = CopiedMeanwhile(folder, CopyTo(settings), state.get("id"))
				log.out.write("[post] copy: {}, {}.\n".format(*results[step]))
				log.out.flush()
				for rest in steps[steps.index(step) + 1:]:
					results[rest] = ("skipped", "the recording's folder isn't here any more")
				if delete and results[step][0] == "done":
					results["local"] = ("deleted", results[step][1])
				return results
			fresh = Load(folder) # the other copy's result (done already, unless --force)
			if "copy" in fresh.get("steps", {}):
				state["steps"]["copy"] = fresh["steps"]["copy"]
		before = state["steps"].get(step, {})
		if before.get("state") == "done" and not force and (step != "align" or AlignedNow(folder)):
			results[step] = ("done", "done already, {}".format(before.get("time")))
			levels.update({step: before["level"]} if before.get("level") else {})
			log.Say("{}: done already ({}).".format(step, before.get("message")))
			continue
		if stop and stop():
			results[step] = ("skipped", "stopped (Ctrl-C)")
			continue
		t0 = time.monotonic()
		interrupted, details = None, {}
		state["running"] = step
		state["steps"][step] = {"state": "running", "message": "", "time": Stamp(), "fraction": 0.0}
		Save(folder, state)
		log.Say("{}...".format(step))
		try:
			if step == "remux":
				result = StepRemux(folder, settings, log, ffmpeg=ffmpeg, stop=stop)
			elif step == "join":
				result = StepJoin(folder, settings, log, ffmpeg=ffmpeg, stop=stop)
			elif step == "align":
				result = StepAlign(folder, settings, log, stop=stop)
			elif step == "moved":
				result = StepMoved(folder, settings, log, stop=stop, details=details)
			elif step == "audio":
				result = StepAudio(folder, settings, log, stop=stop)
			elif step == "calibrate":
				result = StepCalibrate(folder, settings, log, stop=stop, ffmpeg=ffmpeg, details=details)
			elif step == "cage":
				result = StepCage(folder, settings, log, stop=stop)
			elif step == "export":
				result = StepExport(folder, settings, log, live_python=live_python, force=force or bool(before), stop=stop)
			elif step == "match":
				result = StepMatch(folder, settings, log, ffmpeg=ffmpeg, force=force or bool(before), stop=stop)
			elif step == "copy":
				copied.clear()
				result = StepCopy(folder, settings, log, stop=stop, details=copied,
					progress=lambda done, total: counts.update(checked=done),
					started=lambda proc: counts.update(copier=Copier(proc)))
			else:
				result = StepRun(folder, settings, log, stop=stop)
		except Exception as e:
			result = ("failed", "{}: {}".format(type(e).__name__, e))
		except KeyboardInterrupt as e: # Ctrl-C by hand: said, here and in the copy, before it stops campy-session post
			result, interrupted = ("failed", "stopped (Ctrl-C)"), e
		results[step] = result
		state["running"] = None
		state["steps"][step] = {"state": result[0], "message": result[1], "time": Stamp(),
			"seconds": round(time.monotonic() - t0, 1)}
		if result[0] == "done" and details.get("level"):
			levels[step] = state["steps"][step]["level"] = details["level"]
		if step == "copy" and copied.get("files") is not None:
			state["steps"][step].update({k: copied[k] for k in COPY_DETAILS if k in copied})
		Save(folder, state)
		log.Say(StepLine(step, *result))
		if step == "copy" and not (result[0] == "done" and copied.get("files") is not None):
			CopyResult(folder, copied.get("dest")) # ended without FinishCopy: the copy's post.json says so too
		if interrupted is not None:
			raise interrupted
	# Post's logs copied again and checked, now that the copy's result is in them; then, with delete, the folder
	# deleted here: last, once nothing more is written into it
	if results.get("copy", ("",))[0] == "done" and copied.get("files") is not None and not copied.get("mismatched"):
		log.on_line = None
		local = FinishCopy(folder, copied, log, delete=delete)
		if delete:
			results["local"] = local
	return results


def Main(argv=None):
	"""campy-session post <folder>: the post-steps again, by hand."""
	from campy import session
	p = argparse.ArgumentParser(prog="campy-session post", description="Run the steps after a recording (remux, "
		"join, align, calibrate, moved, cage, audio, export, match, copy, run) on its folder, those not done yet; python -m pydoc campy.post "
		"says what each does.")
	p.add_argument("folder", help="the recording's folder")
	p.add_argument("--config", default="", help="the config whose post: section to use (default: the one "
		"campy-session ran, logs/session-config.yaml; else remux and export)")
	p.add_argument("--only", default="", help="these steps only, comma-separated: " + ", ".join(STEPS))
	p.add_argument("--force", action="store_true", help="run them after an unclean stop too, and again when done")
	p.add_argument("--ffmpeg", default="", help="the ffmpeg to remux with (default: imageio-ffmpeg's)")
	p.add_argument("--to", default="", help="the copy step copies into this folder (as copy.to: it makes "
		"<folder>/<the recording's name>), in place of the config's; the panel's \"Copy each recording to\" box says it")
	p.add_argument("--delete-after-verify", action="store_true", help="once the copy step has copied the folder and "
		"found every file the same in the copy, byte for byte, delete the folder from this computer (not when a "
		"program has a file in it open, or something in it changed since the check); also the config's "
		"copy.delete_after_verify. With a copy done already, add --force to copy and check it again")
	args = p.parse_args(argv)
	folder = os.path.abspath(args.folder)
	if not os.path.isdir(folder):
		print("campy-session post: no folder {}".format(folder), file=sys.stderr)
		return 1
	only = [s.strip() for s in args.only.split(",") if s.strip()] or None
	if only and any(s not in STEPS for s in only):
		print("campy-session post: --only takes {}".format(", ".join(STEPS)), file=sys.stderr)
		return 1
	config_path = args.config or os.path.join(folder, "logs", "session-config.yaml")
	settings, live, keep_awake = dict(session.POST_DEFAULTS), {}, True
	if os.path.isfile(config_path):
		try:
			config = session.Config(config_path)
		except session.SessionError as e:
			print("campy-session post: {}".format(e), file=sys.stderr)
			return 1
		settings, live = config.post, config.live or {}
		keep_awake = bool(config.Value("keepAwake", True)) # the recording's, its command line's included
	copy = settings.get("copy") if isinstance(settings.get("copy"), dict) else {}
	delete = args.delete_after_verify or bool(copy.get("delete_after_verify"))
	if args.to:
		settings = dict(settings, copy={"to": args.to})
	try:
		live_python = session.LivePython(live)[0]
	except session.SessionError:
		live_python = None
	results = Run(folder, settings, live_python=live_python, only=only, force=args.force, ffmpeg=args.ffmpeg or None,
		delete=delete, keep_awake=keep_awake)
	local = results.pop("local", None)
	if delete and local is None and results.get("copy", ("",))[0] == "done":
		to = settings["copy"].get("to") if isinstance(settings.get("copy"), dict) else settings.get("copy")
		if to and CopyDest(folder, to)[1]:
			print("campy-session post: nothing deleted: the copy wasn't checked (an rsync address isn't read back), "
				"so the folder is kept; copy into a folder this computer reaches to have it checked and deleted",
				file=sys.stderr)
		else:
			print("campy-session post: nothing deleted: the copy was done already (add --force to copy and check it "
				"again, then delete)", file=sys.stderr)
	return 1 if any(state == "failed" for state, _ in results.values()) or (delete and local and local[0] == "kept") or \
		all(state == "skipped" and "clean stop" in message for state, message in results.values()) else 0
