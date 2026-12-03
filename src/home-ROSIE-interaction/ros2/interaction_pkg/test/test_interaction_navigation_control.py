"""Navigation state, cancel, and spoken outcomes without ROS 2."""
import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class Goal:
    pass


class TestNavigationControl(unittest.TestCase):

    def setUp(self):
        self.client = Mock()
        self.client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        action = ModuleType('rclpy.action')
        action.ActionClient = Mock(return_value=self.client)
        status = ModuleType('action_msgs.msg')
        status.GoalStatus = SimpleNamespace(STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6)
        interfaces = ModuleType('rosie_map_interfaces.action')
        interfaces.NavigateToLocation = SimpleNamespace(Goal=Goal)
        modules = {
            'rclpy': ModuleType('rclpy'),
            'rclpy.action': action,
            'action_msgs': ModuleType('action_msgs'),
            'action_msgs.msg': status,
            'rosie_map_interfaces': ModuleType('rosie_map_interfaces'),
            'rosie_map_interfaces.action': interfaces,
        }
        self.modules = patch.dict(sys.modules, modules)
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'navigation_request.py'
        spec = importlib.util.spec_from_file_location('test_navigation_local', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.say = Mock()
        self.requester = module.NavigationRequester(Mock(), self.say)

    def accept(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, success=True, status=4, canonical_name='kitchen'):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(success=success, canonical_name=canonical_name, message='completed')
        ))

    def test_documented_endpoint_and_fields(self):
        self.assertTrue(self.requester.send_request(' kitchen '))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.query, 'kitchen')
        self.assertEqual(goal.timeout_seconds, 0.0)
        self.assertTrue(self.requester.is_active())
        self.say.assert_not_called()

    def test_invalid_destination(self):
        self.assertFalse(self.requester.send_request('  '))
        self.client.send_goal_async.assert_not_called()

    def test_server_unavailable(self):
        self.client.wait_for_server.return_value = False
        self.assertFalse(self.requester.send_request('kitchen'))
        self.assertFalse(self.requester.is_active())

    def test_duplicate_navigation_blocked_while_goal_pending(self):
        self.assertTrue(self.requester.send_request('kitchen'))
        self.assertFalse(self.requester.send_request('bedroom'))
        self.client.send_goal_async.assert_called_once()

    def test_accepted_goal_then_result_speaks_correctly(self):
        self.requester.send_request('kitchen')
        self.accept()
        self.say.assert_called_once_with("I'll go to the kitchen.")
        self.finish()
        self.say.assert_called_with("I've arrived at the kitchen.")
        self.assertFalse(self.requester.is_active())

    def test_failed_navigation_does_not_claim_arrival(self):
        self.requester.send_request('kitchen')
        self.accept()
        self.finish(False, 6)
        self.assertIn("couldn't reach", self.say.call_args.args[0])
        self.assertFalse(self.requester.is_active())

    def test_procedure_owns_navigation_announcements_without_losing_result(self):
        completed = Mock()
        self.requester.send_request('entrance', on_finished=completed, announce=False)
        self.accept()
        self.finish(canonical_name='entrance')
        completed.assert_called_once_with(True)
        self.say.assert_not_called()
        # A later standalone request retains its normal voice feedback.
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        self.requester.send_request('kitchen')
        self.accept()
        self.say.assert_called_once_with("I'll go to the kitchen.")
        self.finish()
        self.assertFalse(self.requester.is_active())

    def test_goal_rejected_clears_busy_state(self):
        self.requester.send_request('kitchen')
        self.accept(False)
        self.assertFalse(self.requester.is_active())
        self.assertIn("couldn't start", self.say.call_args.args[0])

    def test_cancel_before_goal_acceptance(self):
        self.requester.send_request('kitchen')
        self.assertTrue(self.requester.cancel_current())
        handle = self.accept()
        self.assertTrue(handle.cancel_goal_async.called)
        self.assertNotIn("I'll go", ' '.join(c.args[0] for c in self.say.call_args_list))

    def test_cancel_after_acceptance(self):
        self.requester.send_request('kitchen')
        handle = self.accept()
        self.assertTrue(self.requester.cancel_current())
        handle.cancel_goal_async.assert_called_once()
        # A cancel request is NOT proof the robot has stopped.
        self.assertNotIn("stopped", ' '.join(c.args[0] for c in self.say.call_args_list))
        self.finish(False, 5)
        self.say.assert_called_with("I've stopped navigating.")
        self.assertFalse(self.requester.is_active())

    def test_cancel_does_not_claim_success_if_server_finishes_normally(self):
        self.requester.send_request('kitchen')
        self.accept()
        self.requester.cancel_current()
        self.finish()
        self.say.assert_called_with("I've arrived at the kitchen.")

    def test_result_callback_waits_for_final_success(self):
        callback = Mock()
        self.requester.send_request('kitchen', on_finished=callback)
        self.accept()
        callback.assert_not_called()
        self.finish()
        callback.assert_called_once_with(True)

    def test_result_callback_reports_failure_and_cancel(self):
        callback = Mock()
        self.requester.send_request('kitchen', on_finished=callback)
        self.accept()
        self.finish(False, 5)
        callback.assert_called_once_with(False)

    def test_result_callback_on_goal_rejection(self):
        callback = Mock()
        self.requester.send_request('kitchen', on_finished=callback)
        self.accept(False)
        callback.assert_called_once_with(False)

    def test_result_callback_on_exception_preserves_lock(self):
        callback = Mock()
        self.requester.send_request('kitchen', on_finished=callback)
        handle = self.accept()
        self.result_future.set_exception(RuntimeError('broken'))
        callback.assert_not_called()
        self.assertTrue(self.requester.is_active())
        self.assertTrue(self.requester.result_unconfirmed)
        self.assertIs(self.requester.goal_handle, handle)
        handle.cancel_goal_async.assert_called_once()

    def test_cancel_no_goal(self):
        self.assertFalse(self.requester.cancel_current())

    def test_request_exception_clears_state(self):
        self.client.send_goal_async.side_effect = RuntimeError('failed')
        self.assertFalse(self.requester.send_request('kitchen'))
        self.assertFalse(self.requester.is_active())

    def test_response_exception_clears_state(self):
        self.requester.send_request('kitchen')
        self.goal_future.set_exception(RuntimeError('broken'))
        self.assertFalse(self.requester.is_active())
        self.assertIn("couldn't start", self.say.call_args.args[0])

    def test_result_exception_keeps_goal_locked(self):
        self.requester.send_request('kitchen')
        handle = self.accept()
        self.result_future.set_exception(RuntimeError('broken'))
        self.assertTrue(self.requester.is_active())
        self.assertIs(self.requester.goal_handle, handle)
        self.assertIn("couldn't confirm", self.say.call_args.args[0])
        self.assertFalse(self.requester.send_request('bedroom'))
        self.client.send_goal_async.assert_called_once()

    def test_accepted_goal_result_request_failure_does_not_unlock(self):
        callback = Mock()
        self.requester.send_request('kitchen', on_finished=callback)
        handle = Mock(accepted=True)
        handle.get_result_async.side_effect = RuntimeError('monitor unavailable')
        self.goal_future.set_result(handle)
        self.assertTrue(self.requester.is_active())
        self.assertIs(self.requester.goal_handle, handle)
        self.assertTrue(self.requester.result_unconfirmed)
        handle.cancel_goal_async.assert_called_once()
        callback.assert_not_called()
        self.assertFalse(self.requester.send_request('bedroom'))

    def test_accepted_goal_result_callback_registration_failure_remains_locked(self):
        callback = Mock()
        self.requester.send_request('kitchen', on_finished=callback)
        handle = Mock(accepted=True)
        bad_future = Mock()
        bad_future.add_done_callback.side_effect = RuntimeError('no callback')
        handle.get_result_async.return_value = bad_future
        self.goal_future.set_result(handle)
        self.assertTrue(self.requester.is_active())
        self.assertTrue(self.requester.result_unconfirmed)
        handle.cancel_goal_async.assert_called_once()
        callback.assert_not_called()

    def test_cancel_rejected_after_monitor_loss_does_not_unlock(self):
        self.requester.send_request('kitchen')
        handle = Mock(accepted=True)
        handle.get_result_async.side_effect = RuntimeError('offline')
        cancel_future = Future()
        handle.cancel_goal_async.return_value = cancel_future
        self.goal_future.set_result(handle)
        cancel_future.set_result(SimpleNamespace(goals_canceling=[]))
        self.assertTrue(self.requester.is_active())
        self.assertTrue(self.requester.result_unconfirmed)
        self.assertFalse(self.requester.cancel_requested)

    def test_callback_rejected_cancel_does_not_claim_stopped(self):
        self.requester.send_request('kitchen')
        handle = self.accept()
        cancel_future = Future()
        handle.cancel_goal_async.return_value = cancel_future
        self.assertTrue(self.requester.cancel_current())
        cancel_future.set_result(SimpleNamespace(goals_canceling=[]))
        self.assertFalse(self.requester.cancel_requested)
        self.assertIn("couldn't cancel", self.say.call_args.args[0])
        self.assertTrue(self.requester.is_active())


if __name__ == '__main__':
    unittest.main()
