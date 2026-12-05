"""Rescore a completed six-arm WAN matrix without modifying original records."""
import argparse
from bisect import bisect_left
import csv
from fractions import Fraction
import gzip
import json
from math import ceil
from pathlib import Path
import shutil
import subprocess
import tempfile

from motion_analysis import summarize
from run_wan_matrix import read_result


def read(path):
    return json.loads(path.read_text())


def key_bounds(source, pictures, case, writer):
    """No causal picture can be observed before the first output after issue."""
    classified = {}
    times = [r["ns"] for r in pictures]
    for cmd in source["source"]:
        if cmd["role"] == "retry":
            continue
        idx = bisect_left(times, cmd["stamp"])
        # An absent later picture is censored. Do not silently drop the command.
        delta = (times[idx]-cmd["stamp"])/1e6 if idx < len(times) else None
        goal = 240 if cmd["omit"] else 120
        writer.writerow([case, cmd["hold"], cmd["role"], goal, cmd["stamp"],
                         pictures[idx]["pts"] if delta is not None else None, delta])
        classified.setdefault(goal, []).append(delta)
    result = {}
    for goal, values in classified.items():
        known = sorted(v for v in values if v is not None)
        result[goal] = dict(actions=len(values), censored=len(values)-len(known),
                            certain_misses=sum(v>goal for v in known),
                            empirical_p95_lower_bound_ms=known[ceil(.95*len(known))-1]
                            if len(known)==len(values) else None)
    return result


def analyze(args):
    args.out.mkdir(parents=True, exist_ok=True)
    records = {}
    with (args.out/"key-bounds.csv").open("w", newline="") as f, gzip.open(
            args.out/"decoded-pictures.csv.gz","wt",newline="") as g:
        key_writer, frames = csv.writer(f,lineterminator="\n"), csv.writer(g,lineterminator="\n")
        key_writer.writerow(["case","hold","edge_role","goal_ms","g5_issue_ns","next_pts","lower_bound_ms"])
        frames.writerow(["case","index","pts","g5_observed_ns"])
        for label, cpu in (("return-off",None),("return-on-shared",0),("return-on-separate",1)):
            for loss in (0,4):
                case = f"{label}-drop-{loss}"
                logs = sorted(args.matrix.glob(case+".attempt-*.log")) + list(args.matrix.glob(case+".log"))
                result = next((r for log in logs if (r := read_result(log, loss, 0, cpu))), None)
                if not result or not result["covered"]:
                    raise ValueError(f"incomplete matrix record: {case}")
                d = Path(result["trial"])
                media, source = read(d/"summary.json"), read(d/"motion-source.json")
                with tempfile.TemporaryDirectory() as tmp:
                    copy = Path(tmp)
                    for filename in ("motion-source.json","camera-worker.csv","motion-ticks.csv","motion-events.jsonl"):
                        shutil.copyfile(d/filename, copy/filename)
                    try:
                        summarize(copy)
                    except ValueError as exc:
                        if str(exc) != "motion qualification failed; inspect motion-summary.json":
                            raise
                    motion = read(copy/"motion-summary.json")
                row = dict(source_cpus=source["cpus"], original_motion_passed=result["motion_passed"],
                           motion=motion,media=media, capture_coverage_verified=True)
                records[case] = row
                if cpu is None:
                    continue
                decoded = [json.loads(line) for line in (d/"g5-decode.jsonl").read_text().splitlines()]
                pics = [r for r in decoded if r["kind"]=="picture"]
                tb = Fraction(next(r["value"] for r in decoded if r["kind"]=="timebase"))
                info = json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0",
                    "-show_entries","stream=time_base:packet=pts","-of","json",str(d/"viewport.ts")]))
                sender_tb = Fraction(info["streams"][0]["time_base"])
                if ([x["pts"]*tb for x in pics] != [int(x["pts"])*sender_tb for x in info["packets"]]
                        or len(pics)!=3600 or decoded[-1]["exit_code"]!=0):
                    raise ValueError(f"return path mismatch: {case}")
                frames.writerows((case,r["index"],r["pts"],r["ns"]) for r in pics)
                gaps = [(b["ns"]-a["ns"])/1e6 for a,b in zip(pics,pics[1:])]
                late = sum(v>2000/60 for v in gaps)
                if late != media["return_video"]["gaps_over_two_periods"]:
                    raise ValueError("gap count mismatch")
                row["continuity"] = dict(gaps=len(gaps),late=late, percent_within=100*(1-late/len(gaps)),
                                         passed=late<=.01*len(gaps))
                row["g5_key_to_next_output"] = key_bounds(source,pics,case,key_writer)
    (args.out/"summary.json").write_text(json.dumps(records,indent=2)+"\n")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("matrix",type=Path)
    p.add_argument("out",type=Path)
    analyze(p.parse_args())
