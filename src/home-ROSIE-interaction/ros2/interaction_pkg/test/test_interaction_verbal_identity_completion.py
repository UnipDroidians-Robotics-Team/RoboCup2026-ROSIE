"""Identity uses registered facts; completion waits for final TTS acknowledgement."""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from rosie_interaction.question_response import responder_pergunta
from rosie_interaction.rosie_identity import ROSIE_FACTS
import test_interaction_stage13_verbal as harness


@pytest.mark.parametrize('competition', [False, True])
@pytest.mark.parametrize('question,expected', [
    ('Who created you?', 'UnipDroidians'),
    ('Who developed you?', 'UnipDroidians'),
    ('Who built ROSIE?', 'UnipDroidians'),
    ('Who were you created by?', 'UnipDroidians'),
    ('What is your team name?', 'UnipDroidians'),
    ('Who are your developers?', 'UnipDroidians'),
    ('Where are you from?', ROSIE_FACTS['origin']),
    ('Which university are you from?', ROSIE_FACTS['origin']),
    ('Where do you come from?', ROSIE_FACTS['origin']),
    ('Which university developed you?', ROSIE_FACTS['origin']),
    ('What is your name?', ROSIE_FACTS['name']),
    ('Who are you?', ROSIE_FACTS['name']),
    ('What kind of robot are you?', ROSIE_FACTS['role']),
    ('Which competition do you participate in?', ROSIE_FACTS['competition']),
    ('Who is your captain?', "I don't have that information."),
    ('What is your birthday?', "I don't have that information."),
])
def test_self_facts_are_returned_without_http(question, expected, competition):
    with patch('rosie_interaction.question_response.request.urlopen') as http:
        assert expected in responder_pergunta(question, competition=competition)
    http.assert_not_called()


@pytest.mark.parametrize('question', [
    'Who created Python?', 'Where is Edinburgh?',
    'What is the largest planet in our solar system?',
])
def test_other_entities_and_general_questions_still_use_qwen(question):
    response = SimpleNamespace(
        read=lambda: json.dumps({'choices': [{'message': {'content': 'General answer.'}}]}).encode(),
        close=lambda: None,
    )
    with patch('rosie_interaction.question_response.request.urlopen', return_value=response) as http:
        assert responder_pergunta(question, competition=True) == 'General answer.'
    payload = json.loads(http.call_args.args[0].data)
    assert 'UnipDroidians' in payload['messages'][0]['content']
    assert 'UNIP' in payload['messages'][0]['content']
    assert 'max_tokens' not in payload
    assert payload['chat_template_kwargs']['enable_thinking'] is False
    assert 'English' in payload['messages'][0]['content']


@pytest.fixture
def trial():
    h = harness.TestVerbalNode()
    h.setUp()
    try:
        h.node.start_procedure('verbal_interaction')
        yield h
    finally:
        h.doCleanups()


def said(node):
    return [call.args[0].data for call in node.speech_publisher.publish.call_args_list]


def test_sixth_answer_finishes_before_single_completion_announcement(trial):
    node = trial.node
    trial.qwen.side_effect = [f'Answer {i}.' for i in range(1, 7)]
    for i in range(1, 7):
        node.handle_text(SimpleNamespace(data=f'Question {i}?'))
        if i < 6:
            node._speech_finished(SimpleNamespace(data=f'Answer {i}.'))
    assert said(node)[-1] == 'Answer 6.'
    assert not any('has ended' in text for text in said(node))
    assert len(node.verbal_session.questions) == 6
    assert node.procedures.active is None
    node._speech_finished(SimpleNamespace(data='Unrelated speech.'))
    assert said(node)[-1] == 'Answer 6.'
    node._speech_finished(SimpleNamespace(data='Answer 6.'))
    expected = 'Verbal Interaction is complete. All six questions have been processed.'
    assert said(node)[-1] == expected
    node._speech_finished(SimpleNamespace(data='Answer 6.'))
    node._finish_verbal('six_questions')
    assert said(node).count(expected) == 1
    node.reporting.record_verbal_run.assert_called_once()
    assert node.verbal_session.snapshot()['questions'][-1]['answer'] == 'Answer 6.'


def test_unanswered_sixth_question_still_announces_end(trial):
    node = trial.node
    trial.qwen.return_value = None
    for i in range(6):
        node.handle_text(SimpleNamespace(data=f'Question {i}?'))
    assert said(node)[-1] == 'Verbal Interaction is complete. All six questions have been processed.'
    assert all(item['status'] == 'unanswered' for item in node.verbal_session.questions)


@pytest.mark.parametrize('answer_playing', [False, True])
def test_time_limit_announcement_waits_only_for_pending_answer(trial, answer_playing):
    node = trial.node
    if answer_playing:
        node.handle_text(SimpleNamespace(data='Where is Brazil?'))
    node.verbal_session.started_at -= 301
    node._verbal_tick()
    expected = 'The time limit has been reached. Verbal Interaction is incomplete.'
    if answer_playing:
        assert expected not in said(node)
        node._speech_finished(SimpleNamespace(data=trial.qwen.return_value))
    assert said(node).count(expected) == 1
    node._verbal_tick()
    assert said(node).count(expected) == 1


def test_manual_stop_announces_once_and_never_claims_six_questions(trial):
    node = trial.node
    node.handle_text(SimpleNamespace(data='Where is Brazil?'))
    node.stop_procedure()
    node._speech_finished(SimpleNamespace(data=trial.qwen.return_value))
    assert said(node).count('Verbal Interaction has ended.') == 1
    assert not any('All six' in text for text in said(node))


def test_old_completion_does_not_announce_end_of_new_trial(trial):
    node = trial.node
    for i in range(6):
        node.handle_text(SimpleNamespace(data=f'Question {i}?'))
    old_answer = trial.qwen.return_value
    node.start_procedure('verbal_interaction')
    node._speech_finished(SimpleNamespace(data=old_answer))
    assert not any('has ended' in text for text in said(node))
    assert node.verbal_session.active


def test_identity_questions_count_and_report_the_registered_answer(trial):
    node = trial.node
    trial.qwen.side_effect = responder_pergunta
    with patch('rosie_interaction.question_response.request.urlopen') as http:
        node.handle_text(SimpleNamespace(data='Who created you?'))
        node.handle_text(SimpleNamespace(data='Where are you from?'))
    http.assert_not_called()
    assert len(node.verbal_session.questions) == 2
    assert 'UnipDroidians' in node.verbal_session.questions[0]['answer']
    assert ROSIE_FACTS['origin'] in node.verbal_session.questions[1]['answer']
