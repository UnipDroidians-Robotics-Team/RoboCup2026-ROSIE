"""CountPeople and CountObject Service tests without a ROS 2 server."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao


class FakeCountPeople:
    class Request:
        pass


class FakeCountObject:
    class Request:
        pass


class TestVisionCount(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        action_module.ActionClient = Mock()
        status_module = ModuleType("action_msgs.msg")
        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        actions_module = ModuleType("rosie_vision_interfaces.action")
        services_module = ModuleType("rosie_vision_interfaces.srv")
        services_module.CountPeople = FakeCountPeople
        services_module.CountObject = FakeCountObject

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
        spec = importlib.util.spec_from_file_location("vision_count_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.requester_class = module.VisionRequester

        self.people_client = Mock()
        self.objects_client = Mock()
        self.people_client.wait_for_service.return_value = True
        self.objects_client.wait_for_service.return_value = True
        self.people_future = Future()
        self.objects_future = Future()
        self.people_client.call_async.return_value = self.people_future
        self.objects_client.call_async.return_value = self.objects_future
        self.node = Mock()
        self.node.create_client.side_effect = lambda service_type, name: {
            "/rosie/vision/count_people": self.people_client,
            "/rosie/vision/count_object": self.objects_client,
        }[name]
        self.say = Mock()
        self.vision = self.requester_class(self.node, self.say)

    def test_service_names_match_documentation(self):
        names = [call.args[1] for call in self.node.create_client.call_args_list]
        self.assertEqual(names, [
            "/rosie/vision/count_people",
            "/rosie/vision/count_object"
        ])

    def test_count_people_sends_empty_request(self):
        self.assertTrue(self.vision.send_count_people_request())
        request = self.people_client.call_async.call_args.args[0]
        self.assertIsInstance(request, FakeCountPeople.Request)
        self.say.assert_not_called()

    def test_count_callback_reports_presence_without_spoken_count(self):
        callback = Mock()
        self.assertTrue(self.vision.send_count_people_request(on_finished=callback))
        self.people_future.set_result(SimpleNamespace(success=True, count=1))
        callback.assert_called_once_with(True, 1)
        self.say.assert_not_called()
        self.assertIsNone(self.vision.count_people_on_finished)

    def test_count_callback_reports_no_people(self):
        callback = Mock()
        self.vision.send_count_people_request(on_finished=callback)
        self.people_future.set_result(SimpleNamespace(success=True, count=0))
        callback.assert_called_once_with(True, 0)
        self.say.assert_not_called()

    def test_count_callback_reports_service_error(self):
        callback = Mock()
        self.vision.send_count_people_request(on_finished=callback)
        self.people_future.set_exception(RuntimeError("camera offline"))
        callback.assert_called_once_with(False, -1)
        self.say.assert_not_called()

    def test_people_plural_count(self):
        self.vision.send_count_people_request()
        self.people_future.set_result(SimpleNamespace(success=True, count=3))
        self.say.assert_called_once_with("I can see 3 people.")
        self.assertFalse(self.vision.count_pending)

    def test_people_singular_count(self):
        self.vision.send_count_people_request()
        self.people_future.set_result(SimpleNamespace(success=True, count=1))
        self.say.assert_called_once_with("I can see one person.")

    def test_people_zero_is_valid(self):
        self.vision.send_count_people_request()
        self.people_future.set_result(SimpleNamespace(success=True, count=0))
        self.say.assert_called_once_with("I can't see anyone in the camera view.")

    def test_people_negative_count_is_unavailable(self):
        self.vision.send_count_people_request()
        self.people_future.set_result(SimpleNamespace(success=True, count=-1))
        self.say.assert_called_once_with("Sorry, I couldn't count the people right now.")

    def test_people_failure_is_unavailable(self):
        self.vision.send_count_people_request()
        self.people_future.set_result(SimpleNamespace(success=False, count=0))
        self.say.assert_called_once_with("Sorry, I couldn't count the people right now.")

    def test_people_exception_is_handled(self):
        self.vision.send_count_people_request()
        self.people_future.set_exception(RuntimeError("camera offline"))
        self.say.assert_called_once_with("Sorry, I couldn't count the people right now.")
        self.assertFalse(self.vision.count_pending)

    def test_people_service_unavailable(self):
        self.people_client.wait_for_service.return_value = False
        self.assertFalse(self.vision.send_count_people_request())
        self.people_client.call_async.assert_not_called()

    def test_people_call_exception_resets_state(self):
        self.people_client.call_async.side_effect = RuntimeError("connection lost")
        self.assertFalse(self.vision.send_count_people_request())
        self.assertFalse(self.vision.count_pending)

    def test_object_query_and_confidence(self):
        self.assertTrue(self.vision.send_count_object_request("  bottles "))
        request = self.objects_client.call_async.call_args.args[0]
        self.assertEqual(request.query, "bottles")
        self.assertEqual(request.min_confidence, 0.5)
        self.assertEqual(self.vision.count_query, "bottles")
        self.say.assert_not_called()

    def test_object_plural_count(self):
        self.vision.send_count_object_request("bottle")
        self.objects_future.set_result(SimpleNamespace(success=True, count=4))
        self.say.assert_called_once_with("I can see 4 objects matching bottle.")
        self.assertIsNone(self.vision.count_query)

    def test_object_singular_count(self):
        self.vision.send_count_object_request("bottle")
        self.objects_future.set_result(SimpleNamespace(success=True, count=1))
        self.say.assert_called_once_with("I can see one object matching bottle.")

    def test_object_zero_is_valid(self):
        self.vision.send_count_object_request("cup")
        self.objects_future.set_result(SimpleNamespace(success=True, count=0))
        self.say.assert_called_once_with("I can't see any objects matching cup in the camera view.")

    def test_object_negative_count_is_unavailable(self):
        self.vision.send_count_object_request("cup")
        self.objects_future.set_result(SimpleNamespace(success=True, count=-1))
        self.say.assert_called_once_with("Sorry, I couldn't count the objects right now.")

    def test_object_failure_is_unavailable(self):
        self.vision.send_count_object_request("cup")
        self.objects_future.set_result(SimpleNamespace(success=False, count=0))
        self.say.assert_called_once_with("Sorry, I couldn't count the objects right now.")

    def test_object_exception_is_handled(self):
        self.vision.send_count_object_request("cup")
        self.objects_future.set_exception(RuntimeError("service crashed"))
        self.say.assert_called_once_with("Sorry, I couldn't count the objects right now.")
        self.assertFalse(self.vision.count_pending)

    def test_invalid_object_queries(self):
        for query in ("", "   ", None, 3, False):
            with self.subTest(query=query):
                self.assertFalse(self.vision.send_count_object_request(query))
        self.objects_client.call_async.assert_not_called()

    def test_object_service_unavailable(self):
        self.objects_client.wait_for_service.return_value = False
        self.assertFalse(self.vision.send_count_object_request("cup"))
        self.objects_client.call_async.assert_not_called()

    def test_object_call_exception_resets_state(self):
        self.objects_client.call_async.side_effect = RuntimeError("connection lost")
        self.assertFalse(self.vision.send_count_object_request("cup"))
        self.assertFalse(self.vision.count_pending)

    def test_cannot_count_twice_while_request_is_pending(self):
        self.assertTrue(self.vision.send_count_people_request())
        self.assertFalse(self.vision.send_count_people_request())
        self.assertFalse(self.vision.send_count_object_request("cup"))
        self.people_client.call_async.assert_called_once()
        self.objects_client.call_async.assert_not_called()

    def test_cannot_start_other_vision_actions_while_counting(self):
        self.vision.send_count_people_request()
        self.vision.find_client = Mock()
        self.vision.register_client = Mock()
        self.vision.follow_client = Mock()
        self.assertFalse(self.vision.send_find_object_request("bottle"))
        self.assertFalse(self.vision.send_register_request("Alice"))
        self.assertFalse(self.vision.send_follow_request(""))

    def test_cannot_count_while_action_is_active(self):
        self.vision.goal_pending = True
        self.assertFalse(self.vision.send_count_people_request())
        self.vision.goal_pending = False
        self.vision.find_pending = True
        self.assertFalse(self.vision.send_count_object_request("cup"))
        self.people_client.call_async.assert_not_called()
        self.objects_client.call_async.assert_not_called()

    def test_dispatcher_count_people(self):
        requester = Mock()
        requester.send_count_people_request.return_value = True
        self.assertIsNone(executar_guide(
            {"intent": "perceive_scene", "operation": "count_people"},
            vision_requester=requester
        ))
        requester.send_count_people_request.assert_called_once_with()

    def test_dispatcher_count_objects(self):
        requester = Mock()
        requester.send_count_object_request.return_value = True
        self.assertIsNone(executar_guide(
            {"intent": "perceive_scene", "operation": "count_objects", "query": "bottle"},
            vision_requester=requester
        ))
        requester.send_count_object_request.assert_called_once_with("bottle")

    def test_dispatcher_unavailable(self):
        for operation in ("count_people", "count_objects"):
            guide = {"intent": "perceive_scene", "operation": operation}
            if operation == "count_objects":
                guide["query"] = "bottle"
            with self.subTest(operation=operation):
                self.assertIn("unavailable", executar_guide(guide))
                requester = Mock()
                requester.send_count_people_request.return_value = False
                requester.send_count_object_request.return_value = False
                self.assertIn("unavailable", executar_guide(guide, vision_requester=requester))

    def test_pipeline_count_people_and_objects(self):
        requester = Mock()
        requester.send_count_people_request.return_value = True
        requester.send_count_object_request.return_value = True
        self.assertIsNone(processar_interacao(
            {"intent": "perceive_scene", "data": {"operation": "count_people"}},
            vision_requester=requester
        ))
        self.assertIsNone(processar_interacao(
            {"intent": "perceive_scene", "data": {"operation": "count_objects", "query": "cups"}},
            vision_requester=requester
        ))
        requester.send_count_people_request.assert_called_once_with()
        requester.send_count_object_request.assert_called_once_with("cups")

    def test_missing_interfaces_keep_clients_disabled(self):
        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        with patch.dict(sys.modules, {"rosie_vision_interfaces.srv": None}):
            spec = importlib.util.spec_from_file_location("vision_count_missing", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            requester = module.VisionRequester(self.node, self.say)
            self.assertIsNone(requester.count_people_client)
            self.assertIsNone(requester.count_object_client)
            self.assertFalse(requester.send_count_people_request())
            self.assertFalse(requester.send_count_object_request("cup"))


if __name__ == "__main__":
    unittest.main()
