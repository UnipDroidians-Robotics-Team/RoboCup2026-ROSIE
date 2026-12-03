"""Operator stop confirmation and return logic (pure mocks, no motors)."""
from rule_flow_fakes import ConfirmedAction

import unittest
from unittest.mock import Mock

from rosie_interaction.navigation_follow_executor import (
    NavigationFollowExecutor, parse_operator_stop
)
from test_interaction_navigation_follow_stage2 import FakeNavigation, FakeVision


class TestStopPhrase(unittest.TestCase):
    def test_operator_stop_phrases(self):
        for phrase in ("Rosie, stop following me", "stop following me",
                       "Please stop following", "Rosie, don't follow me.",
                       "Hi Rosie, stop following!", "Stop following"):
            self.assertTrue(parse_operator_stop(phrase), phrase)

    def test_stop_phrase_does_not_match_other_commands(self):
        for phrase in ("stop", "stop the task", "stop robot", "stop the restaurant task",
                       "I want to stop following you tomorrow", "please pick a cup", "", None):
            self.assertFalse(parse_operator_stop(phrase), phrase)


class TestStopAndReturn(unittest.TestCase):
    def setUp(self):
        self.nav = FakeNavigation()
        self.vision = FakeVision()
        self.say = Mock()
        self.finished = Mock()
        self.executor = NavigationFollowExecutor(
            self.nav, self.say, self.finished, vision=self.vision,
            door=ConfirmedAction())
        self.assertTrue(self.executor.start("wp1", "hall", "exit"))
        self.nav.finish(True)
        self.nav.finish(True)
        self.nav.finish(True)
        self.assertTrue(self.executor.operator_arrived("Alice"))
        self.vision.finish_register(True, 9)
        self.vision.accept_follow()
        self.assertEqual(self.executor.procedure.state, "following")

    def test_operator_stop_waits_for_terminal_result_then_returns(self):
        self.assertTrue(self.executor.operator_requested_stop())
        self.assertEqual(self.vision.stop_calls, 1)
        self.assertEqual(self.executor.procedure.state, "stopping_follow")
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall"])
        self.finished.assert_not_called()
        self.vision.finish_stop(True)
        self.assertEqual(self.executor.procedure.state, "returning_to_waypoint_2")
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall", "hall"])
        self.finished.assert_not_called()

    def test_rejects_stop_before_and_after_request(self):
        self.assertTrue(self.executor.operator_requested_stop())
        self.assertFalse(self.executor.operator_requested_stop())
        self.assertEqual(self.vision.stop_calls, 1)

    def test_confirmed_stop_returns_and_exits_without_mapped_wp3(self):
        self.executor.operator_requested_stop()
        self.vision.finish_stop(True)
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall", "hall"])
        self.assertEqual(self.executor.procedure.state, "returning_to_waypoint_2")
        self.nav.finish(True)
        self.assertEqual(self.executor.procedure.state, "leaving_arena")
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall", "hall", "exit"])
        self.nav.finish(True)
        self.finished.assert_called_once_with("completed")
        self.assertFalse(self.executor.active)

    def test_return_does_not_start_before_terminal_stop(self):
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall"])
        self.executor.operator_requested_stop()
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall"])
        self.vision.finish_stop(True)
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall", "hall"])

    def test_unconfirmed_action_stop_must_not_navigate(self):
        self.executor.operator_requested_stop()
        self.vision.finish_stop(False)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall"])
        self.finished.assert_called_once_with("failed")

    def test_vision_stop_request_rejected_keeps_lock_while_action_active(self):
        self.vision.stop_allowed = False
        self.assertFalse(self.executor.operator_requested_stop())
        self.assertTrue(self.executor.active)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_not_called()
        self.vision.finish_follow(False)
        self.finished.assert_called_once_with("failed")

    def test_failed_return_does_not_start_exit(self):
        self.executor.operator_requested_stop()
        self.vision.finish_stop(True)
        self.nav.finish(False)
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall", "hall"])
        self.finished.assert_called_once_with("failed")

    def test_failed_exit_does_not_claim_completion(self):
        self.executor.operator_requested_stop()
        self.vision.finish_stop(True)
        self.nav.finish(True)
        self.nav.finish(False)
        self.finished.assert_called_once_with("failed")

    def test_cancel_during_return_does_not_start_exit(self):
        self.executor.operator_requested_stop()
        self.vision.finish_stop(True)
        self.assertTrue(self.executor.request_cancel())
        self.nav.finish(True)
        self.assertEqual(self.nav.requests, ["entrance", "wp1", "hall", "hall"])
        self.finished.assert_called_once_with("cancelled")

    def test_cancel_during_return_waits_for_navigation_result(self):
        self.executor.operator_requested_stop()
        self.vision.finish_stop(True)
        self.assertTrue(self.executor.request_cancel())
        self.finished.assert_not_called()
        self.nav.finish(False)
        self.finished.assert_called_once_with("cancelled")


if __name__ == "__main__":
    unittest.main()
