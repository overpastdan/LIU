"""display.primary_monitor must return None or (width, height, hz-or-None) with sane numbers."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import display


class PrimaryMonitorTests(unittest.TestCase):
    def test_shape(self):
        m = display.primary_monitor()
        if m is None:
            return
        w, h, hz = m
        self.assertGreaterEqual(w, 16)
        self.assertGreaterEqual(h, 16)
        self.assertTrue(hz is None or 10 <= hz <= 1000, hz)


if __name__ == "__main__":
    unittest.main()
