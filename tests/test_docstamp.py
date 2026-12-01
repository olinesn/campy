"""tools/docstamp.py: a published page's footer and update notes, filled in from git."""
import datetime
import glob
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))

import docstamp  # noqa: E402

PAGE = "docs/page.html"
FOOTER = ("<p>Sources: a few. <!--docstamp:updates--> Times are US Eastern.</p>\n"
	"  <!--docstamp:base version=5 commit={base}-->\n"
	"  <p>Version <!--docstamp:version--> · updated <!--docstamp:date--> · "
	"through pull request <!--docstamp:pr--></p>\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
	for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
			"GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}.items():
		monkeypatch.setenv(k, v)
	g(tmp_path, "init", "-q", "-b", "dev")
	return tmp_path


def g(repo, *args, when=None):
	env = dict(os.environ)
	if when:
		env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = when
	return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
		env=env).stdout.strip()


def write(repo, path, text):
	p = os.path.join(repo, path)
	os.makedirs(os.path.dirname(p), exist_ok=True)
	with open(p, "w", encoding="utf-8", newline="") as f:
		f.write(text)


def commit(repo, subject, when="2026-11-30T12:00:00-05:00"):
	g(repo, "add", "-A")
	g(repo, "commit", "-q", "-m", subject, when=when)
	return g(repo, "rev-parse", "HEAD")


def start(repo):
	"""A page whose base commit is its first: version 5 there."""
	write(repo, PAGE, "<h1>Page</h1>\n" + FOOTER.format(base="0000000"))
	base = commit(repo, "Add the page (#10)")
	write(repo, PAGE, "<h1>Page</h1>\n" + FOOTER.format(base=base[:8]))
	return base


def stamp(repo, rev="dev"):
	return docstamp.stamp(PAGE, rev, repo=str(repo))


def test_versions_dates_and_pull_requests(repo):
	start(repo)
	commit(repo, "Footer base (#11)", when="2026-12-01T04:37:00+00:00")   # 11:37 PM on 30 November, US Eastern
	text, version, date, pr = stamp(repo)
	assert (version, date, pr) == (6, "30 November 2026", 11)
	assert "<p>Version 6 · updated 30 November 2026 · through pull request 11</p>" in text
	assert "<p>Sources: a few. Times are US Eastern.</p>" in text, "no notes: the page reads as before"
	assert "docstamp" not in text
	assert "\n  <p>Version" in text and "\n\n" not in text, "the base line goes, its indent and newline with it"

	write(repo, "other.py", "x = 1\n")
	commit(repo, "Something else (#12)")
	assert stamp(repo)[1:] == (6, "30 November 2026", 11), "a pull request that doesn't touch the page"

	write(repo, "docs/updates/page/2026-12-01-b.html", "Updated 1 December 2026:\n  the second.\n")
	commit(repo, "A note (#13)", when="2026-12-01T15:00:00-05:00")
	write(repo, "docs/updates/page/2026-11-30-a.html", "Updated 30 November 2026: the first.")
	write(repo, "docs/updates/page/README.md", "not a note")
	commit(repo, "Another note (#14)", when="2026-12-02T09:00:00-05:00")
	text, version, date, pr = stamp(repo)
	assert (version, date, pr) == (8, "2 December 2026", 14)
	assert ("<p>Sources: a few. Updated 30 November 2026: the first. Updated 1 December 2026: the second. "
		"Times are US Eastern.</p>") in text

	write(repo, PAGE, open(os.path.join(repo, PAGE), encoding="utf-8").read() + "<p>more</p>\n")
	commit(repo, "pushed straight to dev, no pull request", when="2026-12-03T09:00:00-05:00")
	assert stamp(repo)[1:] == (9, "3 December 2026", 14), "counts, and names the newest pull request before it"


def test_a_merge_commit_counts_once(repo):
	start(repo)
	commit(repo, "Footer base (#11)")
	g(repo, "checkout", "-q", "-b", "side")
	for i in range(3):
		write(repo, PAGE, open(os.path.join(repo, PAGE), encoding="utf-8").read() + f"<p>{i}</p>\n")
		commit(repo, f"work {i}")
	g(repo, "checkout", "-q", "dev")
	g(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #15 from someone/side", "side")
	_, version, _, pr = stamp(repo)
	assert (version, pr) == (7, 15), "three commits on the side branch, one version"


def test_two_pull_requests_with_notes_merge_cleanly(repo):
	"""The point of it all: two branches that each add a note, the footer untouched, don't conflict."""
	start(repo)
	commit(repo, "Footer base (#11)")
	for name in ("a", "b"):
		g(repo, "checkout", "-q", "-b", name, "dev")
		write(repo, f"docs/updates/page/2026-12-01-{name}.html", f"Note {name}.")
		commit(repo, f"note {name}")
	g(repo, "checkout", "-q", "dev")
	g(repo, "merge", "-q", "--squash", "a")
	commit(repo, "Note a (#16)")
	g(repo, "merge", "-q", "--squash", "b")   # raises on a conflict
	commit(repo, "Note b (#17)")
	text, version, _, pr = stamp(repo)
	assert (version, pr) == (8, 17) and "Sources: a few. Note a. Note b. Times" in text


def test_errors(repo):
	base = start(repo)
	commit(repo, "Footer base (#11)")
	write(repo, PAGE, "<h1>Page</h1>\n" + FOOTER.format(base=base[:8]).replace("<!--docstamp:updates-->", ""))
	write(repo, "docs/updates/page/2026-12-01-a.html", "a note")
	commit(repo, "No place for notes (#12)")
	with pytest.raises(docstamp.StampError, match="no <!--docstamp:updates-->"):
		stamp(repo)
	write(repo, PAGE, "<h1>Page</h1>\n" + FOOTER.format(base="1234567"))
	commit(repo, "A base that isn't there (#13)")
	with pytest.raises(docstamp.StampError, match="isn't in dev's history"):
		stamp(repo)


@pytest.mark.parametrize("text, message", [
	(FOOTER.format(base="abcdef0").replace("<!--docstamp:pr-->", ""), "pr--> 0 times"),
	(FOOTER.format(base="abcdef0") + "<!--docstamp:date-->", "date--> 2 times"),
	(FOOTER.format(base="abcdef0").replace("  <!--docstamp:base", "  <!--docstamp:bse"), "0 '<!--docstamp:base"),
	(FOOTER.format(base="abcdef0") + "<!--docstamp:verison-->", "unknown docstamp tokens"),
])
def test_check(text, message):
	with pytest.raises(docstamp.StampError, match=message):
		docstamp.check(text)


@pytest.mark.parametrize("utc, eastern", [
	("2026-03-08T06:59:00+00:00", "2026-03-08 01:59"),   # EST, a minute before the change
	("2026-03-08T07:00:00+00:00", "2026-03-08 03:00"),   # EDT from 2 AM
	("2026-11-01T05:59:00+00:00", "2026-11-01 01:59"),   # EDT
	("2026-11-01T06:00:00+00:00", "2026-11-01 01:00"),   # EST from 2 AM EDT
	("2026-12-01T04:37:14+00:00", "2026-11-30 23:37"),
	("2026-11-30T23:37:14-05:00", "2026-11-30 23:37"),
])
def test_eastern(utc, eastern):
	assert docstamp.eastern(datetime.datetime.fromisoformat(utc)).strftime("%Y-%m-%d %H:%M") == eastern


def test_published_pages_have_their_tokens():
	"""Every page CLAUDE.md lists as published, and nothing else in docs/ carries a base line."""
	claude = open(os.path.join(REPO, "CLAUDE.md"), encoding="utf-8").read()
	pages = sorted(p for p in glob.glob(os.path.join(REPO, "docs", "*.html"))
		if f"`docs/{os.path.basename(p)}`" in claude)
	assert len(pages) == 2, pages
	for p in pages:
		docstamp.check(open(p, encoding="utf-8").read(), p)
	for p in glob.glob(os.path.join(REPO, "docs", "updates", "*")):
		if os.path.isdir(p):
			assert os.path.join(REPO, "docs", os.path.basename(p) + ".html") in pages, f"notes for no page: {p}"
