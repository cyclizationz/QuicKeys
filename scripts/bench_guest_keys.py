#!/usr/bin/env python3
"""Measure UDP send to guest evdev acknowledgment on the sending laptop clock."""
import argparse
from contextlib import ExitStack
import csv
import json
import math
import random
import socket
import time
from pathlib import Path


def benchmark(args):
    rng = random.Random(args.seed)
    rows = []
    with ExitStack() as stack:
        if args.ack_socket:
            ack = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
            ack.settimeout(args.timeout)
            ack.connect(args.ack_socket)
        else:
            ack = stack.enter_context(socket.create_connection(("127.0.0.1", args.ack_port), args.timeout))
        if args.report_port:
            reports = stack.enter_context(socket.create_connection(("127.0.0.1", args.report_port), args.timeout))
            reports.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        else:
            udp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            target = (socket.gethostbyname(args.peer or "127.0.0.1"), args.udp_port)
        output = stack.enter_context(args.csv.open("x", newline=""))
        writer = csv.writer(output)
        writer.writerow(["mode", "tap", "edge", "send_ns", "ack_ns", "status"])
        ack.sendall(b"?")
        if ack.recv(1) != b"!":
            raise RuntimeError("guest probe handshake failed")

        pending = {}

        def send(mode, tap, edge):
            start = time.monotonic_ns()
            if args.report_port:
                reports.sendall(bytes([0, 0, 4 if edge == "down" else 0, 0, 0, 0, 0, 0]))
            else:
                # Remote monotonic clocks have unrelated origins. Plain edges are
                # supported by the daemon and omit its same-clock age filter.
                prefix = "" if args.peer else f"t={start} "
                udp.sendto(f"{prefix}{edge} a".encode(), target)
            pending[edge] = (mode, tap, start)
            return start

        def receive(mode, tap, edge, start):
            expected = b"D" if edge == "down" else b"U"
            try:
                actual = ack.recv(1)
            except TimeoutError as exc:
                raise RuntimeError(f"{mode} tap {tap}: no guest ACK for {edge} after {args.timeout}s") from exc
            end = time.monotonic_ns()
            if actual != expected:
                raise RuntimeError(f"{mode} tap {tap}: expected {expected!r}, got {actual!r}")
            del pending[edge]
            rows.append((mode, edge, (end - start) / 1e6))
            writer.writerow([mode, tap, edge, start, end, "ack"])

        try:
            for mode in ("isolated", "burst"):
                for tap in range(args.pairs):
                    time.sleep(rng.uniform(0.001, 0.015))
                    down = send(mode, tap, "down")
                    if mode == "isolated":
                        receive(mode, tap, "down", down)
                        time.sleep(rng.uniform(0.001, 0.015))
                    up = send(mode, tap, "up")
                    if mode == "burst":
                        receive(mode, tap, "down", down)
                    receive(mode, tap, "up", up)
        finally:
            for edge, (mode, tap, start) in pending.items():
                writer.writerow([mode, tap, edge, start, "", "unconfirmed"])
            if pending and not args.report_port:
                # Release a potentially held test key after a failed trial.
                udp.sendto(b"up a", target)
    for mode in ("isolated", "burst"):
        times = sorted(t for m, _, t in rows if m == mode)
        result = {"mode": mode, "received": len(times), "expected": 2 * args.pairs}
        for p in (50, 95, 99, 100):
            result[f"p{p}_ms"] = round(times[math.ceil(p / 100 * len(times)) - 1], 3)
        print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    ack = parser.add_mutually_exclusive_group(required=True)
    ack.add_argument("--ack-socket")
    ack.add_argument("--ack-port", type=int, help="loopback TCP guest serial port")
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=200)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--udp-port", type=int, default=4444, help="send edges through QuicKeys")
    source.add_argument("--report-port", type=int, help="send HID reports directly to a QEMU loopback chardev")
    parser.add_argument("--peer", metavar="HOST", help="send UDP to this IPv4 host, omitting cross-machine timestamps")
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--seed", type=int, default=714)
    options = parser.parse_args()
    if options.peer and options.report_port:
        parser.error("--peer uses the UDP path and cannot be combined with --report-port")
    if options.pairs < 1:
        parser.error("--pairs must be positive")
    benchmark(options)
