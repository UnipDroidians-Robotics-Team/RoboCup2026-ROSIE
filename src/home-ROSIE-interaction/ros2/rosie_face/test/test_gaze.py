"""Face gaze consumes upstream selection, never changes robot tracking."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rosie_face.gaze import GazeSelector


def person(track=1, distance=2., x=20):
    return dict(track_id=track, distance_m=distance, tracking_state='stable',
                bbox=dict(x1=x-10, y1=10, x2=x+10, y2=90),
                face=dict(frame_id='camera', stamp=dict(sec=10, nanosec=0),
                          width=100, height=100, pixel=dict(x=x, y=20)))


def frame(*people):
    return dict(frame_id='camera', stamp=dict(sec=10, nanosec=0),
                width=100, height=100, persons=list(people))


def eyes(track=1):
    return dict(target_type='person', track_id=track, valid=True, reason='tracking',
                stamp=dict(sec=10, nanosec=0), normalized=dict(x=-.6, y=-.6))


class GazeTests(unittest.TestCase):
    def setUp(self):
        self.gaze = GazeSelector()
        self.gaze.set_frame(frame(person(), person(2, 1., 80)), 100.)

    def target(self, now=10.1, received=100.1):
        return self.gaze.target(now, received)

    def test_no_selection_uses_nearest_measured_person(self):
        target = self.target()
        self.assertEqual(target.track_id, 2)
        self.assertEqual(target.source, 'face')
        self.assertAlmostEqual(target.x, -.6)
        self.assertAlmostEqual(target.y, .6)

    def test_selected_face_has_priority_over_closer_person(self):
        self.gaze.set_selected(1)
        self.gaze.set_eyes(eyes(), 100.)
        self.assertEqual(self.target().track_id, 1)

    def test_selected_missing_never_switches_to_bystander(self):
        self.gaze.set_selected(1)
        self.gaze.set_eyes(dict(target_type='person', track_id=1, valid=False,
                                reason='waiting_identity_or_target'), 100.)
        self.assertIsNone(self.target())

    def test_waiting_name_without_numeric_id_is_still_selection(self):
        self.gaze.set_eyes(dict(target_type='person', track_id=-1, valid=False,
                                reason='waiting_identity_or_target'), 100.)
        self.assertIsNone(self.target())
        self.gaze.set_frame(frame(person(2, 1., 80)), 102.)
        self.assertIsNone(self.gaze.target(10.2, 102.1))

    def test_stop_selection_releases_to_nearest(self):
        self.gaze.set_selected(1)
        self.gaze.set_eyes(eyes(), 100.)
        self.gaze.set_selected(-1)
        self.gaze.set_eyes(dict(target_type=None, valid=False, reason='no_selection'), 100.1)
        self.assertEqual(self.target().track_id, 2)

    def test_selected_back_turned_uses_body_only_when_upstream_allows(self):
        p = person()
        p['face'] = None
        self.gaze.set_frame(frame(p, person(2, 1., 80)), 100.)
        self.gaze.set_selected(1)
        self.gaze.set_eyes(dict(target_type='person', track_id=1, valid=False,
                                reason='face_not_visible'), 100.)
        target = self.target()
        self.assertEqual((target.track_id, target.source), (1, 'body_head_estimate'))
        self.gaze.set_eyes(dict(target_type='person', track_id=1, valid=False,
                                reason='waiting_identity_or_target'), 100.)
        self.assertIsNone(self.target())

    def test_stale_image_or_transport_timeout_does_not_renew_gaze(self):
        self.gaze.require_synchronized_clock = True
        self.assertIsNone(self.target(now=12.))
        self.assertIsNone(self.target(received=102.))
        self.gaze.set_eyes(eyes(), 100.)
        self.assertIsNone(self.target(now=12.))
        self.assertIsNone(self.target(received=102.))

    def test_invalid_distances_do_not_use_largest_box_as_nearest(self):
        for distance in (None, -1, 0, float('nan'), float('inf')):
            self.gaze.set_frame(frame(person(distance=distance)), 100.)
            self.assertIsNone(self.target())

    def test_ambiguous_or_duplicated_ids_are_excluded(self):
        p = person(2, 1., 80)
        p['tracking_state'] = 'uncertain'
        self.gaze.set_frame(frame(person(), p), 100.)
        self.assertEqual(self.target().track_id, 1)
        self.gaze.set_frame(frame(person(), person(), person(2, 1., 80)), 100.)
        self.assertEqual(self.target().track_id, 2)

    def test_selection_change_rejects_old_eyes_message(self):
        self.gaze.set_eyes(eyes(), 100.)
        self.gaze.set_selected(2)
        self.assertIsNone(self.target())

    def test_bad_normalized_coordinates_and_payloads_do_not_move_eyes(self):
        for norm in (dict(x=float('nan'), y=0), dict(x=2., y=0), None):
            payload = eyes()
            payload['normalized'] = norm
            self.gaze.set_eyes(payload, 100.)
            self.assertIsNone(self.target())
        self.gaze.set_eyes(None, 100.)
        self.gaze.set_frame([], 100.)
        self.assertIsNone(self.target())

    def test_invalid_face_can_use_current_body_without_crashing(self):
        for pixel in (None, [], dict(x=float('nan'), y=0)):
            p = person()
            p['face']['pixel'] = pixel
            self.gaze.set_frame(frame(p), 100.)
            self.assertEqual(self.target().source, 'body_head_estimate')

    def test_remote_clock_offset_does_not_block_selected_or_nearest_gaze(self):
        for wall_now in (0., 3610., 1800000010.):
            self.assertEqual(self.target(now=wall_now).track_id, 2)
        self.gaze.set_selected(1)
        payload = eyes()
        payload['age_s'] = .1
        self.gaze.set_eyes(payload, 100.)
        for wall_now in (0., 3610., 1800000010.):
            self.assertEqual(self.target(now=wall_now).track_id, 1)

    def test_frozen_frames_expire_even_if_messages_keep_arriving(self):
        self.gaze.set_frame(frame(person()), 101.)
        self.assertIsNone(self.target(received=101.1))
        self.gaze.set_eyes(eyes(), 100.)
        self.gaze.set_eyes(eyes(), 101.)
        self.assertIsNone(self.target(received=101.1))

    def test_new_samples_restore_gaze_after_stream_stops(self):
        self.assertIsNone(self.target(received=102.))
        payload = frame(person())
        payload['stamp']['sec'] = 12
        payload['persons'][0]['face']['stamp']['sec'] = 12
        self.gaze.set_frame(payload, 102.)
        self.assertEqual(self.target(now=9999., received=102.1).source, 'face')

    def test_source_face_age_is_checked_without_shared_wall_clock(self):
        payload = frame(person())
        payload['persons'][0]['face']['stamp']['sec'] = 7
        self.gaze.set_frame(payload, 100.)
        self.assertEqual(self.target(now=9999.).source, 'body_head_estimate')
        for age in (2., -.1, None, float('nan')):
            selector = GazeSelector()
            payload = eyes()
            payload['age_s'] = age
            selector.set_eyes(payload, 100.)
            self.assertIsNone(selector.target(9999., 100.1))

    def test_source_age_plus_local_elapsed_time_expires_selected_face(self):
        payload = eyes()
        payload['age_s'] = .6
        self.gaze.set_eyes(payload, 100.)
        self.assertIsNotNone(self.target(now=9999., received=100.1))
        self.assertIsNone(self.target(now=9999., received=100.3))

    def test_delayed_frame_cannot_replace_current_observation(self):
        payload = frame(person())
        payload['stamp']['sec'] = 8
        self.gaze.set_frame(payload, 100.1)
        self.assertIsNone(self.target(now=9999., received=100.2))

    def test_invalid_stamp_cannot_establish_a_stream_clock(self):
        for stamp in (None, {}, dict(sec=True, nanosec=0), dict(sec=10, nanosec=-1)):
            selector = GazeSelector()
            payload = frame(person())
            payload['stamp'] = stamp
            selector.set_frame(payload, 100.)
            self.assertIsNone(selector.target(9999., 100.1))


if __name__ == '__main__':
    unittest.main()
