# FATE kernel proof of concept

Proof of concept for Chapter 6 of the thesis. It validates one deployment
architecture for FATE (flow-aware DCTCP driven by a trained flow-size
classifier) on a real Linux kernel and measures what that architecture costs.
It is **not** a performance claim: the ns-3 results in the thesis remain the
reference for FCT gains.

## Architecture

```
 74-feature row ──► libfate (compiled XGBoost forest, userspace) ──► P(long)
 (host telemetry +                                                     │ > 0.5 ?
  4 previous flows)                                                    ▼
                                                        class = SHORT(2) | LONG(1)
                                                                       │
              setsockopt(SO_MARK) on the new socket, BEFORE connect()  │
                                                                       ▼
 tcp_fate.ko  fate_init():  read sk->sk_mark once, mask 0x3  ──►  cached is_short
              fate_react_to_congestion(): beta from cached is_short
              (predicted-short flows are demoted to long after short_flow_thresh data segments)
```

* **Kernel module** (`net/ipv4/tcp_fate.c`): copy of the FA-DCTCP/OASIS
  accounting (once-per-window alpha, receiver CE state machine, Reno fallback without ECN, same as Linux DCTCP)
  with the class source replaced and the cut rounded exactly like DCTCP's. No inference, no allocation and
  no lookup on the ACK or congestion paths; they read one cached boolean.
  Class values in the masked mark bits: `0` unknown, `1` long, `2` short.
  Unknown (or invalid) marks use `default_class` (long by default). Other
  mark bits are ignored, so policy routing/netfilter can coexist.
* **Reactive demotion** (from FA-DCTCP): `short -> long` once
  `tp->data_segs_out >= short_flow_thresh` (default 1000). Predicted-long flows
  are never promoted. This bounds the damage of a false "short".
* **Predictor** (`predictor/`): the pickled XGBoost model is exported to flat C
  arrays (`tools/export_model.py` -> `src/fate_model.{c,h}`), evaluated by
  `src/libfate.c` (float32, same comparison semantics as XGBoost, NaN follows
  each node's default direction). `fate_classify_socket()` predicts and sets the
  mark. Depends only on libc/libm.
* **Observability**: `/sys/module/tcp_fate/parameters/stat_{pred_short,
  pred_long,unknown,demoted}` count classes once per flow; per-flow state is
  readable with `getsockopt(TCP_CC_INFO)` (`dctcp_ab_ecn` = current class
  is-short, `dctcp_ab_tot` bit0 = class came from the mark, bit1 = demoted).

Why this option (see `net/ipv4/FATE.md` for the other eight): it is the first
recommendation there, keeps XGBoost out of the kernel, and needs no kernel
core changes. The eBPF `connect()` hook variant (FATE.md options 4/5) is
**described, not implemented**: a cgroup `connect4` hook would read a BPF map
filled by a userspace classifier and set the same `SO_MARK`; `tcp_fate.ko`
would not change. If the hook can run after CC init on a target kernel, FATE
needs the lazy first-ACK read described in FATE.md.

Measured results (alpha validation, class hand-off, overhead): [RESULTS.md](RESULTS.md).

**Deployment requirement:** `fate`, like `fadctcp`/`oasis`, sets `TCP_CONG_NEEDS_ECN`. On 7.0 that makes the
sender's SYN carry ECT(1), and a listener whose CC does not need ECN refuses ECN, so the sender falls back to
Reno (`fate-reno`) and FATE is inactive. Run the same CC on the receiver, or use `ip route ... features ecn`.

## The model and its inputs

`predictor/model/model-classification-GPT-102400.pkl`: XGBoost `binary:logistic`,
50 trees, depth <= 10, 20,812 nodes, 74 features (14 host-telemetry signals x
the current flow and 4 previous flows, plus the previous 4 flows' true classes
`flow_size1..4`). Label 1 = long (> 100 KiB). Features are divided by the
training-set column maxima (`predictor/data/scaling.json`, derived from the GPT
dataset by `tools/prepare_rows.py`, which reproduces
`flux-priv/ml/classification/xgboost_util.py`).

Validated (`tools/parity_check.py`, 32,019 GPT test rows):

* compiled C vs `xgboost.Booster.predict`: max |diff| = 0 (bit-identical);
* rebuilt rows vs the probabilities stored in
  `transport-ns3/traces/GPT/individual-classification`: max |diff| = 1.5e-7;
* accuracy 99.36 % at 0.5; FPR (short->long) 1.17 %, FNR (long->short) 0.23 %.

Telemetry collection itself (`/proc` polling, eBPF event probes in
`trace-collector`) is **out of scope**: the PoC replays recorded rows. Its
cost is therefore not part of the overhead numbers and must be stated as a
limitation.

### Replay in experiments

`mininet/fadctcp_dumbbell.py --protocol FATE` gives every flow a feature row
whose real label matches the flow's class (short flows draw "short" rows, long
flows draw "long" rows) so the misclassification rate equals the model's own
error rate on its data. Rows come from `predictor/data/rows_sample.f32`
(2,000 class-balanced test rows, committed) or any matrix passed with
`--fate-rows`. `--fate-mode oracle` marks the true class without the model.
These rows describe GPT-training telemetry, not the Mininet traffic, so the
misprediction rates are inherited, not measured on Mininet (a threat to
validity for Chapter 6).

## Reproducing

Prerequisites: kernel headers for the running kernel, `gcc`, `iproute2`,
`bpftrace` (optional), root for the kernel part. Python venv only for model
export/parity (`predictor/requirements.txt`).

```bash
# 1. userspace predictor + tools
make -C predictor

# 2. (optional) regenerate model code / rows / parity from the pickled model
python3 predictor/tools/export_model.py predictor/model/model-classification-GPT-102400.pkl
python3 predictor/tools/prepare_rows.py --data-root /path/to/GPT --splits test validation
python3 predictor/tools/make_sample.py
python3 predictor/tools/parity_check.py \
        --ns3-traces ../transport-ns3/traces/GPT/individual-classification

# 3. kernel modules (Linux 5.15 ... 7.0; see net/ipv4/fate_compat.h)
make

# 4. self-tests + overhead measurements (root; two netns, unloads modules after)
sudo scripts/run_poc.sh          # results in results/poc-<timestamp>/

# 5. predictor latency (no root)
taskset -c 2 predictor/build/predictor_bench predictor/data/rows_test.f32 10
python3 bench/python_reference_latency.py
```

Manual use:

```bash
sudo insmod net/ipv4/tcp_fate.ko                 # params: default_class, mark_mask, short_flow_thresh
sudo sysctl -w net.ipv4.tcp_ecn=1
# in the application / launcher, before connect():
#   cls = fate_predict_class(row, 0.5f);  fate_set_socket_class(fd, cls);
#   setsockopt(fd, IPPROTO_TCP, TCP_CONGESTION, "fate", 4);
```

Mininet (not installed here; `sudo apt install mininet openvswitch-switch`):

```bash
sudo python3 mininet/fadctcp_dumbbell.py --protocol FATE --seed 42 --output-dir mininet/results/fate-42
sudo python3 mininet/batch_experiment.py --batch-config mininet/configs/batch.yml
```

## Mininet

Installed on the development host: `sudo apt install mininet openvswitch-switch python3-matplotlib`
(Mininet 2.3.0, Open vSwitch 3.3.9). Notes on `mininet/fadctcp_dumbbell.py`:

* **Switch:** OVS runs in `standalone` mode (plain L2 learning switch), so no OpenFlow controller is needed.
* **Congestion control is chosen per socket** (`TCP_CONGESTION`) on sender and receiver. Do **not** write the
  `net.ipv4.tcp_congestion_control` sysctl inside host namespaces: it is refused (EPERM) for restricted algorithms
  and Linux 7.0 leaks a module reference on that path, pinning the module until reboot.
* **FCT** is measured until the receiver has read all data and closed. Earlier versions of this driver timed
  `sendall()`, which returns when the data is in the kernel send buffer; FCTs for flows that fit in the buffer
  (100 KB, 1 MB) were then meaningless.
* Every flow reports the algorithm it really ended with and whether ECN was negotiated; `metrics.json` has a
  `cc_check` section and the driver warns if any flow ran something else (e.g. `fate-reno`).
* `sudo scripts/mininet_smoke.sh` runs all five protocols briefly and prints a summary table. The smoke load is
  light (~5 Mbit/s on 100 Mbit, the queue never builds), so it checks plumbing only.
* **Loaded comparison:** `sudo scripts/mininet_loaded.sh` (about 20 minutes). `mininet/configs/loaded.yml` offers
  ~64 % load on a 50 Mbit bottleneck (600 x 100 KiB + 12 x 5 MiB flows in 30 s). It first runs a 15 s pilot for
  DCTCP and FATE and **aborts** if a flow ran another CC (`fate-reno`), flows did not complete, or the queue never
  built; then the batch (seeds 42-44, all protocols per seed, so drift is not confounded with the protocol), a
  per-run gate (`analysis/check_mininet_run.py`) and a paired comparison against DCTCP
  (`analysis/compare_mininet_paired.py`: per-seed relative change, mean and 95 % t-interval).
  With 3 seeds the intervals are wide; add seeds in `loaded-batch.yml` before concluding anything.
* Senders retry `connect()` if their receiver is not listening yet (the retries are not timed).

## Loss response parameter

`loss_response` (0 = alpha-based, default; 1 = halve like Linux DCTCP) selects the window reduction on packet loss,
per module and at any time. Why it exists: in the 7.0 core the alpha-based `ssthresh()` runs first on every congestion
event and mainline DCTCP overrides it on loss from `set_state(Recovery)` / `CA_EVENT_LOSS`; the modules did not, which
mirrors the ns-3 model (`TcpDctcp::GetSsThresh` serves ECN, recovery and RTO) but differs from kernel DCTCP.
Usage (load time, modprobe, runtime) and the exact semantics are in the top-level README, section "Loss response".
Experiments with loss should state the value used; `scripts/loss_probe.sh` compares both settings with stock DCTCP.

## Kernel compatibility

Linux 7.0 replaced `TCP_ECN_OK` with `TCP_ECN_MODE_*`; `net/ipv4/fate_compat.h`
detects that by macro and also provides `tcp_snd_cwnd()` for < 5.18. All three
modules (`fadctcp`, `oasis`, `fate`) now build on 7.0.0-34; 5.15 was **not**
re-tested. An out-of-tree build has no module BTF (no `vmlinux` for `pahole`),
so tracing uses kprobes, not fentry.

## Layout

| Path | Purpose |
| --- | --- |
| `net/ipv4/tcp_fate.c` | FATE congestion control |
| `net/ipv4/fate_compat.h` | 5.15 .. 7.0 compatibility shims |
| `predictor/src/` | libfate + generated forest |
| `predictor/tools/` | export, row preparation, sampling, parity |
| `predictor/data/` | scaling, model metadata, sample rows |
| `bench/` | predictor latency, `fate_tool` (tests, connect/bulk benchmarks) |
| `scripts/` | `netns_up.sh`, `netns_down.sh`, `run_poc.sh` |
| `mininet/` | driver extended with `FATE` protocol |
| `results/` | raw outputs of PoC runs (see RESULTS.md) |
