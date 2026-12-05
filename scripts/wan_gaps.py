#!/usr/bin/env python3
"""One-way UDP freshness probes. Each run logs explicit sender and receiver clocks."""
import argparse
import csv
import gzip
import json
import math
from pathlib import Path
import socket
import struct
import time
import uuid

PACKET = struct.Struct("!16sQQ")
FIELDS = ("session", "seq", "send_ns", "receive_ns")


def collect(args):
    session = uuid.UUID(args.session)
    peer = socket.gethostbyname(args.peer)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, args.out.open("x", newline="") as out:
        log = csv.writer(out)
        log.writerow(FIELDS)
        if args.command == "send":
            sock.connect((peer, args.port))
            start = time.monotonic_ns()
            for seq in range(args.count):
                due = start + round(seq * 1e9 / args.hz)
                remaining = due - time.monotonic_ns()
                if remaining > 0:
                    time.sleep(remaining / 1e9)
                sent = time.monotonic_ns()
                sock.send(PACKET.pack(session.bytes, seq, sent))
                log.writerow((session, seq, sent, ""))
        else:
            sock.bind((args.bind, args.port))
            end = time.monotonic() + args.duration
            while (remaining := end - time.monotonic()) > 0:
                sock.settimeout(remaining)
                try:
                    data, addr = sock.recvfrom(PACKET.size + 1)
                except socket.timeout:
                    break
                received = time.monotonic_ns()
                if addr[0] != peer or len(data) != PACKET.size:
                    continue
                tag, seq, sent = PACKET.unpack(data)
                if tag == session.bytes:
                    log.writerow((session, seq, sent, received))


def read_log(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", newline="") as f:
        return list(csv.DictReader(f))


def analyze(args):
    recvs = read_log(args.receiver)
    sends = read_log(args.sender) if args.sender else None
    reference = sends if sends is not None else recvs
    sessions = {r["session"] for r in reference}
    if len(sessions) > 1 or (sends is not None and not sends):
        raise ValueError("expected records from one probe session")
    tag = next(iter(sessions), None)
    sent = {int(r["seq"]): int(r["send_ns"]) for r in reference}
    if sends is not None and list(sent) != list(range(len(sends))):
        raise ValueError("sender log must contain contiguous attempts starting at zero")
    period = 1e9 / args.hz
    previous = None
    seen = set()
    duplicates = stale = 0
    gaps = []
    for r in recvs:
        seq, recv = int(r["seq"]), int(r["receive_ns"])
        if r["session"] != tag or sent.get(seq) != int(r["send_ns"]):
            raise ValueError("sender and receiver records disagree")
        if seq in seen:
            duplicates += 1
            continue
        seen.add(seq)
        if previous:
            i, gi = previous
            if seq < i:
                stale += 1
                continue
            gap = recv - gi
            if gap < 0:
                raise ValueError("receiver log is not in arrival order")
            skipped = seq - i - 1
            launch_error = sent[seq] - sent[i] - (seq - i) * period
            variation = gap - (sent[seq] - sent[i])
            gaps.append(dict(start_seq=i, end_seq=seq, skipped_at_recovery=skipped,
                             fresh_gap_ms=gap/1e6, excess_ms=max(0, gap-period)/1e6,
                             sender_error_ms=launch_error/1e6, delay_change_ms=variation/1e6,
                             adjusted_excess_ms=max(0, skipped*period+variation)/1e6))
        previous = seq, recv
    excess = sorted(g["excess_ms"] for g in gaps)
    gap_fields = ["start_seq", "end_seq", "skipped_at_recovery", "fresh_gap_ms", "excess_ms",
                  "sender_error_ms", "delay_change_ms", "adjusted_excess_ms"]
    with args.out.open("x", newline="") as out:
        table = csv.DictWriter(out, fieldnames=gap_fields)
        table.writeheader()
        table.writerows(gaps)
    first_seq = int(recvs[0]["seq"]) if recvs else None
    print(json.dumps(dict(sent=len(sent) if sends is not None else None, unique_received=len(seen),
                          unobserved=len(sent)-len(seen) if sends is not None else None,
                          duplicates=duplicates, stale_arrivals=stale,
                          first_fresh_seq=first_seq, last_fresh_seq=previous[0] if previous else None,
                          trailing_sent_unobserved=(len(sent)-1-previous[0] if previous else len(sent))
                          if sends is not None else None,
                          completed_gaps=len(gaps),
                          p95_excess_ms=excess[math.ceil(.95*len(excess))-1] if gaps else None,
                          largest_completed_gap=max(gaps,key=lambda g:g["fresh_gap_ms"]) if gaps else None),
                     indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="command", required=True)
    send = cmd.add_parser("send")
    receive = cmd.add_parser("receive")
    analyze_cmd = cmd.add_parser("analyze")
    for p in (send, receive, analyze_cmd):
        p.add_argument("--out", type=Path, required=True)
    for p in (send, receive):
        p.add_argument("--peer", required=True, help="peer private IPv4 address or hostname")
        p.add_argument("--session", required=True, help="matching UUID for one direction of one block")
        p.add_argument("--port", type=int, default=5450)
    for p in (send, analyze_cmd):
        p.add_argument("--hz", type=float, default=60)
    send.add_argument("--count", type=int, default=3600)
    receive.add_argument("--bind", required=True)
    receive.add_argument("--duration", type=float, default=75)
    analyze_cmd.add_argument("--sender", type=Path, help="optional sender log for total/loss accounting")
    analyze_cmd.add_argument("--receiver", type=Path, required=True)
    args = parser.parse_args()
    duration = getattr(args, "duration", 1)
    if not 0 < getattr(args, "hz", 60) <= 1000 or getattr(args, "count", 1) <= 0 or not (0 < duration < math.inf):
        parser.error("require 0 < hz <= 1000 and positive count/duration")
    if args.command == "analyze":
        analyze(args)
    else:
        collect(args)
