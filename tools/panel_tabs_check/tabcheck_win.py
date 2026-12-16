# Real-browser check of the panel's one-tab behaviour (pull request 730) in Chrome on Windows, standard library only
# (no node there): a scratch Chrome profile driven over the DevTools protocol, the real panel (python -m campy.session
# panel) on an emulated-camera config, with BROWSER opening its tabs in that profile through a wrapper that logs each
# one. The scratch folder is emptied first. Not run in CI; run it by hand at the desktop (from SSH: through
# rig_desktop.ps1, under the rig lock), after a change to the page's tab script. macOS: tabcheck.mjs.
#   python tools/panel_tabs_check/tabcheck_win.py <chrome.exe> <campy folder> <scratch folder>
# It ends ALL PASSED (exit 0) or N FAILED (exit 1).
import base64
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

CHROME, SRC, OUT = sys.argv[1:4]
PY = sys.executable
DBG, BASE = 9231, 18865
import shutil # noqa: E402
shutil.rmtree(OUT, ignore_errors=True) # a fresh run: no clips, profile or tabs from the last one
os.makedirs(OUT, exist_ok=True)
PROF = os.path.join(OUT, "profile")
T0 = time.time()
failures = 0


def log(*a):
	print("{:6.1f}s".format(time.time() - T0), *a, flush=True)


def check(ok, what):
	global failures
	log("PASS" if ok else "FAIL", what)
	failures += 0 if ok else 1


# ---------------------------------------------------------------- the DevTools protocol, a minimal websocket client
def ws_call(url, method, params=None, timeout=8):
	host, port, path = re.match(r"ws://([^:/]+):(\d+)(/.*)", url).groups()
	s = socket.create_connection((host, int(port)), timeout=timeout)
	key = base64.b64encode(os.urandom(16)).decode()
	s.sendall(("GET {} HTTP/1.1\r\nHost: {}:{}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {}\r\n"
		"Sec-WebSocket-Version: 13\r\n\r\n").format(path, host, port, key).encode())
	head = b""
	while b"\r\n\r\n" not in head:
		head += s.recv(1)
	data = json.dumps({"id": 1, "method": method, "params": params or {}}).encode()
	mask = os.urandom(4)
	n = len(data)
	frame = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
		else bytes([0x80 | 127]) + struct.pack(">Q", n))
	s.sendall(frame + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

	def exact(k):
		b = b""
		while len(b) < k:
			c = s.recv(k - len(b))
			if not c:
				raise ConnectionError("closed")
			b += c
		return b
	try:
		while True:
			b0, b1 = exact(2)
			n = b1 & 0x7F
			n = struct.unpack(">H", exact(2))[0] if n == 126 else struct.unpack(">Q", exact(8))[0] if n == 127 else n
			payload = exact(n)
			if b0 & 0x0F == 1:
				m = json.loads(payload)
				if m.get("id") == 1:
					return m
	except (socket.timeout, ConnectionError) as e:
		return {"error": str(e)}
	finally:
		s.close()


def up():
	try:
		dt("/json/version")
		return True
	except OSError:
		return False


def dt(path, method="GET"):
	req = urllib.request.Request("http://127.0.0.1:{}{}".format(DBG, path), method=method)
	with urllib.request.urlopen(req, timeout=5) as r:
		return json.loads(r.read() or b"null")


browser = None


def launch(*extra):
	global browser
	browser = subprocess.Popen([CHROME, "--user-data-dir=" + PROF, "--remote-debugging-port={}".format(DBG), "--no-first-run",
		"--no-default-browser-check", *(extra or ["about:blank"])])
	for _ in range(100):
		try:
			return dt("/json/version")
		except OSError:
			time.sleep(0.2)


def quit_browser():
	v = dt("/json/version")
	ws_call(v["webSocketDebuggerUrl"], "Browser.close")
	for _ in range(150): # (Chrome may have been started by the panel's opener, not by this script)
		if not up():
			break
		time.sleep(0.2)
	time.sleep(2) # its other processes


def pages():
	return [t for t in dt("/json/list") if t["type"] == "page"]


def is_panel(u):
	return re.match(r"http://127\.0\.0\.1:188\d\d/", u) is not None


def tabs():
	return [t for t in pages() if is_panel(t["url"])]


def evaluate(t, expr):
	m = ws_call(t["webSocketDebuggerUrl"], "Runtime.evaluate", {"expression": expr, "returnByValue": True})
	try:
		return m["result"]["result"]["value"]
	except (KeyError, TypeError):
		return json.dumps(m)[:200]


STATE = ('document.visibilityState + " | history " + history.length + " | " + ((document.getElementById("state")||{}).'
	'textContent || (document.querySelector("h1,h2")||{}).textContent || "")')


def describe():
	return [{"port": t["url"].split(":")[2].split("/")[0], "id": t["id"][:6], "state": evaluate(t, STATE)} for t in tabs()]


def settle(s=6):
	time.sleep(s)
	d = describe()
	log("panel tabs:", json.dumps(d))
	return d


def front():
	ts = tabs()
	if ts:
		ws_call(ts[0]["webSocketDebuggerUrl"], "Page.bringToFront")


def alive(d):
	return len(d) == 1 and "Ready to record" in d[0]["state"] # the live panel's state, not an error page's heading


# ---------------------------------------------------------------- the panel
home = os.path.join(OUT, "home")
os.makedirs(home, exist_ok=True)
sys.path.insert(0, os.path.join(SRC, "tests"))
sys.path.insert(0, SRC)
try:
	import pytest # noqa: F401 (the test helpers import it)
except ImportError: # a rig's campy env has no pytest: the helpers used here don't need it
	import unittest.mock
	sys.modules["pytest"] = unittest.mock.MagicMock()
import test_session # noqa: E402 (campy's own test helper, from the source folder)
import pathlib # noqa: E402
config, _clips = test_session.emu_session(pathlib.Path(OUT), pathlib.Path(home), 5)
opener = os.path.join(OUT, "opener.cmd")
opened_txt = os.path.join(OUT, "opened.txt")
with open(opener, "w") as f:
	# %*, not %1: cmd splits an argument at "=", and the address has one
	# --remote-debugging-port too: if Chrome has quit (with its last tab), the panel's start starts it again
	f.write('@echo %TIME% %*>> "{}"\r\n@"{}" --user-data-dir="{}" --remote-debugging-port={} --no-first-run %*\r\n'.format(
		opened_txt, CHROME, PROF, DBG))
ENV = dict(os.environ, PYTHONPATH=SRC, PYTHONUNBUFFERED="1", USERPROFILE=home, HOME=home,
	CAMPY_STATUS_DIR=os.path.join(home, "status"), BROWSER=opener) # a path without spaces: webbrowser runs it with the address
panel, lines = None, []


def start(port=BASE, *extra):
	global panel, lines
	lines = []
	panel = subprocess.Popen([PY, "-m", "campy.session", "panel", str(config), "--port", str(port), *extra], cwd=OUT, env=ENV,
		stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
	threading.Thread(target=lambda p=panel, out=lines: [out.append(x) for x in p.stdout], daemon=True).start()


def url():
	for _ in range(600):
		for line in list(lines):
			m = re.search(r"The panel: (http:\S+)", line)
			if m:
				return m.group(1)
		time.sleep(0.1)
	raise RuntimeError("no panel address: " + "".join(lines))


def stop_close(u):
	b, k = u.split("/?t=")
	req = urllib.request.Request("{}/close?t={}".format(b, k), data=b"{}", method="POST",
		headers={"Content-Type": "application/json"})
	urllib.request.urlopen(req, timeout=10).read()
	panel.wait(60)


def opened():
	return len(open(opened_txt).read().strip().splitlines()) if os.path.exists(opened_txt) else 0


try:
	log("chrome", launch()["Browser"])
	log("1. first start, no tab: the panel opens one")
	start()
	u = url()
	d = settle()
	check(opened() == 1 and alive(d), "one live tab, opened by the panel")
	front()

	log("2. closed (POST /close) and started again, its tab in front: the tab comes back")
	stop_close(u)
	d = settle(3)
	shown = bool(d) and d[0]["state"].startswith("visible")
	log("its visibility:", d[0]["state"] if d else "no tab")
	start()
	u = url()
	d = settle()
	if shown:
		check(opened() == 1 and any("already open in the browser, on screen, so no new tab" in x for x in lines),
			"no tab opened: the panel said a tab on screen shows it")
	else:
		check(opened() == 2, "the tab was out of sight: one opened")
	check(alive(d), "one tab, showing the live panel")

	log("3. a second launch while it is open: a new tab, the old one closes itself")
	before = [t["id"] for t in tabs()]
	subprocess.run([PY, "-m", "campy.session", "panel", str(config)], cwd=OUT, env=ENV, capture_output=True, timeout=60)
	d = settle()
	now = [t["id"] for t in tabs()]
	o3 = opened()
	check(alive(d) and now[0] not in before, "one live tab, the new one ({} opened so far)".format(o3))

	log("4. rig_desktop.ps1's close, the tab behind another, started again")
	tab = tabs()[0]
	dt("/json/new?about:blank", "PUT")
	stop_close(u)
	time.sleep(1.5)
	vis4 = evaluate(tab, "document.visibilityState")
	log("its visibility:", vis4)
	start()
	u = url()
	d = settle()
	if vis4 == "hidden":
		check(opened() == o3 + 1 and alive(d), "one live tab (the panel opened one, the hidden one gave way)")
	else: # Chrome said the tab is on screen still (another window on top, not a tab in front of it)
		check(opened() == o3 and alive(d), "one live tab (the tab on screen came back, none opened)")
	for t in pages():
		if t["url"] == "about:blank":
			urllib.request.urlopen("http://127.0.0.1:{}/json/close/{}".format(DBG, t["id"])).read()
	front()

	log("5. the port taken while it is closed (by a program that never answers): the panel moves up, the tab follows")
	stop_close(u)
	blocker = socket.socket()
	blocker.bind(("127.0.0.1", BASE))
	blocker.listen(50)
	time.sleep(1.5)
	o5 = opened()
	start()
	u = url()
	log("the panel:", u.split(":")[2].split("/")[0])
	t5, ok = time.time(), False
	while time.time() - t5 < 25:
		time.sleep(1)
		d = describe()
		ok = alive(d) and d[0]["port"] == str(BASE + 1)
		if ok:
			break
	log("panel tabs:", json.dumps(d), "after {:.1f} s; opened: {}".format(time.time() - t5, opened() - o5))
	check(ok, "one live tab, on the new port, within 25 s")
	stop_close(u)
	blocker.close()
	time.sleep(1.5)
	start()
	u = url()
	d = settle(8)
	check(alive(d) and d[0]["port"] == str(BASE), "back on its own port: one live tab there")

	log("6. three more tabs of the panel: they come down to one")
	for _ in range(3):
		dt("/json/new?" + urllib.parse.quote(u, safe=""), "PUT")
	d = settle()
	check(alive(d), "one live tab")

	log("7. the page's Close: the tab closes itself; the next start opens one")
	# A blank tab kept, so Chrome doesn't quit with its last tab (as Windows' Chrome does: then the next start starts
	# it again, which is the browser's own doing)
	dt("/json/new?about:blank", "PUT")
	front()
	ws_call(tabs()[0]["webSocketDebuggerUrl"], "Runtime.evaluate", {"expression":
		'window.confirm = () => true; setTimeout(() => document.getElementById("close").click(), 0); 1'})
	panel.wait(60)
	time.sleep(3)
	if up():
		d = settle(0)
		check(len(d) == 0, "no panel tab left")
	else:
		check(True, "no panel tab left: Chrome quit with its last tab")
	o7 = opened()
	start()
	u = url()
	for _ in range(100):
		if up():
			break
		time.sleep(0.2)
	d = settle()
	check(opened() == o7 + 1 and alive(d), "one live tab, opened by the panel")

	log("8. a key made new (--new-key): the old tab gives way to the new panel's")
	stop_close(u)
	start(BASE, "--new-key")
	u = url()
	d = settle(8)
	check(alive(d), "one live tab, with the new key")

	log("9. Chrome quit and started again, restoring its tabs, with the panel running: the tab comes back")
	front()
	quit_browser()
	launch("--restore-last-session")
	d = settle(8)
	check(alive(d), "one live tab, restored")
	log("pages:", json.dumps([t["url"][:40] for t in pages()]))

	log("10. the same with the panel closed meanwhile (Chrome back first), then the panel started")
	quit_browser()
	stop_close(u)
	launch("--restore-last-session")
	time.sleep(4)
	log("restored, no panel yet:", json.dumps([t["url"][:60] for t in pages()]), json.dumps(describe()))
	o10 = opened()
	start()
	u = url()
	t10, ok10 = time.time(), False
	while time.time() - t10 < 40:
		time.sleep(1)
		d = describe()
		ok10 = alive(d)
		if ok10:
			break
	log("panel tabs:", json.dumps(d), "after {:.1f} s; opened by the panel: {}".format(time.time() - t10, opened() - o10))
	check(ok10, "one live tab within 40 s of the panel starting")
	left = [t["url"][:60] for t in pages() if t["url"] != "about:blank"]
	log("pages left:", json.dumps(left))
	check(len(left) == 1, "no other page left (an error page from the restore included)")
	stop_close(u)
except Exception: # noqa: BLE001 (a check: any error counts as a failure, and the browser is closed below)
	import traceback
	log("ERROR", traceback.format_exc())
	failures += 1
finally:
	try:
		if panel and panel.poll() is None:
			panel.kill()
	except OSError:
		pass
	time.sleep(1)
	try:
		quit_browser()
	except Exception: # noqa: BLE001 (already gone)
		browser.kill()
	log("{} FAILED".format(failures) if failures else "ALL PASSED")
	sys.exit(1 if failures else 0)
