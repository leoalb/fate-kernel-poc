#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Flow sink: ONE process that listens on every planned port and drains the connections.

The per-flow helpers of fadctcp_dumbbell.py start a Python process per flow and per receiver; a burst of ~200 new flows in
one second then starts ~400 processes and the experiment falls seconds behind its plan. This sink instead listens on all
planned ports from a single epoll loop. Each accepted connection is read until EOF and then closed, so the sender's FCT
(which ends when the receiver closes) keeps the meaning it has in the per-flow helpers.

  flowgen_sink.py --ports-file ports.json --cc fate --ready-file sink.ready
"""
import argparse
import json
import os
import resource
import select
import signal
import socket
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--ports-file", required=True, help="JSON list of TCP ports to listen on")
ap.add_argument("--bind", default="0.0.0.0")
ap.add_argument("--cc", default="", help="congestion control set on the listeners (accepted sockets inherit it)")
ap.add_argument("--ready-file", help="created once every listener is bound")
args = ap.parse_args()

soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
try:
    resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
except (ValueError, OSError):
    pass

ports = json.load(open(args.ports_file))
ep = select.epoll()
listeners = {}
for port in ports:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if args.cc:
        # a NEEDS_ECN sender puts ECT(1) on its SYN; a listener whose CC does not need ECN refuses ECN
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, args.cc.encode())
    s.bind((args.bind, port))
    s.listen(256)
    s.setblocking(False)
    listeners[s.fileno()] = s
    ep.register(s.fileno(), select.EPOLLIN)

conns = {}
accepted = closed = 0
running = True


def stop(*_):
    global running
    running = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)

if args.ready_file:
    open(args.ready_file, "w").write(str(os.getpid()))
print(f"sink listening on {len(listeners)} ports", flush=True)

while running:
    try:
        events = ep.poll(0.5)
    except InterruptedError:
        continue
    for fd, ev in events:
        if fd in listeners:
            while True:
                try:
                    c, _ = listeners[fd].accept()
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    break
                c.setblocking(False)
                conns[c.fileno()] = c
                ep.register(c.fileno(), select.EPOLLIN)
                accepted += 1
            continue
        c = conns.get(fd)
        if c is None:
            continue
        drop = False
        while True:
            try:
                data = c.recv(1 << 20)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:           # reset by the peer
                drop = True
                break
            if not data:               # EOF: the sender has sent everything
                drop = True
                break
        if drop:
            ep.unregister(fd)
            del conns[fd]
            c.close()                  # this close is what ends the sender's FCT
            closed += 1

print(f"sink done: accepted {accepted}, closed {closed}", flush=True)
