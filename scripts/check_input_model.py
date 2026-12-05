#!/usr/bin/env python3
"""Audit archived same-clock traces and evaluate two conditional host CPU models."""
import argparse
import csv
import gzip
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

TRACE = Path(__file__).resolve().parents[1] / "results_rtos/guest-auxtimes.csv.gz"
WINDOW_NS = 5_000_000
TOKEN_NS = 2_500_000  # Time to accumulate one token at 400 edges/s.


def arrival_stats(timestamps):
    """Peak count in half-open windows, witness span, and minimum integer bucket."""
    times = sorted(timestamps)
    left = peak = span = 0
    # Any consecutive n arrivals spanning d require n - d/TOKEN_NS tokens
    # on hand at the start. Maximize over all start/end pairs in one pass.
    max_start = times[0]
    burst_units = 0
    for end, timestamp in enumerate(times):
        while timestamp - times[left] >= WINDOW_NS:
            left += 1
        count = end - left + 1
        if count > peak:
            peak = count
            span = timestamp - times[left]
        max_start = max(max_start, timestamp - end * TOKEN_NS)
        burst_units = max(burst_units, (end + 1) * TOKEN_NS - timestamp + max_start)
    bucket = (burst_units + TOKEN_NS - 1) // TOKEN_NS
    return peak, span, bucket


def host_windows(burst):
    """Integer microseconds. Each level-i busy window has at most 30 us blocking."""
    periods = [5_000, 10_000, 10_000]
    costs = [80, 100, 20]
    answers = []
    for level, deadline in enumerate(periods):
        window = 30 + costs[level]
        while window <= deadline:
            if burst:
                demand = 30 + 40 * (burst + window // 2_500)
                for task in range(1, level + 1):
                    demand += ((window + periods[task] - 1) // periods[task]) * costs[task]
            else:
                demand = 30 + costs[level] + sum(
                    ((window + periods[h] - 1) // periods[h]) * costs[h] for h in range(level)
                )
            if demand == window:
                break
            window = demand
        answers.append(window)
    return answers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, default=TRACE, nargs="?")
    args = parser.parse_args()
    runs = defaultdict(list)
    with gzip.open(args.trace, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            runs[row["run"]].append(row)
    max_bucket = 0
    print("run               edges  send/5ms  parse/5ms  parse span ms  bucket  max ACK ms  ACK>120ms")
    for run, rows in sorted(runs.items()):
        sends = [int(row["send_ns"]) for row in rows]
        parses = [send + round(Decimal(row["daemon_receive_elapsed_ms"]) * 1_000_000)
                  for send, row in zip(sends, rows)]
        acks = [int(row["ack_ns"]) - send for send, row in zip(sends, rows)]
        peak, span, bucket = arrival_stats(parses)
        max_bucket = max(max_bucket, bucket)
        print(f"{run:16} {len(rows):6} {arrival_stats(sends)[0]:9} {peak:10} "
              f"{span / 1e6:14.6f} {bucket:7} {max(acks) / 1e6:11.6f} "
              f"{sum(ack > 120_000_000 for ack in acks):10}")
    print("Periodic RM responses (us):", *host_windows(0))
    print(f"Arrival-bounded FP busy windows (us), bucket {max_bucket}:", *host_windows(max_bucket))


if __name__ == "__main__":
    main()
