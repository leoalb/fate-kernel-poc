#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Flow sender: ONE process per sender host that starts every planned flow on a thread at its planned time.

Replaces "one Python process per flow" (fadctcp_dumbbell.py's flow_sender.py) for workloads with bursts: starting a flow is
a thread start (about a hundred microseconds) instead of a process start (about 70 ms of CPU), so 190 new flows in one
second are launched on time. A flow does what the per-flow helper does:
  create socket, set the congestion control per socket, (FATE) predict the class from the flow's own feature row and set
  SO_MARK, connect (retrying while the sink is not listening or the neighbour is not resolved; the retries are not timed),
  send `size` bytes, shutdown(SHUT_WR), wait for the sink to close (end of the FCT), report the CC the socket really used.

The plan is a JSON list of {id, start_s, size, port, cls, fate_row, fate_class}; start_s is relative to --t0-epoch.
The FCT clock starts right before connect() (after the FATE prediction and SO_MARK), the same point for every protocol, so
FATE is not charged for userspace model latency; `fct_incl_predict_s` counts from socket creation and includes it.
Results are appended to --out as one JSON object per line when each flow ends.
"""
import argparse
import ctypes
import json
import os
import socket
import sys
import threading
import time

ap = argparse.ArgumentParser()
ap.add_argument("--plan", required=True)
ap.add_argument("--dst", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--t0-epoch", type=float, required=True, help="epoch second that plan time 0 maps to")
ap.add_argument("--cc", default="")
ap.add_argument("--timeout", type=float, default=600.0, help="seconds to wait for the last flow after its start")
ap.add_argument("--retry-s", type=float, default=60.0, help="how long a flow retries to connect")
ap.add_argument("--chunk", type=int, default=65536)
ap.add_argument("--fate-lib")
ap.add_argument("--fate-rows")
ap.add_argument("--fate-threshold", type=float, default=0.5)
args = ap.parse_args()

plan = sorted(json.load(open(args.plan)), key=lambda f: f["start_s"])
payload = memoryview(b"x" * args.chunk)
out = open(args.out, "a", buffering=1)
out_lock = threading.Lock()

lib = rows_fd = None
nfeat = 0
if args.fate_lib:
    lib = ctypes.CDLL(args.fate_lib)
    lib.fate_predict_proba.restype = ctypes.c_float
    lib.fate_predict_proba.argtypes = [ctypes.POINTER(ctypes.c_float)]
    lib.fate_set_socket_class.argtypes = [ctypes.c_int, ctypes.c_uint]
    lib.fate_num_features.restype = ctypes.c_uint
    nfeat = lib.fate_num_features()
    if args.fate_rows:
        rows_fd = os.open(args.fate_rows, os.O_RDONLY)


def run_flow(f):
    deadline = time.time() + args.retry_s
    sock = None
    fate = {}
    start = conn_start = 0.0
    while True:
        start = time.time()                             # start lag and fct_incl_predict_s count from here
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if args.cc:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, args.cc.encode())
        if lib is not None:
            t0 = time.perf_counter_ns()
            if f.get("fate_class"):                     # oracle: mark the true class without the model
                prob, cls = -1.0, int(f["fate_class"])
            else:
                buf = os.pread(rows_fd, nfeat * 4, f["fate_row"] * nfeat * 4)
                row = (ctypes.c_float * nfeat).from_buffer_copy(buf)
                prob = lib.fate_predict_proba(row)
                cls = 1 if prob > args.fate_threshold else 2
            t1 = time.perf_counter_ns()
            rc = lib.fate_set_socket_class(sock.fileno(), cls)
            t2 = time.perf_counter_ns()
            fate = {"fate_class": cls, "fate_prob": prob, "fate_predict_us": (t1 - t0) / 1e3,
                    "fate_mark_us": (t2 - t1) / 1e3, "fate_mark_rc": rc}
        conn_start = time.time()                        # FCT clock: the same point for every protocol
        try:
            sock.connect((args.dst, f["port"]))
            break
        except OSError as exc:
            # ECONNREFUSED: sink not listening yet; EHOSTUNREACH/ENETUNREACH: neighbour not resolved yet
            sock.close()
            if exc.errno not in (111, 113, 101) or time.time() > deadline:
                return {"id": f["id"], "error": f"connect failed: {exc}"}
            time.sleep(0.005)
    remain = f["size"]
    try:
        while remain > 0:
            n = min(remain, args.chunk)
            sock.sendall(payload[:n])
            remain -= n
        sock.shutdown(socket.SHUT_WR)
        sock.settimeout(args.timeout)
        while sock.recv(4096):                          # the sink closes after reading everything
            pass
    except OSError as exc:
        sock.close()
        return {"id": f["id"], "error": f"transfer failed: {exc}", "start_epoch": start}
    end = time.time()
    try:
        cc_end = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, 16).split(b"\0")[0].decode()
        ecn = 1 if (sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 64)[5] & 8) else 0
    except OSError:
        cc_end, ecn = "?", -1
    sock.close()
    return {"id": f["id"], "fct_s": end - conn_start, "fct_incl_predict_s": end - start, "start_epoch": start,
            "cc_end": cc_end, "ecn": ecn, **fate}


def worker(f):
    try:
        r = run_flow(f)
    except Exception as exc:                            # never lose a flow silently
        r = {"id": f["id"], "error": f"internal error: {exc!r}"}
    r["planned_start_s"] = f["start_s"]
    r["start_lag_s"] = (r["start_epoch"] - (args.t0_epoch + f["start_s"])) if "start_epoch" in r else None
    with out_lock:
        out.write(json.dumps(r) + "\n")


threading.stack_size(512 * 1024)
threads = []
for f in plan:
    delay = args.t0_epoch + f["start_s"] - time.time()
    if delay > 0:
        time.sleep(delay)
    th = threading.Thread(target=worker, args=(f,), daemon=True)
    th.start()
    threads.append(th)

last = time.time() + args.timeout
for th in threads:
    th.join(timeout=max(0.1, last - time.time()))
alive = sum(1 for th in threads if th.is_alive())
print(f"sender done: {len(plan)} flows planned, {alive} still running at the timeout", flush=True)
sys.exit(0)
