# FATE classification design options

> **Status (2026-10-09):** option 1/6 (compiled userspace predictor + `SO_MARK`)
> is implemented as `tcp_fate.c` + `predictor/`, with FA-DCTCP-style reactive
> demotion. Option 4/5 (eBPF) is documented here only. See `docs/FATE-POC.md`.

FATE is intended to be a separate congestion-control variant derived from the
same DCTCP-style accounting and flow-aware multiplicative-decrease behavior used
by OASIS, but without an oracle. Instead, the short/long flow classification is
provided by a trained XGBoost model or by a low-overhead deployment path that
carries the model result into the kernel.

The main design goal is to keep FATE Mininet-independent and avoid adding work to
the ACK or congestion fast path. The preferred shape is therefore:

1. classify a flow once, or provide a precomputed classification before FATE
   needs it;
2. cache the result in FATE's per-socket congestion-control private state; and
3. use only the cached boolean when selecting the congestion-response beta.

## Baseline: what OASIS does today

OASIS currently classifies a connection once during congestion-control
initialization. Its oracle is the destination-port range: ports in
`short_port_min..short_port_max` are short flows and all other ports are long
flows. The result is stored as `is_short` in the congestion-control private state.
After initialization, OASIS does not repeat the classification; congestion
response only checks the cached boolean to choose the beta value.

FATE should keep this low-overhead structure, but replace the port-range oracle
with a classification that originates from a trained model or from a model-backed
annotation supplied outside the TCP fast path.

## Option 1: userspace XGBoost inference plus `SO_MARK`

The simplest low-overhead design is to run the trained XGBoost model in
userspace before `connect()` and pass the short/long result to the kernel through
`SO_MARK`.

Example encoding:

```c
#define FATE_CLASS_MASK  0x00000003
#define FATE_CLASS_LONG  0x00000001
#define FATE_CLASS_SHORT 0x00000002
```

The application, launcher, or sidecar predicts the flow class and sets the mark:

```c
setsockopt(fd, SOL_SOCKET, SO_MARK, &mark, sizeof(mark));
connect(fd, ...);
```

FATE then reads `sk->sk_mark` once and caches whether the flow is short.

### Pros

- Very low kernel overhead.
- No XGBoost runtime or model parsing in kernel space.
- No per-ACK inference, file I/O, or map lookup.
- Classification is not tied to port ranges.
- Straightforward for an out-of-tree congestion-control module.

### Cons

- Requires some sender-side change, wrapper, launcher, or sidecar to set the
  mark before the connection is established.
- `SO_MARK` can interact with policy routing, firewall rules, or other systems
  that already use socket marks.
- Requires a mask/value convention so FATE does not consume unrelated mark bits.

### Recommendation

This is the preferred first implementation when applications can be changed or
wrapped. It keeps the trained-model inference outside the kernel and gives FATE a
single cached classification bit.

## Option 2: dedicated FATE socket option

A cleaner but more invasive version of the previous design is to add a dedicated
socket option for the FATE class. Userspace still runs the model before
`connect()`, but instead of overloading `SO_MARK`, it calls a FATE-specific
`setsockopt()` interface.

### Pros

- Explicit API semantics: the value means "FATE model classification".
- Avoids conflicts with other network functions (e.g, a firewall).
- Keeps model inference outside the kernel and off the TCP fast path.

### Cons

- More invasive kernel work than using `SO_MARK`.
- May require core TCP or UAPI changes, depending on the implementation.
- Less convenient for an out-of-tree module.

### Recommendation

This is attractive for a controlled kernel tree or production API, but it is not
as practical as `SO_MARK` for the first standalone FATE module.

## Option 3: userspace classifier daemon plus kernel map

A userspace daemon can run the XGBoost model and publish classifications into a
kernel-visible map keyed by flow identity. FATE performs one lookup, caches the
result, and avoids further lookups.

Possible keys include:

- source IP;
- destination IP;
- source port;
- destination port;
- protocol;
- cgroup ID, UID, PID/TGID, or service identity when available.

Possible backing stores include:

- an eBPF map;
- a netlink-managed hash table owned by the FATE module;
- socket-local storage, if available through the selected BPF path.

### Pros

- Applications do not need to call `setsockopt()`.
- Works with unmodified traffic generators if the classifier can identify flows
  early enough.
- Keeps model inference in userspace.

### Cons

- More moving parts than `SO_MARK`.
- Race risk if FATE needs the classification before the daemon has inserted it.
- Requires expiry and cleanup for stale flow entries.
- A 5-tuple may not be fully known when classification is needed.

### Recommendation

Use this when modifying or wrapping applications is not acceptable. Cache the
lookup result in FATE so the map is not queried on every ACK or congestion event.

## Option 4: eBPF `connect()` interception plus `SO_MARK`

An eBPF program can be attached to cgroup `connect4`/`connect6` hooks to intercept
outgoing connection attempts without modifying application source code. The BPF
program should not run the XGBoost model directly or synchronously call into
userspace. Instead, it should perform a fast lookup in a BPF map populated by a
userspace classifier and then annotate the socket, preferably by setting the mark
that FATE will later read.

The intended flow is:

```text
userspace XGBoost classifier
    -> writes short/long result to BPF map
        -> eBPF connect hook reads map during connect()
            -> sets SO_MARK / sk_mark when supported
                -> FATE reads mark once and caches is_short
```

### Pros

- Avoids application source changes.
- Keeps model inference in userspace.
- Adds only connect-time BPF overhead and one cached FATE classification.
- Can be scoped by cgroup, container, workload, or service.

### Cons

- BPF helper support is kernel-version and program-type dependent; setting
  `SO_MARK` from the selected hook must be validated on the target kernel.
- eBPF programs cannot block waiting for userspace model inference.
- Requires map population before or during connection setup.
- More complex to deploy and debug than direct userspace `SO_MARK`.

### Ordering concern

FATE must read the mark after the BPF hook has set it. Depending on when the
congestion-control algorithm is assigned to the socket, FATE initialization may
happen before the `connect()` hook runs. To avoid this race, FATE can use lazy
one-time classification:

1. initialize `classification_pending = true`;
2. read and cache `sk_mark` on the first safe later event, such as the first ACK
   event or first congestion response; and
3. set `classification_pending = false` so future fast-path events only use the
   cached class.

This adds a small one-time branch while avoiding repeated overhead.

### Recommendation

This is the preferred app-transparent design. Use a userspace classifier to
populate a BPF map, an eBPF connect hook to set the mark, and lazy one-time FATE
classification if initialization ordering is uncertain.

## Option 5: eBPF or cgroup annotation without `SO_MARK`

If setting `SO_MARK` from the eBPF hook is not supported or conflicts with other
mark users, the BPF program can store the classification in another kernel-visible
location. FATE can then perform a single lookup and cache the result.

Possible alternatives:

- BPF map keyed by socket cookie;
- BPF map keyed by 5-tuple;
- socket-local storage, where available;
- cgroup- or UID-level class defaults.

### Pros

- Avoids conflicts with existing `SO_MARK` users.
- Can still avoid application changes.
- Keeps model inference outside the kernel.

### Cons

- Requires FATE to know how to query the selected storage mechanism.
- May require additional kernel integration beyond a simple congestion-control
  module.
- Still needs cleanup and race handling.

### Recommendation

Use this as the fallback if `SO_MARK` cannot be safely used.

## Option 6: compiled userspace predictor

The trained XGBoost model can be converted into a fast userspace predictor, such
as generated C/C++/Rust code or another compact representation. The application,
launcher, sidecar, or daemon calls the predictor before connection setup and
passes the result through `SO_MARK`, a dedicated socket option, or a BPF map.

### Pros

- Avoids Python and heavyweight XGBoost runtime overhead in the flow setup path.
- Keeps kernel logic simple.
- Makes model updates a userspace deployment concern.

### Cons

- Requires model export and build tooling.
- Requires all model features to be available before FATE needs the class.
- Still needs a kernel handoff mechanism.

### Recommendation

Combine this with `SO_MARK` for the lowest-overhead practical implementation.

## Option 7: `LD_PRELOAD` wrapper plus `SO_MARK`

An `LD_PRELOAD` wrapper can intercept application socket calls without changing
application source code. The wrapper can run or call a userspace classifier before
the real `connect()` call, set `SO_MARK` with the short/long result, and then
delegate to the original libc function.

The intended flow is:

```text
application connect()
    -> LD_PRELOAD wrapper intercepts connect()
        -> userspace XGBoost classifier predicts short/long
            -> wrapper sets SO_MARK on the socket
                -> wrapper calls the real connect()
                    -> FATE reads mark once and caches is_short
```

The wrapper can also intercept related calls when needed, such as `socket()`,
`setsockopt()`, `dup()`, or `close()`, to track socket metadata and avoid
overwriting application-provided marks outside the FATE mask.

### Pros

- Avoids application source-code changes.
- Keeps XGBoost inference in userspace.
- Uses the same simple FATE kernel handoff as the direct `SO_MARK` approach.
- Easier to prototype than eBPF or kernel map integration.
- Avoids eBPF helper compatibility issues when the target kernel cannot set
  `SO_MARK` from the desired BPF hook.

### Cons

- Works only for dynamically linked applications that use libc calls the wrapper
  intercepts.
- Does not reliably cover statically linked binaries, direct syscalls, some
  language runtimes, privileged execution modes that ignore `LD_PRELOAD`, or
  applications that sanitize the environment.
- Can be fragile around multi-threaded connection setup, descriptor passing,
  libraries that also wrap networking calls, or applications that already manage
  `SO_MARK`.
- Adds userspace connect-time overhead from wrapper logic and model invocation.

### Recommendation

Use this as a practical app-transparent prototype path when source changes are
not available and eBPF deployment is too heavy or not supported. For production,
prefer direct application/launcher `SO_MARK` when applications can be changed, or
eBPF/cgroup annotation when application transparency and stronger coverage are
required.

## Option 8: generated in-kernel model evaluation

For very small models, the XGBoost predictor could be translated into static
kernel C code using fixed-point or integer comparisons. FATE would evaluate the
model once and cache the result.

### Pros

- Self-contained kernel module.
- No application changes and no userspace daemon required.
- No handoff race between userspace/BPF and FATE.

### Cons

- Kernel code cannot use floating point.
- Large boosted forests increase instruction-cache pressure and connection setup
  cost.
- Model updates require rebuilding and reloading the module.
- Kernel implementation and verification are more complex.
- Only works if all required model features are available in kernel socket/TCP
  state.

### Recommendation

Use only if the model is small, stable, integer-friendly, and based entirely on
features available at or after socket setup.

## Option 9: distilled surrogate rule

The trained XGBoost model can be used offline to derive a much smaller surrogate,
such as a few threshold rules. FATE implements only the surrogate and caches the
result.

### Pros

- Lowest possible kernel overhead.
- Simple and auditable kernel code.
- No userspace handoff required if the surrogate uses kernel-visible features.

### Cons

- The runtime classifier is no longer exactly the trained XGBoost model.
- Accuracy may be lower than the original model.
- Requires validation against the trained model and target workloads.

### Recommendation

Use this only if performance is more important than exact model fidelity and the
surrogate's accuracy is acceptable.

## Recommended first FATE implementation

The best starting design is:

```text
compiled userspace XGBoost predictor
    -> `SO_MARK` classification bit
        -> FATE lazy one-time read of `sk->sk_mark`
            -> cached `is_short`
                -> existing flow-aware beta selection
```

This design satisfies the core requirements:

- FATE is separate from OASIS.
- Classification comes from a trained model rather than a Mininet port oracle.
- The application can be modified, wrapped, or replaced by an eBPF connect-hook
  path depending on deployment needs.
- The kernel does not run XGBoost.
- The ACK and congestion fast paths do not perform classification work after the
  class has been cached.

If applications cannot be modified, the recommended app-transparent variant is:

```text
userspace classifier daemon
    -> BPF map
        -> eBPF connect hook
            -> `SO_MARK` or alternative socket annotation
                -> FATE lazy one-time cached classification
```

## Practical fallback behavior

FATE should define behavior for missing or ambiguous classifications. Possible
fallbacks are:

- default to long flow for safety and DCTCP-compatible behavior;
- default to short flow for latency-sensitive experiments;
- expose a module parameter such as `default_class=long|short`;
- count unknown classifications for diagnostics.

Defaulting to long flow is the safest first choice because long flows use
DCTCP-equivalent beta behavior.

## Implementation notes

A minimal FATE congestion-control module can begin as a separate copy of OASIS
with renamed symbols and module metadata. The port-range classifier should be
replaced with one of the classification inputs described above. Regardless of the
input mechanism, FATE should keep classification out of the ACK path by caching a
small enum or boolean in the congestion-control private state.
