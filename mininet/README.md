# Mininet FA-DCTCP experiments

This directory contains the Mininet experiment runner, YAML configurations, a batch runner, and the result-analysis entry point for FA-DCTCP, OASIS, DCTCP, and baseline TCP comparisons.

## Files

- `fadctcp_dumbbell.py` runs one single-switch dumbbell experiment.
- `configs/default.yml` is the default single-run configuration.
- `configs/batch.yml` lists the protocols and seeds for repeated runs.
- `batch_experiment.py` expands one base configuration across all requested protocol/seed combinations.
- `../analysis/analyze_mininet_batch.py` summarizes batch outputs into CSV files and comparison plots.

## Single-run configuration

All experiment parameters are read from a YAML file under `mininet/configs` or from any explicit path passed with `--config`.

Important keys include:

- `protocol`: `FA-DCTCP`, `OASIS`, `DCTCP`, or `TCP`. `TCP` maps to Linux `cubic`.
- `link_speed`: link bandwidth such as `100Mbit` or `1Gbit`.
- `rtt_ms`: round-trip delay in milliseconds.
- `k_packets`: DCTCP/FA-DCTCP/OASIS K translated to the RED ECN threshold in switch packets.
- `buffer_bytes`: RED queue limit/buffer size in bytes.
- `max_queue_size`: Mininet/TCLink maximum queue size for switch links.
- `short_senders` and `long_senders`: number of hosts generating each flow class.
- `short_flows` and `long_flows`: number of flows to schedule.
- `short_size` and `long_size`: flow sizes in bytes.
- `seed`: random seed for repeatable flow schedules.
- `duration`: experiment duration in seconds.
- `output_dir`: directory for `metrics.json`, `flow_results.csv`, queue CSV, and per-flow logs.

Run a single configured experiment with:

```bash
sudo python3 mininet/fadctcp_dumbbell.py --config mininet/configs/default.yml
```

CLI flags can still be used when no YAML file is supplied, for example:

```bash
sudo python3 mininet/fadctcp_dumbbell.py --protocol OASIS --seed 43 --output-dir mininet/results/oasis-seed43
```

## Batch experiments

The batch config has a base `config`, a `protocols` list, and a `seeds` list. The runner creates one output directory per protocol/seed pair and writes the concrete config used by that run beside the results.

```bash
sudo python3 mininet/batch_experiment.py --batch-config mininet/configs/batch.yml
```

Use `--dry-run` to inspect commands without starting Mininet:

```bash
python3 mininet/batch_experiment.py --batch-config mininet/configs/batch.yml --dry-run
```

Result directories are named with identifiers such as:

```text
mininet/results/batch/<run_id>/protocol=fadctcp/seed=42/
mininet/results/batch/<run_id>/protocol=oasis/seed=42/
mininet/results/batch/<run_id>/protocol=dctcp/seed=42/
mininet/results/batch/<run_id>/protocol=tcp/seed=42/
```

## Analysis

After a batch completes, run the analyzer on the batch run directory:

```bash
python3 analysis/analyze_mininet_batch.py mininet/results/batch/<run_id>
```

Choose plot error bars with `--error-bars stdev`, `--error-bars ci`, or `--error-bars none`. Confidence-interval error bars default to 95%; override that with `--confidence`, for example:

```bash
python3 analysis/analyze_mininet_batch.py mininet/results/batch/<run_id> --error-bars ci --confidence 0.99
```

The analyzer writes:

- `analysis/per_run_metrics.csv`: one row per protocol/seed run.
- `analysis/protocol_summary.csv`: mean, standard deviation, and confidence interval per protocol.
- `analysis/seed_best_worst_metrics.csv`: best and worst protocol/value per seed for each metric.
- `analysis/*.png`: bar plots comparing protocols in the canonical FA-DCTCP, OASIS, DCTCP, TCP order for FCT and throughput metrics when `matplotlib` is installed.

If `matplotlib` is unavailable, CSV files are still produced and the script reports that plots were skipped.
