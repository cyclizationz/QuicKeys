"""Resume a G5 matrix, preserving completed negative observations and all attempt logs."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def read_result(log, loss, input_cpu, video_cpu):
    entries = [line.removeprefix("Trial directory: ") for line in log.read_text().splitlines()
               if line.startswith("Trial directory: ")]
    if len(entries) != 1:
        return None
    directory = Path(entries[0])
    try:
        media, motion, source = (json.loads((directory/name).read_text()) for name in
                                  ("summary.json", "motion-summary.json", "motion-source.json"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    if (source["drop_every"] != loss or source["cpus"] != [input_cpu] or not source["remote"]
            or source["path"] != "forwarded UDP" or source["holds"] != 28):
        raise ValueError(f"Input configuration differs in {directory}")
    receiver = media.get("return_video")
    if (receiver is None) != (video_cpu is None):
        raise ValueError(f"Return-video configuration differs in {directory}")
    if receiver and receiver["receiver_cpus"] != [video_cpu]:
        raise ValueError(f"Decoder CPU differs in {directory}")
    if int(media["stream"]["nb_read_frames"]) != 3600:
        return None
    covered = media["capture_start_ns"] <= motion["window_start_ns"] < motion["window_end_ns"] <= media["capture_end_ns"]
    video_ok = receiver is None or (media["receiver_count_matches"] and media["receiver_pts_match"])
    return dict(trial=str(directory), motion_passed=motion["passed"], video_passed=video_ok, covered=covered)


def run(args):
    out = args.matrix.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if args.input_cpu == args.decode_cpu:
        raise ValueError("The separate-CPU arm requires two different CPUs")
    with (out/"matrix.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for label, video_cpu in (("return-off", None), ("return-on-shared", args.input_cpu),
                                 ("return-on-separate", args.decode_cpu)):
            for loss in (0, 4):
                name = f"{label}-drop-{loss}"
                logs = sorted(out.glob(name+".attempt-*.log")) + list(out.glob(name+".log"))
                result = next((r for path in logs if (r := read_result(path, loss, args.input_cpu, video_cpu))), None)
                if result:
                    print(f"Retaining {name}: {result}", flush=True)
                    continue
                path = out/(name+".log")
                attempt = 1
                while path.exists():
                    path = out/f"{name}.attempt-{attempt}.log"
                    attempt += 1
                env = os.environ.copy()
                for var in ("QK_CAMERA_PEER", "QK_CAMERA_PORT", "QK_CAMERA_CHECK", "QK_WRITER_NICE",
                            "QK_VIDEO_SSH", "QK_G5_VIDEO_CPUS"):
                    env.pop(var, None)
                env.update(QK_CAMERA_SSH=args.g5, QK_CAMERA_IDENTITY=str(args.identity.resolve()),
                           QK_VIDEO_IDENTITY=str(args.identity.resolve()), QK_G5_INPUT_CPUS=str(args.input_cpu),
                           QK_DROP_EVERY=str(loss), QK_MOTION="1")
                if video_cpu is not None:
                    env.update(QK_VIDEO_SSH=args.g5, QK_G5_VIDEO_CPUS=str(video_cpu))
                print(f"Running {name}. Log: {path}", flush=True)
                with path.open("x", buffering=1) as log, subprocess.Popen(
                        ["bash","renderer/bench_g5_view.sh","--local"],cwd=ROOT,env=env,
                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True) as proc:
                    for line in proc.stdout:
                        log.write(line)
                        print(line,end="",flush=True)
                    code = proc.wait()
                result = read_result(path, loss, args.input_cpu, video_cpu)
                if result is None or (code and all(result[k] for k in ("motion_passed","video_passed","covered"))):
                    sys.exit(f"Incomplete run or launcher error ({code}). See {path}. Reuse this command to resume.")
                print(f"Recorded {name}: {result}", flush=True)
    print(f"All six conditions recorded. Matrix logs: {out}")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("matrix",type=Path)
    p.add_argument("g5")
    p.add_argument("identity",type=Path)
    p.add_argument("--input-cpu",type=int,required=True)
    p.add_argument("--decode-cpu",type=int,required=True)
    run(p.parse_args())
