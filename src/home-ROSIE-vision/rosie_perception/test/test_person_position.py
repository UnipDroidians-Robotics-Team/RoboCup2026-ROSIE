import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from person import selected_position


class PositionTests(unittest.TestCase):
    def frame(self):
        return {'frame_id': 'camera', 'stamp': {'sec': 123, 'nanosec': 10},
                'persons': [{'track_id': 7, 'xyz': {'x': 0.2, 'y': -0.3, 'z': 2.0}},
                            {'track_id': 8, 'xyz': {'x': 1.0, 'y': 0.0, 'z': 1.0}}]}

    def test_only_selected_id(self):
        self.assertEqual(selected_position(self.frame(), 7),
                         ('camera', 123, 10, (0.2, -0.3, 2.0)))
        with self.assertRaises(ValueError):
            selected_position(self.frame(), 98)

    def test_missing_invalid_depth_and_ambiguous_id(self):
        for xyz in (None, {}, {'x': 0, 'y': 0, 'z': 0},
                    {'x': float('nan'), 'y': 0, 'z': 2}):
            frame = self.frame()
            frame['persons'][0]['xyz'] = xyz
            with self.assertRaises(ValueError):
                selected_position(frame, 7)
        frame = self.frame()
        frame['persons'].append(frame['persons'][0])
        with self.assertRaises(ValueError):
            selected_position(frame, 7)

    def test_requires_source_frame_and_actual_stamp(self):
        for field, value in (('frame_id', ''), ('stamp', None),
                             ('stamp', {'sec': 0, 'nanosec': 0})):
            frame = self.frame()
            frame[field] = value
            with self.assertRaises(ValueError):
                selected_position(frame, 7)
