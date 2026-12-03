"""Restaurant stage 6: a single PickObject result validates physical collection.

The Manipulation contract offers no multi-object long-distance transport.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_pick_policy import parse_class_map, planned_pick


class Vision:
    def __init__(self):
        self.busy = False
        self.finished = None

    def send_approach_request(self, on_feedback=None, on_finished=None):
        self.busy = True
        self.finished = on_finished
        return True

    def arrive(self, person=4):
        self.busy = False
        self.finished(True, person, False)

    def is_active(self):
        return self.busy

    def cancel_approach(self):
        return self.busy


class Registrar:
    def __init__(self):
        self.callback = None
        self.pending = False

    def register(self, name, callback):
        if self.pending:
            return False
        self.pending = True
        self.callback = callback
        return True

    def finish(self, success=True):
        cb = self.callback
        self.pending = False
        cb(success)

    def clear(self):
        self.pending = False
        self.callback = None


class Navigation:
    def __init__(self):
        self.finished = None
        self.busy = False
        self.requests = []

    def send_request(self, location, on_finished=None):
        self.requests.append(location)
        self.finished = on_finished
        self.busy = True
        return True

    def finish(self, success=True):
        self.busy = False
        self.finished(success)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        return self.busy


class Manipulation:
    def __init__(self):
        self.busy = False
        self.held_object_name = None
        self.requests = []
        self.on_feedback = None
        self.on_finished = None
        self.accepts = True
        self.cancel_calls = 0

    def send_pick_request(self, name, on_feedback=None, on_finished=None,
                          allow_base_motion=True):
        if not self.accepts:
            return False
        self.requests.append((name, allow_base_motion))
        self.on_feedback = on_feedback
        self.on_finished = on_finished
        self.busy = True
        return True

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return self.busy

    def feedback(self, stage):
        self.on_feedback(SimpleNamespace(stage=stage, object_name='bottle'))

    def result(self, outcome='succeeded', success=True, picked='bottle',
               holding='bottle', code=''):
        self.busy = False
        self.held_object_name = holding or None
        self.on_finished(outcome, SimpleNamespace(
            success=success, object_name=picked, holding=holding,
            error_code=code, message='action completed', object_id=3,
        ))


class TestRestaurantPickPolicy(unittest.TestCase):
    def test_explicit_mapping_preserves_customer_product_names(self):
        self.assertEqual(parse_class_map(['Coca-Cola=bottle', 'Apple=apple']),
                         {'coca-cola': 'bottle', 'apple': 'apple'})

    def test_blanks_and_malformed_configuration_fail_closed(self):
        for config in ([''], [], ['bottle'], ['item='], ['=bottle'],
                       ['a=bottle', 'a=apple'], ['Coke=bottle', 'garbage'],
                       ['x=bottle;danger'], None):
            with self.subTest(config=config):
                self.assertEqual(parse_class_map(config), {})

    def test_picks_only_first_unit_not_entire_order(self):
        mapping = parse_class_map(['bottle=bottle', 'apple=apple'])
        self.assertEqual(planned_pick(['bottle', 'bottle', 'apple'], mapping),
                         ('bottle', 'bottle'))

    def test_never_guesses_unmapped_class(self):
        self.assertIsNone(planned_pick(['Coca-Cola'], {'bottle': 'bottle'}))


class TestRestaurantPickStage6(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.vision = Vision()
        self.registrar = Registrar()
        self.navigation = Navigation()
        self.manipulation = Manipulation()
        self.say = Mock()
        self.done = Mock()
        self.listening = Mock()
        self.events = Mock()
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.done,
            on_perception=self.events, clock=lambda: self.now,
            bar_registrar=self.registrar, table_registrar=self.registrar,
            navigation=self.navigation, manipulation=self.manipulation,
            menu_items=['bottle', 'apple', 'Coca-Cola'],
            auto_pick=True,
            pick_class_map=['bottle=bottle', 'apple=apple', 'Coca-Cola=bottle'],
            pick_allow_base_motion=False,
            on_listening_changed=self.listening,
        )

    def reach_bar(self, text='two bottles and one apple'):
        self.assertTrue(self.executor.start('bar'))
        self.registrar.finish(True)
        self.vision.arrive()
        self.registrar.finish(True)
        self.assertTrue(self.executor.speech_finished(self.say.call_args.args[0]))
        self.assertTrue(self.executor.answer_received(text))
        self.assertTrue(self.executor.speech_finished(self.say.call_args.args[0]))
        self.assertTrue(self.executor.answer_received('yes'))
        self.assertTrue(self.executor.speech_finished(self.say.call_args.args[0]))
        self.navigation.finish(True)
        self.assertEqual(self.executor.procedure.state, 'telling_barman')
        return self.say.call_args.args[0]

    def collect(self, order='two bottles and one apple'):
        announcement = self.reach_bar(order)
        self.assertTrue(self.executor.speech_finished(announcement))
        self.assertEqual(self.executor.procedure.state, 'collecting_order')

    def test_does_not_pick_before_barman_announcement_finishes(self):
        announcement = self.reach_bar()
        self.assertEqual(self.manipulation.requests, [])
        self.assertFalse(self.executor.speech_finished('different'))
        self.assertEqual(self.manipulation.requests, [])
        self.assertTrue(self.executor.speech_finished(announcement))
        self.assertEqual(self.manipulation.requests, [('bottle', False)])

    def test_pick_class_mapping_accepts_branded_menu_item(self):
        self.collect('one Coca-Cola')
        self.assertEqual(self.manipulation.requests, [('bottle', False)])
        self.manipulation.result()
        self.assertEqual(self.executor.procedure.customer['collected'], ['Coca-Cola'])

    def test_no_success_from_goal_acceptance_or_feedback(self):
        self.collect()
        self.manipulation.feedback('carrying')
        self.assertEqual(self.executor.procedure.customer['collected'], [])
        self.assertEqual(self.executor.procedure.state, 'collecting_order')
        self.done.assert_not_called()

    def test_confirmed_result_records_one_item_with_two_still_pending(self):
        self.collect()
        self.manipulation.result()
        self.assertEqual(self.executor.procedure.customer['order'],
                         ['bottle', 'bottle', 'apple'])
        self.assertEqual(self.executor.procedure.customer['collected'], ['bottle'])
        self.assertEqual(self.executor.procedure.state, 'ready_to_return_customer')
        self.assertEqual(self.navigation.requests, ['bar'])
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.say.assert_called_with(
            "I've picked up the bottle. I'll take it to the customer's table."
        )

    def test_failure_result_never_claims_grasp(self):
        self.collect()
        self.manipulation.result(outcome='failed', success=False, holding='')
        self.assertEqual(self.executor.procedure.state, 'failed')
        self.assertEqual(self.executor.procedure.customer['collected'], [])
        self.done.assert_called_once_with('failed')

    def test_result_holding_wrong_object_cannot_claim_collection(self):
        self.collect()
        self.manipulation.result(picked='apple', holding='apple')
        self.done.assert_not_called()
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.assertTrue(self.executor.pick_result_unknown)
        self.assertEqual(self.executor.procedure.customer['collected'], [])

    def test_failed_pick_with_an_item_still_held_requires_manual_recovery(self):
        self.collect()
        self.manipulation.result(outcome='failed', success=False,
                                 holding='bottle', code='base_blocked')
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.assertTrue(self.executor.pick_result_unknown)
        self.done.assert_not_called()

    def test_cancel_result_with_object_still_held_requires_manual_recovery(self):
        self.collect()
        self.executor.request_cancel()
        self.manipulation.result(outcome='cancelled', success=False,
                                 holding='bottle', code='canceled')
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.done.assert_not_called()

    def test_no_manipulation_provider_does_not_fake_collection(self):
        self.executor.manipulation = None
        announcement = self.reach_bar()
        self.assertFalse(self.executor.speech_finished(announcement))
        self.assertEqual(self.executor.procedure.customer['collected'], [])
        self.done.assert_called_once_with('failed')

    def test_auto_pick_honors_configured_no_base_motion(self):
        self.collect()
        self.assertEqual(self.manipulation.requests[0], ('bottle', False))
        self.assertEqual(self.navigation.requests, ['bar'])

    def test_missing_terminal_result_does_not_release_lock(self):
        self.collect()
        self.manipulation.busy = False
        self.manipulation.on_finished('failed', None)
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.done.assert_not_called()

    def test_cancel_during_pick_waits_for_result(self):
        self.collect()
        self.assertTrue(self.executor.request_cancel())
        self.assertTrue(self.executor.active)
        self.assertEqual(self.manipulation.cancel_calls, 1)
        self.done.assert_not_called()
        self.assertEqual(self.executor.procedure.state, 'cancelling')
        self.manipulation.result(outcome='cancelled', success=False, holding='', code='canceled')
        self.assertFalse(self.executor.active)
        self.done.assert_called_once_with('cancelled')

    def test_timeout_requests_cancel_once_and_waits_for_result(self):
        self.collect()
        self.now += 901
        self.executor.update()
        self.executor.update()
        self.assertEqual(self.manipulation.cancel_calls, 1)
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.manipulation.result(outcome='cancelled', success=False, holding='')
        self.done.assert_called_once_with('failed')

    def test_rejected_pick_request_fails_closed(self):
        self.manipulation.accepts = False
        announcement = self.reach_bar()
        self.assertFalse(self.executor.speech_finished(announcement))
        self.assertEqual(self.executor.procedure.state, 'failed')
        self.done.assert_called_once_with('failed')

    def test_existing_held_object_blocks_new_pick(self):
        self.manipulation.held_object_name = 'cup'
        announcement = self.reach_bar()
        self.assertFalse(self.executor.speech_finished(announcement))
        self.assertEqual(self.manipulation.requests, [])
        self.done.assert_called_once_with('failed')

    def test_unmapped_product_blocks_pick(self):
        self.executor.pick_class_map = {'apple': 'apple'}
        announcement = self.reach_bar()
        self.assertFalse(self.executor.speech_finished(announcement))
        self.assertEqual(self.manipulation.requests, [])
        self.done.assert_called_once_with('failed')

    def test_default_disabled_auto_pick_does_not_move(self):
        self.executor.auto_pick = False
        announcement = self.reach_bar()
        self.assertTrue(self.executor.speech_finished(announcement))
        self.assertEqual(self.executor.procedure.state, 'ready_to_collect')
        self.assertEqual(self.manipulation.requests, [])

    def test_unknown_result_requires_manual_recovery_without_unlocking(self):
        self.collect()
        self.manipulation.busy = False
        self.manipulation.on_finished('error', None)
        self.assertTrue(self.executor.active)
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.assertFalse(self.executor.request_cancel())
        self.done.assert_not_called()


if __name__ == '__main__':
    unittest.main()
