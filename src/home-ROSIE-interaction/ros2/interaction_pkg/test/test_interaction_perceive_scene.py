import unittest

from rosie_interaction.interaction_core import processar_mensagem


class TestPerceiveScene(unittest.TestCase):

    def test_count_people(self):
        message = {
            "intent": "perceive_scene",
            "data": {"operation": "count_people"}
        }
        expected = {"intent": "perceive_scene", "operation": "count_people"}
        self.assertEqual(processar_mensagem(message), expected)

    def test_count_people_does_not_need_query(self):
        message = {
            "intent": "perceive_scene",
            "data": {"operation": "count_people", "query": ""}
        }
        expected = {"intent": "perceive_scene", "operation": "count_people"}
        self.assertEqual(processar_mensagem(message), expected)

    def test_find_object(self):
        message = {
            "intent": "perceive_scene",
            "data": {"operation": "find_object", "query": "bottle"}
        }
        expected = {
            "intent": "perceive_scene", "operation": "find_object", "query": "bottle"
        }
        self.assertEqual(processar_mensagem(message), expected)

    def test_count_objects_trims_query(self):
        message = {
            "intent": "perceive_scene",
            "data": {"operation": "count_objects", "query": "  cups  "}
        }
        expected = {
            "intent": "perceive_scene", "operation": "count_objects", "query": "cups"
        }
        self.assertEqual(processar_mensagem(message), expected)

    def test_missing_operation_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "perceive_scene", "data": {"query": "bottle"}
        }))

    def test_unsupported_operation_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "perceive_scene", "data": {"operation": "detect_faces"}
        }))

    def test_find_object_without_query_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "perceive_scene", "data": {"operation": "find_object"}
        }))

    def test_count_objects_with_blank_query_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "perceive_scene",
            "data": {"operation": "count_objects", "query": "   "}
        }))

    def test_invalid_query_type_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "perceive_scene",
            "data": {"operation": "find_object", "query": 42}
        }))

    def test_invalid_data_type_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "perceive_scene", "data": "find_object"
        }))


if __name__ == "__main__":
    unittest.main()
