"""Check the text in the docs' SVG drawings: any label that overlaps another or runs off the drawing.

    python3 tools/figcheck.py                        # every drawing in docs/images
    python3 tools/figcheck.py hardware-trigger-bus   # just these (names, or patterns such as 'hardware-*')
    python3 tools/figcheck.py --sheets /tmp/sheets   # also one contact sheet each in light and dark (PNG)

Run it after changing tools/hardware_figures.py or tools/lens_diagram.py. Looking at the drawings still matters
(a line can cross a label), but this finds the clashes between labels without reading every picture, and the
contact sheets show every drawing in both themes at once.

It draws the SVGs in headless Chrome, with this computer's fonts, and measures each <text>'s box. Chrome is found
from $CHROME, the usual install places, or the PATH (google-chrome, chromium, chrome). Exit status: 0 nothing
found, 1 something found (each one printed), 2 no Chrome or no report from it.
"""
import argparse
import fnmatch
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WIDTH = 900  # each drawing is shown this wide, as on GitHub's page width

# Overlaps smaller than this (in the drawing's own units) are a letter's side bearing, not a clash
MIN_OVERLAP_X, MIN_OVERLAP_Y, OUTSIDE_SLACK = 1, 2, 0.5

JS = r"""<script>
const out=[];
document.querySelectorAll('div[data-name]').forEach(d=>{
  const svg=d.querySelector('svg'), name=d.dataset.name, vb=svg.viewBox.baseVal, sr=svg.getBoundingClientRect();
  const k=sr.width/vb.width;
  const b=[...svg.querySelectorAll('text')].map(t=>{const r=t.getBoundingClientRect();
    return {t:t.textContent,x0:(r.left-sr.left)/k,y0:(r.top-sr.top)/k,x1:(r.right-sr.left)/k,y1:(r.bottom-sr.top)/k}});
  b.forEach(q=>{if(q.x0<-%(s)s||q.y0<-%(s)s||q.x1>vb.width+%(s)s||q.y1>vb.height+%(s)s)out.push(name+': outside the drawing: "'+q.t+'"')});
  for(let i=0;i<b.length;i++)for(let j=i+1;j<b.length;j++){const p=b[i],q=b[j];
    const ox=Math.min(p.x1,q.x1)-Math.max(p.x0,q.x0), oy=Math.min(p.y1,q.y1)-Math.max(p.y0,q.y0);
    if(ox>%(x)s&&oy>%(y)s)out.push(name+': overlap: "'+p.t+'" / "'+q.t+'"');}
});
document.getElementById('out').textContent='FIGCHECK\n'+out.join('\n')+'\nEND';
</script>""" % {"s": OUTSIDE_SLACK, "x": MIN_OVERLAP_X, "y": MIN_OVERLAP_Y}


def find_chrome():
    """Path to a Chrome or Chromium, or None."""
    if os.environ.get("CHROME"):
        return os.environ["CHROME"]
    places = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    for root in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
        if root:
            places.append(os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"))
    for p in places:
        if os.path.isfile(p):
            return p
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def drawings(folder, names):
    """(name, svg text) for each SVG in folder whose name (without .svg) matches one of names, or all of them."""
    out = []
    for p in sorted(glob.glob(os.path.join(folder, "*.svg"))):
        n = os.path.basename(p)[:-4]
        if names and not any(fnmatch.fnmatch(n, pat) for pat in names):
            continue
        with open(p, encoding="utf-8") as fh:
            out.append((n, fh.read()))
    return out


def _height(svg):
    """The drawing's height when shown WIDTH wide, from its width/height or its viewBox."""
    head = svg[:svg.find(">")]
    w, h = (re.search(rf'\b{a}="([\d.]+)"', head) for a in ("width", "height"))
    if w and h:
        return float(h.group(1)) * WIDTH / float(w.group(1))
    vb = re.search(r'viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+) ([\d.]+)"', head)
    return float(vb.group(2)) * WIDTH / float(vb.group(1)) if vb else WIDTH


def page(svgs, dark=False, script=False):
    """One HTML page with every drawing, in the light or the dark theme (the drawings switch with a media query)."""
    body = []
    for n, s in svgs:
        s = s.replace("@media (prefers-color-scheme: dark)", "@media all" if dark else "@media not all")
        body.append(f'<div data-name="{n}" style="width:{WIDTH}px">{s}</div>')
    bg = "#16181c" if dark else "#fbfaf7"
    return (f'<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;background:{bg}">'
            + "".join(body) + '<pre id="out"></pre>' + (JS if script else "") + "</body></html>")


def check(chrome, svgs, sheets=None):
    """Problems found (a list of lines), or None if Chrome gave no report. Writes contact sheets to sheets if set."""
    with tempfile.TemporaryDirectory() as tmp:
        prof = os.path.join(tmp, "profile")
        # --use-mock-keychain: without it, Chrome on macOS asks the login keychain, and where there is none (a test
        # run with a HOME of its own) macOS puts "Keychain Not Found" on the screen
        flags = [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--use-mock-keychain",
                 f"--user-data-dir={prof}"]
        if sheets:
            os.makedirs(sheets, exist_ok=True)
            h = int(sum(_height(s) for _, s in svgs)) + 20
            for dark in (False, True):
                name = f"sheet-{'dark' if dark else 'light'}"
                p = Path(tmp, name + ".html")
                p.write_text(page(svgs, dark), encoding="utf-8")
                subprocess.run(flags + ["--hide-scrollbars", "--force-device-scale-factor=1", f"--window-size={WIDTH},{h}",
                                        f"--screenshot={os.path.join(os.path.abspath(sheets), name + '.png')}", p.as_uri()],
                               capture_output=True, timeout=120)
        p = Path(tmp, "check.html")
        p.write_text(page(svgs, script=True), encoding="utf-8")
        r = subprocess.run(flags + [f"--window-size={WIDTH},800", "--virtual-time-budget=3000", "--dump-dom", p.as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    m = re.search(r"FIGCHECK\n(.*?)\nEND", r.stdout, re.S)
    if not m:
        return None
    return [line for line in m.group(1).split("\n") if line]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("names", nargs="*", help="drawings to check, by name without .svg (patterns allowed); all by default")
    ap.add_argument("--dir", default=str(REPO / "docs" / "images"), help="folder of SVGs (default: docs/images)")
    ap.add_argument("--sheets", metavar="FOLDER", help="also write sheet-light.png and sheet-dark.png here")
    a = ap.parse_args(argv)
    svgs = drawings(a.dir, a.names)
    if not svgs:
        print(f"no drawings match in {a.dir}", file=sys.stderr)
        return 2
    chrome = find_chrome()
    if not chrome:
        print("no Chrome found: set CHROME to its path", file=sys.stderr)
        return 2
    try:
        problems = check(chrome, svgs, a.sheets)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"could not run Chrome ({chrome}): {e}", file=sys.stderr)
        return 2
    if problems is None:
        print(f"no report from Chrome ({chrome})", file=sys.stderr)
        return 2
    n = f"{len(svgs)} drawing" + ("s" if len(svgs) != 1 else "")
    print("\n".join(problems) if problems else f"{n}: no text overlaps or runs off the drawing")
    if a.sheets:
        print(f"contact sheets: {os.path.join(a.sheets, 'sheet-light.png')}, {os.path.join(a.sheets, 'sheet-dark.png')}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
