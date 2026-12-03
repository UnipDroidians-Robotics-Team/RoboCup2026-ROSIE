"""STT text evidence tests, no microphone or Whisper model required."""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


class Node:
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


class Text:
    def __init__(self):
        self.data = None


class TestSTTReporting(unittest.TestCase):

    def setUp(self):
        rclpy = ModuleType('rclpy')
        node = ModuleType('rclpy.node')
        node.Node = Node
        executors = ModuleType('rclpy.executors')
        executors.ExternalShutdownException = RuntimeError
        messages = ModuleType('std_msgs.msg')
        messages.String = Text
        messages.Bool = Text
        mic = ModuleType('rosie_interaction.speech_to_text_stream')
        mic.listen_to_microphone = Mock()
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy,
            'rclpy.node': node,
            'rclpy.executors': executors,
            'std_msgs': ModuleType('std_msgs'),
            'std_msgs.msg': messages,
            'rosie_interaction.speech_to_text_stream': mic,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'stt_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.test_stt_reporting_local', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = module.STTNode()

    def test_hello_produces_transcript_and_command(self):
        self.node.handle_transcription('Hi Rosie')
        raw = self.node.publishers['/rosie/interaction/transcript'].publish.call_args.args[0]
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(raw.data, 'Hi Rosie')
        self.assertEqual(command.data, 'hello')

    def test_human_requires_wake_even_inside_context_repeat_or_dialogue_windows(self):
        self.node.handle_human_active(type('Msg', (), {'data': 'true'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'true'})())
        self.node.handle_repeat_window(type('Msg', (), {'data': 'hello'})())
        for text in ('my name is Oliver', 'repeat', 'Rosie'):
            self.node.handle_transcription(text)
        self.node.text_publisher.publish.assert_not_called()
        self.node.wake_only_publisher.publish.assert_not_called()
        self.node.handle_transcription('Rosie, my name is Oliver')
        self.assertEqual(self.node.text_publisher.publish.call_args.args[0].data, 'my name is Oliver')

    def test_inspection_exit_requires_wake_even_in_dialogue_window(self):
        self.node.handle_inspection_active(type('Msg', (), {'data': 'true'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        for text in ('exit the arena', 'Rosie', 'yes'):
            self.node.handle_transcription(text)
        self.node.text_publisher.publish.assert_not_called()
        self.node.wake_only_publisher.publish.assert_not_called()
        self.node.handle_transcription('Rosie, exit the arena')
        self.assertEqual(self.node.text_publisher.publish.call_args.args[0].data, 'exit the arena')

    def test_human_gate_requires_wake_even_for_start(self):
        self.node.handle_human_active(type('Msg', (), {'data': 'true'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'true'})())
        self.node.handle_transcription('start')
        self.node.text_publisher.publish.assert_not_called()
        self.node.handle_transcription('Rosie, start')
        self.assertEqual(self.node.text_publisher.publish.call_args.args[0].data, 'start')

    def test_laundry_requires_wake_even_inside_context_window(self):
        self.node.handle_laundry_active(type('Msg', (), {'data': 'true'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        for text in ('stop laundry', 'Rosie', 'cancel'):
            self.node.handle_transcription(text)
        self.node.text_publisher.publish.assert_not_called()
        self.node.handle_transcription('Rosie, stop laundry')
        self.assertEqual(self.node.text_publisher.publish.call_args.args[0].data, 'stop laundry')
        self.node.handle_laundry_active(type('Msg', (), {'data': 'false'})())
        self.assertFalse(self.node.laundry_active)

    def test_gpsr_requires_wake_even_inside_context_window(self):
        self.node.handle_gpsr_active(type('Msg', (), {'data': 'true'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'true'})())
        for text in ('go to kitchen', 'Rosie', 'count forks', 'yes'):
            self.node.handle_transcription(text)
        self.node.text_publisher.publish.assert_not_called()
        self.node.handle_transcription('Rosie, yes')
        self.assertEqual(self.node.text_publisher.publish.call_args.args[0].data, 'yes')
        self.node.handle_gpsr_active(type('Msg', (), {'data': 'false'})())
        self.assertFalse(self.node.gpsr_active)

    def test_greeting_with_wake_word_sends_social_question(self):
        self.node.handle_transcription('Rosie, how are you?')
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data, 'how are you?')

    def test_good_morning_rosie_without_extra_command(self):
        self.node.handle_transcription('Good morning, Rosie!')
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data.lower(), 'good morning')

    def test_good_morning_rosie_with_command(self):
        self.node.handle_transcription('Good morning Rosie, how are you?')
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data, 'how are you?')

    def test_isolated_rosie_emits_only_wake_event(self):
        self.node.handle_transcription('Rosie!')
        self.node.publishers['/rosie/interaction/wake_only'].publish.assert_called_once()
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_wake_only_during_verbal_task_does_not_request_greeting(self):
        self.node.handle_verbal_active(type('Msg', (), {'data': 'true'})())
        self.node.handle_transcription('Rosie')
        self.node.publishers['/rosie/interaction/wake_only'].publish.assert_not_called()

    def test_dialogue_accepts_exactly_one_unprefixed_followup(self):
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        self.node.handle_transcription('What is your team?')
        self.node.handle_transcription('What is your name?')
        publish = self.node.publishers['/rosie/interaction/text'].publish
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(publish.call_args.args[0].data, 'What is your team?')

    def test_dialogue_window_expires_without_starting_a_command(self):
        import time
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        self.node.dialogue_expires_at = time.monotonic() - 0.1
        self.node.handle_transcription('Start the restaurant task')
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_dialogue_never_bypasses_speaking_or_cooldown(self):
        import time
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        self.node.block_until = time.monotonic() + 3.0
        self.node.handle_transcription('What is your team?')
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()
        self.node.block_until = 0.0
        self.node.handle_speaking_status(type('Msg', (), {'data': True})())
        self.node.handle_transcription('What is your team?')
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_dialogue_does_not_replace_personal_recognition_response(self):
        self.node.handle_expect_response(type('Msg', (), {'data': 'true'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        self.assertEqual(self.node.dialogue_expires_at, 0.0)
        self.node.handle_transcription('Alex')
        self.assertEqual(self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0].data,
                         'Alex')

    def test_dialogue_is_cancelled_by_explicit_false(self):
        self.node.handle_expect_response(type('Msg', (), {'data': 'dialogue'})())
        self.node.handle_expect_response(type('Msg', (), {'data': 'false'})())
        self.node.handle_transcription('What is your team?')
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_raw_transcript_is_not_audio(self):
        self.node.handle_transcription('Hi Rosie, I am Alice')
        raw = self.node.publishers['/rosie/interaction/transcript'].publish.call_args.args[0]
        self.assertIsInstance(raw.data, str)
        self.assertEqual(raw.data, 'Hi Rosie, I am Alice')

    def test_no_wake_keeps_recognition_log_but_no_command(self):
        self.node.handle_transcription('The microphone recognized some words')
        self.node.publishers['/rosie/interaction/transcript'].publish.assert_called_once()
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_does_not_log_robot_speech_during_block(self):
        self.node.speaking_event.set()
        self.node.handle_transcription('Hi Rosie')
        self.node.publishers['/rosie/interaction/transcript'].publish.assert_not_called()
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_expected_reply_does_not_require_wake_word(self):
        self.node.handle_expect_response(type("Msg", (), {"data": "true"})())
        self.node.handle_transcription("Alice")
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data, "Alice")

    def test_expected_reply_bypasses_post_tts_cooldown_not_speaking(self):
        import time
        self.node.block_until = time.monotonic() + 30
        self.node.handle_expect_response(type("Msg", (), {"data": "true"})())
        self.node.handle_transcription("My name is Alice")
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data, "My name is Alice")

    def test_expected_reply_never_captures_rosies_own_speech(self):
        self.node.handle_expect_response(type("Msg", (), {"data": "true"})())
        self.node.speaking_event.set()
        self.node.handle_transcription("I'm Rosie")
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_expected_reply_is_one_shot(self):
        self.node.handle_expect_response(type("Msg", (), {"data": "true"})())
        self.node.handle_transcription("Alice")
        self.node.handle_transcription("Bob")
        self.assertEqual(self.node.publishers['/rosie/interaction/text'].publish.call_count, 1)

    def test_expected_reply_can_be_cancelled(self):
        self.node.handle_expect_response(type("Msg", (), {"data": "true"})())
        self.node.handle_expect_response(type("Msg", (), {"data": "false"})())
        self.node.handle_transcription("Alice")
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_repeat_without_wake_only_inside_recent_speech_window(self):
        import time
        self.node.handle_repeat_window(Text())
        self.node.handle_transcription("Can you repeat, please?")
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data, "Can you repeat, please?")
        self.node.publishers['/rosie/interaction/text'].publish.reset_mock()
        self.node.repeat_expires_at = time.monotonic() - 0.1
        self.node.handle_transcription("Can you repeat, please?")
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_repeat_window_does_not_bypass_wake_for_other_commands(self):
        self.node.handle_repeat_window(Text())
        self.node.handle_transcription("Go to the kitchen")
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()
        self.node.handle_transcription("Rosie, can you repeat please?")
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        self.assertEqual(command.data, "can you repeat please?")

    def test_repeat_does_not_capture_rosies_speech(self):
        self.node.handle_repeat_window(Text())
        self.node.speaking_event.set()
        self.node.handle_transcription("Can you repeat please")
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_empty_recognition_does_not_publish(self):
        self.node.handle_transcription(' ')
        self.node.publishers['/rosie/interaction/transcript'].publish.assert_not_called()

    def test_wake_word_whisper_aliases_are_accepted(self):
        for alias in ("Rosie", "Rose", "Rosy", "Rozy", "Hey Rozy"):
            with self.subTest(alias=alias):
                self.node.publishers['/rosie/interaction/text'].publish.reset_mock()
                self.node.handle_transcription(f"{alias}, who are you?")
                command = self.node.publishers[
                    '/rosie/interaction/text'
                ].publish.call_args.args[0]
                self.assertEqual(command.data, "who are you?")

    def test_similar_words_do_not_trigger_wake(self):
        for phrase in (
            "Rosieville, who are you?", "Rosyland, who are you?",
            "Rozyland, who are you?", "Roses, who are you?",
            "Who are you, Rosie?", "Who are you?"
        ):
            with self.subTest(phrase=phrase):
                self.node.publishers['/rosie/interaction/text'].publish.reset_mock()
                self.node.handle_transcription(phrase)
                self.node.publishers[
                    '/rosie/interaction/text'
                ].publish.assert_not_called()

    def test_no_command_leaks_during_speech_with_alias(self):
        self.node.speaking_event.set()
        self.node.handle_transcription('Rozy, who are you?')
        self.node.publishers[
            '/rosie/interaction/text'
        ].publish.assert_not_called()

    def test_wake_word_only_still_creates_recognition_log(self):
        self.node.handle_transcription('Rosie')
        self.node.publishers['/rosie/interaction/transcript'].publish.assert_called_once()
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()


if __name__ == '__main__':
    unittest.main()

class TestEmbeddedWake(TestSTTReporting):
    def test_prefix_is_excluded_but_raw_evidence_is_preserved(self):
        with patch.dict('os.environ', {'ROSIE_STT_WAKE_ANYWHERE': '1'}):
            self.node.handle_transcription('Background conversation. Rosie, pick up the bottle.')
        command = self.node.publishers['/rosie/interaction/text'].publish.call_args.args[0]
        raw = self.node.publishers['/rosie/interaction/transcript'].publish.call_args.args[0]
        self.assertEqual(command.data, 'pick up the bottle.')
        self.assertTrue(raw.data.startswith('Background conversation.'))

    def test_no_wake_no_command(self):
        with patch.dict('os.environ', {'ROSIE_STT_WAKE_ANYWHERE': '1'}):
            self.node.handle_transcription('The primroses are blooming.')
        self.node.publishers['/rosie/interaction/text'].publish.assert_not_called()
