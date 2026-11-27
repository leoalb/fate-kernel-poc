#!/usr/bin/env python3
"""FALLBACK ONLY. Recover an *effective* feature scaling for a model whose training data is not available.

For the awsGPT model this reached mean |p - p_stored| = 0.0025 but never became exact (a column like networkin_delta is not
identifiable from test data); with the training files, use dump_training_scaling.py, which is exact.

The flux-priv pipeline divides every feature by its training-set maximum; that maximum is not stored in the pickle.
When the training files are missing but the model's own predictions on the test files are (predictionVSreal_*.csv), the
scales can be fitted: for every column used by the model, find the divisor for which the model reproduces the stored
probabilities (coordinate descent with a shrinking log-grid; the loss is piecewise constant in each scale, with
breakpoints where a test value crosses a split threshold). A scale is only identifiable inside the interval in which no
test value crosses a threshold, so the result is exact on the test rows (what the replay uses) but is NOT the training
maximum; if the training files become available, compute the real maxima and use them instead.

  calibrate_scaling.py --pkl M.pkl --test-dir test-csv --reference-dir testPrediction-... --out scaling.json
"""
import argparse, json, pickle, sys, time, warnings
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).parent))
import xgboost  # noqa: E402
from featurelib import base_columns, build_rows, read_csv  # noqa: E402


def load(args, names):
    files = sorted(f for f in Path(args.test_dir).glob("*.csv") if not f.name.startswith("._"))
    R, P, L = [], [], []
    header = None
    for f in files:
        h, a = read_csv(f)
        header = header or h
        m, lab, _ = build_rows(h, a, {}, names, args.threshold)         # scale 1: raw lagged values
        ref = next(Path(args.reference_dir).glob(f"*{f.name}"))
        import csv
        rows = list(csv.DictReader(open(ref)))
        p = np.array([float(r["predicted_probability_long"]) for r in rows])
        y = np.array([int(r["real_label_long"]) for r in rows])
        if len(p) != len(m) or (y != lab).any():
            sys.exit(f"{f.name}: reference predictions do not line up with the test rows")
        R.append(m); P.append(p); L.append(lab)
    return header, np.concatenate(R).astype(np.float64), np.concatenate(P), np.concatenate(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkl", required=True)
    ap.add_argument("--test-dir", required=True)
    ap.add_argument("--reference-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--init", help="start from the scales of a previous scaling.json")
    ap.add_argument("--threshold", type=int, default=102400)
    ap.add_argument("--passes", type=int, default=12)
    ap.add_argument("--nthread", type=int, default=4)
    args = ap.parse_args()

    b = pickle.load(open(args.pkl, "rb"))
    names = b.feature_names
    b.set_param({"nthread": args.nthread})
    header, R, P, L = load(args, names)
    grp = base_columns(names, header)
    base = [c for c in header if c not in ("index", "flow_size")]
    gidx = {c: [i for i, g in enumerate(grp) if g == c] for c in base}
    tmax = {c: float(np.nanmax(np.abs(R[:, gidx[c][0]]))) if gidx[c] else 0.0 for c in base}
    trees = json.loads(b.save_raw("json"))["learner"]["gradient_booster"]["model"]["trees"]
    splits = np.zeros(len(names), int)
    for t in trees:
        for f, l in zip(t["split_indices"], t["left_children"]):
            if l != -1:
                splits[f] += 1
    taumax = {c: 0.0 for c in base}
    for t in trees:
        for f, l, cnd in zip(t["split_indices"], t["left_children"], t["split_conditions"]):
            if l != -1 and grp[f] in taumax:
                taumax[grp[f]] = max(taumax[grp[f]], cnd)
    # Priors from the thresholds (scaled units). A column whose largest threshold is near 1 had its split points in the
    # dense part of the data, so its divisor is about the test maximum; absolute timestamps (start_time) are pinned
    # tightly because all thresholds lie in [0.9999, 1]. Heavy-tailed columns may have a much larger training maximum.
    # Without these bounds a free fit drifts to degenerate solutions that merely compensate other columns' errors.
    def bounds(c):
        if c in ("start_time", "start_ts_ns"):
            return 0.9995, 1.0015
        if taumax[c] >= 0.9:
            return 0.85, 1.6
        return 0.2, 60.0
    used = [c for c in base if any(splits[i] for i in gidx[c]) and tmax[c] > 0]
    used.sort(key=lambda c: -sum(splits[i] for i in gidx[c]))
    unused = [c for c in base if c not in used]

    m = {c: (tmax[c] if tmax[c] > 0 else 1.0) for c in base}
    if args.init:
        m.update(json.load(open(args.init))["scale"])

    def loss(mm):
        inv = np.ones(len(names))
        for c, v in mm.items():
            if v > 0:
                inv[gidx[c]] = 1.0 / v
        return float(np.mean(np.abs(b.inplace_predict((R * inv).astype(np.float32)) - P)))

    def best(c, cands):
        ls = []
        for v in cands:
            mm = dict(m); mm[c] = v; ls.append(loss(mm))
        ls = np.array(ls); idx = np.where(ls <= ls.min() + 1e-12)[0]
        return float(np.exp(np.mean(np.log(np.array(cands)[idx])))), float(ls.min())

    def report(tag):
        inv = np.ones(len(names))
        for c, v in m.items():
            if v > 0:
                inv[gidx[c]] = 1.0 / v
        p = b.inplace_predict((R * inv).astype(np.float32)); d = np.abs(p - P)
        fit = {"rows": int(len(P)), "mean_abs_diff": float(d.mean()), "max_abs_diff": float(d.max()),
               "label_flips_at_0.5": int(((p > .5) != (P > .5)).sum()), "rows_abs_diff_gt_1e-5": int((d > 1e-5).sum())}
        json.dump({"scale": m, "unused_columns": unused, "fit": fit, "pass": tag,
                   "note": "effective scales fitted to reproduce the stored test predictions; not the training maxima"},
                  open(args.out, "w"), indent=1)
        return fit

    deltas = [0.06, 0.01, 2e-3, 4e-4, 8e-5, 1.6e-5, 3e-6, 6e-7]
    prev = None
    for ps in range(args.passes):
        t0 = time.time()
        for c in used:
            lo, hi = bounds(c)
            lo, hi = lo * tmax[c], hi * tmax[c]
            if ps == 0 and not args.init:
                m[c], _ = best(c, list(np.exp(np.linspace(np.log(lo), np.log(hi), 120))))
            for dlt in deltas:
                m[c], l = best(c, [min(hi, max(lo, m[c] * x)) for x in np.exp(np.linspace(-dlt, dlt, 31))])
        fit = report(ps)
        print(f"pass {ps}: mean|d| {fit['mean_abs_diff']:.3e}  max|d| {fit['max_abs_diff']:.3e}  "
              f"flips {fit['label_flips_at_0.5']}  rows>1e-5 {fit['rows_abs_diff_gt_1e-5']}  ({time.time()-t0:.0f}s)", flush=True)
        if fit["max_abs_diff"] < 2e-6 or (prev is not None and fit["mean_abs_diff"] >= prev * 0.999 and ps > 3):
            break
        prev = fit["mean_abs_diff"]


if __name__ == "__main__":
    main()
