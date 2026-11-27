#!/usr/bin/env python3
"""
Mininet FA-DCTCP/DCTCP experiment runner.

Topology (single-switch dumbbell-style bottleneck):
  h1..hN  ---
             \
              s1 ---- hsink
             /
  ...    ---

The switch->sink egress queue is configured with ECN RED threshold K packets.
"""

import argparse
import csv
import json
import math
import os
import random
import re
import signal
import statistics
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import gpt_replay  # same directory; no Mininet dependency
from mininet.link import TCLink
from mininet.log import info, setLogLevel
from mininet.net import Mininet
from mininet.node import OVSKernelSwitch
from mininet.topo import Topo

try:
    import yaml
except ImportError:  # pragma: no cover - fallback parser handles simple configs.
    yaml = None


def _coerce_yaml_scalar(value: str):
    value = value.strip()
    if value in ("", "null", "Null", "NULL", "~"):
        return None
    if value in ("true", "True", "TRUE"):
        return True
    if value in ("false", "False", "FALSE"):
        return False
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def simple_yaml_load(path: Path):
    data = {}
    current_list = None
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if line.startswith("  - ") and current_list is not None:
            data[current_list].append(_coerce_yaml_scalar(line[4:]))
            continue
        current_list = None
        if ":" not in line:
            raise SystemExit(f"unsupported YAML line in {path}: {raw}")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if value == "":
            data[key] = []
            current_list = key
        else:
            data[key] = _coerce_yaml_scalar(value)
    return data


SENDER_SCRIPT = r'''#!/usr/bin/env python3
import argparse
import ctypes
import socket
import time

parser = argparse.ArgumentParser()
parser.add_argument("--dst", required=True)
parser.add_argument("--port", required=True, type=int)
parser.add_argument("--bytes", required=True, type=int)
parser.add_argument("--chunk", type=int, default=65536)
# Congestion control is set per socket: the sysctl default cannot be changed
# from a non-init network namespace for non-restricted algorithms.
parser.add_argument("--cc", default="")
# FATE hand-off (optional): classify with libfate before connect() and set SO_MARK.
parser.add_argument("--fate-lib")
parser.add_argument("--fate-rows")
parser.add_argument("--fate-row", type=int, default=-1)
parser.add_argument("--fate-threshold", type=float, default=0.5)
parser.add_argument("--fate-class", type=int, default=0,
                    help="skip the model and mark this class (1=long, 2=short)")
args = parser.parse_args()

payload = b"x" * args.chunk
remain = args.bytes

fate_line = ""
lib = None
row = None
if args.fate_lib:
    lib = ctypes.CDLL(args.fate_lib)
    lib.fate_predict_proba.restype = ctypes.c_float
    lib.fate_predict_proba.argtypes = [ctypes.POINTER(ctypes.c_float)]
    lib.fate_set_socket_class.argtypes = [ctypes.c_int, ctypes.c_uint]
    if not args.fate_class:
        lib.fate_num_features.restype = ctypes.c_uint
        nfeat = lib.fate_num_features()   # row length of the compiled model
        with open(args.fate_rows, "rb") as f:
            f.seek(args.fate_row * nfeat * 4)
            buf = f.read(nfeat * 4)
        row = (ctypes.c_float * nfeat).from_buffer_copy(buf)

# Model loading and row fetch above are one-off startup costs of this helper
# process and are excluded from the FCT; the FCT clock covers socket creation,
# prediction, SO_MARK and connect().
# The driver starts the receiver just before the sender; if it is not listening
# yet the connection is refused. Retry, restarting the FCT clock on each attempt so
# only the successful one is timed.
for _attempt in range(12000):   # 12000 x 5 ms = 60 s: under burst load receivers start late
    start = time.time()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if args.cc:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, args.cc.encode())
    if lib is not None:
        t0 = time.perf_counter_ns()
        if args.fate_class:
            prob = -1.0
            cls = args.fate_class
        else:
            prob = lib.fate_predict_proba(row)
            cls = 1 if prob > args.fate_threshold else 2
        t1 = time.perf_counter_ns()
        rc = lib.fate_set_socket_class(sock.fileno(), cls)
        t2 = time.perf_counter_ns()
        fate_line = (f"FATE_CLASS={cls} FATE_PROB={prob:.6f} FATE_PREDICT_US={(t1 - t0) / 1e3:.2f} "
                     f"FATE_MARK_US={(t2 - t1) / 1e3:.2f} FATE_MARK_RC={rc}")
    try:
        sock.connect((args.dst, args.port))
        break
    except (ConnectionRefusedError, OSError) as exc:
        # receiver not listening yet (ECONNREFUSED) or neighbour not resolved (EHOSTUNREACH)
        if not isinstance(exc, ConnectionRefusedError) and exc.errno not in (113, 101):
            raise
        sock.close()
        time.sleep(0.005)
else:
    raise SystemExit("connect failed: receiver never started listening")

while remain > 0:
    n = min(remain, args.chunk)
    sock.sendall(payload[:n])
    remain -= n
sock.shutdown(socket.SHUT_WR)
# sendall() returns when the data is in the kernel send buffer (a 100 KB or 1 MB
# flow fits entirely), so it measures local buffering, not delivery. The receiver
# reads until EOF and then closes; waiting for that close ends the FCT only when
# every byte has been delivered and consumed.
sock.settimeout(120)
try:
    while sock.recv(4096):
        pass
except OSError:
    pass
end = time.time()
# What the connection really ran with (a NEEDS_ECN algorithm silently turns into
# "<name>-reno" when the peer refuses ECN): report it so the driver can flag it.
try:
    cc_end = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, 16).split(b"\0")[0].decode()
    ecn = 1 if (sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 64)[5] & 8) else 0
except OSError:
    cc_end, ecn = "?", -1
sock.close()

print(f"FCT={end - start:.9f}")
print(f"START_EPOCH={start:.6f}")
if args.cc:
    print(f"CC={args.cc} CC_END={cc_end} ECN={ecn}")
if fate_line:
    print(fate_line)
'''


RECEIVER_SCRIPT = r'''#!/usr/bin/env python3
import argparse
import socket

parser = argparse.ArgumentParser()
parser.add_argument("--bind", default="0.0.0.0")
parser.add_argument("--port", required=True, type=int)
# Must match the sender: a TCP_CONG_NEEDS_ECN sender sends an ECT SYN, and a
# listener whose congestion control does not need ECN then refuses ECN.
parser.add_argument("--cc", default="")
args = parser.parse_args()

srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
if args.cc:
    srv.setsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, args.cc.encode())
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind((args.bind, args.port))
srv.listen(1)
conn, _ = srv.accept()
while True:
    buf = conn.recv(65536)
    if not buf:
        break
conn.close()
srv.close()
'''



PROTOCOL_TO_CC = {
    "FA-DCTCP": "fadctcp",
    "FADCTCP": "fadctcp",
    "fadctcp": "fadctcp",
    "FATE": "fate",
    "fate": "fate",
    "OASIS": "oasis",
    "oasis": "oasis",
    "DCTCP": "dctcp",
    "dctcp": "dctcp",
    "TCP": "cubic",
    "tcp": "cubic",
    "CUBIC": "cubic",
    "cubic": "cubic",
}


def load_yaml_config(path: str) -> Dict[str, Any]:
    config_path = Path(path)
    if yaml is None:
        data = simple_yaml_load(config_path)
    else:
        with config_path.open() as f:
            data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise SystemExit(f"configuration must be a mapping: {path}")
    return data


def normalize_protocol(value: str) -> str:
    try:
        return PROTOCOL_TO_CC[value]
    except KeyError as exc:
        valid = ", ".join(sorted(PROTOCOL_TO_CC))
        raise SystemExit(f"unsupported protocol {value!r}; valid values: {valid}") from exc


def apply_config(args, config: Dict[str, Any]):
    aliases = {
        "protocol": "protocol_label",
        "cc": "cc_algo",
        "congestion_control": "cc_algo",
        "number_of_senders": "senders",
        "num_senders": "senders",
        "number_of_short_flows": "short_flows",
        "number_of_long_flows": "long_flows",
        "duration_seconds": "duration",
        "switch_buffer": "buffer_bytes",
        "switch_buffer_bytes": "buffer_bytes",
        "switches_buffer": "buffer_bytes",
        "switch_max_queue_size": "max_queue_size",
        "switches_max_queue_size": "max_queue_size",
        "ecn_threshold_packets": "k_packets",
        "k": "k_packets",
        "dctcp_k_packets": "k_packets",
        "fadctcp_k_packets": "k_packets",
        "delay": "rtt_ms",
    }
    for raw_key, value in config.items():
        key = aliases.get(raw_key.replace("-", "_"), raw_key.replace("-", "_"))
        if key == "protocol_label":
            value = str(value)
        if key == "cc_algo":
            value = normalize_protocol(str(value))
        if key == "senders":
            # Preserve the short/long split unless explicitly supplied.
            if "short_senders" not in config and "long_senders" not in config:
                args.short_senders = max(1, int(value) - int(args.long_senders))
            continue
        if hasattr(args, key):
            setattr(args, key, value)
        else:
            info(f"*** Ignoring unknown config key: {raw_key}\n")
    return args

@dataclass
class Flow:
    flow_id: str
    sender: str
    sender_ip: str
    dst_ip: str
    port: int
    size_bytes: int
    cls: str
    start_time: float
    fate_row: int = -1


class SingleSwitchTopo(Topo):
    def build(self, n_senders: int = 12, link_mbit: float = 100.0, delay_ms: float = 0.0, max_queue_size: int = 1000, **_opts):
        # standalone: the switch acts as a plain L2 learning switch, no OpenFlow controller needed
        sw = self.addSwitch("s1", failMode="standalone")
        link_opts = {"bw": link_mbit, "delay": f"{delay_ms:.3f}ms", "max_queue_size": max_queue_size}
        for i in range(1, n_senders + 1):
            h = self.addHost(f"h{i}")
            self.addLink(h, sw, **link_opts)
        sink = self.addHost("hsink")
        self.addLink(sink, sw, **link_opts)


def parse_rate_mbit(rate: str) -> float:
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*([kKmMgG]?)bit\s*", rate)
    if not m:
        raise ValueError(f"invalid --link-speed format: {rate}")
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "g":
        val *= 1000
    elif unit == "k":
        val /= 1000
    return val


def poisson_schedule(count: int, horizon: float, rng: random.Random) -> List[float]:
    """Arrival times of `count` flows of a Poisson process conditioned on `count` arrivals in
    [0, horizon): the sorted uniform order statistics. (Drawing exponential gaps until `count`
    arrivals exist overshoots the horizon about half of the time, and clamping the overshoot
    piled several flows onto the last millisecond.)"""
    if count <= 0:
        return []
    return sorted(rng.uniform(0.0, horizon) for _ in range(count))


def write_helper_scripts(out_dir: Path) -> Dict[str, Path]:
    sender = out_dir / "flow_sender.py"
    receiver = out_dir / "flow_receiver.py"
    sender.write_text(SENDER_SCRIPT)
    receiver.write_text(RECEIVER_SCRIPT)
    os.chmod(sender, 0o755)
    os.chmod(receiver, 0o755)
    return {"sender": sender, "receiver": receiver}


def configure_cc(host, cc_algo: str):
    """Enable ECN in the host namespace.

    The congestion control is NOT set through the net.ipv4.tcp_congestion_control
    sysctl: inside a non-init network namespace the kernel refuses restricted
    algorithms (everything except reno/cubic) with EPERM, and in Linux 7.0 that
    failed write also leaks a reference on the algorithm's module, which then
    cannot be unloaded until reboot. The flow helpers select the algorithm per
    socket (TCP_CONGESTION) instead, on both ends.
    """
    host.cmd("sysctl -w net.ipv4.tcp_ecn=1 >/dev/null")


def configure_bottleneck_qdisc(switch, sink, k_packets: int, buffer_bytes: int, rate_mbit: float):
    """Shared bottleneck: the switch port towards the sink.

    htb enforces the link rate and RED marks ECN above K. (RED's "bandwidth" argument only
    sets its idle-time estimate, it does not limit the rate; replacing Mininet's htb with RED
    alone left this port unconstrained, so no queue ever built and nothing was ever marked.)
    """
    intf = switch.connectionsTo(sink)[0][0]
    dev = intf.name
    min_b = max(1000, k_packets * 1000)
    max_b = max(min_b + 1000, 2 * min_b)
    limit_b = max(buffer_bytes, max_b + 1000)
    burst = max(20, k_packets)
    rate = f"{int(rate_mbit)}mbit"

    switch.cmd(f"tc qdisc del dev {dev} root 2>/dev/null")
    cmds = [
        f"tc qdisc add dev {dev} root handle 1: htb default 10 r2q 1000",
        f"tc class add dev {dev} parent 1: classid 1:10 htb rate {rate} ceil {rate}",
        (f"tc qdisc add dev {dev} parent 1:10 handle 10: red limit {limit_b} "
         f"min {min_b} max {max_b} avpkt 1000 burst {burst} bandwidth {rate} ecn"),
    ]
    for c in cmds:
        out = switch.cmd(c)
        if out.strip():
            info(f"*** tc output ({c.split()[2]}): {out}\n")
    return dev


def monitor_queue(switch, dev: str, csv_path: Path, stop_event: threading.Event, interval: float = 0.01):
    with csv_path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_s", "backlog_bytes", "backlog_pkts"])
        t0 = time.time()
        while not stop_event.is_set():
            out = switch.cmd(f"tc -s qdisc show dev {dev}")
            red = out.find("qdisc red")
            m = re.search(r"backlog\s+(\d+)b\s+(\d+)p", out[red:] if red >= 0 else out)
            if m:
                w.writerow([f"{time.time() - t0:.6f}", int(m.group(1)), int(m.group(2))])
            time.sleep(interval)


def run_flow(net: Mininet, flow: Flow, helper_paths: Dict[str, Path], out_dir: Path, long_sem: threading.Semaphore, args=None):
    host = net.get(flow.sender)
    sink = net.get("hsink")

    recv_log = out_dir / f"{flow.flow_id}_recv.log"
    send_log = out_dir / f"{flow.flow_id}_send.log"

    if flow.cls == "long":
        long_sem.acquire()

    receiver = None
    start_wall = time.time()
    try:
        # Node.cmd() uses one shared interactive shell per Mininet host and is
        # therefore not safe when several flow threads target the same host.
        # popen() creates an independent process in the host namespace instead.
        with recv_log.open("w") as recv_out, send_log.open("w") as send_out:
            receiver = sink.popen(
                ["python3", str(helper_paths["receiver"]), "--port", str(flow.port)]
                + (["--cc", args.cc_algo] if args is not None else []),
                stdout=recv_out,
                stderr=subprocess.STDOUT,
            )
            time.sleep(0.02)
            sender_cmd = [
                "python3",
                str(helper_paths["sender"]),
                "--dst",
                flow.dst_ip,
                "--port",
                str(flow.port),
                "--bytes",
                str(flow.size_bytes),
            ]
            if args is not None:
                sender_cmd += ["--cc", args.cc_algo]
            if args is not None and args.cc_algo == "fate":
                sender_cmd += ["--fate-lib", str(args.fate_lib),
                               "--fate-threshold", str(args.fate_threshold)]
                if args.fate_mode == "oracle":
                    sender_cmd += ["--fate-class", "1" if flow.cls == "long" else "2"]
                else:
                    sender_cmd += ["--fate-rows", str(args.fate_rows),
                                   "--fate-row", str(flow.fate_row)]
            sender = host.popen(
                sender_cmd,
                stdout=send_out,
                stderr=subprocess.STDOUT,
            )
            sender.wait()
            receiver.wait(timeout=5)
    finally:
        end_wall = time.time()
        if receiver is not None and receiver.poll() is None:
            receiver.terminate()
            receiver.wait()
        if flow.cls == "long":
            long_sem.release()

    fct = None
    if send_log.exists():
        match = re.search(r"FCT=([0-9.]+)", send_log.read_text())
        if match:
            fct = float(match.group(1))

    duration = fct if fct is not None else max(1e-6, end_wall - start_wall)
    throughput_mbps = (flow.size_bytes * 8.0) / duration / 1e6

    start_lag = ""
    if send_log.exists():
        m = re.search(r"START_EPOCH=([0-9.]+)", send_log.read_text())
        t0_ = getattr(args, "replay_t0", None) if args is not None else None
        if m and t0_ is not None:
            # lateness of the (successful) connection attempt vs. the planned start in the trace
            start_lag = round(float(m.group(1)) - (t0_ + flow.start_time), 4)
    cc_end, ecn = "", ""
    if send_log.exists():
        m = re.search(r"CC_END=(\S+) ECN=(-?\d+)", send_log.read_text())
        if m:
            cc_end, ecn = m.group(1), int(m.group(2))

    fate = {}
    if send_log.exists():
        m = re.search(r"FATE_CLASS=(\d+) FATE_PROB=(-?[0-9.]+) FATE_PREDICT_US=([0-9.]+) "
                      r"FATE_MARK_US=([0-9.]+) FATE_MARK_RC=(-?\d+)", send_log.read_text())
        if m:
            fate = {
                "fate_class": "long" if m.group(1) == "1" else "short",
                "fate_prob_long": float(m.group(2)),
                "fate_predict_us": float(m.group(3)),
                "fate_mark_us": float(m.group(4)),
                "fate_mark_rc": int(m.group(5)),
                "fate_row": flow.fate_row,
            }

    return {
        "start_lag_s": start_lag,
        "cc_end": cc_end,
        "ecn": ecn,
        **fate,
        "flow_id": flow.flow_id,
        "sender": flow.sender,
        "class": flow.cls,
        "size_bytes": flow.size_bytes,
        "start_time_s": round(flow.start_time, 6),
        "fct_s": duration,
        "throughput_mbps": throughput_mbps,
    }


def run_flows_pool(net: Mininet, flows: List[Flow], args, out_dir: Path):
    """Run all flows with one sink process (every planned port) and one sender process per sender host.

    Same per-flow semantics and result fields as run_flow(); see flowgen_sender.py / flowgen_sink.py."""
    here = Path(__file__).resolve().parent
    sink = net.get("hsink")
    by_host: Dict[str, List[Flow]] = {}
    for f in flows:
        by_host.setdefault(f.sender, []).append(f)

    ports_file = out_dir / "flowgen_ports.json"
    ports_file.write_text(json.dumps(sorted(f.port for f in flows)))
    ready = out_dir / "flowgen_sink.ready"
    if ready.exists():
        ready.unlink()
    sink_log = (out_dir / "flowgen_sink.log").open("w")
    sink_p = sink.popen(["python3", str(here / "flowgen_sink.py"), "--ports-file", str(ports_file),
                         "--cc", args.cc_algo, "--ready-file", str(ready)],
                        stdout=sink_log, stderr=subprocess.STDOUT)
    for _ in range(600):
        if ready.exists():
            break
        if sink_p.poll() is not None:
            raise SystemExit(f"flow sink exited early, see {out_dir / 'flowgen_sink.log'}")
        time.sleep(0.1)
    else:
        raise SystemExit("flow sink did not start listening within 60 s")

    t0 = time.time() + 2.0                      # common time origin of every sender
    args.replay_t0 = t0
    last_start = max((f.start_time for f in flows), default=0.0)
    procs = []
    for host, fl in by_host.items():
        plan = [{"id": f.flow_id, "start_s": f.start_time, "size": f.size_bytes, "port": f.port, "cls": f.cls,
                 "fate_row": f.fate_row,
                 "fate_class": ((1 if f.cls == "long" else 2) if args.fate_mode == "oracle" else 0)} for f in fl]
        plan_file = out_dir / f"flowgen_plan_{host}.json"
        plan_file.write_text(json.dumps(plan))
        res_file = out_dir / f"flowgen_results_{host}.jsonl"
        if res_file.exists():
            res_file.unlink()
        cmd = ["python3", str(here / "flowgen_sender.py"), "--plan", str(plan_file), "--dst", fl[0].dst_ip,
               "--out", str(res_file), "--t0-epoch", repr(t0), "--cc", args.cc_algo,
               "--timeout", str(args.flowgen_timeout)]
        if args.cc_algo == "fate":
            cmd += ["--fate-lib", str(args.fate_lib), "--fate-threshold", str(args.fate_threshold)]
            if args.fate_mode != "oracle":
                cmd += ["--fate-rows", str(args.fate_rows)]
        log = (out_dir / f"flowgen_sender_{host}.log").open("w")
        procs.append((host, net.get(host).popen(cmd, stdout=log, stderr=subprocess.STDOUT)))

    deadline = t0 + last_start + args.flowgen_timeout + 60.0
    for host, p in procs:
        try:
            p.wait(timeout=max(1.0, deadline - time.time()))
        except subprocess.TimeoutExpired:
            info(f"*** sender on {host} still running at the deadline, terminating\n")
            p.terminate()
    sink_p.terminate()
    try:
        sink_p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        sink_p.kill()

    by_id = {f.flow_id: f for f in flows}
    results = []
    failed = 0
    for host, _ in procs:
        for line in (out_dir / f"flowgen_results_{host}.jsonl").read_text().splitlines():
            r = json.loads(line)
            f = by_id[r["id"]]
            if "fct_s" not in r:
                failed += 1
                info(f"*** flow {f.flow_id} failed: {r.get('error')}\n")
                continue
            res = {
                "flow_id": f.flow_id, "sender": f.sender, "class": f.cls, "size_bytes": f.size_bytes,
                "start_time_s": round(f.start_time, 6), "fct_s": r["fct_s"],
                "throughput_mbps": (f.size_bytes * 8.0) / max(r["fct_s"], 1e-6) / 1e6,
                "start_lag_s": round(r["start_lag_s"], 4), "cc_end": r["cc_end"], "ecn": r["ecn"],
                "fct_incl_predict_s": r["fct_incl_predict_s"],
            }
            if "fate_class" in r:
                res.update({"fate_class": "long" if r["fate_class"] == 1 else "short", "fate_prob_long": r["fate_prob"],
                            "fate_predict_us": r["fate_predict_us"], "fate_mark_us": r["fate_mark_us"],
                            "fate_mark_rc": r["fate_mark_rc"], "fate_row": f.fate_row})
            results.append(res)
    info(f"*** flow pool: {len(results)} of {len(flows)} flows completed, {failed} failed\n")
    return results


def pct(vals: List[float], p: float) -> float:
    if not vals:
        return 0.0
    if len(vals) == 1:
        return vals[0]
    vals = sorted(vals)
    k = (len(vals) - 1) * p
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return vals[int(k)]
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def build_flows_replay(args, net: Mininet) -> List[Flow]:
    """Flows of one GPT replay window: own size, start time, class and feature row of every flow."""
    trace = gpt_replay.load_trace(args.gpt_trace)
    if args.replay_mode == "run":
        rf, info_ = gpt_replay.plan_run(trace, args.seed, args.replay_dilation, args.replay_max_flow_bytes,
                                        skip_idle=not args.replay_keep_idle, max_replay_s=args.replay_max_s)
        args.duration = info_["replay_s"]
    else:
        rf, info_ = gpt_replay.plan_window(trace, args.seed, args.replay_window_s, args.replay_dilation,
                                           args.replay_max_flow_bytes, args.replay_min_mbps, args.replay_max_mbps)
    args.replay_info = info_
    sink_ip = net.get("hsink").IP()
    flows: List[Flow] = []
    n_short = n_long = 0
    for f in rf:
        sender = net.get(f"h{f.sender_idx + 1}")
        if f.long:
            port, cls, name = 30000 + n_long, "long", f"long_{n_long:04d}"
            n_long += 1
        else:
            port, cls, name = 20000 + n_short, "short", f"short_{n_short:04d}"
            n_short += 1
        if port >= 20000 + 10000 and cls == "short" or port >= 40000:
            raise SystemExit("too many flows for the port ranges (OASIS classifies by destination port)")
        flows.append(Flow(flow_id=name, sender=sender.name, sender_ip=sender.IP(), dst_ip=sink_ip, port=port,
                          size_bytes=f.size_bytes, cls=cls, start_time=f.start_s, fate_row=f.rowidx))
    info(f"*** GPT replay window: {json.dumps(info_)}\n")
    return flows


def build_flows(args, net: Mininet, rng: random.Random) -> List[Flow]:
    if args.workload == "gpt-replay":
        return build_flows_replay(args, net)
    sink_ip = net.get("hsink").IP()
    flows: List[Flow] = []

    short_times = poisson_schedule(args.short_flows, args.duration, rng)
    long_times = poisson_schedule(args.long_flows, args.duration, rng)

    for i, t in enumerate(short_times):
        sender_idx = (i % args.short_senders) + 1
        sender = net.get(f"h{sender_idx}")
        flows.append(
            Flow(
                flow_id=f"short_{i:04d}",
                sender=sender.name,
                sender_ip=sender.IP(),
                dst_ip=sink_ip,
                port=20000 + i,
                size_bytes=args.short_size,
                cls="short",
                start_time=t,
            )
        )

    long_sender_base = args.short_senders + 1
    for i, t in enumerate(long_times):
        sender_idx = long_sender_base + (i % args.long_senders)
        sender = net.get(f"h{sender_idx}")
        flows.append(
            Flow(
                flow_id=f"long_{i:04d}",
                sender=sender.name,
                sender_ip=sender.IP(),
                dst_ip=sink_ip,
                port=30000 + i,
                size_bytes=args.long_size,
                cls="long",
                start_time=t,
            )
        )

    if args.cc_algo == "fate":
        assign_fate_rows(args, flows)

    flows.sort(key=lambda x: x.start_time)
    return flows


def assign_fate_rows(args, flows: List[Flow]):
    """Give every flow a model feature row whose real label matches its class.

    A dedicated RNG (derived from the seed) is used so the flow plan stays
    identical to the one generated for the other protocols.
    """
    meta_path = Path(args.fate_rows_meta or (str(args.fate_rows).rsplit(".", 1)[0] + ".meta.csv"))
    by_class: Dict[str, List[int]] = {"short": [], "long": []}
    with meta_path.open(newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            by_class["long" if int(row["label_long"]) else "short"].append(i)
    if not by_class["short"] or not by_class["long"]:
        raise SystemExit(f"{meta_path}: need rows of both classes")
    rng = random.Random(args.seed * 7919 + 0xFA7E)
    for fl in sorted(flows, key=lambda x: x.flow_id):
        fl.fate_row = rng.choice(by_class[fl.cls])


def run_experiment(args):
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(args.seed)
    rate_mbit = parse_rate_mbit(args.link_speed)

    n_senders = args.replay_senders if args.workload == "gpt-replay" else args.short_senders + args.long_senders
    access_mbit = parse_rate_mbit(args.access_speed) if args.access_speed else rate_mbit
    topo = SingleSwitchTopo(
        n_senders=n_senders,
        link_mbit=access_mbit,
        delay_ms=args.rtt_ms / 2.0,
        max_queue_size=args.max_queue_size,
    )
    net = Mininet(
        topo=topo,
        switch=OVSKernelSwitch,
        controller=None,
        autoStaticArp=True,   # no ARP traffic: under load the RED queue dropped ARP and flows failed with EHOSTUNREACH
        link=TCLink,
        autoSetMacs=True,
        cleanup=True,
    )

    helper_paths = write_helper_scripts(out_dir)

    info("*** Starting network\n")
    net.start()

    try:
        cc = args.cc_algo
        sink = net.get("hsink")
        sw = net.get("s1")

        for i in range(1, n_senders + 1):
            configure_cc(net.get(f"h{i}"), cc)
        configure_cc(sink, cc)

        sink_intf = sw.connectionsTo(sink)[0][1]
        sink.cmd(f"tc qdisc del dev {sink_intf.name} root 2>/dev/null")
        sink.cmd(
            f"tc qdisc replace dev {sink_intf.name} root netem delay {args.rtt_ms/2.0:.3f}ms"
        )

        queue_dev = configure_bottleneck_qdisc(
            sw,
            sink,
            args.k_packets,
            args.buffer_bytes,
            rate_mbit,
        )


        flows = build_flows(args, net, rng)
        info(f"*** Planned flows: {len(flows)}\n")

        q_csv = out_dir / "queue_occupancy.csv"
        q_stop = threading.Event()
        q_thread = threading.Thread(
            target=monitor_queue, args=(sw, queue_dev, q_csv, q_stop), daemon=True
        )
        q_thread.start()

        if args.flow_engine == "pool":
            results = run_flows_pool(net, flows, args, out_dir)
        else:
            # synthetic workload: at most 2 concurrent long flows; replay: concurrency is whatever the trace has
            long_sem = threading.Semaphore(100000 if args.workload == "gpt-replay" else 2)
            results = []
            threads = []
            t0 = time.time()
            args.replay_t0 = t0

            for flow in flows:
                delay = max(0.0, flow.start_time - (time.time() - t0))
                if delay > 0:
                    time.sleep(delay)

                def _runner(fl=flow):
                    r = run_flow(net, fl, helper_paths, out_dir, long_sem, args)
                    results.append(r)

                th = threading.Thread(target=_runner, daemon=True)
                th.start()
                threads.append(th)

            for th in threads:
                th.join(timeout=max(1.0, args.duration))


        q_stop.set()
        q_thread.join(timeout=2.0)

        flows_csv = out_dir / "flow_results.csv"
        with flows_csv.open("w", newline="") as f:
            w = csv.DictWriter(
                f,
                fieldnames=[
                    "flow_id",
                    "sender",
                    "class",
                    "size_bytes",
                    "start_time_s",
                    "fct_s",
                    "throughput_mbps",
                    "start_lag_s",
                    "cc_end",
                    "ecn",
                    "fct_incl_predict_s",
                    "fate_class",
                    "fate_prob_long",
                    "fate_predict_us",
                    "fate_mark_us",
                    "fate_mark_rc",
                    "fate_row",
                ],
                restval="",
            )
            w.writeheader()
            for r in sorted(results, key=lambda x: x["flow_id"]):
                w.writerow(r)

        short = [r for r in results if r["class"] == "short"]
        longf = [r for r in results if r["class"] == "long"]

        short_fcts = [r["fct_s"] for r in short]
        long_fcts = [r["fct_s"] for r in longf]

        metrics = {
            "cc_algo": args.cc_algo,
            "protocol": args.protocol_label,
            "seed": args.seed,
            "link_speed": args.link_speed,
            "rtt_ms": args.rtt_ms,
            "k_packets": args.k_packets,
            "buffer_bytes": args.buffer_bytes,
            "max_queue_size": args.max_queue_size,
            "duration_s": args.duration,
            "workload": getattr(args, "replay_info", {"workload": "synthetic"}),
            "short_flow_count": len(short),
            "long_flow_count": len(longf),
            "afct_short_s": statistics.fmean(short_fcts) if short_fcts else 0.0,
            "p95_fct_short_s": pct(short_fcts, 0.95),
            "p99_fct_short_s": pct(short_fcts, 0.99),
            "afct_long_s": statistics.fmean(long_fcts) if long_fcts else 0.0,
            "throughput_short_mbps": statistics.fmean([r["throughput_mbps"] for r in short]) if short else 0.0,
            "throughput_long_mbps": statistics.fmean([r["throughput_mbps"] for r in longf]) if longf else 0.0,
            "flow_results_csv": str(flows_csv),
            "queue_occupancy_csv": str(q_csv),
        }

        if args.cc_algo == "fate":
            tagged = [r for r in results if "fate_class" in r]
            fn = sum(1 for r in tagged if r["class"] == "long" and r["fate_class"] == "short")
            fp = sum(1 for r in tagged if r["class"] == "short" and r["fate_class"] == "long")
            metrics["fate"] = {
                "mode": args.fate_mode,
                "tagged_flows": len(tagged),
                "long_flows_predicted_short": fn,
                "short_flows_predicted_long": fp,
                "mark_failures": sum(1 for r in tagged if r["fate_mark_rc"] != 0),
                "predict_us_mean": statistics.fmean([r["fate_predict_us"] for r in tagged]) if tagged else 0.0,
                "predict_us_p99": pct([r["fate_predict_us"] for r in tagged], 0.99),
                "mark_us_mean": statistics.fmean([r["fate_mark_us"] for r in tagged]) if tagged else 0.0,
            }
            try:
                params = Path("/sys/module/tcp_fate/parameters")
                metrics["fate"]["kernel_counters"] = {
                    k: int((params / k).read_text()) for k in
                    ("stat_pred_short", "stat_pred_long", "stat_unknown", "stat_demoted")}
            except OSError:
                pass

        lags = sorted(r["start_lag_s"] for r in results if isinstance(r.get("start_lag_s"), float))
        if lags:
            metrics["start_lag_s"] = {"p50": lags[len(lags) // 2], "p99": lags[min(len(lags) - 1, int(0.99 * len(lags)))],
                                       "max": lags[-1], "flows_over_1s": sum(1 for x in lags if x > 1.0)}
        # Every flow must have run the requested algorithm with ECN negotiated;
        # anything else (e.g. "fate-reno") means the experiment is not measuring it.
        bad = [r for r in results if r.get("cc_end") != args.cc_algo or r.get("ecn") != 1]
        metrics["cc_check"] = {
            "expected_cc": args.cc_algo,
            "flows_with_other_cc_or_no_ecn": len(bad),
            "examples": sorted({f"{r.get('cc_end')}/ecn={r.get('ecn')}" for r in bad})[:5],
        }
        if bad:
            info(f"*** WARNING: {len(bad)} flows did not run {args.cc_algo} with ECN: "
                 f"{metrics['cc_check']['examples']}\n")

        metrics_json = out_dir / "metrics.json"
        metrics_json.write_text(json.dumps(metrics, indent=2))

        print(json.dumps(metrics, indent=2))

    finally:
        info("*** Stopping network\n")
        net.stop()


def build_arg_parser():
    p = argparse.ArgumentParser(description="Run FA-DCTCP/OASIS/DCTCP Mininet experiments")
    p.add_argument("--config", help="YAML config under mininet/configs or another path")
    p.add_argument("--protocol", dest="protocol_label", choices=["FA-DCTCP", "OASIS", "FATE", "DCTCP", "TCP"], default=None)
    p.add_argument("--cc-algo", choices=["fadctcp", "oasis", "fate", "dctcp", "cubic"], default="fadctcp")
    p.add_argument("--short-senders", type=int, default=10)
    p.add_argument("--long-senders", type=int, default=2)
    p.add_argument("--short-flows", type=int, default=200)
    p.add_argument("--long-flows", type=int, default=20)
    p.add_argument("--short-size", type=int, default=100 * 1024)
    p.add_argument("--long-size", type=int, default=1024 * 1024)
    p.add_argument("--k-packets", type=int, default=5)
    p.add_argument("--buffer-bytes", type=int, default=4 * 1024 * 1024)
    p.add_argument("--max-queue-size", type=int, default=1000)
    p.add_argument("--link-speed", default="100Mbit")
    p.add_argument("--rtt-ms", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--duration", type=float, default=60.0)
    # workload: synthetic short/long flows (default) or replay of the GPT flow trace
    p.add_argument("--workload", choices=["synthetic", "gpt-replay"], default="synthetic")
    p.add_argument("--gpt-trace", default=str(Path(__file__).resolve().parent.parent / "predictor" / "data" / "gpt_replay_test.csv"),
                   help="replay trace made by predictor/tools/make_replay_trace.py")
    p.add_argument("--replay-window-s", type=float, default=10.0, help="trace seconds replayed per run")
    p.add_argument("--replay-dilation", type=float, default=12.0, help="start times are stretched by this factor")
    p.add_argument("--replay-max-flow-bytes", type=int, default=20_000_000, help="larger flows are dropped (and counted)")
    p.add_argument("--replay-mode", choices=["window", "run"], default="window",
                   help="window: several senders, a load-selected window of the trace (original GPT trace); "
                        "run: ONE run of the workload from ONE sender (one trace file = one run; seed selects the run)")
    p.add_argument("--flow-engine", choices=["process", "pool"], default="process",
                   help="process: one python process per flow and per receiver (original); pool: ONE sender process per host "
                        "and ONE sink process, flows run on threads (needed for bursts of >30 new flows/s)")
    p.add_argument("--flowgen-timeout", type=float, default=600.0,
                   help="pool engine: seconds to wait for the last flow after the last planned start")
    p.add_argument("--replay-max-s", type=float, default=0.0, help="run mode: stop after this many replay seconds (pilots)")
    p.add_argument("--replay-keep-idle", action="store_true", help="run mode: do not skip the idle start of the run")
    p.add_argument("--access-speed", default=None,
                   help="speed of the host links (default: link-speed). A single sender needs a faster access link "
                        "than the bottleneck (link-speed), otherwise no queue forms at the switch")
    p.add_argument("--fate-model-dir", default=None,
                   help="model directory (predictor/models/<name>): selects its libfate build, feature rows and replay trace")
    p.add_argument("--replay-min-mbps", type=float, default=50.0, help="eligible windows offer at least this load")
    p.add_argument("--replay-max-mbps", type=float, default=95.0, help="... and at most this load")
    p.add_argument("--output-dir", default="mininet/results")
    # FATE only
    repo = Path(__file__).resolve().parent.parent
    p.add_argument("--fate-lib", default=str(repo / "predictor" / "build" / "libfate.so"),
                   help="compiled predictor (make -C predictor)")
    p.add_argument("--fate-rows", default=str(repo / "predictor" / "data" / "rows_sample.f32"),
                   help="float32 matrix of model feature rows (n x 74)")
    p.add_argument("--fate-rows-meta", default=None,
                   help="CSV with a label_long column per row (default: <rows>.meta.csv)")
    p.add_argument("--fate-mode", choices=["predicted", "oracle"], default="predicted",
                   help="predicted: run the model on a label-matched row; oracle: mark the true class")
    p.add_argument("--fate-threshold", type=float, default=0.5)
    return p


def main():
    setLogLevel("info")
    parser = build_arg_parser()
    args = parser.parse_args()
    if args.config:
        config_path = Path(args.config)
        if not config_path.exists():
            config_path = Path(__file__).resolve().parent / "configs" / args.config
        apply_config(args, load_yaml_config(str(config_path)))
    if args.protocol_label:
        args.cc_algo = normalize_protocol(args.protocol_label)
    else:
        args.protocol_label = {"fadctcp": "FA-DCTCP", "oasis": "OASIS", "fate": "FATE", "dctcp": "DCTCP", "cubic": "TCP"}.get(args.cc_algo, args.cc_algo)

    if args.fate_model_dir:
        md = Path(args.fate_model_dir).resolve()
        repo = Path(__file__).resolve().parent.parent
        args.fate_lib = str(repo / "predictor" / "build" / md.name / "libfate.so")
        args.fate_rows = str(md / "rows_sample.f32")
        args.gpt_trace = str(md / "replay_trace.csv")
    if args.workload == "gpt-replay":
        trace_pids = len({r["pid"] for r in gpt_replay.load_trace(args.gpt_trace)})
        args.replay_senders = 1 if args.replay_mode == "run" else trace_pids
        args.duration = args.replay_window_s * args.replay_dilation   # run mode: replaced by the plan's duration
        if args.cc_algo == "fate":
            rows = Path(args.fate_rows)
            if rows.name == "rows_sample.f32":
                args.fate_rows = str(rows.with_name("rows_test.f32"))
            if not Path(args.fate_rows).exists():
                raise SystemExit(f"{args.fate_rows} not found: the replay classifies every flow from its own "
                                 "row; generate it with predictor/tools/prepare_rows.py --splits test")
        info(f"*** GPT replay ({args.replay_mode}): {args.replay_senders} sender(s)\n")
    else:
        if args.short_senders <= 0 or args.long_senders <= 0:
            raise SystemExit("short/long sender counts must be > 0")
        if args.short_senders + args.long_senders != 12:
            info("*** Warning: sender count is not 12; using custom configuration.\n")

    run_experiment(args)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    main()
