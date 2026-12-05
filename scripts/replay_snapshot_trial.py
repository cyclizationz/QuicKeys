"""Replay a W/S trial in recorded host relay order. Both clocks stay local to their trace."""
import argparse
import bisect
import csv
import json
from pathlib import Path

from snapshot_order import InputOrder, USAGE


def json_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def transitions(before, after):
    return [(key.upper(), 'PRESS' if key in after else 'RELEASE') for key in sorted(before ^ after)]


def replay(directory):
    intents = json_lines(directory/'snapshot-intents.jsonl')
    source_times = [r['issue_ns'] for r in intents]
    messages = [(r['host_ns'], 'edge', rev, r) for rev, r in enumerate(intents, 1) if not r['omit']]
    with (directory/'snapshot-arrivals.csv').open() as f:
        for r in csv.DictReader(f):
            if 'revision' in r:
                revision = int(r['revision'])
            else:
                # Legacy sample times were truncated to milliseconds. Require the
                # entire millisecond to lie between the same two source intentions.
                start = int(r['source_ms']) * 1_000_000
                revision = bisect.bisect_right(source_times, start)
                if revision != bisect.bisect_right(source_times, start + 999_999):
                    raise ValueError('legacy snapshot revision ambiguous at this timestamp')
            bitmap = bytearray(32)
            bitmap[2], bitmap[3] = int(r['bitmap_byte_2']), int(r['bitmap_byte_3'])
            messages.append((int(r['host_ns']), 'snapshot', revision, bitmap))
    order = InputOrder()
    raw = set()
    original, corrected, stale_changes = [], [], []
    latest = 0
    timestamps = set()
    for ns, kind, revision, payload in sorted(messages, key=lambda m: m[0]):
        if ns in timestamps:
            raise ValueError('relay order ambiguous for simultaneous arrivals')
        timestamps.add(ns)
        before, corrected_before = raw.copy(), order.pressed.copy()
        if kind == 'edge':
            key, down = payload['key'], payload['down']
            if down:
                raw.add(key)
            else:
                raw.discard(key)
            order.edge(revision, key, down)
        else:
            raw = {k for k, u in USAGE.items() if payload[u // 8] & (1 << (u % 8))}
            merged = order.snapshot(revision, payload)
            wire_state = {k for k, u in USAGE.items() if merged[u // 8] & (1 << (u % 8))}
            if wire_state != order.pressed:
                raise ValueError('reconciled report differs from receiver state')
        delta = transitions(before, raw)
        if delta and revision < latest:
            stale_changes.append(dict(host_ns=ns, kind=kind, revision=revision, newer_revision=latest,
                                      hold=intents[latest-1]['hold'], changes=delta))
        latest = max(latest, revision)
        original.extend(delta)
        corrected.extend(transitions(corrected_before, order.pressed))

    events = json_lines(directory/'motion-events.jsonl')
    expected = [(r['key'].upper(), 'PRESS' if r['down'] else 'RELEASE') for r in intents]
    dispatch = [(r['key'], r['value']) for r in events if r['kind']=='event']
    hid = [(r['key'], r['value']) for r in events if r['kind']=='hid']
    return dict(expected=len(expected), observed=len(dispatch), snapshot_count=len(messages)-sum(not r['omit'] for r in intents),
                omitted_holds=[r['hold'] for r in intents if r['omit']],
                hid_equals_dispatch=hid==dispatch, arrival_order_reproduces_dispatch=original==dispatch,
                revision_replay_count=len(corrected), revision_replay_exact=expected==corrected,
                stale_state_changes=stale_changes, conflicting_snapshots=order.protected_snapshots,
                covered_edges=order.stale_edges)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    print(json.dumps(replay(p.parse_args().directory), indent=2))
