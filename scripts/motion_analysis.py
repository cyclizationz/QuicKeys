"""Join source intentions, daemon receipts, keyboard events and camera transforms."""
import argparse
from collections import Counter
from itertools import groupby
import csv
import json
import re
from pathlib import Path
from statistics import median


def distribution(values):
    return dict(min=min(values), median=median(values), max=max(values)) if values else None


def task(starts, cpu, response, deadline_ms):
    return dict(jobs=len(starts), gap_ms=distribution([(b-a)/1e6 for a,b in zip(starts, starts[1:])]),
                cpu_us=distribution([v/1000 for v in cpu]), deadline_ms=deadline_ms,
                observed_response_max_ms=max(response)/1e6 if response else None,
                misses=sum(x > deadline_ms*1e6 for x in response))


def summarize(out):
    source = json.loads((out/"motion-source.json").read_text())
    commands = source["source"]
    bridge = {x["stamp"]:x["bridge_ns"] for x in source["markers"]}
    with (out/"camera-worker.csv").open() as f:
        workers = [{k:int(v) for k,v in row.items()} for row in csv.DictReader(f) if int(row["send_ns"])]
    counts = Counter(row["send_ns"] for row in workers)
    worker = {x["send_ns"]:x for x in workers}
    attempted = {x["stamp"] for x in commands if not x["omit"]}
    missing = sorted(attempted-counts.keys())
    events = [json.loads(s) for s in (out/"motion-events.jsonl").read_text().splitlines()]
    with (out/"motion-ticks.csv").open() as f:
        ticks = [(int(r["start_ns"]),int(r["end_ns"]),int(r["cpu_ns"]),float(r["delta"]),r["keys"])
                 for r in csv.DictReader(f)]
    # The local marker for a direct WAN transmission is an independent SSH arrival.
    # Use UDP receipt for the press boundary. Never subtract clocks across machines.
    def boundary(cmd):
        row = worker.get(cmd["stamp"])
        return row["recv_ns"] if row else bridge[cmd["stamp"]]

    start = boundary(commands[0])
    end = min(source["end_ns"], start+2_000_000_000*source["holds"])
    ticks = [t for t in ticks if start <= t[0] < end]
    failures = [e for e in events if e["kind"]=="failure" and start <= e["ns"] < end]
    # A daemon receipt can precede Blender dispatch by one or more ticks.
    # When all physical key transitions are present in order, use the application's
    # own clock boundaries to assign motion. Retain receipt-based diagnostics
    # for malformed event sequences and never qualify an unmatched sequence.
    dispatched = [e for e in events if e["kind"]=="event" and start <= e["ns"] < end]
    expected_events = [(c["key"].upper(), "PRESS" if c["role"]=="press" else "RELEASE")
                       for c in commands if c["role"]!="retry"]
    sequence_matches = [(e["key"], e["value"]) for e in dispatched] == expected_events
    results = []
    for i in range(0,len(commands),3):
        press, release, retry = commands[i:i+3]
        lo = boundary(press)
        hi = boundary(commands[i+3]) if i+3 < len(commands) else end
        if sequence_matches:
            idx = 2*(i//3)
            lo = dispatched[idx]["ns"]
            hi = dispatched[idx+2]["ns"] if idx+2<len(dispatched) else end
        key = press["key"].upper()
        sign = 1 if key=="W" else -1
        steps = [t for t in ticks if lo <= t[0] < hi]
        edges = [e for e in events if lo <= e["ns"] < hi and e["kind"]=="event"]
        expected = [(key,"PRESS"),(key,"RELEASE")]
        directed = [t for t in steps if sign*t[3] > 1e-8]
        stop_ns = edges[-1]["ns"] if edges else hi
        after = [t for t in steps if t[0]>=stop_ns]
        stopped = len(after)>=2 and all(abs(t[3])<=1e-8 and not t[4] for t in after)
        moved = bool(directed) and not any(sign*t[3] < -1e-8 for t in steps)
        ordered = [(e["key"],e["value"]) for e in edges]==expected
        rescue_ns = boundary(retry)
        # For injected direct-WAN loss no receiver timestamp exists for the omission.
        known_intent = not source["remote"] or source["path"]=="forwarded UDP"
        intent = release["stamp"] if not source["remote"] else bridge[release["stamp"]]
        extra = [t for t in directed if intent <= t[0] < rescue_ns] if known_intent else []
        observed_repair = bool(ordered and stopped and retry["stamp"] in worker and stop_ns>=rescue_ns)
        stationary = [t for t in after if abs(t[3])<=1e-8 and not t[4]]
        stop_response = (stationary[1][1]-intent)/1e6 if known_intent and len(stationary)>=2 and ordered else None
        results.append(dict(stop_response_ms=stop_response, stationary_ticks_after_release=len(stationary), hold=press["hold"], omitted=release["omit"], moved=moved,
                            stopped=stopped, ordered_edges=ordered, stopped_after_retry=observed_repair,
                            travel_after_omission_before_retry=sum(abs(t[3]) for t in extra)
                            if known_intent and release["omit"] else None))
    moving = sum(abs(t[3])>1e-8 for t in ticks)
    ok = (sequence_matches and len(commands)==3*source["holds"] and not failures and bool(ticks) and not missing
          and set(counts)==attempted and all(n==1 for n in counts.values())
          and all(w["handoff_ok"] for w in workers)
          and all(r["moved"] and r["stopped"] and r["ordered_edges"] and
                  (not r["omitted"] or (r["stopped_after_retry"] and
                   (r["travel_after_omission_before_retry"] is None or r["travel_after_omission_before_retry"]>0))) for r in results))
    report = dict(passed=ok, application_sequence_matches=sequence_matches, path=source["path"], remote=source["remote"], holds=len(results),
                  intended_edges=2*len(results), injected_omissions=sum(r["omitted"] for r in results),
                  attempted_datagrams=len(attempted), missing_receipts=missing,
                  duplicate_receipts=sum(max(0,n-1) for n in counts.values()), observer_failures=failures,
                  moving_ticks=moving, total_ticks=len(ticks), motion_tick_fraction=moving/len(ticks) if ticks else None,
                  window_start_ns=start,window_end_ns=end, holds_observed=results,
                  tasks=dict(source=task([x["stamp"] for x in commands],[x["cpu_ns"] for x in commands],
                                        [x["finish_ns"]-x["due_ns"] for x in commands],2),
                             edge_worker=task([x["recv_ns"] for x in workers],[x["total_cpu_ns"] for x in workers],
                                              [x["done_ns"]-x["recv_ns"] for x in workers],2),
                             camera_tick=task([t[0] for t in ticks],[t[2] for t in ticks],
                                              [t[1]-t[0] for t in ticks],1000/60)),
                  source_policy=source["policy"],source_priority=source["priority"],
                  scheduler={k:sorted({(x["policy"],x["priority"]) for x in v}) for k,v in source["scheduler"].items()})
    if (out/"motion-writer.csv").exists():
        # Only pair by FIFO order when no states were replaced and every write succeeded.
        # Untagged cleanup releases follow all tagged packets.
        with (out/"motion-writer.csv").open() as f:
            writes = [{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
        good_queue = bool(re.search(r"replaced=0 failures=0\b", (out/"camera-daemon.log").read_text()))
        measured = writes[:len(workers)]
        if good_queue and workers and len(measured)==len(workers) and all(
                w["ok"] and w["start_ns"]>=e["write_start_ns"] for w,e in zip(measured,workers)):
            report["tasks"]["hid_writer"] = task([e["write_start_ns"] for e in workers],
                [w["cpu_ns"] for w in measured],
                [w["end_ns"]-e["write_start_ns"] for w,e in zip(measured,workers)],2)
        else:
            ok = report["passed"] = False
        report["daemon_threads"] = source["scheduler"]["daemon"]
    for omitted, group in groupby(sorted(results,key=lambda r:r["omitted"]),key=lambda r:r["omitted"]):
        values = [r["stop_response_ms"] for r in group if r["stop_response_ms"] is not None]
        deadline = 170 if omitted else 50
        report["repaired_stop" if omitted else "primary_stop"] = dict(
            deadline_ms=deadline, measured=len(values), response_ms=distribution(values),
            misses=sum(v>deadline for v in values))
    (out/"motion-summary.json").write_text(json.dumps(report,indent=2)+"\n")
    if not ok:
        raise ValueError("motion qualification failed; inspect motion-summary.json")
    print(f"{moving}/{len(ticks)} moving ticks; {len(results)} holds; {len(missing)} missing sent datagrams")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    summarize(p.parse_args().out)
