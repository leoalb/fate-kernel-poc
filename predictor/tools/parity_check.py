#!/usr/bin/env python3
"""Check that the compiled C forest reproduces the original XGBoost model, and how well the rebuilt feature rows
reproduce the probabilities the training pipeline stored.

  legacy model:  parity_check.py [--ns3-traces transport-ns3/traces/GPT/individual-classification]
  model dir:     parity_check.py --model-dir predictor/models/awsgpt-102400

Reports, on the replayed test rows:
  C libfate  vs  xgboost.Booster.predict        exactness of the export (must be 0 / bit-identical)
  xgboost    vs  stored probabilities           correctness of the rows, i.e. of the feature scaling
                                                (ns-3 trace files for the legacy model, reference_predictions.csv else)
and the confusion matrix against the real labels at each requested threshold.
"""
import argparse, csv, ctypes, pickle, sys
from pathlib import Path

import numpy as np
import xgboost

HERE = Path(__file__).parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", help="predictor/models/<name>: takes pkl, rows, meta, reference and lib from there")
    ap.add_argument("--pkl")
    ap.add_argument("--rows")
    ap.add_argument("--meta")
    ap.add_argument("--lib")
    ap.add_argument("--reference", help="csv with run,row,prob_long (reference_predictions.csv)")
    ap.add_argument("--ns3-traces", help="legacy: transport-ns3/traces/GPT/individual-classification")
    ap.add_argument("--thresholds", default="0.5", help="comma-separated probability thresholds to report")
    ap.add_argument("--tol", type=float, default=1e-5, help="max |C - xgboost|")
    ap.add_argument("--ref-tol", type=float, default=1e-4, help="max |xgboost - stored probabilities| to call the rows exact")
    args = ap.parse_args()

    if args.model_dir:
        md = Path(args.model_dir)
        args.pkl = args.pkl or str(md / "model.pkl")
        args.rows = args.rows or str(md / "rows_test.f32")
        args.meta = args.meta or str(md / "rows_test.meta.csv")
        args.lib = args.lib or str(HERE / "build" / md.name / "libfate.so")
        ref = md / "reference_predictions.csv"
        args.reference = args.reference or (str(ref) if ref.exists() else None)
    else:
        args.pkl = args.pkl or str(HERE / "model" / "model-classification-GPT-102400.pkl")
        args.rows = args.rows or str(HERE / "data" / "rows_test.f32")
        args.meta = args.meta or str(HERE / "data" / "rows_test.meta.csv")
        args.lib = args.lib or str(HERE / "build" / "libfate.so")

    booster = pickle.load(open(args.pkl, "rb"))
    names = booster.feature_names
    X = np.fromfile(args.rows, dtype=np.float32).reshape(-1, len(names))
    meta = list(csv.DictReader(open(args.meta)))
    y = np.array([int(m["label_long"]) for m in meta])
    assert len(meta) == len(X), (len(meta), len(X))

    ref = booster.predict(xgboost.DMatrix(X, feature_names=names))
    lib = ctypes.CDLL(args.lib)
    lib.fate_predict_proba.restype = ctypes.c_float
    lib.fate_predict_proba.argtypes = [ctypes.POINTER(ctypes.c_float)]
    Xc = np.ascontiguousarray(X)
    c = np.empty(len(X), dtype=np.float32)
    for i in range(len(X)):
        c[i] = lib.fate_predict_proba(Xc[i].ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
    d = np.abs(c - ref)
    print(f"{len(X)} rows x {len(names)} features")
    print(f"C vs xgboost: max |diff| = {d.max():.3e}, mean = {d.mean():.3e}, "
          f"class disagreements @0.5 = {int(((c > .5) != (ref > .5)).sum())}")
    ok = d.max() <= args.tol

    stored = None
    if args.reference:
        key = {(r["run"], int(r["row"])): float(r["prob_long"]) for r in csv.DictReader(open(args.reference))}
        stored = np.array([key[(m.get("run") or m.get("file"), int(m["row"]))] for m in meta])
    elif args.ns3_traces:
        probs = []
        for fn in sorted({m["file"] for m in meta}):
            f = Path(args.ns3_traces) / f"predictionVSreal_test-classification-GPT-GPT-{fn.replace('.csv','')}.csv"
            probs += [float(r["predicted_probability_long"]) for r in csv.DictReader(open(f))]
        stored = np.array(probs)
    if stored is not None:
        dd = np.abs(stored - ref)
        exact = len(stored) == len(ref) and dd.max() < args.ref_tol
        print(f"xgboost vs stored probabilities: n={len(stored)}, max |diff| = {dd.max():.3e}, mean = {dd.mean():.3e}, "
              f"rows > 1e-5: {int((dd > 1e-5).sum())}, label flips @0.5: {int(((stored > .5) != (ref > .5)).sum())}"
              f"  -> rows {'REPRODUCE the stored predictions' if exact else 'do NOT reproduce the stored predictions exactly'}")
        ok = ok and exact if args.reference is None and args.ns3_traces else ok

    for thr in (float(t) for t in args.thresholds.split(",")):
        pred = (c > thr).astype(int)
        tp = int(((pred == 1) & (y == 1)).sum()); tn = int(((pred == 0) & (y == 0)).sum())
        fp = int(((pred == 1) & (y == 0)).sum()); fn = int(((pred == 0) & (y == 1)).sum())
        print(f"threshold {thr:.3f}: accuracy {(tp+tn)/len(y):.4f}  short->long (FPR) {fp/max(1,fp+tn):.4f}  "
              f"long->short (FNR) {fn/max(1,fn+tp):.4f}   [tp={tp} tn={tn} fp={fp} fn={fn}]")
    print("C PARITY", "OK" if d.max() <= args.tol else "FAILED")
    sys.exit(0 if d.max() <= args.tol else 1)


if __name__ == "__main__":
    main()
