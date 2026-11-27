#!/usr/bin/env python3
"""Summarize a results/loss-probe-*/loss.csv: per variant mean +- sd over runs, and the paired
contrasts that matter (alpha vs halve, halve vs stock dctcp), as relative change of the mean window."""
import csv, math, statistics as st, sys
from collections import OrderedDict

rows = list(csv.DictReader(open(sys.argv[1])))
by = OrderedDict()
for r in rows:
    by.setdefault(r["variant"], []).append(r)
T = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23}

def col(v, c):
    return [float(r[c]) for r in by[v]]

print(f'{"variant":14} {"n":>2} {"Mbit/s":>7} {"retrans":>8} {"mean cwnd":>10} {"sd":>6}  CC at end')
for v in by:
    c = col(v, "cwnd_mean")
    print(f'{v:14} {len(c):2d} {st.mean(col(v,"mbps")):7.1f} {st.mean(col(v,"retrans")):8.0f} '
          f'{st.mean(c):10.1f} {st.stdev(c):6.1f}  {by[v][0]["cc_end"]}')

def rel(a, b):
    """paired by run index: mean of (a/b - 1) in %, 95 % t-interval"""
    n = min(len(by[a]), len(by[b]))
    d = [100 * (float(by[a][i]["cwnd_mean"]) / float(by[b][i]["cwnd_mean"]) - 1) for i in range(n)]
    h = T.get(n - 1, 1.96) * st.stdev(d) / math.sqrt(n) if n > 1 else float("nan")
    return st.mean(d), h

print("\nMean window, paired by run (relative change, 95 % t-interval):")
for m in ("fadctcp", "oasis", "fate"):
    a, ha = rel(f"{m}-alpha", f"{m}-halve")
    h, hh = rel(f"{m}-halve", "dctcp")
    l, hl = rel(f"{m}-alpha", "dctcp")
    print(f"  {m:8} alpha vs halve {a:+6.1f}% +-{ha:4.1f}    halve vs dctcp {h:+6.1f}% +-{hh:4.1f}    alpha vs dctcp {l:+6.1f}% +-{hl:4.1f}")
