import unittest
from unittest.mock import patch

from rosie_interaction.interaction_nlu import interpret_text
from rosie_interaction.interaction_pipeline import processar_texto
from rosie_interaction.rosie_identity import responder_identidade


class TestIdentityQuestions(unittest.TestCase):
    def test_identity_fields(self):
        cases = {
            "name": "ROSIE",
            "team": "UnipDroidians",
            "role": "service robot",
            "competition": "RoboCup@Home",
            "origin": "São José dos Campos",
            "unknown": "I don't have that information.",
        }
        for field, expected in cases.items():
            with self.subTest(field=field):
                self.assertIn(expected, responder_identidade(field))

    def test_nlu_identity_quest(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"identity_quest","data":{"field":"team"}}',
        ):
            self.assertEqual(
                interpret_text("Who developed you?"),
                {"intent": "identity_quest", "data": {"field": "team"}},
            )

    def test_identity_does_not_call_question_llm(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"identity_quest","data":{"field":"team"}}',
        ), patch(
            "rosie_interaction.interaction_dispatcher.responder_pergunta"
        ) as general_answer:
            result = processar_texto("Who developed you?")
            self.assertIn("UnipDroidians", result)
            general_answer.assert_not_called()

    def test_general_question_uses_general_llm(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"question","data":{"text":"What is the capital of Brazil?"}}',
        ), patch(
            "rosie_interaction.interaction_dispatcher.responder_pergunta",
            return_value="Brasília.",
        ) as general_answer:
            result = processar_texto("What is the capital of Brazil?")
            self.assertEqual(result, "Brasília.")
            general_answer.assert_called_once_with("What is the capital of Brazil?")

    def test_missing_or_invalid_identity_field_rejected(self):
        for payload in (
            '{"intent":"identity_quest","data":{}}',
            '{"intent":"identity_quest","data":{"field":"captain"}}',
            '{"intent":"identity_quest","data":{"field":23}}',
        ):
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value=payload,
            ):
                self.assertIsNone(interpret_text("Tell me about yourself."))

    def test_unregistered_identity_fact_has_fallback(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"identity_quest","data":{"field":"unknown"}}',
        ):
            self.assertEqual(
                processar_texto("Who is your captain?"),
                "I don't have that information.",
            )
