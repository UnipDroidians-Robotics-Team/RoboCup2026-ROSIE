from unittest.mock import Mock

import pytest

from rosie_interaction.gpsr_service_executor import GPSRServiceExecutor, ENTERED, READY
from test_interaction_security_inspection import Navigation, Door
from test_gpsr_explanation import plan
from test_gpsr_explanation_session import finish_http, finish_speech


def case():
    nav, door, done = Navigation(), Door(), Mock()
    flow = GPSRServiceExecutor(nav, door, Mock(), done, explain=Mock(return_value=plan()))
    return flow, nav, door, done


def test_door_entrance_starthuman_then_exactly_three_spoken_plans():
    flow, nav, door, done = case()
    assert flow.start()
    assert nav.calls == door.calls == []
    assert not flow.answer('Go to kitchen')
    finish_speech(flow)
    assert door.calls == ['wait_door'] and nav.calls == []
    door.finish()
    assert nav.calls == ['Entrance']
    assert not flow.answer('Go to kitchen')
    nav.finish()
    assert flow.pending_speech == ENTERED
    assert nav.calls == ['Entrance']
    finish_speech(flow)
    assert nav.calls == ['Entrance', 'StartHuman']
    nav.finish()
    assert flow.pending_speech == READY
    assert not flow.answer('Go to kitchen')
    finish_speech(flow)
    assert flow.state == 'command'
    for _ in range(3):
        assert flow.answer('Count forks in kitchen')
        finish_http(flow)
        finish_speech(flow)
    done.assert_called_once_with('completed')
    assert not flow.active
    assert nav.calls == ['Entrance', 'StartHuman']  # Plans do not navigate to kitchen.
    assert door.calls == ['wait_door']
    assert flow.entry['command_point_reached'] is True
    assert not flow.answer('fourth command')


@pytest.mark.parametrize('leg', ['door', 'entrance', 'command_point'])
def test_cancel_waits_for_actual_terminal_result(leg):
    flow, nav, door, done = case()
    flow.start()
    finish_speech(flow)
    requester = door
    if leg != 'door':
        door.finish()
        requester = nav
    if leg == 'command_point':
        nav.finish()
        finish_speech(flow)
    calls_before = list(nav.calls)
    assert flow.cancel()
    assert requester.cancels == 1
    assert flow.active and flow.state == 'stopping'
    done.assert_not_called()
    flow.update()
    assert nav.calls == calls_before
    requester.finish(True)  # Even late success cannot advance after cancel.
    assert flow.active
    finish_speech(flow)
    done.assert_called_once_with('canceled')
    assert nav.calls == calls_before


@pytest.mark.parametrize('leg', ['door', 'entrance', 'command_point'])
def test_failure_never_opens_command_window(leg):
    flow, nav, door, done = case()
    flow.start()
    finish_speech(flow)
    if leg == 'door':
        door.finish(False)
    else:
        door.finish()
        if leg == 'command_point':
            nav.finish()
            finish_speech(flow)
        nav.finish(False)
    assert not flow.answer('Go to kitchen')
    finish_speech(flow)
    done.assert_called_once_with('failed')
    flow.explain.assert_not_called()


def test_unconfirmed_active_result_holds_lock():
    flow, nav, door, done = case()
    flow.start()
    finish_speech(flow)
    door.callback(True)  # Requester still busy: not proof of safe completion.
    assert flow.active and flow.state == 'stopping'
    assert nav.calls == []
    done.assert_not_called()
    door.finish(False)
    finish_speech(flow)
    done.assert_called_once_with('failed')


def test_stale_door_result_cannot_start_second_entry():
    flow, nav, door, done = case()
    flow.start()
    finish_speech(flow)
    old_result = door.callback
    flow.cancel()
    door.finish(False)
    finish_speech(flow)
    assert flow.start()
    finish_speech(flow)
    old_result(True)
    assert nav.calls == []
    assert flow.state == 'waiting_for_door'


def test_missing_door_interface_cannot_skip_entry():
    flow = GPSRServiceExecutor(Navigation(), None, Mock(), Mock())
    assert not flow.start()
    flow.say.assert_not_called()
