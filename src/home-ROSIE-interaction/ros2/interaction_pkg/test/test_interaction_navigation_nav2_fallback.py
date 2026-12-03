"""Safe compatibility with Navigation's ResolveLocation and Nav2 servers.

All clients and futures are mocks; no ROS graph or robot is contacted.
"""
import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class TestNav2Fallback(unittest.TestCase):
    def setUp(self):
        self.custom_client = Mock()
        self.custom_client.wait_for_server.return_value = False
        self.nav2_client = Mock()
        self.nav2_client.wait_for_server.return_value = True
        self.goals = []
        self.goal_future = Future()
        self.nav2_client.send_goal_async.side_effect = self._send_goal
        self.resolve_client = Mock()
        self.resolve_client.wait_for_service.return_value = True
        self.resolve_future = Future()
        self.resolve_client.call_async.return_value = self.resolve_future

        class ResolveLocation:
            class Request:
                pass

        class NavigateToPose:
            class Goal:
                pass

        class NavigateToLocation:
            class Goal:
                pass

        action = ModuleType('rclpy.action')
        action.ActionClient = Mock(side_effect=[self.custom_client, self.nav2_client])
        status = ModuleType('action_msgs.msg')
        status.GoalStatus = SimpleNamespace(STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6)
        map_action = ModuleType('rosie_map_interfaces.action')
        map_action.NavigateToLocation = NavigateToLocation
        map_srv = ModuleType('rosie_map_interfaces.srv')
        map_srv.ResolveLocation = ResolveLocation
        nav_action = ModuleType('nav2_msgs.action')
        nav_action.NavigateToPose = NavigateToPose
        self.modules = patch.dict(sys.modules, {
            'rclpy': ModuleType('rclpy'), 'rclpy.action': action,
            'action_msgs': ModuleType('action_msgs'), 'action_msgs.msg': status,
            'rosie_map_interfaces': ModuleType('rosie_map_interfaces'),
            'rosie_map_interfaces.action': map_action,
            'rosie_map_interfaces.srv': map_srv,
            'nav2_msgs': ModuleType('nav2_msgs'), 'nav2_msgs.action': nav_action,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        file = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'navigation_request.py'
        spec = importlib.util.spec_from_file_location('rosie_nav2_fallback_test', file)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.node = Mock()
        self.node.create_client.return_value = self.resolve_client
        self.say = Mock()
        self.nav = mod.NavigationRequester(self.node, self.say)

    def _send_goal(self, goal, **kwargs):
        self.goals.append(goal)
        return self.goal_future

    def resolve(self, success=True, name='kitchen'):
        self.resolve_future.set_result(SimpleNamespace(
            success=success, canonical_name=name,
            message='not found' if not success else 'ok',
            pose=SimpleNamespace(header=SimpleNamespace(frame_id='map'))))

    def accept(self, accepted=True):
        handle = Mock(accepted=accepted)
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, status=4, error_code=0):
        self.result_future.set_result(SimpleNamespace(
            status=status, result=SimpleNamespace(error_code=error_code)))

    def test_fallback_resolve_then_nav2_result(self):
        complete = Mock()
        self.assertTrue(self.nav.send_request(' kitchen ', on_finished=complete))
        self.assertTrue(self.nav.is_active())
        self.assertEqual(self.resolve_client.call_async.call_args.args[0].query, 'kitchen')
        self.nav2_client.send_goal_async.assert_not_called()
        self.resolve()
        self.assertEqual(len(self.goals), 1)
        self.assertEqual(self.goals[0].pose.header.frame_id, 'map')
        self.accept()
        self.say.assert_called_once_with("I'll go to the kitchen.")
        self.finish()
        complete.assert_called_once_with(True)
        self.say.assert_called_with("I've arrived at the kitchen.")
        self.assertFalse(self.nav.is_active())

    def test_resolve_failure_never_sends_goal(self):
        done = Mock()
        self.nav.send_request('nowhere', on_finished=done)
        self.resolve(success=False)
        self.nav2_client.send_goal_async.assert_not_called()
        done.assert_called_once_with(False)
        self.assertFalse(self.nav.is_active())

    def test_missing_nav2_does_not_send_any_goal(self):
        self.nav2_client.wait_for_server.return_value = False
        self.assertFalse(self.nav.send_request('kitchen'))
        self.resolve_client.call_async.assert_not_called()
        self.nav2_client.send_goal_async.assert_not_called()
        self.assertFalse(self.nav.is_active())

    def test_cancel_during_resolution_prevents_late_goal(self):
        done = Mock()
        self.nav.send_request('kitchen', on_finished=done)
        self.assertTrue(self.nav.cancel_current())
        done.assert_called_once_with(False)
        self.assertFalse(self.nav.is_active())
        self.resolve()
        self.nav2_client.send_goal_async.assert_not_called()
        self.assertNotIn('stopped', ' '.join(str(c) for c in self.say.call_args_list))

    def test_cancel_during_goal_pending_waits_for_terminal_result(self):
        self.nav.send_request('kitchen')
        self.resolve()
        self.assertTrue(self.nav.cancel_current())
        self.assertTrue(self.nav.is_active())
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.finish(status=5)
        self.say.assert_called_with("I've stopped navigating.")
        self.assertFalse(self.nav.is_active())

    def test_result_monitor_failure_preserves_lock(self):
        done = Mock()
        self.nav.send_request('kitchen', on_finished=done)
        self.resolve()
        handle = Mock(accepted=True)
        handle.get_result_async.side_effect = RuntimeError('offline')
        self.goal_future.set_result(handle)
        self.assertTrue(self.nav.is_active())
        self.assertTrue(self.nav.result_unconfirmed)
        self.assertFalse(self.nav.send_request('bedroom'))
        handle.cancel_goal_async.assert_called_once()
        done.assert_not_called()

    def test_nav2_error_code_blocks_false_arrival(self):
        self.nav.send_request('kitchen')
        self.resolve()
        self.accept()
        self.finish(status=4, error_code=9001)
        self.say.assert_called_with("Sorry, I couldn't reach the destination.")


if __name__ == '__main__':
    unittest.main()
