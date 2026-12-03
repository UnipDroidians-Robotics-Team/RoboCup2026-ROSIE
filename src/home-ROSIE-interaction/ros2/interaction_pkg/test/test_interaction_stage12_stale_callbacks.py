"""Stage 12: delayed network callbacks must never affect a later trial.

Offline simulations of late ROS 2 Action/Service results. These are defenses
against callbacks delayed across trials, not tests of physical cancellation.
"""
from rule_flow_fakes import ConfirmedAction

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.trial_callbacks import trial_callback
from rosie_interaction.navigation_follow_executor import NavigationFollowExecutor
from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor
from rosie_interaction.restaurant_executor import RestaurantExecutor

from test_interaction_navigation_follow_stage2 import (
    FakeNavigation as FollowNavigation, FakeVision as FollowVision,
)
from test_interaction_object_execution_stage2 import (
    FakeNavigation as ObjectNavigation, FakeManipulation as ObjectManipulation,
)
from test_interaction_personal_evidence_link import FakeVision as PersonalVision
from test_interaction_restaurant_bar_return_stage5 import Vision as RestaurantVision, Registrar


class TestTrialCallbackGuard(unittest.TestCase):
    def test_late_result_ignored_after_trial_finishes(self):
        owner = SimpleNamespace(active=True, _trial_generation=5)
        called = Mock(return_value="done")
        callback = trial_callback(owner, called)
        self.assertEqual(callback(True), "done")
        owner.active = False
        self.assertIsNone(callback(False))
        called.assert_called_once_with(True)

    def test_late_result_ignored_after_new_trial_starts(self):
        owner = SimpleNamespace(active=True, _trial_generation=1)
        called = Mock()
        callback = trial_callback(owner, called)
        owner._trial_generation = 2
        callback(True)
        called.assert_not_called()

    def test_current_trial_callback_still_accepts_result_and_kwargs(self):
        owner = SimpleNamespace(active=True, _trial_generation=4)
        called = Mock(return_value=17)
        callback = trial_callback(owner, called)
        self.assertEqual(callback(False, person_id=12), 17)
        called.assert_called_once_with(False, person_id=12)

    def test_old_callback_does_not_call_error_side_effects(self):
        owner = SimpleNamespace(active=True, _trial_generation=9)
        called = Mock(side_effect=RuntimeError("would fail new trial"))
        previous = trial_callback(owner, called)
        owner._trial_generation += 1
        self.assertIsNone(previous("failed", None))
        called.assert_not_called()


class TestExecutorTrialIsolation(unittest.TestCase):
    def test_navigation_old_waypoint_result_cannot_advance_new_run(self):
        nav = FollowNavigation()
        finished = Mock()
        executor = NavigationFollowExecutor(nav, Mock(), finished, vision=FollowVision(), door=ConfirmedAction())
        self.assertTrue(executor.start("wp1", "wp2", "exit"))
        old_result = nav.callback
        executor.procedure.emergency_stop("old run ended")
        executor._finish("failed")
        self.assertTrue(executor.start("wp1", "wp2", "exit"))
        new_result = nav.callback
        self.assertEqual(executor.procedure.state, "entering_arena")
        old_result(True)
        self.assertEqual(executor.procedure.state, "entering_arena")
        self.assertIs(nav.callback, new_result)
        new_result(True)
        self.assertEqual(executor.procedure.state, "navigating_waypoint_1")
        self.assertEqual(finished.call_count, 1)

    def test_navigation_old_follow_acceptance_cannot_advance_new_run(self):
        nav = FollowNavigation()
        vision = FollowVision()
        executor = NavigationFollowExecutor(nav, Mock(), Mock(), vision=vision, door=ConfirmedAction())
        self.assertTrue(executor.start("wp1", "wp2", "exit"))
        nav.finish(True)
        nav.finish(True)
        nav.finish(True)
        self.assertTrue(executor.operator_arrived("Alice"))
        vision.finish_register(True, 12)
        old_accepted = vision.follow_accept_callback
        old_finished = vision.follow_finish_callback
        executor.procedure.emergency_stop("old run ended")
        executor._finish("failed")
        vision.busy = False  # Fake requester acknowledges cancellation.
        self.assertTrue(executor.start("wp1", "wp2", "exit"))
        old_accepted()
        old_finished(False)
        self.assertEqual(executor.procedure.state, "entering_arena")

    def test_object_old_navigation_result_cannot_close_new_run(self):
        nav = ObjectNavigation()
        finished = Mock()
        executor = ObjectManipulationExecutor(nav, Mock(), finished,
                                              manipulation=ObjectManipulation())
        self.assertTrue(executor.start("collection", "table"))
        old_result = nav.callback
        executor.procedure.emergency_stop("old run ended")
        executor._finish("failed")
        self.assertTrue(executor.start("collection", "table"))
        old_result(False)
        self.assertTrue(executor.active)
        self.assertEqual(executor.procedure.state, "approaching")
        nav.callback(True)
        self.assertEqual(executor.procedure.state, "scanning")
        self.assertEqual(finished.call_count, 1)

    def test_object_old_manipulation_result_cannot_fail_new_run(self):
        from test_interaction_object_execution_stage2 import overview
        nav = ObjectNavigation()
        manip = ObjectManipulation()
        executor = ObjectManipulationExecutor(
            nav, Mock(), Mock(), manipulation=manip, auto_transfer=True,
            allowed_classes=["bottle"])
        self.assertTrue(executor.start("collection", "table"))
        nav.finish(True)
        self.assertTrue(executor.evidence_received(overview()))
        old_result = manip.on_finished
        old_feedback = manip.on_feedback
        executor.procedure.emergency_stop("old run ended")
        executor._finish("failed")
        manip.busy = False  # Fake server has completed old goal.
        self.assertTrue(executor.start("collection", "table"))
        old_feedback(SimpleNamespace(phase="pick", index=1, object_name="bottle"))
        old_result("failed", None)
        self.assertEqual(executor.procedure.state, "approaching")
        self.assertTrue(executor.active)

    def test_personal_old_count_result_cannot_introduce_new_operator(self):
        vision = PersonalVision()
        say = Mock()
        executor = PersonalRecognitionExecutor(
            vision, say, Mock(), clock=lambda: 100.0,
            intro_delay_seconds=0.0, approach=ConfirmedAction())
        self.assertTrue(executor.start())
        executor.update()
        old_count = vision.pending_count
        self.assertIsNotNone(old_count)
        executor.procedure._fail("old run ended")
        executor._finish("failed")
        self.assertTrue(executor.start())
        say.reset_mock()
        old_count(True, 1)
        self.assertFalse(executor.introduction_issued)
        say.assert_not_called()
        executor.update()
        vision.pending_count(True, 1)
        self.assertTrue(executor.introduction_issued)

    def test_restaurant_old_bar_registration_cannot_start_new_approach(self):
        vision = RestaurantVision()
        registrar = Registrar()
        executor = RestaurantExecutor(
            vision, Mock(), Mock(), bar_registrar=registrar,
            table_registrar=registrar, menu_items=["bottle"])
        self.assertTrue(executor.start("bar"))
        old_registration = registrar.callback
        executor.procedure.emergency_stop("old run ended")
        executor._finish("failed")
        self.assertTrue(executor.start("bar"))
        old_registration(True)
        self.assertEqual(executor.procedure.state, "registering_bar")
        self.assertIsNone(vision.finished)
        registrar.finish(True)
        self.assertEqual(executor.procedure.state, "waiting_for_customer")
        self.assertIsNotNone(vision.finished)

    def test_restaurant_old_approach_result_cannot_change_new_customer(self):
        vision = RestaurantVision()
        executor = RestaurantExecutor(vision, Mock(), Mock(), menu_items=["bottle"])
        self.assertTrue(executor.start("bar"))
        old_approach = vision.finished
        executor.procedure.emergency_stop("old run ended")
        executor._finish("failed")
        vision.busy = False
        self.assertTrue(executor.start("bar"))
        old_approach(True, 13, False)
        self.assertEqual(executor.procedure.state, "waiting_for_customer")
        self.assertIsNone(executor.procedure.customer)
        vision.arrive(7)
        self.assertIsNotNone(executor.procedure.customer)


if __name__ == "__main__":
    unittest.main()
