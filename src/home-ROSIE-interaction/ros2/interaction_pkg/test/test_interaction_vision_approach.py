"""Check the controlled raised-hand approach without a ROS 2 server."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class FakeGoal:
    pass


class TestVisionApproach(unittest.TestCase):

    def setUp(self):
        rclpy = ModuleType("rclpy")
        actions = ModuleType("rclpy.action")
        action_msgs = ModuleType("action_msgs")
        statuses = ModuleType("action_msgs.msg")
        interfaces = ModuleType("rosie_vision_interfaces")
        vision_actions = ModuleType("rosie_vision_interfaces.action")
        vision_services = ModuleType("rosie_vision_interfaces.srv")

        statuses.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        vision_actions.ApproachRaisedHand = SimpleNamespace(Goal=FakeGoal)
        self.action_client = Mock()
        self.action_client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.action_client.send_goal_async.return_value = self.goal_future
        actions.ActionClient = Mock(return_value=self.action_client)

        self.modules = patch.dict(sys.modules, {
            "rclpy": rclpy,
            "rclpy.action": actions,
            "action_msgs": action_msgs,
            "action_msgs.msg": statuses,
            "rosie_vision_interfaces": interfaces,
            "rosie_vision_interfaces.action": vision_actions,
            "rosie_vision_interfaces.srv": vision_services,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)

        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        spec = importlib.util.spec_from_file_location("test_vision_approach_module", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.module = module
        self.node = Mock()
        self.say = Mock()
        self.vision = module.VisionRequester(self.node, self.say)

    def accept_goal(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, status=4, success=True, selected_id=4, code="ok"):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(success=success, code=code,
                                   message="finished", selected_id=selected_id,
                                   final_distance=1.0)
        ))

    def test_restaurant_callback_receives_real_succeeded_result(self):
        feedback = Mock()
        finished = Mock()
        self.assertTrue(self.vision.send_approach_request(
            on_feedback=feedback, on_finished=finished))
        self.accept_goal()
        self.vision.handle_approach_feedback(SimpleNamespace(
            feedback=SimpleNamespace(state="approaching", selected_id=4,
                                     distance=1.5, elapsed_seconds=3.0, message="")
        ))
        feedback.assert_called_once_with(4)
        finished.assert_not_called()
        self.finish(status=4, success=True, selected_id=4)
        finished.assert_called_once_with(True, 4, False)
        self.assertNotIn("Hello! How can I help you?",
                         [x.args[0] for x in self.say.call_args_list])

    def test_callback_observes_vision_idle_after_terminal_result(self):
        observed_busy = []
        self.vision.send_approach_request(
            on_finished=lambda success, selected_id, stopped: observed_busy.append(
                self.vision.is_active()
            )
        )
        self.accept_goal()
        self.finish(status=4, success=True, selected_id=3)
        self.assertEqual(observed_busy, [False])

    def test_callback_rejected_goal_is_terminal_failure(self):
        finished = Mock()
        self.vision.send_approach_request(on_finished=finished)
        self.accept_goal(False)
        finished.assert_called_once_with(False, -1, False)
        self.assertFalse(self.vision.is_active())

    def test_callback_aborted_goal_is_failure_even_with_success_flag(self):
        finished = Mock()
        self.vision.send_approach_request(on_finished=finished)
        self.accept_goal()
        self.finish(status=6, success=True, selected_id=4)
        finished.assert_called_once_with(False, 4, False)

    def test_callback_cancel_is_only_notified_after_terminal_result(self):
        finished = Mock()
        self.vision.send_approach_request(on_finished=finished)
        handle = self.accept_goal()
        cancel = Future()
        handle.cancel_goal_async.return_value = cancel
        self.assertTrue(self.vision.cancel_approach())
        cancel.set_result(SimpleNamespace(goals_canceling=[1]))
        finished.assert_not_called()
        self.finish(status=5, success=False, selected_id=4)
        finished.assert_called_once_with(False, 4, True)

    def test_accepted_goal_without_result_future_does_not_release_competition_lock(self):
        finished = Mock()
        self.vision.send_approach_request(on_finished=finished)
        handle = Mock()
        handle.accepted = True
        handle.get_result_async.side_effect = RuntimeError("offline")
        self.goal_future.set_result(handle)
        self.assertTrue(self.vision.is_active())
        finished.assert_not_called()
        handle.cancel_goal_async.assert_called_once()

    def test_no_passive_detection_at_startup(self):
        self.action_client.send_goal_async.assert_not_called()
        self.say.assert_not_called()

    def test_action_endpoint_and_goal_fields(self):
        self.assertEqual(
            self.module.ApproachRaisedHand.Goal, FakeGoal
        )
        self.assertTrue(self.vision.send_approach_request())
        action_clients = self.module.ActionClient
        self.assertEqual(action_clients.call_args.args[2], "/rosie/vision/approach_raised_hand")
        goal = self.action_client.send_goal_async.call_args.args[0]
        self.assertEqual((goal.timeout_seconds, goal.target_loss_timeout,
                          goal.distance, goal.tolerance), (120.0, 5.0, 1.0, 0.2))
        self.say.assert_not_called()

    def test_announces_start_only_after_goal_accepted(self):
        self.vision.send_approach_request()
        self.say.assert_not_called()
        self.accept_goal()
        self.say.assert_called_once_with("I'll look for someone calling me.")

    def test_rejected_goal_never_announces_start(self):
        self.vision.send_approach_request()
        self.accept_goal(False)
        self.assertFalse(self.vision._approach_is_active())
        self.say.assert_called_once_with("Sorry, I couldn't start looking for someone calling me.")

    def test_success_only_after_succeeded_status_and_flag(self):
        self.vision.send_approach_request()
        self.accept_goal()
        self.finish()
        self.assertEqual(self.say.call_args.args[0], "Hello! How can I help you?")
        self.assertFalse(self.vision._approach_is_active())

    def test_success_flag_without_succeeded_status_is_not_enough(self):
        self.vision.send_approach_request()
        self.accept_goal()
        self.finish(status=6, success=True, selected_id=3)
        self.assertNotIn("Hello! How can I help you?", [x.args[0] for x in self.say.call_args_list])

    def test_no_gesture_found(self):
        self.vision.send_approach_request()
        self.accept_goal()
        self.finish(status=6, success=False, selected_id=-1, code="timeout")
        self.say.assert_called_with("I couldn't find anyone calling me.")

    def test_person_found_but_not_reached(self):
        self.vision.send_approach_request()
        self.accept_goal()
        self.finish(status=6, success=False, selected_id=3, code="navigation_error")
        self.say.assert_called_with("Sorry, I couldn't reach the person calling me.")

    def test_feedback_announces_person_only_once(self):
        self.vision.send_approach_request()
        self.accept_goal()
        for selected_id in (-1, 3, 3, 5):
            self.vision.handle_approach_feedback(SimpleNamespace(
                feedback=SimpleNamespace(state="approaching", selected_id=selected_id,
                                         distance=1.5, elapsed_seconds=3.0, message="")
            ))
        said = [x.args[0] for x in self.say.call_args_list]
        self.assertEqual(said.count("I see someone waving. I'll approach them."), 1)

    def test_cancel_when_no_approach(self):
        self.assertFalse(self.vision.cancel_approach())

    def test_cancel_after_accept_waits_for_result(self):
        self.vision.send_approach_request()
        handle = self.accept_goal()
        cancellation = Future()
        handle.cancel_goal_async.return_value = cancellation
        self.assertTrue(self.vision.cancel_approach())
        self.assertTrue(self.vision.cancel_approach())
        handle.cancel_goal_async.assert_called_once()
        cancellation.set_result(SimpleNamespace(goals_canceling=[1]))
        self.assertNotIn("I stopped looking for someone calling me.", [x.args[0] for x in self.say.call_args_list])
        self.finish(status=5, success=False)
        self.say.assert_called_with("I stopped looking for someone calling me.")

    def test_cancel_before_goal_accepted(self):
        self.vision.send_approach_request()
        self.assertTrue(self.vision.cancel_approach())
        handle = self.accept_goal()
        self.assertNotIn("I'll look for someone calling me.", [x.args[0] for x in self.say.call_args_list])
        handle.cancel_goal_async.assert_called_once()

    def test_busy_prevents_simultaneous_vision(self):
        self.assertTrue(self.vision.send_approach_request())
        self.assertFalse(self.vision.send_approach_request())
        self.vision.follow_client = Mock()
        self.vision.register_client = Mock()
        self.vision.find_client = Mock()
        self.vision.count_people_client = Mock()
        self.vision.count_object_client = Mock()
        self.assertFalse(self.vision.send_follow_request(""))
        self.assertFalse(self.vision.send_register_request("Alice"))
        self.assertFalse(self.vision.send_find_object_request("bottle"))
        self.assertFalse(self.vision.send_count_people_request())
        self.assertFalse(self.vision.send_count_object_request("bottle"))
        self.assertEqual(self.action_client.send_goal_async.call_count, 1)

    def test_other_vision_busy_prevents_approach(self):
        for attr in ("goal_pending", "register_pending", "find_pending", "count_pending"):
            with self.subTest(attr=attr):
                setattr(self.vision, attr, True)
                self.assertFalse(self.vision.send_approach_request())
                setattr(self.vision, attr, False)
        self.action_client.send_goal_async.assert_not_called()

    def test_server_unavailable(self):
        self.action_client.wait_for_server.return_value = False
        self.assertFalse(self.vision.send_approach_request())
        self.action_client.send_goal_async.assert_not_called()

    def test_send_exception_resets_state(self):
        self.action_client.send_goal_async.side_effect = RuntimeError("offline")
        self.assertFalse(self.vision.send_approach_request())
        self.assertFalse(self.vision._approach_is_active())

    def test_result_exception_resets_state(self):
        self.vision.send_approach_request()
        self.accept_goal()
        self.result_future.set_exception(RuntimeError("offline"))
        self.assertFalse(self.vision._approach_is_active())
        self.say.assert_called_with("Sorry, I couldn't confirm the approach result.")

    def test_missing_interface_does_not_break_startup(self):
        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        with patch.dict(sys.modules, {"rosie_vision_interfaces.action": None}):
            spec = importlib.util.spec_from_file_location("test_missing_approach", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            requester = module.VisionRequester(self.node, self.say)
            self.assertIsNone(requester.approach_client)
            self.assertFalse(requester.send_approach_request())

    def test_can_start_again_after_result(self):
        self.vision.send_approach_request()
        self.accept_goal()
        self.finish()
        new_future = Future()
        self.action_client.send_goal_async.return_value = new_future
        self.assertTrue(self.vision.send_approach_request())
        self.assertTrue(self.vision.approach_pending)


if __name__ == "__main__":
    unittest.main()
