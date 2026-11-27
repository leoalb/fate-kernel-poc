# Mininet comparison on whole awsGPT runs (2026-10-29)

Data: `results/mininet-awsgpt-20261029-194137/` (`run.log`, `batch/*/replay_comparison*.md`, per-run `metrics.json`,
`flow_results.csv`, `queue_occupancy.csv`); the first batch of the same setup, with the FCT clock started before the FATE prediction, in
`results/mininet-awsgpt-20261029-170934/` (see "Sender clock" below); pilots in `results/mininet-awsgpt-20261029-170058/` (100 Mbit) and
`-170644/` (300 Mbit), the 100 Mbit sensitivity batch in `results/mininet-awsgpt-20261030-113710/`, earlier pilots `-154553` and `-165201` (per-flow-process engine, superseded). Not committed per run:
`flowgen_plan_h1.json`, `flowgen_ports.json`, `flowgen_results_h1.jsonl` (the plan is regenerated from the seed, the JSONL
carries the same fields as `flow_results.csv`).

Setup: the awsGPT model (`predictor/models/awsgpt-102400`, threshold 100 KiB) and the nine test runs of that workload
(`README.md`, "awsGPT run replay"). One replay per run (seeds 42-50 = nine different runs, 1,586-2,402 flows each, 16,943 in
total), the ~90 s idle prefix skipped, time dilation x2, no size cap, one sender host, 300 Mbit bottleneck (htb + RED/ECN,
K = 5 packets) behind 1 Gbit access links, RTT 1 ms, `flow_engine: pool` (one sink process and one threaded sender process,
start lag max <= 6.8 ms in all 36 runs). DCTCP, FA-DCTCP, OASIS and FATE on the identical plan per seed, kernel
7.0.0-38, `loss_response` = 0. All 36 runs passed the gate (all planned flows completed, requested CC with ECN, queue built,
0 `SO_MARK` failures). Offered load is only 58-65 Mbit/s on average (about 20 % of 300 Mbit), but the opening burst
congests the link: queue max 88-1,389 packets, mean 4-79, DCTCP short-flow AFCT 8.9-37.9 ms per run.

Paired change of the per-run mean FCT vs DCTCP (mean over 9 runs, 95 % t-interval; negative = faster):

| size bucket (flows per run) | FA-DCTCP | OASIS | FATE |
|---|---|---|---|
| < 1 KB (312) | +0.1 % ±0.6 | -0.0 % ±0.5 | +0.0 % ±0.6 |
| 1 KB - 100 KiB (224) | -1.0 % ±1.5 | -0.1 % ±1.1 | -0.6 % ±2.0 |
| 100 KiB - 1.4 MB (1,273) | -1.0 % ±1.5 | -0.0 % ±0.2 | +0.0 % ±0.1 |
| 1.4 - 10 MB (60) | -0.2 % ±0.2 | +0.0 % ±0.1 | -0.0 % ±0.2 |
| >= 10 MB (14) | -0.1 % ±0.1 | -0.0 % ±0.1 | -0.1 % ±0.1 |

The FCT here runs from just before `connect()`, after FATE's prediction and `SO_MARK`, for all protocols. `flow_results.csv`
also has `fct_incl_predict_s` (from socket creation, includes the userspace prediction).

* **No protocol is distinguishable from DCTCP, or from each other, in any bucket.** Against FA-DCTCP, FATE is within
  +-1.2 % in every bucket (`replay_comparison_vs_fadctcp.md`). This is a null result at this operating point, not evidence
  that the classes cannot matter.
* **FATE classified 16,943 flows from their own telemetry rows:** 87 long predicted short (0.51 % of all flows), 294 short
  predicted long (1.74 %), 0 `SO_MARK` failures, 0 demotions in the pilot. That is the model's own error profile (the
  short-to-long rate in the 1 KB - 100 KiB bucket is the high one, see `predictor/models/awsgpt-102400/README.md`) and it
  does not show up in any FCT here either.
* **Sender clock.** The first batch (`-170934`, same plan, same seeds) started the FCT clock before the model call and
  `SO_MARK` (mean 39 µs + 7 µs in a Python process under burst contention) and showed FATE +1.0 % ±0.6 on < 1 KB flows
  (mean FCT 5.6 ms: 46 µs is 0.8 %). With the clock moved to just before `connect()` the same bucket reads +0.0 % ±0.6, and
  every other cell of FATE stays within its interval. So that difference was the userspace predictor's latency, i.e. the
  architecture's end-to-end cost, not a congestion-control effect; it is not a property of the kernel module. Both batches
  use identical flow plans and FATE classifications (87 / 294 misclassified); everything else differs only by run-to-run noise.
* **The FA-DCTCP advantage of the earlier window replay (-8.7 % for 100 KiB - 1.4 MB, table below) is absent here (-1.0 %
  ±1.5), and also at 100 Mbit (below).** The two experiments differ in workload (windows of the GPT trace vs whole awsGPT
  runs), in load and in time dilation, so this is not a failed replication, and I have not found which difference matters.
  My first guess, that the earlier runs were more loaded, is contradicted by the 100 Mbit batch, which is more congested than
  the earlier replay and still shows no FA-DCTCP effect.
* **Choice of 300 Mbit:** at 100 Mbit the pilot link stays saturated through the 40 s (DCTCP queue mean 153 packets,
  long-flow AFCT 14.9 s, short AFCT 144 ms) and FCTs are mostly queueing; at 300 Mbit the link congests during the burst and
  drains (queue mean 50, long AFCT 3.5 s, short AFCT 16 ms). In both pilots FATE equals DCTCP (684/684 flows, FATE short AFCT
  143.5 vs 143.5 ms and 15.8 vs 15.6 ms). The 100 Mbit batch was then run as a sensitivity check (next section).
* **`stat_unknown` in the pilot counters** (= number of flows) comes, by my reading, from the sink's accepted sockets, which
  run `fate_init()` with no mark; not verified with a separate counter.

### Sensitivity: 100 Mbit bottleneck

Data: `results/mininet-awsgpt-20261030-113710/`. Same code (clock after the mark), seeds, plans and classifications as the
300 Mbit batch; only `LINK_SPEED=100Mbit`. 36/36 runs completed, 0 failures, 0 wrong-CC flows, start lag max 5.3 ms. The link is
now heavily congested: across the nine runs DCTCP's queue mean is 38-430 packets (300 Mbit: 4-79), p95 125-1,559, short-flow AFCT
28-313 ms, long-flow AFCT 4.2-21.7 s.

Paired change of the per-run mean FCT vs DCTCP (mean over 9 runs, 95 % t-interval):

| size bucket | FA-DCTCP | OASIS | FATE |
|---|---|---|---|
| < 1 KB | +0.2 % ±0.2 | +0.1 % ±0.2 | +0.1 % ±0.1 |
| 1 KB - 100 KiB | -0.0 % ±0.3 | +0.1 % ±0.5 | +0.4 % ±0.4 |
| 100 KiB - 1.4 MB | -0.1 % ±0.1 | -0.0 % ±0.0 | +0.0 % ±0.0 |
| 1.4 - 10 MB | +0.0 % ±0.1 | -0.0 % ±0.0 | +0.0 % ±0.1 |
| >= 10 MB | +0.0 % ±0.0 | -0.0 % ±0.0 | +0.0 % ±0.0 |

* **Same null result, with tighter intervals.** Four times the queueing delay does not separate the protocols: every cell is
  within ±0.5 %. The 300 Mbit null result is therefore not an artefact of a lightly loaded link.
* **This rules out "the earlier FA-DCTCP gain needed more load".** The 100 Mbit runs are more congested than the earlier window
  replay and FA-DCTCP still does not move the 100 KiB - 1.4 MB bucket (-0.1 % ±0.1 against -8.7 %).
* Candidate explanations for the difference from the earlier replay, none tested: the awsGPT flows of that bucket come in
  synchronised bursts from one master sender; under sustained marking α stays near 1, where the short rule's beta barely
  differs from DCTCP's (the same mechanism as in the ns-3 analysis); the earlier replay used x12 dilation, which makes
  flows start further apart. A direct test would be to run the earlier GPT window workload at 300 Mbit, or the awsGPT runs with
  dilation 12.
* FATE's misclassification counts are unchanged (87 / 294), as the plans are identical.

### Sensitivity: time dilation x12 (3 runs)

Data: `results/mininet-awsgpt-20261030-132931/` (`batch.yml` is `mininet/configs/awsgpt-run-batch-d12.yml`: DCTCP, FA-DCTCP, FATE; seeds 42-44;
100 Mbit; `DILATION=12`, pilot skipped, `MIN_QUEUE=1`). Why: the earlier window replay used x12, and I wanted to know whether spreading
the flow starts explains its FA-DCTCP gain. 9/9 runs completed, 0 failures, 0 wrong-CC flows, start lag max <= 6 ms. Each run takes ~15.5 min.
The average offered load falls to 10.1-10.3 Mbit/s (x2: ~60), so the link is mostly idle: queue mean 6.5-23 packets, p95 12-21,
max 455-949 (the opening bursts still build a queue), DCTCP short-flow AFCT 17-53 ms.

Paired change of the per-run mean FCT vs DCTCP (mean over 3 runs, 95 % t-interval; three runs make the intervals wide):

| size bucket | FA-DCTCP | FATE |
|---|---|---|
| < 1 KB | +0.1 % ±0.8 | -0.0 % ±1.6 |
| 1 KB - 100 KiB | +1.0 % ±4.0 | +0.3 % ±2.2 |
| 100 KiB - 1.4 MB | -0.0 % ±0.1 | +0.1 % ±0.2 |
| 1.4 - 10 MB | +0.0 % ±0.4 | +0.2 % ±0.3 |
| >= 10 MB | +0.0 % ±0.1 | -0.1 % ±0.2 |

* **Null again.** Spreading the flows out does not bring back an FA-DCTCP effect in the 100 KiB - 1.4 MB bucket (-0.0 % ±0.1). FATE
  classified 5,479 flows: 17 long predicted short (0.31 %), 66 short predicted long (1.20 %); no `SO_MARK` failures.
* **So neither load (100 Mbit batch) nor dilation (this one) explains the earlier window-replay gain.** What differs is the traffic
  itself. Reading the two result tables, the earlier windows carried far fewer 100 KiB - 1.4 MB flows (212 per run) and many more
  1.4 - 10 MB flows (304 per run) than the awsGPT runs (1,273 and 60), and at x12 they offered 61-94 Mbit/s against 10 Mbit/s here,
  i.e. roughly six to nine times more bytes per second at the original timing. A plausible reading, not tested: FA-DCTCP's gain in
  the earlier runs came from 0.1 - 1.4 MB flows competing against many multi-megabyte flows; in the awsGPT runs those flows mostly
  compete with each other, so the smaller cut has nothing to win. A test would be to rebuild the earlier window workload at the
  same link speed, or to replay the awsGPT runs with its long flows boosted.
* This batch is too small and too lightly loaded to stand alone; it only removes dilation as an explanation.

Limits: one bottleneck speed, RTT and ECN threshold; one sender host (the concurrency of different senders is modelled by
one master sender, as agreed); time dilation x2; the nine runs are different loads, so the intervals describe variation
across runs; the FCT includes the userspace prediction (above); per-flow retransmissions were not recorded.

---

# Mininet comparison on the GPT replay workload (2026-10-23)

Data: `results/mininet-replay-20261023-171107/` (`run.log`, `batch/*/replay_comparison*.md`, per-run `metrics.json` and
`flow_results.csv`). Workload: replay of the GPT test trace (`README.md`, "GPT replay workload"): 8 non-overlapping 10 s
windows (seeds 42-49, 685-1,032 flows each, offered 61-94 Mbit/s on a 100 Mbit RED/ECN bottleneck, K = 5), start times
stretched x12, sizes unscaled, flows above 20 MB dropped (0.4 % of the flows, 28 % of the bytes). Every flow keeps its own
size, true class and feature row. All 32 runs passed the sanity gate (requested CC with ECN, all planned flows completed,
queue built, 0 `SO_MARK` failures). FATE classified 7,205 flows from their own telemetry: 6 long predicted short (0.08 %),
28 short predicted long (0.39 %).

Paired change of the per-run mean FCT vs DCTCP (mean over 8 windows, 95 % t-interval; negative = faster):

| size bucket (flows per run) | FA-DCTCP | OASIS | FATE |
|---|---|---|---|
| < 1 KB (341) | +5.1 % ±2.4 | +2.4 % ±10.6 | +2.5 % ±4.7 |
| 1 KB - 100 KiB (43) | +0.7 % ±2.8 | +3.3 % ±18.3 | +4.8 % ±7.3 |
| **100 KiB - 1.4 MB (212)** | **-8.7 % ±1.0** | +0.2 % ±1.2 | -0.2 % ±0.9 |
| 1.4 - 10 MB (304) | -0.6 % ±1.0 | +0.0 % ±0.5 | +0.0 % ±0.6 |
| >= 10 MB (1, only 4 windows) | +1.5 % ±0.7 | -0.1 % ±1.8 | -1.0 % ±3.1 |

* **FATE is indistinguishable from DCTCP and from OASIS in every bucket.** The model's labels carry no measurable
  benefit on this workload, and the 0.5 % misclassifications do not show up either.
* **FA-DCTCP differs, in the bucket between 100 KiB and 1.4 MB:** 7-10 % faster in all 8 windows (7.0, 7.8, 7.8, 8.7,
  9.9, 8.6, 9.4, 10.4 %), at every load from 61 to 94 Mbit/s, and +5.1 % ±2.4 slower for the tiny (< 1 KB) flows. Mean
  slowdown shows the same. Against FA-DCTCP, FATE is therefore +9.4 % ±1.3 *slower* in that bucket.
* Why (a reading of the code, not tested): FA-DCTCP counts segments, so every flow below about 1.4 MB (1,000 segments) is
  "short" (beta = 2 or 3, a smaller cut), including the 0.1-1.4 MB flows that the 100 KiB label calls long and that FATE
  and OASIS treat like DCTCP (beta = 1). Those flows gain from the smaller cut. The class boundary that helps the
  transport is thus nearer 1 MB than 100 KiB here, which is the same lesson as the ns-3 threshold sweeps.
* **This reverses the earlier synthetic result** (10 seeds, 100 KiB vs 5 MiB flows: FA-DCTCP +6 % slower than DCTCP, FATE
  -6.6 % faster than FA-DCTCP). The workloads differ in the size mix, in the concurrency, and in what the "short" class
  contains (there: exactly 100 KiB flows; here: 3-180 byte control messages and, as long, 0.1-10 MB flows). Do not carry
  either conclusion to the other workload.

Limits: one link speed, RTT and ECN threshold; time-dilated and size-capped replay of one training workload; telemetry rows
are the recorded ones; 8 windows, with different loads, so the intervals describe variation across windows; the 20 MB cap
removes the transfers that dominate the bytes; the tiny-flow differences (+2-5 %) are at the edge of the noise. No loss
occurred on this path that the default `loss_response` could affect (retransmissions were not recorded per flow).

---

# Earlier result: synthetic loaded workload

## Mininet comparison under load, synthetic flows (2026-10-21)

## Result: 10 seeds, DCTCP / FA-DCTCP / OASIS / FATE

Data: `results/mininet-loaded-20261021-181648/` (`run.log`, per-run `metrics.json` and `flow_results.csv`,
`batch/*/paired_comparison*.md`). Setup: `mininet/configs/loaded.yml` (50 Mbit bottleneck, 600 x 100 KiB + 12 x 5 MiB
flows in 30 s, ~64 % offered load, RED/ECN K = 5 packets), Linux 7.0.0-38, seeds 42-51, all protocols on the identical
flow plan per seed, run back to back. All 40 runs passed the sanity gate: every flow ran its requested CC with ECN,
612/612 flows completed in every run, the queue built (mean 3.5 packets, max 83-100). FATE: 6,120 flows tagged,
0 long flows predicted short, 52 short flows predicted long (0.85 %), 0 `SO_MARK` failures.

| protocol | AFCT short (ms) | median short | p95 short | p99 short | AFCT long (s) | long thr (Mbit/s) |
|---|---|---|---|---|---|---|
| DCTCP | 70.4 | 39.8 | 204 | 435 | 1.97 | 23.1 |
| FA-DCTCP | 74.8 | 41.9 | 241 | 479 | 2.00 | 22.8 |
| OASIS | 69.7 | 39.0 | 207 | 406 | 1.99 | 23.0 |
| FATE | 69.7 | 40.3 | 213 | 397 | 1.99 | 22.9 |

Paired relative change of short-flow AFCT (mean over 10 seeds, 95 % t-interval; negative = faster):

| | vs DCTCP | vs FA-DCTCP |
|---|---|---|
| FA-DCTCP | **+6.3 % +-5.6** | - |
| OASIS | -0.9 % +-5.9 | -6.3 % +-7.9 |
| FATE | -1.0 % +-4.4 | **-6.6 % +-4.9** |
| DCTCP | - | -5.4 % +-5.4 |

Other metrics (vs FA-DCTCP, FATE): median -3.1 % +-5.3, p95 -8.3 % +-10.9, p99 -17.0 % +-15.6, long-flow AFCT -0.2 % +-1.0,
long-flow throughput +0.4 % +-1.1; all intervals except short AFCT include zero. Long-flow results are within +-1.4 % for every protocol.

Reading (kept deliberately modest):

* FA-DCTCP (reactive: a flow is short until it has sent 1,000 segments, ~1.4 MB) is **slightly slower than DCTCP**
  (+6 %), while FATE and OASIS, which know the class from the first packet, are **on par with DCTCP** (-1 %).
  FATE vs FA-DCTCP is -6.6 % with an interval that excludes zero (-1.7 % ... -11.5 %): the only comparison I set in
  advance as the one that matters, but the effect is small and rests on 10 seeds. Per seed the sign is mixed
  (FATE vs FA-DCTCP better in 8 of 10 seeds).
* FATE is **indistinguishable from OASIS** (the oracle) here, which fits the 0.85 % misclassification rate.
* The median is barely affected; the mean differences come from the tail (p99 ~ 400-480 ms vs median ~ 40 ms), i.e. from
  a few timer-driven stalls, as in the ns-3 analysis.
* This is one workload point (100 KiB vs 5 MiB flows, one load, one RTT, K = 5). Many metrics x protocols were
  compared and no multiplicity correction was applied. Do not extrapolate the sign or size of the effect, and
  do not read it as evidence on the model's benefit on its own workload: the feature rows are replayed from GPT
  data, label-matched, not derived from this traffic.
* The noise between two runs of the *same* protocol on the same plan was not measured separately; per-seed
  differences of +-10-20 % suggest it is large.

## First run (3 seeds, superseded by the 10-seed result above)

Data: `results/mininet-loaded-20261021-180350/` (`run.log`, per-run `metrics.json`/`flow_results.csv`,
`paired_comparison.md`). Setup: `mininet/configs/loaded.yml` (50 Mbit bottleneck, 600 x 100 KiB + 12 x 5 MiB
flows in 30 s, ~64 % offered load, RED/ECN with K = 5 packets), kernel 7.0.0-38, 3 seeds, identical flow plan
for all protocols per seed. This run produced a real queue (max 23-87 packets per run) and every DCTCP-family
flow ran its requested CC with ECN. **It does not separate the protocols.**

| protocol | AFCT short (ms) | median short | p95 short | p99 short | AFCT long (s) | long thr (Mbit/s) |
|---|---|---|---|---|---|---|
| DCTCP | 68.7 | 39.3 | 171 | 439 | 2.10 | 22.2 |
| FA-DCTCP | 70.1 | 42.5 | 202 | 404 | 2.10 | 22.8 |
| OASIS | 72.2 | 42.2 | 201 | 467 | 2.05 | 22.7 |
| FATE | 70.5 | 39.7 | 209 | 433 | 2.11 | 22.0 |

Paired change of AFCT short vs DCTCP (mean over 3 seeds, 95 % t-interval): FA-DCTCP +2.8 % +-44, OASIS +6.8 % +-76,
FATE +1.9 % +-55. Per seed the sign flips (FATE: +9, +19, -23 %), and at seeds 42/44 the three FA-DCTCP-family
protocols move *together* relative to DCTCP, i.e. the DCTCP run itself is an outlier there. The noise between runs
of the same protocol on the same flow plan (process-spawn timing, 4 cores) is larger than any effect; the interval
widths are +-40-90 %. **Conclusion: no difference is detectable; 3 seeds cannot resolve it.** The updated batch
(10 seeds, DCTCP/FA-DCTCP/OASIS/FATE) and a comparison of FATE against FA-DCTCP are prepared in `scripts/mininet_loaded.sh`.

## What was fixed on the way (all in the original driver)
* the switch->sink port had no rate limiter (RED alone), so no queue ever formed and ECN never acted;
* FCT timed `sendall()` (buffering), not delivery;
* arrivals were drawn as N exponential gaps clamped to the horizon (flows piled up at t = 30 s) and the launcher
  skipped the remainder depending on wall-clock timing;
* the CC was set by a sysctl that is refused inside host namespaces (and leaks a module reference on 7.0).

## Caveats of this particular run
* **TCP (cubic) is not a valid baseline here** and is excluded from the new batch. The sanity gate flagged
  240-347 of its 612 flows per run as `ecn=0`: RED drops non-ECT packets above its threshold, including SYNs; a
  lost SYN costs 1 s and makes Linux retry without ECN, after which that flow's data is dropped too. Cubic's AFCT
  was ~25x DCTCP's (1.8 s vs 69 ms). DCTCP-family senders put ECT(1) on the SYN on 7.0 and are not dropped.
* A few flows never started (`No route to host`, ARP lost in the congested queue): FATE 7 + 2 in two seeds, one flow in
  three other runs. Fixed afterwards with static ARP and a retry in the sender; not yet re-run.
* **Superseded for FATE's classification by the GPT replay workload** (README, "GPT replay workload"): here every flow's
  feature row is borrowed from a recorded flow of the same class, so FATE's errors are the model's per-class rates, not its
  errors on this traffic; the replay gives each flow its own row. The "short" class is exactly 100 KiB = the model's threshold, and FATE's class comes from label-matched replay of
  GPT rows (99.4 % accurate on that data), so FATE behaves like OASIS with rare errors here (2 short flows predicted long
  in the 15 s pilot, none in the batch). Do not read this as evidence for or against FATE's benefit.
* Mean AFCT is dominated by the tail (p99 ~ 400 ms vs median ~ 40 ms).
