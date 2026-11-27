#!/usr/bin/env python3
"""Replay window of the GPT flow trace (no Mininet dependency, so it can be tested offline).

The trace (predictor/tools/make_replay_trace.py) has, per flow of the GPT test split: the sender
(pid), its start time in the original trace, its size in bytes, its true class (1 = long, > 100 KiB)
and the index of its own feature row. A *window* of W trace-seconds starting at a seed-dependent
offset is replayed with all start times stretched by `dilation` (original 8 senders offer about
1.2 Gbit/s; dilation maps that onto a slower link and keeps the number of flows per second that
two Python processes each can sustain). Sizes are NOT scaled, so the class of a flow keeps its meaning
relative to the 100 KiB threshold; flows larger than `max_flow_bytes` are dropped and counted.

The trace is not stationary (quiet and busy training phases: the offered load of 10 s windows varies by
more than 10x). It is therefore cut into consecutive, non-overlapping slots of `window_s` seconds; the slots
whose *offered load* lies in [min_mbps, max_mbps] are eligible, they are put in a fixed pseudo-random order, and
seed s replays eligible slot (s mod number-of-eligible-slots). Different seeds thus get different, non-overlapping
windows (up to the number of eligible slots) and the same window is used for every protocol of a seed. The
selection depends only on the workload, never on protocol results.
"""
import csv
import random
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass
class ReplayFlow:
    sender_idx: int      # 0-based index into the sorted list of pids -> Mininet host h<idx+1>
    start_s: float       # seconds after the start of the replay (already dilated)
    size_bytes: int
    long: bool           # true class
    rowidx: int          # row of this flow in rows_test.f32
    trace_time_s: float  # time in the original trace


def load_trace(path: str) -> List[dict]:
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            rows.append({"pid": r["pid"], "rowidx": int(r["rowidx"]), "t": float(r["time_us"]) / 1e6,
                         "size": int(float(r["flow_bytes"])), "long": int(r["label_long"]) == 1})
    return rows


def _window(trace_by_pid, pids, t0, window_s, dilation, max_flow_bytes):
    flows: List[ReplayFlow] = []
    dropped = dropped_bytes = 0
    for pi, pid in enumerate(pids):
        for r in trace_by_pid[pid]:
            if not (t0 <= r["t"] < t0 + window_s):
                continue
            if r["size"] > max_flow_bytes:
                dropped += 1
                dropped_bytes += r["size"]
                continue
            flows.append(ReplayFlow(pi, (r["t"] - t0) * dilation, r["size"], r["long"], r["rowidx"], r["t"]))
    flows.sort(key=lambda f: f.start_s)
    return flows, dropped, dropped_bytes


def eligible_slots(trace_by_pid, pids, horizon, window_s, dilation, max_flow_bytes, min_mbps, max_mbps):
    replay_s = window_s * dilation
    slots = []
    k = 0
    while (k + 1) * window_s <= horizon:
        t0 = k * window_s
        flows, _, _ = _window(trace_by_pid, pids, t0, window_s, dilation, max_flow_bytes)
        mbps = sum(f.size_bytes for f in flows) * 8 / replay_s / 1e6
        if flows and min_mbps <= mbps <= max_mbps:
            slots.append(t0)
        k += 1
    random.Random(12345).shuffle(slots)
    return slots


def plan_window(trace: List[dict], seed: int, window_s: float, dilation: float, max_flow_bytes: int,
                min_mbps: float = 0.0, max_mbps: float = float("inf")) -> Tuple[List[ReplayFlow], Dict]:
    """Flows of one replay window plus a summary (for metrics.json)."""
    pids = sorted({r["pid"] for r in trace})
    by_pid = defaultdict(list)
    for r in trace:
        by_pid[r["pid"]].append(r)
    # the window must lie inside every sender's trace
    horizon = min(max(x["t"] for x in v) for v in by_pid.values())
    if window_s >= horizon:
        raise SystemExit(f"replay window {window_s}s is not shorter than the shortest sender trace ({horizon:.0f}s)")
    replay_s = window_s * dilation
    slots = eligible_slots(by_pid, pids, horizon, window_s, dilation, max_flow_bytes, min_mbps, max_mbps)
    if not slots:
        raise SystemExit(f"no {window_s}s slot with offered load in [{min_mbps}, {max_mbps}] Mbit/s")
    t0 = slots[seed % len(slots)]
    flows, dropped, dropped_bytes = _window(by_pid, pids, t0, window_s, dilation, max_flow_bytes)
    total = sum(f.size_bytes for f in flows)
    info = {
        "workload": "gpt-replay",
        "senders": len(pids),
        "window_start_trace_s": round(t0, 3),
        "window_trace_s": window_s,
        "dilation": dilation,
        "replay_s": replay_s,
        "max_flow_bytes": max_flow_bytes,
        "load_band_mbps": [min_mbps, None if max_mbps == float("inf") else max_mbps],
        "eligible_slots": len(slots),
        "flows": len(flows),
        "flows_long_label": sum(1 for f in flows if f.long),
        "flows_dropped_over_cap": dropped,
        "bytes_dropped_over_cap": dropped_bytes,
        "bytes_offered": total,
        "offered_mbps": round(total * 8 / replay_s / 1e6, 2),
        "flows_per_s": round(len(flows) / replay_s, 2),
    }
    return flows, info


def _active_start(times: List[float]) -> float:
    """Start of the active phase of a run: one second before the first 5-second span with >= 40 flows.
    Runs begin with a long, almost silent initialisation (a handful of tiny flows in ~90 s)."""
    t0 = min(times)
    per_sec = defaultdict(int)
    for t in times:
        per_sec[int(t - t0)] += 1
    for sec in sorted(per_sec):
        if sum(per_sec.get(k, 0) for k in range(sec, sec + 5)) >= 40:
            return t0 + max(0, sec - 1)
    return t0


def plan_run(trace: List[dict], seed: int, dilation: float, max_flow_bytes: int = 0,
             skip_idle: bool = True, max_replay_s: float = 0.0) -> Tuple[List[ReplayFlow], Dict]:
    """One whole run (one trace file = one run of the workload) from one sender.

    Seed s replays run (s mod number-of-runs) in sorted order, so any 9 consecutive seeds cover 9 runs. All flows
    of the run go from a single sender (the master process of the run); start times (relative to the start of the
    active phase) are stretched by `dilation`. max_flow_bytes = 0 keeps every flow."""
    runs = sorted({r["pid"] for r in trace})
    run = runs[seed % len(runs)]
    rows = sorted((r for r in trace if r["pid"] == run), key=lambda r: r["t"])
    start = _active_start([r["t"] for r in rows]) if skip_idle else rows[0]["t"]
    flows: List[ReplayFlow] = []
    skipped_idle = dropped = dropped_bytes = 0
    for r in rows:
        if r["t"] < start:
            skipped_idle += 1
            continue
        if max_flow_bytes and r["size"] > max_flow_bytes:
            dropped += 1
            dropped_bytes += r["size"]
            continue
        if max_replay_s and (r["t"] - start) * dilation > max_replay_s:
            break
        flows.append(ReplayFlow(0, (r["t"] - start) * dilation, r["size"], r["long"], r["rowidx"], r["t"]))
    total = sum(f.size_bytes for f in flows)
    replay_s = max(f.start_s for f in flows) if flows else 0.0
    info = {
        "workload": "gpt-replay-run",
        "truncated_at_s": max_replay_s or None,
        "run": run,
        "runs_available": len(runs),
        "senders": 1,
        "dilation": dilation,
        "idle_skipped_s": round(start - rows[0]["t"], 1),
        "flows_in_idle_phase_skipped": skipped_idle,
        "max_flow_bytes": max_flow_bytes,
        "replay_s": round(replay_s, 2),
        "flows": len(flows),
        "flows_long_label": sum(1 for f in flows if f.long),
        "flows_dropped_over_cap": dropped,
        "bytes_dropped_over_cap": dropped_bytes,
        "bytes_offered": total,
        "offered_mbps": round(total * 8 / max(replay_s, 1e-9) / 1e6, 2),
        "flows_per_s": round(len(flows) / max(replay_s, 1e-9), 2),
    }
    return flows, info
