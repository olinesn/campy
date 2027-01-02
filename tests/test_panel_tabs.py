"""
One tab of the panel's page (campy/panel.py, "One tab of the page"; campy/panelpage.py's TABS): a panel that starts
opens a tab only when no tab on screen shows it, the page's tabs give way to one another until one is left, a tab
whose panel moved to another port follows it, and the page's Close closes its tab or brings it back with the next
panel. Before this, each start opened a tab and a closed panel's tab stayed dead: about two dozen of them on a rig on
15 December 2026.
"""

import http.client
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

from campy import panel, panelpage
from test_panel import REPO, SERVE_PORT, call, raw, run_node, stub_panel
from test_session import emu_session, home # noqa: F401 (home: a fixture)


def close(p):
	p.server.shutdown()
	p.server.server_close()


# ------------------------------------------------------------------ the panel: which tabs show it, and its sign

def test_a_tab_on_screen_is_seen_and_one_out_of_sight_or_with_another_key_is_not():
	p, calls = stub_panel(SERVE_PORT + 60)
	try:
		assert not p.tabs.OnScreen()
		assert raw(p, "GET", "/status.json?t={}&tab=hidden&on=0".format(p.token))[0] == 200
		assert not p.tabs.OnScreen() # asked, but out of sight
		assert raw(p, "GET", "/status.json?t=OldKeyOldKeyOldKeyOldKey&tab=old&on=1")[0] == 403
		assert not p.tabs.OnScreen() # another panel's tab: refused, not counted
		assert raw(p, "GET", "/status.json?t={}".format(p.token))[0] == 200
		assert not p.tabs.OnScreen() # no tab: a second launch, or rig_desktop.ps1, asking
		assert raw(p, "GET", "/status.json?t={}&tab=shown&on=1".format(p.token))[0] == 200
		assert p.tabs.OnScreen()
		# One that hasn't asked for TAB_ON_SCREEN_S no longer shows it (closed, or its window minimized)
		assert not p.tabs.OnScreen(now=time.monotonic() + panel.TAB_ON_SCREEN_S + 0.1)
	finally:
		close(p)


def test_a_panel_opens_a_tab_only_when_none_on_screen_shows_it(monkeypatch):
	opened = []
	def browser(url): # it goes where the address leads (updater.ForBrowser)
		with urllib.request.urlopen(url, timeout=10) as r:
			opened.append(r.url)
	monkeypatch.setattr(panel.webbrowser, "open", browser)
	panels = []
	try:
		# No tab asks: one is opened once the wait is over
		p = stub_panel(SERVE_PORT + 61)[0]
		panels.append(p)
		t0 = time.monotonic()
		assert p.OpenTab(p.url, wait=0.5) is True and opened == [p.url]
		assert time.monotonic() - t0 >= 0.5
		# A tab left open asks, on screen, while the panel waits (its last panel closed, this one started): none is
		# opened, and the panel doesn't wait out the rest
		p = stub_panel(SERVE_PORT + 62)[0]
		panels.append(p)
		ask = threading.Timer(0.3, raw, (p, "GET", "/status.json?t={}&tab=left&on=1".format(p.token)))
		ask.start()
		t0 = time.monotonic()
		assert p.OpenTab(p.url, wait=10) is False and opened == [panels[0].url]
		assert time.monotonic() - t0 < 5
		ask.join()
		# Only a tab out of sight asks (its window minimized, the screen locked): one is opened, in front, and that
		# tab gives way to it (the page's part)
		p = stub_panel(SERVE_PORT + 63)[0]
		panels.append(p)
		ask = threading.Timer(0.2, raw, (p, "GET", "/status.json?t={}&tab=behind&on=0".format(p.token)))
		ask.start()
		assert p.OpenTab(p.url, wait=0.6) is True and opened == [panels[0].url, p.url]
		ask.join()
	finally:
		for p in panels:
			close(p)


def png_size(data):
	assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
	return struct.unpack(">II", data[16:24])


def test_the_panel_shows_its_sign_only_to_a_tab_with_its_key():
	# /tab.png: what a tab looking for its panel on another port loads and measures
	p, calls = stub_panel(SERVE_PORT + 64)
	try:
		for key, want in ((p.token, 200), ("OldKeyOldKeyOldKeyOldKey", 403)):
			c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=10)
			try:
				c.request("GET", "/tab.png?t={}&k=1".format(key))
				r = c.getresponse()
				data = r.read()
			finally:
				c.close()
			assert r.status == want
			if want == 200:
				assert r.getheader("Content-Type") == "image/png" and png_size(data) == panel.TAB_SIGN
	finally:
		close(p)


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the browser ($BROWSER)")
def test_a_panel_started_again_shows_itself_in_the_tab_left_open(tmp_path, home): # noqa: F811 (home: a fixture)
	# The real panel, twice: started again while a tab of the last one is open on screen and asking (as a tab does
	# once a second while its panel is gone), it opens no tab; started with no tab there, it opens one. Before, each
	# start opened a tab, which is how they piled up
	config, clips = emu_session(tmp_path, home, 5)
	browser, opened = tmp_path / "browser.sh", tmp_path / "opened.txt"
	follow = tmp_path / "browser.py" # it goes where the address leads (updater.ForBrowser)
	follow.write_text("import sys, urllib.request\nwith urllib.request.urlopen(sys.argv[1], timeout=10) as r, open({!r}, 'a') as f:\n"
		"\tf.write(r.url + '\\n')\n".format(str(opened)))
	browser.write_text('#!/bin/sh\nexec "{}" "{}" "$1"\n'.format(sys.executable, follow))
	browser.chmod(0o755)
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", HOME=str(home), USERPROFILE=str(home),
		CAMPY_STATUS_DIR=str(home / "status"), BROWSER=str(browser))
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	env.pop("CAMPY_LIVE_PYTHON", None)

	def start():
		proc = subprocess.Popen([sys.executable, "-m", "campy.session", "panel", str(config), "--port",
			str(18900 + os.getpid() % 1000)], cwd=str(tmp_path), env=env, stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT, text=True, start_new_session=True)
		lines = []
		threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True).start()
		t0 = time.monotonic()
		while time.monotonic() - t0 < 60:
			found = [m for m in (re.search(r"The panel: (http://\S+)", line) for line in list(lines)) if m]
			if found:
				return proc, lines, found[0].group(1)
			assert proc.poll() is None, "".join(lines)
			time.sleep(0.05)
		raise AssertionError("no panel address: " + "".join(lines))

	def stop(proc, url):
		assert call(url, "/close", {})[0] == 200
		proc.wait(30)

	def opened_urls():
		return opened.read_text().split() if opened.exists() else []

	proc, lines, url = start()
	asking = threading.Event()

	def tab():
		# A tab on screen, asking once every half second, as the page does
		base, key = url.split("/?t=")
		while not asking.is_set():
			try:
				urllib.request.urlopen("{}/status.json?t={}&tab=left0open&on=1".format(base, key), timeout=5).read()
			except Exception:
				pass
			asking.wait(0.5)

	asker = threading.Thread(target=tab, daemon=True)
	asker.start()
	try:
		# getattr: on code from before this test, the panel opened a tab at once; the check below is what fails there
		time.sleep(getattr(panel, "TAB_WAIT_S", 3.0) + 2)
		assert opened_urls() == [], "".join(lines)
		assert any("already open in the browser, on screen, so no new tab" in line for line in lines), "".join(lines)
	finally:
		asking.set()
		asker.join(10)
		stop(proc, url)
	proc, lines, url = start()
	try:
		t0 = time.monotonic()
		while not opened_urls() and time.monotonic() - t0 < getattr(panel, "TAB_WAIT_S", 3.0) + 10:
			time.sleep(0.1)
		assert opened_urls() == [url], "".join(lines)
	finally:
		stop(proc, url)


# ------------------------------------------------------------------ the page's tabs (TABS, run in node)

# Tabs of the page, each its own JavaScript world (node's vm) running TABS, with what a browser gives it faked: a
# BroadcastChannel reaching the tabs of the same address, window.close (closing the tab, or refused), location,
# document.visibilityState, timeouts, and images, answered from `ports`. Date.now() is `clock` in every tab
HARNESS = r"""
const vm = require("vm");
let clock = 1000, current = null;
const queue = [], channels = [], ports = {}; // ports: port -> what answers /tab.png there: {size: [w, h], key (if only for it)}
class Channel {
  constructor(name){ this.name = name; this.onmessage = null; this.tab = current; channels.push(this); }
  postMessage(data){ const copy = JSON.parse(JSON.stringify(data));
    for(const c of channels) if(c !== this && c.name == this.name && !c.tab.gone && c.tab.origin == this.tab.origin)
      queue.push(() => c.onmessage && c.onmessage({data: copy})); }
}
function deliver(){ while(queue.length) queue.shift()(); }
function Tab(o, script){ // o: {port, key, visible, closable (default true), fetch}
  const t = {port: o.port || 8765, key: o.key || "K", visible: !!o.visible, closable: o.closable !== false,
    closes: 0, gone: false, replaced: null, reloads: 0, html: "", timers: [], images: [], asked: 0, onvis: null};
  t.origin = "http://127.0.0.1:" + t.port;
  const ctx = {console, Math, JSON, Object, Number, String, Promise, encodeURIComponent, URLSearchParams, Infinity,
    BroadcastChannel: Channel,
    Date: {now: () => clock}, setTimeout: f => { t.timers.push(f); }, clearTimeout: () => {}, setInterval: () => 0,
    AbortController,
    fetch: o.fetch || (async () => { throw new Error("refused"); }),
    window: {close(){ t.closes++; if(t.closable) t.gone = true; }},
    location: {protocol: "http:", hostname: "127.0.0.1", port: String(t.port), pathname: "/", search: "?t=" + t.key,
      replace(u){ t.replaced = u; }, reload(){ t.reloads++; }},
    document: {get visibilityState(){ return t.visible ? "visible" : "hidden"; },
      addEventListener(kind, f){ if(kind == "visibilitychange") t.onvis = f; },
      querySelector(){ return {set innerHTML(v){ t.html = v; }}; }, getElementById(){ return {}; }},
    Image: class { set src(u){ this._src = u; t.images.push(this); t.asked++; } get src(){ return this._src; } }};
  vm.createContext(ctx);
  current = t; vm.runInContext(script || ("const key = " + JSON.stringify(t.key) + ";\n" + TABS), ctx); current = null;
  t.run = code => vm.runInContext(code, ctx);
  t.status = alive => t.run("tabAlive(" + !!alive + ")"); // a status asked for: the panel answered with its key, or not
  t.show = visible => { t.visible = visible; if(t.onvis) t.onvis(); };
  t.later = () => t.timers.splice(0).forEach(f => f()); // its timeouts, run
  t.answer = () => t.images.splice(0).forEach(im => { const u = new URL(im.src), there = ports[u.port];
    if(there && (!there.key || there.key == u.searchParams.get("t"))){
      im.naturalWidth = there.size[0]; im.naturalHeight = there.size[1]; im.onload(); }
    else im.onerror(); });
  return t;
}
"""


def tabs_node(code, script=None):
	return run_node("const TABS = " + json.dumps(panelpage.TABS) + ";\n" + HARNESS + code)


def test_of_two_tabs_one_gives_way_whose_panel_answers_then_on_screen_then_newest():
	got = tabs_node(r"""
const t = (alive, visible, born, id) => ({alive, visible, born, id});
const a = Tab({}); const out = [];
const states = [];
for(const alive of [false, true]) for(const visible of [false, true]) for(const born of [1, 2]) for(const id of ["a", "b"])
  states.push(t(alive, visible, born, id));
let both = 0, neither = 0;
for(const x of states) for(const y of states) if(JSON.stringify(x) != JSON.stringify(y)){
  const g1 = a.run("tabGivesWay(" + JSON.stringify(x) + "," + JSON.stringify(y) + ")"),
    g2 = a.run("tabGivesWay(" + JSON.stringify(y) + "," + JSON.stringify(x) + ")");
  if(g1 && g2) both++; if(!g1 && !g2) neither++; }
const gw = (x, y) => a.run("tabGivesWay(" + JSON.stringify(x) + "," + JSON.stringify(y) + ")");
console.log(JSON.stringify({both, neither,
  deadGivesWayToAlive: gw(t(false, true, 9, "z"), t(true, false, 1, "a")),
  hiddenGivesWayToShown: gw(t(true, false, 9, "z"), t(true, true, 1, "a")),
  olderGivesWayToNewer: gw(t(true, true, 1, "z"), t(true, true, 2, "a"))}));
""")
	assert got == {"both": 0, "neither": 0, "deadGivesWayToAlive": True, "hiddenGivesWayToShown": True,
		"olderGivesWayToNewer": True}


def test_a_tab_left_open_closes_itself_once_the_panel_opens_a_new_one_in_front():
	# rig_desktop.ps1's close and reopen with nobody at the screen (the old tab out of sight): the panel opens a tab,
	# and the old one closes itself, so one is left
	got = tabs_node(r"""
const old = Tab({visible: false}); old.status(true); deliver();
clock += 1000;
const fresh = Tab({visible: true}); fresh.status(true); deliver();
console.log(JSON.stringify([old.closes, old.gone, fresh.closes]));
""")
	assert got == [1, True, 0]


def test_a_new_tab_without_its_first_status_doesnt_give_way():
	# The new tab covers the old one, which says hello (out of sight now) before the new one has heard from its panel:
	# the new one must not judge itself a tab whose panel doesn't answer and close
	got = tabs_node(r"""
const old = Tab({visible: true}); old.status(true); deliver();
clock += 1000;
const fresh = Tab({visible: true});
old.show(false); deliver();
const early = fresh.closes;
fresh.status(true); deliver();
console.log(JSON.stringify([early, fresh.closes, old.closes]));
""")
	assert got == [0, 0, 1]


def test_tabs_left_while_the_panel_is_closed_come_down_to_one():
	# A restart: the browser brings back the panel's tabs (one in front, the others loaded later, out of sight) while
	# the panel isn't open yet. One is left, the one on screen; it comes back with the panel
	got = tabs_node(r"""
const front = Tab({visible: true}); front.status(false); deliver();
clock += 5000;
const back1 = Tab({visible: false}); back1.status(false); deliver();
clock += 10;
const back2 = Tab({visible: false}); back2.status(false); deliver();
front.status(true); deliver(); // the panel open again
console.log(JSON.stringify([front.closes, back1.closes, back2.closes]));
""")
	assert got == [0, 1, 1]


def test_a_tab_of_a_panel_with_another_key_gives_way_to_that_panels_tab():
	# --new-key, or a key file made again: the old tab can't come back, and closes itself once the new panel's is
	# there, though it is newer and on screen
	got = tabs_node(r"""
const panelTab = Tab({visible: false, key: "NEW"}); panelTab.status(true); deliver();
clock += 1000;
const oldTab = Tab({visible: true, key: "OLD"}); oldTab.status(false); deliver();
console.log(JSON.stringify([oldTab.closes, panelTab.closes]));
""")
	assert got == [1, 0]


def test_a_tab_the_browser_wont_close_says_the_panel_is_open_in_another_and_does_nothing_more():
	got = tabs_node(r"""
const old = Tab({visible: false, closable: false}); old.status(true); deliver();
clock += 1000;
const fresh = Tab({visible: true}); fresh.status(true); deliver();
old.later();
const said = old.html;
clock += 1000;
const third = Tab({visible: true}); third.status(true); deliver();
console.log(JSON.stringify([old.closes, said.includes("The panel is open in another tab"), said.includes("Show the panel here"),
  old.run("TAB.out"), fresh.closes]));
""")
	# fresh gave way to the newer third; old, already out, said nothing more and wasn't asked to close again
	assert got == [1, True, True, True, 1]


def test_a_tab_whose_panel_moved_finds_it_on_another_port_and_moves_there():
	# The panel takes the next free port when its own is taken: the tab looks on the ports either side of its own,
	# and moves to the one whose /tab.png is the panel's sign, with its key
	got = tabs_node(r"""
ports["8767"] = {size: [7, 3], key: "K"}; // the panel, with key K: its sign, for K only
ports["8770"] = {size: [1, 1]};           // another program, answering any image request with an image
const t = Tab({visible: true}); t.status(false);
const looked = t.images.map(im => Number(new URL(im.src).port));
t.answer();
const other = Tab({visible: true, key: "OTHER", port: 8766}); other.status(false); other.answer(); // its key: nowhere
console.log(JSON.stringify({looked, moved: t.replaced, stayed: other.replaced}));
""")
	want = [p for p in range(8765 - panel.PORTS + 1, 8765 + panel.PORTS) if p != 8765]
	assert sorted(got["looked"]) == want
	assert got["moved"] == "http://127.0.0.1:8767/?t=K" and got["stayed"] is None


def test_a_tab_looks_again_only_once_the_last_look_is_answered_and_a_while_has_passed():
	# On Windows a closed port takes about 2 s to refuse: the looks mustn't pile up. Every 3 s for a minute, then
	# every 30 s, and every 3 s again once its panel has answered and gone again
	got = tabs_node(r"""
const t = Tab({visible: true}); t.status(false); const first = t.asked;
t.status(false); const whileWaiting = t.asked;
t.answer(); t.status(false); const tooSoon = t.asked;
clock += 3000; t.status(false); t.answer(); const second = t.asked;
for(let i = 0; i < 18; i++){ clock += 3000; t.status(false); t.answer(); } const quick = t.asked; // 20 looks in all
clock += 3000; t.status(false); const slowed = t.asked;
clock += 27000; t.status(false); t.answer(); const after30 = t.asked;
t.status(true); clock += 3000; t.status(false); t.answer(); const again = t.asked; // its panel back, then gone: 3 s later
console.log(JSON.stringify([first, whileWaiting, tooSoon, second, quick, slowed, after30, again]));
""")
	n = 2 * (panel.PORTS - 1)
	assert got == [n, n, n, 2 * n, 20 * n, 20 * n, 21 * n, 22 * n]


def test_a_look_that_a_port_never_answers_is_given_up_and_the_tab_looks_again():
	# Found in Chrome on the Mac: a port held by a program that takes a request and never answers kept one image of
	# the look waiting for good, so the tab never looked again, and stayed beside its moved panel, broken
	got = tabs_node(r"""
const t = Tab({visible: true}); t.status(false); const first = t.asked; // none of the ports answers
clock += 3000; t.status(false); const waiting = t.asked;                // its answers still awaited: no new look
t.later();                                                              // 5 s on: given up
clock += 2000; t.status(false); const again = t.asked;                  // so it looks again
ports["8767"] = {size: [7, 3], key: "K"}; t.answer();
console.log(JSON.stringify([first, waiting, again, t.replaced]));
""")
	n = 2 * (panel.PORTS - 1)
	assert got == [n, n, 2 * n, "http://127.0.0.1:8767/?t=K"]


def test_a_status_that_never_comes_is_given_up_and_the_tab_looks_for_its_panel():
	# The same port, held, never answering the tab's status: the status was awaited for good, so the tab never
	# found its panel gone and never looked for it; and a status was asked again every 2 s on top. Now one at a time,
	# given up after a while
	script = panelpage.OLD_KEY.split("<script>")[1].split("</script>")[0]
	got = tabs_node(r"""
let asked = 0;
const never = (u, o) => { asked++; return new Promise((_, no) => o.signal.addEventListener("abort", () => no(new Error("aborted")))); };
(async () => {
  const t = Tab({visible: true, fetch: never}, """ + json.dumps(script) + r""");
  await t.run("tick()"); await new Promise(r => setImmediate(r));
  const once = [asked, t.asked];                     // one status asked for, none again while it is awaited; no look yet
  t.later(); await new Promise(r => setImmediate(r)); // given up: the panel isn't here, so it looks for it
  console.log(JSON.stringify([once, t.asked]));
})();
""")
	assert got == [[1, 0], 2 * (panel.PORTS - 1)]


def test_the_old_tabs_page_looks_for_its_panel_and_comes_back_when_its_key_works_again():
	# OLD_KEY, served for an address with a key the panel here doesn't know, was a page without a script: it stayed
	# as it was. Now it looks for its own panel on the other ports, gives way to a tab of the panel open now (TABS,
	# above), and comes back as the page when the panel here takes its key again
	script = panelpage.OLD_KEY.split("<script>")[1].split("</script>")[0]
	got = tabs_node(r"""
let ok = false;
(async () => {
  const t = Tab({visible: true, key: "OLD", fetch: async () => ({ok, status: ok ? 200 : 403})}, """ + json.dumps(script) + r""");
  await new Promise(r => setImmediate(r)); // its first tick: refused
  const looked = t.asked;
  ok = true; await t.run("tick()");
  console.log(JSON.stringify([looked, t.reloads]));
})();
""")
	assert got == [2 * (panel.PORTS - 1), 1]


# ------------------------------------------------------------------ the page's tick and Close

def page_function(name):
	# One of the page's functions, async ones too (page_functions finds "function name(" at a line's start)
	script = panelpage.PAGE.split("<script>")[1].split("</script>")[0]
	m = re.search(r"^(async )?function " + name + r"\(", script, re.M)
	assert m, name
	lines, depth = [], 0
	for line in script[m.start():].splitlines():
		lines.append(line)
		depth += line.count("{") - line.count("}")
		if depth <= 0:
			break
	return "\n".join(lines)


def page_tick(code):
	# The page's tick and closedPage, with what they call faked: fetch gives `answer` (a status, 403, or "down")
	fns = page_function("tick") + "\n" + page_function("closedPage")
	return run_node(r"""
let closes = 0, reloads = 0, rendered = 0, looked = 0, main = "", answer = null;
const TAB = {out: false, asking: false}, els = {};
function tabAlive(alive){ TAB.told = true; TAB.alive = alive; if(!alive) looked++; } function tabAsk(){ return "&tab=x&on=1"; }
function tabFetch(u){ return fetch(u); } function tabWaiting(){ if(TAB.told && !TAB.alive) looked++; }
function q(p){ return p + "?t=K"; }
async function fetch(u){ if(answer === "hang") return new Promise(() => {}); if(answer === "down") throw new Error("refused"); if(answer === 403) return {ok: false, status: 403};
  return {ok: true, status: 200, json: async () => answer}; }
const window = {close(){ closes++; }}, location = {reload(){ reloads++; }};
const $ = id => els[id] || (els[id] = {});
const document = {querySelector(){ return {set innerHTML(v){ main = v; }}; }};
function gone(){} function render(){ rendered++; }
let pageVersion = null, closed = false, closedGone = false, closeAsked = false;
""" + fns + "\n(async () => {\n" + code + "\n})();")


def test_the_pages_close_closes_its_tab_or_brings_it_back_with_the_next_panel():
	# Before, Close left "The panel is closed" in the tab for good: it asked nothing more, and the next panel opened
	# a tab of its own
	got = page_tick(r"""
const v1 = {version: {text: "v2.11.0"}};
answer = v1; await tick();
closedPage();                 // Close the panel, pressed: the tab closes itself (here the browser says no)
const said = main.includes("The panel is closed");
await tick();                 // the panel, still closing, answers: nothing yet
const early = reloads;
answer = "down"; await tick(); // gone
answer = v1; await tick();     // the next panel: this tab shows it
console.log(JSON.stringify([closes, said, early, reloads, rendered]));
""")
	assert got == [1, True, 0, 1, 1]


def test_a_close_that_waited_for_the_copies_closes_the_tab_once_the_panel_has_gone():
	# Close while recordings were still being copied: the panel closes by itself once they are done, and the tab with it
	got = page_tick(r"""
answer = {version: {text: "v2.11.0"}}; await tick();
closeAsked = true;             // Close the panel, pressed: {"ok": true, "waiting": 2}
await tick();                  // copying
const early = closes;
answer = "down"; await tick(); // the copies done, the panel closed
answer = {version: {text: "v2.11.0"}}; await tick(); // the next panel (where the browser wouldn't close the tab)
console.log(JSON.stringify([early, closes, main.includes("The panel is closed"), reloads]));
""")
	assert got == [0, 1, True, 1]


def test_a_tab_comes_back_in_place_with_the_same_campy_and_afresh_with_another():
	got = page_tick(r"""
answer = {version: {text: "v2.11.0"}}; await tick();
answer = "down"; await tick();
answer = {version: {text: "v2.11.0"}}; await tick(); // Ctrl-C and started again: the same page, what was typed kept
const inPlace = [rendered, reloads];
answer = "down"; await tick();
answer = {version: {text: "v2.12.0"}}; await tick(); // updated meanwhile: the page afresh
console.log(JSON.stringify([inPlace, reloads, looked]));
""")
	assert got == [[2, 0], 1, 2]


def test_a_tab_whose_panel_had_gone_keeps_looking_while_a_status_is_awaited():
	# Found in Chrome and Edge on the Mac: the panel closed, then its port taken by a program that never answers. The
	# tab's status waited there 10 s, and the tab didn't look for the panel, open on the next port, meanwhile
	got = page_tick(r"""
answer = {version: {text: "v2.11.0"}}; await tick();
answer = "hang"; tick(); tick();  // the panel there, its answer slow: no look
const whileAlive = looked;
TAB.asking = false; answer = "down"; await tick(); // gone
answer = "hang"; tick(); tick(); tick(); // its port held, never answering: it looks, while the status is awaited
console.log(JSON.stringify([whileAlive, looked]));
""")
	assert got == [0, 3]


def test_the_ephys_card_asks_once_at_a_time():
	# A scripted edit put "EPH.busy = true;" inside the comment of ephysTick's first line (found by a review of this
	# change): the card, polled every 100 ms, sent a new request while the last was unanswered, and two answers from
	# the same since_sample would both add their spikes to the raster
	got = run_node(r"""
let asked = 0;
const EPH = {busy: false, open: true}, TAB = {out: false}; let closed = false;
function q(p){ return p; } const $ = () => ({});
function fetch(){ asked++; return new Promise(() => {}); } // a slow answer
""" + page_function("ephysTick") + r"""
ephysTick(); ephysTick(); ephysTick();
console.log(JSON.stringify(asked));
""")
	assert got == 1


def test_both_pages_have_the_tabs_script():
	assert "@" not in panelpage.TABS # every placeholder filled in
	for page in (panelpage.PAGE, panelpage.OLD_KEY):
		assert panelpage.TABS in page
	assert "const TAB_SIGN = [{}, {}], TAB_PORTS = {},".format(panel.TAB_SIGN[0], panel.TAB_SIGN[1], panel.PORTS) in \
		panelpage.TABS
