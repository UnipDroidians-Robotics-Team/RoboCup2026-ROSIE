"""Replay the reported failures without robot motion or model/server dependencies."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from rosie_interaction.interaction_nlu import interpret_text
from rosie_interaction.interaction_pipeline import processar_texto
from rosie_interaction.question_response import responder_pergunta


@pytest.mark.parametrize('question', [
    'What is the capital of Brazil?',
    'Which planet is known as the red planet?',
    'How many days are there in the year?',
    'What is the largest ocean on the Earth?',
    'How many slides does a triangle have?',
    'In which country are the pyramids of Gaza located?',
    'At what temperature does water freeze?',
    "Who wrote Don't Cuz Mojo?",
])
def test_general_questions_skip_classification_and_keep_original_subject(question):
    nav, vision, manip = Mock(), Mock(), Mock()
    with patch('rosie_interaction.interaction_nlu.request_completion') as classify, \
         patch('rosie_interaction.interaction_dispatcher.responder_pergunta',
               return_value='Factual answer.') as answer:
        assert processar_texto(question, nav, vision, manip) == 'Factual answer.'
    classify.assert_not_called()
    answer.assert_called_once_with(question)
    assert not nav.mock_calls and not vision.mock_calls and not manip.mock_calls


@pytest.mark.parametrize('field', ['origin', 'team', 'name'])
def test_model_cannot_assign_robot_biography_to_an_unmatched_question(field):
    question = 'Tell me where the pyramids are located.'
    with patch('rosie_interaction.interaction_nlu.request_completion',
               return_value=json.dumps({'intent': 'identity_quest', 'data': {'field': field}})):
        assert interpret_text(question) == {'intent': 'question', 'data': {'text': question}}


def test_classifier_cannot_rewrite_subject_of_question():
    question = 'Tell me who wrote this book.'
    with patch('rosie_interaction.interaction_nlu.request_completion',
               return_value=json.dumps({'intent': 'question', 'data': {'text': 'Who created you?'}})):
        assert interpret_text(question)['data']['text'] == question


@pytest.mark.parametrize('question,field', [
    ('Who developed you?', 'team'), ('Where are you from?', 'origin'),
    ('Who is your captain?', 'unknown'),
])
def test_robot_identity_is_determined_from_original_text(question, field):
    with patch('rosie_interaction.interaction_nlu.request_completion') as classify:
        assert interpret_text(question) == {'intent': 'identity_quest', 'data': {'field': field}}
    classify.assert_not_called()


@pytest.mark.parametrize('text', [
    'Go to the kitchen', 'Where is the bottle?', 'How many people are in this room?',
    'Can you pick up the cup?', 'What is on the table?', 'Stop following me',
])
def test_physical_requests_still_reach_existing_classifier(text):
    with patch('rosie_interaction.interaction_nlu.request_completion', return_value=None) as classify:
        interpret_text(text)
    classify.assert_called_once()


@pytest.mark.parametrize('competition', [False, True])
@pytest.mark.parametrize('question', [
    'What is the cap tower of Brazil?', 'How many meters are there in an hour?',
    'What is the largest continent in Bay Area?', 'How many legs does a spider lose?',
    'How many sides does a treble have?', 'What is the off-shore language of Brazil?',
])
def test_non_thinking_preserves_answer_rules_and_unmodified_question(question, competition):
    answer = 'This response is delivered without the experimental sentence filter. It is not replaced with an uncertainty message.'
    response = SimpleNamespace(read=lambda: json.dumps({'choices': [{
        'message': {'content': answer}, 'finish_reason': 'stop'}]}).encode(), close=lambda: None)
    with patch('rosie_interaction.question_response.request.urlopen', return_value=response) as http:
        assert responder_pergunta(question, competition=competition) == answer
    http.assert_called_once()
    payload = json.loads(http.call_args.args[0].data)
    assert payload['messages'][1]['content'] == question
    assert 'max_tokens' not in payload
    assert 'max_completion_tokens' not in payload
    assert 'temperature' not in payload
    assert payload['chat_template_kwargs']['enable_thinking'] is False
    prompt = payload['messages'][0]['content']
    assert 'English' in prompt
    assert 'UnipDroidians' in prompt
    assert 'unrecognized' not in prompt and 'at most 30 words' not in prompt
    if competition:
        assert 'one short, clear English sentence' in prompt
    else:
        assert 'accurately and briefly in English' in prompt
