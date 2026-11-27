#!/usr/bin/env python3
"""Sanity gate for one Mininet run directory (metrics.json, flow_results.csv, queue_occupancy.csv).

Fails (exit 1) if a result cannot be trusted:
  * some flow did not run the requested CC with ECN (cc_check), e.g. 'fate-reno';
  * fewer than --min-complete of the planned flows finished;
  * the bottleneck queue never built (max backlog < --min-queue packets): ECN never acted and
    the run cannot separate protocols.
"""
import argparse, csv, json, sys
from pathlib import Path


def queue_stats(path):
    q = [int(r["backlog_pkts"]) for r in csv.DictReader(open(path))]
    q.sort()
    return {"max": q[-1], "p95": q[int(len(q) * 0.95)], "mean": sum(q) / len(q), "samples": len(q)}


def check(run_dir, min_queue=10, min_complete=0.95, planned=None, max_start_lag=2.0):
    d = Path(run_dir)
    m = json.load(open(d / "metrics.json"))
    qs = queue_stats(d / "queue_occupancy.csv")
    done = m["short_flow_count"] + m["long_flow_count"]
    problems = []
    bad = m["cc_check"]["flows_with_other_cc_or_no_ecn"]
    if bad:
        problems.append(f"{bad} flows did not run {m['cc_check']['expected_cc']} with ECN {m['cc_check']['examples']}")
    if planned and done < min_complete * planned:
        problems.append(f"only {done}/{planned} flows completed")
    if qs["max"] < min_queue:
        problems.append(f"queue never built (max {qs['max']} packets)")
    lag = m.get("start_lag_s")
    if lag and max_start_lag and lag["p99"] > max_start_lag:
        problems.append(f"flows start late: p99 {lag['p99']:.1f} s, max {lag['max']:.1f} s after plan (the host cannot launch flows fast enough)")
    fate = m.get("fate")
    if fate and fate["mark_failures"]:
        problems.append(f"{fate['mark_failures']} SO_MARK failures")
    return m, qs, done, problems


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--min-queue", type=int, default=10)
    ap.add_argument("--planned", type=int, default=None)
    a = ap.parse_args()
    m, qs, done, problems = check(a.run_dir, a.min_queue, planned=a.planned)
    print(f"{m['protocol']:9} flows done {done}  AFCT short {m['afct_short_s']*1e3:.1f} ms  "
          f"p99 {m['p99_fct_short_s']*1e3:.1f} ms  AFCT long {m['afct_long_s']:.2f} s  "
          f"queue max/p95/mean {qs['max']}/{qs['p95']}/{qs['mean']:.1f} pkts"
          + (f"  start lag p50/p99/max {m['start_lag_s']['p50']:.2f}/{m['start_lag_s']['p99']:.2f}/{m['start_lag_s']['max']:.1f} s" if m.get("start_lag_s") else ""))
    for p in problems:
        print("  PROBLEM:", p)
    sys.exit(1 if problems else 0)
