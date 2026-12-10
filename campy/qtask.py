"""
The question campy's Qt windows ask before a key closes them (campy-aim's
window, campy/aimqt.py; campy-live-view's, LUC3D-LIVE's luc3d_live/liveviewqt.py): q or Esc is
too easily pressed by mistake. The window's own close button, the panel's
Close campy-aim, --seconds and Ctrl-C close them without asking.

A QDialog of its own, not a QMessageBox: a QMessageBox's exec_() crashed
Windows' screenless (offscreen) Qt in CI (an access violation in Qt).
"""

from PyQt5 import QtGui, QtWidgets

CLOSE, KEEP, TEXT, DETAIL = "close", "keep", "text", "detail"


def CloseAsked(parent, what, detail=""):
	"""
	Asks "Close <what>?": True for its "Close <what>" button. "Keep it open"
	is the default and has the focus, and Esc is it too, so Enter, Space or
	Esc (a key pressed by mistake, or twice) never closes the window.
	"""
	dialog = QtWidgets.QDialog(parent)
	dialog.setWindowTitle(what)
	column = QtWidgets.QVBoxLayout(dialog)
	text = QtWidgets.QLabel("Close {}?".format(what))
	text.setObjectName(TEXT)
	font = QtGui.QFont(text.font())
	font.setBold(True)
	text.setFont(font)
	column.addWidget(text)
	if detail:
		said = QtWidgets.QLabel(detail)
		said.setObjectName(DETAIL)
		said.setWordWrap(True)
		column.addWidget(said)
	row = QtWidgets.QHBoxLayout()
	row.addStretch(1)
	close = QtWidgets.QPushButton("Close {}".format(what))
	close.setObjectName(CLOSE)
	close.setAutoDefault(False) # Enter goes to the default button, never to this one
	close.clicked.connect(dialog.accept)
	keep = QtWidgets.QPushButton("Keep it open")
	keep.setObjectName(KEEP)
	keep.setDefault(True) # Enter
	keep.clicked.connect(dialog.reject) # Esc rejects the dialog too
	row.addWidget(close)
	row.addWidget(keep)
	column.addLayout(row)
	keep.setFocus() # Space presses the focused button: this one, whether or not the window is active yet
	return dialog.exec_() == QtWidgets.QDialog.Accepted
