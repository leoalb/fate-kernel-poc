#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
#
# Loaded Mininet comparison: DCTCP, FA-DCTCP, OASIS, FATE on identical flow
# plans, 10 seeds, ~64 % offered load on a 50 Mbit bottleneck (mininet/configs/loaded.yml).
#
#   make && make -C predictor && sudo scripts/mininet_loaded.sh      (~35 min)
#
# 1. pilot (15 s DCTCP + FATE): aborts early if the CC check fails, flows do not complete,
#    or the bottleneck queue never builds (then the run could not separate protocols);
# 2. the batch (seed-major, one failed run does not stop the others);
# 3. per-run sanity gate, paired comparison against DCTCP, and the standard batch plots.
# Env: OUT (default results/mininet-loaded-<ts>), BATCH (default mininet/configs/loaded-batch.yml),
#      MIN_QUEUE (pilot gate, packets, default 10), SKIP_PILOT=1.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
OUT=${OUT:-$ROOT/results/mininet-loaded-$(date +%Y%m%d-%H%M%S)}
BATCH=${BATCH:-mininet/configs/loaded-batch.yml}
MIN_QUEUE=${MIN_QUEUE:-10}
mkdir -p "$OUT"
exec > >(tee -a "$OUT/run.log") 2>&1

systemctl is-active --quiet openvswitch-switch || { echo "openvswitch-switch not running"; exit 1; }
for m in tcp_fadctcp tcp_oasis tcp_fate; do
	lsmod | grep -q "^$m " || insmod "$ROOT/net/ipv4/$m.ko" || { echo "insmod $m failed (rebuild with make?)"; exit 1; }
done
modprobe tcp_dctcp

cleanup() {
	mn -c >/dev/null 2>&1
	for i in $(seq 1 20); do
		for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
		lsmod | grep -qE "^tcp_(fate|oasis|fadctcp|dctcp) " || break
		sleep 1
	done
	lsmod | grep -qE "^tcp_(fate|oasis|fadctcp|dctcp) " && \
		echo "note: CC modules stay loaded (leaked references from earlier failed default-CC sysctls; harmless, cleared by reboot)"
	[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": "$ROOT/results" 2>/dev/null
}
trap cleanup EXIT

echo "kernel $(uname -r); output $OUT"

if [ -z "${SKIP_PILOT:-}" ]; then
	echo; echo "=================== pilot (15 s) ==================="
	python3 - "$ROOT/mininet/configs/loaded.yml" "$OUT/pilot.yml" <<'PY'
import sys, re
s = open(sys.argv[1]).read()
s = re.sub(r"^duration:.*$", "duration: 15.0", s, flags=re.M)
s = re.sub(r"^short_flows:.*$", "short_flows: 300", s, flags=re.M)
s = re.sub(r"^long_flows:.*$", "long_flows: 6", s, flags=re.M)
open(sys.argv[2], "w").write(s)
PY
	pilot_fail=0
	for proto in DCTCP FATE; do
		mn -c >/dev/null 2>&1
		# keys in the config override the command line, so write one config per protocol
		sed -e "s/^protocol:.*/protocol: $proto/" -e "s|^output_dir:.*|output_dir: $OUT/pilot/$proto|" \
			"$OUT/pilot.yml" > "$OUT/pilot-$proto.yml"
		python3 mininet/fadctcp_dumbbell.py --config "$OUT/pilot-$proto.yml" > "$OUT/pilot-$proto.log" 2>&1
		planned=$(grep -o 'Planned flows: [0-9]*' "$OUT/pilot-$proto.log" | grep -o '[0-9]*$')
		if [ -f "$OUT/pilot/$proto/metrics.json" ]; then
			python3 analysis/check_mininet_run.py "$OUT/pilot/$proto" --min-queue "$MIN_QUEUE" --planned "${planned:-0}" || pilot_fail=1
		else
			echo "!! pilot $proto produced no metrics.json:"; tail -n 20 "$OUT/pilot-$proto.log"; pilot_fail=1
		fi
	done
	if [ $pilot_fail = 1 ]; then
		echo; echo "PILOT FAILED: not starting the batch. See $OUT/pilot-*.log."
		echo "If only 'queue never built' failed, raise the load (short_flows/long_flows or a lower link_speed in mininet/configs/loaded.yml)."
		exit 1
	fi
	echo "pilot OK"
fi

echo; echo "=================== batch ==================="
python3 mininet/batch_experiment.py --batch-config "$BATCH" --output-root "$OUT/batch"
RUN=$(ls -d "$OUT"/batch/*/ 2>/dev/null | head -1)
RUN=${RUN%/}
[ -n "$RUN" ] || { echo "no batch output"; exit 1; }

echo; echo "=================== per-run sanity gate ==================="
bad=0
for d in "$RUN"/protocol=*/seed=*; do
	if [ -f "$d/metrics.json" ]; then
		printf "%-34s " "${d#$RUN/}"
		python3 analysis/check_mininet_run.py "$d" --min-queue 1 || bad=$((bad+1))
	else
		echo "${d#$RUN/}: NO RESULT"; bad=$((bad+1))
	fi
done
echo "runs with problems: $bad"

echo; echo "=================== paired comparison vs DCTCP ==================="
python3 analysis/compare_mininet_paired.py "$RUN" | tee "$RUN/paired_comparison.md"
echo; echo "=================== paired comparison vs FA-DCTCP (prediction vs reactive classification) ==================="
python3 analysis/compare_mininet_paired.py "$RUN" --baseline FA-DCTCP | tee "$RUN/paired_comparison_vs_fadctcp.md"
python3 analysis/analyze_mininet_batch.py "$RUN" --error-bars ci > "$RUN/analysis.log" 2>&1 || echo "(plot analysis failed, see $RUN/analysis.log)"
echo; echo "results in $RUN"
