import unittest
from unittest.mock import patch

from rosie_interaction.interaction_nlu import interpret_text
from rosie_interaction.interaction_core import processar_mensagem
from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_texto


class TestGreeting(unittest.TestCase):

    def test_simple_greetings_do_not_call_llm(self):
        greetings = ("hello", "hi", "Hi Rosie!", "Hello, Rosie", "Hey Rose.")

        for text in greetings:
            with self.subTest(text=text), patch(
                "rosie_interaction.interaction_nlu.request_completion"
            ) as completion:
                self.assertEqual(
                    interpret_text(text),
                    {"intent": "greeting", "data": {}}
                )
                completion.assert_not_called()

    def test_social_greetings_do_not_call_llm(self):
        cases = (
            ("Hi Rosie, all right?", "wellbeing"),
            ("Rosie, how are you?", "wellbeing"),
            ("How are you?", "wellbeing"),
            ("Hey Rose, how's it going?", "wellbeing"),
            ("Rosie, are you okay?", "wellbeing"),
            ("Good morning, Rosie!", "morning"),
            ("Rosie, good afternoon", "afternoon"),
            ("Good evening, Rosie", "evening"),
            ("Hey Rosie, what's up?", "casual"),
        )
        for text, kind in cases:
            with self.subTest(text=text), patch(
                "rosie_interaction.interaction_nlu.request_completion"
            ) as completion:
                self.assertEqual(
                    interpret_text(text),
                    {"intent": "greeting", "data": {"kind": kind}}
                )
                completion.assert_not_called()

    def test_social_greetings_are_spoken(self):
        cases = (
            ("Hi Rosie, all right?", "I'm doing well, thanks for asking! How can I help you?"),
            ("Rosie, how are you?", "I'm doing well, thanks for asking! How can I help you?"),
            ("Good morning Rosie", "Good morning! How can I help you?"),
            ("Good afternoon", "Good afternoon! How can I help you?"),
            ("Good evening", "Good evening! How can I help you?"),
            ("Rosie, what's up?", "Hey there! I'm ready to help. What's on your mind?"),
        )
        for text, answer in cases:
            with self.subTest(text=text), patch(
                "rosie_interaction.interaction_nlu.request_completion"
            ) as completion:
                self.assertEqual(processar_texto(text), answer)
                completion.assert_not_called()

    def test_social_greeting_is_not_a_command(self):
        for text in (
            "Hi Rosie, I'm Salomão",
            "Rosie, how are you? Go to the kitchen",
            "Rosie, are you ready to pick up a cup?",
            "All right",
        ):
            with self.subTest(text=text), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value='{"intent":"unknown","data":{}}'
            ) as completion:
                self.assertIsNone(interpret_text(text))
                completion.assert_called_once()

    def test_core_rejects_unrecognized_greeting_kinds(self):
        self.assertEqual(
            processar_mensagem({"intent": "greeting", "data": {"kind": "unsupported"}}),
            {"intent": "greeting"}
        )

    def test_greeting_core(self):
        self.assertEqual(
            processar_mensagem({"intent": "greeting", "data": {}}),
            {"intent": "greeting"}
        )

    def test_greeting_is_spoken_without_llm(self):
        with patch("rosie_interaction.interaction_nlu.request_completion") as completion:
            self.assertEqual(processar_texto("hello"), "Hi! How can I help you?")
            completion.assert_not_called()

    def test_introduction_is_not_treated_as_simple_greeting(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"register_person","data":{"name":"Salomão"}}'
        ) as completion:
            self.assertEqual(
                interpret_text("Hi Rosie, I'm Salomão"),
                {"intent": "register_person", "data": {"name": "Salomão"}}
            )
            self.assertTrue(completion.called)
            messages = completion.call_args.args[0]
            self.assertIn("I'm Salomão", next(msg["content"] for msg in messages if msg["role"] == "user"))

    def test_register_person_without_requester_is_unavailable(self):
        self.assertEqual(
            executar_guide({"intent": "register_person", "name": "Salomão"}),
            "Registration is unavailable right now."
        )

    def test_incomplete_register_person_stays_invalid(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"register_person","data":{"name":""}}'
        ):
            self.assertIsNone(interpret_text("Please register me"))

    def test_not_a_greeting(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"unknown","data":{}}'
        ) as completion:
            self.assertIsNone(interpret_text("I'm tired"))
            completion.assert_called_once()


if __name__ == "__main__":
    unittest.main()
