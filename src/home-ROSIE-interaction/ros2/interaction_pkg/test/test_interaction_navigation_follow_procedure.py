"""State transitions for Navigation and Follow Me without ROS 2 hardware."""
import unittest

from rosie_interaction.navigation_follow_procedure import NavigationFollowProcedure


class TestNavigationFollowProcedure(unittest.TestCase):

    def setUp(self):
        self.time = 100.0
        self.procedure = NavigationFollowProcedure(clock=lambda: self.time)

    def start(self):
        self.assertTrue(self.procedure.start("waypoint 1", "waypoint 2", "exit", operator_name="Alice"))

    def at_waypoint_2(self):
        self.start()
        self.assertTrue(self.procedure.door_opened())
        self.assertTrue(self.procedure.entrance_started())
        self.assertTrue(self.procedure.entrance_finished(True))
        self.assertTrue(self.procedure.waypoint_1_started())
        self.assertTrue(self.procedure.waypoint_1_finished(True))
        self.assertTrue(self.procedure.waypoint_2_started())
        self.assertTrue(self.procedure.waypoint_2_finished(True))

    def following(self):
        self.at_waypoint_2()
        self.assertTrue(self.procedure.operator_arrived())
        self.assertTrue(self.procedure.registration_started())
        self.assertTrue(self.procedure.registration_finished(True, 11))
        self.assertTrue(self.procedure.following_started())

    def ready_to_return(self):
        self.following()
        self.assertTrue(self.procedure.operator_requested_stop())
        self.assertTrue(self.procedure.following_finished(True))

    def test_starts_waiting_for_door(self):
        self.start()
        self.assertEqual(self.procedure.state, "waiting_for_door")
        self.assertEqual(self.procedure.waypoint_1, "waypoint 1")
        self.assertEqual(self.procedure.waypoint_2, "waypoint 2")
        self.assertEqual(self.procedure.exit_location, "exit")

    def test_rejects_invalid_destinations(self):
        self.assertFalse(self.procedure.start("", "waypoint 2", "exit"))
        self.assertFalse(self.procedure.start("waypoint 1", "  ", "exit"))
        self.assertFalse(self.procedure.start("waypoint 1", "waypoint 2", 2))
        self.assertEqual(self.procedure.state, "idle")

    def test_rejects_invalid_operator_name(self):
        self.assertFalse(self.procedure.start("one", "two", "exit", operator_name=1))

    def test_does_not_start_twice(self):
        self.start()
        self.assertFalse(self.procedure.start("other", "other", "other"))

    def test_cannot_navigate_before_door_opens(self):
        self.start()
        self.assertFalse(self.procedure.waypoint_1_started())
        self.assertEqual(self.procedure.state, "waiting_for_door")

    def test_second_waypoint_waits_for_first_result(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.assertFalse(self.procedure.waypoint_2_started())
        self.assertTrue(self.procedure.waypoint_1_finished(True))
        self.assertTrue(self.procedure.waypoint_2_started())

    def test_first_waypoint_failure_blocks_next_step(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.assertFalse(self.procedure.waypoint_1_finished(False))
        self.assertEqual(self.procedure.state, "failed")
        self.assertFalse(self.procedure.waypoint_2_started())

    def test_second_waypoint_failure_blocks_registration(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.procedure.waypoint_1_finished(True)
        self.procedure.waypoint_2_started()
        self.assertFalse(self.procedure.waypoint_2_finished(False))
        self.assertFalse(self.procedure.operator_arrived())

    def test_operator_must_arrive_before_registration(self):
        self.at_waypoint_2()
        self.assertFalse(self.procedure.registration_started())
        self.assertTrue(self.procedure.operator_arrived())
        self.assertTrue(self.procedure.registration_started())

    def test_registration_success_does_not_require_valid_id(self):
        self.at_waypoint_2()
        self.procedure.operator_arrived()
        self.procedure.registration_started()
        self.assertTrue(self.procedure.registration_finished(True, -1))
        self.assertEqual(self.procedure.state, "ready_to_follow")

    def test_registration_failure_does_not_start_following(self):
        self.at_waypoint_2()
        self.procedure.operator_arrived()
        self.procedure.registration_started()
        self.assertFalse(self.procedure.registration_finished(False, 15))
        self.assertFalse(self.procedure.following_started())

    def test_follow_uses_real_registration_result(self):
        self.following()
        self.assertEqual(self.procedure.person_id, 11)
        self.assertEqual(self.procedure.state, "following")

    def test_cannot_return_without_operator_stop(self):
        self.following()
        self.assertFalse(self.procedure.return_started())

    def test_stop_request_does_not_prove_following_stopped(self):
        self.following()
        self.assertTrue(self.procedure.operator_requested_stop())
        self.assertEqual(self.procedure.state, "stopping_follow")
        self.assertFalse(self.procedure.return_started())

    def test_operator_stop_and_terminal_result_allow_return_without_mapped_wp3(self):
        self.following()
        self.procedure.operator_requested_stop()
        self.assertTrue(self.procedure.following_finished(True))
        self.assertEqual(self.procedure.state, "ready_to_return")
        self.assertTrue(self.procedure.return_started())

    def test_stop_records_operator_defined_location_without_pose_claim(self):
        self.following()
        self.procedure.operator_requested_stop()
        self.procedure.following_finished(True)
        self.assertEqual(self.procedure.state, "ready_to_return")
        self.assertEqual(self.procedure.stop_location_source, "operator_command")

    def test_unexpected_follow_end_is_failure(self):
        self.following()
        self.assertFalse(self.procedure.following_finished(True))
        self.assertEqual(self.procedure.state, "failed")

    def test_stop_rejected_is_failure(self):
        self.following()
        self.procedure.operator_requested_stop()
        self.assertFalse(self.procedure.following_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_complete_route_requires_results(self):
        self.ready_to_return()
        self.assertTrue(self.procedure.return_started())
        self.assertFalse(self.procedure.exit_started())
        self.assertTrue(self.procedure.return_finished(True))
        self.assertTrue(self.procedure.exit_started())
        self.assertTrue(self.procedure.exit_finished(True))
        self.assertEqual(self.procedure.state, "completed")

    def test_return_failure_blocks_exit(self):
        self.ready_to_return()
        self.procedure.return_started()
        self.assertFalse(self.procedure.return_finished(False))
        self.assertFalse(self.procedure.exit_started())

    def test_exit_failure_does_not_complete(self):
        self.ready_to_return()
        self.procedure.return_started()
        self.procedure.return_finished(True)
        self.procedure.exit_started()
        self.assertFalse(self.procedure.exit_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_limit_is_five_minutes_from_start(self):
        self.start()
        self.time += 299.9
        self.assertEqual(self.procedure.update(), "waiting_for_door")
        self.time += 0.1
        self.assertEqual(self.procedure.update(), "failed")
        self.assertIn("time limit", self.procedure.failure_reason)

    def test_late_success_after_timeout_does_not_advance(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.time += 301.0
        self.assertFalse(self.procedure.waypoint_1_finished(True))
        self.assertEqual(self.procedure.state, "failed")

    def test_cancel_during_active_action_needs_confirmation(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelling")
        self.assertFalse(self.procedure.waypoint_1_finished(True))
        self.assertTrue(self.procedure.cancellation_finished(True))
        self.assertEqual(self.procedure.state, "cancelled")

    def test_cancel_in_idle_wait_finishes_immediately(self):
        self.start()
        self.assertTrue(self.procedure.request_cancel())
        self.assertEqual(self.procedure.state, "cancelled")

    def test_cancel_rejection_is_failure(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.procedure.request_cancel()
        self.assertFalse(self.procedure.cancellation_finished(False))
        self.assertEqual(self.procedure.state, "failed")

    def test_emergency_stop_records_failure(self):
        self.following()
        self.assertTrue(self.procedure.emergency_stop("Obstacle collision."))
        self.assertEqual(self.procedure.state, "failed")
        self.assertEqual(self.procedure.failure_reason, "Obstacle collision.")
        self.assertFalse(self.procedure.operator_requested_stop())

    def test_rejects_operator_stop_before_following(self):
        self.at_waypoint_2()
        self.assertFalse(self.procedure.operator_requested_stop())

    def test_result_type_must_be_boolean_true(self):
        self.start()
        self.procedure.door_opened()
        self.procedure.entrance_started()
        self.procedure.entrance_finished(True)
        self.procedure.waypoint_1_started()
        self.assertFalse(self.procedure.waypoint_1_finished(1))
        self.assertEqual(self.procedure.state, "failed")

    def test_cannot_reuse_completed_procedure_without_reset(self):
        self.ready_to_return()
        self.procedure.return_started()
        self.procedure.return_finished(True)
        self.procedure.exit_started()
        self.procedure.exit_finished(True)
        self.assertFalse(self.procedure.start("one", "two", "exit"))
        self.procedure.reset()
        self.assertTrue(self.procedure.start("one", "two", "exit"))


if __name__ == "__main__":
    unittest.main()
