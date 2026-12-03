"""Personal Recognition state transitions without ROS 2 or camera hardware."""
import unittest

from rosie_interaction.personal_recognition_procedure import PersonalRecognitionProcedure


class TestPersonalRecognitionProcedure(unittest.TestCase):

    def setUp(self):
        self.time = 100.0
        self.procedure = PersonalRecognitionProcedure(clock=lambda: self.time)

    def register(self):
        self.assertTrue(self.procedure.start("Alice"))
        self.assertTrue(self.procedure.registration_finished(True, 7))

    def ready_to_turn(self):
        self.register()
        self.assertTrue(self.procedure.registration_announcement_finished())
        self.time += 60.0
        self.assertEqual(self.procedure.update(), "ready_to_turn")

    def ready_to_count(self):
        self.ready_to_turn()
        self.assertTrue(self.procedure.turn_started())
        self.assertTrue(self.procedure.turn_finished(True))
        self.assertEqual(self.procedure.state, "ready_to_count")
        self.assertFalse(self.procedure.approach_started())
        self.assertFalse(self.procedure.identification_started())

    def approach_operator(self):
        self.assertTrue(self.procedure.identification_started())
        self.assertTrue(self.procedure.identification_finished(True, " Alice "))
        self.assertEqual(self.procedure.state, "announcing_recognition")
        self.assertFalse(self.procedure.approach_started())
        self.assertTrue(self.procedure.recognition_announcement_finished())
        self.assertTrue(self.procedure.approach_started())
        self.assertTrue(self.procedure.approach_finished(True))

    def test_registering_requires_real_result(self):
        self.assertTrue(self.procedure.start("Alice"))
        self.assertEqual(self.procedure.state, "registering")
        self.assertFalse(self.procedure.registration_announcement_finished())
        self.assertEqual(self.procedure.state, "registering")

    def test_registration_failure_does_not_advance(self):
        self.assertTrue(self.procedure.start("Alice"))
        self.assertFalse(self.procedure.registration_finished(False, -1))
        self.assertEqual(self.procedure.state, "failed")

    def test_registration_success_does_not_require_person_id(self):
        self.assertTrue(self.procedure.start("Alice"))
        self.assertTrue(self.procedure.registration_finished(True, -1))
        self.assertIsNone(self.procedure.person_id)
        self.assertEqual(self.procedure.state, "announcing_registration")

    def test_wait_begins_after_registration_announcement(self):
        self.register()
        self.time += 80.0
        self.assertEqual(self.procedure.update(), "announcing_registration")
        self.assertTrue(self.procedure.registration_announcement_finished())
        self.assertEqual(self.procedure.update(), "waiting")
        self.time += 59.9
        self.assertEqual(self.procedure.update(), "waiting")
        self.time += 0.1
        self.assertEqual(self.procedure.update(), "ready_to_turn")

    def test_cannot_turn_before_one_minute(self):
        self.register()
        self.assertTrue(self.procedure.registration_announcement_finished())
        self.time += 59.0
        self.assertFalse(self.procedure.turn_started())
        self.assertEqual(self.procedure.state, "waiting")

    def test_turn_waits_for_result_to_start_recognition(self):
        self.ready_to_turn()
        self.assertTrue(self.procedure.turn_started())
        self.assertFalse(self.procedure.identification_started())
        self.assertTrue(self.procedure.turn_finished(True))
        self.assertEqual(self.procedure.state, "ready_to_count")
        self.assertFalse(self.procedure.approach_started())
        self.procedure.count_started()
        self.procedure.count_finished(True, 3)
        self.assertTrue(self.procedure.identification_started())

    def test_failed_turn_does_not_start_identification(self):
        self.ready_to_turn()
        self.assertTrue(self.procedure.turn_started())
        self.assertFalse(self.procedure.turn_finished(False))
        self.assertFalse(self.procedure.identification_started())

    def test_wrong_person_cannot_count_as_identified(self):
        self.ready_to_turn()
        self.procedure.turn_started()
        self.procedure.turn_finished(True)
        self.assertEqual(self.procedure.state, "ready_to_count")
        self.assertFalse(self.procedure.approach_started())
        self.procedure.count_started()
        self.procedure.count_finished(True, 3)
        self.procedure.identification_started()
        self.assertFalse(self.procedure.identification_finished(True, "Bob"))
        self.assertEqual(self.procedure.state, "failed")

    def test_count_minus_one_means_unavailable(self):
        self.ready_to_count()
        self.assertTrue(self.procedure.count_started())
        self.assertFalse(self.procedure.count_finished(True, -1))
        self.assertEqual(self.procedure.state, "failed")

    def test_zero_count_is_valid_result_not_proof_of_correctness(self):
        self.ready_to_count()
        self.procedure.count_started()
        self.assertTrue(self.procedure.count_finished(True, 0))
        self.assertEqual(self.procedure.crowd_count, 0)
        self.assertEqual(self.procedure.state, "ready_to_identify")

    def test_finishes_only_with_both_visual_evidences(self):
        self.ready_to_count()
        self.procedure.count_started()
        self.assertTrue(self.procedure.count_finished(True, 5))
        self.approach_operator()
        self.assertTrue(self.procedure.evidence_saved("crowd"))
        self.assertEqual(self.procedure.state, "awaiting_evidence")
        self.assertTrue(self.procedure.evidence_saved("operator"))
        self.assertEqual(self.procedure.state, "completed")

    def test_images_can_arrive_before_count(self):
        self.ready_to_count()
        self.procedure.evidence_saved("operator")
        self.procedure.evidence_saved("crowd")
        self.procedure.count_started()
        self.assertTrue(self.procedure.count_finished(True, 3))
        self.assertEqual(self.procedure.state, "ready_to_identify")
        self.approach_operator()
        self.assertEqual(self.procedure.state, "completed")

    def test_invalid_evidence_kind_is_ignored(self):
        self.assertTrue(self.procedure.start())
        self.assertFalse(self.procedure.evidence_saved("object"))
        self.assertFalse(self.procedure.person_evidence)

    def test_no_duplicate_start(self):
        self.assertTrue(self.procedure.start())
        self.assertFalse(self.procedure.start("Bob"))
        self.assertEqual(self.procedure.state, "registering")

    def test_wait_can_be_cancelled_without_action_result(self):
        self.register()
        self.procedure.registration_announcement_finished()
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelled")

    def test_active_cancel_needs_confirmation(self):
        self.procedure.start()
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelling")
        self.assertFalse(self.procedure.registration_finished(True, 7))
        self.assertTrue(self.procedure.cancellation_finished(True))
        self.assertEqual(self.procedure.state, "cancelled")

    def test_timeout_is_not_a_success(self):
        self.procedure.start()
        self.time += 300.0
        self.assertEqual(self.procedure.update(), "failed")
        self.assertIn("time limit", self.procedure.failure_reason)

    def test_late_callback_does_not_change_completed_state(self):
        self.ready_to_count()
        self.procedure.evidence_saved("operator")
        self.procedure.evidence_saved("crowd")
        self.procedure.count_started()
        self.procedure.count_finished(True, 5)
        self.approach_operator()
        self.assertFalse(self.procedure.registration_finished(True, 2))
        self.assertEqual(self.procedure.state, "completed")


if __name__ == "__main__":
    unittest.main()
