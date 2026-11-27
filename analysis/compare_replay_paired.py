#!/usr/bin/env python3
"""Per-size-bucket comparison of protocols on the GPT replay workload, paired by seed (same seed = same
replay window = same flows).

usage: compare_replay_paired.py <batch run dir> [--baseline DCTCP]

For every size bucket and protocol: number of flows, mean / median / p99 FCT, mean slowdown (FCT divided by an
ideal FCT = RTT + size / link rate). Then, per bucket, the relative change of the per-run mean FCT and of the mean
slowdown against the baseline, averaged over the paired seeds with a 95 % Student-t interval. Also the replay window
of each seed, FATE's classification errors (the model's real errors on its own telemetry) and the CC check.
"""
import argparse, csv, json, math, re, statistics as st
from pathlib import Path

BUCKETS = [("<1 KB", 0, 1000), ("1 KB-100 KiB", 1000, 102400), ("100 KiB-1.4 MB", 102400, 1_450_000),
           ("1.4-10 MB", 1_450_000, 10_000_000), (">=10 MB", 10_000_000, 10**12)]
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23, 15: 2.13, 20: 2.09}


def tq(df):
    for k in sorted(T95):
        if df <= k:
            return T95[k]
    return 1.96


def mbit(s):
    m = re.fullmatch(r"\s*([0-9.]+)\s*([kKmMgG]?)bit\s*", s)
    return float(m.group(1)) * {"": 1e-6, "k": 1e-3, "m": 1.0, "g": 1e3}[m.group(2).lower()]


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(math.ceil(p * len(v))) - 1)]


def load_run(run):
    m = json.load(open(run / "metrics.json"))
    rate = mbit(m["link_speed"]) * 1e6
    rtt = m["rtt_ms"] / 1e3
    out = {}
    for name, lo, hi in BUCKETS:
        out[name] = []
    for r in csv.DictReader(open(run / "flow_results.csv")):
        size = float(r["size_bytes"]); fct = float(r["fct_s"])
        ideal = rtt + 8 * size / rate
        for name, lo, hi in BUCKETS:
            if lo <= size < hi:
                out[name].append((fct, fct / ideal))
                break
    return m, out


def fmt_ci(d):
    if len(d) >= 2:
        return f"{st.mean(d):+.1f}% ±{tq(len(d) - 1) * st.stdev(d) / math.sqrt(len(d)):.1f}"
    return f"{d[0]:+.1f}% (n=1)" if d else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("batch_dir")
    ap.add_argument("--baseline", default="DCTCP")
    a = ap.parse_args()
    root = Path(a.batch_dir)
    data, metrics = {}, {}
    for pdir in sorted(root.glob("protocol=*")):
        proto = pdir.name.split("=", 1)[1]
        for sdir in sorted(pdir.glob("seed=*")):
            if (sdir / "metrics.json").exists():
                seed = int(sdir.name.split("=")[1])
                metrics[(proto, seed)], data.setdefault(proto, {})[seed] = load_run(sdir)
    base = a.baseline.lower().replace("-", "")
    if base not in data:
        raise SystemExit(f"baseline {a.baseline} not found among {sorted(data)}")
    seeds = sorted(set.intersection(*(set(v) for v in data.values())))
    print(f"protocols: {sorted(data)}; seeds with all protocols: {seeds}\n")

    print("Replay windows (identical for every protocol of a seed):\n")
    print("| seed | window / run | flows | long-label | offered Mbit/s | dropped >cap | CC check bad (all protocols) |")
    print("|---|---|---|---|---|---|---|")
    for s in seeds:
        w = metrics[(base, s)].get("workload", {})
        bad = sum(metrics[(p, s)]["cc_check"]["flows_with_other_cc_or_no_ecn"] for p in data)
        print(f"| {s} | {w.get('run') or w.get('window_start_trace_s')} | {w.get('flows')} | {w.get('flows_long_label')} | "
              f"{w.get('offered_mbps')} | {w.get('flows_dropped_over_cap')} | {bad} |")

    print("\nPer size bucket, mean over seeds (flows per run, mean FCT in ms, p99 FCT in ms, mean slowdown):\n")
    print("| bucket | protocol | flows/run | mean FCT | median FCT | p99 FCT | mean slowdown |")
    print("|---|---|---|---|---|---|---|")
    for name, _, _ in BUCKETS:
        for p in sorted(data):
            runs = [data[p][s][name] for s in seeds]
            n = st.mean(len(r) for r in runs)
            if n == 0:
                continue
            allr = [x for r in runs for x in r]
            fcts = [x[0] * 1e3 for x in allr]
            print(f"| {name} | {p} | {n:.0f} | {st.mean(r_[0] * 1e3 for r in runs for r_ in r):.1f} | {st.median(fcts):.1f} | "
                  f"{pct(fcts, .99):.0f} | {st.mean(x[1] for x in allr):.1f} |")

    print(f"\nPaired relative change vs {a.baseline}, per-run mean FCT / mean slowdown (negative = faster), 95 % t-interval:\n")
    print("| bucket | protocol | n seeds | mean FCT | mean slowdown |")
    print("|---|---|---|---|---|")
    for name, _, _ in BUCKETS:
        for p in sorted(data):
            if p == base:
                continue
            dm, ds = [], []
            for s in seeds:
                b = data[base][s][name]; x = data[p][s][name]
                if b and x:
                    dm.append(100 * (st.mean(v[0] for v in x) / st.mean(v[0] for v in b) - 1))
                    ds.append(100 * (st.mean(v[1] for v in x) / st.mean(v[1] for v in b) - 1))
            if dm:
                print(f"| {name} | {p} | {len(dm)} | {fmt_ci(dm)} | {fmt_ci(ds)} |")

    fate = [(s, metrics[("fate", s)].get("fate")) for s in seeds if ("fate", s) in metrics]
    if fate and all(f for _, f in fate):
        t = sum(f["tagged_flows"] for _, f in fate)
        fn = sum(f["long_flows_predicted_short"] for _, f in fate)
        fp = sum(f["short_flows_predicted_long"] for _, f in fate)
        print(f"\nFATE classification of the replayed flows (from their own telemetry): {t} flows, "
              f"long predicted short {fn} ({100 * fn / t:.2f} % of all), short predicted long {fp} ({100 * fp / t:.2f} %), "
              f"SO_MARK failures {sum(f['mark_failures'] for _, f in fate)}")


if __name__ == "__main__":
    main()
