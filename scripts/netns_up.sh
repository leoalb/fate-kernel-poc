#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
# Two network namespaces joined by a veth pair; the sender-side egress is a
# DCTCP-style ECN bottleneck (htb rate limit + RED with ECN marking), the same
# shape as mininet/fadctcp_dumbbell.py:configure_bottleneck_qdisc().
#   fate-snd 10.77.0.1  --vs ==== vr--  10.77.0.2 fate-rcv
# Env: RATE (default 1gbit), K (marking threshold in packets, default 20),
#      RTT_MS (extra one-way delay on the receiver side, default 0),
#      LOSS (random loss on the forward path, netem syntax e.g. 0.1%, default none).
set -eu
RATE=${RATE:-1gbit}
K=${K:-20}
RTT_MS=${RTT_MS:-0}

"$(dirname "$0")/netns_down.sh" 2>/dev/null || true
ip netns add fate-snd
ip netns add fate-rcv
ip link add vs type veth peer name vr
ip link set vs netns fate-snd
ip link set vr netns fate-rcv
ip -n fate-snd addr add 10.77.0.1/24 dev vs
ip -n fate-rcv addr add 10.77.0.2/24 dev vr
for ns in fate-snd fate-rcv; do
	ip -n $ns link set lo up
	ip netns exec $ns sysctl -qw net.ipv4.tcp_ecn=1
done
ip -n fate-snd link set vs up
ip -n fate-rcv link set vr up

MIN=$((K * 1000)); MAX=$((2 * MIN)); BURST=$((K > 20 ? K : 20))
LOSS=${LOSS:-}
if [ -n "$LOSS" ]; then
	# netem (random loss) first, the htb + RED bottleneck as its child
	ip netns exec fate-snd tc qdisc add dev vs root handle 1: netem loss "$LOSS"
	ip netns exec fate-snd tc qdisc add dev vs parent 1:1 handle 2: htb default 10 r2q 1000
	HTB=2:
else
	ip netns exec fate-snd tc qdisc add dev vs root handle 1: htb default 10 r2q 1000
	HTB=1:
fi
ip netns exec fate-snd tc class add dev vs parent ${HTB} classid ${HTB}10 htb rate "$RATE" ceil "$RATE"
ip netns exec fate-snd tc qdisc add dev vs parent ${HTB}10 handle 10: red limit 4194304 \
	min $MIN max $MAX avpkt 1000 burst $BURST bandwidth "$RATE" ecn
if [ "$RTT_MS" != "0" ]; then
	ip netns exec fate-rcv tc qdisc add dev vr root netem delay "${RTT_MS}ms"
fi
echo "netns up: bottleneck $RATE, ECN threshold K=$K packets${LOSS:+, forward-path loss $LOSS}"
