"""Cancelable vision Action goals; no dependency on a running ROS graph."""
import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class Goal:
    pass


class TestVisionCancel(unittest.TestCase):

    def setUp(self):
        self.client = Mock()
        self.client.wait_for_server.return_value = True
        action = ModuleType('rclpy.action')
        action.ActionClient = Mock(return_value=self.client)
        status = ModuleType('action_msgs.msg')
        status.GoalStatus = SimpleNamespace(STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6)
        vision_action = ModuleType('rosie_vision_interfaces.action')
        for name in ('FollowPerson', 'RegisterPerson', 'FindObject', 'ApproachRaisedHand'):
            setattr(vision_action, name, SimpleNamespace(Goal=Goal))
        vision_service = ModuleType('rosie_vision_interfaces.srv')
        for name in ('StopFollowing', 'CountPeople', 'CountObject'):
            setattr(vision_service, name, SimpleNamespace(Request=Goal))
        self.modules = patch.dict(sys.modules, {
            'rclpy': ModuleType('rclpy'),
            'rclpy.action': action,
            'action_msgs': ModuleType('action_msgs'),
            'action_msgs.msg': status,
            'rosie_vision_interfaces': ModuleType('rosie_vision_interfaces'),
            'rosie_vision_interfaces.action': vision_action,
            'rosie_vision_interfaces.srv': vision_service,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'vision_request.py'
        spec = importlib.util.spec_from_file_location('test_vision_cancel_local', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = Mock()
        self.say = Mock()
        self.requester = module.VisionRequester(self.node, self.say)
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future

    def accept(self):
        handle = Mock()
        handle.accepted = True
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def test_register_cancel_before_acceptance(self):
        self.assertTrue(self.requester.send_register_request('Alice'))
        self.assertTrue(self.requester.is_active())
        self.assertTrue(self.requester.cancel_current())
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.say.assert_not_called()
        self.result_future.set_result(SimpleNamespace(
            status=5, result=SimpleNamespace(code='canceled', message='stopped', success=False)
        ))
        self.say.assert_called_with('Registration was cancelled.')
        self.assertFalse(self.requester.is_active())

    def test_find_cancel_after_acceptance(self):
        self.assertTrue(self.requester.send_find_object_request('cup'))
        handle = self.accept()
        self.assertTrue(self.requester.cancel_current())
        handle.cancel_goal_async.assert_called_once()
        self.assertTrue(self.requester.is_active())
        self.result_future.set_result(SimpleNamespace(
            status=5, result=SimpleNamespace(code='canceled', message='stopped', success=False, found=False)
        ))
        self.say.assert_called_with('The object search was cancelled.')
        self.assertFalse(self.requester.is_active())

    def test_find_cancel_before_acceptance_skips_start_announcement(self):
        self.requester.send_find_object_request('cup')
        self.assertTrue(self.requester.cancel_current())
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.say.assert_not_called()

    def test_register_normal_acceptance_still_speaks(self):
        self.requester.send_register_request('Alice')
        self.accept()
        self.say.assert_called_with("Nice to meet you, Alice. I'll register you now.")

    def test_cancel_when_idle_returns_false(self):
        self.assertFalse(self.requester.cancel_current())
        self.assertFalse(self.requester.is_active())

    def test_count_service_is_not_misrepresented_as_cancelable(self):
        self.requester.count_pending = True
        self.assertTrue(self.requester.is_active())
        self.assertFalse(self.requester.cancel_current())

    def test_active_follow_routes_to_stop(self):
        self.requester.goal_pending = True
        self.assertTrue(self.requester.cancel_current())
        self.assertTrue(self.requester.stop_requested)

    def test_cancel_register_error_not_falsely_confirmed(self):
        self.requester.send_register_request('Alice')
        handle = self.accept()
        handle.cancel_goal_async.side_effect = RuntimeError('offline')
        self.assertFalse(self.requester.cancel_current())
        self.assertFalse(self.requester.register_cancel_requested)
        self.assertTrue(self.requester.is_active())

    def test_cancel_find_error_not_falsely_confirmed(self):
        self.requester.send_find_object_request('cup')
        handle = self.accept()
        handle.cancel_goal_async.side_effect = RuntimeError('offline')
        self.assertFalse(self.requester.cancel_current())
        self.assertFalse(self.requester.find_cancel_requested)
        self.assertTrue(self.requester.is_active())


if __name__ == '__main__':
    unittest.main()
