"""
Whether a newer campy is out (campy/update.py): asked of a server of the test's own that answers as GitHub does, never of
GitHub; what the panel's page and campy-acquire say of it, and when they keep quiet.
"""

import http.server
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time

import pytest

from campy import manifest, update
from test_panel import call, page_functions, run_node, start_panel, wait
from test_session import emu_session, home, the_folder # noqa: F401 (home: a fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY, HOUR = 24 * 3600, 3600


@pytest.fixture(autouse=True)
def asking(home, monkeypatch): # noqa: F811
	# The check on, as a user has it (conftest.py has it off for every other test), in a ~/.campy of the test's own
	monkeypatch.delenv(update.OFF_ENV)


class GitHub:
	"""
	A server that answers as github.com does at /olinesn/campy/releases/latest: a redirect to the newest release's page.
	says: {path: (code, Location or None)}. asked: every request, (method, path, headers).
	"""

	def __init__(self, tag="v99.1.0", **says):
		self.tag, self.says, self.asked = tag, says, []
		github = self

		class Handler(http.server.BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def do_HEAD(self):
				github.asked.append((self.command, self.path, dict(self.headers)))
				code, where = github.says.get(self.path, (302, "{}/olinesn/campy/releases/tag/{}".format(github.home, github.tag)))
				self.send_response(code)
				if where is not None:
					self.send_header("Location", where)
				self.end_headers()

			do_GET = do_POST = do_HEAD
		self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self.home = "http://127.0.0.1:{}".format(self.server.server_address[1])
		self.latest = self.home + "/olinesn/campy/releases/latest"
		threading.Thread(target=self.server.serve_forever, daemon=True).start()

	def Close(self):
		self.server.shutdown()
		self.server.server_close()


@pytest.fixture
def github(monkeypatch):
	monkeypatch.setenv("NO_PROXY", "127.0.0.1")
	g = GitHub()
	monkeypatch.setattr(update, "LATEST", g.latest)
	yield g
	g.Close()


def installed(monkeypatch, version):
	monkeypatch.setattr(manifest, "SetupVersion", lambda root: version)


def known():
	with open(update.File(), encoding="utf-8") as f:
		return json.load(f)


# ------------------------------------------------------------------ asking

def test_the_newest_release_is_read_from_githubs_redirect_and_nothing_is_sent(github):
	assert update.Newest() == "99.1.0"
	(method, path, headers), = github.asked # one request: the release's page isn't fetched
	assert (method, path) == ("HEAD", "/olinesn/campy/releases/latest")
	assert headers.pop("User-Agent") == "campy-update-check"
	# Nothing else that could say who asks, or which campy: only what every HTTP request has
	assert {k.lower() for k in headers} <= {"host", "accept-encoding", "connection"}, headers


def test_the_real_address_is_githubs_own():
	assert update.LATEST == "https://github.com/olinesn/campy/releases/latest"
	assert update.ReleasePage("2.15.0") == "https://github.com/olinesn/campy/releases/tag/v2.15.0"


def test_a_renamed_repository_is_followed(github):
	github.says["/olinesn/campy/releases/latest"] = (301, "/somewhere/else/releases/latest")
	assert update.Newest() == "99.1.0" and len(github.asked) == 2


@pytest.mark.parametrize("answer, said", [
	((302, "/olinesn/campy/releases/tag/v99.1.0rc1"), "isn't a version"), # a pre-release
	((302, "/olinesn/campy/releases/tag/v99.1.0%22%3E%3Cscript%3E"), "isn't a version"),
	((302, "/olinesn/campy/releases/tag/nightly"), "isn't a version"),
	((302, "/olinesn/campy/releases/tag/v\u0669.1.0".encode().decode("latin-1")), "isn't a version"), # an Arabic digit
	((302, "http://sign-in.example/?next=/releases/tag/v99.1.0"), "sign-in page"), # a guest network's page
	((302, "/olinesn/campy/releases/latest"), "more than 4 times"), # round and round
	((200, None), "named no release"),
	((404, None), "answered 404"),
	((429, None), "answered 429"), # asked too often
	((503, None), "answered 503"),
])
def test_an_answer_that_names_no_release_is_said_never_taken(github, answer, said):
	github.says["/olinesn/campy/releases/latest"] = answer
	with pytest.raises(update.CheckError, match=re.escape(said)):
		update.Newest()


def test_no_internet_is_an_answer_too(github, monkeypatch):
	github.Close()
	with pytest.raises(update.CheckError, match="could not be reached"):
		update.Newest()
	monkeypatch.setattr(update, "LATEST", "https://no-such-host.invalid/releases/latest")
	with pytest.raises(update.CheckError, match="could not be reached"):
		update.Newest()


# ------------------------------------------------------------------ who is told

@pytest.mark.parametrize("latest, have, told", [
	("2.15.0", "2.14.0", True),
	("2.14.0", "2.14.0", False),
	("2.14.0", "2.15.0", False), # dev, after the version's pull request and before the release
	("2.10.0", "2.9.1", True), # not as text
	("2.15.0", "2.15.0rc1", True), # its release is out
	("2.14.0", "2.15.0rc1", False), # a pre-release isn't behind the release before it
	("2.14.1", "2.14", True),
	("2.15.0rc1", "2.14.0", False), # nobody is told of a pre-release
	("2.15.0", None, False), # a version that can't be told is never called old
	("2.15.0", "2.14.0+lab3", False), # nor one of somebody's own making
	(None, "2.14.0", False),
	(["2.15.0"], "2.14.0", False),
])
def test_who_is_told_of_which_release(latest, have, told):
	assert update.ToTell({"latest": latest}, have) == (latest if told else None)


def test_a_skipped_version_is_not_said_again_and_the_next_one_is():
	assert update.ToTell({"latest": "2.15.0", "skip": "2.15.0"}, "2.14.0") is None
	assert update.ToTell({"latest": "2.15.1", "skip": "2.15.0"}, "2.14.0") == "2.15.1"
	assert update.ToTell({"latest": "2.15.0", "alerts": False}, "2.14.0") is None


# ------------------------------------------------------------------ how often the panel asks (a clock of the test's own)

class Clock:
	def __init__(self):
		self.t = 1.8e9

	def __call__(self):
		return self.t


def test_the_panel_asks_once_a_day_and_says_what_it_heard(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	clock = Clock()
	watch = update.Watch(now=clock)
	watch.Step()
	assert watch.notice == {"latest": "99.1.0", "text": "This computer has 2.14.0.", "how": update.HOW,
		"url": "https://github.com/olinesn/campy/releases/tag/v99.1.0"}
	for _ in range(24 * 60 - 1): # looked at once a minute for a day
		clock.t += 60
		watch.Step()
	assert len(github.asked) == 1
	# A panel opened again knows it at once, and asks nothing
	again = update.Watch(now=clock)
	again.Look()
	assert again.notice == watch.notice
	again.Step()
	assert len(github.asked) == 1
	github.tag = "v99.2.0"
	clock.t += 60
	again.Step()
	assert len(github.asked) == 2 and again.notice["latest"] == "99.2.0"


def test_no_answer_is_not_said_and_is_asked_again_an_hour_later(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	github.says["/olinesn/campy/releases/latest"] = (503, None)
	clock = Clock()
	watch = update.Watch(now=clock)
	for _ in range(60):
		watch.Step()
		assert watch.notice is None
		clock.t += 59
	assert len(github.asked) == 1
	assert update.Watch(now=clock).Step() is None and len(github.asked) == 1 # nor another panel, within the hour
	clock.t += 60
	github.says.clear()
	watch.Step()
	assert len(github.asked) == 2 and watch.notice["latest"] == "99.1.0"
	# And a day later, no answer: what was known stays said
	github.says["/olinesn/campy/releases/latest"] = (503, None)
	clock.t += DAY
	watch.Step()
	assert len(github.asked) == 3 and watch.notice["latest"] == "99.1.0"


def test_nothing_is_asked_while_the_panel_records(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	records = [True]
	watch = update.Watch(busy=lambda: records[0], now=Clock())
	watch.Step()
	assert github.asked == [] and watch.notice is None
	records[0] = False
	watch.Step()
	assert len(github.asked) == 1 and watch.notice is not None


def test_a_clock_set_back_does_not_keep_the_panel_from_asking(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	clock = Clock()
	update.Watch(now=clock).Step()
	clock.t -= 400 * DAY
	update.Watch(now=clock).Step()
	assert len(github.asked) == 2


def test_an_updates_file_that_cant_be_written_or_read(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	def cannot(**change):
		raise PermissionError("read-only")
	clock = Clock()
	watch = update.Watch(now=clock)
	with monkeypatch.context() as m:
		m.setattr(update, "Save", cannot)
		for _ in range(59):
			watch.Step()
			clock.t += 60
	assert len(github.asked) == 1 # not once a minute
	os.makedirs(os.path.dirname(update.File()), exist_ok=True)
	for text in ("", "not json", "[1]", '{"checked": "yesterday", "tried": null, "latest": 5}'):
		with open(update.File(), "w") as f:
			f.write(text)
		assert update.Due(update.Load(), clock.t) and update.ToTell(update.Load(), "2.14.0") is None


def test_updated_by_hand_while_the_panel_is_open_the_notice_goes(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	watch = update.Watch(now=Clock())
	watch.Step()
	assert watch.notice is not None
	installed(monkeypatch, "99.1.0")
	watch.Step()
	assert watch.notice is None


def test_a_copy_that_isnt_simply_a_release_is_named_as_it_is(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	watch = update.Watch(runs="v2.14.0 +30 \u00b7 dev \u00b7 7bf012ec", now=Clock())
	watch.Step()
	assert watch.notice["text"] == "This computer has v2.14.0 +30 \u00b7 dev \u00b7 7bf012ec."


def test_switched_off_nothing_is_asked_or_said(github, monkeypatch, capsys):
	installed(monkeypatch, "2.14.0")
	watch = update.Watch(now=Clock())
	watch.Step()
	assert watch.notice is not None and len(github.asked) == 1
	assert update.Main(["--alerts", "off"]) == 0
	assert known()["alerts"] is False and known()["latest"] == "99.1.0" # the rest is kept
	clock = Clock()
	clock.t += 10 * DAY
	watch.now = clock
	watch.Step() # a panel already open too
	assert watch.notice is None and len(github.asked) == 1 and update.Known() is None
	assert update.Main(["--alerts", "on"]) == 0
	watch.Step()
	assert watch.notice is not None and len(github.asked) == 2
	assert watch.Skip() is None and watch.notice is None and update.Known() is None
	assert update.Main(["--alerts", "on"]) == 0 # and a skipped version is said again
	watch.Step()
	assert watch.notice is not None and update.Known() is not None and len(github.asked) == 2
	monkeypatch.setenv(update.OFF_ENV, "off") # for a whole computer, by its environment
	clock.t += 10 * DAY
	watch.Step()
	assert watch.notice is None and len(github.asked) == 2 and update.Known() is None


def test_the_thread_ends_with_the_panel(github, monkeypatch):
	installed(monkeypatch, "2.14.0")
	monkeypatch.setattr(update, "FIRST_S", 0)
	watch = update.Watch().Start()
	t0 = time.monotonic()
	while watch.notice is None and time.monotonic() - t0 < 30:
		time.sleep(0.01)
	assert watch.notice["latest"] == "99.1.0"
	watch.Stop()
	watch.thread.join(30)
	assert not watch.thread.is_alive()


# ------------------------------------------------------------------ campy-update

@pytest.mark.parametrize("have, code, said", [
	("2.14.0", update.NEWER, "campy 99.1.0 is out; this computer has 2.14.0."),
	("99.1.0", 0, "campy 99.1.0 is the newest release."),
	("99.2.0rc1", 0, "is newer than the newest release, 99.1.0"),
	(None, 0, "Which one this computer has could not be told"),
])
def test_check_says_and_its_exit_code_too(github, monkeypatch, capsys, have, code, said):
	installed(monkeypatch, have)
	monkeypatch.setattr(manifest, "PackageVersion", lambda name: None)
	assert update.Main(["--check"]) == code
	out = capsys.readouterr().out
	assert said in out and ("releases/tag/v99.1.0" in out) == (code == update.NEWER)
	assert known()["latest"] == "99.1.0" # campy-acquire and the panel know it from now on


def test_check_says_why_when_it_cant_tell(github, monkeypatch, capsys):
	installed(monkeypatch, "2.14.0")
	github.says["/olinesn/campy/releases/latest"] = (429, None)
	assert update.Main(["--check"]) == update.NO_ANSWER
	assert "could not be told: GitHub answered 429" in capsys.readouterr().out


def test_check_asks_though_the_notices_are_off(github, monkeypatch, capsys):
	installed(monkeypatch, "2.14.0")
	assert update.Main(["--check", "--alerts", "off"]) == update.NEWER
	out = capsys.readouterr().out
	assert "campy 99.1.0 is out" in out and "don't say when a newer one is out" in out


def test_check_says_when_a_git_pull_wasnt_followed_by_an_install(github, monkeypatch, capsys, tmp_path):
	# What pip leaves for pip install -e <folder>: the version it installed, and where from
	from importlib import metadata
	site = tmp_path / "campy-2.13.1.dist-info"
	site.mkdir()
	(site / "METADATA").write_text("Metadata-Version: 2.1\nName: campy\nVersion: 2.13.1\n")
	where = site / "direct_url.json"
	monkeypatch.setattr(metadata, "distribution", lambda name: metadata.PathDistribution(site))
	installed(monkeypatch, "2.14.0")
	where.write_text(json.dumps({"dir_info": {"editable": True}, "url": pathlib.Path(REPO).as_uri()}))
	update.Main(["--check"])
	said = capsys.readouterr().out
	assert "last installed as campy 2.13.1, and its folder now holds 2.14.0" in said and "pip install -e . in" in said
	# Not when it is up to date, runs another folder's campy, or was installed as a package
	installed(monkeypatch, "2.13.1")
	assert update.NotFinished() is None
	installed(monkeypatch, "2.14.0")
	for url in (tmp_path.as_uri(), "https://example.org/campy.whl", (tmp_path / "gone").as_uri()):
		where.write_text(json.dumps({"url": url}))
		assert update.NotFinished() is None, url
	where.write_text("not json")
	assert update.NotFinished() is None
	where.unlink()
	assert update.NotFinished() is None


@pytest.mark.parametrize("url", [update.HOW, update.HELP])
def test_the_page_a_message_sends_people_to_has_that_heading(url):
	assert url.startswith(update.REPO + "/blob/dev/")
	path, anchor = url.split("/blob/dev/")[1].split("#")
	with open(os.path.join(REPO, *path.split("/")), encoding="utf-8") as f:
		headings = [re.sub(r"[^\w -]", "", h).strip().lower().replace(" ", "-") for h in re.findall(r"^#+ (.+)$", f.read(), re.M)]
	assert anchor in headings


# ------------------------------------------------------------------ the page

def test_the_page_says_it_only_while_nothing_records():
	script, fns = page_functions("inUse", "renderNewer", "formShown")
	assert 'renderNewer(s.update, st, s.orphan || !$("left").hidden || s.update_page || s.updated, s.versions || [])' in script
	assert script.index("renderDevices(s, st);") < script.index("renderNewer(s.update") # which sets "left"
	out = run_node("""
const E = {}; const $ = id => E[id] = E[id] || {hidden: false};
""" + fns + """
const U = {latest: "2.15.0", text: "This computer has 2.14.0.", url: "https://x/v2.15.0", how: "https://x/how"}, shown = {};
const V = [{version: "2.14.0", now: true}];
for(const st of ["ready","done","failed","starting","checking","recording","stopping","post","finishing"]){ renderNewer(U, st, false, V); shown[st] = !E.newer.hidden; }
renderNewer(U, "ready", false, V); const said = [E.newertitle.textContent, E.newertext.textContent, E.newerwhat.href, E.newerhow.href];
renderNewer(null, "ready", false, V); shown.none = !E.newer.hidden;
renderNewer(U, "ready", {folder: "x"}, V); shown.orphan = !E.newer.hidden; // an earlier panel's recording still runs
console.log(JSON.stringify({shown, said}));""")
	assert {k for k, v in out["shown"].items() if v} == {"ready", "done", "failed"}
	assert out["said"] == ["campy 2.15.0 is out", "This computer has 2.14.0. Installing 2.15.0 leaves 2.14.0 as it is: both stay on this computer, and you can switch "
		"between them at any time.", "https://x/v2.15.0", "https://x/how"]


def test_the_pages_links_dont_give_its_key_away():
	# The page's address holds its key: a link out of it sends no address along
	from campy import panelpage
	for name in ("newerwhat", "newerhow"):
		tag, = re.findall(r'<a id="{}"[^>]*>'.format(name), panelpage.PAGE)
		assert "noreferrer" in tag and "noopener" in tag


def test_a_panel_shows_what_campy_update_heard_and_skips_it(tmp_path, home, github, monkeypatch): # noqa: F811
	# updates.json written by campy-update itself, read by a panel of its own process, over HTTP
	with monkeypatch.context() as m:
		installed(m, "2.14.0")
		assert update.Main(["--check"]) == update.NEWER
	config, clips = emu_session(tmp_path, home, 5)
	proc, lines, url = start_panel(tmp_path, home, config, env={update.OFF_ENV: ""})
	try:
		status = wait(url, lambda s: s["update"])
		assert status["state"] == "ready" and status["update"]["latest"] == "99.1.0"
		assert manifest.SetupVersion(REPO) in status["update"]["text"]
		# The page sends no version: whatever it sends, what the panel says is what is skipped
		assert call(url, "/update-skip", {"latest": "1.0.0"}) == (200, {"ok": True})
		assert call(url, "/status.json")[1]["update"] is None and known()["skip"] == "99.1.0"
		assert call(url, "/update-skip", {}) == (200, {"ok": True}) # pressed twice
		assert call(url, "/close", {}) == (200, {"ok": True})
		assert proc.wait(timeout=60) == 0
	finally:
		if proc.poll() is None:
			proc.kill()
	assert len(github.asked) == 1 # the panel asked nobody: it was answered today


# ------------------------------------------------------------------ campy-acquire

def acquire(tmp_path, home, config, terminal): # noqa: F811
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home), CAMPY_UPDATE_CHECK="")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	code = "import sys; sys.argv = sys.argv[1:]; from campy import campy; campy.Main()" # as the campy-acquire command does
	command = [sys.executable, "-c", code, "campy-acquire", str(config)]
	if not terminal:
		r = subprocess.run(command, cwd=str(tmp_path), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
			timeout=180)
		return r.returncode, r.stdout
	import pty
	main, side = pty.openpty()
	proc = subprocess.Popen(command, cwd=str(tmp_path), env=env, stdin=subprocess.DEVNULL, stdout=side, stderr=side)
	os.close(side)
	said = b""
	while True:
		try:
			chunk = os.read(main, 65536)
		except OSError: # Linux: the terminal's other end is closed
			break
		if not chunk:
			break
		said += chunk
	os.close(main)
	return proc.wait(timeout=60), said.decode("utf-8", "replace")


@pytest.mark.skipif(sys.platform == "win32", reason="a terminal made by the test: Linux and macOS")
def test_campy_acquire_says_it_last_in_a_terminal_only(tmp_path, home): # noqa: F811
	os.makedirs(os.path.dirname(update.File()), exist_ok=True)
	update.Save(latest="99.1.0", checked=time.time() - 30 * DAY) # long ago: campy-acquire doesn't ask again
	config, clips = emu_session(tmp_path, home, 2)
	code, said = acquire(tmp_path, home, config, terminal=True)
	assert code == 0, said[-3000:]
	last = [line for line in re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", said).replace("\r", "\n").splitlines() if line.strip()][-1]
	assert last.startswith("campy 99.1.0 is out (this computer has {})".format(manifest.SetupVersion(REPO))), said[-3000:]
	assert "tried" not in known() # nobody was asked
	code, said = acquire(tmp_path, home, config, terminal=False) # as campy-session starts it: its page says it
	assert code == 0 and "is out" not in said, said[-3000:]
