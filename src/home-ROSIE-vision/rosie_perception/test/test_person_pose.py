"""Pose association must not invent identities or reuse stale measurements."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from detection import PersonPose, match_poses, draw_pose


class Tensor:
    def __init__(self, data): self.data = np.asarray(data, dtype=np.float32)
    def detach(self): return self
    def cpu(self): return self
    def numpy(self): return self.data


def person(tid, box=(10, 10, 90, 190)):
    return dict(track_id=tid, bbox_tuple=box, name='Ana', identified=True)


class PoseTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((240, 320, 3), np.uint8)
        self.points = np.tile([50., 70., .9], (1, 17, 1))
        self.result = SimpleNamespace(
            boxes=SimpleNamespace(xyxy=Tensor([[10, 10, 90, 190]])),
            keypoints=SimpleNamespace(data=Tensor(self.points)))
        self.model = SimpleNamespace(task='pose', names={0: 'person'},
                                     model=SimpleNamespace(kpt_shape=[17, 3]))
        self.model.predict = lambda *args, **kwargs: [self.result]
        with patch('ultralytics.YOLO', return_value=self.model), patch(
                'detection.resolve_model', return_value=Path('pose.pt')):
            self.pose = PersonPose('pose.pt', device='cpu', half=False)

    def test_same_frame_and_existing_id_without_changing_identity(self):
        persons = [person(7)]
        with patch.object(self.model, 'predict', return_value=[self.result]) as predict:
            self.pose.update(self.frame, persons, now=0.)
        self.assertIs(predict.call_args.args[0], self.frame)
        self.assertEqual(persons[0]['track_id'], 7)
        self.assertEqual(persons[0]['name'], 'Ana')
        self.assertTrue(persons[0]['identified'])
        self.assertEqual(persons[0]['pose_status'], 'matched')
        self.assertEqual(len(persons[0]['pose']['keypoints']), 17)
        self.assertEqual(persons[0]['pose']['keypoints'][9]['name'], 'left_wrist')

    def test_pose_order_does_not_change_identity(self):
        people = [person(7), person(8, (150, 10, 230, 190))]
        boxes = np.array([[150, 10, 230, 190], [10, 10, 90, 190]])
        self.assertEqual(match_poses(people, boxes), [(0, 1, 1.), (1, 0, 1.)])

    def test_rejects_ambiguous_or_distant_pose(self):
        self.assertEqual(match_poses([person(1), person(2)], [[10, 10, 90, 190]]), [])
        self.assertEqual(match_poses([person(1)], [[10, 10, 90, 190]] * 2), [])
        self.assertEqual(match_poses([person(1)], [[200, 10, 290, 190]]), [])

    def test_never_names_or_creates_an_id_for_untracked_person(self):
        persons = [person(None)]
        self.pose.update(self.frame, persons, now=0.)
        self.assertIsNone(persons[0]['pose'])
        self.assertIsNone(persons[0]['track_id'])
        self.assertEqual(persons[0]['pose_status'], 'untracked')

    def test_rate_limit_does_not_republish_old_points(self):
        persons = [person(7)]
        self.pose.update(self.frame, persons, now=1.)
        with patch.object(self.model, 'predict') as predict:
            self.pose.update(self.frame, persons, now=1.1)
            predict.assert_not_called()
        self.assertIsNone(persons[0]['pose'])
        self.assertEqual(persons[0]['pose_status'], 'skipped')
        self.assertFalse(self.pose.sampled)
        self.pose.update(self.frame, persons, now=1.21)
        self.assertEqual(persons[0]['pose_status'], 'matched')

    def test_invalid_points_are_not_drawn_as_measurements(self):
        self.points[0, :5] = [[10, 20, .1], [float('nan'), 20, .9],
                              [400, 20, .9], [0, 0, .9], [20, 20, float('nan')]]
        self.result.keypoints.data = Tensor(self.points)
        persons = [person(7)]
        self.pose.update(self.frame, persons, now=0.)
        pose = persons[0]['pose']
        for point in pose['keypoints'][:5]:
            self.assertFalse(point['valid'])
            self.assertIsNone(point['x'])
        draw_pose(self.frame, pose)
        self.assertTrue(self.frame.any())
        self.assertFalse(self.frame[0, 0].any())

    def test_inference_failure_clears_partial_results(self):
        persons = [person(7)]
        with patch.object(self.model, 'predict', side_effect=RuntimeError('GPU failure')):
            with self.assertRaisesRegex(RuntimeError, 'GPU failure'):
                self.pose.update(self.frame, persons, now=0.)
        self.assertEqual(persons[0]['pose_status'], 'error')
        self.assertIsNone(persons[0]['pose'])
        self.assertEqual(persons[0]['track_id'], 7)

    def test_no_people_does_not_run_model(self):
        with patch.object(self.model, 'predict') as predict:
            self.pose.update(self.frame, [], now=0.)
            predict.assert_not_called()

    def test_missing_pose_clears_previous_measurement(self):
        persons = [person(7)]
        self.pose.update(self.frame, persons, now=0.)
        self.result.boxes.xyxy = Tensor(np.empty((0, 4)))
        self.result.keypoints.data = Tensor(np.empty((0, 17, 3)))
        self.pose.update(self.frame, persons, now=1.)
        self.assertIsNone(persons[0]['pose'])
        self.assertEqual(persons[0]['pose_status'], 'unmatched')

    def test_detector_is_not_accepted_as_pose_model(self):
        self.model.task = 'detect'
        with patch('ultralytics.YOLO', return_value=self.model), patch(
                'detection.resolve_model', return_value=Path('pose.pt')):
            with self.assertRaises(ValueError):
                PersonPose('pose.pt')


if __name__ == '__main__':
    unittest.main()
