#!/usr/bin/env python3
"""Single-row inference latency of the original XGBoost Booster (reference).

Used only as the 'before compiling' baseline for the predictor-latency table.
"""
import argparse, pickle, time
from pathlib import Path

import numpy as np
import xgboost

HERE = Path(__file__).parent.parent / "predictor"


def pct(a, p):
    return float(np.percentile(a, p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkl", default=str(HERE / "model" / "model-classification-GPT-102400.pkl"))
    ap.add_argument("--rows", default=str(HERE / "data" / "rows_test.f32"))
    ap.add_argument("--n", type=int, default=5000)
    args = ap.parse_args()

    b = pickle.load(open(args.pkl, "rb"))
    names = b.feature_names
    X = np.fromfile(args.rows, dtype=np.float32).reshape(-1, len(names))
    rng = np.random.default_rng(42)
    idx = rng.integers(0, len(X), args.n)
    b.set_param({"nthread": 1})

    for label, fn in (
        ("Booster.predict(DMatrix)   ", lambda x: b.predict(xgboost.DMatrix(x[None, :], feature_names=names))),
        ("Booster.inplace_predict    ", lambda x: b.inplace_predict(x[None, :])),
    ):
        for i in idx[:200]:
            fn(X[i])
        t = []
        for i in idx:
            t0 = time.perf_counter_ns(); fn(X[i]); t.append(time.perf_counter_ns() - t0)
        t = np.array(t) / 1000.0
        print(f"{label} n={len(t)} mean={t.mean():.1f} p50={pct(t,50):.1f} p90={pct(t,90):.1f} "
              f"p99={pct(t,99):.1f} max={t.max():.1f} (us)")


if __name__ == "__main__":
    main()
