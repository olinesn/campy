# TEMPORARY diagnostic for PR #710 (to be removed in the next commit): which Qt box crashes Windows' offscreen Qt.
# Each kind runs in its own process, so a crash can't end the test worker; the results are the skip reason (-rs).
import os, subprocess, sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = r'''
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
mode = sys.argv[1]
if mode == "box-fonts":
    os.environ["QT_QPA_FONTDIR"] = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
from PyQt5 import QtCore, QtWidgets
app = QtWidgets.QApplication([])
def Later(f):
    QtCore.QTimer.singleShot(300, f)
if mode in ("box", "box-fonts", "box-noicon", "box-show"):
    b = QtWidgets.QMessageBox()
    if mode != "box-noicon":
        b.setIcon(QtWidgets.QMessageBox.Question)
    b.setText("x")
    b.addButton("a", QtWidgets.QMessageBox.AcceptRole)
    if mode == "box-show":
        b.show()
        for _ in range(20):
            app.processEvents()
        b.close()
    else:
        Later(b.reject)
        b.exec_()
elif mode == "dialog":
    d = QtWidgets.QDialog()
    Later(d.reject)
    d.exec_()
elif mode == "qtask":
    from campy import qtask
    Later(lambda: app.activeModalWidget().reject())
    print("answer", qtask.CloseAsked(None, "x", "y"))
print("ok", mode)
'''


def test_which_qt_box_crashes_offscreen():
	pytest.importorskip("PyQt5")
	said = []
	env = dict(os.environ, PYTHONPATH=REPO)
	for mode in ("dialog", "qtask", "box-noicon", "box", "box-fonts", "box-show"):
		try:
			done = subprocess.run([sys.executable, "-c", SCRIPT, mode], env=env, capture_output=True, text=True,
				timeout=60)
			tail = done.stdout.strip().splitlines()[-1:] or [(done.stderr.strip().splitlines() or [""])[-1]]
			said.append("{}: exit {} {}".format(mode, done.returncode, tail[0][:80]))
		except subprocess.TimeoutExpired:
			said.append("{}: timed out".format(mode))
	pytest.skip("DIAG " + sys.platform + " | " + " | ".join(said))
