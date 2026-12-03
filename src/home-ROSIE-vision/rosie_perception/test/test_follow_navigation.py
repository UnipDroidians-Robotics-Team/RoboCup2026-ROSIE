"""Following keeps driving through short gaps and moves one long Nav2 action."""
from concurrent.futures import Future
import unittest
from unittest.mock import Mock, patch

from geometry_msgs.msg import PointStamped
from rclpy.clock import ClockType
from rclpy.time import Time

from test_raised_hand import controller


class ContinuousFollowNavigationTests(unittest.TestCase):
    def setUp(self):
        self.node, self.nav = controller()
        self.nav.goal_update_pub = Mock()
        # A real node clock is ROS time, like the TF and image stamps.
        self.node.get_clock().now.return_value = Time(seconds=100., clock_type=ClockType.ROS_TIME)
        self.goals, self.futures = [], []

        def send(goal):
            self.goals.append(goal)
            self.futures.append(Future())
            return self.futures[-1]
        self.nav.action.send_goal_async.side_effect = send

    def observe(self, x, t):
        point = PointStamped()
        point.header.frame_id = 'map'
        point.header.stamp = Time(seconds=100.).to_msg()
        point.point.x = x
        with patch('navigation.time.monotonic', return_value=t):
            self.nav.update(point, point.header.stamp)
            self.nav.tick()

    def accept_last(self):
        handle = Mock(accepted=True)
        handle.get_result_async.return_value = Future()
        self.futures[-1].set_result(handle)
        return handle

    def start(self, bt):
        self.nav.follow_bt = bt
        self.nav.reset(tracking=True, continuous=True)
        self.nav.stop_on_target_loss = False
        self.observe(4., 1.)
        self.assertEqual(len(self.goals), 1)
        return self.accept_last()

    def test_follow_bt_moves_the_running_action_by_topic(self):
        self.start('/nuc/behaviors/follow_person.xml')
        self.assertEqual(self.goals[0].behavior_tree, '/nuc/behaviors/follow_person.xml')
        self.assertAlmostEqual(self.goals[0].pose.pose.position.x, 3.)  # 1 m standoff (test default).
        self.observe(5., 1.5)
        self.assertEqual(len(self.goals), 1, 'No new Nav2 goal while the follow action runs')
        update = self.nav.goal_update_pub.publish.call_args.args[0]
        self.assertAlmostEqual(update.pose.position.x, 3.5)  # Smoothed target 4.5, minus 1 m.
        self.assertEqual(update.header.frame_id, 'map')
        self.assertEqual(Time.from_msg(update.header.stamp).nanoseconds, Time(seconds=100.).nanoseconds)

    def test_without_the_bt_updates_still_preempt_with_new_goals(self):
        self.start('')
        self.assertEqual(self.goals[0].behavior_tree, '')
        self.observe(5., 1.5)
        self.assertEqual(len(self.goals), 2)
        self.nav.goal_update_pub.publish.assert_not_called()

    def test_short_loss_keeps_driving_to_the_last_goal_then_moves_it(self):
        handle = self.start('/nuc/behaviors/follow_person.xml')
        self.nav.lose_target('depth_jump')
        with patch('navigation.time.monotonic', return_value=2.):
            self.nav.tick()
        handle.cancel_goal_async.assert_not_called()
        self.assertEqual(len(self.goals), 1)
        self.assertIsNotNone(self.nav.last_sent_pose)
        # The person reappears further ahead: the same action is moved, not restarted.
        self.observe(6., 2.5)
        self.assertEqual(len(self.goals), 1)
        self.assertAlmostEqual(self.nav.goal_update_pub.publish.call_args.args[0].pose.position.x, 5.)

    def test_finished_follow_action_falls_back_to_a_new_goal(self):
        handle = self.start('/nuc/behaviors/follow_person.xml')
        self.nav.handles.clear()  # Nav2 ended the action (e.g. aborted).
        self.observe(6., 1.5)
        self.assertEqual(len(self.goals), 2)
        handle.cancel_goal_async.assert_not_called()

    def test_gesture_and_approach_sessions_still_cancel_on_loss(self):
        self.nav.follow_bt = '/nuc/behaviors/follow_person.xml'
        self.nav.reset(tracking=True)  # Not continuous.
        self.nav.stop_on_target_loss = True
        self.observe(4., 1.)
        self.assertEqual(self.goals[0].behavior_tree, '')
        handle = self.accept_last()
        self.nav.lose_target('missing')
        handle.cancel_goal_async.assert_called_once()


    def test_wrong_bt_path_falls_back_to_default_after_two_failures(self):
        self.start('/wrong/path.xml')
        for expected_bt in ('/wrong/path.xml', '/wrong/path.xml', ''):
            self.assertEqual(self.goals[-1].behavior_tree, expected_bt)
            self.nav.handles.clear()
            self.nav.failed('Nav2 terminou sem concluir o destino (status 6)')
            self.nav.retry_at = 0.  # Skip the retry wait in the test.
            self.nav.last_sent = None
            self.observe(4., 10. + len(self.goals))
            if expected_bt:
                self.accept_last()
        self.assertTrue(self.nav.bt_disabled)
        self.node.get_logger().error.assert_called_once()
        self.nav.reset(tracking=True, continuous=True)
        self.assertFalse(self.nav.bt_disabled, 'A new session tries the follow BT again')


if __name__ == '__main__':
    unittest.main()
