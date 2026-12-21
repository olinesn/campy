#!/bin/bash
# Re-test the Quickstart (docs/quickstart.md) as a newcomer would, on Linux or a Mac: a new Miniforge and an empty home
# folder in a scratch folder, then steps 1 to 5 with the page's own commands for one platform's bullet. Nothing of
# the computer's own is read or written: not its conda, its ~/.campy, its pip cache or its campy checkout.
#
#   tools/quickstart_retest/run.sh --platform linux-amd --scratch /path/to/empty/folder [--page docs/quickstart.md]
#
# --platform   linux-amd or linux-nvidia (the page's "No GPU" bullet points to linux-nvidia's line), or mac
#              (Apple silicon: the page's Mac line, Miniforge's MacOSX-arm64 installer)
# --scratch    a folder of its own; made if missing. It ends up large (31 GB with the AMD line):
#              delete it afterwards. Logs go to <scratch>/logs, one file per step, and <scratch>/steps.txt
#              has one line per step: its name, exit code and seconds.
# --page       the page to take the commands from; default: docs/quickstart.md beside this script
# --no-numba   leave out the optional `pip install numba`
#
# On a computer shared for timing tests, run it under that computer's lock: set QS_GUARD to a script that takes the
# lock and runs this one under it when sourced (rig-lock's rig_guard.sh does: docs/development.md, "Timing tests on
# a shared machine"). Every step has a hang limit and is stopped past it.
set -u
if [ -n "${QS_GUARD:-}" ]; then . "$QS_GUARD" "$@"; fi

HERE=$(cd "$(dirname "$0")" && pwd)
PLATFORM= SCRATCH= PAGE="$HERE/../../docs/quickstart.md" NUMBA=1
while [ $# -gt 0 ]; do
	case $1 in
		--platform) PLATFORM=$2; shift 2 ;;
		--scratch) SCRATCH=$2; shift 2 ;;
		--page) PAGE=$2; shift 2 ;;
		--no-numba) NUMBA=0; shift ;;
		*) echo "unknown argument $1" >&2; exit 2 ;;
	esac
done
case $PLATFORM in
	linux-amd|linux-nvidia) [ "$(uname -s)" = Linux ] || { echo "--platform $PLATFORM runs on Linux" >&2; exit 2; } ;;
	mac) [ "$(uname -s)" = Darwin ] || { echo "--platform mac runs on a Mac" >&2; exit 2; } ;;
	*) echo "--platform linux-amd, linux-nvidia or mac" >&2; exit 2 ;;
esac
[ -n "$SCRATCH" ] || { echo "--scratch <folder> is needed" >&2; exit 2; }
mkdir -p "$SCRATCH" && SCRATCH=$(cd "$SCRATCH" && pwd)
PAGE=$(cd "$(dirname "$PAGE")" && pwd)/$(basename "$PAGE")

# The page's commands, read before HOME changes (system python3: no conda exists yet)
CMDS="$SCRATCH/commands.json"
python3 "$HERE/quickstart_commands.py" "$PAGE" --platform "$PLATFORM" > "$CMDS" || exit 2
block() { python3 -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))[sys.argv[2]]))' "$CMDS" "$1"; }

L=$SCRATCH/logs STEPS=$SCRATCH/steps.txt
mkdir -p "$L" "$SCRATCH/home"
: > "$STEPS"
export HOME=$SCRATCH/home
unset PYTHONPATH CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL VIRTUAL_ENV
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin   # /sbin: Miniforge's Mac installer runs md5
# macOS has no timeout(1): the same, from perl, which it has (a step stopped past its limit exits 142, not 124)
if ! command -v timeout > /dev/null; then
	timeout() { local s=$1; shift; perl -e 'alarm shift; exec @ARGV or exit 127' "$s" "$@"; }
fi
# What a newcomer answers by hand: conda's "Proceed ([y]/n)?", pip's prompts
export CONDA_ALWAYS_YES=true PIP_NO_INPUT=1
cd "$HOME"
T0=$(date +%s)

# run <name> <hang limit, s> <block>: each line of the page's block in this shell (so `cd` and `conda activate`
# carry on to the next line, as in a terminal), the whole block stopped past its limit
run() {
	local name=$1 limit=$2 t=$(date +%s) rc=0
	echo "=== $(date '+%F %T') $name"
	while IFS= read -r line; do
		echo "\$ $line" >> "$L/$name.log"
		timeout_left=$(( limit - ($(date +%s) - t) ))
		if [ $timeout_left -le 0 ]; then rc=124; break; fi
		case $line in
			"conda "*|"cd "*) eval "$line" < /dev/null >> "$L/$name.log" 2>&1 || { rc=$?; break; } ;;
			*) eval "timeout $timeout_left $line" < /dev/null >> "$L/$name.log" 2>&1 || { rc=$?; break; } ;;
		esac
	done < <(block "$3")
	echo "$name $rc $(( $(date +%s) - t ))" >> "$STEPS"
	echo "    exit $rc after $(( $(date +%s) - t )) s"
	return $rc
}

# --- Before step 1: Miniforge (the page links to conda-forge.org/download) -----------------------
t=$(date +%s)
OS=$(uname -s); [ "$OS" = Darwin ] && OS=MacOSX
{ curl -fsSL -o Miniforge3.sh "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-$OS-$(uname -m).sh" \
	&& bash Miniforge3.sh -b -p "$HOME/miniforge3"; } > "$L/0-miniforge.log" 2>&1 || { echo "Miniforge failed: $L/0-miniforge.log"; exit 10; }
rm -f Miniforge3.sh
eval "$("$HOME/miniforge3/bin/conda" shell.bash hook)"
echo "0-miniforge 0 $(( $(date +%s) - t ))" >> "$STEPS"

# --- Step 1 ----------------------------------------------------------------------------------------
run 1a-recording-env 1800 recording_env || exit 11
# "Open a new terminal. It starts in your home folder": the tracking block's first line is cd campy
conda deactivate; cd "$HOME" || exit 12
run 1b-tracking-env 900 tracking_env || exit 12
run 1c-pytorch 3600 torch || exit 13
if [ $NUMBA = 1 ]; then run 1d-numba 900 numba || exit 14; fi
run 1e-campy-nodeps 900 campy_nodeps || exit 15
run 1f-check 300 check || exit 16
cat "$L/1f-check.log"

# --- Step 2: "From the folder that holds your campy folder (not inside it: cd .. first)" ------------
cd ..
run 2-data 900 data || exit 20
QS=$(pwd)

# --- Step 3: campy-live, in the tracking environment, left waiting ------------------------------
# The page's terminals: campy-live in this one (campy-live active), campy-acquire in the other (campy active)
echo "=== $(date '+%F %T') 3-campy-live"
t=$(date +%s)
( eval "$(block live)" ) < /dev/null > "$L/3-campy-live.log" 2>&1 &
LIVE=$!
ready=0
for _ in $(seq 1 600); do   # hang limit: 10 minutes for the model to load, warm up and compile
	grep -q "Waiting for the live feed" "$L/3-campy-live.log" && { ready=1; break; }
	kill -0 $LIVE 2>/dev/null || break
	sleep 1
done
echo "3-campy-live-ready $((1 - ready)) $(( $(date +%s) - t ))" >> "$STEPS"
[ $ready = 1 ] || { kill $LIVE 2>/dev/null; tail -20 "$L/3-campy-live.log"; exit 30; }

# --- Step 4: campy-acquire, in the recording environment ----------------------------------------
conda activate campy
run 4-acquire 600 acquire; rc=$?
t=$(date +%s)
for _ in $(seq 1 180); do kill -0 $LIVE 2>/dev/null || break; sleep 1; done
if kill -0 $LIVE 2>/dev/null; then
	echo "campy-live still running 3 minutes after the recording ended: stopped as hung" >> "$L/3-campy-live.log"
	kill -INT $LIVE; sleep 10; kill $LIVE 2>/dev/null
fi
wait $LIVE; echo "4-campy-live-end $? $(( $(date +%s) - t ))" >> "$STEPS"
[ $rc = 0 ] || exit 40

# --- Step 5: the export, with the names the two programs printed ---------------------------------
REC=$(sed -n 's/^Recording into .*\/\([^/]*\)$/\1/p' "$L/4-acquire.log" | tail -1)
LOG=$(sed -n 's/.*Logging to \(campy-live_[^ ]*\.npy\)\..*/\1/p' "$L/3-campy-live.log" | tail -1)
[ -n "$REC" ] && [ -n "$LOG" ] || { echo "no 'Recording into' or 'Logging to' line"; exit 50; }
conda activate campy-live
echo "campy-live-export $REC --log $LOG" > "$SCRATCH/export.txt"
python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); c["export"]=[sys.argv[2]]; json.dump(c,open(sys.argv[1],"w"))' \
	"$CMDS" "campy-live-export $REC --log $LOG"
run 5-export 300 export || exit 50

echo "=== done in $(( $(date +%s) - T0 )) s; recording: $QS/$REC"
echo "$QS/$REC" > "$SCRATCH/recording.txt"
grep -h "Done, the recording ended" "$L/3-campy-live.log"
cat "$STEPS"
