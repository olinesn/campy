"""
.github/apt_install.sh, which gives CI's Linux jobs their Ubuntu packages: from saved copies without a download, and a
server that sends next to nothing is given up at the limit and another one asked, so that a job can't spend its 20 minutes
there (as one did on 28 December 2026). With stand-ins for sudo, apt-get and dpkg: nothing is installed.
"""

import os, pathlib, shutil, stat, subprocess, sys

import pytest

SCRIPT = pathlib.Path(__file__).parents[1] / ".github" / "apt_install.sh"
pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("timeout"), reason="for CI's Linux jobs")

# apt-get as the script calls it: writes down each call, and does what the test's files in $FAKE say
APT = """#!/usr/bin/env bash
echo "$*" >> "$FAKE/calls"
case " $* " in
*" --download-only "*)
	if grep -q azure "$APT_SOURCES" && [ -f "$FAKE/azure-is-slow" ] || [ -f "$FAKE/all-are-slow" ]; then exec sleep 60; fi
	for a in "$@"; do case "$a" in Dir::Cache::archives=*) touch "${a#*=}/ffmpeg_6.1.deb" "${a#*=}/libx_1.deb" "${a#*=}/lock";; esac; done;;
esac
"""

# dpkg, given the saved copies: fails once when the test says they no longer install
DPKG = """#!/usr/bin/env bash
echo "dpkg $*" >> "$FAKE/calls"
for a in "$@"; do case "$a" in *.deb) [ -f "$a" ] || exit 2;; esac; done
[ ! -f "$FAKE/wont-install" ] || { rm "$FAKE/wont-install"; exit 1; }
"""


@pytest.fixture
def run(tmp_path):
	fake = tmp_path / "bin"
	fake.mkdir()
	for name, text in (("apt-get", APT), ("dpkg", DPKG), ("sudo", '#!/usr/bin/env bash\nexec "$@"\n')):
		(fake / name).write_text(text)
		(fake / name).chmod(stat.S_IRWXU)
	sources = tmp_path / "ubuntu.sources"
	sources.write_text("URIs: http://azure.archive.ubuntu.com/ubuntu/\n")
	folder = tmp_path / "saved"

	def Run(*files):
		for name in files:
			(tmp_path / name).touch()
		(tmp_path / "calls").write_text("")
		p = subprocess.run([str(SCRIPT), str(folder), "ffmpeg"], capture_output=True, text=True, timeout=50, env=dict(os.environ,
			PATH="{}{}{}".format(fake, os.pathsep, os.environ["PATH"]), FAKE=str(tmp_path), APT_SOURCES=str(sources), APT_TRY_S="1"))
		return p, [line.split()[0] + (" download" if "--download-only" in line else "")
			for line in (tmp_path / "calls").read_text().splitlines()]

	Run.folder, Run.sources = folder, sources
	return Run


def test_the_first_run_downloads_and_the_next_one_only_installs(run):
	p, calls = run()
	assert p.returncode == 0 and calls == ["update", "install download", "dpkg"], p.stdout + p.stderr
	# What the cache keeps: the packages, and nothing of apt's own
	assert sorted(os.listdir(run.folder)) == ["ffmpeg_6.1.deb", "libx_1.deb"]
	p, calls = run()
	assert p.returncode == 0 and calls == ["dpkg"] and "nothing downloaded" in p.stdout, p.stdout + p.stderr


def test_a_server_that_sends_next_to_nothing_is_given_up_and_another_asked(run):
	p, calls = run("azure-is-slow")
	assert p.returncode == 0 and calls == ["update", "install download"] * 2 + ["dpkg"], p.stdout + p.stderr
	assert "::warning::" in p.stdout and run.sources.read_text() == "URIs: http://archive.ubuntu.com/ubuntu/\n"


def test_when_every_server_is_slow_it_ends_with_an_error_and_soon(run):
	p, calls = run("all-are-slow")
	assert p.returncode == 1 and calls == ["update", "install download"] * 3 and "::error::" in p.stdout, p.stdout + p.stderr


def test_saved_copies_that_no_longer_install_are_downloaded_again(run):
	run()
	p, calls = run("wont-install")
	assert p.returncode == 0 and calls == ["dpkg", "update", "install download", "dpkg"], p.stdout + p.stderr
