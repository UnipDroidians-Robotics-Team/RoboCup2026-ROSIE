"""Mock-only Restaurant stage 7: transport full fixed tray and serve ON table."""
import unittest
from types import SimpleNamespace as Box
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_tray import RestaurantTrayInventory


class FakeTray:
    def __init__(self):
        self.busy = False
        self.pick_requests = []
        self.delivery_requests = []
        self.callback = None
        self.reject_load = False
        self.reject_delivery = False
        self.cancels = 0

    def is_active(self):
        return self.busy

    def transfer_to_tray(self, item, on_finished):
        if self.busy or self.reject_load:
            return False
        self.pick_requests.append(item)
        self.callback = on_finished
        self.busy = True
        return True

    def transfer_to_customer_table(self, item, on_finished):
        if self.busy or self.reject_delivery:
            return False
        self.delivery_requests.append(item)
        self.callback = on_finished
        self.busy = True
        return True

    def load_result(self, outcome="succeeded", **overrides):
        assert self.busy
        item = self.pick_requests[-1]
        data = dict(success=True, placement_confirmed=True, item_name=item,
                    destination="robot_tray", holding="")
        data.update(overrides)
        callback = self.callback
        self.busy = False
        callback(outcome, Box(**data))

    def table_result(self, outcome="succeeded", **overrides):
        assert self.busy
        item = self.delivery_requests[-1]
        data = dict(success=True, placement_confirmed=True, item_name=item,
                    destination="customer_table", holding="")
        data.update(overrides)
        callback = self.callback
        self.busy = False
        callback(outcome, Box(**data))

    def cancel_current(self):
        self.cancels += 1
        return True


class FakeNavigation:
    def __init__(self):
        self.busy = False
        self.goals = []
        self.callback = None
        self.reject = False
        self.cancels = 0

    def is_active(self):
        return self.busy

    def send_request(self, destination, on_finished):
        if self.busy or self.reject:
            return False
        self.goals.append(destination)
        self.callback = on_finished
        self.busy = True
        return True

    def finish(self, success=True):
        self.busy = False
        self.callback(success)

    def cancel_current(self):
        self.cancels += 1
        return True


class TestTrayReturnAndDelivery(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.tray = FakeTray()
        self.nav = FakeNavigation()
        self.say = Mock()
        self.finished = Mock()
        self.sight = Mock()
        self.vision = Mock()
        self.vision.is_active.return_value = False
        self.vision.send_approach_request.return_value = True
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.finished,
            clock=lambda: self.now, navigation=self.nav,
            tray_transfer=self.tray, tray_mode=True,
            tray_loading_enabled=True, tray_delivery_enabled=True,
            on_perception=self.sight
        )
        self.executor.procedure.max_orders = 1

    def ready(self, order, table="restaurant_table_1"):
        e = self.executor
        e.active = True
        e.procedure.state = "ready_to_collect"
        e.procedure.started_at = self.now
        e.procedure.customer = {
            "id": "track:11", "order": list(order), "collected": [],
            "delivered": [], "table_location": table, "status": "detected",
        }
        e.procedure.customers = [e.procedure.customer]

    def load_all(self, order, table="restaurant_table_1"):
        self.ready(order, table)
        self.assertTrue(self.executor._start_tray_collection())
        for item in order:
            self.assertEqual(self.tray.pick_requests[-1], item)
            self.tray.load_result()
        self.assertEqual(self.executor.procedure.state, "ready_to_return_customer")
        self.assertTrue(self.executor.tray_inventory.contents_match_order())
        self.assertEqual(self.nav.goals, [])
        return self.say.call_args.args[0]

    def arrive(self, order):
        prompt = self.load_all(order)
        self.assertFalse(self.executor.speech_finished("something else"))
        self.assertEqual(self.nav.goals, [])
        self.assertTrue(self.executor.speech_finished(prompt))
        self.assertEqual(self.nav.goals, ["restaurant_table_1"])
        self.assertEqual(self.executor.procedure.state, "returning_to_customer")
        self.assertFalse(self.tray.delivery_requests)
        self.nav.finish()
        self.assertEqual(self.executor.procedure.state, "delivering_order")
        self.assertEqual(self.tray.delivery_requests, [order[0]])

    def test_no_navigation_before_tts_finishes(self):
        self.load_all(["apple", "bottle"])
        self.assertEqual(self.nav.goals, [])
        self.finished.assert_not_called()

    def test_no_table_actions_before_navigation_result(self):
        prompt = self.load_all(["apple"])
        self.executor.speech_finished(prompt)
        self.assertEqual(self.executor.procedure.state, "returning_to_customer")
        self.assertFalse(self.tray.delivery_requests)

    def test_successful_two_products_on_customer_table(self):
        self.arrive(["apple", "bottle"])
        self.tray.table_result()
        self.assertEqual(self.tray.delivery_requests, ["apple", "bottle"])
        self.assertEqual(self.executor.procedure.customer["delivered"], [])
        self.tray.table_result()
        self.assertEqual(self.executor.procedure.state, "completed")
        self.assertEqual(self.executor.procedure.orders[0]["delivered"], ["apple", "bottle"])
        self.assertEqual(self.executor.procedure.delivered_count, 2)
        self.finished.assert_called_once_with("completed")

    def test_three_products_including_duplicates(self):
        order = ["bottle", "bottle", "apple"]
        self.arrive(order)
        for item in order:
            self.assertEqual(self.tray.delivery_requests[-1], item)
            self.tray.table_result()
        self.assertEqual(self.executor.procedure.orders[0]["delivered"], order)
        self.assertEqual(self.executor.procedure.delivered_count, 3)
        self.finished.assert_called_once_with("completed")

    def test_does_not_count_person_handover(self):
        self.arrive(["apple"])
        self.tray.table_result(destination="person")
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertTrue(self.executor.active)
        self.assertEqual(self.executor.procedure.delivered_count, 0)
        self.finished.assert_not_called()

    def test_unconfirmed_or_wrong_product_never_counts(self):
        for bad in (dict(placement_confirmed=False), dict(item_name="bottle"),
                    dict(holding="apple"), dict(success=False),
                    dict(destination="robot_tray")):
            with self.subTest(bad=bad):
                self.setUp()
                self.arrive(["apple"])
                self.tray.table_result(**bad)
                self.assertEqual(self.executor.procedure.state, "manual_recovery")
                self.finished.assert_not_called()

    def test_abort_in_tray_delivery_latches_safety(self):
        self.arrive(["apple"])
        self.tray.table_result(outcome="aborted")
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.finished.assert_not_called()

    def test_nav_failed_while_loaded_latches_safety(self):
        prompt = self.load_all(["apple"])
        self.executor.speech_finished(prompt)
        self.nav.finish(False)
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertFalse(self.tray.delivery_requests)
        self.finished.assert_not_called()

    def test_nav_goal_rejected_does_not_lose_tray(self):
        prompt = self.load_all(["apple"])
        self.nav.reject = True
        self.assertFalse(self.executor.speech_finished(prompt))
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.finished.assert_not_called()

    def test_missing_table_location_blocks_navigation(self):
        prompt = self.load_all(["apple"], table="")
        self.assertFalse(self.executor.speech_finished(prompt))
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertFalse(self.nav.goals)

    def test_missing_delivery_adapter_does_not_attempt_table(self):
        prompt = self.load_all(["apple"])
        self.tray.transfer_to_customer_table = None
        self.assertTrue(self.executor.speech_finished(prompt))
        self.nav.finish(True)
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertEqual(self.tray.delivery_requests, [])
        self.finished.assert_not_called()

    def test_default_delivery_disabled_never_navigates(self):
        self.executor.tray_delivery_enabled = False
        prompt = self.load_all(["apple"])
        self.assertNotIn("now", prompt)
        self.assertEqual(self.nav.goals, [])
        self.assertFalse(self.executor.speech_finished(prompt))

    def test_cancel_with_loaded_tray_cancels_active_navigation_and_latches(self):
        prompt = self.load_all(["apple"])
        self.executor.speech_finished(prompt)
        self.assertTrue(self.nav.busy)
        self.assertFalse(self.executor.request_cancel())
        self.assertEqual(self.nav.cancels, 1)
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.finished.assert_not_called()
        self.nav.finish(False)
        self.finished.assert_not_called()

    def test_cancel_mid_delivery_does_not_clear_procedure(self):
        self.arrive(["apple", "bottle"])
        old_callback = self.tray.callback
        self.assertFalse(self.executor.request_cancel())
        self.assertEqual(self.tray.cancels, 1)
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        old_callback("succeeded", Box(success=True, placement_confirmed=True,
                                       item_name="apple", destination="customer_table", holding=""))
        self.assertEqual(self.executor.tray_inventory.delivered, [])
        self.finished.assert_not_called()

    def test_timeout_loaded_tray_does_not_release_lock(self):
        prompt = self.load_all(["apple"])
        self.executor.speech_finished(prompt)
        self.now = 1100.
        self.executor.update()
        self.assertEqual(self.nav.cancels, 1)
        self.finished.assert_not_called()
        self.nav.finish(False)
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.finished.assert_not_called()

    def test_two_customer_transition_after_first_completed(self):
        self.executor.procedure.max_orders = 2
        self.arrive(["apple"])
        self.tray.table_result()
        self.assertEqual(self.executor.procedure.state, "waiting_for_customer")
        self.assertFalse(self.vision.send_approach_request.called)
        question = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(question))
        self.vision.send_approach_request.assert_called_once()
        self.finished.assert_not_called()

    def test_no_second_call_to_same_finished_delivery_callback(self):
        self.arrive(["apple"])
        callback = self.tray.callback
        self.tray.table_result()
        callback("succeeded", Box(success=True, placement_confirmed=True,
                                  item_name="apple", destination="customer_table", holding=""))
        self.finished.assert_called_once_with("completed")

    def test_unverified_contents_disallow_navigation(self):
        self.ready(["apple", "bottle"])
        self.assertFalse(self.executor._start_customer_return())
        self.assertEqual(self.nav.goals, [])

    def test_one_confirmed_unit_does_not_imply_three_delivered(self):
        self.arrive(["apple", "bottle", "monster"])
        self.tray.table_result()
        self.assertEqual(self.executor.tray_inventory.delivered, ["apple"])
        self.assertNotEqual(self.executor.procedure.state, "completed")
        self.finished.assert_not_called()

    def test_table_receipts_track_actual_remaining_items(self):
        self.arrive(["bottle", "bottle", "apple"])
        self.assertEqual(self.executor.tray_inventory.remaining_on_tray(),
                         ["bottle", "bottle", "apple"])
        self.tray.table_result()
        self.assertEqual(self.executor.tray_inventory.remaining_on_tray(),
                         ["bottle", "apple"])
        self.tray.table_result()
        self.assertEqual(self.executor.tray_inventory.remaining_on_tray(), ["apple"])


if __name__ == "__main__":
    unittest.main()
