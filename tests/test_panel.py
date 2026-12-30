"""
campy-session panel (campy/panel.py): a recording run from a page in the
browser. Its pieces, and the whole thing over HTTP with emulated cameras and
campy-live --model none.
"""

import csv
import http.client
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
import zlib

import numpy as np
import pytest

from campy import bookmarks, panel, session
from test_session import NAMES, emu_session, frames, home, recorded, the_folder # noqa: F401 (home: a fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="Ctrl-C to the panel, as on Linux and macOS")


# ------------------------------------------------------------------ thumbnails

def read_png(data):
	# The pixels of a grey 8-bit PNG with filter 0 rows, as Png writes it
	assert data[:8] == b"\x89PNG\r\n\x1a\n"
	at, chunks = 8, {}
	while at < len(data):
		n, kind = struct.unpack(">I4s", data[at:at + 8])
		body = data[at + 8:at + 8 + n]
		assert struct.unpack(">I", data[at + 8 + n:at + 12 + n])[0] == zlib.crc32(kind + body) & 0xFFFFFFFF
		chunks[kind] = chunks.get(kind, b"") + body
		at += 12 + n
	w, h, depth, kind = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
	assert (depth, kind) == (8, 0)
	rows = np.frombuffer(zlib.decompress(chunks[b"IDAT"]), np.uint8).reshape(h, w + 1)
	assert not rows[:, 0].any()
	return rows[:, 1:]


def test_a_grey_png_of_the_pixels():
	img = (np.arange(48 * 64) % 251).astype(np.uint8).reshape(48, 64)
	assert np.array_equal(read_png(panel.Png(img)), img)


def test_a_thumbnail_is_grey_and_about_192_px_wide():
	frame = np.zeros((1024, 1280, 1), np.uint8)
	frame[:, 640:] = 200
	small = read_png(panel.Thumb(frame))
	assert small.shape == (147, 183) # every 7th pixel: 1024 and 1280 / 7, rounded up
	assert small[0, 0] == 0 and small[0, -1] == 200
	rgb = np.zeros((48, 64, 3), np.uint8)
	rgb[..., 0] = 90
	assert read_png(panel.Thumb(rgb))[0, 0] == 30 # the mean of the channels


# ------------------------------------------------------------------ bookmarks from two programs

def test_the_page_has_the_luc3d_logo_inline_and_fetches_nothing_from_elsewhere():
	import base64
	from campy import panellogo, panelpage
	page = panelpage.PAGE
	assert '<img class="logo" src="' + panellogo.LOGO in page and 'rel="icon" type="image/png" href="' + panellogo.ICON in page
	for uri in (panellogo.LOGO, panellogo.ICON):
		assert base64.b64decode(uri.split(",", 1)[1])[:8] == b"\x89PNG\r\n\x1a\n"
	assert not re.search(r"""(src|href)=["']?(https?:)?//""", page) # a rig may have no internet
	assert "Previous recording: " in page and "@LOGO@" not in page


def test_the_page_says_which_campy_it_runs(monkeypatch):
	# Version, branch and commit in the page's top right corner, as LUC3D shows its own
	from campy import manifest, panelpage
	assert 'id="version"' in panelpage.PAGE and "s.version" in panelpage.PAGE
	monkeypatch.setattr(manifest, "CampyInfo", lambda: {"version": "2.7.0", "commit": "874060ba82e8b4e27c120330934dc802e5780aa6",
		"branch": "pr358", "dirty": False, "describe": "v2.7.0-57-g874060b", "path": "/campy"})
	label = panel.VersionLabel()
	assert label["text"] == "v2.7.0 +57 \u00b7 pr358 \u00b7 874060ba" # 57 commits past the release: not the release
	assert "874060ba82e8b4e27c120330934dc802e5780aa6" in label["title"] and "pr358" in label["title"]
	assert "57 commits after the v2.7.0 release" in label["title"]
	assert panel.SinceRelease("v2.7.0-1-g874060b", "2.7.0") == ("+1", "1 commit after the v2.7.0 release")
	assert panel.SinceRelease("v2.6.0-12-g874060b", "2.7.0")[0] == "(v2.6.0 +12)" # the tag isn't setup.py's version
	assert panel.SinceRelease("v2.7.0-0-g874060b", "2.7.0") is None and panel.SinceRelease("v2.7.0", "2.7.0") is None
	assert panel.SinceRelease(None, "2.7.0") is None and panel.SinceRelease("874060b", "2.7.0") is None
	monkeypatch.setattr(manifest, "CampyInfo", lambda: {"version": "2.7.0", "commit": "874060ba82e8", "branch": "HEAD",
		"dirty": True, "path": "/campy"})
	assert panel.VersionLabel()["text"] == "v2.7.0 \u00b7 874060ba \u00b7 modified" # a detached checkout: no branch
	monkeypatch.setattr(manifest, "CampyInfo", lambda: {"version": "2.7.0", "installedFrom": "package", "path": "/campy"})
	assert panel.VersionLabel()["text"] == "v2.7.0"
	def broken():
		raise OSError("no git")
	monkeypatch.setattr(manifest, "CampyInfo", broken)
	assert panel.VersionLabel()["text"] == "version unknown"


def mark(note, cameras=2):
	return {"time": "2026-10-23 10:00:00.000", "host_ns": 1, "event": "mark", "note": note, "frame": 5,
		"cameras": [(5, 1)] * cameras, "recording": ""}


def test_two_programs_bookmarking_one_file_number_on_from_each_other(tmp_path):
	# campy-live-view and the panel both write the recording's bookmarks.csv
	path = str(tmp_path / bookmarks.BOOKMARKS)
	view, page = bookmarks.Bookmarks(path), bookmarks.Bookmarks(path)
	for who, note in ((view, "a"), (page, "b"), (page, "c"), (view, "d")):
		who.Add(mark(note))
	with open(path, newline="") as f:
		rows = list(csv.reader(f))
	assert [r[0] for r in rows[1:]] == ["1", "2", "3", "4"]
	assert [r[4] for r in rows[1:]] == ["a", "b", "c", "d"]


# ------------------------------------------------------------------ what other programs wrote

def test_the_alerts_logs_give_what_is_open_and_what_was_resolved(tmp_path):
	def line(key, state, text):
		return json.dumps({"time": "2026-10-23T10:00:00-04:00", "key": key, "severity": "warning", "event": "problem",
			"state": state, "text": text}) + "\n"
	(tmp_path / "alerts.log").write_text(line("Camera1/no-frames", "open", "no frames") +
		line("Camera1/no-frames", "resolved", "frames again") + line("disk/low", "open", "disk low") + "not json\n")
	(tmp_path / "alerts-live.log").write_text(line("live/campy-live", "open", "no result for 30 s"))
	open_, resolved = panel.Alerts(str(tmp_path))
	assert [a["key"] for a in open_] == ["disk/low", "live/campy-live"]
	assert [a["text"] for a in resolved] == ["frames again"]
	assert panel.Alerts(str(tmp_path / "missing")) == ([], [])


def test_recording_json_only_when_it_is_this_recordings_and_fresh(tmp_path, monkeypatch):
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path))
	path = tmp_path / "recording.json"
	path.write_text(json.dumps({"schema": 1, "session": {"folder": str(tmp_path / "rec")}, "cameras": []}))
	assert panel.RecordingStatus(str(tmp_path / "rec"))["schema"] == 1
	assert panel.RecordingStatus(str(tmp_path / "other")) is None
	old = time.time() - 60
	os.utime(str(path), (old, old))
	assert panel.RecordingStatus(str(tmp_path / "rec")) is None


# ------------------------------------------------------------------ the page's requests, and a second launch

# Each pytest worker's in-process panels start from a port of their own, not campy's 8765 (CI runs 4 workers at once;
# the subprocess panels further down use 18700 and 18800 the same way)
SERVE_PORT = 19700 + os.getpid() % 1000


def stub_panel(port=SERVE_PORT):
	# The real Serve's handler, on a Panel whose actions are stubs: nothing starts
	calls = []
	p = object.__new__(panel.Panel)
	p.token = "T0kenT0kenT0kenT0kenT0ke"
	p.port = port
	p.health = types.SimpleNamespace(thumbs={})
	p.Status = lambda: {"state": "ready"}
	p.Start = lambda body: calls.append(("start", body)) or None
	p.Stop = lambda level: calls.append(("stop", level)) or None
	p.Checks = lambda: []
	p.Serve()
	return p, calls


def test_a_start_refused_for_a_copy_folder_not_there_yet_offers_to_make_it(tmp_path):
	from campy import copyqueue
	p, calls = stub_panel()
	try:
		key = "?t=" + p.token
		new = tmp_path / "luc3d-live"
		p.Start = lambda body: copyqueue.Problem(body.get("copy_to"))
		p.MakeCopyFolder = lambda path: copyqueue.Create(path)
		code, said = raw(p, "POST", "/start" + key, {"Content-Type": "application/json"}, json.dumps({"copy_to": str(new)}))
		assert code == 409 and said["create"] == str(new) and "doesn't exist yet" in said["error"]
		code, said = raw(p, "POST", "/start" + key, {"Content-Type": "application/json"},
			json.dumps({"copy_to": str(tmp_path / "no" / "where")}))
		assert code == 409 and "create" not in said # nothing to offer: the folder it goes in isn't there
		assert raw(p, "POST", "/copy-folder" + key, {"Content-Type": "application/json"}, json.dumps({"path": str(new)})) == \
			(200, {"ok": True})
		assert new.is_dir()
		assert raw(p, "POST", "/start" + key, {"Content-Type": "application/json"}, json.dumps({"copy_to": str(new)})) == \
			(200, {"ok": True})
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_a_port_already_listened_on_is_skipped():
	# A second panel from the same port takes the next free one, and so does a panel whose port another program listens
	# on. On Windows, Python's HTTP server (SO_REUSEADDR) bound the port another one listened on and shared it (seen on
	# GitHub's Windows runner without the fix: both panels on one port), so requests reached either one, and one that
	# closed reset them (WinError 10054). The panel's server takes its port exclusively there instead.
	import socket
	panels, other = [], socket.socket()
	try:
		panels.append(stub_panel(SERVE_PORT + 40)[0]) # clear of stub_panel's usual ports
		panels.append(stub_panel(panels[0].port)[0])
		assert panels[1].port != panels[0].port
		other.bind(("127.0.0.1", 0)) # another program, on a port the system picks
		other.listen()
		panels.append(stub_panel(other.getsockname()[1])[0])
		assert panels[2].port != other.getsockname()[1]
		for p in panels: # each answers on its own port
			assert raw(p, "GET", "/status.json?t=" + p.token)[0] == 200
	finally:
		for p in panels:
			p.server.shutdown()
			p.server.server_close()
		other.close()

def raw(p, method, path, headers=None, body=None):
	c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=10)
	try:
		c.request(method, path, body=body, headers=headers or {})
		r = c.getresponse()
		data = r.read()
		if r.getheader("Content-Type", "").startswith("text/html"):
			return r.status, data.decode("utf-8") # a page (the old tab's), not JSON
		return r.status, json.loads(data or b"{}")
	finally:
		c.close()


def test_a_refused_post_has_its_body_read_first():
	# The panel reads a POST's body before answering it, a refusal too: on Windows a connection closed with its
	# request's body unread is reset, and the client saw "connection aborted" (WinError 10053) instead of the 403
	# (now and then on GitHub's Windows runner). Read: the refusal comes back whole, the body sent first in full
	import socket
	p, calls = stub_panel()
	try:
		body = b'{"notes": "' + b"x" * 200000 + b'"}' # more than a socket buffer holds
		for headers, want in (([b"Origin: https://evil.example"], 403), ([b"Content-Length: -5"], 400)):
			s = socket.create_connection(("127.0.0.1", p.port), timeout=10)
			try:
				length = [] if any(h.startswith(b"Content-Length") for h in headers) else \
					[b"Content-Length: %d" % len(body)]
				request = b"\r\n".join([b"POST /start?t=" + p.token.encode() + b" HTTP/1.1", b"Host: 127.0.0.1",
					b"Content-Type: text/plain"] + headers + length + [b"", b""])
				s.sendall(request + (body if length else b""))
				answer = b""
				while True:
					chunk = s.recv(65536)
					if not chunk:
						break
					answer += chunk
			finally:
				s.close()
			assert answer.startswith(b"HTTP/1.0 %d" % want) or answer.startswith(b"HTTP/1.1 %d" % want), answer[:200]
		assert calls == []
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_the_page_answers_only_its_key_from_this_computer():
	p, calls = stub_panel()
	try:
		key = "?t=" + p.token
		assert raw(p, "GET", "/status.json" + key) == (200, {"state": "ready"})
		assert raw(p, "GET", "/status.json", {"X-Campy-Token": p.token}) == (200, {"state": "ready"})
		assert raw(p, "GET", "/status.json" + key, {"Host": "localhost:{}".format(p.port)})[0] == 200
		assert raw(p, "GET", "/status.json?t=wrong")[0] == 403
		# A key that isn't ASCII is a wrong key (it made compare_digest raise: a traceback, the connection dropped)
		code, said = raw(p, "GET", "/status.json?t=%C3%A9")
		assert code == 403 and "wrong key" in said["error"]
		assert raw(p, "GET", "/", {"X-Campy-Token": "\u00e9"})[0] == 403
		# The key alone isn't enough from a page that isn't this computer's: another name (DNS rebinding), or a POST
		# from another site
		code, said = raw(p, "GET", "/status.json" + key, {"Host": "evil.example:{}".format(p.port)})
		assert code == 403 and "not from this computer's panel page" in said["error"]
		for origin in ("https://evil.example", "null", "http://evil.example:{}".format(p.port)):
			code, said = raw(p, "POST", "/start" + key, {"Origin": origin, "Content-Type": "text/plain"}, '{"notes": "x"}')
			assert code == 403, origin
		assert calls == []
		code, said = raw(p, "POST", "/start" + key, {"Origin": "http://127.0.0.1:{}".format(p.port),
			"Content-Type": "application/json"}, '{"notes": "x"}')
		assert code == 200 and calls == [("start", {"notes": "x"})]
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_the_pages_key_is_kept_for_the_next_panel(home):
	# A tab left open, or restored by the browser, works with the next panel; --new-key, or a file others can read, not
	key = panel.PanelKey()
	assert panel.PanelKey() == key and len(key) >= 20
	if sys.platform != "win32":
		assert os.stat(panel.KeyFile()).st_mode & 0o077 == 0 # its owner's only
		os.chmod(panel.KeyFile(), 0o644)
		other = panel.PanelKey()
		assert other != key and os.stat(panel.KeyFile()).st_mode & 0o077 == 0
		key = other
	assert panel.PanelKey(new=True) != key
	with open(panel.KeyFile(), "w") as f:
		f.write("not json")
	assert len(panel.PanelKey()) >= 20


def test_an_old_tab_gets_a_page_that_says_so(tmp_path):
	p, calls = stub_panel()
	try:
		code, page = raw(p, "GET", "/?t=OldKeyOldKeyOldKeyOldKey")
		assert code == 403 and "This tab belongs to a panel that was closed" in page
		code, said = raw(p, "GET", "/status.json?t=OldKeyOldKeyOldKeyOldKey")
		assert code == 403 and "wrong key" in said["error"] # the page's own polls: JSON, which the page shows as a banner
		assert calls == []
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_the_page_says_when_its_panel_is_closed_or_its_key_is_old():
	from campy import panelpage
	assert 'id="gone"' in panelpage.PAGE and "The panel is closed" in panelpage.PAGE
	assert "This page reconnects by itself" in panelpage.PAGE and "This tab belongs to a panel that was closed" in panelpage.PAGE


def campy_standin():
	# A live process whose command line says campy, as campy-session's does
	return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "campy-session-standin"])


def second_launch(home, config):
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home))
	return subprocess.run([sys.executable, "-m", "campy.session", "panel", str(config), "--no-browser"], env=env,
		capture_output=True, text=True, timeout=60)


def test_a_second_launch_opens_the_panel_already_open(tmp_path, home):
	# The desktop icon double-clicked while the panel is open: its page, not "Another campy-session is running"
	config, clips = emu_session(tmp_path, home, 5)
	p, calls = stub_panel()
	first = campy_standin()
	try:
		status = home / ".campy" / "status"
		status.mkdir(parents=True)
		(status / "launcher.lock").write_text("{} x\n".format(first.pid))
		(status / "panel.json").write_text(json.dumps({"pid": first.pid, "url": p.url, "config": str(tmp_path / "a.yaml")}))
		out = second_launch(home, config)
		assert out.returncode == 0, out.stdout + out.stderr
		assert "The panel is already open (pid {}): {}".format(first.pid, p.url) in out.stdout
		assert "It was opened with {}".format(tmp_path / "a.yaml") in out.stdout # another config's: said
		# A panel.json whose page doesn't answer (that panel was killed) is passed by: the lock says why not
		p.server.shutdown()
		p.server.server_close()
		out = second_launch(home, config)
		assert out.returncode == 1 and "Another campy-session is running on this computer (pid {})".format(first.pid) \
			in out.stderr
	finally:
		first.kill()
		first.wait()
		if p.server.socket.fileno() != -1:
			p.server.shutdown()
			p.server.server_close()


# ------------------------------------------------------------------ the panel, over HTTP

def start_panel(tmp_path, home, config, env=None):
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", HOME=str(home), USERPROFILE=str(home),
		CAMPY_STATUS_DIR=str(home / "status"), **(env or {}))
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	env.pop("CAMPY_LIVE_PYTHON", None)
	proc = subprocess.Popen([sys.executable, "-m", "campy.session", "panel", str(config), "--no-browser", "--port",
		str(18700 + os.getpid() % 1000)], cwd=str(tmp_path), env=env, stdout=subprocess.PIPE,
		stderr=subprocess.STDOUT, text=True, start_new_session=sys.platform != "win32")
	lines = []
	threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True).start()
	t0 = time.monotonic()
	while time.monotonic() - t0 < 60:
		found = [re.search(r"The panel: (http://\S+)", line) for line in list(lines)]
		found = [m for m in found if m]
		if found:
			return proc, lines, found[0].group(1)
		assert proc.poll() is None, "".join(lines)
		time.sleep(0.1)
	raise AssertionError("no panel address: " + "".join(lines))


def call(url, path, body=None):
	base, key = url.split("/?t=")
	request = urllib.request.Request("{}{}{}t={}".format(base, path, "&" if "?" in path else "?", key),
		data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST",
		headers={"Content-Type": "application/json"})
	try:
		with urllib.request.urlopen(request, timeout=10) as r:
			data = r.read()
			return r.status, (json.loads(data) if r.headers.get_content_type() == "application/json" else data)
	except urllib.error.HTTPError as e:
		return e.code, json.loads(e.read() or b"{}")


def wait(url, test, timeout=60):
	t0 = time.monotonic()
	while time.monotonic() - t0 < timeout:
		status = call(url, "/status.json")[1]
		if test(status):
			return status
		time.sleep(0.3)
	raise AssertionError("waited in vain; the last status: {}".format(json.dumps(status)[:2000]))


@POSIX
def test_a_recording_from_the_page(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 60, live={"model": "none"}, feed="campy-test-panel",
		post={"remux": True, "export": False})
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		# The key: nothing without it
		with pytest.raises(urllib.error.HTTPError) as e:
			urllib.request.urlopen(url.split("?")[0] + "status.json", timeout=10)
		assert e.value.code == 403
		code, page = call(url, "/")
		assert code == 200 and b"campy session" in page
		status = call(url, "/status.json")[1]
		assert status["state"] == "ready" and status["launcher"] is None
		assert [c["level"] for c in status["checks"]] == ["ok", "ok", "ok", "ok"]
		assert status["animals"]["value"] == 5 # the config has no live.animals: campy-live's own
		assert call(url, "/stop", {})[0] == 409 # nothing to stop
		assert call(url, "/animals", {"animals": "x"}) == (409, {"error": "Animals to track: 'x' is not a whole number."})
		assert call(url, "/animals", {"animals": 3}) == (200, {"ok": True})
		assert call(url, "/status.json")[1]["animals"]["value"] == 3

		# Start, with the experiment's fields and the animal count
		assert call(url, "/start", {"experiment": "Panel test", "animal_ids": "M1, M2", "notes": "", "animals": "2"}) == \
			(200, {"ok": True})
		assert call(url, "/start", {})[0] == 409 # one at a time
		status = wait(url, lambda s: s["state"] == "recording" and s["health"].get("feed") and
			all(c["frame"] > 20 for c in s["health"]["cameras"]))
		assert [c["name"] for c in status["health"]["cameras"]] == NAMES
		assert all(c["problems"] == [] and abs(c["fps"] - 20) < 2 for c in status["health"]["cameras"])
		assert status["launcher"]["recording"]["planned_s"] == 60
		folder = status["launcher"]["folder"]
		time.sleep(1.2)
		for c in range(len(NAMES)):
			code, png = call(url, "/thumb/{}.png".format(c))
			assert code == 200 and read_png(png).shape == (48, 64)

		# A bookmark, into the recording's bookmarks.csv
		assert call(url, "/bookmark", {"note": "  rears   at the feeder "}) == (200, {"ok": True})
		with open(os.path.join(folder, bookmarks.BOOKMARKS), newline="") as f:
			rows = list(csv.reader(f))
		assert rows[1][0] == "1" and rows[1][4] == "rears at the feeder" and int(rows[1][5]) > 20
		assert call(url, "/status.json")[1]["bookmarks"][0]["note"] == "rears at the feeder"

		# Stop: the recording stops as at Ctrl-C, its post-steps run, and the panel is ready for the next
		assert call(url, "/stop", {}) == (200, {"ok": True})
		status = wait(url, lambda s: s["state"] == "ready" and s["launcher"] and s["launcher"]["state"] == "done")
		assert status["launcher"]["parts"]["acquire"]["exit_code"] == 0
		assert status["launcher"]["post"]["remux"]["state"] == "done"
		# What went wrong in it (campy/endsummary.py): with the emulated cameras, nothing
		assert status["summary"]["lines"][0]["text"].startswith("All {} cameras: every frame saved".format(len(NAMES)))
		counts = recorded(the_folder(clips))
		assert min(counts) > 20 and max(counts) < 60 * 20, counts
		manifest = json.load(open(os.path.join(folder, "session.json")))
		assert manifest["experiment"]["name"] == "Panel test" and manifest["experiment"]["animalIds"] == ["M1", "M2"]
		# The animal count: in session.json's fields, the recording's live: section and campy-live's command line
		assert manifest["experiment"]["fields"] == {"liveAnimals": 2, "switches": {"live": True}}
		assert status["launcher"]["live_models"]["animals"] == 2
		with open(os.path.join(folder, "logs", "session-config.yaml"), encoding="utf-8") as f:
			assert re.search(r"^\s+animals: 2\b.*entered on campy-session panel's page", f.read(), re.M)
		live = json.load(open(os.path.join(folder, "campy-live-session.json")))
		line = " ".join(live["commandLine"])
		assert "--animals 2 --max-instances 2" in line, line
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGINT)
		try:
			proc.wait(timeout=30)
		except subprocess.TimeoutExpired:
			os.killpg(proc.pid, signal.SIGKILL)
	assert proc.returncode == 0, "".join(lines)
	assert "[panel] Closed." in "".join(lines)
	assert not (home / ".campy" / "status" / "launcher.lock").exists()

	# A panel opened again shows that recording as the last one, with its steps and its summary, at the same address:
	# a tab left open from the first panel works with it
	first_url = url
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		assert url == first_url
		status = call(url, "/status.json")[1]
		assert status["state"] == "ready" and status["launcher"]["folder"] == folder
		assert status["launcher"]["post"]["remux"]["state"] == "done" and status["launcher"]["clean"]["clean"]
		assert status["summary"]["lines"][0]["text"].startswith("All {} cameras".format(len(NAMES)))
	finally:
		os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=30)


@POSIX
def test_each_recording_is_copied_into_the_pages_folder(tmp_path, home):
	# The page's "Copy each recording to": checked at Start, remembered for the next panel, and each recording copied
	# in the background once it has ended (not by the post copy step, which would keep the next recording waiting)
	config, clips = emu_session(tmp_path, home, 3, post={"remux": True, "export": False})
	share = tmp_path / "share"
	share.mkdir()
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		assert call(url, "/status.json")[1]["fields"]["copy_to"] == ""
		code, said = call(url, "/start", {"copy_to": str(tmp_path / "no" / "where")})
		assert code == 409 and said["error"].startswith("Can't reach ") and "create" not in said
		# A folder not there yet, in one that is: refused, with the offer to make it (the page's Create this folder)
		code, said = call(url, "/start", {"copy_to": str(share / "new")})
		assert code == 409 and said["create"] == str(share / "new") and "doesn't exist yet" in said["error"]
		assert call(url, "/copy-folder", {"path": str(share / "new")}) == (200, {"ok": True}) and (share / "new").is_dir()
		(share / "new").rmdir()
		assert call(url, "/start", {"experiment": "Copy test", "copy_to": str(share)}) == (200, {"ok": True})
		status = wait(url, lambda s: s["state"] == "ready" and s["launcher"] and s["launcher"]["state"] == "done" and
			s["copies"]["jobs"] and s["copies"]["jobs"][0]["state"] == "done")
		folder = status["launcher"]["folder"]
		assert status["launcher"]["post"]["copy"]["state"] == "skipped" # the panel's copy, not post's
		name = os.path.basename(folder)
		for cam in NAMES:
			assert os.path.getsize(str(share / name / cam / "emuclip.mp4")) == os.path.getsize(
				os.path.join(folder, cam, "emuclip.mp4"))
		assert json.load(open(os.path.join(folder, "logs", "post.json")))["steps"]["copy"]["to"] == str(share)
		assert status["fields"]["copy_to"] == str(share) # remembered for this config
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=30)
	assert proc.returncode == 0, "".join(lines)


@POSIX
def test_a_calibration_recording_is_shown_as_one_while_it_records_and_after(tmp_path, home):
	# A real panel recording a calibration (two emulated cameras; emucalibration.mp4 plays calibration.mp4,
	# campy/cameras/emu.py): its status says so from Start to after the end, for the page's label, and its folder ends in
	# _calibration. Then a recording that isn't one
	config, clips = emu_session(tmp_path, home, 3)
	for name in NAMES:
		shutil.copy(str(clips / name / "clip.mp4"), str(clips / name / "calibration.mp4"))
	config.write_text(config.read_text().replace("videoFilename: emuclip.mp4", "videoFilename: emucalibration.mp4"))
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		assert call(url, "/start", {}) == (200, {"ok": True})
		during = wait(url, lambda s: s["state"] == "recording" and s["launcher"] and s["launcher"]["folder"])
		assert during["launcher"]["calibrationRecording"] is True
		assert re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_calibration", os.path.basename(during["launcher"]["folder"]))
		after = wait(url, lambda s: s["state"] == "ready" and s["launcher"] and s["launcher"]["state"] == "done", timeout=120)
		assert after["launcher"]["calibrationRecording"] is True and after["launcher"]["clean"]["clean"], after["launcher"]
		assert after["coverage"] is None # no viewer was open: nothing is said of it
		config.write_text(config.read_text().replace("videoFilename: emucalibration.mp4", "videoFilename: emuclip.mp4"))
		assert call(url, "/start", {}) == (200, {"ok": True})
		plain = wait(url, lambda s: s["launcher"] and s["launcher"]["folder"] != after["launcher"]["folder"] and
			s["launcher"]["state"] == "done" and s["state"] == "ready", timeout=120)
		assert plain["launcher"]["calibrationRecording"] is False and not plain["launcher"]["folder"].endswith("_calibration")
	finally:
		os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=30)
	assert proc.returncode == 0, "".join(lines)


def test_the_pages_calibration_label_and_folder_line():
	# The page's label (id calibtag) and the line under its title, for a calibration recording and any other
	from campy import panelpage
	assert 'id="calibtag"' in panelpage.PAGE and ">Calibration recording</span>" in panelpage.PAGE
	assert '$("calibtag").hidden = !calibrationShown(L);' in panelpage.PAGE and "whereLine(L, st, running, s.config)" in \
		panelpage.PAGE
	_, fns = page_functions("calibrationShown", "whereLine", "afterTitle")
	out = run_node(fns + """
const cal = {folder: "D:/data/calibration/2026-12-18_14-30-05_calibration", calibrationRecording: true};
const rec = {folder: "D:/data/2026-12-18_15-00-00", calibrationRecording: false};
const old = {folder: "D:/data/2026-12-18_15-00-00"}; // launcher.json from before the field: not a calibration
console.log(JSON.stringify({
  shown: [calibrationShown(cal), calibrationShown(rec), calibrationShown(old), calibrationShown({calibrationRecording: true})],
  cal: [whereLine(cal, "recording", true, "c.yaml"), whereLine(cal, "post", false, "c.yaml"), whereLine(cal, "ready", false, "c.yaml")],
  rec: [whereLine(rec, "recording", true, "c.yaml"), whereLine(rec, "ready", false, "c.yaml")],
  none: whereLine({}, "ready", false, "c.yaml"),
  after: [afterTitle("post", cal, false), afterTitle("done", Object.assign({state: "done", clean: {clean: true}}, cal), false),
    afterTitle("done", Object.assign({state: "done", clean: {clean: true}}, rec), false)]}));
""")
	assert out["shown"] == [True, False, False, False]
	assert out["cal"] == ["Recording a calibration into D:/data/calibration/2026-12-18_14-30-05_calibration",
		"This calibration recording's folder: D:/data/calibration/2026-12-18_14-30-05_calibration",
		"Previous calibration recording's folder: D:/data/calibration/2026-12-18_14-30-05_calibration"]
	assert out["rec"] == ["Recording into D:/data/2026-12-18_15-00-00", "Previous recording's folder: D:/data/2026-12-18_15-00-00"]
	assert out["none"] == "Settings file: c.yaml"
	assert out["after"] == ["After the calibration recording",
		"Previous calibration recording: every camera recorded to the end",
		"Previous recording: every camera recorded to the end"]


def test_the_page_says_what_a_calibrations_coverage_lacks():
	# The card from calibration_coverage.json: hidden without one, what to do next while it records, and that the
	# recording fell short once it has ended
	from campy import panelpage
	assert 'id="coverage"' in panelpage.PAGE and "renderCoverage(s.coverage, st);" in panelpage.PAGE
	_, fns = page_functions("esc", "tag", "renderCoverage")
	out = run_node("const els = {}; const $ = id => els[id] = els[id] || {};" + fns + """
const seen = (C, st) => { renderCoverage(C, st); return [$("coverage").hidden, $("coversays").innerHTML, $("covermissing").innerHTML]; };
const less = {enough: false, says: "Not enough of the board yet: keep moving it.", missing: ["Camera1 <has> not seen the board at all."]};
console.log(JSON.stringify([seen(null, "recording"), seen(less, "recording"), seen(less, "done"),
  seen({enough: true, says: "Covered.", missing: []}, "done"),
  seen(Object.assign({partial: "it stopped before the recording ended"}, less), "done"),
  ...["recording", "done"].map(st => seen({enough: false, again: true, partial: "it was opened 30 s into the recording",
    says: "Record this calibration again: Camera1 lost frames.", missing: ["Camera1 lost a frame."]}, st)),
  seen(Object.assign({open: true}, less), "stopping"), seen(Object.assign({open: true}, less), "done"),
  seen({enough: true, says: "Covered.", missing: [], open: true}, "done"),
  seen(Object.assign({open: true}, less), "post"), seen({enough: true, says: "Covered.", missing: [], notes: ["Camera1 <is> late."]}, "done")]));
""")
	assert out[0][0] is True
	assert out[1][0] is False and "not yet" in out[1][1] and "keep moving it" in out[1][1]
	assert out[1][2] == "<li>Camera1 &lt;has&gt; not seen the board at all.</li>"
	assert "too little" in out[2][1] and "Record another" in out[2][1] and "keep moving" not in out[2][1]
	assert "enough" in out[3][1] and "Covered." in out[3][1] and out[3][2] == ""
	# A viewer that saw only a part can't say the recording fell short
	assert "only a part" in out[4][1] and "it stopped before" in out[4][1] and "Record another" not in out[4][1]
	# A camera that lost frames: the same words while it records and after, and in red, whatever the viewer missed
	for shown in out[5:7]:
		assert "record again" in shown[1] and "Camera1 lost frames." in shown[1] and "bad" in shown[1]
		assert "only" not in shown[1] and shown[2] == "<li>Camera1 lost a frame.</li>"
	# The viewer's last word comes a moment after the recording's end. Without one, it was ended before the recording
	assert "keep moving it" in out[7][1] and "Record another" not in out[7][1]
	assert "only a part" in out[8][1] and "ended before the recording" in out[8][1] and "Record another" not in out[8][1]
	assert "Covered." in out[9][1] and "can't tell of a frame lost in the rest" in out[9][1]
	assert "only a part" in out[10][1] and "keep moving" not in out[10][1] # while the steps after the recording run
	assert "Covered." in out[11][1] and out[11][2] == "<li>Camera1 &lt;is&gt; late.</li>"


def test_the_after_card_points_at_the_start_form_only_when_it_shows():
	# While the steps after a recording run, the form is hidden (and Start refused): the card must not send the reader to it
	from campy import panelpage
	assert "start the next recording above" not in panelpage.PAGE.split('id="after"')[1].split('id="stopdlg"')[0]
	assert '$("before").hidden = !formShown(st);' in panelpage.PAGE
	assert '$("afternext").textContent = afterNext(st);' in panelpage.PAGE
	_, fns = page_functions("formShown", "afterNext")
	out = run_node(fns + """
console.log(JSON.stringify(Object.fromEntries(["ready","done","failed","post","finishing"].map(s => [s, [formShown(s), afterNext(s)]]))));
""")
	above, later = "You can start the next recording above at any time.", "You can start the next recording once these steps are done."
	assert out == {"ready": [True, above], "done": [True, above], "failed": [True, above],
		"post": [False, later], "finishing": [False, later]}


@POSIX
def test_a_start_that_a_check_stops(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 5, live={"model": "none", "python": str(tmp_path / "no-python")})
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		# Its address is kept for a second launch (the desktop icon double-clicked again), readable by its user only
		info = json.loads((home / ".campy" / "status" / "panel.json").read_text())
		assert info["url"] == url and info["pid"] == proc.pid
		assert (home / ".campy" / "status" / "panel.json").stat().st_mode & 0o777 == 0o600
		second = second_launch(home, config)
		assert second.returncode == 0 and "The panel is already open (pid {}): {}".format(proc.pid, url) in \
			second.stdout, second.stdout + second.stderr
		status = call(url, "/status.json")[1]
		assert status["checks"][0]["level"] == "block"
		code, said = call(url, "/start", {})
		assert code == 409 and said["error"].startswith("Can't start: Could not run campy-live's python")
		assert call(url, "/status.json")[1]["state"] == "ready"
	finally:
		os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=30)
	assert not any(d.is_dir() and re.match(r"\d{4}-", d.name) for d in clips.iterdir())
	assert not (home / ".campy" / "status" / "panel.json").exists() # closed: a next launch opens a new panel


@POSIX
def test_live_tracking_switched_off_on_the_page_records_without_campy_live(tmp_path, home):
	# campy-live's python is missing, which stops a start; with the page's Live tracking switch off, the recording runs
	# without campy-live, and says so
	config, clips = emu_session(tmp_path, home, 4, live={"model": "none", "python": str(tmp_path / "no-python")})
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		status = call(url, "/status.json")[1]
		assert status["switches"] == [{"name": "live", "label": "Live tracking", "on": True, "disabled": None}]
		assert status["checks"][0]["level"] == "block"
		assert call(url, "/switch", {"name": "photometry", "on": False})[1]["error"].startswith("This experiment has no "
			"switch called 'photometry'")
		assert call(url, "/switch", {"name": "live", "on": "no"})[0] == 409
		assert call(url, "/switch", {"name": "live", "on": False}) == (200, {"ok": True})
		status = call(url, "/status.json")[1]
		assert status["switches"][0]["on"] is False and not any(c["level"] == "block" for c in status["checks"])
		assert status["checks"][0]["text"].startswith("Live tracking is switched off")
		assert call(url, "/start", {"experiment": "No tracking"}) == (200, {"ok": True})
		status = wait(url, lambda s: s["state"] == "ready" and s["launcher"] and s["launcher"]["state"] == "done")
		launcher = status["launcher"]
		assert launcher["live"] == [] and launcher["live_models"] is None
		folder = launcher["folder"]
		manifest = json.load(open(os.path.join(folder, "session.json")))
		assert manifest["experiment"]["fields"] == {"switches": {"live": False}}
		with open(os.path.join(folder, "logs", "session-config.yaml"), encoding="utf-8") as f:
			text = f.read()
		assert text.startswith("# Switched off on campy-session panel's page, for this recording: Live tracking (the "
			"config's live: section, left out below).") and "\nlive:" not in text
		assert not os.path.exists(os.path.join(folder, "campy-live.npy"))
		# Kept for the next panel with this config
		assert json.loads((home / "status" / "panel-switches.json").read_text()) == {
			os.path.normcase(os.path.abspath(str(config))): {"live": False}}
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=30)
	assert proc.returncode == 0, "".join(lines)


def test_the_live_tracking_switch_leaves_out_the_live_checks_and_models(tmp_path, home, monkeypatch):
	from test_session import write_config
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, live={"model": "none", "python": str(tmp_path / "no-python")})
	p = panel.Panel(str(config), browser=False)
	assert p.switches == {"live": True} and p.Live() is p.config.live
	assert any(c[0] == "block" for c in p.checks)
	assert p.SetSwitch("live", False) is None and p.Live() is None and not any(c[0] == "block" for c in p.checks)
	assert p.checks[0] == ("warn", "Live tracking is switched off (Record, above): this recording runs without campy-live.")
	assert p.Models({}) == "This config has no trained models to pick (live: model: sleap)."
	# No animal count either (#652): hidden, refused, and left out of the recording
	assert p.Status()["animals"] is None and "Live tracking is switched off" in p.SetAnimals(3)
	assert p.Start({"animals": "3"}) is None and p.wanted["switches"] == {"live": False} and "animals" not in p.wanted
	args = p.Args(p.wanted)
	assert json.loads(args[args.index("--sessionFields") + 1]) == {"switches": {"live": False}}
	assert "A recording is running" in p.SetSwitch("live", True)
	# The next panel with this config starts from it; one without a live: section has no switch
	assert panel.Panel(str(config), browser=False).switches == {"live": False}
	plain = write_config(tmp_path / "plain.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60})
	q = panel.Panel(str(plain), browser=False)
	assert q.switches == {} and q.Status()["switches"] == [] and "no switch called 'live'" in q.SetSwitch("live", False)
	assert q.Start({}) is None and "switches" not in q.wanted and "--sessionFields" not in q.Args(q.wanted)


def test_the_page_has_the_switches():
	from campy import panelpage
	page = panelpage.PAGE
	assert 'id="switchbox" hidden' in page and "renderSwitches(s.switches)" in page
	assert 'post("/switch", {name: b.dataset.switch, on: b.checked})' in page


@POSIX
def test_a_recording_outlives_its_panel_and_the_next_panel_finds_it(tmp_path, home):
	# The panel's window closed (here: the panel killed) mid-recording: the recording goes on, apart from it; a
	# panel opened again refuses to start another, says where it is, and can stop it
	config, clips = emu_session(tmp_path, home, 120, live={"model": "none"}, feed="campy-test-orphan",
		post={"remux": False, "export": False})
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		assert call(url, "/start", {}) == (200, {"ok": True})
		status = wait(url, lambda s: s["state"] == "recording" and s["health"].get("feed") and
			all(c["frame"] > 20 for c in s["health"]["cameras"]))
		acquire = status["launcher"]["parts"]["acquire"]["pid"]
		assert os.getsid(acquire) != os.getsid(proc.pid) # apart from the panel's terminal: no hang-up reaches it
		os.killpg(proc.pid, signal.SIGKILL) # the panel's whole terminal session, as closing its window would
		proc.wait(timeout=30)
		time.sleep(2)
		assert panel.children.Alive(acquire)
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGKILL)

	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		status = call(url, "/status.json")[1]
		assert status["orphan"]["pid"] == acquire
		assert os.path.samefile(status["orphan"]["folder"], str(the_folder(clips)))
		code, said = call(url, "/start", {})
		assert code == 409 and "still running" in said["error"]
		assert call(url, "/stop-orphan", {}) == (200, {"ok": True})
		t0 = time.monotonic()
		while panel.children.Alive(acquire) and time.monotonic() - t0 < 60:
			time.sleep(0.3)
		assert not panel.children.Alive(acquire)
		wait(url, lambda s: s["orphan"] is None)
		counts = recorded(the_folder(clips))
		assert 20 < min(counts) and max(counts) < 120 * 20, counts
	finally:
		os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=30)


# ------------------------------------------------------------------ the disk check before the start

FAKE_SDK = os.path.join(REPO, "tests", "fake_sglx")


def disk_panel(tmp_path, monkeypatch, free_gb, devices=True, video_folder=None, six_days_into=None):
	# A panel for 4 cameras at 60 fps: with a Pico (8 h and 6 days, its board and SpikeGLX answering) and SpikeGLX, or
	# with neither; its disk holding free_gb. Nothing records: Start only hands the main thread its fields.
	from campy import pico, spikeglx
	from test_session import write_config
	sections = {"pico": {"port": "E665485457699D30", "lengths": [{"name": "8 h", "seconds": 28800},
		dict({"name": "6 days", "seconds": 518400}, **({"videoFolder": str(six_days_into)} if six_days_into else {}))]},
		"spikeglx": {"sdk": FAKE_SDK}} if devices else {}
	config = write_config(tmp_path / "c.yaml", {"numCams": 4, "frameRate": 60, "videoFolder": str(video_folder or tmp_path / "data"),
		"recTimeInSec": 3600}, **sections)
	monkeypatch.setattr(pico.Pico, "Check", lambda self: "COM3: idle")
	def answers(self):
		self.margin = 1.0 # trgTTLMarginS, as SpikeGLX's check reads it
		return "SpikeGLX: idle, TTL trigger"
	monkeypatch.setattr(spikeglx.SpikeGLX, "Check", answers)
	monkeypatch.setattr(panel.Panel, "Free", lambda self, folder=None: free_gb * 1e9)
	return panel.Panel(str(config), browser=False)


def disk_check(p):
	return [c for c in p.checks if c[1].startswith("Disk")]


def test_a_length_that_fits_on_the_disk(tmp_path, home, monkeypatch):
	# The 8-hour rehearsal: SpikeGLX 151 GB (6,272 s of gate with its margin, at 24 MB/s; 150.3 GB measured on
	# 6 November) and 4 cameras' 4,640 s at 0.6 MB/s, 11.1 GB: about 162 GB of 370 GB free
	p = disk_panel(tmp_path, monkeypatch, 370)
	assert p.length == 28800
	[(level, text, action)] = disk_check(p)
	assert (level, action) == ("ok", "disk")
	assert text == "Disk: this length needs about 162 GB of the 370 GB free, an estimate (SpikeGLX 151 GB: 6,272 s of " \
		"open gate with its trigger margin, at 24 MB/s; videos about 11 GB, at 0.6 MB/s a camera; plus 2 GB kept free, " \
		"stopAtFreeGB)", text
	assert not any(c[1].endswith("GB free where it records") for c in p.checks) # the need, in its place
	assert p.Start({"length": 28800}) is None and p.wanted == {"length": 28800, "switches": {"video": True}}


def test_a_length_that_does_not_fit_is_refused(tmp_path, home, monkeypatch):
	# 6 days: about 2,910 GB, against 378 GB free (the Dell Pro Max Slim FCS1250's one disk, the day it nearly started)
	p = disk_panel(tmp_path, monkeypatch, 378)
	assert p.Start({"length": 518400}).startswith("Can't start: Disk: this length needs about 2,910 GB of the 378 GB "
		"free: 2,534 GB short, an estimate")
	assert p.wanted is None and p.length == 518400
	[(level, text, action)] = disk_check(p)
	assert (level, action) == ("block", "disk") and text.endswith("Pick a shorter length, or add a data disk.")
	# The page's confirm, naming the shortfall, passes over the disk check alone
	assert p.Start({"length": 518400, "disk_override": True}) is None and p.wanted["length"] == 518400
	p.wanted = None
	# ... never another check's block
	from campy import pico
	monkeypatch.setattr(pico.Pico, "Check", lambda self: (_ for _ in ()).throw(pico.PicoError("The Pico doesn't answer")))
	said = p.Start({"length": 518400, "disk_override": True})
	assert said == "Can't start: The Pico doesn't answer"
	assert p.wanted is None
	# The shorter length fits: chosen on the page, the check follows it
	p.length = 28800
	monkeypatch.setattr(pico.Pico, "Check", lambda self: "COM3: idle")
	p.checks = p.Checks()
	assert disk_check(p)[0][0] == "ok"
	# Near the edge (more than 80% of the free space): a warning
	monkeypatch.setattr(panel.Panel, "Free", lambda self, folder=None: 190e9)
	assert p.Checks()[-1][0] == "warn"


def test_the_copy_folder_cant_be_where_the_chosen_length_records(tmp_path, home, monkeypatch):
	# A Pico length with a videoFolder of its own (the 6-day session's): the copy box can't name that folder, though
	# the config's videoFolder is elsewhere; the config's own folder is fine for a length that records elsewhere
	chronic, data = tmp_path / "chronic", tmp_path / "data"
	chronic.mkdir()
	data.mkdir()
	p = disk_panel(tmp_path, monkeypatch, 100000, six_days_into=chronic)
	assert p.RecordsInto() == str(data) # 8 h, the first length
	said = p.Start({"length": 518400, "copy_to": str(chronic)})
	assert said and "where the recordings are made" in said and p.wanted is None
	assert p.Start({"length": 518400, "copy_to": str(data)}) is None and p.wanted["length"] == 518400


def test_without_a_pico_the_disk_check_is_as_before(tmp_path, home, monkeypatch):
	p = disk_panel(tmp_path, monkeypatch, 15, devices=False)
	assert p.devices is None and p.lengths == [] and not disk_check(p)
	assert p.checks[-1] == ("warn", "15 GB free where it records") # below alertDiskFreeGB (20)
	assert p.Start({}) is None
	# The tile: hours at the rate it fills
	assert p.Disk(15e9, 1e6, None) == {"free_gb": 15.0, "hours_left": 4.2, "plan_left_gb": None, "drives": []}


def test_the_disk_tile_counts_the_rest_of_a_picos_plan(tmp_path, home, monkeypatch):
	# Not hours at the rate so far (none before the Pico starts: "about 65 h"), but what the plan still needs
	p = disk_panel(tmp_path, monkeypatch, 378)
	s = types.SimpleNamespace(folder=str(tmp_path / "rec"))
	p.devices.Plan(28800)
	assert p.Disk(378e9, 1.0e6, s) == {"free_gb": 378.0, "hours_left": None, "plan_left_gb": 161.7, "drives": []}
	p.devices.pico_started = time.time()
	p.devices.cached = {"pico": {"alive": True, "session_s": 14400}} # half way: 48 of 96 bouts left
	assert p.Disk(378e9, 1.0e6, s)["plan_left_gb"] == round(p.devices.Need(28800, 4, 14400)["total_b"] / 1e9, 1) == 80.8
	p.devices.cached = {"pico": {"alive": False}} # its session has ended
	assert p.Disk(378e9, 1.0e6, s) == {"free_gb": 378.0, "hours_left": None, "plan_left_gb": None, "drives": []}


# ------------------------------------------------------------------ the disk tile's drives (its pies)

def fake_drives(monkeypatch, tmp_path, sizes):
	# Drives of made-up sizes: sizes {"C:": (total GB, free GB), ...}, each the folder tmp_path/<letter> and what's in it
	mounts = {}
	for name, (total, free) in sizes.items():
		folder = tmp_path / name[0]
		folder.mkdir(exist_ok=True)
		mounts[str(folder)] = (name + "\\", total, free)
	def mount(path):
		path = os.path.abspath(str(path))
		return next((m for f, (m, _, _) in mounts.items() if path == f or path.startswith(f + os.sep)), None)
	def usage(where):
		_, total, free = next(v for v in mounts.values() if v[0] == where)
		return types.SimpleNamespace(total=total * 1e9, used=(total - free) * 1e9, free=free * 1e9)
	monkeypatch.setattr(panel, "Mount", mount)
	monkeypatch.setattr(panel, "DiskUsage", usage)


def test_a_drives_name_on_windows_and_elsewhere():
	import ntpath
	import posixpath
	assert panel.DriveName("D:\\", ntpath) == "D:"
	assert panel.DriveName("\\\\server\\share\\", ntpath) == "\\\\server\\share"
	assert panel.DriveName("C:\\mounts\\big\\", ntpath) == "C:\\mounts\\big" # a drive mounted in a folder
	assert panel.DriveName("/", posixpath) == "/" and panel.DriveName("/mnt/data/", posixpath) == "/mnt/data"


def test_a_drive_is_measured_where_a_folder_is(tmp_path, monkeypatch):
	# The 4 TB data drive: a folder on it not made yet still counts as on it (its nearest existing folder)
	fake_drives(monkeypatch, tmp_path, {"D:": (4000.8, 3998.1)})
	assert panel.Drive(tmp_path / "D" / "recordings" / "2026-11-10") == {"name": "D:", "mount": "D:\\",
		"total_gb": 4000.8, "used_gb": 2.7, "free_gb": 3998.1}
	assert panel.Drive(tmp_path / "elsewhere") is None # no drive answers for it


def test_the_real_mount_of_a_folder(tmp_path):
	# Walked up from a folder not made yet to the mount point it is on; the real drive measured there
	mount = panel.Mount(tmp_path / "not" / "made")
	assert os.path.ismount(mount) and os.path.normcase(str(tmp_path)).startswith(os.path.normcase(mount))
	drive = panel.Drive(tmp_path / "not" / "made")
	assert drive["mount"] == mount and 0 < drive["free_gb"] <= drive["total_gb"]
	assert drive["used_gb"] == pytest.approx(drive["total_gb"] - drive["free_gb"], abs=0.11)


def test_the_tile_shows_the_recordings_drive_with_the_plan_and_the_copies_drive(tmp_path, home, monkeypatch):
	# Recording onto the new 4 TB D:, copies onto C:. The plan's estimate is D:'s (SpikeGLX writes into the
	# recording's folder too); C: shows only its own space.
	p = disk_panel(tmp_path, monkeypatch, 3998)
	fake_drives(monkeypatch, tmp_path, {"C:": (1022.4, 460.2), "D:": (4000.8, 3998.1)})
	p.devices.Plan(28800)
	s = types.SimpleNamespace(folder=str(tmp_path / "D" / "rec"), state="recording")
	p.session, p.copy_to = s, str(tmp_path / "C")
	disk = p.Disk(3998.1e9, 1.0e6, s, s.folder)
	assert disk["plan_left_gb"] == 161.7
	assert disk["drives"] == [
		{"name": "D:", "mount": "D:\\", "total_gb": 4000.8, "used_gb": 2.7, "free_gb": 3998.1, "recording": True,
			"copies": False, "plan_gb": 161.7},
		{"name": "C:", "mount": "C:\\", "total_gb": 1022.4, "used_gb": 562.2, "free_gb": 460.2, "recording": False,
			"copies": True, "plan_gb": None}]
	# Copies onto the same drive: one pie, marked as the copies' too
	p.copy_to = str(tmp_path / "D" / "copies")
	os.makedirs(p.copy_to)
	assert [(d["name"], d["recording"], d["copies"]) for d in p.Drives(s.folder, 161.7)] == [("D:", True, True)]
	# An rsync address has no drive here; a destination that isn't there, none either
	for to in ("me@server:/data", str(tmp_path / "C" / "gone")):
		p.copy_to = to
		assert [d["name"] for d in p.Drives(s.folder)] == ["D:"]
	# After it: the copies still going are shown, not the page's box
	p.session, p.copy_to = None, None
	monkeypatch.setattr(p.copies, "Status", lambda: {"jobs": [{"to": str(tmp_path / "C"), "state": "copying"}]})
	monkeypatch.setattr(panel.Panel, "CopyTo", lambda self: str(tmp_path / "D" / "copies"))
	assert [(d["name"], d["copies"]) for d in p.Drives(s.folder)] == [("D:", False), ("C:", True)]
	# ... and with none going, the box's
	monkeypatch.setattr(p.copies, "Status", lambda: {"jobs": [{"to": str(tmp_path / "C"), "state": "done"}]})
	assert [(d["name"], d["copies"]) for d in p.Drives(s.folder)] == [("D:", True)]
	# Without a drive to measure (the folder's drive gone): no pies, the free space as before
	assert p.Disk(None, None, None, str(tmp_path / "E" / "rec"))["drives"] == [
		dict(panel.Drive(tmp_path / "D"), recording=False, copies=True, plan_gb=None)]


def test_a_copies_drive_measured_at_most_every_10_s(tmp_path, home, monkeypatch):
	# A network share can be slow to answer: the page asks every second, its drive is measured every 10 s
	p = disk_panel(tmp_path, monkeypatch, 3998, devices=False)
	fake_drives(monkeypatch, tmp_path, {"C:": (1022.4, 460.2), "D:": (4000.8, 3998.1)})
	asked = []
	usage = panel.DiskUsage
	monkeypatch.setattr(panel, "DiskUsage", lambda where: asked.append(where) or usage(where))
	p.session, p.copy_to = types.SimpleNamespace(folder=str(tmp_path / "D")), str(tmp_path / "C")
	now = [1000.0]
	monkeypatch.setattr(panel.time, "monotonic", lambda: now[0])
	for _ in range(5):
		p.Drives(str(tmp_path / "D"))
	assert asked.count("C:\\") == 1 and asked.count("D:\\") == 5
	now[0] += panel.DRIVE_FRESH_S + 1
	p.Drives(str(tmp_path / "D"))
	assert asked.count("C:\\") == 2


def test_the_copies_drive_has_room_for_the_recording(tmp_path, home, monkeypatch):
	# Before the start, with a Pico's plan: a warning when the copy destination can't hold this length's recording
	# (162 GB for 8 hours), never a block
	fake_drives(monkeypatch, tmp_path, {"C:": (1022.4, 100.0), "D:": (4000.8, 3998.1)})
	monkeypatch.setattr(panel.Panel, "CopyTo", lambda self: str(tmp_path / "C"))
	p = disk_panel(tmp_path, monkeypatch, 3998, video_folder=tmp_path / "D" / "data")
	[(level, text, action)] = [c for c in p.checks if c[2:] == ("copy-disk",)]
	assert (level, action) == ("warn", "copy-disk")
	assert text == "Copies: into {} (C:), 100 GB free; this length's recording is about 162 GB: it doesn't fit, " \
		"62 GB short. Make room there, or copy somewhere else.".format(tmp_path / "C"), text
	assert p.Start({"length": 28800}) is None # a warning: it starts
	p.wanted = None
	# Room enough: ok (measured again: a copy destination's drive is kept for up to 10 s)
	fake_drives(monkeypatch, tmp_path, {"C:": (1022.4, 460.2), "D:": (4000.8, 3998.1)})
	p.drives.clear()
	assert [c[0] for c in p.Checks() if c[2:] == ("copy-disk",)] == ["ok"]
	# On the recordings' own drive: room for both
	monkeypatch.setattr(panel.Panel, "CopyTo", lambda self: str(tmp_path / "D"))
	fake_drives(monkeypatch, tmp_path, {"D:": (4000.8, 300.0)})
	p.drives.clear()
	[(level, text, _)] = [c for c in p.Checks() if c[2:] == ("copy-disk",)]
	assert level == "warn" and "on the same drive as the recordings (D:): room for both, about 323 GB of the 300 GB" in text
	# No destination, or an rsync one: no line
	for to in ("", "me@server:/data"):
		monkeypatch.setattr(panel.Panel, "CopyTo", lambda self, to=to: to)
		assert not [c for c in p.Checks() if c[2:] == ("copy-disk",)]


def test_the_copy_room_is_the_folder_typed_in_the_box(tmp_path, home, monkeypatch):
	# The box starts from the experiment's usual folder, on C: with room. The user types another share instead, one that
	# is nearly full: Start copies there, so the check and the Disk free tile measure it, not the usual folder.
	fake_drives(monkeypatch, tmp_path, {"C:": (1022.4, 460.2), "D:": (4000.8, 3998.1), "S:": (8000.0, 50.0)})
	monkeypatch.setattr(panel.Panel, "CopyTo", lambda self: str(tmp_path / "C"))
	p = disk_panel(tmp_path, monkeypatch, 3998, video_folder=tmp_path / "D" / "data")
	room = lambda: [c[:2] for c in p.checks if c[2:] == ("copy-disk",)]
	copies = lambda: [d["name"] for d in p.Drives(str(tmp_path / "D")) if d["copies"]]
	assert [level for level, _ in room()] == ["ok"] and copies() == ["C:"] # before the page has said: the usual folder
	assert p.Status()["fields"]["copy_box"] is None
	p.port = SERVE_PORT
	p.Serve()
	try:
		def box(to):
			return raw(p, "POST", "/check?t=" + p.token, {"Content-Type": "application/json"}, json.dumps({"copy_to": to}))
		share = str(tmp_path / "S" / "lab" / "mouse 12")
		os.makedirs(share)
		assert box(share) == (200, {"ok": True})
		assert room() == [("warn", "Copies: into {} (S:), 50 GB free; this length's recording is about 162 GB: it doesn't "
			"fit, 112 GB short. Make room there, or copy somewhere else.".format(share))]
		assert copies() == ["S:"] and p.Status()["fields"]["copy_box"] == share
		order = [c[2] if len(c) > 2 else None for c in p.checks]
		assert order.index("copy-disk") == order.index("disk") + 1 # under the recording's own disk line, as before
		assert p.Start({"length": 28800, "copy_to": share}) is None # only ever a warning
		p.wanted = None
		# Emptied: no copies, nothing checked; an rsync address has no drive here, as before
		for to in ("", "  ", "me@server:/data"):
			assert box(to) == (200, {"ok": True})
			assert room() == [] and copies() == []
		# Back to the usual folder
		assert box(str(tmp_path / "C")) == (200, {"ok": True}) and [level for level, _ in room()] == ["ok"]
		# Rechecked later (another length picked, the end of a recording): still the box's folder
		box(share)
		p.checks = p.Checks()
		assert [level for level, _ in room()] == ["warn"]
		# Without copy_to, /check runs every check again, as before
		assert raw(p, "POST", "/check?t=" + p.token, {"Content-Type": "application/json"}, "{}") == (200, {"ok": True})
		assert p.copy_box == share
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_a_typed_share_is_measured_at_most_every_10_s(tmp_path, home, monkeypatch):
	# The page tells the server of the box's folder; a slow network share is measured no more often for it
	fake_drives(monkeypatch, tmp_path, {"C:": (1022.4, 460.2), "D:": (4000.8, 3998.1), "S:": (8000.0, 50.0)})
	monkeypatch.setattr(panel.Panel, "CopyTo", lambda self: str(tmp_path / "C"))
	p = disk_panel(tmp_path, monkeypatch, 3998, video_folder=tmp_path / "D" / "data")
	asked = []
	usage = panel.DiskUsage
	monkeypatch.setattr(panel, "DiskUsage", lambda where: asked.append(where) or usage(where))
	now = [1000.0]
	monkeypatch.setattr(panel.time, "monotonic", lambda: now[0])
	p.SetCopyBox(str(tmp_path / "S"))
	for _ in range(5):
		p.Drives(str(tmp_path / "D"))
		p.checks = p.Checks()
	assert asked.count("S:\\") == 1
	now[0] += panel.DRIVE_FRESH_S + 1
	p.Drives(str(tmp_path / "D"))
	assert asked.count("S:\\") == 2


def test_the_page_tells_the_server_the_copy_box_folder():
	# Each time the box holds another folder, and not while it is typed in (half a share's name isn't looked for)
	from campy import panelpage
	page = panelpage.PAGE
	assert 'document.activeElement != $("copyto") && box !== s.fields.copy_box && box !== copyAsked' in page
	assert 'post("/check", {copy_to: box})' in page


def test_ctrl_c_as_the_checks_run_after_a_recording_closes_the_panel(tmp_path, home, monkeypatch):
	# Once a recording has ended, the panel checks again for the next one (campy-live's environment: a Python started,
	# seconds on a busy computer). A Ctrl-C then ended the panel with a traceback and exit code 1; now it closes it
	from test_session import write_config
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60})
	p = panel.Panel(str(config), browser=False)
	said = []
	monkeypatch.setattr(panel, "Say", said.append)
	from campy import session
	monkeypatch.setattr(session.Session, "Run", lambda self: 0) # the recording, done

	def checks():
		raise KeyboardInterrupt
	monkeypatch.setattr(p, "Checks", checks)
	p.wanted = {"experiment": "x"}
	try:
		code = p.Run()
	except KeyboardInterrupt: # not out of the test: it would end pytest
		pytest.fail("Ctrl-C as the checks ran ended the panel with a traceback")
	assert code == 0 and said[-1] == "Closed."


@pytest.mark.parametrize("keep", [True, False])
def test_the_panels_copy_keeps_the_computer_awake_as_its_recording_did(tmp_path, home, monkeypatch, keep):
	# The page's Copy each recording to: the copy gets the recording's keepAwake (campy/copyqueue.py holds it)
	from test_session import write_config
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60, "keepAwake": keep})
	p = panel.Panel(str(config), browser=False)
	monkeypatch.setattr(panel, "Say", lambda text: None)
	folder = tmp_path / "data" / "2026-12-14_13-00-00"
	folder.mkdir(parents=True)
	monkeypatch.setattr(session.Session, "Run", lambda self: (setattr(self, "folder", str(folder)), 0)[1]) # recorded
	monkeypatch.setattr(p, "Checks", lambda: {})
	added = []
	monkeypatch.setattr(p.copies, "Add", lambda *args, **kwargs: added.append((args, kwargs)))
	p.wanted = {"experiment": "x", "copy_to": str(tmp_path / "share")}
	p.Record()
	assert added == [((str(folder), str(tmp_path / "share")), {"delete": False, "keep_awake": keep})]


def test_a_start_that_recorded_nothing_is_not_copied_and_says_so(tmp_path, home, monkeypatch):
	# RECORDER refused at the start (2026-12-17, the Dell Pro Tower Plus): campy-session stopped before campy-acquire ran,
	# leaving a folder of logs. Copied to the share, two such folders were taken for recordings whose videos had been
	# deleted. Kept here with its logs, said on the console and as the page's Previous start
	from test_post import failed_start
	from test_session import write_config
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60})
	p = panel.Panel(str(config), browser=False)
	said = []
	monkeypatch.setattr(panel, "Say", said.append)
	folder = tmp_path / "data" / "2026-12-17_16-16-19"
	folder.mkdir(parents=True)
	failed_start(folder)
	monkeypatch.setattr(session.Session, "Run", lambda self: (setattr(self, "folder", str(folder)), 1)[1])
	monkeypatch.setattr(p, "Checks", lambda: {})
	added = []
	monkeypatch.setattr(p.copies, "Add", lambda *args, **kwargs: added.append((args, kwargs)))
	p.wanted = {"experiment": "x", "copy_to": str(tmp_path / "share"), "copy_delete": True}
	p.Record()
	assert added == []
	why = "nothing was recorded: campy-acquire never started (RECORDER USGH didn't start: RECORDER USGH closed 5 s " \
		"after it started (exit code 3221225477), writing no audio.)"
	assert "Not copied into {}: {}. Its logs stay on this computer, in {}.".format(tmp_path / "share", why, folder) in said
	assert p.last["clean"] == {"clean": False, "why": why, "nothing": why}
	assert sorted(os.listdir(folder)) == ["audio", "launcher.json", "logs"] # nothing deleted
	# A start that recorded: copied as before, and no "nothing"
	recorded = tmp_path / "data" / "2026-12-17_16-16-51"
	(recorded / "Camera0").mkdir(parents=True)
	(recorded / "Camera0" / "0.mp4").write_bytes(b"frames")
	monkeypatch.setattr(session.Session, "Run", lambda self: (setattr(self, "folder", str(recorded)), 0)[1])
	p.wanted = {"experiment": "x", "copy_to": str(tmp_path / "share"), "copy_delete": True}
	p.Record()
	assert [args for args, _ in added] == [(str(recorded), str(tmp_path / "share"))]
	assert "nothing" not in p.last["clean"]


def test_the_pages_previous_start_says_nothing_was_recorded():
	# The after-recording card's title: a start that recorded nothing says so, not "it didn't end cleanly"
	_, fns = page_functions("afterTitle")
	out = run_node(fns + """
const why = "nothing was recorded: campy-acquire never started (RECORDER USGH didn't start: it closed)";
console.log(JSON.stringify({
  nothing: afterTitle("failed", {state: "failed", clean: {clean: false, why: why, nothing: why}}, false),
  unclean: afterTitle("done", {state: "done", clean: {clean: false, why: "campy-acquire ended with exit code 1; more"}}, false),
  clean: afterTitle("done", {state: "done", clean: {clean: true, why: ""}}, true),
  post: afterTitle("post", {state: "post", clean: {clean: false, why: why, nothing: why}}, false)}));
""")
	assert out["nothing"] == "Previous start: nothing was recorded: campy-acquire never started (RECORDER USGH didn't " \
		"start: it closed). Not copied; its logs stay on this computer."
	assert out["unclean"] == "Previous recording: it didn't end cleanly: campy-acquire ended with exit code 1; ..."
	assert out["clean"] == "Previous recording: every camera recorded to the end, with problems"
	assert out["post"] == "After the recording"


def test_what_could_not_be_checked_is_neither_green_nor_a_problem_on_the_page():
	# How it went: each line's label and colour, by the levels of endsummary.Summary
	script, fns = page_functions("tag", "summaryLine")
	out = run_node("const esc = t => String(t).replace(/</g, '&lt;');\n" + fns + """
console.log(JSON.stringify(Object.fromEntries(["ok", "note", "warn", "bad"].map(l => [l, summaryLine({level: l, text: "a <b"})]))));
""")
	assert out == {level: '<li><span class="tag {}">{}</span> a &lt;b</li>'.format(kind, label) for level, kind, label in (
		("ok", "ok", "ok"), ("note", "calib", "not checked"), ("warn", "warn", "warning"), ("bad", "bad", "problem"))}
	# Alone, it doesn't make the title "with problems"; the note on where the lines come from is there
	assert 'hurt = SM && ["warn","bad"].includes(SM.level)' in script and '.hidden = !SM || SM.level == "ok"' in script


def test_a_failed_start_shows_a_red_banner_and_sounds_an_alarm_until_stopped():
	# After a start that recorded nothing, a red banner over the page, the tab's title and an alarm: at once, then every
	# 10 s, until "Stop the alarm", kept over a reload; gone at the next Start. A trial was run on 2026-12-17 after a
	# start that had failed 1 s in, with only the after-recording card saying so. Time is the test's own (Date.now)
	from campy import panelpage
	assert 'id="failstart" class="card failstart" role="alert"' in panelpage.PAGE and 'id="failok"' in panelpage.PAGE
	script, fns = page_functions("failedStart", "alarmDue", "alarmOff", "renderFailedStart", "when")
	consts = "\n".join(m.group(0) for m in re.finditer(r"^(?:const ALARM_EVERY_MS|let failAlarm) .*$", script, re.M))
	assert "ALARM_EVERY_MS = 10000" in consts and "let failAlarm" in consts
	out = run_node("""
let T = Date.parse("2026-12-17T17:57:30"); Date.now = () => T; const el = {}, store = {}; let sounds = 0;
function $(id){ return el[id] = el[id] || {}; }
const document = {title: "campy session"}, localStorage = {getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }};
function alarmSound(){ sounds++; }
""" + consts + "\n" + fns + """
const why = "nothing was recorded: campy-acquire never started (RECORDER USGH didn't start: USB Interface Error)";
const L = {folder: "D:/data/2026-12-17_17-57-26", state: "failed",
  problems: [{time: "2026-12-17T17:57:27", text: "RECORDER USGH didn't start: USB Interface Error"}],
  clean: {clean: false, why: why, nothing: why}};
const seen = [];
function look(st, l){ renderFailedStart(st, l || L); seen.push({hidden: $("failstart").hidden, sounds, ok: $("failok").hidden,
  title: document.title}); }
look("ready");                       // at once
T += 5000; look("ready");            // 5 s on: not again yet
T += 5000; look("ready");            // 10 s on: again
const text = $("failtext").textContent, head = $("failtitle").textContent;
store["campy-panel-alarm-off"] = failAlarm.key; T += 20000; look("ready");  // "Stop the alarm": no more sounds, banner stays
failAlarm = {key: null, at: null}; T += 20000; look("ready");               // a reload: still stopped
look("starting");                    // the next Start: the banner goes
const other = Object.assign({}, L, {folder: "D:/data/2026-12-17_18-01-00"}); look("ready", other); // a new failed start
const recorded = {folder: "f", state: "done", clean: {clean: true, why: ""}}; document.title = "campy session";
look("ready", recorded); look("ready", {folder: "g", state: "done", clean: {clean: false, why: "campy-acquire ended with exit code 1"}});
console.log(JSON.stringify({seen, text, head}));
""")
	seen = out["seen"]
	assert [x["sounds"] for x in seen[:3]] == [1, 1, 2]
	assert all(not x["hidden"] for x in seen[:5]) and seen[0]["title"] == "NOT RECORDING · campy panel"
	assert out["head"] == "NOT RECORDING: the last start failed"
	assert re.match(r"The start at (Dec 17, )?5:57\sPM recorded nothing: campy-acquire never started \(RECORDER USGH ", out["text"])
	assert out["text"].endswith("No camera recorded and live tracking never ran. Press Start to try again.")
	assert seen[3]["sounds"] == 2 and seen[3]["ok"] and seen[4]["sounds"] == 2 and seen[4]["ok"] # stopped, over a reload
	assert seen[5]["hidden"] # starting again
	assert not seen[6]["hidden"] and seen[6]["sounds"] == 3 and not seen[6]["ok"] # another failed start sounds again
	assert seen[7]["hidden"] and seen[8]["hidden"] and seen[8]["sounds"] == 3 # recordings, clean or not: no banner
	assert seen[8]["title"] == "campy session"

def idle_panel(tmp_path):
	from test_session import write_config
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60})
	return panel.Panel(str(config), browser=False)


def test_ctrl_c_with_nothing_recording_is_only_marked(tmp_path, home):
	# The panel's own Ctrl-C (CatchCtrlC): with nothing recording it raises nothing, only marks it, and Idle ends at
	# once; while a recording is set up or runs, it raises KeyboardInterrupt as Python's own does. Python's own,
	# raised wherever the main thread was, ended an idle panel with a traceback on Python 3.13: at its wait loop's
	# jump back, which no handler covers (GitHub's 3.13 runner, 30 November 2026)
	p = idle_panel(tmp_path)
	before = signal.getsignal(signal.SIGINT)
	release = p.CatchCtrlC()
	try:
		signal.raise_signal(signal.SIGINT) # nothing recording
		assert p.pressed
		t0 = time.monotonic()
		assert p.Idle() is True and time.monotonic() - t0 < 0.1
		p.pressed, p.recording = False, True
		with pytest.raises(KeyboardInterrupt):
			signal.raise_signal(signal.SIGINT) # recording
		assert not p.pressed
	finally:
		release()
	assert signal.getsignal(signal.SIGINT) is before # put back


def test_ctrl_c_ignored_under_the_rigs_lock_stays_ignored(tmp_path, home):
	# IgnoreCtrlC (panel.rig_lock): SIGINT ignored, which the panel's own handler doesn't undo
	p = idle_panel(tmp_path)
	previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
	try:
		release = p.CatchCtrlC()
		assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
		release()
		assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
	finally:
		signal.signal(signal.SIGINT, previous)


@POSIX
def test_ctrl_c_at_any_instruction_of_the_idle_panel_closes_it(tmp_path, home, monkeypatch):
	# The panel waiting for the page, its loop not sleeping (so Ctrl-C comes while it runs its own instructions, as it
	# did on GitHub's runner), Ctrl-C from another thread: the panel closes, every time, its Ctrl-C handler put back
	class Spin: # the panel's time, its waits taking no time
		sleep = staticmethod(lambda seconds: None)

		def __getattr__(self, name):
			return getattr(time, name)
	monkeypatch.setattr(panel, "time", Spin())
	said = []
	monkeypatch.setattr(panel, "Say", said.append)
	before = signal.getsignal(signal.SIGINT)

	def ctrl_c(wait):
		# Once Run has set its own handler (or after 2 s, without one), and a moment into its wait
		deadline = time.monotonic() + 2.0
		while signal.getsignal(signal.SIGINT) is before and time.monotonic() < deadline:
			time.sleep(0.01)
		time.sleep(wait)
		os.kill(os.getpid(), signal.SIGINT)
	for trial in range(5):
		p = idle_panel(tmp_path)
		threading.Thread(target=ctrl_c, args=(0.2 + 0.05 * trial,), daemon=True).start()
		try:
			code = p.Run()
		except KeyboardInterrupt: # not out of the test: it would end pytest
			pytest.fail("Ctrl-C to the idle panel ended it with a traceback (trial {})".format(trial))
		assert code == 0 and said[-1] == "Closed.", said[-3:]
		assert signal.getsignal(signal.SIGINT) is before


# ------------------------------------------------------------------ the animal count, for live tracking

def live_panel(tmp_path, live=None, **acquire):
	from test_session import write_config
	sections = {"live": dict({"model": "none", "python": sys.executable}, **live)} if live is not None else {}
	config = write_config(tmp_path / "c.yaml", dict({"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, **acquire), **sections)
	return panel.Panel(str(config), browser=False)


def test_the_animal_count_is_a_whole_number_from_1_to_20():
	for given, n in ((3, 3), ("3", 3), (" 2 ", 2), (1.0, 1), ("20", 20)):
		assert panel.AnimalCount(given) == (n, None)
	for given, why in ((0, "is not from 1 to 20"), ("21", "is not from 1 to 20"), (-1, "is not from 1 to 20"),
			("2.5", "is not a whole number"), ("", "is not a whole number"), (None, "is not a whole number"),
			(True, "is not a whole number"), ("two", "is not a whole number"), ("nan", "is not a whole number"),
			("inf", "is not a whole number")):
		assert panel.AnimalCount(given)[0] is None and why in panel.AnimalCount(given)[1], given


def test_campy_lives_own_animal_count_is_the_panels_fallback():
	# A config with live.animals 0 runs campy-live with its own --animals and --max-instances: the page shows that
	text = open(os.path.join(REPO, "campy", "live.py"), encoding="utf-8").read()
	for option in ("--max-instances", "--animals"):
		assert re.search(r'add_argument\("{}", type=int, default={}\b'.format(option, session.LIVE_ANIMALS), text), option


def checks_text(p):
	return [c[1] for c in p.checks]


def test_the_page_sets_the_animal_count_for_the_recording_and_the_next_panel(tmp_path, home):
	p = live_panel(tmp_path, {"animals": 2})
	assert p.Status()["animals"] == {"value": 2, "config": 2, "most": 20, "max_instances": None}
	line = next(t for t in checks_text(p) if t.startswith("Animals to track"))
	assert line == "Animals to track: 2 (campy-live --animals 2, --max-instances 2)"
	# Changed on the page before the start: the checks say what it does
	assert p.SetAnimals("3") is None and p.animals == 3
	line = next(t for t in checks_text(p) if t.startswith("Animals to track"))
	assert line == "Animals to track: 3 (campy-live --animals 3, --max-instances 3); the config's is 2"
	assert "not a whole number" in p.SetAnimals("2.5") and p.animals == 3
	# Start: the page's box (a bad one stops it), into session.json's fields and the recording's live: section
	assert "is not from 1 to 20" in p.Start({"animals": "0"}) and p.wanted is None
	assert p.Start({"animals": "4", "animal_ids": "M1, M2"}) is None
	assert p.wanted["animals"] == 4 and p.animals == 4 and p.health.animals == 4
	args = p.Args(p.wanted)
	assert json.loads(args[args.index("--sessionFields") + 1]) == {"liveAnimals": 4, "switches": {"live": True}}
	# Remembered for this config's next panel
	assert live_panel(tmp_path, {"animals": 2}).Status()["animals"]["value"] == 4
	# A Start without the box (an older page): the panel's own count
	q = live_panel(tmp_path, {"animals": 2})
	assert q.Start({}) is None and q.wanted["animals"] == 4


def test_the_sleap_engine_note_and_a_max_instances_below_the_count(tmp_path, home, monkeypatch):
	# live.animals 0: campy-live's own 5
	p = live_panel(tmp_path, {})
	assert p.animals == 5 and p.Status()["animals"]["config"] == 5
	# With trained models, another count is another input shape for --fixed-crops: the compiled engines are built again
	p.config.live["model"] = "sleap"
	p.animals = 2
	level, text = p.AnimalsCheck()
	assert level == "ok" and "the config's is 5: a pair's first start with 2 builds its compiled engines" in text
	# --max-instances in live.args: kept; below the count, a warning (campy-live can't keep that many identities)
	p = live_panel(tmp_path, {"animals": 3, "args": ["--max-instances", "2"]})
	assert p.Status()["animals"]["max_instances"] == 2
	level, text = p.AnimalsCheck()
	assert level == "warn" and "live.args gives --max-instances 2: campy-live finds at most 2" in text
	assert p.Start({"animals": 2}) is None # a warning only
	assert p.AnimalsCheck() == ("ok", "Animals to track: 2 (campy-live --animals 2, --max-instances 2 from live.args); "
		"the config's is 3") # no engine note: --max-instances, the engines' shape, is the config's


def test_with_3d_the_check_says_the_spare_detection(tmp_path, home):
	# With a calibration campy-session gives campy-live one detection more per camera frame than animals
	p = live_panel(tmp_path, {"animals": 3, "calibration": str(tmp_path / "cal.toml")})
	assert p.AnimalsCheck() == ("ok", "Animals to track: 3 (campy-live --animals 3, --max-instances 4: one spare "
		"detection per camera frame for the 3D step)")


def test_without_live_tracking_there_is_no_animal_count(tmp_path, home):
	p = live_panel(tmp_path)
	assert p.Status()["animals"] is None and p.animals is None
	assert not any(t.startswith("Animals to track") for t in checks_text(p))
	assert "no live tracking" in p.SetAnimals(3)
	assert p.Start({"animals": "3"}) is None and "animals" not in p.wanted and "--sessionFields" not in p.Args(p.wanted)


def test_the_page_has_the_animal_count_box():
	from campy import panelpage
	page = panelpage.PAGE
	assert 'id="animalbox" hidden' in page and 'id="animals" type="number" min="1" max="20" step="1"' in page
	assert 'animals: $("animalbox").hidden ? null : $("animals").value.trim()' in page
	assert 'post("/animals", {animals: $("animals").value.trim()})' in page and "renderAnimals(s.animals)" in page
	assert "to track: is the count right?" in page # Animal IDs that don't count as many


# ------------------------------------------------------------------ the LEDs' power, asked for at Start

LEDS = ["Blue LED (465 nm)", "Yellow LED (560 nm)"]


def led_panel(tmp_path, leds=LEDS, **acquire):
	from test_session import write_config
	config = write_config(tmp_path / "c.yaml", dict({"numCams": 1, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, **acquire), panel={"led_power": leds})
	return panel.Panel(str(config), browser=False)


def test_the_led_powers_are_checked():
	got, why = panel.LedPower(LEDS, [{"led": LEDS[1], "driver_mA": "90", "fiber_tip_uW": 21},
		{"led": LEDS[0], "driver_mA": 17, "fiber_tip_uW": "215.5"}])
	assert why is None and got["leds"] == [{"led": LEDS[0], "driver_mA": 17, "fiber_tip_uW": 215.5},
		{"led": LEDS[1], "driver_mA": 90, "fiber_tip_uW": 21}] # in the config's order
	assert "before the animal was connected" in got["measured"] and got["at"][:4].isdigit()
	assert panel.LedPower(LEDS, [{"led": LEDS[0], "driver_mA": 0, "fiber_tip_uW": 0},
		{"led": LEDS[1], "driver_mA": 90, "fiber_tip_uW": 21}])[1] is None # an LED that is off: 0
	for given, why in (
			(None, "Blue LED (465 nm) has none"),
			([{"led": LEDS[0], "driver_mA": 17, "fiber_tip_uW": 215}], "Yellow LED (560 nm) has none"),
			([{"led": LEDS[0], "driver_mA": "", "fiber_tip_uW": 215}], "driver current (mA) is not a number"),
			([{"led": LEDS[0], "driver_mA": 17, "fiber_tip_uW": -1}], "power at the fiber tip (µW) must be 0 or more"),
			([{"led": LEDS[0], "driver_mA": "nan", "fiber_tip_uW": 1}], "must be 0 or more")):
		assert why in panel.LedPower(LEDS, given)[1]


def test_a_start_asks_for_the_led_powers_and_keeps_them_with_the_recording(tmp_path, home):
	p = led_panel(tmp_path)
	status = p.Status()["led_power"]
	assert status == {"leds": LEDS, "last": None}
	assert p.Start({}).startswith("LED power: the page asks for each LED's driver current") and p.wanted is None
	leds = [{"led": LEDS[0], "driver_mA": 17, "fiber_tip_uW": 215}, {"led": LEDS[1], "driver_mA": 90, "fiber_tip_uW": 21}]
	assert p.Start({"notes": "cage 2", "led_power": leds}) is None
	power = p.wanted["led_power"]
	assert power["leds"] == leds
	# Into session.json's fields (sessionFields.ledPower), as campy-acquire's option
	args = p.Args(p.wanted)
	i = args.index("--sessionFields")
	assert json.loads(args[i + 1]) == {"ledPower": power}
	# Kept for the next Start (the page fills them in) and the next panel with this config
	p.wanted = None
	assert p.Status()["led_power"]["last"] == power
	assert led_panel(tmp_path).Status()["led_power"]["last"] == power
	# The config's own fields are kept beside them
	q = led_panel(tmp_path, sessionFields={"cage": "B3"})
	assert q.Start({"led_power": leds}) is None
	args = q.Args(q.wanted)
	assert json.loads(args[args.index("--sessionFields") + 1]) == {"cage": "B3", "ledPower": q.wanted["led_power"]}


def test_without_led_power_nothing_is_asked(tmp_path, home):
	p = led_panel(tmp_path, leds=[])
	assert p.Status()["led_power"] is None and p.Start({}) is None and "--sessionFields" not in p.Args(p.wanted)


def test_the_page_asks_for_the_led_powers_at_start():
	from campy import panelpage
	page = panelpage.PAGE
	# Each function once: a second "function when" would replace the first for every caller ("Ended at ...")
	names = re.findall(r"^function (\w+)\(", page, re.M)
	assert len(names) == len(set(names)), sorted(n for n in names if names.count(n) > 1)
	# The bout drawing's LED rows show the last confirmed power
	assert "pw = led ? ledPowerOf(led) : null" in page and "Under each LED: its driver current and power" in page
	assert 'id="leddlg"' in page and "LED power, before connecting the animal" in page and "Doric LED driver" in page
	assert "if((last||{}).led_power) return askLeds(start);" in page and 'id="ledlast"' in page
	# Each LED's colour from the wavelength in its name, beside it in the dialog
	assert "function nmColour(name)" in page and "'<b>'+swatch(n)+esc(n)+'</b>" in page
	# ... and in the bout drawing's LED rows, with the wavelength by the pin
	assert "full && nmColour(full) ? swatch(full)" in page and "ledNameOf(led)" in page


def test_a_length_can_have_its_own_copy_folder(tmp_path, home, monkeypatch):
	# pico.lengths' copyTo: the page's "Copy each recording to" box filled in when that length is picked; the copy check
	# and the drive rings follow it
	from campy import pico, spikeglx
	from test_session import write_config
	share = tmp_path / "share"
	share.mkdir()
	config = write_config(tmp_path / "c.yaml", {"numCams": 4, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 3600}, pico={"port": "E665485457699D30", "lengths": [
			{"name": "6 days", "seconds": 518400, "copyTo": str(share)},
			{"name": "1 hour", "seconds": 3600}]}, spikeglx={"sdk": FAKE_SDK})
	monkeypatch.setattr(pico.Pico, "Check", lambda self: "COM3: idle")
	monkeypatch.setattr(spikeglx.SpikeGLX, "Check", lambda self: "SpikeGLX: idle")
	monkeypatch.setattr(panel.Panel, "Free", lambda self, folder=None: 4000e9)
	p = panel.Panel(str(config), browser=False)
	lengths = p.Status()["lengths"]
	assert [(l["name"], l["copyTo"]) for l in lengths] == [("6 days", str(share)), ("1 hour", None)]
	assert p.length == 518400 and p.CopyDefault() == str(share)
	assert p.Status()["fields"]["copy_to"] == "" # the config's own (none): what a length without one gives back
	p.length = 3600
	assert p.CopyDefault() == ""
	# A copyTo of the wrong kind of entry is refused, naming the keys
	bad = write_config(tmp_path / "bad.yaml", {"numCams": 1, "videoFolder": str(tmp_path / "data")},
		pico={"port": "X", "lengths": [{"name": "x", "seconds": 60, "copy": "y"}]})
	with pytest.raises(Exception, match="copyTo: <optional>"):
		panel.Panel(str(bad), browser=False)


def test_a_lengths_own_copy_folder_stays_with_that_length(tmp_path, home, monkeypatch):
	# A Start with a length's own copyTo in the box doesn't make it the folder the other lengths start from (a gate
	# test after a 6-day session isn't copied into the 6-day share); a folder typed for that length is kept for it alone
	from campy import copyqueue, pico, spikeglx
	from test_session import write_config
	six, mine, gate = tmp_path / "6day", tmp_path / "mine", tmp_path / "gate"
	for d in (six, mine, gate):
		d.mkdir()
	config = write_config(tmp_path / "c.yaml", {"numCams": 4, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 3600}, pico={"port": "E665485457699D30", "lengths": [
			{"name": "6 days", "seconds": 518400, "copyTo": str(six)},
			{"name": "Gate test", "seconds": 900}]}, spikeglx={"sdk": FAKE_SDK})
	monkeypatch.setattr(pico.Pico, "Check", lambda self: "COM3: idle")
	monkeypatch.setattr(spikeglx.SpikeGLX, "Check", lambda self: "SpikeGLX: idle")
	monkeypatch.setattr(panel.Panel, "Free", lambda self, folder=None: 4000e9)
	p = panel.Panel(str(config), browser=False)

	def start(length, to):
		assert p.Start({"length": length, "copy_to": to}) is None
		p.wanted = None # nothing records here: the next Start can come

	def box(length):
		return p.CopyDefault(length), next(l["copyBox"] for l in p.Status()["lengths"] if l["seconds"] == length)

	start(518400, str(six)) # the 6-day session, its own copyTo unchanged
	assert p.CopyDefault(900) == "" and p.Status()["fields"]["copy_to"] == "" # the gate test: still the config's (none)
	assert box(518400) == (str(six), str(six))
	start(900, str(gate)) # typed for the gate test: the other lengths without a copyTo start from it
	start(518400, str(six))
	assert p.CopyDefault(900) == str(gate) and copyqueue.Remembered(copyqueue.RememberFile(), p.config.path) == str(gate)
	# Typed for the 6-day length: kept for it alone, the gate test's stays
	start(518400, str(mine))
	assert box(518400) == (str(mine), str(mine)) and p.CopyDefault(900) == str(gate)
	assert copyqueue.RememberedLengths(copyqueue.RememberFile(), p.config.path) == {"6 days": str(mine)}
	# ... emptied for it (no copy of 6-day sessions), still for it alone
	start(518400, "")
	assert box(518400) == ("", "") and p.CopyDefault(900) == str(gate)
	# Its own copyTo again: nothing kept for it, the config's copyTo is back in charge
	start(518400, str(six))
	assert box(518400) == (str(six), str(six)) and p.CopyDefault(900) == str(gate)
	assert copyqueue.RememberedLengths(copyqueue.RememberFile(), p.config.path) == {}
	# A length without a copyTo of its own never gets a copyBox
	assert next(l for l in p.Status()["lengths"] if l["seconds"] == 900)["copyBox"] is None


def test_remembering_a_lengths_folder_keeps_the_configs(tmp_path, home):
	from campy import copyqueue
	path, a = copyqueue.RememberFile(), str(tmp_path / "a.yaml")
	copyqueue.Remember(path, a, None, delete=False, length="6 days") # never set: still never set
	assert copyqueue.Remembered(path, a) is None and copyqueue.RememberedLengths(path, a) == {}
	copyqueue.Remember(path, a, r"\\server\gate")
	copyqueue.Remember(path, a, r"\\server\mine", delete=True, length="6 days")
	assert copyqueue.Remembered(path, a) == r"\\server\gate" and copyqueue.RememberedDelete(path, a) is True
	assert copyqueue.RememberedLengths(path, a) == {"6 days": r"\\server\mine"}
	copyqueue.Remember(path, a, r"\\server\other") # the config's folder again: the length's stays
	assert copyqueue.RememberedLengths(path, a) == {"6 days": r"\\server\mine"}
	copyqueue.Remember(path, a, None, length="6 days")
	assert copyqueue.RememberedLengths(path, a) == {} and copyqueue.Remembered(path, a) == r"\\server\other"


def page_copy_box():
	# The page's copy box code (its variables and render's lines for it), runnable with node: render(s) for a status
	from campy import panelpage
	page = panelpage.PAGE
	start = page.index("  // Another length (or experiment) picked: what was typed")
	end = page.index("copyLen = lenKey; }", start) + len("copyLen = lenKey; }")
	lets = page[page.index('let copyLen = "";'):page.index("let boutSig")]
	return """
const els = {copyto: {value: ""}, copydelete: {checked: false}, copydeletenote: {style: {}},
	experiment: {value: "", dataset: {}}, ids: {value: ""}};
const $ = id => els[id]; const document = {activeElement: null}; let refill = false;
""" + lets + "function render(s){ const lengths = s.lengths, L0 = lengths.find(l => l.seconds == s.length);\n" + \
		page[start:end] + "\n}\n"


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="needs node")
def test_the_page_keeps_each_lengths_copy_box(tmp_path):
	# Switching lengths back and forth gives each its folder again: a length's own copyTo, the config's for the others,
	# and what was typed for either, never thrown away by a switch
	script = page_copy_box() + r"""
const lengths = [{seconds: 518400, copyTo: "S6", copyBox: "S6"}, {seconds: 900, copyTo: null, copyBox: null},
	{seconds: 3600, copyTo: null, copyBox: null}];
const st = len => ({config: "c.yaml", length: len, lengths, fields: {copy_to: "CFG", copy_delete: false}});
const out = [];
const see = () => out.push(els.copyto.value);
render(st(518400)); see();                     // opens on 6 days: its own
render(st(900)); see();                        // gate test: the config's
els.copyto.value = "TYPED"; render(st(900)); see(); // typed, a status tick: kept
render(st(518400)); see();                     // 6 days: its own
render(st(900)); see();                        // back: what was typed
render(st(3600)); see();                       // another length without one: the same box, so the same text
els.copyto.value = "SIX"; render(st(3600)); render(st(518400)); see(); // typed for 1 hour, then to 6 days
els.copyto.value = "MINE"; render(st(900)); see(); // typed for 6 days, then to the gate test: the shared one
render(st(518400)); see();                     // 6 days: what was typed for it
document.activeElement = els.copyto; els.copyto.value = "BUSY"; render(st(900)); see(); // typing: left alone
console.log(JSON.stringify(out));
"""
	path = tmp_path / "box.js"
	path.write_text(script)
	got = json.loads(subprocess.run(["node", str(path)], capture_output=True, text=True, check=True).stdout)
	assert got == ["S6", "CFG", "TYPED", "S6", "TYPED", "TYPED", "S6", "SIX", "MINE", "BUSY"]


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="needs node")
def test_the_page_starts_a_length_from_what_was_kept_for_it(tmp_path):
	# A length whose folder was changed at an earlier Start opens with that (copyBox), not its copyTo
	script = page_copy_box() + r"""
const lengths = [{seconds: 518400, copyTo: "S6", copyBox: ""}, {seconds: 900, copyTo: null, copyBox: null}];
const st = len => ({config: "c.yaml", length: len, lengths, fields: {copy_to: "CFG", copy_delete: false}});
const out = [];
render(st(518400)); out.push(els.copyto.value); render(st(900)); out.push(els.copyto.value);
console.log(JSON.stringify(out));
"""
	path = tmp_path / "box.js"
	path.write_text(script)
	got = json.loads(subprocess.run(["node", str(path)], capture_output=True, text=True, check=True).stdout)
	assert got == ["", "CFG"]


def test_the_status_has_the_computers_clock(tmp_path, home, monkeypatch):
	# now: what the page counts its clocks on from between two statuses (the Pico's time from its start)
	p = disk_panel(tmp_path, monkeypatch, 500)
	before = time.time()
	now = p.Status()["now"]
	assert before - 0.01 <= now <= time.time() + 0.01


def page_functions(*names):
	# The page's own functions, by name (each from "function name(" to the line where its braces close), to run in node
	from campy import panelpage
	script = panelpage.PAGE.split("<script>")[1].split("</script>")[0]
	found = []
	for name in names:
		m = re.search(r"^function " + name + r"\(", script, re.M)
		assert m, name
		lines, depth = [], 0
		for line in script[m.start():].splitlines():
			lines.append(line)
			depth += line.count("{") - line.count("}")
			if depth <= 0:
				break
		found.append("\n".join(lines))
	return script, "\n".join(found)


def run_node(code):
	node = shutil.which("node")
	if node is None:
		pytest.skip("no node to run the page's script")
	# node writes UTF-8; Windows would read it in its own code page (a "·" in the page's text then comes back garbled)
	r = subprocess.run([node, "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
	assert r.returncode == 0, r.stderr
	return json.loads(r.stdout)


def test_the_pages_clocks_tick_every_second_between_statuses():
	# The Pico's time is read only every 2 s (devices.STATUS_EVERY_S), and its program writes it once a second: the
	# page counts it from the Pico's start on the computer's clock, so it moves on every second, not by 2 s every 2 s
	script, fns = page_functions("serverNow", "picoTime", "steady", "hms", "mss")
	assert "setInterval(paint, 200)" in script
	out = run_node("""
let T = 1e12; Date.now = () => T;
let clockShown = {key: null, t: -1}, serverOffset = 0;
""" + fns + """
const P = {started: T/1000 - 29.6, alive: true, ends_s: 625, session_s: 28.1}, seen = [];
for(let i = 0; i < 6; i++){ seen.push(hms(Math.floor(steady("pico", picoTime(P))))); T += 1000; }
const ended = picoTime({started: 1, alive: false, session_s: 600, ends_s: 625});
const capped = picoTime({started: T/1000 - 700, alive: true, ends_s: 625});
// Re-synced to a status a little behind: held, not a second back; a real correction (2 s+) is taken
clockShown = {key: "rec", t: 10.4}; const held = steady("rec", 10.2), corrected = steady("rec", 7);
console.log(JSON.stringify({seen, ended, capped, held, corrected, mss: [mss(192), mss(59.9), mss(3725)]}));
""")
	assert out["seen"] == ["0:00:29", "0:00:30", "0:00:31", "0:00:32", "0:00:33", "0:00:34"]
	assert out["ended"] == 600 and out["capped"] == 625
	assert out["held"] == 10.4 and out["corrected"] == 7
	assert out["mss"] == ["3:12", "0:59", "1:02:05"]


def test_the_copys_big_time_left_eases_to_each_new_estimate():
	# The card's corner counts down every second from the copy's eta_s, and moves a third of the way to each new
	# estimate: never back by more than the estimate changed; a new copy or phase starts from its own
	from campy import panelpage
	assert 'id="bgetanum"' in panelpage.PAGE and "followEta(now[0])" in panelpage.PAGE
	_, fns = page_functions("followEta", "etaLeft")
	out = run_node("""
let T = 1e12; Date.now = () => T; let bgEta = null;
""" + fns + """
const j = {folder: "a", phase: "copying", eta_s: 200, done_bytes: 3.4e9, bytes: 7.5e9};
followEta(j); const first = etaLeft(j), pct = bgEta.pct;
T += 1000; followEta(Object.assign({}, j, {eta_s: 199})); const steady1 = etaLeft(j);
T += 1000; followEta(Object.assign({}, j, {eta_s: 228})); const eased = etaLeft(j);
followEta({folder: "a", phase: "checking", eta_s: 400}); const check = etaLeft({folder: "a", phase: "checking"});
followEta({folder: "b", phase: "copying", eta_s: null}); const none = bgEta.end;
followEta(undefined); const gone = bgEta;
console.log(JSON.stringify({first, pct, steady1, eased, check, none, gone}));
""")
	assert out["first"] == 200 and round(out["pct"]) == 45
	assert out["steady1"] == 199 # the same end time: a second less
	assert out["eased"] == pytest.approx(198 + 30 / 3) # the estimate went 30 s up: a third of it now
	assert out["check"] == 400 and out["none"] is None and out["gone"] is None


def test_the_copy_card_shows_the_copys_speed_or_its_stall():
	# The row: "7.2 of 7.7 GB at 110 MB/s, 5:52, …" (the server's recent speed), "… read back at 210 MB/s" while it is
	# checked; stalled: how long nothing was done, and no time left. The corner, under the big numbers: the speed and
	# when it should be done, or "stalled" and for how long, counting on every second
	_, fns = page_functions("copyText", "copyRate", "copyEta", "etaLeft", "speedText", "gb", "dur", "mss", "clockAt",
		"followEta", "paintEta")
	out = run_node("""
let T = 1e12; Date.now = () => T; let bgEta = null, etaHtml = null; const el = {};
function $(id){ return el[id] = el[id] || {}; }
""" + fns + """
const j = {state: "copying", phase: "copying", folder: "f", to: "/share", done_bytes: 7.2e9, bytes: 7.7e9, seconds: 352,
  eta_s: 30, speed: 110.4e6, stalled_s: null};
followEta(j); paintEta(); const row = copyText(j), corner = $("bgetaend").textContent, big = $("bgetanum").textContent;
const slow = copyText(Object.assign({}, j, {speed: 4.26e6})), crawl = copyText(Object.assign({}, j, {speed: 0.5e6}));
const unknown = copyText(Object.assign({}, j, {speed: null}));
const check = copyText({state: "copying", phase: "checking", checked_bytes: 3.1e9, check_bytes: 7.7e9, seconds: 400,
  speed: 210e6, stalled_s: null, eta_s: null});
const st = Object.assign({}, j, {speed: null, eta_s: null, stalled_s: 45});
const stalled = copyText(st); followEta(st); paintEta(); const stallBig = $("bgetanum").textContent, stall1 = $("bgetaend").textContent;
T += 2000; followEta(Object.assign({}, st, {stalled_s: 46})); paintEta(); const stall2 = $("bgetaend").textContent;
console.log(JSON.stringify({row, corner, big, slow, crawl, unknown, check, stalled, stallBig, stall1, stall2}));
""")
	assert out["row"].startswith("copying into /share: 7.2 of 7.7 GB at 110 MB/s, 5:52, under a minute left (done around ")
	assert out["corner"].startswith("110 MB/s · done around ") and out["corner"].endswith(", then checked")
	assert out["big"] == "0:30"
	assert " at 4.3 MB/s, " in out["slow"] and " at 0.50 MB/s, " in out["crawl"]
	assert out["unknown"].startswith("copying into /share: 7.2 of 7.7 GB, 5:52")
	assert out["check"].startswith("checking the copy byte for byte: 3.1 of 7.7 GB read back at 210 MB/s, 6:40")
	assert out["stalled"] == "copying into /share: 7.2 of 7.7 GB, nothing copied for the last 0:45, 5:52" # no time left
	assert out["stallBig"] == "stalled" and out["stall1"] == "nothing copied for 0:45"
	assert out["stall2"] == "nothing copied for 0:47" # counted on from the first status, not back with a poll's delay


def test_the_copy_card_plots_the_speed_since_the_phase_began():
	# A small area under a line in the corner, from 0 to the phase's peak, time across; nothing under two points
	from campy import panelpage
	assert 'id="bgetaplot"' in panelpage.PAGE
	_, fns = page_functions("speedPlot", "speedText", "dur")
	out = run_node(fns + """
const svg = speedPlot([[3, 100e6], [6, 0], [9, 50e6]]);
console.log(JSON.stringify({svg, none: speedPlot([[3, 1e8]]), empty: speedPlot(null)}));
""")
	svg = out["svg"]
	assert svg.startswith("<svg") and "<polyline" in svg and "<polygon" in svg
	line = re.search(r'<polyline points="([^"]+)"', svg).group(1).split()
	assert line == ["0.0,2.0", "150.0,38.0", "300.0,20.0"] # the peak at the top, none at the bottom
	assert "since it began (0:09) · peak 100 MB/s" in svg
	assert out["none"] == "" and out["empty"] == ""


def test_the_pages_text_is_in_rem_and_can_be_made_larger():
	# Sizes in rem, so the browser's own font size and the page's Text size buttons scale every text; none in px, and
	# nothing below 15 px at the browser's default (0.9375rem)
	from campy import panelpage
	page = panelpage.PAGE
	assert not re.search(r"font-size:\s*\d+(\.\d+)?px", page) and not re.search(r"font:\s*\d+px", page)
	sizes = [float(v) for v in re.findall(r"font-size:\s*([\d.]+)rem", page)]
	assert sizes and min(sizes) >= 0.9375
	assert 'id="larger"' in page and 'id="smaller"' in page and "campy-panel-text-size" in page
	assert "font:1.0625rem" in panelpage.OLD_KEY # the page an old tab gets


def test_the_page_draws_a_bout_and_follows_its_settings():
	# Under Start recording: a row for each of the Pico's outputs, drawn from the bout box's diagram; the settings sent
	# after a pause in typing too, so the drawing follows them
	from campy import panelpage
	page = panelpage.PAGE
	assert 'id="boutpicbox"' in page and "boutPicture(B.error ? null : B.diagram)" in page
	assert "el.oninput" in page and "setTimeout(() => setBout(f.key, v), 700)" in page


def test_the_page_draws_each_drive_as_a_pie():
	from campy import panelpage
	page = panelpage.PAGE
	assert 'id="diskpie"' in page and 'id="drives"' in page and "renderDrives(D_)" in page
	assert "<svg" not in page.split("<script>")[0] # drawn from the status, not fixed in the page
	assert "stroke-dasharray" in page and "the rest of the plan (an estimate)" in page


# ------------------------------------------------------------------ one panel for a folder of configs

def configs_folder(tmp_path):
	# A rig's folder of configs: two experiments with a title, one without, one campy-session can't use, a note
	from test_session import write_config
	folder = tmp_path / "configs"
	folder.mkdir()
	data = str(tmp_path / "data")
	write_config(folder / "look.yaml", {"numCams": 2, "videoFolder": data, "recTimeInSec": 300},
		panel={"title": "Look at the cameras", "rig_lock": "auto", "owner": "panel-look"})
	write_config(folder / "live.yaml", {"numCams": 3, "videoFolder": data, "recTimeInSec": 3600},
		panel={"title": "  Live tracking,\n 3 mice "})
	write_config(folder / "old_v02.yml", {"numCams": 4, "videoFolder": data, "recTimeInSec": 60})
	(folder / "broken.yaml").write_text("numCams: 2\npanel: {nonsense: 1}\n")
	(folder / "notes.txt").write_text("not a config")
	return folder


def test_a_folders_configs_titles_and_favourites(tmp_path, home):
	folder = configs_folder(tmp_path)
	t = panel.Types(str(folder))
	assert [c["file"] for c in t.configs] == ["broken.yaml", "live.yaml", "look.yaml", "old_v02.yml"]
	broken, live, look, old = t.configs
	assert broken["error"] and "nonsense" in broken["error"]
	assert (live["title"], live["titled"]) == ("Live tracking, 3 mice", True) # its spaces and line break: one line
	assert (old["title"], old["titled"], old["error"]) == ("old_v02", False, None) # untitled: its file's name
	# Before any star, the configs with a title; the panel opens on the first that can be used
	assert [c["file"] for c in t.Favorites()] == ["live.yaml", "look.yaml"]
	assert t.First() == live["path"]
	assert t.RigLock() == ("auto", "panel-look")
	# Stars, kept for the next panel (a new Types reads them back), in the order they were given
	assert t.Star(old["path"], True) is None and t.Star(live["path"], False) is None
	t2 = panel.Types(str(folder))
	assert [c["file"] for c in t2.Favorites()] == ["look.yaml", "old_v02.yml"]
	assert t2.First() == look["path"]
	t2.Save(last=old["path"])
	assert panel.Types(str(folder)).First() == old["path"]
	# A favourite, or the last pick, that has gone from the folder is passed over
	os.rename(folder / "old_v02.yml", tmp_path / "old_v02.yml")
	t3 = panel.Types(str(folder))
	assert [c["file"] for c in t3.Favorites()] == ["look.yaml"] and t3.First() == look["path"]
	assert t3.Star(str(tmp_path / "old_v02.yml"), True).startswith("No config")
	status = t3.Status(look["path"])
	assert status["chosen"] == look["path"] and [x["favorite"] for x in status["all"]] == [False, False, True]


def test_a_folder_with_nothing_usable(tmp_path, home):
	empty = tmp_path / "empty"
	empty.mkdir()
	with pytest.raises(panel.session.SessionError, match="No config in"):
		panel.Types(str(empty)).First()
	(empty / "bad.yaml").write_text("panel: {nonsense: 1}\n")
	with pytest.raises(panel.session.SessionError, match="can be used: bad.yaml"):
		panel.Types(str(empty)).First()


def test_one_panel_picks_among_a_folders_experiments(tmp_path, home):
	folder = configs_folder(tmp_path)
	p = panel.Panel(str(folder), browser=False)
	assert p.opened == str(folder) and p.config.path == str(folder / "live.yaml")
	assert len(p.health.names) == 3
	status = p.Status()
	assert status["types"]["chosen"] == str(folder / "live.yaml")
	assert [x["title"] for x in status["types"]["favorites"]] == ["Live tracking, 3 mice", "Look at the cameras"]
	# Another experiment: its cameras, its checks; remembered as the folder's last
	assert p.Choose(str(folder / "look.yaml")) is None
	assert p.config.path == str(folder / "look.yaml") and len(p.health.names) == 2
	assert any("2 cameras" in c[1] for c in p.checks)
	assert panel.Types(str(folder)).First() == str(folder / "look.yaml")
	# One that isn't in the folder, or can't be used: refused, and the panel stays as it was
	assert p.Choose(str(tmp_path / "elsewhere.yaml")).startswith("No config")
	assert "can't be used" in p.Choose(str(folder / "broken.yaml"))
	assert p.config.path == str(folder / "look.yaml")
	# Not while a recording starts or runs
	assert p.Start({}) is None
	assert "A recording is running" in p.Choose(str(folder / "old_v02.yml"))
	p.wanted = None
	assert p.Choose(str(folder / "old_v02.yml")) is None and len(p.health.names) == 4
	# A panel opened with one config has no list
	one = panel.Panel(str(folder / "look.yaml"), browser=False)
	assert one.Status()["types"] is None and one.Choose(str(folder / "live.yaml")).startswith("This panel was opened")


def test_a_switch_while_the_panel_is_open_follows_the_new_cameras(tmp_path, home):
	# The health thread of the old config stops; the new config's starts
	folder = configs_folder(tmp_path)
	p = panel.Panel(str(folder), browser=False)
	p.health.Start()
	old = p.health
	try:
		assert p.Choose(str(folder / "look.yaml")) is None
		assert old.done.is_set() and p.health is not old and p.health.thread.is_alive()
	finally:
		p.health.Stop()


def test_the_page_picks_and_stars_over_http(tmp_path, home):
	folder = configs_folder(tmp_path)
	p = panel.Panel(str(folder), browser=False)
	p.port = SERVE_PORT
	p.Serve()
	try:
		url = p.url
		assert call(url, "/type", {"path": str(folder / "look.yaml")}) == (200, {"ok": True})
		assert call(url, "/favorite", {"path": str(folder / "old_v02.yml"), "on": True}) == (200, {"ok": True})
		(folder / "new.yaml").write_text("numCams: 1\nvideoFolder: x\npanel: {title: New}\n")
		assert call(url, "/types-scan", {}) == (200, {"ok": True})
		T = call(url, "/status.json")[1]["types"]
		assert T["chosen"] == str(folder / "look.yaml")
		assert [x["file"] for x in T["favorites"]] == ["live.yaml", "look.yaml", "old_v02.yml"] # stars saved: new's
		# title doesn't star it
		assert "new.yaml" in [x["file"] for x in T["all"]]
		code, said = call(url, "/type", {"path": str(folder / "broken.yaml")})
		assert code == 409 and "can't be used" in said["error"]
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_a_folder_panel_takes_the_rig_lock_when_a_config_asks(tmp_path, home, monkeypatch):
	folder = configs_folder(tmp_path)
	ran = []
	monkeypatch.setattr(panel, "UnderRig", lambda *a: ran.append(a[:3]) or 0)
	monkeypatch.setattr(panel, "Running", lambda: None)
	assert panel.Main([str(folder), "--no-browser"]) == 0
	assert ran == [("auto", "panel-look", "configs")]


def test_the_panel_takes_the_rig_with_ephys_allowed(tmp_path, home, monkeypatch):
	# SpikeGLX started by hand beside the panel (ChronicRecord's OneBox) mustn't keep it waiting for the rig
	rig = tmp_path / "rig.py"
	rig.write_text("")
	calls = []
	monkeypatch.setattr(subprocess, "call", lambda cmd, env=None: calls.append((cmd, env)) or 0)
	# Not in this test's process: SIGINT ignored here would be every later test's child's too (a panel that
	# then can't be stopped with Ctrl-C)
	monkeypatch.setattr(panel, "IgnoreCtrlC", lambda: None)
	monkeypatch.delenv("RIG_JOB", raising=False)
	monkeypatch.setenv("RIG_ALLOW", "trigger")
	assert panel.UnderRig(str(rig), "panel-look", "configs", ["--no-browser"]) == 0
	(cmd, env), = calls
	assert cmd[1:3] == [str(rig), "run"] and env["RIG_ALLOW"] == "ephys,trigger"


@POSIX
def test_a_folder_panel_records_with_the_experiment_picked_on_its_page(tmp_path, home):
	# Opened on one experiment (3 cameras that never take a frame), switched on the page to the emulated cameras'
	# config: its cameras' health and its recording, with no stale reader of the first
	config, clips = emu_session(tmp_path, home, 60, live={"model": "none"}, feed="campy-test-folder")
	folder = tmp_path / "configs"
	folder.mkdir()
	os.rename(config, folder / "emu.yaml")
	from test_session import write_config
	write_config(folder / "first.yaml", {"numCams": 3, "videoFolder": str(tmp_path / "x"), "recTimeInSec": 60},
		panel={"title": "First"})
	proc, lines, url = start_panel(tmp_path, home, folder)
	try:
		status = call(url, "/status.json")[1]
		assert status["types"]["chosen"] == str(folder / "first.yaml") # the only title: the favourite
		assert call(url, "/type", {"path": str(folder / "emu.yaml")}) == (200, {"ok": True})
		assert call(url, "/start", {"experiment": "Folder test"}) == (200, {"ok": True})
		assert call(url, "/type", {"path": str(folder / "first.yaml")})[0] == 409 # not while it records
		status = wait(url, lambda s: s["state"] == "recording" and s["health"].get("feed") and
			all(c["frame"] > 10 for c in s["health"]["cameras"]))
		assert [c["name"] for c in status["health"]["cameras"]] == NAMES
		assert call(url, "/stop", {}) == (200, {"ok": True})
		# A clean stop, on a CI runner busy with 3 other workers, can take more than a minute (the ARM runner's did)
		try:
			status = wait(url, lambda s: s["state"] == "ready" and s["launcher"] and s["launcher"]["state"] == "done",
				timeout=180)
		except AssertionError as e:
			raise AssertionError("{}\nThe panel's output:\n{}".format(e, "".join(lines)[-6000:]))
		assert status["launcher"]["parts"]["acquire"]["exit_code"] == 0
		assert min(recorded(the_folder(clips))) > 10
		# Back to the first, once it has ended; the next panel opens on it
		assert call(url, "/type", {"path": str(folder / "first.yaml")}) == (200, {"ok": True})
		assert panel.Types(str(folder)).First() == str(folder / "first.yaml")
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGINT)
		try:
			proc.wait(timeout=30)
		except subprocess.TimeoutExpired:
			os.killpg(proc.pid, signal.SIGKILL)
	assert proc.returncode == 0, "".join(lines)


def test_a_title_is_only_the_file_that_gives_it(tmp_path, home):
	# A trial built on the daily config with extends: is not a second "Daily" on the list
	from test_session import write_config
	folder = tmp_path / "configs"
	folder.mkdir()
	write_config(folder / "daily.yaml", {"numCams": 2, "videoFolder": str(tmp_path / "d"), "recTimeInSec": 60},
		panel={"title": "Daily"})
	(folder / "trial.yaml").write_text("extends: daily.yaml\nrecTimeInSec: 120\n")
	t = panel.Types(str(folder))
	daily, trial = t.Find(str(folder / "daily.yaml")), t.Find(str(folder / "trial.yaml"))
	assert (daily["title"], daily["titled"]) == ("Daily", True)
	assert (trial["title"], trial["titled"], trial["error"]) == ("trial", False, None)
	assert [c["file"] for c in t.Favorites()] == ["daily.yaml"]
	# Its own title makes it one
	(folder / "trial.yaml").write_text("extends: daily.yaml\nrecTimeInSec: 120\npanel: {title: Trial}\n")
	t.Scan()
	assert [c["title"] for c in t.Favorites()] == ["Daily", "Trial"]


# ------------------------------------------------------------------ the trigger board, before Start

def test_trigger_check(monkeypatch):
	# The Arduino campy starts must be plugged in: without it campy-acquire stopped 2 s into every recording
	arduino = {"startArduino": True, "triggerController": "arduino", "serialPort": "COM9", "cameraTrigger": "Line3"}
	monkeypatch.setattr(panel.sys, "platform", "win32")
	level, text = panel.TriggerCheck(arduino, None, ports=lambda: ["COM1", "COM3", "COM12"])
	assert level == "block" and "the Arduino campy starts (startArduino) is on COM9 (serialPort), and there is no COM9 " \
		"on this computer (its serial ports: COM1, COM3, COM12)" in text
	assert panel.TriggerCheck(arduino, None, ports=lambda: ["com9"]) == ("ok", "Trigger: the Arduino on COM9")
	assert panel.TriggerCheck(arduino, None, ports=lambda: None) is None # ports can't be listed: say nothing
	assert panel.TriggerCheck(dict(arduino, triggerController="None"), None, ports=lambda: []) is None
	# A Pico rig: the config must start the Pico (its pico: section), unless no camera is triggered
	pico = {"startArduino": False, "triggerController": "pico", "cameraTrigger": ["Line3", "Line3"]}
	level, text = panel.TriggerCheck(pico, None, ports=lambda: [])
	assert level == "block" and "no pico: section to start it" in text
	assert panel.TriggerCheck(pico, object(), ports=lambda: []) == ("ok", "Trigger: the Pico")
	assert panel.TriggerCheck(dict(pico, cameraTrigger="None"), None, ports=lambda: []) is None
	# With an operant box beside it (box:, its board counting the Pico's pulses on D10): still the Pico's
	assert panel.TriggerCheck(pico, object(), ports=lambda: [], box={"task": "t.yaml"}) == ("ok", "Trigger: the Pico")
	# A rig whose operant box's board pulses the cameras: the config must run the box (its box: section)
	boxrig = {"startArduino": False, "triggerController": "box", "cameraTrigger": "Line3"}
	level, text = panel.TriggerCheck(boxrig, None, ports=lambda: [])
	assert level == "block" and "no box: section to run it" in text
	assert panel.TriggerCheck(boxrig, None, ports=lambda: [], box={"task": "t.yaml"}) == ("ok",
		"Trigger: the operant box's board (campy-box)")
	# An external trigger on a rig that names no board (startArduino False): as before, no line
	assert panel.TriggerCheck({"startArduino": False, "cameraTrigger": "Line3"}, None, ports=lambda: []) is None


def test_the_panel_says_a_camera_unplugged_and_shows_the_others(monkeypatch):
	# One camera's feed ends while the others record on: its thumbnail's health says CAMERA LOST, the others' go on
	from campy import livefeed
	from test_livefeed import name
	monkeypatch.setattr(panel, "LOST_AFTER_S", 0.0)
	prefix = name()
	writers = [livefeed.RingWriter(livefeed.RingName(prefix, c), (8, 8), np.uint8, frameRate=30.0,
		cameraName="Camera{}".format(c)) for c in range(3)]
	health = panel.Health(prefix, 3)
	try:
		for n in range(1, 6):
			for w in writers:
				w.Write(np.zeros((8, 8), np.uint8), n, 1000 * n)
		health.Step()
		writers[1].Close()
		for n in range(6, 11):
			for c in (0, 2):
				writers[c].Write(np.zeros((8, 8), np.uint8), n, 1000 * n)
		health.Step()
		snap = health.snapshot
		assert snap["feed"] and not snap["ended"]
		assert [c["frame"] for c in snap["cameras"]] == [10, 5, 10]
		assert snap["cameras"][1]["problems"] == ["CAMERA LOST"] and "CAMERA LOST" not in snap["cameras"][0]["problems"]
		assert snap["cameras"][1]["sentences"][0].startswith("Camera1: camera lost, its live feed ended at its frame 5")
		writers[0].Close()
		writers[2].Close()
		health.Step()
		assert health.snapshot["ended"] and health.readers is None
	finally:
		for w in writers:
			w.Close()
		health.Detach()


# ------------------------------------------------------------------ the Ephys section (campy/ephyslive.py)

def test_the_ephys_section_reads_spikeglx_in_a_process_of_its_own(tmp_path, monkeypatch):
	# The page opens the section: the panel starts campy-ephys serve, which reads the stand-in SpikeGLX (a run going,
	# a probe of 32 channels) with read-only calls; the page's requests go through the panel with the page's key, and
	# on to the process with its own. Closing the section ends the process, and so does a page that stops asking
	from test_ephyslive import FakeState, Synthetic
	data, geometry, truth = Synthetic(seconds=2.0, n=32)
	# Camera pulses on the OneBox (spikeglx.stream [1, 0]), a bout of 120 (2 s) every 10 s from the run's 3rd second;
	# the Pico's status says 1,200 so far: the frames are numbered from 1,200 at the first bout the reading sees start
	state = FakeState(tmp_path, data, t_run=time.time(), camera={"fps": 60, "bit": 2, "bouts": [[3 + 10 * b, 120]
		for b in range(6)]})
	monkeypatch.setenv("FAKE_SGLX_STATE", str(state))
	monkeypatch.setattr(panel, "EPHYS_IDLE_S", 3)
	pico_status = tmp_path / "status.json"
	pico_status.write_text(json.dumps({"pulses": 1200, "bout": 3}))
	p, calls = stub_panel(SERVE_PORT + 60)
	p.ephys = panel.EphysView({"sdk": FAKE_SDK, "host": "127.0.0.1", "port": 4142, "stream": [1, 0]}, str(pico_status))
	key = "?t=" + p.token
	post = lambda path, body: raw(p, "POST", path + key, {"Content-Type": "application/json"}, json.dumps(body))
	try:
		code, said = raw(p, "GET", "/ephys.json" + key)
		assert code == 200 and said["open"] is False and said["status"]["open"] is False
		assert raw(p, "GET", "/ephys.json?t=wrong")[0] == 403
		assert post("/ephys", {"open": True})[0] == 200
		deadline, said = time.monotonic() + 60, {}
		while time.monotonic() < deadline:
			code, said = raw(p, "GET", "/ephys.json" + key + "&stream=1&snippets=0")
			if code == 200 and said.get("live") and said["live"]["spikes"]["sample"] and said.get("stream"):
				break
			time.sleep(0.3)
		assert said["status"]["open"] and said["health"]["reading"], said
		assert len(said["stream"]["x"]) == 32 and said["stream"]["threshold"] == [4.5] * 32
		assert said["live"]["scope"]["channels"] and len(said["live"]["rates"]["channel"]) == 32
		# Each spike's camera frame: numbered from the Pico's count once a bout's start is seen
		deadline = time.monotonic() + 30
		while time.monotonic() < deadline:
			code, said = raw(p, "GET", "/ephys.json" + key)
			if (said["health"].get("camera") or {}).get("known"):
				break
			time.sleep(0.3)
		assert said["health"]["camera"]["state"].startswith("counting camera pulses") and said["health"]["camera"]["known"]
		assert 1200 <= said["health"]["camera"]["frame"] < 1320 and said["health"]["camera"]["bout"] == 3
		code, said = raw(p, "GET", "/ephys.json" + key)
		numbered = [f for f in said["live"]["camera"]["frame"] if f >= 0]
		assert numbered and min(numbered) >= 1200 and all(f == -1 or f >= 1200 for f in said["live"]["camera"]["frame"])
		# The page's scope and threshold, on to the process
		assert post("/ephys-scope", {"channels": [3, 4, 5, 6]}) == (200, {"ok": True})
		assert post("/ephys-threshold", {"k": 6, "channel": 3}) == (200, {"ok": True})
		code, said = post("/ephys-threshold", {"k": 50})
		assert code == 409 and "2 to 20" in said["error"]
		time.sleep(0.5)
		code, said = raw(p, "GET", "/ephys.json" + key + "&stream=1")
		assert said["live"]["scope"]["channels"] == [3, 4, 5, 6] and said["stream"]["threshold"][3] == 6.0
		# Closing the section ends the process
		child = p.ephys.child
		assert post("/ephys", {"open": False})[0] == 200
		assert child.poll() is not None and p.ephys.Status()["open"] is False
		# Only reads: nothing set, started or stopped in SpikeGLX. Read once the process has ended: the stand-in
		# rewrites its state at every read, and Windows can't open a file while it's being replaced (GitHub's Windows
		# runner, 18 November)
		assert set(json.loads(state.read_text())["calls"]) == {"fetch"}
		# A page that stops asking (its tab closed): the process ends by itself
		post("/ephys", {"open": True})
		deadline = time.monotonic() + 60
		while not p.ephys.Running() and time.monotonic() < deadline:
			time.sleep(0.2)
		child = p.ephys.child
		# Ended by itself, and cleanly: what it said comes with a failure (a crash's traceback of every thread, from
		# faulthandler; it aborted once on GitHub's Linux runner, 29 November, with nothing to say why)
		assert child.wait(timeout=30) == 0, p.ephys.Output()
		assert "nothing asked for 3 s: ending." in p.ephys.Output()[-1], p.ephys.Output()
	finally:
		p.ephys.Shutdown()
		p.server.shutdown()
		p.server.server_close()


def test_spikeglx_match_starts_the_reader_matching_with_the_templates(tmp_path):
	# spikeglx.match: campy-ephys serve gets --match with the templates, and only with them; off by default
	from campy import spikeglx as sglx
	templates = tmp_path / "templates.npz"
	templates.write_bytes(b"")
	base = {"sdk": FAKE_SDK, "host": "127.0.0.1", "port": 4142, "stream": [1, 0], "templates": str(templates)}

	def Command(**given):
		view = panel.EphysView(session.Section("spikeglx", dict(base, **given), sglx.KEYS))
		try:
			cmd = view.Command()
			return cmd[cmd.index("--templates") + 1:cmd.index("--obx-ip")] if "--templates" in cmd else None, \
				list(view.log)
		finally:
			view.Shutdown()

	assert Command() == ([str(templates)], [])
	split = ["--split", "threads"] # a multi-shank probe's shanks side by side, by default
	assert Command(match="learned") == ([str(templates), "--match", "learned"] + split, [])
	assert Command(match=" Learned ") == ([str(templates), "--match", "learned"] + split, [])
	assert Command(match=8) == ([str(templates), "--match", "8"] + split, [])
	assert Command(match=8.5) == ([str(templates), "--match", "8.5"] + split, [])
	assert Command(match="9") == ([str(templates), "--match", "9"] + split, [])
	for off in ("", 0, "0", "off"):
		assert Command(match=off) == ([str(templates)], [])
	# No templates: nothing to match, and the panel says so
	cmd, log = Command(match="learned", templates="")
	assert cmd is None and log == ["spikeglx.match: no templates to match (spikeglx.templates): threshold crossings only"]
	# A value it can't use stops the config at the start, with what it takes (YAML's off is False: not a match)
	for bad in ("fast", -1, float("nan"), float("inf")):
		with pytest.raises(sglx.SpikeGLXError, match="spikeglx.match: \"learned\""):
			sglx.SpikeGLX(session.Section("spikeglx", dict(base, match=bad), sglx.KEYS))
	with pytest.raises(session.SessionError, match="spikeglx.match: False is not text or a whole number or a number"):
		session.Section("spikeglx", dict(base, match=False), sglx.KEYS)


def test_spikeglx_split_says_how_the_reader_matches_a_multi_shank_probe(tmp_path):
	# spikeglx.split: campy-ephys serve gets --split with --match ("threads" by default: a multi-shank probe's shanks
	# side by side); a value it can't use stops the config at the start, with what it takes
	from campy import spikeglx as sglx
	templates = tmp_path / "templates.npz"
	templates.write_bytes(b"")
	base = {"sdk": FAKE_SDK, "host": "127.0.0.1", "port": 4142, "stream": [1, 0], "templates": str(templates)}

	def Command(**given):
		view = panel.EphysView(session.Section("spikeglx", dict(base, **given), sglx.KEYS))
		try:
			cmd = view.Command()
			return cmd[cmd.index("--templates") + 1:cmd.index("--obx-ip")], list(view.log)
		finally:
			view.Shutdown()

	for given, want in ((None, "threads"), ("", "threads"), ("threads", "threads"), ("serial", "serial"),
			(" Whole ", "whole")):
		extra = {} if given is None else {"split": given}
		assert Command(match="learned", **extra) == ([str(templates), "--match", "learned", "--split", want], [])
	assert Command(split="serial") == ([str(templates)], []) # nothing to split without matching
	for bad in ("shanks", "parallel"):
		with pytest.raises(sglx.SpikeGLXError, match="spikeglx.split: \"threads\""):
			sglx.SpikeGLX(session.Section("spikeglx", dict(base, match="learned", split=bad), sglx.KEYS))
	with pytest.raises(session.SessionError, match="spikeglx.split: 2 is not text"):
		session.Section("spikeglx", dict(base, split=2), sglx.KEYS)


@pytest.mark.parametrize("devices, card", [(None, True), ("(20,1,1)(20,obx)", True), ("(20,1,1)", True),
	("(20,obx)", False), ("(20,obx)(21,obx)", False), ("(0,nidq)", True)])
def test_the_live_ephys_card_only_for_an_experiment_that_records_a_probe(tmp_path, home, monkeypatch, devices, card):
	# A config whose spikeglx.devices names only OneBoxes (fiber photometry without a probe, chronic_photometry.yaml)
	# has no Live ephys card: there is no probe for it to read. With a probe named, no devices given (SpikeGLX's own
	# saved settings) or devices campy leaves to SpikeGLX (an NI-DAQ), it has the card as before
	from campy import spikeglx
	from test_session import write_config
	section = dict({"sdk": FAKE_SDK}, **({"devices": devices} if devices else {}))
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 30, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, spikeglx=section)
	monkeypatch.setattr(spikeglx.SpikeGLX, "Check", lambda self: "SpikeGLX: idle, TTL trigger")
	p = panel.Panel(str(config), browser=False)
	try:
		assert (p.ephys is not None) is card
		assert spikeglx.RecordsProbe(section) is card
	finally:
		if p.ephys is not None:
			p.ephys.Shutdown()


def test_the_photometry_only_experiment_has_no_live_ephys_card():
	# ChronicRecord's own photometry-only config, as campy ships it
	import yaml
	from campy import spikeglx
	with open(os.path.join(REPO, "chronicrecord", "chronic_photometry.yaml")) as f:
		assert spikeglx.RecordsProbe(yaml.safe_load(f)["spikeglx"]) is False
	with open(os.path.join(REPO, "chronicrecord", "chronic_session.yaml")) as f:
		assert spikeglx.RecordsProbe(yaml.safe_load(f)["spikeglx"]) is True


def test_the_ephys_reader_runs_with_one_math_thread(monkeypatch):
	# campy-ephys serve's math library at one thread (several cores each slowed the matcher, and several probes fell
	# behind); the panel's own environment, and so campy-live's, is left as it is
	monkeypatch.setenv("OPENBLAS_NUM_THREADS", "8")
	monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
	view = panel.EphysView({"sdk": FAKE_SDK, "host": "127.0.0.1", "port": 4142, "stream": [1, 0]})
	try:
		env = view.ChildEnv()
		for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
				"NUMEXPR_NUM_THREADS"):
			assert env[name] == "1", name
		assert env["CAMPY_EPHYS_KEY"] == view.key and env["PYTHONPATH"].split(os.pathsep)[0] == REPO
		assert os.environ["OPENBLAS_NUM_THREADS"] == "8" and "OMP_NUM_THREADS" not in os.environ
	finally:
		view.Shutdown()


def test_with_video_off_the_ephys_card_counts_no_camera_frames(tmp_path):
	# The panel's Video switch off: no camera pulses on the OneBox, so the card is started without --obx-ip (no
	# CameraFrames, whose frames would all be -1); back on, with it again
	view = panel.EphysView({"sdk": FAKE_SDK, "host": "127.0.0.1", "port": 4142, "stream": [1, 0]}, str(tmp_path / "s.json"))
	try:
		assert "--obx-ip" in view.Command() and "--pico-status" in view.Command()
		view.Frames(False)
		assert view.frames is False and "--obx-ip" not in view.Command() and "--pico-status" not in view.Command()
		view.Frames(True)
		assert "--obx-ip" in view.Command()
	finally:
		view.Shutdown()


def test_no_ephys_section_without_spikeglx():
	p, calls = stub_panel(SERVE_PORT + 61)
	p.ephys = None
	try:
		key = "?t=" + p.token
		assert raw(p, "GET", "/ephys.json" + key)[0] == 404
		assert raw(p, "POST", "/ephys" + key, {"Content-Type": "application/json"}, "{}")[0] == 404
	finally:
		p.server.shutdown()
		p.server.server_close()
