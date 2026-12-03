import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from depth import classify_points, matching_frame


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.depth = np.full((100, 100), 4000, np.uint16)
        self.depth[10:90, 20:60] = 2000
        self.k = [[100., 0., 50.], [0., 100., 50.], [0., 0., 1.]]
        self.meta = dict(frame_id='optical', width=100, height=100,
                         stamp=dict(sec=10, nanosec=0),
                         persons=[dict(bbox=dict(x1=20, y1=10, x2=60, y2=90))])

    def point(self, u, v, z):
        return [(u-50.)*z/100., (v-50.)*z/100., z]

    def test_person_and_table_in_same_box_are_not_same_depth(self):
        points = np.array([self.point(40, 40, 2.), self.point(40, 40, 4.),
                           self.point(85, 40, 3.)])
        # Person, ambiguous background inside box, eligible outside box.
        labels = classify_points(points, self.depth, self.k, self.meta, 'optical')
        np.testing.assert_array_equal(labels, [2., 0., 1.])
        np.testing.assert_allclose(points[0], self.point(40, 40, 2.))

    def test_invalid_depth_inside_box_never_becomes_static(self):
        labels = classify_points(np.array([self.point(40, 40, 2.)]),
                                 np.zeros_like(self.depth), self.k, self.meta, 'optical')
        self.assertEqual(labels[0], 0.)

    def test_empty_detection_frame_allows_confirmation(self):
        self.meta['persons'] = []
        labels = classify_points(np.array([self.point(40, 40, 2.)]),
                                 self.depth, self.k, self.meta, 'optical')
        self.assertEqual(labels[0], 1.)

    def test_invalid_metadata_cannot_mark_all_points_static(self):
        points = np.array([self.point(40, 40, 2.)])
        for bad in ({**self.meta, 'frame_id': 'other'}, {**self.meta, 'width': 200},
                    {**self.meta, 'persons': None}, {**self.meta, 'persons': [dict(bbox={})]}):
            with self.assertRaises((ValueError, KeyError)):
                classify_points(points, self.depth, self.k, bad, 'optical')

    def test_delayed_boxes_match_historical_frame_only(self):
        historical = dict(stamp=10.01, used=False)
        current = dict(stamp=10.5, used=False)
        self.assertIs(matching_frame([historical, current], self.meta, 10.55), historical)
        self.assertIsNone(matching_frame([current], self.meta, 10.55))
        self.assertIsNone(matching_frame([historical], self.meta, 11.1))
        self.assertIsNone(matching_frame([historical], self.meta, 9.))
        historical['used'] = True
        self.assertIsNone(matching_frame([historical], self.meta, 10.55))

    def test_overlapping_person_boxes_do_not_downgrade_person_to_unknown(self):
        self.meta['persons'].append(dict(bbox=dict(x1=0, y1=0, x2=100, y2=100)))
        points = np.array([self.point(40, 40, 2.)])
        self.assertEqual(classify_points(points, self.depth, self.k, self.meta, 'optical')[0], 2.)


if __name__ == '__main__':
    unittest.main()
