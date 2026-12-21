"""Draws docs/images/quickstart-done-line.svg: campy-live's last line from the Quickstart's step 4, each part
numbered and explained. Run it from anywhere (python3 tools/quickstart_done_line.py) after changing the line or
the notes below, and commit what it writes; tests/test_quickstart_figures.py checks the two agree.
Shapes lined up with monospace text need the text's textLength set: a glyph's width differs between fonts.
The line is the Windows run's, as docs/quickstart.md quotes it in step 4."""
import html
import os

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "images", "quickstart-done-line.svg")


def Svg():
	CW = 13 * 0.602  # monospace advance at 13px (Menlo/SF Mono/Consolas are 0.60-0.55 em; 0.602 is the widest)
	rows = [
		[("Done, the recording ended: ", 0), ("600 sets (29.6/s)", 1), (", ", 0), ("0 skipped", 2), (", ", 0), ("0 misaligned", 3), (";", 0)],
		[("latency p50 8.6 p99 23.7 max 59.8 ms", 4), ("; ", 0), ("inference p50 7.1 p99 16.2 ms", 5), (";", 0)],
		[("to 3D p50 10.8 p99 28.9 max 61.7 ms", 6), (" ", 0), ("(3D alone p50 1.87 p99 9.12 ms)", 7)],
	]
	col = {1: "#79b8ff", 2: "#56d4a8", 3: "#e3b341", 4: "#ff9a66", 5: "#d2a8ff", 6: "#f778ba", 7: "#a5d6ff"}
	notes = {
		1: ("sets", ["A set is one frame from each camera, taken at", "the same moment. 20 s at 30 fps is 600 sets:", "every one was tracked."]),
		2: ("skipped", ["Sets that came while campy-live was busy with", "the one before. It skips them so it never falls", "behind. The Mac tracked 489 and skipped 111."]),
		3: ("misaligned", ["Sets whose frames were not all taken at the", "same moment. 0: every set's three frames", "were taken together."]),
		4: ("latency", ["From the last camera's frame reaching the", "computer until that set's body parts were", "found in each camera (2D)."]),
		5: ("inference", ["The networks' time per set. It must stay under", "33.3 ms at 30 fps, or 16.7 ms at 60 fps, for", "nothing to be skipped."]),
		6: ("to 3D", ["As latency, but until the set's mice were put", "together in 3D."]),
		7: ("3D alone", ["The 3D step by itself, on the processor."]),
	}
	W = 900
	X0, Y0, PITCH = 40, 92, 54
	o = []
	a = o.append
	a('<rect class="bg" width="{W}" height="{H}" rx="10"/>')
	a('<text x="24" y="34" class="h">Reading campy-live\'s last line</text>')
	a('<text x="24" y="56" class="m">The Windows virtual machine\'s line from step 4 (RTX 4000 Ada), in three rows here: in the terminal it is one long line.</text>')
	a('<rect x="24" y="68" width="852" height="{TH}" rx="8" class="term"/>')
	for r, row in enumerate(rows):
		y = Y0 + r * PITCH
		x = X0
		# textLength pins the row's width to the underlines': a narrower monospace font (Consolas on Windows, 0.55 em)
		# is spaced out to it, so each part stays over its underline whatever font the reader's browser picks
		width = sum(len(text) for text, _ in row) * CW
		t = ['<text x="{:.1f}" y="{}" class="c" textLength="{:.1f}" lengthAdjust="spacing">'.format(x, y, width)]
		for text, n in row:
			w = len(text) * CW
			if n:
				t.append('<tspan style="fill:{}">{}</tspan>'.format(col[n], html.escape(text)))
				a('<line x1="{:.1f}" y1="{}" x2="{:.1f}" y2="{}" style="stroke:{};stroke-width:2.2"/>'.format(x + 1, y + 7, x + w - 1, y + 7, col[n]))
				cx = x + w / 2
				a('<circle cx="{:.1f}" cy="{}" r="9" style="fill:{}"/>'.format(cx, y + 22, col[n]))
				a('<text x="{:.1f}" y="{}" class="ts b" text-anchor="middle" style="fill:#14171b">{}</text>'.format(cx, y + 26.5, n))
			else:
				t.append(html.escape(text))
			x += w
		t.append('</text>')
		a("".join(t))
		assert x < 876 - 10, (r, x)
	TH = Y0 + 2 * PITCH + 40 - 68
	# explanations: two columns
	EY = 68 + TH + 18
	BW, BH, GAP = 418, 88, 12
	items = list(notes.items())
	for i, (n, (name, lines)) in enumerate(items):
		cxo = 24 + (i % 2) * (BW + 16)
		cy = EY + (i // 2) * (BH + GAP)
		a('<rect x="{}" y="{}" width="{}" height="{}" rx="10" class="panel"/>'.format(cxo, cy, BW, BH))
		a('<circle cx="{}" cy="{}" r="11" style="fill:{}"/>'.format(cxo + 22, cy + 22, col[n]))
		a('<text x="{}" y="{}" class="ts b" text-anchor="middle" style="fill:#14171b">{}</text>'.format(cxo + 22, cy + 26.5, n))
		a('<text x="{}" y="{}" class="t b">{}</text>'.format(cxo + 42, cy + 27, html.escape(name)))
		for k, line in enumerate(lines):
			a('<text x="{}" y="{}" class="ts">{}</text>'.format(cxo + 42, cy + 46 + 16 * k, html.escape(line)))
	# 8th box: p50/p99/max
	i = len(items)
	cxo = 24 + (i % 2) * (BW + 16); cy = EY + (i // 2) * (BH + GAP)
	a('<rect x="{}" y="{}" width="{}" height="{}" rx="10" class="panel2"/>'.format(cxo, cy, BW, BH))
	a('<text x="{}" y="{}" class="t b">p50, p99, max</text>'.format(cxo + 16, cy + 27))
	for k, line in enumerate(["p50: half the sets took less than this.", "p99: all but 1 set in 100 took less.", "max: the slowest set."]):
		a('<text x="{}" y="{}" class="ts">{}</text>'.format(cxo + 16, cy + 46 + 16 * k, line))
	H = int(EY + 4 * (BH + GAP) - GAP + 20)
	alt = ("campy-live's last line from step 4, on the Windows virtual machine with an RTX 4000 Ada, with each part numbered. "
		"1, 600 sets (29.6/s): a set is one frame from each camera, taken at the same moment; 20 s at 30 fps is 600 sets, and every one was tracked. "
		"2, 0 skipped: sets that came while campy-live was busy with the one before, which it skips so it never falls behind; the Mac tracked 489 and skipped 111. "
		"3, 0 misaligned: no set had frames that were not all taken at the same moment. "
		"4, latency p50 8.6 p99 23.7 max 59.8 ms: from the last camera's frame reaching the computer until that set's body parts were found in each camera. "
		"5, inference p50 7.1 p99 16.2 ms: the networks' time per set, which must stay under 33.3 ms at 30 fps, or 16.7 ms at 60 fps, for nothing to be skipped. "
		"6, to 3D p50 10.8 p99 28.9 max 61.7 ms: as latency, but until the mice were put together in 3D. "
		"7, 3D alone p50 1.87 p99 9.12 ms: the 3D step by itself, on the processor. "
		"p50 means half the sets took less, p99 all but 1 in 100, and max is the slowest set.")
	STYLE = """<style>
	svg{--bg:#fbfaf7;--fg:#1f2328;--muted:#5f666e;--line:#b9b4a9;--panel:#f1eee7;--panel2:#e3dfd5;--edge:#8c8578;--term:#14171b;--termfg:#e6e4df;
	color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
	@media (prefers-color-scheme: dark){svg{--bg:#16181c;--fg:#e6e4df;--muted:#a3a9b1;--line:#555a63;--panel:#1f2227;
	--panel2:#2a2d34;--edge:#7a818b;--term:#0b0d10;--termfg:#e6e4df}}
	.bg{fill:var(--bg)}
	.h{fill:var(--fg);font-size:19px;font-weight:650}
	.t{fill:var(--fg);font-size:14px}
	.ts{fill:var(--fg);font-size:12.5px}
	.m{fill:var(--muted);font-size:13px}
	.b{font-weight:650}
	.panel{fill:var(--panel);stroke:var(--line);stroke-width:1}
	.panel2{fill:var(--panel2);stroke:var(--edge);stroke-width:1.2}
	.term{fill:var(--term)}
	.c{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;fill:var(--termfg)}
	</style>"""
	body = "\n".join(o).replace("{W}", str(W)).replace("{H}", str(H)).replace("{TH}", str(TH))
	svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="{alt}">\n'
		.format(W=W, H=H, alt=html.escape(alt, quote=True)) + STYLE + "\n" + body + "\n</svg>\n")
	return svg


def main():
	with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
		fh.write(Svg())
	print("wrote", OUT)


if __name__ == "__main__":
	main()
