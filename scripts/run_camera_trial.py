"""Connect the real UDP daemon, Blender HID adapter and a remote scripted source."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def until(test, seconds, message):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = test()
        if value:
            return value
        time.sleep(.002)
    raise TimeoutError(message)


def run(a, connected_hid=None):
    out = a.out.resolve()
    motion = getattr(a, "motion", False)
    if motion and (a.holds < 2 or a.drop_every < 0):
        raise ValueError("expected at least two holds and a nonnegative drop interval")
    program = (ROOT/"scripts"/("motion_source.py" if motion else "camera_simulator.py")).read_text()
    log_path = out/"camera-daemon.log"
    if a.progress:
        until(lambda: a.progress.exists() and "progress=continue" in a.progress.read_text(),
              25, "encoder did not start the capture block")
    with (connected_hid or socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as hid, socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM) as udp, log_path.open("x") as logs, (
            out/("motion-events.jsonl" if motion else "pose.jsonl")).open() as events:
        if connected_hid is None:
            hid.connect(str(out/"camera.sock"))
        bind = a.peer or "127.0.0.1"
        writer_args = []
        writer_nice = getattr(a, "writer_nice", None)
        if writer_nice is not None:
            if not motion or not 0 <= writer_nice <= 19:
                raise ValueError("writer nice requires motion mode and a value from 0 to 19")
            writer_args = ["--hid-queue","64","--writer-trace",str(out/"motion-writer.csv")]
        daemon = subprocess.Popen([str(a.daemon.resolve()), "--udp-edges", f"{bind}:{a.port}",
                                   "--hid-fd", str(hid.fileno()), "--edge-trace", str(out/"camera-worker.csv"),
                                   *writer_args, "--watchdog-ms","0","--stuck-ms","0","--deadline-ms","0"],
                                  pass_fds=(hid.fileno(),), stderr=logs)
        proc = None
        port = None
        try:
            match = until(lambda: re.search(r"udp_port=(\d+)",log_path.read_text()), 5,
                          f"daemon did not start: {log_path}")
            port = int(match[1])
            if writer_args:
                def find_writer():
                    return next((int(t.name) for t in Path(f"/proc/{daemon.pid}/task").iterdir()
                                 if (t/"comm").read_text().strip()=="qk-hid-writer"), None)
                tid = until(find_writer, 3, "queued HID writer unavailable")
                os.setpriority(os.PRIO_PROCESS, tid, writer_nice)
                if os.getpriority(os.PRIO_PROCESS, tid) != writer_nice:
                    raise RuntimeError("writer nice value was not applied")
            cmd = ["python3", "-u", "-c", program, "--port", str(port)]
            if motion:
                cmd += ["--holds", str(a.holds), "--drop-every", str(a.drop_every)]
            elif not a.ssh:
                cmd += ["--output-parent", str(out)]
            if a.peer:
                cmd += ["--peer", a.peer]
            if a.ssh:
                if os.environ.get("QK_G5_INPUT_CPUS"):
                    cmd = ["taskset","-c",os.environ["QK_G5_INPUT_CPUS"],*cmd]
                ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                       "-o","ServerAliveInterval=5","-o","ServerAliveCountMax=2"]
                if a.identity:
                    ssh += ["-o","IdentitiesOnly=yes","-i",str(a.identity)]
                cmd = ssh + ["--", a.ssh, shlex.join(cmd)]
            proc = subprocess.Popen(cmd,stdin=subprocess.PIPE, stdout=subprocess.PIPE,text=True,bufsize=1)
            markers = []
            for line in proc.stdout:
                request = json.loads(line)
                if motion and request["kind"] == "motion":
                    received = time.monotonic_ns()
                    if not a.peer and not request["omit"]:
                        packet = f"t={request['stamp']} {request['edge']} {request['key']}"
                        udp.sendto(packet.encode(), (bind, port))
                    markers.append(dict(stamp=request["stamp"], bridge_ns=received))
                    continue
                if motion and request["kind"] == "motion_end":
                    if proc.wait(timeout=5):
                        raise RuntimeError("motion source exited with an error")
                    sched = {}
                    for name, pid in (("daemon", daemon.pid), ("blender", getattr(a, "blender_pid", None))):
                        if pid:
                            threads = []
                            for entry in Path(f"/proc/{pid}/task").iterdir():
                                tid = int(entry.name)
                                try:
                                    threads.append(dict(tid=tid, main=tid==pid, policy=os.sched_getscheduler(tid),
                                                        name=(entry/"comm").read_text().strip(),
                                                        nice=os.getpriority(os.PRIO_PROCESS,tid),
                                                        priority=os.sched_getparam(tid).sched_priority))
                                except (ProcessLookupError, FileNotFoundError):
                                    continue
                            sched[name] = threads
                    time.sleep(.20)
                    (out/"motion-source.json").write_text(json.dumps(dict(
                        request, markers=markers, end_ns=time.monotonic_ns(), scheduler=sched,
                        path="direct UDP" if a.peer else "forwarded UDP",
                        remote=bool(a.ssh), drop_every=a.drop_every, holds=a.holds))+"\n")
                    return
                if request["kind"] == "result":
                    (out/"camera-result.json").write_text(json.dumps(request,indent=2)+"\n")
                    print(json.dumps(request,indent=2), flush=True)
                    if proc.wait(timeout=5) or request["status"] != "passed":
                        raise RuntimeError("camera trial failed")
                    return
                edge = request["edge"]
                if request["kind"] != "edge" or edge not in ("down","up"):
                    raise ValueError("unexpected simulator command")
                if not a.peer:
                    udp.sendto(f"{edge} w".encode(), (bind,port))
                def observation():
                    row = events.readline()
                    if not row:
                        return None
                    event = json.loads(row)
                    if event["kind"] == "failure":
                        raise RuntimeError(event["reason"])
                    return event if event["kind"] == "pose" else None
                ack = until(observation, 7, f"no Blender pose observed for {request['id']}")
                if ack["edge"] != edge:
                    raise RuntimeError("out-of-order Blender observation")
                proc.stdin.write(json.dumps(dict(**ack,id=request["id"]))+"\n")
                proc.stdin.flush()
            raise RuntimeError(f"simulator ended without results, status {proc.wait()}")
        finally:
            if port:
                udp.sendto(b"up w", (bind, port))
                if motion:
                    udp.sendto(b"up s", (bind, port))
            if proc and proc.poll() is None:
                proc.stdin.close()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            daemon.send_signal(signal.SIGTERM)
            if port:
                udp.sendto(b"quit", (bind, port))
            try:
                daemon.wait(timeout=3)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--motion", action="store_true")
    p.add_argument("--writer-nice", type=int, help="enable a 64-report queue and set writer thread nice")
    p.add_argument("--holds", type=int, default=28)
    p.add_argument("--drop-every", type=int, default=4)
    p.add_argument("--blender-pid", type=int)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--daemon", type=Path, required=True)
    p.add_argument("--progress", type=Path)
    p.add_argument("--ssh")
    p.add_argument("--identity", type=Path)
    p.add_argument("--peer", help="workstation private IPv4 reachable from the simulator for direct UDP")
    p.add_argument("--port", type=int, default=0)
    args = p.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        run(args)
        if args.motion:
            from motion_analysis import summarize
            summarize(args.out)
    except Exception as exc:
        (args.out/"camera-failure.json").write_text(json.dumps({"error":str(exc)})+"\n")
        sys.exit(str(exc))
