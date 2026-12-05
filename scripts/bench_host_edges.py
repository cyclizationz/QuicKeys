#!/usr/bin/env python3
"""Open-loop, one-host UDP to HID-stream experiment. Never opens a keyboard."""
import argparse
from collections import defaultdict
import csv
import gzip
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import threading
import time


def wait_until(deadline):
    remaining = deadline - time.monotonic_ns()
    if remaining > 0:
        time.sleep(remaining / 1e9)


def read_report(stream):
    report = bytearray()
    while len(report) < 8:
        fragment = stream.recv(8 - len(report))
        if not fragment:
            raise EOFError("HID stream closed before a complete report")
        report.extend(fragment)
    return bytes(report)


def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    raw = args.out / "worker.csv"
    log = args.out / "daemon.log"
    count = 5 * args.groups
    parent, child = socket.socketpair()
    child.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024)
    buffer_bytes = child.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)
    parent.settimeout(3)
    writes, reads, errors = [], [], []
    with parent, child, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, log.open("w") as logfd:
        command = [str(args.daemon.resolve()), "--udp-edges", "127.0.0.1:0",
                   "--hid-fd", str(child.fileno()), "--edge-trace", str(raw),
                   "--deadline-ms", "0", "--watchdog-ms", "200", "--stuck-ms", "300"]
        if args.hid_queue:
            command += ["--hid-queue", str(args.hid_queue)]
        process = subprocess.Popen(command, pass_fds=(child.fileno(),), stderr=logfd)
        child.close()
        peer = None
        try:
            until = time.monotonic() + 5
            while time.monotonic() < until and process.poll() is None:
                match = re.search(r"udp_port=(\d+)", log.read_text())
                if match:
                    peer = ("127.0.0.1", int(match[1]))
                    break
                time.sleep(.01)
            if peer is None:
                raise RuntimeError("daemon failed to become ready; inspect daemon.log")
            # Pin before launching the data stream, including the existing watchdog.
            for task in Path(f"/proc/{process.pid}/task").iterdir():
                os.sched_setaffinity(int(task.name), {args.cpu})
            policy = os.sched_getscheduler(process.pid)
            start = time.monotonic_ns() + 30_000_000

            def reader():
                try:
                    wait_until(start + args.pause_ms * 1_000_000)
                    for _ in range(count):
                        report = read_report(parent)
                        reads.append((time.monotonic_ns(), report))
                except (OSError, EOFError) as exc:
                    errors.append(str(exc))

            worker = threading.Thread(target=reader)
            worker.start()
            for index in range(count):
                due = start + (index // 5) * 12_500_000
                wait_until(due)
                sent = time.monotonic_ns()
                edge = "up" if index % 2 else "down"
                udp.sendto(f"t={sent} {edge} a".encode(), peer)
                writes.append((due, sent, edge))
            worker.join()
            if errors or len(reads) != count:
                raise RuntimeError(f"sent={count}, reports={len(reads)}, errors={errors}")
            # No snapshot has certified this held key. Suppress its release at source.
            udp.sendto(b"down a", peer)
            if read_report(parent)[2] != 4:
                raise RuntimeError("fault trial did not start held")
            suppressed = time.monotonic_ns()
            parent.settimeout(.350)
            try:
                unexpected = read_report(parent).hex()
            except socket.timeout:
                unexpected = None
            observed = time.monotonic_ns() - suppressed
            udp.sendto(b"up a", peer)
            parent.settimeout(3)
            cleanup = read_report(parent).hex()
        finally:
            process.send_signal(signal.SIGTERM)
            if peer:
                udp.sendto(b"quit", peer)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if process.returncode:
            raise RuntimeError(f"daemon exited {process.returncode}")
    with raw.open() as f:
        samples = {int(r["send_ns"]): r for r in csv.DictReader(f) if int(r["send_ns"])}
    if len(samples) != count:
        raise RuntimeError(f"expected {count} distinct trace IDs, got {len(samples)}")
    fields = ["seq", "due_ns", "edge", "sink_ns", "hid_hex", *next(iter(samples.values()))]
    with gzip.open(args.out / "edges.csv.gz", "wt", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for seq, ((due, sent, edge), (sink, report)) in enumerate(zip(writes, reads)):
            writer.writerow(dict(seq=seq, due_ns=due, edge=edge, sink_ns=sink,
                                 hid_hex=report.hex(), **samples[sent]))
    incorrect = sum(report != (b"\x00\x00\x04" + bytes(5) if edge == "down" else bytes(8))
                    for (_, _, edge), (_, report) in zip(writes, reads))
    queue_log = re.search(r"\[hid-queue\] replaced=(\d+) failures=(\d+)", log.read_text())
    if args.hid_queue and (not queue_log or queue_log.groups() != ("0", "0")):
        raise RuntimeError("unexpected HID queue replacements or delivery failures; inspect daemon.log")
    summary = dict(hid_queue=args.hid_queue, groups=args.groups, daemon_cpu=args.cpu, linux_policy=policy, pause_ms=args.pause_ms,
                   sndbuf_bytes=buffer_bytes, start_ns=start, end_ns=reads[-1][0],
                   sent=count, received=len(reads), incorrect=incorrect,
                   suppressed_release_observation_ns=observed, unsolicited_report=unexpected,
                   cleanup_report=cleanup)
    (args.out / "run.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    if incorrect or cleanup != "00" * 8 or any(r["handoff_ok"] != "1" for r in samples.values()):
        raise RuntimeError("HID report verification failed")


def summarize(paths):
    groups = defaultdict(list)
    for path in paths:
        archive = path / "edges.csv.gz" if path.is_dir() else path
        with gzip.open(archive, "rt") as stream:
            for row in csv.DictReader(stream):
                groups[row.get("block", path.name)].append(row)
    print("block                     n  CPU p95/max us (>40)  handoff max ms  lock wait max us  send-to-sink p95/max ms")
    for name, rows in sorted(groups.items()):
        cpu = sorted(int(r["prewrite_cpu_ns"]) / 1e3 for r in rows)
        write = max((int(r["done_ns"]) - int(r["write_start_ns"])) / 1e6 for r in rows)
        lock = max(int(r["lock_wait_ns"]) / 1e3 for r in rows)
        sink = sorted((int(r["sink_ns"]) - int(r["send_ns"])) / 1e6 for r in rows)
        rank = math.ceil(.95 * len(cpu)) - 1
        print(f"{name:23} {len(cpu):4}  {cpu[rank]:6.2f}/{cpu[-1]:6.2f} ({sum(x>40 for x in cpu):3})"
              f"  {write:12.3f}  {lock:16.2f}  {sink[rank]:7.3f}/{sink[-1]:7.3f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    bench = commands.add_parser("run")
    bench.add_argument("--daemon", type=Path, required=True)
    bench.add_argument("--out", type=Path, required=True)
    bench.add_argument("--cpu", type=int, required=True)
    bench.add_argument("--hid-queue", type=int, default=0)
    bench.add_argument("--pause-ms", type=int, default=0)
    bench.add_argument("--groups", type=int, default=80)
    stats = commands.add_parser("summary")
    stats.add_argument("blocks", type=Path, nargs="+")
    args = parser.parse_args()
    if args.command == "run":
        if args.groups <= 0 or args.groups % 2 or args.groups * 5 + 2 > 65536 or args.pause_ms < 0:
            parser.error("use a positive even group count fitting the trace and a nonnegative pause")
        run(args)
    else:
        summarize(args.blocks)
