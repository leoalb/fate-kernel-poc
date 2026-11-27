# Kernel modules, predictor models and Mininet driver: reference

Detailed reference for the modules (`fadctcp`, `oasis`, `fate`), their build and installation, the two predictor models,
the `loss_response` parameter and the Mininet experiment driver. The overview, the layout and how to reproduce the thesis
numbers are in the top-level [README](../README.md).

## What is implemented

This repository provides Linux TCP congestion-control modules, `fadctcp`,
`oasis` and `fate`, built by reusing DCTCP-style ECN accounting and changing only the
congestion response formula:

- EWMA update (per-window):
  - `alpha = (1-g)*alpha + g*F`
- Congestion window scaling:
  - `cwnd = cwnd * (1 - alpha^beta / 2)`

`beta` is flow-aware:

- Long flow: `beta = 1` (DCTCP-equivalent scaling)
- Short flow:
  - `beta = 2` when `alpha > 0.6`
  - `beta = 3` otherwise

Both implementations keep normal TCP behavior for slow start and additive
increase in congestion avoidance, and only change multiplicative decrease
behavior during congestion. FA-DCTCP classifies short flows using transmitted
data segments. OASIS is a separate oracle-assisted variant that classifies each
flow once at connection initialization from its destination port: ports
`20000-29999` are short flows by default and all other ports are long flows.

## FATE (prediction-assisted) proof of concept

`net/ipv4/tcp_fate.c` is the third module: it uses FA-DCTCP's response rule,
but the short/long class comes from a trained XGBoost model running in
userspace (`predictor/`), handed to the kernel through `SO_MARK` before
`connect()`, with FA-DCTCP's segment counter as a demotion safety net. The
PoC, its architecture, how to reproduce it and its limitations are documented
in [docs/FATE-POC.md](FATE-POC.md). Design alternatives:
[net/ipv4/FATE.md](../net/ipv4/FATE.md).

The three modules set `TCP_CONG_NEEDS_ECN`, so **the receiver must run an ECN-requiring congestion control
too** (see docs/FATE-POC.md), and their alpha accounting matches Linux DCTCP.

All three modules build on Linux 7.0 (and are written to keep building on
5.15 through `net/ipv4/fate_compat.h`).

## Predictor models

Two compiled XGBoost models can back the userspace predictor. They are built side by side; the model is chosen at
build time and at run time by its directory:

| model | directory | workload / features | nodes | latency (compiled C, mean) |
|---|---|---|---|---|
| GPT (legacy, all results before 2026-10-29) | `predictor/src` + `predictor/model` + `predictor/data` | GPT dataset, 74 features | 20,812 | 3.3 us |
| **awsGPT** | `predictor/models/awsgpt-102400/` | awsGPT runs (9 test runs, 17,041 flows), 174 features | 11,488 | 2.7 us |

```bash
make -C predictor                                  # legacy model  -> predictor/build/
make -C predictor MODEL_DIR=models/awsgpt-102400   # awsGPT model   -> predictor/build/awsgpt-102400/
# prepare the awsGPT rows / replay trace (needs the test CSVs; the exact scaling.json is in the directory)
python3 predictor/tools/prepare_model_data.py --model-dir predictor/models/awsgpt-102400 --test-dir <test-csv> --reference-dir <testPrediction-...>
python3 predictor/tools/parity_check.py --model-dir predictor/models/awsgpt-102400   # C vs xgboost (must be 0) and rows vs stored predictions
```

The compiled forest is bit-identical to xgboost for both models, and the awsGPT feature rows (scaled with the training
maxima of its 39 training runs) reproduce the probabilities stored by the training pipeline on all 17,041 test flows (max
difference 3e-8, no label flips). Everything about this model (provenance, features, error profile, caveats) is in
`predictor/models/awsgpt-102400/README.md`.

### awsGPT run replay (Mininet)

One test CSV is one run of the workload (a master process sending to 9 workers), so one replay = one run from one
sender; the seed selects the run (`seed mod 9`, seeds 42-50 cover all nine). Every flow keeps its size, true class and
its own feature row.

```bash
make && make -C predictor MODEL_DIR=models/awsgpt-102400
sudo scripts/mininet_awsgpt.sh        # pilot gate, then 9 runs x 4 protocols (~110 min)
sudo python3 mininet/fadctcp_dumbbell.py --config mininet/configs/awsgpt-run-replay.yml --protocol FATE --seed 42
```

**Flow engine.** The per-flow helpers of the driver start one Python process per flow and one per receiver; that cannot
follow this workload's opening burst (190 new flows in one second made flows start up to 7 s late in the pilot, and the
start-lag gate rejected the run). `flow_engine: pool` (set in the awsGPT config; default for other workloads stays `process`)
runs ONE sink process (`mininet/flowgen_sink.py`, every planned port in one `epoll` loop) and ONE sender process per host
(`mininet/flowgen_sender.py`, a thread per flow started at its planned time). A flow does the same as before: per-socket CC,
FATE prediction + `SO_MARK`, connect with untimed retries, send, `shutdown`, FCT until the sink closes. Measured start lag with a
stand-in network: max 1.3 ms for the first 381 flows of a run (burst included). Local test without root:
`python3 mininet/tests/test_flowgen_local.py [--fate-model-dir predictor/models/awsgpt-102400]`. The `predict` time reported by
the pool sender includes Python thread contention during bursts; the predictor latency is in `docs/RESULTS.md`.

`mininet/configs/awsgpt-run-replay.yml`: `replay_mode: run`, `replay_dilation: 2` (start times stretched x2: ~12 flows/s,
60 Mbit/s offered on average), 100 Mbit bottleneck (htb + RED/ECN on the switch->sink port) with a 1 Gbit access link
(`access_speed`) so that the single sender can exceed it, the idle first ~90 s of each run skipped, no flow cap. Offered
load follows the real run: a ~10 s opening burst, then steady traffic. The sizes are 0.5 MB-typical (67 % of the flows
are 100 KiB-1.4 MB), unlike the earlier GPT trace.

## GPT replay workload (Mininet)

The synthetic Mininet workload (fixed 100 KiB and 5 MiB flows) cannot test the model: FATE's feature rows had to be
borrowed from recorded flows with the same class. The **GPT replay** workload replays the flows of the GPT test split
themselves, so each flow keeps its own size, start time, true class **and its own feature row** (the model's real
errors, including those near the threshold, show up in the transport results).

```bash
# once: feature rows and the replay trace from the GPT dataset
python3 predictor/tools/prepare_rows.py --data-root /path/to/GPT --splits test
python3 predictor/tools/make_replay_trace.py --data-root /path/to/GPT      # -> predictor/data/gpt_replay_test.csv
make && make -C predictor
sudo scripts/mininet_replay.sh                                              # ~85 min, 8 windows x 4 protocols
# a single run:
sudo python3 mininet/fadctcp_dumbbell.py --config mininet/configs/gpt-replay.yml --protocol FATE --seed 42
```

How the trace becomes a workload (`mininet/gpt_replay.py`, parameters in `mininet/configs/gpt-replay.yml`):

* 8 GPT senders map to Mininet hosts `h1..h8`; all flows go to the sink over a 100 Mbit bottleneck (RED/ECN). Each of the 8
  files is really a separate run of the workload; replaying them as concurrent senders is a modelling choice that adds
  concurrency (confirmed acceptable by the author), not a reconstruction of one experiment.
* A **window** of `replay_window_s` = 10 trace-seconds is replayed with its start times stretched by
  `replay_dilation` = 12 (the 8 senders offer about 1.2 Gbit/s at original timing; stretched, 50-95 Mbit/s).
  Sizes are never scaled, so classes keep their meaning relative to the 100 KiB threshold.
* The trace is **not stationary** (busy and quiet training phases; 10 s windows differ by more than 10x in load).
  The trace is cut into non-overlapping slots; slots whose offered load is within `replay_min_mbps..replay_max_mbps`
  are eligible and seed *s* replays eligible slot *s mod N*, so different seeds are different, non-overlapping windows
  (8 eligible slots, seeds 42-49), and every protocol of a seed gets the same window. The criterion uses only the
  workload, never protocol results.
* Flows above `replay_max_flow_bytes` (20 MB) are **dropped** (0.4 % of the flows but 28 % of the trace's bytes;
  they are single bulk transfers that would occupy the 100 Mbit link for seconds) and counted in `metrics.json`
  (`workload`). This changes the byte mix; say so when reporting.
* The workload is bimodal: 43 % of the flows are under 100 KiB, almost all of them 3-180 byte control messages whose
  FCT is a handshake and one RTT, and 55 % are above 100 KiB (mostly 0.1-10 MB). There is no concurrency cap on long
  flows (the trace decides), and the driver's OASIS port classes follow the true label.
* `analysis/compare_replay_paired.py` reports FCT per **size bucket** (< 1 KB, 1 KB-100 KiB, 100 KiB-1.4 MB,
  1.4-10 MB, >= 10 MB; 1.4 MB is where FA-DCTCP's 1,000-segment reactive threshold ends), mean slowdown (FCT over
  RTT + size/rate), paired changes with 95 % intervals, each window's load, and FATE's classification errors.

Limits: the replay is a *time-dilated, size-capped* copy of one training workload, run on one link, one RTT and one
ECN threshold; the telemetry features are the recorded ones (collecting them live is not implemented).

## Loss response (`loss_response`)

Each module (`tcp_fadctcp`, `tcp_oasis`, `tcp_fate`) has a `loss_response` parameter that selects how the
window is reduced on **packet loss** (fast recovery and RTO). It does not touch the ECN response, the alpha
accounting or the flow classification.

| value | name | behaviour on loss |
|---|---|---|
| `0` (default) | alpha-based | `cwnd * (1 - alpha^beta / 2)`, the same rule as for ECN. This is what the ns-3 model does (`TcpDctcp::GetSsThresh` serves ECN, recovery and RTO), so kernel and ns-3 results are comparable. |
| `1` | halve | `max(cwnd / 2, 2)` like Linux DCTCP (RFC 8257 s.3.5): the alpha-based `ssthresh()` stays the ECN response and is overridden from `set_state(Recovery)` and `CA_EVENT_LOSS`; undo uses `loss_cwnd` as `dctcp_cwnd_undo()` does. |

Why it matters: alpha is small in steady state (about 0.05 in the 1 Gbit tests), so with the default a loss
cuts a window of 40 packets to about 39, while Linux DCTCP cuts it to 20. Use `1` when comparing against kernel
DCTCP (or any experiment with real loss that should follow the RFC), keep `0` to reproduce the ns-3 results.

```bash
# at load time
sudo insmod net/ipv4/tcp_fate.ko loss_response=1
sudo modprobe tcp_fate loss_response=1            # installed module

# persistently (modprobe)
echo 'options tcp_fate loss_response=1' | sudo tee /etc/modprobe.d/tcp_fate.conf

# at runtime (takes effect at the next loss event; the value is not cached per socket)
echo 1 | sudo tee /sys/module/tcp_fate/parameters/loss_response
cat /sys/module/tcp_fate/parameters/loss_response
modinfo -p net/ipv4/tcp_fate.ko | grep loss_response
```

Notes: values other than `0`/`1` are rejected (`EINVAL`). The parameter is **module-wide** (it applies to every
socket of that module, not per connection) and each module has its own copy (`tcp_fadctcp`, `tcp_oasis`,
`tcp_fate`). Set it before an experiment starts and record it with the results. In-tree builds expose the same
parameter. Check the effect with `sudo scripts/loss_probe.sh` (random loss through netem; `*-halve` rows should
look like stock `dctcp`, `*-alpha` rows should keep a larger window).

## Files

- `net/ipv4/tcp_fadctcp.c`
  - FA-DCTCP congestion-control implementation
- `net/ipv4/tcp_oasis.c`
  - OASIS congestion-control implementation with startup-time oracle
    classification from destination ports
- `net/ipv4/tcp_fate.c`
  - FATE: class predicted in userspace and passed through `SO_MARK`
- `net/ipv4/fate_compat.h`
  - kernel-version shims shared by the three modules
- `patches/fadctcp-kconfig-makefile.snippet`
  - required kernel tree build-system entries

## Compatibility target

Designed for Linux `5.15.161-generic` and above.

## From clone to selecting FA-DCTCP or OASIS

The following procedure builds FA-DCTCP and OASIS as kernel modules and selects one as
the system-wide TCP congestion-control algorithm. Run it on the machine that
will execute the experiments. Building a kernel can take significant time and
disk space.

## Option A: build an out-of-tree `.ko` module

This is the quickest development and testing path because it does not require
building or rebooting into a complete kernel. The module must be rebuilt for
each target kernel.

### 1. Install matching kernel headers and build tools

On Debian or Ubuntu, install headers for the currently running kernel:

```bash
sudo apt update
sudo apt install -y build-essential linux-headers-"$(uname -r)"
```

### 2. Clone and compile

Replace `<repository-url>` with this repository's Git URL:

```bash
git clone <repository-url> fate-kernel-poc
cd fate-kernel-poc
make
```

To build against a kernel other than the running kernel, provide its prepared
build directory explicitly:

```bash
make KDIR=/path/to/linux/build
```

The generated modules are `net/ipv4/tcp_fadctcp.ko` and
`net/ipv4/tcp_oasis.ko`. Verify their metadata and kernel-version dependency
before loading them:

```bash
modinfo net/ipv4/tcp_fadctcp.ko
modinfo net/ipv4/tcp_oasis.ko
modinfo -F vermagic net/ipv4/tcp_fadctcp.ko
modinfo -F vermagic net/ipv4/tcp_oasis.ko
uname -r
```

If a previous build failed, remove its intermediate objects before rebuilding:

```bash
make clean
make
```

Likewise, rebuild the module after pulling source updates; an already-generated
`.ko` is not updated until `make` runs again.

### 3. Load the module with `insmod`

```bash
sudo insmod net/ipv4/tcp_fadctcp.ko
sudo insmod net/ipv4/tcp_oasis.ko
```

If `insmod` reports `Invalid parameters`, inspect the kernel log with
`sudo dmesg | tail`. A message such as `does not implement required ops`
usually means that an older `.ko` was loaded; run `make clean && make` and load
the newly generated file.

The optional FA-DCTCP short-flow threshold can be supplied while loading the
module:

```bash
sudo insmod net/ipv4/tcp_fadctcp.ko short_flow_thresh=1000
```

OASIS classifies flows from the destination port once, when the socket's
congestion-control state is initialized. The default short-flow port range is
`20000-29999`, matching the Mininet driver, while ports outside that range are
long flows. The range can be changed at load time:

```bash
sudo insmod net/ipv4/tcp_oasis.ko short_port_min=20000 short_port_max=29999
```

The repository Makefile also provides `make load`, which builds and invokes
`insmod` for both modules, and `make unload`, which invokes `rmmod tcp_oasis`
and `rmmod tcp_fadctcp`.

### 4. Select and verify FA-DCTCP or OASIS

```bash
sudo sysctl -w net.ipv4.tcp_ecn=1
sudo sysctl -w net.ipv4.tcp_congestion_control=fadctcp
# or select the oracle-assisted variant:
# sudo sysctl -w net.ipv4.tcp_congestion_control=oasis
sysctl net.ipv4.tcp_available_congestion_control
sysctl net.ipv4.tcp_congestion_control
```

To unload it later, first select another congestion-control algorithm so that
new sockets do not retain a module reference:

```bash
sudo sysctl -w net.ipv4.tcp_congestion_control=cubic
sudo rmmod tcp_oasis
sudo rmmod tcp_fadctcp
```

### Out-of-tree module takeaways

- **Kernel match is mandatory:** a `.ko` is tied to the kernel ABI and build
  configuration represented by `KDIR`. Copying one `.ko` between unrelated
  kernel releases commonly fails with `invalid module format` or unresolved
  symbols. Build it against the exact target kernel headers/source.
- **Kernel headers may not be enough:** distribution header packages normally
  support external modules, but a custom kernel needs a configured and prepared
  tree (`make modules_prepare`). With `CONFIG_MODVERSIONS=y`, a full kernel
  build may also be needed to produce a usable `Module.symvers`.
- **`insmod` is not persistent:** it loads the exact file for the current boot
  and does not install dependency metadata. For persistent deployment, copy the
  module under `/lib/modules/$(uname -r)/extra/`, run `sudo depmod -a`, and use
  `modprobe tcp_fadctcp` (plus `/etc/modules-load.d/` if it should load at boot).
- **Secure Boot applies:** unsigned external modules may be rejected. Sign the
  module with a trusted Machine Owner Key or disable Secure Boot according to
  the system's security policy.
- **Kernel APIs can change:** this implementation targets Linux 5.15.161 and
  newer, but an external module still has to compile against the specific
  target kernel. Future kernel API changes may require source adjustments.
- **In-tree builds remain preferable for production:** integrating the source
  into the kernel Kconfig/Makefile provides reproducible kernel packaging and
  avoids managing an external module separately.

## Option B: integrate and build a complete kernel

### 1. Install build dependencies

On Debian or Ubuntu:

```bash
sudo apt update
sudo apt install -y build-essential bc bison flex git libelf-dev \
  libncurses-dev libssl-dev dwarves
```

### 2. Clone this repository

Replace `<repository-url>` with this repository's Git URL:

```bash
git clone <repository-url> fate-kernel-poc
cd fate-kernel-poc
FADCTCP_REPO="$PWD"
```

### 3. Obtain a compatible Linux kernel tree

The example below uses upstream Linux 5.15.161. A newer kernel tree may be
used instead.

```bash
cd ..
git clone --depth 1 --branch v5.15.161 \
  https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git \
  linux-fadctcp
cd linux-fadctcp
```

If a distribution-specific `-generic` kernel is required, use that
distribution's matching kernel source tree instead of the upstream tree.

### 4. Add FA-DCTCP and OASIS to the kernel tree

```bash
cp "$FADCTCP_REPO/net/ipv4/tcp_fadctcp.c" net/ipv4/
cp "$FADCTCP_REPO/net/ipv4/tcp_oasis.c" net/ipv4/

cat >> net/ipv4/Kconfig <<'EOF'

config TCP_CONG_FADCTCP
	tristate "FA-DCTCP"
	depends on INET
	default n
	help
	  Flow-Aware DCTCP congestion control.

config TCP_CONG_OASIS
	tristate "OASIS"
	depends on INET
	default n
	help
	  Oracle-assisted FA-DCTCP congestion control.
EOF

echo 'obj-$(CONFIG_TCP_CONG_FADCTCP) += tcp_fadctcp.o' >> net/ipv4/Makefile
echo 'obj-$(CONFIG_TCP_CONG_OASIS) += tcp_oasis.o' >> net/ipv4/Makefile
```

These are the same build-system entries provided in
`patches/fadctcp-kconfig-makefile.snippet`.

### 5. Configure the kernel

Start from the running kernel's configuration and enable FA-DCTCP and OASIS as modules:

```bash
cp "/boot/config-$(uname -r)" .config
yes '' | make oldconfig
scripts/config --module TCP_CONG_FADCTCP
scripts/config --module TCP_CONG_OASIS
make olddefconfig
grep -E 'CONFIG_TCP_CONG_(FADCTCP|OASIS)' .config
```

The final command must print:

```text
CONFIG_TCP_CONG_FADCTCP=m
CONFIG_TCP_CONG_OASIS=m
```

### 6. Build and install the kernel

```bash
make -j"$(nproc)"
sudo make modules_install
sudo make install
sudo update-grub
```

Reboot and select the newly installed kernel in the bootloader if it is not
selected automatically:

```bash
sudo reboot
```

After rebooting, confirm that the expected kernel is running:

```bash
uname -r
```

Systems with Secure Boot enabled may require the newly built kernel and module
to be signed, or Secure Boot to be disabled, before the module can be loaded.

### 7. Load and verify FA-DCTCP and OASIS

```bash
sudo modprobe tcp_fadctcp
sudo modprobe tcp_oasis
sysctl net.ipv4.tcp_available_congestion_control
```

The available-algorithms output must contain `fadctcp` and `oasis`. If `modprobe` reports
that the module cannot be found, verify that the system booted the kernel built
in step 6.

### 8. Enable ECN and select FA-DCTCP or OASIS

```bash
sudo sysctl -w net.ipv4.tcp_ecn=1
sudo sysctl -w net.ipv4.tcp_congestion_control=fadctcp
# or select OASIS:
# sudo sysctl -w net.ipv4.tcp_congestion_control=oasis
sysctl net.ipv4.tcp_congestion_control
```

The final command must report the selected algorithm, for example:

```text
net.ipv4.tcp_congestion_control = fadctcp
```

or:

```text
net.ipv4.tcp_congestion_control = oasis
```

To retain the selection across reboots:

```bash
sudo tee /etc/sysctl.d/90-fadctcp.conf >/dev/null <<'EOF'
net.ipv4.tcp_ecn=1
net.ipv4.tcp_congestion_control=fadctcp
EOF
sudo sysctl --system
```

The short-flow threshold can optionally be changed at runtime. Its value is a
number of transmitted data segments:

```bash
echo 1000 | sudo tee \
  /sys/module/tcp_fadctcp/parameters/short_flow_thresh
```

## OASIS oracle-classification alternatives

The implemented OASIS module uses destination-port ranges to avoid per-flow file
I/O and keep classification off the ACK path. Another low-overhead option is to
have the sender set `SO_MARK` before `connect()`, for example one mark for short
flows and another mark for long flows, and then have OASIS read `sk->sk_mark`
during congestion-control initialization. That approach keeps classification
per-socket and independent of port numbers, but it requires a small sender-side
change and may interact with policy routing or firewall rules that also use
socket marks.

## Notes

- FA-DCTCP and OASIS expect ECN-enabled fabric behavior similar to DCTCP deployments.
- For best results, ensure switch marking threshold `K` is configured and ECN
  is enabled end-to-end.

## Mininet experiment driver

A Mininet-based experiment driver is available at:

- `mininet/fadctcp_dumbbell.py`

It builds a single-switch dumbbell-style topology with 12 senders and one sink by default,
configures all senders to `fadctcp`, `oasis`, `dctcp`, or `cubic`, generates Poisson arrivals for short
and long flows, enforces at most 2 concurrent long flows, and exports:

- queue occupancy CSV (`queue_occupancy.csv`)
- per-flow FCT/throughput CSV (`flow_results.csv`)
- summary metrics JSON (`metrics.json`) including:
  - AFCT short
  - AFCT short p95
  - AFCT short p99
  - AFCT long
  - throughput short
  - throughput long

Example:

```bash
sudo python3 mininet/fadctcp_dumbbell.py \
  --cc-algo fadctcp \
  --short-flows 200 --long-flows 20 \
  --duration 60 --seed 42
```


To run the same experiment with OASIS, load `tcp_oasis.ko`, enable ECN, and use:

```bash
sudo python3 mininet/fadctcp_dumbbell.py \
  --cc-algo oasis \
  --short-flows 200 --long-flows 20 \
  --duration 60 --seed 42
```
