#!/usr/bin/env python3
"""Aggregate a results/poc-<ts>/ directory into tables (markdown on stdout)."""
import csv, re, statistics as st, sys
from pathlib import Path

d = Path(sys.argv[1])


def parse_conn(path):
    """-> {metric: [p50 per rep]} plus means."""
    out = {}
    for line in path.read_text().splitlines():
        m = re.match(r"(predict\+mark\+connect\(\)|predict|setsockopt\(SO_MARK\)|connect\(\)) +n=(\d+) mean_ns=(\d+) p50_ns=(\d+) p90_ns=(\d+) p99_ns=(\d+)", line)
        if m:
            out.setdefault(m.group(1).strip(), []).append(tuple(int(x) for x in m.groups()[2:]))
    return out


print("### connect() / setup cost (median over reps of per-run p50; us)\n")
print("| cc | mode | predict | SO_MARK | connect() | predict+mark+connect() | reps |")
print("|---|---|---|---|---|---|---|")
for f in sorted(d.glob("connbench_*_*.txt")):
    cc, mode = f.stem.split("_")[1:3]
    r = parse_conn(f)
    def med(k, i=1):
        return f"{st.median(x[i] for x in r[k]) / 1000:.2f}" if k in r else "-"
    print(f"| {cc} | {mode} | {med('predict')} | {med('setsockopt(SO_MARK)')} | {med('connect()')} | {med('predict+mark+connect()')} | {len(r['connect()'])} |")

b = d / "bulk.csv"
if b.exists():
    rows = list(csv.DictReader(b.open()))
    print("\n### bulk transfer, 1 Gbit ECN bottleneck (per-variant, over reps)\n")
    print("| variant | reps | Mbit/s median (min-max) | retrans median | sys ticks/GB median (min-max) |")
    print("|---|---|---|---|---|")
    for v in dict.fromkeys(r["variant"] for r in rows):
        rs = [r for r in rows if r["variant"] == v]
        mb = [float(r["mbps"]) for r in rs]; tk = [float(r["sys_ticks_per_GB"]) for r in rs]
        print(f"| {v} | {len(rs)} | {st.median(mb):.0f} ({min(mb):.0f}-{max(mb):.0f}) | "
              f"{st.median(int(r['retrans']) for r in rs):.0f} | {st.median(tk):.0f} ({min(tk):.0f}-{max(tk):.0f}) |")

print("\n### kprobe latencies (ns per call; stats: count, average, total)\n")
for f in sorted(d.glob("init_probe_*.txt")) + sorted(d.glob("callbacks_*.txt")):
    if f.name.endswith("_bulk.txt"):
        continue
    for line in f.read_text().splitlines():
        m = re.match(r"@(\w+): count (\d+), average (\d+), total (\d+)", line)
        if m:
            print(f"- {f.stem}: {m.group(1)} count={m.group(2)} avg={m.group(3)} ns")
