"""Preserve task announcements in order, without overlap or false completion."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import patch

from test_interaction_stage18_audio import load_audio_node, Message


def test_overlapping_speech_is_played_in_order_without_microphone_gap():
    module = load_audio_node('tts_node')
    node = module.TTSSubscriber()
    node.use_persistent = False
    entered, release = threading.Event(), threading.Event()
    errors, played = [], []
    def play(*args, **kwargs):
        text = json.loads(kwargs['input'])['text'] if 'input' in kwargs else args[0][-1]
        played.append(text)
        if text == 'First.':
            entered.set()
            assert release.wait(3)
        return SimpleNamespace(stdout=json.dumps({'ok': True, 'playback_started_at': 123.0}))
    def first():
        try:
            node.receive_speech(Message('First.'))
        except BaseException as exc:
            errors.append(exc)
    with patch.object(module.subprocess, 'run', side_effect=play) as render:
        worker = threading.Thread(target=first)
        worker.start()
        try:
            assert entered.wait(1)
            node.receive_speech(Message("Sorry, I couldn't register you."))
            node.handle_timed_speech(Message(json.dumps({
                'text': 'Please look at my camera.', 'request_id': 'waiting'})))
            node.receive_speech(Message('Last.'))
            render.assert_called_once()
            assert [c.args[0].data for c in node.speaking_publisher.publish.call_args_list] == [True]
            node.speech_finished_publisher.publish.assert_not_called()
            node.timing_publisher.publish.assert_not_called()
        finally:
            release.set()
            worker.join(3)
        assert not worker.is_alive() and not errors
        assert played == ['First.', "Sorry, I couldn't register you.",
                          'Please look at my camera.', 'Last.']
        assert [c.args[0].data for c in node.speech_finished_publisher.publish.call_args_list] == played
        assert [c.args[0].data for c in node.speaking_publisher.publish.call_args_list] == [True, False]
        report = json.loads(node.timing_publisher.publish.call_args.args[0].data)
        assert report == {'request_id': 'waiting', 'ok': True, 'playback_started_at': 123.0}
        # An announcement delivered late by DDS must still be spoken.
        node.receive_speech(Message('Late DDS sample.'), SimpleNamespace(source_timestamp=1))
        assert played[-1] == 'Late DDS sample.'
        assert not node._pending_speech and not node._speech_active


def test_procedure_followup_from_completion_joins_buffer_without_deadlock():
    module = load_audio_node('tts_node')
    node = module.TTSSubscriber()
    node.use_persistent = False
    def next_announcement(msg):
        if msg.data == 'I will turn.':
            node.receive_speech(Message('I will count the people.'))
    node.speech_finished_publisher.publish.side_effect = next_announcement
    with patch.object(module.subprocess, 'run') as render:
        node.receive_speech(Message('I will turn.'))
    assert render.call_count == 2
    assert [c.args[0].data for c in node.speaking_publisher.publish.call_args_list] == [True, False]
    assert [c.args[0].data for c in node.speech_finished_publisher.publish.call_args_list] == [
        'I will turn.', 'I will count the people.']


def test_playback_failure_releases_slot_without_success_or_replay():
    module = load_audio_node('tts_node')
    node = module.TTSSubscriber()
    node.use_persistent = False
    with patch.object(module.subprocess, 'run', side_effect=TimeoutError('TTS stalled')):
        node.receive_speech(Message('Failed.'))
    node.speech_finished_publisher.publish.assert_not_called()
    with patch.object(module.subprocess, 'run') as render:
        node.receive_speech(Message('New request.'))
    render.assert_called_once()
    assert node.speech_finished_publisher.publish.call_args.args[0].data == 'New request.'


def test_failed_playback_does_not_drop_the_next_announcement():
    module = load_audio_node('tts_node')
    node = module.TTSSubscriber()
    node.use_persistent = False
    played = []
    def play(*args, **kwargs):
        played.append(args[0][-1])
        if len(played) == 1:
            node.receive_speech(Message('Registration failed. Please try again.'))
            raise TimeoutError('Piper failed')
    with patch.object(module.subprocess, 'run', side_effect=play):
        node.receive_speech(Message('Starting registration.'))
    assert played == ['Starting registration.', 'Registration failed. Please try again.']
    assert [c.args[0].data for c in node.speech_finished_publisher.publish.call_args_list] == [played[1]]
    assert [c.args[0].data for c in node.speaking_publisher.publish.call_args_list] == [True, False]
    assert not node._speech_active
