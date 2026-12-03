"""FindObject Action and dispatcher tests without a running ROS 2 server."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao


class FakeFindGoal:
    pass


class TestVisionFindObject(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        status_module = ModuleType("action_msgs.msg")
        actions_module = ModuleType("rosie_vision_interfaces.action")
        services_module = ModuleType("rosie_vision_interfaces.srv")

        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        actions_module.FindObject = SimpleNamespace(Goal=FakeFindGoal)

        self.client = Mock()
        self.client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        action_module.ActionClient = Mock(return_value=self.client)
        self.action_factory = action_module.ActionClient

        modules = {
            "rclpy": ModuleType("rclpy"),
            "rclpy.action": action_module,
            "action_msgs": ModuleType("action_msgs"),
            "action_msgs.msg": status_module,
            "rosie_vision_interfaces": ModuleType("rosie_vision_interfaces"),
            "rosie_vision_interfaces.action": actions_module,
            "rosie_vision_interfaces.srv": services_module,
        }
        module_patch = patch.dict(sys.modules, modules)
        module_patch.start()
        self.addCleanup(module_patch.stop)

        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        spec = importlib.util.spec_from_file_location("vision_find_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.requester_class = module.VisionRequester

        self.node = Mock()
        self.say = Mock()
        self.vision = self.requester_class(self.node, self.say)

    def accept(self, accepted=True):
        goal_handle = Mock()
        goal_handle.accepted = accepted
        self.result_future = Future()
        goal_handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(goal_handle)
        return goal_handle

    def finish(self, success=True, found=True, status=4):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(
                success=success, found=found, code="ok", message="done",
                class_name="bottle", confidence=0.9, distance_m=1.4,
                track_id=8, center_x=200, center_y=120
            )
        ))

    def test_uses_documented_action_address(self):
        self.action_factory.assert_called_once()
        self.assertEqual(self.action_factory.call_args.args[2], "/rosie/vision/find_object")

    def test_goal_uses_find_object_contract(self):
        self.assertTrue(self.vision.send_find_object_request(" bottle "))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.query, "bottle")
        self.assertEqual(goal.min_confidence, 0.5)
        self.assertEqual(goal.timeout_seconds, 5.0)
        self.say.assert_not_called()

    def test_speech_after_acceptance_and_success(self):
        self.vision.send_find_object_request("bottle")
        self.accept()
        self.say.assert_called_once_with("I'll check the camera for that object.")
        self.finish()
        self.assertEqual([call.args[0] for call in self.say.call_args_list], [
            "I'll check the camera for that object.",
            "I found the bottle.",
        ])
        self.assertIsNone(self.vision.find_goal_handle)
        self.assertIsNone(self.vision.find_query)

    def test_query_with_article_does_not_repeat_article(self):
        self.vision.send_find_object_request("the red cup")
        self.accept()
        self.finish()
        self.say.assert_called_with("I found the red cup.")

    def test_not_found_is_different_from_success(self):
        self.vision.send_find_object_request("bottle")
        self.accept()
        self.finish(found=False)
        self.say.assert_called_with("I couldn't find the bottle in the camera view.")

    def test_failed_action_does_not_announce_found(self):
        self.vision.send_find_object_request("bottle")
        self.accept()
        self.finish(success=True, found=True, status=6)
        self.say.assert_called_with("Sorry, I couldn't complete the object search.")

    def test_cancelled_action(self):
        self.vision.send_find_object_request("bottle")
        self.accept()
        self.finish(success=False, found=False, status=5)
        self.say.assert_called_with("The object search was cancelled.")

    def test_rejected_goal(self):
        self.vision.send_find_object_request("bottle")
        self.accept(accepted=False)
        self.say.assert_called_once_with("Sorry, I couldn't start looking for the object.")
        self.assertFalse(self.vision.find_pending)
        self.assertIsNone(self.vision.find_query)

    def test_request_fails_when_server_missing(self):
        self.client.wait_for_server.return_value = False
        self.assertFalse(self.vision.send_find_object_request("bottle"))
        self.client.send_goal_async.assert_not_called()

    def test_invalid_queries_rejected(self):
        for query in (None, "", "   ", 42, True):
            with self.subTest(query=query):
                self.assertFalse(self.vision.send_find_object_request(query))
        self.client.send_goal_async.assert_not_called()

    def test_duplicate_while_pending_is_rejected(self):
        self.vision.send_find_object_request("bottle")
        self.assertFalse(self.vision.send_find_object_request("cup"))
        self.client.send_goal_async.assert_called_once()

    def test_find_rejected_while_other_person_action_is_running(self):
        self.vision.goal_pending = True
        self.assertFalse(self.vision.send_find_object_request("bottle"))
        self.vision.goal_pending = False
        self.vision.register_pending = True
        self.assertFalse(self.vision.send_find_object_request("bottle"))
        self.client.send_goal_async.assert_not_called()

    def test_person_actions_blocked_while_find_is_pending(self):
        self.vision.send_find_object_request("bottle")
        self.vision.follow_client = Mock()
        self.vision.register_client = Mock()
        self.assertFalse(self.vision.send_follow_request(""))
        self.assertFalse(self.vision.send_register_request("Alice"))
        self.vision.follow_client.send_goal_async.assert_not_called()
        self.vision.register_client.send_goal_async.assert_not_called()

    def test_goal_response_future_failure(self):
        self.vision.send_find_object_request("bottle")
        self.goal_future.set_exception(RuntimeError("rejected transport"))
        self.say.assert_called_once_with("Sorry, I couldn't start looking for the object.")
        self.assertFalse(self.vision.find_pending)
        self.assertIsNone(self.vision.find_query)

    def test_feedback_logged_without_speaking(self):
        self.vision.handle_find_feedback(SimpleNamespace(feedback=SimpleNamespace(
            state="searching", frames_checked=8, elapsed_seconds=0.3, message=""
        )))
        self.say.assert_not_called()

    def test_result_future_failure(self):
        self.vision.send_find_object_request("bottle")
        self.accept()
        self.result_future.set_exception(RuntimeError("offline"))
        self.say.assert_called_with("Sorry, I couldn't confirm the camera result.")
        self.assertIsNone(self.vision.find_goal_handle)

    def test_dispatcher_sends_find_query(self):
        requester = Mock()
        requester.send_find_object_request.return_value = True
        result = executar_guide(
            {"intent": "perceive_scene", "operation": "find_object", "query": "bottle"},
            vision_requester=requester
        )
        self.assertIsNone(result)
        requester.send_find_object_request.assert_called_once_with("bottle")

    def test_dispatcher_handles_unavailable(self):
        guide = {"intent": "perceive_scene", "operation": "find_object", "query": "bottle"}
        self.assertIn("unavailable", executar_guide(guide))
        requester = Mock()
        requester.send_find_object_request.return_value = False
        self.assertIn("unavailable", executar_guide(guide, vision_requester=requester))

    def test_pipeline_routes_to_vision(self):
        requester = Mock()
        requester.send_find_object_request.return_value = True
        result = processar_interacao(
            {"intent": "perceive_scene", "data": {"operation": "find_object", "query": "bottle"}},
            vision_requester=requester
        )
        self.assertIsNone(result)
        requester.send_find_object_request.assert_called_once_with("bottle")

    def test_no_rosie_vision_interfaces_keeps_client_unavailable(self):
        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        with patch.dict(sys.modules, {"rosie_vision_interfaces.action": None}):
            spec = importlib.util.spec_from_file_location("vision_find_without_interfaces", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            requester = module.VisionRequester(self.node, self.say)
            self.assertIsNone(requester.find_client)
            self.assertFalse(requester.send_find_object_request("bottle"))


if __name__ == "__main__":
    unittest.main()
