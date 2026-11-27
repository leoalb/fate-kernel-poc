#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
#
# GPT replay comparison: DCTCP, FA-DCTCP, OASIS, FATE on replayed windows of the GPT flow trace
# (mininet/configs/gpt-replay.yml): real flow sizes and start times (stretched), each flow classified by
# FATE from its OWN telemetry row. Needs predictor/data/rows_test.f32 and gpt_replay_test.csv.
#
#   make && make -C predictor && sudo scripts/mininet_replay.sh          (~85 min)
#
# 1. pilot (4 trace-seconds = 48 s, DCTCP + FATE): aborts if a flow ran another CC, flows are missing, or the
#    queue never built;  2. the batch (seed-major);  3. per-run gate, per-size-bucket paired comparison.
# Env: OUT, BATCH (default mininet/configs/gpt-replay-batch.yml), MIN_QUEUE (10), SKIP_PILOT=1.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
OUT=${OUT:-$ROOT/results/mininet-replay-$(date +%Y%m%d-%H%M%S)}
BATCH=${BATCH:-mininet/configs/gpt-replay-batch.yml}
MIN_QUEUE=${MIN_QUEUE:-10}
mkdir -p "$OUT"
exec > >(tee -a "$OUT/run.log") 2>&1

for f in predictor/data/rows_test.f32 predictor/data/gpt_replay_test.csv predictor/build/libfate.so; do
	[ -f "$f" ] || { echo "missing $f. Build/generate it:"
		echo "  make -C predictor"
		echo "  python3 predictor/tools/prepare_rows.py --data-root /path/to/GPT --splits test"
		echo "  python3 predictor/tools/make_replay_trace.py --data-root /path/to/GPT"; exit 1; }
done
systemctl is-active --quiet openvswitch-switch || { echo "openvswitch-switch not running"; exit 1; }
for m in tcp_fadctcp tcp_oasis tcp_fate; do
	lsmod | grep -q "^$m " || insmod "$ROOT/net/ipv4/$m.ko" || { echo "insmod $m failed (rebuild with make?)"; exit 1; }
done
modprobe tcp_dctcp
for m in fadctcp oasis fate; do echo "loss_response($m) = $(cat /sys/module/tcp_$m/parameters/loss_response 2>/dev/null)"; done

cleanup() {
	mn -c >/dev/null 2>&1
	for i in $(seq 1 20); do
		for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
		lsmod | grep -qE "^tcp_(fate|oasis|fadctcp|dctcp) " || break
		sleep 1
	done
	[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": "$ROOT/results" 2>/dev/null
}
trap cleanup EXIT
echo "kernel $(uname -r); output $OUT"

if [ -z "${SKIP_PILOT:-}" ]; then
	echo; echo "=================== pilot (4 trace-s = 48 s) ==================="
	pilot_fail=0
	for proto in DCTCP FATE; do
		mn -c >/dev/null 2>&1
		sed -e "s/^protocol:.*/protocol: $proto/" -e "s/^replay_window_s:.*/replay_window_s: 4/" -e "s/^seed:.*/seed: 43/" \
		    -e "s|^output_dir:.*|output_dir: $OUT/pilot/$proto|" mininet/configs/gpt-replay.yml > "$OUT/pilot-$proto.yml"
		python3 mininet/fadctcp_dumbbell.py --config "$OUT/pilot-$proto.yml" > "$OUT/pilot-$proto.log" 2>&1
		planned=$(grep -o 'Planned flows: [0-9]*' "$OUT/pilot-$proto.log" | grep -o '[0-9]*$')
		grep -o 'GPT replay window: .*' "$OUT/pilot-$proto.log" | head -1 | cut -c1-330
		if [ -f "$OUT/pilot/$proto/metrics.json" ]; then
			python3 analysis/check_mininet_run.py "$OUT/pilot/$proto" --min-queue "$MIN_QUEUE" --planned "${planned:-0}" || pilot_fail=1
		else
			echo "!! pilot $proto produced no metrics.json:"; tail -n 20 "$OUT/pilot-$proto.log"; pilot_fail=1
		fi
	done
	if [ $pilot_fail = 1 ]; then
		echo; echo "PILOT FAILED: not starting the batch. See $OUT/pilot-*.log."; exit 1
	fi
	echo "pilot OK"
fi

echo; echo "=================== batch ==================="
python3 mininet/batch_experiment.py --batch-config "$BATCH" --output-root "$OUT/batch"
RUN=$(ls -d "$OUT"/batch/*/ 2>/dev/null | head -1); RUN=${RUN%/}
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

echo; echo "=================== per-size-bucket comparison vs DCTCP ==================="
python3 analysis/compare_replay_paired.py "$RUN" | tee "$RUN/replay_comparison.md"
echo; echo "=================== vs FA-DCTCP ==================="
python3 analysis/compare_replay_paired.py "$RUN" --baseline FA-DCTCP | tee "$RUN/replay_comparison_vs_fadctcp.md" | sed -n '/Paired relative change/,$p'
python3 analysis/analyze_mininet_batch.py "$RUN" --error-bars ci > "$RUN/analysis.log" 2>&1 || echo "(plot analysis failed, see $RUN/analysis.log)"
echo; echo "results in $RUN"
