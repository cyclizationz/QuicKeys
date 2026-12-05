"""Opt-in HID-to-Blender test adapter. Accepts a single W-only experiment."""
import json
import socket
import time
from pathlib import Path


class CameraObserver:
    def __init__(self, directory, peer=None):
        root = Path(directory)
        self.log = (root / "pose.jsonl").open("x", buffering=1)
        self.peer = peer
        if peer is None:
            self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.listener.bind(str(root / "camera.sock"))
            self.listener.listen(1)
            self.listener.setblocking(False)
        else:
            peer.setblocking(False)
        self.buffer = bytearray()
        self.pending = None
        self.phase = "idle"
        self.held = False
        self.origin = None
        self.still_ticks = 0
        self.steps = 0
        self.hid_ns = self.event_ns = 0
        self.write("ready")

    def write(self, kind, **data):
        self.log.write(json.dumps(dict(kind=kind, **data)) + "\n")

    def fail(self, reason):
        if self.phase != "failed":
            self.phase = "failed"
            self.write("failure", reason=reason)

    def poll(self, window):
        if self.phase == "failed":
            return
        try:
            if self.peer is None:
                self.peer, _ = self.listener.accept()
                self.peer.setblocking(False)
            chunk = self.peer.recv(64)
        except BlockingIOError:
            return
        if not chunk:
            self.peer.close()
            self.peer = None
            self.fail("HID producer disconnected")
            return
        self.buffer.extend(chunk)
        while len(self.buffer) >= 8:
            report = bytes(self.buffer[:8])
            del self.buffer[:8]
            if report not in (bytes(8), b"\x00\x00\x1a"+bytes(5)):
                self.fail("unexpected HID state")
                return
            down = bool(report[2])
            if down == self.held:
                continue
            if self.phase != "idle":
                self.fail("overlapping HID edges")
                return
            self.hid_ns = time.monotonic_ns()
            self.pending = "PRESS" if down else "RELEASE"
            self.phase = "event"
            self.held = down
            window.event_simulate(type="W", value=self.pending)

    def event(self, key, value, position):
        if self.phase != "event" or key != "W" or value != self.pending:
            self.fail("unmatched keyboard event or focus change during the trial")
            return
        self.event_ns = time.monotonic_ns()
        self.phase = "motion" if self.held else "stop"
        self.pending = None
        if self.held:
            self.origin = position.copy()
            self.steps = 0
        self.still_ticks = 0

    def tick(self, before, after, forward, keys):
        if self.phase in ("event", "failed"):
            return
        displacement = after - before
        if self.held and "W" in keys and displacement.dot(forward) > 1e-8:
            self.steps += 1
            if self.phase != "motion":
                return
            edge = "down"
        elif self.phase == "stop":
            if keys or displacement.length > 1e-8:
                self.fail("camera continued moving after release")
                return
            self.still_ticks += 1
            if self.still_ticks < 2:
                return
            edge = "up"
        else:
            return
        self.write("pose", edge=edge, hid_ns=self.hid_ns, event_ns=self.event_ns,
                   pose_ns=time.monotonic_ns(), xyz=list(after),
                   forward_travel=(after-self.origin).dot(forward),
                   moving_ticks=self.steps, stationary_ticks=self.still_ticks)
        self.phase = "idle"
