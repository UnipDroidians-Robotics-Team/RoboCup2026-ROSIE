"""Restaurant: order confirmed -> actual bar navigation result -> spoken order."""
import unittest
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_order import order_summary
from rosie_interaction.procedure_activation import ProcedureActivation


class Vision:
    def __init__(self):
        self.busy = False
        self.finished = None
        self.cancel_count = 0

    def send_approach_request(self, on_feedback=None, on_finished=None):
        self.finished = on_finished
        self.busy = True
        return True

    def arrive(self, track_id=7):
        self.busy = False
        self.finished(True, track_id, False)

    def is_active(self):
        return self.busy

    def cancel_approach(self):
        self.cancel_count += 1
        return True


class Registrar:
    def __init__(self):
        self.names = []
        self.callback = None
        self.pending = False

    def register(self, name, callback):
        self.names.append(name)
        self.callback = callback
        self.pending = True
        return True

    def finish(self, success=True):
        callback = self.callback
        self.pending = False
        callback(success)

    def clear(self):
        self.pending = False
        self.callback = None


class Navigation:
    def __init__(self):
        self.busy = False
        self.accept = True
        self.target = None
        self.callback = None
        self.requests = 0
        self.cancels = 0

    def send_request(self, target, on_finished=None):
        self.requests += 1
        if not self.accept or self.busy:
            return False
        self.busy = True
        self.target = target
        self.callback = on_finished
        return True

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancels += 1
        return self.busy

    def result(self, success):
        # NavigationRequester clears its goal handle BEFORE notifying executor.
        self.busy = False
        self.callback(success)


class TestRestaurantBarReturn(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.vision = Vision()
        self.registrar = Registrar()
        self.navigation = Navigation()
        self.say = Mock()
        self.finished = Mock()
        self.listen = Mock()
        self.perceptions = []
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.finished, clock=lambda: self.now,
            bar_registrar=self.registrar, table_registrar=self.registrar,
            menu_items=["apple", "bottle", "monster"],
            on_perception=self.perceptions.append,
            on_listening_changed=self.listen,
            navigation=self.navigation,
        )

    def ordered(self, order="two bottles and one apple", confirmation="yes"):
        self.assertTrue(self.executor.start("bar"))
        self.registrar.finish()
        self.vision.arrive()
        self.registrar.finish()
        self.assertEqual(self.registrar.names, ["bar", "restaurant_table_1"])
        question = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(question))
        self.assertTrue(self.executor.answer_received(order))
        confirm_question = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(confirm_question))
        self.assertTrue(self.executor.answer_received(confirmation))

    def depart(self):
        self.ordered()
        self.assertEqual(self.executor.procedure.state, "ready_to_go_to_bar")
        departure = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(departure))
        self.assertEqual(self.executor.procedure.state, "navigating_to_bar")

    def arrived(self):
        self.depart()
        self.navigation.result(True)
        self.assertEqual(self.executor.procedure.state, "telling_barman")
        return self.say.call_args.args[0]

    def test_confirmation_does_not_move_before_speech_ends(self):
        self.ordered()
        self.assertEqual(self.navigation.requests, 0)
        self.assertEqual(self.executor.procedure.state, "ready_to_go_to_bar")
        self.listen.assert_called_with(False)
        self.finished.assert_not_called()

    def test_waits_for_exact_departure_tts_event(self):
        self.ordered()
        self.assertFalse(self.executor.speech_finished("Thank you."))
        self.assertEqual(self.navigation.requests, 0)

    def test_navigation_to_registered_bar_only_after_tts(self):
        self.depart()
        self.assertEqual(self.navigation.target, "bar")
        self.assertEqual(self.navigation.requests, 1)
        self.assertEqual(self.executor.procedure.customer["table_location"],
                         "restaurant_table_1")
        self.finished.assert_not_called()

    def test_acceptance_is_not_arrival_and_no_barman_speech(self):
        self.depart()
        self.assertEqual(self.executor.procedure.state, "navigating_to_bar")
        self.assertNotIn("The customer ordered", self.say.call_args.args[0])

    def test_double_speech_finished_cannot_start_second_goal(self):
        self.ordered()
        departure = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(departure))
        self.assertFalse(self.executor.speech_finished(departure))
        self.assertEqual(self.navigation.requests, 1)

    def test_success_starts_barman_announcement_not_manipulation(self):
        speech = self.arrived()
        self.assertEqual(speech,
                         "Hello! The customer ordered 2 bottles, 1 apple. "
                         "Could you prepare these items, please?")
        self.assertFalse(self.executor.awaiting_response)
        self.finished.assert_not_called()
        self.listen.assert_called_with(False)

    def test_barman_speech_result_unlocks_collection_only(self):
        text = self.arrived()
        self.assertEqual(self.executor.procedure.customer["collected"], [])
        self.assertTrue(self.executor.speech_finished(text))
        self.assertEqual(self.executor.procedure.state, "ready_to_collect")
        self.assertTrue(self.executor.active)
        self.finished.assert_not_called()
        self.assertFalse(self.executor.speech_finished(text))
        self.assertTrue(any("order announced at the bar" in p for p in self.perceptions))

    def test_barman_audio_is_not_accepted_as_order_without_wakeword(self):
        self.arrived()
        self.assertFalse(self.executor.answer_received("yes"))
        self.assertFalse(self.executor.awaiting_response)

    def test_second_order_is_still_blocked_until_first_completed(self):
        self.depart()
        selection = ProcedureActivation()
        self.assertTrue(selection.start("restaurant", execution_connected=True)[0])
        self.assertFalse(selection.start("navigation_follow")[0])
        self.assertFalse(selection.complete(robot_busy=self.navigation.is_active()))

    def test_failed_navigation_prevents_barman_and_finishes(self):
        self.depart()
        self.navigation.result(False)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.assertFalse(self.executor.active)
        self.finished.assert_called_once_with("failed")
        self.assertEqual(self.navigation.requests, 1)

    def test_rejected_bar_goal_prevents_advance(self):
        self.ordered()
        self.navigation.accept = False
        self.assertFalse(self.executor.speech_finished(self.say.call_args.args[0]))
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_cancel_after_confirmation_before_nav(self):
        self.ordered()
        self.assertTrue(self.executor.request_cancel())
        self.finished.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.speech_finished("Thank you. I'll get your order from the bar."))
        self.assertEqual(self.navigation.requests, 0)

    def test_cancel_during_navigation_waits_terminal_result(self):
        self.depart()
        self.assertTrue(self.executor.request_cancel())
        self.assertTrue(self.executor.active)
        self.assertEqual(self.executor.procedure.state, "cancelling")
        self.assertGreater(self.navigation.cancels, 0)
        self.finished.assert_not_called()
        self.navigation.result(False)
        self.assertFalse(self.executor.active)
        self.assertEqual(self.executor.procedure.state, "cancelled")
        self.finished.assert_called_once_with("cancelled")

    def test_cancel_acknowledgment_does_not_count_as_terminal(self):
        self.depart()
        self.executor.request_cancel()
        self.assertTrue(self.navigation.busy)
        self.finished.assert_not_called()
        self.assertFalse(self.executor.speech_finished("Thank you. I'll get your order from the bar."))

    def test_cancel_when_goal_result_succeeds_is_still_cancelled(self):
        self.depart()
        self.executor.request_cancel()
        self.navigation.result(True)
        self.finished.assert_called_once_with("cancelled")
        self.assertEqual(self.executor.procedure.state, "cancelled")

    def test_timeout_while_navigating_requests_cancel_and_waits(self):
        self.depart()
        self.now += 901
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, "failed")
        self.assertTrue(self.executor.active)
        self.assertEqual(self.navigation.cancels, 1)
        self.finished.assert_not_called()
        self.executor.update()
        self.assertEqual(self.navigation.cancels, 1)
        self.navigation.result(False)
        self.finished.assert_called_once_with("failed")

    def test_tts_timeout_before_departure_does_not_move(self):
        self.ordered()
        self.now += 51
        self.executor.update()
        self.assertFalse(self.executor.active)
        self.assertEqual(self.navigation.requests, 0)
        self.finished.assert_called_once_with("failed")

    def test_tts_timeout_while_communicating_does_not_fake_success(self):
        self.arrived()
        self.now += 51
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_cancel_during_barman_speech_clears_pending_text(self):
        self.arrived()
        text = self.say.call_args.args[0]
        self.executor.request_cancel()
        self.finished.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.speech_finished(text))

    def test_bar_navigation_error_after_timeout_is_terminal(self):
        self.depart()
        self.now += 901
        self.executor.update()
        self.navigation.result(True)
        self.finished.assert_called_once_with("failed")
        self.assertEqual(self.executor.procedure.state, "failed")

    def test_order_correction_never_moves_without_yes(self):
        self.ordered(confirmation="no")
        self.assertEqual(self.executor.procedure.state, "listening_order")
        self.assertEqual(self.navigation.requests, 0)

    def test_wrong_response_during_bar_does_not_restart_order(self):
        self.depart()
        self.assertFalse(self.executor.answer_received("three monsters"))
        self.assertEqual(self.executor.procedure.customer["order"],
                         ["bottle", "bottle", "apple"])

    def test_no_navigation_provider_fails_closed_without_goal(self):
        self.executor.navigation = None
        self.ordered()
        self.assertFalse(self.executor.speech_finished(self.say.call_args.args[0]))
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_order_summary_uses_canonical_pluralization(self):
        self.assertEqual(order_summary(["apple", "apple", "bottle"]),
                         "2 apples, 1 bottle")
        self.assertEqual(order_summary(["Coca-Cola"]), "1 Coca-Cola")

    def test_navigation_cancel_does_not_restart_vision(self):
        self.depart()
        self.executor.request_cancel()
        self.assertEqual(self.vision.cancel_count, 0)
        self.assertEqual(self.navigation.requests, 1)
        self.navigation.result(False)
        self.assertFalse(self.executor.active)


if __name__ == "__main__":
    unittest.main()
