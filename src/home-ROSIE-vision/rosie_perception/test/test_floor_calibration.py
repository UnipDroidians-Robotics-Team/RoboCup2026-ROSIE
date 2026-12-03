"""Geometric regressions: angles independent of height and mounting URDF."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from depth import fit_floor, quaternion_matrix, roi_points, summarize


OPTICAL_TO_LINK = np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]])


def rotation(roll, pitch, yaw=0):
    r, p, y = np.radians([roll, pitch, yaw])
    rx = np.array([[1, 0, 0], [0, np.cos(r), -np.sin(r)], [0, np.sin(r), np.cos(r)]])
    ry = np.array([[np.cos(p), 0, np.sin(p)], [0, 1, 0], [-np.sin(p), 0, np.cos(p)]])
    rz = np.array([[np.cos(y), -np.sin(y), 0], [np.sin(y), np.cos(y), 0], [0, 0, 1]])
    return rz @ ry @ rx


def floor_points(roll=0, pitch=-8, height=1.09, yaw=0, noise=.002, width=1.5):
    rng = np.random.default_rng(32)
    floor = np.column_stack((rng.uniform(1.5, 4., 1600), rng.uniform(-width/2, width/2, 1600),
                             np.zeros(1600)))
    cloud = (floor - [0, 0, height]) @ (rotation(roll, pitch, yaw) @ OPTICAL_TO_LINK)
    return cloud + rng.normal(0, noise, cloud.shape)


class FloorCalibrationTests(unittest.TestCase):
    def fit(self, points, transform=OPTICAL_TO_LINK):
        return fit_floor(points, transform, rng=np.random.default_rng(15))

    def test_up_down_level_and_roll_signs(self):
        for pitch in (-20, -8, 0, 3, 15):
            for roll in (-6, 0, 6):
                with self.subTest(pitch=pitch, roll=roll):
                    result = self.fit(floor_points(roll, pitch))
                    self.assertAlmostEqual(result['pitch_deg'], pitch, delta=.08)
                    self.assertAlmostEqual(result['roll_deg'], roll, delta=.08)

    def test_height_and_yaw_do_not_bias_tilt(self):
        for height in (.8, 1.09, 1.4):
            for yaw in (-40, 0, 60):
                result = self.fit(floor_points(roll=2, pitch=-12, height=height, yaw=yaw))
                self.assertAlmostEqual(result['pitch_deg'], -12, delta=.08)
                self.assertAlmostEqual(result['roll_deg'], 2, delta=.08)

    def test_uses_supplied_internal_rotation_not_assumed_optical_axes(self):
        extra = rotation(roll=3, pitch=5, yaw=7)
        points = floor_points() @ extra
        result = self.fit(points, OPTICAL_TO_LINK @ extra)
        self.assertAlmostEqual(result['pitch_deg'], -8, delta=.08)

    def test_outliers_are_removed(self):
        points = floor_points()
        points[:160] += np.array([.1, -.4, .3])
        result = self.fit(points)
        self.assertAlmostEqual(result['pitch_deg'], -8, delta=.1)
        self.assertLess(result['inlier_fraction'], .95)
        self.assertGreater(result['inlier_fraction'], .85)

    def test_mixed_surfaces_rejected(self):
        points = floor_points()
        points[:650] += np.array([0, -.5, 0])
        with self.assertRaisesRegex(ValueError, '80%'):
            self.fit(points)

    def test_wall_and_ceiling_rejected(self):
        rng = np.random.default_rng(4)
        wall = np.column_stack((rng.uniform(-1., 1., 1600), rng.uniform(-1., 1., 1600),
                                np.full(1600, 2.)))
        for points in (wall, floor_points(height=-1.)):
            with self.assertRaisesRegex(ValueError, 'piso'):
                self.fit(points)

    def test_narrow_patch_rejected(self):
        with self.assertRaisesRegex(ValueError, 'estreita'):
            self.fit(floor_points(width=.1))

    def test_invalid_inputs_rejected(self):
        for points in (np.zeros((10, 3)), np.full((1600, 3), np.nan), np.zeros((1600, 3))):
            with self.assertRaises(ValueError):
                self.fit(points)
        with self.assertRaisesRegex(ValueError, 'Rotação'):
            self.fit(floor_points(), np.eye(3)*2)

    def test_quaternion_conversion(self):
        q = SimpleNamespace(x=-.5, y=.5, z=-.5, w=.5)
        np.testing.assert_allclose(quaternion_matrix(q), OPTICAL_TO_LINK, atol=1e-8)
        with self.assertRaises(ValueError):
            quaternion_matrix(SimpleNamespace(x=0, y=0, z=0, w=0))

    def test_summary_reports_repetition_spread_not_fake_precision(self):
        samples = [dict(roll_deg=.2, pitch_deg=-8+(i%3-1)*.1, rms_m=.003, inlier_fraction=.95)
                   for i in range(30)]
        result = summarize(samples)
        self.assertAlmostEqual(result['pitch_deg'], -8)
        self.assertAlmostEqual(result['pitch_rad'], math.radians(-8))
        self.assertAlmostEqual(result['pitch_spread_deg'], .2)
        with self.assertRaises(ValueError):
            summarize(samples[:3])
        samples[-1]['pitch_deg'] = -4
        with self.assertRaisesRegex(ValueError, 'instável'):
            summarize(samples)

    def test_depth_roi_preserves_pixel_coordinates_and_units(self):
        k = [400., 0, 320, 0, 400, 240, 0, 0, 1]
        for depth in (np.full((480, 640), 2000, dtype=np.uint16),
                      np.full((480, 640), 2., dtype=np.float32)):
            points, pixels = roi_points(depth, k, [], 'plumb_bob', (40, 100, 200, 200))
            np.testing.assert_allclose(points[:, 2], 2.)
            np.testing.assert_allclose(points[:, 0], (pixels[:, 0]-320)*2/400)
            np.testing.assert_allclose(points[:, 1], (pixels[:, 1]-240)*2/400)

    def test_depth_missing_invalid_roi_and_unknown_distortion(self):
        k = [400., 0, 320, 0, 400, 240, 0, 0, 1]
        depth = np.full((480, 640), 2000, dtype=np.uint16)
        with self.assertRaises(ValueError):
            roi_points(depth, k, [], '', (-1, 100, 200, 200))
        with self.assertRaises(ValueError):
            roi_points(depth*0, k, [], '', (0, 100, 200, 200))
        with self.assertRaisesRegex(ValueError, 'distorção'):
            roi_points(depth, k, [.1, 0, 0, 0, 0], 'unsupported', (0, 100, 200, 200))

    def test_radial_distortion_is_corrected(self):
        import cv2
        k = np.array([[400., 0, 320], [0, 400, 240], [0, 0, 1]])
        d = np.array([.1, -.02, .001, -.002, 0.])
        depth = np.full((480, 640), 2000, dtype=np.uint16)
        points, pixels = roi_points(depth, k, d, 'plumb_bob', (40, 100, 200, 200))
        projected, _ = cv2.projectPoints(points, np.zeros(3), np.zeros(3), k, d)
        np.testing.assert_allclose(projected.reshape(-1, 2), pixels, atol=1e-3)


if __name__ == '__main__':
    unittest.main()
