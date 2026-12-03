"""RegisterPerson Action tests without a running ROS 2 server."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao


class FakeFollowGoal:
    pass


class FakeRegisterGoal:
    pass


class TestVisionRegisterRequester(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        status_module = ModuleType("action_msgs.msg")
        rosie_actions = ModuleType("rosie_vision_interfaces.action")
        rosie_services = ModuleType("rosie_vision_interfaces.srv")

        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4,
            STATUS_CANCELED=5,
            STATUS_ABORTED=6,
        )
        self.follow_client = Mock()
        self.follow_client.wait_for_server.return_value = True
        self.follow_future = Future()
        self.follow_client.send_goal_async.return_value = self.follow_future

        self.register_client = Mock()
        self.register_client.wait_for_server.return_value = True
        self.register_future = Future()
        self.register_client.send_goal_async.return_value = self.register_future

        rosie_actions.FollowPerson = SimpleNamespace(Goal=FakeFollowGoal)
        rosie_actions.RegisterPerson = SimpleNamespace(Goal=FakeRegisterGoal)
        rosie_services.StopFollowing = SimpleNamespace(Request=type("StopRequest", (), {}))
        action_module.ActionClient = Mock(side_effect=lambda node, cls, address:
            self.register_client if cls is rosie_actions.RegisterPerson else self.follow_client)

        module_names = {
            "rclpy": ModuleType("rclpy"),
            "rclpy.action": action_module,
            "action_msgs": ModuleType("action_msgs"),
            "action_msgs.msg": status_module,
            "rosie_vision_interfaces": ModuleType("rosie_vision_interfaces"),
            "rosie_vision_interfaces.action": rosie_actions,
            "rosie_vision_interfaces.srv": rosie_services,
        }
        modules_patch = patch.dict(sys.modules, module_names)
        modules_patch.start()
        self.addCleanup(modules_patch.stop)

        source = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        spec = importlib.util.spec_from_file_location("vision_register_test_local", source)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.requester_class = mod.VisionRequester
        self.client_factory = action_module.ActionClient

        self.node = Mock()
        self.node.create_client.return_value.wait_for_service.return_value = True
        self.say = Mock()
        self.requester = self.requester_class(self.node, self.say)

    def accept(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.register_future.set_result(handle)
        return handle

    def finish(self, success=True, status=4):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(
                success=success, code="ok" if success else "failed",
                message="completed", person_id=11, track_id=7
            )
        ))

    def _check_quiet_registration(self, success):
        callback = Mock()
        self.assertTrue(self.requester.send_register_request(
            "Alex", track_id=7, on_finished=callback, announce=False))
        self.accept()
        self.finish(success=success)
        self.say.assert_not_called()
        callback.assert_called_once_with(success, 11 if success else -1)

    def test_restaurant_can_own_successful_registration_announcement(self):
        self._check_quiet_registration(True)

    def test_restaurant_can_own_failed_registration_announcement(self):
        self._check_quiet_registration(False)

    def test_can_target_specific_tracked_operator(self):
        self.assertTrue(self.requester.send_register_request("Alice", track_id=11))
        goal = self.register_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.track_id, 11)

    def test_rejects_non_integer_target_id(self):
        for invalid in (True, 1.5, "11", None):
            self.assertFalse(self.requester.send_register_request("Alice", track_id=invalid))
        self.register_client.send_goal_async.assert_not_called()

    def test_successful_registration_without_numeric_identity_is_accepted(self):
        callback = Mock()
        self.requester.send_register_request("Alice", on_finished=callback)
        self.accept()
        self.result_future.set_result(SimpleNamespace(
            status=4, result=SimpleNamespace(success=True, code="ok", message="completed")))
        callback.assert_called_once_with(True, -1)

    def test_procedure_callback_receives_confirmed_person_id(self):
        callback = Mock()
        self.assertTrue(self.requester.send_register_request("Alice", on_finished=callback))
        callback.assert_not_called()
        self.accept()
        callback.assert_not_called()
        self.finish(success=True)
        callback.assert_called_once_with(True, 11)

    def test_procedure_callback_rejects_failed_registration(self):
        callback = Mock()
        self.requester.send_register_request("Alice", on_finished=callback)
        self.accept()
        self.finish(success=False)
        callback.assert_called_once_with(False, -1)

    def test_procedure_callback_rejects_goal_not_accepted(self):
        callback = Mock()
        self.requester.send_register_request("Alice", on_finished=callback)
        self.accept(accepted=False)
        callback.assert_called_once_with(False, -1)
        self.assertFalse(self.requester.is_active())

    def test_register_without_callback_preserves_existing_operation(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.finish(success=True)
        self.assertFalse(self.requester.is_active())

    def test_competition_result_exception_keeps_register_busy(self):
        callback = Mock()
        self.requester.send_register_request("Alice", on_finished=callback)
        self.accept()
        self.result_future.set_exception(RuntimeError("unavailable"))
        callback.assert_not_called()
        self.assertTrue(self.requester.is_active())

    def test_register_uses_documented_action_endpoint(self):
        destinations = [call.args[2] for call in self.client_factory.call_args_list]
        self.assertIn("/rosie/person/register", destinations)

    def test_register_request_sends_name_track_and_timeout(self):
        self.assertTrue(self.requester.send_register_request(" Salomão "))
        goal = self.register_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.name, "Salomão")
        self.assertEqual(goal.track_id, -1)
        self.assertEqual(goal.timeout_seconds, 60.0)
        self.say.assert_not_called()

    def test_acceptance_then_success_announces_in_order(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.say.assert_called_once_with("Nice to meet you, Alice. I'll register you now.")
        self.finish()
        self.assertEqual([call.args[0] for call in self.say.call_args_list], [
            "Nice to meet you, Alice. I'll register you now.",
            "I've finished memorizing you, Alice!",
        ])
        self.assertIsNone(self.requester.register_goal_handle)
        self.assertIsNone(self.requester.register_name)

    def test_rejected_goal_does_not_claim_success(self):
        self.requester.send_register_request("Alice")
        self.accept(accepted=False)
        self.say.assert_called_once_with("Sorry, I couldn't start your registration.")
        self.assertIsNone(self.requester.register_goal_handle)

    def test_failed_registration_is_not_announced_as_success(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.finish(success=False, status=6)
        self.say.assert_called_with("Sorry, I couldn't register you.")

    def test_canceled_registration_is_announced(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.finish(success=False, status=5)
        self.say.assert_called_with("Registration was cancelled.")

    def test_inconsistent_success_flag_not_enough(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.finish(success=True, status=6)
        self.say.assert_called_with("Sorry, I couldn't register you.")

    def test_missing_blank_and_invalid_names_rejected(self):
        for name in ("", "   ", None, 8):
            with self.subTest(name=name):
                self.assertFalse(self.requester.send_register_request(name))
        self.register_client.send_goal_async.assert_not_called()

    def test_unavailable_server_is_handled(self):
        self.register_client.wait_for_server.return_value = False
        self.assertFalse(self.requester.send_register_request("Alice"))
        self.register_client.send_goal_async.assert_not_called()

    def test_cannot_register_twice_while_first_is_pending(self):
        self.requester.send_register_request("Alice")
        self.assertFalse(self.requester.send_register_request("Bob"))
        self.register_client.send_goal_async.assert_called_once()

    def test_follow_cannot_begin_during_registration(self):
        self.requester.send_register_request("Alice")
        self.assertFalse(self.requester.send_follow_request(""))
        self.follow_client.send_goal_async.assert_not_called()

    def test_registration_cannot_begin_during_following(self):
        self.assertTrue(self.requester.send_follow_request(""))
        self.assertFalse(self.requester.send_register_request("Alice"))

    def test_registration_resets_state_for_next_request(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.finish()
        self.register_client.send_goal_async.return_value = Future()
        self.assertTrue(self.requester.send_register_request("Bob"))

    def test_feedback_does_not_generate_repeated_speech(self):
        self.requester.send_register_request("Alice")
        self.accept()
        feedback = SimpleNamespace(feedback=SimpleNamespace(
            state="collecting", samples=3, required_samples=10
        ))
        self.requester.handle_register_feedback(feedback)
        self.say.assert_called_once()

    def test_registration_response_exception_is_handled(self):
        self.requester.send_register_request("Alice")
        self.register_future.set_exception(RuntimeError("unavailable"))
        self.say.assert_called_once_with("Sorry, I couldn't start your registration.")
        self.assertFalse(self.requester.register_pending)

    def test_registration_result_exception_is_handled(self):
        self.requester.send_register_request("Alice")
        self.accept()
        self.result_future.set_exception(RuntimeError("lost"))
        self.say.assert_called_with("Sorry, I couldn't confirm your registration.")
        self.assertIsNone(self.requester.register_name)

    def test_dispatcher_sends_registration_to_vision(self):
        requester = Mock()
        requester.send_register_request.return_value = True
        self.assertIsNone(executar_guide(
            {"intent": "register_person", "name": "Alice"},
            vision_requester=requester
        ))
        requester.send_register_request.assert_called_once_with("Alice")

    def test_dispatcher_handles_unavailable_registration(self):
        requester = Mock()
        requester.send_register_request.return_value = False
        self.assertIn("can't start", executar_guide(
            {"intent": "register_person", "name": "Alice"},
            vision_requester=requester
        ))

    def test_pipeline_passes_registration_to_dispatcher(self):
        requester = Mock()
        requester.send_register_request.return_value = True
        self.assertIsNone(processar_interacao(
            {"intent": "register_person", "data": {"name": "Alice"}},
            vision_requester=requester
        ))
        requester.send_register_request.assert_called_once_with("Alice")


if __name__ == "__main__":
    unittest.main()
