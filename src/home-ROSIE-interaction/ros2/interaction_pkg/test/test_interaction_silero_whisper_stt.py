"""Pure-Python smoke tests: no microphone, Whisper, ROS node or model required."""
import importlib.util
import io
import tempfile
import threading
import unittest
import wave
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[1] / "rosie_interaction/silero_whisper_stt.py"
spec = importlib.util.spec_from_file_location("rosie_silero_whisper_test_module", PATH)
voice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(voice)


class PartialRead(io.BytesIO):
    def read(self, size=-1):
        return super().read(min(size, 3))


class TestDebugAudioRecorder(unittest.TestCase):
    def test_disabled_by_default_without_filesystem_access(self):
        with patch.object(voice.tempfile, "mkdtemp") as mkdir:
            self.assertIsNone(voice.DebugAudioRecorder().save(b"audio"))
        mkdir.assert_not_called()

    def test_saves_exact_wav_bytes_and_stops_after_three(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(voice.tempfile, "mkdtemp", return_value=directory):
                recorder = voice.DebugAudioRecorder(enabled=True)
                for index in range(3):
                    payload = voice.wav_bytes([bytes([index, 0]) * 512])
                    path = recorder.save(payload)
                    self.assertEqual(path.read_bytes(), payload)
                    self.assertEqual(path.name, f"segment_{index + 1:03d}.wav")
                self.assertIsNone(recorder.save(b"fourth"))
                self.assertEqual(len(list(Path(directory).glob("*.wav"))), 3)

    def test_new_run_preserves_previous_recordings(self):
        with tempfile.TemporaryDirectory() as directory:
            real_mkdtemp = tempfile.mkdtemp
            def make_directory(**kwargs):
                return real_mkdtemp(prefix=kwargs["prefix"], dir=directory)
            with patch.object(voice.tempfile, "mkdtemp", side_effect=make_directory):
                first = voice.DebugAudioRecorder(enabled=True).save(b"first")
                second = voice.DebugAudioRecorder(enabled=True).save(b"second")
            self.assertNotEqual(first.parent, second.parent)
            self.assertEqual(first.read_bytes(), b"first")
            self.assertEqual(second.read_bytes(), b"second")

    def test_directory_failure_disables_recording_without_raising(self):
        recorder = voice.DebugAudioRecorder(enabled=True)
        with patch.object(voice.tempfile, "mkdtemp", side_effect=OSError("disk full")) as mkdir:
            self.assertIsNone(recorder.save(b"audio"))
            self.assertIsNone(recorder.save(b"more audio"))
        mkdir.assert_called_once()
        self.assertFalse(recorder.enabled)

    def test_file_failure_disables_recording_without_raising(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = voice.DebugAudioRecorder(enabled=True)
            recorder.directory = Path(directory)
            with patch.object(Path, "open", side_effect=OSError("disk full")):
                self.assertIsNone(recorder.save(b"audio"))
            self.assertFalse(recorder.enabled)
            self.assertEqual(recorder.saved, 0)


class TestSileroWhisperHelpers(unittest.TestCase):
    def test_disabled_vocabulary_request_clears_previous_prompt(self):
        enabled = voice.whisper_request_data(True)
        disabled = voice.whisper_request_data(False)
        self.assertIn("Rosie", enabled["prompt"])
        self.assertEqual(disabled, {"response_format": "text", "prompt": ""})
        self.assertEqual(enabled["response_format"], disabled["response_format"])
        self.assertNotEqual(enabled["prompt"], disabled["prompt"])

    def test_competition_vocabulary_enabled_by_default_with_explicit_opt_out(self):
        with patch.dict(voice.os.environ, {}, clear=True):
            self.assertIn("Indaiá Guaraná", voice.whisper_request_data()["prompt"])
        with patch.dict(voice.os.environ, {"ROSIE_WHISPER_VOCAB_HINT": "0"}):
            self.assertEqual(voice.whisper_request_data()["prompt"], "")

    def test_short_reads_are_not_treated_as_end_of_stream(self):
        self.assertEqual(voice.read_exact(PartialRead(b"123456789"), 9), b"123456789")

    def test_early_eof_returns_partial_bytes(self):
        self.assertEqual(voice.read_exact(PartialRead(b"123"), 9), b"123")

    def test_wav_is_pcm16_mono_16k(self):
        pcm = b"\x00\x00" * 512
        with wave.open(io.BytesIO(voice.wav_bytes([pcm])), "rb") as result:
            self.assertEqual(result.getframerate(), 16000)
            self.assertEqual(result.getnchannels(), 1)
            self.assertEqual(result.getsampwidth(), 2)
            self.assertEqual(result.readframes(512), pcm)

    @staticmethod
    def guard(*, speaking=False, expecting=False, expires=0.0, blocked_until=0.0):
        event = threading.Event()
        if speaking:
            event.set()
        return SimpleNamespace(
            speaking_lock=threading.Lock(), speaking_event=event,
            expecting_response=expecting, response_expires_at=expires,
            block_until=blocked_until,
        )

    def test_cooldown_suppresses_ordinary_wake_capture(self):
        node = self.guard(blocked_until=25.0)
        self.assertTrue(voice.capture_is_suppressed(node, now=20.0))

    def test_expected_reply_bypasses_post_tts_cooldown(self):
        node = self.guard(expecting=True, expires=30.0, blocked_until=25.0)
        self.assertFalse(voice.capture_is_suppressed(node, now=20.0))

    def test_expected_reply_never_bypasses_robot_speaking(self):
        node = self.guard(speaking=True, expecting=True,
                          expires=30.0, blocked_until=25.0)
        self.assertTrue(voice.capture_is_suppressed(node, now=20.0))

    def test_expired_expected_reply_no_longer_bypasses_cooldown(self):
        node = self.guard(expecting=True, expires=15.0, blocked_until=25.0)
        self.assertTrue(voice.capture_is_suppressed(node, now=20.0))

    def test_capture_reopens_after_cooldown(self):
        node = self.guard(blocked_until=25.0)
        self.assertFalse(voice.capture_is_suppressed(node, now=25.0))


if __name__ == "__main__":
    unittest.main()
