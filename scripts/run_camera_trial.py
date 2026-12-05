"""Connect the real UDP daemon, Blender HID adapter and a remote scripted source."""
import argparse
import json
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
    program = (ROOT/"scripts/camera_simulator.py").read_text()
    log_path = out/"camera-daemon.log"
    if a.progress:
        until(lambda: a.progress.exists() and "progress=continue" in a.progress.read_text(),
              25, "encoder did not start the capture block")
    with (connected_hid or socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as hid, socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM) as udp, log_path.open("x") as logs, (
            out/"pose.jsonl").open() as events:
        if connected_hid is None:
            hid.connect(str(out/"camera.sock"))
        bind = a.peer or "127.0.0.1"
        daemon = subprocess.Popen([str(a.daemon.resolve()), "--udp-edges", f"{bind}:{a.port}",
                                   "--hid-fd", str(hid.fileno()), "--edge-trace", str(out/"camera-worker.csv"),
                                   "--watchdog-ms","0","--stuck-ms","0","--deadline-ms","0"],
                                  pass_fds=(hid.fileno(),), stderr=logs)
        proc = None
        port = None
        try:
            match = until(lambda: re.search(r"udp_port=(\d+)",log_path.read_text()), 5,
                          f"daemon did not start: {log_path}")
            port = int(match[1])
            cmd = ["python3", "-u", "-c", program, "--port", str(port)]
            if not a.ssh:
                cmd += ["--output-parent", str(out)]
            if a.peer:
                cmd += ["--peer", a.peer]
            if a.ssh:
                ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                       "-o","ServerAliveInterval=5","-o","ServerAliveCountMax=2"]
                if a.identity:
                    ssh += ["-o","IdentitiesOnly=yes","-i",str(a.identity)]
                cmd = ssh + ["--", a.ssh, shlex.join(cmd)]
            proc = subprocess.Popen(cmd,stdin=subprocess.PIPE, stdout=subprocess.PIPE,text=True,bufsize=1)
            for line in proc.stdout:
                request = json.loads(line)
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
    except Exception as exc:
        (args.out/"camera-failure.json").write_text(json.dumps({"error":str(exc)})+"\n")
        sys.exit(str(exc))
