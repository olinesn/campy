#!/usr/bin/env python3
"""Fill in a published docs page's footer, and its update notes, from git.

A published page in docs/ (CLAUDE.md lists them) doesn't hold its own version,
date or pull request number. Its footer holds tokens instead, and this script
fills them in from dev's history when the page is published:

    <!--docstamp:base version=50 commit=d54c7eff-->   the version at that commit; removed
    <!--docstamp:version-->   the base version plus every pull request merged into dev
                              since, that changed the page or its update notes
    <!--docstamp:date-->      the day the newest of them was merged, US Eastern ("1 December 2026")
    <!--docstamp:pr-->        its pull request number
    <!--docstamp:updates-->   the page's update notes: docs/updates/<page>/*.html, in name order
                              (named YYYY-MM-DD-<what>.html, so in date order), joined by spaces

So two pull requests that both change a page no longer edit the same footer
line, or append to the same history paragraph, and don't conflict for that.

Pull requests to dev are squash-merged, so each is one commit on dev's first
parent line whose subject ends "(#N)". A merge commit ("Merge pull request #N")
counts the same. A commit with no pull request number (pushed straight to dev)
counts as a version, and the footer names the newest pull request before it.

    python3 tools/docstamp.py docs/chronicrecord-run-book.html -o /tmp/run-book.html
    python3 tools/docstamp.py docs/hardware-guide.html --rev HEAD     # to stdout
    python3 tools/docstamp.py --check docs/*.html                      # tokens only, no history

It reads the page as it is in --rev (origin/dev by default), not the file on
disk, and needs dev's history back to the base commit: in a shallow clone, run
`git fetch --unshallow origin` first. Standard library only.
"""
import argparse
import datetime
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = re.compile(r"[ \t]*<!--docstamp:base version=(\d+) commit=([0-9a-f]{7,40})-->\n?")
TOKENS = ("version", "date", "pr")
UPDATES = "<!--docstamp:updates-->"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
	"October", "November", "December")


class StampError(Exception):
	pass


def git(*args, repo=REPO):
	r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8")
	if r.returncode:
		raise StampError(f"git {' '.join(args)}: {r.stderr.strip()}")
	return r.stdout


def updates_dir(page):
	"""docs/hardware-guide.html -> docs/updates/hardware-guide"""
	return os.path.join(os.path.dirname(page), "updates", os.path.splitext(os.path.basename(page))[0]).replace(os.sep, "/")


def check(text, page="the page"):
	"""The page's base version and commit, once its tokens are all there exactly once."""
	bases = BASE.findall(text)
	if len(bases) != 1:
		raise StampError(f"{page}: {len(bases)} '<!--docstamp:base version=N commit=SHA-->' lines, not 1")
	for t in TOKENS:
		n = text.count(f"<!--docstamp:{t}-->")
		if n != 1:
			raise StampError(f"{page}: <!--docstamp:{t}--> {n} times, not once")
	if text.count(UPDATES) > 1:
		raise StampError(f"{page}: {UPDATES} more than once")
	left = re.findall(r"<!--docstamp:(?!base |version-->|date-->|pr-->|updates-->)[^>]*-->", text)
	if left:
		raise StampError(f"{page}: unknown docstamp tokens {left}")
	return int(bases[0][0]), bases[0][1]


def eastern(when):
	"""A UTC time in US Eastern: daylight time from the second Sunday of March, 2 AM, to the first Sunday of
	November, 2 AM (the rule since 2007). Worked out here so Windows needs no time zone data."""
	def sunday(month, nth):
		d = datetime.datetime(when.year, month, 1)
		d += datetime.timedelta(days=(6 - d.weekday()) % 7 + 7 * (nth - 1))
		return d
	utc = when.astimezone(datetime.timezone.utc).replace(tzinfo=None)
	start = sunday(3, 2) + datetime.timedelta(hours=7)   # 2 AM EST is 7 AM UTC
	end = sunday(11, 1) + datetime.timedelta(hours=6)    # 2 AM EDT is 6 AM UTC
	return utc - datetime.timedelta(hours=4 if start <= utc < end else 5)


def day(when):
	d = eastern(when)
	return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def pr_number(subject):
	m = re.search(r"\(#(\d+)\)\s*$", subject) or re.match(r"Merge pull request #(\d+)", subject)
	return int(m.group(1)) if m else None


def stamp(page, rev="origin/dev", repo=REPO):
	"""The page as it is in rev, its footer and update notes filled in. Returns (text, version, date, pr)."""
	page = page.replace(os.sep, "/")
	text = git("show", f"{rev}:{page}", repo=repo)
	base_version, base = check(text, page)
	if git("rev-parse", "--is-shallow-repository", repo=repo).strip() == "true":
		try:
			git("cat-file", "-e", f"{base}^{{commit}}", repo=repo)
		except StampError:
			raise StampError(f"{page}: base commit {base} isn't in this shallow clone: run "
				"`git fetch --unshallow origin` first") from None
	try:
		git("merge-base", "--is-ancestor", base, rev, repo=repo)
	except StampError:
		raise StampError(f"{page}: base commit {base} isn't in {rev}'s history") from None
	notes = updates_dir(page)
	log = git("log", "--first-parent", "--format=%H%x09%cI%x09%s", f"{base}..{rev}", "--", page, notes,
		repo=repo).splitlines()
	commits = [line.split("\t", 2) for line in log] + [git("log", "-1", "--format=%H%x09%cI%x09%s", base,
		repo=repo).strip().split("\t", 2)]
	version = base_version + len(log)
	date = day(datetime.datetime.fromisoformat(commits[0][1]))
	pr = next((n for n in (pr_number(c[2]) for c in commits) if n), None)
	if pr is None:
		raise StampError(f"{page}: no pull request number in any commit from {base} on")
	files = sorted(f for f in git("ls-tree", "--name-only", f"{rev}:{notes}", repo=repo).split()
		if f.endswith(".html")) if git("ls-tree", rev, notes, repo=repo).strip() else []
	entries = []
	for f in files:
		entry = " ".join(git("show", f"{rev}:{notes}/{f}", repo=repo).split())
		if "docstamp" in entry:
			raise StampError(f"{notes}/{f}: an update note can't hold a docstamp token")
		if entry:
			entries.append(entry)
	if entries and UPDATES not in text:
		raise StampError(f"{page}: {len(entries)} update notes in {notes}/ but no {UPDATES} to put them at")
	text = BASE.sub("", text)
	for t, value in (("version", version), ("date", date), ("pr", pr)):
		text = text.replace(f"<!--docstamp:{t}-->", str(value))
	if entries:
		text = text.replace(UPDATES, " ".join(entries))
	else:   # and the space beside the token, so the page reads as it did before update notes
		text = text.replace(" " + UPDATES, "").replace(UPDATES + " ", "").replace(UPDATES, "")
	return text, version, date, pr


def main(argv=None):
	ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
	ap.add_argument("pages", nargs="+", help="docs/<page>.html, as a path from the repository's folder")
	ap.add_argument("--rev", default="origin/dev", help="the commit whose page and history to use (origin/dev)")
	ap.add_argument("-o", "--out", help="write the stamped page here (one page only); stdout without it")
	ap.add_argument("--check", action="store_true", help="only check each file on disk has its tokens")
	a = ap.parse_args(argv)
	try:
		if a.check:
			for p in a.pages:
				with open(p, encoding="utf-8") as f:
					v, c = check(f.read(), p)
				print(f"{p}: tokens in place, base version {v} at {c}")
			return 0
		if a.out and len(a.pages) > 1:
			ap.error("-o takes one page")
		for p in a.pages:
			p = os.path.relpath(os.path.abspath(p), REPO)
			text, version, date, pr = stamp(p, a.rev)
			if a.out:
				with open(a.out, "w", encoding="utf-8", newline="") as f:
					f.write(text)
			else:
				sys.stdout.write(text)
			print(f"{p} at {a.rev}: Version {version} · updated {date} · through pull request {pr}", file=sys.stderr)
	except StampError as e:
		print(f"docstamp: {e}", file=sys.stderr)
		return 1
	return 0


if __name__ == "__main__":
	sys.exit(main())
