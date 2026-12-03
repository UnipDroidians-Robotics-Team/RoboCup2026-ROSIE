"""Independent, bounded audio branch; no ROS graph or microphone required."""
import threading
from unittest.mock import Mock

import pytest

from rosie_interaction.doorbell_audio import (
    DoorbellDetector, DoorbellWindow, WINDOW_BYTES, HOP_BYTES,
)


def test_one_event_per_guest_and_no_old_or_unarmed_event():
    now = [10.0]
    gate = DoorbellWindow(clock=lambda: now[0])
    token = gate.update(1)
    event = dict(token=token, captured_at=10.0, label='Doorbell', score=0.9)
    assert gate.accept(event)
    assert not gate.accept(event)
    assert gate.update(1) == ''
    gate.update(None)
    assert not gate.accept(event)
    gate.update(2)
    assert not gate.accept(event)
    event['token'] = gate.token
    now[0] += 3
    assert not gate.accept(event)


@pytest.mark.parametrize('change', [dict(label='Speech'), dict(score=float('nan')),
                                    dict(captured_at=float('nan')), dict(captured_at=11),
                                    dict(score=1.1)])
def test_invalid_events_cannot_reach_human(change):
    gate = DoorbellWindow(clock=lambda: 10.0)
    token = gate.update(1)
    event = dict(token=token, captured_at=10.0, label='Doorbell', score=0.9)
    assert not gate.accept({**event, **change})


def test_non_speech_pcm_reaches_model_and_requires_consecutive_hits():
    # Zero PCM is intentionally not voice: branch must not consult Silero.
    classified, emitted = threading.Event(), threading.Event()
    scores = iter([0.9, 0.1, 0.9, 0.9])
    events = []
    def classify(pcm):
        assert pcm == bytes(WINDOW_BYTES)
        result = {'Doorbell': next(scores)}
        classified.set()
        return result
    def emit(event):
        events.append(event)
        emitted.set()
    detector = DoorbellDetector(classify, emit, pytest.fail)
    try:
        for index in range(4):
            classified.clear()
            detector.feed(bytes(WINDOW_BYTES if index == 0 else HOP_BYTES), 'guest-1')
            assert classified.wait(1)
        assert emitted.wait(1)
        detector.feed(bytes(WINDOW_BYTES), 'guest-1')
        assert len(events) == 1
        assert events[0]['token'] == 'guest-1'
    finally:
        detector.close()


def test_slow_worker_retains_only_latest_window_and_disarm_invalidates_result():
    started, release = threading.Event(), threading.Event()
    emit = Mock()
    def classify(pcm):
        started.set()
        assert release.wait(2)
        return {'Doorbell': 0.99}
    detector = DoorbellDetector(classify, emit, pytest.fail, hits=1)
    try:
        detector.feed(bytes(WINDOW_BYTES), 'guest-1')
        assert started.wait(1)
        for _ in range(200):
            detector.feed(bytes(HOP_BYTES), 'guest-1')
        assert len(detector.audio) == WINDOW_BYTES
        assert len(detector.pending[0]) == WINDOW_BYTES
        detector.feed(b'', '')
        assert detector.pending is None
        release.set()
    finally:
        release.set()
        detector.close()
    emit.assert_not_called()


def test_no_work_when_disarmed():
    classify = Mock()
    detector = DoorbellDetector(classify, Mock(), pytest.fail)
    try:
        for _ in range(100):
            detector.feed(bytes(1024), '')
        assert not detector.audio
        assert detector.pending is None
    finally:
        detector.close()
    classify.assert_not_called()


def test_model_error_disables_only_doorbell():
    warned = threading.Event()
    detector = DoorbellDetector(Mock(side_effect=RuntimeError('bad model')), Mock(),
                                lambda _: warned.set())
    try:
        detector.feed(bytes(WINDOW_BYTES), 'guest-1')
        assert warned.wait(1)
        assert detector.failed
        detector.feed(bytes(WINDOW_BYTES), 'guest-1')
        assert not detector.audio
    finally:
        detector.close()


def test_missing_model_keeps_speech_available(monkeypatch):
    from rosie_interaction.doorbell_ros import create_doorbell_branch
    monkeypatch.setenv('ROSIE_DOORBELL_ENABLED', '1')
    monkeypatch.setenv('ROSIE_YAMNET_MODEL', '/nonexistent/yamnet.tflite')
    node = Mock()
    assert create_doorbell_branch(node) is None
    node.get_logger().warning.assert_called_once()
    node.create_publisher.assert_not_called()


def test_tts_and_expired_lease_disarm_branch(monkeypatch):
    from rosie_interaction.doorbell_ros import DoorbellBranch
    from types import SimpleNamespace
    import rosie_interaction.doorbell_ros as bridge
    branch = DoorbellBranch.__new__(DoorbellBranch)
    branch.lock = threading.Lock()
    branch.node = SimpleNamespace(speaking_lock=threading.Lock(),
                                 speaking_event=threading.Event(), block_until=0)
    branch.detector = Mock()
    branch.token, branch.expires = 'guest-1', 12
    monkeypatch.setattr(bridge.time, 'monotonic', lambda: 10)
    branch.feed(b'audio')
    branch.detector.feed.assert_called_with(b'audio', 'guest-1')
    branch.node.speaking_event.set()
    branch.feed(b'audio')
    branch.detector.feed.assert_called_with(b'audio', '')
    branch.node.speaking_event.clear()
    branch.node.block_until = 11
    branch.feed(b'audio')
    branch.detector.feed.assert_called_with(b'audio', '')
    branch.node.block_until = 0
    branch.expires = 9
    branch.feed(b'audio')
    branch.detector.feed.assert_called_with(b'audio', '')


def test_microphone_tap_precedes_silero_even_when_no_voice(monkeypatch, tmp_path):
    import io
    import sys
    import numpy as np
    from types import SimpleNamespace as NS
    from rosie_interaction import silero_whisper_stt as voice
    from rosie_interaction import doorbell_ros
    order = []
    class Session:
        def run(self, *args):
            order.append('silero_rejected_voice')
            return np.zeros((1, 1)), np.zeros((2, 1, 128))
    monkeypatch.setitem(sys.modules, 'onnxruntime', NS(
        SessionOptions=NS, InferenceSession=lambda *a, **kw: Session()))
    monkeypatch.setitem(sys.modules, 'rclpy', NS(ok=lambda: True))
    model = tmp_path / 'silero.onnx'
    model.touch()
    monkeypatch.setenv('ROSIE_SILERO_MODEL', str(model))
    branch = NS(feed=lambda _: order.append('yamnet_audio'), close=Mock())
    monkeypatch.setattr(doorbell_ros, 'create_doorbell_branch', lambda _: branch)
    mic = NS(stdout=io.BytesIO(bytes(voice.CHUNK * 2 * 3)), poll=lambda: 0,
             wait=lambda **kw: 0)
    monkeypatch.setattr(voice, 'microphone_capture_command', lambda: (['fake'], 'test'))
    monkeypatch.setattr(voice.subprocess, 'Popen', lambda *a, **kw: mic)
    class Guard:
        speaking_event = threading.Event()
        speaking_lock = threading.Lock()
        block_until = response_expires_at = audio_generation = 0
        expecting_response = False
        def callback(self, *args, **kw):
            pytest.fail('Silence must not be sent as a command')
    with pytest.raises(RuntimeError, match='Microphone capture stopped'):
        voice.rosie_listen_to_microphone(Guard().callback)
    assert order == ['yamnet_audio', 'silero_rejected_voice'] * 3
    branch.close.assert_called_once()
