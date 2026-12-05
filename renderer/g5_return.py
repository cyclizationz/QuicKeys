"""Fan one live MPEG-TS byte stream to disk and a headless decoder over SSH."""
import contextlib
import json
import os
from fractions import Fraction
import resource
from pathlib import Path
import select
import shlex
import shutil
import subprocess
import sys
import time


def receive():
    def record(kind, **values):
        print(json.dumps(dict(kind=kind, ns=time.monotonic_ns(), **values)), flush=True)

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is unavailable on the video receiver")
    record("ready", cpus=sorted(os.sched_getaffinity(0)), policy=os.sched_getscheduler(0),
           rt_priority=os.sched_getparam(0).sched_priority)
    if not select.select([sys.stdin], [], [], 90)[0]:
        raise TimeoutError("no MPEG-TS data arrived")
    record("input_readable")
    # wrapped_avframe emits one small record per decoded picture without copying
    # the 1080p image to Python. Flush each record to expose decoder output timing.
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "warning", "-xerror", "-copyts",
           "-probesize", "262144", "-analyzeduration", "1", "-threads", "1",
           "-f", "mpegts", "-i", "pipe:0", "-map", "0:v:0", "-an", "-vsync", "0",
           "-c:v", "wrapped_avframe", "-flush_packets", "1", "-f", "framecrc", "pipe:1"]
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    frames = 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
        for line in proc.stdout:
            if line.startswith("#tb 0:"):
                record("timebase", value=line.partition(":")[2].strip())
            elif line.strip() and not line.startswith("#"):
                fields = line.split(",")
                frames += 1
                record("picture", index=frames, pts=int(fields[2]))
        status = proc.wait()
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu_s = after.ru_utime-before.ru_utime + after.ru_stime-before.ru_stime
    record("finished", frames=frames, exit_code=status, decoder_cpu_s=cpu_s)
    return status


@contextlib.contextmanager
def stream_output(out, env, encoder_log):
    """The sender writes MPEG-TS once. A failed sink fails the streaming arm."""
    destination = env.get("QK_VIDEO_SSH")
    if not destination:
        yield encoder_log, None
        return
    cmd = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
           "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", "-o", "ControlPath=none"]
    identity = env.get("QK_VIDEO_IDENTITY") or env.get("QK_CAMERA_IDENTITY")
    if identity:
        cmd += ["-o", "IdentitiesOnly=yes", "-i", identity]
    remote = ["python3", "-u", "-c", Path(__file__).read_text()]
    if env.get("QK_G5_VIDEO_CPUS"):
        remote = ["taskset", "-c", env["QK_G5_VIDEO_CPUS"], *remote]
    cmd += ["--", destination, shlex.join(remote)]
    result = {}
    trace_path = out/"g5-decode.jsonl"
    with (out/"g5-decode.log").open("x") as log, trace_path.open("x") as trace:
        ssh = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=trace, stderr=log)
        tee = None
        try:
            deadline = time.monotonic()+20
            while not trace_path.read_bytes().endswith(b"\n"):
                if ssh.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("G5 decoder unavailable; see g5-decode.log")
                time.sleep(.05)
            ready = json.loads(trace_path.read_text().splitlines()[0])
            if ready.get("kind") != "ready":
                raise RuntimeError("unexpected G5 decoder handshake")
            tee = subprocess.Popen(["tee", "--output-error=exit", "--", env["QK_LOCAL_TS"]],
                                   stdin=subprocess.PIPE, stdout=ssh.stdin, stderr=log)
            ssh.stdin.close()
            env["QK_RETURN_PIPE"] = "1"
            yield tee.stdin, result
            tee.stdin.close()
            tee_status = tee.wait(timeout=15)
            remote_status = ssh.wait(timeout=30)
            rows = [json.loads(line) for line in (out/"g5-decode.jsonl").read_text().splitlines()]
            if tee_status or remote_status or rows[-1]["kind"] != "finished":
                raise RuntimeError("G5 stream or decode failed; inspect g5-decode.jsonl and g5-decode.log")
            first = next(row["ns"] for row in rows if row["kind"]=="input_readable")
            pictures = [r for r in rows if r["kind"]=="picture"]
            if not pictures:
                raise RuntimeError("G5 returned no decoded pictures")
            tb = Fraction(next(r["value"] for r in rows if r["kind"]=="timebase"))
            times = [r["ns"] for r in pictures]
            pts = [r["pts"] for r in pictures]
            if any(b <= a for a,b in zip(pts,pts[1:])):
                raise RuntimeError("non-increasing decoded PTS in the 60 Hz return stream")
            # First-picture-relative pacing. Startup is recorded independently.
            drift = [(t-times[0])/1e6-float((p-pts[0])*tb*1000) for t,p in zip(times,pts)]
            result.update(receiver_cpus=ready["cpus"], receiver_policy=ready["policy"],
                          receiver_rt_priority=ready["rt_priority"],
                          max_interpicture_gap_ms=max(((b-a)/1e6 for a,b in zip(times,times[1:])), default=None),
                          gaps_over_two_periods=sum(b-a > 2e9/60 for a,b in zip(times,times[1:])),
                          first_readable_to_first_picture_ms=(times[0]-first)/1e6,
                          max_lateness_from_first_picture_ms=max(drift),
                          pictures_over_one_period_late=sum(v>1000/60 for v in drift),
                          decoder_amortized_cpu_ms_per_picture=1000*rows[-1]["decoder_cpu_s"]/len(times),
                          transport="MPEG-TS over SSH/TCP", endpoint="G5 headless FFmpeg decode",
                          decoded_pictures=rows[-1]["frames"],
                          receiver_readable_to_decoder_exit_s=(rows[-1]["ns"]-first)/1e9)
        finally:
            for proc in (tee, ssh):
                if proc is not None:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
            if tee is not None:
                tee.stdin.close()
            ssh.stdin.close()


if __name__ == "__main__":
    sys.exit(receive())
