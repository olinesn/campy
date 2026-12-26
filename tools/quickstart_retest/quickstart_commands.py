"""The Quickstart's commands, read from docs/quickstart.md itself, so a re-test runs the page as written.

    python3 tools/quickstart_retest/quickstart_commands.py docs/quickstart.md --platform linux-amd
prints, as JSON, each step's lines for that platform:

    recording_env   step 1's recording environment (conda create ... git clone ... pip install -e .)
    tracking_env    step 1's tracking environment (conda create -n campy-live, conda activate)
    torch           step 1's PyTorch lines for the platform's bullet
    numba           the optional `pip install numba`
    campy_nodeps    step 1's "Last, install" block: LUC3D-LIVE's contract, campy (pip install --no-deps -e .),
                    LUC3D-LIVE's core and pose module, luc3d-live register
    check           the "To check PyTorch" line
    data            step 2's download lines: the Windows bullet's for windows-nvidia, the Mac and Linux one's otherwise
    live            step 3's campy-live command
    acquire         step 4's campy-acquire command
    export          step 5's campy-live-export command, with {recording} and {log} in place of the page's example names

Standard library only: the re-test runs it before any conda exists. A heading, bullet or code block it relies on
that is gone stops it with the marker it looked for (tests/test_quickstart_retest.py reads the real page).
"""
import argparse
import json
import re
import sys

# Step 1's bullet for each platform (the bold words that start it)
PLATFORMS = {
	"mac": "Mac",
	"windows-nvidia": "Windows, NVIDIA GPU",
	"windows-cpu": "No GPU",   # the "No GPU" bullet on Windows: the Linux NVIDIA line, with Windows' download lines
	"linux-nvidia": "Linux, NVIDIA GPU",
	"linux-amd": "Linux, AMD GPU",
}


class PageError(Exception):
	"""The page lacks something the re-test needs: a heading, a bullet or a code block."""


def Section(text, number):
	# The text of "## <number>. ..." up to the next "## " heading
	m = re.search(r"^## %d\. .*$" % number, text, re.M)
	if not m:
		raise PageError("no heading '## %d. ...'" % number)
	rest = text[m.end():]
	end = re.search(r"^## ", rest, re.M)
	return rest[:end.start()] if end else rest


def FencedAfter(text, marker, before=None):
	# The lines of the first ``` block after `marker` (and before `before`, when given), without their indent
	i = text.find(marker)
	if i < 0:
		raise PageError("no %r" % marker)
	rest = text[i + len(marker):]
	m = re.search(r"^([ \t]*)```[^\n]*\n(.*?)^[ \t]*```", rest, re.M | re.S)
	if not m or (before is not None and before in rest[:m.start()]):
		raise PageError("no code block after %r" % marker)
	indent = m.group(1)
	lines = []
	for line in m.group(2).splitlines():
		lines.append(line[len(indent):] if line.startswith(indent) else line.strip())
	return [x for x in lines if x.strip()]


def Bullet(text, name):
	# The text of the bullet "- **<name>**..." up to the next bullet at its level, or a line at the left margin
	m = re.search(r"^- \*\*%s\*\*.*$" % re.escape(name), text, re.M)
	if not m:
		raise PageError("no bullet '- **%s**'" % name)
	rest = text[m.start():]
	end = re.search(r"^(- |\S)", rest[m.end() - m.start():], re.M)
	return rest[:m.end() - m.start() + end.start()] if end else rest


def InlineCode(text, marker, prefix):
	# The first `...` after `marker` that starts with `prefix`
	i = text.find(marker)
	if i < 0:
		raise PageError("no %r" % marker)
	for code in re.findall(r"`([^`]+)`", text[i:]):
		if code.startswith(prefix):
			return code
	raise PageError("no `%s...` after %r" % (prefix, marker))


def Commands(text, platform):
	if platform not in PLATFORMS:
		raise PageError("unknown platform %r (one of %s)" % (platform, ", ".join(PLATFORMS)))
	s1, s2, s3, s4, s5 = (Section(text, n) for n in range(1, 6))
	bullet = Bullet(s1, PLATFORMS[platform])
	if "```" in bullet:
		torch = FencedAfter(bullet, "**")
	else:
		# A bullet that names no block of its own says which other line to use ("as the Linux NVIDIA line")
		m = re.search(r"as the ([\w ,]+?) line", bullet)
		if not m:
			raise PageError("bullet '%s' has no code block and names no other line" % PLATFORMS[platform])
		short = lambda name: name.replace(",", "").replace(" GPU", "")   # "Linux, NVIDIA GPU" is "the Linux NVIDIA line"
		other = {short(v): v for v in PLATFORMS.values()}.get(short(m.group(1)))
		if other is None:
			raise PageError("bullet '%s' points to %r, which isn't a platform's bullet" % (PLATFORMS[platform], m.group(1)))
		torch = FencedAfter(Bullet(s1, other), "**")
	export = FencedAfter(s5, "export the results")
	if len(export) != 1:
		raise PageError("step 5 has %d lines in its export block, not 1" % len(export))
	words = export[0].split()
	if len(words) != 4 or words[0] != "campy-live-export" or words[2] != "--log":
		raise PageError("step 5's export is not 'campy-live-export <recording> --log <file>': %r" % export[0])
	return {
		"recording_env": FencedAfter(s1, "**The recording environment**"),
		"tracking_env": FencedAfter(s1, "**The tracking environment.**"),
		"torch": torch,
		"numba": [InlineCode(s1, "Optionally", "pip install numba")],
		"campy_nodeps": FencedAfter(s1, "Last, install "),
		"check": FencedAfter(s1, "To check PyTorch"),
		"data": FencedAfter(Bullet(s2, "Windows" if platform.startswith("windows") else "Mac and Linux"), "**"),
		"live": FencedAfter(s3, "In the terminal"),
		"acquire": FencedAfter(s4, "In the terminal"),
		"export": ["campy-live-export {recording} --log {log}"],
	}


def main(argv=None):
	ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
	ap.add_argument("page", help="the Quickstart page, docs/quickstart.md")
	ap.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
	ap.add_argument("--block", help="print only this block's lines, one per line, instead of all as JSON")
	a = ap.parse_args(argv)
	with open(a.page, encoding="utf-8") as f:
		text = f.read()
	try:
		c = Commands(text, a.platform)
	except PageError as e:
		print("%s: %s" % (a.page, e), file=sys.stderr)
		return 2
	if a.block:
		if a.block not in c:
			print("no block %r (one of %s)" % (a.block, ", ".join(c)), file=sys.stderr)
			return 2
		print("\n".join(c[a.block]))
	else:
		print(json.dumps(c, indent=1))
	return 0


if __name__ == "__main__":
	sys.exit(main())
