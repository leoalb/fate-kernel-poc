#!/usr/bin/env python3
"""Prepare everything a model directory needs from a flat directory of test CSVs (one file = one run).

  prepare_model_data.py --model-dir predictor/models/awsgpt-102400 --test-dir .../test-csv \
                        [--reference-dir .../testPrediction-...]

Reads  <model-dir>/model_meta.json (feature names) and <model-dir>/scaling.json (divisor per column).
Writes <model-dir>/
    rows_test.f32          n x F float32 feature rows (all runs, files sorted by name, rows in file order)   [gitignored]
    rows_test.meta.csv     run,row,label_long,flow_bytes,start_ns                                          [gitignored]
    rows_sample.f32/.meta.csv   class-balanced sample, small enough to commit (synthetic workload / demos)
    replay_trace.csv       pid,row,rowidx,time_us,flow_bytes,label_long : the flows of every run, time relative to the
                           run's first flow; rowidx indexes rows_test.f32 (consumed by mininet/gpt_replay.py)
    reference_predictions.csv   run,row,prob_long,label_long : the probabilities stored by the training pipeline
"""
import argparse, csv, json, random, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from featurelib import build_rows, read_csv  # noqa: E402


def run_id(path):
    n = Path(path).name
    return n.split("-")[0].replace("dataset_", "")      # dataset_pid13124-master_only_...csv -> pid13124


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--test-dir", required=True)
    ap.add_argument("--reference-dir")
    ap.add_argument("--threshold", type=int, default=102400)
    ap.add_argument("--sample-per-class", type=int, default=500)
    a = ap.parse_args()
    md = Path(a.model_dir)
    names = json.load(open(md / "model_meta.json"))["feature_names"]
    scale = json.load(open(md / "scaling.json"))["scale"]

    X, meta, trace = [], [], []
    for f in sorted(f for f in Path(a.test_dir).glob("*.csv") if not f.name.startswith("._")):
        h, d = read_csv(f)
        m, lab, raw = build_rows(h, d, scale, names, a.threshold)
        start = d[:, h.index("start_ts_ns")]
        base = len(meta)
        t0 = np.nanmin(start)
        rid = run_id(f)
        for i in range(len(m)):
            meta.append((rid, i, int(lab[i]), int(raw[i]), int(start[i])))
            trace.append((rid, i, base + i, int((start[i] - t0) / 1000.0), int(raw[i]), int(lab[i])))
        X.append(m)
    X = np.concatenate(X)
    X.tofile(md / "rows_test.f32")
    with open(md / "rows_test.meta.csv", "w", newline="") as w:
        cw = csv.writer(w); cw.writerow(["run", "row", "label_long", "flow_bytes", "start_ns"]); cw.writerows(meta)
    with open(md / "replay_trace.csv", "w", newline="") as w:
        cw = csv.writer(w); cw.writerow(["pid", "row", "rowidx", "time_us", "flow_bytes", "label_long"]); cw.writerows(trace)

    rng = random.Random(1)
    pick = []
    for lab in (0, 1):
        idx = [i for i, m in enumerate(meta) if m[2] == lab]
        pick += rng.sample(idx, min(a.sample_per_class, len(idx)))
    rng.shuffle(pick)
    X[pick].tofile(md / "rows_sample.f32")
    with open(md / "rows_sample.meta.csv", "w", newline="") as w:
        cw = csv.writer(w); cw.writerow(["run", "row", "label_long", "flow_bytes", "start_ns"]); cw.writerows(meta[i] for i in pick)

    if a.reference_dir:
        n = 0
        with open(md / "reference_predictions.csv", "w", newline="") as w:
            cw = csv.writer(w); cw.writerow(["run", "row", "prob_long", "label_long"])
            for f in sorted(f for f in Path(a.test_dir).glob("*.csv") if not f.name.startswith("._")):
                ref = next(Path(a.reference_dir).glob(f"*{f.name}"))
                for i, r in enumerate(csv.DictReader(open(ref))):
                    cw.writerow([run_id(f), i, r["predicted_probability_long"], r["real_label_long"]]); n += 1
        print(f"reference predictions: {n} rows")
    runs = sorted({m[0] for m in meta})
    print(f"{len(meta)} flows, {len(runs)} runs, {X.shape[1]} features; long fraction {np.mean([m[2] for m in meta]):.3f}")


if __name__ == "__main__":
    main()
