from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from door import DoorOpening
from depth import image_depth_array


class DoorTests(unittest.TestCase):
    def observe(self, monitor, value, t):
        stamp = int((100+t)*1e9)
        frame = np.full((40, 40), value, np.float32) if np.isscalar(value) else value
        monitor.observe(frame, stamp_ns=stamp, now=t, ros_now_ns=stamp)
        return monitor.snapshot(now=t, ros_now_ns=stamp)

    def stable(self, monitor, value, t):
        for offset in (0., .3, .6):
            result = self.observe(monitor, value, t+offset)
        return result

    def test_opening_requires_stable_closed_then_stable_open(self):
        m = DoorOpening()
        self.assertFalse(self.stable(m, 3., 0.)['opened'])
        self.assertEqual(self.stable(m, 1., 1.)['state'], 'CLOSED')
        self.assertFalse(self.observe(m, 3., 1.9)['opened'])
        self.assertTrue(self.stable(m, 3., 2.2)['opened'])

    def test_already_open_can_be_requested_explicitly(self):
        self.assertTrue(self.stable(DoorOpening(require_closed=False), 3., 0.)['opened'])

    def test_invalid_partial_or_out_of_range_depth_never_means_open(self):
        for value in (0., np.nan, np.inf, -.1, 7.):
            self.assertFalse(self.stable(DoorOpening(require_closed=False), value, 0.)['opened'])
        frame = np.full((40, 40), 3., np.float32)
        frame[:, 20:] = 0.
        self.assertEqual(self.stable(DoorOpening(require_closed=False), frame, 0.)['state'], 'UNKNOWN')

    def test_obstacle_inside_roi_prevents_open_and_outside_does_not(self):
        frame = np.full((40, 40), 3., np.float32)
        frame[:, :10] = 1.
        self.assertTrue(self.stable(DoorOpening(require_closed=False), frame, 0.)['opened'])
        frame[:, 18:22] = 1.
        self.assertFalse(self.stable(DoorOpening(require_closed=False), frame, 0.)['opened'])

    def test_stale_duplicate_future_and_frame_gaps_do_not_confirm_open(self):
        m = DoorOpening(require_closed=False)
        self.observe(m, 3., 0.)
        for t in (.1, .2, .3):
            m.observe(np.full((40, 40), 3.), stamp_ns=100_000_000_000, now=t,
                      ros_now_ns=100_000_000_000)
        self.assertFalse(m.snapshot(now=.3, ros_now_ns=100_000_000_000)['opened'])
        self.assertEqual(m.snapshot(now=.6, ros_now_ns=100_000_000_000)['state'], 'UNKNOWN')
        for t in (1., 2., 3.):
            self.assertFalse(self.observe(m, 3., t)['opened'])
        m.observe(np.ones((40, 40)), stamp_ns=110_000_000_000, now=3.1, ros_now_ns=103_100_000_000)
        self.assertEqual(m.result['state'], 'UNKNOWN')

    def test_depth_encodings_agree(self):
        for encoding, array in (('16UC1', np.full((40, 40), 3000, '<u2')),
                                ('32FC1', np.full((40, 40), 3., '<f4'))):
            decoded = image_depth_array(array.tobytes(), 40, 40, array.strides[0], encoding).astype(np.float32)
            if encoding == '16UC1':
                decoded *= .001
            self.assertTrue(self.stable(DoorOpening(require_closed=False), decoded, 0.)['opened'])

    def test_invalid_configuration_is_rejected(self):
        for options in (dict(roi=[.6,.3,.4,.7]), dict(closed_distance=2.),
                        dict(min_clear_fraction=0.), dict(confirmation_frames=1), dict(max_age=float('nan'))):
            with self.assertRaises(ValueError):
                DoorOpening(**options)
