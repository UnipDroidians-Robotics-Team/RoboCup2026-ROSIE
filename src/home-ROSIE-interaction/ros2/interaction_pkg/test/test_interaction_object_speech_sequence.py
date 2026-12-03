"""No motion or scan may overtake the task's spoken stage boundary."""
from unittest.mock import Mock
from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor

NOTICE = "Sure, I'm starting the Object Recognition and Manipulation task."


def make_executor():
    now = [100.0]
    navigation, say, done, objects, vision = (Mock() for _ in range(5))
    navigation.is_active.return_value = False
    navigation.send_request.return_value = True
    executor = ObjectManipulationExecutor(navigation, say, done, clock=lambda: now[0],
                                          objects=objects, vision=vision)
    return executor, now, navigation, say, done, objects


def test_opening_then_navigation_then_arrival_then_scan():
    executor, now, navigation, say, done, objects = make_executor()
    assert executor.start('collection', start_notice=NOTICE)
    now[0] += 10
    executor.update()
    navigation.send_request.assert_not_called()
    assert not executor.speech_finished('unrelated')
    assert executor.speech_finished(NOTICE)
    navigation.send_request.assert_called_once()
    assert navigation.send_request.call_args.kwargs['announce'] is False
    navigation.send_request.call_args.kwargs['on_finished'](True)
    executor.update()
    objects.visible_objects.assert_not_called()
    assert executor.pending_stage_speech == say.call_args.args[0]
    assert executor.speech_finished(say.call_args.args[0])
    executor._update_scan = Mock()
    executor.update()
    executor._update_scan.assert_called_once()
    assert not executor.speech_finished(NOTICE)


def test_cancel_before_opening_completion_never_navigates():
    executor, now, navigation, say, done, objects = make_executor()
    executor.start('collection', start_notice=NOTICE)
    assert executor.request_cancel()
    assert not executor.speech_finished(NOTICE)
    executor.update()
    navigation.send_request.assert_not_called()
    done.assert_called_once_with('cancelled')


def test_missing_confirmation_fails_and_discards_late_event():
    executor, now, navigation, say, done, objects = make_executor()
    executor.start('collection', start_notice=NOTICE)
    now[0] += 50
    executor.update()
    done.assert_called_once_with('failed')
    assert not executor.speech_finished(NOTICE)
    navigation.send_request.assert_not_called()
