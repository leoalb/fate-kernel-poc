#!/usr/bin/env python3
"""Summarize and plot Mininet batch experiment results."""

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

METRICS = [
    "afct_short_s",
    "p95_fct_short_s",
    "p99_fct_short_s",
    "afct_long_s",
    "throughput_short_mbps",
    "throughput_long_mbps",
]

# Lower flow-completion time is better; higher throughput is better.
METRIC_GOALS = {
    "afct_short_s": "min",
    "p95_fct_short_s": "min",
    "p99_fct_short_s": "min",
    "afct_long_s": "min",
    "throughput_short_mbps": "max",
    "throughput_long_mbps": "max",
}

PROTOCOL_ORDER = ["FA-DCTCP", "OASIS", "FATE", "DCTCP", "TCP"]
PROTOCOL_ALIASES = {
    "fadctcp": "FA-DCTCP",
    "fa-dctcp": "FA-DCTCP",
    "oasis": "OASIS",
    "fate": "FATE",
    "dctcp": "DCTCP",
    "tcp": "TCP",
    "cubic": "TCP",
}


def canonical_protocol(row):
    protocol = str(row.get("protocol", row.get("cc_algo", "unknown")))
    return PROTOCOL_ALIASES.get(protocol.lower(), protocol)


def protocol_sort_key(protocol):
    try:
        return (0, PROTOCOL_ORDER.index(protocol))
    except ValueError:
        return (1, protocol)


def load_runs(results_dir: Path):
    rows = []
    for metrics_path in sorted(results_dir.glob("**/metrics.json")):
        data = json.loads(metrics_path.read_text())
        data["protocol"] = canonical_protocol(data)
        data["metrics_path"] = str(metrics_path)
        data["run_dir"] = str(metrics_path.parent)
        rows.append(data)
    if not rows:
        raise SystemExit(f"no metrics.json files found below {results_dir}")
    return rows


def write_csv(path: Path, rows, fieldnames):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def confidence_z(confidence: float) -> float:
    if not 0.0 < confidence < 1.0:
        raise SystemExit("--confidence must be between 0 and 1")
    return statistics.NormalDist().inv_cdf(0.5 + confidence / 2.0)


def aggregate(rows, confidence: float):
    grouped = defaultdict(list)
    for row in rows:
        grouped[canonical_protocol(row)].append(row)
    out = []
    for protocol, items in sorted(grouped.items(), key=lambda pair: protocol_sort_key(pair[0])):
        row = {"protocol": protocol, "runs": len(items)}
        for metric in METRICS:
            vals = [float(item.get(metric, 0.0)) for item in items]
            stdev = statistics.stdev(vals) if len(vals) > 1 else 0.0
            row[f"{metric}_mean"] = statistics.fmean(vals) if vals else 0.0
            row[f"{metric}_stdev"] = stdev
            row[f"{metric}_ci"] = confidence_z(confidence) * stdev / math.sqrt(len(vals)) if len(vals) > 1 else 0.0
        out.append(row)
    return out


def best_worst_by_seed(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.get("seed", "unknown")].append(row)

    out = []
    for seed, items in sorted(grouped.items(), key=lambda pair: str(pair[0])):
        for metric in METRICS:
            values = []
            for item in items:
                if metric in item:
                    values.append((canonical_protocol(item), float(item[metric])))
            if not values:
                continue
            goal = METRIC_GOALS[metric]
            best_value = min(v for _, v in values) if goal == "min" else max(v for _, v in values)
            worst_value = max(v for _, v in values) if goal == "min" else min(v for _, v in values)
            out.append({
                "seed": seed,
                "metric": metric,
                "goal": goal,
                "best_protocols": ";".join(sorted(protocol for protocol, value in values if value == best_value)),
                "best_value": best_value,
                "worst_protocols": ";".join(sorted(protocol for protocol, value in values if value == worst_value)),
                "worst_value": worst_value,
            })
    return out


def plot(agg_rows, output_dir: Path, error_bars: str):
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    protocols = [r["protocol"] for r in agg_rows]
    for metric in METRICS:
        means = [float(r[f"{metric}_mean"]) for r in agg_rows]
        yerr = None if error_bars == "none" else [float(r[f"{metric}_{error_bars}"]) for r in agg_rows]
        fig, ax = plt.subplots(figsize=(8, 4.5))
        ax.bar(protocols, means, yerr=yerr, capsize=4 if yerr else 0)
        ax.set_title(f"{metric.replace('_', ' ')} (error: {error_bars})")
        ax.set_ylabel(metric)
        ax.grid(axis="y", alpha=0.25)
        fig.tight_layout()
        fig.savefig(output_dir / f"{metric}.png", dpi=160)
        plt.close(fig)
    return True


def main():
    parser = argparse.ArgumentParser(description="Analyze Mininet batch results")
    parser.add_argument("results_dir", help="Batch output directory containing per-run metrics.json files")
    parser.add_argument("--output-dir", default=None, help="Where to write CSV files and plots")
    parser.add_argument("--error-bars", choices=["stdev", "ci", "none"], default="stdev", help="Error bars for plots: standard deviation, confidence interval, or none")
    parser.add_argument("--confidence", type=float, default=0.95, help="Confidence level used when --error-bars=ci")
    args = parser.parse_args()

    results_dir = Path(args.results_dir)
    output_dir = Path(args.output_dir) if args.output_dir else results_dir / "analysis"
    output_dir.mkdir(parents=True, exist_ok=True)

    rows = load_runs(results_dir)
    per_run_fields = ["protocol", "cc_algo", "seed", "duration_s", "short_flow_count", "long_flow_count", *METRICS, "run_dir", "metrics_path"]
    write_csv(output_dir / "per_run_metrics.csv", rows, per_run_fields)

    agg_rows = aggregate(rows, args.confidence)
    aggregate_fields = ["protocol", "runs"] + [f"{metric}_{suffix}" for metric in METRICS for suffix in ("mean", "stdev", "ci")]
    write_csv(output_dir / "protocol_summary.csv", agg_rows, aggregate_fields)

    seed_extremes = best_worst_by_seed(rows)
    write_csv(output_dir / "seed_best_worst_metrics.csv", seed_extremes, ["seed", "metric", "goal", "best_protocols", "best_value", "worst_protocols", "worst_value"])
    plotted = plot(agg_rows, output_dir, args.error_bars)

    print(json.dumps({"runs": len(rows), "output_dir": str(output_dir), "plots": plotted, "error_bars": args.error_bars, "confidence": args.confidence}, indent=2))


if __name__ == "__main__":
    main()
