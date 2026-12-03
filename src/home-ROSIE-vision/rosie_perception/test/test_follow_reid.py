"""Follow target: camera-motion compensation, isolated jumps and body re-identification."""
import unittest

import numpy as np

from test_perception import harness
from test_crossing_identity import person
from person import PersonSelection, appearance_target

A = np.array([1., 0., 0.], dtype=np.float32)
B = np.array([0., 1., 0.], dtype=np.float32)


def body(tid, x, feature=None, depth=2.):
    found = person(tid, x)
    found['distance_m'] = depth
    if feature is not None:
        found['_appearance'] = feature
    return found


class ContinuityTests(unittest.TestCase):
    def step(self, n, people, warp=None):
        n.frame_no += 1
        n._update_continuity(people, camera_warp=warp)
        n._attach_identity(people)
        return people

    def test_isolated_position_jump_keeps_anonymous_track(self):
        n = harness()
        self.step(n, [body(1, 0), body(2, 600)])
        self.step(n, [body(1, 300), body(2, 600)])
        self.assertFalse(n.tracks[1]['uncertain'])
        self.assertEqual(n.tracks[1]['tracking_reason'], 'isolated_jump')
        self.assertEqual(n.tracks[1]['velocity'], (0., 0.))

    def test_jump_next_to_another_body_still_invalidates(self):
        n = harness()
        self.step(n, [body(1, 0), body(2, 420)])
        self.step(n, [body(1, 300), body(2, 420)])
        self.assertTrue(n.tracks[1]['uncertain'])

    def test_camera_rotation_is_compensated_with_neighbours_present(self):
        for warp, uncertain in ((None, True), (np.array([[1., 0., 150.], [0., 1., 0.]]), False)):
            with self.subTest(warp=warp is not None):
                n = harness()
                self.step(n, [body(1, 0), body(2, 200)])
                self.step(n, [body(1, 150), body(2, 350)], warp)
                self.assertEqual(n.tracks[1]['uncertain'], uncertain)
                self.assertEqual(n.tracks[2]['uncertain'], uncertain)

    def test_invalid_warp_is_ignored(self):
        n = harness()
        self.step(n, [body(1, 0), body(2, 200)])
        self.step(n, [body(1, 150), body(2, 350)], np.full((2, 3), np.nan))
        self.assertTrue(n.tracks[1]['uncertain'])

    def test_depth_spike_does_not_invalidate_anonymous_track(self):
        n = harness()
        for depth in (2., 2.8, 2.05):
            people = self.step(n, [body(1, 0, depth=depth)])
            self.assertFalse(n.tracks[1]['uncertain'])
        self.assertEqual(people[0]['depth_status'], 'valid')

    def test_confirmed_depth_change_is_never_forgiven(self):
        # Someone uncovered behind the target, at another depth, in the same box.
        n = harness()
        self.step(n, [body(1, 0, depth=1.5)])
        for _ in range(3):
            self.step(n, [body(1, 0, depth=2.5)])
        self.assertTrue(n.tracks[1]['uncertain'])
        self.assertEqual(n.tracks[1]['tracking_reason'], 'geometry_jump')


class TargetAppearanceTests(unittest.TestCase):
    def setUp(self):
        self.n = harness()
        self.n.selected_person_id = 7

    def step(self, people):
        n = self.n
        n.frame_no += 1
        n._update_continuity(people)
        n._attach_identity(people)
        n._update_target_appearance(people)
        return {'persons': people}

    def learn(self, frames=9):
        for _ in range(frames):
            self.step([body(7, 0, A)])
        self.assertGreaterEqual(len(self.n.target_gallery), 3)

    def cross_and_separate(self, target_feature, other_feature, frames=5):
        self.step([body(7, 0, A), body(8, 20, B)])
        self.assertTrue(self.n.tracks[7]['uncertain'])
        payload = None
        for _ in range(frames):
            payload = self.step([body(7, 0, other_feature), body(8, 300, target_feature)])
        return payload

    def test_gallery_learns_only_from_trusted_isolated_target(self):
        self.learn()
        size = len(self.n.target_gallery)
        for _ in range(6):
            self.step([body(7, 0, B), body(9, 10, B)])
        self.assertEqual(len(self.n.target_gallery), size)

    def test_swapped_bodies_after_crossing_are_reidentified(self):
        self.learn()
        payload = self.cross_and_separate(A, B)
        flags = {p['track_id']: p['target_reacquired'] for p in payload['persons']}
        self.assertEqual(flags, {7: False, 8: True})
        scores = {p['track_id']: p['target_similarity'] for p in payload['persons']}
        self.assertGreater(scores[8], scores[7])
        # Names still come only from faces.
        self.assertTrue(self.n.tracks[8]['uncertain'])

    def test_similar_bodies_need_a_clear_margin(self):
        self.learn()
        close = np.array([.99, .14, 0.], dtype=np.float32)
        payload = self.cross_and_separate(A, close)
        self.assertFalse(any(p['target_reacquired'] for p in payload['persons']))

    def test_low_similarity_never_reacquires(self):
        self.learn()
        weak = np.array([.6, .8, 0.], dtype=np.float32)
        payload = self.cross_and_separate(weak, B)
        self.assertFalse(any(p['target_reacquired'] for p in payload['persons']))

    def test_needs_consecutive_frames(self):
        self.learn()
        payload = self.cross_and_separate(A, B, frames=2)
        self.assertFalse(any(p['target_reacquired'] for p in payload['persons']))

    def test_confirmed_different_face_is_never_the_target(self):
        self.n.people[1]['id'] = 1
        self.n.people[2] ={'id': 2, 'name': 'Bruno', 'face': np.array([[0., 1.]])}
        self.n._update_continuity([body(7, 0, A)])
        self.n._lock_identity(7, 1, .9, 'face')
        self.learn()
        self.assertEqual(self.n.target_pid, 1)
        self.step([body(7, 0, A), body(8, 20, B)])
        self.step([body(7, 0, B), body(8, 300, A)])
        self.n._lock_identity(8, 2, .9, 'face')
        for _ in range(4):
            payload = self.step([body(7, 0, B), body(8, 300, A)])
        self.assertFalse(any(p['target_reacquired'] for p in payload['persons']))

    def test_disabled_publishes_similarity_without_reacquiring(self):
        self.n.target_reid_enabled = False
        self.learn()
        payload = self.cross_and_separate(A, B)
        self.assertFalse(any(p['target_reacquired'] for p in payload['persons']))
        self.assertIsNotNone(payload['persons'][1]['target_similarity'])

    def test_follow_selection_switches_and_memory_survives_the_new_id(self):
        selection = PersonSelection()
        payload = self.step([body(7, 0, A)])
        selection.select(-1, payload)
        self.assertEqual(selection.usable_id, 7)
        self.learn()
        size = len(self.n.target_gallery)
        payload = self.step([body(7, 0, A), body(8, 20, B)])
        selection.observe(payload)
        self.assertEqual(selection.usable_id, -1)
        payload = self.cross_and_separate(A, B)
        selection.observe(payload)
        self.assertEqual((selection.usable_id, selection.selection_source), (8, 'appearance'))
        # The follow node publishes the new ID; perception keeps the same memory.
        self.n.selected_person_id = 8
        for _ in range(6):
            payload = self.step([body(7, 0, B), body(8, 300, A)])
            selection.observe(payload)
            self.assertEqual(selection.usable_id, 8)
        self.assertGreater(len(self.n.target_gallery), size)

    def test_new_selection_resets_memory(self):
        self.learn()
        self.n.selected_person_id = 9
        self.step([body(9, 0, B)])
        self.assertLessEqual(len(self.n.target_gallery), 1)
        self.n.selected_person_id = -1
        self.step([body(9, 0, B)])
        self.assertEqual(len(self.n.target_gallery), 0)


class AppearanceSelectionTests(unittest.TestCase):
    @staticmethod
    def candidate(tid=8, name=None):
        return dict(track_id=tid, target_reacquired=True, tracking_state='stable',
                    identity_state='uncertain' if name is None else 'confirmed',
                    identified=name is not None, name=name)

    def test_only_one_unique_stable_candidate(self):
        self.assertEqual(appearance_target({'persons': [self.candidate()]})['track_id'], 8)
        self.assertIsNone(appearance_target({'persons': [self.candidate(), self.candidate(9)]}))
        unstable = dict(self.candidate(), tracking_state='uncertain')
        self.assertIsNone(appearance_target({'persons': [unstable]}))

    def test_confirmed_other_name_wins_over_body(self):
        frame = {'persons': [self.candidate(name='Bruno')]}
        self.assertIsNone(appearance_target(frame, 'ana'))
        self.assertIsNotNone(appearance_target(frame, 'bruno'))

    def test_name_mode_resumes_with_anonymous_body(self):
        selection = PersonSelection()
        ana = dict(track_id=7, name='Ana', identified=True, tracking_state='stable',
                   identity_state='confirmed')
        selection.select(-1, {'persons': [ana]}, name='Ana')
        self.assertEqual(selection.usable_id, 7)
        selection.observe({'persons': []})
        self.assertEqual(selection.usable_id, -1)
        selection.observe({'persons': [self.candidate()]})
        self.assertEqual((selection.usable_id, selection.name), (8, 'Ana'))


if __name__ == '__main__':
    unittest.main()
