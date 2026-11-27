# FATE kernel proof of concept

Linux kernel implementation of **FA-DCTCP**, **OASIS** and **FATE**, three flow-aware variants of DCTCP, and a
userspace flow-size predictor (compiled XGBoost) that tells the kernel, before a connection starts, whether the flow
will be short or long.

This repository is the **proof of concept of Chapter 6, "Transport-Level Insights"**, of the PhD thesis
*Observability-Driven Transport for Data Center Networks* (Leonardo Alberro, Universidad de la República / PEDECIBA).
The thesis chapters before it show, in the ns-3 simulator, that flow-size knowledge available at flow creation helps
a DCTCP-derived congestion control (Chapter 5, OASIS and FATE) and that such knowledge can be predicted from host
telemetry before a flow starts (Chapter 4, XGBoost). This repository answers the two questions a simulator cannot:

1. Can the mechanism be built **in a real operating system**, with the real TCP stack and ECN feedback loop?
2. What does it **cost**: prediction latency, connection-setup cost, per-packet cost and memory, compared with the
   flow completion times it is meant to improve?

> **Scope.** It validates one architecture and measures its overheads. The completion-time gains
> of flow-aware transport are those of the thesis's ns-3 evaluation. The Mininet replays here
> show that the kernel implementations behave like the DCTCP family they derive from (see "Results").

## What is implemented

| Piece | Where | What it does |
|---|---|---|
| `tcp_fadctcp.ko` (FA-DCTCP) | `net/ipv4/tcp_fadctcp.c` | DCTCP whose congestion response depends on a *reactive* short/long class (segments sent). |
| `tcp_oasis.ko` (OASIS) | `net/ipv4/tcp_oasis.c` | Same response, class supplied by an *oracle* at connection start (here: the destination port range). |
| `tcp_fate.ko` (FATE) | `net/ipv4/tcp_fate.c` | Same response, class *predicted* by the classifier and read once from `SO_MARK` in `init()`; predicted-short flows are demoted to long after a segment threshold. |
| `libfate` (predictor) | `predictor/src/libfate.c` | Evaluates an XGBoost forest exported to flat C arrays; bit-identical to XGBoost. About 2.7 us per flow. |
| Model export and feature tools | `predictor/tools/` | pickle to C, feature rows, parity check, missing-history ablation. |
| Mininet experiments | `mininet/`, `scripts/`, `analysis/` | Dumbbell with RED/ECN bottleneck, replay of recorded flows, paired statistics. |

The response rule of all three modules is `cwnd <- cwnd * (1 - alpha^beta / 2)`, with `beta = 1` for long flows
(plain DCTCP) and, for short flows, `beta = 2` if `alpha > 0.6` and `beta = 3` otherwise.

```
 feature row ──► libfate (compiled forest, userspace) ──► P(long) > 0.5 ?
 (host telemetry +                                              │
  4 previous flows)                                 class = SHORT | LONG
                                                                │
                       setsockopt(SO_MARK) on the new socket, BEFORE connect()
                                                                ▼
 tcp_fate.ko   fate_init(): read the mark once  ──►  cached is_short  ──►  beta in the ACK / congestion callbacks
```

The kernel never runs inference. Unknown or invalid marks use a default class (long, i.e. plain DCTCP); a refused ECN
setup falls back to Reno; a predicted-short flow that turns out long is demoted. Details and design alternatives:
[docs/FATE-POC.md](docs/FATE-POC.md) and [net/ipv4/FATE.md](net/ipv4/FATE.md).

## Results (summary)

Everything below was measured on one machine (Intel Core i3-8100, 4 cores, Ubuntu 24.04, Linux 7.0.0-38, CPU governor
`powersave`, not tuned). Full tables, setup and caveats: [docs/RESULTS.md](docs/RESULTS.md) (kernel, overheads) and
[docs/RESULTS-MININET.md](docs/RESULTS-MININET.md) (Mininet).

* **Architecture validated.** 15/15 kernel self-test checks (mark handling, default class, foreign mark bits,
  demotion). The exported forest equals XGBoost exactly on 17,041 test rows. Alpha of the final modules matches stock
  DCTCP (marked fraction 0.0136-0.0139 vs 0.0136; 813-817 vs 818 Mbit/s; 0 retransmissions).
* **Overheads.** Inference 2.7 us (p99 3.9 us) in C against 140-566 us in Python; about 7 us per flow added at connection
  setup (measured with an earlier 74-feature model); `fate_init()` about 0.5 us; ACK and congestion callbacks within noise
  of DCTCP; 32 bytes of the 104 available per connection; 135 KiB for the forest.
* **Against flow completion times.** The 7 us is below 0.3 % of the median FCT of every flow-size bucket in the Mininet
  replay (3.5 ms for flows under 1 KB). On a data-center RTT of the order of 100 us (an assumption, not measured) the
  compiled predictor would be about 7 % of a one-RTT flow, and an interpreted one would exceed it.
* **Previous-flow limitation.** The model's input includes the class of the four previous flows, known only when those
  flows end. For 18.9 % of the test flows (38.1 % if a flow counts as finished only after its 1 ms idle gap) one of the
  four predecessors is still running at the flow's start. Filling the missing class in three ways changes at most one of
  17,041 decisions; forcing the whole class history to a constant changes 17 (0.1 %), so this model barely uses it
  (`predictor/tools/history_ablation.py`, `results/history-ablation-awsgpt/`). This does not transfer automatically to
  models that rely on it.
* **Transport behavior (null result).** In Mininet replays of nine recorded runs (36 executions per bottleneck speed),
  FATE, OASIS, FA-DCTCP and DCTCP differ by at most about 1 % in every flow-size bucket (95 % intervals of the order of
  1 %), at 300 Mbit/s, at 100 Mbit/s, and with the time stretched twelve-fold. An earlier replay of a different GPT trace
  set showed FA-DCTCP 8.7 % faster for 100 KiB-1.4 MB flows; the awsGPT runs do not reproduce it, and why is not resolved
  (limitation).

## Repository layout

```
net/ipv4/            kernel modules (tcp_fadctcp.c, tcp_oasis.c, tcp_fate.c), fate_compat.h (5.15..7.0), FATE.md
Makefile             builds the three modules against the running kernel
predictor/
  src/               libfate + the legacy 74-feature model (GPT dataset)
  models/awsgpt-102400/   the 174-feature model used for the Mininet replays (model, compiled C, scaling, replay trace)
  tools/             export_model.py, prepare_model_data.py, parity_check.py, featurelib.py, history_ablation.py, ...
bench/               predictor_bench, fate_tool (kernel self-tests and connect/bulk benchmarks), Python reference latency
scripts/             run_poc.sh (kernel tests and overheads), mininet_*.sh (experiments), netns_*.sh, validation scripts
mininet/             fadctcp_dumbbell.py (topology + driver), flowgen_{sender,sink}.py (flow engine), gpt_replay.py, configs/
analysis/            sanity gates and paired statistics for the Mininet runs
docs/                FATE-POC.md (design), RESULTS.md, RESULTS-MININET.md, KERNEL-MODULES.md (build and driver reference)
results/             raw outputs of every experiment cited in the docs
patches/             Kconfig/Makefile snippet for building the modules inside a kernel tree
```

## Requirements

Linux with kernel headers for the running kernel, `gcc`, `make` and `iproute2` (kernel modules and predictor); root
for loading modules and for the namespace and Mininet experiments. Mininet 2.3 and Open vSwitch for the replays. Python 3
with `numpy` for the tools; `xgboost` only to re-export the model or run the parity check
(`predictor/requirements.txt`). Measured on Linux 7.0.0-38 (the modules also compile against the 7.0.0-42 headers); the modules are written to build back to 5.15 through
`net/ipv4/fate_compat.h` but 5.15 was not retested.

**The receiver must run an ECN-requiring congestion control too** (`dctcp`, `fadctcp`, `oasis` or `fate`), or the route
must enable ECN; otherwise Linux 7.0 refuses ECN on the SYN and the sender falls back to Reno.

## Quick start

```bash
make                                              # kernel modules (net/ipv4/*.ko)
make -C predictor                                 # legacy model: predictor/build/
make -C predictor MODEL_DIR=models/awsgpt-102400  # awsGPT model: predictor/build/awsgpt-102400/

# no root: predictor latency, and the flow generator on loopback with the awsGPT model
taskset -c 2 predictor/build/awsgpt-102400/predictor_bench predictor/models/awsgpt-102400/rows_sample.f32 10
python3 mininet/tests/test_flowgen_local.py --fate-model-dir predictor/models/awsgpt-102400

# root: kernel self-tests and overhead measurements in two network namespaces (modules are unloaded afterwards)
sudo scripts/run_poc.sh                           # results in results/poc-<timestamp>/
```

Manual use of FATE from any program, before `connect()`:

```c
cls = fate_predict_class(row, 0.5f);               /* libfate */
fate_set_socket_class(fd, cls);                    /* setsockopt(SO_MARK) */
setsockopt(fd, IPPROTO_TCP, TCP_CONGESTION, "fate", 4);
```

## Reproducing the thesis numbers

| Thesis item | Command | Raw results |
|---|---|---|
| Alpha validation vs DCTCP | `scripts/validate_alpha.sh`, `scripts/validate_alpha_stages.sh` | `results/alpha-validation-*.csv` |
| Self-test, predictor latency, setup cost, callbacks, memory | `sudo scripts/run_poc.sh` | `results/poc-20261020-180630/` |
| Loss response (`loss_response`) | `sudo scripts/loss_probe.sh` | `results/loss-probe-*/` |
| Synthetic loaded workload (10 seeds) | `sudo scripts/mininet_loaded.sh` | `results/mininet-loaded-20261021-181648/` |
| GPT window replay (earlier model) | `sudo scripts/mininet_replay.sh` | `results/mininet-replay-20261023-171107/` |
| awsGPT run replay, **main batch, 300 Mbit/s** | `sudo LINK_SPEED=300Mbit scripts/mininet_awsgpt.sh` | `results/mininet-awsgpt-20261029-194137/` |
| awsGPT, first batch (FCT clock before the prediction) | same, with `start` instead of `conn_start` in `fct_s` (`flowgen_sender.py`, `run_flow`) | `results/mininet-awsgpt-20261029-170934/` |
| awsGPT, 100 Mbit/s sensitivity | `sudo LINK_SPEED=100Mbit scripts/mininet_awsgpt.sh` | `results/mininet-awsgpt-20261030-113710/` |
| awsGPT, time stretch x12 (3 runs) | `sudo SKIP_PILOT=1 MIN_QUEUE=1 DILATION=12 LINK_SPEED=100Mbit BATCH=mininet/configs/awsgpt-run-batch-d12.yml scripts/mininet_awsgpt.sh` | `results/mininet-awsgpt-20261030-132931/` |
| Missing previous-flow class | `python3 predictor/tools/history_ablation.py --model-dir predictor/models/awsgpt-102400 --test-dir <test-csv> --raw-dir <raw-telemetry> --out results/history-ablation-awsgpt/delay-0us` (`--delay-us 1000` for the second row) | `results/history-ablation-awsgpt/` |

The awsGPT batches take roughly 1.5 to 2 hours (300 and 100 Mbit/s) and 2.5 hours (stretch x12); the awsGPT replays need `rows_test.f32` and `replay_trace.csv` (see "Data"). Each run directory holds the
configuration, `metrics.json` and per-flow `flow_results.csv`; `run.log` has the sanity gate and the paired comparison.
Absolute paths in the raw logs were replaced by `<repo>`, and the user name and host name of the measurement machine by
`user` and `host`; nothing else in the results was edited. Per-flow flow-generator plans and result JSONL files were left
out (the plan is regenerated from the seed; the JSONL repeats `flow_results.csv`).

## Data included and not included

Included: both compiled models and their pickles, the exact feature-scaling vectors, a class-balanced sample of feature
rows, the replay trace and the stored reference predictions of the awsGPT model (flow sizes, start times and scaled
telemetry-derived features of the nine test runs), and the raw outputs of all experiments.

Not included: the raw telemetry and the training and test CSVs of the workloads (the feature rows of the test runs,
`rows_test.f32`, are regenerated from the test CSVs with `predictor/tools/prepare_model_data.py`, and the replays need
them), and the telemetry collector that produces them. In the PoC the feature rows are produced offline and read from a
file by flow index; collecting them online is **not** implemented, and its cost is not part of the reported overheads.
Model provenance, features and error profile: [predictor/models/awsgpt-102400/README.md](predictor/models/awsgpt-102400/README.md).
The pickled models are included for reproducibility; load pickles only from sources you trust.

## Limitations

* Telemetry collection is not measured; rows are replayed from files.
* One host, one kernel (7.0), the default `powersave` governor; in-kernel timings used kprobes, whose cost dominates
  absolute values, so only comparisons between modules are meaningful.
* The classifier's errors are the model's own on its test runs (5.98 % of short flows predicted long, 0.72 % of long flows
  predicted short at threshold 0.5), not tuned for transport.
* The Mininet scenario is a single sender and a single bottleneck at modest average load; it does not stress the
  conditions of the ns-3 evaluation.
* `loss_response` defaults to the alpha-based reduction on loss, as in the ns-3 model, whereas mainline DCTCP halves the
  window (`docs/KERNEL-MODULES.md`); no loss occurred in the reported experiments.

## License

GPL-2.0 (the kernel modules derive from Linux's DCTCP); see [LICENSE](LICENSE). Files carry SPDX identifiers.

## Citation

To be added when the thesis is published.
