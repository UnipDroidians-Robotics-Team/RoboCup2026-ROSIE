"""Follow targets survive depth noise and brief gaps without another face scan."""
import unittest
from unittest.mock import patch

from test_perception import harness
from test_crossing_identity import person
from person import PersonSelection, selected_position


class FollowContinuityTests(unittest.TestCase):
    def setUp(self):
        self.clock = patch('identity.time.monotonic', return_value=10.)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.node = harness()
        self.node.people[1].update(id=1, name='Ricardo')
        self.node.track_grace_frames = 45
        self.node.track_grace_seconds = 3.
        self.selection = PersonSelection()

    def observe(self, frame, depth=2., people=None, elapsed=.1):
        self.now.return_value = 10. + elapsed
        self.node.frame_no = frame
        if people is None:
            target = person(7, 0)
            target.update(distance_m=depth, xyz=dict(x=0., y=0., z=depth))
            people = [target]
        self.node._update_continuity(people)
        self.node._attach_identity(people)
        payload = dict(persons=people, frame_id='camera', stamp=dict(sec=10, nanosec=frame))
        self.selection.observe(payload)
        return payload

    def select(self, mode='name'):
        self.observe(0)
        self.node._lock_identity(7, 1, .9, 'face')
        payload = self.observe(1)
        self.selection.select(7 if mode == 'id' else -1, payload,
                              name='Ricardo' if mode == 'name' else '')

    def test_depth_spike_preserves_target_and_name_without_publishing_bad_position(self):
        for mode in ('name', 'id', 'nearest'):
            with self.subTest(mode=mode):
                self.select(mode)
                payload = self.observe(2, depth=2.8)
                target = payload['persons'][0]
                self.assertEqual((target['track_id'], target['name']), (7, 'Ricardo'))
                self.assertEqual(self.selection.usable_id, 7)
                self.assertEqual(target['depth_status'], 'depth_jump')
                self.assertIsNone(target['xyz'])
                with self.assertRaisesRegex(ValueError, 'Alvo mantido'):
                    selected_position(payload, 7)
                payload = self.observe(3, depth=2.05)
                self.assertEqual(self.selection.usable_id, 7)
                self.assertEqual(selected_position(payload, 7)[-1][-1], 2.05)

    def test_consistent_new_depth_resumes_position_after_three_samples(self):
        self.select()
        for frame, depth in ((2, 2.8), (3, 2.85)):
            payload = self.observe(frame, depth)
            self.assertIsNone(payload['persons'][0]['xyz'])
            self.assertEqual(self.selection.usable_id, 7)
        payload = self.observe(4, 2.82)
        self.assertEqual(selected_position(payload, 7)[-1][-1], 2.82)
        self.assertEqual(payload['persons'][0]['name'], 'Ricardo')

    def test_missing_depth_does_not_count_as_confirmation_or_forget_body(self):
        self.select()
        self.observe(2, 2.8)
        payload = self.observe(3, None)
        self.assertEqual(self.selection.usable_id, 7)
        self.assertEqual(payload['persons'][0]['depth_status'], 'missing_depth')
        for frame in (4, 5):
            self.assertIsNone(self.observe(frame, 2.8)['persons'][0]['xyz'])
        self.assertIsNotNone(self.observe(6, 2.8)['persons'][0]['xyz'])

    def test_two_second_body_gap_recovers_same_id_without_new_face(self):
        self.select()
        self.observe(2, people=[], elapsed=.3)
        self.assertEqual(self.selection.usable_id, -1)
        self.assertEqual(self.selection.selected_id, 7)
        payload = self.observe(25, elapsed=2.1)
        self.assertEqual(payload['persons'][0]['name'], 'Ricardo')
        self.assertTrue(payload['persons'][0]['tracking_reacquired'])
        self.assertEqual(self.selection.usable_id, 7)
        self.assertEqual(self.node.tracks[7]['last_identity_frame'], 0)

    def test_expired_gap_still_requires_identity(self):
        self.select()
        self.observe(2, people=[], elapsed=.3)
        payload = self.observe(46, elapsed=3.2)
        self.assertIsNone(payload['persons'][0]['name'])
        self.assertEqual(self.selection.usable_id, -1)
        self.assertEqual(self.selection.reason, 'absence_timeout')

    def test_crossing_during_depth_noise_cannot_resume_from_stable_id(self):
        self.select()
        self.observe(2, 2.8)
        self.observe(3, people=[person(7, 0), person(8, 20)])
        for frame in (4, 5, 6):
            payload = self.observe(frame)
            self.assertIsNone(payload['persons'][0]['name'])
            self.assertEqual(self.selection.usable_id, -1)
        self.assertEqual(self.selection.reason, 'crossing')

    def test_different_depth_after_actual_gap_cannot_inherit_identity(self):
        self.select()
        self.observe(2, people=[])
        self.observe(3, depth=5.)
        self.assertEqual(self.selection.usable_id, -1)

    def test_same_id_anonymous_recovery_requires_explicit_continuity(self):
        for mode in ('name', 'id', 'nearest'):
            with self.subTest(mode=mode):
                self.select(mode)
                self.selection.observe({'persons': []})
                self.selection.observe({'persons': []})
                anonymous = dict(track_id=7, name=None, identified=False,
                                 tracking_state='stable', identity_state='detected',
                                 tracking_reacquired=True)
                self.selection.observe({'persons': [anonymous]})
                self.assertEqual(self.selection.usable_id, 7)


if __name__ == '__main__':
    unittest.main()
