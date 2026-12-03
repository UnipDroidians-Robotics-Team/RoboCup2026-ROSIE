"""Restaurant conversation is gated by TTS completion and explicit answers."""

import unittest
from unittest.mock import Mock

from rosie_interaction.restaurant_order import parse_order, parse_confirmation, confirmation_question
from rosie_interaction.restaurant_executor import RestaurantExecutor


class Vision:
    def __init__(self):
        self.busy = False
        self.finished = None

    def send_approach_request(self, on_feedback=None, on_finished=None):
        self.finished = on_finished
        self.busy = True
        return True

    def arrive(self, person=5):
        self.busy = False
        self.finished(True, person)

    def is_active(self):
        return self.busy

    def cancel_approach(self):
        return self.busy


class Registrar:
    def __init__(self):
        self.callback = None
        self.names = []
        self.pending = False

    def register(self, name, callback):
        if self.pending:
            return False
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


class TestParsing(unittest.TestCase):
    MENU = ["bottle", "apple", "monster", "bottle of water"]

    def test_simple_order(self):
        self.assertEqual(parse_order("I want a bottle and two apples, please", self.MENU),
                         ["bottle", "apple", "apple"])

    def test_multiword_plural(self):
        self.assertEqual(parse_order("I'd like two bottles of water", self.MENU),
                         ["bottle of water", "bottle of water"])

    def test_short_order_without_wake(self):
        self.assertEqual(parse_order("one monster", self.MENU), ["monster"])

    def test_reject_unknown_or_partial(self):
        for value in ("a banana", "one apple and a banana", "one apple, two bananas"):
            self.assertIsNone(parse_order(value, self.MENU), value)

    def test_reject_over_limit(self):
        for value in ("three bottles and an apple", "four bottles", "two apples, two monsters"):
            self.assertIsNone(parse_order(value, self.MENU))

    def test_brand_with_hyphen(self):
        self.assertEqual(parse_order("one coca-cola", ["Coca-Cola"]), ["Coca-Cola"])

    def test_reject_empty_menu(self):
        self.assertIsNone(parse_order("one apple", []))
        self.assertIsNone(parse_order("one apple", [""]))

    def test_confirmation(self):
        for value in ("yes", "that's correct", "Yes, that's correct!"):
            self.assertIs(parse_confirmation(value), True)
        for value in ("no", "no, I want an apple", "that's wrong"):
            self.assertIs(parse_confirmation(value), False)
        for value in ("maybe", "yes, no", "correct the navigation"):
            self.assertIsNone(parse_confirmation(value))

    def test_confirmation_lists_quantities(self):
        self.assertEqual(confirmation_question(["bottle", "bottle", "apple"]),
                         "I heard 2 bottles, 1 apple. Is that correct?")


class TestDialogue(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.vision = Vision()
        self.registrar = Registrar()
        self.say = Mock()
        self.done = Mock()
        self.listen = Mock()
        self.events = Mock()
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.done, on_perception=self.events,
            clock=lambda: self.now, bar_registrar=self.registrar,
            table_registrar=self.registrar, menu_items=["bottle", "apple", "monster"],
            on_listening_changed=self.listen)

    def ready(self):
        self.assertTrue(self.executor.start("bar"))
        self.registrar.finish()
        self.vision.arrive()
        self.registrar.finish()
        self.assertEqual(self.executor.procedure.state, "listening_order")
        self.assertEqual(self.registrar.names, ["bar", "restaurant_table_1"])
        return self.say.call_args.args[0]

    def open_answer(self):
        question = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(question))
        self.assertTrue(self.executor.awaiting_response)
        self.listen.assert_called_with(True)

    def test_does_not_listen_before_question_finishes(self):
        question = self.ready()
        self.assertFalse(self.executor.awaiting_response)
        self.assertFalse(self.executor.answer_received("one apple"))
        self.assertFalse(self.executor.speech_finished("different speech"))
        self.assertTrue(self.executor.speech_finished(question))
        self.listen.assert_called_with(True)

    def test_order_then_confirmation_and_hold_before_bar(self):
        self.ready()
        self.open_answer()
        self.assertTrue(self.executor.answer_received("two bottles and one apple"))
        self.assertEqual(self.executor.procedure.state, "confirming_order")
        self.assertEqual(self.executor.procedure.customer["order"],
                         ["bottle", "bottle", "apple"])
        self.listen.assert_called_with(False)
        self.assertFalse(self.executor.answer_received("yes"))
        self.open_answer()
        self.assertTrue(self.executor.answer_received("Yes, that's correct"))
        self.assertEqual(self.executor.procedure.state, "ready_to_go_to_bar")
        self.assertFalse(self.executor.awaiting_response)
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()

    def test_no_confirmation_restarts_order(self):
        self.ready()
        self.open_answer()
        self.executor.answer_received("one bottle")
        self.open_answer()
        self.executor.answer_received("no")
        self.assertEqual(self.executor.procedure.state, "listening_order")
        self.assertEqual(self.executor.procedure.customer["order"], [])
        self.assertFalse(self.executor.awaiting_response)

    def test_invalid_order_reasks_without_partial_acceptance(self):
        self.ready()
        self.open_answer()
        self.executor.answer_received("three bottles and one banana")
        self.assertEqual(self.executor.procedure.state, "listening_order")
        self.assertEqual(self.executor.procedure.customer["order"], [])
        self.assertFalse(self.executor.awaiting_response)
        self.open_answer()
        self.executor.answer_received("one apple")
        self.assertEqual(self.executor.procedure.state, "confirming_order")

    def test_three_failed_responses_abort(self):
        self.ready()
        for _ in range(3):
            self.open_answer()
            self.executor.answer_received("something not on the menu")
        self.done.assert_called_once_with("failed")
        self.listen.assert_called_with(False)

    def test_response_timeout_and_retry(self):
        self.ready()
        self.open_answer()
        self.now += 15
        self.executor.update()
        self.assertFalse(self.executor.awaiting_response)
        self.assertEqual(self.executor.procedure.state, "listening_order")
        self.open_answer()
        self.executor.answer_received("one apple")
        self.assertEqual(self.executor.procedure.state, "confirming_order")

    def test_tts_timeout_fails_closed(self):
        self.ready()
        self.now += 51
        self.executor.update()
        self.done.assert_called_once_with("failed")
        self.listen.assert_called_with(False)

    def test_cancel_during_conversation_releases_without_vision_action(self):
        self.ready()
        self.open_answer()
        self.assertTrue(self.executor.request_cancel())
        self.assertFalse(self.executor.active)
        self.done.assert_called_once_with("cancelled")
        self.listen.assert_called_with(False)
        self.assertFalse(self.executor.answer_received("one bottle"))

    def test_confirmation_can_be_cancelled_without_waiting_for_action(self):
        self.ready()
        self.open_answer()
        self.executor.answer_received("two bottles")
        self.open_answer()
        self.assertTrue(self.executor.request_cancel())
        self.done.assert_called_once_with("cancelled")
        self.listen.assert_called_with(False)
        self.assertFalse(self.executor.answer_received("yes"))

    def test_default_ros_menu_blank_list_does_not_open_dialogue(self):
        other = RestaurantExecutor(self.vision, self.say, self.done,
                                   bar_registrar=self.registrar,
                                   table_registrar=self.registrar,
                                   menu_items=[""], on_listening_changed=self.listen)
        self.assertTrue(other.start("bar"))
        self.registrar.finish()
        self.vision.arrive()
        self.registrar.finish()
        self.assertEqual(other.procedure.state, "ready_to_listen")
        self.assertFalse(other.awaiting_response)

    def test_no_menu_never_opens_listening(self):
        other = RestaurantExecutor(self.vision, self.say, self.done,
                                   bar_registrar=self.registrar,
                                   table_registrar=self.registrar,
                                   menu_items=[], on_listening_changed=self.listen)
        self.assertTrue(other.start("bar"))
        self.registrar.finish()
        self.vision.arrive()
        self.registrar.finish()
        self.assertEqual(other.procedure.state, "ready_to_listen")
        self.assertFalse(other.awaiting_response)
        self.say.assert_called_with(
            "I've saved your table, but the Restaurant menu is not configured yet."
        )


if __name__ == "__main__":
    unittest.main()
