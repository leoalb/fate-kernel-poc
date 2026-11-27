#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
# One command, one sudo prompt: validate alpha for three module builds, then run
# the full PoC measurements with the CURRENT build (net/ipv4/*.ko).
#   make && make -C predictor && sudo scripts/run_after_fix.sh
# stages/{0,A,B}: 0 = original modules, A = TCP_CONG_NEEDS_ECN only, B = full fix.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
if lsmod | grep -qE "^tcp_(fate|oasis|fadctcp)"; then
	echo "tcp_fate/oasis/fadctcp are already loaded; unload them first (rmmod) or reboot." >&2
	exit 1
fi
STAMP=$(date +%Y%m%d-%H%M%S)
mkdir -p results
REPS=${REPS:-3} SECS=${SECS:-8} scripts/validate_alpha_stages.sh "results/alpha-validation-$STAMP.csv" \
	stage0="$ROOT/stages/0" stageA="$ROOT/stages/A" stageB="$ROOT/stages/B"
scripts/run_poc.sh
[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": results
