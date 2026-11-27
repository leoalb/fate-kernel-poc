# FATE PoC results (Linux 7.0.0-38, Intel i3-8100, 2026-10-20)

Raw data: `results/poc-20261020-180630/` (self-tests, connect cost, probes, bulk, memory;
final build), `results/alpha-validation-20261020-173903.csv` (builds 0/A/B) and
`results/alpha-validation-stageC-20261020.csv` (final build C). Tables are re-created with
`python3 scripts/summarize_poc.py results/<run>`.

Setup: two netns joined by a veth pair, 1 Gbit htb bottleneck with RED/ECN marking
(K = 20 packets), sender on CPU 2, receiver on CPU 3, **CPU governor `powersave`**
(not tuned), `tcp_ecn=1`. **The receiver's listener runs the same congestion control as
the sender in every measurement** (see "Deployment requirement").

> **Supersedes the 2026-10-13 results.** Those used modules that lacked
> `TCP_CONG_NEEDS_ECN` and computed alpha incorrectly, and a cubic receiver, so
> the callback, bulk and CPU numbers were not valid. The statement that "the FA-DCTCP family
> loses ~8 % to stock dctcp and retransmits nothing" was wrong: stock `dctcp` was in fact
> running its Reno fallback (`dctcp-reno`) because the cubic receiver refused ECN.

## 0. What was wrong with alpha, and what fixed it

Defects found in all three modules (`fadctcp`, `oasis`, `fate`), checked against the
mainline 7.0 `tcp_dctcp.c` and the core TCP code:

1. no `TCP_CONG_NEEDS_ECN`: the receiver never gets `CA_EVENT_ECN_IS_CE/NO_CE`, so it
   echoes ECE RFC 3168-style (until CWR) instead of DCTCP's exact per-packet state, and
   `tcp_init_congestion_control()` clears the ECT that `init()` had set;
2. alpha updated on every ECE ACK mid-window (and the window counters reset each time);
3. `in_ack_event` ignored ACKs without ECE/window-update, so alpha decayed only occasionally;
4. no receiver CE state machine; `init` did not check that ECN was negotiated.

Builds compared (bulk flow, 8 s, 3 runs, medians; "marked" = fraction of packets the RED
qdisc CE-marked during that run):

| build | what it is |
|---|---|
| 0 | original modules |
| A | 0 + `TCP_CONG_NEEDS_ECN` only |
| B | A + once-per-window alpha on every ACK + receiver CE machine + Reno fallback |
| C | B + DCTCP-identical rounding of the cut (final) |

| build | CC | receiver CC | CC at end | ECN | Mbit/s | retrans | alpha p50 | alpha mean | marked (RED) | cwnd |
|---|---|---|---|---|---|---|---|---|---|---|
| 0 | dctcp | same | dctcp | 1 | 807 | 0 | 0.053 | 0.069 | 0.0136 | 44 |
| 0 | fadctcp | same | fadctcp | 1 | 825 | 0 | **0.218** | 0.219 | 0.0054 | 33 |
| 0 | oasis | same | oasis | 1 | 826 | 0 | **0.218** | 0.220 | 0.0054 | 38 |
| 0 | fate | same | fate | 1 | 824 | 0 | **0.219** | 0.216 | 0.0054 | 39 |
| A | fadctcp | same | fadctcp | 1 | 857 | 0 | **0.220** | 0.224 | 0.0054 | 35 |
| A | oasis | same | oasis | 1 | 818 | 0 | **0.208** | 0.213 | 0.0054 | 36 |
| A | fate | same | fate | 1 | 946 | 0 | **0.227** | 0.233 | 0.0053 | 34 |
| B | dctcp | same | dctcp | 1 | 798 | 0 | 0.049 | 0.062 | 0.0135 | 44 |
| B | fadctcp | same | fadctcp | 1 | 796 | 0 | 0.024 | 0.032 | 0.0097 | 40 |
| B | oasis | same | oasis | 1 | 797 | 0 | 0.025 | 0.027 | 0.0097 | 39 |
| B | fate | same | fate | 1 | 797 | 0 | 0.026 | 0.035 | 0.0097 | 37 |
| **C** | dctcp | same | dctcp | 1 | 818 | 0 | 0.056 | 0.070 | 0.0136 | 37 |
| **C** | fadctcp | same | fadctcp | 1 | 813 | 0 | 0.047 | 0.061 | 0.0139 | 41 |
| **C** | oasis | same | oasis | 1 | 817 | 0 | 0.059 | 0.063 | 0.0137 | 39 |
| **C** | fate | same | fate | 1 | 815 | 0 | 0.070 | 0.067 | 0.0136 | 39 |

Reading:

* **The flag alone does not fix alpha** (build A): alpha stays at ~0.22 against 0.05 for stock
  DCTCP, because the update logic (defects 2 and 3) was also wrong. Build A is also unsafe on
  its own: against a receiver that refuses ECN it keeps running with no ECN feedback
  (cwnd 1123, no fallback).
* Build B fixes alpha's computation but still sits about half of DCTCP's alpha, with fewer marks
  and a smaller window: the original code rounded the *result* of the reduction down
  (`floor(cwnd*(1-alpha/2))`), which at cwnd ~ 40 and small alpha cuts one segment more than
  DCTCP's `cwnd - (cwnd*alpha >> 11)`.
* **Build C is statistically indistinguishable from stock DCTCP on long flows** (beta = 1):
  marked fraction 0.0136-0.0139 vs 0.0136, mean alpha 0.061-0.067 vs 0.070,
  813-817 vs 818 Mbit/s, 0 retransmissions. 3 runs per cell, so differences of a few percent are
  not resolved. The alpha spread between runs is large (p50 0.047-0.070), also for stock DCTCP.

## 1. Architecture validation (kernel self-test, 15/15 PASS on build C)

`tcp_fate.ko` reads the class from `SO_MARK` in `init()`; the mark set before `connect()`
is visible there on 7.0.

| Case | default_class=long | default_class=short |
|---|---|---|
| no mark | long | short |
| mark LONG / SHORT | long / short | long / short |
| invalid class (3) | default | default |
| foreign mark bits only (0x100) | default | default |
| SHORT or LONG + foreign bits (0x102, 0xff01) | short / long | short / long |

Reactive demotion (`short_flow_thresh` = 100 segments, 50 MB per flow): the predicted-short
flow was demoted to long, the predicted-long flow was untouched, `stat_demoted` rose by 1.
`stat_*` counters count every socket whose CC initialises, including the receiver's accepted
sockets (which carry no mark and so count as `unknown`).

## 2. Predictor latency per flow

| Predictor | mean | p50 | p99 |
|---|---|---|---|
| libfate (compiled C, 74 features, 50 trees), hot loop, 320k calls | 3.29 us | 3.28 us | 4.63 us |
| libfate inside `fate_tool connbench` (random row, cold caches) | 4.7 us | 4.7 us | ~6 us |
| Python xgboost `inplace_predict` (1 thread) | 142 us | 137 us | 299 us |
| Python xgboost `predict(DMatrix)` | 376 us | 364 us | 559 us |

0.31 M predictions/s per core. Bit-identical to xgboost on 32,019 rows (`predictor/tools/parity_check.py`).

awsGPT model (2026-10-29, 174 features, 11,488 nodes, 135 KiB node table, same machine, pinned CPU 2, `powersave`):

| Predictor | mean | p50 | p99 |
|---|---|---|---|
| libfate (compiled C), hot loop, 170k calls | 2.72 us | 2.70 us | 3.89 us |
| Python xgboost `inplace_predict` (1 thread) | 140 us | 135 us | 301 us |
| Python xgboost `predict(DMatrix)` | 566 us | 554 us | 747 us |

0.37 M predictions/s per core. Bit-identical to xgboost on 17,041 rows (`parity_check.py --model-dir predictor/models/awsgpt-102400`).
(Measured 2026-10-09 on 7.0.0-34; userspace code unchanged.)

## 3. Flow-setup cost (median of per-run p50, 3 runs x 20,000 connections, veth, us)

| cc | mode | predict | SO_MARK | connect() | predict+mark+connect() |
|---|---|---|---|---|---|
| cubic | none | - | - | 14.95 | 14.98 |
| fadctcp | none | - | - | 14.85 | 14.89 |
| oasis | none | - | - | 14.73 | 14.76 |
| fate | none (unknown mark) | - | - | 14.68 | 14.71 |
| fate | mark | - | 1.57 | 14.84 | 16.43 |
| fate | predict | 4.71 | 1.63 | 15.55 | 22.01 |

* A CC module costs nothing measurable at `connect()` (within ~0.3 us of cubic).
* FATE's setup overhead is **about 7 us per flow** (4.7 predict + 1.6 `setsockopt` + ~0.7 extra in
  `connect()`, probably cache eviction by the 244 KiB forest), all in userspace before `connect()`.
* In-kernel `init()` (kprobe, 40,400 calls each; compare only against each other): fadctcp 473 ns,
  oasis 480 ns, **fate 483 ns**. The probe overhead dominates.

## 4. Congestion-control fast path

Per-callback latency during a 10 s, 1 Gbit bulk flow with the receiver on the same CC
(kprobe + kretprobe: **absolute values are dominated by probe overhead**, only ratios mean anything;
counts include the receiver's sockets):

| callback | dctcp | fadctcp | oasis | fate |
|---|---|---|---|---|
| alpha update (in_ack_event) | 552 ns | 553 | 569 | **528** |
| ssthresh | 817 | 803 | 1050 | 813 |
| cwnd_event | 525 | 516 | 537 | 505 |
| set_state | 616 | 655 | 707 | 562 |

FATE is within noise of stock DCTCP and FA-DCTCP in every callback (the one visible outlier is OASIS
`ssthresh`, 1050 ns, a single 10 s run each). Classification is not on this path.

Bulk transfer, 3 runs of 10 s per variant, no probes (kernel CPU = system+irq+softirq ticks of the
whole machine per GB, both namespaces, so very noisy):

| variant | Mbit/s median (min-max) | retrans | kernel ticks/GB median (min-max) |
|---|---|---|---|
| dctcp (stock) | 792 (773-822) | 0 | 153 (114-221) |
| fadctcp | 800 (774-826) | 0 | 186 (143-197) |
| oasis | 821 (784-829) | 0 | 215 (109-371) |
| fate, marked long | 821 (785-920) | 0 | 209 (92-216) |
| fate, marked short | 805 (799-836) | 0 | 191 (152-242) |

No difference between the algorithms is detectable (ranges overlap; the CPU measure is too coarse to
resolve per-ACK costs of tens of nanoseconds).

## 5. Memory

| Item | Size |
|---|---|
| per-socket CC state, `struct fate` | 32 B of 104 B available (`ICSK_CA_PRIV_SIZE`); FA-DCTCP 28 B, OASIS 32 B |
| loaded module (core) | fate 16,384 B; fadctcp, oasis 12,288 B |
| `libfate.so` text | 255 kB, of which the forest node table is 243 KiB (20,812 nodes x 12 B) |

## Deployment requirement: both ends need an ECN-requiring CC

Since Linux 7.0 a `TCP_CONG_NEEDS_ECN` sender puts **ECT(1) on its SYN**. In `tcp_ecn_create_request()`
a listener then accepts the ECN setup only if its own CC needs ECN (or the route has the `ecn`
feature). A cubic receiver refuses it; the sender then correctly runs its Reno fallback
(`dctcp-reno`, `fate-reno`; confirmed in the runs: `ecn=0`, ~1,500-1,900 retransmissions, FATE
inactive). So the receiver host must run `dctcp`/`fadctcp`/`oasis`/`fate` too (or use
`ip route ... features ecn`). The Mininet driver now sets the CC per socket on both ends because
the `sysctl` default cannot be changed from a non-init namespace for non-restricted algorithms.

## Caveats

* kprobe numbers include probe overhead; fentry was unavailable (no module BTF in out-of-tree builds).
* Three runs per cell. The kernel-CPU metric and alpha both vary a lot between runs.
* **Loss path** (`loss_response`, default 0 = alpha-based): on loss (entering Recovery) the modules apply the
  alpha-based reduction by default, whereas mainline DCTCP halves the window; `loss_response=1` selects halving
  (README, "Loss response"). No losses occurred in these runs, so all numbers here are independent of the setting.
* Only inference and hand-off are measured. Collecting the 74 telemetry features is excluded;
  rows are replayed (label-matched) from GPT data, not from the test traffic.
* `powersave` governor, one machine, one kernel, no Mininet end-to-end run, no 5.15 build.
