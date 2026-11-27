#!/usr/bin/env python3
"""Dump the per-column scaling (training-set maxima) used by the flux-priv classification pipeline.

Run this wherever the TRAINING files of the model live (e.g. flux-priv/data/ml/awsGPT/training). It reproduces
flux-priv/ml/classification/xgboost_util.py:calculate_scaling() exactly (maximum over all training files, starting
from 0.0, NaN ignored) and writes a scaling.json that predictor/tools/prepare_model_data.py can consume:

  python3 dump_training_scaling.py --training-dir <dir with the training CSVs> --out scaling.json
  # then copy it to predictor/models/awsgpt-102400/scaling.json (replaces the calibrated one) and run
  #   predictor/tools/prepare_model_data.py ...   and   predictor/tools/parity_check.py --model-dir ...
  # parity_check must then report: rows REPRODUCE the stored predictions (max |diff| ~ 1e-7).

If the pipeline also scaled columns that exist only in validation/test files, pass --extra-dir for those.
"""
import argparse, csv, json
from pathlib import Path


def maxima(directory, scale):
    for f in sorted(Path(directory).glob("*.csv")):
        if f.name.startswith("._"):      # macOS AppleDouble metadata files, not data
            continue
        with open(f, newline="") as fh:
            r = csv.DictReader(fh)
            for row in r:
                for k, v in row.items():
                    if k == "index" or v == "":
                        continue
                    x = float(v)
                    if x > scale.get(k, 0.0):
                        scale[k] = x
                    scale.setdefault(k, 0.0)


ap = argparse.ArgumentParser()
ap.add_argument("--training-dir", required=True)
ap.add_argument("--extra-dir", action="append", default=[], help="validation/test dirs: only for columns absent from training")
ap.add_argument("--out", default="scaling.json")
a = ap.parse_args()
scale = {}
maxima(a.training_dir, scale)
train_cols = set(scale)
extra = {}
for d in a.extra_dir:
    maxima(d, extra)
for k, v in extra.items():
    if k not in train_cols:
        scale[k] = v
json.dump({"status": "TRAINING MAXIMA (calculate_scaling)", "source": str(a.training_dir), "scale": scale},
          open(a.out, "w"), indent=1)
print(f"{len(scale)} columns -> {a.out}")
