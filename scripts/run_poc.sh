#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
#
# FATE proof-of-concept runner: kernel self-tests + overhead measurements.
# Run as root after building:   make && make -C predictor && sudo scripts/run_poc.sh
#
# Everything happens in two private network namespaces (scripts/netns_up.sh);
# the only host-wide changes are loading tcp_{fadctcp,oasis,fate}.ko and
# tcp_dctcp, which are unloaded again unless KEEP_MODULES=1.
#
# Env: OUT (result dir), CONN_N (connections per connbench run, 20000),
#      REPS (repetitions, 3), BULK_S (seconds per bulk run, 10),
#      RATE/K (bottleneck, 1gbit / 20 packets), CPU_SND/CPU_RCV (pinning).
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }

TS=$(date +%Y%m%d-%H%M%S)
OUT=${OUT:-$ROOT/results/poc-$TS}
CONN_N=${CONN_N:-20000}
REPS=${REPS:-3}
BULK_S=${BULK_S:-10}
CPU_SND=${CPU_SND:-2}
CPU_RCV=${CPU_RCV:-3}
TOOL=$ROOT/predictor/build/fate_tool
ROWS=$ROOT/predictor/data/rows_test.f32
[ -f "$ROWS" ] || ROWS=$ROOT/predictor/data/rows_sample.f32
PORT=5201
mkdir -p "$OUT"
LOG=$OUT/run.log
exec > >(tee -a "$LOG") 2>&1

snd() { ip netns exec fate-snd taskset -c "$CPU_SND" "$@"; }
rcv() { ip netns exec fate-rcv taskset -c "$CPU_RCV" "$@"; }

cleanup() {
	"$ROOT/scripts/netns_down.sh"
	if [ -z "${KEEP_MODULES:-}" ]; then
		for i in $(seq 1 30); do
			for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
			lsmod | grep -qE "^tcp_(fate|oasis|fadctcp|dctcp) " || break
			sleep 1
		done
		lsmod | grep -E "^tcp_(fate|oasis|fadctcp|dctcp) " && echo "WARNING: modules still in use (open sockets, or a leaked module reference from a failed default-CC sysctl in a netns); reboot to unload" >&2
	fi
	[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": "$ROOT/results" 2>/dev/null
}
trap cleanup EXIT

section() { echo; echo "=================== $* ==================="; }
# SECTIONS="3 4a 4b" runs only those sections (1 selftest, 2 connect, 3 init probe,
# 4a bulk, 4b callbacks, 5 memory); default: all. Modules/netns are always set up.
want() { [ -z "${SECTIONS:-}" ] || [[ " $SECTIONS " == *" $1 "* ]]; }

section "environment"
{
	uname -a
	grep -m1 "model name" /proc/cpuinfo
	echo "cpu governor: $(cat /sys/devices/system/cpu/cpu${CPU_SND}/cpufreq/scaling_governor 2>/dev/null)"
	echo "nproc: $(nproc)   snd cpu $CPU_SND  rcv cpu $CPU_RCV"
	echo "git: $(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null) $(git -C "$ROOT" status --short | wc -l) dirty files"
	echo "rows file: $ROWS"
} | tee "$OUT/env.txt"

section "load modules"
for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
dmesg -C 2>/dev/null
for m in tcp_fadctcp tcp_oasis tcp_fate; do
	insmod "$ROOT/net/ipv4/$m.ko" || { echo "insmod $m failed"; dmesg | tail -5; exit 1; }
done
modprobe tcp_dctcp || echo "warning: tcp_dctcp unavailable, DCTCP baseline skipped"
dmesg | grep -i "tcp_fate" | tee "$OUT/dmesg_load.txt"
sysctl net.ipv4.tcp_available_congestion_control

section "network namespaces"
"$ROOT/scripts/netns_up.sh"
# The receiver's CC is set on the listener (accepted sockets inherit it). It must
# match the sender: since 7.0 a TCP_CONG_NEEDS_ECN sender puts ECT(1) on its SYN,
# and a listener whose CC does not need ECN then refuses to negotiate ECN, so
# the sender (correctly) falls back to Reno and the module under test never runs.
SRV_CC=""
start_server() {
	local cc=${1:-cubic} p
	if [ "$SRV_CC" = "$cc" ] && ip netns exec fate-rcv ss -ltn 2>/dev/null | grep -q ":$PORT "; then
		return 0
	fi
	for p in $(ip netns pids fate-rcv 2>/dev/null); do kill "$p" 2>/dev/null; done
	sleep 0.3
	rcv "$TOOL" server $PORT "$cc" &
	sleep 0.5
	SRV_CC=$cc
}

# ------------------------------------------------------------------ 1. tests
if want 1; then
section "1. FATE class hand-off self-test"
T=/sys/module/tcp_fate/parameters
fails=0
start_server fate
echo "--- default_class=0 (long), mark_mask=0x3"
snd "$TOOL" classtest 10.77.0.2 $PORT 0 | tee "$OUT/selftest_default_long.txt"; [ "${PIPESTATUS[0]}" = 0 ] || fails=$((fails+1))
echo 1 > $T/default_class
echo "--- default_class=1 (short)"
snd "$TOOL" classtest 10.77.0.2 $PORT 1 | tee "$OUT/selftest_default_short.txt"; [ "${PIPESTATUS[0]}" = 0 ] || fails=$((fails+1))
echo 0 > $T/default_class
echo "--- reactive demotion (short_flow_thresh=100 segments, 50 MB per flow)"
echo 100 > $T/short_flow_thresh
snd "$TOOL" demotest 10.77.0.2 $PORT 50 | tee "$OUT/selftest_demotion.txt"; [ "${PIPESTATUS[0]}" = 0 ] || fails=$((fails+1))
echo 1000 > $T/short_flow_thresh
echo "SELFTEST_FAILURES=$fails" | tee "$OUT/selftest_result.txt"

# ---------------------------------------------------------- 2. connect cost
fi
if want 2; then
section "2. connect() / flow-setup cost ($CONN_N connections x $REPS reps, interleaved)"
variants=("cubic none" "fadctcp none" "oasis none" "fate none" "fate mark" "fate predict")
for rep in $(seq 1 "$REPS"); do
	for v in "${variants[@]}"; do
		set -- $v
		cc=$1; mode=$2
		echo "### rep=$rep cc=$cc mode=$mode"
		start_server "$cc"
		snd "$TOOL" connbench 10.77.0.2 $PORT "$CONN_N" "$mode" "$cc" "$ROWS" | tee -a "$OUT/connbench_${cc}_${mode}.txt"
	done
done

# --------------------------------------------- 3. in-kernel init() cost (probe)
fi
if want 3; then
section "3. congestion-control init() latency (kprobe, relative numbers only)"
if command -v bpftrace >/dev/null; then
	for pair in "tcp_fadctcp fadctcp" "tcp_oasis oasis" "tcp_fate fate"; do
		set -- $pair; mod=$1; cc=$2
		bpftrace -e "
kprobe:${cc}_init { @s[tid] = nsecs; }
kretprobe:${cc}_init /@s[tid]/ { @init_ns = stats(nsecs - @s[tid]); delete(@s[tid]); }
END { clear(@s); }" > "$OUT/init_probe_$cc.txt" 2>&1 &
		BT=$!
		start_server "$cc"
		sleep 2
		snd "$TOOL" connbench 10.77.0.2 $PORT 20000 mark "$cc" > /dev/null
		kill -INT $BT; wait $BT 2>/dev/null
		echo "$cc: $(grep -h '@init_ns' "$OUT/init_probe_$cc.txt")"
	done
else
	echo "bpftrace not found, skipped"
fi

# ------------------------------------------------------- 4. CC fast-path cost
fi
if want 4a; then
section "4a. bulk transfer: throughput and kernel CPU per GB (no probes)"
cpu_ticks() { awk '/^cpu /{print $4+$6+$7+$8}' /proc/stat; }   # system+irq+softirq+steal
declare -A FASTPATH_VARIANTS=(
	[dctcp]="dctcp 0" [fadctcp]="fadctcp 0" [oasis]="oasis 0"
	[fate-long]="fate 1" [fate-short]="fate 2" )
ORDER=(dctcp fadctcp oasis fate-long fate-short)
: > "$OUT/bulk.csv"
echo "rep,variant,mbps,bytes,retrans,sys_ticks,sys_ticks_per_GB" >> "$OUT/bulk.csv"
for rep in $(seq 1 "$REPS"); do
	for name in "${ORDER[@]}"; do
		set -- ${FASTPATH_VARIANTS[$name]}
		cc=$1; cls=$2
		grep -q "$cc" /proc/sys/net/ipv4/tcp_available_congestion_control || { echo "skip $name"; continue; }
		sleep 1
		start_server "$cc"
		t0=$(cpu_ticks)
		res=$(snd "$TOOL" bulk 10.77.0.2 $PORT "$BULK_S" "$cc" "$cls")
		t1=$(cpu_ticks)
		echo "rep=$rep $name: $res"
		mbps=$(sed -n 's/.*mbps=\([0-9.]*\).*/\1/p' <<<"$res")
		bytes=$(sed -n 's/.*bytes=\([0-9]*\).*/\1/p' <<<"$res")
		rt=$(sed -n 's/.*retrans=\([0-9]*\).*/\1/p' <<<"$res")
		ticks=$((t1 - t0))
		per_gb=$(awk -v t="$ticks" -v b="$bytes" 'BEGIN{ if (b>0) printf "%.2f", t/(b/1e9); else print "nan"}')
		echo "$rep,$name,$mbps,$bytes,$rt,$ticks,$per_gb" >> "$OUT/bulk.csv"
	done
done

fi
if want 4b; then
section "4b. per-callback latency under load (kprobe+kretprobe; compare ratios, not absolutes)"
if command -v bpftrace >/dev/null; then
	declare -A CB=(
		[dctcp]="tcp_dctcp dctcp_update_alpha dctcp_ssthresh dctcp_cwnd_event dctcp_state"
		[fadctcp]="tcp_fadctcp fadctcp_update_alpha fadctcp_ssthresh fadctcp_cwnd_event fadctcp_state"
		[oasis]="tcp_oasis oasis_update_alpha oasis_ssthresh oasis_cwnd_event oasis_state"
		[fate]="tcp_fate fate_update_alpha fate_ssthresh fate_cwnd_event fate_state" )
	for name in dctcp fadctcp oasis fate; do
		set -- ${CB[$name]}; mod=$1; shift
		prog=""
		for fn in "$@"; do
			prog+="kprobe:$fn { @st_$fn[tid] = nsecs; }
kretprobe:$fn /@st_$fn[tid]/ { @$fn = stats(nsecs - @st_$fn[tid]); delete(@st_$fn[tid]); }
"
		done
		prog+="END { "; for fn in "$@"; do prog+="clear(@st_$fn); "; done; prog+="}"
		bpftrace -e "$prog" > "$OUT/callbacks_$name.txt" 2>&1 &
		BT=$!
		cls=0; [ "$name" = fate ] && cls=2
		cc=$name
		start_server "$cc"
		sleep 3
		snd "$TOOL" bulk 10.77.0.2 $PORT "$BULK_S" "$cc" "$cls" | tee "$OUT/callbacks_${name}_bulk.txt"
		kill -INT $BT; wait $BT 2>/dev/null
		echo "--- $name callbacks (stats: count, average ns, total ns)"
		grep -E "^@(dctcp|fadctcp|oasis|fate)_" "$OUT/callbacks_$name.txt"
	done
else
	echo "bpftrace not found, skipped"
fi

# ---------------------------------------------------------------- 5. memory
fi
if want 5; then
section "5. memory footprint"
{
	echo "--- kernel modules (bytes on disk / size output)"
	ls -l net/ipv4/tcp_fadctcp.ko net/ipv4/tcp_oasis.ko net/ipv4/tcp_fate.ko
	size net/ipv4/tcp_fadctcp.ko net/ipv4/tcp_oasis.ko net/ipv4/tcp_fate.ko
	echo "--- loaded module core sizes"
	grep -E "^tcp_(fadctcp|oasis|fate) " /proc/modules | awk '{print $1, $2 " bytes"}'
	echo "--- per-socket congestion-control state"
	dmesg | grep "tcp_fate: per-socket"
	echo "--- userspace predictor"
	ls -l predictor/build/libfate.so predictor/build/libfate.a
	size predictor/build/libfate.so
	echo "model nodes: $(grep -o 'FATE_NUM_NODES [0-9]*' predictor/src/fate_model.h)"
} | tee "$OUT/memory.txt"

fi
section "done"
echo "results in $OUT"
