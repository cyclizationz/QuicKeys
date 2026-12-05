"""Headless source and stopwatch. Runs on the remote client over SSH stdio."""
import argparse
import json
from pathlib import Path
import select
import socket
import sys
import tempfile
import time


def main(peer, port, parent):
    out = Path(tempfile.mkdtemp(prefix="qk-camera-", dir=parent))
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if peer else None
    if udp:
        udp.connect((peer, port))
    path = "UDP forward, SSH ACK" if udp else "SSH forward and ACK, workstation loopback UDP"
    samples = []
    with (out / "trial.jsonl").open("x", buffering=1) as log:
        def record(row):
            log.write(json.dumps(row) + "\n")
        try:
            for trial, hold in enumerate([.25, .65], 1):
                press_distance = None
                for edge in ("down", "up"):
                    tag = f"{trial}-{edge}"
                    command = dict(kind="edge", id=tag, edge=edge)
                    sent = time.monotonic_ns()
                    if udp:
                        udp.send(f"{edge} w".encode())
                    print(json.dumps(command), flush=True)
                    record(dict(**command, sent_ns=sent))
                    if not select.select([sys.stdin], [], [], 8)[0]:
                        raise TimeoutError(f"no pose confirmation for {tag}")
                    ack = json.loads(sys.stdin.readline())
                    end = time.monotonic_ns()
                    if ack.get("id") != tag or ack.get("edge") != edge or ack.get("kind") != "pose":
                        raise ValueError(f"unexpected confirmation for {tag}: {ack}")
                    if edge == "down":
                        press_distance = ack["forward_travel"]
                        if press_distance <= 0:
                            raise ValueError("press produced no forward travel")
                    elif (ack["moving_ticks"] < 2 or ack["stationary_ticks"] < 2
                          or ack["forward_travel"] <= press_distance):
                        raise ValueError("hold or stop failed verification")
                    sample = dict(**ack, source_send_ns=sent, source_ack_ns=end,
                                  confirmation_ms=(end-sent)/1e6)
                    record(sample)
                    samples.append(sample)
                    if edge == "down":
                        time.sleep(hold)
                    else:
                        time.sleep(.10)
            result = dict(kind="result", status="passed", path=path, remote_log=str(out/"trial.jsonl"),
                          observations=samples)
            record(result)
            print(json.dumps(result), flush=True)
        except Exception as exc:
            result = dict(kind="result", status="failed", path=path, remote_log=str(out/"trial.jsonl"),
                          error=str(exc), observations=samples)
            record(result)
            print(json.dumps(result), flush=True)
            return 1
        finally:
            if udp:
                udp.send(b"up w")
                udp.close()
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--peer")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--output-parent", type=Path, default=Path.home())
    args = p.parse_args()
    sys.exit(main(args.peer, args.port, args.output_parent))
