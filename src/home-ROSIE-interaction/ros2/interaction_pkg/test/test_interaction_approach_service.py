"""Check manual start/cancel services without running the robot."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class FakeNode:
    def __init__(self, name):
        self.name = name
        self.services = {}
        self.publisher = Mock()

    def create_publisher(self, *args):
        return self.publisher

    def create_subscription(self, *args):
        return Mock()

    def create_service(self, service_type, name, callback):
        self.services[name] = callback
        return Mock()

    def get_logger(self):
        return Mock()


class FakeString:
    def __init__(self):
        self.data = ""


class FakeVision:
    def __init__(self, node, say):
        self.start = Mock(return_value=True)
        self.cancel = Mock(return_value=True)
        self.node = node
        self.say = say

    def send_approach_request(self):
        return self.start()

    def cancel_approach(self):
        return self.cancel()


class TestApproachControlServices(unittest.TestCase):

    def setUp(self):
        node_module = ModuleType("rclpy.node")
        node_module.Node = FakeNode
        rclpy = ModuleType("rclpy")
        msgs = ModuleType("std_msgs.msg")
        msgs.String = FakeString
        trigger = ModuleType("std_srvs.srv")
        trigger.Trigger = SimpleNamespace
        pipeline = ModuleType("rosie_interaction.interaction_pipeline")
        pipeline.processar_texto = Mock(return_value=None)
        navigation = ModuleType("rosie_interaction.navigation_request")
        navigation.NavigationRequester = Mock()
        vision = ModuleType("rosie_interaction.vision_request")
        vision.VisionRequester = FakeVision
        manipulation = ModuleType("rosie_interaction.manipulation_request")
        manipulation.ManipulationRequester = Mock()

        reporting = ModuleType('rosie_interaction.reporting')
        reporting.ReportRecorder = Mock(return_value=Mock())
        self.modules = patch.dict(sys.modules, {
            "rclpy": rclpy,
            "rclpy.node": node_module,
            "std_msgs": ModuleType("std_msgs"),
            "std_msgs.msg": msgs,
            "std_srvs": ModuleType("std_srvs"),
            "std_srvs.srv": trigger,
            "rosie_interaction.interaction_pipeline": pipeline,
            "rosie_interaction.reporting": reporting,
            "rosie_interaction.navigation_request": navigation,
            "rosie_interaction.vision_request": vision,
            "rosie_interaction.manipulation_request": manipulation,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)

        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "interaction_node.py"
        spec = importlib.util.spec_from_file_location("rosie_interaction.approach_test_node", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = module.InteractionNode()

    def test_two_manual_services_are_available(self):
        # Other features may expose additional services; preserve the existing API.
        self.assertTrue({
            "/rosie/interaction/approach_raised_hand",
            "/rosie/interaction/cancel_approach_raised_hand",
            "/rosie/interaction/export_reports",
        }.issubset(set(self.node.services)))

    def test_node_does_not_start_approach_automatically(self):
        self.node.vision_requester.start.assert_not_called()

    def test_start_acknowledges_request_sent_not_successful_approach(self):
        response = SimpleNamespace(success=None, message=None)
        result = self.node.services["/rosie/interaction/approach_raised_hand"](None, response)
        self.assertIs(result, response)
        self.assertTrue(result.success)
        self.assertIn("waiting", result.message)
        self.assertNotIn("arrived", result.message.lower())
        self.node.vision_requester.start.assert_called_once_with()

    def test_start_reports_failure_if_unavailable(self):
        self.node.vision_requester.start.return_value = False
        response = self.node.start_approach(None, SimpleNamespace())
        self.assertFalse(response.success)
        self.assertIn("unavailable", response.message)

    def test_cancel_acknowledges_request_not_completed_cancellation(self):
        response = self.node.cancel_approach(None, SimpleNamespace())
        self.assertTrue(response.success)
        self.assertIn("awaiting", response.message)
        self.node.vision_requester.cancel.assert_called_once_with()

    def test_cancel_reports_nothing_active(self):
        self.node.vision_requester.cancel.return_value = False
        response = self.node.cancel_approach(None, SimpleNamespace())
        self.assertFalse(response.success)
        self.assertIn("No active", response.message)

    def test_speech_still_publishes_on_original_topic(self):
        self.node.say("Hello! How can I help you?")
        published = self.node.publisher.publish.call_args.args[0]
        self.assertEqual(published.data, "Hello! How can I help you?")

    def test_std_srvs_is_declared_dependency(self):
        package = Path(__file__).resolve().parents[1] / "package.xml"
        self.assertIn("<depend>std_srvs</depend>", package.read_text())


if __name__ == "__main__":
    unittest.main()
