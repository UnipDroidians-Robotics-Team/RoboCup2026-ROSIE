"""Result-only state transitions for competition object manipulation."""
import unittest

from rosie_interaction.object_manipulation_procedure import ObjectManipulationProcedure


class TestObjectManipulationProcedure(unittest.TestCase):

    def setUp(self):
        self.now = 100.0
        self.procedure = ObjectManipulationProcedure(clock=lambda: self.now)

    def objects(self, count=10):
        return [{"id": f"object-{i}", "name": f"Product {i}",
                 "class": "bottle", "track_id": i} for i in range(1, count + 1)]

    def scanned(self, count=10, target="shelf"):
        self.assertTrue(self.procedure.start(target))
        self.assertTrue(self.procedure.approach_started())
        self.assertTrue(self.procedure.approach_finished(True))
        self.assertTrue(self.procedure.scan_started())
        self.assertTrue(self.procedure.scan_finished(True, self.objects(count)))

    def transferring(self, count=10):
        self.scanned(count)
        self.assertTrue(self.procedure.transfer_started())

    def announced(self, count=5):
        for i in range(1, count + 1):
            self.assertTrue(self.procedure.item_announced(i, "bottle"))

    def finished(self, count=10, delivered=5, success=True):
        self.transferring(count)
        self.announced(delivered)
        self.assertTrue(self.procedure.transfer_finished(
            success, delivered, ["bottle"] * delivered,
            list(range(1, delivered + 1)), "", "" if success else "incomplete"))

    def test_initial_state(self):
        self.assertEqual(self.procedure.state, "idle")

    def test_starts_at_collection_area(self):
        self.assertTrue(self.procedure.start("shelf"))
        self.assertEqual(self.procedure.state, "ready_to_approach")
        self.assertEqual(self.procedure.delivery_target, "shelf")

    def test_only_table_or_shelf(self):
        self.assertFalse(self.procedure.start("person"))
        self.assertFalse(self.procedure.start("random"))

    def test_does_not_start_twice(self):
        self.procedure.start()
        self.assertFalse(self.procedure.start())

    def test_scan_requires_approach_result(self):
        self.procedure.start()
        self.assertFalse(self.procedure.scan_started())
        self.procedure.approach_started()
        self.assertFalse(self.procedure.scan_started())
        self.assertTrue(self.procedure.approach_finished(True))
        self.assertTrue(self.procedure.scan_started())

    def test_approach_failed_blocks_scanning(self):
        self.procedure.start()
        self.procedure.approach_started()
        self.assertFalse(self.procedure.approach_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_scan_failed_blocks_transfer(self):
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(False, self.objects()))
        self.assertFalse(self.procedure.transfer_started())

    def test_recognizes_ten_and_targets_five(self):
        self.scanned()
        self.assertEqual(len(self.procedure.objects), 10)
        self.assertEqual(self.procedure.expected_deliveries, 5)

    def test_fewer_recognized_targets_fewer_deliveries(self):
        self.scanned(count=3)
        self.assertEqual(self.procedure.expected_deliveries, 3)

    def test_rejects_empty_recognition(self):
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(True, []))
        self.assertEqual(self.procedure.state, "failed")

    def test_rejects_more_than_ten_objects(self):
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(True, self.objects(11)))

    def test_rejects_duplicate_vision_id(self):
        seen = self.objects(2)
        seen[1]["id"] = seen[0]["id"]
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(True, seen))

    def test_rejects_duplicate_track_id(self):
        seen = self.objects(2)
        seen[1]["track_id"] = seen[0]["track_id"]
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(True, seen))

    def test_rejects_missing_names_and_classes(self):
        seen = self.objects(1)
        seen[0]["name"] = ""
        seen[0]["class"] = ""
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(True, seen))

    def test_rejects_invalid_track_id(self):
        seen = self.objects(1)
        seen[0]["track_id"] = True
        self.procedure.start()
        self.procedure.approach_started()
        self.procedure.approach_finished(True)
        self.procedure.scan_started()
        self.assertFalse(self.procedure.scan_finished(True, seen))

    def test_find_alone_never_triggers_pick(self):
        self.scanned()
        self.assertEqual(self.procedure.state, "ready_to_transfer")
        self.assertEqual(self.procedure.delivered, 0)

    def test_transfer_needs_explicit_start(self):
        self.scanned()
        self.assertFalse(self.procedure.transfer_finished(True, 5, ["bottle"] * 5,
                                                          [1, 2, 3, 4, 5], ""))
        self.assertEqual(self.procedure.state, "ready_to_transfer")

    def test_announcement_is_once_per_item_index(self):
        self.transferring()
        self.assertTrue(self.procedure.item_announced(1, "bottle"))
        self.assertFalse(self.procedure.item_announced(1, "bottle"))
        self.assertFalse(self.procedure.item_announced(0, "bottle"))

    def test_announcement_only_during_pick_or_place(self):
        self.transferring()
        self.assertFalse(self.procedure.item_announced(1, "bottle", phase="search"))
        self.assertTrue(self.procedure.item_announced(1, "bottle", phase="place"))

    def test_remaining_seconds_for_manipulation_action(self):
        self.procedure.start()
        self.assertEqual(self.procedure.remaining_seconds(), 300.0)
        self.now += 75.5
        self.assertEqual(self.procedure.remaining_seconds(), 224.5)

    def test_cannot_announce_unrecognized_class(self):
        self.transferring()
        self.assertFalse(self.procedure.item_announced(1, "cup"))

    def test_evidence_coverage_must_be_annotated(self):
        self.scanned()
        self.assertFalse(self.procedure.evidence_saved("frame", ["object-1"], False))
        self.assertEqual(self.procedure.evidence, {})

    def test_evidence_can_arrive_before_scan(self):
        self.procedure.start()
        self.assertTrue(self.procedure.evidence_saved("frame", ["object-1"]))
        self.assertEqual(self.procedure.state, "ready_to_approach")

    def test_invalid_or_duplicate_evidence_is_ignored(self):
        self.scanned()
        self.assertFalse(self.procedure.evidence_saved("", ["object-1"]))
        self.assertFalse(self.procedure.evidence_saved("one", []))
        self.assertTrue(self.procedure.evidence_saved("one", ["object-1"]))
        self.assertFalse(self.procedure.evidence_saved("one", ["object-2"]))

    def test_completed_only_after_annotated_evidence_for_every_object(self):
        self.finished()
        self.assertEqual(self.procedure.state, "awaiting_evidence")
        self.assertTrue(self.procedure.evidence_saved("frame", [f"object-{i}" for i in range(1, 10)]))
        self.assertEqual(self.procedure.state, "awaiting_evidence")
        self.assertTrue(self.procedure.evidence_saved("last", ["object-10"]))
        self.assertEqual(self.procedure.state, "completed")

    def test_one_overview_frame_covers_ten_objects(self):
        self.transferring()
        ids = [f"object-{i}" for i in range(1, 11)]
        self.procedure.evidence_saved("overview", ids)
        self.announced()
        self.assertTrue(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 5], ""))
        self.assertEqual(self.procedure.state, "completed")

    def test_partial_delivery_is_preserved_for_scoring(self):
        self.finished(delivered=3, success=False)
        self.assertEqual(self.procedure.delivered, 3)
        self.assertEqual(self.procedure.transfer_error, "incomplete")
        self.procedure.evidence_saved("all", [f"object-{i}" for i in range(1, 11)])
        self.assertEqual(self.procedure.state, "partial")

    def test_success_does_not_allow_missing_deliveries(self):
        self.transferring()
        self.announced(3)
        self.assertFalse(self.procedure.transfer_finished(
            True, 3, ["bottle"] * 3, [1, 2, 3], ""))
        self.assertEqual(self.procedure.state, "failed")

    def test_rejects_unannounced_delivery(self):
        self.transferring()
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 5], ""))
        self.assertIn("announcement", self.procedure.failure_reason)

    def test_rejects_count_or_list_mismatch(self):
        self.transferring()
        self.announced()
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3], ""))

    def test_rejects_more_delivered_than_requested(self):
        self.transferring()
        self.announced()
        self.assertFalse(self.procedure.transfer_finished(
            True, 6, ["bottle"] * 6, [1, 2, 3, 4, 5, 6], ""))

    def test_rejects_unknown_result_track_id(self):
        self.transferring()
        self.announced()
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 99], ""))

    def test_rejects_duplicate_result_track_id(self):
        self.transferring()
        self.announced()
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 4], ""))

    def test_rejects_result_name_incompatible_with_track_id(self):
        self.transferring()
        self.procedure.objects["object-1"]["class"] = "cup"
        self.procedure.objects["object-1"]["name"] = "mug"
        self.announced()
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 5], ""))

    def test_zero_track_ids_are_kept_unverified(self):
        self.transferring()
        self.announced()
        self.assertTrue(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [0, 0, 0, 0, 0], ""))
        self.assertEqual(self.procedure.unverified_deliveries, 5)
        self.assertEqual(self.procedure.state, "awaiting_evidence")

    def test_does_not_continue_if_object_still_held(self):
        self.transferring()
        self.announced()
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 5], "unknown"))
        self.assertEqual(self.procedure.state, "failed")

    def test_cancel_during_manipulation_needs_confirmation(self):
        self.transferring()
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelling")
        self.assertFalse(self.procedure.transfer_finished(True, 0, [], [], ""))
        self.assertTrue(self.procedure.cancellation_finished(True))
        self.assertEqual(self.procedure.state, "cancelled")

    def test_cancel_waiting_for_evidence_is_immediate(self):
        self.finished()
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelled")

    def test_cancellation_refused_is_failure(self):
        self.transferring()
        self.procedure.request_cancel()
        self.assertFalse(self.procedure.cancellation_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_timeout_ends_workflow(self):
        self.procedure.start()
        self.now += 300.0
        self.assertEqual(self.procedure.update(), "failed")
        self.assertIn("time limit", self.procedure.failure_reason)

    def test_late_action_success_after_timeout_is_ignored(self):
        self.transferring()
        self.now += 301.0
        self.assertFalse(self.procedure.transfer_finished(
            True, 5, ["bottle"] * 5, [1, 2, 3, 4, 5], ""))
        self.assertEqual(self.procedure.state, "failed")

    def test_emergency_stop_requires_external_physical_stop(self):
        self.transferring()
        self.assertTrue(self.procedure.emergency_stop("Unsafe approach."))
        self.assertEqual(self.procedure.state, "failed")
        self.assertFalse(self.procedure.transfer_started())

    def test_100_percent_complete_is_not_reusable(self):
        self.finished()
        self.procedure.evidence_saved("all", [f"object-{i}" for i in range(1, 11)])
        self.assertFalse(self.procedure.start())


if __name__ == "__main__":
    unittest.main()
