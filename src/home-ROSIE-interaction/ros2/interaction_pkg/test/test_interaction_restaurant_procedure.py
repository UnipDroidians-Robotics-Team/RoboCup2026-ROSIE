import unittest

from rosie_interaction.restaurant_procedure import RestaurantProcedure


class RestaurantProcedureTests(unittest.TestCase):

    def setUp(self):
        self.now = 100.0
        self.procedure = RestaurantProcedure(clock=lambda: self.now)
        self.assertTrue(self.procedure.start("kitchen-bar"))

    def detected(self, name="customer-1", evidence="image-1"):
        self.assertTrue(self.procedure.customer_detected(name, evidence))
        self.assertTrue(self.procedure.approach_started())
        self.assertTrue(self.procedure.approach_finished(True))
        self.assertTrue(self.procedure.table_registration_started())
        self.assertTrue(self.procedure.table_registration_finished(True, "table-" + name))

    def confirmed(self, objects=("water",)):
        self.assertTrue(self.procedure.order_listening_started())
        self.assertTrue(self.procedure.order_captured(list(objects)))
        self.assertTrue(self.procedure.confirmation_started())
        self.assertTrue(self.procedure.confirmation_finished(True))

    def reached_bar(self):
        self.assertTrue(self.procedure.bar_navigation_started())
        self.assertTrue(self.procedure.bar_navigation_finished(True))
        self.assertTrue(self.procedure.barman_communication_started())
        self.assertTrue(self.procedure.barman_communication_finished(True))

    def collected(self, objects=("water",)):
        self.assertTrue(self.procedure.collection_started())
        self.assertTrue(self.procedure.collection_finished(list(objects)))

    def delivered(self, objects=("water",)):
        self.assertTrue(self.procedure.customer_navigation_started())
        self.assertTrue(self.procedure.customer_navigation_finished(True))
        self.assertTrue(self.procedure.delivery_started())
        self.assertTrue(self.procedure.delivery_finished(list(objects)))

    def complete_one(self, name="customer-1", objects=("water",)):
        self.detected(name)
        self.confirmed(objects)
        self.reached_bar()
        self.collected(objects)
        self.delivered(objects)

    def test_start_state(self):
        self.assertEqual(self.procedure.state, "waiting_for_customer")

    def test_cannot_start_twice(self):
        self.assertFalse(self.procedure.start("bar"))

    def test_reject_empty_bar(self):
        self.assertFalse(RestaurantProcedure().start("  "))

    def test_reject_non_string_bar(self):
        self.assertFalse(RestaurantProcedure().start(None))

    def test_reject_bad_configuration(self):
        self.assertFalse(RestaurantProcedure(max_orders=0).start("bar"))
        self.assertFalse(RestaurantProcedure(timeout_seconds=0).start("bar"))

    def test_cannot_approach_without_detection(self):
        self.assertFalse(self.procedure.approach_started())

    def test_reject_empty_customer_id(self):
        self.assertFalse(self.procedure.customer_detected(""))

    def test_reject_non_string_evidence_id(self):
        self.assertFalse(self.procedure.customer_detected("bob", None))

    def test_no_duplicate_customer(self):
        self.complete_one()
        self.assertFalse(self.procedure.customer_detected("customer-1"))

    def test_no_duplicate_detection_during_approach(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertFalse(self.procedure.customer_detected("sam"))

    def test_unreachable_customer_retains_record(self):
        self.assertTrue(self.procedure.customer_detected("bob", "photo"))
        self.assertTrue(self.procedure.approach_started())
        self.assertFalse(self.procedure.approach_finished(False))
        self.assertEqual(self.procedure.customers[0]["status"], "unreachable")
        self.assertEqual(self.procedure.state, "waiting_for_customer")

    def test_evidence_added_later(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertTrue(self.procedure.customer_evidence_received("bob", "frame-1"))
        self.assertEqual(self.procedure.evidence["bob"], {"frame-1"})

    def test_evidence_retransmission_deduplicated(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertTrue(self.procedure.customer_evidence_received("bob", "frame-1"))
        self.assertTrue(self.procedure.customer_evidence_received("bob", "frame-1"))
        self.assertEqual(len(self.procedure.evidence["bob"]), 1)

    def test_evidence_rejects_unknown_customer(self):
        self.assertFalse(self.procedure.customer_evidence_received("wrong", "frame-1"))

    def test_evidence_rejects_blank_image(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertFalse(self.procedure.customer_evidence_received("bob", ""))

    def test_registration_requires_real_result(self):
        self.detected()
        self.assertEqual(self.procedure.customer["table_location"], "table-customer-1")

    def test_registration_failure(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertTrue(self.procedure.approach_started())
        self.assertTrue(self.procedure.approach_finished(True))
        self.assertTrue(self.procedure.table_registration_started())
        self.assertFalse(self.procedure.table_registration_finished(False, "table-bob"))
        self.assertEqual(self.procedure.state, "failed")

    def test_registration_rejects_blank_target(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertTrue(self.procedure.approach_started())
        self.assertTrue(self.procedure.approach_finished(True))
        self.assertTrue(self.procedure.table_registration_started())
        self.assertFalse(self.procedure.table_registration_finished(True, ""))

    def test_order_one_to_three_objects(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertTrue(self.procedure.order_captured(["water", "coke", "juice"]))

    def test_reject_more_than_three_objects(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertFalse(self.procedure.order_captured(["a", "b", "c", "d"]))
        self.assertEqual(self.procedure.state, "listening_order")

    def test_reject_empty_order(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertFalse(self.procedure.order_captured([]))

    def test_reject_blank_order_item(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertFalse(self.procedure.order_captured([" "]))

    def test_reject_bool_order_item(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertFalse(self.procedure.order_captured([True]))

    def test_rejected_confirmation_allows_retry(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertTrue(self.procedure.order_captured(["water"]))
        self.assertTrue(self.procedure.confirmation_started())
        self.assertTrue(self.procedure.confirmation_finished(False))
        self.assertEqual(self.procedure.state, "ready_to_listen")
        self.assertEqual(self.procedure.customer["order"], [])

    def test_confirmation_requires_boolean(self):
        self.detected()
        self.assertTrue(self.procedure.order_listening_started())
        self.assertTrue(self.procedure.order_captured(["water"]))
        self.assertTrue(self.procedure.confirmation_started())
        self.assertFalse(self.procedure.confirmation_finished("yes"))

    def test_barman_only_after_bar_navigation(self):
        self.detected()
        self.confirmed()
        self.assertFalse(self.procedure.barman_communication_started())

    def test_failed_navigation_does_not_advance(self):
        self.detected()
        self.confirmed()
        self.assertTrue(self.procedure.bar_navigation_started())
        self.assertFalse(self.procedure.bar_navigation_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_failed_barman_communication(self):
        self.detected()
        self.confirmed()
        self.assertTrue(self.procedure.bar_navigation_started())
        self.assertTrue(self.procedure.bar_navigation_finished(True))
        self.assertTrue(self.procedure.barman_communication_started())
        self.assertFalse(self.procedure.barman_communication_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_cannot_collect_before_barman(self):
        self.detected()
        self.confirmed()
        self.assertFalse(self.procedure.collection_started())

    def test_reject_collected_item_not_ordered(self):
        self.detected()
        self.confirmed()
        self.reached_bar()
        self.assertTrue(self.procedure.collection_started())
        self.assertFalse(self.procedure.collection_finished(["wrong"]))

    def test_duplicate_collected_items_are_counted(self):
        self.detected()
        self.confirmed(("water", "water"))
        self.reached_bar()
        self.collected(("water", "water"))
        self.assertEqual(self.procedure.customer["collected"], ["water", "water"])

    def test_reject_more_collected_than_ordered(self):
        self.detected()
        self.confirmed(("water", "water"))
        self.reached_bar()
        self.assertTrue(self.procedure.collection_started())
        self.assertFalse(self.procedure.collection_finished(["water", "water", "water"]))

    def test_missing_collection_remains_partial_record(self):
        self.detected()
        self.confirmed()
        self.reached_bar()
        self.collected(())
        self.assertEqual(self.procedure.orders[0]["status"], "not_collected")
        self.assertEqual(self.procedure.state, "waiting_for_customer")

    def test_return_navigation_requires_result(self):
        self.detected()
        self.confirmed()
        self.reached_bar()
        self.collected()
        self.assertTrue(self.procedure.customer_navigation_started())
        self.assertFalse(self.procedure.delivery_started())
        self.assertTrue(self.procedure.customer_navigation_finished(True))
        self.assertTrue(self.procedure.delivery_started())

    def test_reject_delivered_item_not_collected(self):
        self.detected()
        self.confirmed()
        self.reached_bar()
        self.collected()
        self.assertTrue(self.procedure.customer_navigation_started())
        self.assertTrue(self.procedure.customer_navigation_finished(True))
        self.assertTrue(self.procedure.delivery_started())
        self.assertFalse(self.procedure.delivery_finished(["coke"]))

    def test_partial_delivery_is_recorded(self):
        self.detected()
        self.confirmed(("water", "coke"))
        self.reached_bar()
        self.collected(("water", "coke"))
        self.delivered(("water",))
        self.assertEqual(self.procedure.orders[0]["status"], "partially_served")
        self.assertEqual(self.procedure.delivered_count, 1)

    def test_full_order_is_recorded(self):
        self.complete_one()
        self.assertEqual(self.procedure.orders[0]["status"], "served")
        self.assertEqual(self.procedure.delivered_count, 1)

    def test_two_orders_complete_procedure(self):
        self.complete_one("customer-1")
        self.complete_one("customer-2")
        self.assertEqual(self.procedure.state, "completed")
        self.assertEqual(self.procedure.delivered_count, 2)

    def test_partial_and_complete_orders_finish_partial(self):
        self.detected()
        self.confirmed(("water", "coke"))
        self.reached_bar()
        self.collected(("water", "coke"))
        self.delivered(("water",))
        self.complete_one("customer-2")
        self.assertEqual(self.procedure.state, "partial")

    def test_zero_collections_finish_failed(self):
        for name in ("customer-1", "customer-2"):
            self.detected(name)
            self.confirmed()
            self.reached_bar()
            self.collected(())
        self.assertEqual(self.procedure.state, "failed")

    def test_finish_early_after_one_order_is_partial(self):
        self.complete_one()
        self.assertTrue(self.procedure.finish())
        self.assertEqual(self.procedure.state, "partial")

    def test_finish_early_without_orders_is_failed(self):
        self.assertTrue(self.procedure.finish())
        self.assertEqual(self.procedure.state, "failed")

    def test_remaining_time(self):
        self.now += 200
        self.assertEqual(self.procedure.remaining_seconds(), 700.0)

    def test_timeout_without_delivery_fails(self):
        self.now += 900
        self.assertEqual(self.procedure.update(), "failed")

    def test_timeout_with_delivery_is_partial(self):
        self.complete_one()
        self.now += 900
        self.assertEqual(self.procedure.update(), "partial")

    def test_no_late_result_after_timeout(self):
        self.detected()
        self.now += 901
        self.assertFalse(self.procedure.order_listening_started())
        self.assertEqual(self.procedure.state, "failed")

    def test_cancel_waiting_is_immediate(self):
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelled")

    def test_cancel_during_navigation_awaits_result(self):
        self.detected()
        self.confirmed()
        self.assertTrue(self.procedure.bar_navigation_started())
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelling")
        self.assertTrue(self.procedure.cancellation_finished(True))
        self.assertEqual(self.procedure.state, "cancelled")

    def test_cancel_failure_is_not_success(self):
        self.assertTrue(self.procedure.customer_detected("bob"))
        self.assertTrue(self.procedure.approach_started())
        self.assertTrue(self.procedure.request_cancel())
        self.assertFalse(self.procedure.cancellation_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_cancel_is_idempotent(self):
        self.assertTrue(self.procedure.request_cancel())
        self.assertFalse(self.procedure.request_cancel())

    def test_emergency_stop(self):
        self.assertTrue(self.procedure.emergency_stop())
        self.assertEqual(self.procedure.state, "failed")

    def test_no_operations_after_terminal(self):
        self.assertTrue(self.procedure.request_cancel())
        self.assertFalse(self.procedure.customer_detected("bob"))
        self.assertFalse(self.procedure.emergency_stop())


if __name__ == "__main__":
    unittest.main()
