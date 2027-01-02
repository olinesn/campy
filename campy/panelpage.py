"""
campy-session panel's page (campy/panel.py serves it): one HTML file with its
CSS and JavaScript, no build step and nothing fetched from elsewhere, so it
works on a rig without internet. It asks the panel for /status.json once a
second, and each camera's thumbnail (/thumb/<n>.png) once a second, with the
key from its own address on every request; while its Live ephys card is
shown, /ephys.json five times a second. Its tabs keep to one (TABS): the
others close themselves, and one whose panel is gone finds it again, on
another port too.
"""

from campy import panellogo

PORTS = 20 # the panel takes the first free port of its own and the 19 above it; a tab looks for it as far either side
TAB_SIGN = (7, 3) # the size (px) of the panel's /tab.png, its sign to a tab looking for it on another port

# One tab for the panel, in both pages (PAGE, OLD_KEY): the tabs of a panel find each other and all but one give way,
# and a tab whose panel is gone looks for it on the ports either side and moves there. Each page defines key (its
# address's ?t=) and calls tabAlive after each status it asked for; tabAsk goes on each status request
TABS = r"""
// The page's tabs in this browser find each other (a BroadcastChannel reaches the tabs of this address, port included),
// and all but one give way: each closes itself (a script may close a tab whose history holds one page, as one opened by
// the panel or the desktop icon does) or, where the browser says no, says the panel is open in another tab. The one
// kept: the one whose panel answers, then the one on screen, then the newest. A tab whose panel doesn't answer (or
// doesn't know its key) looks for it on the ports either side of its own, since the panel moves up when its port is
// taken, and moves there with the same key: the panel's sign, /tab.png, is an image of a size of its own, which a page
// can load from another port and measure (unlike a JSON answer, which the browser hides from it)
const TAB = {id: Date.now().toString(36) + Math.random().toString(36).slice(2, 10), born: Date.now(), alive: false,
  told: false, out: false, asking: false, looked: -Infinity, looks: 0, looking: 0, look: 0, moving: false};
// It looks every 3 s for a minute, then every 30 s: a tab on screen isn't slowed by the browser, and one left all night
// beside a closed panel would otherwise knock on 38 closed ports every 3 s
const TAB_SIGN = [@TAB_W@, @TAB_H@], TAB_PORTS = @PORTS@, TAB_LOOK_MS = [3000, 30000], TAB_QUICK_LOOKS = 20;
// An answer not back after this long is taken as none: a port held by a program that takes a request and never
// answers would otherwise keep a status, or a look, waiting for good, and the tab would never look for its panel again
const TAB_STATUS_WAIT_MS = 10000, TAB_LOOK_WAIT_MS = 5000;
function tabFetch(u){ // fetch, given up on after TAB_STATUS_WAIT_MS
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), TAB_STATUS_WAIT_MS);
  return fetch(u, {signal: stop.signal}).finally(() => clearTimeout(timer));
}
let tabChannel = null; try { tabChannel = new BroadcastChannel("campy-panel"); } catch(e) {}
function tabNow(){ return {id: TAB.id, born: TAB.born, alive: TAB.alive, visible: document.visibilityState == "visible"}; }
function tabGivesWay(me, other){ // whether tab me gives way to tab other ({id, born, alive, visible} each): of two tabs, one does
  const a = [me.alive ? 1 : 0, me.visible ? 1 : 0, me.born, me.id], b = [other.alive ? 1 : 0, other.visible ? 1 : 0, other.born, other.id];
  for(let i = 0; i < a.length; i++) if(a[i] != b[i]) return a[i] < b[i];
  return false;
}
function tabSay(kind){ if(tabChannel && TAB.told && !TAB.out) tabChannel.postMessage(Object.assign({kind}, tabNow())); }
function tabHeard(m){ // another tab said hello (it opened, its panel came or went, it came on screen) or answered one
  // A tab without its first status yet doesn't judge (it would give way as one whose panel doesn't answer): it says
  // hello once it has it
  if(TAB.out || !TAB.told || !m || m.id == TAB.id) return;
  if(tabGivesWay(tabNow(), m)) tabOut(); else if(m.kind == "hello") tabSay("here");
}
if(tabChannel) tabChannel.onmessage = e => tabHeard(e.data);
document.addEventListener("visibilitychange", () => tabSay("hello"));
function tabAlive(alive){ // after each status asked for: whether the panel answered, with this tab's key
  const was = TAB.alive, first = !TAB.told; TAB.alive = alive; TAB.told = true;
  if(first || was != alive) tabSay("hello");
  if(alive) TAB.looks = 0; else tabLook();
}
function tabWaiting(){ // a status still awaited: a tab whose panel had gone keeps looking for it meanwhile (its port may be
  // held by a program that doesn't answer, while the panel is open on another)
  if(TAB.told && !TAB.alive) tabLook();
}
function tabAsk(){ return "&tab=" + TAB.id + "&on=" + (document.visibilityState == "visible" ? 1 : 0); }
function tabPorts(port){ const out = []; for(let p = Math.max(1, port - TAB_PORTS + 1); p <= Math.min(65535, port + TAB_PORTS - 1); p++) if(p != port) out.push(p); return out; }
function tabAt(port){ return location.protocol + "//" + location.hostname + ":" + port; }
function tabLook(){ // the panel with this tab's key on another port: this tab moves there (location.replace: no history)
  // Never while the last look's answers are still coming (on Windows a closed port takes about 2 s to refuse)
  if(TAB.out || TAB.moving || TAB.looking || Date.now() - TAB.looked < TAB_LOOK_MS[TAB.looks < TAB_QUICK_LOOKS ? 0 : 1]) return;
  TAB.looked = Date.now(); TAB.looks++;
  const here = Number(location.port) || (location.protocol == "https:" ? 443 : 80), look = ++TAB.look;
  const done = () => { if(look == TAB.look && TAB.looking > 0) TAB.looking--; }; // answers to an earlier look don't count
  setTimeout(() => { if(look == TAB.look) TAB.looking = 0; }, TAB_LOOK_WAIT_MS); // the ports not answered by then: none
  tabPorts(here).forEach(p => { const im = new Image(); TAB.looking++;
    im.onerror = done;
    im.onload = () => { done();
      if(TAB.out || TAB.moving || im.naturalWidth != TAB_SIGN[0] || im.naturalHeight != TAB_SIGN[1]) return;
      TAB.moving = true; location.replace(tabAt(p) + location.pathname + location.search); };
    im.src = tabAt(p) + "/tab.png?t=" + encodeURIComponent(key) + "&k=" + Date.now(); });
}
function tabOut(){ // give way to another tab: close this one, or, where the browser won't, say where the panel is
  TAB.out = true; try { window.close(); } catch(e) {}
  setTimeout(() => { const m = document.querySelector("main"); if(!m) return;
    m.innerHTML = '<div class="card"><h2>The panel is open in another tab</h2><p class="muted">This tab no longer shows it: '+
      'close it (its &times; at the top of the browser), or show the panel here instead (the other tab then closes).</p>'+
      '<button id="tabhere">Show the panel here</button></div>';
    document.getElementById("tabhere").onclick = () => location.reload(); }, 300);
}
"""

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>campy session</title><link rel="icon" type="image/png" href="@ICON@">
<style>
:root{--bg:#f7f6f2;--card:#fff;--soft:#f0eee8;--text:#1f1e1c;--muted:#6b6a65;--line:#e2e0d9;--ok:#2f6d12;--okbg:#e6f1dc;
--warn:#80500b;--warnbg:#fbefd8;--bad:#a32d2d;--badbg:#fbe9e9;--accent:#185fa5;--blueled:#0078d4;--yellowled:#6f8f00;--gate:#6b4fbb}
@media (prefers-color-scheme:dark){:root{--bg:#1b1b1a;--card:#252524;--soft:#2e2e2c;--text:#ecebe6;--muted:#a3a29c;
--line:#3a3a37;--ok:#9fd27a;--okbg:#22351a;--warn:#f2c46f;--warnbg:#3a2c10;--bad:#f2a0a0;--badbg:#3d1d1d;--accent:#85b7eb;
--blueled:#0092ff;--yellowled:#c3ff00;--gate:#c0a8ff}}
/* Sizes in rem: the browser's own font size (Settings > Appearance > Font size) and the page's Text size buttons scale
   all of it, and the layout reflows rather than overflowing. Nothing smaller than 15 px at the browser's default. */
html{font-size:100%}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:1.0625rem/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:76rem;margin:0 auto;padding:1rem;display:flex;flex-direction:column;gap:.875rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:.875rem 1rem}
.row{display:flex;gap:.75rem;align-items:center;flex-wrap:wrap}.grow{flex:1;min-width:12rem}
.muted{color:var(--muted)}.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9375rem}
.note,.hint{font-size:.9375rem}.hint{min-height:1.4em}
.tag{display:inline-block;padding:1px .5em;border-radius:6px;font-size:.9375rem}.ok{background:var(--okbg);color:var(--ok)}
.warn{background:var(--warnbg);color:var(--warn)}.bad{background:var(--badbg);color:var(--bad)}
.calib{background:var(--soft);color:var(--text);border:1px solid var(--line);font-weight:500}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:.625rem}
.tile{background:var(--soft);border-radius:8px;padding:.625rem .75rem}.big{font-size:1.75rem;font-weight:500;line-height:1.25}
.cams{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:.625rem}
.cam img,.cam .ph{width:100%;aspect-ratio:5/4;object-fit:contain;background:var(--soft);border-radius:6px;display:block}
.cam .ph{display:flex;align-items:center;justify-content:center;text-align:center;color:var(--muted);font-size:.9375rem;padding:.5rem;box-sizing:border-box}
.cam [hidden]{display:none}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(22rem,100%),1fr));gap:.75rem}
button{font:inherit;padding:.375em .875em;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);cursor:pointer}
button:hover{background:var(--soft)}button:disabled{opacity:.45;cursor:default;background:var(--card)}button.stop{color:var(--bad);border-color:var(--bad)}button.go{color:var(--ok);border-color:var(--ok)}
input{font:inherit;padding:.375em .5em;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);width:100%}
label{font-size:.9375rem;color:var(--muted)}h2{font-size:1.25rem;font-weight:500;margin:0 0 .375rem}h3{font-size:1.0625rem;font-weight:600;margin:0 0 .25rem}
.logo{width:3rem;height:3rem;flex:none;display:block}.okmsg{color:var(--ok);margin-left:.5rem}.gone{border-left:4px solid var(--bad)}
button.version{background:none;border:0;cursor:pointer;text-align:right}button.version:hover{text-decoration:underline}
.newer,.upd{border-left:4px solid var(--accent)}.newer a,.upd a{color:var(--accent)}.upd.bad{background:var(--card);color:var(--text);border-left-color:var(--bad)}
.upd ul{padding-left:0;list-style:none}.upd p{margin:.25rem 0}.prog{height:12px;border-radius:6px;background:var(--line);overflow:hidden;margin:.5rem 0}.prog i{display:block;height:100%;background:var(--accent);transition:width .9s}
.doubt{background:#ffd84d;color:#2b2100;border:3px solid #b98900}.doubt h2{margin:0 0 .25rem;font-size:1.5rem;color:inherit}.doubt ul{margin:.35rem 0;padding-left:1.2rem}.doubt p{margin:.35rem 0}.doubt h3{margin:.6rem 0 .1rem}.doubt button{white-space:normal}
#checks li,#doubt,#doubtdlg{overflow-wrap:anywhere}
#doubtdlg .card{display:flex;flex-direction:column;max-height:calc(100vh - 2rem)}#doubttext{overflow:auto;min-height:0}#doubtdlg .row{flex:none}
.failstart{background:var(--badbg);color:var(--bad);border:3px solid var(--bad)}.failstart h2{margin:0 0 .25rem;font-size:1.5rem}
.topline{display:flex;gap:.75rem;align-items:center;justify-content:space-between;flex-wrap:wrap;margin:-.5rem 2px -.375rem}
.version{text-align:right;font-size:.9375rem}.textsize{display:flex;gap:.375rem;align-items:center;color:var(--muted);font-size:.9375rem}
.textsize button{padding:.125em .625em;min-width:2.75em}
.bar{height:6px;background:var(--soft);border-radius:3px;overflow:hidden}.bar div{height:6px;background:var(--ok)}
.copybar{max-width:28rem;margin:4px 0 2px}.copybar div{background:var(--accent)}
.bgcopy{border-left:4px solid var(--accent)}.copyeta{text-align:right;line-height:1.1;flex:none;min-width:9rem}
.copyeta .big{font-size:3rem;font-weight:600;font-variant-numeric:tabular-nums;color:var(--text)}.copyeta .big.wait{font-size:1.5rem;font-weight:500}.copyeta .big.stall{color:var(--warn)}.copyplot{margin-top:6px}.copyplot svg{display:block;width:100%;height:2.25rem}.copyplot .peak{font-size:.9375rem}.copyeta .gap{margin-left:1.25rem}
.copyeta .lab{font-size:2.125rem;color:var(--muted)}#clock b{font-variant-numeric:tabular-nums}.bgcopy .copybar{max-width:none;height:10px}.bgcopy .copybar div{height:10px}
.err{color:var(--bad);font-size:1rem}ul{margin:.25rem 0 0;padding-left:1.25rem}li{margin:.25rem 0}
select{font:inherit;padding:.375em .5em;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);width:100%}
.steps li{list-style:none;margin-left:-1.25rem}.modal{position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;padding:1rem}
.modal .card{max-width:36rem}[hidden]{display:none!important}
.bgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.25rem .75rem;margin:.25rem 0}
.types li{list-style:none;margin-left:-1.25rem;display:flex;gap:.5rem;align-items:baseline;padding:.25rem 0;border-top:1px solid var(--line)}
.types li span{flex:1}.star{padding:0 .5rem;font-size:1.25rem;line-height:1.4;border:none;background:none;color:var(--accent)}
.drive{display:flex;gap:.625rem;align-items:center}.drive svg{flex:none;display:block;width:3.75rem;height:3.75rem}
.drives .drive{margin-top:.5rem;font-size:1rem;line-height:1.35}.drives .drive svg{width:2.25rem;height:2.25rem}
.eph canvas{width:100%;display:block;background:var(--soft);border-radius:6px;cursor:crosshair}.ephgrid{display:grid;grid-template-columns:2fr 1fr 1.4fr;gap:.625rem;margin-top:.5rem}@media (max-width:52rem){.ephgrid{grid-template-columns:1fr}}.eph label{display:block;margin-bottom:.125rem}.eph input.k{width:5em}
.legend{font-size:.9375rem;margin-top:.125rem}.legend i{display:inline-block;width:.7em;height:.7em;border-radius:2px;margin:0 .25em 0 .5em}.legend i:first-child{margin-left:0}
.bgrid>div{display:flex;flex-direction:column;justify-content:flex-end}.bgrid input.changed{border-color:var(--accent);border-width:2px}details summary{cursor:pointer;font-size:1rem;margin-top:.375rem}
.switches{display:flex;flex-wrap:wrap;gap:.375rem 1.25rem;margin:.25rem 0}.switches label{display:flex;gap:.5rem;align-items:center;font-size:1rem;color:var(--text);font-weight:500;cursor:pointer}.switches input{width:auto;margin:0}
.ledrows{display:grid;grid-template-columns:auto minmax(6rem,1fr) minmax(6rem,1fr);gap:.375rem .75rem;align-items:end;margin:.5rem 0}
.ledrows b{font-weight:500;align-self:center;white-space:nowrap}
.sw{display:inline-block;width:.9em;height:.9em;border-radius:3px;margin-right:.4em;vertical-align:-.1em;border:1px solid var(--line)}
.boutpic{display:grid;align-items:center;margin:.375rem 0;row-gap:.25rem}.boutpic .lab{padding-right:.625rem;line-height:1.2;font-size:.9375rem}
.boutpic .lab b{font-weight:500;color:var(--text)}.boutpic svg{display:block;width:100%;height:2.25rem;grid-column:2/-1}
.boutpic .dur{font-size:.9375rem;line-height:1.25;text-align:center;padding:0 2px;min-width:0;color:var(--muted)}
.boutpic .zoom{color:var(--accent)}.nw{white-space:nowrap}.boutpic .ledpw{color:var(--text);white-space:nowrap}
.boutpic .axis{grid-column:2/-1;position:relative;height:1.9em;font-size:.9375rem;color:var(--muted);border-top:1px solid var(--muted)}
.boutpic .axis i{position:absolute;top:0;width:1px;height:.4em;background:var(--muted);transform:translateX(-50%)}
.boutpic .axis i:first-child{transform:none}.boutpic .axis i:nth-last-of-type(1){transform:translateX(-100%)}
.boutpic .axis span{position:absolute;top:.45em;transform:translateX(-50%);white-space:nowrap}.boutpic .axis span.first{transform:none}
.boutpic .axis span.last{transform:translateX(-100%)}.boutpic .axis span.zero{color:var(--text);font-weight:600}
</style></head><body><main>
<div class="topline"><div class="textsize" role="group" aria-label="Text size">Text size <button id="smaller" title="Smaller text" aria-label="Smaller text">A&minus;</button><button id="larger" title="Larger text" aria-label="Larger text">A+</button><span id="textpct"></span></div><button id="version" class="mono muted version" aria-expanded="false" aria-controls="vers"></button></div>

<div class="card row">
  <img class="logo" src="@LOGO@" alt="LUC3D" width="48" height="48">
  <div class="grow"><div id="rig" style="font-weight:500">campy session</div><div><span id="calibtag" class="tag calib" hidden
    title="Its videos are calibration videos (videoFilename with &quot;calibration&quot; in it), in each camera's calibration_images folder; its folder's name ends in _calibration">Calibration recording</span>
    <span id="where" class="mono muted"></span></div></div>
  <span id="state" class="tag">connecting</span>
  <div id="clockbox" style="min-width:12rem"><div id="clock"></div><div class="bar"><div id="progress" style="width:0"></div></div></div>
  <button id="stop" class="stop" hidden>Stop</button>
  <button id="close" hidden title="Close the panel (nothing is recording)">Close the panel</button>
</div>
<div id="doubt" class="card doubt" role="alert" hidden></div>
<div id="failstart" class="card failstart" role="alert" hidden><h2 id="failtitle"></h2><p id="failtext"></p><button id="failok">Stop the alarm</button></div>
<div id="error" class="err" hidden></div>
<div id="newer" class="card newer row" role="status" hidden><div class="grow"><b id="newertitle"></b><div id="newertext" class="muted note"></div></div>
  <a id="newerwhat" target="_blank" rel="noopener noreferrer">What changed</a>
  <a id="newerhow" target="_blank" rel="noopener noreferrer">How this works</a>
  <button id="newergo" class="go"></button>
  <button id="newerskip" title="Say nothing more about this version on this computer; the next one is said again">Skip this version</button></div>
<div id="vers" class="card upd" hidden><h2>Versions of campy on this computer</h2>
  <p class="muted">Each one is complete, in a folder of its own. Switching takes a minute or two and changes only which one is used: your configs, recordings, calibrations and models stay as they are, and you can switch back at any time.</p>
  <ul id="verslist"></ul><div id="verserr" class="err"></div></div>
<div id="upd" class="card upd" role="status" hidden><h2 id="updtitle"></h2><div id="updbody"></div>
  <div class="row" style="margin-top:.5rem"><button id="updyes" class="go" hidden></button><button id="updno" hidden></button><button id="updback" hidden></button><select id="updpick" style="width:auto" aria-label="The version to go back to" hidden></select>
    <a id="updwhat" target="_blank" rel="noopener noreferrer" hidden>What changed</a><a id="updhow" target="_blank" rel="noopener noreferrer" hidden>What to do</a></div>
  <div id="upderr" class="err"></div></div>
<div id="gone" class="card gone" hidden><h2 id="gonetitle"></h2><p id="gonetext" class="muted"></p></div>
<div id="bgcopy" class="card bgcopy" hidden><div class="row" style="align-items:flex-start"><div class="grow"><b id="bgcopytitle">Copying in the background</b>
  <div id="bgcopyok" style="font-weight:500"></div>
  <div class="muted">Leave the computer on until it is done, and don't close the panel's command window (the black window full of text that opened with the panel): the copy runs in it.</div></div>
  <div id="bgeta" class="copyeta" hidden><div><span id="bgetapct" class="big"></span> <span id="bgetapctlab" class="lab"></span><span id="bgetanum" class="big gap"></span> <span id="bgetalab" class="lab"></span></div><div id="bgetaend" class="muted"></div><div id="bgetaplot" class="copyplot" hidden></div></div></div>
  <div id="bgcopytext" style="margin-top:6px"></div></div>

<div id="typebox" class="card" hidden>
  <div class="row"><div class="grow"><label for="type">Experiment: the rig's settings to record with</label><select id="type"></select>
    <div class="muted" id="typetext"></div></div>
    <button id="typeall" title="Every config in the folder: star the ones the Experiment list shows">Show all configs</button></div>
  <div id="typeerr" class="err"></div>
  <div id="typelist" hidden><ul id="types" class="types"></ul>
    <div class="row" style="margin-top:4px"><span class="muted grow mono" id="typefolder"></span><button id="typescan" title="Read the folder's configs again (a new or changed file)">Look again</button></div></div>
</div>

<div id="before" class="card" hidden>
  <h2>Next recording</h2>
  <div class="two">
    <div>
      <div id="switchbox" hidden style="margin-bottom:10px"><h3>Record</h3><div id="switches" class="switches"></div>
        <div class="muted note">Off: this recording runs without that part of the experiment. The config file isn't changed; the next panel with this experiment starts from these, and the recording's session.json says which were on.</div></div>
      <div id="modelbox" hidden style="margin-bottom:10px"><h2>Live models</h2>
        <label for="mset">Pair</label><select id="mset"></select>
        <label for="mcen">Centroid model</label><select id="mcen"></select><div class="muted" id="mcentext"></div>
        <label for="mins">Instance model</label><select id="mins"></select><div class="muted" id="minstext"></div>
        <div class="row" style="margin-top:4px"><span id="mscan" class="muted grow note"></span><button id="mrescan" title="Look through panel.models' folders again">Look again</button></div></div>
      <div id="lengthbox" hidden><label for="length">Session length</label><select id="length"></select>
        <div class="muted" id="plantext"></div>
        <details id="boutbox" open hidden><summary>Bout settings <span id="boutsum" class="muted"></span></summary>
          <div id="boutfields" class="bgrid"></div>
          <div class="muted note" id="boutshape"></div>
          <div class="row" style="margin-top:4px"><span class="muted grow note">The config file isn't changed: these are for the recordings started here, and the next panel opened with this config starts from them. Each recording's session-config.yaml says which came from here.</span><button id="boutreset" hidden>Back to the config's</button></div></details>
        <label for="picoat">Start the Pico at (optional: otherwise a button, once every camera is ready)</label><input id="picoat" placeholder="7:20 PM"></div>
      <h3 style="margin-top:4px">Saved with the recording</h3>
      <label for="experiment">Experiment name</label><input id="experiment" placeholder="Social hierarchy, week 3">
      <label for="ids">Animal IDs, comma-separated</label><input id="ids" placeholder="M12, M14, M15">
      <div id="animalbox" hidden><label for="animals">Animals to track</label><input id="animals" type="number" min="1" max="20" step="1" inputmode="numeric" style="max-width:8rem;display:block">
        <div class="muted note" id="animalnote"></div></div>
      <label for="notes">Notes</label><input id="notes" placeholder="Cage 2, new bedding">
      <label for="copyto">Copy each recording to (optional)</label><input id="copyto" placeholder="\\server\share\my folder">
      <div class="muted note">After each recording, its folder is copied into this one in the background, while the next records, and every file is read back and checked byte for byte. Empty: no copy.</div>
      <label class="tick" style="display:flex;gap:8px;align-items:flex-start;margin-top:6px;font-weight:500"><input type="checkbox" id="copydelete" style="width:auto;margin-top:3px">
        <span>Delete each recording from this computer once its copy is checked</span></label>
      <div class="muted note" id="copydeletenote">Off: every recording stays here too. On: once every file is the same in the copy, the recording's folder is deleted here. It is kept if the recording didn't end cleanly, if any file differs, if a program still has a file in it open, or if anything in it changed after the check. This can't be undone.</div>
    </div>
    <div><div id="orphan" class="err" hidden></div><button id="stoporphan" class="stop" hidden>Stop that recording</button>
      <h3 style="margin-top:4px">Checks</h3>
      <div class="muted note">Green: fine. Yellow: you can record, but read it. Red: it stops the start until it is fixed.</div>
      <ul id="checks"></ul>
      <div id="allcamsbox" style="margin-bottom:.625rem" hidden><label class="tick" style="display:flex;gap:8px;align-items:flex-start;font-weight:500"><input type="checkbox" id="allcams" style="width:auto;margin-top:3px">
        <span>Start only if every camera is ready</span></label>
        <div class="muted note" id="allcamsnote"></div></div>
      <button id="start" class="go">Start recording</button>
      <div id="aimbox" class="row" style="margin-top:.5rem"><button id="aim" title="Open campy-aim's window on this computer's screen: every camera live, without recording, to aim, focus and set the gains">Aim cameras</button>
        <button id="aimclose" class="stop" hidden title="Close campy-aim's window, as its close button does: its cameras are let go of for the next recording">Close campy-aim</button>
        <span id="aimtext" class="muted note grow"></span></div>
      <div id="aimerr" class="err" style="white-space:pre-line"></div>
      <div id="ledlast" class="muted note" style="margin-top:.375rem" hidden></div>
      <div id="starterr" class="err"></div>
      <div id="boutpicbox" hidden><h3 style="margin-top:1rem">One bout, as the Pico runs it</h3>
        <div id="boutpic" class="boutpic" role="img"></div><div id="boutpicnote" class="muted note"></div></div></div>
  </div>
</div>

<div id="left" class="card" hidden><h2>Still running</h2><div id="lefttext" class="err"></div>
  <div class="row" style="margin-top:8px"><button id="stoppico" class="stop" hidden>Stop the Pico</button><button id="stopsglx" class="stop" hidden>Stop SpikeGLX's run</button></div></div>

<div id="devs" class="two" hidden>
  <div class="card"><h2>Steps</h2><ul id="steps" class="steps"><li class="muted">At Start: SpikeGLX's run, the gate check, the cameras, then the Pico.</li></ul></div>
  <div class="card"><h2 id="picotitle">Pico</h2><div id="picostate" class="muted">-</div>
    <div id="camready" style="margin-top:8px" hidden></div>
    <div id="picostart" class="row" style="margin-top:8px" hidden><button id="startpico" class="go">Start the Pico</button>
      <input id="picoat2" style="width:8em" placeholder="7:20 PM"><button id="picoatbtn">At this time</button></div>
    <div id="picoerr" class="err"></div>
    <h2 style="margin-top:10px">SpikeGLX</h2><div id="sglxstate" class="muted">-</div></div>
</div>

<div id="ephys" class="card eph" hidden><div class="row"><h2 class="grow" style="margin:0">Live ephys</h2>
  <button id="ephysbtn">Show the probe live</button></div>
  <div class="muted note">The probe read from SpikeGLX while it runs, read-only: it never changes SpikeGLX or what it records.
    Read by a program of its own at low priority, only while this is shown. Spikes: threshold crossings, sorted into units when the
    config gives templates from a Kilosort sort (spikeglx.templates); with spikeglx.match, the templates find spikes below the threshold too.</div>
  <div id="ephysstate" class="muted" style="margin-top:.25rem"></div>
  <div id="ephysbody" hidden>
    <label style="margin-top:.5rem">Oscilloscope: the site picked on the probe map and its 3 nearest, filtered (300 Hz high-pass, median across the probe taken off), last 2 s. Ticks along the top: the camera's frames, while it records.
      <button id="ephlo" title="Smaller signals">&minus;</button> <span id="ephscale" class="mono"></span> <button id="ephhi" title="Bigger signals">+</button></label>
    <canvas id="ephscope" height="260"></canvas>
    <div class="ephgrid">
      <div><label>Spikes, last 10 s, by depth on the probe (darker: bigger)</label><canvas id="ephraster" height="300"></canvas></div>
      <div><label>Probe map: spikes a second at each site. Click a site.</label><canvas id="ephprobe" height="300"></canvas></div>
      <div><label id="ephsniplab">Its last 30 spikes, and their mean</label><canvas id="ephsnip" height="300"></canvas>
        <div class="row" style="margin-top:.375rem"><span class="muted">Threshold</span><input id="ephk" class="k" type="number" min="2" max="20" step="0.5">
          <span class="muted">&times; noise</span><button id="ephkall">All sites</button><button id="ephkone">This site</button></div>
        <div id="epherr" class="err"></div>
        <div id="ephunitbox" hidden style="margin-top:.5rem"><label>Units, by spikes a second (click one: its spikes above; its site on the map)</label>
          <div id="ephunits" class="mono" style="line-height:1.6"></div></div></div>
    </div>
  </div>
</div>

<div id="coverage" class="card" hidden><h2>The board's coverage</h2><div id="coversays"></div><ul id="covermissing"></ul>
  <div class="muted note">From the viewer, which looks for the board as it records. calibrat3's own error can be small when a camera saw too little of the board, so go by this too.</div></div>
<div id="during" hidden>
  <div class="tiles" style="margin-bottom:12px">
    <div class="tile"><label>Disk free</label>
      <div class="drive"><span id="diskpie"></span><div><div class="big" id="disk">-</div><div class="muted" id="diskname"></div></div></div>
      <div class="muted" id="diskleft"></div><div id="disklegend" class="legend muted"></div><div id="drives"></div></div>
    <div class="tile"><label>Tracked in 3D</label><div class="big" id="good3d">-</div><div class="muted">animals, last second</div><div class="muted mono" id="usedmodels"></div></div>
    <div class="tile"><label>Programs</label><div id="programs"></div></div>
    <div class="tile"><label>Bookmarks</label><div class="big" id="nmarks">0</div><div class="muted" id="lastmark"></div></div>
    <div class="tile" id="boxtile" hidden><label>Operant box</label><div class="big" id="boxtrial">-</div><div class="muted" id="boxstate"></div><div class="muted" id="boxcounts"></div></div>
  </div>
  <div class="cams" id="cams" style="margin-bottom:12px"></div>
  <div class="two">
    <div class="card"><h2>Warnings</h2><div class="muted note">Problems now, and the ones that went away (in grey). They stay in the recording's alerts logs (alerts.log; the Pico's, SpikeGLX's and RECORDER's in alerts-devices.log).</div>
      <ul id="warnings"><li class="muted">None</li></ul></div>
    <div class="card"><h2>Bookmark</h2>
      <div class="muted note">A moment to find later: type what happened and press Add. It is saved with its exact time and frame in the recording's bookmarks.csv.</div>
      <div class="row"><input id="note" class="grow" placeholder="Mouse 3 rears at the feeder"><button id="mark">Add</button></div>
      <ul id="marks"></ul><div id="markerr" class="err"></div>
      <div style="margin-top:8px"><button id="viewer" title="The window with every camera's picture. Closing it never affects the recording.">Open the viewer again</button></div></div>
  </div>
</div>

<div id="copies" class="card" hidden><h2>Copies</h2><div class="muted note">Each recording's folder, copied into the folder in "Copy each recording to", one at a time.</div><div id="copywait" class="muted" hidden></div>
  <ul id="copylist"></ul><button id="closenow" class="stop" hidden>Close now, without the copies</button></div>

<div id="after" class="card" hidden><h2 id="aftertitle">After the recording</h2><div id="afterwhen" class="muted"></div>
  <h3 id="summaryhead" style="margin-top:10px">How it went</h3>
  <ul id="summary"></ul><div id="summarynote" class="muted" hidden>From each camera's metadata.csv and the recording's alerts logs, in its folder.</div>
  <h3 style="margin-top:10px">Steps after the recording</h3><ul id="post"></ul>
  <p class="muted">Closing this page never stops a recording or these steps. <span id="afternext"></span></p></div>

<div id="stopdlg" class="modal" hidden><div class="card"><h2>End the recording?</h2>
  <p class="muted" id="stoptext"></p>
  <div class="row"><button id="keep">Keep recording</button><button id="stopbout" class="stop">Stop after this bout</button><button id="stopnow" class="stop">Stop now</button></div></div></div>
<div id="leddlg" class="modal" hidden><div class="card" role="dialog" aria-labelledby="ledtitle"><h2 id="ledtitle">LED power, before connecting the animal</h2>
  <p class="muted note">Set each LED's current on the Doric LED driver, then measure its power at the tip of the fiber with the power meter, before
    the fiber is connected to the animal. Enter both, or check that the last ones still hold. They are saved with the recording (its session.json).</p>
  <div id="ledrows" class="ledrows"></div><div id="ledwhen" class="muted note"></div><div id="lederr" class="err"></div>
  <div class="row" style="margin-top:.5rem"><button id="ledno">Cancel</button><button id="ledyes" class="go">Confirm and start</button></div></div></div>
<div id="doubtdlg" class="modal" hidden><div class="card doubt" role="alertdialog" aria-labelledby="doubttitle"><h2 id="doubttitle"></h2><div id="doubttext"></div>
  <div class="row" style="margin-top:.75rem"><button id="doubtno" class="go">Don't start: record the calibration again</button><button id="doubtyes">Start with it anyway</button></div></div></div>
<div id="picodlg" class="modal" hidden><div class="card"><h2>Start the Pico?</h2>
  <p class="muted" id="picotext"></p>
  <div class="row"><button id="picono">Not yet</button><button id="picoyes" class="go">Start the Pico</button></div></div></div>

</main><script>
const key = new URLSearchParams(location.search).get("t") || "";
@TABS@
const $ = id => document.getElementById(id);
let thumbs = 0, last = null, stopArmed = 0;
function q(path){ return path + (path.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(key); }
async function postFull(path, body){
  const r = await fetch(q(path), {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body||{})});
  return await r.json().catch(() => ({}));
}
async function post(path, body){ const j = await postFull(path, body); return j.error || null; }
function offerCreate(path){
  // The copy folder isn't there yet, but the folder it goes in is: a button that makes it (one level), then Start again
  const b = document.createElement("button"); b.textContent = "Create this folder"; b.style.marginLeft = "8px";
  b.title = "Make " + path + " (only this last folder: the one it goes in is already there)";
  b.onclick = async () => { b.disabled = true; const e = await post("/copy-folder", {path});
    $("starterr").textContent = e || ""; if(!e){ const ok = document.createElement("span"); ok.className = "okmsg";
      ok.textContent = "Made " + path + ". Press Start recording again."; $("starterr").appendChild(ok); } };
  $("starterr").appendChild(b);
}
function hms(s){ if(s==null) return "-"; s=Number(s); if(!isFinite(s)) return s>0 ? "\u221e" : "-"; s=Math.max(0,Math.round(s)); return Math.floor(s/3600)+":"+String(Math.floor(s/60)%60).padStart(2,"0")+":"+String(s%60).padStart(2,"0"); }
function esc(t){ return String(t==null?"":t).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function dur(s){ s = Math.max(0, Math.floor(s)); return Math.floor(s/60)+":"+String(s%60).padStart(2,"0"); }
let camsWereReady = false; const baseTitle = document.title;
function chime(){ try { const a = new (window.AudioContext||window.webkitAudioContext)(); [0, 0.18].forEach((t, i) => { const o = a.createOscillator(), g = a.createGain(); o.frequency.value = i ? 1100 : 880; g.gain.setValueAtTime(0.15, a.currentTime+t); g.gain.exponentialRampToValueAtTime(0.001, a.currentTime+t+0.16); o.connect(g); g.connect(a.destination); o.start(a.currentTime+t); o.stop(a.currentTime+t+0.17); }); } catch(e) {} }
// The disk tile's drives: a size as the page says it, and a donut of a drive (used, the rest of the plan's estimate, free)
function size(gb){ return gb >= 999.5 ? (gb/1000).toFixed(1)+"\u00a0TB" : Math.round(gb).toLocaleString()+"\u00a0GB"; } // never "1.0" and "TB" on two lines
const PIE = {used: "var(--muted)", plan: "var(--warn)", short: "var(--bad)", free: "var(--ok)"};
function pie(d, px){
  const t = d.total_gb, plan = Math.min(d.plan_gb || 0, d.free_gb), short = (d.plan_gb || 0) > d.free_gb;
  if(!(t > 0)) return "";
  const parts = [[d.used_gb, PIE.used, "used"], [plan, short ? PIE.short : PIE.plan, "the rest of the plan (an estimate)"],
    [d.free_gb - plan, PIE.free, short ? "free" : "free after it"]];
  let at = 0, out = '<svg width="'+px+'" height="'+px+'" viewBox="0 0 42 42" role="img" aria-label="'+esc(d.name)+": "+
    size(d.free_gb)+' free of '+size(t)+'"><circle cx="21" cy="21" r="15.915" fill="none" stroke="var(--line)" stroke-width="7"/>';
  parts.forEach(([gb, color, name], i) => { // a slice of 100 around (r 15.915), from the top, clockwise; the plan's at least 1
    let p = Math.max(0, gb) / t * 100; if(i == 1 && gb > 0) p = Math.max(p, 1); p = Math.min(p, 100 - at); if(p <= 0) return;
    out += '<circle cx="21" cy="21" r="15.915" fill="none" stroke="'+color+'" stroke-width="7" stroke-dasharray="'+p.toFixed(2)+' '+
      (100-p).toFixed(2)+'" stroke-dashoffset="'+(25-at).toFixed(2)+'"><title>'+esc(name)+": "+size(gb)+'</title></circle>'; at += p; });
  return out + '</svg>';
}
function renderDrives(D){
  const ds = D.drives || [], rec = ds.find(d => d.recording);
  $("diskpie").innerHTML = rec ? pie(rec, 54) : "";
  $("diskname").textContent = rec ? "of "+size(rec.total_gb)+" on "+rec.name+(rec.copies ? ", with the copies" : "") : "";
  $("disklegend").innerHTML = rec ? '<i style="background:'+PIE.used+'"></i>used'+(rec.plan_gb != null ?
    '<i style="background:'+(rec.plan_gb > rec.free_gb ? PIE.short : PIE.plan)+'"></i>the plan' : "")+'<i style="background:'+PIE.free+'"></i>free' : "";
  $("drives").className = "drives";
  $("drives").innerHTML = ds.filter(d => !d.recording).map(d => '<div class="drive">'+pie(d, 30)+'<div><b>'+esc(d.name)+'</b> '+
    size(d.free_gb)+' free of '+size(d.total_gb)+'<br><span class="muted">'+(d.copies ? "the copies go here" : "")+'</span></div></div>').join("");
}
function tag(text, kind){ return '<span class="tag '+kind+'">'+esc(text)+'</span>'; }
// The page's clocks tick every second on their own (paint, below), counted from the last status: the Pico's time from
// its start on this computer's clock (the server's now: the Pico's status is read only every 2 s, and it writes it
// once a second), the recording's from its elapsed_s, a copy's time left counted down from its estimate
let clock = null, clockShown = {key: null, t: -1}, clockHtml = null, offsets = [], serverOffset = 0, bgEta = null, etaHtml = null;
function serverNow(){ return (Date.now() + serverOffset) / 1000; }
function picoTime(P){ // the Pico's session time now: from its start (this computer's clock), up to its end
  if(P.started==null || !P.alive) return P.session_s;
  const t = Math.max(0, serverNow() - P.started); return P.ends_s!=null ? Math.min(t, P.ends_s) : t;
}
function steady(key, t){
  // Never a second back from a poll's small delay (the clock re-synced to each status), only a real correction (2 s+)
  if(t==null) return t;
  if(clockShown.key == key && t < clockShown.t && t > clockShown.t - 2) t = clockShown.t;
  clockShown = {key, t}; return t;
}
function paintClock(){
  const C = clock; if(!C) return; let html, pct = 0;
  if(C.text!=null) html = C.text;
  else if(C.pico){ const t = steady(C.key, picoTime(C.pico)), E = C.pico.ends_s;
    pct = E && t!=null ? Math.min(100, 100*t/E) : 0; html = "<b>"+hms(t==null ? null : Math.floor(t))+"</b> <span class=muted>of "+hms(E)+", the Pico's"+percent(E && t!=null, pct)+"</span>"; }
  else { const t = steady(C.key, C.elapsed + (C.ticking ? Math.max(0, (Date.now()-C.at)/1000) : 0));
    pct = C.planned ? Math.min(100, 100*t/C.planned) : 0; html = "<b>"+hms(Math.floor(t))+"</b> <span class=muted>recorded, of "+hms(C.planned)+percent(C.planned, pct)+"</span>"; }
  if(html != clockHtml){ $("clock").innerHTML = clockHtml = html; }
  $("progress").style.width = pct ? pct.toFixed(2)+"%" : "0";
}
function percent(known, pct){ return known ? " · <b>"+Math.floor(pct)+"%</b>" : ""; } // rounded down: 100% only once it is
function mss(s){ s = Math.max(0, Math.floor(s)); const h = Math.floor(s/3600), m = Math.floor(s%3600/60);
  return (h ? h+":"+String(m).padStart(2,"0") : m)+":"+String(s%60).padStart(2,"0"); }
function clockAt(ms){ return new Date(ms).toLocaleTimeString([], {hour:"numeric", minute:"2-digit", hour12:true}); }
function etaLeft(j){ // seconds left in the copy's phase: the card's smoothed count for the copy it shows, else the status's
  if(bgEta && bgEta.folder == j.folder && bgEta.phase == j.phase && bgEta.end!=null) return Math.max(0, (bgEta.end - Date.now())/1000);
  return j.eta_s;
}
function followEta(j){
  // The copy the card shows: its time left as an end time on this page's clock, moved a third of the way to each new
  // estimate (the copy's progress is measured every 3 s), so it neither jitters nor jumps back further than the
  // estimate did; a new copy or phase starts from its own
  if(!j){ bgEta = null; return; }
  const same = bgEta && bgEta.folder == j.folder && bgEta.phase == j.phase;
  // How much of it is done (of the bytes to copy, or to read back), as last measured
  const done = j.phase=="checking" ? j.checked_bytes : j.done_bytes, total = j.phase=="checking" ? j.check_bytes : j.bytes;
  const pct = total ? Math.min(100, 100*(done||0)/total) : null;
  // Its speed lately (the server's, over its last 20 s or so), or since when nothing more is done (a stall: kept from
  // the last status, so it counts on every second, not back a second with a poll's delay)
  const speed = j.speed, stallAt = j.stalled_s==null ? null : same && bgEta.stallAt!=null ? bgEta.stallAt : Date.now() - j.stalled_s*1000;
  if(j.eta_s==null){ bgEta = {folder: j.folder, phase: j.phase, end: null, pct, speed, stallAt}; return; }
  const target = Date.now() + j.eta_s*1000;
  bgEta = {folder: j.folder, phase: j.phase, pct, speed, stallAt, end: same && bgEta.end!=null ? bgEta.end + (target - bgEta.end)/3 : target};
}
function paintEta(){
  const E = bgEta; $("bgeta").hidden = !E; if(!E) return;
  // As big as the time left, in front of it: how much is done (65% copied), then the time left (2:07 left)
  let pct = "", pctLab = "", num, lab = "", end = "", wait = false, stall = false;
  // Under them, small: its speed lately and when it should be done (110 MB/s · done around 3:26 PM), or how long
  // nothing more has been done
  if(E.phase!="copying" && E.phase!="checking"){ num = "finishing…"; wait = true; }
  else { if(E.pct!=null){ pct = Math.floor(E.pct)+"%"; pctLab = E.phase=="checking" ? "checked" : "copied"; }
    const at = E.speed!=null ? speedText(E.speed) : "";
    if(E.stallAt!=null){ num = "stalled"; wait = stall = true;
      end = (E.phase=="checking" ? "nothing read back for " : "nothing copied for ")+dur((Date.now() - E.stallAt)/1000); }
    else if(E.end==null){ num = "estimating…"; wait = true; end = at || (pct ? "" : E.phase=="checking" ? "the time left to check" : "the time left to copy"); }
    else { num = mss(Math.max(0, (E.end - Date.now())/1000)); lab = "left";
      end = (at ? at+" · " : "")+"done around "+clockAt(E.end)+(E.phase=="checking" ? "" : ", then checked"); } }
  const html = [pct, pctLab, num, lab, end, wait, stall].join("|"); if(html == etaHtml) return; etaHtml = html;
  $("bgetapct").textContent = pct; $("bgetapctlab").textContent = pctLab;
  $("bgetanum").textContent = num; $("bgetanum").className = "big"+(pct ? " gap" : "")+(wait ? " wait" : "")+(stall ? " stall" : ""); $("bgetalab").textContent = lab; $("bgetaend").textContent = end;
}
function paint(){ paintClock(); paintEta(); }
// Whether the page shows the recording as a calibration (its videoFilename has "calibration" in it: launcher.json's
// calibrationRecording), and the line under the title: the folder being recorded into, the previous recording's, or
// the config
function calibrationShown(L){ return !!(L.folder && L.calibrationRecording); }
function whereLine(L, st, running, config){
  if(!L.folder) return "Settings file: " + config;
  const what = calibrationShown(L) ? "calibration recording" : "recording";
  return (running ? (calibrationShown(L) ? "Recording a calibration into " : "Recording into ") : st=="post" ?
    "This "+what+"'s folder: " : "Previous "+what+"'s folder: ") + L.folder;
}
// A calibration recording's coverage of its board (calibration_coverage.json, written by the viewer): enough, or what
// is missing. After the recording what is missing is what it lacks, not what to do next. again: a camera lost frames, so
// no more of the board helps, while it records or after
function renderCoverage(C, st){
  $("coverage").hidden = !C;
  if(!C) return;
  const on = st=="recording" || (C.open && st=="stopping"); // the viewer's last word comes as the recording ends
  const part = C.partial || (!on && C.open ? "it was ended before the recording" : null);
  $("coversays").innerHTML = tag(C.again ? "record again" : C.enough ? "enough" : on ? "not yet" : "too little", C.again ? "bad" : C.enough ? "ok" : "warn")+" "+
    esc(C.again || C.enough || on ? C.says : part ? "The viewer counted only a part of this recording ("+part+"), and too little of the board in it. Check before relying on its calibration." :
      "This recording did not cover every camera. Record another before using its calibration.") + (on && C.partial && !C.enough && !C.again ? " <span class=muted>"+esc("The viewer counts only from when it was opened: "+C.partial+".")+"</span>" :
    C.enough && part ? " <span class=muted>"+esc("The viewer saw only a part of this recording ("+part+"): it can't tell of a frame lost in the rest.")+"</span>" : "");
  $("covermissing").innerHTML = C.missing.concat(C.notes || []).map(m => "<li>"+esc(m)+"</li>").join("");
}
function render(s){
  last = s;
  // The server's clock against this page's: the largest offset of the last few statuses (a slow answer only makes it
  // look smaller)
  if(s.now!=null){ offsets.push(s.now*1000 - Date.now()); if(offsets.length > 10) offsets.shift(); serverOffset = Math.max(...offsets); }
  // Which campy the panel runs (version, branch, commit), in the top right corner, as LUC3D shows its own
  const V = s.version || {}; $("version").textContent = V.text ? V.text + " \u25be" : ""; $("version").title = (V.title ? V.title + "\n" : "") + "Click: every version of campy on this computer";
  const L = s.launcher || {}, rec = L.recording || {}, H = s.health || {};
  const TY = s.types, chosen = TY ? TY.all.find(x => x.path == TY.chosen) : null;
  $("rig").textContent = s.rig + " · " + (chosen ? chosen.title : s.config.split(/[\\/]/).pop());
  const st = s.state, live = ["checking","starting","preparing","starting live","recording","stopping","post","finishing"].includes(st);
  const running = ["checking","starting","preparing","starting live","recording","stopping"].includes(st);
  // The line under the title says what the path is: the folder being recorded into, the previous recording's, or the config
  // A calibration recording says so beside its folder, while it records and after (its folder ends in _calibration)
  $("calibtag").hidden = !calibrationShown(L);
  $("where").textContent = whereLine(L, st, running, s.config);
  renderCoverage(s.coverage, st); renderDoubt(s.calibration_doubt, st);
  $("state").className = "tag " + (st=="recording" ? "ok" : st=="failed" ? "bad" : live ? "warn" : "");
  $("state").textContent = {ready:"Ready to record", starting:"Starting", checking:"Checking", preparing:"Starting SpikeGLX, gate check", finishing:"Finishing", "starting live":"Starting campy-live",
    recording:"Recording", stopping:"Stopping", post:"Finishing the recording's files", done:"Done", failed:"Failed"}[st] || st;
  $("stop").hidden = !stopShown(st);
  $("close").hidden = !(st=="ready" || st=="done" || st=="failed");
  renderDevices(s, st);
  renderFailedStart(st, L); // after renderDevices: its tab title wins over "Cameras ready"
  renderEphys(s.ephys);
  renderAim(s.aim);
  renderTypes(TY, st, s);
  renderNewer(s.update, st, s.orphan || !$("left").hidden || s.update_page || s.updated, s.versions || []);
  renderVersions(s.versions || [], s.update, st);
  renderUpdate(s.update_page, s.updated, st, s.versions || []);
  $("stop").textContent = stopArmed ? "Stop now, without closing" : (stopAsked(s) ? "Stopping…" : "Stop");
  const DP = s.devices && s.devices.plan ? s.devices.pico : null;
  if(DP){ // a Pico's session: its time against its plan (campy's recTimeInSec is camera time, not the clock's)
    const on = DP.alive && s.devices.pico_started && DP.mode != "wiring"; $("clockbox").hidden = !on && !live;
    clock = on ? {key: "pico|"+DP.started, pico: DP} : {text: live ? "<span class=muted>"+(s.devices.pico_started ? "the Pico's session has ended" : "the Pico hasn't started")+"</span>" : ""};
  } else {
  // Only while it records: after it, the previous recording's time against its length meant nothing (1:19 of 1:00)
  const shown = (running && rec.elapsed_s!=null) || st=="post"; $("clockbox").hidden = !shown;
  // Counted on from the status's elapsed_s while it records (the page shows it every second, polled or not)
  clock = shown ? {key: "rec|"+rec.started, elapsed: rec.elapsed_s, at: Date.now(), planned: rec.planned_s, ticking: st=="recording"} : {text: ""};
  }
  paintClock();
  $("error").hidden = !s.error; $("error").textContent = s.error || "";
  $("before").hidden = !formShown(st);
  $("afternext").textContent = afterNext(st);
  if(st=="recording") $("starterr").textContent = ""; // a refusal from before this recording no longer applies
  $("orphan").hidden = $("stoporphan").hidden = !s.orphan;
  if(s.orphan) $("orphan").textContent = "A recording an earlier panel started is still running, in " + s.orphan.folder +
    " (its window was closed; the recording went on). Stop it, or wait for it to end, before starting another.";
  $("checks").innerHTML = s.checks.map(c => "<li>"+tag(c.level=="block"?"stops the start":c.level=="warn"?"warning":"ok",
    c.level=="block"?"bad":c.level=="warn"?"warn":"ok")+" "+esc(c.text)+(c.action=="pause-updates"?' <button onclick="pauseUpdates(this)">Pause Windows Update</button>':c.action=="linux-setup"?' <button onclick="linuxSetup(this)">Fix</button>':
    String(c.action||"").startsWith("older-calibration:")?' <button data-refused="'+esc(c.action.slice(18))+'" onclick="olderCalibration(this)">Use the older one</button>':"")+"</li>").join("");
  renderSwitches(s.switches); renderModels(s.models); renderAnimals(s.animals);
  $("allcamsbox").hidden = s.video === false; if(!allCamsPicked) $("allcams").checked = !!s.fields.all_cameras; // the config's, until it is clicked
  $("allcamsnote").textContent = allCamsNote(!!(s.devices && s.devices.pico));
  // Video off: no cameras record (the next recording's, or the one recording now)
  const L0v = s.launcher; $("cams").hidden = (L0v && L0v.video === false) || (!L0v || ["done","failed"].includes(L0v.state)) && s.video === false;
  const LP = s.led_power; ledPower = LP; $("ledlast").hidden = !LP;
  if(LP) $("ledlast").innerHTML = "At Start, the page asks for each LED's power at the fiber tip"+(LP.last && LP.last.leds ? ". Last confirmed "+
    esc(confirmedWhen(LP.last.at))+": "+LP.last.leds.map(ledText).join("; ") : "")+".";
  const LM = L.live_models; $("usedmodels").textContent = (LM && LM.centroid ? base(LM.centroid)+" + "+base(LM.instance) : "") +
    (LM && LM.animals ? (LM.centroid ? " · " : "")+LM.animals+" animal"+(LM.animals==1?"":"s") : "");
  const lengths = s.lengths || []; $("lengthbox").hidden = !lengths.length;
  if(lengths.length && $("length").options.length != lengths.length){ $("length").innerHTML = lengths.map(l => '<option value="'+l.seconds+'">'+esc(l.name)+'</option>').join(""); }
  if(lengths.length && document.activeElement != $("length")) $("length").value = String(s.length);
  renderBouts(s.bouts);
  const L0 = lengths.find(l => l.seconds == s.length); $("plantext").textContent = L0 ? L0.text + (L0.videoFolder ? ", into "+L0.videoFolder : "") : "";
  // Another length (or experiment) picked: what was typed into the copy box stays with the one left, for when it is
  // picked again. A length with a copy folder of its own (pico.lengths' copyTo) has a box of its own; the others share one
  const lenKey = s.config + "|" + (L0 ? L0.seconds : ""), lenMoved = lenKey != copyLen && document.activeElement != $("copyto");
  if(lenMoved && copySlot && $("copyto").value != copyGiven) copyTyped[copySlot] = $("copyto").value;
  if(refill){ refill = false; // another experiment picked: its config's fields, where it has them (what was typed stays otherwise)
    if(s.fields.experiment) $("experiment").value = s.fields.experiment; if(s.fields.animal_ids) $("ids").value = s.fields.animal_ids;
    $("copyto").value = copyGiven = s.fields.copy_to||""; $("copydelete").checked = !!s.fields.copy_delete; } // the copy destination is each config's own
  if(!$("experiment").dataset.set){ $("experiment").value = s.fields.experiment||""; $("ids").value = s.fields.animal_ids||""; $("copyto").value = copyGiven = s.fields.copy_to||""; $("copydelete").checked = !!s.fields.copy_delete; $("experiment").dataset.set=1; }
  $("copydeletenote").style.color = $("copydelete").checked ? "var(--bad)" : "";
  // The length picked (or the page opened on it) fills the box: what was typed for it on this page, else for a length
  // with its own copyTo what the last Start had for it (copyBox, that copyTo unless changed there), else the config's
  if(lenMoved){ copySlot = L0 ? s.config + "|" + (L0.copyTo ? L0.seconds : "*") : ""; // no lengths: the config's, as refill
    if(L0) $("copyto").value = copyGiven = copySlot in copyTyped ? copyTyped[copySlot] :
      L0.copyTo ? (L0.copyBox != null ? L0.copyBox : L0.copyTo) : s.fields.copy_to||"";
    copyLen = lenKey; }
  // The server checks the room in the folder the box holds, which Start copies into: told whenever that changes (not
  // while it is being typed in, so a share half typed isn't looked for)
  const box = $("copyto").value.trim();
  if(document.activeElement != $("copyto") && box !== s.fields.copy_box && box !== copyAsked){
    copyAsked = box; post("/check", {copy_to: box}).finally(() => { copyAsked = null; }); }
  renderCopies(s.copies || {jobs: []}, L.folder, st);
  $("during").hidden = !(st=="recording" || st=="stopping" || st=="starting live");
  $("disk").textContent = s.disk.free_gb!=null ? Math.round(s.disk.free_gb)+" GB" : "-";
  // With a Pico's plan: what the rest of it still needs (SpikeGLX and the videos, estimated), not hours at the rate so far
  const D_ = s.disk, short = D_.plan_left_gb!=null && D_.free_gb!=null ? D_.plan_left_gb - D_.free_gb : null;
  $("diskleft").innerHTML = D_.plan_left_gb!=null ? "the rest of the plan needs about "+Math.round(D_.plan_left_gb).toLocaleString()+" GB (an estimate)"+
    (short > 0 ? '<br><span class="err">'+Math.round(short).toLocaleString()+" GB short</span>" : "") :
    D_.hours_left!=null ? "about "+D_.hours_left+" h at this rate" : "";
  renderDrives(D_);
  const T = H.tracking; $("good3d").textContent = T && T.good3d!=null ? T.good3d+" of "+T.animals : "-";
  const parts = Object.assign({}, L.parts||{}); if((L.live||[]).length) parts["campy-live"] = L.live[L.live.length-1];
  // campy-box's task (the config's box: section): its trial, its state and each sensor's count, from its status file
  const BX = L.box; $("boxtile").hidden = !BX;
  if(BX){
    $("boxtrial").textContent = BX.waiting ? "Waiting" : "Trial "+(BX.trial||0)+(BX.trials ? " of "+BX.trials : "");
    $("boxstate").textContent = (BX.task ? BX.task+": " : "") + (BX.ended ? "ended ("+BX.ended+")" : BX.waiting ? "starts with the first camera frame" : "state "+(BX.state||"-"));
    $("boxcounts").textContent = Object.entries(BX.inputs||{}).map(([n,c]) => n+" "+c).join(" · ") + (BX.watchdog ? " · watchdog "+BX.watchdog : "");
  }
  $("programs").innerHTML = Object.entries(parts).map(([n,p]) => tag(p.state, p.state=="running"?"ok":p.exit_code?"bad":"warn")+" "+esc(PROGRAMS[n] || n)).join("<br>") || "-";
  const R = s.recording || {}, counters = {}; (R.cameras||[]).forEach(c => counters[c.name] = c);
  const cams = H.cameras || [];
  if(cams.length != thumbs){ thumbs = cams.length; $("cams").innerHTML = cams.map((c,i) => '<div class="card cam"><div class="ph" id="ph'+i+'"></div><img id="th'+i+'" alt="'+esc(c.name)+'" hidden><div id="cm'+i+'"></div></div>').join(""); }
  // No picture until a camera's first frame (in ChronicRecord sessions, the Pico's first pulse): a line, not a broken image
  const noPulses = !!(s.devices && s.devices.pico && !s.devices.pico_started);
  cams.forEach((c,i) => { const k = counters[c.name] || {}, first = (c.frame||0) > 0;
    $("th"+i).hidden = !first; $("ph"+i).hidden = first;
    if(!first) $("ph"+i).textContent = st=="recording" || st=="starting" ? (noPulses ? "No picture yet: the camera waits for the Pico's pulses" : "No picture yet: waiting for its first frame") : "No picture";
    $("cm"+i).innerHTML = '<div class="row" style="margin-top:6px"><b class="grow">'+esc(c.name)+'</b>'+(c.problems.length ? c.problems.map(p => tag(p,"warn")).join(" ") : c.paused_s!=null ? tag("PAUSED "+dur(c.paused_s),"muted") : tag("OK","ok"))+'</div>'+
      '<div class="muted">'+(c.fps!=null?c.fps.toFixed(1):"-")+' frames/s · frame '+(c.frame||0).toLocaleString()+
      (k.dropped!=null?' · '+k.dropped+' dropped':'')+(k.write_queue_s!=null?' · queue '+k.write_queue_s.toFixed(1)+' s':'')+'</div>'; });
  const warn = [];
  const lines = t => esc(t).replace(/\n/g, "<br>"); // several cameras at once: a line each
  (s.alerts.open||[]).forEach(a => warn.push(tag(a.severity||"now", a.severity=="critical"?"bad":"warn")+" "+lines(a.text)));
  cams.forEach(c => c.sentences.forEach(t => warn.push(tag("now","warn")+" "+esc(t))));
  ((T||{}).alerts||[]).forEach(t => warn.push(tag("3D","warn")+" "+esc(t)));
  (s.problems||[]).slice(-3).forEach(p => warn.push(tag(p.time.slice(11,19),"bad")+" "+esc(p.text)));
  (s.alerts.resolved||[]).forEach(a => warn.push('<span class="muted">'+esc(a.time.slice(11,19))+" resolved: "+lines(a.text)+"</span>"));
  $("warnings").innerHTML = warn.length ? warn.map(w => "<li>"+w+"</li>").join("") : '<li class="muted">None</li>';
  $("nmarks").textContent = s.bookmarks.length ? s.bookmarks[0].number : 0;
  $("lastmark").textContent = s.bookmarks.length ? "last at "+s.bookmarks[0].time : "";
  $("marks").innerHTML = s.bookmarks.map(m => "<li class=muted>"+m.number+" at "+m.time+", frame "+(m.frame!=null?m.frame.toLocaleString():"-")+(m.note?": "+esc(m.note):"")+"</li>").join("");
  const P = L.post || {};
  $("after").hidden = !(st=="post" || (["done","failed","ready","finishing"].includes(st) && L.folder));
  // What went wrong in it, from the files in its folder: until the next recording starts, and after the page or the panel is opened again
  const SM = s.summary, hurt = SM && ["warn","bad"].includes(SM.level);
  const AQ = (L.parts||{}).acquire || {};
  $("afterwhen").textContent = AQ.ended ? "Ended at "+when(AQ.ended)+(rec.elapsed_s!=null ? ", after "+mins(rec.elapsed_s) : "") : "";
  $("summaryhead").hidden = !SM;
  $("aftertitle").textContent = afterTitle(st, L, hurt);
  $("summary").innerHTML = SM ? SM.lines.map(summaryLine).join("") : "";
  $("summarynote").hidden = !SM || SM.level == "ok";
  const CJ = ((s.copies||{}).jobs||[]).find(j => L.folder && j.folder == L.folder);
  // The panel's own copy, in the background: copying (with how far it has got), waiting behind another, done or failed
  if(CJ) P.copy = {state: ["done","failed","copying"].includes(CJ.state) ? CJ.state : "waiting", message: copyText(CJ), bar: copyBar(CJ)};
  // Every step, in order: the running one with its latest line, time so far and progress; those with nothing to do greyed
  const plan = (L.post_plan || STEP_ORDER).filter(k => STEPS[k]);
  $("post").innerHTML = plan.map(k => { const e = P[k];
    if(!e) return "<li class=muted>"+STEPS[k]+(st=="post"?": waiting":"")+"</li>";
    if(e.state=="running"){ const t = since(e.time);
      return "<li>"+tag("running","warn")+" <b>"+STEPS[k]+"</b>"+(t!=null ? " <span class=muted>"+dur(t)+" so far</span>" : "")+(e.message ? ": "+esc(String(e.message).replace(/^\[\d+ s\] /, "")) : "")+
        (e.fraction!=null && e.fraction > 0 ? '<div class="bar copybar"><div style="width:'+(100*e.fraction).toFixed(0)+'%"></div></div>' : "")+"</li>"; }
    const idle = e.state=="skipped" && NOTHING.test(e.message||"");
    return "<li"+(idle ? " class=muted" : "")+">"+stepTag(e, idle)+" "+STEPS[k]+": "+esc(e.message)+(e.bar||"")+"</li>"; }).join("");
  if(st=="post"){ // the header: which step of how many, and a bar of the whole
    const G = postProgress(P, plan);
    $("clock").innerHTML = "<b>Step "+G.i+" of "+G.n+"</b> <span class=muted>"+(G.running ? esc(STEPS[G.running]) : "starting")+
      (G.running && since(P[G.running].time)!=null ? " · "+dur(since(P[G.running].time)) : "")+"</span>";
    $("progress").style.width = (100*G.fraction).toFixed(0)+"%";
  }
}
let typeSig = "", listSig = "", choosing = false, refill = false;
const PROGRAMS = {acquire: "Cameras and video files (campy-acquire)", view: "Viewer window", watch: "Alerts (campy-watch)",
  box: "Operant box (campy-box)",
  "campy-live": "Live tracking (campy-live)"};
const STEPS = {remux: "Video files", join: "Joined video files", align: "Cameras on the trigger's timeline", calibrate: "Calibration (calibrat3)",
  moved: "Cameras that moved", cage: "Cage from the box's grid", audio: "Audio on the frames' clock", export: "Tracking files for LUC3D",
  match: "Matched copies of the videos", copy: "Copy", run: "Extra commands"};
const STEP_ORDER = ["remux","join","align","calibrate","moved","cage","audio","export","match","copy","run"];
const FINISHED = ["done","skipped","failed"];
function stepTag(e, idle){
  // A step's tag. level "warn": it is done, and what it says is to be read (a camera that moved): never green
  if(e.state=="done" && e.level=="warn") return tag("done, but read this", "warn");
  return tag(e.state, e.state=="done"||e.state=="copying" ? "ok" : e.state=="failed" ? "bad" : idle ? "" : "warn"); }
function since(iso){ const t = Date.parse(iso); return isNaN(t) ? null : Math.max(0, (Date.now() - t) / 1000); }
// Steps with nothing to do: shown greyed, with why
const NOTHING = /not a calibration recording|no camera's video is in more than one file|campy-live did not run|no commands|no copy\.to|calibrate is off|moved is off|cage is off|match is off|nothing to match|has a cage already|^a calibration recording|tracked in 2D only|with --cage off/;
function postProgress(P, plan){
  // How far the steps after the recording have got: finished steps, plus the running one's own progress (half way
  // when it doesn't say). {n, i (1-based, the running one), running, fraction}
  const n = plan.length; let done = 0, running = null;
  plan.forEach(k => { const e = P[k]; if(e && FINISHED.includes(e.state)) done++; else if(e && e.state=="running") running = k; });
  const part = running ? (P[running].fraction!=null && P[running].fraction > 0 ? P[running].fraction : 0.5) : 0;
  return {n, i: Math.min(n, done + 1), running, fraction: n ? Math.min(1, (done + part) / n) : 0};
}
function mins(s){ // 80 s as "1 min 20 s", 4000 s as "1 h 6 min"
  s = Math.round(s); const h = Math.floor(s/3600), m = Math.floor(s%3600/60);
  return h ? h+" h "+m+" min" : m ? m+" min"+(s%60 ? " "+s%60+" s" : "") : s+" s";
}
function when(iso){ // an ISO time as 2:40 PM (with the day, when not today)
  const d = new Date(iso); if(isNaN(d)) return "";
  const t = d.toLocaleTimeString([], {hour:"numeric", minute:"2-digit", hour12:true});
  return d.toDateString()==new Date().toDateString() ? t : d.toLocaleDateString([], {month:"short", day:"numeric"})+", "+t;
}
function renderTypes(T, st, s){
  $("typebox").hidden = !T; if(!T) return;
  // Changed only while nothing records: no recording, no earlier panel's, no Pico or SpikeGLX left running, no campy-aim open
  const aimOpen = !!(s.aim && ["starting","open"].includes(s.aim.state));
  const idle = ["ready","done","failed"].includes(st) && !s.orphan && $("left").hidden && !aimOpen;
  const list = T.favorites.slice(); if(!list.some(x => x.path == T.chosen)){ const c = T.all.find(x => x.path == T.chosen); if(c) list.push(c); }
  const sig = JSON.stringify([list.map(x => [x.path, x.title]), T.chosen]);
  if(sig != typeSig && document.activeElement != $("type")){ typeSig = sig;
    $("type").innerHTML = list.map(x => '<option value="'+esc(x.path)+'">'+esc(x.title)+'</option>').join(""); $("type").value = T.chosen; }
  $("type").disabled = !idle || choosing;
  const cur = T.all.find(x => x.path == T.chosen);
  if(!choosing) $("typetext").textContent = (cur ? cur.file : "") + (idle ? "" : aimOpen ? " · another experiment can be picked once campy-aim is closed" : " · another experiment can be picked once nothing is recording");
  $("typefolder").textContent = T.folder;
  if($("typelist").hidden) return;
  const lsig = JSON.stringify([T.all, T.chosen, idle]);
  if(lsig == listSig) return; listSig = lsig;
  $("types").innerHTML = T.all.map((x,i) => '<li><button class="star" data-star="'+i+'" title="'+(x.favorite ? "Take it off" : "Add it to")+' the Experiment list">'+(x.favorite ? "\u2605" : "\u2606")+'</button>'+
    '<span><b>'+esc(x.title)+'</b> <span class="muted mono">'+esc(x.file)+'</span>'+(x.error ? '<br><span class="err">'+esc(x.error)+'</span>' : "")+'</span>'+
    (x.path == T.chosen ? tag("in use","ok") : x.error ? "" : '<button data-use="'+i+'"'+(idle ? "" : " disabled")+'>Use</button>')+'</li>').join("") ||
    '<li class="muted">No config (*.yaml, *.yml) in this folder.</li>';
  $("types").querySelectorAll("[data-star]").forEach(b => { const x = T.all[+b.dataset.star]; b.onclick = async () => {
    const e = await post("/favorite", {path: x.path, on: !x.favorite}); $("typeerr").textContent = e || ""; listSig = ""; tick(); }; });
  $("types").querySelectorAll("[data-use]").forEach(b => { b.onclick = () => chooseType(T.all[+b.dataset.use].path); });
}
async function chooseType(path){
  choosing = true; $("type").disabled = true; $("typetext").textContent = "Loading the experiment's config and its checks…";
  const e = await post("/type", {path}); choosing = false; $("typeerr").textContent = e || "";
  if(!e){ refill = true; allCamsPicked = false; modelSig = ""; switchSig = ""; boutSig = ""; typeSig = ""; listSig = ""; $("length").innerHTML = ""; $("starterr").textContent = ""; }
  typeSig = ""; tick();
}
function base(p){ return String(p||"").split(/[\\/]/).filter(x => x).pop() || ""; }
function gb(b){ return b==null ? "?" : (b/1e9).toFixed(1); }
function speedText(b){ const m = b/1e6; return (m >= 10 ? Math.round(m) : m >= 1 ? m.toFixed(1) : m.toFixed(2))+" MB/s"; }
function copyRate(j, what){
  // The copy's speed lately (the server's, over its last 20 s or so: a slowdown shows), or how long nothing more has
  // been done; nothing while it can't say (just begun, or done and ending)
  if(j.stalled_s!=null) return ", nothing "+what+" for the last "+dur(j.stalled_s);
  return j.speed!=null ? " at "+speedText(j.speed) : "";
}
function inUse(V){ return (V.find(v => v.now) || {}).version || "the one in use"; }
function renderNewer(U, st, left, V){ // a newer campy is out (campy/update.py): said only while nothing records, nor is left
  // running (an earlier panel's recording, the Pico, SpikeGLX). V: the versions on this computer
  $("newer").hidden = !(U && formShown(st) && !left); if($("newer").hidden) return;
  const here = V.some(v => v.version == U.latest);
  $("newertitle").textContent = "campy " + U.latest + (here ? " is on this computer, not in use yet" : " is out");
  $("newertext").textContent = U.text + (here ? " You can switch between them at any time." : " Installing " + U.latest + " leaves " + inUse(V) + " as it is: both stay on this computer, and you can switch between them at any time.");
  $("newergo").textContent = here ? "Use " + U.latest + "…" : "Install " + U.latest + " next to " + inUse(V);
  $("newergo").title = "It says first what using it will change, and asks";
  $("newerwhat").href = U.url; $("newerhow").href = U.how;
}
let versOpen = false, versSig = "";
function renderVersions(V, U, st){ // the list behind the version number
  $("vers").hidden = !versOpen; $("version").setAttribute("aria-expanded", versOpen); if(!versOpen) return;
  const idle = formShown(st), more = U && !V.some(v => v.version == U.latest) ? U.latest : null;
  const sig = JSON.stringify([V, more, idle]); if(sig == versSig) return; versSig = sig;
  $("verslist").innerHTML = (more ? "<li><b>"+esc(more)+"</b> is out <button data-new"+(idle ? "" : " disabled")+">Install next to "+esc(inUse(V))+"</button></li>" : "")+
    V.map((v, i) => "<li>"+(v.now ? tag("in use", "ok")+" " : "")+"<b>"+esc(v.version)+"</b> "+(v.now ? "" : '<button data-v="'+i+'"'+(idle ? "" : " disabled")+">Use "+esc(v.version)+"</button> ")+'<span class="mono muted note">'+esc(v.folder)+"</span></li>").join("");
  const go = async (path, b) => { const e = await post(path, b); $("verserr").textContent = e || ""; if(!e) versOpen = false; tick(); };
  $("verslist").querySelectorAll("[data-v]").forEach(b => { b.onclick = () => go("/update-use", {folder: V[+b.dataset.v].folder}); });
  $("verslist").querySelectorAll("[data-new]").forEach(b => { b.onclick = () => go("/update"); });
}
const RELEASES = "https://github.com/olinesn/campy/releases/tag/v", AGAIN = "click the version number at the top right of this page";
function updText(P, E){ // the card's title and its body (HTML), for a version being asked for (P) or a switch that ended (E)
  const some = L => "<ul>"+L.map(x => "<li>"+tag("not","warn")+" "+esc(x)+"</li>").join("")+"</ul>";
  if(P && P.state=="preparing") return ["Getting campy "+P.to+" ready", "<div class='prog' role='progressbar' aria-valuemin='0' aria-valuemax='100' aria-valuenow='"+Math.round(100*(P.part||0))+"'><i style='width:"+Math.round(100*(P.part||0))+"%'></i></div><p>"+esc(P.text)+"…</p><p class='muted'>Nothing is changed yet. You can start a recording: that stops this.</p>"];
  if(P && P.state=="refused") return ["campy "+P.to+" can't be used from here", "<p>"+esc(P.text)+"</p>"+(P.unfit ? "<p>Stay with the version you have for now, and don't update by hand: campy would stop working here. If it names a config of yours, change what it says, press OK, then try again. Otherwise tell campy's developers.</p>" : "")];
  if(P && P.state=="closing") return ["Switching to campy "+P.to, "<p>The panel closes, and the installer opens here…</p>"];
  if(P) return ["Use campy "+P.to+" now?", "<p>campy <b>"+esc(P.to)+"</b> is on this computer. campy <b>"+esc(P.from)+"</b> stays too, untouched"+(P.kind=="update" ? ". If you don't like "+esc(P.to)+", you can go back" : ". You can switch again")+" at any time: "+AGAIN+".</p>"+
    "<p class='muted'>To switch, the panel closes for a minute or two, and the installer takes its place in this tab: it shows how far it is, can be stopped, and opens the panel again. No recording can start meanwhile. Your configs, profiles, calibrations and models stay as they are.</p>"+
    "<h3>Settings whose default is different</h3><ul>"+(P.defaults==null ? "<li>"+tag("read","warn")+" They could not be read: see What changed.</li>" : P.defaults.length ? P.defaults.map(d => "<li>"+tag("read","warn")+" <b>"+esc(d.key)+"</b>: "+esc(d.was)+" now, "+esc(d.now)+" with "+esc(P.to)+", where a config doesn't set it. "+esc(d.effect)+"</li>").join("") : "<li>"+tag("none","ok")+" Your recordings are made as before.</li>")+"</ul>"+
    "<h3>What will run it</h3><ul>"+P.envs.map(e => "<li>"+tag("ok","ok")+" "+esc(e.label)+(e.packages.length ? ", with "+esc(e.packages.join(", "))+" added" : "")+"</li>").join("")+"</ul>"+(P.notes.length ? "<h3>Good to know</h3>"+some(P.notes) : "")];
  const lost = (E.lost||[]).length ? "<p>This worked before and doesn't now:</p>"+some(E.lost) : "", notes = (E.notes||[]).map(n => "<p>"+esc(n)+"</p>").join(""), log = "<p class='muted note'>Its log: "+esc(E.log)+"</p>";
  if(E.ok) return ["campy "+E.to+" is in use"+(E.kind=="back" ? " again" : ""), "<p>campy "+esc(E.from)+" is still on this computer. "+(E.back ? "If you don't like "+esc(E.to)+", go back to it here, or later: " : "To use it again: ")+AGAIN+".</p>"+lost+notes+log];
  if(E.sure) return ["campy "+E.to+" is not in use: it is still "+E.at, "<p>"+esc(E.why)+"</p>"+lost+(E.checked && !lost ? "<p>campy "+esc(E.at)+" was checked, and works as before.</p>" : "")+notes+log];
  return ["Switching to campy "+E.to+" didn't finish", "<p>"+esc(E.why)+"</p><p>A Python environment may be without campy now. Both versions are complete on this computer: "+(E.back ? "press Go back to "+esc(E.back.version)+" before you record" : "ask for help before you record, with the log")+".</p>"+(E.command ? "<p class='muted'>If that doesn't work, close the panel and type this in a terminal, with campy's environment active: <span class='mono'>"+esc(E.command)+"</span></p>" : "")+log];
}
let updSig = "";
function backTo(E, V){ // the versions that Go back offers: the one before, first chosen, and with more than two here all the others
  return [E.back].concat(V.filter(v => v.version != E.to && v.folder != E.back.folder));
}
function renderUpdate(P, E, st, V){
  const show = formShown(st) && (P || E); $("upd").hidden = !show; if(!show) return;
  const sig = JSON.stringify([P, E, V]); if(sig == updSig) return; updSig = sig;
  const [title, body] = updText(P, P ? null : E), done = !P;
  $("updtitle").textContent = title; $("updbody").innerHTML = body; $("upderr").textContent = "";
  $("upd").classList.toggle("bad", done ? !E.ok : P.state=="refused");
  $("updyes").hidden = !(P && P.state=="ready"); $("updyes").textContent = P ? "Use "+P.to+" now" : "";
  // (A switch that didn't finish has no OK: it stays said until every environment has a whole campy)
  $("updno").hidden = P ? P.state=="closing" : !E.sure; $("updno").textContent = done || P.state=="refused" ? "OK" : P.state=="preparing" ? "Cancel" : "Not now";
  const to_ = done && E.back ? backTo(E, V) : [], many = to_.length > 1; // a list where there is a choice, else the button says which
  $("updback").hidden = !to_.length; $("updback").textContent = many ? "Go back to" : to_.length ? "Go back to "+to_[0].version : "";
  $("updpick").hidden = !many; $("updpick").innerHTML = to_.map((v, i) => '<option value="'+esc(v.folder)+'">'+esc(v.version)+(many && !i ? " (used before)" : "")+"</option>").join("");
  const to = done ? (E.kind=="back" ? null : E.to) : P.kind=="back" ? null : P.to; $("updwhat").hidden = !to; if(to) $("updwhat").href = RELEASES + to;
  $("updhow").hidden = !(P && P.state=="refused"); if(P && P.help) $("updhow").href = P.help;
  for(const b of ["updyes","updno","updback","updpick"]) $(b).disabled = false;
}
// TAB.updating: when this tab last knew that the panel closes for the installer (ms): it is not gone
function formShown(st){ return st=="ready" || st=="done" || st=="failed"; } // the start form, above
function afterNext(st){
  // The after-recording card's last sentence: while the steps run, the start form is hidden and Start is refused
  return formShown(st) ? "You can start the next recording above at any time." : "You can start the next recording once these steps are done.";
}
function summaryLine(x){
  // A line of How it went (endsummary.Summary). note: what couldn't be checked, in no colour: neither fine nor a problem
  const [text, kind] = {ok: ["ok", "ok"], note: ["not checked", "calib"], bad: ["problem", "bad"]}[x.level] || ["warning", "warn"];
  return "<li>"+tag(text, kind)+" "+esc(x.text)+"</li>";
}
function afterTitle(st, L, hurt){
  // The after-recording card's title. A start that failed before the cameras opened (L.clean.nothing, post.NothingRecorded)
  // says so: no recording to look for, here or in the copy folder (two were taken for lost videos, 2026-12-17)
  // A calibration recording (launcher.json's calibrationRecording) says so here too, as beside its folder (whereLine)
  const C = L.clean, cal = !!(L.folder && L.calibrationRecording);
  if(st=="post") return cal ? "After the calibration recording" : "After the recording";
  if(C && C.nothing) return "Previous start: " + C.nothing + ". Not copied; its logs stay on this computer.";
  return (cal ? "Previous calibration recording: " : "Previous recording: ") + (C ? (C.clean ? "every camera recorded to the end" + (hurt ? ", with problems" : "") :
    "it didn't end cleanly: " + (C.why||"").split(";")[0] + (String(C.why||"").includes(";") ? "; ..." : "")) :
    L.state=="done" ? "campy-acquire ended" : L.state || "");
}
const ALARM_EVERY_MS = 10000, ALARM_OFF_KEY = "campy-panel-alarm-off";
let failAlarm = {key: null, at: null}, alarmAudio = null;
function stopShown(st){
  // Stop, from when campy-session has started (its checks, SpikeGLX's run and RECORDER, campy-live loading its models,
  // campy-box setting its board up: a Stop then ends the start, with nothing recorded) to the recording's end. Before
  // December 2026 it showed only once the cameras recorded
  return ["checking","preparing","starting live","recording","stopping"].includes(st);
}
function stopAsked(s){
  // Whether Stop was asked of this recording, or of its start: not of the last recording, whose status the page has
  // (its launcher) until this one has made its folder
  const L = s.launcher || {};
  return !!(L.state == s.state && L.recording && L.recording.stop_asked);
}
function stopText(st, D){
  // The Stop dialog's text, with a Pico, SpikeGLX or RECORDER
  const P = D.pico, on = P && P.alive && D.pico_started;
  if(!["recording","stopping"].includes(st)){ // campy-acquire hasn't started: the start ends
    const also = [D.spikeglx ? "SpikeGLX's run" : "", D.audio ? "RECORDER" : ""].filter(x => x);
    return "The cameras haven't started recording: the start stops, and nothing is recorded"+(also.length ? " ("+also.join(" and ")+" stop"+(also.length > 1 ? "" : "s")+" too)" : "")+".";
  }
  return on ? (P.bout ? "After this bout: the Pico finishes bout "+P.bout+" (its gate falls on time, so SpikeGLX's file closes as planned), then campy and SpikeGLX stop." : "After this bout: the Pico is between bouts, so it stops at once, before the next bout starts, then campy and SpikeGLX stop.")+" Now: the Pico stops at once, then campy, then SpikeGLX." :
    "campy stops (each camera closes its video)"+(D.spikeglx?", then SpikeGLX's run":"")+".";
}
function allCamsNote(pico){
  // What "Start only if every camera is ready" does here. A Pico starts only once every camera is ready, ticked or not
  return "Ticked: if a camera isn't ready, nothing is recorded, and this page says which one and why. "+
    (pico ? "Not ticked: the recording waits, but the Pico starts only once every camera is ready." : "Not ticked: the cameras that are ready record, without the others.")+
    " A change is for the next recording only.";
}
function failedStart(st, L){
  // The red banner over the page after a start that recorded nothing (L.clean.nothing, post.NothingRecorded), until the
  // next Start. The after-recording card alone was easy to miss: on 2026-12-17 a trial was run after a start that had
  // failed 1 s in, with nothing recording it. null when there is none
  // A start stopped on purpose (the page's Stop, Ctrl-C: its state "stopped") didn't fail, and sounds no alarm
  const C = L.clean;
  if(st != "ready" || !C || !C.nothing || !L.folder || L.state == "stopped") return null;
  const P = (L.problems||[])[0], t = P && P.time ? when(P.time) : "";
  return {key: L.folder, title: "NOT RECORDING: the last start failed",
    text: "The start"+(t ? " at "+t : "")+" "+String(C.nothing).replace(/^nothing was recorded/, "recorded nothing").replace(/^no recording was made/, "made no recording")+
      ". "+(String(C.nothing).includes("requireAllCameras") ? "Have the camera fixed, then press Start recording again."+((L.devices||{}).pico ? "" : " To record without it, untick \"Start only if every camera is ready\" first.") :
      "No camera recorded and live tracking never ran. Press Start to try again.")};
}
function alarmDue(key, off, at, now){
  // Whether a failed start's alarm sounds now: at once, then every ALARM_EVERY_MS, until "Stop the alarm" is pressed for
  // it (off: the key it was pressed for) or the banner goes (the next Start)
  return !!key && key !== off && (at == null || now - at >= ALARM_EVERY_MS);
}
function alarmOff(){ try { return localStorage.getItem(ALARM_OFF_KEY); } catch(e) { return null; } }
function renderFailedStart(st, L){
  // The banner, the tab's title and the alarm. "Stop the alarm" is kept in the browser, so a reload doesn't sound it again
  const F = failedStart(st, L);
  $("failstart").hidden = !F; if(!F) return;
  $("failtitle").textContent = F.title; $("failtext").textContent = F.text;
  if(F.key !== failAlarm.key) failAlarm = {key: F.key, at: null};
  const off = alarmOff(), now = Date.now();
  if(alarmDue(F.key, off, failAlarm.at, now)){ failAlarm.at = now; alarmSound(); }
  $("failok").hidden = F.key === off;
  document.title = "NOT RECORDING · campy panel";
}
function alarmSound(){ // three falling tones, louder and harsher than chime's. Browsers play it once the page has had a click (Start)
  try { alarmAudio = alarmAudio || new (window.AudioContext||window.webkitAudioContext)(); if(alarmAudio.state == "suspended") alarmAudio.resume();
    [880, 660, 440].forEach((f, i) => { const t = alarmAudio.currentTime + 0.25*i, o = alarmAudio.createOscillator(), g = alarmAudio.createGain();
      o.type = "square"; o.frequency.value = f; g.gain.setValueAtTime(0.3, t); g.gain.exponentialRampToValueAtTime(0.001, t+0.22);
      o.connect(g); g.connect(alarmAudio.destination); o.start(t); o.stop(t+0.23); }); } catch(e) {}
}
function copyText(j){
  if(j.state=="copying" && j.phase=="checking") return "checking the copy byte for byte: "+gb(j.checked_bytes)+" of "+gb(j.check_bytes)+" GB read back"+copyRate(j, "read back")+", "+dur(j.seconds||0)+copyEta(j);
  if(j.state=="copying" && j.phase=="deleting") return "every file the same in the copy: deleting it from this computer";
  if(j.state=="copying" && j.phase=="finishing") return "every file the same in the copy: copying its logs";
  if(j.state=="copying") return "copying into "+j.to+": "+gb(j.done_bytes)+" of "+gb(j.bytes)+" GB"+copyRate(j, "copied")+", "+dur(j.seconds||0)+copyEta(j);
  if(j.state=="waiting") return "waits for the copies before it, into "+j.to+(j.delete ? ", then deleted here once checked" : "");
  return j.message || j.state;
}
function copyCheck(j){
  // What the byte-for-byte check found, and what became of the folder here: tags beside the copy's state
  let t = "";
  if(j.mismatched) t += " "+tag(j.mismatched+" not the same", "bad");
  else if(j.verified!=null && j.state=="done") t += " "+tag("verified", "ok");
  if(j.state=="done" && j.delete) t += " "+(/deleted from this computer/.test(j.message||"") ? tag("deleted here", "ok") : tag("kept here", "warn"));
  return t;
}
function copyEta(j){
  // How long the rest of the copy (or of its check) takes at its speed lately (the server's eta_s, once it has one),
  // and the clock time it should end; none while it is stalled
  const left = j.stalled_s!=null ? null : etaLeft(j); if(left==null) return "";
  const m = Math.round(left/60), end = clockAt(Date.now() + left*1000);
  return ", " + (left < 60 ? "under a minute" : m < 60 ? "about "+m+" min" : "about "+Math.floor(m/60)+" h "+(m%60)+" min") + " left (done around "+end+")";
}
function copyBar(j){
  // A copy under way: a bar of the bytes copied so far (none until its size is known), then of the bytes checked
  if(j.state=="copying" && j.phase=="checking" && j.check_bytes)
    return '<div class="bar copybar"><div style="width:'+Math.min(100, 100*(j.checked_bytes||0)/j.check_bytes).toFixed(1)+'%"></div></div>';
  if(j.state!="copying" || !j.bytes) return "";
  return '<div class="bar copybar"><div style="width:'+Math.min(100, 100*(j.done_bytes||0)/j.bytes).toFixed(1)+'%"></div></div>';
}
let plotSig = "";
function speedPlot(speeds){
  // The phase's speed since it began (the server's, between its looks every 3 s or so), as a small area under a line,
  // from 0 at the bottom to its peak at the top; time across. Nothing until there are two points
  if(!speeds || speeds.length < 2) return "";
  const W = 300, H = 40, t0 = speeds[0][0], span = Math.max(1, speeds[speeds.length-1][0] - t0);
  const peak = Math.max(1, ...speeds.map(p => p[1]));
  const xy = speeds.map(p => ((p[0]-t0)/span*W).toFixed(1)+","+(H - 2 - p[1]/peak*(H-4)).toFixed(1));
  return '<svg viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none" role="img" aria-label="Speed since it began, up to '+speedText(peak)+'">'+
    '<polygon points="0,'+H+' '+xy.join(" ")+' '+W+','+H+'" fill="var(--accent)" fill-opacity=".28"/>'+
    '<polyline points="'+xy.join(" ")+'" fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>'+
    '<div class="muted peak">since it began ('+dur(speeds[speeds.length-1][0])+') · peak '+speedText(peak)+'</div>';
}
function renderCopies(C, folder, st){
  const jobs = C.jobs || [];
  // Copies still to do, at the top of the page in every state (a new recording too) until the last is done: not only in
  // the Copies card, below the cameras while one records
  const now = jobs.filter(j => j.state=="copying"), queued = jobs.filter(j => j.state=="waiting");
  $("bgcopy").hidden = !now.length && !queued.length;
  // The big time left, top right: the copy under way (one at a time), not the ones waiting behind it
  followEta(now[0]); paintEta();
  // Under it, the speed since the phase began: a stall or a slow patch shows as a dip
  const speeds = now[0] && (now[0].phase=="copying" || now[0].phase=="checking") ? now[0].speeds : null, sig = JSON.stringify(speeds||[]);
  if(sig != plotSig){ plotSig = sig; const svg = speedPlot(speeds); $("bgetaplot").innerHTML = svg; $("bgetaplot").hidden = !svg; }
  $("bgcopytitle").textContent = now.length ? "Copying in the background" : "Copies waiting to start";
  // Said plainly: the copy is no reason to wait (it keeps going while the next one records)
  $("bgcopyok").textContent = ["ready","done","failed"].includes(st) ? "You can start a new recording now: the copy goes on beside it and doesn't disturb it." :
    ["recording","starting","checking","preparing","starting live","stopping"].includes(st) ? "It doesn't disturb this recording." : "";
  $("bgcopytext").innerHTML = now.map(j => "<div><b>"+esc(j.name)+"</b> "+esc(copyText(j))+copyBar(j)+"</div>").join("") +
    (queued.length ? '<div class="muted">'+(now.length ? "Then " : "")+queued.map(j => esc(j.name)).join(", ")+(queued.length==1 ? " waits" : " wait")+" to be copied.</div>" : ""); $("copies").hidden = !jobs.length && !C.close_when_copied;
  $("copywait").hidden = $("closenow").hidden = !C.close_when_copied;
  if(C.close_when_copied) $("copywait").textContent = C.pending ? "The panel closes by itself once these copies are done ("+C.pending+" left)." : "Closing…";
  $("copylist").innerHTML = jobs.map(j => "<li>"+tag(j.state, j.state=="done"?"ok":j.state=="failed"||j.state=="left"?"bad":"warn")+copyCheck(j)+" <b>"+esc(j.name)+"</b> "+esc(copyText(j))+copyBar(j)+"</li>").join("");
}
let modelSig = "";
// The switches (session.SWITCHES): a box for each part of the experiment the config has, drawn again only when they change
let switchSig = "";
function renderSwitches(W){
  W = W || []; $("switchbox").hidden = !W.length; const sig = JSON.stringify(W);
  if(sig == switchSig) return; switchSig = sig;
  $("switches").innerHTML = W.map(w => '<label'+(w.disabled ? ' class="muted" title="'+esc(w.disabled)+'"' : "")+'><input type="checkbox" data-switch="'+
    esc(w.name)+'"'+(w.on && !w.disabled ? " checked" : "")+(w.disabled ? " disabled" : "")+'>'+esc(w.label)+(w.disabled ? " ("+esc(w.disabled)+")" : "")+'</label>').join("");
  $("switches").querySelectorAll("input").forEach(b => b.onchange = async () => {
    b.disabled = true; const e = await post("/switch", {name: b.dataset.switch, on: b.checked});
    $("starterr").textContent = e || ""; switchSig = ""; tick(); }); }
// The animal count (live tracking): the panel's, unless the box is being typed in; the note under it says what it sets and
// whether the Animal IDs above count as many
let animalTyped = false;
function renderAnimals(A){
  $("animalbox").hidden = !A; if(!A) return;
  $("animals").max = A.most;
  if(document.activeElement != $("animals") && !animalTyped) $("animals").value = A.value;
  animalNote(); }
function animalNote(){
  const A = (last||{}).animals; if(!A) return;
  const n = Number($("animals").value), ids = $("ids").value.split(/[,;]/).map(x => x.trim()).filter(Boolean);
  let t = "Live tracking keeps this many identities in 3D (campy-live's --animals"+(A.max_instances!=null ? "; its --max-instances, "+
    A.max_instances+", is the config's" : ", and its --max-instances, one more with 3D")+"). Kept in the recording's session.json; this experiment's next panel starts from it.";
  if(A.config != A.value) t += " The config's: "+A.config+".";
  $("animalnote").innerHTML = esc(t) + (ids.length && Number.isInteger(n) && n > 0 && ids.length != n ?
    ' <span style="color:var(--warn)">'+esc(ids.length+" animal ID"+(ids.length==1?"":"s")+" above, "+n+" animal"+(n==1?"":"s")+
    " to track: is the count right?")+'</span>' : ""); }
function renderModels(M){
  $("modelbox").hidden = !M; if(!M) return;
  // The lists only when they change, so a list being opened isn't redrawn under the pointer
  const sig = JSON.stringify([M.sets, M.config, M.centroids.map(m => m.folder), M.instances.map(m => [m.folder, m.same])]);
  if(sig != modelSig && ![$("mset"), $("mcen"), $("mins")].includes(document.activeElement)){
    modelSig = sig;
    $("mset").innerHTML = (M.config ? '<option value="config">The config\'s pair</option>' : "") +
      M.sets.map(x => '<option value="'+esc(x.name)+'">'+esc(x.name)+'</option>').join("") + '<option value="">Other: pick them below</option>';
    const opt = (m, other) => '<option value="'+esc(m.folder)+'">'+(other ? "(other skeleton) " : "")+esc(m.name)+(m.date ? " · "+esc(m.date) : "")+'</option>';
    $("mcen").innerHTML = '<option value="" disabled>Pick a centroid model</option>' + M.centroids.map(m => opt(m, false)).join("");
    $("mins").innerHTML = '<option value="" disabled>Pick an instance model</option>' + M.instances.map(m => opt(m, !m.same && M.pick.centroid)).join("");
  }
  if(document.activeElement != $("mset")) $("mset").value = M.set || "";
  if(document.activeElement != $("mcen")) $("mcen").value = M.pick.centroid || "";
  if(document.activeElement != $("mins")) $("mins").value = M.pick.instance || "";
  const about = (list, folder) => { const m = list.find(x => x.folder == folder); return m ? esc(m.text) + (m.problems.length ? '<br><span class="err">'+esc(m.problems.join("; "))+'</span>' : "") : ""; };
  $("mcentext").innerHTML = about(M.centroids, M.pick.centroid); $("minstext").innerHTML = about(M.instances, M.pick.instance);
  $("mscan").textContent = (M.roots.length ? "Looked through "+M.roots.join(", ")+": "+M.scanned+" model"+(M.scanned==1?"":"s")+", "+M.scan_s+" s." :
    "To pick from more models, add panel: models: (their folders) to the config or its rig profile.") + (M.notes.length ? " "+M.notes.join("; ")+"." : "");
  $("mrescan").hidden = !M.roots.length;
}
let copyAsked = null; // the box's folder, while the server is being told it
let copyLen = ""; // the experiment and length whose copy folder the box was last given
// The copy box: its slot (the experiment and a length with a copyTo of its own, or "*" for the others), what the page
// last put in it, and what was typed for each slot left
let copySlot = "", copyGiven = "", copyTyped = {};
let boutSig = "", ledPower = null; // ledPower: the status's led_power, for the bout drawing's LED rows
// An LED row's last confirmed power (panel.led_power's names matched by colour: "Blue LED (465 nm)" for blue), or null
function ledPowerOf(colour){
  const leds = ((ledPower||{}).last||{}).leds || [];
  return leds.find(l => String(l.led).toLowerCase().includes(colour)) || null; }
// An LED row's name in panel.led_power ("Blue LED (465 nm)" for blue), for its wavelength, or null
function ledNameOf(colour){ return ((ledPower||{}).leds || []).find(n => String(n).toLowerCase().includes(colour)) || null; }
// The drawing of a bout: a row for each of the Pico's outputs, its time cut into stretches (5 s before the gate
// opens, with every output low; gate open to camera on, camera to the LEDs, the LEDs, LEDs to camera off, camera off
// to gate closed, to the next bout). Each stretch has its width whatever it lasts (a cartoon), with the time axis
// under it in seconds from the gate's opening (0 s); the LEDs' stretch is to scale in ms, with the camera's real
// pulses in it.
// The LEDs' own colours: 465 nm is about rgb(0, 146, 255) and 560 nm rgb(195, 255, 0), a yellow-green (as a spectrum
// is shown on a screen); in the light theme the same hues darker, to stand out on white
const LED_COLOUR = {blue: "var(--blueled)", yellow: "var(--yellowled)"};
// A stretch's length, rounded as the drawing says it: "235 s", "4.5 s", "30 ms"
function secs(t){ return t >= 9.95 ? Math.round(t).toLocaleString()+"\u00a0s" : t >= 0.9995 ? (+t.toFixed(1))+"\u00a0s" : (+(t*1000).toFixed(1))+"\u00a0ms"; }
function boutPicture(D){
  const b = D && D.bouts && D.bouts[0];
  $("boutpicbox").hidden = !b || !b.leds.length; if($("boutpicbox").hidden) return;
  const n = D.bouts[1], frame = 1 / D.fps, L = b.leds;
  // The LEDs' stretch: from a frame and a half before the first LED to a frame and a half after the last (within the camera)
  const z0 = Math.max(b.camera[0], L[0].on - 1.5*frame), z1 = Math.min(b.camera[1], L[L.length-1].off + 1.5*frame);
  const cuts = [-5, 0, b.camera[0], z0, z1, b.camera[1], b.gate[1], D.interval_s]; // from 5 s before the gate opens
  const weights = [1.6, 1, 1, 2.2, 1.6, 1, 1.4].map((w, i) => cuts[i+1] - cuts[i] > 1e-9 ? w : 0.12);
  const W = weights.reduce((a, w) => a + w, 0) * 100, H = 30, hi = 5, lo = 25;
  const starts = weights.reduce((a, w, i) => (a.push(a[i] + w*100), a), [0]);
  const x = t => { let i = cuts.findIndex((c, k) => k > 0 && t <= c + 1e-9); if(i < 1) i = t <= 0 ? 1 : cuts.length - 1;
    const a = cuts[i-1], c = cuts[i]; return starts[i-1] + (c > a ? (t - a) / (c - a) : 0) * weights[i-1]*100; };
  const wave = spans => { let d = "M0,"+lo; spans.forEach(([on, off]) => { const a = x(on).toFixed(1), c = Math.max(x(off), x(on)+1.2).toFixed(1);
    d += " L"+a+","+lo+" L"+a+","+hi+" L"+c+","+hi+" L"+c+","+lo; }); return d + " L"+W+","+lo; };
  const fill = (spans, colour) => spans.map(([on, off]) => '<rect x="'+x(on).toFixed(1)+'" y="'+hi+'" width="'+Math.max(x(off)-x(on), 1.2).toFixed(1)+
    '" height="'+(lo-hi)+'" fill="'+colour+'" opacity=".3"/>').join("");
  // The camera's pulses: real ones in the LEDs' stretch, a comb (as many as fit) elsewhere
  const pulses = [];
  for(let k = Math.ceil((z0 - b.camera[0]) / frame - 1e-6); b.camera[0] + k*frame < z1 - 1e-9; k++) pulses.push(b.camera[0] + k*frame);
  [[b.camera[0], z0, 2], [z1, b.camera[1], 4]].forEach(([a, c, i]) => { if(c - a <= 1e-9) return;
    const m = Math.max(2, Math.round(weights[i] * 6)); for(let j = 0; j < m; j++) pulses.push(a + (c - a) * (j + 0.3) / m); });
  // With the Video switch off the Pico sends no camera pulse (b.pulses 0): the camera's row stays low
  const pulseSpans = b.pulses ? pulses.map(t => [t, t + Math.min(D.pulse_s, frame/2)]) : [];
  const guide = '<rect x="'+starts[3]+'" y="0" width="'+(weights[3]*100)+'" height="'+H+'" fill="var(--soft)"/>' +
    starts.slice(1, -1).map(v => '<line x1="'+v+'" x2="'+v+'" y1="0" y2="'+H+'" stroke="var(--line)" stroke-dasharray="2 2" vector-effect="non-scaling-stroke"/>').join("");
  const svg = (inner, title) => '<svg viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none" aria-hidden="true">'+guide+inner+'</svg>';
  const line = (d, colour) => '<path d="'+d+'" fill="none" stroke="'+colour+'" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>';
  const rows = D.rows.length == 4 ? D.rows : [{pin:"", name:"Record gate"}, {pin:"", name:"Camera"}, {pin:"", name:"Blue LED"}, {pin:"", name:"Yellow LED"}];
  const led = name => L.filter(l => l.name == name).map(l => [l.on, l.off]);
  const signals = [[[b.gate], "var(--gate)"], [pulseSpans, "var(--text)"], [led("blue"), LED_COLOUR.blue], [led("yellow"), LED_COLOUR.yellow]];
  let html = "";
  rows.forEach((r, i) => { const [spans, colour] = signals[i];
    const led = i >= 2 ? (i == 2 ? "blue" : "yellow") : null, pw = led ? ledPowerOf(led) : null, full = led ? ledNameOf(led) : null;
    const nm = full && /(\d{3})\s*nm/i.exec(full); // the wavelength, and its colour (the line's, without one)
    const mark = !led ? "" : full && nmColour(full) ? swatch(full) : '<i class="sw" style="background:'+colour+'"></i>';
    html += '<div class="lab"><b>'+mark+esc(r.name)+'</b>'+(r.pin || nm ? '<br><span class="muted">'+esc([r.pin, nm ? nm[1]+"\u00a0nm" : ""].filter(x => x).join(" \u00b7 "))+'</span>' : '')+
      (pw ? '<br><span class="ledpw">'+(+pw.driver_mA)+'\u00a0mA \u00b7 '+(+pw.fiber_tip_uW)+'\u00a0\u00b5W</span>' : '')+'</div>' +
      svg((i >= 2 ? fill(spans, colour) : "") + line(wave(spans), colour)); });
  // The LEDs' stretch in words: "yellow 50 ms", "150 ms dark", "blue 50 ms", each kept on one line
  const ledParts = []; L.forEach((l, i) => { if(i && l.on - L[i-1].off > 1e-6) ledParts.push(secs(l.on - L[i-1].off)+" dark");
    ledParts.push(l.name+" "+secs(l.off - l.on)); });
  const ledText = ledParts.join(", ");
  // The time axis, in seconds from the gate's opening: each stretch's edge (the LEDs' once, at their middle); labels
  // that would overlap are hidden once drawn (0 s and the two ends kept first)
  const ticks = [[-5, 0], [0, starts[1]], [b.camera[0], starts[2]], [L[0].on, starts[3] + weights[3]*50], [b.camera[1], starts[5]],
    [b.gate[1], starts[6]], [D.interval_s, W]];
  const axis = ticks.map(([t, at]) => '<i style="left:'+(at/W*100).toFixed(2)+'%"></i>').join("") + ticks.map(([t, at], i, all) =>
    '<span class="'+(i == 0 ? "first" : i == all.length-1 ? "last" : "")+(t == 0 ? " zero" : "")+'" style="left:'+(at/W*100).toFixed(2)+'%">'+
    (t < 0 ? "\u2212"+secs(-t) : t == 0 ? "0\u00a0s" : secs(t))+'</span>').join("");
  html += '<div class="lab muted">time</div><div class="axis">'+axis+'</div>' +
    '<div class="dur zoom" style="grid-column:4 / 7">'+ledParts.map(t => '<span class="nw">'+esc(t)+'</span>').join(", ")+'</div>';
  const box = $("boutpic"); box.style.gridTemplateColumns = "auto " + weights.map(w => w+"fr").join(" "); box.innerHTML = html;
  const kept = [], marks = [...box.querySelectorAll(".axis span")];
  [...marks.filter(m => m.classList.contains("zero")), marks[0], marks[marks.length-1], ...marks].forEach(m => {
    if(kept.includes(m)) return; const r = m.getBoundingClientRect();
    if(kept.some(k => { const q = k.getBoundingClientRect(); return r.left < q.right + 6 && q.left < r.right + 6; })) m.style.visibility = "hidden";
    else kept.push(m); });
  box.setAttribute("aria-label", "One bout: gate open "+secs(b.gate[1])+", camera from "+secs(b.camera[0])+" to "+secs(b.camera[1])+", "+ledText+
    ", next bout at "+secs(D.interval_s));
  $("boutpicnote").textContent = "Time from the gate opening (0 s), from 5 s before it to the next bout at "+secs(D.interval_s)+". The stretches aren't "+
    "to scale, except the LEDs' (blue text, in ms), which shows the camera's real pulses at "+(+D.fps.toFixed(3))+" a second."+
    (n ? " Drawn: a long bout. A normal bout's camera stops "+secs(n.camera[1] - n.leds[n.leds.length-1].off)+" after the LEDs, and its gate closes "+
      secs(n.gate[1])+" after it opened." : " Every bout is long.") + ledNote();
}
function ledNote(){
  // The LED rows' power: the driver current and the power at the fiber tip, as last confirmed at a Start
  const P = (ledPower||{}).last; if(!ledPower) return "";
  if(!P || !P.at) return " The LEDs' power is asked for at Start.";
  const old = new Date(P.at).toDateString() != new Date().toDateString();
  return " Under each LED: its driver current and power at the fiber tip, as confirmed "+confirmedWhen(P.at)+(old ? " (an earlier day: measure again before connecting the animal)" : "")+".";
}
function renderBouts(B){
  $("boutbox").hidden = !B; if(!B){ $("boutpicbox").hidden = true; return; }
  const fields = B.fields || [];
  // The fields only when the settings change, so a field being typed in isn't redrawn under the cursor
  const sig = JSON.stringify(fields.map(f => f.key));
  if(sig != boutSig){
    boutSig = sig;
    $("boutfields").innerHTML = fields.map(f => '<div><label for="b_'+f.key+'" title="'+f.key+'">'+esc(f.label)+(f.unit ? " ("+esc(f.unit)+")" : "")+
      '</label><input id="b_'+f.key+'" type="number" min="0" step="any" data-key="'+f.key+'"><div class="muted hint" id="bc_'+f.key+'"></div></div>').join("");
    // Sent once a field is left or Enter pressed, and also after a pause in typing, so the plan and the drawing follow it
    fields.forEach(f => { const el = $("b_"+f.key); let wait = null;
      el.onchange = e => { clearTimeout(wait); setBout(f.key, e.target.value); };
      el.oninput = e => { clearTimeout(wait); const v = e.target.value.trim();
        if(v !== "" && isFinite(Number(v))) wait = setTimeout(() => setBout(f.key, v), 700); }; });
  }
  fields.forEach(f => { const el = $("b_"+f.key); if(!el) return;
    if(document.activeElement != el) el.value = f.value;
    el.classList.toggle("changed", f.changed);
    $("bc_"+f.key).textContent = f.changed ? "the config's: "+f.config : ""; });
  const n = (B.changed || []).length;
  $("boutsum").textContent = n ? "· "+n+" changed"+(B.remembered ? ", as the last panel left them ("+B.remembered+")" : " on this page") : "· as the config says";
  $("boutreset").hidden = !n;
  boutPicture(B.error ? null : B.diagram);
  const b = B.bout;
  $("boutshape").innerHTML = B.error ? '<span class="err">'+esc(B.error)+'</span>' : !b ? "" : b.error ? '<span class="err">'+esc(b.error)+'</span>' :
    esc(b.text) + (b.warnings.length ? '<br><span class="err">Warning: '+esc(b.warnings.join("; "))+'</span>' : "");
}
async function setBout(key, value){ const e = await post("/bouts", {values: {[key]: value}}); $("starterr").textContent = e || ""; tick(); }
async function pickModels(body){ const e = await post("/models", body); $("starterr").textContent = e || ""; modelSig = ""; tick(); }
function renderDevices(s, st){
  const D = s.devices; $("devs").hidden = !D;
  if(!D){ $("left").hidden = true; return; }
  const stepTag = {done:"ok", failed:"bad", running:"warn", waiting:"warn", skipped:""};
  if((D.steps||[]).length) $("steps").innerHTML = D.steps.map(x => "<li>"+tag(x.state, stepTag[x.state]||"")+" <b>"+esc(x.name)+"</b> "+esc(x.text)+"</li>").join("");
  const P = D.pico; $("picotitle").textContent = P ? "Pico (" + P.port + ")" : "Pico";
  let pt = "-";
  if(P && P.state){
    if(P.alive && P.mode=="wiring") pt = "Blinking (the gate check)";
    else if(P.alive) pt = "Running: "+(P.bout ? "bout "+P.bout+" of "+P.bouts : "between bouts ("+P.bouts+" in all)")+" · "+(P.pulses||0).toLocaleString()+" camera pulses · ends "+(P.ends_at||"?")+" ("+hms(Math.max(0,(P.ends_s||0)-(picoTime(P)||0)))+" left)"+(P.end_requested?" · stop asked ("+P.end_requested+")":"");
    // The gate check's blink runs as a short wiring check: say so, not "Last session: wiring check stopped after 1 rounds"
    else if(P.mode=="wiring") pt = "Idle. Its last run was a gate blink (the gate check)"+(P.error?" · "+P.error:"");
    else pt = "Idle. Last session: "+P.state+(P.done?" ("+P.done+")":"")+(P.error?" · "+P.error:"");
  } else if(P) pt = "Idle (no session run here yet)";
  if(D.plan && !(P && P.alive)) pt += " · This recording: " + D.plan.text;
  if(D.start_at && !D.pico_started) pt += " · starts at " + D.start_at;
  $("picostate").textContent = pt;
  $("picostart").hidden = !(P && st=="recording" && !D.pico_started && !D.stop_mode);
  $("startpico").disabled = !!D.can_start_pico; $("startpico").title = D.can_start_pico || "";
  // The cameras getting ready, said plainly (no need to watch the console): a chime and the tab's title once all are
  const CR = D.cameras_ready, waitingPico = P && st=="recording" && !D.pico_started && !D.stop_mode;
  $("camready").hidden = !(waitingPico && CR);
  if(waitingPico && CR) $("camready").innerHTML = CR[0] >= CR[1] ? tag("All "+CR[1]+" cameras are ready","ok")+(D.start_at ? " The Pico starts at "+esc(D.start_at)+"." : " Press <b>Start the Pico</b>.") : tag("Cameras getting ready: "+CR[0]+" of "+CR[1],"warn");
  const allReady = !!(waitingPico && CR && CR[0] >= CR[1]);
  if(allReady && !camsWereReady) chime();
  camsWereReady = allReady; document.title = allReady ? "Cameras ready · campy panel" : baseTitle;
  if(P && st=="recording" && !D.pico_started) $("picoerr").textContent = D.can_start_pico && D.can_start_pico!="Not recording." ? D.can_start_pico : "";
  const G = D.spikeglx;
  $("sglxstate").innerHTML = !G ? "-" : G.busy && G.running==null ? tag("busy","warn")+" its run is starting" : !G.answers ? tag("not answering","warn")+" "+esc(G.error||"") :
    tag(G.running?"running":"idle", G.running?"ok":"")+(G.running? " "+(G.saving?"recording enabled, a file open (gate high)":"recording enabled, gate closed")+(G.samples!=null?" · "+Number(G.samples).toLocaleString()+" samples":"") : "")+
    (G.openings!=null?" · "+G.openings+" gate opening"+(G.openings==1?"":"s")+" this recording ("+G.files+" files)":"")+(G.folder?'<div class="mono">'+esc(G.folder)+"</div>":"");
  const idle = ["ready","done","failed"].includes(st), picoLeft = idle && P && P.alive, sglxLeft = idle && G && G.running;
  $("left").hidden = !(picoLeft || sglxLeft);
  $("lefttext").textContent = D.left_running || ((picoLeft?"The Pico is running a session":"")+(picoLeft&&sglxLeft?", and ":"")+(sglxLeft?"SpikeGLX is running a run":"")+", with no recording on this panel.");
  $("stoppico").hidden = !picoLeft; $("stopsglx").hidden = !sglxLeft || picoLeft;
}
async function linuxSetup(b){ b.disabled = true; b.textContent = "This computer asks for your password…"; const e = await post("/linux-setup"); if(e) alert(e); tick(); }
async function olderCalibration(b){ // the refused calibration's check: the older one is used only when a person says so
  if(!confirm("Track with the older calibration? Do this only if no camera has moved since it was made. It is used until a new calibration is recorded.")) return;
  b.disabled = true; const e = await post("/older-calibration", {refused: b.dataset.refused}); if(e) alert(e); tick(); }
async function pauseUpdates(b){ b.disabled = true; b.textContent = "Windows asks for administrator rights…"; const e = await post("/pause-updates"); if(e) alert(e); tick(); }
function gone(title, text){ // the page can't reach its panel: say so plainly, above everything, until it can again
  $("gone").hidden = !title; if(!title) return;
  $("gonetitle").textContent = title; $("gonetext").textContent = text;
}
let pageVersion = null; // the campy whose status this page showed first
async function tick(){
  if(TAB.out) return;
  if(TAB.asking){ tabWaiting(); return; } // one status asked for at a time
  let r = null; TAB.asking = true;
  try { r = await tabFetch(q("/status.json") + tabAsk()); } catch(e) {} finally { TAB.asking = false; }
  if(TAB.out) return;
  if(r && r.ok){
    const s = await r.json().catch(() => null);
    if(s && s.updating){ location.reload(); return; } // the installer is at this address now: its own page
    if(s){
      if(s.update_page && s.update_page.state=="closing") TAB.updating = Date.now();
      // The panel open again after this page's Close (its page was cleared), or as another campy (its page may differ):
      // the page afresh
      const v = JSON.stringify(s.version || null);
      if(closed ? closedGone : pageVersion != null && v != pageVersion){ location.reload(); return; }
      if(pageVersion == null) pageVersion = v;
      tabAlive(true); if(closed) return;
      gone(null); render(s); return;
    }
  }
  tabAlive(false); // and it looks for its panel on the other ports
  if(closeAsked && !closed) closedPage(); // closed once its copies were done, as this page's Close asked
  if(closed){ closedGone = true; return; }
  if(TAB.updating && Date.now() - TAB.updating < 180000) return; // between the panel and the update, and the update and the panel
  if(r && r.status==403){ $("state").textContent = "Old tab"; $("state").className = "tag bad";
    gone("This tab belongs to a panel that was closed", "It can't show the panel open now. It closes itself once that panel's "+
      "tab is open; if it doesn't, close it. To open the panel, double-click the campy recording icon."); return; }
  $("state").textContent = "Panel not running"; $("state").className = "tag bad";
  gone("The panel is closed", "Open it from the campy recording icon. This page reconnects by itself as soon as the panel is open again.");
}
function images(){ if(TAB.out || closed) return; for(let i=0;i<thumbs;i++){ const im = $("th"+i); if(im && !im.hidden) im.src = q("/thumb/"+i+".png?k="+Date.now()); } }
// Aim cameras: campy-aim's own window on this computer's screen (campy/aim.py), while nothing records. It uses the
// cameras, so Start is off while it is open; the panel never starts a second one
let aimAsked = false;
function renderAim(A){
  A = A || {}; const open = A.state=="starting" || A.state=="open";
  $("aim").disabled = open || !!A.why || aimAsked;
  $("aim").title = A.why || "Open campy-aim's window on this computer's screen: every camera live, without recording, to aim, focus and set the gains";
  $("start").disabled = open;
  $("start").title = open ? "campy-aim is open: close its window first (it uses the cameras)" : "";
  $("aimclose").hidden = A.state!="open"; $("aimclose").disabled = !!A.closing;
  $("aimtext").textContent = A.state=="starting" ? "Starting campy-aim\u2026" : A.state=="open" && A.closing ? "Closing campy-aim\u2026" :
    A.state=="open" ? "campy-aim is open on this computer's screen (in the taskbar if the browser covers it). Start recording waits until it is closed (here, or its window): it uses the cameras." :
    A.why ? A.why : "";
  // Once it has ended: its exit code, and why it failed (campy-aim's own words); a refused press, until the next one
  const aimClosed = A.state=="ended" && A.code===0;
  $("aimerr").className = aimClosed ? "muted note" : "err";
  $("aimerr").textContent = aimRefused || (aimClosed ? "campy-aim closed (exit code 0)." : A.state=="ended" ? "campy-aim ended"+
    (A.code!=null ? " with exit code "+A.code : "")+(A.reason ? ":\n"+A.reason : ".")+(A.log ? "\nIts output: "+A.log : "") : "");
}
let aimRefused = "";
$("aim").onclick = async () => { aimAsked = true; aimRefused = ""; $("aim").disabled = true; $("aimerr").textContent = "";
  aimRefused = await post("/aim") || ""; aimAsked = false; tick(); };
$("aimclose").onclick = async () => {
  if(!confirm("Close campy-aim?\n\nGains changed in its window and not saved there (s) are lost.")) return;
  $("aimclose").disabled = true; aimRefused = await post("/aim-close") || ""; tick(); };
$("start").onclick = async () => { $("starterr").textContent = "";
  // A length that doesn't fit on the disk (and nothing else stopping the start): only on purpose, from a confirm naming
  // the shortfall
  const blocks = ((last||{}).checks||[]).filter(c => c.level=="block"), disk = blocks.find(c => c.action=="disk");
  const override = !!disk && blocks.length == 1;
  if(override && !confirm("This session doesn't fit on the disk.\n\n" + disk.text + "\n\nStart anyway? Only if data will be moved off "+
    "this disk during the session. Otherwise the disk fills up: campy stops cleanly near the end of the space, but SpikeGLX doesn't.")) return;
  const start = {experiment:$("experiment").value, animal_ids:$("ids").value, notes:$("notes").value, copy_to:$("copyto").value.trim(),
    animals: $("animalbox").hidden ? null : $("animals").value.trim(),
    copy_delete: !!$("copyto").value.trim() && $("copydelete").checked,
    all_cameras: $("allcamsbox").hidden ? null : $("allcams").checked,
    length: $("length").value || null, pico_at: $("picoat").value.trim() || null, disk_override: override};
  // A calibration that may be wrong (too little of the board, a camera that moved, its age): asked at every start that would
  // use it, whoever is at the page. (Not at the start of a new calibration, though the banner is about the last one)
  const D = (last||{}).calibration_doubt; if(D && D.asks) return askDoubt(start, D);
  startNext(start); };
// With panel.led_power: each LED's driver current and power at the fiber tip, entered or confirmed first
function startNext(start){
  if((last||{}).led_power) return askLeds(start);
  return startWith(start); }
let doubtStart = null, doubtAsked = null, doubtShown = null;
const DOUBT_HOW = "Under <b>Experiment</b>, pick <b>Calibration recording</b> (or this rig's name for it), press <b>Start recording</b>, and move the board through the whole arena.";
function doubtBody(D){
  // What is wrong with the calibration, for the banner and the box at Start alike: the first reason, whose title is above it,
  // then each other one under its own
  const one = R => (R.items.length ? (R.kind=="moved" ? "" : "<p>When you record it again, show these cameras more of the board (a view: one place where it was held):</p>")+
    "<ul>"+R.items.map(t => "<li>"+esc(t)+"</li>").join("")+"</ul>" : "")+(R.why ? "<p>"+esc(R.why)+"</p>" : "");
  return one(D)+(D.reasons||[]).slice(1).map(R => "<h3>"+esc(R.title)+"</h3>"+one(R)).join(""); }
function doubtMoved(D){
  // How many cameras it names as moved, or among which one has (0: none). Then their mounts come before a new calibration:
  // one that is tightened afterwards has moved the camera once more
  return (D.reasons||[D]).reduce((n, R) => n + (R.cameras||[]).length, 0); }
function doubtFile(D){
  // The config names this very file, not a folder of calibrations: a new calibration alone changes nothing here
  return D.by_file ? "<p><b>A new calibration alone won't end this message.</b> This experiment always uses this one calibration file ("+esc(D.path)+"). A new calibration "+
    "takes its place only once the person in charge of the rig has put it in the experiment's settings file (its config). If they name the folder of calibrations there instead, campy uses the newest one by itself.</p>" : ""; }
function askDoubt(start, D){
  const n = doubtMoved(D), body = doubtBody(D), todo = n ?
    "<p><b>Best: don't start, and first tell the person in charge of the rig.</b> They check "+(n==1 ? "the camera's mount and tighten it (the camera's name is on its picture in the camera window)" :
      "each of these cameras' mounts and tighten them (each camera's name is on its picture in the camera window)")+". Don't do that yourself unless they ask you to, and leave the focus and the zoom as they are. "+
      "<b>Only then record the calibration again:</b> tightening a mount moves its camera. "+DOUBT_HOW+"</p>" :
    "<p><b>Best: record the calibration again first</b>, about a minute to record and another to work out. "+DOUBT_HOW+"</p>";
  $("doubttitle").textContent = D.title;
  $("doubtno").textContent = n ? "Don't start: tell the person in charge of the rig" : "Don't start: record the calibration again";
  $("doubttext").innerHTML = "<p>Live tracking would use the calibration "+esc(D.about)+"."+(D.kind=="age" ? "" : " The error the page gives for it can look small all the same.")+"</p>"+
    (n ? body+todo+doubtFile(D) : todo+doubtFile(D)+body)+
    "<p><b>If you start anyway,</b> the videos are saved as always. "+(D.kind=="age" ? "If a camera has moved since, the 3D is wrong, and so is" : "The 3D may be wrong, and so may")+
    " anything that reacts to it while it records. Ask the person in charge of the rig first.</p>";
  doubtAsked = D; doubtStart = Object.assign({}, start, {calibration_ok: D.id}); $("doubtdlg").hidden = false; $("doubtno").focus(); }
$("doubtno").onclick = () => { $("doubtdlg").hidden = true; doubtStart = null; $("starterr").innerHTML = "Not started. "+
  (doubtMoved(doubtAsked) ? "First tell the person in charge of the rig, who tightens the mount. Then, to record the calibration again: " : "To record the calibration again: ")+DOUBT_HOW+
  (doubtAsked.by_file ? " Then the person in charge of the rig has to put the new calibration in this experiment's settings file: it always uses the one named there." : ""); };
$("doubtyes").onclick = () => { $("doubtdlg").hidden = true; const start = doubtStart; doubtStart = null; if(start) startNext(start); };
function doubtBanner(D, st){
  // The banner over the page while the calibration in use, or the one just made, may be wrong: until a good one takes its
  // place. null when there is nothing to say
  if(!D) return null;
  const on = ["starting","preparing","recording","finishing","post"].includes(st);
  return {title: D.title, text: "Calibration "+D.about+"."+(on ? "" : doubtMoved(D) ? " First tell the person in charge of the rig, who checks and tightens the mount; only then record it again, before relying on the 3D." :
    " Record it again before relying on the 3D."), file: on ? "" : doubtFile(D)};
}
function renderDoubt(D, st){
  const B = doubtBanner(D, st); $("doubt").hidden = !B; if(!B) return;
  const html = "<h2>"+esc(B.title)+"</h2><p>"+esc(B.text)+"</p>"+doubtBody(D)+B.file;
  if(doubtShown !== html) $("doubt").innerHTML = doubtShown = html; // (a screen reader reads it again only when it changes)
}
let allCamsPicked = false; // "Start only if every camera is ready" was clicked for the next recording (then the config's again)
$("allcams").onchange = () => { allCamsPicked = true; };
async function startWith(start){
  const j = await postFull("/start", start); if(!j.error) allCamsPicked = false;
  $("starterr").textContent = j.error || ""; if(j.create) offerCreate(j.create); tick(); }
let ledStart = null;
// An LED's colour from the wavelength in its name ("Blue LED (465 nm)"): the visible spectrum as a screen shows it (465 nm
// about rgb(0, 146, 255), 560 nm rgb(195, 255, 0), as the bout drawing's LED rows); none without one
function nmColour(name){
  const m = /(\d{3})\s*nm/i.exec(String(name)); if(!m) return null; const w = Number(m[1]); if(w < 380 || w > 780) return null;
  const [r, g, b] = w < 440 ? [(440-w)/60, 0, 1] : w < 490 ? [0, (w-440)/50, 1] : w < 510 ? [0, 1, (510-w)/20] :
    w < 580 ? [(w-510)/70, 1, 0] : w < 645 ? [1, (645-w)/65, 0] : [1, 0, 0];
  return "rgb("+[r, g, b].map(v => Math.round(255 * Math.pow(v, 0.8))).join(", ")+")"; }
function swatch(name){ const c = nmColour(name); return c ? '<i class="sw" style="background:'+c+'"></i>' : ""; }
function ledText(l){ return swatch(l.led)+esc(l.led)+' <span class="nw">'+(+l.driver_mA)+"\u00a0mA, "+(+l.fiber_tip_uW)+"\u00a0\u00b5W</span>"; }
function confirmedWhen(iso){ const d = new Date(iso); if(isNaN(d)) return ""; const today = d.toDateString() == new Date().toDateString();
  return (today ? "today" : d.toLocaleDateString([], {weekday:"short", month:"short", day:"numeric"}))+" at "+d.toLocaleTimeString([], {hour:"numeric", minute:"2-digit"}); }
function askLeds(start){
  const P = last.led_power, had = {}; ((P.last||{}).leds||[]).forEach(l => had[l.led] = l);
  $("ledrows").innerHTML = '<span></span><label>Driver current (mA)</label><label>At the fiber tip (\u00b5W)</label>' + P.leds.map((n, i) =>
    '<b>'+swatch(n)+esc(n)+'</b><input id="lma'+i+'" type="number" min="0" step="any" inputmode="decimal" aria-label="'+esc(n)+' driver current in mA" value="'+
    esc(had[n] ? had[n].driver_mA : "")+'"><input id="luw'+i+'" type="number" min="0" step="any" inputmode="decimal" aria-label="'+esc(n)+
    ' power at the fiber tip in microwatts" value="'+esc(had[n] ? had[n].fiber_tip_uW : "")+'">').join("");
  const old = P.last && P.last.at && new Date(P.last.at).toDateString() != new Date().toDateString();
  $("ledwhen").innerHTML = P.last && P.last.at ? "The values shown were confirmed "+esc(confirmedWhen(P.last.at))+"."+
    (old ? ' <span style="color:var(--warn)">From an earlier day: measure them again.</span>' : "") : "No values confirmed yet with this experiment.";
  $("lederr").textContent = ""; ledStart = start; $("leddlg").hidden = false; const f = $("lma0"); if(f) f.focus(); }
$("ledno").onclick = () => { $("leddlg").hidden = true; ledStart = null; };
$("ledyes").onclick = () => {
  const P = last.led_power, leds = [];
  for(let i = 0; i < P.leds.length; i++){ const ma = $("lma"+i).value.trim(), uw = $("luw"+i).value.trim();
    if(ma === "" || uw === "" || !(Number(ma) >= 0) || !(Number(uw) >= 0)){
      $("lederr").textContent = "Enter both numbers for "+P.leds[i]+" (0 or more; 0 for an LED that is off)."; return; }
    leds.push({led: P.leds[i], driver_mA: Number(ma), fiber_tip_uW: Number(uw)}); }
  $("leddlg").hidden = true; const start = Object.assign({}, ledStart, {led_power: leds}); ledStart = null; startWith(start); };
$("failok").onclick = () => { try { localStorage.setItem(ALARM_OFF_KEY, failAlarm.key); } catch(e) {} $("failok").hidden = true; };
$("copydelete").onchange = () => { $("copydeletenote").style.color = $("copydelete").checked ? "var(--bad)" : ""; };
$("animals").oninput = () => { animalTyped = true; animalNote(); };
$("animals").onchange = async () => { const e = await post("/animals", {animals: $("animals").value.trim()});
  $("starterr").textContent = e || ""; animalTyped = !!e; tick(); };
$("ids").addEventListener("input", animalNote);
$("mset").onchange = () => { if($("mset").value) pickModels({set: $("mset").value}); };
$("mcen").onchange = () => pickModels({centroid: $("mcen").value});
$("mins").onchange = () => pickModels({centroid: $("mcen").value, instance: $("mins").value});
$("mrescan").onclick = async () => { $("mrescan").disabled = true; $("mscan").textContent = "Looking…"; const e = await post("/models-scan"); $("mrescan").disabled = false; $("starterr").textContent = e || ""; modelSig = ""; tick(); };
$("boutreset").onclick = async () => { const e = await post("/bouts", {reset: true}); $("starterr").textContent = e || ""; tick(); };
$("type").onchange = () => chooseType($("type").value);
$("typeall").onclick = () => { const open = $("typelist").hidden; $("typelist").hidden = !open; $("typeall").textContent = open ? "Hide the list" : "Show all configs"; listSig = ""; tick(); };
$("typescan").onclick = async () => { $("typescan").disabled = true; const e = await post("/types-scan"); $("typescan").disabled = false; $("typeerr").textContent = e || ""; listSig = ""; typeSig = ""; tick(); };
$("length").onchange = async () => { const e = await post("/length", {seconds: $("length").value}); $("starterr").textContent = e || ""; tick(); };
let closed = false, closedGone = false, closeAsked = false; // the page's Close done; the panel seen gone since; Close
// asked while copies ran (the panel closes once they are done)
function closedPage(){ // the tab closes itself; where the browser won't, it says so, and comes back once the panel is open again
  closed = true; try { window.close(); } catch(e) {}
  document.querySelector("main").innerHTML = '<div class="card"><h2>The panel is closed</h2><p class="muted">You can close this tab. '+
    'To record again, double-click the campy recording icon: this tab then shows the panel again by itself.</p></div>'; }
$("close").onclick = async () => {
  const C = (last||{}).copies || {};
  if(!confirm(C.pending ? "Close the panel? Nothing is recording, but "+C.pending+" recording"+(C.pending==1?" is":"s are")+" still being copied: the panel closes by itself once the copies are done." : "Close the panel? Nothing is recording.")) return;
  const r = await fetch(q("/close"), {method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"}); const j = await r.json().catch(() => ({}));
  if(j.error){ alert(j.error); return; } if(j.waiting){ closeAsked = true; tick(); return; } closedPage(); };
$("closenow").onclick = async () => {
  if(!confirm("Close the panel now? The recordings not copied yet stay on this computer; each one's post.log says how to copy it by hand.")) return;
  const e = await post("/close", {leave: true}); if(e){ alert(e); return; } closedPage(); };
async function upd(path, b){ // one of the card's buttons
  for(const x of ["updyes","updno","updback","updpick"]) $(x).disabled = true;
  const e = await post(path, b); if(e){ $("upderr").textContent = e; for(const x of ["updyes","updno","updback","updpick"]) $(x).disabled = false; } else { updSig = ""; tick(); } }
$("newergo").onclick = async () => { $("newergo").disabled = true; const e = await post("/update"); $("newergo").disabled = false; if(e) alert(e); tick(); };
$("updyes").onclick = () => upd("/update-now");
$("updno").onclick = () => upd((last||{}).update_page ? "/update-cancel" : "/update-seen");
$("updback").onclick = () => upd("/update-use", {folder: $("updpick").value}); // it says what that changes, and asks
$("version").onclick = () => { versOpen = !versOpen; versSig = ""; $("verserr").textContent = ""; tick(); };
$("newerskip").onclick = async () => { const e = await post("/update-skip"); if(e) alert(e); tick(); };
$("keep").onclick = () => { $("stopdlg").hidden = true; };
async function stopMode(mode){ $("stopdlg").hidden = true; const e = await post("/stop", {mode}); if(e) alert(e); tick(); }
$("stopbout").onclick = () => stopMode("bout"); $("stopnow").onclick = () => stopMode("now");
$("startpico").onclick = () => { const D = (last||{}).devices||{}; $("picotext").textContent = "The Pico starts its session now: the gate, the camera pulses and the LEDs. " + (D.plan ? D.plan.text + "." : ""); $("picodlg").hidden = false; };
$("picono").onclick = () => { $("picodlg").hidden = true; };
$("picoyes").onclick = async () => { $("picodlg").hidden = true; const e = await post("/pico-start", {}); $("picoerr").textContent = e || ""; tick(); };
$("picoatbtn").onclick = async () => { const e = await post("/pico-start", {at: $("picoat2").value.trim()}); $("picoerr").textContent = e || ""; tick(); };
$("stoppico").onclick = async () => { if(!confirm("Stop the Pico's session now? Its outputs (gate, camera pulses, LEDs) all go low.")) return; const e = await post("/stop-left", {what:"pico"}); if(e) alert(e); tick(); };
$("stopsglx").onclick = async () => { if(!confirm("Stop SpikeGLX's run? Its files close.")) return; const e = await post("/stop-left", {what:"spikeglx"}); if(e) alert(e); tick(); };
$("stop").onclick = async () => {
  const D = (last||{}).devices;
  if(D && !stopAsked(last)){
    const P = D.pico, on = P && P.alive && D.pico_started;
    $("stopbout").hidden = !on;
    $("stoptext").textContent = stopText(last.state, D);
    $("stopdlg").hidden = false; return; }
  if(stopAsked(last||{}) && !stopArmed){ stopArmed = 1; setTimeout(() => {stopArmed = 0;}, 5000); tick(); return; }
  const e = await post("/stop", {now: !!stopArmed}); stopArmed = 0; if(e) alert(e); tick(); };
$("mark").onclick = async () => { const e = await post("/bookmark", {note:$("note").value}); $("markerr").textContent = e || ""; if(!e) $("note").value = ""; tick(); };
$("note").addEventListener("keydown", ev => { if(ev.key=="Enter") $("mark").click(); });
let orphanArmed = 0;
$("stoporphan").onclick = async () => { const e = await post("/stop-orphan", {now: !!orphanArmed});
  if(e) alert(e); else if(!orphanArmed){ orphanArmed = 1; $("stoporphan").textContent = "Stop now, without closing"; setTimeout(() => { orphanArmed = 0; $("stoporphan").textContent = "Stop that recording"; }, 5000); } tick(); };
$("viewer").onclick = async () => { const e = await post("/viewer"); if(e) alert(e); };
// ---- Live ephys (campy/ephyslive.py, through the panel): polled 5 times a second while shown
const EPH = {selUnit:null, units:[], unitRates:{}, open:false, timer:null, sinceSample:null, sinceBin:null, b0:null, lo:[], hi:[], chans:[], spikes:[], rates:null, cam:[], binN:30,
  stream:null, streamAt:0, sel:null, snips:[], scale:150, newest:null, rate:30000, health:null, busy:false};
const SCOPE_BINS = 2000, SCOPE_KEEP = 3000, RASTER_S = 10, PLAY_DELAY_S = 0.3, POLL_MS = 100, DRAW_MS = 33;
// The traces scroll smoothly: drawn up to 30 times a second at a playhead that moves at the samples' own rate, kept
// PLAY_DELAY_S behind the newest sample (the reader reads about every 60 ms and the page asks every POLL_MS, so there
// is always something to scroll into)
function renderEphys(E){
  $("ephys").hidden = !E; if(!E) return;
  $("ephysbtn").textContent = EPH.open ? "Hide" : "Show the probe live";
  $("ephysbody").hidden = !EPH.open;
  if(!EPH.open){ $("ephysstate").textContent = ""; return; }
  if(E.error) $("ephysstate").innerHTML = tag("stopped","bad")+" "+esc(E.error);
  else if(E.starting && !E.open) $("ephysstate").innerHTML = tag("starting","warn")+" the reader is starting";
}
function ephysText(){
  const H = EPH.health; if(!H) return;
  if(!H.reading){ $("ephysstate").innerHTML = tag("waiting","warn")+" "+esc(H.state||"")+" — the view starts with SpikeGLX's run (Start)."; return; }
  $("ephysstate").innerHTML = tag("live","ok")+" "+esc(H.state)+" · "+(H.reads_per_s||0)+" reads/s, "+(H.fetch_ms||0)+" ms each · "+
    (H.lag_s!=null ? Math.round(1000*H.lag_s)+" ms behind" : "")+" · "+Math.round(H.spikes_per_s||0).toLocaleString()+" spikes/s · reader "+
    (H.matcher ? "and matcher " : "")+Math.round(H.cpu||0)+"% of a core"+ephysMatchText(H)+(H.skipped - (H.unavailable||0) > 0 ? " · "+Number(H.skipped - (H.unavailable||0)).toLocaleString()+" samples skipped (the reader fell behind)" : "")+
    (H.unavailable ? " · "+Number(H.unavailable).toLocaleString()+" samples SpikeGLX didn't have (its run starting, or the reader late)" : "")+
    (H.gaps ? " · "+H.gaps+" gaps" : "") + ephysCamText(H.camera) +
    ((EPH.units||[]).length ? " · sorted into "+EPH.units.length+" units: "+Math.round(100*(EPH.sortedShare||0))+"% of spikes" : "");
}
function ephysMatchText(H){ // the templates matched in a thread of their own (spikeglx.match): keeping up?
  const M = H.matcher; if(!M) return "";
  return " · templates matched: busy "+Math.round(100*(H.matcher_busy||0))+"% of the time, "+Number(M.behind_s||0).toFixed(2)+" s behind"+
    (M.skipped_pieces ? " · "+(M.skipped_samples/(EPH.rate||30000)).toFixed(1)+" s left unmatched (the matcher fell too far behind: their spikes went out unsorted)" : "")+
    (M.drift_um != null ? " · templates moved "+(M.drift_um > 0 ? "+" : "")+Number(M.drift_um).toFixed(1)+" µm with the probe's drift" : "")+
    (M.error ? " · matcher: "+esc(M.error) : "");
}
function ephysCamText(C){ // the camera's frame, from the OneBox's camera pulses and the Pico's count
  if(!C) return "";
  if(C.known) return " · camera frame "+Number(C.frame).toLocaleString()+(C.bout!=null ? " (bout "+C.bout+")" : "");
  if(C.waiting) return " · camera pulses seen: this bout's frame numbers once the Pico's count is read while it runs";
  if(C.pulses_seen) return " · camera pulses seen: frame numbers from the next bout (this one was under way, or the reader fell behind through it)";
  return " · "+esc(C.state||"");
}
$("ephysbtn").onclick = async () => {
  EPH.open = !EPH.open; $("epherr").textContent = "";
  const e = await post("/ephys", {open: EPH.open}); if(e){ $("epherr").textContent = e; EPH.open = false; }
  clearInterval(EPH.timer); EPH.timer = null;
  if(EPH.open){ ephysReset(); EPH.timer = setInterval(ephysTick, POLL_MS); requestAnimationFrame(ephysFrame); }
  renderEphys((last||{}).ephys);
};
function ephysReset(){ Object.assign(EPH, {sinceSample:null, sinceBin:null, b0:null, lo:[], hi:[], spikes:[], snips:[], cam:[], newest:null, play:null, playAt:null}); }
function ephysFrame(now){ // the playhead, and the traces at it
  if(!EPH.open) return;
  requestAnimationFrame(ephysFrame);
  if(EPH.drawnAt && now - EPH.drawnAt < DRAW_MS) return;
  if(EPH.newest!=null){
    const target = EPH.newest - PLAY_DELAY_S*EPH.rate;
    if(EPH.play==null || Math.abs(target - EPH.play) > 0.5*EPH.rate) EPH.play = target; // the start, or far off: jump
    else EPH.play += (now - EPH.playAt)/1000*EPH.rate + (target - EPH.play)*0.05; // on at its rate, eased to the target
    EPH.play = Math.min(EPH.play, EPH.newest);
  }
  EPH.playAt = now; EPH.drawnAt = now;
  ephysDrawFast();
}
async function ephysTick(){
  if(EPH.busy || !EPH.open || TAB.out || closed) return; // a tab that gave way or was closed asks for nothing
  EPH.busy = true;
  try {
    const wantStream = !EPH.stream || Date.now() - EPH.streamAt > 2000;
    const qs = new URLSearchParams(); if(EPH.sinceSample!=null) qs.set("since_sample", EPH.sinceSample);
    if(EPH.sinceBin!=null) qs.set("since_bin", EPH.sinceBin); if(EPH.sel!=null) qs.set("snippets", EPH.sel); if(EPH.selUnit!=null) qs.set("units", EPH.selUnit); if(wantStream) qs.set("stream", "1");
    const r = await fetch(q("/ephys.json?"+qs.toString())); const j = await r.json();
    if(!r.ok){ $("epherr").textContent = j.error || ("error "+r.status); return; }
    $("epherr").textContent = "";
    if(j.status) renderEphys(j.status);
    EPH.health = j.health || null; if(j.health) ephysText();
    if(j.stream){ EPH.stream = j.stream; EPH.streamAt = Date.now(); EPH.rate = j.stream.rate;
      if(EPH.sel==null) ephysPick(Math.floor(j.stream.channels.length/2), true); }
    const L = j.live; if(!L) return;
    if(EPH.newest!=null && L.newest!=null && L.newest < EPH.newest) ephysReset(); // a new run: its samples count from 0 again
    EPH.newest = L.newest;
    const S = L.scope;
    if(S.first_bin!=null && S.min.length && S.min[0].length){
      if(EPH.b0==null || S.first_bin != EPH.b0 + EPH.lo[0].length || String(S.channels) != String(EPH.chans)){
        EPH.b0 = S.first_bin; EPH.lo = S.min.map(a => a.slice()); EPH.hi = S.max.map(a => a.slice()); EPH.chans = S.channels;
      } else { S.min.forEach((a,i) => EPH.lo[i].push(...a)); S.max.forEach((a,i) => EPH.hi[i].push(...a)); }
      const cut = EPH.lo[0].length - SCOPE_KEEP; if(cut > 0){ EPH.lo = EPH.lo.map(a => a.slice(cut)); EPH.hi = EPH.hi.map(a => a.slice(cut)); EPH.b0 += cut; }
      EPH.sinceBin = EPH.b0 + EPH.lo[0].length - 1;
    }
    EPH.binN = S.bin_samples || EPH.binN;
    const C = L.camera || {sample:[], frame:[]};
    for(let i=0;i<C.sample.length;i++) EPH.cam.push([C.sample[i], C.frame[i]]);
    const camKeep = (EPH.newest||0) - 4*EPH.rate; let kc = 0; while(kc < EPH.cam.length && EPH.cam[kc][0] < camKeep) kc++; if(kc) EPH.cam.splice(0, kc);
    const P = L.spikes;
    for(let i=0;i<P.sample.length;i++) EPH.spikes.push([P.sample[i], P.channel[i], P.amplitude[i], P.unit[i]]);
    if(P.sample.length) EPH.sinceSample = P.sample[P.sample.length-1];
    const keep = (EPH.newest||0) - (RASTER_S+1)*EPH.rate; let k = 0; while(k < EPH.spikes.length && EPH.spikes[k][0] < keep) k++; if(k) EPH.spikes.splice(0, k);
    EPH.rates = L.rates.channel; EPH.unitRates = L.rates.unit || {};
    if(EPH.stream && EPH.stream.units) EPH.units = EPH.stream.units;
    const sn = EPH.selUnit!=null ? (L.snippets.unit||{})[EPH.selUnit] : (L.snippets.channel||{})[EPH.sel]; if(sn) EPH.snips = sn;
    ephysUnits(P);
    ephysDrawSlow();
  } catch(e) { $("epherr").textContent = "The panel didn't answer: " + e; }
  finally { EPH.busy = false; }
}
function ephysNearest(c, n){ // the n sites nearest c (itself first), on its shank
  const G = EPH.stream; if(!G) return [c];
  const d = G.x.map((x,i) => [Math.hypot(x-G.x[c], G.z[i]-G.z[c]) + (G.used[i]?0:1e9), i]); d.sort((a,b) => a[0]-b[0]);
  return d.slice(0, n).map(v => v[1]);
}
function unitColor(u){ return "hsl("+((u*137.508)%360)+",65%,55%)"; } // each unit its own hue
function ephysUnits(P){ // the sorter's units, busiest first, and how many of the new spikes it sorted
  const U = EPH.units || []; $("ephunitbox").hidden = !U.length; if(!U.length) return;
  const by = {}; for(const u of U) by[u.unit] = u;
  const rows = Object.entries(EPH.unitRates).map(([u, r]) => [Number(u), r]).filter(x => by[x[0]]).sort((a,b) => b[1]-a[1]).slice(0, 16);
  $("ephunits").innerHTML = rows.length ? rows.map(([u, r]) => '<span class="unit" data-u="'+u+'" style="cursor:pointer;margin-right:.75rem;white-space:nowrap;display:inline-block;'+
    (u===EPH.selUnit ? 'text-decoration:underline;' : '')+'"><span style="color:'+unitColor(u)+'">&#9632;</span> '+u+(by[u].label!="good" ? " ("+esc(by[u].label)+")" : "")+
    " "+r.toFixed(1)+"/s</span>").join("") : '<span class="muted">no spike sorted in the last 2 s</span>';
  for(const el of $("ephunits").querySelectorAll(".unit")) el.onclick = () => ephysPickUnit(Number(el.dataset.u));
  if(P && P.unit.length){ const sorted = P.unit.filter(u => u >= 0).length; EPH.sortedShare = 0.8*(EPH.sortedShare||0) + 0.2*sorted/P.unit.length; }
}
function ephysPickUnit(u){
  const info = (EPH.units||[]).find(x => x.unit === u); EPH.selUnit = u; EPH.snips = [];
  $("ephsniplab").textContent = "Unit "+u+(info ? " ("+info.label+", site "+info.channel+")" : "")+": its last 30 spikes, and their mean (back to a site: click the map)";
  if(info) ephysPick(info.channel, true, true);
}
async function ephysPick(c, quiet, keepUnit){
  EPH.sel = c; EPH.snips = []; if(!keepUnit){ EPH.selUnit = null; $("ephsniplab").textContent = "Site "+c+": its last 30 spikes, and their mean"; }
  const T = EPH.stream && EPH.stream.threshold; if(T) $("ephk").value = T[c];
  const r = await postFull("/ephys-scope", {channels: ephysNearest(c, 4)}); if(r.error && !quiet) $("epherr").textContent = r.error;
}
async function ephysK(one){
  const k = Number($("ephk").value); const r = await postFull("/ephys-threshold", one ? {k, channel: EPH.sel} : {k});
  $("epherr").textContent = r.error || ""; EPH.streamAt = 0;
}
$("ephkall").onclick = () => ephysK(false); $("ephkone").onclick = () => ephysK(true);
$("ephlo").onclick = () => { EPH.scale = Math.min(2000, EPH.scale*2); ephysDraw(); };
$("ephhi").onclick = () => { EPH.scale = Math.max(10, EPH.scale/2); ephysDraw(); };
function ephysCanvas(id){ // a canvas sized to its box on screen, for sharp lines
  const c = $(id), r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  if(!c.dataset.h) c.dataset.h = c.getAttribute("height"); // its height on the page (the attribute becomes pixels)
  const h = Number(c.dataset.h);
  if(c.width != Math.round(r.width*dpr)){ c.width = Math.round(r.width*dpr); c.style.height = h + "px"; c.height = Math.round(h*dpr); }
  const g = c.getContext("2d"); g.setTransform(dpr,0,0,dpr,0,0); g.clearRect(0,0,r.width,h); return [g, r.width, h];
}
function cssVar(n){ return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function ephysDraw(){ ephysDrawFast(); ephysDrawSlow(); }
function ephysDrawFast(){ // the oscilloscope, the camera's frames and the raster, at the playhead
  if(!EPH.open || !EPH.stream || EPH.play==null || EPH.b0==null) return;
  const ink = cssVar("--text"), muted = cssVar("--muted"), accent = cssVar("--accent"), line = cssVar("--line");
  // Oscilloscope: each pixel column the lowest and highest of its bins, the window ending at the playhead
  let [g, W, H] = ephysCanvas("ephscope"); const n = EPH.lo.length, rowH = H / Math.max(1, n), left = 64;
  const endBin = EPH.play / EPH.binN, firstBin = endBin - SCOPE_BINS, per = SCOPE_BINS / (W-left);
  g.font = "12px system-ui"; g.textBaseline = "middle";
  for(let r=0;r<n;r++){
    const mid = rowH*(r+0.5), lo = EPH.lo[r], hi = EPH.hi[r];
    g.fillStyle = muted; g.fillText("site "+EPH.chans[r], 6, mid); g.strokeStyle = line; g.beginPath(); g.moveTo(left, mid); g.lineTo(W, mid); g.stroke();
    g.strokeStyle = r==0 ? accent : ink; g.beginPath();
    const off = Math.floor(firstBin) - EPH.b0; // the index in lo of the window's first bin
    for(let x=left; x<W; x++){
      const a = Math.floor((x-left)*per) + off, b = Math.floor((x-left+1)*per) + off; if(b <= 0 || a >= lo.length) continue;
      let mn = Infinity, mx = -Infinity; for(let i=Math.max(0,a); i<Math.min(lo.length, Math.max(a+1,b)); i++){ if(lo[i]<mn) mn = lo[i]; if(hi[i]>mx) mx = hi[i]; }
      const y1 = mid - mx/EPH.scale*rowH/2, y2 = mid - mn/EPH.scale*rowH/2; g.moveTo(x+.5, Math.max(mid-rowH/2, y1)); g.lineTo(x+.5, Math.min(mid+rowH/2, y2)+1);
    }
    g.stroke();
  }
  // The camera's pulses along the top: a tick each frame, its number now and then (-1: not numbered yet)
  if(EPH.cam.length && EPH.b0!=null){
    let lastLabel = -1;
    g.strokeStyle = cssVar("--gate") || accent; g.fillStyle = muted; g.textBaseline = "top";
    for(const [smp, fr] of EPH.cam){
      const x = left + (smp/EPH.binN - firstBin)/per; if(x < left || x > W) continue;
      g.beginPath(); g.moveTo(x+.5, 0); g.lineTo(x+.5, 6); g.stroke();
      const label = (lastLabel < 0 ? "frame " : "") + fr;
      if(fr >= 0 && x > lastLabel){ g.fillText(label, x+2, 7); lastLabel = x + g.measureText(label).width + 14; }
    }
  }
  // Raster: time against depth
  const G = EPH.stream, zmin = Math.min(...G.z), zmax = Math.max(...G.z) || 1;
  [g, W, H] = ephysCanvas("ephraster"); const pad = 8, zy = z => H - pad - (z - zmin)/(zmax - zmin || 1)*(H - 2*pad);
  const t1 = EPH.play, tx = s => W - (t1 - s)/(RASTER_S*EPH.rate)*W;
  for(const [smp, ch, amp, u] of EPH.spikes){
    if(smp > t1) break;
    g.fillStyle = u >= 0 ? unitColor(u) : ink; g.globalAlpha = Math.min(1, Math.max(0.15, -amp/150)); g.fillRect(tx(smp), zy(G.z[ch])-1, 2, 2);
  }
  g.globalAlpha = 1; g.fillStyle = muted; g.textBaseline = "top"; g.fillText(zmax.toFixed(0)+" µm", 4, 2); g.textBaseline = "bottom"; g.fillText(zmin.toFixed(0)+" µm", 4, H-2);
}
function ephysDrawSlow(){ // the probe map and the picked site's snippets, at each answer
  if(!EPH.open || !EPH.stream) return;
  const muted = cssVar("--muted"), accent = cssVar("--accent"), line = cssVar("--line"), bad = cssVar("--bad");
  $("ephscale").textContent = "±"+EPH.scale+" µV";
  const G = EPH.stream, zmin = Math.min(...G.z), zmax = Math.max(...G.z) || 1;
  // Probe map: sites colored by their rate
  let [g, W, H] = ephysCanvas("ephprobe"); const pad = 8, zy = z => H - pad - (z - zmin)/(zmax - zmin || 1)*(H - 2*pad);
  const xmin = Math.min(...G.x), xmax = Math.max(...G.x);
  // Across: at most 2 px a um, centred (a single shank's two columns stay close; four shanks fill the width)
  const sx = Math.min(2, (W-24)/Math.max(1, xmax - xmin)), px = x => W/2 + (x - (xmin+xmax)/2)*sx, R = EPH.rates || [], rmax = Math.max(5, ...R);
  for(let i=0;i<G.x.length;i++){
    const v = Math.min(1, (R[i]||0)/rmax); g.fillStyle = G.used[i] ? "hsl("+(220-180*v)+",70%,"+(70-35*v)+"%)" : line;
    g.fillRect(px(G.x[i])-4, zy(G.z[i])-2, 8, 4);
  }
  if(EPH.sel!=null){ g.strokeStyle = bad; g.lineWidth = 2; g.strokeRect(px(G.x[EPH.sel])-6, zy(G.z[EPH.sel])-4, 12, 8); g.lineWidth = 1; }
  g.fillStyle = muted; g.textBaseline = "top"; g.fillText("max "+rmax.toFixed(0)+"/s", 4, 2);
  $("ephprobe").onclick = ev => { const b = ev.target.getBoundingClientRect(), x = ev.clientX - b.left, y = ev.clientY - b.top;
    let best = null, bd = 1e9; for(let i=0;i<G.x.length;i++){ const d = Math.hypot(px(G.x[i])-x, zy(G.z[i])-y); if(d < bd){ bd = d; best = i; } }
    if(best!=null) ephysPick(best); };
  // Snippets of the picked site, its mean, its threshold
  // Scaled to its own spikes (the biggest swing fills it), the threshold kept in view
  let big = 30; for(const w of EPH.snips) for(const v of w) big = Math.max(big, Math.abs(v));
  [g, W, H] = ephysCanvas("ephsnip"); const sc = big*1.1, mid = H*0.5, sy = v => mid - v/sc*(H/2 - 14), sxp = i => 8 + i/60*(W-16);
  g.strokeStyle = line; g.beginPath(); g.moveTo(0, mid); g.lineTo(W, mid); g.stroke();
  const T = G.threshold && G.noise_uv && EPH.sel!=null && G.noise_uv[EPH.sel]!=null ? -G.threshold[EPH.sel]*G.noise_uv[EPH.sel] : null;
  if(T!=null){ g.strokeStyle = bad; g.setLineDash([4,4]); g.beginPath(); g.moveTo(0, sy(T)); g.lineTo(W, sy(T)); g.stroke(); g.setLineDash([]); }
  g.strokeStyle = muted; g.globalAlpha = 0.35;
  for(const w of EPH.snips){ g.beginPath(); w.forEach((v,i) => i ? g.lineTo(sxp(i), sy(v)) : g.moveTo(sxp(i), sy(v))); g.stroke(); }
  g.globalAlpha = 1;
  if(EPH.snips.length){ const m = EPH.snips[0].map((_,i) => EPH.snips.reduce((a,w) => a + w[i], 0)/EPH.snips.length);
    g.strokeStyle = EPH.selUnit!=null ? unitColor(EPH.selUnit) : accent; g.lineWidth = 2; g.beginPath(); m.forEach((v,i) => i ? g.lineTo(sxp(i), sy(v)) : g.moveTo(sxp(i), sy(v))); g.stroke(); g.lineWidth = 1; }
  g.fillStyle = muted; g.textBaseline = "bottom";
  g.fillText((EPH.snips.length||0)+" spikes"+(T!=null ? " · threshold "+T.toFixed(0)+" µV" : "")+" · 2 ms", 6, H-4);
}
// Text size: a share of the browser's own font size (which scales the page too), kept by this browser for the next visit
const TEXT_SIZES = [100, 115, 130, 150, 175, 200], TEXT_KEY = "campy-panel-text-size";
function textSize(pct){
  pct = TEXT_SIZES.includes(pct) ? pct : 100;
  document.documentElement.style.fontSize = pct + "%"; $("textpct").textContent = pct == 100 ? "" : pct + "%";
  $("smaller").disabled = pct == TEXT_SIZES[0]; $("larger").disabled = pct == TEXT_SIZES[TEXT_SIZES.length-1];
  try { localStorage.setItem(TEXT_KEY, String(pct)); } catch(e) {}
  return pct;
}
let textPct = 100; try { textPct = Number(localStorage.getItem(TEXT_KEY)) || 100; } catch(e) {}
textPct = textSize(textPct);
$("smaller").onclick = () => { textPct = textSize(TEXT_SIZES[Math.max(0, TEXT_SIZES.indexOf(textPct)-1)]); };
$("larger").onclick = () => { textPct = textSize(TEXT_SIZES[Math.min(TEXT_SIZES.length-1, TEXT_SIZES.indexOf(textPct)+1)]); };
tick(); setInterval(tick, 1000); setInterval(images, 1000); setInterval(paint, 200);
</script></body></html>
"""

# The LUC3D logo in the header, and as the tab's icon (campy/panellogo.py: inline, nothing fetched)
TABS = TABS.replace("@TAB_W@", str(TAB_SIGN[0])).replace("@TAB_H@", str(TAB_SIGN[1])).replace("@PORTS@", str(PORTS))
PAGE = PAGE.replace("@LOGO@", panellogo.LOGO).replace("@ICON@", panellogo.ICON).replace("@TABS@", TABS)

# Served at / for an address with a key the panel doesn't know: a tab of an earlier panel, which the browser restored.
# It closes itself once a tab of the panel open now is there (TABS), moves to its own panel if that is open on another
# port, and comes back as the panel's page if the panel here takes its key again
OLD_KEY = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>campy session: an old tab</title><style>body{margin:0;font:1.0625rem/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;
background:#f7f6f2;color:#1f1e1c}@media (prefers-color-scheme:dark){body{background:#1b1b1a;color:#ecebe6}}
main{max-width:640px;margin:15vh auto;padding:0 16px}h1,h2{font-size:1.5rem;font-weight:600}</style></head><body><main>
<h1>This tab belongs to a panel that was closed</h1>
<p>It can't show the panel open now. It closes itself once that panel's tab is open; if it doesn't, close it. To
open the panel, double-click the <b>campy recording</b> icon.</p></main><script>
const key = new URLSearchParams(location.search).get("t") || "";
@TABS@
async function tick(){
  if(TAB.out) return;
  if(TAB.asking){ tabWaiting(); return; }
  let r = null; TAB.asking = true;
  try { r = await tabFetch("/status.json?t=" + encodeURIComponent(key) + tabAsk()); } catch(e) {} finally { TAB.asking = false; }
  if(r && r.ok){ location.reload(); return; }
  tabAlive(false);
}
tick(); setInterval(tick, 2000);
</script></body></html>""".replace("@TABS@", TABS)
