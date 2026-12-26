"""
campy-aim's window (campy/aim.py), in Qt (PyQt5) as campy-live-view's is
(LUC3D-LIVE's luc3d_live/liveviewqt.py): the cameras beside a panel of their numbers and
buttons.

Each camera's tile shows its newest frame (a colour camera's demosaiced),
with:
  - lines through the frame's centre and a cross at it, for aiming (l);
  - the region its focus score is measured over (dashed; c: the middle of
    the frame or all of it), and the score: a bar of the score against its
    peak, green within 3% of it, and the numbers;
  - its pixels clipped at 255 in red (x), and its brightness histogram,
    with the share clipped;
  - its gain, and its frame rate.

Keys: the arrows left and right, Tab, or 1-9 pick a camera (or a click on
it); up and down its gain by --gain-step dB (1), with Shift by a tenth of
that; z (or Enter, or a double click) its centre at 1:1, one frame pixel to
one screen pixel, for fine focus, and z again every camera; r its focus
peak again, Shift+R every camera's; s saves every camera's gain as
cameraGain into the config; q or Esc quits (Esc first leaves the 1:1 view),
once its question is answered "Close campy-aim": a key is too easily pressed
by mistake (the window's close button and the panel's Close campy-aim close
it at once).
"""

import math, os, signal, sys, time

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

from campy import aim, qtask
from campy.utils.utils import Say

Qt = QtCore.Qt
PANEL_WIDTH = 300
TICK_MS = 100 # the view, drawn again this often
PANEL_EVERY_S = 0.25
AT_PEAK = 0.97 # the focus bar is green within 3% of the peak
HIST_W, HIST_H = 128, 44

LINE = QtGui.QColor(255, 230, 0, 200)
REGION = QtGui.QColor(0, 220, 255, 200)
SELECTED = QtGui.QColor(80, 170, 255)
RED = QtGui.QColor(255, 60, 60)
GREEN = QtGui.QColor(60, 220, 90)
AMBER = QtGui.QColor(255, 170, 0)


def Shown(frame, pixelFormat):
	"""A frame as BGR for the view: a Bayer one demosaiced, gray made three channels."""
	import cv2
	from campy import cameraview
	image = np.asarray(frame)
	code = cameraview.BAYER_CODES.get(pixelFormat) # the camera window's Bayer table (campy/cameraview.py)
	if code is not None and (image.ndim == 2 or image.shape[2] == 1):
		return cv2.cvtColor(np.ascontiguousarray(image.reshape(image.shape[:2])), getattr(cv2, code))
	bgr = pixelFormat == "bgr24" and image.ndim == 3 and image.shape[2] == 3
	if image.ndim == 3 and image.shape[2] == 1:
		image = image[:, :, 0]
	if image.ndim == 2:
		return cv2.cvtColor(np.ascontiguousarray(image), cv2.COLOR_GRAY2BGR)
	image = np.ascontiguousarray(image[:, :, :3])
	return image if bgr else cv2.cvtColor(image, cv2.COLOR_RGB2BGR)


def Clipped(frame):
	"""Where the frame is at 255, in any channel: a 2-D mask."""
	frame = np.asarray(frame)
	mask = frame >= aim.CLIPPED
	return mask.any(axis=2) if mask.ndim == 3 else mask


def QImageOf(bgr, ratio=1.0):
	h, w = bgr.shape[:2]
	image = QtGui.QImage(bgr.data, w, h, bgr.strides[0], QtGui.QImage.Format_BGR888).copy()
	image.setDevicePixelRatio(ratio)
	return image


def Grid(count, width, height, aspect):
	"""(columns, rows) that show count tiles of this aspect (w / h) largest in width x height."""
	best = (1, count, 0.0)
	for cols in range(1, count + 1):
		rows = math.ceil(count / cols)
		tw, th = width / cols, height / rows
		scale = min(tw / aspect, th)
		if scale > best[2]:
			best = (cols, rows, scale)
	return best[0], best[1]


class Picture(QtWidgets.QWidget):
	"""The cameras' tiles (or one camera's centre at 1:1), and the mouse on them."""

	def __init__(self, window):
		super().__init__()
		self.window_ = window
		self.tiles = [] # (camera index, QRect) as last drawn
		self.setMinimumSize(320, 240)
		self.setFocusPolicy(Qt.NoFocus)

	def paintEvent(self, event):
		painter = QtGui.QPainter(self)
		painter.fillRect(self.rect(), QtGui.QColor(16, 16, 16))
		try:
			if self.window_.zoom:
				self.DrawZoom(painter)
			else:
				self.DrawGrid(painter)
		except Exception as e: # Qt would not say it
			self.window_.failed = "{}: {}".format(type(e).__name__, e)
		finally:
			painter.end()

	# -- every camera

	def DrawGrid(self, painter):
		cameras = self.window_.rig.cameras
		aspect = 4 / 3
		for camera in cameras:
			frame, _, _ = camera.Snapshot()
			if frame is not None:
				aspect = frame.shape[1] / max(frame.shape[0], 1)
				break
		W, H = self.width(), self.height()
		cols, rows = Grid(len(cameras), W, H, aspect)
		tw, th = W // cols, H // rows
		self.tiles = []
		for k, camera in enumerate(cameras):
			rect = QtCore.QRect((k % cols) * tw, (k // cols) * th, tw, th)
			self.tiles.append((k, rect))
			self.DrawTile(painter, rect.adjusted(2, 2, -2, -2), camera, k == self.window_.selected)

	def DrawTile(self, painter, rect, camera, selected):
		import cv2
		frame, gray, numbers = camera.Snapshot()
		window = self.window_
		if selected:
			painter.setPen(QtGui.QPen(SELECTED, 3))
			painter.drawRect(rect.adjusted(-1, -1, 1, 1))
		if frame is None:
			self.Words(painter, rect.x() + 8, rect.y() + 20, [(camera.name, None),
				(camera.lost and "lost: {}".format(camera.lost) or "waiting for its first frame", RED if camera.lost
				else None)])
			return
		h, w = frame.shape[:2]
		ratio = self.devicePixelRatioF()
		scale = min(rect.width() / w, rect.height() / h)
		tw, th = max(1, int(w * scale * ratio)), max(1, int(h * scale * ratio))
		shown = Shown(frame, camera.pixelFormat)
		small = cv2.resize(shown, (tw, th), interpolation=cv2.INTER_AREA if scale * ratio < 1 else cv2.INTER_NEAREST)
		if window.showClipped and numbers and numbers["clipped"] > 0:
			mask = cv2.resize(Clipped(frame).astype(np.uint8) * 255, (tw, th), interpolation=cv2.INTER_AREA) > 0
			small[mask] = (0, 0, 255)
		x0 = rect.x() + (rect.width() - tw / ratio) / 2
		y0 = rect.y() + (rect.height() - th / ratio) / 2
		painter.drawImage(QtCore.QPointF(x0, y0), QImageOf(small, ratio))
		def At(fx, fy):
			return QtCore.QPointF(x0 + fx * scale, y0 + fy * scale)
		self.Overlay(painter, At, w, h, scale, camera.region)
		self.Numbers(painter, rect, camera, numbers)
		if numbers:
			self.Histogram(painter, QtCore.QRect(rect.x() + 6, rect.bottom() - HIST_H - 6, HIST_W, HIST_H), numbers)

	def Overlay(self, painter, At, w, h, scale, region):
		window = self.window_
		if window.showLines:
			painter.setPen(QtGui.QPen(LINE, 1, Qt.DashLine))
			painter.drawLine(At(w / 2, 0), At(w / 2, h))
			painter.drawLine(At(0, h / 2), At(w, h / 2))
			painter.setPen(QtGui.QPen(LINE, 2))
			r = min(w, h) * 0.06
			centre = At(w / 2, h / 2)
			painter.drawEllipse(centre, r * scale, r * scale)
		if region == "centre":
			top, bottom, left, right = aim.Region((h, w), region)
			painter.setPen(QtGui.QPen(REGION, 2, Qt.DashLine))
			painter.setBrush(Qt.NoBrush)
			painter.drawRect(QtCore.QRectF(At(left, top), At(right, bottom)))

	def Numbers(self, painter, rect, camera, numbers):
		gain = camera.GainDb()
		lines = [("{}  gain {}  {:.1f} fps".format(camera.name, "{:.1f} dB".format(gain) if gain is not None else "?",
			camera.Fps()), None)]
		if camera.lost:
			lines.append(("lost: {}".format(camera.lost), RED))
		if numbers:
			share = numbers.get("share")
			lines.append(("focus {:.1f}  peak {:.1f}{}".format(numbers["score"], numbers["peak"] or 0,
				"  ({:.0f}%)".format(100 * share) if share is not None else ""), None))
			lines.append(("mean {:.0f}  clipped {:.2f}%".format(numbers["mean"], numbers["clipped"]),
				RED if numbers["clipped"] >= 0.1 else None))
		if camera.gainSaid:
			lines.append((camera.gainSaid, AMBER))
		bottom = self.Words(painter, rect.x() + 6, rect.y() + 6, lines)
		if numbers and numbers.get("share") is not None:
			self.FocusBar(painter, QtCore.QRectF(rect.x() + 6, bottom + 4, 140, 8), numbers["share"])

	def Words(self, painter, x, y, lines):
		# Lines of text on a dark box, from (x, y) down; returns the box's bottom
		font = painter.font()
		font.setPixelSize(13)
		painter.setFont(font)
		metrics = QtGui.QFontMetrics(font)
		height = metrics.height()
		width = max(metrics.horizontalAdvance(text) for text, _ in lines) + 8
		painter.fillRect(QtCore.QRectF(x, y, width, height * len(lines) + 4), QtGui.QColor(0, 0, 0, 200))
		for k, (text, colour) in enumerate(lines):
			painter.setPen(colour or QtGui.QColor(235, 235, 235))
			painter.drawText(QtCore.QPointF(x + 4, y + 2 + metrics.ascent() + k * height), text)
		return y + height * len(lines) + 4

	def FocusBar(self, painter, rect, share):
		painter.fillRect(rect, QtGui.QColor(40, 40, 40, 200))
		filled = QtCore.QRectF(rect.x(), rect.y(), rect.width() * max(0.0, min(share, 1.0)), rect.height())
		painter.fillRect(filled, GREEN if share >= AT_PEAK else AMBER)
		painter.setPen(QtGui.QPen(QtGui.QColor(235, 235, 235), 1))
		painter.drawLine(QtCore.QPointF(rect.right(), rect.top() - 2), QtCore.QPointF(rect.right(), rect.bottom() + 2))

	def Histogram(self, painter, rect, numbers):
		counts = np.asarray(numbers["histogram"], np.float64)
		bins = counts.reshape(HIST_W, -1).sum(axis=1) if counts.size % HIST_W == 0 else counts
		# Heights by the square root of each bin's count, so a spike (black, or clipped) leaves the rest visible
		top = max(float(bins.max()), 1.0)
		painter.fillRect(rect, QtGui.QColor(0, 0, 0, 170))
		painter.setPen(Qt.NoPen)
		painter.setBrush(QtGui.QColor(220, 220, 220))
		step = rect.width() / len(bins)
		for k, c in enumerate(bins[:-1]):
			height = rect.height() * min(1.0, math.sqrt(c / top))
			if height > 0:
				painter.fillRect(QtCore.QRectF(rect.x() + k * step, rect.bottom() - height, max(step, 1), height),
					QtGui.QColor(220, 220, 220))
		if numbers["clipped"] > 0:
			# The pixels at 255, as a red bar at the right end, wider than a bin so it is seen
			height = rect.height() * min(1.0, math.sqrt(counts[-1] / top))
			painter.fillRect(QtCore.QRectF(rect.right() - 3, rect.bottom() - height, 3, height), RED)
		painter.setBrush(Qt.NoBrush)
		painter.setPen(QtGui.QPen(QtGui.QColor(120, 120, 120), 1))
		painter.drawRect(rect)

	# -- one camera's centre at 1:1

	def DrawZoom(self, painter):
		window = self.window_
		self.tiles = []
		camera = window.rig.cameras[window.selected]
		frame, _, numbers = camera.Snapshot()
		rect = self.rect()
		if frame is None:
			self.Words(painter, 8, 8, [(camera.name, None), ("waiting for its first frame", None)])
			return
		ratio = self.devicePixelRatioF()
		h, w = frame.shape[:2]
		cw, ch = min(w, int(rect.width() * ratio)), min(h, int(rect.height() * ratio))
		left, top = (w - cw) // 2, (h - ch) // 2
		crop = np.ascontiguousarray(frame[top:top + ch, left:left + cw])
		# The whole frame demosaiced first, so a Bayer crop keeps its pattern
		shown = Shown(frame, camera.pixelFormat)[top:top + ch, left:left + cw].copy()
		if window.showClipped and numbers and numbers["clipped"] > 0:
			shown[Clipped(crop)] = (0, 0, 255)
		x0 = (rect.width() - cw / ratio) / 2
		y0 = (rect.height() - ch / ratio) / 2
		painter.drawImage(QtCore.QPointF(x0, y0), QImageOf(np.ascontiguousarray(shown), ratio))
		def At(fx, fy):
			return QtCore.QPointF(x0 + (fx - left) / ratio, y0 + (fy - top) / ratio)
		if window.showLines:
			painter.setPen(QtGui.QPen(LINE, 1, Qt.DashLine))
			painter.drawLine(At(w / 2, top), At(w / 2, top + ch))
			painter.drawLine(At(left, h / 2), At(left + cw, h / 2))
		self.Numbers(painter, QtCore.QRect(0, 0, rect.width(), rect.height()), camera, numbers)
		self.Words(painter, 6, rect.height() - 26, [("1:1, the middle {} x {} of {} x {} (z: every camera)".format(
			cw, ch, w, h), None)])

	# -- the mouse

	def At(self, event):
		for k, rect in self.tiles:
			if rect.contains(event.pos()):
				return k
		return None

	def mousePressEvent(self, event):
		k = self.At(event)
		if k is not None:
			self.window_.Select(k)

	def mouseDoubleClickEvent(self, event):
		k = self.At(event)
		if k is not None:
			self.window_.Select(k)
		self.window_.Zoom()


class Window(QtWidgets.QWidget):
	"""The cameras (Picture) and the panel: each camera's numbers, the buttons, and what was last done."""

	def __init__(self, rig, gainStep=1.0):
		super().__init__()
		self.rig = rig
		self.gainStep = float(gainStep)
		self.selected = 0
		self.zoom = False
		self.showLines = True
		self.showClipped = True
		self.failed = None
		self.message = "" # what the last action did (a save, a gain change refused)
		self.unsaved = False # a gain changed since the last save
		self.Confirm = self.ConfirmClose # q and Esc ask this first (tests answer it)
		self.saidAt = 0.0
		self.start = time.monotonic()
		self.setWindowTitle("campy-aim: {}".format(rig.config))
		self.picture = Picture(self)
		panel = QtWidgets.QWidget()
		panel.setFixedWidth(PANEL_WIDTH)
		panel.setStyleSheet("QWidget { background: #181818; color: #e6e6e6; font-size: 12px; } "
			"QPushButton { background: #2a2a2a; border: 1px solid #555; padding: 4px 8px; } "
			"QPushButton:checked { background: #14466e; border-color: #e6e6e6; }")
		column = QtWidgets.QVBoxLayout(panel)
		self.table = QtWidgets.QLabel()
		self.table.setTextFormat(Qt.RichText)
		self.table.setWordWrap(True)
		self.table.setAlignment(Qt.AlignTop | Qt.AlignLeft)
		column.addWidget(self.table)
		self.buttons = {}
		grid = QtWidgets.QGridLayout()
		for k, (label, key, checkable) in enumerate((("Gain down (Down)", "down", False),
				("Gain up (Up)", "up", False), ("Reset peak (r)", "r", False), ("1:1 centre (z)", "z", True),
				("Lines (l)", "l", True), ("Clipped in red (x)", "x", True), ("Focus: whole frame (c)", "c", True),
				("Save gains (s)", "s", False))):
			button = QtWidgets.QPushButton(label)
			button.setCheckable(checkable)
			button.setFocusPolicy(Qt.NoFocus)
			button.clicked.connect(lambda checked, key=key: self.Key(key))
			grid.addWidget(button, k // 2, k % 2)
			self.buttons[key] = button
		column.addLayout(grid)
		self.status = QtWidgets.QLabel()
		self.status.setWordWrap(True)
		self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
		column.addWidget(self.status)
		help = QtWidgets.QLabel("Left/right, Tab or 1-9: a camera. Up/down: its gain ({:g} dB; Shift {:g}). r: its "
			"focus peak again (Shift+R: all). z: its centre at 1:1. s: save every camera's gain as cameraGain. q: "
			"quit (it asks first).".format(self.gainStep, self.gainStep / 10))
		help.setWordWrap(True)
		help.setStyleSheet("color: #9a9a9a;")
		column.addWidget(help)
		column.addStretch(1)
		layout = QtWidgets.QHBoxLayout(self)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.setSpacing(0)
		layout.addWidget(self.picture, 1)
		layout.addWidget(panel)
		self.setFocusPolicy(Qt.StrongFocus)
		self.Sync()
		self.timer = QtCore.QTimer(self)
		self.timer.timeout.connect(self.Tick)
		self.timer.start(TICK_MS)

	def Tick(self):
		self.picture.update()
		now = time.monotonic()
		if now - self.saidAt >= PANEL_EVERY_S:
			self.saidAt = now
			self.Say()

	def Say(self):
		# The panel's table: a row per camera, the picked one marked
		rows = []
		for k, camera in enumerate(self.rig.cameras):
			_, _, m = camera.Snapshot()
			gain = camera.GainDb()
			share = m.get("share") if m else None
			clipped = m["clipped"] if m else None
			cells = [("&#9656; " if k == self.selected else "") + Escape(camera.name),
				"{:.1f} dB".format(gain) if gain is not None else "-",
				"{:.0f}%".format(100 * share) if share is not None else "-",
				"{:.0f}".format(m["mean"]) if m else "-",
				'<span style="color: {}">{:.2f}%</span>'.format("#ff5050" if clipped >= 0.1 else "#e6e6e6", clipped)
					if clipped is not None else "-",
				"{:.0f}".format(camera.Fps())]
			rows.append("<tr>" + "".join("<td>{}</td>".format(c) for c in cells) + "</tr>")
		head = "<tr>" + "".join('<td style="color: #9a9a9a">{}</td>'.format(c) for c in ("camera", "gain", "focus",
			"mean", "clipped", "fps")) + "</tr>"
		self.table.setText('<table cellspacing="0" cellpadding="3">{}{}</table>'.format(head, "".join(rows)))
		self.status.setText(Escape(self.message))

	def Sync(self):
		# The checkable buttons as the view is
		self.buttons["z"].setChecked(self.zoom)
		self.buttons["l"].setChecked(self.showLines)
		self.buttons["x"].setChecked(self.showClipped)
		self.buttons["c"].setChecked(self.rig.region == "whole")

	def Selected(self):
		return self.rig.cameras[self.selected]

	def Select(self, k):
		self.selected = max(0, min(int(k), len(self.rig.cameras) - 1))
		self.Say()
		self.picture.update()

	def Zoom(self):
		self.zoom = not self.zoom
		self.Sync()
		self.picture.update()

	def Gain(self, step):
		camera = self.Selected()
		got = camera.Step(step)
		self.message = "{}: gain to {:.1f} dB.".format(camera.name, got) if got is not None else \
			"{}: {}.".format(camera.name, camera.gainSaid)
		if got is not None:
			self.unsaved = True

	def Save(self):
		try:
			self.message = self.rig.SaveGains()
			self.unsaved = False
		except aim.AimError as e:
			self.message = str(e)
		Say(self.message)
		self.Say()

	def Key(self, key, shift=False):
		"""What a key (or the button for it) does: 'up', 'down', 'left', 'right', 'tab', 'enter', 'esc' or a letter."""
		step = self.gainStep / 10 if shift else self.gainStep
		if key in ("up", "+", "="):
			self.Gain(step)
		elif key in ("down", "-"):
			self.Gain(-step)
		elif key in ("right", "tab"):
			self.Select((self.selected + 1) % len(self.rig.cameras))
		elif key == "left":
			self.Select((self.selected - 1) % len(self.rig.cameras))
		elif key.isdigit() and key != "0":
			if int(key) <= len(self.rig.cameras):
				self.Select(int(key) - 1)
		elif key in ("z", "enter"):
			self.Zoom()
		elif key == "r":
			self.Selected().ResetPeak()
			self.message = "{}: focus peak reset.".format(self.Selected().name)
		elif key == "R":
			self.rig.ResetPeaks()
			self.message = "Every camera's focus peak reset."
		elif key == "c":
			self.rig.SetRegion("whole" if self.rig.region == "centre" else "centre")
			self.message = "Focus over {} (peaks reset).".format("the whole frame" if self.rig.region == "whole" else
				"the middle of the frame")
		elif key == "l":
			self.showLines = not self.showLines
		elif key == "x":
			self.showClipped = not self.showClipped
		elif key == "s":
			self.Save()
		elif key == "esc":
			if self.zoom:
				self.Zoom()
			else:
				self.Quit()
		elif key == "q":
			self.Quit()
		self.Sync()
		self.Say()
		self.picture.update()

	def Quit(self):
		# q, or Esc outside the 1:1 view: closes once its question is answered yes
		if self.Confirm():
			self.close()
		else:
			self.message = "Still open."

	def ConfirmClose(self):
		# q and Esc: "Close campy-aim?", "Keep it open" by default (campy/qtask.py)
		return qtask.CloseAsked(self, "campy-aim", "The gains changed here and not saved (s) are lost: the next "
			"recording opens the cameras with the config's." if self.unsaved else "The cameras are let go of for the next "
			"recording.")

	def keyPressEvent(self, event):
		keys = {Qt.Key_Up: "up", Qt.Key_Down: "down", Qt.Key_Left: "left", Qt.Key_Right: "right", Qt.Key_Tab: "tab",
			Qt.Key_Return: "enter", Qt.Key_Enter: "enter", Qt.Key_Escape: "esc"}
		shift = bool(event.modifiers() & Qt.ShiftModifier)
		key = keys.get(event.key()) or event.text()
		if not key:
			return super().keyPressEvent(event)
		self.Key(key, shift)

	def focusNextPrevChild(self, forward):
		return False # Tab picks the next camera, not the next button

	def closeEvent(self, event):
		self.timer.stop()
		app = QtWidgets.QApplication.instance()
		if app is not None:
			app.quit()
		super().closeEvent(event)


def Escape(text):
	return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def OffscreenFonts(environ=None, windows=None):
	"""On Windows, Qt's offscreen platform (a --png over SSH, with no screen) looks for fonts only in PyQt5's own
	folder, which has none, and draws no text at all. Name Windows' fonts for it, unless a folder is named already."""
	environ = os.environ if environ is None else environ
	windows = sys.platform == "win32" if windows is None else windows
	if windows and environ.get("QT_QPA_PLATFORM", "").startswith("offscreen") and not environ.get("QT_QPA_FONTDIR"):
		environ["QT_QPA_FONTDIR"] = os.path.join(environ.get("WINDIR") or "C:\\Windows", "Fonts")


def Run(rig, args):
	OffscreenFonts()
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([sys.argv[0]])
	window = Window(rig, args.gain_step)
	window.resize(1280, 800)
	window.show()
	if args.seconds:
		QtCore.QTimer.singleShot(int(args.seconds * 1000), window.close)
	stop = getattr(args, "stop_file", None)
	if stop:
		# The panel's Close campy-aim: closes at once, as the window's close button does (no question)
		def Look():
			if os.path.exists(stop) and window.isVisible():
				Say("Closed from the panel's page (its stop file).")
				window.close()
		watch = QtCore.QTimer(window)
		watch.timeout.connect(Look)
		watch.start(aim.STOP_EVERY_MS)
	if args.png and args.seconds:
		# The window as it is just before it closes
		QtCore.QTimer.singleShot(int(max(args.seconds - 0.3, 0.2) * 1000), lambda: window.grab().save(args.png))
	# Ctrl+C: Python takes it when it next runs, at the next tick; Qt would not stop for it
	previous = signal.signal(signal.SIGINT, lambda *a: window.close())
	try:
		app.exec_()
	finally:
		signal.signal(signal.SIGINT, previous)
	if args.png and not args.seconds:
		window.grab().save(args.png)
	if window.failed:
		Say("The window failed: {}".format(window.failed))
		return 1
	return 0
