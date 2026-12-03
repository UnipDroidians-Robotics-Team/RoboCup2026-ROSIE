import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from depth import person_depth_sample
from detection import CameraMixin


class PersonDepthTests(unittest.TestCase):
    def test_wide_box_background_center_body_at_70cm(self):
        depth = np.full((200, 400), 4000, dtype=np.uint16)
        depth[40:135, 105:145] = 700
        sample = person_depth_sample(depth, (0, 0, 400, 200))
        self.assertIsNotNone(sample)
        u, v, distance = sample
        self.assertAlmostEqual(distance, .7, places=5)
        self.assertEqual(depth[v, u], 700)
        self.assertNotEqual(u, 200)  # Box center is wall.
        self.assertAlmostEqual(CameraMixin._depth_m(depth, (0,0,400,200), person=True), .7, places=5)

    def test_sparse_near_noise_does_not_win_over_body(self):
        depth = np.full((100, 100), 3.5, dtype=np.float32)
        depth[20:65, 35:60] = .7
        depth[::9, ::9] = .2
        self.assertAlmostEqual(person_depth_sample(depth, (0,0,100,100))[2], .7, places=5)

    def test_larger_box_does_not_change_depth(self):
        depth = np.full((200,400), 3500, dtype=np.uint16)
        depth[30:160, 170:230] = 700
        for box in ((150,0,250,200), (0,0,400,200)):
            self.assertAlmostEqual(person_depth_sample(depth, box)[2], .7, places=5)

    def test_invalid_or_too_sparse_has_no_position(self):
        for depth in (None, np.zeros((100,100),np.uint16), np.full((100,100),np.nan)):
            self.assertIsNone(person_depth_sample(depth,(0,0,100,100)))
        depth = np.zeros((100,100),np.uint16)
        depth[40,40] = 700
        self.assertIsNone(person_depth_sample(depth,(0,0,100,100)))

    def test_distant_person_and_objects_still_work(self):
        depth = np.full((100,100), 3500, dtype=np.uint16)
        self.assertAlmostEqual(person_depth_sample(depth,(0,0,100,100))[2],3.5,places=5)
        self.assertAlmostEqual(CameraMixin._depth_m(depth,(0,0,100,100)),3.5,places=5)


if __name__ == '__main__':
    unittest.main()
