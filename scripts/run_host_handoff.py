#!/usr/bin/env python3
"""Run the host-only direct/queued measurements under idle and software-rendered Sponza."""
import argparse
import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def renderer_sample(pid):
    # Process stat includes all Blender threads. Fields 14/15 follow comm and state.
    proc = Path(f"/proc/{pid}")
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    stamp = time.monotonic_ns()
    memory = {}
    for line in (proc / "status").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("VmRSS", "VmHWM"):
            memory[key] = int(value.split()[0])
    return dict(stamp_ns=stamp, cpu_ticks=int(fields[11]) + int(fields[12]),
                rss_kib=memory["VmRSS"], lifetime_peak_rss_kib=memory["VmHWM"])


def run_blocks(args, condition, runs, renderer=None):
    arms = [("direct", 0, 0), ("queue", 0, 64), ("direct-pause", 80, 0), ("queue-pause", 80, 64)]
    for repetition, order in [("a", arms), ("b", reversed(arms))]:
        for name, pause, capacity in order:
            path = args.out / f"{condition}-{name}-{repetition}"
            before = renderer_sample(renderer.pid) if renderer else None
            subprocess.run([sys.executable, str(ROOT / "scripts/bench_host_edges.py"), "run",
                            "--daemon", str(args.daemon), "--out", str(path), "--cpu", str(args.cpu),
                            "--pause-ms", str(pause), "--hid-queue", str(capacity)], check=True)
            record = json.loads((path / "run.json").read_text())
            if renderer:
                if renderer.poll() is not None:
                    raise RuntimeError("renderer exited during the block")
                after = renderer_sample(renderer.pid)
                record["renderer_before"] = before
                record["renderer_after"] = after
                record["renderer_cpu_ticks"] = after["cpu_ticks"] - before["cpu_ticks"]
                if record["renderer_cpu_ticks"] <= 0:
                    raise RuntimeError("renderer consumed no CPU during the block")
            runs[path.name] = record


def main(args):
    args.out.mkdir(parents=True, exist_ok=False)
    runs = {}
    run_blocks(args, "idle", runs)
    marker = args.out.resolve() / "render.ready"
    environment = dict(os.environ, LIBGL_ALWAYS_SOFTWARE="1", LP_NUM_THREADS="4", QK_RENDER_READY=str(marker))
    command = ["taskset", "-c", args.renderer_cpus, "blender", "-b", "-t", "4", "--factory-startup",
               "--python-exit-code", "1", "--python", str(ROOT / "renderer/sponza_view.py"),
               "--python", str(ROOT / "renderer/host_load.py"), "--", str(args.scene.resolve())]
    with (args.out / "blender.log").open("w") as log:
        renderer = subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT)
        try:
            until = time.monotonic() + 180
            while not marker.exists():
                if renderer.poll() is not None or time.monotonic() > until:
                    raise RuntimeError("renderer failed to start; see blender.log")
                time.sleep(.1)
            run_blocks(args, "render", runs, renderer)
        finally:
            renderer.terminate()
            try:
                renderer.wait(timeout=3)
            except subprocess.TimeoutExpired:
                renderer.kill()
                renderer.wait()
    manifest = dict(kernel=os.uname().release, renderer_cpus=args.renderer_cpus,
                    sender_cpus=sorted(os.sched_getaffinity(0)), clock_ticks_per_s=os.sysconf("SC_CLK_TCK"),
                    render_ready_ns=int(marker.read_text()), blocks=runs)
    (args.out / "runs.json").write_text(json.dumps(manifest, indent=2) + "\n")
    with gzip.open(args.out / "edges.csv.gz", "wt", newline="") as out:
        writer = None
        for name in runs:
            with gzip.open(args.out / name / "edges.csv.gz", "rt") as f:
                reader = csv.DictReader(f)
                if writer is None:
                    writer = csv.DictWriter(out, fieldnames=["block", *reader.fieldnames])
                    writer.writeheader()
                for row in reader:
                    writer.writerow(dict(block=name, **row))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--renderer-cpus", required=True)
    main(parser.parse_args())
