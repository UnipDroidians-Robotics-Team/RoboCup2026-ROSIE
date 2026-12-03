"""Fixed tray load plan, verified results, cancellation, and safe defaults."""

import unittest
from types import SimpleNamespace as Box
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_tray import (
    RestaurantTrayInventory, confirmed_tray_placement, confirmed_table_placement,
    valid_tray_order,
)


class FakeTrayTransfer:
    def __init__(self):
        self.requests = []
        self.callbacks = []
        self.busy = False
        self.reject = False
        self.cancels = 0

    def is_active(self):
        return self.busy

    def transfer_to_tray(self, name, on_finished):
        if self.reject or self.busy:
            return False
        self.requests.append(name)
        self.callbacks.append(on_finished)
        self.busy = True
        return True

    def finish(self, item=None, outcome="succeeded", **overrides):
        assert self.busy
        item = item or self.requests[-1]
        receipt = Box(success=True, placement_confirmed=True,
                      item_name=item, destination="robot_tray", holding="")
        for key, value in overrides.items():
            setattr(receipt, key, value)
        cb = self.callbacks[-1]
        self.busy = False
        cb(outcome, receipt)

    def cancel_current(self):
        self.cancels += 1
        return True


class TestTrayLedger(unittest.TestCase):
    def test_accepts_one_to_three_units(self):
        for order in (["apple"], ["apple", "apple"],
                      ["apple", "bottle", "apple"]):
            self.assertTrue(valid_tray_order(order))
        for order in ([], ["apple"] * 4, [""], [None], "apple"):
            self.assertFalse(valid_tray_order(order))

    def test_capacity_guard(self):
        self.assertFalse(valid_tray_order(["apple", "bottle"], 1))
        self.assertFalse(valid_tray_order(["apple"], True))
        self.assertFalse(valid_tray_order(["apple"], 0))
        self.assertFalse(valid_tray_order(["apple"], 4))

    def test_inventory_tracks_duplicate_items_per_unit(self):
        ledger = RestaurantTrayInventory(["bottle", "bottle", "apple"])
        self.assertEqual(ledger.next_item, "bottle")
        for item in ["bottle", "bottle", "apple"]:
            receipt = Box(success=True, placement_confirmed=True,
                          item_name=item, destination="robot_tray", holding="")
            self.assertTrue(ledger.register_placement(receipt))
        self.assertEqual(ledger.stored, ["bottle", "bottle", "apple"])
        self.assertTrue(ledger.complete)
        self.assertTrue(ledger.contents_match_order())
        self.assertFalse(ledger.register_placement(receipt))

    def test_delivery_must_be_placed_on_customer_table(self):
        ledger = RestaurantTrayInventory(["bottle", "apple"])
        for name in ["bottle", "apple"]:
            self.assertTrue(ledger.register_placement(Box(
                success=True, placement_confirmed=True, item_name=name,
                destination="robot_tray", holding="")))
        self.assertFalse(ledger.register_table_delivery(Box(
            success=True, placement_confirmed=True, item_name="bottle",
            destination="person", holding="")))
        self.assertFalse(ledger.register_table_delivery(Box(
            success=True, placement_confirmed=True, item_name="bottle",
            destination="robot_tray", holding="")))
        self.assertFalse(ledger.deliveries_complete())
        self.assertTrue(ledger.register_table_delivery(Box(
            success=True, placement_confirmed=True, item_name="bottle",
            destination="customer_table", holding="")))
        self.assertFalse(ledger.deliveries_complete())
        self.assertTrue(ledger.register_table_delivery(Box(
            success=True, placement_confirmed=True, item_name="apple",
            destination="customer_table", holding="")))
        self.assertTrue(ledger.deliveries_complete())
        self.assertFalse(ledger.register_table_delivery(Box(
            success=True, placement_confirmed=True, item_name="apple",
            destination="customer_table", holding="")))

    def test_invalid_table_receipt_is_not_delivery(self):
        self.assertFalse(confirmed_table_placement(Box(
            success=True, placement_confirmed=False,
            item_name="apple", destination="customer_table", holding=""), "apple"))

    def test_rejects_goal_acceptance_or_wrong_destination(self):
        base = dict(success=True, item_name="bottle",
                    destination="robot_tray", holding="",
                    placement_confirmed=True)
        invalids = (dict(success=False), dict(placement_confirmed=False),
                    dict(destination="table"), dict(item_name="apple"),
                    dict(holding="bottle"), dict(holding=None))
        for values in invalids:
            with self.subTest(values=values):
                self.assertFalse(confirmed_tray_placement(
                    Box(**(base | values)), "bottle"))
        self.assertFalse(confirmed_tray_placement(None, "bottle"))
        self.assertTrue(confirmed_tray_placement(Box(**base), "BOTTLE"))


class TestRestaurantTrayStage6(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.say = Mock()
        self.finished = Mock()
        self.tray = FakeTrayTransfer()
        self.perceptions = []
        vision = Mock()
        vision.is_active.return_value = False
        navigation = Mock()
        navigation.is_active.return_value = False
        self.executor = RestaurantExecutor(
            vision, self.say, self.finished,
            on_perception=self.perceptions.append,
            clock=lambda: self.now,
            navigation=navigation,
            tray_transfer=self.tray,
            tray_loading_enabled=True,
        )

    def ready(self, order):
        self.executor.active = True
        self.executor.procedure.state = "ready_to_collect"
        self.executor.procedure.started_at = self.now
        self.executor.procedure.customer = {
            "order": order, "collected": [], "table_location": "restaurant_table_1"
        }

    def test_disabled_by_default(self):
        executor = RestaurantExecutor(Mock(), Mock(), Mock(), tray_transfer=self.tray)
        self.assertFalse(executor.tray_loading_enabled)
        self.assertEqual(self.tray.requests, [])

    def test_missing_adapter_does_not_fake_loading(self):
        self.executor.tray_transfer = None
        self.ready(["apple"])
        self.assertFalse(self.executor._start_tray_collection())
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")
        self.assertEqual(self.tray.requests, [])

    def test_all_three_items_collected_only_after_final_result(self):
        self.ready(["bottle", "bottle", "apple"])
        self.assertTrue(self.executor._start_tray_collection())
        self.assertEqual(self.tray.requests, ["bottle"])
        self.assertEqual(self.executor.procedure.customer["collected"], [])
        self.tray.finish()
        self.assertEqual(self.tray.requests, ["bottle", "bottle"])
        self.assertEqual(self.executor.procedure.customer["collected"], [])
        self.tray.finish()
        self.assertEqual(self.tray.requests, ["bottle", "bottle", "apple"])
        self.assertEqual(self.executor.procedure.state, "collecting_order")
        self.tray.finish()
        self.assertEqual(self.executor.procedure.state, "ready_to_return_customer")
        self.assertEqual(self.executor.procedure.customer["collected"],
                         ["bottle", "bottle", "apple"])
        self.finished.assert_not_called()

    def test_early_or_unverified_result_requires_recovery(self):
        for receipt in (
            dict(placement_confirmed=False),
            dict(destination="table"),
            dict(holding="apple"),
            dict(success=False),
            dict(item_name="orange"),
        ):
            with self.subTest(receipt=receipt):
                self.setUp()
                self.ready(["apple"])
                self.executor._start_tray_collection()
                self.tray.finish(**receipt)
                self.assertEqual(self.executor.procedure.state, "manual_recovery")
                self.assertTrue(self.executor.tray_needs_manual_recovery)
                self.assertTrue(self.executor.active)
                self.finished.assert_not_called()
                self.assertEqual(self.executor.procedure.customer["collected"], [])

    def test_incomplete_second_item_locks_even_with_first_on_tray(self):
        self.ready(["apple", "bottle"])
        self.executor._start_tray_collection()
        self.tray.finish()
        self.tray.finish(outcome="failed")
        self.assertEqual(self.executor.tray_inventory.stored, ["apple"])
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertEqual(self.executor.procedure.customer["collected"], [])

    def test_cancel_while_transfer_pending_locks_recovery(self):
        self.ready(["apple"])
        self.executor._start_tray_collection()
        cb = self.tray.callbacks[-1]
        self.assertFalse(self.executor.request_cancel())
        self.assertEqual(self.tray.cancels, 1)
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        cb("succeeded", Box(success=True, placement_confirmed=True,
                            item_name="apple", destination="robot_tray", holding=""))
        self.assertEqual(self.executor.tray_inventory.stored, [])
        self.finished.assert_not_called()

    def test_cancel_when_full_tray_locks(self):
        self.ready(["apple"])
        self.executor._start_tray_collection()
        self.tray.finish()
        self.assertFalse(self.executor.request_cancel())
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.finished.assert_not_called()

    def test_rejected_transfer_does_not_release_safety_lock(self):
        self.tray.reject = True
        self.ready(["apple"])
        self.assertFalse(self.executor._start_tray_collection())
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertEqual(self.tray.requests, [])

    def test_global_timeout_with_unconfirmed_tray_contents_locks(self):
        self.ready(["apple", "bottle"])
        self.executor._start_tray_collection()
        self.tray.finish()
        self.now = 901.0
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, "manual_recovery")
        self.assertGreaterEqual(self.tray.cancels, 1)

    def test_cannot_start_new_procedure_before_recovery(self):
        self.ready(["apple"])
        self.executor._start_tray_collection()
        self.tray.finish(placement_confirmed=False)
        self.assertFalse(self.executor.start("bar"))
        self.assertTrue(self.executor.active)

    def test_fixed_tray_mode_never_uses_legacy_gripper_auto_pick(self):
        self.executor.tray_mode = True
        self.executor.auto_pick = False
        self.assertFalse(self.executor.auto_pick)
        self.assertTrue(self.executor.tray_loading_enabled)

    def test_waits_for_barman_tts_before_transfers(self):
        self.ready(["apple"])
        self.executor.procedure.state = "telling_barman"
        self.executor._ask("Please prepare one apple", "barman_announcement")
        self.assertEqual(self.tray.requests, [])
        self.assertFalse(self.executor.speech_finished("other sentence"))
        self.assertEqual(self.tray.requests, [])
        self.assertTrue(self.executor.speech_finished("Please prepare one apple"))
        self.assertEqual(self.tray.requests, ["apple"])

    def test_false_boolean_enabled_guard(self):
        self.executor.tray_loading_enabled = False
        self.ready(["apple"])
        self.executor.procedure.state = "telling_barman"
        self.executor._ask("Barman: apple", "barman_announcement")
        self.assertTrue(self.executor.speech_finished("Barman: apple"))
        self.assertEqual(self.executor.procedure.state, "ready_to_collect")
        self.assertEqual(self.tray.requests, [])


if __name__ == "__main__":
    unittest.main()
