"""Stage 11: deterministic multi-step competition acceptance scenarios.

These simulations exercise the REAL procedure executors and their callback
boundaries through fake ROS requesters. They do not validate motors, sensors,
network delivery, or the unconfirmed fixed-tray PickObject source protocol.
"""
from rule_flow_fakes import ConfirmedAction

import json
import unittest
from unittest.mock import Mock

from rosie_interaction.procedure_activation import ProcedureActivation, PROCEDURES
from rosie_interaction.navigation_follow_executor import NavigationFollowExecutor
from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor
from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.vision_persons import VisionPersons

from test_interaction_navigation_follow_stage2 import (
    FakeNavigation as FollowNavigation, FakeVision as FollowVision,
)
from test_interaction_object_execution_stage2 import (
    FakeNavigation as ObjectNavigation, FakeManipulation as ObjectManipulation, overview,
)
from test_interaction_personal_evidence_link import FakeVision as PersonalVision, evidence
from test_interaction_restaurant_bar_return_stage5 import (
    Vision as RestaurantVision, Registrar, Navigation as RestaurantNavigation,
)
from test_interaction_restaurant_tray_delivery_stage7 import FakeTray


class TestExclusiveTaskLifecycle(unittest.TestCase):
    """Selection and cancellation cannot unlock another moving task."""

    def setUp(self):
        self.selector = ProcedureActivation()

    def test_every_procedure_blocks_every_competitor(self):
        for active in PROCEDURES:
            with self.subTest(active=active):
                p = ProcedureActivation()
                self.assertTrue(p.start(active, execution_connected=True)[0])
                for other in PROCEDURES:
                    self.assertFalse(p.start(other)[0])
                    self.assertEqual(p.active, active)
                self.assertTrue(p.complete())
                self.assertIsNone(p.active)

    def test_physical_activity_rejects_new_task(self):
        for name in PROCEDURES:
            with self.subTest(name=name):
                self.assertFalse(self.selector.start(name, robot_busy=True)[0])
                self.assertIsNone(self.selector.active)

    def test_accepted_cancel_is_not_final_result(self):
        self.selector.start('navigation_follow', execution_connected=True)
        self.assertTrue(self.selector.request_stop(robot_busy=True, cancel_accepted=True)[0])
        self.assertTrue(self.selector.stop_pending)
        self.assertFalse(self.selector.confirm_stopped(robot_busy=True, result_confirmed=True))
        self.assertFalse(self.selector.start('restaurant')[0])
        self.assertFalse(self.selector.complete(robot_busy=False))
        self.assertEqual(self.selector.active, 'navigation_follow')
        self.assertTrue(self.selector.confirm_stopped(robot_busy=False, result_confirmed=True))
        self.assertTrue(self.selector.start('restaurant')[0])

    def test_unconfirmed_cancel_cannot_open_new_task(self):
        self.selector.start('object_manipulation', execution_connected=True)
        self.assertFalse(self.selector.request_stop(robot_busy=True, cancel_accepted=False)[0])
        self.assertEqual(self.selector.active, 'object_manipulation')
        self.assertFalse(self.selector.start('personal_recognition')[0])

    def test_cancel_result_must_be_explicit(self):
        self.selector.start('restaurant', execution_connected=True)
        self.selector.request_stop(robot_busy=True, cancel_accepted=True)
        self.assertFalse(self.selector.confirm_stopped(robot_busy=False, result_confirmed=False))
        self.assertEqual(self.selector.active, 'restaurant')

    def test_clean_completion_then_reentry(self):
        self.assertTrue(self.selector.start('verbal_interaction')[0])
        self.assertTrue(self.selector.complete())
        self.assertTrue(self.selector.start('personal_recognition', execution_connected=True)[0])
        self.assertTrue(self.selector.request_stop(robot_busy=False)[0])
        self.assertTrue(self.selector.start('navigation_follow')[0])


class TestNavigationFollowMission(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.nav = FollowNavigation()
        self.vision = FollowVision()
        self.done = Mock()
        self.executor = NavigationFollowExecutor(
            self.nav, Mock(), self.done, clock=lambda: self.now, vision=self.vision, door=ConfirmedAction())

    def reach_follow(self):
        self.assertTrue(self.executor.start('wp1', 'wp2', 'exit'))
        self.nav.finish(True)
        self.nav.finish(True)
        self.nav.finish(True)
        self.assertTrue(self.executor.operator_arrived('Alice'))
        self.vision.finish_register(True, 12)
        self.vision.accept_follow()
        self.assertEqual(self.executor.procedure.state, 'following')

    def test_complete_mission_requires_operator_stop_and_terminal_result(self):
        self.reach_follow()
        self.assertTrue(self.executor.operator_requested_stop())
        self.assertEqual(self.nav.requests, ['entrance', 'wp1', 'wp2'])
        self.vision.finish_stop(True)
        self.assertEqual(self.nav.requests, ['entrance', 'wp1', 'wp2', 'wp2'])
        self.nav.finish(True)
        self.nav.finish(True)
        self.done.assert_called_once_with('completed')
        self.assertEqual(self.nav.requests, ['entrance', 'wp1', 'wp2', 'wp2', 'exit'])

    def test_pending_stop_result_must_not_start_return(self):
        self.reach_follow()
        self.assertEqual(len(self.nav.requests), 3)
        self.assertTrue(self.executor.operator_requested_stop())
        self.assertEqual(len(self.nav.requests), 3)
        self.vision.finish_stop(True)
        self.assertEqual(self.nav.requests[-1], 'wp2')
        self.assertEqual(len(self.nav.requests), 4)

    def test_follow_reaching_its_own_result_early_fails(self):
        self.reach_follow()
        self.vision.finish_follow(True)
        self.done.assert_called_once_with('failed')
        self.assertEqual(self.nav.requests, ['entrance', 'wp1', 'wp2'])

    def test_navigation_failure_does_not_register_operator(self):
        self.assertTrue(self.executor.start('wp1', 'wp2', 'exit'))
        self.nav.finish(False)
        self.done.assert_called_once_with('failed')
        self.assertEqual(self.vision.register_calls, [])

    def test_cancel_during_follow_waits_for_result(self):
        self.reach_follow()
        self.assertTrue(self.executor.request_cancel())
        self.done.assert_not_called()
        self.assertFalse(self.executor.start('new1', 'new2', 'exit'))
        self.vision.finish_follow(False)
        self.done.assert_called_once_with('cancelled')
        self.assertEqual(self.nav.requests, ['entrance', 'wp1', 'wp2'])

    def test_timeout_requires_requester_idle_before_unlock(self):
        self.assertTrue(self.executor.start('wp1', 'wp2', 'exit'))
        self.now += 301
        self.executor.update()
        self.assertEqual(self.nav.cancel_calls, 1)
        self.done.assert_not_called()
        self.nav.finish(False)
        self.done.assert_called_once_with('failed')
        self.assertFalse(self.executor.active)

    def test_failed_mission_can_restart_once_all_results_finished(self):
        self.assertTrue(self.executor.start('wp1', 'wp2', 'exit'))
        self.nav.finish(False)
        self.assertTrue(self.executor.start('other1', 'other2', 'exit'))
        self.assertEqual(self.nav.requests, ['entrance', 'entrance'])


class TestObjectRecognitionMission(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.nav = ObjectNavigation()
        self.manip = ObjectManipulation()
        self.done = Mock()
        self.executor = ObjectManipulationExecutor(
            self.nav, Mock(), self.done, clock=lambda: self.now,
            manipulation=self.manip, auto_transfer=True, allowed_classes=['bottle'])

    def reach_scan(self):
        self.assertTrue(self.executor.start('collection', 'table'))
        self.nav.finish(True)
        self.assertEqual(self.executor.procedure.state, 'scanning')

    def reach_transfer(self):
        self.reach_scan()
        self.assertTrue(self.executor.evidence_received(overview()))
        self.assertEqual(self.executor.procedure.state, 'transferring')

    def test_real_end_to_end_needs_observation_and_terminal_result(self):
        self.reach_transfer()
        self.assertEqual(self.manip.requests[0]['object_names'], ['bottle'])
        self.done.assert_not_called()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(2, 'bottle')
        self.done.assert_not_called()
        self.manip.finish(delivered=2)
        self.done.assert_called_once_with('partial')

    def test_unrelated_evidence_does_not_trigger_arm(self):
        self.reach_scan()
        unrelated = overview()
        unrelated.kind = 'person'
        self.assertFalse(self.executor.evidence_received(unrelated))
        self.assertEqual(self.manip.requests, [])

    def test_transfer_never_starts_before_navigation_result(self):
        self.assertTrue(self.executor.start('collection', 'table'))
        self.assertFalse(self.executor.evidence_received(overview()))
        self.assertEqual(self.manip.requests, [])

    def test_feedback_without_terminal_action_does_not_complete(self):
        self.reach_transfer()
        self.manip.feedback(1, 'bottle')
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()

    def test_cancel_transfer_holds_until_action_result(self):
        self.reach_transfer()
        self.assertTrue(self.executor.request_cancel())
        self.done.assert_not_called()
        self.manip.finish(outcome='canceled', delivered=0, names=[], success=False)
        self.done.assert_called_once_with('cancelled')

    def test_timeout_holds_until_manipulation_result(self):
        self.reach_transfer()
        self.now += 301
        self.executor.update()
        self.assertEqual(self.manip.cancel_calls, 1)
        self.done.assert_not_called()
        self.manip.finish(outcome='aborted', delivered=0, names=[], success=False)
        self.done.assert_called_once_with('failed')


class TestPersonalRecognitionMission(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.vision = PersonalVision()
        self.persons = VisionPersons(clock=lambda: self.now)
        self.done = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, Mock(), self.done, clock=lambda: self.now, persons=self.persons, approach=ConfirmedAction())
        self.assertTrue(self.executor.start())
        # Drive the real FSM through registration results. Physical nearest
        # person selection and turn actuator are external and not asserted.
        self.executor.procedure.operator_name = 'Alice'
        self.assertTrue(self.executor.procedure.registration_finished(True, 7))

    def wait_and_turn(self):
        self.assertTrue(self.executor.procedure.registration_announcement_finished())
        self.now += 59
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'waiting')
        self.now += 1
        self.executor.update()
        self.assertTrue(self.executor.turn_started())
        self.assertTrue(self.executor.turn_finished(True))

    def reach_count(self):
        self.wait_and_turn()
        self.executor.speech_finished(self.executor.pending_announcement)
        self.assertEqual(self.executor.procedure.state, 'counting')

    def identify(self):
        self.executor.speech_finished(self.executor.pending_announcement)
        self.persons.receive(json.dumps({'persons': [
            {'identified': True, 'person_id': 7, 'name': 'Alice'},
            {'identified': False, 'track_id': 2},
            {'identified': False, 'track_id': 3},
        ]}))
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'announcing_recognition')

    def test_full_reidentification_count_and_jpeg_confirmation(self):
        self.reach_count()
        self.vision.count(3)
        self.identify()
        self.assertTrue(self.executor.speech_finished(self.executor.recognition_announcement))
        self.done.assert_not_called()
        self.assertTrue(self.executor.evidence_received(evidence()))
        self.done.assert_called_once_with('completed')

    def test_wrong_person_never_counts_as_reidentification(self):
        self.reach_count()
        self.vision.count(3)
        self.executor.speech_finished(self.executor.pending_announcement)
        self.persons.receive(json.dumps({'persons': [
            {'identified': True, 'person_id': 7, 'name': 'Bob'}]}))
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'identifying')
        self.done.assert_not_called()

    def test_count_only_does_not_make_evidence(self):
        self.reach_count()
        self.vision.count(3)
        self.assertFalse(self.executor.procedure.person_evidence)
        self.assertFalse(self.executor.procedure.crowd_evidence)
        self.done.assert_not_called()

    def test_unrelated_photo_cannot_complete_personal_task(self):
        self.reach_count()
        self.vision.count(3)
        image = evidence()
        image.kind = 'object'
        self.assertFalse(self.executor.evidence_received(image))
        self.done.assert_not_called()

    def test_timeout_during_wait_does_not_turn(self):
        self.assertTrue(self.executor.procedure.registration_announcement_finished())
        self.now += 301
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'failed')
        self.done.assert_called_once_with('failed')


class TestRestaurantMission(unittest.TestCase):
    """Walk through bar registration, speech, order, tray, navigation, table."""

    def setUp(self):
        self.now = 100.0
        self.vision = RestaurantVision()
        self.registrar = Registrar()
        self.navigation = RestaurantNavigation()
        self.tray = FakeTray()
        self.done = Mock()
        self.say = Mock()
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.done,
            clock=lambda: self.now, bar_registrar=self.registrar,
            table_registrar=self.registrar, navigation=self.navigation,
            menu_items=['apple', 'bottle'], tray_mode=True,
            tray_transfer=self.tray, tray_loading_enabled=True,
            tray_delivery_enabled=True,
        )
        self.executor.procedure.max_orders = 1

    def order_at_customer(self, text='two bottles and one apple'):
        self.assertTrue(self.executor.start('bar'))
        self.registrar.finish(True)
        self.vision.arrive(7)
        self.registrar.finish(True)
        self.assertEqual(self.registrar.names, ['bar', 'restaurant_table_1'])
        prompt = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(prompt))
        self.assertTrue(self.executor.answer_received(text))
        confirm = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(confirm))
        self.assertTrue(self.executor.answer_received('yes'))
        self.assertEqual(self.executor.procedure.state, 'ready_to_go_to_bar')

    def return_to_bar(self):
        self.order_at_customer()
        departure = self.say.call_args.args[0]
        self.assertEqual(self.navigation.requests, 0)
        self.assertTrue(self.executor.speech_finished(departure))
        self.assertEqual(self.navigation.target, 'bar')
        self.navigation.result(True)
        announcement = self.say.call_args.args[0]
        self.assertEqual(self.executor.procedure.state, 'telling_barman')
        self.assertTrue(self.executor.speech_finished(announcement))
        self.assertEqual(self.executor.procedure.state, 'collecting_order')

    def load_tray(self):
        self.return_to_bar()
        for item in ('bottle', 'bottle', 'apple'):
            self.assertEqual(self.tray.pick_requests[-1], item)
            self.tray.load_result()
        self.assertEqual(self.executor.procedure.state, 'ready_to_return_customer')
        self.done.assert_not_called()

    def reach_table(self):
        self.load_tray()
        speech = self.say.call_args.args[0]
        self.assertEqual(self.navigation.requests, 1)
        self.assertTrue(self.executor.speech_finished(speech))
        self.assertEqual(self.navigation.target, 'restaurant_table_1')
        self.navigation.result(True)
        self.assertEqual(self.executor.procedure.state, 'delivering_order')

    def test_complete_restaurant_one_customer_three_items(self):
        self.reach_table()
        for item in ('bottle', 'bottle', 'apple'):
            self.assertEqual(self.tray.delivery_requests[-1], item)
            self.tray.table_result()
        self.done.assert_called_once_with('completed')
        order = self.executor.procedure.orders[0]
        self.assertEqual(order['order'], ['bottle', 'bottle', 'apple'])
        self.assertEqual(order['collected'], order['order'])
        self.assertEqual(order['delivered'], order['order'])
        self.assertEqual(self.executor.procedure.delivered_count, 3)
        self.assertEqual(self.navigation.requests, 2)

    def test_cannot_start_second_customer_during_table_delivery(self):
        self.reach_table()
        self.assertFalse(self.executor.start('bar'))
        self.done.assert_not_called()

    def test_wrong_bar_navigation_result_never_loads(self):
        self.order_at_customer()
        speech = self.say.call_args.args[0]
        self.executor.speech_finished(speech)
        self.navigation.result(False)
        self.assertEqual(self.tray.pick_requests, [])
        self.done.assert_called_once_with('failed')

    def test_partial_table_transfer_latches_manual_recovery(self):
        self.reach_table()
        self.tray.table_result()
        self.tray.table_result(outcome='aborted')
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.assertEqual(self.executor.procedure.delivered_count, 0)
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()

    def test_cancel_while_loaded_does_not_claim_safe_empty_tray(self):
        self.load_tray()
        self.assertFalse(self.executor.request_cancel())
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()

    def test_tts_other_than_announcement_does_not_load(self):
        self.order_at_customer()
        speech = self.say.call_args.args[0]
        self.executor.speech_finished(speech)
        self.navigation.result(True)
        self.assertFalse(self.executor.speech_finished('other sentence'))
        self.assertEqual(self.tray.pick_requests, [])

    def test_unverified_bandeja_is_disabled_on_production(self):
        """Stage 8 factory gate is unit tested separately; no fake enable claim."""
        from rosie_interaction.restaurant_tray_points import RestaurantTrayPointTransfer
        gate = RestaurantTrayPointTransfer(
            manipulation=Mock(), class_map=['apple:apple', 'bottle:bottle'])
        self.assertFalse(gate.transfer_to_tray('apple', lambda *args: None))
        self.assertEqual(gate.stored, [])


if __name__ == '__main__':
    unittest.main()
