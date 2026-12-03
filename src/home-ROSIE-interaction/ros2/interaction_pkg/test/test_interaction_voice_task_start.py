"""Explicit voice starts, from raw transcript through routing; no robot motion."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rosie_interaction.procedure_activation import (
    addressed_procedure_start, parse_procedure_command,
)
import test_interaction_procedure_activation as procedure_harness
import test_interaction_stt_reporting as stt_harness


SHORT_NAMES = {
    'verbal': 'verbal_interaction',
    'personal': 'personal_recognition',
    'navigation': 'navigation_follow',
    'objects': 'object_manipulation',
    'restaurant': 'restaurant',
}


@pytest.mark.parametrize('short,procedure', SHORT_NAMES.items())
@pytest.mark.parametrize('prefix', ['Rosie, start ', 'Rose, begin the ', 'Hey Rosy, start ',
                                    'Rules, start ', 'Rossi, begin '])
def test_short_names_require_explicit_start(short, procedure, prefix):
    assert parse_procedure_command(prefix + short) == ('start', procedure)
    assert parse_procedure_command(short) is None


@pytest.mark.parametrize('text', [
    "Someone said Rosie, start verbal.",
    'Tell Rosie to start objects.',
    'Rosie, do not start navigation.',
    'Rosie, never start restaurant.',
    'Rosie, start objects and then restaurant.',
    'Rosie, start verbal if I ask later.',
    'Rosie, what is verbal interaction?',
    'Rosie, the verbal interaction task.',
    'Rose, it starts the verbal interracial test.',
    'action-diverb all-direction task.',
    'Background. Rosie, what is the capital of Brazil?',
    'Background. Rosieville, start verbal.',
    'Background. "Rosie, start verbal."',
    'Background. Start verbal.',
])
def test_recovery_does_not_guess_or_extract_an_unrelated_command(text):
    assert addressed_procedure_start(text) is None


@pytest.fixture
def voice_nodes():
    coordinator = procedure_harness.TestProcedureNode()
    coordinator.setUp()
    stt = stt_harness.TestSTTReporting()
    stt.setUp()
    try:
        node = coordinator.configured_node_for_announcements()
        # Verify routing while keeping all physical execution outside this test.
        node.start_procedure = Mock(return_value=(True, 'Starting'))
        stt.node.text_publisher.publish.side_effect = node.handle_text
        yield stt.node, node, coordinator.pipeline
    finally:
        stt.doCleanups()
        coordinator.doCleanups()


@pytest.mark.parametrize('short,procedure', SHORT_NAMES.items())
@pytest.mark.parametrize('prefix', ['', 'Other people are talking.\n - '])
@pytest.mark.parametrize('alias', ['Rose', 'Rules', 'Rosen', 'Rosey', 'Rossie', 'Rozzy',
                                 'Rosi', 'Rozi', 'Rozie', 'Rossi'])
def test_transcript_routes_each_start_directly_without_qwen(voice_nodes, short, procedure, prefix, alias):
    stt, node, pipeline = voice_nodes
    raw = prefix + alias + ', start ' + short + '.'
    stt.handle_transcription(raw)
    node.start_procedure.assert_called_once_with(procedure)
    pipeline.processar_texto.assert_not_called()
    assert stt.transcript_publisher.publish.call_args.args[0].data == raw
    assert stt.text_publisher.publish.call_args.args[0].data == 'start ' + short + '.'


def test_recovered_start_still_obeys_tts_guard(voice_nodes):
    stt, node, _ = voice_nodes
    stt.handle_speaking_status(SimpleNamespace(data=True))
    stt.handle_transcription('Background. Rosie, start verbal.')
    node.start_procedure.assert_not_called()


def test_contextual_reply_does_not_discard_prefix_to_create_command(voice_nodes):
    stt, node, _ = voice_nodes
    stt.handle_expect_response(SimpleNamespace(data='true'))
    stt.handle_transcription('Background. Rosie, start restaurant.')
    node.start_procedure.assert_not_called()
    assert stt.text_publisher.publish.call_args.args[0].data.startswith('Background.')


def test_recovery_does_not_loosen_verbal_question_gate(voice_nodes):
    stt, node, _ = voice_nodes
    stt.handle_verbal_active(SimpleNamespace(data='true'))
    stt.handle_transcription('Background. Rosie, what is your name?')
    stt.text_publisher.publish.assert_not_called()
    node.start_procedure.assert_not_called()


@pytest.mark.parametrize('already_active', [True, False])
def test_recovered_start_preserves_active_task_and_busy_robot_locks(voice_nodes, already_active):
    stt, node, pipeline = voice_nodes
    node.start_procedure = Mock(wraps=type(node).start_procedure.__get__(node))
    if already_active:
        node.procedures.active = 'verbal_interaction'
    else:
        node.task_controller.is_busy = Mock(return_value=True)
    node.restaurant_executor.start = Mock()
    stt.handle_transcription('Background conversation. Rose, start restaurant.')
    node.start_procedure.assert_called_once_with('restaurant')
    node.restaurant_executor.start.assert_not_called()
    assert node.procedures.active == ('verbal_interaction' if already_active else None)
    pipeline.processar_texto.assert_not_called()


@pytest.mark.parametrize('short,procedure', SHORT_NAMES.items())
@pytest.mark.parametrize('template', [
    'Rosie, please start {}.', 'Rose, could you begin the {} task, please?',
    'Can you start {}?',
])
def test_polite_explicit_start_forms(short, procedure, template):
    assert parse_procedure_command(template.format(short)) == ('start', procedure)


@pytest.mark.parametrize('short,procedure', SHORT_NAMES.items())
@pytest.mark.parametrize('template', ['Rose, stop {}.', 'Please cancel the {} task.'])
def test_named_stop_forms(short, procedure, template):
    assert parse_procedure_command(template.format(short)) == ('stop', procedure)


@pytest.mark.parametrize('active', [None, 'verbal_interaction'])
@pytest.mark.parametrize('text', [
    'start the curve ball.', 'start variables.', 'please begin something.',
    'could you start the verbal interracial test?', 'cancel variables.',
    "don't start restaurant.", 'start verbal and then objects.',
])
def test_unknown_control_never_reaches_qwen_or_counts_a_question(voice_nodes, active, text):
    stt, node, pipeline = voice_nodes
    node.procedures.active = active
    node._answer_verbal_question = Mock()
    node.stop_procedure = Mock()
    node.handle_text(SimpleNamespace(data=text))
    pipeline.processar_texto.assert_not_called()
    node._answer_verbal_question.assert_not_called()
    node.start_procedure.assert_not_called()
    node.stop_procedure.assert_not_called()
    assert node.verbal_session.questions == []
    assert 'task command' in node.speech_publisher.publish.call_args.args[0].data


def test_stop_verbal_actually_ends_session_without_qwen(voice_nodes):
    stt, node, pipeline = voice_nodes
    type(node).start_procedure(node, 'verbal_interaction')
    stt.handle_verbal_active(SimpleNamespace(data='true'))
    node._answer_verbal_question = Mock()
    stt.handle_transcription('Rose, stop verbal.')
    assert not node.verbal_session.active
    assert node.procedures.active is None
    assert node.verbal_session.reason == 'stopped'
    assert node.verbal_session.questions == []
    node._answer_verbal_question.assert_not_called()
    pipeline.processar_texto.assert_not_called()


def test_named_stop_cannot_cancel_a_different_task(voice_nodes):
    stt, node, pipeline = voice_nodes
    node.procedures.active = 'restaurant'
    node.stop_procedure = Mock()
    stt.handle_transcription('Rosie, please stop verbal.')
    node.stop_procedure.assert_not_called()
    assert node.procedures.active == 'restaurant'
    pipeline.processar_texto.assert_not_called()


@pytest.mark.parametrize('text', [
    'What does the word start mean?', 'Who started the Olympic Games?',
    'Tell me the capital of Brazil.', 'How do I cancel a subscription?',
])
def test_question_words_and_requests_still_reach_verbal_answers(voice_nodes, text):
    stt, node, pipeline = voice_nodes
    node.procedures.active = 'verbal_interaction'
    node._answer_verbal_question = Mock()
    node.handle_text(SimpleNamespace(data=text))
    node._answer_verbal_question.assert_called_once_with(text)


def test_stop_following_keeps_existing_navigation_control_path(voice_nodes):
    stt, node, pipeline = voice_nodes
    node.procedures.active = 'navigation_follow'
    node.navigation_follow_executor.operator_requested_stop = Mock(return_value=True)
    stt.handle_transcription('Rosie, stop following me.')
    node.navigation_follow_executor.operator_requested_stop.assert_called_once()
    pipeline.processar_texto.assert_not_called()


@pytest.mark.parametrize('punctuation', ['.', ',', ':', ';', '!', '?'])
@pytest.mark.parametrize('short,procedure', SHORT_NAMES.items())
def test_whisper_punctuation_in_known_controls(short, procedure, punctuation):
    assert parse_procedure_command(f'Please{punctuation} start the {short}.') == ('start', procedure)
    assert parse_procedure_command(f'Please stop{punctuation} {short}.') == ('stop', procedure)


@pytest.mark.parametrize('text', [
    'please do not. stop verbal.', "don't. start verbal.",
    'start verbal. stop restaurant.', 'start. variables.',
    'please start your verbal.', 'tell me. start verbal.',
    'start verbal. if I ask later.',
])
def test_punctuation_never_removes_words_or_guesses_task_names(text):
    assert parse_procedure_command(text) is None


def test_punctuated_stop_ends_verbal_without_counting_a_question(voice_nodes):
    stt, node, pipeline = voice_nodes
    type(node).start_procedure(node, 'verbal_interaction')
    stt.handle_verbal_active(SimpleNamespace(data='true'))
    node._answer_verbal_question = Mock()
    stt.handle_transcription('Rose, please stop. Verbal.')
    assert node.procedures.active is None
    assert node.verbal_session.reason == 'stopped'
    assert node.verbal_session.questions == []
    node._answer_verbal_question.assert_not_called()
    pipeline.processar_texto.assert_not_called()


def test_punctuated_stop_without_wake_does_not_end_verbal(voice_nodes):
    stt, node, _ = voice_nodes
    type(node).start_procedure(node, 'verbal_interaction')
    stt.handle_verbal_active(SimpleNamespace(data='true'))
    stt.handle_transcription('Please stop. Verbal.')
    assert node.procedures.active == 'verbal_interaction'
    stt.text_publisher.publish.assert_not_called()


@pytest.mark.parametrize('alias', ['Rules', 'Rosen', 'Rosey', 'Rossie', 'Rozzy',
                                 'Rosi', 'Rozi', 'Rozie', 'Rossi'])
def test_alias_stop_reaches_task_control_without_qwen(voice_nodes, alias):
    stt, node, pipeline = voice_nodes
    node.procedures.active = 'verbal_interaction'
    node.stop_procedure = Mock(return_value=(True, 'Stopped'))
    stt.handle_transcription(f'{alias}, please stop the verbal.')
    node.stop_procedure.assert_called_once_with()
    pipeline.processar_texto.assert_not_called()


@pytest.mark.parametrize('phrase', [
    'Ruleset, start verbal.', 'Rossiello, start verbal.',
    'Someone said Rules, start verbal.', 'Tell Rosen to start verbal.',
    'Rules, do not start verbal.',
])
def test_new_alias_does_not_create_unaddressed_or_negated_start(voice_nodes, phrase):
    stt, node, _ = voice_nodes
    stt.handle_transcription(phrase)
    node.start_procedure.assert_not_called()


@pytest.mark.parametrize('phrase,expected', [
    ('Rules, start the verbal task.', ('start', 'verbal_interaction')),
    ('Rose, begin the restaurant task.', ('start', 'restaurant')),
    ('Rosie, stop the task.', ('stop', None)),
    ('Rosen, cancel the current task.', ('stop', None)),
    ('Rosie, stop the personal task.', ('stop', 'personal_recognition')),
    ('Rosie, what task are you doing?', ('status', None)),
    ('Rosie, which task is running?', ('status', None)),
    ('Rosie, task status.', ('status', None)),
])
def test_task_and_test_are_equivalent_in_controls(phrase, expected):
    assert parse_procedure_command(phrase) == expected
    assert parse_procedure_command(phrase.replace('task', 'test')) == expected


@pytest.mark.parametrize('text', [
    'Rosie, start the contest.', 'Rosie, start the testing.',
    'Rosie, do not start the verbal test.', 'What is a verbal test?',
])
def test_test_alias_keeps_whole_word_and_explicit_command_matching(text):
    assert parse_procedure_command(text) is None
