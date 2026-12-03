"""Tests for PickAndPlace without ROS 2 or a real robot."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao, processar_texto


class FakeGoal:
    pass


class TestManipulationPickAndPlace(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        action_module.ActionClient = Mock()
        status_module = ModuleType("action_msgs.msg")
        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        actions_module = ModuleType("rosie_manipulation_interfaces.action")
        actions_module.PickObject = SimpleNamespace(Goal=FakeGoal)
        actions_module.PlaceObject = SimpleNamespace(Goal=FakeGoal)
        actions_module.PickAndPlace = SimpleNamespace(Goal=FakeGoal)

        self.place_client = Mock()
        self.pick_client = Mock()
        self.client = Mock()
        for client in (self.place_client, self.pick_client, self.client):
            client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        action_module.ActionClient.side_effect = [
            self.place_client, self.pick_client, self.client
        ]

        self.module_patch = patch.dict(sys.modules, {
            "rclpy": ModuleType("rclpy"),
            "rclpy.action": action_module,
            "action_msgs": ModuleType("action_msgs"),
            "action_msgs.msg": status_module,
            "rosie_manipulation_interfaces": ModuleType("rosie_manipulation_interfaces"),
            "rosie_manipulation_interfaces.action": actions_module,
        })
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)

        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "manipulation_request.py"
        spec = importlib.util.spec_from_file_location("pick_place_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        self.module = module
        self.node = Mock()
        self.say = Mock()
        self.requester = module.ManipulationRequester(self.node, self.say)

    def send(self, name="bottle", target="table"):
        return self.requester.send_pick_and_place_request(name, target)

    def accept(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, success=True, status=4, name="bottle", holding="", code="", phase=""):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(
                success=success,
                error_code=code,
                message="servidor finalizou",
                failed_phase=phase,
                object_name=name,
                object_id=13,
                holding=holding,
            )
        ))

    def test_documented_action_endpoint(self):
        calls = self.module.ActionClient.call_args_list
        self.assertEqual(calls[2].args[2], "/rosie/manipulation/pick_and_place")
        self.assertIs(calls[2].args[1], self.module.PickAndPlace)

    def test_goal_fields(self):
        self.assertTrue(self.send(" bottle ", " person "))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.object_name, "bottle")
        self.assertEqual(goal.object_id, 0)
        self.assertEqual(goal.target, "person")
        self.assertIs(goal.allow_base_motion, True)
        self.say.assert_not_called()

    def test_default_target_is_table(self):
        self.assertTrue(self.send("bottle", ""))
        self.assertEqual(self.client.send_goal_async.call_args.args[0].target, "table")

    def test_same_target(self):
        self.assertTrue(self.send("cup", "same"))
        self.assertEqual(self.client.send_goal_async.call_args.args[0].target, "same")

    def test_invalid_names_rejected(self):
        for value in (None, "", "   ", 5, [], False):
            with self.subTest(value=value):
                self.assertFalse(self.send(value))
        self.client.send_goal_async.assert_not_called()

    def test_invalid_targets_rejected(self):
        for value in (None, "shelf", "top", "TABLE", 5, [], True):
            with self.subTest(value=value):
                self.assertFalse(self.send("cup", value))
        self.client.send_goal_async.assert_not_called()

    def test_unavailable_server(self):
        self.client.wait_for_server.return_value = False
        self.assertFalse(self.send())
        self.client.send_goal_async.assert_not_called()

    def test_send_exception_clears_state(self):
        self.client.send_goal_async.side_effect = RuntimeError("unavailable")
        self.assertFalse(self.send())
        self.assertFalse(self.requester.pick_and_place_pending)
        self.assertIsNone(self.requester.pick_and_place_name)

    def test_rejects_duplicate_while_goal_pending(self):
        self.assertTrue(self.send())
        self.assertFalse(self.send("apple"))
        self.client.send_goal_async.assert_called_once()

    def test_rejects_duplicate_while_goal_active(self):
        self.assertTrue(self.send())
        self.accept()
        self.assertFalse(self.send("apple"))

    def test_pick_blocked_while_pick_and_place_pending(self):
        self.assertTrue(self.send())
        self.assertFalse(self.requester.send_pick_request("apple"))
        self.pick_client.send_goal_async.assert_not_called()

    def test_place_blocked_while_pick_and_place_active(self):
        self.assertTrue(self.send())
        self.accept()
        self.assertFalse(self.requester.send_place_request("table"))
        self.place_client.send_goal_async.assert_not_called()

    def test_pick_and_place_blocked_while_pick_pending(self):
        self.assertTrue(self.requester.send_pick_request("apple"))
        self.assertFalse(self.send())

    def test_pick_and_place_blocked_while_place_pending(self):
        self.assertTrue(self.requester.send_place_request("table"))
        self.assertFalse(self.send())

    def test_goal_rejected(self):
        self.assertTrue(self.send())
        self.accept(accepted=False)
        self.say.assert_called_once_with("Sorry, I couldn't start the pick and place operation.")
        self.assertIsNone(self.requester.pick_and_place_goal_handle)

    def test_goal_response_error(self):
        self.assertTrue(self.send())
        self.goal_future.set_exception(RuntimeError("communication failed"))
        self.assertIn("can't confirm", self.say.call_args.args[0])
        self.assertTrue(self.requester.is_active())

    def test_start_speech_only_after_accepted_goal(self):
        self.assertTrue(self.send())
        self.say.assert_not_called()
        self.accept()
        self.say.assert_called_once_with("I'll pick up the bottle and place it on the table.")

    def test_person_start_speech(self):
        self.send("cup", "person")
        self.accept()
        self.say.assert_called_once_with("I'll pick up the cup and offer it to you.")

    def test_same_start_speech(self):
        self.send("apple", "same")
        self.accept()
        self.say.assert_called_once_with("I'll lift the apple and put it back.")

    def test_feedback_not_spoken(self):
        self.send()
        self.accept()
        self.say.reset_mock()
        self.requester.handle_pick_and_place_feedback(SimpleNamespace(
            feedback=SimpleNamespace(phase="pick", stage="grasping")
        ))
        self.say.assert_not_called()

    def test_table_success_after_result(self):
        self.send()
        self.accept()
        self.finish()
        self.assertEqual([c.args[0] for c in self.say.call_args_list], [
            "I'll pick up the bottle and place it on the table.",
            "I've placed the bottle on the table.",
        ])
        self.assertIsNone(self.requester.pick_and_place_goal_handle)
        self.assertIsNone(self.requester.held_object_name)

    def test_person_success_announces_release(self):
        self.send("cup", "person")
        self.accept()
        self.finish(name="cup")
        self.say.assert_called_with("I've released the cup for you.")

    def test_same_success_announces_return(self):
        self.send("apple", "same")
        self.accept()
        self.finish(name="apple")
        self.say.assert_called_with("I've put the apple back in its place.")

    def test_aborted_not_false_success(self):
        self.send()
        self.accept()
        self.finish(success=True, status=6)
        self.say.assert_called_with("Sorry, I couldn't pick up and place the bottle.")

    def test_success_with_holding_is_not_placed(self):
        self.send()
        self.accept()
        self.finish(holding="bottle", phase="place")
        self.say.assert_called_with("I picked up the object, but couldn't place it.")
        self.assertEqual(self.requester.held_object_name, "bottle")

    def test_success_without_object_identity_is_not_placed(self):
        self.send()
        self.accept()
        self.finish(name="")
        self.say.assert_called_with("Sorry, I couldn't pick up and place the bottle.")

    def test_object_not_found_message(self):
        self.send()
        self.accept()
        self.finish(success=False, status=6, code="object_not_found", name="")
        self.say.assert_called_with("I couldn't find the bottle to pick it up.")

    def test_already_holding_message(self):
        self.send()
        self.accept()
        self.finish(success=False, status=6, code="already_holding")
        self.say.assert_called_with("I'm already holding an object.")

    def test_failed_place_keeps_holding(self):
        self.send()
        self.accept()
        self.finish(success=False, status=6, phase="place", holding="bottle")
        self.assertEqual(self.requester.held_object_name, "bottle")
        self.say.assert_called_with("I picked up the object, but couldn't place it.")

    def test_cancel_before_acceptance(self):
        self.send()
        self.assertTrue(self.requester.cancel_pick_and_place())
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.say.assert_not_called()

    def test_cancel_after_acceptance(self):
        self.send()
        handle = self.accept()
        self.assertTrue(self.requester.cancel_pick_and_place())
        handle.cancel_goal_async.assert_called_once()
        self.finish(success=False, status=5, code="canceled")
        self.say.assert_called_with("I've stopped the pick and place operation.")

    def test_cancel_twice_does_not_repeat(self):
        self.send()
        handle = self.accept()
        self.assertTrue(self.requester.cancel_pick_and_place())
        self.assertTrue(self.requester.cancel_pick_and_place())
        handle.cancel_goal_async.assert_called_once()

    def test_cancel_when_inactive(self):
        self.assertFalse(self.requester.cancel_pick_and_place())

    def test_cancellation_failure_does_not_claim_canceled(self):
        self.send()
        handle = self.accept()
        handle.cancel_goal_async.side_effect = RuntimeError("offline")
        self.assertFalse(self.requester.cancel_pick_and_place())
        self.say.assert_called_once_with("I'll pick up the bottle and place it on the table.")

    def test_result_future_exception_keeps_unknown_action_locked(self):
        self.send()
        handle = self.accept()
        self.result_future.set_exception(RuntimeError("lost"))
        self.say.assert_called_with("I can't confirm the manipulation state. I'm attempting to stop it. Please verify before continuing.")
        self.assertTrue(self.requester.is_active())
        handle.cancel_goal_async.assert_called_once()

    def test_result_future_setup_exception_keeps_unknown_action_locked(self):
        self.send()
        handle = Mock()
        handle.accepted = True
        handle.get_result_async.side_effect = RuntimeError("offline")
        self.goal_future.set_result(handle)
        self.say.assert_called_with("I can't confirm the manipulation state. I'm attempting to stop it. Please verify before continuing.")
        self.assertTrue(self.requester.is_active())
        handle.cancel_goal_async.assert_called_once()

    def test_state_cleared_allows_next_request(self):
        self.send()
        self.accept()
        self.finish()
        self.assertTrue(self.send("apple"))

    def test_no_interface_disables_only_combined_action(self):
        actions_module = ModuleType("rosie_manipulation_interfaces.action")
        actions_module.PickObject = SimpleNamespace(Goal=FakeGoal)
        actions_module.PlaceObject = SimpleNamespace(Goal=FakeGoal)
        with patch.dict(sys.modules, {"rosie_manipulation_interfaces.action": actions_module}):
            path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "manipulation_request.py"
            spec = importlib.util.spec_from_file_location("pap_missing_test_local", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with patch.object(module, "ActionClient", return_value=Mock()):
                requester = module.ManipulationRequester(self.node, self.say)
        self.assertIsNone(requester.pick_and_place_client)
        self.assertIsNotNone(requester.pick_client)
        self.assertIsNotNone(requester.place_client)
        self.assertFalse(requester.send_pick_and_place_request("bottle"))

    def test_dispatcher_valid_request(self):
        req = Mock()
        req.send_pick_and_place_request.return_value = True
        result = executar_guide({
            "intent": "manipulate_object", "operation": "pick_and_place",
            "object_name": "bottle", "target": "same"
        }, manipulation_requester=req)
        self.assertIsNone(result)
        req.send_pick_and_place_request.assert_called_once_with("bottle", "same")

    def test_dispatcher_unavailable(self):
        result = executar_guide({
            "intent": "manipulate_object", "operation": "pick_and_place",
            "object_name": "bottle", "target": "table"
        })
        self.assertEqual(result, "Manipulation is unavailable right now.")

    def test_dispatcher_rejected(self):
        req = Mock()
        req.send_pick_and_place_request.return_value = False
        result = executar_guide({
            "intent": "manipulate_object", "operation": "pick_and_place",
            "object_name": "bottle", "target": "table"
        }, manipulation_requester=req)
        self.assertEqual(result, "I can't start picking up and placing that object right now.")

    def test_pipeline_forwarded(self):
        req = Mock()
        req.send_pick_and_place_request.return_value = True
        result = processar_interacao({
            "intent": "manipulate_object", "data": {
                "operation": "pick_and_place", "object_name": "bottle", "target": "person"
            }
        }, manipulation_requester=req)
        self.assertIsNone(result)
        req.send_pick_and_place_request.assert_called_once_with("bottle", "person")

    def test_text_path_forwarded(self):
        req = Mock()
        req.send_pick_and_place_request.return_value = True
        with patch("rosie_interaction.interaction_pipeline.interpret_text", return_value={
            "intent": "manipulate_object", "data": {
                "operation": "pick_and_place", "object_name": "bottle", "target": "table"
            }
        }):
            result = processar_texto("Rosie, pick up the bottle and put it on the table", manipulation_requester=req)
        self.assertIsNone(result)
        req.send_pick_and_place_request.assert_called_once_with("bottle", "table")

    def test_cancel_current_routes_to_combined_action(self):
        req = Mock()
        req.cancel_pick.return_value = False
        req.cancel_place.return_value = False
        req.cancel_pick_and_place.return_value = True
        result = executar_guide({
            "intent": "control_task", "operation": "cancel_current"
        }, manipulation_requester=req)
        self.assertIsNone(result)
        req.cancel_pick_and_place.assert_called_once()


if __name__ == "__main__":
    unittest.main()
