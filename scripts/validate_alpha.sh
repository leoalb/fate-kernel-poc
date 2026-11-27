#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
#
# Does the congestion-control module estimate alpha correctly?
#
# For one set of built modules (directory with tcp_{fadctcp,oasis,fate}.ko) run
# a bulk flow through the ECN bottleneck for stock dctcp and each module, with
# the RECEIVER using the same algorithm, and print per run:
#   - throughput and retransmissions,
#   - alpha (Q10, 1024 = 1.0) sampled every 50 ms, second half of the run,
#   - F_red: fraction of packets the RED qdisc actually CE-marked (ground truth
#     the alpha estimate should track).
# For long flows the FA-DCTCP family uses beta = 1, so it must behave like stock
# dctcp: same alpha distribution, same throughput, ~same retransmissions.
#
#   sudo scripts/validate_alpha.sh <module-dir> <label> [reps] [secs] >> alpha.csv
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DIR=${1:?module dir}; LABEL=${2:?label}; REPS=${3:-3}; SECS=${4:-8}
TOOL=$ROOT/predictor/build/fate_tool
PORT=5201
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }

unload_all() {
	# sockets of the previous run may take a moment to disappear; retry
	local i m left
	for i in $(seq 1 60); do
		for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
		left=$(lsmod | awk '$1 ~ /^tcp_(fate|oasis|fadctcp|dctcp)$/' | wc -l)
		[ "$left" = 0 ] && return 0
		sleep 1
	done
	echo "ERROR: congestion-control modules still loaded (in use):" >&2
	lsmod | grep -E "^tcp_(fate|oasis|fadctcp|dctcp)" >&2
	return 1
}
unload_all || exit 1
for m in tcp_fadctcp tcp_oasis tcp_fate; do insmod "$DIR/$m.ko" || exit 1; done
modprobe tcp_dctcp
"$ROOT/scripts/netns_up.sh" >/dev/null 2>&1
trap '"$ROOT/scripts/netns_down.sh"; unload_all' EXIT

echo "label,cc,rx_cc,rep,mbps,retrans,alpha_mean,alpha_p50,alpha_p90,F_red,cwnd,cc_end,ecn,ecn_seen"
for rep in $(seq 1 "$REPS"); do
	for cc in dctcp fadctcp oasis fate; do
		for rx in same cubic; do
			[ "$rx" = cubic ] && [ "$cc" != dctcp ] && [ "$cc" != fate ] && continue
			rxcc=$cc; [ "$rx" = cubic ] && rxcc=cubic
			# the receiver's CC is set on the listener; accepted sockets inherit it
			pkill -f "fate_tool server" 2>/dev/null; sleep 0.3
			ip netns exec fate-rcv taskset -c 3 "$TOOL" server $PORT "$rxcc" & sleep 0.5
			q0=$(ip netns exec fate-snd tc -s qdisc show dev vs | awk '/qdisc red/{r=1} r&&/Sent/{p=$4} r&&/marked/{m=$2; print p, m; exit}')
			cls=0; [ "$cc" = fate ] && cls=1
			res=$(ip netns exec fate-snd taskset -c 2 "$TOOL" bulk 10.77.0.2 $PORT "$SECS" "$cc" "$cls")
			q1=$(ip netns exec fate-snd tc -s qdisc show dev vs | awk '/qdisc red/{r=1} r&&/Sent/{p=$4} r&&/marked/{m=$2; print p, m; exit}')
			f=$(awk -v a="$q0" -v b="$q1" 'BEGIN{split(a,x," ");split(b,y," "); dp=y[1]-x[1]; dm=y[2]-x[2]; if (dp>0) printf "%.4f", dm/dp; else print "nan"}')
			g() { sed -n "s/.*$1=\([^ ]*\).*/\1/p" <<<"$res"; }
			echo "$LABEL,$cc,$rx,$rep,$(g mbps),$(g retrans),$(g alpha_mean_q10),$(g alpha_p50_q10),$(g alpha_p90_q10),$f,$(g cwnd),$(g cc_end),$(g ecn),$(g ecn_seen)"
		done
	done
done
