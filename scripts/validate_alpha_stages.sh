#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
# Run validate_alpha.sh for several module builds and collect one CSV.
#   sudo scripts/validate_alpha_stages.sh out.csv label=moduledir [label=moduledir ...]
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$1; shift
: > "$OUT"
first=1
for pair in "$@"; do
	label=${pair%%=*}; dir=${pair#*=}
	echo "== $label ($dir)" >&2
	if [ $first = 1 ]; then
		"$ROOT/scripts/validate_alpha.sh" "$dir" "$label" "${REPS:-3}" "${SECS:-8}" >> "$OUT"; first=0
	else
		"$ROOT/scripts/validate_alpha.sh" "$dir" "$label" "${REPS:-3}" "${SECS:-8}" | tail -n +2 >> "$OUT"
	fi
done
[ -n "${SUDO_USER:-}" ] && chown "$SUDO_USER": "$OUT"
echo "wrote $OUT" >&2
