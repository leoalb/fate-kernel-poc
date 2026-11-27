#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
for ns in fate-snd fate-rcv; do
	for p in $(ip netns pids $ns 2>/dev/null); do kill "$p" 2>/dev/null || true; done
	ip netns del $ns 2>/dev/null || true
done
exit 0
