"""
The question campy's Qt windows ask before a key closes them (campy-aim's
window, campy/aimqt.py; campy-live-view's, campy/liveviewqt.py): q or Esc is
too easily pressed by mistake. The window's own close button, the panel's
Close campy-aim, --seconds and Ctrl-C close them without asking.
"""

from PyQt5 import QtWidgets

CLOSE, KEEP = "close", "keep"


def CloseAsked(parent, what, detail=""):
	"""
	Asks "Close <what>?": True for its "Close <what>" button. "Keep it open"
	is the default, for Enter, Space and Esc, so a key pressed by mistake,
	or twice, never closes the window.
	"""
	box = QtWidgets.QMessageBox(parent)
	box.setIcon(QtWidgets.QMessageBox.Question)
	box.setWindowTitle(what)
	box.setText("Close {}?".format(what))
	if detail:
		box.setInformativeText(detail)
	close = box.addButton("Close {}".format(what), QtWidgets.QMessageBox.AcceptRole)
	close.setObjectName(CLOSE)
	keep = box.addButton("Keep it open", QtWidgets.QMessageBox.RejectRole)
	keep.setObjectName(KEEP)
	box.setDefaultButton(keep)
	box.setEscapeButton(keep)
	keep.setFocus() # Space presses the focused button: this one, whether or not the window is active yet
	box.exec_()
	return box.clickedButton() is close
