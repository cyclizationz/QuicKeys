"""Measure the software media path for one completed 1080p Sponza image."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


def timed(command):
    start = time.monotonic_ns()
    subprocess.run(command, stdin=subprocess.DEVNULL, check=True)
    return (time.monotonic_ns() - start) / 1e9


def main(args):
    args.out.mkdir(parents=True, exist_ok=False)
    common = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    with tempfile.TemporaryDirectory(dir=args.out) as scratch:
        stream = Path(scratch) / "media.ts"
        frames = 600
        # Decode the still once. Repetition deliberately supplies identical pictures.
        elapsed = timed(common + ["-framerate", "60", "-i", str(args.image), "-an",
            "-vf", "loop=loop=-1:size=1:start=0,setpts=N/(60*TB),format=yuv420p",
            "-frames:v", str(frames), "-c:v", "libx264", "-preset", "ultrafast",
            "-tune", "zerolatency", "-bf", "0", "-g", "60", "-b:v", "12000k",
            "-maxrate", "12000k", "-bufsize", "3000k", "-f", "mpegts", str(stream)])
        probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-count_frames",
            "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_read_frames,avg_frame_rate",
            "-of", "json", str(stream)]))["streams"][0]
        if (probe["width"], probe["height"], int(probe["nb_read_frames"]), probe["avg_frame_rate"]) != (1920, 1080, frames, "60/1"):
            raise RuntimeError(f"unexpected media dimensions, cadence or decoded picture count: {probe}")
        decoded = timed(common + ["-i", str(stream), "-map", "0:v:0", "-an", "-f", "null", "-"])
        result = dict(source="one repeated offscreen Sponza draw", frames=frames,
            cpu_affinity=sorted(os.sched_getaffinity(0)), stream=probe,
            ffmpeg=subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
            encode_mux_wall_s=elapsed, encode_mux_fps=frames/elapsed,
            demux_decode_wall_s=decoded, demux_decode_fps=frames/decoded,
            mpegts_bytes=stream.stat().st_size)
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("image", type=Path)
    p.add_argument("--out", type=Path, required=True)
    main(p.parse_args())
