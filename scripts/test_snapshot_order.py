"""Regression cases for independent delivery of edges and full-state snapshots."""
import unittest
from snapshot_order import InputOrder, USAGE


def bitmap(*keys):
    state = bytearray(32)
    for key in keys:
        byte, bit = divmod(USAGE[key], 8)
        state[byte] |= 1 << bit
    return bytes(state)


class SnapshotOrderTest(unittest.TestCase):
    def test_snapshot_repairs_one_key_while_preserving_a_newer_press(self):
        order = InputOrder()
        order.edge(1, 's', True)
        # 2 releases S but its edge is lost. Edge 3 presses W and arrives first.
        order.edge(3, 'w', True)
        self.assertEqual(order.snapshot(2, bitmap()), bitmap('w'))
        self.assertEqual(order.snapshot(3, bitmap('w')), bitmap('w'))
        self.assertFalse(order.edge(2, 's', False))
        self.assertEqual(order.pressed, {'w'})

    def test_delayed_press_cannot_undo_a_snapshot_release(self):
        order = InputOrder()
        order.snapshot(2, bitmap())
        self.assertFalse(order.edge(1, 'w', True))
        self.assertEqual(order.pressed, set())
        self.assertTrue(order.edge(3, 's', True))


if __name__ == '__main__':
    unittest.main()
