#!/usr/bin/env bash
# Ubuntu packages for a CI job: .github/apt_install.sh <folder> <package>...
#
# From the saved copies in <folder>, when it holds any (tests.yml keeps it with actions/cache), and then nothing is
# downloaded. Otherwise, or when those no longer install, from Ubuntu's servers into <folder>, with a limit on each try: on
# 28 December 2026 Ubuntu's server for GitHub's runners sent about 20 kB/s, and a job reached its 20-minute limit here,
# before any test. A try that hits the limit is made again at Ubuntu's own server, going on from what has already come.
# APT_TRY_S: the limit of each of a try's two steps (the lists, the packages), in seconds; both together took 12 to 47 s in
# 95 of 100 jobs before. So the worst is about 6 minutes, and an error that says why.
# APT_SOURCES: the files that name the servers (for tests/test_ci_apt_install.py).
set -u
folder=$1; shift
limit=${APT_TRY_S:-60}
sources=${APT_SOURCES:-/etc/apt/apt-mirrors.txt /etc/apt/sources.list /etc/apt/sources.list.d/*.sources}
mkdir -p "$folder/partial"

saved() { ls "$folder"/*.deb > /dev/null 2>&1; }
# With every package's file at hand, apt needs neither its lists nor the network (--no-download: it may not try)
install() { sudo apt-get install -y --no-install-recommends --no-download "$folder"/*.deb; }

if saved; then
	if install; then echo "apt_install: from the saved copies, nothing downloaded"; exit 0; fi
	echo "apt_install: the saved copies don't install here any more: downloading"
	rm -f "$folder"/*.deb
fi
for try in 1 2 3; do
	if sudo timeout -k 10 "$limit" apt-get update &&
			sudo timeout -k 10 "$limit" apt-get install -y --no-install-recommends --download-only \
				-o Dir::Cache::archives="$folder" "$@"; then
		# apt leaves them root's; the cache is saved by the runner's own user
		sudo chown -R "$(id -u)" "$folder"; rm -rf "$folder/partial" "$folder/lock"
		if ! saved; then echo "apt_install: nothing to install, $* are there already"; exit 0; fi
		install; exit
	fi
	echo "::warning::apt_install: try $try of $* failed or took over $limit s"
	# From the next try on, Ubuntu's own server instead of the one near GitHub's runners
	# shellcheck disable=SC2086 (the names of several files)
	for f in $sources; do [ -f "$f" ] && sudo sed -i.bak 's/azure\.\(archive\|ports\)/\1/' "$f"; done
done
echo "::error::apt_install: no luck with $* in 3 tries of $limit s each"
exit 1
