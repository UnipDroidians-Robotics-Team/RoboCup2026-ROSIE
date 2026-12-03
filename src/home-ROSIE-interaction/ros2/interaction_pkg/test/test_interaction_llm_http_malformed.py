"""Malformed HTTP completions must never interrupt the interaction loop."""

import unittest
from unittest.mock import patch

from rosie_interaction.llm_client import request_completion
from rosie_interaction.question_response import responder_pergunta


class _Response:
    def __init__(self, body):
        self.body = body
        self.closed = False

    def read(self):
        return self.body

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class TestMalformedLLMResponses(unittest.TestCase):
    def test_completion_returns_none_for_invalid_json(self):
        with patch('rosie_interaction.llm_client.request.urlopen', return_value=_Response(b'garbled')):
            self.assertIsNone(request_completion([{'role': 'user', 'content': 'test'}]))

    def test_completion_returns_none_for_missing_choices(self):
        with patch('rosie_interaction.llm_client.request.urlopen', return_value=_Response(b'{"choices": []}')):
            self.assertIsNone(request_completion([]))

    def test_completion_returns_none_for_non_text_content(self):
        with patch('rosie_interaction.llm_client.request.urlopen', return_value=_Response(b'{"choices": [{"message": {"content": null}}]}')):
            self.assertIsNone(request_completion([]))

    def test_question_returns_none_for_invalid_json_and_closes_response(self):
        response = _Response(b'broken')
        with patch('rosie_interaction.question_response.request.urlopen', return_value=response):
            self.assertIsNone(responder_pergunta('question'))
        self.assertTrue(response.closed)

    def test_question_returns_none_for_missing_choices(self):
        response = _Response(b'{"choices": []}')
        with patch('rosie_interaction.question_response.request.urlopen', return_value=response):
            self.assertIsNone(responder_pergunta('question'))
        self.assertTrue(response.closed)

    def test_question_still_returns_valid_text(self):
        response = _Response(b'{"choices": [{"message": {"content": "Brasilia"}}]}')
        with patch('rosie_interaction.question_response.request.urlopen', return_value=response):
            self.assertEqual(responder_pergunta('question'), 'Brasilia')
        self.assertTrue(response.closed)


if __name__ == '__main__':
    unittest.main()
