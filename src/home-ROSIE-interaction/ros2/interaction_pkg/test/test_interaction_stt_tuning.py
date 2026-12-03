"""Configurable STT diagnostics without requiring a microphone or ROS 2."""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


PACKAGE_DIR = Path(__file__).resolve().parents[1] / "rosie_interaction"


def load_whisper_settings(environment):
    path = PACKAGE_DIR / "silero_whisper_stt.py"
    spec = importlib.util.spec_from_file_location("rosie_test_whisper_settings", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, environment, clear=True):
        spec.loader.exec_module(module)
        return module.whisper_endpoint()


class FakeNode:
    def __init__(self, name):
        pass

    def create_publisher(self, *args):
        return Mock()

    def create_subscription(self, *args):
        return Mock()

    def get_logger(self):
        return Mock()


class FakeMessage:
    def __init__(self):
        self.data = None


class TestSTTTuning(unittest.TestCase):

    def test_default_uses_pandora_not_a_local_model(self):
        self.assertEqual(load_whisper_settings({}), "http://192.168.0.30:8091/inference")

    def test_pandora_address_and_port_are_configurable(self):
        endpoint = load_whisper_settings({"ROSIE_PANDORA_HOST": "192.168.0.31",
                                          "ROSIE_WHISPER_SERVER_PORT": "18091"})
        self.assertEqual(endpoint, "http://192.168.0.31:18091/inference")

    def test_explicit_http_url_takes_precedence(self):
        endpoint = load_whisper_settings({"ROSIE_WHISPER_SERVER_URL": "http://pandora:8091/inference"})
        self.assertEqual(endpoint, "http://pandora:8091/inference")

    def test_local_whisper_model_variables_are_not_used(self):
        endpoint = load_whisper_settings({"ROSIE_WHISPER_DIR": "/missing",
                                          "ROSIE_WHISPER_MODEL": "/missing/model.bin"})
        self.assertEqual(endpoint, "http://192.168.0.30:8091/inference")

    def load_stt(self, environment):
        node_module = ModuleType("rclpy.node")
        node_module.Node = FakeNode
        rclpy_module = ModuleType("rclpy")
        rclpy_module.node = node_module
        executors = ModuleType("rclpy.executors")
        executors.ExternalShutdownException = RuntimeError
        std_msgs = ModuleType("std_msgs")
        msg = ModuleType("std_msgs.msg")
        msg.String = FakeMessage
        msg.Bool = FakeMessage
        mic = ModuleType("rosie_interaction.speech_to_text_stream")
        mic.listen_to_microphone = Mock()
        modules = {
            "rclpy": rclpy_module,
            "rclpy.node": node_module,
            "rclpy.executors": executors,
            "std_msgs": std_msgs,
            "std_msgs.msg": msg,
            "rosie_interaction.speech_to_text_stream": mic,
        }
        path = PACKAGE_DIR / "stt_node.py"
        spec = importlib.util.spec_from_file_location("rosie_interaction.test_stt_tuning", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, environment, clear=True), patch.dict(sys.modules, modules):
            spec.loader.exec_module(module)
            return module.STTNode()

    def test_default_cooldown_is_unchanged(self):
        node = self.load_stt({})
        self.assertEqual(node.speech_cooldown, 6.0)

    def test_shorter_cooldown_can_be_selected(self):
        node = self.load_stt({"ROSIE_STT_COOLDOWN_SECONDS": "1.5"})
        self.assertEqual(node.speech_cooldown, 1.5)
        msg = FakeMessage()
        msg.data = False
        with patch("time.monotonic", return_value=100.0):
            node.handle_speaking_status(msg)
        self.assertEqual(node.block_until, 101.5)

    def test_negative_cooldown_is_clamped_to_zero(self):
        node = self.load_stt({"ROSIE_STT_COOLDOWN_SECONDS": "-2"})
        self.assertEqual(node.speech_cooldown, 0.0)


if __name__ == "__main__":
    unittest.main()
