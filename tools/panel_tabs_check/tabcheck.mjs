// Real-browser check of the panel's one-tab behaviour (pull request 730), on macOS: a scratch profile of Chrome or Edge
// (driven over the DevTools protocol) or Firefox (WebDriver BiDi); the real panel (python -m campy.session panel) on an
// emulated-camera config, with $BROWSER opening its tabs in that profile from the command line, as the default
// browser does. Not run in CI (it needs the browsers); run it by hand after a change to the page's tab script (TABS in
// campy/panelpage.py), on the Mac under the rig lock with the browser lock inside. Windows: tabcheck_win.py.
//   node tools/panel_tabs_check/tabcheck.mjs <chrome|edge|firefox> <campy folder> <scratch folder> <python>
// It ends ALL PASSED (exit 0) or N FAILED (exit 1). TABCHECK_BROWSER=<path> runs another build of the browser.
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const [which, WT, S, PY] = process.argv.slice(2);
const APPS = {chrome: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  edge: '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge', firefox: '/Applications/Firefox.app/Contents/MacOS/firefox'};
const BIN = process.env.TABCHECK_BROWSER || APPS[which];
const HERE = path.dirname(fileURLToPath(import.meta.url));
const DBG = {chrome: 9223, edge: 9224, firefox: 9225}[which], BASE = 18865;
const run = path.join(S, which); fs.rmSync(run, {recursive: true, force: true}); fs.mkdirSync(run, {recursive: true});
const prof = path.join(run, 'profile'); fs.mkdirSync(prof, {recursive: true});
const sleep = ms => new Promise(r => setTimeout(r, ms));
const t0 = Date.now(); const log = (...a) => console.log(((Date.now() - t0) / 1000).toFixed(1).padStart(6) + 's', ...a);
let failures = 0;
function check(ok, what){ log(ok ? 'PASS' : 'FAIL', what); if(!ok) failures++; }

// The config and a home of its own (the panel's key, panel.json, status)
const config = spawnSync(PY, [path.join(HERE, 'make_config.py'), WT, run], {encoding: 'utf8'}).stdout.trim();
const home = path.join(run, 'home');
const browserSh = path.join(run, 'browser.sh');
// --use-mock-keychain: the panel runs browser.sh under a HOME with no keychain, where macOS would ask for one
const profArg = which == 'firefox' ? `--profile "${prof}"` : `--user-data-dir="${prof}" --use-mock-keychain`;
fs.writeFileSync(browserSh, `#!/bin/sh\necho "$(date +%T) $1" >> "${run}/opened.txt"\nexec "${BIN}" ${profArg} "$1"\n`);
fs.chmodSync(browserSh, 0o755);
const env = {...process.env, PYTHONPATH: WT, PYTHONUNBUFFERED: '1', HOME: home, USERPROFILE: home,
  CAMPY_STATUS_DIR: path.join(home, 'status'), BROWSER: browserSh};
delete env.IMAGEIO_FFMPEG_EXE; delete env.CAMPY_LIVE_PYTHON;
const isPanel = u => /^http:\/\/127\.0\.0\.1:188\d\d\//.test(u);

let browser, D, launch = null;
if(which == 'firefox'){
  // Firefox: WebDriver BiDi. Its "recommended" automation preferences off, so window.close follows the browser's own rules
  fs.writeFileSync(path.join(prof, 'user.js'), 'user_pref("remote.prefs.recommended", false);\nuser_pref("browser.shell.checkDefaultBrowser", false);\n' +
    'user_pref("datareporting.policy.dataSubmissionEnabled", false);\nuser_pref("browser.aboutwelcome.enabled", false);\n');
  browser = spawn(BIN, ['--profile', prof, '--remote-debugging-port', String(DBG), 'about:blank'], {stdio: 'ignore', env: {...process.env, MOZ_REMOTE_SETTINGS_DEVTOOLS: '1'}});
  let ws = null, next = 1; const waiting = new Map();
  for(let i = 0; i < 100 && !ws; i++){ try { const w = new WebSocket(`ws://127.0.0.1:${DBG}/session`);
    await new Promise((res, rej) => { w.onopen = res; w.onerror = rej; }); ws = w; } catch(e) { await sleep(300); } }
  ws.onmessage = e => { const m = JSON.parse(e.data); if(m.id && waiting.has(m.id)){ waiting.get(m.id)(m); waiting.delete(m.id); } };
  const call = (method, params = {}) => { let done = false;
    return Promise.race([new Promise(res => { const id = next++; waiting.set(id, m => { done = true; res(m); }); ws.send(JSON.stringify({id, method, params})); }),
      sleep(10000).then(() => { if(!done) log('  (firefox: no answer to ' + method + ' in 10 s)'); return {error: 'timeout'}; })]); };
  const sess = await call('session.new', {capabilities: {}});
  log('firefox', sess.result ? sess.result.capabilities.browserVersion : JSON.stringify(sess));
  D = {
    async tabs(){ const m = await call('browsingContext.getTree', {maxDepth: 0}); return (m.result.contexts || []).filter(c => isPanel(c.url)).map(c => ({id: c.context, url: c.url})); },
    async evaluate(t, expr){ const m = await call('script.evaluate', {expression: expr, target: {context: t.id}, awaitPromise: true});
      return m.result && m.result.result ? m.result.result.value : JSON.stringify(m.error || m); },
    async front(t){ await call('browsingContext.activate', {context: t.id}); },
    async blank(){ await call('browsingContext.create', {type: 'tab'}); },
    async closeBlank(){ const m = await call('browsingContext.getTree', {maxDepth: 0}); for(const c of m.result.contexts) if(c.url == 'about:blank' && m.result.contexts.length > 1) await call('browsingContext.close', {context: c.context}); },
    async open(u){ const m = await call('browsingContext.create', {type: 'tab'}); if(!m.result) throw new Error('browsingContext.create: ' + JSON.stringify(m)); await call('browsingContext.navigate', {context: m.result.context, url: u, wait: 'complete'}); },
    async clickClose(t){ await call('script.evaluate', {expression: 'window.confirm = () => true; setTimeout(() => document.getElementById("close").click(), 0); 1', target: {context: t.id}, awaitPromise: false}); },
    async version(){ return ''; },
  };
} else {
  const json = async (p, method = 'GET') => (await fetch(`http://127.0.0.1:${DBG}${p}`, {method})).json();
  launch = async (...extra) => {
    browser = spawn(BIN, [`--user-data-dir=${prof}`, `--remote-debugging-port=${DBG}`, '--no-first-run', '--use-mock-keychain',
      '--no-default-browser-check', '--disable-features=Translate', ...(extra.length ? extra : ['about:blank'])], {stdio: 'ignore'});
    for(let i = 0; i < 100; i++){ try { await json('/json/version'); break; } catch(e) { await sleep(200); } } };
  await launch();
  log(which, (await json('/json/version')).Browser);
  async function cdp(wsUrl, method, params = {}){
    const ws = new WebSocket(wsUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    const answer = new Promise(res => { ws.onmessage = e => { const m = JSON.parse(e.data); if(m.id == 1) res(m); }; });
    ws.send(JSON.stringify({id: 1, method, params}));
    const m = await Promise.race([answer, sleep(5000).then(() => ({error: 'timeout'}))]); ws.close(); return m;
  }
  D = {
    async tabs(){ return (await json('/json/list')).filter(t => t.type == 'page' && isPanel(t.url)); },
    async evaluate(t, expr){ const m = await cdp(t.webSocketDebuggerUrl, 'Runtime.evaluate', {expression: expr, returnByValue: true, awaitPromise: true});
      return m.result && m.result.result ? m.result.result.value : JSON.stringify(m); },
    async front(t){ await cdp(t.webSocketDebuggerUrl, 'Page.bringToFront'); },
    async blank(){ await json('/json/new?about:blank', 'PUT'); },
    async closeBlank(){ for(const t of (await json('/json/list')).filter(t => t.type == 'page' && t.url == 'about:blank')) await fetch(`http://127.0.0.1:${DBG}/json/close/${t.id}`); },
    async open(u){ await json(`/json/new?${encodeURIComponent(u)}`, 'PUT'); },
    async clickClose(t){ await cdp(t.webSocketDebuggerUrl, 'Runtime.evaluate', {expression: 'window.confirm = () => true; setTimeout(() => document.getElementById("close").click(), 0); 1'}); },
    async quit(){ const v = await json('/json/version'); const gone = new Promise(r => browser.once('exit', r));
      await cdp(v.webSocketDebuggerUrl, 'Browser.close'); await gone; }, // a clean quit, so the browser keeps its tabs to restore
    async urls(){ return (await json('/json/list')).filter(t => t.type == 'page').map(t => t.url); },
  };
}
const tabs = () => D.tabs();
const evaluate = (t, e) => D.evaluate(t, e);
async function describe(){ const ts = await tabs(); const out = [];
  for(const t of ts) out.push({port: new URL(t.url).port, id: String(t.id).slice(0, 6), state: await evaluate(t, 'document.visibilityState + " | history " + history.length + " | " + ((document.getElementById("state")||{}).textContent || (document.querySelector("h1,h2")||{}).textContent || "")')});
  return out; }
async function settle(ms = 6000){ await sleep(ms); const d = await describe(); log('panel tabs:', JSON.stringify(d)); return d; }
async function front(){ const ts = await tabs(); if(ts.length) await D.front(ts[0]); }

let panel = null, lines = [];
function start(port = BASE){
  lines = [];
  panel = spawn(PY, ['-m', 'campy.session', 'panel', config, '--port', String(port)], {cwd: run, env, detached: true});
  panel.stdout.on('data', d => { lines.push(...String(d).split('\n')); });
  panel.stderr.on('data', d => { lines.push(...String(d).split('\n')); });
}
async function url(){ for(let i = 0; i < 300; i++){ const m = lines.map(l => /The panel: (http:\S+)/.exec(l)).find(Boolean); if(m) return m[1]; await sleep(100); }
  throw new Error('no panel address: ' + lines.join('\n')); }
async function stopCtrlC(){ process.kill(-panel.pid, 'SIGINT'); await new Promise(r => panel.once('exit', r)); }
async function stopClose(u){ const [b, k] = u.split('/?t='); await fetch(`${b}/close?t=${k}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  await new Promise(r => panel.once('exit', r)); }
const opened = () => fs.existsSync(path.join(run, 'opened.txt')) ? fs.readFileSync(path.join(run, 'opened.txt'), 'utf8').trim().split('\n').length : 0;
const alive = d => d.length == 1 && /Ready to record/.test(d[0].state); // the live panel's state, not an error page's heading

try {
  log('1. first start, no tab: the panel opens one');
  start(); let u = await url(); let d = await settle();
  check(opened() == 1 && alive(d), 'one live tab, opened by the panel');
  await front();

  log('2. Ctrl-C, started again, its tab in front: the tab comes back, none opened');
  await stopCtrlC(); d = await settle(3000); check(d.length == 1 && /Panel not running/.test(d[0].state), 'the tab says the panel is closed');
  const shown = /^visible/.test(d[0].state);
  start(); u = await url(); d = await settle();
  if(shown) check(opened() == 1 && lines.some(l => /already open in the browser, on screen, so no new tab/.test(l)), 'no tab opened: the panel said a tab on screen shows it');
  else check(opened() == 2, 'the tab was out of sight (the window covered): one opened, in front');
  check(alive(d), 'one tab, showing the live panel');

  log('3. a second launch while it is open: a new tab, the old one closes itself');
  const before = (await tabs()).map(t => t.id);
  spawnSync(PY, ['-m', 'campy.session', 'panel', config], {cwd: run, env, encoding: 'utf8'});
  d = await settle(); const now = (await tabs()).map(t => t.id);
  const o3 = opened();
  check(alive(d) && !before.includes(now[0]), 'one live tab, the new one (' + o3 + ' opened so far)');

  log('4. rig_desktop.ps1\'s close (POST /close), the tab behind another (out of sight), started again');
  const tab = (await tabs())[0];
  await D.blank();
  await stopClose(u); await sleep(1500);
  log('its visibility:', await evaluate(tab, 'document.visibilityState'));
  start(); u = await url(); d = await settle();
  check(opened() == o3 + 1 && alive(d), 'one live tab (the panel opened one, the hidden one gave way)');
  await D.closeBlank();
  await front();

  log('5. the port taken while it is closed: the panel moves up, the tab follows it');
  await stopClose(u);
  const blocker = net.createServer(); await new Promise(r => blocker.listen(BASE, '127.0.0.1', r));
  await sleep(1500);
  start(); u = await url(); log('the panel:', new URL(u).port);
  { const t0 = Date.now(); let ok = false;
    while(Date.now() - t0 < 25000){ await sleep(1000); d = await describe(); ok = alive(d) && d[0].port == String(BASE + 1); if(ok) break; }
    log('panel tabs:', JSON.stringify(d), 'after', ((Date.now() - t0) / 1000).toFixed(1), 's');
    check(new URL(u).port == String(BASE + 1) && ok, 'one live tab, on the new port, within 25 s'); }
  log('opened by the panel so far:', opened());
  await stopClose(u); blocker.close(); await sleep(1500);
  start(); u = await url(); d = await settle(8000);
  check(alive(d) && d[0].port == String(BASE), 'back on its own port: one live tab there');

  log('6. three more tabs of the panel (as left by earlier panels, reloaded): they come down to one');
  for(let i = 0; i < 3; i++) await D.open(u);
  d = await settle();
  check(alive(d), 'one live tab');

  log('7. the page\'s Close: the tab closes itself; the next start opens one');
  await front(); const t7 = (await tabs())[0];
  await D.clickClose(t7);
  await new Promise(r => panel.once('exit', r)); d = await settle(3000);
  check(d.length == 0, 'no panel tab left');
  const o7 = opened(); start(); u = await url(); d = await settle();
  check(opened() == o7 + 1 && alive(d), 'one live tab, opened by the panel');

  log('8. a key made new (--new-key): the old tab gives way to the new panel\'s');
  await stopClose(u);
  panel = spawn(PY, ['-m', 'campy.session', 'panel', config, '--port', String(BASE), '--new-key'], {cwd: run, env, detached: true});
  lines = []; panel.stdout.on('data', x => lines.push(...String(x).split('\n')));
  u = await url(); d = await settle(8000);
  check(alive(d), 'one live tab, with the new key');

  if(D.quit){
    log('9. the browser quit and started again, restoring its tabs, with the panel running: the tab comes back');
    await front(); await D.quit(); await sleep(1000);
    await launch('--restore-last-session'); d = await settle(8000);
    check(alive(d), 'one live tab, restored'); log('pages:', JSON.stringify(await D.urls()));

    log('10. the same with the panel closed meanwhile (a restart where the browser comes back first), then the panel started');
    await D.quit(); await stopClose(u); await sleep(1000);
    await launch('--restore-last-session'); await sleep(4000);
    log('restored, no panel yet:', JSON.stringify(await D.urls()), JSON.stringify(await describe()));
    const o10 = opened(); start(); u = await url();
    let t10 = Date.now(), ok10 = false;
    while(Date.now() - t10 < 40000){ await sleep(1000); d = await describe(); ok10 = alive(d); if(ok10) break; }
    log('panel tabs:', JSON.stringify(d), 'after', ((Date.now() - t10) / 1000).toFixed(1), 's; opened by the panel:', opened() - o10);
    check(ok10, 'one live tab within 40 s of the panel starting');
    const left = (await D.urls()).filter(x => x != 'about:blank'); log('pages left:', JSON.stringify(left));
    check(left.length == 1, 'no other page left (an error page from the restore included)');
  } else log('9-10. restoring tabs after a restart: not run in this browser');
  await stopClose(u);
} catch(e) { log('ERROR', e.stack || e); failures++; }
finally {
  try { if(panel && panel.exitCode == null) process.kill(-panel.pid, 'SIGINT'); } catch(e) {}
  await sleep(1000); browser.kill(); await sleep(500);
  log(failures ? `${failures} FAILED` : 'ALL PASSED');
  process.exit(failures ? 1 : 0);
}
