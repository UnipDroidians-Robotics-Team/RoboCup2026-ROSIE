"""Counting semantics and freshness without camera, models or ROS."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from objects import PeopleCount, PeopleCountMixin
from count_people_service import CountPeopleServiceMixin


class PeopleCountTests(unittest.TestCase):
    def setUp(self):
        self.counter = PeopleCount(max_age=2.)

    def observe(self, persons, stamp_ns=100_000_000_000, received_at=10.):
        self.counter.observe(persons, stamp_ns=stamp_ns, frame_id='camera', received_at=received_at)

    def snapshot(self, now=10.2, ros_now_ns=100_200_000_000):
        return self.counter.snapshot(now=now, ros_now_ns=ros_now_ns)

    def test_no_frame_is_unavailable_but_empty_frame_is_zero(self):
        self.assertEqual(self.snapshot()['count'], -1)
        self.assertFalse(self.snapshot()['success'])
        self.observe([])
        result = self.snapshot()
        self.assertTrue(result['success'])
        self.assertEqual((result['count'], result['identified_count'], result['unknown_count']), (0, 0, 0))

    def test_count_does_not_require_face_track_or_depth(self):
        people = [dict(identified=True, name='Ricardo', track_id=1),
                  dict(identified=False, name=None, track_id=2, distance_m=None),
                  dict(identified=False, track_id=None)]
        self.observe(people)
        result = self.snapshot()
        self.assertEqual((result['count'], result['identified_count'], result['unknown_count']), (3, 1, 2))
        # Changes to the caller's list cannot mutate the stored observation.
        people.clear()
        self.assertEqual(self.snapshot()['count'], 3)

    def test_names_and_ids_do_not_change_total_or_deduplicate_bodies(self):
        self.observe([dict(track_id=1, name='Ricardo', identified=True), dict(track_id=2)])
        self.assertEqual(self.snapshot()['count'], 2)
        self.observe([dict(track_id=9), dict(track_id=10)])
        self.assertEqual(self.snapshot()['count'], 2)

    def test_missing_person_is_removed_in_next_image(self):
        self.observe([dict(track_id=1), dict(track_id=2)])
        self.observe([dict(track_id=2)])
        self.assertEqual(self.snapshot()['count'], 1)
        self.observe([])
        self.assertEqual(self.snapshot()['count'], 0)

    def test_stopped_stream_invalidates_all_counts_and_recovers(self):
        self.observe([dict(identified=True)])
        result = self.snapshot(now=12.1, ros_now_ns=102_100_000_000)
        self.assertFalse(result['success'])
        self.assertEqual((result['count'], result['identified_count'], result['unknown_count']), (-1, -1, -1))
        self.assertAlmostEqual(result['age_seconds'], 2.1)
        self.observe([], stamp_ns=102_100_000_000, received_at=12.1)
        self.assertTrue(self.snapshot(now=12.2, ros_now_ns=102_200_000_000)['success'])

    def test_inference_latency_and_queued_old_frames_count_towards_age(self):
        self.observe([{}])
        self.assertFalse(self.snapshot(now=13., ros_now_ns=103_000_000_000)['success'])
        self.observe([{}], received_at=13.)  # Old image delivered just now.
        self.assertFalse(self.snapshot(now=13.1, ros_now_ns=103_100_000_000)['success'])

    def test_frozen_repeated_source_stamp_cannot_refresh_count(self):
        for received_at in (10., 11., 12., 13.):
            self.observe([{}], received_at=received_at)
        self.assertFalse(self.snapshot(now=13.1, ros_now_ns=103_100_000_000)['success'])

    def test_paused_ros_clock_still_expires_observation(self):
        self.observe([{}])
        self.assertFalse(self.snapshot(now=13., ros_now_ns=100_000_000_000)['success'])

    def test_invalid_or_future_source_clock_is_unavailable(self):
        for stamp in (0, 105_000_000_000):
            self.observe([{}], stamp_ns=stamp)
            result = self.snapshot()
            self.assertFalse(result['success'])
            self.assertEqual(result['age_seconds'], -1.)

    def test_nonpositive_or_nonfinite_max_age_is_rejected(self):
        for value in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                PeopleCount(value)


class CountServiceTests(unittest.TestCase):
    def test_service_returns_counts_even_during_profile_save(self):
        class Harness(CountPeopleServiceMixin, PeopleCountMixin):
            pending_save = object()
            def _people_count_result(self):
                return dict(success=True, count=3, identified_count=1, unknown_count=2,
                            age_seconds=.1, message='3 pessoas', frame_id='camera', stamp=None)
        node = Harness()
        response = node.count_people_srv(None, SimpleNamespace())
        self.assertTrue(response.success)
        self.assertEqual((response.count, response.identified_count, response.unknown_count), (3, 1, 2))
        self.assertEqual(response.age_seconds, .1)
        self.assertEqual(response.message, '3 pessoas')

    def test_service_requests_the_crowd_picture_of_the_counted_frame(self):
        answer = dict(success=True, count=2, identified_count=1, unknown_count=1, age_seconds=.1,
                      message='2 pessoas', frame_id='camera', stamp=dict(sec=10, nanosec=5))
        class Harness(CountPeopleServiceMixin, PeopleCountMixin):
            requested = []
            def _people_count_result(self):
                return answer
            def _record_crowd_evidence(self, result):
                self.requested.append(result)
        node = Harness()
        self.assertEqual(node.count_people_srv(None, SimpleNamespace()).count, 2)
        self.assertEqual(node.requested, [answer])


if __name__ == '__main__':
    unittest.main()
