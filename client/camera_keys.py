"""Send focused camera keys or a reproducible camera route to a QuicKeys peer."""
import argparse
import asyncio
import csv
from pathlib import Path
import socket
import time

KEYS = frozenset("wasdqer")


class Keyboard:
    def __init__(self, udp, log):
        self.udp = udp
        self.log = log
        self.held = set()

    def update(self, key, down):
        if key not in KEYS or (key in self.held) == down:
            return
        if down:
            self.held.add(key)
        else:
            self.held.remove(key)
        edge = "down" if down else "up"
        stamp = time.monotonic_ns()
        self.udp.send(f"{edge} {key}".encode("ascii"))
        self.log.writerow([stamp, edge, key])

    def clear(self):
        for key in sorted(self.held):
            self.update(key, False)


async def control(keys, replay):
    if replay:
        for key, duration in (("r", .10), ("w", .65), ("a", .35), ("q", .25),
                              ("s", .40), ("d", .30), ("e", .25)):
            keys.update(key, True)
            await asyncio.sleep(duration)
            keys.update(key, False)
            await asyncio.sleep(.15)
        return
    import tkinter as tk
    root = tk.Tk()
    root.title("QuicKeys camera")
    tk.Label(root, text="WASD move   Q/E turn   R reset\nKeep this window focused; Esc ends the session.",
             padx=20, pady=14).pack()
    pending = {}
    ended = False

    def press(event):
        key = event.keysym.lower()
        if key in pending:
            root.after_cancel(pending.pop(key))
        keys.update(key, True)

    def release(event):
        key = event.keysym.lower()
        if key in KEYS and key not in pending:
            def finish():
                pending.pop(key, None)
                keys.update(key, False)
            pending[key] = root.after_idle(finish)

    def stop(*_):
        nonlocal ended
        ended = True

    root.bind("<KeyPress>", press)
    root.bind("<KeyRelease>", release)
    root.bind("<FocusOut>", lambda _: keys.clear())
    root.bind("<Escape>", stop)
    root.protocol("WM_DELETE_WINDOW", stop)
    try:
        while not ended:
            root.update()
            await asyncio.sleep(.002)
    finally:
        root.destroy()


async def session(args, keys):
    if not args.snapshot_hz:
        try:
            await control(keys, args.replay)
        finally:
            keys.clear()
        return
    from aioquic.asyncio import connect
    from aioquic.quic.configuration import QuicConfiguration
    from hybrid_run import bitmap_from_pressed, build_snapshot, usage_for_key
    cfg = QuicConfiguration(is_client=True, alpn_protocols=["hidra-snp"],
                            server_name=args.server_name or args.peer)
    if args.ca:
        cfg.load_verify_locations(cafile=str(args.ca))
    async with connect(args.peer, args.quic_port, configuration=cfg) as protocol:
        _, writer = await protocol.create_stream()
        seq = 0

        async def snapshot():
            nonlocal seq
            usages = {usage_for_key(k) for k in keys.held}
            writer.write(build_snapshot(0, bitmap_from_pressed(usages), seq=seq))
            seq += 1
            await writer.drain()

        async def pump():
            while True:
                await snapshot()
                await asyncio.sleep(1 / args.snapshot_hz)

        task = asyncio.create_task(pump())
        controls = asyncio.create_task(control(keys, args.replay))
        try:
            done, _ = await asyncio.wait((controls, task), return_when=asyncio.FIRST_COMPLETED)
            for completed in done:
                completed.result()
        finally:
            controls.cancel()
            task.cancel()
            await asyncio.gather(controls, task, return_exceptions=True)
            keys.clear()
            await snapshot()
            writer.write_eof()
            await asyncio.sleep(1 / args.snapshot_hz)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--peer", required=True)
    p.add_argument("--udp-port", type=int, default=4444)
    p.add_argument("--quic-port", type=int, default=4445)
    p.add_argument("--snapshot-hz", type=int, choices=[0, 60, 120], default=0)
    p.add_argument("--server-name")
    p.add_argument("--ca", type=Path)
    p.add_argument("--replay", action="store_true")
    p.add_argument("--csv", required=True, type=Path)
    args = p.parse_args()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, args.csv.open("x", newline="") as out:
        udp.connect((args.peer, args.udp_port))
        log = csv.writer(out)
        log.writerow(["client_monotonic_ns", "edge", "key"])
        asyncio.run(session(args, Keyboard(udp, log)))
