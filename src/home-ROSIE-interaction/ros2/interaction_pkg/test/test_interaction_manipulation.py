import unittest

from rosie_interaction.interaction_core import processar_mensagem


class TestManipulationIntents(unittest.TestCase):

    def run_manipulation(self, operation, **data):
        return processar_mensagem({
            "intent": "manipulate_object",
            "data": {"operation": operation, **data},
        })

    def test_pick_trims_object_name(self):
        self.assertEqual(
            self.run_manipulation("pick", object_name="  bottle  "),
            {"intent": "manipulate_object", "operation": "pick", "object_name": "bottle"},
        )

    def test_pick_requires_object_name(self):
        self.assertIsNone(self.run_manipulation("pick", object_name="  "))

    def test_pick_rejects_invalid_object_name_type(self):
        self.assertIsNone(self.run_manipulation("pick", object_name=42))

    def test_place_uses_default_target(self):
        self.assertEqual(
            self.run_manipulation("place"),
            {"intent": "manipulate_object", "operation": "place", "object_name": "", "target": "table"},
        )

    def test_place_accepts_person_target(self):
        self.assertEqual(
            self.run_manipulation("place", target=" person "),
            {"intent": "manipulate_object", "operation": "place", "object_name": "", "target": "person"},
        )

    def test_place_rejects_unsupported_target(self):
        self.assertIsNone(self.run_manipulation("place", target="shelf"))

    def test_place_rejects_invalid_target_type(self):
        self.assertIsNone(self.run_manipulation("place", target=123))

    def test_pick_and_place_defaults_to_table(self):
        self.assertEqual(
            self.run_manipulation("pick_and_place", object_name="apple"),
            {"intent": "manipulate_object", "operation": "pick_and_place", "object_name": "apple", "target": "table"},
        )

    def test_pick_and_place_accepts_same(self):
        self.assertEqual(
            self.run_manipulation("pick_and_place", object_name="cup", target="same"),
            {"intent": "manipulate_object", "operation": "pick_and_place", "object_name": "cup", "target": "same"},
        )

    def test_pick_and_place_requires_object_name(self):
        self.assertIsNone(self.run_manipulation("pick_and_place", target="person"))

    def test_many_defaults_to_zero_count(self):
        self.assertEqual(
            self.run_manipulation("pick_and_place_many"),
            {"intent": "manipulate_object", "operation": "pick_and_place_many", "object_name": "", "target": "table", "count": 0},
        )

    def test_many_accepts_shelf_and_positive_count(self):
        self.assertEqual(
            self.run_manipulation("pick_and_place_many", object_name="cups", target="shelf", count=3),
            {"intent": "manipulate_object", "operation": "pick_and_place_many", "object_name": "cups", "target": "shelf", "count": 3},
        )

    def test_many_rejects_bool_count(self):
        self.assertIsNone(self.run_manipulation("pick_and_place_many", count=True))

    def test_many_rejects_negative_count(self):
        self.assertIsNone(self.run_manipulation("pick_and_place_many", count=-1))

    def test_many_rejects_non_integer_count(self):
        self.assertIsNone(self.run_manipulation("pick_and_place_many", count="3"))

    def test_many_rejects_unsupported_target(self):
        self.assertIsNone(self.run_manipulation("pick_and_place_many", target="same"))

    def test_missing_operation_is_rejected(self):
        self.assertIsNone(processar_mensagem({"intent": "manipulate_object", "data": {}}))

    def test_unknown_operation_is_rejected(self):
        self.assertIsNone(self.run_manipulation("throw_object", object_name="cup"))

    def test_invalid_data_type_is_rejected(self):
        self.assertIsNone(processar_mensagem({"intent": "manipulate_object", "data": "pick"}))


if __name__ == "__main__":
    unittest.main()
