"""Personal Recognition opens a natural name dialogue after seeing a person."""

import unittest
from unittest.mock import Mock

from rosie_interaction.personal_recognition_executor import (
    INTRODUCTION, NAME_RETRY, REGISTER_RETRY,
    PersonalRecognitionExecutor, parse_name_answer, name_was_declined
)


class FakeVision:
    def __init__(self):
        self.presence_callback = None
        self.registration_callback = None
        self.registered_names = []
        self.busy = False
        self.presence_calls = 0
        self.cancel_calls = 0

    def send_count_people_request(self, on_finished):
        if self.busy:
            return False
        self.presence_calls += 1
        self.busy = True
        self.presence_callback = on_finished
        return True

    def finish_presence(self, count=1, success=True):
        callback = self.presence_callback
        self.presence_callback = None
        self.busy = False
        callback(success, count)

    def send_register_request(self, name, on_finished):
        if self.busy:
            return False
        self.busy = True
        self.registered_names.append(name)
        self.registration_callback = on_finished
        return True

    def finish_registration(self, success=True, person_id=4):
        self.busy = False
        self.registration_callback(success, person_id)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return False


class TestNameReply(unittest.TestCase):
    def test_natural_replies(self):
        for text in ("Alice", "My name is Alice", "I'm Alice", "I am Alice",
                     "Rosie, Alice", "It's Alice"):
            self.assertEqual(parse_name_answer(text), "Alice", text)

    def test_multiple_word_name(self):
        self.assertEqual(parse_name_answer("Mary Jane"), "Mary Jane")

    def test_accented_names_can_be_registered(self):
        for name in ("José", "João", "José da Silva", "Érica"):
            self.assertEqual(parse_name_answer(f"My name is {name}"), name)

    def test_explicit_name_opt_out(self):
        for phrase in ("skip", "Skip my name!", "No name", "anonymous",
                       "I'd rather not say.", "I prefer not to say"):
            self.assertTrue(name_was_declined(phrase), phrase)
        self.assertFalse(name_was_declined("My name is Alice"))

    def test_command_or_long_sentence_is_not_name(self):
        for text in ("", "Yes", "Stop", "Rosie, cancel task", "go to the kitchen now",
                     "Hello", "My name is", "1234", "Can you help me?",
                     "Unknown", "Operator", "Anonymous"):
            self.assertIsNone(parse_name_answer(text), text)


class TestDialogue(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.vision = FakeVision()
        self.say = Mock()
        self.done = Mock()
        self.listen = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done,
            clock=lambda: self.now,
            on_listening_changed=self.listen,
            intro_delay_seconds=2.0
        )

    def see_person(self):
        self.assertTrue(self.executor.start())
        self.now += 2.0
        self.executor.update()
        self.vision.finish_presence(1)

    def test_no_instant_request_and_zero_people_retries(self):
        self.assertTrue(self.executor.start())
        self.executor.update()
        self.say.assert_not_called()
        self.assertEqual(self.vision.presence_calls, 0)
        self.now += 2
        self.executor.update()
        self.assertEqual(self.vision.presence_calls, 1)
        self.vision.finish_presence(0)
        self.say.assert_not_called()
        self.now += 1
        self.executor.update()
        self.assertEqual(self.vision.presence_calls, 1)
        self.now += 1
        self.executor.update()
        self.assertEqual(self.vision.presence_calls, 2)
        self.vision.finish_presence(1)
        self.say.assert_called_once_with(INTRODUCTION)

    def test_asks_name_and_waits_until_finished_speaking(self):
        self.see_person()
        self.assertFalse(self.executor.awaiting_name)
        self.assertFalse(self.executor.operator_arrived("Alice"))
        self.assertTrue(self.executor.speech_finished(INTRODUCTION))
        self.assertTrue(self.executor.awaiting_name)
        self.listen.assert_called_with(True)
        self.assertTrue(self.executor.operator_arrived("Alice"))
        self.listen.assert_called_with(False)
        self.assertEqual(self.vision.registered_names, ["Alice"])
        self.assertFalse(self.executor.operator_arrived("Bob"))

    def test_success_requires_final_register_result_and_spoken_confirmation(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.executor.operator_arrived("Alice")
        self.assertEqual(self.executor.procedure.state, "registering")
        self.vision.finish_registration()
        self.assertEqual(self.executor.procedure.state, "announcing_registration")
        self.assertIsNone(self.executor.procedure.wait_started_at)
        self.assertFalse(self.executor.speech_finished("Wrong speech"))
        self.assertTrue(self.executor.speech_finished("I've finished memorizing you, Alice!"))
        self.assertEqual(self.executor.procedure.wait_started_at, self.now)

    def test_cancel_while_presence_service_in_flight_waits_for_result(self):
        self.executor.start()
        self.now += 2
        self.executor.update()
        self.assertTrue(self.executor.request_cancel())
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.vision.finish_presence()
        self.assertFalse(self.executor.active)
        self.done.assert_called_once_with("cancelled")
        self.say.assert_not_called()

    def test_cancel_while_waiting_for_name_disables_no_wake_mode(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.assertTrue(self.executor.request_cancel())
        self.assertFalse(self.executor.active)
        self.listen.assert_called_with(False)

    def test_silence_keeps_asking_until_a_name_is_received(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        for _ in range(4):
            self.now += 15.0
            self.executor.update()
            self.say.assert_called_with(NAME_RETRY)
            self.assertFalse(self.executor.awaiting_name)
            self.assertEqual(self.vision.registered_names, [])
            self.assertTrue(self.executor.speech_finished(NAME_RETRY))
        self.assertTrue(self.executor.operator_arrived("Alice"))
        self.assertEqual(self.vision.registered_names, ["Alice"])
        self.done.assert_not_called()

    def test_decline_does_not_register_an_anonymous_operator(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.assertTrue(self.executor.decline_name())
        self.assertEqual(self.vision.registered_names, [])
        self.say.assert_called_with(NAME_RETRY)
        self.assertFalse(self.executor.decline_name())
        self.executor.speech_finished(NAME_RETRY)
        self.assertTrue(self.executor.operator_arrived("Alice"))

    def test_invalid_name_keeps_reprompting_without_attempt_limit(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        for _ in range(5):
            self.assertTrue(self.executor.name_not_understood())
            self.say.assert_called_with(NAME_RETRY)
            self.assertFalse(self.executor.awaiting_name)
            self.assertFalse(self.executor.name_not_understood())
            self.assertTrue(self.executor.speech_finished(NAME_RETRY))
        self.assertEqual(self.vision.registered_names, [])
        self.done.assert_not_called()

    def test_registration_retry_waits_for_speech_and_ignores_old_result(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.executor.operator_arrived("Alice")
        old_callback = self.vision.registration_callback
        for _ in range(4):
            self.vision.finish_registration(success=False)
            self.assertEqual(self.executor.procedure.state, "registering")
            self.say.assert_called_with(REGISTER_RETRY)
            self.done.assert_not_called()
            self.assertTrue(self.executor.speech_finished(REGISTER_RETRY))
            self.assertFalse(self.executor.speech_finished(REGISTER_RETRY))
        old_callback(True, 99)
        self.assertIsNone(self.executor.procedure.person_id)
        self.vision.finish_registration(True, 4)
        self.assertEqual(self.executor.procedure.person_id, 4)
        self.assertEqual(self.vision.registered_names, ["Alice"] * 5)

    def test_cancel_during_retry_announcement_prevents_another_attempt(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.executor.operator_arrived("Alice")
        self.vision.finish_registration(False)
        self.executor.request_cancel()
        self.assertFalse(self.executor.speech_finished(REGISTER_RETRY))
        self.assertEqual(self.vision.registered_names, ["Alice"])
        self.done.assert_called_once_with("cancelled")

    def test_name_loop_respects_overall_deadline(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.now += 300
        self.executor.update()
        self.done.assert_called_once_with("failed")
        self.assertEqual(self.vision.registered_names, [])

    def test_registration_retry_respects_overall_deadline(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.executor.operator_arrived("Alice")
        self.vision.finish_registration(False)
        self.now += 300
        self.executor.speech_finished(REGISTER_RETRY)
        self.done.assert_called_once_with("failed")
        self.assertEqual(self.vision.registered_names, ["Alice"])

    def test_successful_registration_does_not_require_identity_id(self):
        self.see_person()
        self.executor.speech_finished(INTRODUCTION)
        self.executor.operator_arrived("Alice")
        self.vision.finish_registration(True, -1)
        self.assertIsNone(self.executor.procedure.person_id)
        self.assertEqual(self.executor.procedure.state, "announcing_registration")

    def test_failed_presence_detection_does_not_announce_person(self):
        self.executor.start()
        self.now += 2
        self.executor.update()
        self.vision.finish_presence(-1, False)
        self.say.assert_not_called()
        self.assertTrue(self.executor.active)


if __name__ == "__main__":
    unittest.main()
