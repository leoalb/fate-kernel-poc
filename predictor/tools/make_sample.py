#!/usr/bin/env python3
"""Draw a small class-balanced sample of rows_<split> so the repository can
carry a replayable set without the 10 MB full matrices or the raw dataset."""
import argparse, csv, random
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent.parent / "data"

ap = argparse.ArgumentParser()
ap.add_argument("--split", default="test")
ap.add_argument("--per-class", type=int, default=1000)
ap.add_argument("--seed", type=int, default=1)
args = ap.parse_args()

meta = list(csv.DictReader(open(HERE / f"rows_{args.split}.meta.csv")))
X = np.fromfile(HERE / f"rows_{args.split}.f32", dtype=np.float32).reshape(len(meta), -1)
rng = random.Random(args.seed)
pick = []
for lab in ("0", "1"):
    idx = [i for i, m in enumerate(meta) if m["label_long"] == lab]
    pick += rng.sample(idx, min(args.per_class, len(idx)))
rng.shuffle(pick)
X[pick].tofile(HERE / "rows_sample.f32")
with open(HERE / "rows_sample.meta.csv", "w", newline="") as w:
    cw = csv.writer(w); cw.writerow(["file", "row", "label_long", "flow_bytes"])
    for i in pick:
        m = meta[i]; cw.writerow([m["file"], m["row"], m["label_long"], m["flow_bytes"]])
print(f"sample: {len(pick)} rows from {args.split}")
