import math
import unittest

from motion import FRAME_MS, Inbox, frame, gaze
from orca_state import Notice


def n(k):
    return Notice(k, "test", k, "?", ())


class TestMotion(unittest.TestCase):
    def test_clockwise(self):
        self.assertEqual(gaze(0, 0), (0, 6))
        for i in range(16):
            a = i * math.tau / 16
            self.assertEqual(gaze(math.sin(a) * 130, -math.cos(a) * 130), (9 + i // 8, i % 8))

    def test_frames(self):
        self.assertEqual(sum(map(len, FRAME_MS)), 57)
        for i, row in enumerate(FRAME_MS):
            for j in range(len(row)):
                self.assertEqual(frame(i, sum(row[:j])), (i, j))
            self.assertEqual(frame(i, sum(row)), (i, 0))

    def test_fresh_and_resolved(self):
        box = Inbox()
        self.assertTrue(box.update([n("x")], 0))
        self.assertFalse(box.update([n("x")], 1))
        self.assertFalse(box.update([], 2, False))
        self.assertEqual(box.item().key, "x")
        self.assertFalse(box.update([], 3))
        self.assertIsNone(box.item())
        self.assertTrue(box.update([n("x")], 4))

    def test_snooze_and_mute(self):
        box = Inbox()
        self.assertTrue(box.update([n("x")], 0))
        self.assertFalse(box.snooze(1))
        self.assertFalse(box.update([n("x")], 600))
        self.assertTrue(box.update([n("x")], 601))
        box.mute_until = 700
        self.assertFalse(box.update([n("y"), n("x")], 610))
        self.assertTrue(box.update([n("y"), n("x")], 700))
        self.assertEqual(box.item().key, "y")
        box.cycle(-1)
        self.assertEqual(box.item().key, "x")
        self.assertTrue(box.snooze(710))
        self.assertEqual(box.item().key, "y")
        self.assertTrue(box.update([n("z"), n("y"), n("x")], 712))
        self.assertEqual(box.item().key, "z")


if __name__ == "__main__":
    unittest.main()
