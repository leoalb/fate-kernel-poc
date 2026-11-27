#!/usr/bin/env python3
"""Rebuild the model's 74-feature rows from the GPT dataset CSVs.

Reproduces flux-priv/ml/classification/xgboost_util.py exactly:
  * per-column scaling = max over the TRAINING files, starting at 0
    (columns that only appear in validation/test would use their max there);
  * the target column is replaced by its binary label (1 = long, size > threshold);
  * the window concatenates the current row with the previous 4 rows of the
    same file (columns suffixed 1..4; the label becomes flow_size1..4);
  * the current label is dropped and NaN is replaced by 0.

Outputs (in --out):
  scaling.json            per-column maxima
  rows_<split>.f32        n x 74 float32 matrix, row-major, model feature order
  rows_<split>.meta.csv   file, row index, label (1 = long), raw flow size
"""
import argparse, csv, json
from pathlib import Path

import numpy as np

TARGET = "flow_size"
WINDOW = 5


def read_csv(path):
    with open(path, newline="") as f:
        r = csv.reader(f)
        header = next(r)
        rows = [[float(v) if v != "" else np.nan for v in row] for row in r]
    return header, np.array(rows, dtype=np.float64).reshape(-1, len(header))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, help="folder with training/ validation/ test/")
    ap.add_argument("--meta", default=str(Path(__file__).parent.parent / "data" / "model_meta.json"))
    ap.add_argument("--threshold-bytes", type=int, default=102400)
    ap.add_argument("--out", default=str(Path(__file__).parent.parent / "data"))
    ap.add_argument("--splits", nargs="+", default=["test"])
    args = ap.parse_args()

    feature_names = json.load(open(args.meta))["feature_names"]
    root = Path(args.data_root)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)

    # 1. scaling from the training files (xgboost_util.calculate_scaling)
    scaling = {}
    def accumulate(files):
        for f in files:
            h, a = read_csv(f)
            for j, c in enumerate(h):
                m = np.nanmax(a[:, j]) if np.isfinite(a[:, j]).any() else 0.0
                scaling[c] = max(scaling.get(c, 0.0), float(m))
    accumulate(sorted((root / "training").glob("*.csv")))
    train_cols = set(scaling)
    # evaluation-only columns (none expected for GPT) use validation+test maxima
    ev = {}
    for sp in ("validation", "test"):
        for f in sorted((root / sp).glob("*.csv")):
            h, a = read_csv(f)
            for j, c in enumerate(h):
                if c not in train_cols:
                    m = np.nanmax(a[:, j]) if np.isfinite(a[:, j]).any() else 0.0
                    ev[c] = max(ev.get(c, 0.0), float(m))
    scaling.update(ev)
    json.dump(scaling, open(out / "scaling.json", "w"), indent=1)

    # 2. windowed rows per split
    for sp in args.splits:
        mats, metas = [], []
        for f in sorted((root / sp).glob("*.csv")):
            h, a = read_csv(f)
            a = a[:, [i for i, c in enumerate(h) if c != "index"]]
            h = [c for c in h if c != "index"]
            ti = h.index(TARGET)
            raw = a[:, ti].copy()
            label = (raw > args.threshold_bytes).astype(np.float64)
            cols = {}
            for j, c in enumerate(h):
                if c == TARGET:
                    cols[c] = label
                else:
                    with np.errstate(divide="ignore", invalid="ignore"):
                        cols[c] = a[:, j] / scaling[c]
            n = len(raw)
            feats = {}
            for k in range(WINDOW):
                for c, v in cols.items():
                    if k == 0 and c == TARGET:
                        continue
                    sh = np.full(n, np.nan)
                    if k < n:
                        sh[k:] = v[: n - k]
                    feats[c if k == 0 else f"{c}{k}"] = sh
            m = np.stack([np.nan_to_num(feats[nm], nan=0.0) if nm in feats else np.zeros(n)
                          for nm in feature_names], axis=1)
            missing = [nm for nm in feature_names if nm not in feats]
            if missing:
                print("note: columns absent in", f.name, missing)
            mats.append(m.astype(np.float32)); 
            metas += [(f.name, i, int(label[i]), int(raw[i])) for i in range(n)]
        X = np.concatenate(mats)
        X.tofile(out / f"rows_{sp}.f32")
        with open(out / f"rows_{sp}.meta.csv", "w", newline="") as w:
            cw = csv.writer(w); cw.writerow(["file", "row", "label_long", "flow_bytes"]); cw.writerows(metas)
        print(f"{sp}: {X.shape[0]} rows x {X.shape[1]} features, long fraction {np.mean([m[2] for m in metas]):.4f}")


if __name__ == "__main__":
    main()
