#!/usr/bin/env python3
"""Paired comparison of protocols on identical flow plans (same seed = same plan).

usage: compare_mininet_paired.py <batch run dir> [--baseline DCTCP]
For every metric it computes, per seed, the relative change of each protocol vs the baseline,
then the mean change and a 95 % Student-t confidence interval across seeds. With few seeds the
intervals are wide; read the per-seed column before concluding anything.
"""
import argparse, csv, json, math, statistics as st
from pathlib import Path

T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23,
       15: 2.13, 20: 2.09, 30: 2.04}


def tq(df):
    keys = sorted(T95)
    for k in keys:
        if df <= k:
            return T95[k]
    return 1.96


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(math.ceil(p * len(v))) - 1)]


def load(run):
    m = json.load(open(run / "metrics.json"))
    rows = list(csv.DictReader(open(run / "flow_results.csv")))
    sh = [float(r["fct_s"]) for r in rows if r["class"] == "short"]
    lg = [float(r["fct_s"]) for r in rows if r["class"] == "long"]
    q = [int(r["backlog_pkts"]) for r in csv.DictReader(open(run / "queue_occupancy.csv"))]
    return {
        "afct_short_ms": m["afct_short_s"] * 1e3,
        "median_short_ms": st.median(sh) * 1e3,
        "p95_short_ms": pct(sh, .95) * 1e3,
        "p99_short_ms": pct(sh, .99) * 1e3,
        "afct_long_s": m["afct_long_s"],
        "thr_long_mbps": m["throughput_long_mbps"],
        "queue_mean_pkts": sum(q) / len(q),
        "queue_max_pkts": max(q),
        "flows_done": len(sh) + len(lg),
        "bad_cc": m["cc_check"]["flows_with_other_cc_or_no_ecn"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("batch_dir")
    ap.add_argument("--baseline", default="DCTCP")
    a = ap.parse_args()
    root = Path(a.batch_dir)
    data = {}
    for pdir in sorted(root.glob("protocol=*")):
        proto = pdir.name.split("=", 1)[1]
        for sdir in sorted(pdir.glob("seed=*")):
            if (sdir / "metrics.json").exists():
                data.setdefault(proto, {})[int(sdir.name.split("=")[1])] = load(sdir)
    base = a.baseline.lower().replace("-", "")
    if base not in data:
        raise SystemExit(f"baseline {a.baseline} not found among {sorted(data)}")
    metrics = ["afct_short_ms", "median_short_ms", "p95_short_ms", "p99_short_ms", "afct_long_s", "thr_long_mbps"]
    print(f"seeds per protocol: " + ", ".join(f"{p}={len(v)}" for p, v in sorted(data.items())))
    print("\n| protocol | flows done (mean) | bad CC | queue mean / max (pkts) | " + " | ".join(metrics) + " |")
    print("|---|---|---|---|" + "---|" * len(metrics))
    for p, runs in sorted(data.items()):
        vals = list(runs.values())
        cells = [f"{st.mean(r[m] for r in vals):.3g}" for m in metrics]
        print(f"| {p} | {st.mean(r['flows_done'] for r in vals):.0f} | {sum(r['bad_cc'] for r in vals)} | "
              f"{st.mean(r['queue_mean_pkts'] for r in vals):.1f} / {max(r['queue_max_pkts'] for r in vals)} | "
              + " | ".join(cells) + " |")
    print(f"\nRelative change vs {a.baseline} (negative = faster / lower), mean over paired seeds, 95 % CI:")
    print("\n| protocol | n | " + " | ".join(metrics) + " |")
    print("|---|---|" + "---|" * len(metrics))
    out = []
    for p, runs in sorted(data.items()):
        if p == base:
            continue
        seeds = sorted(set(runs) & set(data[base]))
        cells = []
        for m in metrics:
            d = [100 * (runs[s][m] / data[base][s][m] - 1) for s in seeds if data[base][s][m] > 0]
            if len(d) >= 2:
                h = tq(len(d) - 1) * st.stdev(d) / math.sqrt(len(d))
                cells.append(f"{st.mean(d):+.1f}% ±{h:.1f}")
            elif d:
                cells.append(f"{d[0]:+.1f}% (n=1)")
            else:
                cells.append("-")
            out.append((p, m, d))
        print(f"| {p} | {len(seeds)} | " + " | ".join(cells) + " |")
    print("\nPer-seed AFCT short change vs baseline (%):")
    for p, runs in sorted(data.items()):
        if p == base:
            continue
        seeds = sorted(set(runs) & set(data[base]))
        print(f"  {p:9} " + "  ".join(f"s{s}:{100*(runs[s]['afct_short_ms']/data[base][s]['afct_short_ms']-1):+.1f}" for s in seeds))


if __name__ == "__main__":
    main()
