#!/bin/sh
# Make the screenshots a failed CI run drew the browser tests' baselines (e2e/screenshots/), to look over and commit.
#
# The Tests workflow's e2e job compares each state of the phone's setup pages with its baseline
# (e2e/screenshots.spec.ts). When one differs or is missing the job fails, draws them all afresh and uploads them in
# its e2e-report artifact, beside the report that shows each difference. Look at the report first; then this replaces
# the baselines with that run's screenshots. Only CI's browser draws them, so a baseline is never made locally.
#
# Usage: scripts/accept_screenshots.sh <run id>    (the number in the failed run's address; needs gh)
set -eu

run="${1:?usage: scripts/accept_screenshots.sh <run id>}"
cd "$(dirname "$0")/.."

downloaded="$(mktemp -d)"
trap 'rm -rf "$downloaded"' EXIT
gh run download "$run" --name e2e-report --dir "$downloaded"
if [ ! -d "$downloaded/screenshots" ]; then
    echo "Run $run's e2e-report has no screenshots." >&2
    exit 1
fi

rm -rf e2e/screenshots
cp -R "$downloaded/screenshots" e2e/screenshots
git status --short e2e/screenshots
