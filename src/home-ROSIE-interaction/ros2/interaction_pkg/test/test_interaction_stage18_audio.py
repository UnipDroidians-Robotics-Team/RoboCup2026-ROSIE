"""Stage 18 audio contracts: mocked transport, no microphone/Piper needed."""

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


PACKAGE_DIR = Path(__file__).resolve().parents[1] / "rosie_interaction"


class Message:
    def __init__(self, data=None):
        self.data = data


class FakeNode:
    def __init__(self, name):
        self.publishers = {}

    def create_publisher(self, msg_type, name, qos):
        publisher = Mock()
        self.publishers[name] = publisher
        return publisher

    def create_subscription(self, *args):
        return Mock()

    def get_logger(self):
        return Mock()


def load_audio_node(filename):
    rclpy = ModuleType("rclpy")
    rclpy_node = ModuleType("rclpy.node")
    rclpy_node.Node = FakeNode
    rclpy_executors = ModuleType("rclpy.executors")
    rclpy_executors.ExternalShutdownException = RuntimeError
    std_msgs = ModuleType("std_msgs")
    std_msgs_msg = ModuleType("std_msgs.msg")
    std_msgs_msg.String = Message
    std_msgs_msg.Bool = Message
    microphone = ModuleType("rosie_interaction.speech_to_text_stream")
    microphone.listen_to_microphone = Mock()
    dependencies = {
        "rclpy": rclpy,
        "rclpy.node": rclpy_node,
        "rclpy.executors": rclpy_executors,
        "std_msgs": std_msgs,
        "std_msgs.msg": std_msgs_msg,
        "rosie_interaction.speech_to_text_stream": microphone,
    }
    spec = importlib.util.spec_from_file_location(
        "rosie_interaction.stage18_" + filename, PACKAGE_DIR / (filename + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, dependencies):
        spec.loader.exec_module(module)
    return module


class TestPiperTTSContract(unittest.TestCase):
    def setUp(self):
        self.module = load_audio_node("tts_node")
        self.node = self.module.TTSSubscriber()

    def speaking(self):
        return [call.args[0].data for call in
                self.node.publishers["/rosie/interaction/speaking"].publish.call_args_list]

    def finished(self):
        return self.node.publishers["/rosie/interaction/speech_finished"].publish

    def test_success_emits_true_then_false_and_exact_finished_text(self):
        with patch.object(self.module.subprocess, "run") as run:
            self.node.handle_speech_request(Message("  Hello, operator.  "))
        self.assertEqual(self.speaking(), [True, False])
        self.assertEqual(self.finished().call_args.args[0].data, "Hello, operator.")
        argv = run.call_args.args[0]
        self.assertEqual(argv[-1], "Hello, operator.")
        self.assertEqual(run.call_args.kwargs["timeout"], 45)
        self.assertTrue(run.call_args.kwargs["check"])

    def test_empty_text_does_not_start_piper_or_fake_speaking(self):
        with patch.object(self.module.subprocess, "run") as run:
            self.node.handle_speech_request(Message("   "))
        run.assert_not_called()
        self.assertEqual(self.speaking(), [])
        self.finished().assert_not_called()

    def test_nonzero_piper_exit_clears_speaking_without_success(self):
        with patch.object(self.module.subprocess, "run", side_effect=
                          subprocess.CalledProcessError(1, "piper")):
            self.node.handle_speech_request(Message("Hello"))
        self.assertEqual(self.speaking(), [True, False])
        self.finished().assert_not_called()

    def test_timeout_clears_speaking_without_success(self):
        with patch.object(self.module.subprocess, "run", side_effect=
                          subprocess.TimeoutExpired("piper", 45)):
            self.node.handle_speech_request(Message("Hello"))
        self.assertEqual(self.speaking(), [True, False])
        self.finished().assert_not_called()

    def test_missing_piper_python_clears_speaking_without_crashing(self):
        with patch.object(self.module.subprocess, "run", side_effect=
                          FileNotFoundError("piper python absent")):
            self.node.handle_speech_request(Message("Hello"))
        self.assertEqual(self.speaking(), [True, False])
        self.finished().assert_not_called()

    def test_system_resource_error_clears_speaking(self):
        with patch.object(self.module.subprocess, "run", side_effect=
                          PermissionError("not executable")):
            self.node.handle_speech_request(Message("Hello"))
        self.assertEqual(self.speaking(), [True, False])
        self.finished().assert_not_called()

    def test_ctrl_c_during_tts_shutdown_does_not_mask_interrupt(self):
        speaking = self.node.publishers["/rosie/interaction/speaking"].publish

        def interrupt_during_playback(*args, **kwargs):
            speaking.side_effect = RuntimeError("publisher's context is invalid")
            raise KeyboardInterrupt

        with patch.object(self.module.subprocess, "run", side_effect=interrupt_during_playback):
            with patch.object(self.module.rclpy, "ok", return_value=False, create=True):
                with self.assertRaises(KeyboardInterrupt):
                    self.node.handle_speech_request(Message("Hello"))

        self.assertEqual([call.args[0].data for call in speaking.call_args_list],
                         [True, False])
        self.finished().assert_not_called()

    def test_cleanup_publisher_error_is_not_hidden_while_ros_is_active(self):
        speaking = self.node.publishers["/rosie/interaction/speaking"].publish

        def finish_with_broken_publisher(*args, **kwargs):
            speaking.side_effect = RuntimeError("unexpected publisher failure")

        with patch.object(self.module.subprocess, "run", side_effect=finish_with_broken_publisher):
            with patch.object(self.module.rclpy, "ok", return_value=True, create=True):
                with self.assertRaisesRegex(RuntimeError, "unexpected publisher failure"):
                    self.node.handle_speech_request(Message("Hello"))

        # Playback completed before the buffered-speech idle notification failed.
        self.finished().assert_called_once()
        self.assertEqual(self.finished().call_args.args[0].data, "Hello")

    def test_python_path_is_configurable(self):
        with patch.dict(os.environ, {"ROSIE_TTS_PYTHON": "/tmp/rosie-tts-venv/bin/python"}):
            with patch.object(self.module.subprocess, "run") as run:
                self.node.handle_speech_request(Message("Hello"))
        self.assertEqual(run.call_args.args[0][0], "/tmp/rosie-tts-venv/bin/python")


class TestWhisperSTTContract(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, {"ROSIE_STT_COOLDOWN_SECONDS": "6.0",
                                    "ROSIE_STT_VERBAL_COOLDOWN_SECONDS": "0.5"}):
            self.module = load_audio_node("stt_node")
            self.node = self.module.STTNode()

    def commands(self):
        pub = self.node.publishers["/rosie/interaction/text"].publish
        return [call.args[0].data for call in pub.call_args_list]

    def test_wake_word_required_outside_procedure(self):
        self.node.handle_transcription("Bring me a glass of water")
        self.assertEqual(self.commands(), [])
        self.node.handle_transcription("Rosie, bring me a glass of water")
        self.assertEqual(self.commands(), ["bring me a glass of water"])

    def test_verbal_requires_wake_word_for_each_question(self):
        self.node.handle_verbal_active(Message("true"))
        self.node.handle_transcription("What is the capital of Brazil?")
        self.assertEqual(self.commands(), [])
        self.node.handle_transcription("Rosie, What is the capital of Brazil?")
        self.assertEqual(self.commands(), ["What is the capital of Brazil?"])
        self.node.handle_verbal_active(Message("false"))
        self.node.handle_transcription("What is two plus two?")
        self.assertEqual(self.commands(), ["What is the capital of Brazil?"])

    def test_tts_speaking_blocks_verbal_microphone_feedback(self):
        self.node.handle_verbal_active(Message("true"))
        self.node.handle_speaking_status(Message(True))
        self.node.handle_transcription("Rosie, what is the capital of Brazil?")
        self.assertEqual(self.commands(), [])

    def test_verbal_after_tts_uses_shorter_cooldown(self):
        with patch.object(self.module.time, "monotonic", return_value=100.0):
            self.node.handle_verbal_active(Message("true"))
            self.node.handle_speaking_status(Message(True))
            self.node.handle_speaking_status(Message(False))
            self.assertEqual(self.node.block_until, 100.5)

    def test_contextual_reply_bypasses_cooldown_but_not_speaking(self):
        with patch.object(self.module.time, "monotonic", return_value=100.0):
            self.node.block_until = 106.0
            self.node.handle_expect_response(Message("true"))
            self.node.handle_transcription("My name is Alex")
        self.assertEqual(self.commands(), ["My name is Alex"])

    def test_no_command_or_transcript_during_speaking(self):
        self.node.handle_speaking_status(Message(True))
        self.node.handle_transcription("Hi Rosie")
        self.assertEqual(self.commands(), [])
        self.node.publishers["/rosie/interaction/transcript"].publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
