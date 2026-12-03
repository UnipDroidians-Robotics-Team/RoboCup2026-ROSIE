"""PickObject integration tests without ROS 2 or a real robot."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao, processar_texto


class FakePickGoal:
    pass


class TestManipulationPick(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        action_module.ActionClient = Mock()
        status_module = ModuleType("action_msgs.msg")
        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        manipulation_actions = ModuleType("rosie_manipulation_interfaces.action")
        manipulation_actions.PickObject = SimpleNamespace(Goal=FakePickGoal)

        self.client = Mock()
        self.client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        action_module.ActionClient.return_value = self.client

        self.modules = patch.dict(sys.modules, {
            "rclpy": ModuleType("rclpy"),
            "rclpy.action": action_module,
            "action_msgs": ModuleType("action_msgs"),
            "action_msgs.msg": status_module,
            "rosie_manipulation_interfaces": ModuleType("rosie_manipulation_interfaces"),
            "rosie_manipulation_interfaces.action": manipulation_actions,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)

        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "manipulation_request.py"
        spec = importlib.util.spec_from_file_location("pick_request_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        self.node = Mock()
        self.say = Mock()
        self.requester = module.ManipulationRequester(self.node, self.say)
        self.client_factory = action_module.ActionClient

    def accept(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, success=True, status=4, holding="bottle", name="bottle", code=""):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(
                success=success, error_code=code,
                message="done", object_name=name, object_id=12,
                holding=holding
            )
        ))

    def test_uses_documented_endpoint_and_action_type(self):
        self.assertEqual(self.client_factory.call_args.args[2], "/rosie/manipulation/pick_object")

    def test_goal_parameters_are_correct(self):
        self.assertTrue(self.requester.send_pick_request(" bottle "))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.object_name, "bottle")
        self.assertEqual(goal.object_id, 0)
        self.assertIs(goal.allow_base_motion, True)
        self.say.assert_not_called()

    def test_invalid_object_names_are_rejected(self):
        for name in (None, "", "   ", 42, ["bottle"]):
            with self.subTest(name=name):
                self.assertFalse(self.requester.send_pick_request(name))
        self.client.send_goal_async.assert_not_called()

    def test_numeric_object_id_goal_for_guarded_restaurant(self):
        callback = Mock()
        self.assertTrue(self.requester.send_pick_request(
            "bottle", on_finished=callback, allow_base_motion=False, object_id=37))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.object_id, 37)
        self.assertEqual(goal.object_name, "bottle")
        self.assertIs(goal.allow_base_motion, False)

    def test_id_select_rejects_invalid_ids(self):
        for candidate in ("obj_1", True, -1, 2147483648, 1.0, None):
            with self.subTest(candidate=candidate):
                self.assertFalse(self.requester.send_pick_request(
                    "bottle", on_finished=Mock(), allow_base_motion=False,
                    object_id=candidate))
        self.client.send_goal_async.assert_not_called()

    def test_id_select_requires_guarded_result_callback(self):
        self.assertFalse(self.requester.send_pick_request(
            "bottle", object_id=5, allow_base_motion=False))
        self.assertFalse(self.requester.send_pick_request(
            "bottle", object_id=5, on_finished=Mock(), allow_base_motion=True))
        self.client.send_goal_async.assert_not_called()

    def test_zero_still_selects_by_class_without_callback(self):
        self.assertTrue(self.requester.send_pick_request("apple", object_id=0))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.object_id, 0)

    def test_server_unavailable(self):
        self.client.wait_for_server.return_value = False
        self.assertFalse(self.requester.send_pick_request("bottle"))
        self.client.send_goal_async.assert_not_called()

    def test_request_exception_clears_state(self):
        self.client.send_goal_async.side_effect = RuntimeError("offline")
        self.assertFalse(self.requester.send_pick_request("bottle"))
        self.assertFalse(self.requester.pick_pending)
        self.assertIsNone(self.requester.pick_name)

    def test_goal_rejected_does_not_announce_success(self):
        self.requester.send_pick_request("bottle")
        self.accept(accepted=False)
        self.assertEqual(self.say.call_args.args[0], "Sorry, I couldn't start picking up the object.")
        self.assertIsNone(self.requester.pick_goal_handle)

    def test_goal_response_exception(self):
        self.requester.send_pick_request("bottle")
        self.goal_future.set_exception(RuntimeError("broken"))
        self.assertIn("can't confirm", self.say.call_args.args[0])
        self.assertTrue(self.requester.is_active())

    def test_only_goal_acceptance_announces_start(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.say.assert_called_once_with("I'll pick up the bottle.")
        self.assertIsNotNone(self.requester.pick_goal_handle)

    def test_success_is_only_announced_after_succeeded_and_holding(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish()
        self.assertEqual([call.args[0] for call in self.say.call_args_list], [
            "I'll pick up the bottle.", "I've picked up the bottle."
        ])
        self.assertIsNone(self.requester.pick_goal_handle)
        self.assertIsNone(self.requester.pick_name)

    def test_result_uses_name_confirmed_by_manipulation(self):
        self.requester.send_pick_request("mug")
        self.accept()
        self.finish(name="cup", holding="cup")
        self.say.assert_called_with("I've picked up the cup.")

    def test_feedback_does_not_repeat_speech(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        msg = SimpleNamespace(feedback=SimpleNamespace(
            stage="finding_object", object_name="bottle"
        ))
        self.requester.handle_pick_feedback(msg)
        self.requester.handle_pick_feedback(msg)
        self.say.assert_called_once_with("I'll pick up the bottle.")

    def test_aborted_status_never_claims_success(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish(status=6, success=True)
        self.say.assert_called_with("Sorry, I couldn't pick up the bottle.")

    def test_succeeded_with_empty_gripper_does_not_claim_success(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish(holding="")
        self.say.assert_called_with("Sorry, I couldn't pick up the bottle.")

    def test_already_holding_error_is_spoken(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish(success=False, status=6, holding="apple", code="already_holding")
        self.say.assert_called_with("I'm already holding an object.")

    def test_object_not_found_is_spoken(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish(success=False, status=6, holding="", code="object_not_found")
        self.say.assert_called_with("I couldn't find the bottle to pick it up.")

    def test_canceled_is_not_success(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish(success=False, status=5, holding="", code="canceled")
        self.say.assert_called_with("I've stopped the pick operation.")

    def test_concurrent_pick_is_rejected(self):
        self.requester.send_pick_request("bottle")
        self.assertFalse(self.requester.send_pick_request("cup"))
        self.client.send_goal_async.assert_called_once()

    def test_new_goal_after_completion(self):
        self.requester.send_pick_request("bottle")
        self.accept()
        self.finish()
        self.client.send_goal_async.return_value = Future()
        self.assertTrue(self.requester.send_pick_request("cup"))

    def test_result_exception_keeps_unknown_action_locked(self):
        self.requester.send_pick_request("bottle")
        handle = self.accept()
        self.result_future.set_exception(RuntimeError("offline"))
        self.say.assert_called_with("I can't confirm the manipulation state. I'm attempting to stop it. Please verify before continuing.")
        self.assertTrue(self.requester.is_active())
        self.assertFalse(self.requester.send_pick_request("cup"))
        handle.cancel_goal_async.assert_called_once()

    def test_cancel_with_no_goal_returns_false(self):
        self.assertFalse(self.requester.cancel_pick())

    def test_cancel_while_goal_pending_does_not_claim_completed(self):
        self.requester.send_pick_request("bottle")
        self.assertTrue(self.requester.cancel_pick())
        self.say.assert_not_called()
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.say.assert_not_called()
        self.finish(success=False, status=5, holding="", code="canceled")
        self.say.assert_called_once_with("I've stopped the pick operation.")

    def test_cancel_active_goal_requests_cancellation(self):
        self.requester.send_pick_request("bottle")
        handle = self.accept()
        self.assertTrue(self.requester.cancel_pick())
        handle.cancel_goal_async.assert_called_once()
        self.assertTrue(self.requester.cancel_pick())
        handle.cancel_goal_async.assert_called_once()

    def test_cancel_exception_is_reported_as_not_sent(self):
        self.requester.send_pick_request("bottle")
        handle = self.accept()
        handle.cancel_goal_async.side_effect = RuntimeError("no")
        self.assertFalse(self.requester.cancel_pick())
        self.assertFalse(self.requester.pick_cancel_requested)

    def test_dispatcher_sends_pick_to_requester(self):
        requester = Mock()
        requester.send_pick_request.return_value = True
        response = executar_guide({
            "intent": "manipulate_object", "operation": "pick", "object_name": "bottle"
        }, manipulation_requester=requester)
        self.assertIsNone(response)
        requester.send_pick_request.assert_called_once_with("bottle")

    def test_dispatcher_reports_missing_requester(self):
        response = executar_guide({
            "intent": "manipulate_object", "operation": "pick", "object_name": "bottle"
        })
        self.assertIn("unavailable", response)

    def test_dispatcher_reports_failed_request(self):
        requester = Mock()
        requester.send_pick_request.return_value = False
        response = executar_guide({
            "intent": "manipulate_object", "operation": "pick", "object_name": "bottle"
        }, manipulation_requester=requester)
        self.assertIn("can't start", response)

    def test_pipeline_passes_pick_parameters(self):
        requester = Mock()
        requester.send_pick_request.return_value = True
        response = processar_interacao({
            "intent": "manipulate_object",
            "data": {"operation": "pick", "object_name": "bottle"}
        }, manipulation_requester=requester)
        self.assertIsNone(response)
        requester.send_pick_request.assert_called_once_with("bottle")

    def test_text_pipeline_passes_requester(self):
        requester = Mock()
        requester.send_pick_request.return_value = True
        with patch("rosie_interaction.interaction_pipeline.interpret_text", return_value={
            "intent": "manipulate_object",
            "data": {"operation": "pick", "object_name": "bottle"}
        }):
            response = processar_texto("Pick up the bottle", manipulation_requester=requester)
        self.assertIsNone(response)
        requester.send_pick_request.assert_called_once_with("bottle")

    def test_control_task_cancel_current_requests_pick_cancel(self):
        requester = Mock()
        requester.cancel_pick.return_value = True
        response = executar_guide({
            "intent": "control_task", "operation": "cancel_current"
        }, manipulation_requester=requester)
        self.assertIsNone(response)
        requester.cancel_pick.assert_called_once_with()

    def test_missing_cancelable_action_is_reported(self):
        requester = Mock()
        requester.cancel_pick.return_value = False
        response = executar_guide({
            "intent": "control_task", "operation": "cancel_current"
        }, manipulation_requester=requester)
        self.assertIn("can't cancel", response)

    def test_package_declares_interfaces_dependency(self):
        package = Path(__file__).resolve().parents[1] / "package.xml"
        self.assertIn("<exec_depend>rosie_manipulation_interfaces</exec_depend>", package.read_text())


if __name__ == "__main__":
    unittest.main()
