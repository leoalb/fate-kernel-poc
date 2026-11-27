#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
#
# Does loss_response behave as documented?  Random loss on the forward path (netem), a bulk
# flow per variant, receiver on the same CC:
#   dctcp            stock Linux DCTCP: halves on loss (reference)
#   <mod> halve      loss_response=1: must look like stock dctcp (throughput, retransmissions)
#   <mod> alpha      loss_response=0: backs off less (alpha is small), so more throughput
# For long flows (beta = 1) the halve variants and dctcp share the same loss response.
#
#   make && make -C predictor && sudo scripts/loss_probe.sh        (~6 min)
# Env: LOSS (netem loss, default 0.05%), SECS (8), REPS (3), RATE (100mbit), RTT_MS (4)
# The window needed for line rate (BDP ~ 33 packets here) must be larger than what a halving
# leaves, otherwise throughput would not depend on the loss response.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
LOSS=${LOSS:-0.05%}; SECS=${SECS:-8}; REPS=${REPS:-3}; RATE=${RATE:-100mbit}; RTT_MS=${RTT_MS:-4}
OUT=${OUT:-$ROOT/results/loss-probe-$(date +%Y%m%d-%H%M%S)}
mkdir -p "$OUT"
TOOL=$ROOT/predictor/build/fate_tool
PORT=5201
exec > >(tee -a "$OUT/run.log") 2>&1

for m in tcp_fadctcp tcp_oasis tcp_fate; do
	lsmod | grep -q "^$m " || insmod "$ROOT/net/ipv4/$m.ko" || { echo "insmod $m failed (rebuild with make?)"; exit 1; }
done
modprobe tcp_dctcp
for m in fadctcp oasis fate; do
	[ -w /sys/module/tcp_$m/parameters/loss_response ] || { echo "tcp_$m has no loss_response parameter: stale module loaded, reboot or rmmod it"; exit 1; }
done
cleanup() {
	"$ROOT/scripts/netns_down.sh"
	for m in fadctcp oasis fate; do echo 0 > /sys/module/tcp_$m/parameters/loss_response 2>/dev/null; done
	for i in $(seq 1 20); do
		for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
		lsmod | grep -qE "^tcp_(fate|oasis|fadctcp|dctcp) " || break; sleep 1
	done
	[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": "$ROOT/results" 2>/dev/null
}
trap cleanup EXIT
LOSS=$LOSS RATE=$RATE RTT_MS=$RTT_MS "$ROOT/scripts/netns_up.sh"

echo "variant,rep,mbps,retrans,cwnd_mean,ssthresh_end,cc_end,ecn" | tee "$OUT/loss.csv"
variants=("dctcp -" "fadctcp 0" "fadctcp 1" "oasis 0" "oasis 1" "fate 0" "fate 1")
for rep in $(seq 1 "$REPS"); do
	for v in "${variants[@]}"; do
		set -- $v; cc=$1; mode=$2
		[ "$mode" != "-" ] && echo "$mode" > /sys/module/tcp_$cc/parameters/loss_response
		for p in $(ip netns pids fate-rcv); do kill "$p" 2>/dev/null; done; sleep 0.3
		ip netns exec fate-rcv taskset -c 3 "$TOOL" server $PORT "$cc" & sleep 0.5
		cls=0; [ "$cc" = fate ] && cls=1
		res=$(ip netns exec fate-snd taskset -c 2 "$TOOL" bulk 10.77.0.2 $PORT "$SECS" "$cc" "$cls")
		g() { sed -n "s/.*[ ]$1=\([^ ]*\).*/\1/p" <<<"$res"; }
		name=$cc; [ "$mode" = 0 ] && name="$cc-alpha"; [ "$mode" = 1 ] && name="$cc-halve"
		echo "$name,$rep,$(g mbps),$(g retrans),$(g cwnd_mean),$(g ssthresh),$(g cc_end),$(g ecn)" | tee -a "$OUT/loss.csv"
	done
done
echo; python3 - "$OUT/loss.csv" <<'PY'
import csv, statistics as st, sys
rows = list(csv.DictReader(open(sys.argv[1])))
print(f'{"variant":15} {"Mbit/s median":>13} {"retrans median":>14} {"mean cwnd (pkts)":>16} {"CC at end":>10}  (n)')
seen = []
for r in rows:
    if r["variant"] not in seen: seen.append(r["variant"])
for v in seen:
    rs = [r for r in rows if r["variant"] == v]
    print(f'{v:15} {st.median(float(r["mbps"]) for r in rs):13.0f} {st.median(float(r["retrans"]) for r in rs):14.0f} {st.median(float(r["cwnd_mean"]) for r in rs):16.1f} {rs[0]["cc_end"]:>10}  ({len(rs)})')
print("\nExpected: *-halve rows close to dctcp (mean cwnd, throughput); *-alpha rows keep a larger window. A CC at end of '*-reno' means ECN was not negotiated.")
PY
echo "results in $OUT"
