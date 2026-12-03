"""The speech endpoint must never narrate the Qwen reasoning channel."""
import json
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from rosie_interaction.question_response import responder_pergunta


@pytest.mark.parametrize('competition', [False, True])
@pytest.mark.parametrize('content,expected', [
    ('The blue whale.', 'The blue whale.'),
    ('<think>Compare mammal sizes.</think> The blue whale.', 'The blue whale.'),
    ('<think>Unfinished reasoning', None),
    ('<think>Reasoning only.</think>', None),
    (None, None),
    ('', None),
])
def test_only_final_answer_is_spoken(content, expected, competition):
    response = SimpleNamespace(read=lambda: json.dumps({'choices': [{'message': {
        'content': content, 'reasoning_content': 'Private reasoning, not speech.'}}]}).encode(),
        close=lambda: None)
    with patch('rosie_interaction.question_response.request.urlopen', return_value=response) as http:
        answer = responder_pergunta("What's is the largest mammal in the earth?",
                                    timeout=4.0, competition=competition)
    assert answer == expected
    assert http.call_args.kwargs['timeout'] == 4.0
    payload = json.loads(http.call_args.args[0].data)
    assert payload['chat_template_kwargs']['enable_thinking'] is False
    assert 'max_tokens' not in payload
