"""Restaurant stage 1: start only a raised-hand approach, never fake the table pose."""

import unittest
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor


class FakeVision:
    def __init__(self):
        self.accepts = True
        self.busy = False
        self.feedback = None
        self.finished = None
        self.start_count = 0
        self.cancel_calls = 0

    def send_approach_request(self, on_feedback=None, on_finished=None):
        self.start_count += 1
        if not self.accepts or self.busy:
            return False
        self.busy = True
        self.feedback = on_feedback
        self.finished = on_finished
        return True

    def is_active(self):
        return self.busy

    def cancel_approach(self):
        self.cancel_calls += 1
        return self.busy

    def detect(self, person_id):
        self.feedback(person_id)

    def result(self, success, selected_id, stopped=False):
        self.busy = False
        self.finished(success, selected_id, stopped)


class TestRestaurantExecutionStage1(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.vision = FakeVision()
        self.say = Mock()
        self.finished = Mock()
        self.perception = Mock()
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.finished,
            on_perception=self.perception, clock=lambda: self.now,
        )

    def test_no_automatic_action_at_construct(self):
        self.assertEqual(self.vision.start_count, 0)
        self.assertFalse(self.executor.active)

    def test_requires_valid_bar_location(self):
        self.assertFalse(self.executor.start(""))
        self.assertFalse(self.executor.start(None))
        self.assertEqual(self.vision.start_count, 0)

    def test_start_only_requests_approach(self):
        self.assertTrue(self.executor.start(" kitchen_bar "))
        self.assertEqual(self.executor.procedure.bar_location, "kitchen_bar")
        self.assertEqual(self.executor.procedure.state, "waiting_for_customer")
        self.assertEqual(self.vision.start_count, 1)
        self.finished.assert_not_called()

    def test_accepted_request_is_not_customer_arrival(self):
        self.executor.start("bar")
        self.assertIsNone(self.executor.procedure.customer)
        self.assertNotEqual(self.executor.procedure.state, "ready_to_register_table")

    def test_detected_customer_requires_actual_result_for_arrival(self):
        self.executor.start("bar")
        self.vision.detect(4)
        self.assertEqual(self.executor.procedure.customer["id"], "track:4")
        self.assertEqual(self.executor.procedure.state, "approaching_customer")
        self.finished.assert_not_called()

    def test_success_without_feedback_can_use_result_id(self):
        self.executor.start("bar")
        self.vision.result(True, 9)
        self.assertEqual(self.executor.procedure.state, "ready_to_register_table")
        self.assertEqual(self.executor.procedure.customer["id"], "track:9")
        self.assertFalse(self.executor.procedure.customer["table_location"])
        self.assertFalse(self.executor.procedure.customer["order"])
        self.finished.assert_not_called()

    def test_successful_approach_does_not_start_order_or_delivery(self):
        self.executor.start("bar")
        self.vision.detect(5)
        self.vision.result(True, 5)
        self.assertEqual(self.executor.procedure.state, "ready_to_register_table")
        self.say.assert_called_once_with(
            "I've reached the customer. I'll register this table before taking an order."
        )
        self.assertEqual(self.executor.procedure.delivered_count, 0)

    def test_feedback_detection_records_perception_once(self):
        self.executor.start("bar")
        self.vision.detect(5)
        self.vision.detect(5)
        self.assertEqual(self.perception.call_count, 1)
        self.vision.result(True, 5)
        self.assertEqual(self.perception.call_count, 2)

    def test_reject_invalid_feedback_id(self):
        self.executor.start("bar")
        for value in (-1, True, "5", None):
            self.vision.detect(value)
        self.assertIsNone(self.executor.procedure.customer)

    def test_mismatched_result_id_fails_not_reaches_wrong_customer(self):
        self.executor.start("bar")
        self.vision.detect(5)
        self.vision.result(True, 7)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_no_person_found_is_failure_and_finally_unlocks(self):
        self.executor.start("bar")
        self.vision.result(False, -1)
        self.assertFalse(self.executor.active)
        self.finished.assert_called_once_with("failed")

    def test_failed_navigation_does_not_start_order(self):
        self.executor.start("bar")
        self.vision.detect(5)
        self.vision.result(False, 5)
        self.assertEqual(self.executor.procedure.customers[0]["status"], "unreachable")
        self.finished.assert_called_once_with("failed")

    def test_rejected_initial_request_releases_session(self):
        self.vision.accepts = False
        self.assertFalse(self.executor.start("bar"))
        self.assertFalse(self.executor.active)
        self.finished.assert_called_once_with("failed")

    def test_no_second_procedure_during_approach(self):
        self.assertTrue(self.executor.start("bar"))
        self.assertFalse(self.executor.start("bar2"))
        self.assertEqual(self.vision.start_count, 1)

    def test_cancel_before_customer_detected_waits_for_action_result(self):
        self.executor.start("bar")
        self.assertTrue(self.executor.request_cancel())
        self.assertEqual(self.executor.procedure.state, "cancelling")
        self.assertTrue(self.executor.active)
        self.assertEqual(self.vision.cancel_calls, 1)
        self.finished.assert_not_called()
        self.vision.result(False, -1, stopped=True)
        self.finished.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.active)

    def test_cancel_during_approach_waits_for_action_result(self):
        self.executor.start("bar")
        self.vision.detect(8)
        self.assertTrue(self.executor.request_cancel())
        self.finished.assert_not_called()
        self.vision.result(False, 8, stopped=True)
        self.finished.assert_called_once_with("cancelled")

    def test_rejected_cancel_is_not_reported_as_cancelled(self):
        self.executor.start("bar")
        self.executor.request_cancel()
        self.vision.result(False, 8, stopped=False)
        self.finished.assert_called_once_with("failed")

    def test_can_cancel_before_order_after_success(self):
        self.executor.start("bar")
        self.vision.result(True, 5)
        self.assertTrue(self.executor.request_cancel())
        self.assertFalse(self.executor.active)
        self.finished.assert_called_once_with("cancelled")

    def test_timeout_cancels_physical_action_and_waits_for_result(self):
        self.executor.start("bar")
        self.now += 901
        self.executor.update()
        self.executor.update()
        self.assertEqual(self.vision.cancel_calls, 1)
        self.assertTrue(self.executor.active)
        self.finished.assert_not_called()
        self.vision.result(False, -1, stopped=True)
        self.finished.assert_called_once_with("failed")

    def test_timeout_while_waiting_for_table_registration_ends(self):
        self.executor.start("bar")
        self.vision.result(True, 5)
        self.now += 901
        self.executor.update()
        self.finished.assert_called_once_with("failed")

    def test_reset_after_cancel_for_next_trial(self):
        self.executor.start("bar")
        self.executor.request_cancel()
        self.vision.result(False, -1, stopped=True)
        self.assertTrue(self.executor.start("new_bar"))
        self.assertEqual(self.vision.start_count, 2)


if __name__ == "__main__":
    unittest.main()
