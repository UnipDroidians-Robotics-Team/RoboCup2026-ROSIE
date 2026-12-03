import unittest

from rosie_interaction.interaction_core import processar_mensagem


class TestControlTask(unittest.TestCase):

    def run_control(self, operation):
        return processar_mensagem({
            "intent": "control_task",
            "data": {"operation": operation},
        })

    def test_cancel_current(self):
        self.assertEqual(
            self.run_control("cancel_current"),
            {"intent": "control_task", "operation": "cancel_current"},
        )

    def test_stop_following(self):
        self.assertEqual(
            self.run_control("stop_following"),
            {"intent": "control_task", "operation": "stop_following"},
        )

    def test_unknown_operation_is_rejected(self):
        self.assertIsNone(self.run_control("pause_forever"))

    def test_missing_operation_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "control_task",
            "data": {},
        }))

    def test_non_string_operation_is_rejected(self):
        self.assertIsNone(self.run_control(12))

    def test_invalid_data_is_rejected(self):
        self.assertIsNone(processar_mensagem({
            "intent": "control_task",
            "data": "cancel_current",
        }))


if __name__ == "__main__":
    unittest.main()
