"""PlaceObject integration tests without ROS 2 or a real robot."""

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


class FakePlaceGoal:
    pass


class TestManipulationPlace(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        action_module.ActionClient = Mock()
        status_module = ModuleType("action_msgs.msg")
        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        manipulation_actions = ModuleType("rosie_manipulation_interfaces.action")
        manipulation_actions.PickObject = SimpleNamespace(Goal=FakePickGoal)
        manipulation_actions.PlaceObject = SimpleNamespace(Goal=FakePlaceGoal)

        self.pick_client = Mock()
        self.place_client = Mock()
        self.pick_client.wait_for_server.return_value = True
        self.place_client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.place_client.send_goal_async.return_value = self.goal_future
        action_module.ActionClient.side_effect = [self.place_client, self.pick_client]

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
        spec = importlib.util.spec_from_file_location("place_request_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.module = module
        self.node = Mock()
        self.say = Mock()
        self.requester = module.ManipulationRequester(self.node, self.say)

    def accept(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, success=True, status=4, holding="", name="bottle", code=""):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(
                success=success, error_code=code,
                message="servidor finalizou", object_name=name, holding=holding
            )
        ))

    def test_uses_documented_endpoint_and_action_type(self):
        action_call = self.module.ActionClient
        self.assertEqual(action_call.call_args_list[0].args[2], "/rosie/manipulation/place_object")
        self.assertIs(action_call.call_args_list[0].args[1], self.module.PlaceObject)

    def test_table_goal_parameters(self):
        self.assertTrue(self.requester.send_place_request(" table "))
        goal = self.place_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.target, "table")
        self.assertIs(goal.allow_base_motion, True)
        self.say.assert_not_called()

    def test_person_goal_parameters(self):
        self.assertTrue(self.requester.send_place_request(" person "))
        goal = self.place_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.target, "person")

    def test_empty_target_defaults_to_table(self):
        self.assertTrue(self.requester.send_place_request(""))
        goal = self.place_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.target, "table")

    def test_place_interface_missing_does_not_disable_pick(self):
        from unittest.mock import patch as local_patch
        action_module = ModuleType("rosie_manipulation_interfaces.action")
        action_module.PickObject = SimpleNamespace(Goal=FakePickGoal)
        with local_patch.dict(sys.modules, {
            "rosie_manipulation_interfaces.action": action_module
        }):
            path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "manipulation_request.py"
            spec = importlib.util.spec_from_file_location("place_missing_local", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with local_patch.object(module, "ActionClient", return_value=Mock()):
                requester = module.ManipulationRequester(self.node, self.say)
            self.assertIsNone(requester.place_client)
            self.assertIsNotNone(requester.pick_client)
            self.assertFalse(requester.send_place_request("table"))

    def test_tray_point_requires_callback_and_no_base_motion(self):
        for name in ("tray_point_1", "tray_point_2", "tray_point_3"):
            self.assertFalse(self.requester.send_place_request(name))
            self.assertFalse(self.requester.send_place_request(
                name, on_finished=Mock(), allow_base_motion=True))
        callback = Mock()
        self.assertTrue(self.requester.send_place_request(
            "tray_point_1", on_finished=callback, allow_base_motion=False))
        goal = self.place_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.target, "tray_point_1")
        self.assertIs(goal.allow_base_motion, False)
        self.accept()
        self.say.assert_not_called()
        self.finish()
        callback.assert_called_once()
        self.assertEqual(callback.call_args.args[0], "succeeded")
        self.assertFalse(self.requester.place_pending)

    def test_tray_point_rejects_unsupported_slot(self):
        callback = Mock()
        for value in ("tray_point_0", "tray_point_4", "tray", "robot_tray"):
            self.assertFalse(self.requester.send_place_request(
                value, on_finished=callback, allow_base_motion=False))

    def test_place_callback_uses_terminal_status(self):
        callback = Mock()
        self.assertTrue(self.requester.send_place_request(
            "table", on_finished=callback, allow_base_motion=False))
        self.accept()
        self.say.assert_not_called()
        self.finish(success=True, status=6)
        callback.assert_called_once()
        self.assertEqual(callback.call_args.args[0], "failed")
        self.assertEqual(callback.call_args.args[1].object_name, "bottle")

    def test_callback_goal_rejected_without_saying_success(self):
        callback = Mock()
        self.requester.send_place_request("tray_point_2", on_finished=callback,
                                          allow_base_motion=False)
        self.accept(accepted=False)
        callback.assert_called_once_with("rejected", None)
        self.say.assert_not_called()

    def test_callback_placement_without_empty_gripper_is_not_silent_success(self):
        callback = Mock()
        self.requester.send_place_request("tray_point_3", on_finished=callback,
                                          allow_base_motion=False)
        self.accept()
        self.finish(holding="bottle")
        callback.assert_called_once()
        self.assertEqual(callback.call_args.args[0], "succeeded")
        # Raw status may be succeeded, but the adapter MUST reject held items.
        self.assertEqual(callback.call_args.args[1].holding, "bottle")

    def test_invalid_target_rejected(self):
        for target in (None, "shelf", "same", 6, [], "TABLE"):
            with self.subTest(target=target):
                self.assertFalse(self.requester.send_place_request(target))
        self.place_client.send_goal_async.assert_not_called()

    def test_missing_server(self):
        self.place_client.wait_for_server.return_value = False
        self.assertFalse(self.requester.send_place_request("table"))
        self.place_client.send_goal_async.assert_not_called()

    def test_request_exception_clears_state(self):
        self.place_client.send_goal_async.side_effect = RuntimeError("offline")
        self.assertFalse(self.requester.send_place_request("table"))
        self.assertFalse(self.requester.place_pending)
        self.assertIsNone(self.requester.place_target)

    def test_rejected_goal(self):
        self.requester.send_place_request("table")
        self.accept(accepted=False)
        self.say.assert_called_once_with("Sorry, I couldn't start placing the object.")
        self.assertIsNone(self.requester.place_goal_handle)

    def test_goal_response_error(self):
        self.requester.send_place_request("table")
        self.goal_future.set_exception(RuntimeError("broken"))
        self.assertIn("can't confirm", self.say.call_args.args[0])
        self.assertTrue(self.requester.is_active())

    def test_start_only_after_accepted(self):
        self.requester.send_place_request("table")
        self.say.assert_not_called()
        self.accept()
        self.say.assert_called_once_with("I'll place the object on the table.")

    def test_person_accepted_speech(self):
        self.requester.send_place_request("person")
        self.accept()
        self.say.assert_called_once_with("I'll offer the object to you.")

    def test_start_uses_last_confirmed_held_object_name(self):
        self.requester.held_object_name = "bottle"
        self.requester.send_place_request("table")
        self.accept()
        self.say.assert_called_once_with("I'll place the bottle on the table.")

    def test_unknown_held_object_uses_generic_speech(self):
        self.requester.held_object_name = "unknown"
        self.requester.send_place_request("person")
        self.accept()
        self.say.assert_called_once_with("I'll offer the object to you.")

    def test_successful_table_place(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish()
        self.assertEqual([call.args[0] for call in self.say.call_args_list], [
            "I'll place the object on the table.", "I've placed the bottle on the table."
        ])
        self.assertIsNone(self.requester.held_object_name)
        self.assertIsNone(self.requester.place_goal_handle)

    def test_successful_person_place_does_not_claim_person_took_it(self):
        self.requester.send_place_request("person")
        self.accept()
        self.finish(name="cup")
        self.say.assert_called_with("I've released the cup for you.")

    def test_failed_not_holding(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish(success=False, status=6, holding="", name="", code="not_holding")
        self.say.assert_called_with("I'm not holding an object.")

    def test_success_flag_without_terminal_succeeded_does_not_claim_placed(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish(success=True, status=6, name="bottle")
        self.say.assert_called_with("Sorry, I couldn't place the object.")

    def test_success_without_empty_gripper_does_not_claim_placed(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish(holding="bottle")
        self.say.assert_called_with("Sorry, I couldn't place the object.")
        self.assertEqual(self.requester.held_object_name, "bottle")

    def test_success_without_confirmed_object_does_not_claim_placed(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish(name="")
        self.say.assert_called_with("Sorry, I couldn't place the object.")

    def test_aborted_keeps_holding_known_object(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish(success=False, status=6, holding="apple", name="", code="base_blocked")
        self.assertEqual(self.requester.held_object_name, "apple")
        self.say.assert_called_with("Sorry, I couldn't place the object.")

    def test_canceled_result_not_success(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish(success=False, status=5, holding="bottle", name="", code="canceled")
        self.say.assert_called_with("I've stopped the place operation.")

    def test_feedback_does_not_repeat_tts(self):
        self.requester.send_place_request("person")
        self.accept()
        feedback = SimpleNamespace(feedback=SimpleNamespace(stage="waiting_for_person"))
        self.requester.handle_place_feedback(feedback)
        self.requester.handle_place_feedback(feedback)
        self.say.assert_called_once_with("I'll offer the object to you.")

    def test_place_rejected_while_pick_pending(self):
        self.requester.pick_pending = True
        self.assertFalse(self.requester.send_place_request("table"))

    def test_place_rejected_while_pick_active(self):
        self.requester.pick_goal_handle = Mock()
        self.assertFalse(self.requester.send_place_request("table"))

    def test_pick_rejected_while_place_pending(self):
        self.requester.send_place_request("table")
        self.assertFalse(self.requester.send_pick_request("bottle"))

    def test_pick_rejected_while_place_active(self):
        self.requester.send_place_request("table")
        self.accept()
        self.assertFalse(self.requester.send_pick_request("bottle"))

    def test_concurrent_place_rejected(self):
        self.requester.send_place_request("table")
        self.assertFalse(self.requester.send_place_request("person"))

    def test_new_goal_allowed_after_completion(self):
        self.requester.send_place_request("table")
        self.accept()
        self.finish()
        self.place_client.send_goal_async.return_value = Future()
        self.assertTrue(self.requester.send_place_request("person"))

    def test_result_exception_keeps_unknown_action_locked(self):
        self.requester.send_place_request("table")
        handle = self.accept()
        self.result_future.set_exception(RuntimeError("offline"))
        self.say.assert_called_with("I can't confirm the manipulation state. I'm attempting to stop it. Please verify before continuing.")
        self.assertTrue(self.requester.is_active())
        self.assertFalse(self.requester.send_pick_request("cup"))
        handle.cancel_goal_async.assert_called_once()

    def test_result_setup_exception_keeps_unknown_action_locked(self):
        self.requester.send_place_request("table")
        handle = Mock()
        handle.accepted = True
        handle.get_result_async.side_effect = RuntimeError("oops")
        self.goal_future.set_result(handle)
        self.say.assert_called_with("I can't confirm the manipulation state. I'm attempting to stop it. Please verify before continuing.")
        self.assertTrue(self.requester.is_active())
        handle.cancel_goal_async.assert_called_once()

    def test_cancel_without_goal_rejected(self):
        self.assertFalse(self.requester.cancel_place())

    def test_cancel_while_pending(self):
        self.requester.send_place_request("person")
        self.assertTrue(self.requester.cancel_place())
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.say.assert_not_called()
        self.finish(success=False, status=5, holding="bottle", name="", code="canceled")
        self.say.assert_called_once_with("I've stopped the place operation.")

    def test_cancel_active(self):
        self.requester.send_place_request("table")
        handle = self.accept()
        self.assertTrue(self.requester.cancel_place())
        self.assertTrue(self.requester.cancel_place())
        handle.cancel_goal_async.assert_called_once()

    def test_cancel_exception(self):
        self.requester.send_place_request("table")
        handle = self.accept()
        handle.cancel_goal_async.side_effect = RuntimeError("bad")
        self.assertFalse(self.requester.cancel_place())
        self.assertFalse(self.requester.place_cancel_requested)

    def test_dispatcher_passes_target(self):
        requester = Mock()
        requester.send_place_request.return_value = True
        response = executar_guide({
            "intent": "manipulate_object", "operation": "place",
            "object_name": "", "target": "person"
        }, manipulation_requester=requester)
        self.assertIsNone(response)
        requester.send_place_request.assert_called_once_with("person")

    def test_dispatcher_reports_place_failure(self):
        requester = Mock()
        requester.send_place_request.return_value = False
        response = executar_guide({
            "intent": "manipulate_object", "operation": "place", "target": "table"
        }, manipulation_requester=requester)
        self.assertIn("can't start", response)

    def test_dispatcher_reports_missing_requester(self):
        response = executar_guide({
            "intent": "manipulate_object", "operation": "place", "target": "table"
        })
        self.assertIn("unavailable", response)

    def test_cancel_current_routes_to_place(self):
        requester = Mock()
        requester.cancel_pick.return_value = False
        requester.cancel_place.return_value = True
        response = executar_guide({
            "intent": "control_task", "operation": "cancel_current"
        }, manipulation_requester=requester)
        self.assertIsNone(response)
        requester.cancel_place.assert_called_once()

    def test_cancel_current_without_active_task_reports_failure(self):
        requester = Mock()
        requester.cancel_pick.return_value = False
        requester.cancel_place.return_value = False
        response = executar_guide({
            "intent": "control_task", "operation": "cancel_current"
        }, manipulation_requester=requester)
        self.assertIn("can't cancel", response)

    def test_pipeline_passes_place_to_dispatcher(self):
        requester = Mock()
        requester.send_place_request.return_value = True
        result = processar_interacao({
            "intent": "manipulate_object",
            "data": {"operation": "place", "object_name": "", "target": "table"}
        }, manipulation_requester=requester)
        self.assertIsNone(result)
        requester.send_place_request.assert_called_once_with("table")

    def test_text_pipeline_passes_requester(self):
        requester = Mock()
        requester.send_place_request.return_value = True
        with patch("rosie_interaction.interaction_pipeline.interpret_text", return_value={
            "intent": "manipulate_object",
            "data": {"operation": "place", "object_name": "", "target": "person"}
        }):
            result = processar_texto("Give it to me", manipulation_requester=requester)
        self.assertIsNone(result)
        requester.send_place_request.assert_called_once_with("person")


if __name__ == "__main__":
    unittest.main()
