"""Terminal PickObject callbacks used by Restaurant (no ROS hardware)."""

import unittest
from unittest.mock import Mock

import test_interaction_manipulation_pick as pick_module


class TestPickCallbacks(unittest.TestCase):
    setUp = pick_module.TestManipulationPick.setUp
    accept = pick_module.TestManipulationPick.accept
    finish = pick_module.TestManipulationPick.finish

    def test_callback_releases_requester_before_notifying_success(self):
        events = []
        self.requester.send_pick_request('bottle', on_finished=lambda outcome, result:
            events.append((outcome, result.holding, self.requester.is_active())))
        self.accept()
        self.say.assert_not_called()
        self.finish()
        self.assertEqual(events, [('succeeded', 'bottle', False)])
        self.assertEqual(self.requester.held_object_name, 'bottle')
        self.say.assert_not_called()

    def test_callback_is_not_sent_on_goal_acceptance(self):
        done = Mock()
        self.requester.send_pick_request('bottle', on_finished=done)
        self.accept()
        done.assert_not_called()

    def test_callback_goal_rejected_is_failure(self):
        done = Mock()
        self.requester.send_pick_request('bottle', on_finished=done)
        self.accept(accepted=False)
        done.assert_called_once_with('rejected', None)
        self.assertFalse(self.requester.is_active())
        self.say.assert_not_called()

    def test_callback_aborted_is_not_success(self):
        done = Mock()
        self.requester.send_pick_request('bottle', on_finished=done)
        self.accept()
        self.finish(status=6, success=True)
        self.assertEqual(done.call_args.args[0], 'failed')

    def test_callback_cancelled_only_after_terminal_result(self):
        done = Mock()
        self.requester.send_pick_request('bottle', on_finished=done)
        handle = self.accept()
        self.requester.cancel_pick()
        handle.cancel_goal_async.assert_called_once()
        done.assert_not_called()
        self.finish(success=False, status=5, holding='', code='canceled')
        self.assertEqual(done.call_args.args[0], 'cancelled')

    def test_callback_feedback_routes_once(self):
        seen = Mock()
        self.requester.send_pick_request('bottle', on_feedback=seen)
        self.accept()
        from types import SimpleNamespace
        fb = SimpleNamespace(stage='carrying', object_name='bottle')
        self.requester.handle_pick_feedback(SimpleNamespace(feedback=fb))
        seen.assert_called_once_with(fb)

    def test_callback_base_motion_can_be_safely_disabled(self):
        self.requester.send_pick_request('bottle', allow_base_motion=False)
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertIs(goal.allow_base_motion, False)

    def test_callback_wrong_feedback_does_not_corrupt_action(self):
        seen = Mock(side_effect=RuntimeError('test'))
        self.requester.send_pick_request('bottle', on_feedback=seen)
        self.accept()
        from types import SimpleNamespace
        self.requester.handle_pick_feedback(SimpleNamespace(
            feedback=SimpleNamespace(stage='grasping', object_name='bottle')))
        self.assertTrue(self.requester.is_active())

    def test_invalid_motion_parameter_rejects_request(self):
        self.assertFalse(self.requester.send_pick_request('bottle', allow_base_motion='false'))
        self.client.send_goal_async.assert_not_called()

    def test_callback_not_reused_after_next_pick(self):
        from concurrent.futures import Future
        done = Mock()
        self.requester.send_pick_request('bottle', on_finished=done)
        self.accept()
        self.finish()
        self.assertEqual(done.call_count, 1)
        self.client.send_goal_async.return_value = Future()
        self.requester.send_pick_request('apple')
        self.assertEqual(done.call_count, 1)

    def test_callback_accepted_goal_without_result_future_keeps_busy(self):
        done = Mock()
        self.requester.send_pick_request('bottle', on_finished=done)
        handle = Mock()
        handle.accepted = True
        handle.get_result_async.side_effect = RuntimeError('test')
        self.goal_future.set_result(handle)
        self.assertTrue(self.requester.is_active())
        handle.cancel_goal_async.assert_called_once()
        done.assert_not_called()


if __name__ == '__main__':
    unittest.main()
