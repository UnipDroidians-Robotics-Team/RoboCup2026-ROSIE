"""Ensure person intent validation is consistent between the NLU and Core."""

import unittest
from unittest.mock import patch

from rosie_interaction.interaction_nlu import interpret_text


class TestPersonIntentConsistency(unittest.TestCase):
    def test_follow_person_without_name_is_valid(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"follow_person","data":{"name":""}}',
        ):
            self.assertEqual(
                interpret_text("Follow me"),
                {"intent": "follow_person", "data": {"name": ""}},
            )

    def test_register_person_requires_nonempty_name(self):
        invalid_responses = (
            '{"intent":"register_person","data":{}}',
            '{"intent":"register_person","data":{"name":""}}',
            '{"intent":"register_person","data":{"name":"   "}}',
        )
        for response in invalid_responses:
            with self.subTest(response=response), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value=response,
            ):
                self.assertIsNone(interpret_text("Register this person"))


if __name__ == "__main__":
    unittest.main()
