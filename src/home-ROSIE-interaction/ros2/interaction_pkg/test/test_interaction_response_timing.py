"""Microphone -> queue -> STT -> interaction -> TTS -> task PDF contracts."""
import json
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from test_interaction_automatic_reports import node, recorder, pdf_text
from test_interaction_stage18_audio import load_audio_node, Message
from test_interaction_audio_freshness import run_worker, voice


@pytest.fixture
def timed_node(node, monkeypatch):
    # The legacy ROS fixture's String does not support ROS keyword arguments.
    monkeypatch.setitem(node.handle_timed_text.__func__.__globals__, 'String', Message)
    node.timed_speech_publisher = Mock()
    node._test_clock = [96.0]
    import time
    monkeypatch.setattr(time, 'monotonic', lambda: node._test_clock[0])
    node.verbal_session.clock = lambda: node._test_clock[0]
    node.start_procedure('verbal_interaction')
    return node


def question(node, identifier='q1', end=90.0):
    node._test_clock[0] = end + 6.0
    node.handle_timed_text(Message(json.dumps({
        'text': 'What is the capital of Brazil?', 'request_id': identifier,
        'speech_end': end})))


def playback(node, identifier='q1', start=97.25, ok=True):
    if type(start) in (int, float) and start < float('inf'):
        node._test_clock[0] = max(node._test_clock[0], start + 1)
    node._speech_timing(Message(json.dumps({
        'request_id': identifier, 'ok': ok, 'playback_started_at': start})))


def test_audio_timestamp_survives_queue_whisper_and_stt(monkeypatch):
    monkeypatch.setenv('ROSIE_VOICE_TIMING', '1')
    stt = load_audio_node('stt_node').STTNode()
    clock = [100.0]
    run_worker(stt, [voice.AudioSegment(b'audio', 0, 98.0, 97.4)], clock=clock,
               effect=lambda: clock.__setitem__(0, 105.0))
    data = json.loads(stt.timed_text_publisher.publish.call_args.args[0].data)
    assert data['speech_end'] == 97.4  # Includes 0.6 endpoint + 2 queue + 5 Whisper.
    assert data['text'] == 'please stop verbal.'
    assert data['request_id']
    assert stt.text_publisher.publish.call_args.args[0].data == data['text']


def test_full_response_time_is_not_generation_or_playback_duration(timed_node, tmp_path):
    question(timed_node)
    item = timed_node.verbal_session.questions[0]
    assert item['latency_seconds'] is None
    assert item['timing_status'] == 'pending'
    assert item['generation_seconds'] < 1
    # Report arrives after the entire answer finishes, but carries its onset.
    playback(timed_node)
    assert item['latency_seconds'] == 7.25
    playback(timed_node, start=999)  # Duplicate must not change the measured value.
    assert item['latency_seconds'] == 7.25
    timed_node.stop_procedure()
    files = list(tmp_path.rglob('*.pdf'))
    assert len(files) == 1 and 'VerbalInteraction' in files[0].name
    assert 'Response time: 7.250 s' in pdf_text(files[0])


def test_sixth_answer_pdf_waits_for_tts_and_keeps_order(timed_node, tmp_path):
    for i in range(6):
        question(timed_node, f'q{i}', 90 + i)
    assert not list(tmp_path.rglob('*.pdf'))
    assert timed_node.reporting.export_completed_reports() == []
    for i in reversed(range(1, 6)):
        playback(timed_node, f'q{i}', 97.25 + i)
    assert not list(tmp_path.rglob('*.pdf'))
    playback(timed_node, 'q0', 97.25)
    files = list(tmp_path.rglob('*.pdf'))
    assert len(files) == 1
    assert pdf_text(files[0]).count('Response time: 7.250 s') == 6
    assert len(timed_node.reporting.verbal_runs()) == 1  # Stable rowid during updates.


@pytest.mark.parametrize('start,ok', [(None, False), (float('nan'), True),
                                     (float('inf'), True), (89.0, True)])
def test_missing_or_failed_playback_never_reports_zero(timed_node, tmp_path, start, ok):
    question(timed_node)
    playback(timed_node, start=start, ok=ok)
    timed_node.stop_procedure()
    item = timed_node.verbal_session.questions[0]
    assert item['latency_seconds'] is None
    assert 'Response time: unavailable' in pdf_text(next(tmp_path.rglob('*.pdf')))


def test_late_result_cannot_modify_next_run(timed_node, tmp_path):
    question(timed_node, 'old')
    timed_node.stop_procedure()
    timed_node.start_procedure('verbal_interaction')
    question(timed_node, 'new', 95)
    playback(timed_node, 'old')
    assert timed_node.verbal_session.questions[0]['latency_seconds'] is None
    assert len(list(tmp_path.rglob('*.pdf'))) == 1
    playback(timed_node, 'new', 100)
    timed_node.stop_procedure()
    assert len(list(tmp_path.rglob('*.pdf'))) == 2


def test_shutdown_flushes_pending_measurements_as_unavailable(timed_node, tmp_path):
    question(timed_node)
    timed_node.stop_procedure()
    assert not list(tmp_path.rglob('*.pdf'))
    timed_node._finalize_report_on_shutdown()
    assert 'Response time: unavailable' in pdf_text(next(tmp_path.rglob('*.pdf')))
    assert not timed_node._pending_exports


@pytest.mark.parametrize('persistent', [False, True])
@pytest.mark.parametrize('success', [False, True])
def test_tts_reports_actual_worker_timestamp_in_both_modes(monkeypatch, persistent, success):
    monkeypatch.setenv('ROSIE_TTS_PERSISTENT', '0')
    module = load_audio_node('tts_node')
    tts = module.TTSSubscriber()
    tts.use_persistent = persistent
    tts.worker = Mock()
    tts.worker.poll.return_value = None
    reply = {'ok': success, 'playback_started_at': 97.25, 'error': 'failed'}
    with patch.object(tts, '_read_worker_reply', return_value=reply), \
         patch.object(tts, '_stop_worker'), \
         patch.object(module.subprocess, 'run', return_value=SimpleNamespace(
             stdout=json.dumps({'ready': True}) + '\n' + json.dumps(reply))):
        tts.handle_timed_speech(Message(json.dumps({'text': 'Answer', 'request_id': 'q1'})))
    sent = json.loads(tts.timing_publisher.publish.call_args.args[0].data)
    assert sent == {'request_id': 'q1', 'ok': success,
                    'playback_started_at': 97.25 if success else None}
    assert tts.speech_finished_publisher.publish.called == success


def test_timing_mode_consumes_only_timed_topic(timed_node, monkeypatch):
    # /text remains plain for observers; exactly one command path is subscribed.
    monkeypatch.setenv('ROSIE_VOICE_TIMING', '1')
    from test_interaction_stage13_verbal import FakeROSNode, TestVerbalNode
    harness = TestVerbalNode()
    harness.setUp()
    try:
        with patch.object(FakeROSNode, 'create_subscription', return_value=Mock()) as subscribe:
            instance = type(harness.node)()
        topics = [call.args[1] for call in subscribe.call_args_list]
        assert '/rosie/interaction/timed_text' in topics
        assert '/rosie/interaction/text' not in topics
    finally:
        harness.doCleanups()


def test_missing_tts_result_expires_without_losing_the_report(timed_node, tmp_path):
    question(timed_node)
    timed_node.stop_procedure()
    timed_node._pending_voice['q1']['expires_at'] = 0
    timed_node._verbal_tick()
    assert not timed_node._pending_voice
    assert 'Response time: unavailable' in pdf_text(next(tmp_path.rglob('*.pdf')))


def test_second_speech_is_not_mistaken_for_first_answer(timed_node):
    timed_node._voice_context = {'request_id': 'q1', 'speech_end': 90}
    timed_node.say('Answer')
    timed_node.say('Task has ended')
    timed_node._voice_context = None
    timed_node.timed_speech_publisher.publish.assert_called_once()
    assert timed_node.speech_publisher.publish.call_args.args[0].data == 'Task has ended'


def test_legacy_text_never_mislabels_qwen_duration_as_response_time(timed_node, tmp_path):
    timed_node._answer_verbal_question('Legacy question')
    timed_node.stop_procedure()
    assert 'Response time: unavailable' in pdf_text(next(tmp_path.rglob('*.pdf')))


def test_playback_timestamp_is_after_synthesis_and_before_playback_finishes(tmp_path, monkeypatch):
    monkeypatch.setenv('ROSIE_TTS_OUTPUT', str(tmp_path / 'speech.wav'))
    events = []
    clock = [100.0]
    def synthesize(text, wav):
        events.append('synthesize')
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b'\0\0' * 160)
        clock[0] = 102.0
    piper = SimpleNamespace(PiperVoice=SimpleNamespace(
        load=lambda _: SimpleNamespace(synthesize_wav=synthesize, config=SimpleNamespace(length_scale=1.0))))
    path = Path(__file__).resolve().parents[1] / 'rosie_interaction/text_to_speech.py'
    spec = importlib.util.spec_from_file_location('tts_boundary_test', path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'piper': piper}):
        spec.loader.exec_module(module)
    player = Mock()
    player.__enter__ = Mock(return_value=player)
    player.__exit__ = Mock(return_value=False)
    def launch(*args, **kwargs):
        events.append('launch')
        return player
    def wait():
        events.append('finish')
        clock[0] = 115.0
        return 0
    player.wait.side_effect = wait
    stamps = []
    def onset(value):
        events.append('onset')
        stamps.append(value)
    with patch.object(module.subprocess, 'Popen', side_effect=launch), \
         patch.object(module.time, 'monotonic', side_effect=lambda: clock[0]):
        assert module.speak('Answer', on_playback_started=onset)
    assert events == ['synthesize', 'launch', 'onset', 'finish']
    assert stamps == [102.0]  # Does not count 13 seconds of spoken answer.


@pytest.mark.parametrize('start,expected', [(100.0, 'answered'), (100.001, 'timeout')])
def test_ten_second_limit_uses_playback_onset(timed_node, tmp_path, start, expected):
    question(timed_node, end=90)
    playback(timed_node, start=start)
    item = timed_node.verbal_session.questions[0]
    assert item['status'] == expected
    assert item['latency_seconds'] == round(start - 90, 3)
    timed_node.stop_procedure()
    assert expected in pdf_text(next(tmp_path.rglob('*.pdf')))


def test_qwen_gets_only_budget_remaining_after_audio_pipeline(timed_node, monkeypatch):
    responder = Mock(return_value='Answer')
    monkeypatch.setitem(timed_node._answer_verbal_question.__func__.__globals__,
                        'responder_pergunta', responder)
    question(timed_node, end=90)  # Six seconds already consumed before Qwen.
    assert responder.call_args.kwargs['timeout'] == 4.0


def test_failed_playback_does_not_claim_answered(timed_node):
    question(timed_node)
    playback(timed_node, start=None, ok=False)
    assert timed_node.verbal_session.questions[0]['status'] == 'unverified'
