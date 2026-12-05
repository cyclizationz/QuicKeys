"""Load Sponza and check HID-to-pose control with manually dispatched Blender events."""
from collections import deque
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS

# Load the real scene and controller in this interpreter so the test reads the camera object.
root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root/"renderer"), str(root/"scripts")]
from camera_observer import CameraObserver, MotionObserver
from run_camera_trial import run

view = runpy.run_path(str(root/"renderer/sponza_view.py"))
out = Path(os.environ["QK_CAMERA_CHECK_OUT"])
out.mkdir(parents=True, exist_ok=False)
producer, consumer = socket.socketpair()
motion = os.environ.get("QK_MOTION") == "1"
observer = (MotionObserver if motion else CameraObserver)(out, consumer)
events = deque()
def enqueue_event(**event):
    if os.environ.get("QK_CHECK_OMIT_RELEASE") == "1" and event["value"] == "RELEASE":
        return
    events.append(NS(**event))


window = NS(event_simulate=enqueue_event)
context = NS(window=window, area=NS(tag_redraw=lambda: None))
controller = NS(keys=set(), observer=observer, start=time.monotonic(), last=time.monotonic(),
                lamp_x=view["LAMP"].location.x)
args = NS(out=out, daemon=Path(os.environ["QK_CAMERA_DAEMON"]), ssh=None, peer=os.environ.get("QK_CHECK_UDP_PEER"),
          writer_nice=int(os.environ["QK_WRITER_NICE"]) if "QK_WRITER_NICE" in os.environ else None,
          port=0, progress=None, motion=motion, blender_pid=os.getpid(),
          holds=int(os.environ.get("QK_MOTION_HOLDS", "28")), drop_every=int(os.environ.get("QK_DROP_EVERY","4")))
errors = []


def bridge():
    try:
        if interpreter := os.environ.get("QK_SNAPSHOT_PYTHON"):
            cmd = [interpreter, str(root/"scripts/snapshot_trial.py"), "--out", str(out),
                   "--daemon", str(args.daemon), "--hid-fd", str(producer.fileno()),
                   "--holds", str(args.holds), "--drop-every", str(args.drop_every)]
            if host := os.environ.get("QK_SNAPSHOT_HOST"):
                cmd += ["--host", host, "--ssh", os.environ["QK_CAMERA_SSH"]]
                if identity := os.environ.get("QK_CAMERA_IDENTITY"):
                    cmd += ["--identity", identity]
            subprocess.run(cmd, pass_fds=(producer.fileno(),), check=True)
        else:
            run(args, producer)
    except Exception as exc:
        errors.append(exc)


worker = threading.Thread(target=bridge)
worker.start()
while worker.is_alive():
    while events:
        view["FlyCamera"].modal(controller, context, events.popleft())
    view["FlyCamera"].modal(controller, context, NS(type="TIMER"))
    time.sleep(1/60)
worker.join()
if errors:
    raise errors[0]
if os.environ.get("QK_SNAPSHOT_PYTHON"):
    sys.exit(0)
if motion:
    from motion_analysis import summarize
    summarize(out)
    sys.exit(0)
result = json.loads((out/"camera-result.json").read_text())
assert result["status"] == "passed" and len(result["observations"]) == 4
print("Confirmed two holds and stops against the Blender camera in background mode.")
