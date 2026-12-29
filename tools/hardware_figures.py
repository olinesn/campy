#!/usr/bin/env python3
"""Draw docs/hardware.md's cartoons and diagrams (docs/images/hardware-*.svg).

Each drawing explains one idea of the page in pictures: the rig at a glance, one
camera's parts, the trigger wiring (and the same with a distribution block), how many cameras a USB controller takes, how a
lens's focal length sets the width it sees, which light each camera sees, why a
PWM-dimmed light flickers, the GPU's clock, the CPU's cores, the time each set of
frames has, the machines measured, how long a video disk lasts, and how to test a
new machine. Their numbers are the page's own; when the page changes one, change
it here too and run the script again. Never hand-edit the SVGs.
Then run tools/figcheck.py, which finds any label that overlaps another or runs off
its drawing, and look at its contact sheets (--sheets).

Every drawing follows the reader's light or dark theme (prefers-color-scheme).

The script also keeps the two pages that show them in step: it rewrites each drawing's
alt text in docs/hardware.md, and the drawings that docs/hardware-guide.html shows inline
(GUIDE_FIGS, between its "hardware_figures.py: <name>" comments, with their shared CSS between
its "hardware_figures.py" CSS comments), so they follow the guide's own theme switch too. It
stops if a page has lost an image or a comment. tests/test_hardware_figures.py fails when the
SVGs, the alt text or the guide's copies differ from what the script makes.

    python3 tools/hardware_figures.py          # writes every drawing
    python3 tools/hardware_figures.py rig usb  # only these (names below)

Standard library only.
"""
import math
import os
import re
import sys
from xml.sax.saxutils import escape

DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs")
OUT = os.path.join(DOCS, "images")
MD = os.path.join(DOCS, "hardware.md")
GUIDE = os.path.join(DOCS, "hardware-guide.html")
W = 900

CSS = """
svg{--bg:#fbfaf7;--fg:#1f2328;--muted:#5f666e;--line:#b9b4a9;--panel:#f1eee7;--panel2:#e3dfd5;--edge:#8c8578;
--body:#34383e;--bodys:#15171a;--lens:#1b1d21;--ring:#8d949d;--glass:#9fc4d8;--led:#2da44e;
--usb:#1f6feb;--trig:#d97706;--gnd:#57606a;--usbc:#8c959f;--pcb:#0f766e;--pcbs:#0a4f4a;--nano:#1d4f73;--term:#b7bec7;
--p:#1f6feb;--pfill:#dbe8fd;--e:#0b8a63;--efill:#d4efe5;--warn:#c2410c;--wfill:#fbe2d3;--ok:#0b8a63;--bad:#c2410c;
--ir:#be123c;--irfill:#fbd5dd;--purple:#8250df;--pufill:#ebe1fb;--amber:#9a6700;--amfill:#fbefc9;
--mA:#5e5650;--mAs:#2f2b28;--mB:#efe8dd;--mBs:#7d746a;--screen:#11161c;--inside:#2b2f36;--metal:#c7ccd2;--metals:#6e7681;
--lever:#f39a45;--levers:#a3590f;--copper:#c8892e;--insul:#ffffff;
color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
@media (prefers-color-scheme: dark){svg{--bg:#16181c;--fg:#e6e4df;--muted:#a3a9b1;--line:#555a63;--panel:#1f2227;
--panel2:#2a2d34;--edge:#7a818b;--body:#4d535b;--bodys:#b9bfc7;--lens:#30353c;--ring:#8f969f;--glass:#5d8aa3;--led:#3fb950;
--usb:#6ea8ff;--trig:#f5a524;--gnd:#9aa4ae;--usbc:#7d8590;--pcb:#138a80;--pcbs:#5fc4b8;--nano:#2c6a96;--term:#6b7480;
--p:#6ea8ff;--pfill:#1b2a42;--e:#3fcf9f;--efill:#14302a;--warn:#ff9a66;--wfill:#3b2519;--ok:#3fcf9f;--bad:#ff8a5c;
--ir:#fb7185;--irfill:#3d1b24;--purple:#b69cff;--pufill:#2a2340;--amber:#d29922;--amfill:#352a12;
--mA:#6e665f;--mAs:#d3cabe;--mB:#e3dbcf;--mBs:#a39a8f;--screen:#0a0d11;--inside:#0f1115;--metal:#7d848d;--metals:#c3c9d0;
--lever:#d9822b;--levers:#f6b26b;--copper:#e0a246;--insul:#d9dde2}}
.bg{fill:var(--bg)}
.h{fill:var(--fg);font-size:19px;font-weight:650}
.t{fill:var(--fg);font-size:14px}
.ts{fill:var(--fg);font-size:12.5px}
.m{fill:var(--muted);font-size:13px}
.ms{fill:var(--muted);font-size:11.5px}
.b{font-weight:650}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
.fg{fill:var(--fg)}.muted{fill:var(--muted)}
.panel{fill:var(--panel);stroke:var(--line);stroke-width:1}
.panel2{fill:var(--panel2);stroke:var(--edge);stroke-width:1.2}
.lead{stroke:var(--muted);stroke-width:1;fill:none}
.axis{stroke:var(--muted);stroke-width:1;fill:none}
.grid{stroke:var(--line);stroke-width:.8;fill:none;stroke-dasharray:3 3}
.cam-body{fill:var(--body);stroke:var(--bodys);stroke-width:1.2}
.cam-lens{fill:var(--lens);stroke:var(--bodys);stroke-width:1.2}
.cam-ring{fill:var(--ring)}
.cam-glass{fill:var(--glass)}
.cam-led{fill:var(--led)}
.glass{fill:var(--glass);fill-opacity:.14;stroke:var(--fg);stroke-opacity:.65;stroke-width:1.2}
.glass-top{fill:var(--glass);fill-opacity:.22;stroke:var(--fg);stroke-opacity:.65;stroke-width:1.2}
.bedding{fill:var(--amfill);stroke:none}
.frame{fill:var(--metal);stroke:var(--metals);stroke-width:1}
.metal{fill:var(--metal);stroke:var(--metals);stroke-width:1}
.ridge{stroke:var(--metals);stroke-width:.9}
.boot{fill:var(--body);stroke:var(--bodys);stroke-width:.8}
.lead-c{stroke:var(--body);stroke-width:4.5;fill:none;stroke-linecap:round}
.wago{fill:var(--panel2);stroke:var(--edge);stroke-width:1}
.lever{fill:var(--lever);stroke:var(--levers);stroke-width:.8}
.hole{fill:var(--inside)}
.coax{stroke:var(--body);stroke-width:8;fill:none;stroke-linecap:round;stroke-linejoin:round}
.coax-core{stroke:var(--trig);stroke-width:2.4;fill:none;stroke-linecap:round;stroke-linejoin:round}
.jacket{stroke:var(--body);stroke-width:6;fill:none;stroke-linecap:round;stroke-linejoin:round}
.badge{fill:var(--fg)}.badge-t{fill:var(--bg);font-size:12px;font-weight:700}
.wood{fill:var(--panel2);stroke:var(--edge);stroke-width:1}
.usb{stroke:var(--usb);stroke-width:2.6;fill:none;stroke-linecap:round;stroke-linejoin:round}
.trig{stroke:var(--trig);stroke-width:3;fill:none;stroke-linecap:round;stroke-linejoin:round}
.trig-thin{stroke:var(--trig);stroke-width:2;fill:none;stroke-linecap:round;stroke-linejoin:round}
.gnd{stroke:var(--gnd);stroke-width:2;fill:none;stroke-linecap:round;stroke-linejoin:round}
.usbc{stroke:var(--usbc);stroke-width:2.4;fill:none;stroke-linecap:round;stroke-linejoin:round}
.pcb{fill:var(--pcb);stroke:var(--pcbs);stroke-width:1}
.nano{fill:var(--nano);stroke:var(--bodys);stroke-width:1}
.term{fill:var(--term);stroke:var(--metals);stroke-width:.8}
.mA{fill:var(--mA);stroke:var(--mAs);stroke-width:1.1}
.mB{fill:var(--mB);stroke:var(--mBs);stroke-width:1.1}
.tailA{stroke:var(--mAs);stroke-width:1.8;fill:none;stroke-linecap:round}
.tailB{stroke:var(--mBs);stroke-width:1.8;fill:none;stroke-linecap:round}
.eye{fill:#111}
.nose{fill:#e58fa0}
.screen{fill:var(--screen);stroke:var(--bodys);stroke-width:2}
.inside{fill:var(--inside)}
.cone{fill:var(--usb);fill-opacity:.06;stroke:none}
.ray{stroke:var(--ir);stroke-width:1.4;stroke-dasharray:2 5;stroke-linecap:round;fill:none;opacity:.75}
.p-core{fill:var(--pfill);stroke:var(--p);stroke-width:1.6}
.e-core{fill:var(--efill);stroke:var(--e);stroke-width:1.4}
.w-core{fill:var(--wfill);stroke:var(--warn);stroke-width:1.8}
.good{fill:var(--ok)}.badf{fill:var(--bad)}
.okline{stroke:var(--ok)}.badline{stroke:var(--bad)}
.set{fill:var(--usb)}
.set-slow{fill:var(--warn)}
.threed{fill:var(--purple)}
.hatch-line{stroke:var(--muted);stroke-width:1.2;opacity:.6}
"""

DEFS = """<defs>
<pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
<rect width="6" height="6" fill="none"/><line x1="0" y1="0" x2="0" y2="6" class="hatch-line"/></pattern>
<pattern id="whatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
<line x1="0" y1="0" x2="0" y2="7" style="stroke:var(--warn);stroke-width:1.4;opacity:.55"/></pattern>
<linearGradient id="spectrum" x1="0" x2="1" y1="0" y2="0">
<stop offset="0" stop-color="#7b3fe4"/><stop offset=".17" stop-color="#2f6bff"/><stop offset=".33" stop-color="#19b6c9"/>
<stop offset=".5" stop-color="#3fbf3f"/><stop offset=".67" stop-color="#f2d22e"/><stop offset=".83" stop-color="#f08a24"/>
<stop offset="1" stop-color="#d7263d"/></linearGradient>
<linearGradient id="infrared" x1="0" x2="1" y1="0" y2="0">
<stop offset="0" stop-color="#7a1426"/><stop offset="1" stop-color="#2a0a10"/></linearGradient>
<linearGradient id="fadeR" x1="0" x2="1" y1="0" y2="0">
<stop offset="0" stop-color="var(--fg)" stop-opacity=".55"/><stop offset=".55" stop-color="var(--fg)" stop-opacity=".45"/>
<stop offset="1" stop-color="var(--fg)" stop-opacity=".08"/></linearGradient>
<linearGradient id="mouseSee" x1="0" x2="1" y1="0" y2="0">
<stop offset="0" stop-color="var(--fg)" stop-opacity=".55"/><stop offset=".28" stop-color="var(--fg)" stop-opacity=".45"/>
<stop offset=".45" stop-color="var(--fg)" stop-opacity=".1"/><stop offset=".6" stop-color="var(--fg)" stop-opacity=".03"/>
<stop offset="1" stop-color="var(--fg)" stop-opacity=".02"/></linearGradient>
<marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
<path d="M0,0 L10,5 L0,10 z" style="fill:var(--muted)"/></marker>
</defs>"""


def f(v):
    """A number for SVG: at most 1 decimal, no trailing zeros."""
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s


class Fig:
    def __init__(self, name, h, label):
        self.name, self.h, self.label, self.parts = name, h, label, []

    def add(self, *s):
        self.parts.extend(s)

    def text(self, x, y, s, cls="t", anchor="start", extra=""):
        a = "" if anchor == "start" else f' text-anchor="{anchor}"'
        self.add(f'<text x="{f(x)}" y="{f(y)}" class="{cls}"{a}{extra}>{escape(s)}</text>')

    def lines(self, x, y, rows, cls="t", anchor="start", dy=17):
        for i, s in enumerate(rows):
            self.text(x, y + i * dy, s, cls, anchor)

    def rich(self, x, y, runs, cls="t", anchor="start"):
        """One line of text in several styles: runs of (text, extra class or '')."""
        a = "" if anchor == "start" else f' text-anchor="{anchor}"'
        inner = "".join(f'<tspan class="{c}">{escape(s)}</tspan>' if c else escape(s) for s, c in runs)
        self.add(f'<text x="{f(x)}" y="{f(y)}" class="{cls}"{a}>{inner}</text>')

    def lead(self, x1, y1, x2, y2, dot=True):
        self.add(f'<path d="M{f(x1)},{f(y1)} L{f(x2)},{f(y2)}" class="lead"/>')
        if dot:
            self.add(f'<circle cx="{f(x1)}" cy="{f(y1)}" r="2.4" class="muted"/>')

    def body(self):
        """Defs, background and parts, with this drawing's own ids, so several can share a page."""
        ns = f"hw-{self.name}-"
        inner = "\n".join([DEFS, f'<rect class="bg" width="{W}" height="{self.h}" rx="10"/>', *self.parts])
        return inner.replace("url(#", f"url(#{ns}").replace(' id="', f' id="{ns}')

    def aria(self):
        return escape(self.label, {chr(34): "&quot;"})

    def svg(self):
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {self.h}" width="{W}" height="{self.h}" '
                f'role="img" aria-label="{self.aria()}">')
        return "\n".join([head, f"<style>{CSS}</style>", self.body(), "</svg>\n"])

    def inline(self):
        """For docs/hardware-guide.html: no style of its own (guide_css() is in the guide's)."""
        return (f'<svg class="hwfig" viewBox="0 0 {W} {self.h}" role="img" aria-label="{self.aria()}">\n'
                f"{self.body()}\n</svg>")

    def save(self):
        path = os.path.join(OUT, f"hardware-{self.name}.svg")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.svg())
        return path


# --- parts ------------------------------------------------------------------

def camera(x, y, rot=0.0, s=1.0):
    """A machine-vision camera from the side, lens pointing along rot (degrees); (x, y) is its lens mount."""
    return (f'<g transform="translate({f(x)},{f(y)}) rotate({f(rot)}) scale({s})">'
            '<rect x="-30" y="-15" width="30" height="30" rx="4" class="cam-body"/>'
            '<circle cx="-7" cy="-9" r="1.9" class="cam-led"/>'
            '<rect x="0" y="-9" width="3" height="18" class="cam-ring"/>'
            '<rect x="3" y="-12" width="26" height="24" rx="3" class="cam-lens"/>'
            '<rect x="9" y="-12" width="3.5" height="24" class="cam-ring"/>'
            '<rect x="18" y="-12" width="3.5" height="24" class="cam-ring"/>'
            '<rect x="29" y="-10" width="2.5" height="20" rx="1" class="cam-glass"/></g>')


def cam_icon(x, y, s=1.0, cls="cam-body"):
    """A small camera seen from the front, centred on (x, y)."""
    return (f'<g transform="translate({f(x)},{f(y)}) scale({s})">'
            f'<rect x="-8" y="-7" width="16" height="14" rx="2.5" class="{cls}"/>'
            '<circle cx="0" cy="0" r="4.6" class="cam-lens"/><circle cx="0" cy="0" r="2" class="cam-glass"/></g>')


def mouse(x, y, s=1.0, flip=False, cls="mA"):
    """A mouse walking, from the side, feet on (x, y), facing right (left if flip)."""
    tail = "tailA" if cls == "mA" else "tailB"
    sx = -s if flip else s
    return (f'<g transform="translate({f(x)},{f(y)}) scale({f(sx)},{f(s)})">'
            f'<path d="M-20,-6 C-34,-2 -38,-13 -54,-7" class="{tail}"/>'
            f'<ellipse cx="-2" cy="-11" rx="21" ry="11" class="{cls}"/>'
            f'<path d="M8,-19 C18,-23 30,-17 36,-11 C30,-6 20,-4 8,-5 Z" class="{cls}"/>'
            f'<ellipse cx="12" cy="-20" rx="4.6" ry="5.6" class="{cls}"/>'
            '<circle cx="25" cy="-14" r="1.6" class="eye"/><circle cx="36" cy="-11" r="1.5" class="nose"/>'
            f'<ellipse cx="-12" cy="-0.5" rx="4" ry="1.6" class="{cls}"/><ellipse cx="15" cy="-1" rx="3.5" ry="1.5" class="{cls}"/></g>')


def mouse_rearing(x, y, s=1.0, flip=False, cls="mB"):
    """A mouse rearing on its hind legs, feet on (x, y), facing right (left if flip)."""
    tail = "tailA" if cls == "mA" else "tailB"
    sx = -s if flip else s
    return (f'<g transform="translate({f(x)},{f(y)}) scale({f(sx)},{f(s)})">'
            f'<path d="M-8,-4 C-20,-1 -28,-5 -44,-3" class="{tail}"/>'
            f'<ellipse cx="-3" cy="-19" rx="10.5" ry="19" transform="rotate(14,-3,-19)" class="{cls}"/>'
            f'<path d="M-6,-34 C-6,-46 4,-52 18,-52 C13,-44 8,-37 4,-33 Z" class="{cls}"/>'
            f'<ellipse cx="-4" cy="-45" rx="4.4" ry="5.4" class="{cls}"/>'
            '<circle cx="7" cy="-45" r="1.5" class="eye"/><circle cx="18" cy="-52" r="1.4" class="nose"/>'
            f'<ellipse cx="8" cy="-28" rx="3.6" ry="2.2" class="{cls}"/>'
            f'<ellipse cx="1" cy="-1" rx="5" ry="1.8" class="{cls}"/></g>')


def nano_board(x, y, s=1.0):
    """An Arduino Nano on a screw-terminal adapter, seen from above; (x, y) is its top-left corner."""
    out = [f'<g transform="translate({f(x)},{f(y)}) scale({s})">',
           '<rect x="0" y="0" width="92" height="40" rx="3" class="pcb"/>']
    for i in range(10):
        out.append(f'<rect x="{6 + i * 8.2:.1f}" y="2" width="6.4" height="6" rx="1" class="term"/>')
        out.append(f'<rect x="{6 + i * 8.2:.1f}" y="32" width="6.4" height="6" rx="1" class="term"/>')
    out += ['<rect x="12" y="11" width="70" height="18" rx="2" class="nano"/>',
            '<rect x="4" y="15" width="10" height="10" rx="1.5" class="term"/>',
            '<rect x="40" y="15" width="14" height="10" rx="1" style="fill:#0d1117;opacity:.7"/>',
            '<circle cx="70" cy="20" r="1.8" class="cam-led"/>', '</g>']
    return "".join(out)


def rot_pt(x, y, px, py, rot, s):
    """Where a part's local point (px, py) lands, for a part at (x, y) turned by rot degrees and scaled by s."""
    r = math.radians(rot)
    return x + s * (px * math.cos(r) - py * math.sin(r)), y + s * (px * math.sin(r) + py * math.cos(r))


def bnc_breakout(x, y, rot=0.0, s=1.0, lead=24):
    """The BNC breakout (the shopping list's Thorlabs CA2106): a BNC socket on a short lead, which ends in
    two wires with pins (see wire).

    (x, y) is the socket's mouth, where a BNC plug goes in (a T adapter's middle, or a cable's end); the
    part runs along rot (degrees) from there. Returns its SVG and where its lead ends, in drawing
    coordinates: its two wires start there."""
    end = 26 + lead
    return (f'<g transform="translate({f(x)},{f(y)}) rotate({f(rot)}) scale({s})">'
            '<rect x="0" y="-6.5" width="13" height="13" rx="1.5" class="metal"/>'
            '<circle cx="3.6" cy="-7.4" r="1.5" class="metal"/><circle cx="3.6" cy="7.4" r="1.5" class="metal"/>'
            '<rect x="13" y="-4.5" width="6" height="9" class="metal"/>'
            f'<path d="M26,0 L{end},0" class="lead-c"/>'
            '<path d="M19,-4.2 L26,-2.8 L26,2.8 L19,4.2 Z" class="boot"/></g>'), rot_pt(x, y, end, 0, rot, s)


def wire(p0, d0, p1, d1, cls, s=1.0, tip=None, bend=None):
    """A wire from p0, leaving at angle d0 (degrees), to p1, arriving at angle d1. tip: "pin" ends it in a
    crimped pin (the breakout's wires), "bare" in bare copper (the camera's), None in nothing."""
    c0, s0 = math.cos(math.radians(d0)), math.sin(math.radians(d0))
    c1, s1 = math.cos(math.radians(d1)), math.sin(math.radians(d1))
    tl = {"pin": 9, "bare": 4, None: 0}[tip] * s
    q = (p1[0] - tl * c1, p1[1] - tl * s1)
    k = bend if bend is not None else max(6.0, 0.45 * math.hypot(q[0] - p0[0], q[1] - p0[1]))
    out = (f'<path d="M{f(p0[0])},{f(p0[1])} C{f(p0[0] + k * c0)},{f(p0[1] + k * s0)} '
           f'{f(q[0] - k * c1)},{f(q[1] - k * s1)} {f(q[0])},{f(q[1])}" class="{cls}"/>')
    if tip == "pin":
        col = "var(--trig)" if cls.startswith("trig") else "var(--gnd)"
        out += (f'<g transform="translate({f(q[0])},{f(q[1])}) rotate({f(d1)}) scale({s})">'
                f'<rect x="-1" y="-2.3" width="3.6" height="4.6" rx=".8" style="fill:{col}"/>'
                '<rect x="2.6" y="-1.2" width="6.4" height="2.4" rx=".4" class="metal"/></g>')
    elif tip == "bare":
        out += (f'<path d="M{f(q[0])},{f(q[1])} L{f(p1[0])},{f(p1[1])}" '
                f'style="stroke:var(--copper);stroke-width:1.8;stroke-linecap:round"/>')
    return out


def wago(x, y, rot=0.0, s=1.0):
    """A two-wire lever connector (the shopping list's WAGO), centred on (x, y), seen from above: both wires
    go in at one end, side by side, each held by its own lever. rot=0: they go in from below (heading up).
    Returns its SVG and its two openings, in drawing coordinates; a wire arrives heading rot - 90."""
    return (f'<g transform="translate({f(x)},{f(y)}) rotate({f(rot)}) scale({s})">'
            '<rect x="-8" y="-8" width="16" height="16" rx="2" class="wago"/>'
            '<rect x="-7" y="-7" width="6.2" height="10" rx="1.2" class="lever"/>'
            '<rect x="0.8" y="-7" width="6.2" height="10" rx="1.2" class="lever"/>'
            '<circle cx="-3.9" cy="5.4" r="1.6" class="hole"/><circle cx="3.9" cy="5.4" r="1.6" class="hole"/></g>',
            (rot_pt(x, y, -3.9, 8, rot, s), rot_pt(x, y, 3.9, 8, rot, s)))


def bnc_tee(x, y, rot=0.0, s=1.0):
    """A BNC T adapter, centred on (x, y): a barrel with a socket at each end and a branch at
    local (0, -18), turned by rot degrees (0: the branch points up)."""
    return (f'<g transform="translate({f(x)},{f(y)}) rotate({f(rot)}) scale({s})">'
            '<rect x="-5.5" y="-18" width="11" height="14" rx="1" class="metal"/>'
            '<rect x="-7" y="-18" width="14" height="5" rx="1" class="metal"/>'
            '<rect x="-18" y="-6" width="36" height="12" rx="2" class="metal"/>'
            '<rect x="-18" y="-7.5" width="6" height="15" rx="1" class="metal"/>'
            '<rect x="12" y="-7.5" width="6" height="15" rx="1" class="metal"/>'
            '<path d="M-15.5,-7.5 L-15.5,7.5 M15.5,-7.5 L15.5,7.5 M-7,-15.5 L7,-15.5" class="ridge"/></g>')


def coax(points, end=True):
    """A BNC cable along points: dark jacket with the signal's colour down its middle."""
    d = "M" + " L".join(f"{f(a)},{f(b)}" for a, b in points)
    return f'<path d="{d}" class="coax"/><path d="{d}" class="coax-core"/>'


def badge(fig, x, y, n):
    fig.add(f'<circle cx="{f(x)}" cy="{f(y)}" r="9.5" class="badge"/>')
    fig.text(x, y + 4.2, str(n), "badge-t", "middle")


# --- the drawings -------------------------------------------------------------

def fig_rig():
    floor, H = 566, 640
    fig = Fig("rig", H, "A campy rig drawn as a cartoon. Three cameras with lenses look at two mice in a clear box "
              "on a table: one from above, hanging from a frame, and one from each side. An infrared light hangs "
              "beside the top camera. Each camera has a blue USB 3 cable to a USB 3 card in the recording computer, "
              "which also holds the GPU for live tracking and a second disk for the videos; the computer's screen "
              "shows the live view. An Arduino Nano trigger board on the desk, connected to the computer by USB-C, "
              "sends an orange BNC trigger line along the floor and around the frame. A T adapter splits it beside "
              "the left camera and another beside the top camera, and the line ends beside the right camera. At "
              "each camera a breakout, a BNC socket on a short lead, takes the trigger off the line: on the "
              "middle of a T, or on the line's end. The camera's trigger cable runs from it to the back of the camera.")
    fig.text(24, 34, "A campy rig at a glance", "h")
    fig.lines(24, 58, ["The trigger board tells every camera when to take a frame. The frames go over USB 3 to the computer,",
                       "which records them to its video disk and, for live tracking, finds the animals' poses on its GPU."],
              "m", dy=18)
    xl, xr, bar = 66, 466, 118
    # frame: two posts and a top bar (aluminium extrusion)
    fig.add(f'<rect x="{xl}" y="{bar}" width="10" height="{floor - bar}" class="frame"/>',
            f'<rect x="{xr}" y="{bar}" width="10" height="{floor - bar}" class="frame"/>',
            f'<rect x="{xl}" y="{bar}" width="{xr - xl + 10}" height="10" class="frame"/>',
            f'<rect x="{xl - 12}" y="{floor - 5}" width="34" height="5" class="frame"/>',
            f'<rect x="{xr - 12}" y="{floor - 5}" width="34" height="5" class="frame"/>')
    # table and the clear box
    fig.add(f'<rect x="118" y="440" width="306" height="9" rx="2" class="wood"/>',
            f'<rect x="130" y="449" width="8" height="{floor - 449}" class="wood"/>',
            f'<rect x="404" y="449" width="8" height="{floor - 449}" class="wood"/>')
    bx0, bx1, by0, by1, dx, dy = 168, 368, 372, 440, 26, -16
    fig.add(f'<polygon points="{bx0},{by1} {bx0 + dx},{by1 + dy} {bx1 + dx},{by1 + dy} {bx1},{by1}" class="bedding"/>',
            f'<polygon points="{bx0 + dx},{by0 + dy} {bx1 + dx},{by0 + dy} {bx1 + dx},{by1 + dy} {bx0 + dx},{by1 + dy}" class="glass"/>')
    # cones of view, faint, behind everything in the box
    top = (271, 201)
    fig.add(f'<polygon points="{top[0]},{top[1]} {bx0 + 4},{by0 + dy + 4} {bx1 + dx - 4},{by0 + dy + 4}" class="cone"/>')
    fig.add(mouse(226, 434, 0.92, cls="mA"), mouse_rearing(312, 432, 0.95, flip=True, cls="mB"))
    fig.add(f'<polygon points="{bx0},{by0} {bx0 + dx},{by0 + dy} {bx1 + dx},{by0 + dy} {bx1},{by0}" class="glass-top"/>',
            f'<polygon points="{bx1},{by0} {bx1 + dx},{by0 + dy} {bx1 + dx},{by1 + dy} {bx1},{by1}" class="glass"/>',
            f'<rect x="{bx0}" y="{by0}" width="{bx1 - bx0}" height="{by1 - by0}" class="glass"/>')
    # infrared light, hanging from the bar on two rods
    fig.add('<rect x="146" y="128" width="4" height="22" class="frame"/><rect x="194" y="128" width="4" height="22" class="frame"/>',
            '<rect x="130" y="150" width="84" height="16" rx="3" class="cam-body"/>')
    for i in range(7):
        fig.add(f'<circle cx="{138 + i * 11.3:.1f}" cy="158" r="2.6" style="fill:var(--ir)"/>')
    for x0, x1 in ((140, 178), (160, 214), (182, 262), (204, 318)):
        fig.add(f'<path d="M{x0},170 L{x1},{by0 + dy - 6}" class="ray"/>')
    fig.text(172, 110, "infrared light, 850 nm", "ts", "middle")
    # the side cameras: where they sit and where their backs are
    target = (268, 405)
    side_cams = []
    for mx, side in ((116, 1), (426, -1)):
        my = 282
        ang = math.degrees(math.atan2(target[1] - my, target[0] - mx))
        back = (mx - 30 * math.cos(math.radians(ang)), my - 30 * math.sin(math.radians(ang)))
        side_cams.append((mx, my, side, ang, back))
    (_, _, _, _, lback), (_, _, _, _, rback) = side_cams
    # the BNC trigger line, one cable: from the board along the floor, up the left post to a T adapter beside
    # the left camera, along the bar to a T beside the top camera, and down the right post to the right camera's
    # breakout, where it ends. Each breakout (a BNC socket on a short lead) sits on its T's middle, and the
    # camera's trigger cable runs from its lead to the back of the camera.
    ps = 0.8
    trig_y, lx, rx, by_ = floor - 40, xl + 16, xr - 6, bar + 19
    t_left, t_top = (lx, 352), (322, by_)
    fig.add(f'<path d="M808,240 L578,240 L578,{trig_y} L{lx},{trig_y} L{lx},{by_} L{rx},{by_} L{rx},342 '
            f'Q{rx},352 {rx - 10},352 L{rx - 13},352" class="trig"/>')
    brk_left = (lx + 18 * ps, 352, 0)    # tip and turn: runs right from the T's branch
    brk_top = (322, by_ + 18 * ps, 90)   # runs down from the T's branch
    brk_right = (rx - 13, 352, 180)      # on the line's end; runs left
    # USB 3 cables: from each camera over its post (the top camera's along the bar), down the post's outer side,
    # then along the floor to the computer's USB card
    fig.add(f'<path d="M{f(lback[0])},{f(lback[1])} C{f(lback[0] - 14)},{f(lback[1] - 12)} {xl - 2},{f(lback[1] - 14)} {xl - 6},{f(lback[1] - 2)} '
            f'L{xl - 6},{floor - 9} L586,{floor - 9} L586,452 L616,452" class="usb"/>',
            f'<path d="M{f(rback[0])},{f(rback[1])} C{f(rback[0] + 14)},{f(rback[1] - 12)} {xr + 12},{f(rback[1] - 14)} {xr + 16},{f(rback[1] - 2)} '
            f'L{xr + 16},{floor - 14} L591,{floor - 14} L591,458 L616,458" class="usb"/>',
            f'<path d="M265,139 C265,132 270,131 280,131 L{xr + 14},131 C{xr + 22},131 {xr + 24},135 {xr + 24},142 '
            f'L{xr + 24},{floor - 19} L596,{floor - 19} L596,464 L616,464" class="usb"/>')
    # each camera's trigger cable, from its breakout's lead to the back of the camera
    breakouts = [bnc_breakout(bx_, by2, r, ps, lead=6) for bx_, by2, r in (brk_left, brk_top, brk_right)]
    el, et, er = (end for _, end in breakouts)
    fig.add(f'<path d="M{f(el[0])},{f(el[1])} C{f(el[0] + 16)},{f(el[1])} {f(el[0] + 4)},300 {f(lback[0] - 3)},{f(lback[1] + 14)}" class="trig-thin"/>',
            f'<path d="M{f(er[0])},{f(er[1])} C{f(er[0] - 16)},{f(er[1])} {f(er[0] - 4)},300 {f(rback[0] + 3)},{f(rback[1] + 14)}" class="trig-thin"/>',
            f'<path d="M{f(et[0])},{f(et[1])} C{f(et[0])},{f(et[1] + 14)} 296,{f(et[1] + 6)} 287,150" class="trig-thin"/>')
    # cameras: top (from the bar), left and right (on the posts), aimed at the box
    fig.add(f'<rect x="268" y="128" width="6" height="10" class="frame"/>', camera(271, 168, 90))
    for mx, my, side, ang, back in side_cams:
        post = xl + 10 if side == 1 else xr
        fig.add(f'<path d="M{post},{f(back[1] - 4)} L{f(back[0])},{f(back[1] - 4)}" style="stroke:var(--metals);stroke-width:5"/>')
        tip = (mx + 31 * math.cos(math.radians(ang)), my + 31 * math.sin(math.radians(ang)))
        far = bx0 + 2 if side == -1 else bx1 + dx - 2
        fig.add(f'<polygon points="{f(tip[0])},{f(tip[1])} {far},{by0 + dy + 2} {(bx0 + bx1) // 2},{by1}" class="cone"/>')
        fig.add(camera(mx, my, ang))
    # T adapters and breakouts, drawn over the cables
    fig.add(bnc_tee(t_left[0], t_left[1], 90, ps), bnc_tee(t_top[0], t_top[1], 180, ps))
    fig.add(*(svg for svg, _ in breakouts))
    fig.lines(338, 206, ["camera and lens:", "3 to 8 of them,", "all around the arena"], "ts", dy=16)
    fig.text(271, 472, "the arena", "ts", "middle")
    fig.text(271, trig_y - 8, "BNC trigger line", "ts", "middle")
    # desk, monitor with the live view, trigger board
    fig.add('<rect x="560" y="250" width="332" height="10" rx="2" class="wood"/>',
            f'<rect x="566" y="260" width="8" height="{floor - 260}" class="wood"/>',
            f'<rect x="878" y="260" width="8" height="{floor - 260}" class="wood"/>')
    fig.add('<rect x="580" y="120" width="180" height="114" rx="6" class="screen"/>',
            '<rect x="663" y="234" width="14" height="10" class="frame"/>',
            '<rect x="639" y="244" width="62" height="6" rx="2" class="frame"/>')
    colors = ("#ff7b72", "#79c0ff", "#7ee787")
    for i, tx in enumerate((590, 645, 700)):
        fig.add(f'<rect x="{tx}" y="132" width="50" height="40" rx="2" style="fill:#2b313a"/>')
        for k, (mx2, my2) in enumerate(((tx + 15, 146 + i * 4), (tx + 34, 160 - i * 3))):
            fig.add(f'<ellipse cx="{mx2}" cy="{my2}" rx="9" ry="5" style="fill:#8b949e"/>')
            c = colors[k]
            fig.add(f'<path d="M{mx2 - 9},{my2} L{mx2},{my2 - 1} L{mx2 + 8},{my2 - 2}" style="stroke:{c};stroke-width:1.6;fill:none"/>')
            for px in (mx2 - 9, mx2, mx2 + 8):
                fig.add(f'<circle cx="{px}" cy="{my2 - (0 if px == mx2 - 9 else 1 if px == mx2 else 2)}" r="1.7" style="fill:{c}"/>')
    fig.add('<rect x="590" y="180" width="160" height="44" rx="2" style="fill:#2b313a"/>',
            '<path d="M598,214 L634,196 L668,206 L702,188 L742,200" style="stroke:#d2a8ff;stroke-width:1.6;fill:none"/>',
            '<text x="598" y="194" style="fill:#c9d1d9;font-size:10.5px">3D</text>')
    fig.text(670, 110, "the live view", "ts", "middle")
    fig.add(nano_board(808, 222, 0.72))
    fig.lines(892, 196, ["trigger board:", "Arduino Nano ESP32"], "ts", "end", dy=15)
    fig.add('<path d="M811,236 C790,238 786,262 760,280 C748,288 744,300 740,316" class="usbc"/>')
    # the computer, with its side open
    fig.add(f'<rect x="600" y="300" width="140" height="{floor - 300}" rx="7" class="panel2"/>',
            f'<rect x="612" y="314" width="116" height="{floor - 330}" rx="4" class="inside"/>',
            '<rect x="640" y="330" width="40" height="40" rx="4" style="fill:#59606a"/><circle cx="660" cy="350" r="14" style="fill:#3a4048;stroke:#8b949e"/>',
            '<rect x="616" y="392" width="108" height="34" rx="3" style="fill:#1b1f24;stroke:#8b949e"/>',
            '<circle cx="645" cy="409" r="12" style="fill:#30363d;stroke:#8b949e"/><circle cx="695" cy="409" r="12" style="fill:#30363d;stroke:#8b949e"/>',
            '<rect x="616" y="446" width="64" height="22" rx="2" class="pcb"/>')
    for i in range(4):
        fig.add(f'<rect x="618" y="{448 + i * 5}" width="6" height="3.6" style="fill:var(--usb)"/>')
    fig.add('<rect x="640" y="496" width="70" height="12" rx="2" style="fill:#1b1f24;stroke:#8b949e"/>',
            '<rect x="646" y="499" width="20" height="6" style="fill:#8b949e"/>')
    fig.text(752, 322, "recording computer", "ts b")
    fig.lead(712, 409, 750, 400)
    fig.lines(754, 397, ["GPU: the pose", "models, live"], "ts", dy=15)
    fig.lead(676, 457, 750, 455)
    fig.lines(754, 452, ["USB 3 card: a", "controller per port"], "ts", dy=15)
    fig.lead(706, 502, 750, 510)
    fig.lines(754, 507, ["video disk:", "a second SSD"], "ts", dy=15)
    # legend
    y = H - 46
    fig.add(f'<path d="M24,{y - 5} L58,{y - 5}" class="usb"/>')
    fig.text(66, y, "USB 3: the frames, one cable per camera", "m")
    fig.add(f'<path d="M350,{y - 5} L384,{y - 5}" class="trig"/>')
    fig.text(392, y, "trigger: when to take each frame", "m")
    fig.add(f'<path d="M626,{y - 5} L660,{y - 5}" class="usbc"/>')
    fig.text(668, y, "USB-C: sets up the trigger board", "m")
    y = H - 18
    fig.add(bnc_tee(42, y - 1, 0, 0.7))
    fig.text(66, y, "T adapter: splits the BNC line", "m")
    fig.add(bnc_breakout(352, y - 5, 0, 0.7, lead=8)[0])
    fig.text(388, y, "breakout: a BNC socket on a short lead, wired to the camera's trigger cable", "m")
    return fig


def fig_camera_kit():
    H = 330
    fig = Fig("camera-kit", H, "One camera's parts, pulled apart along a line: an infrared-pass filter that screws "
              "onto the front of the lens, a C-mount lens, the camera, and under it a tripod adapter and a mount. "
              "From the back of the camera a blue USB 3 locking cable goes to the computer, and a trigger cable "
              "with a 6-pin plug ends in bare wires. Its Line3 and ground wires are joined to a breakout's two "
              "pins, each pair in a lever connector. The breakout is a BNC socket on a short lead, and the middle "
              "of a T adapter on the BNC trigger line plugs into it.")
    fig.text(24, 34, "One camera's parts", "h")
    fig.text(24, 58, "Each camera needs all of these; the shopping list below has a row for each.", "m")
    ay = 160
    # filter
    fig.add(f'<path d="M48,{ay} L360,{ay}" class="grid"/>')
    fig.add(f'<ellipse cx="62" cy="{ay}" rx="7" ry="30" style="fill:#3b0d16;stroke:var(--bodys);stroke-width:1.2"/>',
            f'<ellipse cx="62" cy="{ay}" rx="4" ry="25" style="fill:#7a1426;opacity:.85"/>')
    # lens, front to the left
    fig.add(f'<rect x="104" y="{ay - 32}" width="120" height="64" rx="6" class="cam-lens"/>',
            f'<rect x="96" y="{ay - 36}" width="16" height="72" rx="4" class="cam-lens"/>',
            f'<ellipse cx="97" cy="{ay}" rx="3" ry="26" class="cam-glass"/>')
    for x0 in (128, 172):
        fig.add(f'<rect x="{x0}" y="{ay - 32}" width="22" height="64" class="cam-ring"/>')
        for k in range(5):
            fig.add(f'<line x1="{x0 + 3 + k * 4}" y1="{ay - 32}" x2="{x0 + 3 + k * 4}" y2="{ay + 32}" style="stroke:var(--lens);stroke-width:1"/>')
    fig.add(f'<rect x="146" y="{ay - 42}" width="8" height="10" rx="1.5" class="frame"/>',
            f'<rect x="190" y="{ay - 42}" width="8" height="10" rx="1.5" class="frame"/>',
            f'<rect x="224" y="{ay - 20}" width="12" height="40" class="cam-ring"/>')
    # camera body
    fig.add(f'<rect x="276" y="{ay - 42}" width="84" height="84" rx="9" class="cam-body"/>',
            f'<rect x="268" y="{ay - 22}" width="8" height="44" rx="2" class="cam-ring"/>',
            f'<circle cx="346" cy="{ay - 28}" r="3" class="cam-led"/>',
            f'<rect x="290" y="{ay - 30}" width="34" height="12" rx="2" style="fill:var(--metal);opacity:.55"/>')
    # tripod adapter and mount
    fig.add(f'<rect x="282" y="{ay + 54}" width="72" height="10" rx="2" class="frame"/>',
            f'<path d="M318,{ay + 42} L318,{ay + 54}" class="grid"/>',
            f'<path d="M318,{ay + 64} L318,{ay + 80}" class="grid"/>',
            f'<circle cx="318" cy="{ay + 92}" r="12" class="frame"/>',
            f'<rect x="314" y="{ay + 100}" width="8" height="24" class="frame"/>',
            f'<rect x="292" y="{ay + 124}" width="52" height="14" rx="4" class="cam-body"/>')
    # cables out of the back
    jx = 536  # where the trigger cable's jacket ends and its wires come out
    fig.add(f'<rect x="360" y="{ay - 22}" width="12" height="12" rx="2" class="frame"/>',
            f'<circle cx="368" cy="{ay + 18}" r="8" class="frame"/>',
            f'<path d="M372,{ay - 16} C420,{ay - 16} 440,{ay - 70} 520,{ay - 70} L700,{ay - 70}" class="usb" style="stroke-width:4"/>',
            f'<rect x="700" y="{ay - 78}" width="26" height="16" rx="3" class="frame"/>',
            f'<path d="M376,{ay + 18} C430,{ay + 18} 440,{ay + 60} 490,{ay + 60} L{jx},{ay + 60}" class="jacket"/>')
    # its bare wires: Line3 and ground each joined to one of the breakout's pins in a lever connector; the other
    # four unused. The breakout's socket takes the T's middle.
    ps, mouth = 1.4, (690, ay + 60)
    brk, lead_end = bnc_breakout(*mouth, 180, ps, lead=12)
    ws = 1.2
    w_sig, (s_a, s_b) = wago(584, ay + 26, 0, ws)
    w_gnd, (g_a, g_b) = wago(584, ay + 94, 180, ws)
    g_a, g_b = sorted((g_a, g_b))
    fig.add(wire((jx, ay + 58), 0, s_a, -90, "trig-thin", ws, "bare", bend=10),
            wire((jx, ay + 62), 0, g_a, 90, "gnd", ws, "bare", bend=10),
            wire(lead_end, 180, s_b, -90, "trig-thin", ws, "pin", bend=8),
            wire(lead_end, 180, g_b, 90, "gnd", ws, "pin", bend=8),
            w_sig, w_gnd)
    for dyy, col in ((-14, "#8b949e"), (-8, "#b08968"), (9, "#9a7fd1"), (15, "#6b9bd1")):
        fig.add(f'<path d="M{jx},{ay + 60} C{jx + 8},{ay + 60} {jx + 12},{ay + 60 + dyy} {jx + 18},{ay + 60 + dyy * 1.3:.1f}" '
                f'style="stroke:{col};stroke-width:1.5;fill:none;opacity:.7;stroke-linecap:round"/>')
    tee = (mouth[0] + 18 * ps, mouth[1])
    fig.add(coax([(tee[0], ay - 8), (tee[0], ay + 60 - 18 * ps)]), coax([(tee[0], ay + 60 + 18 * ps), (tee[0], ay + 128)]),
            bnc_tee(*tee, -90, ps), brk)
    # labels
    fig.lines(62, ay + 52, ["IR-pass filter", "(mono camera,", "infrared light):", "screws onto the", "lens's filter thread"],
              "ts", "middle", dy=15)
    fig.lines(166, ay + 52, ["lens, C-mount:", "lock its zoom and", "focus before", "calibrating"], "ts", "middle", dy=15)
    fig.text(318, ay - 52, "camera: FLIR Blackfly S", "ts b", "middle")
    fig.lines(370, ay + 60, ["tripod adapter", "(¼\"-20)"], "ts", dy=15)
    fig.lead(356, ay + 59, 366, ay + 56, dot=False)
    fig.lines(284, ay + 122, ["mount: magnetic,", "clamp or rail"], "ts", "end", dy=15)
    fig.text(612, ay - 80, "USB 3 locking cable, 3 m", "ts", "middle")
    fig.lines(736, ay - 74, ["to the computer's", "USB 3 card"], "ts", dy=15)
    fig.lines(380, ay + 104, ["trigger cable: a 6-pin plug", "to bare wires. Only Line3 and", "ground are used; check FLIR's",
                              "pinout for their colours"], "ts", dy=15)
    fig.lines(568, ay, ["lever connectors:", "each joins a", "wire to a pin"], "ts", "end", dy=15)
    fig.lines(704, ay + 118, ["breakout:", "a BNC socket", "on a short lead"], "ts", "end", dy=15)
    fig.lines(tee[0] + 22, ay + 56, ["T adapter on the", "BNC trigger line"], "ts", dy=15)
    fig.text(tee[0] + 12, ay - 4, "from the trigger board", "ms")
    fig.text(tee[0] + 12, ay + 126, "on to the next camera", "ms")
    return fig


def fig_trigger():
    H = 664
    fig = Fig("trigger-wiring", H, "The trigger, step by step. 1: the computer tells a trigger board, an Arduino Nano "
              "ESP32, the frame rate over USB-C, and the board makes a short pulse for every frame. 2: a BNC cable "
              "carries the pulse: its centre wire is the signal and the braided shield around it is ground. 3: at "
              "each camera a T adapter splits the cable, so one line reaches every camera. 4: a breakout, a BNC socket "
              "on a short lead, takes the T's middle, which is a plug, and brings the signal and ground out on two "
              "wires that end in pins. At the board, another breakout's pins go into the board's screw terminals. "
              "5: the camera's trigger cable, a 6-pin plug with bare wires: its Line3 wire and the breakout's signal "
              "pin go into one lever connector, its ground wire and the ground pin into another. 6: each pulse on "
              "Line3 starts an exposure, on every camera at the same moment.")
    fig.text(24, 34, "The trigger: one pulse per frame, to every camera at once", "h")
    fig.lines(24, 58, ["A trigger board sends a short electrical pulse for each frame. One cable carries it to every camera,",
                       "so they all take their picture at the same moment. Follow the numbers; the panel below shows them up close."],
              "m", dy=18)
    M = 268  # the BNC line
    # computer and trigger board
    fig.add('<rect x="24" y="226" width="84" height="56" rx="5" class="screen"/>',
            '<rect x="59" y="282" width="14" height="9" class="frame"/><rect x="43" y="291" width="46" height="5" rx="2" class="frame"/>')
    fig.text(66, 258, "campy", "mono", "middle", ' style="fill:#c9d1d9"')
    fig.text(66, 314, "computer", "ts", "middle")
    fig.add('<path d="M108,254 C126,254 124,262 140,262" class="usbc"/>')
    fig.add(nano_board(140, 248, 1.0))
    badge(fig, 140, 238, 1)
    fig.lines(186, 306, ["trigger board", "(Arduino Nano ESP32)"], "ts", "middle", dy=15)
    # the board's pin and ground: a breakout's pins in two of its screw terminals; its socket takes the BNC cable
    brk, end = bnc_breakout(304, M, 180, 1.0, lead=12)
    fig.add(wire((end[0], end[1] - 1.5), 180, (223, 252), 90, "trig-thin", 1.0, "pin"),
            wire((end[0], end[1] + 1.5), 180, (206.6, 252), 90, "gnd", 1.0, "pin"), brk)
    xs = [470, 660, 846]
    fig.add(coax([(304, M), (836, M), (846, M - 10), (846, M - 18)]))
    # pulse train above the first stretch of cable
    pts, px0, py = [], 318, 236
    for k in range(4):
        x = px0 + 12 + k * 32
        pts += [(x, py), (x, py - 18), (x + 7, py - 18), (x + 7, py)]
    fig.add('<path d="M' + " L".join(f"{a},{b}" for a, b in [(px0, py)] + pts + [(px0 + 4 * 32 + 6, py)]) + '" '
            'style="stroke:var(--trig);stroke-width:2;fill:none"/>')
    fig.text(px0, 206, "one pulse per frame", "ms")
    badge(fig, 360, M + 26, 2)
    fig.text(374, M + 30, "BNC cable", "ts")
    # each camera: T adapter (not the last), breakout on its middle, two lever connectors, trigger cable, camera
    for i, x in enumerate(xs):
        last = i == len(xs) - 1
        if not last:
            fig.add(bnc_tee(x, M, 0, 1.0))
        brk, end = bnc_breakout(x, M - 18, -90, 1.0, lead=6)
        wy, jy = end[1] - 22, end[1] - 38  # lever connectors; where the trigger cable's jacket ends
        w_sig, (s_lo, s_hi) = wago(x - 22, wy, -90, 1.0)
        w_gnd, (g_hi, g_lo) = wago(x + 22, wy, 90, 1.0)
        fig.add(wire((end[0] - 1.5, end[1]), -90, s_lo, 180, "trig-thin", 1.0, "pin", bend=6),
                wire((end[0] + 1.5, end[1]), -90, g_lo, 0, "gnd", 1.0, "pin", bend=6),
                wire((x - 1.5, jy), 90, s_hi, 180, "trig-thin", 1.0, "bare", bend=6),
                wire((x + 1.5, jy), 90, g_hi, 0, "gnd", 1.0, "bare", bend=6),
                w_sig, w_gnd, brk,
                f'<path d="M{x},{jy} L{x},{jy - 14}" class="jacket"/>',
                f'<circle cx="{x}" cy="{jy - 21}" r="7" class="metal"/>',
                camera(x, jy - 58, -90, 1.0))
        if i == 0:
            for n, (by, label) in zip((3, 4, 5, 6), ((M + 26, "T adapter"), ((M - 18 + end[1]) / 2, "breakout"),
                                                    (jy - 12, "trigger cable"), (jy - 74, "camera"))):
                badge(fig, x + 32, by, n)
                fig.text(x + 46, by + 4, label, "ts")
            fig.text(x + 36, wy + 4, "lever connectors", "ms")
    # up close
    py0 = 352
    fig.add(f'<rect x="16" y="{py0}" width="{W - 32}" height="270" rx="10" class="panel"/>')
    fig.text(32, py0 + 28, "Up close: one camera's connection", "t b")
    # 2: the cable, cut across
    cx, cy = 92, py0 + 118
    fig.add(f'<circle cx="{cx}" cy="{cy}" r="27" style="fill:var(--body)"/>',
            f'<circle cx="{cx}" cy="{cy}" r="21" style="fill:var(--metal);stroke:var(--metals);stroke-dasharray:2 2"/>',
            f'<circle cx="{cx}" cy="{cy}" r="15" style="fill:var(--insul)"/>',
            f'<circle cx="{cx}" cy="{cy}" r="5.5" style="fill:var(--copper)"/>')
    badge(fig, cx - 40, cy - 34, 2)
    fig.lines(cx, cy + 46, ["BNC cable,", "cut across:"], "ts b", "middle", dy=15)
    fig.lines(cx, cy + 80, ["centre wire:", "the signal", "braided shield:", "ground"], "ts", "middle", dy=15)
    # 3: the T adapter, its line running up and down
    tx, ty, ts_ = 250, py0 + 128, 1.8
    fig.add(coax([(tx, py0 + 52), (tx, ty - 32)]), coax([(tx, ty + 32), (tx, py0 + 254)]),
            bnc_tee(tx, ty, 90, ts_))
    fig.text(tx - 12, py0 + 58, "on to the next camera", "ms", "end")
    fig.text(tx + 12, py0 + 254, "from the trigger board", "ms")
    badge(fig, tx - 64, py0 + 76, 3)
    fig.lines(tx - 16, py0 + 100, ["T adapter:", "one line in,", "two out"], "ts", "end", dy=15)
    # 4: the breakout, its socket on the T's middle (a plug), its lead ending in two pins
    brk, end = bnc_breakout(tx + 18 * ts_, ty, 0, ts_, lead=14)
    badge(fig, 300, py0 + 40, 4)
    fig.lines(314, py0 + 44, ["breakout: a BNC socket on a short lead.", "The T's middle is a plug: it goes in here."], "ts", dy=15)
    # 5: the camera's trigger cable: Line3 and ground each go into a lever connector with one of the pins;
    # its other four wires are left loose; then the 6-pin plug and the camera
    ws, wx = 1.6, 384
    w_sig, (s_a, s_b) = wago(wx, ty - 42, 0, ws)
    w_gnd, (g_a, g_b) = wago(wx, ty + 42, 180, ws)
    g_a, g_b = sorted((g_a, g_b))
    jx0, jx1 = 500, 610
    fig.add(wire((end[0], end[1] - 2), 0, s_a, -90, "trig-thin", ws, "pin", bend=10),
            wire((end[0], end[1] + 2), 0, g_a, 90, "gnd", ws, "pin", bend=10),
            wire((jx0, ty - 3), 180, s_b, -90, "trig-thin", ws, "bare", bend=16),
            wire((jx0, ty + 3), 180, g_b, 90, "gnd", ws, "bare", bend=16),
            w_sig, w_gnd, brk)
    for k, (dyy, col) in enumerate(((-16, "#8b949e"), (-10, "#b08968"), (10, "#9a7fd1"), (16, "#6b9bd1"))):
        fig.add(f'<path d="M{jx0},{ty + dyy * 0.2:.1f} C{jx0 - 10},{ty + dyy * 0.4:.1f} {jx0 - 16},{ty + dyy} {jx0 - 22},{ty + dyy * 1.3:.1f}" '
                f'style="stroke:{col};stroke-width:1.6;fill:none;opacity:.7;stroke-linecap:round"/>')
    fig.add(f'<path d="M{jx0},{ty} L{jx1},{ty}" class="jacket" style="stroke-width:9"/>',
            f'<circle cx="{jx1 + 12}" cy="{ty}" r="13" class="metal"/>')
    for k in range(6):
        a = math.radians(k * 60)
        fig.add(f'<circle cx="{f(jx1 + 12 + 6 * math.cos(a))}" cy="{f(ty + 6 * math.sin(a))}" r="1.6" style="fill:var(--metals)"/>')
    fig.text(352, ty - 22, "signal", "ms", "middle", ' style="fill:var(--trig)"')
    fig.text(352, ty + 32, "ground", "ms", "middle")
    fig.text(wx + 20, ty - 40, "lever connectors: each joins a wire to a pin", "ms")
    fig.text(430, ty - 14, "Line3 wire", "ms", "middle", ' style="fill:var(--trig)"')
    fig.text(430, ty + 24, "ground wire", "ms", "middle")
    badge(fig, 480, py0 + 168, 5)
    fig.lines(494, py0 + 172, ["the camera's trigger cable: a 6-pin plug with bare wires.",
                               "Line3 and ground each go into a lever connector with a",
                               "breakout pin. Check FLIR's pinout for their colours."], "ts", dy=15)
    # 6: the camera
    fig.add(camera(jx1 + 25 + 30 * 1.6, ty, 0, 1.6))
    badge(fig, 760, py0 + 76, 6)
    fig.lines(774, py0 + 80, ["each pulse on", "Line3 starts", "an exposure"], "ts", dy=15)
    fig.text(24, H - 18, "In campy's config: cameraTrigger: \"Line3\" and digitalPins: the board's pin. The Nano ESP32's pulses are 3.3 V.", "m")
    return fig


def fig_usb():
    H = 440
    fig = Fig("usb", H, "How many cameras a USB controller takes. campy budgets 300 MB/s for each 5 Gb/s USB "
              "controller. A 1280 by 1024 mono camera sends 79 MB/s at 60 fps, so three fit and a fourth would go "
              "over; at 30 fps each sends 39.5 MB/s, so seven fit. Below, two four-port cards: one with a "
              "controller for each port gives each camera its own 300 MB/s; one whose four ports share a single "
              "controller gives the four cameras 300 MB/s between them.")
    fig.text(24, 34, "How many cameras a USB controller takes", "h")
    fig.text(24, 58, "campy budgets 300 MB/s for each 5 Gb/s USB controller. A 1280 × 1024 mono camera sends:", "m")
    x0, scale = 170, 1.75  # px per MB/s: 300 MB/s = 525 px
    for row, (fps, rate, n, fits) in enumerate(((60, 79, 3, True), (30, 39.5, 7, True))):
        y = 92 + row * 74
        fig.text(24, y + 23, f"at {fps} fps:", "t b")
        fig.text(24, y + 41, f"{f(rate)} MB/s each", "ms")
        fig.add(f'<rect x="{x0}" y="{y}" width="{300 * scale}" height="40" rx="5" class="panel"/>')
        for k in range(n):
            bx = x0 + k * rate * scale
            fig.add(f'<rect x="{f(bx + 1.5)}" y="{y + 4}" width="{f(rate * scale - 3)}" height="32" rx="4" '
                    'style="fill:var(--pfill);stroke:var(--usb);stroke-width:1.4"/>', cam_icon(bx + rate * scale / 2, y + 20, 1.1))
        used = n * rate
        if fps == 60:
            bx = x0 + n * rate * scale
            fig.add(f'<rect x="{f(bx + 1.5)}" y="{y + 4}" width="{f(rate * scale - 3)}" height="32" rx="4" '
                    'style="fill:var(--wfill);stroke:var(--bad);stroke-width:1.6;stroke-dasharray:5 3"/>',
                    cam_icon(bx + rate * scale / 2, y + 20, 1.1))
            fig.text(bx + rate * scale + 8, y + 18, "a 4th doesn't fit", "ts b", extra=' style="fill:var(--bad)"')
            fig.text(bx + rate * scale + 8, y + 34, "316 MB/s", "ms")
        else:
            fig.text(x0 + 300 * scale + 10, y + 25, f"7 fit: {int(used + 0.5)} MB/s", "ts b", extra=' style="fill:var(--ok)"')
        if fps == 60:
            fig.text(x0 + used * scale - 4, y - 6, f"3 fit: {f(used)} MB/s", "ts b", "end", ' style="fill:var(--ok)"')
    fig.add(f'<path d="M{x0 + 300 * scale},84 L{x0 + 300 * scale},246" style="stroke:var(--fg);stroke-width:1.6;stroke-dasharray:4 3"/>')
    fig.text(x0 + 300 * scale, 262, "300 MB/s", "ts b", "middle")
    # two cards
    fig.text(24, 296, "A USB card with 4 ports: count its controllers, not its ports.", "t b")
    for col, (title, sub, shared) in enumerate((("A controller for each port", "e.g. Basler's 4-port card: 4 × 300 MB/s", False),
                                                 ("4 ports, 1 controller", "e.g. FLIR ACC-01-1202: 300 MB/s for all 4", True))):
        cx = 24 + col * 440
        fig.add(f'<rect x="{cx}" y="310" width="410" height="108" rx="8" class="panel"/>')
        fig.text(cx + 14, 332, title, "ts b", extra=f' style="fill:var({"--bad" if shared else "--ok"})"')
        fig.text(cx + 14, 349, sub, "ms")
        fig.add(f'<rect x="{cx + 14}" y="362" width="120" height="44" rx="3" class="pcb"/>')
        if shared:
            fig.add(f'<rect x="{cx + 60}" y="372" width="26" height="24" rx="2" class="nano"/>')
            for k in range(4):
                py = 366 + k * 10
                fig.add(f'<path d="M{cx + 86},384 L{cx + 112},{py + 3}" style="stroke:var(--usb);stroke-width:1.2"/>')
        else:
            for k in range(4):
                fig.add(f'<rect x="{cx + 70}" y="{365 + k * 10}" width="16" height="8" rx="1.5" class="nano"/>',
                        f'<path d="M{cx + 86},{369 + k * 10} L{cx + 112},{369 + k * 10}" style="stroke:var(--usb);stroke-width:1.2"/>')
        for k in range(4):
            py = 366 + k * 10
            fig.add(f'<rect x="{cx + 112}" y="{py}" width="14" height="7" style="fill:var(--usb)"/>',
                    f'<path d="M{cx + 126},{py + 3.5} C{cx + 170},{py + 3.5} {cx + 170},{358 + k * 16} {cx + 200},{358 + k * 16}" class="usb" style="stroke-width:1.8"/>')
            fig.add(cam_icon(cx + 212, 358 + k * 16, 0.95))
        fig.lines(cx + 236, 372, (["each camera has", "its own 300 MB/s:", "4 at 60 fps, easily"] if not shared else
                                  ["the 4 cameras share", "300 MB/s: only 3", "at 60 fps"]), "ts", dy=16)
    return fig


def fig_lens():
    H = 392
    fig = Fig("lens-width", H, "How the focal length sets the width a camera sees, not to scale. Rays from the two "
              "edges of the 6.14 mm wide sensor cross at the lens, a focal length in front of it, and spread to a "
              "width at the arena: width seen = distance times 6.14 divided by the focal length. A 6 mm lens 50 cm "
              "away sees 51 cm across. On the right, three lenses on the same camera 50 cm above the floor: "
              "3.5 mm sees 88 cm across, 6 mm 51 cm, 12 mm 26 cm.")
    fig.text(24, 34, "The focal length sets how wide a camera sees", "h")
    fig.text(24, 58, "On the Blackfly S BFS-U3-13Y3M, a 1/2\" sensor 6.14 mm wide. Not to scale.", "m")
    # left: similar triangles, camera on the left looking right
    sx, sy0, sy1 = 64, 146, 206  # sensor
    lx = 144  # lens centre
    ax = 470  # arena
    ay0, ay1 = 86, 266
    cy = (sy0 + sy1) / 2
    fig.add(f'<rect x="{sx - 36}" y="{sy0 - 16}" width="36" height="{sy1 - sy0 + 32}" rx="5" class="cam-body"/>',
            f'<rect x="{sx - 4}" y="{sy0}" width="5" height="{sy1 - sy0}" style="fill:var(--usb)"/>',
            f'<polygon points="{lx},{cy} {ax},{ay0} {ax},{ay1}" style="fill:var(--usb);fill-opacity:.08"/>',
            f'<path d="M{sx},{sy0} L{ax},{ay1} M{sx},{sy1} L{ax},{ay0}" style="stroke:var(--usb);stroke-width:1.4;fill:none"/>',
            f'<ellipse cx="{lx}" cy="{cy}" rx="6" ry="30" style="fill:var(--glass);fill-opacity:.6;stroke:var(--fg);stroke-width:1.2"/>',
            f'<path d="M{ax},{ay0 - 6} L{ax},{ay1 + 6}" style="stroke:var(--fg);stroke-width:2.4"/>')
    fig.add(f'<path d="M{sx},{sy1 + 30} L{lx},{sy1 + 30}" class="lead" marker-start="url(#arr)" marker-end="url(#arr)"/>',
            f'<path d="M{lx},{ay1 + 24} L{ax},{ay1 + 24}" class="lead" marker-start="url(#arr)" marker-end="url(#arr)"/>',
            f'<path d="M{ax + 16},{ay0} L{ax + 16},{ay1}" class="lead" marker-start="url(#arr)" marker-end="url(#arr)"/>')
    fig.lines(sx - 18, sy0 - 36, ["sensor,", "6.14 mm"], "ms", "middle", dy=13)
    fig.text((sx + lx) / 2, sy1 + 48, "focal length", "ms", "middle")
    fig.text((lx + ax) / 2, ay1 + 42, "distance", "ms", "middle")
    fig.lines(ax + 24, (ay0 + ay1) / 2 - 8, ["width", "seen"], "ms", dy=14)
    fig.text(24, H - 42, "width seen = distance × 6.14 / focal length", "t b")
    fig.text(24, H - 20, "e.g. a 6 mm lens 50 cm away: 50 × 6.14 / 6 = 51 cm across", "m")
    # right: three lenses, same spot, 50 cm above the floor
    cx, top, fl = 718, 112, 286
    fig.text(cx, 76, "Three lenses, one spot, 50 cm up", "ts b", "middle")
    fig.add(camera(cx, top + 4, 90, 0.8))
    half_px = 150 / 88  # 88 cm = 300 px
    for (fmm, width, var, dy) in ((3.5, 88, "--purple", 0), (6, 51, "--usb", 24), (12, 26, "--ok", 48)):
        hw = width * half_px
        fig.add(f'<polygon points="{cx},{top + 30} {f(cx - hw)},{fl} {f(cx + hw)},{fl}" '
                f'style="fill:var({var});fill-opacity:.08;stroke:var({var});stroke-width:1.4"/>')
        fig.add(f'<path d="M{f(cx - hw)},{fl + 18 + dy} L{f(cx + hw)},{fl + 18 + dy}" style="stroke:var({var});stroke-width:2.6"/>')
        fig.text(cx - hw - 8, fl + 23 + dy, f"{f(fmm)} mm: {width} cm", "ts b", "end", f' style="fill:var({var})"')
    fig.add(f'<path d="M{cx - 160},{fl} L{cx + 160},{fl}" style="stroke:var(--fg);stroke-width:1.6"/>')
    return fig


def fig_spectrum():
    H = 382
    fig = Fig("light-spectrum", H, "What each camera sees under infrared light, by wavelength from 400 to 1000 nm. "
              "Room lights shine in the visible, 400 to 700 nm; the infrared light at 850 nm. Mice see the visible "
              "and barely the infrared. A colour camera's infrared-cut filter stops it at about 700 nm, so it sees "
              "the room lights and not the infrared light. A mono camera sees both, the infrared less well. A mono "
              "camera with an LP830 infrared-pass filter sees only above about 845 nm: the infrared light, not the "
              "room lights.")
    fig.text(24, 34, "Which light each camera sees", "h")
    fig.text(24, 58, "Mice are often recorded under 850 nm infrared light, which they barely see.", "m")
    x0, x1 = 236, 716

    def X(nm):
        return x0 + (nm - 400) * (x1 - x0) / 600

    # wavelength band
    fig.add(f'<rect x="{x0}" y="78" width="{f(X(700) - x0)}" height="14" style="fill:url(#spectrum)"/>',
            f'<rect x="{f(X(700))}" y="78" width="{f(x1 - X(700))}" height="14" style="fill:url(#infrared)"/>')
    for nm in range(400, 1001, 100):
        fig.add(f'<path d="M{f(X(nm))},92 L{f(X(nm))},98" class="axis"/>')
        fig.text(X(nm), 110, f"{nm} nm" if nm == 1000 else f"{nm}", "ms", "middle")
    fig.text((x0 + X(700)) / 2, 72, "visible", "ms", "middle")
    fig.text((X(700) + x1) / 2, 72, "infrared", "ms", "middle")
    # light sources
    room = " ".join(f"{f(X(nm))},{f(158 - 30 * math.exp(-((nm - 450) / 22) ** 2) - 26 * math.exp(-((nm - 590) / 70) ** 2))}"
                    for nm in range(400, 731, 6))
    fig.text(24, 146, "Lights", "t b")
    fig.add(f'<polyline points="{f(X(400))},158 {room} {f(X(730))},158" style="fill:var(--amfill);stroke:var(--amber);stroke-width:1.4"/>')
    ir = " ".join(f"{f(X(nm))},{f(158 - 40 * math.exp(-((nm - 850) / 14) ** 2))}" for nm in range(790, 911, 3))
    fig.add(f'<polyline points="{ir}" style="fill:var(--irfill);stroke:var(--ir);stroke-width:1.4"/>',
            f'<path d="M{x0},158 L{x1},158" class="axis"/>')
    fig.text(X(520), 122, "room lights", "ts", "middle", ' style="fill:var(--amber)"')
    fig.text(X(850) + 20, 138, "infrared light, 850 nm", "ts", extra=' style="fill:var(--ir)"')
    # who sees what
    rows = [("Mice", "url(#mouseSee)", 400, 1000, "barely"),
            ("Colour camera", "url(#fadeR)", 400, 690, "no"),
            ("Mono camera", "url(#fadeR)", 400, 1000, "yes"),
            ("Mono + IR-pass filter", "url(#fadeR)", 842, 1000, "yes")]
    fig.text(756, 182, "sees the", "ms", "middle")
    fig.text(756, 196, "IR light", "ms", "middle")
    fig.text(840, 182, "sees room", "ms", "middle")
    fig.text(840, 196, "lights", "ms", "middle")
    fig.add(f'<path d="M{f(X(850))},166 L{f(X(850))},{H - 54}" style="stroke:var(--ir);stroke-width:1.2;stroke-dasharray:4 3"/>')
    for i, (name, fill, a, b, ir_yes) in enumerate(rows):
        y = 214 + i * 30
        fig.text(24, y + 13, name, "t")
        fig.add(f'<rect x="{x0}" y="{y}" width="{x1 - x0}" height="18" rx="3" class="panel"/>')
        if name in ("Mono + IR-pass filter", "Colour camera"):
            op = ".38" if name.startswith("Mono") else ".5"  # a mono sensor sees 850 nm less well than visible light
            fig.add(f'<rect x="{f(X(a))}" y="{y}" width="{f(X(b) - X(a))}" height="18" rx="3" style="fill:var(--fg);fill-opacity:{op}"/>')
        else:
            fig.add(f'<rect x="{f(X(a))}" y="{y}" width="{f(X(b) - X(a))}" height="18" rx="3" style="fill:{fill}"/>')
        if name == "Colour camera":
            fig.add(f'<path d="M{f(X(690))},{y - 3} L{f(X(690))},{y + 21}" style="stroke:var(--bad);stroke-width:2"/>')
            fig.text(X(700), y + 13, "IR-cut filter", "ms", extra=' style="fill:var(--bad)"')
        if name == "Mono + IR-pass filter":
            fig.text(X(842) - 6, y + 13, "LP830: from about 845 nm", "ms", "end")
        mark = {"yes": ("✓", "--ok"), "no": ("✗", "--bad"), "barely": ("barely", "--muted")}[ir_yes]
        room_yes = name != "Mono + IR-pass filter"
        fig.text(756, y + 14, mark[0], "t b", "middle", f' style="fill:var({mark[1]})"')
        fig.text(840, y + 14, "✓" if room_yes else "✗", "t b", "middle",
                 f' style="fill:var({"--ok" if room_yes else "--bad"})"')
    fig.text(24, H - 28, "So under infrared, use mono cameras with an IR-pass filter: the picture stays the same when the room", "m")
    fig.text(24, H - 10, "lights change. Colour cameras suit recordings under visible light.", "m")
    return fig


def fig_flicker():
    H = 330
    fig = Fig("light-flicker", H, "Why a light must not flicker. Top: an LED dimmed by PWM switches on and off "
              "many times a frame. A short exposure, 200 microseconds, catches it on in one frame and off in the "
              "next, so the frames' brightness jumps from one to the next. Bottom: an LED driven by constant "
              "current gives the same light all the time, and every frame is equally bright.")
    fig.text(24, 34, "A short exposure catches a PWM-dimmed light on or off", "h")
    fig.text(24, 58, "Short exposures keep moving animals sharp (the Pro Max Slim's rig uses 200 µs), so each frame samples the light at an instant.", "m")
    x0, x1 = 210, 700
    period, duty, expw = 28, 0.5, 5.6  # PWM period; an exposure of a fifth of it (200 us at 1 kHz)
    exps = [x0 + 4 + expw / 2 + k * (5 * period + 10) for k in range(4)]  # the phase drifts 10 px a frame

    def lit(ex):  # the share of an exposure during which the LED is on
        n = 400
        return sum(((ex - expw / 2 + (i + .5) * expw / n - x0) % period) < period * duty for i in range(n)) / n
    for lane, (title, sub) in enumerate((("LED dimmed by PWM", "switches on and off"), ("LED on constant current", "steady light"))):
        y = 92 + lane * 116
        fig.text(24, y + 18, title, "t b")
        fig.text(24, y + 36, sub, "ms")
        on, off = y + 4, y + 40
        if lane == 0:
            pts, x = [], x0
            while x < x1:
                pts += [(x, off), (x, on), (min(x + period * duty, x1), on), (min(x + period * duty, x1), off)]
                x += period
            fig.add('<path d="M' + " L".join(f"{f(a)},{f(b)}" for a, b in pts) + '" style="stroke:var(--amber);stroke-width:2;fill:none"/>')
        else:
            fig.add(f'<path d="M{x0},{y + 22} L{x1},{y + 22}" style="stroke:var(--amber);stroke-width:2;fill:none"/>')
        fig.add(f'<path d="M{x0},{off} L{x1},{off}" class="axis"/>')
        for k, ex in enumerate(exps):
            fig.add(f'<rect x="{f(ex - expw / 2)}" y="{on - 6}" width="{f(expw)}" height="{off - on + 12}" style="fill:var(--usb);opacity:.55"/>')
            share = lit(ex) if lane == 0 else duty
            g = int(52 + share * (233 - 52))
            level = f"rgb({g},{g - 3},{g - 8})"
            tx = 724 + k * 42
            fig.add(f'<rect x="{tx}" y="{y + 2}" width="36" height="36" rx="3" style="fill:{level};stroke:var(--edge)"/>',
                    f'<ellipse cx="{tx + 18}" cy="{y + 22}" rx="10" ry="5.5" style="fill:#000;opacity:.25"/>')
        if lane == 0:
            fig.text(exps[0] - 4, off + 18, "exposure, 200 µs", "ms", extra=' style="fill:var(--usb)"')
            fig.text(802, y - 8, "the frames", "ms", "middle")
    fig.text(24, H - 28, "Use lights driven, or dimmed, by constant current. Most security-camera lights don't say how", "m")
    fig.text(24, H - 10, "their LEDs are driven: check for flicker at your exposure.", "m")
    return fig


def gpu_card(x, y, face):
    """A cartoon graphics card with a face: 'sleepy' or 'awake'."""
    out = [f'<g transform="translate({x},{y})">',
           '<rect x="0" y="0" width="104" height="56" rx="7" class="cam-body"/>',
           '<rect x="8" y="56" width="60" height="7" style="fill:var(--term)"/>',
           '<circle cx="30" cy="28" r="17" style="fill:var(--lens);stroke:var(--ring)"/>',
           '<circle cx="76" cy="28" r="17" style="fill:var(--lens);stroke:var(--ring)"/>']
    if face == "sleepy":
        out += ['<path d="M22,26 q6,5 12,0 M68,26 q6,5 12,0" style="stroke:#e6edf3;stroke-width:2;fill:none;stroke-linecap:round"/>',
                '<text x="104" y="-4" style="fill:var(--muted);font-size:15px;font-weight:650">z</text>',
                '<text x="114" y="-16" style="fill:var(--muted);font-size:12px;font-weight:650">z</text>']
    else:
        out += ['<circle cx="28" cy="26" r="4" style="fill:#e6edf3"/><circle cx="74" cy="26" r="4" style="fill:#e6edf3"/>',
                '<circle cx="29" cy="27" r="2" style="fill:#111"/><circle cx="75" cy="27" r="2" style="fill:#111"/>']
    out.append("</g>")
    return "".join(out)


def fig_gpu_clock():
    H = 470
    fig = Fig("gpu-clock", H, "Why campy-live holds the GPU's clock up. Top: without the hold, frames come at 60 "
              "fps and each set of frames is a short burst of work; between bursts the GPU looks idle and lowers its "
              "clock, so each set starts slow and takes longer. Bottom: campy-live keeps one tiny block running on the "
              "GPU all the time, the clock stays high, and each set is short.")
    fig.text(24, 34, "Why campy-live holds the GPU's clock up", "h")
    fig.text(24, 58, "Live tracking gives the GPU a short burst of work for each set of frames. That doesn't look busy to it.", "m")
    x0, x1 = 250, 864
    ms = (x1 - x0) / 60

    def X(t):
        return x0 + t * ms

    panels = (("Without the hold", "sleepy", 11.0,
               "Between bursts the GPU lowers its clock, so each set starts slow and takes longer."),
              ("With the hold (campy-live's default)", "awake", 5.0,
               "One tiny block keeps running (--hold-gpu-clock), so the clock stays up and sets stay short."))
    for p, (title, face, dur, note) in enumerate(panels):
        y = 78 + p * 184
        fig.add(f'<rect x="16" y="{y}" width="{W - 32}" height="168" rx="8" class="panel"/>')
        fig.text(32, y + 26, title, "t b")
        fig.add(f'<g transform="translate(36,{y + 62}) scale(.86)">{gpu_card(0, 0, face)}</g>')
        hi, lo = y + 48, y + 86     # clock lane: fast, slow
        sy = y + 100                # sets lane
        fig.text(x0 - 12, hi + 4, "fast", "ms", "end")
        fig.text(x0 - 12, lo + 4, "slow", "ms", "end")
        fig.text(x0 - 12, (hi + lo) / 2 + 4, "GPU clock", "ts", "end")
        fig.text(x0 - 12, sy + 15, "sets", "ts", "end")
        for t in (0, 16.7, 33.3, 50):
            fig.add(f'<path d="M{f(X(t))},{hi - 8} L{f(X(t))},{sy + 22}" class="grid"/>')
        if face == "sleepy":
            pts = []
            for i in range(241):
                t = i * 0.25
                start = max(s0 for s0 in (0, 16.7, 33.3, 50) if s0 <= t)
                if t - start <= dur:   # working: the clock climbs
                    c = 1 - math.exp(-(t - start) / 5)
                else:                  # idle: it falls back
                    c = (1 - math.exp(-dur / 5)) * math.exp(-(t - start - dur) / 1.6)
                pts.append((X(t), lo - c * (lo - hi)))
            fig.add('<path d="M' + " L".join(f"{f(a)},{f(b)}" for a, b in pts) + '" '
                    'style="stroke:var(--warn);stroke-width:2.2;fill:none;stroke-linejoin:round"/>')
        else:
            fig.add(f'<path d="M{x0},{hi + 2} L{x1},{hi + 2}" style="stroke:var(--ok);stroke-width:2.2"/>',
                    f'<rect x="{x0}" y="{sy + 26}" width="{x1 - x0}" height="5" rx="2" style="fill:var(--ok);opacity:.45"/>')
            fig.text(x1, sy + 46, "1 tiny block, always running", "ms", "end", ' style="fill:var(--ok)"')
        fig.add(f'<path d="M{x0},{lo} L{x1},{lo}" class="axis"/>')
        for t in (0, 16.7, 33.3, 50):
            fig.add(f'<rect x="{f(X(t))}" y="{sy}" width="{f(dur * ms)}" height="20" rx="3" '
                    f'class="{"set-slow" if face == "sleepy" else "set"}"/>')
        fig.text(32, y + 156, note, "ts")
        if p == 0:
            fig.text(x1, y + 26, "a new set of frames every 16.7 ms (60 fps)", "ms", "end")
    fig.text(24, H - 12, "Benchmark at the cameras' pace with the clock held (--pace 60 --hold-clock on), as campy-live runs.", "m")
    return fig


def fig_cpu():
    H = 330
    fig = Fig("cpu-cores", H, "How campy-live uses an Intel hybrid CPU, a Core Ultra 9 285 with 8 performance cores "
              "and 16 efficiency cores. The pose models run on the performance cores at High priority; campy-acquire's "
              "camera reading and video encoding go to the efficiency cores. On Windows, one core handles the GPU's "
              "interrupts, and campy-live keeps off it.")
    fig.text(24, 34, "On an Intel hybrid CPU, each job gets its own cores", "h")
    fig.text(24, 58, "Here a Core Ultra 9 285: 8 performance cores and 16 efficiency cores. campy-live sets this up by default.", "m")
    fig.add('<rect x="24" y="78" width="470" height="214" rx="12" class="panel2"/>')
    irq = 1
    for i in range(8):
        r, c = divmod(i, 4)
        x, y = 42 + c * 64, 98 + r * 74
        cls = "w-core" if i == irq else "p-core"
        fig.add(f'<rect x="{x}" y="{y}" width="56" height="62" rx="6" class="{cls}"/>')
        if i == irq:
            fig.add(f'<rect x="{x}" y="{y}" width="56" height="62" rx="6" style="fill:url(#whatch)"/>')
        fig.text(x + 28, y + 36, "P", "t b", "middle", f' style="fill:var({"--warn" if i == irq else "--p"})"')
    for cl in range(4):
        r, c = divmod(cl, 2)
        bx, by = 312 + c * 86, 98 + r * 74
        for k in range(4):
            rr, cc = divmod(k, 2)
            x, y = bx + cc * 32, by + rr * 32
            fig.add(f'<rect x="{x}" y="{y}" width="28" height="28" rx="4" class="e-core"/>')
            fig.text(x + 14, y + 19, "E", "ts b", "middle", ' style="fill:var(--e)"')
    fig.text(160, 266, "8 performance cores", "ts", "middle")
    fig.text(388, 266, "16 efficiency cores", "ts", "middle")
    items = [("p-core", "--p", "Performance cores: campy-live,", "the pose models, at High priority"),
             ("e-core", "--e", "Efficiency cores: campy-acquire,", "reading the cameras, feeding the encoder"),
             ("w-core", "--warn", "On Windows: the core that handles", "the GPU's interrupts. campy-live keeps")]
    for i, (cls, var, a, b) in enumerate(items):
        y = 104 + i * 66
        fig.add(f'<rect x="522" y="{y}" width="26" height="26" rx="4" class="{cls}"/>')
        if cls == "w-core":
            fig.add(f'<rect x="522" y="{y}" width="26" height="26" rx="4" style="fill:url(#whatch)"/>')
        fig.text(560, y + 11, a, "ts b", extra=f' style="fill:var({var})"')
        fig.text(560, y + 28, b, "ts")
    fig.text(560, 104 + 2 * 66 + 45, "off it, or every GPU kernel waits there.", "ts")
    fig.text(24, H - 14, "Fast cores matter more than many. Leave a core free for campy-live-view if you'll watch the tracking.", "m")
    return fig


def fig_budget():
    H = 316
    fig = Fig("frame-budget", H, "The time each set of frames has at 60 fps: 16.7 ms between frames. The pose models "
              "take most of it: pick a model whose benchmark p99 stays under about 14 ms. Getting the frames in and "
              "the results out adds 1 to 2.5 ms, the headroom. The 3D step takes 1 to 1.5 ms on the CPU while the GPU "
              "already runs the next set, so it adds delay but not time per set.")
    fig.text(24, 34, "At 60 fps, each set of frames has 16.7 ms", "h")
    fig.text(24, 58, "A set is one frame from every camera. It has to be done before the next one comes, or sets are skipped.", "m")
    x0, x1 = 170, 870
    tmax = 36
    ms = (x1 - x0) / tmax

    def X(t):
        return x0 + t * ms

    lanes = {"cam": 100, "gpu": 150, "cpu": 216}
    fig.text(x0 - 12, lanes["cam"] + 5, "cameras", "ts", "end")
    fig.text(x0 - 12, lanes["gpu"] + 18, "GPU", "ts", "end")
    fig.text(x0 - 12, lanes["cpu"] + 15, "CPU", "ts", "end")
    for k, t in enumerate((0, 16.7, 33.3)):
        fig.add(f'<path d="M{f(X(t))},{lanes["cam"] + 12} L{f(X(t))},{lanes["cpu"] + 34}" class="grid"/>',
                cam_icon(X(t), lanes["cam"], 1.1))
        fig.text(X(t) + 14, lanes["cam"] + 5, ["frame n", "frame n+1", "n+2"][k], "ms")
    for k, t in enumerate((0, 16.7)):
        fig.add(f'<rect x="{f(X(t))}" y="{lanes["gpu"]}" width="{f(14 * ms)}" height="28" rx="4" class="set"/>',
                f'<rect x="{f(X(t + 14))}" y="{lanes["gpu"]}" width="{f(2.6 * ms)}" height="28" rx="2" '
                'style="fill:url(#hatch);stroke:var(--muted);stroke-width:1"/>',
                f'<rect x="{f(X(t + 16.7))}" y="{lanes["cpu"]}" width="{f(1.5 * ms)}" height="24" rx="3" class="threed"/>')
        fig.text(X(t) + 7 * ms, lanes["gpu"] + 19, f"set {'n' if k == 0 else 'n+1'}: the pose models",
                 "ts b", "middle", ' style="fill:#fff"')
    # brackets and notes
    y = lanes["gpu"] - 12
    fig.add(f'<path d="M{f(X(0))},{y} L{f(X(0))},{y - 6} L{f(X(16.7))},{y - 6} L{f(X(16.7))},{y}" class="lead"/>')
    fig.text(X(8.35), y - 12, "16.7 ms = 1 s / 60", "ts b", "middle")
    fig.lines(X(0), lanes["gpu"] + 50, ["keep the benchmark's p99", "under about 14 ms"], "ts", dy=15)
    fig.lead(X(15.3), lanes["gpu"] + 30, X(15.3), lanes["gpu"] + 84, dot=False)
    fig.lines(X(15.3) - 4, lanes["gpu"] + 98, ["about 2.5 ms of headroom:", "frames in, results out"], "ts", "end", dy=15)
    fig.lines(X(18.6), lanes["cpu"] + 16, ["3D: 1–1.5 ms, while the GPU runs the next set:",
                                            "it adds delay, not time per set"], "ts", dy=15)
    fig.text(24, H - 16, "At 30 fps a set has 33.3 ms.", "m")
    return fig


def fig_computers():
    H = 428
    fig = Fig("computers", H, "The five machines measured, drawn to rough relative size, with what each tracked live. "
              "GMKtec EVO-X2 mini-PC, AMD integrated GPU, Linux: 3 cameras at 60 fps with 5 mice, and 8 cameras with "
              "a light model; no slot for a USB card. Dell Pro Max Slim, RTX 2000 Ada, Windows: 3 cameras at 60 fps "
              "with 5 mice, 4 at 30 fps with 3 mice. Dell Precision 7875, RTX 6000 Ada, Windows: 8 cameras at 60 fps "
              "with every model size. Dell Pro Tower Plus, RTX A2000, Windows: 8 cameras at 30 fps with 5 mice, 8 at "
              "60 fps with 2 mice and lighter models. NVIDIA Jetson AGX Orin, Linux: 3 cameras at 60 fps with 5 mice, "
              "8 at 30 fps.")
    fig.text(24, 34, "The machines measured, and how many cameras each tracked live", "h")
    fig.text(24, 58, "Tracking and recording at once. Each machine's parts are in the table below.", "m")
    base = 236
    cols = [
        ("GMKtec EVO-X2", "AMD integrated GPU · Linux", [(3, "at 60 fps, 5 mice"), (8, "with a light model")],
         ("no slot for a USB card", "--bad")),
        ("Dell Pro Max Slim", "RTX 2000 Ada · Windows", [(3, "at 60 fps, 5 mice"), (4, "at 30 fps, 3 mice")], None),
        ("Dell Precision 7875", "RTX 6000 Ada · Windows", [(8, "at 60 fps, every model size")],
         ("room for USB cards", "--ok")),
        ("Dell Pro Tower Plus", "RTX A2000 · Windows", [(8, "at 30 fps, 5 mice"), (8, "at 60 fps: 2 mice, lighter models")], None),
        ("NVIDIA Jetson AGX Orin", "its own GPU · Linux", [(3, "at 60 fps, 5 mice"), (8, "at 30 fps")], None),
    ]
    c = [96, 274, 450, 628, 806]
    # cartoons, to rough relative size
    fig.add(f'<rect x="{c[0] - 40}" y="{base - 62}" width="80" height="62" rx="9" class="cam-body"/>')
    for k in range(5):
        fig.add(f'<rect x="{c[0] - 28 + k * 12}" y="{base - 50}" width="6" height="22" rx="2" style="fill:var(--lens)"/>')
    fig.add(f'<circle cx="{c[0] + 26}" cy="{base - 12}" r="3" class="cam-led"/>')
    fig.add(f'<rect x="{c[1] - 20}" y="{base - 120}" width="40" height="120" rx="5" class="panel2"/>',
            f'<rect x="{c[1] - 12}" y="{base - 108}" width="24" height="6" rx="2" style="fill:var(--edge)"/>',
            f'<circle cx="{c[1]}" cy="{base - 86}" r="4" class="cam-led"/>')
    fig.add(f'<rect x="{c[2] - 46}" y="{base - 150}" width="92" height="150" rx="7" class="cam-body"/>')
    for k in range(9):
        fig.add(f'<rect x="{c[2] - 34}" y="{base - 138 + k * 14}" width="68" height="6" rx="2" style="fill:var(--lens)"/>')
    fig.add(f'<rect x="{c[3] - 34}" y="{base - 128}" width="68" height="128" rx="6" class="panel2"/>',
            f'<rect x="{c[3] - 24}" y="{base - 116}" width="48" height="58" rx="3" style="fill:var(--edge);opacity:.35"/>',
            f'<circle cx="{c[3]}" cy="{base - 30}" r="5" class="cam-led"/>')
    fig.add(f'<rect x="{c[4] - 46}" y="{base - 40}" width="92" height="40" rx="6" class="cam-body"/>')
    for k in range(10):
        fig.add(f'<rect x="{c[4] - 40 + k * 8.6:.1f}" y="{base - 66}" width="4" height="26" style="fill:var(--metal)"/>')
    fig.add(f'<path d="M24,{base + 1} L{W - 24},{base + 1}" style="stroke:var(--line);stroke-width:1.5"/>')
    for cx, (name, sub, rows, note) in zip(c, cols):
        fig.text(cx, base + 26, name, "ts b", "middle")
        fig.text(cx, base + 43, sub, "ms", "middle")
        y = base + 72
        for n, label in rows:
            width = n * 15
            for k in range(n):
                fig.add(cam_icon(cx - width / 2 + 7.5 + k * 15, y, 0.78))
            fig.text(cx, y + 24, label, "ms", "middle", ' style="fill:var(--fg)"')
            y += 50
        if note:
            fig.text(cx, base + 172, note[0], "ms b", "middle", f' style="fill:var({note[1]})"')
    return fig


def fig_disk():
    H = 300
    fig = Fig("disk-days", H, "How long a 4 TB video disk lasts, as bars in days: one camera at 30 fps, about 180 "
              "days; one camera at 60 fps, about 100 days; four cameras at 60 fps, about 25 days; a Neuropixels 2.0 "
              "probe recording all day, which writes about 2 TB a day, about 2 days.")
    fig.text(24, 34, "How long a 4 TB video disk lasts", "h")
    fig.text(24, 58, "Videos at the Pro Max Slim's settings: H.265, 1280 × 1024 mono, mice in a lit cage.", "m")
    x0, x1, dmax = 300, 836, 200

    def X(d):
        return x0 + d * (x1 - x0) / dmax

    for d in range(0, 201, 50):
        fig.add(f'<path d="M{f(X(d))},84 L{f(X(d))},236" class="grid"/>')
        fig.text(X(d), 252, f"{d} days" if d == 200 else f"{d}", "ms", "middle")
    rows = [("1 camera, 30 fps", "16–28 GB a day", 180, "--usb"),
            ("1 camera, 60 fps", "about 37 GB a day", 100, "--usb"),
            ("4 cameras, 60 fps", "about 150 GB a day", 25, "--usb"),
            ("a Neuropixels 2.0 probe, all day", "about 2 TB a day", 2, "--bad")]
    for i, (name, rate, days, var) in enumerate(rows):
        y = 92 + i * 36
        fig.text(24, y + 12, name, "ts b")
        fig.text(24, y + 27, rate, "ms")
        fig.add(f'<rect x="{x0}" y="{y + 2}" width="{f(max(X(days) - x0, 3))}" height="24" rx="4" style="fill:var({var});opacity:.85"/>')
        fig.text(X(days) + 8, y + 19, f"about {days} days", "ts b", extra=f' style="fill:var({var})"')
    fig.text(24, H - 28, "A dark cage writes much less; more light, gain or movement write more: measure your own scene first.", "m")
    fig.text(24, H - 10, "Another program on the same disk, such as SpikeGLX, can fill it far faster than the videos.", "m")
    return fig


def fig_measuring():
    H = 250
    fig = Fig("measuring", H, "Testing a new machine in four steps: time the models untrained with the benchmark's "
              "sweep of 32 model sizes; time your own trained models; run the whole pipeline on recorded animals "
              "with emulated cameras; then on real cameras. On a shared machine, run each test under a lock and "
              "compare only clean runs.")
    fig.text(24, 34, "Testing a new machine, step by step", "h")
    steps = [("1", "Time the models", ["untrained models:", "no labels needed", "--sweep: 32 sizes"]),
             ("2", "Your own models", ["the same benchmark,", "with --trained"]),
             ("3", "Recorded animals", ["no cameras: emulated", "cameras play videos", "cameraMake: \"emu\""]),
             ("4", "Real cameras", ["the whole pipeline,", "which is what has", "to keep up"])]
    for i, (num, title, rows) in enumerate(steps):
        x = 24 + i * 218
        fig.add(f'<rect x="{x}" y="62" width="196" height="108" rx="10" class="panel"/>',
                f'<circle cx="{x + 24}" cy="88" r="13" style="fill:var(--usb)"/>')
        fig.text(x + 24, 93, num, "ts b", "middle", ' style="fill:#fff"')
        fig.text(x + 44, 93, title, "ts b")
        for k, r in enumerate(rows):
            cls = "mono" if r.startswith("--") or r.startswith("cameraMake") else "ts"
            fig.text(x + 16, 120 + k * 18, r, cls, extra=' style="fill:var(--fg)"' if cls == "mono" else "")
        if i < 3:
            fig.add(f'<path d="M{x + 198},116 L{x + 216},116" class="lead" marker-end="url(#arr)"/>')
    fig.add('<rect x="24" y="186" width="852" height="48" rx="10" class="panel"/>')
    fig.add('<g transform="translate(46,198)"><rect x="0" y="10" width="22" height="16" rx="3" style="fill:var(--amber)"/>'
            '<path d="M5,10 L5,5 A6,6 0 0 1 17,5 L17,10" style="stroke:var(--amber);stroke-width:2.6;fill:none"/></g>')
    fig.text(82, 207, "On a shared machine, run every test under a lock (rig-lock) and compare only clean runs at the", "ts")
    fig.text(82, 225, "same GPU clock: another run at the same time, or a different clock, can change a timing by half or more.", "ts")
    return fig


def fig_trigger_bus():
    H = 480
    fig = Fig("trigger-bus", H, "Another way to wire the trigger, with fewer parts. 1: the trigger board, an Arduino Nano "
              "ESP32, makes a short pulse for every frame. 2: a BNC cable carries it to the rig. 3: there the cable ends "
              "in one breakout, a BNC socket on a short lead: its signal pin goes into the signal rail of a "
              "distribution block, and its ground pin into the ground rail. 4: the distribution block has two rails "
              "of screw terminals, and every screw on a rail is joined to the others by a metal bar. 5: each "
              "camera's trigger cable has its Line3 wire screwed to the signal rail and its ground wire to the ground "
              "rail. 6: so every camera gets each pulse at the same moment, as with T adapters. No T adapter, "
              "breakout or lever connector at each camera. Each trigger cable must reach the block: FLIR's is 1 m, "
              "or 4.5 m.")
    fig.text(24, 34, "Or: one distribution block for every camera", "h")
    fig.lines(24, 58, ["The same circuit with fewer parts: the BNC cable ends in one breakout, whose pins go into the block's",
                       "two rails, and every camera's trigger cable screws into the same rails. Nothing to fit at each camera."],
              "m", dy=18)
    M = 328  # the BNC line, level with the middle of the block
    # computer and trigger board, as in the drawing above
    fig.add(f'<rect x="24" y="{M - 42}" width="84" height="56" rx="5" class="screen"/>',
            f'<rect x="59" y="{M + 14}" width="14" height="9" class="frame"/>'
            f'<rect x="43" y="{M + 23}" width="46" height="5" rx="2" class="frame"/>')
    fig.text(66, M - 10, "campy", "mono", "middle", ' style="fill:#c9d1d9"')
    fig.text(66, M + 46, "computer", "ts", "middle")
    fig.add(f'<path d="M108,{M - 14} C126,{M - 14} 124,{M - 6} 140,{M - 6}" class="usbc"/>')
    fig.add(nano_board(140, M - 20, 1.0))
    badge(fig, 140, M - 30, 1)
    fig.lines(186, M + 38, ["trigger board", "(Arduino Nano ESP32)"], "ts", "middle", dy=15)
    brk, end = bnc_breakout(304, M, 180, 1.0, lead=12)
    fig.add(wire((end[0], end[1] - 1.5), 180, (223, M - 16), 90, "trig-thin", 1.0, "pin"),
            wire((end[0], end[1] + 1.5), 180, (206.6, M - 16), 90, "gnd", 1.0, "pin"), brk)
    # the BNC cable to the rig, and its one breakout there
    mouth = 396
    fig.add(coax([(304, M), (mouth, M)]))
    badge(fig, 322, M + 26, 2)
    fig.text(336, M + 30, "BNC cable", "ts")
    # the distribution block: two metal bars, each with a row of screws; the ground row sits half a step along
    bx0, bx1, sy, gy = 480, 822, 306, 350
    S = [505 + 45 * k for k in range(7)]
    G = [s + 22.5 for s in S]
    fig.add(f'<rect x="{bx0}" y="{sy - 24}" width="{bx1 - bx0}" height="{gy - sy + 48}" rx="6" class="cam-body"/>',
            f'<circle cx="{bx0 + 7}" cy="{(sy + gy) / 2:g}" r="3" class="hole"/><circle cx="{bx1 - 7}" cy="{(sy + gy) / 2:g}" r="3" class="hole"/>',
            f'<rect x="{bx0 + 14}" y="{sy - 7}" width="{bx1 - bx0 - 28}" height="14" rx="2" class="metal"/>',
            f'<rect x="{bx0 + 14}" y="{gy - 7}" width="{bx1 - bx0 - 28}" height="14" rx="2" class="metal"/>')

    def screws(xs, y):
        for x in xs:
            fig.add(f'<circle cx="{f(x)}" cy="{y}" r="5.6" class="term"/>',
                    f'<path d="M{f(x - 3.6)},{f(y - 1.8)} L{f(x + 3.6)},{f(y + 1.8)}" class="ridge"/>')

    # the breakout's pins: signal into the first screw of the signal rail, ground into the ground rail's
    brk, end = bnc_breakout(mouth, M, 0, 1.0, lead=12)
    fig.add(wire((end[0], end[1] - 1.5), 0, (S[0], sy), 0, "trig-thin", 1.0, "pin", bend=14),
            wire((end[0], end[1] + 1.5), 0, (G[0], gy), 0, "gnd", 1.0, "pin", bend=14), brk)
    # the cameras, each on a pair of screws: Line3 into the signal rail, ground into the ground rail
    cams = [S[1], S[3], S[5]]
    jy = 226  # where each trigger cable's jacket ends
    for xs in cams:
        xg, xc = xs + 22.5, xs + 11.25
        fig.add(f'<path d="M{f(xg)},{sy - 9} L{f(xg)},{sy + 9}" style="stroke:var(--body);stroke-width:6"/>',
                f'<path d="M{f(xc - 1.5)},{jy} C{f(xc - 1.5)},{jy + 10} {f(xs)},{jy + 6} {f(xs)},{jy + 20} L{f(xs)},{sy - 4}" class="trig-thin"/>',
                f'<path d="M{f(xs)},{sy - 4} L{f(xs)},{sy}" style="stroke:var(--copper);stroke-width:1.8"/>',
                f'<path d="M{f(xc + 1.5)},{jy} C{f(xc + 1.5)},{jy + 10} {f(xg)},{jy + 6} {f(xg)},{jy + 20} L{f(xg)},{gy - 4}" class="gnd"/>',
                f'<path d="M{f(xg)},{gy - 4} L{f(xg)},{gy}" style="stroke:var(--copper);stroke-width:1.8"/>',
                f'<path d="M{f(xc)},{jy} L{f(xc)},{jy - 32}" class="jacket"/>',
                f'<circle cx="{f(xc)}" cy="{jy - 39}" r="7" class="metal"/>',
                camera(xc, jy - 76, -90, 1.0))
    screws(S, sy)
    screws(G, gy)
    # the wires' bare ends sit under their screws
    for xs in cams:
        fig.add(f'<circle cx="{f(xs)}" cy="{sy}" r="1.6" style="fill:var(--copper)"/>',
                f'<circle cx="{f(xs + 22.5)}" cy="{gy}" r="1.6" style="fill:var(--copper)"/>')
    # labels
    badge(fig, 404, M - 30, 3)
    fig.text(418, M - 26, "breakout", "ts")
    fig.text(bx1 + 10, sy + 4, "signal rail", "ms", extra=' style="fill:var(--trig)"')
    fig.text(bx1 + 10, gy + 4, "ground rail", "ms")
    badge(fig, 500, gy + 48, 4)
    fig.lines(514, gy + 52, ["distribution block: two rails of screw terminals;",
                             "every screw on a rail is joined to the others"], "ts", dy=15)
    badge(fig, 790, jy - 12, 5)
    fig.text(804, jy - 8, "trigger cables", "ts")
    badge(fig, 790, jy - 92, 6)
    fig.text(804, jy - 88, "cameras", "ts")
    fig.lines(24, H - 36, ["Each camera's trigger cable must reach the block: FLIR's is 1 m, or 4.5 m (ACC-01-3010), so put it in the",
                           "middle of the rig. campy's config is the same: cameraTrigger: \"Line3\" and digitalPins: the board's pin."],
              "m", dy=18)
    return fig


FIGS = {"rig": fig_rig, "camera-kit": fig_camera_kit, "trigger-wiring": fig_trigger,
        "trigger-bus": fig_trigger_bus, "usb": fig_usb,
        "lens-width": fig_lens, "light-spectrum": fig_spectrum, "light-flicker": fig_flicker,
        "gpu-clock": fig_gpu_clock, "cpu-cores": fig_cpu, "frame-budget": fig_budget,
        "computers": fig_computers, "disk-days": fig_disk, "measuring": fig_measuring}


def guide_css():
    """The drawings' CSS for docs/hardware-guide.html: scoped to .hwfig, dark with the guide's own switch."""
    m = re.match(r"\s*svg\{(.*?)\}\s*@media \(prefers-color-scheme: dark\)\{svg\{(.*?)\}\}(.*)", CSS, re.S)
    light, dark, rules = (g.strip().replace("\n", "") for g in m.groups())
    scoped = re.sub(r"([^{}]+)\{", lambda r: ",".join(".hwfig " + x.strip() for x in r.group(1).split(",")) + "{", rules)
    scoped = scoped.replace("}", "}\n")
    surface = ";--bg:var(--surface)"  # each drawing's background is the guide's own
    return ("\n.hwfig-wrap{overflow-x:auto;margin:6px 0}\nol.recs .hwfig-wrap{grid-column:2}\n"
            f".hwfig{{display:block;min-width:640px;width:100%;height:auto;{light}{surface}}}\n"
            f'@media (prefers-color-scheme: dark){{:root:not([data-theme="light"]) .hwfig{{{dark}{surface}}}}}\n'
            f':root[data-theme="dark"] .hwfig{{{dark}{surface}}}\n{scoped}')


# the drawings docs/hardware-guide.html shows (between its "hardware_figures.py: <name>" comments)
GUIDE_FIGS = ("rig", "cpu-cores", "gpu-clock", "frame-budget", "disk-days", "computers")
CSS_START, CSS_END = "/* hardware_figures.py: the drawings' CSS (tools/hardware_figures.py writes it) */", "/* /hardware_figures.py */"


def sync_pages(figs):
    """Put each drawing's alt text in docs/hardware.md, and the drawings into docs/hardware-guide.html."""
    with open(MD, encoding="utf-8") as fh:
        md = fh.read()
    new = md
    for name, fig in figs.items():
        new, n = re.subn(r"!\[[^\]]*\]\(images/hardware-" + re.escape(name) + r"\.svg\)",
                         lambda m: f"![{fig.label}](images/hardware-{name}.svg)", new)
        if not n:
            sys.exit(f"{MD} shows no images/hardware-{name}.svg")
    if new != md:
        with open(MD, "w", encoding="utf-8") as fh:
            fh.write(new)
        print(MD)
    with open(GUIDE, encoding="utf-8") as fh:
        html = fh.read()
    new = html
    for start, end in [(CSS_START, CSS_END)] + [(f"<!-- hardware_figures.py: {n} -->", f"<!-- /hardware_figures.py: {n} -->")
                                                for n in GUIDE_FIGS]:
        if new.count(start) != 1 or new.count(end) != 1:
            sys.exit(f"{GUIDE} needs each of these once: {start} ... {end}")
    a, b = new.index(CSS_START) + len(CSS_START), new.index(CSS_END)
    new = new[:a] + guide_css() + new[b:]
    for name in GUIDE_FIGS:
        if name in figs:
            start, end = f"<!-- hardware_figures.py: {name} -->", f"<!-- /hardware_figures.py: {name} -->"
            a, b = new.index(start) + len(start), new.index(end)
            new = new[:a] + f'\n<div class="hwfig-wrap">{figs[name].inline()}</div>\n' + new[b:]
    if new != html:
        with open(GUIDE, "w", encoding="utf-8") as fh:
            fh.write(new)
        print(GUIDE)


def main(argv):
    names = argv or list(FIGS)
    unknown = [n for n in names if n not in FIGS]
    if unknown:
        sys.exit(f"unknown drawing(s): {', '.join(unknown)}; choose from {', '.join(FIGS)}")
    os.makedirs(OUT, exist_ok=True)
    figs = {n: FIGS[n]() for n in names}
    for fig in figs.values():
        print(fig.save())
    sync_pages(figs)


if __name__ == "__main__":
    main(sys.argv[1:])
