"""Open-loop W/S course. Shipped unchanged to the timing client by the bridge."""
import argparse
import json
import os
import socket
import time


def emit(row):
    print(json.dumps(row), flush=True)


def run(args):
    records = []
    period = 2_000_000_000
    start = time.monotonic_ns() + 100_000_000
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        for index in range(args.holds):
            key = "ws"[index % 2]
            for role, offset in (("press", 0), ("release", 1_800_000_000), ("retry", 1_920_000_000)):
                due = start + index * period + offset
                time.sleep(max(0, due - time.monotonic_ns()) / 1e9)
                sent = time.monotonic_ns()
                cpu = time.thread_time_ns()
                omit = role == "release" and args.drop_every > 0 and (index + 1) % args.drop_every == 0
                edge = "down" if role == "press" else "up"
                row = dict(kind="motion", hold=index+1, key=key, role=role, edge=edge,
                           due_ns=due, stamp=sent, omit=omit)
                if args.peer and not omit:
                    udp.sendto(f"t={sent} {edge} {key}".encode(), (args.peer, args.port))
                emit(row)
                records.append(dict(row, cpu_ns=time.thread_time_ns()-cpu, finish_ns=time.monotonic_ns()))
    emit(dict(kind="motion_end", source=records, cpus=sorted(os.sched_getaffinity(0)), policy=os.sched_getscheduler(0),
              priority=os.sched_getparam(0).sched_priority))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--peer")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--holds", type=int, required=True)
    p.add_argument("--drop-every", type=int, required=True)
    run(p.parse_args())
