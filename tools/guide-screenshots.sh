#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# tools/guide-screenshots.sh - take the pictures of docs/quickstart.md and docs/user-guide.md again, in the real QGIS
# 4.2 desktop app, and write them into docs/images/.
# Usage: sh tools/guide-screenshots.sh <a new folder for the run's records>
# Dev-only tooling: it needs docker (or podman, CI_ENGINE=podman), the 42 image of ci/legs already pulled
# (sh ci/pull.sh), and the root virtualenv with Pillow (.venv, which tools/make_docs_pdf.py uses too).
# What it does:
#   1. the zip of the committed fiberq/ (git archive HEAD): commit a change to fiberq/ first to see it pictured;
#   2. one container of the 42 image, with no network, as your user, the working tree's tests/ and docs/samples/
#      mounted read only:
#      QGIS starts twice under xvfb-run in one fresh profile, as ci/app-smoke.sh starts it. The install start of
#      tests/app/smoke.py installs the zip with QGIS's own Install from ZIP code; then tests/app/guide_start.py runs
#      the quickstart step by step and takes the pictures (tests/app/guide.py says what and how);
#   3. tools/guide_images.py writes the pictures into docs/images/ (or the folder GUIDE_IMAGES names, for a trial
#      run), only when both starts passed every check.
# The records stay in the folder: install/ and guide/, each with report.json, steps.jsonl, log.jsonl, qgis.out and the
# raw screenshots; guide/project/ holds the quickstart's project and Telecom.gpkg.
# Exit: 0 when the pictures were written; 2 usage or setup; else the exit code of the start that failed (see
# tests/app/runner.py: 1 a check failed, 3 an unexpected window, 4 the deadline, 5 the scenario raised) or of
# tools/guide_images.py.
set -u

repo=$(cd "$(dirname "$0")/.." && pwd -P) || exit 2
out=${1:-}
if [ $# -ne 1 ] || [ -z "$out" ]; then
    echo "usage: sh tools/guide-screenshots.sh <a new folder for the run's records>" >&2
    exit 2
fi
if [ -e "$out" ]; then
    echo "guide-screenshots.sh: $out exists; name a new folder" >&2
    exit 2
fi
engine=${CI_ENGINE:-docker}
if ! command -v "$engine" >/dev/null 2>&1; then
    echo "guide-screenshots.sh: $engine is not on PATH (set CI_ENGINE=podman for podman)" >&2
    exit 2
fi
if [ ! -x "$repo/.venv/bin/python" ]; then
    echo "guide-screenshots.sh: no root virtualenv at $repo/.venv (see tools/make_docs_pdf.py)" >&2
    exit 2
fi
ref=$(awk '$1 == "42" { print $2 }' "$repo/ci/legs")
if [ -z "$ref" ]; then
    echo "guide-screenshots.sh: no 42 line in ci/legs" >&2
    exit 2
fi
if [ -n "$(git -C "$repo" status --porcelain -- fiberq)" ]; then
    echo "guide-screenshots.sh: fiberq/ has changes that are not committed; the pictures show HEAD's fiberq/" >&2
fi

mkdir -p "$out" || exit 2
out=$(cd "$out" && pwd -P) || exit 2
mkdir "$out/install" "$out/guide" || exit 2
if ! git -C "$repo" archive --format=zip -o "$out/fiberq.zip" HEAD fiberq; then
    echo "guide-screenshots.sh: the zip of HEAD's fiberq/ could not be built" >&2
    exit 2
fi
printf 'commit=%s\nimage=%s\n' "$(git -C "$repo" rev-parse HEAD)" "$ref" >"$out/run.txt" || exit 2

# The container's command: each start as ci/app-smoke.sh runs it, with a screen of 2560 x 1440 for the toolbars.
# shellcheck disable=SC2016  # expanded by the container's sh, not here
script='set -u
unset LANG LANGUAGE LC_MESSAGES QGIS_CUSTOM_CONFIG_PATH WAYLAND_DISPLAY DISPLAY
mkdir -p /tmp/home /tmp/profiles
start() {
    HOME=/tmp/home APP_START=$1 APP_OUT=/w/out/$1 APP_ZIP=/w/out/fiberq.zip \
    APP_GOLDEN=/w/tests/initgui_golden.json APP_TESTS=/w/tests APP_DEADLINE_S=$(($3 - 30)) APP_SAMPLES=/w/samples \
    PYQGIS_STARTUP=/w/tests/app/guard.py QT_QPA_PLATFORM=xcb LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
        timeout -k 10 "$3" xvfb-run -a -e "/w/out/$1/xvfb.err" -s "-screen 0 2560x1440x24" \
        qgis --nologo --noversioncheck --lang en_US --profiles-path /tmp/profiles --code "$2" \
        >"/w/out/$1/qgis.out" 2>&1 </dev/null
}
start install /w/tests/app/start.py 300; rc=$?
echo "guide-screenshots.sh: the install start ended with exit $rc"
[ "$rc" = 0 ] || exit "$rc"
start guide /w/tests/app/guide_start.py 600; rc=$?
echo "guide-screenshots.sh: the guide start ended with exit $rc"
exit "$rc"'

pw=''
[ "$engine" = podman ] && pw=--passwd=false
"$engine" run --rm --init --log-driver none --ulimit core=0 --network none --pull=never --platform linux/amd64 \
    --user "$(id -u):$(id -g)" ${pw:+"$pw"} -e HOME=/tmp/home \
    -v "$repo/tests:/w/tests:ro" -v "$repo/docs/samples:/w/samples:ro" -v "$out:/w/out" -w /tmp --entrypoint sh "$ref" -c "$script"
rc=$?
if [ "$rc" != 0 ]; then
    echo "guide-screenshots.sh: no picture written; the records are in $out (exit $rc)" >&2
    exit "$rc"
fi
"$repo/.venv/bin/python" "$repo/tools/guide_images.py" "$out/guide" "${GUIDE_IMAGES:-$repo/docs/images}"
