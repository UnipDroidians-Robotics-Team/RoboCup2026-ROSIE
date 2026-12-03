"""Restaurant test sequence and return geometry, no live ROS nodes or motion."""
import copy
from concurrent.futures import Future
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from restaurant_test import RestaurantTest, TestStopped, ActionFailed, initial_pose, options
from geometry_msgs.msg import TransformStamped
from rclpy.time import Time
from action_msgs.msg import GoalStatus


def transform():
    t = TransformStamped()
    t.transform.translation.x = 2.
    t.transform.translation.y = -3.
    t.transform.rotation.z = t.transform.rotation.w = 2**-.5
    return t


def harness():
    n = SimpleNamespace(args=options(['--clients', '3', '--order-seconds', '0']),
                        approach=object(), return_client=object(), active=None,
                        cancel_requested=False, stop_unconfirmed=False)
    n.get_logger = Mock()
    n.get_clock = Mock()
    n.get_clock().now.return_value = Time(seconds=100.)
    n.record = Mock()
    n.wait_server = Mock()
    n.check_stop = Mock()
    n.capture_start = lambda: initial_pose(transform(), 'map', 100.)
    n.spin = Mock()
    for name in ('run', 'simulate_order', 'cancel_active', 'run_goal'):
        setattr(n, name, getattr(RestaurantTest, name).__get__(n))
    return n


class RestaurantTestCases(unittest.TestCase):
    def test_unlimited_default_keeps_returning_until_canceled(self):
        n = harness()
        n.args.clients = options([]).clients
        self.assertEqual(n.args.clients, 0)
        calls = []
        def run_goal(client, *args, **kwargs):
            if len(calls) == 8:
                raise TestStopped()
            calls.append(client)
            return SimpleNamespace(selected_id=7, final_distance=1.6)
        n.run_goal = run_goal
        with self.assertRaises(TestStopped):
            n.run()
        self.assertEqual(calls, [n.approach, n.return_client]*4)
        events = [c.args[0] for c in n.record.call_args_list]
        self.assertEqual(events.count('returned_to_start'), 4)
        self.assertNotIn('test_completed', events)

    def test_idle_timeout_renews_wait_but_does_not_count_a_customer(self):
        n = harness()
        n.args.clients = 0
        idle = ActionFailed('ApproachRaisedHand', SimpleNamespace(status=6,
            result=SimpleNamespace(code='TIMEOUT', selected_id=-1, message='no gesture')))
        n.run_goal = Mock(side_effect=[idle, SimpleNamespace(selected_id=7, final_distance=1.6),
                                      SimpleNamespace(), TestStopped()])
        with self.assertRaises(TestStopped):
            n.run()
        waits = [c.kwargs['visit'] for c in n.record.call_args_list if c.args[0] == 'waiting_client']
        self.assertEqual(waits, [1, 1, 2])
        self.assertEqual(sum(c.args[0] == 'order_simulated' for c in n.record.call_args_list), 1)

    def test_timeout_after_target_selection_is_not_an_idle_retry(self):
        n = harness()
        n.args.clients = 0
        failure = ActionFailed('ApproachRaisedHand', SimpleNamespace(status=6,
            result=SimpleNamespace(code='TIMEOUT', selected_id=7, message='navigation timeout')))
        n.run_goal = Mock(side_effect=failure)
        with self.assertRaises(ActionFailed):
            n.run()
        self.assertEqual(n.run_goal.call_count, 1)

    def test_returns_after_each_order_including_last_using_same_initial_pose(self):
        n = harness()
        calls = []
        def run_goal(client, goal, name, seconds, **kwargs):
            calls.append((client, copy.deepcopy(goal)))
            return SimpleNamespace(selected_id=7+len(calls), final_distance=1.)
        n.run_goal = run_goal
        n.run()
        self.assertEqual([c[0] for c in calls], [n.approach, n.return_client]*3)
        for _, goal in calls[1::2]:
            self.assertEqual(goal.pose.pose, n.capture_start().pose)
            self.assertEqual(goal.pose.header.frame_id, 'map')
            self.assertEqual(goal.pose.header.stamp.sec, 100)
        events = [c.args[0] for c in n.record.call_args_list]
        self.assertEqual(events, ['test_started']+[
            'waiting_client','client_reached','order_simulated','return_started','returned_to_start']*3
            + ['test_completed'])

    def test_approach_failure_does_not_record_order_or_send_return(self):
        n = harness()
        n.run_goal = Mock(side_effect=RuntimeError('TARGET_LOST'))
        with self.assertRaisesRegex(RuntimeError, 'TARGET_LOST'):
            n.run()
        self.assertEqual(n.run_goal.call_count, 1)
        self.assertNotIn('order_simulated', [c.args[0] for c in n.record.call_args_list])

    def test_return_failure_prevents_next_client(self):
        n = harness()
        n.run_goal = Mock(side_effect=[SimpleNamespace(selected_id=7, final_distance=1.), RuntimeError('Nav2')])
        with self.assertRaisesRegex(RuntimeError, 'Nav2'):
            n.run()
        self.assertEqual(n.run_goal.call_count, 2)
        events = [c.args[0] for c in n.record.call_args_list]
        self.assertEqual(events.count('waiting_client'), 1)
        self.assertNotIn('test_completed', events)

    def test_cancel_during_order_never_sends_return(self):
        n = harness()
        n.run_goal = Mock(return_value=SimpleNamespace(selected_id=7, final_distance=1.))
        n.simulate_order = Mock(side_effect=TestStopped())
        with self.assertRaises(TestStopped):
            n.run()
        self.assertEqual(n.run_goal.call_count, 1)

    def test_pose_rejects_stale_invalid_quaternion_and_nonfinite(self):
        t = transform()
        t.header.stamp.sec = 90
        with self.assertRaises(ValueError):
            initial_pose(t, 'map', 100.)
        t = transform()
        t.transform.rotation.w = 10.
        with self.assertRaises(ValueError):
            initial_pose(t, 'map', 100.)
        t = transform()
        t.transform.translation.x = float('nan')
        with self.assertRaises(ValueError):
            initial_pose(t, 'map', 100.)

    def test_late_acceptance_is_canceled_and_terminal_result_is_awaited(self):
        n = harness()
        goal = Mock(accepted=True)
        acceptance = Future()
        acceptance.set_result(goal)
        terminal = SimpleNamespace(status=GoalStatus.STATUS_CANCELED, result=SimpleNamespace(code='CANCELED'))
        result = Future()
        goal.get_result_async.return_value = result
        cancel_response = Future()
        goal.cancel_goal_async.return_value = cancel_response
        n.active = dict(name='approach', acceptance=acceptance, handle=None, result=None)
        def wait(future, seconds, **kwargs):
            if future is cancel_response:
                result.set_result(terminal)
                return SimpleNamespace()
            return future.result()
        n.wait = wait
        self.assertTrue(n.cancel_active())
        goal.cancel_goal_async.assert_called_once()
        self.assertIsNone(n.active)

    def test_unknown_stop_is_not_reported_as_confirmed(self):
        n = harness()
        n.stop_unconfirmed = True
        self.assertFalse(n.cancel_active())

    def test_invalid_cli_parameters(self):
        for args in (['--clients','-1'], ['--order-seconds','nan'], ['--distance','0'], ['--return-timeout','0']):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                options(args)


if __name__ == '__main__':
    unittest.main()
