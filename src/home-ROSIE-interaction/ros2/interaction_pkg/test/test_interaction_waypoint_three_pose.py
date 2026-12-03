"""WP3 pose verification, with fake ROS messages and no physical navigation."""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from rosie_interaction.waypoint_3_verifier import Waypoint3Verifier


def target_pose(x=3.0, y=4.0, frame="map"):
    return NS(header=NS(frame_id=frame), pose=NS(position=NS(x=x, y=y)))


def current_pose(x=3.0, y=4.0, stamp=99.5):
    seconds = int(stamp)
    nanoseconds = round((stamp - seconds) * 1e9)
    return NS(header=NS(stamp=NS(sec=seconds, nanosec=nanoseconds)),
              transform=NS(translation=NS(x=x, y=y)))


class FakeFuture:
    def __init__(self):
        self.callback = None
        self.response = None
        self.error = None

    def add_done_callback(self, callback):
        self.callback = callback

    def result(self):
        if self.error:
            raise self.error
        return self.response

    def finish(self, response=None, error=None):
        self.response = response
        self.error = error
        self.callback(self)


class FakeClient:
    def __init__(self):
        self.available = True
        self.futures = []
        self.queries = []

    def service_is_ready(self):
        return self.available

    def call_async(self, request):
        self.queries.append(request.query)
        future = FakeFuture()
        self.futures.append(future)
        return future

    def finish(self, success=True, pose=None):
        self.futures[-1].finish(NS(success=success, pose=pose or target_pose()))


class FakeBuffer:
    def __init__(self):
        self.position = current_pose()
        self.error = None
        self.lookups = []

    def lookup_transform(self, frame, base, when):
        self.lookups.append((frame, base))
        if self.error:
            raise self.error
        return self.position


class TestWaypointThreeVerifier(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.buffer = FakeBuffer()
        self.time = 100.0
        self.verifier = Waypoint3Verifier(
            self.client, self.buffer, NS, lambda: None,
            clock=lambda: self.time, tolerance=0.75
        )

    def resolve(self, location="waypoint 3", pose=None):
        self.assertTrue(self.verifier.begin(location))
        self.client.finish(pose=pose)

    def test_rejects_blank_waypoint(self):
        self.assertFalse(self.verifier.begin("  "))
        self.assertEqual(self.client.queries, [])

    def test_rejects_unavailable_resolver(self):
        self.client.available = False
        self.assertFalse(self.verifier.begin("waypoint 3"))
        self.assertFalse(self.verifier.is_reached())

    def test_normalizes_location_query(self):
        self.resolve("  waypoint 3  ")
        self.assertEqual(self.client.queries, ["waypoint 3"])

    def test_does_not_confirm_unresolved_location(self):
        self.assertTrue(self.verifier.begin("wp3"))
        self.assertFalse(self.verifier.is_reached())

    def test_success_requires_fresh_pose_at_waypoint(self):
        self.resolve()
        self.assertTrue(self.verifier.is_reached())
        self.assertEqual(self.buffer.lookups, [("map", "base_link")])

    def test_accepts_pose_within_tolerance(self):
        self.resolve()
        self.buffer.position = current_pose(3.6, 4.2)
        self.assertTrue(self.verifier.is_reached())

    def test_rejects_pose_outside_tolerance(self):
        self.resolve()
        self.buffer.position = current_pose(3.8, 4.0)
        self.assertFalse(self.verifier.is_reached())

    def test_rejects_stale_transform(self):
        self.resolve()
        self.buffer.position = current_pose(stamp=97.0)
        self.assertFalse(self.verifier.is_reached())

    def test_rejects_future_dated_transform(self):
        self.resolve()
        self.buffer.position = current_pose(stamp=101.0)
        self.assertFalse(self.verifier.is_reached())

    def test_rejects_missing_tf(self):
        self.resolve()
        self.buffer.error = RuntimeError("TF not ready")
        self.assertFalse(self.verifier.is_reached())

    def test_uses_resolved_frame_not_guessed_map(self):
        self.resolve(pose=target_pose(frame="world"))
        self.assertTrue(self.verifier.is_reached())
        self.assertEqual(self.buffer.lookups, [("world", "base_link")])

    def test_rejects_negative_resolve_result(self):
        self.verifier.begin("wp3")
        self.client.finish(success=False)
        self.assertFalse(self.verifier.is_reached())

    def test_rejects_blank_pose_frame(self):
        self.resolve(pose=target_pose(frame=""))
        self.assertFalse(self.verifier.is_reached())

    def test_rejects_invalid_target_coordinate(self):
        self.resolve(pose=target_pose(x=float('nan')))
        self.assertFalse(self.verifier.is_reached())

    def test_rejects_invalid_robot_coordinate(self):
        self.resolve()
        self.buffer.position = current_pose(x=float('nan'))
        self.assertFalse(self.verifier.is_reached())

    def test_resolver_exception_not_confirmed(self):
        self.verifier.begin("wp3")
        self.client.futures[-1].finish(error=RuntimeError("resolver error"))
        self.assertFalse(self.verifier.is_reached())

    def test_reset_invalidates_old_async_result(self):
        self.assertTrue(self.verifier.begin("old"))
        old = self.client.futures[-1]
        self.assertTrue(self.verifier.begin("new"))
        old.finish(NS(success=True, pose=target_pose()))
        self.assertIsNone(self.verifier.target)
        self.client.finish()
        self.assertTrue(self.verifier.is_reached())

    def test_clear_invalidates_previous_target(self):
        self.resolve()
        self.verifier.clear()
        self.assertFalse(self.verifier.is_reached())

    def test_stale_async_after_clear_is_ignored(self):
        self.verifier.begin("wp3")
        self.verifier.clear()
        self.client.finish()
        self.assertFalse(self.verifier.is_reached())


class TestNavigationNoWaypointThreeDependency(unittest.TestCase):
    def test_start_uses_entrance_without_constructing_wp3_verifier(self):
        from test_interaction_procedure_activation import TestProcedureNode
        fixture = TestProcedureNode(methodName="test_all_start_services_exist")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.configure_navigation_follow()
        self.assertFalse(hasattr(fixture.node, 'waypoint_3_verifier'))
        accepted, _ = fixture.node.start_procedure('navigation_follow')
        self.assertTrue(accepted)
        self.assertEqual(fixture.nav.send_request.call_args.args[0], 'entrance')
