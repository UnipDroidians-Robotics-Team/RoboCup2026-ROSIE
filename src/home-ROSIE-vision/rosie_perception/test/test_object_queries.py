"""Object counts and action completion from current detections, without hardware."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from rclpy.action import GoalResponse
from rosie_vision_interfaces.action import FindObject
from rosie_vision_interfaces.srv import CountObject
from find_object_action import FindObjectAction
from objects import ObjectsMixin
from count_object_service import CountObjectServiceMixin


def bottle(confidence=.9, distance=None, track_id=None):
    return dict(class_name='bottle', confidence=confidence, distance_m=distance,
                track_id=track_id, center=dict(x=20, y=30))


class Harness(CountObjectServiceMixin, ObjectsMixin):
    object_query_max_age = 2.

    def __init__(self):
        self.latest_objects = []
        self.ros_now_ns = 100_000_000_000

    def get_clock(self):
        return SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=self.ros_now_ns))

    def create_timer(self, *args):
        return Mock()

    def observe(self, rows, stamp=100, received_at=10.):
        self.latest_objects = rows
        self._observe_objects(SimpleNamespace(sec=stamp, nanosec=0), received_at)


class ObjectTestBase(unittest.TestCase):
    def setUp(self):
        self.node = Harness()
        self.clock = patch('objects.time.monotonic', return_value=10.)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)


class ObjectQueriesTests(ObjectTestBase):
    def count(self, query='garrafa', confidence=0.):
        return self.node.count_object_srv(CountObject.Request(query=query, min_confidence=confidence),
                                           CountObject.Response())

    def test_missing_image_is_unavailable_but_empty_image_is_zero(self):
        self.assertEqual(self.count().count, -1)
        self.node.observe([])
        result = self.count()
        self.assertTrue(result.success)
        self.assertEqual(result.count, 0)

    def test_count_alias_confidence_without_depth_or_track_ids(self):
        self.node.observe([bottle(.9), bottle(.6), dict(class_name='cup', confidence=.95)])
        result = self.count()
        self.assertEqual((result.class_name, result.count), ('bottle', 2))
        self.assertEqual(self.count(confidence=.8).count, 1)
        self.node.observe([], stamp=101)
        self.node.ros_now_ns = 101_000_000_000
        self.assertEqual(self.count().count, 0)

    def test_old_missing_future_and_frozen_images_do_not_count(self):
        for stamp in (0, 90, 105):
            self.node.observe([bottle()], stamp=stamp)
            self.assertFalse(self.count().success)
        self.node.observe([bottle()])
        self.now.return_value = 13.
        self.node.observe([bottle()], received_at=13.)  # Same source stamp, paused ROS clock.
        self.assertFalse(self.count().success)
        self.assertEqual(self.count().count, -1)

    def test_count_requests_pictures_of_exactly_the_counted_objects(self):
        self.node._record_object_evidence = Mock()
        kept, weak, cup = bottle(.9), bottle(.6), dict(class_name='cup', confidence=.95)
        self.node.observe([kept, weak, cup])
        self.count(confidence=.8)
        self.node._record_object_evidence.assert_called_once_with([kept], 100_000_000_000)
        self.count('cup')
        self.assertEqual(self.node._record_object_evidence.call_args.args, ([cup], 100_000_000_000))
        self.node._record_object_evidence.reset_mock()
        self.count('', 0.)  # Invalid and unavailable answers request no picture.
        self.node.observe([bottle()], stamp=90)
        self.count()
        self.node._record_object_evidence.assert_not_called()

    def test_invalid_requests_never_report_a_valid_zero(self):
        self.node.observe([])
        for query, confidence in (('', 0.), ('garrafa', -1.), ('garrafa', 1.1), ('garrafa', float('nan'))):
            result = self.count(query, confidence)
            self.assertFalse(result.success)
            self.assertEqual(result.count, -1)


class FindObjectActionTests(ObjectTestBase):
    def setUp(self):
        super().setUp()
        with patch('find_object_action.ActionServer'):
            self.action = FindObjectAction(self.node)

    def start(self, **kwargs):
        self.handle = Mock(request=FindObject.Goal(query='garrafa', **kwargs), is_cancel_requested=False)
        self.assertEqual(self.action.goal(self.handle.request), GoalResponse.ACCEPT)
        self.action.accepted(self.handle)

    def outcome(self):
        self.assertTrue(self.action.session['done'].done())
        result = asyncio.run(self.action.execute(self.handle))
        self.assertFalse(self.action.busy)
        return result

    def test_success_returns_nearest_match_and_feedback(self):
        self.node.observe([bottle(.95, 4., 1), dict(bottle(.8, 1., 2),
            name='bottle', category='container', class_id=39, object_id='run:39:2')])
        self.start()
        self.action.tick()
        result = self.outcome()
        self.assertTrue(result.success and result.found)
        self.assertEqual((result.track_id, result.distance_m, result.code), (2, 1., 'SUCCEEDED'))
        self.assertEqual((result.name, result.category, result.class_id, result.object_id),
                         ('bottle', 'container', 39, 'run:39:2'))
        self.handle.succeed.assert_called_once()
        self.handle.publish_feedback.assert_called()

    def test_found_object_requests_one_picture_of_the_reported_instance_only(self):
        self.node._record_object_evidence = Mock()
        self.node.observe([])
        self.start()
        self.action.tick()  # Searching without a match records nothing.
        self.node._record_object_evidence.assert_not_called()
        far, near = bottle(.95, 4., 1), bottle(.8, 1., 2)
        self.node.ros_now_ns = 101_000_000_000
        self.node.observe([far, near], stamp=101)
        self.action.tick()
        self.assertEqual(self.outcome().track_id, 2)
        self.node._record_object_evidence.assert_called_once_with([near], 101_000_000_000)

    def test_waits_for_fresh_frame_then_finds_new_detection(self):
        self.node.observe([bottle()], stamp=90)
        self.start()
        self.action.tick()
        self.assertEqual(self.handle.publish_feedback.call_args.args[0].state, 'WAITING_FRAME')
        self.assertFalse(self.action.session['done'].done())
        self.node.observe([])
        self.action.tick()
        self.assertEqual(self.action.session['frames'], 1)
        self.action.tick()  # Do not count the same frame again.
        self.assertEqual(self.action.session['frames'], 1)
        self.node.ros_now_ns = 101_000_000_000
        self.node.observe([bottle()], stamp=101)
        self.action.tick()
        self.assertTrue(self.outcome().found)

    def test_not_found_is_aborted_after_deadline(self):
        self.node.observe([])
        self.start(timeout_seconds=1.)
        self.action.tick()
        self.now.return_value = 11.
        self.action.tick()
        result = self.outcome()
        self.assertFalse(result.success)
        self.assertEqual(result.code, 'NOT_FOUND')
        self.handle.abort.assert_called_once()

    def test_timeout_without_valid_image_is_distinct(self):
        self.start(timeout_seconds=1.)
        self.now.return_value = 11.
        self.action.tick()
        self.assertEqual(self.outcome().code, 'TIMEOUT')

    def test_cancel_wins_over_a_queued_success(self):
        self.node.observe([bottle()])
        self.start()
        self.action.tick()
        self.handle.is_cancel_requested = True
        result = self.outcome()
        self.assertFalse(result.found)
        self.assertEqual(result.code, 'CANCELED')
        self.handle.canceled.assert_called_once()

    def test_busy_and_invalid_goals_are_rejected(self):
        for args in (dict(query=' '), dict(timeout_seconds=0.), dict(timeout_seconds=float('inf')),
                     dict(min_confidence=1.1), dict(min_confidence=float('nan'))):
            goal = FindObject.Goal(**dict(dict(query='garrafa'), **args))
            self.assertEqual(self.action.goal(goal), GoalResponse.REJECT)
        self.start()
        self.assertEqual(self.action.goal(self.handle.request), GoalResponse.REJECT)


if __name__ == '__main__':
    unittest.main()
