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
# dpkg, not apt: it installs these files and never looks at a server. A package the runner has already, as new or newer, is
# left alone (-E, -G); one whose dependencies are neither here nor on the runner makes it fail
install() { sudo dpkg -E -G -i "$folder"/*.deb > /dev/null; }

if saved; then
	if install; then echo "apt_install: from the saved copies, nothing downloaded"; exit 0; fi
	echo "apt_install: the saved copies don't install here any more: downloading"
	# dpkg unpacks them all before it finds that a dependency is missing, and leaves them so. apt then refuses whatever it is
	# asked for ("Unmet dependencies"), so those go first
	half=$(dpkg-query -W -f '${db:Status-Status} ${binary:Package}\n' |
		awk '$1 != "installed" && $1 != "config-files" && $1 != "not-installed" { print $2 }')
	# shellcheck disable=SC2086 (several names)
	[ -z "$half" ] || sudo dpkg --purge --force-depends $half > /dev/null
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
