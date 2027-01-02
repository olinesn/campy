"""
Each run records into a new folder, and never replaces files already there.

Each run of campy-acquire records into a new folder inside videoFolder,
named by the date and time it started: <videoFolder>/2026-10-18_17-30-05/
(sessionFolder, on by default; MakeSessionFolder); a calibration recording's
(CalibrationRecording) ends in _calibration: 2026-10-18_17-30-05_calibration/
(labelCalibrationFolder). So campy-acquire can be
run again and again with the same config. sessionFolder False records into
videoFolder itself, as campy always did, under the checks below. sessionPath
records into a folder another program chose (campy-session), under the same
checks (GivenSession).

A calibration video, one whose videoFilename has "calibration" in it
(0-calibration.mp4), goes into <cameraName>/calibration_images/, where luc3d
and sleap-anipose look for a camera's calibration video. The camera's other
files stay in <cameraName>/.

A recording writes, for each camera, into <videoFolder>/<cameraName>/: its
video (videoFilename), frametimes.npy, hosttimes.npy, frametimes.mat,
metadata.csv and replugs.csv (campy/replugnotes.py), and for a RatCam ratcam_frames.csv and ratcam_sync.csv; after
an ffmpeg restart (restartFfmpeg) also segments.csv and the video's later
parts (0.part2.mp4, ...: campy/segments.py); and trigger.json, session.json
(campy/manifest.py) and alerts.log (campy/watch.py) into videoFolder.
imageio-ffmpeg starts ffmpeg with -y, and campy opened the others with "w",
so a second recording into the same
videoFolder replaced the first one's files without a word (the ChronicRecord
PC, 2026-10-18). Now:

- campy-acquire stops before it looks for cameras when any of those files is
  there, whatever preflight is set to, and says which and what to do (Check;
  a new session folder holds none). segments.csv and the later parts count
  too, though they are not claimed below (LaterFiles), and so do
  what campy-align, campy-labsync and campy-match made from an earlier
  recording (MadeFiles).
- Before the camera processes start, it makes every one of them, empty, each
  only if it is not there (Claim, O_EXCL). Of two campys started into the
  same folder, only one gets them; the other stops, and removes only the
  empty files it made itself.
- A camera process opens each file through Open, which refuses a file that
  holds anything the process did not write itself. Claim's empty files it
  takes: they hold nothing to lose. A camera process that finds its files
  taken (CheckCamera) records nothing, and says why.
- When the recording ends, the files still empty are removed (Release), so a
  camera that saved no frames leaves only what it always left.

There is no setting to turn this off: a new recording goes into a new
videoFolder, or the old one is moved away first.
"""

import contextlib, errno, glob, io, os, re, time

# metadata.csv is written as UTF-8, whatever the computer's own encoding, so that a path or name with
# é, ü or µ in it reads back the same on every computer. One written before that, on Windows, is in
# Windows' own code page: ReadMetadataText reads it as that (cp1252).
METADATA_ENCODING = "utf-8"
OLD_WINDOWS_ENCODING = "cp1252"


def ReadMetadataText(path):
	"""A metadata.csv opened for csv.reader: UTF-8, or Windows' cp1252 for one written before campy wrote UTF-8.
	Raises OSError as open does."""
	with open(path, "rb") as f:
		data = f.read()
	try:
		text = data.decode(METADATA_ENCODING)
	except UnicodeDecodeError:
		text = data.decode(OLD_WINDOWS_ENCODING, errors="replace")
	return io.StringIO(text, newline="")

# The session folder, for the camera processes: they read the config again,
# and would otherwise make a folder of their own (UseSession)
SESSION_ENV = "CAMPY_SESSION_FOLDER"
SESSION_FORMAT = "%Y-%m-%d_%H-%M-%S" # no colons: Windows paths cannot hold them

# A calibration video goes into this folder in its camera's: where luc3d
# and sleap-anipose look for it (Calibration)
CALIBRATION_WORD = "calibration"
CALIBRATION_FOLDER = "calibration_images"
# A calibration recording's own folder ends in this, after its date and time (2026-12-18_14-30-05_calibration), so
# it is told from a recording wherever it is seen: beside other recordings, copied to a share, in LUC3D's file
# list. The date stays first, so folders still sort by when they were made (calibrate.Newest). labelCalibrationFolder
# False leaves it off (MakeSessionFolder)
CALIBRATION_SUFFIX = "_calibration"

TRIGGER_FILE = "trigger.json" # trigger.SaveStart
SYNC_FILE = "sync.json" # the trigger's sync output: trigger.SaveStart, read by campy-syncmatch
SESSION_FILE = "session.json" # how the recording was made: manifest.Session
# In the folder of a recording that did not start (requireAllCameras: manifest.MarkNotStarted), for a person who opens it.
# One of the recording's files, so that one left from an earlier start is never found beside a real recording
NOT_A_RECORDING = "NOT_A_RECORDING.txt"
ALERTS_FILE = "alerts.log" # what the recording watch found: watch.Watch. Its alone: campy-session's devices' watch writes
# alerts-devices.log (devicewatch.LOG) and campy-watch alerts-live.log, which are no files of the recording's
RATCAM_FILES = ("ratcam_frames.csv", "ratcam_sync.csv") # ratcam.Logs
REPLUGS_FILE = "replugs.csv" # each time the camera was unplugged, as it happens: replugnotes.Notes
SEGMENTS_FILE = "segments.csv" # segments.SEGMENTS_FILE (segments imports this module, so not the other way)
# campy-box's logs in a recording's folder, as campy-session starts it (its --out): <BOX_LOGS>.events.jsonl,
# .json, .cameras.json (the camera pulses' start, which campy-align reads), ...
BOX_LOGS = os.path.join("box", "campy-box")


class WouldOverwrite(Exception):
	"""A recording would replace files already there. Its text says which, and what to do."""


def CameraFolder(cam_params):
	# As unicam.CameraFolder
	return os.path.join(cam_params["videoFolder"], cam_params["cameraName"])


def Calibration(cam_params):
	# A calibration video: the camera's videoFilename has "calibration" in
	# it, in any case (0-calibration.mp4)
	return CALIBRATION_WORD in os.path.basename(str(cam_params["videoFilename"])).lower()


def CalibrationCameras(params):
	# The cameras whose video is a calibration video (videoFilename can be one per camera)
	from campy import configurator
	return [params["cameraNames"][n] for n in range(params["numCams"])
		if Calibration(configurator.CameraParams(params, n))]


def CalibrationNames(names):
	"""Whether videoFilename (one name, or a list of one per camera) names a calibration video for any camera."""
	names = names if isinstance(names, (list, tuple)) else [names]
	return any(CALIBRATION_WORD in os.path.basename(str(n)).lower() for n in names)


def CalibrationRecording(params):
	"""
	Whether a recording with these params is a calibration recording: any camera's videoFilename has "calibration" in
	it. That name is what sends the videos into <camera>/calibration_images/, where calibrat3 (campy-calibrate),
	sleap-anipose and LUC3D look for a calibration's videos, so it is the one sign every program already reads. The
	post: calibrate: step is not (a calibration may be made later, by hand), nor is the experiment's title.
	"""
	return CalibrationNames(params.get("videoFilename", ""))


def LabelCalibration(params):
	# Whether a calibration recording's folder gets CALIBRATION_SUFFIX (labelCalibrationFolder, on by default)
	value = params.get("labelCalibrationFolder", True)
	return str(value).lower() not in ("false", "off", "0", "no", "none")


def VideoFolder(cam_params):
	# Where the camera's video goes: its folder, or for a calibration video
	# the calibration_images folder in it
	folder = CameraFolder(cam_params)
	return os.path.join(folder, CALIBRATION_FOLDER) if Calibration(cam_params) else folder


def VideoPath(cam_params):
	return os.path.join(VideoFolder(cam_params), str(cam_params["videoFilename"]))


def CameraFiles(cam_params):
	# Every file one camera's recording writes
	names = ["frametimes.npy", "hosttimes.npy", "frametimes.mat", "metadata.csv", REPLUGS_FILE]
	if cam_params.get("cameraMake") == "ratcam":
		names += list(RATCAM_FILES)
	return [VideoPath(cam_params)] + [os.path.join(CameraFolder(cam_params), name) for name in names]


def LaterFiles(cam_params):
	# The camera's segments.csv and its video's later parts (0.part2.mp4, ...:
	# segments.PartName) already there. A recording writes them only after an
	# ffmpeg restart, so they are not claimed up front (how many there will be
	# is not known), but one left from an earlier recording stops it all the same
	found = [os.path.join(CameraFolder(cam_params), SEGMENTS_FILE)]
	found = [path for path in found if os.path.lexists(path)]
	stem, ext = os.path.splitext(os.path.normcase(os.path.basename(VideoPath(cam_params))))
	part = re.compile(re.escape(stem) + r"\.part(\d+)" + re.escape(ext) + "$")
	try:
		names = os.listdir(VideoFolder(cam_params))
	except OSError:
		names = []
	parts = [(int(m.group(1)), name) for name, m in ((name, part.match(os.path.normcase(name))) for name in names) if m]
	return found + [os.path.join(VideoFolder(cam_params), name) for _, name in sorted(parts)]


def MadeFiles(params):
	"""
	What campy made from an earlier recording, already there though that one's own files were moved away: campy-align's
	alignment.json and aligned.csv, campy-labsync's labclock.json and <stream>_labtime.csv, campy-match's matched/ (known by
	its matched.json: another folder of that name is the user's). The new recording's frames are numbered 1, 2, 3, ... too,
	so whatever reads these would take them for the new one's.
	"""
	from campy import configurator
	paths = [os.path.join(params["videoFolder"], "alignment.json")]
	paths += [os.path.join(CameraFolder(configurator.CameraParams(params, n)), "aligned.csv") for n in range(params["numCams"])]
	paths.append(os.path.join(params["videoFolder"], "labclock.json"))
	paths += sorted(glob.glob(os.path.join(glob.escape(params["videoFolder"]), "*_labtime.csv")))
	paths = [path for path in paths if os.path.lexists(path)]
	matched = os.path.join(params["videoFolder"], "matched")
	return paths + [matched] if os.path.isfile(os.path.join(matched, "matched.json")) else paths


def RecordingFiles(params):
	# Every file a recording with these params writes, as (path, n_cam), n_cam
	# None for trigger.json, session.json, alerts.log, NOT_A_RECORDING.txt and sync.json (with syncPin)
	from campy import configurator # it imports the camera modules, which import this one
	names = (TRIGGER_FILE, SESSION_FILE, ALERTS_FILE, NOT_A_RECORDING)
	names += (SYNC_FILE,) if str(params.get("syncPin", "None")) != "None" else ()
	files = [(os.path.join(params["videoFolder"], name), None) for name in names]
	for n in range(params["numCams"]):
		files += [(path, n) for path in CameraFiles(configurator.CameraParams(params, n))]
	return files


def Existing(params):
	# The recording's files already there: RecordingFiles' and LaterFiles', and MadeFiles'. With any of them
	# campy-session post's logs/post.json, named so that it is moved away too. Not alone: a start that recorded nothing
	# leaves one, which must not stop the next (SetPostAside)
	from campy import configurator
	existing = [path for path, n in RecordingFiles(params) if os.path.lexists(path)]
	for n in range(params["numCams"]):
		existing += LaterFiles(configurator.CameraParams(params, n))
	existing += MadeFiles(params)
	post = os.path.join(params["videoFolder"], *POST_JSON)
	return existing + [post] if existing and os.path.lexists(post) else existing


def Key(path):
	return os.path.normcase(os.path.abspath(path))


def Size(path):
	try:
		return os.path.getsize(path)
	except OSError:
		return None


def Listing(paths, root):
	# The files, one line per folder, relative to root; an empty one marked so
	# (left by a campy that stopped before it wrote it)
	folders = {}
	for path in paths:
		folder, name = os.path.split(os.path.relpath(os.path.abspath(path), root))
		folders.setdefault(folder, []).append(name + (os.sep if os.path.isdir(path) else " (empty)" if Size(path) == 0 else ""))
	return "\n".join("  {}{}".format(folder + os.sep if folder else "", ", ".join(names))
		for folder, names in folders.items())


def Message(params, existing):
	root = os.path.abspath(params["videoFolder"])
	return "Stopped before recording: {} already holds a recording, and campy never replaces one. " \
		"These files are there:\n{}\nRecord into a new folder (--videoFolder, or videoFolder in the config), " \
		"or move this one away first.".format(root, Listing(existing, root))


def SessionFolders(params):
	return bool(params.get("sessionFolder", True))


def GivenSession(params):
	"""
	The folder sessionPath names, made absolute, or None ("None"): the run
	records into it instead of a new <videoFolder>/<date_time>/, whatever
	sessionFolder says. A program that starts campy-acquire (campy-session)
	makes it first, to keep its own logs there; campy makes it otherwise.
	Like a session folder of campy's own, it may hold other files, but none
	of the recording's (Check).
	"""
	path = params.get("sessionPath", "None")
	if path in (None, "", "None"):
		return None
	return os.path.abspath(str(path))


def MakeSessionFolder(params, now=None):
	"""
	Makes this run's folder inside videoFolder, named by the date and time
	(local), and returns its path. A calibration recording's (CalibrationRecording)
	ends in _calibration (2026-12-18_14-30-05_calibration), unless
	labelCalibrationFolder is False. A name already taken (two runs started in
	the same second) gets _2, _3, ...: os.mkdir makes a folder only if it is
	not there, so no two runs get the same one.
	"""
	base = params["videoFolder"]
	stamp = time.strftime(SESSION_FORMAT, time.localtime(now))
	if CalibrationRecording(params) and LabelCalibration(params):
		stamp += CALIBRATION_SUFFIX
	os.makedirs(base, exist_ok=True)
	count = 1
	while True:
		path = os.path.join(base, stamp if count == 1 else "{}_{}".format(stamp, count))
		try:
			os.mkdir(path)
			return os.path.abspath(path)
		except FileExistsError:
			count += 1


def UseSession(params, folder):
	# This run records into folder; the configured videoFolder is kept as
	# videoFolderRoot (an emu camera reads its clip from there)
	params["videoFolderRoot"] = params["videoFolder"]
	params["videoFolder"] = folder
	return params


def Check(params):
	"""
	Raises WouldOverwrite, saying why, when a recording with these params
	would replace a file: one already there, or one two cameras would both
	write (the same cameraNames). Opens nothing: campy-acquire runs it first.
	"""
	CheckNames(params)
	existing = Existing(params)
	if existing:
		raise WouldOverwrite(Message(params, existing))


def CheckNames(params):
	# Two cameras with one name would write the same files
	owners = {}
	names = params["cameraNames"]
	for path, n in RecordingFiles(params):
		other = owners.setdefault(Key(path), n)
		if other != n:
			who = ["trigger.json" if m is None else names[m] for m in (other, n)]
			raise WouldOverwrite("Stopped before recording: {} and {} would both write {}. Give each camera "
				"its own name (cameraNames).".format(who[0], who[1], path))


POST_JSON, POST_ASIDE = ("logs", "post.json"), ("logs", "post.earlier.json")
COVERAGE, COVERAGE_ASIDE = "calibration_coverage.json", "calibration_coverage.earlier.json" # campy/boardcoverage.py's


def SetPostAside(folder):
	"""
	An earlier recording's logs/post.json, left in the folder a new one is about to go into (no file of a recording is
	there: Check), becomes post.earlier.json: its steps are not done for the new one, and its id would let the new one be
	copied over the earlier one's copy. post tells most of these by their frame times (post.Another), but a recording
	without video has none. Raises WouldOverwrite when it can't be renamed.

	So does what campy-live-view said of an earlier calibration's board: the new one's viewer would take it for its own
	recording's, "enough" or "record again" before the board is shown. That is only feedback, so it stops nothing.
	"""
	for _ in range(10): # Windows refuses it while the panel reads it
		try:
			os.replace(os.path.join(folder, COVERAGE), os.path.join(folder, COVERAGE_ASIDE))
			break
		except FileNotFoundError:
			break
		except OSError:
			time.sleep(0.05)
	path = os.path.join(folder, *POST_JSON)
	try:
		os.replace(path, os.path.join(folder, *POST_ASIDE))
	except FileNotFoundError:
		pass
	except OSError as e:
		raise WouldOverwrite("Stopped before recording: {} is an earlier recording's, and couldn't be renamed ({}). Move it "
			"away first.".format(path, e.strerror or e))


def Claim(params):
	"""
	Makes every file of the recording, empty, each only if it is not there
	(O_EXCL), before the camera processes start. Returns them as
	RecordingFiles does. Raises WouldOverwrite if one is there, after
	removing the ones it made.
	"""
	made = []
	try:
		if Existing(params):
			raise FileExistsError
		SetPostAside(params["videoFolder"])
		for path, n in RecordingFiles(params):
			os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
			os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)))
			made.append((path, n))
	except FileExistsError:
		Release(made)
		Check(params) # says what is there
		raise WouldOverwrite(Message(params, Existing(params)))
	return made


def Release(files):
	# Removes the files that are still empty: made by Claim, never written
	for path, n in files:
		try:
			if os.path.getsize(path) == 0:
				os.remove(path)
		except OSError:
			pass


FILES_TAKEN = "its files are already there" # why a camera is not ready when another program wrote into its files


def Frameless(files, names, grabbed, ffmpegs, missing):
	"""
	Of Claim's files, those Discard may remove: a camera's, when it saved no
	frame. Not when it grabbed any (grabbed(n): how many), nor while its ffmpeg
	may still write (ffmpegs: {n: pid}), nor files that another program wrote
	into (missing: {name: why it was not ready}, FILES_TAKEN).
	"""
	return [(path, n) for path, n in files if n is not None and not grabbed(n) and not ffmpegs.get(n) and
		missing.get(names[n]) != FILES_TAKEN]


def Discard(files):
	"""
	Removes a recording's files of the cameras that saved no frame, when the
	recording did not start (requireAllCameras): each camera's video is opened
	before the trigger starts, so it is there with no frame in it, beside its
	settings, and would look like a recording's. files: Frameless's, so only
	files this run made. Their folders too, once empty.
	"""
	folders = set()
	for path, n in files:
		try:
			os.remove(path)
		except OSError:
			pass
		folders.add(os.path.dirname(path))
	for folder in sorted(folders, key=len, reverse=True): # calibration_images before the camera's folder it is in
		try:
			os.rmdir(folder) # only when it is empty
		except OSError:
			pass


# The files this process has written: it may write them again (metadata.csv
# is written as the camera starts, and again with the totals)
_written = set()


def Taken(path):
	# Holds something this process did not write
	return Key(path) not in _written and bool(Size(path))


def CheckCamera(cam_params):
	# In the camera process, before its camera opens: raises WouldOverwrite
	# if any of its files holds something already
	taken = [path for path in CameraFiles(cam_params) + LaterFiles(cam_params) if Taken(path)]
	if taken:
		root = os.path.abspath(cam_params["videoFolder"])
		raise WouldOverwrite("not recording: {} already holds a recording, and campy never replaces one:\n{}"
			.format(root, Listing(taken, root)))


def Open(path, mode="w", **kwargs):
	"""
	open(path, mode), for a file a recording writes, but refusing one that
	holds anything this process did not write itself (WouldOverwrite). An
	empty one, Claim's, is taken.
	"""
	if Key(path) in _written:
		return open(path, mode, **kwargs)
	try:
		f = open(path, mode.replace("w", "x"), **kwargs)
	except FileExistsError:
		if Size(path):
			raise WouldOverwrite("{} is already there, and campy never replaces a recording's files.".format(
				os.path.abspath(path)))
		f = open(path, mode, **kwargs)
	_written.add(Key(path))
	return f


@contextlib.contextmanager
def Replace(path, mode="w", **kwargs):
	"""
	As Open, for a file written whole: written beside it (<path>.tmp) and
	moved into place once closed (os.replace), as segments.csv is. A write
	that fails, or a process killed part way, leaves the file as it was
	(metadata.csv's settings, written as the camera started; no part of a
	frametimes.mat), never a part of the new one. Refuses, as Open does, a
	file this process did not write.
	"""
	if Key(path) not in _written:
		Open(path, mode, **kwargs).close() # refused when it holds anything; an empty one (Claim's) is taken
	tmp = path + ".tmp"
	try:
		with open(tmp, mode, **kwargs) as f:
			yield f
		os.replace(tmp, path) # closed first: Windows replaces only a closed file
	except BaseException:
		try:
			os.remove(tmp)
		except OSError:
			pass
		raise


# What os.fsync says on a file system that can't flush a file, or a folder (some network and virtual machine shares)
NO_FLUSH = {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP}


def OnDisk(path):
	"""Has a file that was written and closed, and its name in its folder, on the disk itself, for a power cut. (Windows writes
	a folder's list of names by itself, and opens none.) Raises OSError when it can't; not on a file system that has no such thing
	(NO_FLUSH): the file is written there all the same."""
	for at in (path,) if os.name == "nt" else (path, os.path.dirname(os.path.abspath(path))):
		handle = os.open(at, os.O_RDWR if os.name == "nt" else os.O_RDONLY)
		try:
			os.fsync(handle)
		except OSError as e:
			if e.errno not in NO_FLUSH:
				raise
		finally:
			os.close(handle)


def Take(path):
	# For a file another program writes (ffmpeg's video, which it opens with
	# -y): made empty here first, so that it replaces nothing
	Open(path, "wb").close()
