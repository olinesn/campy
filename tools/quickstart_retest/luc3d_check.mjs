// Quickstart step 5, in a headless browser: open LUC3D, File ▸ Load SLP with the recording's campy-live.slp, then
// Select Session Folder with the recording's folder, as the page says. Checks that the load finishes without an
// error, with one view per camera and each camera's video, and saves a screenshot beside it.
//
//   PLAYWRIGHT_DIR=<folder with node_modules/playwright> node luc3d_check.mjs <recording folder> [LUC3D's URL]
//
// PLAYWRIGHT_DIR: LUC3D's own tests/e2e folder after its `npm install` has Playwright and its Chromium. Default
// URL: https://luc3d.sleap.ai/, the one the page sends readers to. Exit 0 when every check passes.
import { createRequire } from 'node:module';
import path from 'node:path';
import fs from 'node:fs';

const [recArg, urlArg] = process.argv.slice(2);
if (!recArg) { console.log('usage: node luc3d_check.mjs <recording folder> [url]'); process.exit(2); }
const pwDir = process.env.PLAYWRIGHT_DIR;
const require = createRequire(pwDir ? path.join(path.resolve(pwDir), 'package.json') : import.meta.url);
const { chromium } = require('playwright');

const rec = path.resolve(recArg);
const url = urlArg || 'https://luc3d.sleap.ai/';
const slp = path.join(rec, 'campy-live.slp');
if (!fs.existsSync(slp)) { console.log('FAILED: no campy-live.slp in', rec); process.exit(2); }
const cameras = fs.readdirSync(rec, { withFileTypes: true })
  .filter(d => d.isDirectory() && fs.readdirSync(path.join(rec, d.name)).some(f => f.endsWith('.mp4')))
  .map(d => d.name).sort();

let fails = 0;
const check = (ok, what, got) => {
  console.log((ok ? '  ✓ ' : '  ✗ ') + what + (got !== undefined ? ' — ' + JSON.stringify(got) : ''));
  if (!ok) fails++;
};

const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e).slice(0, 300)));
  await page.goto(url, { waitUntil: 'load', timeout: 120000 });
  await page.waitForFunction(() => window.__lucid && window.__lucid.state, null, { timeout: 120000 });
  // Every file pick goes through an <input> that Playwright answers
  await page.evaluate(() => { localStorage.setItem('folderConfirmTipDismissed', '1'); window.showOpenFilePicker = undefined; });

  page.once('filechooser', fc => fc.setFiles(slp));
  await page.evaluate(() => document.getElementById('menuLoadSlp').click());
  await page.waitForSelector('#videoSelectOverlay', { timeout: 60000 });
  const buttons = await page.$$eval('#videoSelectOverlay button', bs => bs.map(b => b.textContent));
  check(buttons.includes('Select Session Folder'), 'LUC3D asks for the videos, with Select Session Folder', buttons);
  const chooser = page.waitForEvent('filechooser', { timeout: 15000 });
  await page.evaluate(() => [...document.querySelectorAll('#videoSelectOverlay button')]
    .find(b => b.textContent === 'Select Session Folder').click());
  await (await chooser).setFiles(rec);
  const done = await page.waitForFunction(() => /SLP loaded|error/i.test(document.getElementById('statusText').textContent),
    null, { timeout: 180000 }).then(() => true, () => false);
  await page.waitForTimeout(3000);
  const status = await page.evaluate(() => document.getElementById('statusText').textContent);
  check(done && !/error/i.test(status), 'the load finishes without an error', status);

  const views = await page.evaluate(() => window.__lucid.state.views.map(v => v.name).sort());
  check(JSON.stringify(views) === JSON.stringify(cameras), 'one view per camera folder', views);
  const videos = await page.evaluate(() => window.__lucid.state.videoFiles.map(v =>
    (v.assignedCamera || '(none)') + ' <- ' + (v.file ? (v.file.webkitRelativePath || v.file.name) : '(no file)')));
  check(videos.length === cameras.length && cameras.every(c => videos.some(v => v.startsWith(c + ' <- ') && v.includes('/' + c + '/'))),
    "each camera has its own folder's video", videos);
  const shot = path.join(rec, '..', 'luc3d-' + path.basename(rec) + '.png');
  await page.screenshot({ path: shot });
  console.log('screenshot:', shot);
  check(errors.length === 0, 'no page errors', errors);
} finally {
  await browser.close();
}
console.log(fails ? `FAILED (${fails})` : 'PASSED');
process.exit(fails ? 1 : 0);
