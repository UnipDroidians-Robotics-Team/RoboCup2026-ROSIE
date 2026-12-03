"""Regression: slow opening speech must not discard the operator name prompt."""
from unittest.mock import Mock
from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor, INTRODUCTION

NOTICE = "Sure, I'm starting the Personal Recognition task."


def setup_executor():
    now = [100.0]
    vision = Mock()
    vision.is_active.return_value = False
    persons = Mock()
    persons.visible_count.return_value = 1
    persons.persons = [{'track_id': 7}]
    say, done, listen = Mock(), Mock(), Mock()
    executor = PersonalRecognitionExecutor(vision, say, done, clock=lambda: now[0],
        persons=persons, on_listening_changed=listen)
    return executor, now, say, done, listen


def test_waits_beyond_old_two_second_delay_and_opens_name_window_after_prompt():
    executor, now, say, done, listen = setup_executor()
    assert executor.start(start_notice=NOTICE)
    for elapsed in (2.0, 4.47, 10.0):
        now[0] = 100 + elapsed
        executor.update()
        say.assert_not_called()
        assert not executor.awaiting_name
    assert not executor.speech_finished('Unrelated speech')
    assert executor.speech_finished(NOTICE)
    executor.update()
    say.assert_called_once_with(INTRODUCTION)
    assert not executor.awaiting_name
    assert executor.speech_finished(INTRODUCTION)
    assert executor.awaiting_name
    listen.assert_called_with(True)
    assert not executor.speech_finished(NOTICE)
    executor.update()
    say.assert_called_once_with(INTRODUCTION)


def test_missing_start_completion_fails_without_asking_name():
    executor, now, say, done, listen = setup_executor()
    executor.start(start_notice=NOTICE)
    now[0] += 50
    executor.update()
    done.assert_called_once_with('failed')
    assert not executor.active
    assert not executor.awaiting_name
    assert all(call.args[0] != INTRODUCTION for call in say.call_args_list)
    assert not executor.speech_finished(NOTICE)


def test_cancel_prevents_late_speech_from_starting_registration():
    executor, now, say, done, listen = setup_executor()
    executor.start(start_notice=NOTICE)
    assert executor.request_cancel()
    assert not executor.speech_finished(NOTICE)
    now[0] += 4.5
    executor.update()
    say.assert_not_called()
    done.assert_called_once_with('cancelled')
