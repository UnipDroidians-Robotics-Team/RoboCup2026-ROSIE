"""Parser and memory behaviour independent of STT/Qwen/ROS 2."""
import unittest
from rosie_interaction.speech_repeat import SpeechRepeat, is_repeat_request


class TestSpeechRepeat(unittest.TestCase):
    def test_recognizes_specific_phrases(self):
        for phrase in (
            "Can you repeat, please?", "Rosie, could you say that again?",
            "I don't understood what you say", "I didn't understand what you said",
            "I didn't catch that", "Hey Rosie, repeat that, please!",
            "What did you say?", "One more time, please",
            "I don't understand what you say"
        ):
            with self.subTest(phrase=phrase):
                self.assertTrue(is_repeat_request(phrase))

    def test_rejects_other_commands_and_ambiguous_statements(self):
        for phrase in ("What?", "Hi", "How are you?", "Repeat the navigation task",
                       "Please pick up the bottle", "I didn't understand the robot rules",
                       "Can you repeat the route to the kitchen?", "", None):
            with self.subTest(phrase=phrase):
                self.assertFalse(is_repeat_request(phrase))

    def test_needs_confirmed_tts_completion(self):
        memory = SpeechRepeat()
        memory.note_requested("Hello")
        self.assertIsNone(memory.replay_text())
        self.assertFalse(memory.note_finished("not the requested speech"))
        self.assertIsNone(memory.replay_text())
        self.assertFalse(memory.note_finished("Hello"))
        self.assertEqual(memory.replay_text(), "Hello")

    def test_repeat_does_not_replace_last_message(self):
        memory = SpeechRepeat()
        memory.note_requested("Hello")
        memory.note_finished("Hello")
        self.assertEqual(memory.replay_text(), "Hello")
        self.assertTrue(memory.note_finished("Hello"))
        self.assertEqual(memory.last_completed, "Hello")
        self.assertEqual(memory.replay_text(), "Hello")

    def test_pending_repeat_cannot_relaunch(self):
        memory = SpeechRepeat()
        memory.note_requested("Hello")
        memory.note_finished("Hello")
        self.assertEqual(memory.replay_text(), "Hello")
        self.assertIsNone(memory.replay_text())


if __name__ == "__main__":
    unittest.main()
