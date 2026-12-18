"""
campy-acquire's camera window: every camera's newest frame, side by side, in
one window, with each camera's name, frame number, frames per second and what
is wrong with it (NO FRAMES, LOST, CAMERA LOST, PAUSED: the same checks as
campy-live-view, luc3d_feeds.livehealth). Nothing else: no tracking, 3D or
cage. That is LUC3D-LIVE's campy-live-view, which campy-session opens for a
tracked recording. This one needs only campy, so campy-acquire shows its
cameras without LUC3D-LIVE installed.

campy-acquire starts it (campy/acquireview.py) with displayFrameRate above 0,
as python -m campy.cameraview, reading the cameras' rings (liveFeed, campy's
livefeed: <name>-0, <name>-1, ...). It draws with OpenCV, in Qt's window
(PyQt5), or OpenCV's own window without PyQt5. It ends when every camera's
feed has ended (the recording stopped), when its window is closed, or at
--seconds.

  python -m campy.cameraview --name campy-live --cameras 3 --fps 10
"""

import argparse, math, sys, time

import numpy as np

from campy import livefeed, livehealth

TILE_W = 480 # each camera's tile, wide; its height keeps the frame's shape
WAIT_S = 30.0 # for the cameras' rings to appear
BACKGROUND, TEXT, WARN = (24, 24, 24), (235, 235, 235), (60, 60, 230) # BGR
BAYER_CODES = {"bayer_rggb8": "COLOR_BayerBG2BGR", "bayer_bggr8": "COLOR_BayerRG2BGR",
	"bayer_gbrg8": "COLOR_BayerGR2BGR", "bayer_grbg8": "COLOR_BayerGB2BGR"} # OpenCV names Bayer patterns one off


def Say(text):
	print("[{}] {}".format(time.strftime("%H:%M:%S"), text), flush=True)


def ToBGR(cv2, image, pixelFormat):
	"""A camera's frame as 8-bit BGR: a Bayer mosaic demosaiced by its pattern, bgr24 as it is, gray or RGB."""
	img = image
	if img.dtype != np.uint8:
		img = (img >> 8).astype(np.uint8) if img.dtype == np.uint16 else np.clip(img, 0, 255).astype(np.uint8)
	code = BAYER_CODES.get(pixelFormat)
	if img.ndim == 3 and img.shape[2] == 1:
		img = img[:, :, 0]
	if code is not None and img.ndim == 2:
		return cv2.cvtColor(np.ascontiguousarray(img), getattr(cv2, code))
	if img.ndim == 2:
		return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
	if pixelFormat == "bgr24":
		return np.ascontiguousarray(img)
	return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)


class CameraView:
	"""The cameras' rings, read and composed into one picture (Compose); Done once every feed has ended."""

	def __init__(self, names, frameRate=0.0, pause_s=None, stop_s=None, say=Say):
		import cv2
		self.cv2, self.say = cv2, say
		self.names = list(names)
		self.readers = None
		self.rig = livehealth.Rig(self.names, frameRate, pause_s=pause_s, stop_s=stop_s)
		self.pixelFormats = []
		self.buffers = []
		self.shown = [None] * len(self.names) # the frame number each tile last showed
		self.tiles = [None] * len(self.names)
		self.composed = 0

	def Attach(self):
		"""Whether every camera's ring is there (and attached): until then the view waits, showing nothing."""
		if self.readers is not None:
			return True
		readers = []
		try:
			for name in self.names:
				readers.append(livefeed.RingReader(name))
		except (FileNotFoundError, ValueError, OSError):
			for reader in readers:
				reader.Close()
			return False
		self.readers = readers
		self.pixelFormats = [livefeed.PixelFormat(r) for r in readers]
		self.buffers = [np.empty(r.shape, r.dtype) for r in readers]
		self.names = [r.cameraName or n for r, n in zip(readers, self.names)]
		self.say("Live feed: {}".format(", ".join("{} {}x{}".format(n, r.shape[1], r.shape[0])
			for n, r in zip(self.names, readers))))
		return True

	def Done(self):
		return self.readers is not None and all(r.Ended() or r.Replaced() for r in self.readers)

	def Tile(self, c, status):
		cv2 = self.cv2
		reader = self.readers[c]
		latest = reader.Latest()
		if latest >= 0 and latest != self.shown[c]:
			frame = reader.Read(latest, self.buffers[c])
			if frame is not None:
				image = ToBGR(cv2, frame.image, self.pixelFormats[c])
				h = max(1, int(round(image.shape[0] * TILE_W / image.shape[1])))
				self.tiles[c] = cv2.resize(image, (TILE_W, h), interpolation=cv2.INTER_AREA)
				self.shown[c] = latest
		tile = self.tiles[c]
		if tile is None:
			h, w = reader.shape[:2]
			tile = np.full((max(1, int(round(h * TILE_W / w))), TILE_W, 3), BACKGROUND, np.uint8)
		tile = tile.copy()
		camera = status.cameras[c] if status is not None and c < len(status.cameras) else None
		fps = " {:.1f} fps".format(camera.fps) if camera is not None and camera.fps is not None else ""
		label = "{}  #{}{}".format(self.names[c], self.shown[c] if self.shown[c] is not None else "-", fps)
		cv2.putText(tile, label, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3, cv2.LINE_AA)
		cv2.putText(tile, label, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, TEXT, 1, cv2.LINE_AA)
		problems = [tag for tag, _ in camera.problems] if camera is not None else []
		if problems:
			cv2.putText(tile, " ".join(problems), (8, tile.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.7, WARN, 2,
				cv2.LINE_AA)
		return tile

	def Compose(self):
		"""Every camera's tile in a grid (as near square as it goes), as one BGR picture; None before the rings."""
		if not self.Attach():
			return None
		self.rig.Sample(self.readers)
		status = self.rig.Status()
		tiles = [self.Tile(c, status) for c in range(len(self.readers))]
		cols = max(1, math.ceil(math.sqrt(len(tiles))))
		rows = math.ceil(len(tiles) / cols)
		h = max(t.shape[0] for t in tiles)
		picture = np.full((rows * h, cols * TILE_W, 3), BACKGROUND, np.uint8)
		for c, tile in enumerate(tiles):
			y, x = (c // cols) * h, (c % cols) * TILE_W
			picture[y:y + tile.shape[0], x:x + TILE_W] = tile
		self.composed += 1
		return picture

	def Close(self):
		for reader in self.readers or []:
			reader.Close()
		self.readers = None


def RingNames(args):
	if args.rings:
		return [r for r in args.rings.split(",") if r]
	return [livefeed.RingName(args.name, c) for c in range(args.cameras)]


def Run(args, say=Say):
	try:
		view = CameraView(RingNames(args), args.fps, args.pause_sec, args.stop_sec, say=say)
	except ImportError as e:
		say("No camera window: {} (pip install opencv-python-headless).".format(e))
		return 1
	gui = args.gui
	if gui == "auto":
		try:
			import PyQt5.QtWidgets # noqa: F401
			gui = "qt"
		except ImportError:
			gui = "opencv"
	say("Showing {} at {:g} fps ({}).".format(", ".join(view.names), args.fps,
		{"qt": "Qt's window", "opencv": "OpenCV's window", "none": "no window"}[gui]))
	try:
		if gui == "qt":
			return RunQt(view, args, say)
		return RunLoop(view, args, say, gui == "opencv")
	finally:
		say("Camera window closed after {} pictures.".format(view.composed))
		view.Close()


def _Ended(view, args, t0, say):
	if view.Done():
		say("Every camera's feed has ended: closing.")
		return True
	if args.seconds and time.monotonic() - t0 >= args.seconds:
		return True
	if view.readers is None and time.monotonic() - t0 >= args.wait:
		say("No camera feed after {:g} s ({}): closing.".format(args.wait, ", ".join(view.names)))
		return True
	return False


def RunLoop(view, args, say, window):
	cv2 = view.cv2
	t0 = time.monotonic()
	period = 1.0 / max(args.fps, 0.1)
	while not _Ended(view, args, t0, say):
		started = time.monotonic()
		picture = view.Compose()
		if window and picture is not None:
			try:
				cv2.imshow("campy", picture)
				if cv2.waitKey(1) & 0xFF in (27, ord("q")):
					return 0
			except cv2.error as e:
				say("Cannot open a window: {}".format(str(e).strip().splitlines()[-1]))
				return 1
		time.sleep(max(0.0, period - (time.monotonic() - started)))
	return 0


def RunQt(view, args, say):
	from PyQt5 import QtCore, QtGui, QtWidgets
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["campy"])
	label = QtWidgets.QLabel()
	label.setWindowTitle("campy: {} cameras".format(len(view.names)))
	label.setAlignment(QtCore.Qt.AlignCenter)
	label.setStyleSheet("background: rgb(24, 24, 24); color: rgb(235, 235, 235)")
	label.setText("Waiting for the cameras' feeds ...")
	label.resize(960, 540)
	label.show()
	t0 = time.monotonic()
	held = {}

	def Tick():
		if _Ended(view, args, t0, say):
			app.quit()
			return
		picture = view.Compose()
		if picture is None:
			return
		rgb = np.ascontiguousarray(picture[:, :, ::-1])
		held["rgb"] = rgb # QImage reads it in place: kept until the next
		image = QtGui.QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QtGui.QImage.Format_RGB888)
		pixmap = QtGui.QPixmap.fromImage(image)
		size = label.size()
		label.setPixmap(pixmap.scaled(size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
			if size.width() > 10 else pixmap)

	timer = QtCore.QTimer()
	timer.timeout.connect(Tick)
	timer.start(int(1000 / max(args.fps, 0.1)))
	app.exec_()
	timer.stop()
	label.close()
	return 0


def Main(argv=None):
	p = argparse.ArgumentParser(prog="python -m campy.cameraview", description="campy-acquire's camera window: every "
		"camera's newest frame in one window, with its health.")
	p.add_argument("--name", default="campy-live", help="campy's liveFeedName (default: campy-live)")
	p.add_argument("--cameras", type=int, default=1, help="How many cameras (default: 1)")
	p.add_argument("--rings", help="The cameras' rings, comma-separated, instead of --name and --cameras")
	p.add_argument("--fps", type=float, default=10.0, help="Pictures a second (campy-acquire: displayFrameRate)")
	p.add_argument("--pause-sec", type=float, default=None, help="alertTriggerPauseSec: every camera quiet at once "
		"is the trigger pausing (PAUSED), until --stop-sec")
	p.add_argument("--stop-sec", type=float, default=None, help="alertNoFramesSec")
	p.add_argument("--seconds", type=float, default=0.0, help="Close after this long (default: when the feeds end)")
	p.add_argument("--wait", type=float, default=WAIT_S, help="How long to wait for the rings (default: %(default)s s)")
	p.add_argument("--gui", default="auto", choices=["auto", "qt", "opencv", "none"], help="Qt's window (with PyQt5), "
		"OpenCV's, or none (a test)")
	return Run(p.parse_args(argv))


if __name__ == "__main__":
	sys.exit(Main())
