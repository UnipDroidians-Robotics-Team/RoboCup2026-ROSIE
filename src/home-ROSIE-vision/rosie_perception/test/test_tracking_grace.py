"""Short occlusion recovery must not undo crossing/identity safeguards."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np

from test_crossing_identity import person
from test_perception import harness
from person import PersonSelection


class TrackingGraceTests(unittest.TestCase):
    def setUp(self):
        self.clock = patch('identity.time.monotonic', return_value=10.0)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.node = harness()
        self.node.people[1]['id'] = 1
        self.node._update_continuity([person(1, 0)])
        self.node._lock_identity(1, 1, .9, 'face')

    def update(self, frame, people, time=10.2):
        self.now.return_value = time
        self.node.frame_no = frame
        self.node._update_continuity(people)
        self.node._attach_identity(people)
        return {'persons': people}

    def test_short_gap_retains_face_name_and_selection(self):
        selection = PersonSelection()
        selection.select(name='Ana', frame=self.update(1, [person(1, 0)]))
        selection.observe(self.update(2, []))
        self.assertEqual(selection.usable_id, -1)
        payload = self.update(3, [person(1, 5)])
        self.assertEqual(payload['persons'][0]['name'], 'Ana')
        selection.observe(payload)
        self.assertEqual(selection.usable_id, 1)

    def test_elapsed_time_expires_even_if_only_one_frame_was_skipped(self):
        self.update(2, [person(1, 0)], time=11.1)
        self.assertTrue(self.node.tracks[1]['uncertain'])

    def test_slow_processing_does_not_erase_continuously_visible_identity(self):
        payload = self.update(1, [person(1, 0)], time=12.0)
        self.assertEqual(payload['persons'][0]['name'], 'Ana')
        self.assertFalse(self.node.tracks[1]['uncertain'])

    def test_slow_face_inference_can_accumulate_two_confirmations(self):
        node = harness()
        node.people[1]['id'] = 1
        frame = np.zeros((200, 100, 3), dtype=np.uint8)

        def recognize(crop, reserve, **kwargs):
            if not reserve():
                return None
            self.now.return_value += 1.2  # Simulate CPU facial inference.
            return np.array([1., 0.])

        node.face = SimpleNamespace(enabled=True, detect_best=recognize)
        for frame_no in (1, 2):
            node.frame_no = frame_no
            people = [person(1, 0)]
            node._update_continuity(people)
            node._run_face_reid(frame, people)
            node._attach_identity(people)
        self.assertEqual(people[0]['name'], 'Ana')
        self.assertEqual(node.tracks[1]['cycle'].attempts, 2)

    def test_actual_stream_pause_still_requires_fresh_identity(self):
        self.node.frame_idle_seconds = 2.0
        payload = self.update(1, [person(1, 0)], time=12.0)
        self.assertIsNone(payload['persons'][0]['name'])
        self.assertTrue(self.node.tracks[1]['uncertain'])

    def test_frame_budget_expires_even_when_clock_is_short(self):
        self.update(17, [person(1, 0)])
        self.assertTrue(self.node.tracks[1]['uncertain'])

    def test_other_person_during_gap_blocks_recovery(self):
        self.update(1, [person(2, 0)])
        self.update(2, [person(1, 0)])
        self.assertTrue(self.node.tracks[1]['uncertain'])
        self.assertFalse(self.node.tracks[1]['tracking_reacquired'])

    def test_new_id_and_large_jump_never_inherit_name(self):
        payload = self.update(2, [person(2, 0)])
        self.assertIsNone(payload['persons'][0]['name'])
        self.update(3, [person(1, 400)])
        self.assertTrue(self.node.tracks[1]['uncertain'])

    def test_motion_prediction_accounts_for_missed_frames(self):
        self.node.tracks[1]['velocity'] = (25., 0.)
        self.update(4, [person(1, 100)])
        self.assertFalse(self.node.tracks[1]['uncertain'])
        self.assertEqual(self.node.tracks[1]['velocity'], (25., 0.))

    def test_anonymous_selection_recovers_only_with_verified_continuity(self):
        self.node.tracks[1]['locked_pid'] = None
        selection = PersonSelection()
        selection.select(1, frame=self.update(1, [person(1, 0)]))
        selection.observe(self.update(2, []))
        self.assertEqual(selection.usable_id, -1)
        selection.observe(self.update(3, [person(1, 0)]))
        self.assertEqual(selection.usable_id, 1)
        # A crossing cannot be erased by a subsequent brief absence.
        selection.observe(self.update(4, [person(1, 0), person(2, 20)]))
        selection.observe(self.update(5, []))
        selection.observe(self.update(6, [person(1, 0)]))
        self.assertEqual(selection.usable_id, -1)
