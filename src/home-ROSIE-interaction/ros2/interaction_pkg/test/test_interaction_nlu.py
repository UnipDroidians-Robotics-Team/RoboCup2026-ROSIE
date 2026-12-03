import json
import unittest
from unittest.mock import patch

from rosie_interaction.interaction_nlu import interpret_text


class TestInteractionNLU(unittest.TestCase):
    def test_valid_navigation(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"navigate","data":{"target":"kitchen"}}',
        ):
            self.assertEqual(
                interpret_text("Rosie, go to the kitchen"),
                {"intent": "navigate", "data": {"target": "kitchen"}},
            )

    def test_navigation_target_is_trimmed(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"navigate","data":{"target":"  kitchen  "}}',
        ):
            self.assertEqual(
                interpret_text("Go to the kitchen"),
                {"intent": "navigate", "data": {"target": "kitchen"}},
            )

    def test_reject_vague_destination(self):
        for target in ("there", "here", "somewhere", "over there", "over here", "There!"):
            with self.subTest(target=target), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value='{"intent":"navigate","data":{"target":' + json.dumps(target) + '}}',
            ):
                self.assertIsNone(interpret_text("Rosie, go there"))

    def test_reject_navigation_without_valid_target(self):
        for payload in (
            '{"intent":"navigate","data":{}}',
            '{"intent":"navigate","data":{"target":""}}',
            '{"intent":"navigate","data":{"target":"   "}}',
            '{"intent":"navigate","data":{"target":42}}',
        ):
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value=payload,
            ):
                self.assertIsNone(interpret_text("Go to a location"))

    def test_reject_negated_navigation_before_llm(self):
        for text in ("Don't go to the kitchen", "Do not navigate to the kitchen", "Never move to the bedroom"):
            with self.subTest(text=text), patch(
                "rosie_interaction.interaction_nlu.request_completion"
            ) as completion:
                self.assertIsNone(interpret_text(text))
                completion.assert_not_called()

    def test_valid_general_question(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"question","data":{"text":"What is two plus two?"}}',
        ):
            self.assertEqual(
                interpret_text("What is two plus two?"),
                {"intent": "question", "data": {"text": "What is two plus two?"}},
            )

    def test_reject_question_without_text(self):
        for payload in (
            '{"intent":"question","data":{}}',
            '{"intent":"question","data":{"text":""}}',
            '{"intent":"question","data":{"text":123}}',
        ):
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value=payload,
            ):
                self.assertIsNone(interpret_text("Tell me something"))

    def test_unknown_intent_returns_none(self):
        with patch(
            "rosie_interaction.interaction_nlu.request_completion",
            return_value='{"intent":"unknown","data":{}}',
        ):
            self.assertIsNone(interpret_text("Unsupported command"))

    def test_reject_invalid_or_incomplete_llm_responses(self):
        for payload in (
            "not JSON",
            "[]",
            '{"intent":"navigate"}',
            '{"intent":"navigate","data":null}',
            '{"intent":"unsupported","data":{}}',
            None,
        ):
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion",
                return_value=payload,
            ):
                self.assertIsNone(interpret_text("Go to the kitchen"))

    def test_reject_invalid_input_before_llm(self):
        for text in ("", "   ", None, 42):
            with self.subTest(text=text), patch(
                "rosie_interaction.interaction_nlu.request_completion"
            ) as completion:
                self.assertIsNone(interpret_text(text))
                completion.assert_not_called()


    def test_follow_and_register_person(self):
        cases = (
            ('{"intent":"follow_person","data":{"name":"Alice"}}',
             {"intent": "follow_person", "data": {"name": "Alice"}}),
            ('{"intent":"follow_person","data":{}}',
             {"intent": "follow_person", "data": {"name": ""}}),
            ('{"intent":"register_person","data":{"name":"John"}}',
             {"intent": "register_person", "data": {"name": "John"}}),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion", return_value=payload
            ):
                self.assertEqual(interpret_text("Register or follow"), expected)

    def test_perceive_scene_operations(self):
        cases = (
            ('{"intent":"perceive_scene","data":{"operation":"count_people"}}',
             {"intent": "perceive_scene", "data": {"operation": "count_people"}}),
            ('{"intent":"perceive_scene","data":{"operation":"find_object","query":"cup"}}',
             {"intent": "perceive_scene", "data": {"operation": "find_object", "query": "cup"}}),
            ('{"intent":"perceive_scene","data":{"operation":"count_objects","query":"bottle"}}',
             {"intent": "perceive_scene", "data": {"operation": "count_objects", "query": "bottle"}}),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion", return_value=payload
            ):
                self.assertEqual(interpret_text("Look at the scene"), expected)

    def test_reject_incomplete_scene_operations(self):
        for payload in (
            '{"intent":"perceive_scene","data":{"operation":"find_object"}}',
            '{"intent":"perceive_scene","data":{"operation":"count_objects","query":""}}',
        ):
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion", return_value=payload
            ):
                self.assertIsNone(interpret_text("Find or count"))

    def test_manipulation_operations(self):
        cases = (
            ('{"intent":"manipulate_object","data":{"operation":"pick","object_name":"apple"}}',
             {"intent": "manipulate_object", "data": {"operation": "pick", "object_name": "apple"}}),
            ('{"intent":"manipulate_object","data":{"operation":"place","target":"table"}}',
             {"intent": "manipulate_object", "data": {"operation": "place", "object_name": "", "target": "table"}}),
            ('{"intent":"manipulate_object","data":{"operation":"pick_and_place","object_name":"bottle","target":"person"}}',
             {"intent": "manipulate_object", "data": {"operation": "pick_and_place", "object_name": "bottle", "target": "person"}}),
            ('{"intent":"manipulate_object","data":{"operation":"pick_and_place_many","count":5,"target":"shelf"}}',
             {"intent": "manipulate_object", "data": {"operation": "pick_and_place_many", "object_name": "", "target": "shelf", "count": 5}}),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion", return_value=payload
            ):
                self.assertEqual(interpret_text("Manipulate objects"), expected)

    def test_reject_invalid_manipulation(self):
        for payload in (
            '{"intent":"manipulate_object","data":{"operation":"pick"}}',
            '{"intent":"manipulate_object","data":{"operation":"pick_and_place_many","count":-3}}',
            '{"intent":"manipulate_object","data":{"operation":"place","target":"same"}}',
            '{"intent":"manipulate_object","data":{"operation":"pick_and_place","object_name":"bottle","target":"shelf"}}',
        ):
            with self.subTest(payload=payload), patch(
                "rosie_interaction.interaction_nlu.request_completion", return_value=payload
            ):
                self.assertIsNone(interpret_text("Manipulate something"))

    def test_control_task_operations(self):
        for operation in ("cancel_current", "stop_following"):
            payload = json.dumps({"intent": "control_task", "data": {"operation": operation}})
            with self.subTest(operation=operation), patch(
                "rosie_interaction.interaction_nlu.request_completion", return_value=payload
            ):
                self.assertEqual(
                    interpret_text("Stop the task"),
                    {"intent": "control_task", "data": {"operation": operation}},
                )


if __name__ == "__main__":
    unittest.main()
