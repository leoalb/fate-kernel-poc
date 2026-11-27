#!/usr/bin/env python3
"""Build the GPT replay trace: one line per flow of the GPT test split with everything needed to
replay it, *including the index of its own feature row* in rows_test.f32.

  pid,row,rowidx,time_us,flow_bytes,label_long

rowidx is the position of the flow's 74-feature row in predictor/data/rows_test.f32 (written by
prepare_rows.py, same order as rows_test.meta.csv), so a replayed flow is classified from its own
telemetry, not from a borrowed row.

  python3 predictor/tools/prepare_rows.py --data-root /path/to/GPT --splits test
  python3 predictor/tools/make_replay_trace.py --data-root /path/to/GPT
"""
import argparse, csv
from pathlib import Path

HERE = Path(__file__).parent.parent / "data"

ap = argparse.ArgumentParser()
ap.add_argument("--data-root", required=True, help="folder with test/*.csv (the GPT dataset)")
ap.add_argument("--meta", default=str(HERE / "rows_test.meta.csv"))
ap.add_argument("--out", default=str(HERE / "gpt_replay_test.csv"))
a = ap.parse_args()

meta = list(csv.DictReader(open(a.meta)))
times = {}
for f in sorted((Path(a.data_root) / "test").glob("*.csv")):
    times[f.name] = [float(r["time"]) for r in csv.DictReader(open(f))]

n = 0
with open(a.out, "w", newline="") as w:
    cw = csv.writer(w)
    cw.writerow(["pid", "row", "rowidx", "time_us", "flow_bytes", "label_long"])
    for idx, m in enumerate(meta):
        t = times[m["file"]][int(m["row"])]
        cw.writerow([m["file"].removesuffix(".csv"), m["row"], idx, int(t), m["flow_bytes"], m["label_long"]])
        n += 1
print(f"{n} flows from {len(times)} senders -> {a.out}")
