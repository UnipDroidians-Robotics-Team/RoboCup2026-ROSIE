"""Crossing regressions using the real identity and selection state machines."""
import unittest
import numpy as np

from test_perception import harness
from person import PersonSelection


def person(tid, x, y=0):
    return dict(track_id=tid, bbox_tuple=(x, y, x + 100, y + 200), distance_m=2.)


class CrossingIdentityTests(unittest.TestCase):
    def test_wide_foreground_body_does_not_claim_background_heads(self):
        n = harness()
        foreground = dict(track_id=1, bbox_tuple=(240,175,825,713), distance_m=1.1)
        background = dict(track_id=2, bbox_tuple=(757,263,873,457), distance_m=2.)
        n._update_continuity([foreground, background])
        n._lock_identity(1, 1, .9, 'face')
        for frame in range(1, 6):
            n.frame_no = frame
            foreground['bbox_tuple'] = (334,166,881,712)
            n._update_continuity([foreground, background])
            self.assertFalse(n.tracks[1]['uncertain'])

    def test_tiny_neighbour_at_head_region_edge_does_not_erase_name(self):
        n = harness()
        foreground = dict(track_id=1, bbox_tuple=(358,166,867,713), distance_m=.666)
        n._update_continuity([foreground])
        n._lock_identity(1, 1, .9, 'face')
        neighbour = dict(track_id=38, bbox_tuple=(710,324,761,395), distance_m=.766)
        for frame in range(1, 6):
            n.frame_no = frame
            foreground['bbox_tuple'] = (359,166,866,712)
            foreground['distance_m'] = .671
            n._update_continuity([foreground, neighbour])
            self.assertFalse(n.tracks[1]['uncertain'])

    def test_shoulder_overlap_with_separate_heads_preserves_name(self):
        n = harness()
        n._update_continuity([person(1, 0), person(2, 130)])
        n._lock_identity(1, 1, .9, 'face')
        n.frame_no += 1
        n._update_continuity([person(1, 0), person(2, 90)])
        self.assertFalse(n.tracks[1]['uncertain'])
        self.assertFalse(n.tracks[2]['uncertain'])

    def test_partial_evidence_never_survives_another_crossing(self):
        n = harness()
        n._update_continuity([person(1, 0), person(2, 50)])
        state = n.tracks[1]
        state['uncertain'] = True
        cycle = state['cycle']
        cycle.begin_execution()
        n._add_evidence(1, 1, .9, 'face')
        n.frame_no += 1
        n._update_continuity([person(1, 0), person(2, 50)])
        self.assertEqual((cycle.attempts, cycle.hits), (0, 0))
        self.assertIsNone(cycle.candidate)

    def test_crossing_between_frames_invalidates_even_predicted_motion(self):
        n = harness()
        n._update_continuity([person(1, 0), person(2, 120)])
        n._lock_identity(1, 1, .9, 'face')
        n.tracks[1]['velocity'] = (120., 0.)
        n.tracks[2]['velocity'] = (-120., 0.)
        n.frame_no += 1
        # No overlap in either endpoint image; paths cross between them.
        n._update_continuity([person(1, 120), person(2, 0)])
        self.assertTrue(n.tracks[1]['uncertain'])
        self.assertTrue(n.tracks[2]['uncertain'])

    def test_common_camera_motion_does_not_invent_a_crossing(self):
        n = harness()
        n._update_continuity([person(1, 0), person(2, 120)])
        n._lock_identity(1, 1, .9, 'face')
        n.tracks[1]['velocity'] = n.tracks[2]['velocity'] = (120., 0.)
        n.frame_no += 1
        n._update_continuity([person(1, 120), person(2, 240)])
        self.assertFalse(n.tracks[1]['uncertain'])
        self.assertFalse(n.tracks[2]['uncertain'])

    def test_missing_one_detection_preserves_isolated_identity(self):
        n = harness()
        n._update_continuity([person(1, 0)])
        n._lock_identity(1, 1, .9, 'face')
        n.frame_no += 1
        n._update_continuity([])
        n.frame_no += 1
        n._update_continuity([person(1, 0)])
        self.assertFalse(n.tracks[1]['uncertain'])
        self.assertTrue(n.tracks[1]['tracking_reacquired'])

    def test_published_names_and_following_recover_only_after_fresh_faces(self):
        for mode in ('name', 'id', 'nearest'):
            with self.subTest(mode=mode):
                n = harness()
                n.people[1]['id'] = 1
                n.people[2] = {'id': 2, 'name': 'Bruno', 'face': np.array([[0., 1.]])}
                people = [person(1, 0), person(2, 130)]
                n._update_continuity(people)
                n._lock_identity(1, 1, .9, 'face')
                n._lock_identity(2, 2, .9, 'face')
                n._attach_identity(people)
                selection = PersonSelection()
                selection.select(1 if mode == 'id' else -1, {'persons': people},
                                 name='Ana' if mode == 'name' else '')
                self.assertEqual(selection.usable_id, 1)
                n.frame_no += 1
                people = [person(1, 20), person(2, 70)]
                n._update_continuity(people)
                n._attach_identity(people)
                selection.observe({'persons': people})
                self.assertEqual(selection.usable_id, -1)
                self.assertTrue(all(p['name'] is None and not p['identified'] for p in people))
                # ByteTrack kept its IDs but the actual people swapped places.
                people = [person(1, 0), person(2, 130)]
                for _ in range(3):
                    n.frame_no += 1
                    n._update_continuity(people)
                    n._attach_identity(people)
                    selection.observe({'persons': people})
                    self.assertEqual(selection.usable_id, -1)
                    self.assertTrue(all(p['name'] is None for p in people))
                for attempt in (1, 2):
                    n.frame_no += 1
                    n._update_continuity(people)
                    for tid, pid in ((1, 2), (2, 1)):
                        self.assertTrue(n.tracks[tid]['cycle'].begin_execution())
                        n._add_evidence(tid, pid, .9, 'face')
                    n._attach_identity(people)
                    selection.observe({'persons': people})
                    if attempt == 1:
                        self.assertTrue(all(p['name'] is None for p in people))
                        self.assertEqual(selection.usable_id, -1)
                self.assertEqual([p['name'] for p in people], ['Bruno', 'Ana'])
                self.assertEqual(selection.usable_id, 2 if mode == 'name' else -1)


if __name__ == '__main__':
    unittest.main()
