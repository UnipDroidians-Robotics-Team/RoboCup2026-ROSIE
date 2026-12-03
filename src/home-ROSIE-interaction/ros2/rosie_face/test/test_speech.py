"""The mouth follows TTS state, including missing/reordered text callbacks."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rosie_face.speech import SpeechAnimation


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.speech = SpeechAnimation()

    def test_text_waits_for_bool_and_false_closes_mouth_immediately(self):
        self.speech.request('Olá, eu sou a Rosie!')
        self.assertEqual(self.speech.mouth_shape(100.), 'REST')
        self.speech.set_speaking(True, 100.)
        shapes = {self.speech.mouth_shape(100.+i*.13) for i in range(10)}
        self.assertGreater(len(shapes), 1)
        self.speech.set_speaking(False, 101.)
        self.assertEqual(self.speech.mouth_shape(101.), 'REST')

    def test_bool_without_text_still_animates(self):
        self.speech.set_speaking(True, 100.)
        self.assertNotEqual(self.speech.mouth_shape(100.), self.speech.mouth_shape(100.13))
        self.assertNotEqual(self.speech.mouth_shape(150.), 'REST')

    def test_bool_before_text_uses_late_text_for_active_utterance(self):
        self.speech.set_speaking(True, 100.)
        self.speech.request('Ó')
        self.assertEqual(self.speech.mouth_shape(100.), 'O')
        self.assertEqual(len(self.speech.pending), 0)

    def test_queued_requests_follow_separate_speaking_intervals(self):
        self.speech.request('á')
        self.speech.request('é')
        self.speech.set_speaking(True, 100.)
        self.assertEqual(self.speech.mouth_shape(100.), 'A')
        self.speech.set_speaking(False, 101.)
        self.speech.set_speaking(True, 102.)
        self.assertEqual(self.speech.mouth_shape(102.), 'E')

    def test_new_text_during_speech_does_not_replace_current_request(self):
        self.speech.request('á')
        self.speech.set_speaking(True, 100.)
        self.speech.request('ó')
        self.assertEqual(self.speech.mouth_shape(100.), 'A')
        self.speech.set_speaking(False, 101.)
        self.speech.set_speaking(True, 102.)
        self.assertEqual(self.speech.mouth_shape(102.), 'O')

    def test_repeated_true_does_not_restart_animation(self):
        self.speech.request('á')
        self.speech.set_speaking(True, 100.)
        before = self.speech.mouth_shape(100.13)
        self.speech.set_speaking(True, 100.13)
        self.assertEqual(self.speech.mouth_shape(100.13), before)

    def test_empty_requests_do_not_take_the_next_speaking_interval(self):
        self.speech.request('  ')
        self.speech.request('é')
        self.speech.set_speaking(True, 100.)
        self.assertEqual(self.speech.mouth_shape(100.), 'E')


if __name__ == '__main__':
    unittest.main()
