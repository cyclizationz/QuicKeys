"""Merge controller state within one authenticated W/S benchmark session."""
import struct


# Retain the daemon's 52-byte bitmap layout, appending the source input revision.
RECORD = struct.Struct('!IIQI32sI')
USAGE = {'s': 22, 'w': 26}


class InputOrder:
    def __init__(self):
        self.snapshot_revision = -1
        self.last_edge = {}
        self.pressed = set()
        self.stale_edges = 0
        self.protected_snapshots = 0

    def edge(self, revision, key, down):
        if revision <= max(self.snapshot_revision, self.last_edge.get(key, -1)):
            self.stale_edges += 1
            return False
        self.last_edge[key] = revision
        if down:
            self.pressed.add(key)
        else:
            self.pressed.discard(key)
        return True

    def snapshot(self, revision, bitmap):
        if revision < self.snapshot_revision:
            raise ValueError('input revision regressed on ordered snapshot stream')
        self.snapshot_revision = revision
        result = bytearray(bitmap)
        protected = False
        for key, usage in USAGE.items():
            index, bit = divmod(usage, 8)
            mask = 1 << bit
            down = bool(bitmap[index] & mask)
            if self.last_edge.get(key, -1) > revision:
                protected |= down != (key in self.pressed)
                if key in self.pressed:
                    result[index] |= mask
                else:
                    result[index] &= ~mask
            elif down:
                self.pressed.add(key)
            else:
                self.pressed.discard(key)
        self.protected_snapshots += int(protected)
        return bytes(result)
