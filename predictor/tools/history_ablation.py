#!/usr/bin/env python3
"""What happens to the prediction when the previous flows' sizes are not known yet.

The classifier's input window holds the current flow and the 4 previous flows of the run (featurelib.build_rows).
For the previous flows the class history columns flow_size1..4 (1 = long) are only known once the previous flow
has ENDED. When a prediction is needed at the start of flow i, a previous flow j < i that is still running
(end_j > start_i) has no size yet. The offline evaluation ignores this (it uses the final sizes).

This script finds, with the end times of the flowlets (raw-telemetry/<run>/flow_extraction.csv, joined by flow_id),
how often that happens, and what it does to the predictions under three ways of handling it:

  zero      unfinished flow -> class 0 (NaN -> 0 as in training: "short"); what a naive online collector would do
  skip      the history is the classes of the last 4 flows that HAVE ended (unfinished ones are left out)
  long      unfinished flow -> class 1 (assume long)

Only the class history changes; the other lagged telemetry columns (taken at the start of each previous flow) are
available at prediction time and stay as they are. The model is evaluated through the compiled forest (libfate),
which is bit-identical to xgboost.

  python3 predictor/tools/history_ablation.py --model-dir predictor/models/awsgpt-102400 \
      --test-dir GPT-classification/test-set/test-csv --raw-dir GPT-classification/test-set/raw-telemetry \
      --out results/history-ablation-awsgpt
"""
import argparse, csv, ctypes, json, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from featurelib import build_rows, read_csv  # noqa: E402

HERE = Path(__file__).parent.parent
WINDOW = 5


def run_id(path):
    return Path(path).name.split("-")[0].replace("dataset_", "")


def find_raw(raw_dir, pid):
    for d in sorted(Path(raw_dir).iterdir()):
        if (d / f"dataset_{pid}-master_only_flow_gap_us_1000.csv").exists() and (d / "flow_extraction.csv").exists():
            return d
    raise SystemExit(f"no raw-telemetry directory for {pid}")


def end_times_ns(raw, flow_ids, start_ns):
    """end of each flowlet in ns: its start_ts_ns + (end_time - start_time) from flow_extraction.csv."""
    dur = {}
    with open(raw / "flow_extraction.csv", newline="") as f:
        for r in csv.DictReader(f):
            dur[int(r["flow_id"])] = (float(r["end_time"]) - float(r["start_time"])) * 1e9
    return np.array([s + dur[int(fid)] for fid, s in zip(flow_ids, start_ns)])


def metrics(prob, label, thr):
    pred = prob > thr
    long_ = label == 1
    n_long, n_short = long_.sum(), (~long_).sum()
    return {
        "n": int(len(label)),
        "accuracy": float((pred == long_).mean()),
        "short_to_long": float((pred & ~long_).sum() / max(n_short, 1)),     # share of the short flows
        "long_to_short": float((~pred & long_).sum() / max(n_long, 1)),      # share of the long flows
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--test-dir", required=True)
    ap.add_argument("--raw-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold", type=float, default=0.5, help="probability threshold of the classifier")
    ap.add_argument("--size-threshold", type=int, default=102400)
    ap.add_argument("--lib")
    ap.add_argument("--delay-us", type=float, default=0.0,
                    help="extra time after a flowlet's last packet before its class is known: an online collector only "
                         "learns that a flowlet ended after the inactivity gap (1000 us for these traces)")
    a = ap.parse_args()

    md = Path(a.model_dir)
    names = json.load(open(md / "model_meta.json"))["feature_names"]
    scale = json.load(open(md / "scaling.json"))["scale"]
    lib = ctypes.CDLL(a.lib or str(HERE / "build" / md.name / "libfate.so"))
    lib.fate_predict_proba.restype = ctypes.c_float
    lib.fate_predict_proba.argtypes = [ctypes.POINTER(ctypes.c_float)]
    nfeat = len(names)
    hist_idx = [names.index(f"flow_size{k}") for k in range(1, WINDOW)]

    def predict(M):
        out = np.empty(len(M))
        for i in range(len(M)):
            row = np.ascontiguousarray(M[i], dtype=np.float32)
            out[i] = lib.fate_predict_proba(row.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        return out

    # all0 / all1: the whole class history forced to 0 / 1 for EVERY flow (bounds how much the model relies on it)
    variants = ["offline", "zero", "skip", "long", "all0", "all1"]
    rows_out, all_prob, all_label, all_flag, per_k = [], {v: [] for v in variants}, [], [], np.zeros(WINDOW - 1)
    n_total = n_any = 0
    for f in sorted(p for p in Path(a.test_dir).glob("*.csv") if not p.name.startswith("._")):
        pid = run_id(f)
        h, d = read_csv(f)
        X, label, raw_size = build_rows(h, d, scale, names, a.size_threshold)
        start = d[:, h.index("start_ts_ns")]
        end = end_times_ns(find_raw(a.raw_dir, pid), d[:, h.index("flow_id")], start) + a.delay_us * 1000.0
        n = len(label)
        cls = label.astype(np.float32)
        Xs = {v: X.copy() for v in variants[1:]}
        Xs["all0"][:, hist_idx] = 0.0
        Xs["all1"][:, hist_idx] = 1.0
        unfinished_any = np.zeros(n, dtype=bool)
        for i in range(n):
            ended = []                                    # classes of the previous flows that have ended, newest first
            for k in range(1, WINDOW):
                j = i - k
                if j < 0:
                    continue
                if end[j] <= start[i]:
                    ended.append(cls[j])
                else:
                    unfinished_any[i] = True
                    per_k[k - 1] += 1
                    Xs["zero"][i, hist_idx[k - 1]] = 0.0
                    Xs["long"][i, hist_idx[k - 1]] = 1.0
            # skip: the last 4 flows that have ended, scanning further back than the window if needed
            hist, j = [], i - 1
            while len(hist) < WINDOW - 1 and j >= 0 and i - j <= 200:
                if end[j] <= start[i]:
                    hist.append(cls[j])
                j -= 1
            for k in range(WINDOW - 1):
                Xs["skip"][i, hist_idx[k]] = hist[k] if k < len(hist) else 0.0
        prob = {"offline": predict(X)}
        for v in variants[1:]:
            prob[v] = predict(Xs[v])
        m = {v: metrics(prob[v], label, a.threshold) for v in variants}
        rows_out.append({"run": pid, "flows": n, "flows_with_unfinished_history": int(unfinished_any.sum()),
                         **{f"{v}_{k}": m[v][k] for v in variants for k in ("accuracy", "short_to_long", "long_to_short")}})
        for v in variants:
            all_prob[v].append(prob[v])
        all_label.append(label)
        all_flag.append(unfinished_any)
        n_total += n
        n_any += int(unfinished_any.sum())
        print(f"{pid}: {n} flows, {int(unfinished_any.sum())} with an unfinished previous flow "
              f"({100 * unfinished_any.mean():.1f} %)", flush=True)

    label = np.concatenate(all_label)
    flag = np.concatenate(all_flag)
    summary = {"threshold": a.threshold, "delay_us": a.delay_us, "flows": int(n_total), "flows_with_unfinished_history": n_any,
               "share_with_unfinished_history": n_any / n_total,
               "unfinished_by_lag": {f"flow_size{k + 1}": float(per_k[k] / n_total) for k in range(WINDOW - 1)},
               "all_flows": {}, "flows_with_unfinished": {}, "flows_without_unfinished": {}}
    for v in variants:
        p = np.concatenate(all_prob[v])
        summary["all_flows"][v] = metrics(p, label, a.threshold)
        summary["flows_with_unfinished"][v] = metrics(p[flag], label[flag], a.threshold)
        summary["flows_without_unfinished"][v] = metrics(p[~flag], label[~flag], a.threshold)
        p0 = np.concatenate(all_prob["offline"])
        summary.setdefault("vs_offline", {})[v] = {
            "decisions_changed": int(((p > a.threshold) != (p0 > a.threshold)).sum()),
            "decisions_changed_among_unfinished": int(((p > a.threshold) != (p0 > a.threshold))[flag].sum()),
            "mean_abs_prob_diff_unfinished": float(np.abs(p - p0)[flag].mean()),
            "max_abs_prob_diff": float(np.abs(p - p0).max()),
        }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    json.dump(summary, open(out / "summary.json", "w"), indent=1)
    with open(out / "per_run.csv", "w", newline="") as w:
        cw = csv.DictWriter(w, fieldnames=list(rows_out[0]))
        cw.writeheader()
        cw.writerows(rows_out)

    print(f"\n{n_total} flows; {n_any} ({100 * n_any / n_total:.1f} %) have at least one unfinished flow among the 4 previous")
    print("share of flows whose k-th previous flow is unfinished: " +
          ", ".join(f"k={k + 1}: {100 * per_k[k] / n_total:.1f} %" for k in range(WINDOW - 1)))
    for part in ("all_flows", "flows_with_unfinished", "flows_without_unfinished"):
        print(f"\n{part}")
        for v in variants:
            r = summary[part][v]
            print(f"  {v:8s} n={r['n']:6d}  accuracy {100 * r['accuracy']:6.2f} %  short->long {100 * r['short_to_long']:6.2f} %  "
                  f"long->short {100 * r['long_to_short']:6.2f} %")
    print("\nagainst the offline predictions")
    for v in variants[1:]:
        r = summary["vs_offline"][v]
        print(f"  {v:8s} decisions changed {r['decisions_changed']} (of {n_any} flows with unfinished history), "
              f"mean |dp| on those {r['mean_abs_prob_diff_unfinished']:.4f}, max |dp| {r['max_abs_prob_diff']:.3f}")


if __name__ == "__main__":
    main()
