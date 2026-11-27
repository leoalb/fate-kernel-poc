"""Shared feature construction for models trained with the flux-priv classification pipeline
(flux-priv/ml/classification/xgboost_util.py): scale every non-target column by a per-column maximum, replace the
target by its binary class (1 = long, size > threshold), build a window of the current flow and the previous
window-1 flows of the same run, drop the current class, NaN -> 0. Standard library + numpy only.
"""
import csv
from pathlib import Path

import numpy as np

TARGET = "flow_size"


def read_csv(path):
    with open(path, newline="") as f:
        r = csv.reader(f)
        header = next(r)
        rows = [[float(v) if v != "" else np.nan for v in row] for row in r]
    return header, np.array(rows, dtype=np.float64).reshape(-1, len(header))


def build_rows(header, data, scale, feature_names, threshold, window=5, target=TARGET):
    """-> (float32 matrix n x len(feature_names), labels (1 = long), raw target sizes).

    `scale` maps column -> divisor (the training-set maximum). Columns missing from `scale`, or with divisor 0,
    produce 0 (0/0 -> NaN -> 0, as in the training pipeline)."""
    ti = header.index(target)
    raw = data[:, ti].copy()
    label = (raw > threshold).astype(np.float64)
    n = len(raw)
    cols = {}
    for j, c in enumerate(header):
        if c == "index":
            continue
        if c == target:
            cols[c] = label
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                cols[c] = data[:, j] / scale.get(c, 1.0)
    feats = {}
    for k in range(window):
        for c, v in cols.items():
            if k == 0 and c == target:
                continue
            sh = np.full(n, np.nan)
            if k < n:
                sh[k:] = v[: n - k]
            feats[c if k == 0 else f"{c}{k}"] = sh
    zero = np.zeros(n)
    m = np.stack([np.nan_to_num(feats.get(nm, zero), nan=0.0, posinf=0.0, neginf=0.0) for nm in feature_names], axis=1)
    return m.astype(np.float32), label, raw


def base_columns(feature_names, header, target=TARGET):
    """feature name -> base column it was derived from (None for the class history)."""
    cols = sorted([c for c in header if c != "index"], key=len, reverse=True)
    out = []
    for nm in feature_names:
        g = None
        for c in cols:
            if nm == c or (nm.startswith(c) and nm[len(c):].isdigit()):
                g = c
                break
        out.append(g)
    return out
