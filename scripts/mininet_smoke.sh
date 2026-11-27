#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
#
# Short Mininet run for every protocol, to check the whole chain works before a
# real batch: modules load, Mininet/OVS start, flows complete, the senders really
# ran the requested congestion control with ECN (metrics.json "cc_check"), and
# FATE flows were classified (predicted vs. real class).
#   make && make -C predictor && sudo scripts/mininet_smoke.sh
# Env: OUT (default results/mininet-smoke-<ts>), SEED (42), DURATION (12)
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
OUT=${OUT:-$ROOT/results/mininet-smoke-$(date +%Y%m%d-%H%M%S)}
SEED=${SEED:-42}
DURATION=${DURATION:-12}
mkdir -p "$OUT"
exec > >(tee -a "$OUT/run.log") 2>&1

systemctl is-active --quiet openvswitch-switch || { echo "openvswitch-switch not running"; exit 1; }
for m in tcp_fadctcp tcp_oasis tcp_fate; do
	lsmod | grep -q "^$m " || insmod "$ROOT/net/ipv4/$m.ko" || { echo "insmod $m failed (rebuild with make?)"; exit 1; }
done
modprobe tcp_dctcp

cleanup() {
	mn -c >/dev/null 2>&1
	for i in $(seq 1 30); do
		for m in tcp_fate tcp_oasis tcp_fadctcp tcp_dctcp; do rmmod $m 2>/dev/null; done
		lsmod | grep -qE "^tcp_(fate|oasis|fadctcp|dctcp) " || break
		sleep 1
	done
	lsmod | grep -E "^tcp_(fate|oasis|fadctcp|dctcp) " && echo "WARNING: CC modules still in use" >&2
	[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": "$OUT" "$ROOT/results" 2>/dev/null
}
trap cleanup EXIT

for proto in FA-DCTCP OASIS FATE DCTCP TCP; do
	echo; echo "=================== $proto ==================="
	mn -c >/dev/null 2>&1
	python3 mininet/fadctcp_dumbbell.py --protocol "$proto" --seed "$SEED" --duration "$DURATION" \
		--short-flows 40 --long-flows 4 --output-dir "$OUT/$proto" > "$OUT/$proto.log" 2>&1
	grep -E 'WARNING|Planned flows|ignoring|not set' "$OUT/$proto.log" | cut -c1-200
	if [ -f "$OUT/$proto/metrics.json" ]; then
		echo "ok: $OUT/$proto/metrics.json"
	else
		echo "!! no metrics.json for $proto; last lines of $OUT/$proto.log:"
		tail -n 25 "$OUT/$proto.log"
	fi
done

echo; echo "=================== summary ==================="
python3 - "$OUT" <<'PY'
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
print(f'{"protocol":9} {"short":>5} {"long":>4} {"AFCT short ms":>13} {"AFCT long s":>11} {"cc check (bad flows)":>21}')
for p in ("FA-DCTCP", "OASIS", "FATE", "DCTCP", "TCP"):
    f = out / p / "metrics.json"
    if not f.exists():
        print(f"{p:9} MISSING"); continue
    m = json.load(open(f))
    print(f'{p:9} {m["short_flow_count"]:5d} {m["long_flow_count"]:4d} {m["afct_short_s"]*1e3:13.1f} '
          f'{m["afct_long_s"]:11.2f} {m["cc_check"]["flows_with_other_cc_or_no_ecn"]:21d}')
    if "fate" in m:
        t = m["fate"]
        print(f'          FATE: tagged={t["tagged_flows"]} long->short={t["long_flows_predicted_short"]} '
              f'short->long={t["short_flows_predicted_long"]} mark_failures={t["mark_failures"]} '
              f'predict_us_mean={t["predict_us_mean"]:.1f} kernel={t.get("kernel_counters")}')
PY
echo "results in $OUT"
