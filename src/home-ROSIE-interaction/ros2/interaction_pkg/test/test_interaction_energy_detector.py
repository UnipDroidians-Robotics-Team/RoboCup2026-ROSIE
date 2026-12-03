import struct
from unittest.mock import patch
import pytest
from rosie_interaction.energy_detector import energy_thresholds, rms_level


def test_silence_and_voice_levels():
    with patch.dict('os.environ', {'ROSIE_ENERGY_START_DBFS': '-40', 'ROSIE_ENERGY_END_DBFS': '-45'}):
        start, end = energy_thresholds()
    assert rms_level(b'\x00\x00' * 512) < end
    assert rms_level(struct.pack('<512h', *([1000, -1000] * 256))) > start
    assert end < rms_level(struct.pack('<512h', *([250] * 512))) < start


@pytest.mark.parametrize('start,end', [('nan', '-45'), ('-40', 'inf'), ('-50', '-40')])
def test_invalid_thresholds(start, end):
    with patch.dict('os.environ', {'ROSIE_ENERGY_START_DBFS': start, 'ROSIE_ENERGY_END_DBFS': end}):
        with pytest.raises(ValueError):
            energy_thresholds()


def test_energy_backend_runs_without_onnx_or_model(monkeypatch):
    import io
    import sys
    import threading
    from types import SimpleNamespace
    from rosie_interaction import silero_whisper_stt as voice
    monkeypatch.setitem(sys.modules, 'onnxruntime', None)
    monkeypatch.setitem(sys.modules, 'rclpy', SimpleNamespace(ok=lambda: False))
    monkeypatch.setenv('ROSIE_SILERO_MODEL', '/nonexistent/silero.onnx')
    mic = SimpleNamespace(stdout=io.BytesIO(), poll=lambda: 0, wait=lambda **kw: 0)
    monkeypatch.setattr(voice, 'microphone_capture_command', lambda: (['fake'], 'test'))
    monkeypatch.setattr(voice.subprocess, 'Popen', lambda *a, **kw: mic)
    class Guard:
        speaking_event = threading.Event()
        speaking_lock = threading.Lock()
        block_until = response_expires_at = audio_generation = 0
        expecting_response = False
        def callback(self, text, **kwargs):
            raise AssertionError('No audio supplied')
    voice.rosie_listen_to_microphone(Guard().callback, detector='energy')
