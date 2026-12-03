import unittest

from rosie_interaction.interaction_core import processar_mensagem


class TestPersonIntents(unittest.TestCase):
    def test_follow_person_without_name(self):
        message = {"intent": "follow_person", "data": {}}
        self.assertEqual(
            processar_mensagem(message),
            {"intent": "follow_person", "name": ""},
        )

    def test_follow_person_with_name(self):
        message = {"intent": "follow_person", "data": {"name": "Alice"}}
        self.assertEqual(
            processar_mensagem(message),
            {"intent": "follow_person", "name": "Alice"},
        )

    def test_follow_person_trims_name(self):
        message = {"intent": "follow_person", "data": {"name": "  Alice  "}}
        self.assertEqual(
            processar_mensagem(message),
            {"intent": "follow_person", "name": "Alice"},
        )

    def test_register_person_requires_name(self):
        message = {"intent": "register_person", "data": {"name": "Alice"}}
        self.assertEqual(
            processar_mensagem(message),
            {"intent": "register_person", "name": "Alice"},
        )

    def test_register_person_rejects_blank_name(self):
        for name in ("", "  "):
            with self.subTest(name=name):
                message = {"intent": "register_person", "data": {"name": name}}
                self.assertIsNone(processar_mensagem(message))

    def test_register_person_rejects_missing_name(self):
        message = {"intent": "register_person", "data": {}}
        self.assertIsNone(processar_mensagem(message))

    def test_person_intents_reject_invalid_name_type(self):
        for intent in ("follow_person", "register_person"):
            for name in (None, 123, ["Alice"]):
                with self.subTest(intent=intent, name=name):
                    message = {"intent": intent, "data": {"name": name}}
                    self.assertIsNone(processar_mensagem(message))

    def test_person_intents_reject_invalid_data(self):
        for intent in ("follow_person", "register_person"):
            for data in (None, "Alice", 42, []):
                with self.subTest(intent=intent, data=data):
                    message = {"intent": intent, "data": data}
                    self.assertIsNone(processar_mensagem(message))


if __name__ == "__main__":
    unittest.main()
