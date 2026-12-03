"""Hand selection and Nav2 cancellation with synthetic frames; no ROS nodes/motors."""
import importlib.util
import json
from concurrent.futures import Future
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from person import RaisedHandTrigger, hand_raised, PersonSelection


def person(tid=7, raised=True, side='left', **extra):
    shoulder, wrist = (5, 9) if side == 'left' else (6, 10)
    return dict(track_id=tid, tracking_state='stable', identity_state='uncertain',
                name=None, identified=False, bbox=dict(x1=0, y1=0, x2=100, y2=200),
                pose_status='matched', pose=dict(keypoints=[
                    dict(id=shoulder, valid=True, x=40., y=80., confidence=.9),
                    dict(id=wrist, valid=True, x=50., y=30. if raised else 120., confidence=.9)]),
                xyz=dict(x=0., y=0., z=3.), depth_status='valid', **extra)


def frame(t, *people):
    ns = round((100+t)*1e9)
    return dict(frame_id='camera', stamp=dict(sec=ns//10**9, nanosec=ns%10**9), persons=list(people))


class GestureTests(unittest.TestCase):
    def setUp(self):
        self.trigger = RaisedHandTrigger()

    def feed(self, t, *people):
        return self.trigger.observe(frame(t, *people), t, 100+t)

    def test_either_hand_and_weak_invalid_keypoints(self):
        for side in ('left', 'right'):
            self.assertTrue(hand_raised(person(side=side)))
        self.assertFalse(hand_raised(person(raised=False)))
        for changes in (dict(valid=False), dict(confidence=.4), dict(y=None),
                        dict(y=float('nan')), dict(y=75.)):
            p = person()
            p['pose']['keypoints'][1].update(changes)
            self.assertFalse(hand_raised(p))

    def test_hold_selects_once_without_face(self):
        for t in (0, .25, .5, .75):
            self.assertIsNone(self.feed(t, person()))
        self.assertEqual(self.feed(1., person()), 7)
        self.assertFalse(self.trigger.armed)
        self.assertIsNone(self.feed(2., person(8)))

    def test_two_people_reset_hold_even_if_one_just_started(self):
        self.feed(0., person())
        self.feed(.5, person())
        self.feed(.75, person(), person(8))
        self.assertEqual(self.trigger.state, 'ambiguous_gesture')
        for t in (1., 1.25, 1.5, 1.75):
            self.assertIsNone(self.feed(t, person()))
        self.assertEqual(self.feed(2., person()), 7)

    def test_dropped_and_unsampled_pose(self):
        self.feed(0., person())
        skipped = person()
        skipped.update(pose=None, pose_status='skipped')
        self.feed(.1, skipped)
        self.assertEqual(self.trigger.candidate, 7)
        self.feed(.5, person())
        bad = person()
        bad.update(pose=None, pose_status='unmatched')
        self.feed(.75, bad)
        self.assertIsNone(self.feed(1., person()))
        self.assertEqual(self.trigger.hits, 1)

    def test_slow_pose_or_missing_person_cannot_complete_hold(self):
        for interruption in ('gap', 'missing', 'lowered'):
            self.trigger.arm()
            self.feed(0., person())
            self.feed(.5, person())
            if interruption == 'missing':
                self.feed(.75)
            elif interruption == 'lowered':
                self.feed(.75, person(raised=False))
            self.assertIsNone(self.feed(1.2, person()))
            self.assertEqual(self.trigger.hits, 1)

    def test_stale_repeated_and_backwards_images(self):
        self.assertIsNone(self.trigger.observe(frame(0., person()), 0., 102.))
        self.assertEqual(self.trigger.state, 'stale_image')
        self.feed(1., person())
        self.trigger.observe(frame(1., person()), 1.4, 101.4)
        self.assertEqual(self.trigger.hits, 1)
        self.trigger.observe(frame(.9, person()), 1.5, 101.5)
        self.assertEqual(self.trigger.hits, 0)

    def test_bad_messages_duplicate_ids_and_unstable_body(self):
        for bad in (None, [], {}, dict(persons=[]), dict(stamp=dict(sec=True, nanosec=0))):
            self.assertIsNone(self.trigger.observe(bad, 1., 101.))
        self.feed(0., person(), person(raised=False))
        self.assertEqual(self.trigger.state, 'uncertain_track')
        p = person()
        p['tracking_state'] = 'uncertain'
        for t in (0., .5, 1.):
            self.assertIsNone(self.feed(t, p))

    def test_switching_candidates_does_not_transfer_confirmation(self):
        self.feed(0., person())
        self.feed(.5, person())
        self.assertIsNone(self.feed(1., person(8)))
        self.assertEqual(self.trigger.hits, 1)

    def test_body_id_ignores_face_pose_but_pauses_missing_or_uncertain_body(self):
        s = PersonSelection()
        s.select_raised_hand(7, frame(0., person()))
        for p in (person(raised=False), dict(person(), name='Someone', identified=True),
                  dict(person(), pose=None, pose_status='error')):
            s.observe(frame(.5, p))
            self.assertEqual(s.usable_id, 7)
        for people in ([], [person(8)], [person(), person()],
                       [dict(person(), tracking_state='uncertain')]):
            s.observe(frame(1., *people))
            self.assertEqual(s.selected_id, 7)
            self.assertEqual(s.usable_id, -1)
            s.observe(frame(1.1, person(raised=False)))
            self.assertEqual(s.usable_id, 7)

    def test_explicit_stop_rearm_and_parameter_validation(self):
        self.trigger.disarm()
        self.assertIsNone(self.feed(0., person()))
        self.trigger.arm()
        for t in (0., .25, .5, .75):
            self.feed(t, person())
        self.assertEqual(self.feed(1., person()), 7)
        for kwargs in (dict(hold_seconds=0), dict(confidence=2), dict(max_gap=float('nan'))):
            with self.assertRaises(ValueError):
                RaisedHandTrigger(**kwargs)


# Real message/action classes, but mocked transport: cannot reach any robot.
from follow_person_node import FollowPersonNode
from navigation import TargetNavigation
from geometry_msgs.msg import PoseStamped, PointStamped, TransformStamped
from rclpy.time import Time
from std_msgs.msg import String


def controller():
    node = Mock()
    node.declare_parameter.side_effect = lambda name, default: SimpleNamespace(value=default)
    node.get_parameter.return_value = SimpleNamespace(value=True)
    node.global_frame = 'map'
    node.tf_max_age = 3.
    node.get_clock().now.return_value = Time(seconds=100.)
    tf = TransformStamped()
    tf.transform.rotation.w = 1.
    node.tf_buffer.lookup_transform.return_value = tf
    with patch('navigation.ActionClient'):
        nav = TargetNavigation(node)
    return node, nav


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.node, self.nav = controller()
        self.nav.stop_on_target_loss = True
        self.pending = Future()
        self.nav.action.send_goal_async.return_value = self.pending
        self.nav.send(PoseStamped(), (2., 0., 0.))

    def accept(self):
        handle = Mock(accepted=True)
        handle.get_result_async.return_value = Future()
        self.pending.set_result(handle)
        return handle

    def test_lost_target_cancels_accepted_goal_and_clears_retry(self):
        handle = self.accept()
        self.nav.retry_reason = 'retry'
        self.nav.lose_target('missing')
        handle.cancel_goal_async.assert_called_once()
        self.assertIsNone(self.nav.last_sent_pose)
        self.assertFalse(self.nav.retry_reason)
        self.nav.hold_last_goal()
        self.assertEqual(self.nav.action.send_goal_async.call_count, 1)

    def test_lost_target_before_acceptance_cancels_late_acceptance(self):
        self.nav.lose_target('missing')
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.assertIsNone(self.nav.last_sent)

    def test_expired_observation_cancels_without_new_callback(self):
        handle = self.accept()
        point = PointStamped()
        point.header.stamp = Time(seconds=100.).to_msg()
        with patch('navigation.time.monotonic', return_value=1.):
            self.nav.update(point, point.header.stamp)
        with patch('navigation.time.monotonic', return_value=1.7):
            self.nav.tick()
        handle.cancel_goal_async.assert_called_once()

    def test_legacy_loss_behavior_preserved(self):
        self.nav.stop_on_target_loss = False
        handle = self.accept()
        self.nav.lose_target('missing')
        handle.cancel_goal_async.assert_not_called()
        self.assertIsNotNone(self.nav.last_sent_pose)


class FollowWiringTests(unittest.TestCase):
    def setUp(self):
        self.node, nav = controller()
        self.node.navigation = nav
        self.node.motion_actions = None
        self.node.approach_hand = False
        self.node.selection = PersonSelection()
        self.node.hand_trigger = RaisedHandTrigger()
        self.node.frame = None
        self.node.received = float('-inf')
        self.node.position_timeout = 1.
        self.node.position_done = self.node.camera_done = False
        self.node.allow_latest_tf = False
        self.node.eyes_timeout = .8
        self.node.marker_visible = False
        self.node.hand_status_time = float('-inf')
        for name in ('follow', 'observe', 'stop_following', 'arm_raised_hand', 'update_position'):
            setattr(self.node, name, getattr(FollowPersonNode, name).__get__(self.node))

    def feed(self, t, *people):
        self.node.get_clock().now.return_value = Time(seconds=100+t)
        with patch('follow_person_node.time.monotonic', return_value=t):
            self.node.observe(String(data=json.dumps(frame(t, *people))))

    def select(self):
        for t in (0., .25, .5, .75, 1.):
            self.feed(t, person())
        self.assertEqual(self.node.selection.usable_id, 7)
        self.assertTrue(self.node.navigation.stop_on_target_loss)

    def test_selection_reaches_nav2_without_face_and_ignores_new_gestures(self):
        self.select()
        self.feed(1.25, person(raised=False), person(8))
        with patch('follow_person_node.time.monotonic', return_value=1.25):
            self.node.update_position()
        self.assertEqual(self.node.selection.usable_id, 7)
        self.assertIsNotNone(self.node.navigation.point)
        self.assertEqual(self.node.navigation.point.point.z, 3.)
        self.feed(1.5, person(8))
        self.assertIsNone(self.node.navigation.point)
        self.assertEqual(self.node.selection.selected_id, 7)
        self.assertEqual(self.node.selection.usable_id, -1)

    def test_stop_does_not_reselect_until_explicit_rearm(self):
        self.select()
        self.node.stop_following(None, SimpleNamespace())
        for t in (1.25, 1.5, 1.75, 2., 2.25):
            self.feed(t, person(8))
        self.assertEqual(self.node.selection.selected_id, -1)
        self.node.arm_raised_hand(None, SimpleNamespace())
        for t in (2.5, 2.75, 3., 3.25, 3.5):
            self.feed(t, person(8))
        self.assertEqual(self.node.selection.usable_id, 8)

    def test_stale_invalid_and_bad_depth_stop_without_forgetting_id(self):
        self.select()
        self.node.get_clock().now.return_value = Time(seconds=105.)
        with patch('follow_person_node.time.monotonic', return_value=1.25):
            self.node.observe(String(data=json.dumps(frame(1., person()))))
        self.assertEqual(self.node.selection.usable_id, -1)
        self.node.observe(String(data='[]'))
        self.assertEqual(self.node.selection.selected_id, 7)
        self.feed(1.5, dict(person(), xyz=None))
        with patch('follow_person_node.time.monotonic', return_value=1.5):
            self.node.update_position()
        self.assertIsNone(self.node.navigation.point)
        self.assertEqual(self.node.selection.selected_id, 7)

    def test_manual_follow_disarms_gesture_and_keeps_legacy_policy(self):
        self.select()
        with patch('follow_person_node.time.monotonic', return_value=1.25):
            response = self.node.follow(SimpleNamespace(id=7, name=''), SimpleNamespace())
        self.assertTrue(response.success)
        self.assertFalse(self.node.hand_trigger.armed)
        self.assertFalse(self.node.navigation.stop_on_target_loss)
        self.assertEqual(self.node.selection.mode, 'id')


class LaunchTests(unittest.TestCase):
    def test_mode_enables_pose_and_nav_but_explicit_preview_disables_motion(self):
        from launch import LaunchContext
        from launch.actions import DeclareLaunchArgument
        from launch_ros.actions import Node
        from launch_ros.utilities import evaluate_parameters
        path = Path(__file__).resolve().parents[1] / 'launch/perception.launch.py'
        spec = importlib.util.spec_from_file_location('gesture_launch', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for overrides, pose, navigation, centering in (
            ({}, False, False, True),
            ({'follow_raised_hand': 'true'}, True, True, False),
            ({'approach_raised_hand': 'true'}, True, True, False),
            ({'follow_raised_hand': 'true', 'navigation': 'false', 'enable_pose': 'false'}, True, False, False),
            ({'enable_pose': 'true'}, True, False, True)):
            with self.subTest(overrides=overrides):
                context = LaunchContext()
                context.launch_configurations.update(overrides)
                params = []
                for action in module.generate_launch_description().entities:
                    if isinstance(action, DeclareLaunchArgument):
                        action.execute(context)
                    elif isinstance(action, Node):
                        # Evaluate launch wiring only. Never execute a Node/process.
                        params.extend(p for p in evaluate_parameters(context, action._Node__parameters)
                                      if isinstance(p, dict))
                follow = next(p for p in params if 'follow_raised_hand' in p)
                vision = next(p for p in params if 'enable_pose' in p)
                self.assertEqual(follow['navigation_enabled'], navigation)
                self.assertEqual(follow['centering_enabled'], centering)
                self.assertEqual(vision['enable_pose'], pose)


if __name__ == '__main__':
    unittest.main()
