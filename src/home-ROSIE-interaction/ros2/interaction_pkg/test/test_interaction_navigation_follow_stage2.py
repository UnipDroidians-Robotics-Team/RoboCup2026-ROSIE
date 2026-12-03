"""Stage two: register operator and follow on confirmed ROS 2 results."""
from rule_flow_fakes import ConfirmedAction

import unittest
from unittest.mock import Mock

from rosie_interaction.navigation_follow_executor import (
    NavigationFollowExecutor, parse_operator_introduction
)


class FakeNavigation:
    def __init__(self):
        self.requests = []
        self.callback = None
        self.busy = False
        self.cancel_calls = 0

    def send_request(self, destination, on_finished=None, announce=True):
        self.requests.append(destination)
        self.callback = on_finished
        self.busy = True
        return True

    def finish(self, success):
        callback = self.callback
        self.busy = False
        self.callback = None
        callback(success)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return True


class FakeVision:
    def __init__(self):
        self.register_calls = []
        self.follow_calls = []
        self.register_callback = None
        self.follow_accept_callback = None
        self.follow_finish_callback = None
        self.follow_stopped_callback = None
        self.busy = False
        self.accept_register = True
        self.allow_follow = True
        self.cancel_calls = 0
        self.stop_calls = 0
        self.stop_allowed = True

    def stop_following(self):
        self.stop_calls += 1
        return self.stop_allowed

    def finish_stop(self, confirmed):
        self.busy = False
        callback = self.follow_stopped_callback
        self.follow_stopped_callback = None
        callback(confirmed)

    def send_register_request(self, name, on_finished=None, announce=True):
        if not self.accept_register or self.busy:
            return False
        self.busy = True
        self.register_calls.append(name)
        self.register_callback = on_finished
        return True

    def finish_register(self, success=True, person_id=12):
        callback = self.register_callback
        self.busy = False
        self.register_callback = None
        callback(success, person_id)

    def send_follow_request(self, name, on_accepted=None, on_finished=None,
                            on_stopped=None):
        if not self.allow_follow or self.busy:
            return False
        self.follow_calls.append(name)
        self.busy = True
        self.follow_accept_callback = on_accepted
        self.follow_finish_callback = on_finished
        self.follow_stopped_callback = on_stopped
        return True

    def accept_follow(self):
        self.follow_accept_callback()

    def finish_follow(self, success=True):
        self.busy = False
        callback = self.follow_finish_callback
        self.follow_finish_callback = None
        callback(success)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return True


class TestOperatorIntroduction(unittest.TestCase):
    def test_name_after_wake_word_was_removed_by_stt(self):
        self.assertEqual(parse_operator_introduction("I'm Alice"), "Alice")
        self.assertEqual(parse_operator_introduction("My name is Bob"), "Bob")

    def test_full_phrase_for_direct_text_input(self):
        self.assertEqual(parse_operator_introduction("Hi Rosie, I'm Chris!"), "Chris")
        self.assertEqual(parse_operator_introduction("Rosie, I am Mary Jane."), "Mary Jane")

    def test_rejects_unrelated_and_ambiguous_commands(self):
        for phrase in ("go to the kitchen", "I'm", "I'm holding a blue object now",
                       "Rosie start the restaurant task", "my name is 123", None, ""):
            with self.subTest(phrase=phrase):
                self.assertIsNone(parse_operator_introduction(phrase))


class TestNavigationFollowStageTwo(unittest.TestCase):
    def setUp(self):
        self.nav = FakeNavigation()
        self.vision = FakeVision()
        self.say = Mock()
        self.done = Mock()
        self.time = 100.0
        self.executor = NavigationFollowExecutor(
            self.nav, self.say, self.done,
            clock=lambda: self.time, vision=self.vision,
            door=ConfirmedAction())

    def arrive_at_waypoint_two(self):
        self.assertTrue(self.executor.start("doorway", "hall", "exit"))
        self.nav.finish(True)
        self.nav.finish(True)
        self.nav.finish(True)
        self.assertEqual(self.executor.procedure.state, "waiting_for_operator")

    def register_operator(self, name="Alice"):
        self.arrive_at_waypoint_two()
        self.assertTrue(self.executor.operator_arrived(name))
        self.assertEqual(self.vision.register_calls, [name])
        self.assertEqual(self.executor.procedure.state, "registering_operator")

    def test_registration_never_starts_before_waypoint_two(self):
        self.executor.start("doorway", "hall", "exit")
        self.assertFalse(self.executor.operator_arrived("Alice"))
        self.nav.finish(True)
        self.assertFalse(self.executor.operator_arrived("Alice"))
        self.assertEqual(self.vision.register_calls, [])

    def test_waits_for_operator_after_reaching_waypoint_two(self):
        self.arrive_at_waypoint_two()
        self.assertEqual(self.vision.register_calls, [])
        self.assertEqual(self.vision.follow_calls, [])
        self.done.assert_not_called()

    def test_ignores_blank_or_duplicate_registration(self):
        self.arrive_at_waypoint_two()
        self.assertFalse(self.executor.operator_arrived(""))
        self.assertTrue(self.executor.operator_arrived("Alice"))
        self.assertFalse(self.executor.operator_arrived("Bob"))
        self.assertEqual(self.vision.register_calls, ["Alice"])

    def test_waits_for_register_result_before_follow_request(self):
        self.register_operator()
        self.assertEqual(self.vision.follow_calls, [])
        self.vision.finish_register(True, 12)
        self.assertEqual(self.vision.follow_calls, ["Alice"])
        self.assertEqual(self.executor.procedure.person_id, 12)
        self.assertEqual(self.executor.procedure.state, "ready_to_follow")
        self.done.assert_not_called()

    def test_follow_goal_acceptance_does_not_claim_completion(self):
        self.register_operator()
        self.vision.finish_register(True, 12)
        self.vision.accept_follow()
        self.assertEqual(self.executor.procedure.state, "following")
        self.done.assert_not_called()

    def test_registration_rejection_finishes_with_failure(self):
        self.register_operator()
        self.vision.finish_register(False, -1)
        self.assertEqual(self.vision.follow_calls, [])
        self.done.assert_called_once_with("failed")

    def test_registration_success_follows_by_name_without_result_id(self):
        self.register_operator()
        self.vision.finish_register(True, -1)
        self.assertEqual(self.vision.follow_calls, ["Alice"])
        self.done.assert_not_called()

    def test_registration_dispatch_failure_ends_procedure(self):
        self.arrive_at_waypoint_two()
        self.vision.accept_register = False
        self.assertFalse(self.executor.operator_arrived("Alice"))
        self.assertEqual(self.executor.procedure.state, "failed")
        self.done.assert_called_once_with("failed")

    def test_follow_dispatch_failure_ends_procedure(self):
        self.register_operator()
        self.vision.allow_follow = False
        self.vision.finish_register(True, 4)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.done.assert_called_once_with("failed")

    def test_follow_goal_rejection_ends_procedure(self):
        self.register_operator()
        self.vision.finish_register(True, 4)
        self.vision.finish_follow(False)
        self.done.assert_called_once_with("failed")

    def test_follow_ending_early_is_not_waypoint_three_confirmation(self):
        self.register_operator()
        self.vision.finish_register(True, 4)
        self.vision.accept_follow()
        self.vision.finish_follow(True)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.assertFalse(self.executor.procedure.follow_stopped)
        self.assertEqual(self.nav.requests, ["entrance", "doorway", "hall"])
        self.done.assert_called_once_with("failed")

    def test_cancelling_registration_waits_for_final_result(self):
        self.register_operator()
        self.assertTrue(self.executor.request_cancel())
        self.done.assert_not_called()
        self.assertTrue(self.executor.active)
        self.vision.finish_register(False, -1)
        self.done.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.active)

    def test_cancelling_following_waits_for_final_result(self):
        self.register_operator()
        self.vision.finish_register(True, 8)
        self.vision.accept_follow()
        self.assertTrue(self.executor.request_cancel())
        self.done.assert_not_called()
        self.vision.finish_follow(False)
        self.done.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.active)

    def test_cancel_during_pending_follow_goal_keeps_lock_until_result(self):
        self.register_operator()
        self.vision.finish_register(True, 8)
        self.assertEqual(self.executor.procedure.state, "ready_to_follow")
        self.assertTrue(self.executor.request_cancel())
        self.assertEqual(self.executor.procedure.state, "cancelling")
        # A server may accept a goal after stop was requested.
        self.vision.accept_follow()
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.vision.finish_follow(False)
        self.done.assert_called_once_with("cancelled")

    def test_timeout_while_registering_waits_for_action_end(self):
        self.register_operator()
        self.time += 301
        self.executor.update()
        self.assertTrue(self.executor.active)
        self.assertEqual(self.vision.cancel_calls, 1)
        self.done.assert_not_called()
        self.executor.update()
        self.assertEqual(self.vision.cancel_calls, 1)
        self.vision.finish_register(False, -1)
        self.done.assert_called_once_with("failed")

    def test_timeout_while_following_waits_for_action_end(self):
        self.register_operator()
        self.vision.finish_register(True, 8)
        self.vision.accept_follow()
        self.time += 301
        self.executor.update()
        self.assertTrue(self.executor.active)
        self.assertEqual(self.vision.cancel_calls, 1)
        self.vision.finish_follow(False)
        self.done.assert_called_once_with("failed")

    def test_timeout_while_waiting_for_operator_fails_without_action(self):
        self.arrive_at_waypoint_two()
        self.time += 301
        self.executor.update()
        self.done.assert_called_once_with("failed")
        self.assertEqual(self.vision.cancel_calls, 0)


if __name__ == "__main__":
    unittest.main()
