"""
The installer's page (campy/updater.py's Installer serves it): what a browser shows while the panel is closed for a switch
between versions, and what the desktop icon "Finish installing campy" opens after one that was cut off.

One file of HTML and JavaScript, with nothing from the internet and nothing of the panel's: it must work when the campy that
it belongs to doesn't. It asks /status.json once a second; what it shows is all in there:

  state      running: the steps, the bar, Stop; choose: which version now; done: how it ended
  steps      [{text, state ("", now, done, gone), expect (seconds), began}]
  title, text, why, notes, choices [{folder, version, label}], stop (whether it can be stopped now), opens (whether it can
  open the panel), log (its last lines), logfile, now (this computer's clock)

The bar goes by time: each step counts for as long as it is expected to take (measured when the version was tried), and never
says that a step is done before it is.
"""

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>campy installer</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<style>
:root{--bg:#f6f6f4;--card:#fff;--text:#1d1d1b;--muted:#63635e;--line:#dcdcd6;--ok:#2f7d32;--bad:#b3261e;--accent:#2f6fb5}
@media(prefers-color-scheme:dark){:root{--bg:#1a1a18;--card:#242422;--text:#ecece6;--muted:#a3a39c;--line:#3b3b38;--ok:#9ccc7f;--bad:#f2a19a;--accent:#8ab4e8}}
*{box-sizing:border-box}body{font:18px/1.5 system-ui,"Segoe UI",sans-serif;background:var(--bg);color:var(--text);margin:0;padding:2rem 1rem}
main{max-width:42rem;margin:0 auto;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1.5rem 1.75rem}
h1{font-size:1.35rem;margin:.1rem 0 .5rem}p{margin:.4rem 0}.small{color:var(--muted);font-size:.9rem}.err{color:var(--bad)}
.bar{height:14px;border-radius:7px;background:var(--line);overflow:hidden;margin:1rem 0 .35rem}.bar i{display:block;height:100%;width:0;background:var(--accent);transition:width .9s linear}
.bar.done i{background:var(--ok)}.bar.bad i{background:var(--bad)}
ol{list-style:none;padding:0;margin:1rem 0}li{padding:.15rem 0 .15rem 1.9rem;position:relative;color:var(--muted)}li::before{content:"\25cb";position:absolute;left:.25rem}
li.now{color:var(--text);font-weight:600}li.now::before{content:"\25b6";color:var(--accent)}li.done{color:var(--text)}li.done::before{content:"\2713";color:var(--ok)}
button{font:inherit;padding:.5rem 1rem;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);cursor:pointer;margin:.35rem .5rem .35rem 0}
button.go{border-color:var(--ok);color:var(--ok);font-weight:600}button:disabled{opacity:.5;cursor:default}button:focus-visible{outline:3px solid var(--accent)}
pre{font-size:.8rem;white-space:pre-wrap;overflow-wrap:anywhere;max-height:16rem;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:.6rem}
[hidden]{display:none!important}
</style></head><body><main>
<div class="small">campy installer</div>
<h1 id="title">&hellip;</h1>
<p id="text"></p><p id="why" class="err"></p>
<div id="progress"><div class="bar" id="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100"><i id="fill"></i></div><div id="left" class="small"></div></div>
<ol id="steps"></ol><ul id="notes"></ul>
<div id="buttons"></div>
<p id="said" class="err" role="alert"></p>
<details><summary>Details</summary><pre id="log"></pre><div class="small" id="logfile"></div></details>
<p id="keep" class="small"></p>
</main><script>
const $ = id => document.getElementById(id), q = path => path + location.search;
let buttonSig = "", lastSeen = Date.now(), logAtEnd = true, over = false;
function progress(S){ // {part: 0 to 1, left: seconds or null, slow}: by time, and never past a step that isn't done
  let all = 0, done = 0, slow = false;
  for(const x of S.steps||[]){
    const e = Math.max(1, x.expect||1); all += e;
    if(x.state == "done" || x.state == "gone") done += e;
    else if(x.state == "now"){ const t = Math.max(0, S.now - (x.began||S.now)); slow = t > 2*e + 10; done += Math.min(t, .95*e); }
  }
  return {part: all ? done/all : 0, left: slow || !all ? null : Math.max(1, Math.round(all - done)), slow};
}
function leftText(p){
  if(p.slow) return "This step takes longer than usual. It may still finish by itself.";
  return p.left == null ? "" : p.left < 60 ? "about " + (Math.ceil(p.left/5)*5) + " s left" : "about " + Math.ceil(p.left/60) + " min left";
}
async function press(path, body){
  for(const b of $("buttons").querySelectorAll("button")) b.disabled = true;
  let e = null;
  try { const r = await fetch(q(path), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body||{})}); e = (await r.json()).error || null; }
  catch(x) { e = "The installer doesn't answer."; }
  $("said").textContent = e || ""; buttonSig = "";
  if(!e && (path == "/open" || path == "/close")){ // this page has nothing more to say
    over = true; $("buttons").replaceChildren(); $("text").textContent = (path == "/open" ? "The panel opens in a tab of its own, in a moment. " : "") + "You can close this tab.";
  } else look();
}
function button(text, cls, act){ const b = document.createElement("button"); b.textContent = text; b.className = cls; b.onclick = act; $("buttons").append(b); }
function show(S){
  $("title").textContent = S.title||""; $("text").textContent = S.text||""; $("why").textContent = S.why||"";
  const p = progress(S), run = S.state == "running", ended = S.state == "done";
  $("progress").hidden = !(S.steps||[]).length || S.state == "choose"; const pct = Math.round(100*(ended && !S.bad ? 1 : p.part));
  $("fill").style.width = pct + "%"; $("bar").setAttribute("aria-valuenow", pct); $("bar").className = "bar" + (S.bad ? " bad" : ended ? " done" : "");
  $("left").textContent = run ? pct + "%" + (p.slow ? ". " : leftText(p) ? ", " : "") + leftText(p) : "";
  $("steps").replaceChildren(...(S.steps||[]).map(x => { const li = document.createElement("li"); li.className = x.state == "gone" ? "" : x.state; li.textContent = x.text + (x.state == "gone" ? " (it isn't there any more)" : ""); if(x.state == "now") li.setAttribute("aria-current", "step"); return li; }));
  $("notes").replaceChildren(...(S.notes||[]).map(x => { const li = document.createElement("li"); li.textContent = x; return li; }));
  const sig = JSON.stringify([S.state, S.stop, S.choices, S.opens, S.from]);
  if(sig != buttonSig){ buttonSig = sig; $("buttons").replaceChildren();
    if(run && S.stop) button("Stop, and stay with " + S.from, "", () => press("/stop"));
    for(const [n, c] of (S.state == "choose" ? S.choices||[] : []).entries()) button(c.label, n ? "" : "go", () => press("/choose", {folder: c.folder}));
    if(ended && S.opens) button("Open the panel", "go", () => press("/open"));
    if(ended) button("Close the installer", "", () => press("/close"));
  }
  const log = $("log"); logAtEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
  log.textContent = S.log||""; if(logAtEnd) log.scrollTop = log.scrollHeight;
  $("logfile").textContent = S.logfile ? "The whole log: " + S.logfile : "";
  $("keep").textContent = S.keep||"";
}
async function look(){
  if(over) return;
  let S = null;
  try { const r = await fetch(q("/status.json"), {cache: "no-store"}); S = await r.json(); } catch(e) {}
  if(S && S.updating){ lastSeen = Date.now(); show(S.updating); return; }
  if(S && S.state){ location.reload(); return; } // the panel is open again, at the same address
  if(Date.now() - lastSeen > 45000){ // nobody there for long
    $("title").textContent = "The installer has stopped"; $("progress").hidden = true; $("buttons").replaceChildren(); $("text").textContent =
      "If the panel doesn't open here within a minute, double-click “Finish installing campy” on the desktop. If that icon isn't there, nothing is left to finish: open the panel with its own icon.";
  } else $("left").textContent = "Opening the panel…";
}
look(); setInterval(look, 1000);
</script></body></html>"""
