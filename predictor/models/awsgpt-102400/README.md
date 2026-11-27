# awsGPT model (threshold 100 KiB)

Second compiled model of the FATE predictor. The first one (`predictor/model/`, GPT dataset, 74 features) backs all
results published before 2026-10-29; this one is trained on the **awsGPT** workload (distributed GPT fine-tuning on
several cloud VMs; one test CSV = one run).

## Provenance
* Model: `GPT-classification/model-results-threshold-100K-awsGPT/model-classification-awsGPT-102400.pkl` (copied here as
  `model.pkl`), produced by the flux-priv `xgboost_learn_union` pipeline: XGBoost `binary:logistic`, 50 trees, depth <= 10,
  5-flow window. Training report: `TRAINING_REPORT.txt`, `training-metrics.csv`, `class-distribution.csv`.
* Data: 73,446 training / 15,036 validation / **17,041 test** flows (71 % long, label = size > 102,400 B); the test set
  is 9 runs (`test-csv/dataset_pid*-master_only_flow_gap_us_1000.csv`, flows of the master process, flowlet gap 1000 us).
  The raw telemetry of each run (packet, polling and eBPF event traces; `raw-telemetry/`) is the source of those CSVs
  and is **not** used here. The test CSVs differ from the older dataset build in the raw-telemetry folders only in
  `cuda_collective`, `tt_cuda_collective` (blanked) and the added `cuda_collective_seen`; the test-CSV version is the
  one the model was evaluated on (using the old columns makes the reproduction 50x worse).
* Compiled with `predictor/tools/export_model.py`: 11,488 nodes (135 KiB), 174 features, `fate_model.{c,h}`.
  Build: `make -C predictor MODEL_DIR=models/awsgpt-102400` -> `predictor/build/awsgpt-102400/`.

## Features (174 = 34 columns x 5 flows + 4)
34 columns of the CSV (all except the target `flow_size`) in the current flow and the 4 previous flows of the same run
(suffix 1..4), plus the true classes of the previous 4 flows (`flow_size1..4`; the flux-priv code of that date named the
history after the target). Telemetry: CPU/GPU allocation events (`cpu_allocations`, `cuda_allocations`,
`cuda_collective[_seen]`, `kcache`), their time-to values (`tt_*`), TCP events (`sendto`, `tcpsendmsg`, `write`,
`tcp_queue`), host counters (`networkin/out_delta`, disk, `stime/utime_ticks_delta`, `vm*`, `memavailable_bytes`) and
`gap_us`. Identifier-like columns also present: `flow_id` (dataset ordinal), `start_time`/`start_ts_ns` (absolute time),
`src_port`, `dst_port`, `dst_ip` (worker id).

What the model uses (total gain, lags merged): `tt_cuda_collective` 44 % (time since the last CUDA collective call),
`vmrss_bytes` 11 %, `networkin_delta` 11 %, `gap_us` 10 %, `dst_ip` 6 %, `tt_tcp_queue` 5 %; the identifier-like columns
together 7.6 %; the previous classes 0.1 %. Its `start_time` splits are boundaries between *training runs* (the model
partly knows which run a flow came from), which cannot generalise to new runs. 139 of the 174 features carry splits.

## Quality
Reported by the training pipeline at the F1-optimal threshold of each split (test: 0.582, accuracy 97.79 %, short->long
276/4918 = 5.6 %, long->short 101/12123 = 0.8 %); the rebuilt rows give 4642 / 276 / 100 / 12023 at the same threshold
(one flow differs, a probability tie). At the fixed threshold 0.5: accuracy 97.76 %, **short->long 5.98 %** (294 of 4,918),
long->short 0.72 % (87 of 12,123). Errors by size: < 1 KB 0.3 %, **1 KB-100 KiB 14.1 % (predicted long)**,
100 KiB-1.4 MB 0.7 %, > 1.4 MB 0.3 %. Per-run accuracy 96.1-99.2 %. Choose the threshold on validation data; the test-set F1
threshold above is optimistic (the validation one is 0.680).

## Scaling: exact (training maxima)
The pipeline divides every column by its training-set maximum. `scaling.json` holds those maxima, computed with
`predictor/tools/dump_training_scaling.py` over the **39 training runs** (`GPT-classification/training`, 73,446 flows =
the model's training set). With them the rebuilt rows reproduce the probabilities the pipeline stored for the 9 test runs
(`reference_predictions.csv`) with **max |diff| = 3e-8, 0 rows above 1e-5, 0 label flips** (`parity_check.py` says
"rows REPRODUCE the stored predictions"), and the compiled C forest is bit-identical to xgboost (max |diff| = 0).

History, for the record: before the training files were available, `predictor/tools/calibrate_scaling.py` fitted the scales
to the stored predictions (mean error 0.0025, 23 labels flipped). It could not become exact: some scales are not
identifiable from test data (e.g. `networkin_delta`: fitted 1.2e8, true 8.6e8; `disk_read_bytes_delta` is all zero in the
test set). `start_time`, which looked like the culprit, was within 2 % of its true value. Keep the tool only as a fallback.

## Files
| file | in git | purpose |
|---|---|---|
| `model.pkl`, `fate_model.{c,h}`, `model_meta.json` | yes | model and its compiled form |
| `scaling.json` | yes | exact training-set column maxima (see above) |
| `reference_predictions.csv` | yes | probabilities stored by the training pipeline (17,041) |
| `replay_trace.csv` | yes | every flow of the 9 runs: pid=run, time_us since the run's first flow, bytes, label, `rowidx` |
| `rows_sample.f32`, `rows_sample.meta.csv` | yes | 1,000 class-balanced rows (synthetic workload / demos) |
| `rows_test.f32`, `rows_test.meta.csv` | **no** | all 17,041 rows (11.9 MB); regenerate with `prepare_model_data.py` |
| `TRAINING_REPORT.txt`, `training-metrics.csv`, `class-distribution.csv` | yes | training pipeline output |

Regenerate: `python3 predictor/tools/prepare_model_data.py --model-dir predictor/models/awsgpt-102400 --test-dir <test-csv>
--reference-dir <testPrediction-...>`; check: `python3 predictor/tools/parity_check.py --model-dir predictor/models/awsgpt-102400`.
