"""Floor rejection and obstacle preservation on synthetic measured point sets."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_rosie.ground_filter import GroundSettings, segment_ground


def floor(height=0., slope=0.):
    x, y = np.meshgrid(np.linspace(.4, 2.8, 50), np.linspace(-1.2, 1.2, 50))
    z = height+slope*x+np.random.default_rng(2).normal(0, .003, x.shape)
    return np.column_stack((x.ravel(), y.ravel(), z.ravel()))


class GroundFilterTests(unittest.TestCase):
    def test_floor_removed_but_chair_legs_and_low_obstacle_preserved(self):
        ground = floor()
        legs = np.array([[x, y, z] for x in (1., 1.5) for y in (-.3, .3)
                         for z in np.linspace(.06, .8, 30)])
        low = np.array([[1.2, y, .10] for y in np.linspace(-.5, .5, 30)])
        points = np.vstack((ground, legs, low))
        result = segment_ground(points)
        self.assertEqual(result.state, 'FLOOR_FOUND')
        self.assertGreater(result.mask[:len(ground)].mean(), .99)
        self.assertFalse(result.mask[len(ground):].any())
        self.assertLess(result.rms, .005)

    def test_small_height_and_pitch_errors_report_actual_plane(self):
        result = segment_ground(floor(height=.06, slope=.025))
        self.assertEqual(result.state, 'FLOOR_FOUND')
        self.assertAlmostEqual(-result.offset/result.normal[2], .06, delta=.002)
        self.assertAlmostEqual(-result.normal[0]/result.normal[2], .025, delta=.002)

    def test_table_only_and_floor_outside_height_band_remain(self):
        for height in (.7, .3, -.3):
            result = segment_ground(floor(height))
            self.assertFalse(result.mask.any())
            self.assertIsNone(result.normal)

    def test_large_table_does_not_replace_floor(self):
        ground = floor()
        table = np.tile(floor(.7), (3, 1))
        result = segment_ground(np.vstack((ground, table)))
        self.assertEqual(result.state, 'FLOOR_FOUND')
        self.assertFalse(result.mask[len(ground):].any())

    def test_vertical_wall_does_not_become_floor(self):
        y, z = np.meshgrid(np.linspace(-1., 1., 70), np.linspace(-.1, 1., 70))
        wall = np.column_stack((np.full(y.size, 1.), y.ravel(), z.ravel()))
        self.assertFalse(segment_ground(wall).mask.any())

    def test_steep_plane_not_removed(self):
        self.assertFalse(segment_ground(floor(-.4, slope=.35)).mask.any())

    def test_sparse_narrow_or_diagonal_support_not_removed(self):
        ground = floor()
        strip = ground.copy()
        strip[:, 1] *= .03
        diagonal = strip.copy()
        diagonal[:, 1] += diagonal[:, 0]-.8
        for points in (ground[:30], strip, diagonal, np.zeros((500, 3))):
            self.assertFalse(segment_ground(points).mask.any())

    def test_roi_limits_removal_and_empty_cloud_is_unknown(self):
        outside = np.array([[7., 0., 0.], [-1., 0., 0.], [1., 7., 0.]])
        result = segment_ground(np.vstack((floor(), outside)))
        self.assertFalse(result.mask[-3:].any())
        self.assertEqual(segment_ground(np.empty((0, 3))).state, 'INSUFFICIENT_FLOOR_POINTS')

    def test_floor_beyond_old_window_and_noisy_floor_are_removed(self):
        extra = np.array([[4., 0., .035], [.1, 0., -.035], [1., 2., .033]])
        result = segment_ground(np.vstack((floor(), extra)))
        self.assertTrue(result.mask[-3:].all())

    def test_visible_shallow_patch_supports_plane_but_not_line(self):
        x, y = np.meshgrid(np.linspace(1., 1.4, 30), np.linspace(-1., 1., 60))
        shallow = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
        self.assertEqual(segment_ground(shallow).state, 'FLOOR_FOUND')

    def test_previous_floor_is_not_reused_when_hidden(self):
        self.assertTrue(segment_ground(floor()).mask.any())
        self.assertFalse(segment_ground(floor(.7)).mask.any())

    def test_invalid_parameters_rejected(self):
        for values in (dict(distance_threshold=0.), dict(max_tilt_deg=90.),
                       dict(expected_height=float('nan')), dict(min_inliers=3),
                       dict(iterations=10000), dict(max_fit_points=10), dict(min_x=7.),
                       dict(removal_threshold=.10)):
            with self.assertRaises(ValueError):
                GroundSettings(**values)


if __name__ == '__main__':
    unittest.main()
