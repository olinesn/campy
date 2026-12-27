"""
campy's alerts (campy/notify.py): Slack direct messages and a healthchecks.io
heartbeat, sent to a stand-in for both services on this computer. A problem
is said once while it lasts, reminded every half hour, said when resolved
(its first message edited to say so); one that comes and goes is said once;
past 20 an hour, the rest go into a digest. A service that fails is tried
again, a token it refuses is not, and the caller never waits for either.
"""

import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from campy import notify

CHECK = "0c5e9a8e-1234-4abc-9def-0123456789ab"


class Service:
	# Slack's Web API and webhooks, and healthchecks.io's pings and API, as a local HTTP server
	def __init__(self):
		self.requests = [] # (path, headers, body)
		self.times = [] # when each came (time.time)
		self.fail = [] # statuses (or Slack error names) the next requests get, in order
		self.delay = 0.0
		self.gate = None # a threading.Event the requests wait for, when set
		self.ts = 0
		service = self

		class Handler(BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def do_POST(self):
				size = int(self.headers.get("Content-Length") or 0)
				raw = self.rfile.read(size) if size else b""
				body = json.loads(raw) if raw else None
				service.requests.append((self.path, dict(self.headers), body))
				service.times.append(time.time())
				if service.gate is not None:
					service.gate.wait(30)
				if service.delay:
					time.sleep(service.delay)
				failure = service.fail.pop(0) if service.fail else None
				if isinstance(failure, int):
					self.send_response(failure)
					if failure == 429:
						self.send_header("Retry-After", "0")
					self.end_headers()
					return
				if self.path.startswith("/api/chat."):
					service.ts += 1
					answer = {"ok": False, "error": failure} if failure else {"ok": True, "channel": "D042",
						"ts": "1700000000.{:06d}".format(service.ts)}
					text = json.dumps(answer)
				elif self.path.startswith("/hook"):
					text = failure or "ok"
				else:
					text = "OK"
				self.send_response(200)
				self.end_headers()
				self.wfile.write(text.encode())

		self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self.url = "http://127.0.0.1:{}".format(self.server.server_address[1])
		threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

	def Paths(self):
		return [r[0] for r in self.requests]

	def Texts(self, method="chat.postMessage"):
		return [r[2]["text"] for r in self.requests if r[0] == "/api/" + method]


@pytest.fixture
def service():
	s = Service()
	yield s
	s.server.shutdown()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
	monkeypatch.setattr(notify, "RETRY_S", (0, 0, 0))


class Clock:
	def __init__(self):
		self.now = 1000.0

	def __call__(self):
		return self.now


def Bot(service, level=notify.WARNING):
	return notify.SlackBot("xoxb-secret-token", "U0123ABCDEF", level, api=service.url + "/api/")


def Make(service, clock=None, channels=None, **kwargs):
	said = []
	n = notify.Notifier("Test rig", channels=channels if channels is not None else [Bot(service)],
		clock=clock or Clock(), background=False, say=said.append, **kwargs)
	n.said = said
	return n


# ---------------------------------------------------------------------- the alerts file

def test_no_file_no_alerts(tmp_path, monkeypatch):
	monkeypatch.setenv("CAMPY_ALERTS_FILE", str(tmp_path / "none.yaml"))
	assert notify.LoadSettings() is None
	n = notify.Notifier("rig", background=False, say=lambda t: None)
	assert not n.on
	n.Problem("k", "nothing listens") # does nothing, and doesn't fail


def test_file_settings_and_channels(tmp_path, monkeypatch):
	path = tmp_path / "alerts.yaml"
	path.write_text("rig: Dell Pro Max Slim FCS1250\n"
		"slack:\n"
		"  - token: xoxb-1\n    user: U1\n"
		"  - webhook: https://hooks.slack.com/services/T/B/x\n    min_severity: critical\n"
		"  - token: xoxb-2\n"
		"healthchecks:\n  ping_url: https://hc-ping.com/{}\n  api_key: k\n".format(CHECK))
	said = []
	settings = notify.LoadSettings(str(path), say=said.append)
	channels, heartbeat = notify.Channels(settings, said.append)
	assert [type(c).__name__ for c in channels] == ["SlackBot", "SlackWebhook"]
	assert channels[0].to == "U1" and channels[0].min == notify.WARNING and channels[1].min == notify.CRITICAL
	assert heartbeat.check == CHECK
	assert any("slack entry 3" in s for s in said) # a token with no user or channel: left out, and said
	if os.name == "posix":
		os.chmod(path, 0o644)
		said.clear()
		notify.LoadSettings(str(path), say=said.append)
		assert any("chmod 600" in s for s in said)
		os.chmod(path, 0o600)
		said.clear()
		notify.LoadSettings(str(path), say=said.append)
		assert not said
	monkeypatch.setenv("CAMPY_ALERTS_FILE", str(path))
	assert notify.Notifier(background=False, say=lambda t: None).source == "Dell Pro Max Slim FCS1250"


def test_bad_file(tmp_path):
	path = tmp_path / "alerts.yaml"
	path.write_text("- just\n- a list\n")
	with pytest.raises(ValueError):
		notify.LoadSettings(str(path))


def test_check_id():
	assert notify.CheckId("https://hc-ping.com/{}".format(CHECK)) == CHECK
	assert notify.CheckId("https://hc-ping.com/{}/".format(CHECK)) == CHECK
	assert notify.CheckId("https://hc-ping.com/pingkey/campy-evo") is None


# ---------------------------------------------------------------------- problems and resolutions

def test_problem_once_reminded_resolved(service):
	clock = Clock()
	n = Make(service, clock)
	n.Problem("cam1/no-frames", "Camera 1: no frame for 10 s", notify.CRITICAL)
	clock.now += 5
	n.Problem("cam1/no-frames", "Camera 1: no frame for 15 s", notify.CRITICAL) # the same: nothing sent
	assert service.Texts() == [":red_circle: *Test rig*: Camera 1: no frame for 10 s"]
	clock.now += notify.REMIND_S
	n.Tick()
	assert service.Texts()[-1] == ":red_circle: *Test rig*: still, for 30 min: Camera 1: no frame for 15 s"
	clock.now += 100
	n.Tick()
	assert len(service.Texts()) == 2 # one reminder a REMIND_S
	n.Resolved("cam1/no-frames", "Camera 1: frames again")
	assert service.Texts()[-1] == ":white_check_mark: *Test rig*: resolved, after 31 min: Camera 1: frames again"
	# The first message, edited to say it is resolved
	(update,) = [r[2] for r in service.requests if r[0] == "/api/chat.update"]
	assert update["ts"] == "1700000000.000001" and update["channel"] == "D042"
	assert update["text"].startswith("~:red_circle: *Test rig*: Camera 1: no frame for 10 s~ :white_check_mark:")
	assert n.Open() == []
	n.Resolved("cam1/no-frames") # again: nothing
	n.Resolved("never-said")
	assert len(service.Texts()) == 3
	# Bearer token in the header, never in the text
	assert all(r[1]["Authorization"] == "Bearer xoxb-secret-token" for r in service.requests)
	assert not any("xoxb" in t for t in service.Texts())


def test_hold_and_return(service):
	clock = Clock()
	n = Make(service, clock, hold=60)
	n.Problem("k", "write queue at 40 %")
	n.Resolved("k")
	clock.now += 30
	n.Tick()
	n.Problem("k", "write queue at 50 %") # back within the hold: still the same problem, nothing new
	clock.now += 100
	n.Tick()
	assert len(service.Texts()) == 1
	n.Resolved("k")
	clock.now += 61
	n.Tick()
	assert service.Texts()[-1].endswith("resolved, after 2 min 10 s: write queue at 50 %")


def test_worse_is_said_again(service):
	n = Make(service)
	n.Problem("q", "write queue at 30 %", notify.WARNING)
	n.Problem("q", "write queue at 80 %", notify.CRITICAL)
	n.Problem("q", "write queue at 70 %", notify.WARNING) # not worse than critical
	assert service.Texts() == [":large_orange_circle: *Test rig*: write queue at 30 %",
		":red_circle: *Test rig*: worse: write queue at 80 %"]


def test_severity_per_channel(service):
	critical = notify.SlackBot("xoxb-c", "U-critical", notify.CRITICAL, api=service.url + "/api/")
	everything = notify.SlackBot("xoxb-i", "U-info", notify.INFO, api=service.url + "/api/")
	n = Make(service, channels=[critical, everything])
	n.Note("Recording started: 3 cameras at 30 fps")
	n.Problem("d", "Camera 2 dropped 40 frames", notify.WARNING)
	n.Problem("f", "Camera 2: ffmpeg stopped", notify.CRITICAL)
	to = [(r[2]["channel"], r[2]["text"].split("*Test rig*: ", 1)[1]) for r in service.requests]
	assert to == [("U-info", "Recording started: 3 cameras at 30 fps"), ("U-info", "Camera 2 dropped 40 frames"),
		("U-critical", "Camera 2: ffmpeg stopped"), ("U-info", "Camera 2: ffmpeg stopped")]
	assert service.Texts()[0].startswith(":information_source: ")


def test_below_every_channel_not_resolved(service):
	n = Make(service, channels=[Bot(service, notify.CRITICAL)])
	n.Problem("w", "a warning", notify.WARNING)
	n.Resolved("w")
	assert service.requests == [] # never said, so its resolution isn't either


def test_flapping(service):
	clock = Clock()
	n = Make(service, clock)
	for _ in range(notify.FLAP_TIMES):
		n.Problem("u", "Camera 3 at USB 2")
		clock.now += 60
		n.Resolved("u")
		clock.now += 60
		n.Tick()
	texts = service.Texts()
	assert len([t for t in texts if t.endswith("*: Camera 3 at USB 2")]) == 2 # the first two times
	assert "keeps coming and going (3 times in 10 min): Camera 3 at USB 2" in texts[-1]
	assert len([t for t in texts if "resolved" in t]) == 2 # the third resolution waits for FLAP_S
	clock.now += notify.FLAP_S
	n.Tick()
	assert "resolved" in service.Texts()[-1] and len(service.Texts()) == len(texts) + 1


def test_cap_and_digest(service):
	clock = Clock()
	n = Make(service, clock)
	for i in range(notify.CAP_PER_HOUR + 5):
		n.Problem("k{}".format(i), "problem {}".format(i))
	assert len(service.Texts()) == notify.CAP_PER_HOUR
	clock.now += notify.DIGEST_S
	n.Tick()
	digest = service.Texts()[-1]
	assert digest.startswith(":large_orange_circle: 5 more alerts this hour, past the limit of 20 an hour:")
	assert "- *Test rig*: problem 24" in digest
	# Problems held for the digest are resolved like any other: past the cap, in the next digest
	n.Resolved("k24")
	assert len(service.Texts()) == notify.CAP_PER_HOUR + 1
	assert n.digest == [(notify.WARNING, "*Test rig*: resolved, after 15 min: problem 24")]
	clock.now += 3600
	n.Resolved("k3")
	resolved, still, digest = service.Texts()[-3:]
	assert resolved == ":white_check_mark: *Test rig*: resolved, after 1 h 15 min: problem 3"
	# The other 23, reminded in one message
	assert still.startswith(":large_orange_circle: *Test rig*: 23 problems still there:\n- problem 0 (for 1 h 15 min)")
	assert digest.startswith(":large_orange_circle: 1 more alert this hour")


def test_critical_is_not_held_behind_the_cap(service):
	# An evening of warnings and their resolutions fills the hour's 20; the trigger stopping is still sent at once,
	# not in the next digest up to 15 min later. Critical messages have 20 an hour of their own
	clock = Clock()
	n = Make(service, clock)
	for i in range(notify.CAP_PER_HOUR):
		n.Problem("w{}".format(i), "warning {}".format(i))
	n.Problem("w-late", "one warning too many")
	assert len(service.Texts()) == notify.CAP_PER_HOUR
	n.Problem("trigger/stopped", "the trigger has stopped", notify.CRITICAL)
	assert service.Texts()[-1] == ":red_circle: *Test rig*: the trigger has stopped"
	n.Resolved("trigger/stopped", "frames again") # its resolution too: it is critical's
	assert service.Texts()[-1].endswith("resolved, after 0 s: frames again")
	for i in range(notify.CRITICAL_PER_HOUR - 2):
		n.Problem("c{}".format(i), "critical {}".format(i), notify.CRITICAL)
	assert len(service.Texts()) == notify.CAP_PER_HOUR + notify.CRITICAL_PER_HOUR
	n.Problem("c-late", "one critical too many", notify.CRITICAL) # past its own 20: the digest
	assert len(service.Texts()) == notify.CAP_PER_HOUR + notify.CRITICAL_PER_HOUR
	clock.now += notify.DIGEST_S
	n.Tick()
	assert service.Texts()[-1].startswith(":red_circle: 2 more alerts this hour")
	assert "one warning too many" in service.Texts()[-1] and "one critical too many" in service.Texts()[-1]


def test_a_resolved_message_of_several_lines_is_struck_through_line_by_line(service):
	n = Make(service)
	n.Problem("cameras/queue", "3 cameras at once: frames waiting\n- Camera0: 4 s\n- Camera1: 4 s")
	n.Resolved("cameras/queue")
	(update,) = [r[2] for r in service.requests if r[0] == "/api/chat.update"]
	assert update["text"].startswith("~:large_orange_circle: *Test rig*: 3 cameras at once: frames waiting~\n"
		"~- Camera0: 4 s~\n~- Camera1: 4 s~ :white_check_mark: resolved after 0 s")


@pytest.mark.parametrize("severity", [notify.WARNING, notify.CRITICAL])
def test_a_problem_over_before_its_first_message_has_gone_is_struck_through_too(service, severity):
	# The devices' watch raises and resolves a RECORDER hang that is already over in one check, so the first message is
	# still on its way (here held at the service) when the problem is resolved: what edits it wasn't known yet, and it
	# stayed as it was, looking open. A critical message goes ahead of the edit; a warning only by its place in line
	service.gate = threading.Event()
	n = notify.Notifier("rig", channels=[Bot(service)], say=lambda t: None)
	n.Problem("avisoft/still", "RECORDER USGH has written no audio", severity)
	n.Resolved("avisoft/still", "RECORDER USGH writes audio again")
	service.gate.set()
	assert n.Flush(10)
	assert len(service.Texts()) == 2 and "resolved, after" in service.Texts()[1]
	(update,) = [r[2] for r in service.requests if r[0] == "/api/chat.update"]
	assert update["ts"] == "1700000000.000001" # the first message's
	assert update["text"].startswith("~{} *rig*: RECORDER USGH has written no audio~ :white_check_mark: resolved after "
		.format(notify.ICONS[severity]))


# ---------------------------------------------------------------------- failures to send

def test_retry_then_sent(service):
	n = Make(service)
	service.fail = [500, 429]
	n.Problem("k", "Camera 1: no frames")
	assert service.Paths() == ["/api/chat.postMessage"] * 3
	assert n.said == []


def test_final_error_not_retried(service, tmp_path):
	n = Make(service)
	n.SetLog(str(tmp_path / "alerts.log"))
	service.fail = ["invalid_auth"]
	n.Problem("k", "Camera 1: no frames")
	assert service.Paths() == ["/api/chat.postMessage"]
	assert n.said == ["Alerts: could not send to Slack U0123ABCDEF: Slack's chat.postMessage: invalid_auth"]
	log = (tmp_path / "alerts.log").read_text()
	assert "xoxb" not in log
	lines = [json.loads(line) for line in log.splitlines()]
	assert lines[0]["key"] == "k" and lines[0]["severity"] == "warning" and lines[0]["event"] == "problem"
	assert lines[0]["state"] == "open" and lines[0]["status"] == "queued" and lines[0]["text"] == "Camera 1: no frames"
	assert lines[1]["status"] == "FAILED on Slack U0123ABCDEF: Slack's chat.postMessage: invalid_auth"
	n.Resolved("k")
	lines = [json.loads(line) for line in (tmp_path / "alerts.log").read_text().splitlines()]
	assert [(l["event"], l["state"], l["status"]) for l in lines[2:]] == [("resolved", "resolved", "queued"),
		("resolved", "resolved", "sent to Slack U0123ABCDEF")]


def test_unreachable_said(service):
	n = Make(service, channels=[notify.SlackBot("xoxb-x", "U1", api="http://127.0.0.1:9/api/")])
	n.Problem("k", "text")
	assert len(n.said) == 1 and n.said[0].startswith("Alerts: could not send to Slack U1: ")


def test_webhook(service):
	n = Make(service, channels=[notify.SlackWebhook(service.url + "/hook")])
	n.Problem("k", "Camera 1: no frames")
	n.Resolved("k")
	assert [r[2]["text"] for r in service.requests] == [":large_orange_circle: *Test rig*: Camera 1: no frames",
		":white_check_mark: *Test rig*: resolved, after 0 s: Camera 1: no frames"] # nothing to edit
	service.fail = ["no_service"]
	n.Note("x", notify.WARNING)
	assert n.said[-1].startswith("Alerts: could not send to Slack webhook")


def test_background_never_waits(service):
	service.delay = 1.0
	n = notify.Notifier("rig", channels=[Bot(service)], say=lambda t: None)
	t0 = time.monotonic()
	n.Problem("k", "slow network")
	n.Note("and a note", notify.WARNING)
	assert time.monotonic() - t0 < 0.3
	assert n.Flush(10)
	assert len(service.Texts()) == 2


def test_critical_and_urgent_go_ahead_of_the_messages_waiting(service):
	# A slow network: a critical message, or a recording's end summary (Note urgent), doesn't wait behind the notes
	# queued before it
	service.gate = threading.Event()
	n = notify.Notifier("rig", channels=[Bot(service, notify.INFO)], say=lambda t: None)
	n.Note("first note") # being sent: waits for the gate
	deadline = time.monotonic() + 10
	while not service.requests and time.monotonic() < deadline:
		time.sleep(0.01)
	n.Note("second note")
	n.Note("third note", notify.WARNING)
	n.Problem("trigger/stopped", "the trigger has stopped", notify.CRITICAL)
	n.Note("the end summary", urgent=True)
	service.gate.set()
	assert n.Flush(10)
	assert [t.split("*rig*: ", 1)[1] for t in service.Texts()] == ["first note", "the trigger has stopped",
		"the end summary", "second note", "third note"]


def test_finish_tries_the_others_once_and_logs_what_it_could_not_send(service, tmp_path):
	said = []
	n = notify.Notifier("rig", channels=[Bot(service, notify.INFO)], say=said.append)
	n.SetLog(str(tmp_path / "alerts.log"))
	# Ending: a note that fails is not tried again (an urgent one is), so the summary is not stuck behind it
	service.fail, service.gate = [500, 500, 500], threading.Event()
	n.Note("a note that fails") # being sent: waits for the gate
	deadline = time.monotonic() + 10
	while not service.requests and time.monotonic() < deadline:
		time.sleep(0.01)
	n.Note("the end summary", notify.CRITICAL, urgent=True)
	ending = threading.Thread(target=n.Finish, args=(10, "campy-acquire"))
	ending.start()
	while not n.closing:
		time.sleep(0.01)
	service.gate.set()
	ending.join(10)
	assert [t.split("*rig*: ", 1)[1] for t in service.Texts()] == ["a note that fails"] + ["the end summary"] * 3
	lines = [json.loads(line) for line in (tmp_path / "alerts.log").read_text().splitlines()]
	assert [l["status"] for l in lines if l["status"] != "queued"] == ["FAILED on Slack U0123ABCDEF: HTTP 500: Internal Server Error",
		"sent to Slack U0123ABCDEF"]
	# The network too slow for what is left: said, and logged as not sent
	service.fail, service.gate = [], threading.Event()
	n = notify.Notifier("rig", channels=[Bot(service, notify.INFO)], say=said.append)
	n.SetLog(str(tmp_path / "alerts.log"))
	before = len(service.requests)
	n.Note("the start note") # being sent: waits for the gate
	deadline = time.monotonic() + 10
	while len(service.requests) == before and time.monotonic() < deadline:
		time.sleep(0.01)
	n.Note("Recording x ended after 8 h:\n- Camera0: 1728000 frames", notify.CRITICAL, urgent=True)
	t0 = time.monotonic()
	assert n.Finish(0.5, "campy-acquire") is False
	assert time.monotonic() - t0 < 2
	assert said[-1].startswith("Alerts: campy-acquire ends with 2 messages not sent after 0.5 s (the network is slow "
		"or down): (info) the start note; (critical) Recording x ended after 8 h:")
	lines = [json.loads(line) for line in (tmp_path / "alerts.log").read_text().splitlines()]
	assert [(l["severity"], l["status"]) for l in lines[-2:]] == [
		("info", "not sent: campy-acquire ended while it was being tried (the network is slow or down)"),
		("critical", "not sent: campy-acquire ended before it was tried (the network is slow or down)")]
	assert lines[-1]["text"].startswith("Recording x ended after 8 h:")
	service.gate.set()


# ---------------------------------------------------------------------- heartbeat

def test_heartbeat(service):
	clock = Clock()
	hc = notify.Healthchecks(service.url + "/" + CHECK, "api-key", api=service.url + "/api/v3/")
	n = Make(service, clock, channels=[], heartbeat=hc)
	assert n.on
	n.Heartbeat()
	clock.now += 30
	n.Heartbeat() # too soon
	clock.now += 31
	n.Heartbeat()
	n.Pause()
	assert service.Paths() == ["/" + CHECK, "/" + CHECK, "/api/v3/checks/{}/pause".format(CHECK)]
	assert service.requests[-1][1]["X-Api-Key"] == "api-key"
	n.Heartbeat() # after a pause, at once: the next recording
	assert service.Paths()[-1] == "/" + CHECK


def test_heartbeat_without_key_not_paused(service):
	hc = notify.Healthchecks(service.url + "/pingkey/campy-evo")
	assert hc.Pause() is False and service.requests == []


# ---------------------------------------------------------------------- between runs, and campy-notify

def test_state_between_runs(service, tmp_path):
	state = str(tmp_path / "state.json")
	clock = Clock()
	Make(service, clock, state=state).Problem("drift/evo", "EVO-X2's rig check: 3 % slower")
	clock.now += 86400
	again = Make(service, clock, state=state)
	again.Problem("drift/evo", "EVO-X2's rig check: 3 % slower") # still: not said again (a reminder is due)
	assert service.Texts()[0].endswith("3 % slower") and "still, for 24 h 0 min" in service.Texts()[-1]
	clock.now += 86400
	Make(service, clock, state=state).Resolved("drift/evo", "EVO-X2's rig check: back to normal")
	assert service.Texts()[-1].endswith("resolved, after 48 h 0 min: EVO-X2's rig check: back to normal")
	(update,) = [r[2] for r in service.requests if r[0] == "/api/chat.update"] # the first night's message, edited
	assert update["ts"] == "1700000000.000001"
	assert json.load(open(state))["alerts"] == {}


def test_campy_notify(service, tmp_path, capsys):
	path = tmp_path / "alerts.yaml"
	path.write_text(json.dumps({"rig": "Precision 7875", "slack": {"token": "xoxb-t", "user": "U9",
		"api": service.url + "/api/"}, "healthchecks": {"ping_url": service.url + "/" + CHECK, "api_key": "k",
		"api_url": service.url + "/api/v3/"}}))
	os.chmod(path, 0o600)
	assert notify.Main(["--file", str(path), "--test"]) == 0
	out = capsys.readouterr().out
	assert "Slack U9: sent." in out and "healthchecks.io: pinged, then paused." in out
	assert service.Texts() == [":information_source: *Precision 7875*: campy test message: alerts from this "
		"computer reach you here."]
	state = str(tmp_path / "state.json")
	assert notify.Main(["--file", str(path), "--state", state, "--problem", "k", "rig check failed"]) == 0
	assert notify.Main(["--file", str(path), "--state", state, "--problem", "k", "rig check failed"]) == 0
	assert notify.Main(["--file", str(path), "--state", state, "--resolved", "k", "rig", "check", "passed"]) == 0
	# These calls run on the real clock, and a slow runner can take over half a second between the first
	# --problem and --resolved, which Duration rounds to "1 s": any whole number of seconds will do.
	assert service.Texts()[1] == ":large_orange_circle: *Precision 7875*: rig check failed"
	assert re.fullmatch(r":white_check_mark: \*Precision 7875\*: resolved, after \d+ s: rig check passed",
		service.Texts()[2]), service.Texts()
	assert len(service.Texts()) == 3
	service.fail = ["invalid_auth"]
	assert notify.Main(["--file", str(path), "--test"]) == 1
	assert notify.Main(["--file", str(tmp_path / "none.yaml"), "--test"]) == 1
	assert "No alerts file" in capsys.readouterr().out
