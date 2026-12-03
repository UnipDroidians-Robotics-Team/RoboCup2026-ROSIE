"""Selected face, depth, expiry and recognition-budget regressions."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from test_perception import harness, CameraMixin
import test_face_improvements as face_tests
from test_crossing_identity import person
from person import eyes_target_message, PersonSelection


class EyesTargetTests(unittest.TestCase):
    def setUp(self):
        self.node = harness()
        self.node.selected_person_id = 72
        self.node.frame_no = 1
        self.node.K = np.array([[100., 0, 50], [0, 100, 50], [0, 0, 1]])
        self.node._depth_m = CameraMixin._depth_m
        self.node._xyz = lambda u, v, z: CameraMixin._xyz(self.node, u, v, z)
        self.people = [person(72, 0)]
        self.node._update_continuity(self.people)
        state = self.node.tracks[72]
        state.update(face_box=(50, 10, 90, 50), face_detection_frame=1)
        self.msg = SimpleNamespace(header=SimpleNamespace(
            stamp=SimpleNamespace(sec=10, nanosec=0), frame_id='camera_optical'))
        self.depth = np.full((200, 100), 4000, np.uint16)  # Body/background farther away.
        self.depth[10:50, 50:90] = 1000
        self.node._attach_face_targets(self.people, self.depth, self.msg, 100, 200)
        self.people[0].update(name='Caio', identified=True, identity_state='confirmed',
                              tracking_state='stable')
        self.frame = dict(frame_id='camera_optical', stamp=dict(sec=10, nanosec=0), persons=self.people)
        self.selection = PersonSelection()
        self.selection.select(name='Caio', frame=self.frame)

    def payload(self, now=10.1, stream_age=.1):
        return eyes_target_message(self.frame, self.selection, now, stream_age)

    def test_face_depth_projection_and_coordinates(self):
        out = self.payload()
        self.assertTrue(out['valid'] and out['position_valid'])
        self.assertEqual(out['track_id'], 72)
        self.assertEqual(out['pixel'], dict(x=70., y=30.))
        self.assertAlmostEqual(out['normalized']['x'], .4)
        self.assertAlmostEqual(out['normalized']['y'], -.7)
        self.assertEqual(out['xyz'], dict(x=.2, y=-.2, z=1.))
        self.assertAlmostEqual(out['distance_m'], np.sqrt(1.08))
        self.assertEqual(out['depth_m'], 1.)

    def test_no_depth_keeps_2d_but_never_uses_person_distance(self):
        self.node._attach_face_targets(self.people, None, self.msg, 100, 200)
        out = self.payload()
        self.assertTrue(out['valid'])
        self.assertFalse(out['position_valid'])
        self.assertIsNone(out['distance_m'])
        self.assertIsNone(out['xyz'])

    def test_cached_face_retains_measurement_time_and_expires(self):
        self.node.frame_no = 2
        self.msg.header.stamp.sec = 11
        self.node._attach_face_targets(self.people, self.depth*2, self.msg, 100, 200)
        self.assertEqual(self.people[0]['face']['stamp']['sec'], 10)
        self.assertEqual(self.people[0]['face']['depth_m'], 1.)
        self.assertFalse(self.payload(now=11.)['valid'])
        self.assertFalse(self.payload(stream_age=1.)['valid'])
        self.assertFalse(self.payload(now=9.)['valid'])

    def test_face_absent_clears_cache_without_changing_person_identity(self):
        self.node.tracks[72]['face_box'] = None
        self.node._attach_face_targets(self.people, self.depth, self.msg, 100, 200)
        self.assertEqual(self.payload()['reason'], 'face_not_visible')
        self.assertEqual(self.selection.usable_id, 72)
        self.assertTrue(self.people[0]['identified'])

    def test_missing_person_ambiguity_stop_and_no_nearest_fallback(self):
        for change in ('missing', 'uncertain', 'stopped'):
            with self.subTest(change=change):
                frame = copy.deepcopy(self.frame)
                selection = copy.deepcopy(self.selection)
                if change == 'missing':
                    frame['persons'][0]['track_id'] = 91
                    frame['persons'][0]['name'] = 'Ricardo'
                elif change == 'uncertain':
                    frame['persons'][0]['identity_state'] = 'uncertain'
                else:
                    selection.stop()
                selection.observe(frame)
                out = eyes_target_message(frame, selection, 10.1, .1)
                self.assertFalse(out['valid'])
                self.assertIsNone(out['pixel'])

    def test_new_id_only_after_name_confirmation(self):
        self.selection.observe(None)
        self.people[0].update(track_id=91, identified=False, name=None)
        self.selection.observe(self.frame)
        self.assertFalse(self.payload()['valid'])
        self.people[0].update(identified=True, name='Caio')
        self.selection.observe(self.frame)
        self.assertTrue(self.payload()['valid'])
        self.assertEqual(self.payload()['track_id'], 91)

    def test_invalid_face_geometry_and_nan_depth(self):
        self.people[0]['face']['xyz']['z'] = float('nan')
        self.assertFalse(self.payload()['position_valid'])
        self.people[0]['face']['pixel']['x'] = float('nan')
        self.assertFalse(self.payload()['valid'])

    def test_trajectory_loss_discards_face_measurement(self):
        self.node.frame_no += 1
        self.node._update_continuity([])
        self.assertIsNone(self.node.tracks[72]['face_observation'])

    def test_confirmed_selected_face_is_located_without_identity_execution(self):
        self.node._lock_identity(72, 1, .9, 'face')
        self.node.tracks[72]['last_face_frame'] = 1
        backend = face_tests.FacialQualityTests().backend([[30, 10, 58, 42, .85]])
        backend.app.models['recognition'].get = Mock()
        self.node.face = backend
        frame = np.random.default_rng(2).integers(0, 255, (200, 100, 3), dtype=np.uint8)
        self.node._run_face_reid(frame, self.people)
        self.assertEqual(self.node.tracks[72]['face_box'], (30, 10, 58, 42))
        backend.app.models['recognition'].get.assert_not_called()
        self.assertEqual(self.node.tracks[72]['cycle'].status, 'confirmed')
        self.node.frame_no += 2
        self.node._run_face_reid(np.zeros_like(frame), self.people)
        self.assertIsNone(self.node.tracks[72]['face_box'])
        self.assertIsNone(backend.last_face_box)

    def test_selected_anonymous_face_needs_no_profiles_or_embeddings(self):
        self.node.people = {}
        backend = face_tests.FacialQualityTests().backend([[30, 10, 58, 42, .85]])
        backend.app.models['recognition'].get = Mock()
        self.node.face = backend
        frame = np.random.default_rng(2).integers(0, 255, (200, 100, 3), dtype=np.uint8)
        self.node._run_face_reid(frame, self.people)
        self.assertIsNotNone(self.node.tracks[72]['face_box'])
        backend.app.models['recognition'].get.assert_not_called()
        self.assertEqual(self.node.tracks[72]['cycle'].attempts, 0)

    def test_selected_face_leaves_recognition_slots_for_bystanders(self):
        self.node.face_interval = 2
        self.node._lock_identity(72, 1, .9, 'face')
        self.node.tracks[72]['last_face_frame'] = 1
        calls = []
        def detect(crop, reserve, **kwargs):
            calls.append(int(crop[0, 0, 0]))
            return np.array([1., 0.]) if reserve() else None
        self.node.face = SimpleNamespace(enabled=True, detect_best=detect,
                                         last_face_box=(30, 10, 58, 42))
        frame = np.ones((200, 240, 3), dtype=np.uint8)
        frame[:, 120:] = 2
        people = self.people + [person(73, 120)]
        for frame_no in range(1, 5):
            self.node.frame_no = frame_no
            self.node._update_continuity(people)
            self.node._run_face_reid(frame, people)
        self.assertEqual(calls, [1, 2, 1, 2])
        self.assertEqual(self.node.tracks[72]['cycle'].attempts, 0)
        self.assertEqual(self.node.tracks[73]['cycle'].attempts, 2)


if __name__ == '__main__':
    unittest.main()
