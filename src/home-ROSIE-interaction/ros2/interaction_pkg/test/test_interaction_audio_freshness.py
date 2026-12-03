"""Exercise the actual inference worker with fake HTTP and ROS publishers."""
import queue
import threading
from unittest.mock import Mock, patch

import pytest

from test_interaction_silero_whisper_stt import voice
from test_interaction_stage18_audio import load_audio_node, Message


@pytest.fixture
def stt():
    return load_audio_node('stt_node').STTNode()


def run_worker(stt, segments, effect=None, callback=None, stop=None,
               clock=None, text='Rosie, please stop verbal.'):
    pending = queue.Queue(maxsize=2)
    for segment in segments:
        pending.put_nowait(segment)
    stop = stop or threading.Event()
    clock = clock if clock is not None else [100.0]
    response = Mock(text=text)
    http = Mock()
    def post(*args, **kwargs):
        if effect:
            effect()
        return response
    http.post.side_effect = post
    with patch.object(voice.time, 'monotonic', side_effect=lambda: clock[0]):
        voice.run_inference_worker(
            pending, stop, stt, callback or stt.handle_transcription,
            http, 'http://test/inference', voice.whisper_request_data(),
            voice.DebugAudioRecorder(), lambda: pending.unfinished_tasks > 0,
        )
    assert pending.unfinished_tasks == 0
    return http


def test_audio_busy_discards_new_segments_instead_of_queueing():
    pending = queue.Queue(maxsize=1)
    assert voice.queue_latest_audio(pending, voice.AudioSegment(b'first', 0, 100))
    assert not voice.queue_latest_audio(pending, voice.AudioSegment(b'dropped', 0, 100))
    assert pending.get_nowait().payload == b'first'
    # The slot remains reserved during HTTP, even though the queue is empty.
    assert not voice.queue_latest_audio(pending, voice.AudioSegment(b'also dropped', 0, 100))
    pending.task_done()
    assert pending.empty()
    assert pending.unfinished_tasks == 0
    assert voice.queue_latest_audio(pending, voice.AudioSegment(b'fresh', 0, 101))
    assert pending.get_nowait().payload == b'fresh'
    pending.task_done()


def test_global_prompt_contains_names_and_objects_before_during_and_after_human(stt):
    with patch.dict(voice.os.environ, {'ROSIE_WHISPER_VOCAB_HINT': '1'}):
        for active in (False, True, False):
            stt.handle_human_active(Message(str(active).lower()))
            http = run_worker(stt, [voice.AudioSegment(b'fresh', stt.audio_generation, 100)],
                              callback=Mock(), text='Rosie, my name is Theodore.')
            prompt = http.post.call_args.kwargs['data']['prompt']
            assert prompt == voice.WHISPER_VOCABULARY
            assert 'Theodore' in prompt and 'Charlotte' in prompt
            assert 'Yakult' in prompt and 'dishwasher tab' in prompt
            assert 'Tambaú sauce' in prompt and 'washing machine' in prompt
            assert 'my name is Theodore' not in prompt


def test_disabled_context_stays_empty_during_human(stt):
    stt.handle_human_active(Message('true'))
    with patch.dict(voice.os.environ, {'ROSIE_WHISPER_VOCAB_HINT': '0'}):
        http = run_worker(stt, [voice.AudioSegment(b'fresh', stt.audio_generation, 100)],
                          callback=Mock())
    assert http.post.call_args.kwargs['data']['prompt'] == ''


def test_expired_pending_audio_never_reaches_http_but_fresh_audio_does(stt):
    http = run_worker(stt, [voice.AudioSegment(b'old', 0, 96.9),
                            voice.AudioSegment(b'fresh', 0, 99)])
    http.post.assert_called_once()
    assert http.post.call_args.kwargs['files']['file'][1] == b'fresh'
    stt.text_publisher.publish.assert_called_once()


def test_audio_already_running_is_not_treated_as_queue_wait(stt):
    # The 3 s limit applies before HTTP, not to Whisper's inference duration.
    callback = Mock()
    clock = [100.0]
    run_worker(stt, [voice.AudioSegment(b'fresh', 0, 98)], callback=callback,
               clock=clock, effect=lambda: clock.__setitem__(0, 107.0))
    callback.assert_called_once_with('Rosie, please stop verbal.', audio_generation=0)


@pytest.mark.parametrize('transition', ['speaking', 'mode'])
def test_old_audio_never_reaches_http_after_transition(stt, transition):
    if transition == 'speaking':
        stt.handle_speaking_status(Message(True))
        stt.handle_speaking_status(Message(False))
        stt.block_until = 0
    else:
        stt.handle_verbal_active(Message('true'))
    http = run_worker(stt, [voice.AudioSegment(b'old', 0, 100)])
    http.post.assert_not_called()
    stt.text_publisher.publish.assert_not_called()


@pytest.mark.parametrize('transition', ['speaking', 'mode', 'shutdown'])
def test_inflight_result_cannot_cross_tts_mode_change_or_shutdown(stt, transition):
    stop = threading.Event()
    def change_during_http():
        if transition == 'speaking':
            stt.handle_speaking_status(Message(True))
            stt.handle_speaking_status(Message(False))
            stt.block_until = 0  # Response arrives after cooldown has ended.
        elif transition == 'mode':
            stt.handle_verbal_active(Message('true'))
        else:
            stop.set()
    http = run_worker(stt, [voice.AudioSegment(b'old', 0, 100)],
                      effect=change_during_http, stop=stop)
    http.post.assert_called_once()
    stt.text_publisher.publish.assert_not_called()
    stt.transcript_publisher.publish.assert_not_called()


def test_transition_just_before_callback_is_checked_again_by_stt(stt):
    def deliver(text, **kwargs):
        stt.handle_speaking_status(Message(True))
        stt.handle_speaking_status(Message(False))
        stt.block_until = 0
        stt.handle_transcription(text, **kwargs)
    run_worker(stt, [voice.AudioSegment(b'old', 0, 100)], callback=deliver)
    stt.text_publisher.publish.assert_not_called()


def test_fresh_contextual_reply_still_bypasses_cooldown(stt):
    stt.handle_speaking_status(Message(True))
    stt.handle_speaking_status(Message(False))
    stt.expecting_response = True
    stt.response_expires_at = 200
    stt.block_until = 150
    run_worker(stt, [voice.AudioSegment(b'fresh', stt.audio_generation, 100)], text='Alice')
    stt.text_publisher.publish.assert_called_once()
    assert stt.text_publisher.publish.call_args.args[0].data == 'Alice'


def test_shutdown_does_not_drain_pending_requests(stt):
    pending = queue.Queue(maxsize=2)
    pending.put(voice.AudioSegment(b'old', 0, 100))
    stop = threading.Event()
    stop.set()
    http = Mock()
    voice.run_inference_worker(pending, stop, stt, stt.handle_transcription,
                              http, 'test', {}, voice.DebugAudioRecorder(), lambda: True)
    http.post.assert_not_called()
    voice.clear_pending_audio(pending)
    assert pending.empty() and pending.unfinished_tasks == 0


def test_duplicate_verbal_mode_notification_does_not_expire_fresh_audio(stt):
    stt.handle_verbal_active(Message('true'))
    generation = stt.audio_generation
    stt.handle_verbal_active(Message('true'))
    assert stt.audio_generation == generation
    run_worker(stt, [voice.AudioSegment(b'fresh', generation, 100)])
    stt.text_publisher.publish.assert_called_once()


def test_failed_http_request_does_not_block_next_fresh_segment(stt):
    failures = iter([True, False])
    def fail_once():
        if next(failures):
            raise RuntimeError('HTTP unavailable')
    http = run_worker(stt, [voice.AudioSegment(b'first', 0, 100),
                            voice.AudioSegment(b'second', 0, 100)], effect=fail_once)
    assert http.post.call_count == 2
    stt.text_publisher.publish.assert_called_once()
