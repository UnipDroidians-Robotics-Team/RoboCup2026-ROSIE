"""Arrival and cancellation with fake Actions only; no physical robot."""
from unittest.mock import Mock

import pytest

from rosie_interaction.laundry_executor import LaundryExecutor
from rosie_interaction.pick_and_place_executor import PickAndPlaceExecutor
from test_interaction_security_inspection import Navigation, Door


@pytest.fixture(params=[LaundryExecutor, PickAndPlaceExecutor])
def case(request):
    nav, door, done = Navigation(), Door(), Mock()
    return request.param(nav, door, Mock(), done), nav, door, done


def speech(flow):
    flow.speech_finished(flow.pending_speech)


def reach_leg(flow, nav, door, leg):
    assert flow.start()
    speech(flow)
    if leg != 'door':
        door.finish()
    if leg == 'destination':
        nav.finish()
        speech(flow)


def test_entry_and_arrival_wait_for_actions_and_speech(case):
    flow, nav, door, done = case
    assert flow.start()
    assert nav.calls == door.calls == []
    flow.speech_finished('unrelated speech')
    assert door.calls == []
    speech(flow)
    assert door.calls == ['wait_door'] and nav.calls == []
    door.finish()
    assert nav.calls == ['Entrance']
    nav.finish()
    assert flow.pending_speech == flow.entered
    assert nav.calls == ['Entrance']
    speech(flow)
    assert nav.calls == ['Entrance', flow.procedure.destination_location]
    nav.finish()
    assert flow.pending_speech == flow.complete
    done.assert_not_called()
    speech(flow)
    done.assert_called_once_with('completed')
    assert not flow.active
    assert flow.procedure.destination_reached
    speech(flow)
    done.assert_called_once()


@pytest.mark.parametrize('leg', ['door', 'entrance', 'destination'])
def test_stop_ack_does_not_release_or_dispatch_next_action(leg, case):
    flow, nav, door, done = case
    reach_leg(flow, nav, door, leg)
    requester = door if leg == 'door' else nav
    before = list(nav.calls)
    assert flow.request_cancel()
    assert flow.active and requester.cancels == 1
    done.assert_not_called()
    requester.finish(True)  # Late success must still cancel the procedure.
    speech(flow)
    done.assert_called_once_with('canceled')
    assert nav.calls == before


@pytest.mark.parametrize('leg', ['door', 'entrance', 'destination'])
def test_failed_action_does_not_report_arrival_or_advance(leg, case):
    flow, nav, door, done = case
    reach_leg(flow, nav, door, leg)
    before = list(nav.calls)
    (door if leg == 'door' else nav).finish(False)
    speech(flow)
    done.assert_called_once_with('failed')
    assert not flow.procedure.destination_reached
    assert nav.calls == before


@pytest.mark.parametrize('leg', ['start', 'entered'])
def test_cancel_during_announcement_prevents_next_movement(leg, case):
    flow, nav, door, done = case
    flow.start()
    if leg == 'entered':
        speech(flow)
        door.finish()
        nav.finish()
    before = (list(nav.calls), list(door.calls))
    flow.request_cancel()
    speech(flow)
    speech(flow)
    done.assert_called_once_with('canceled')
    assert (nav.calls, door.calls) == before


def test_unknown_outcome_holds_selection_until_terminal_callback(case):
    flow, nav, door, done = case
    reach_leg(flow, nav, door, 'door')
    door.callback(True)  # Still active: not an actual terminal result.
    assert flow.active and door.cancels == 1 and nav.calls == []
    done.assert_not_called()
    door.finish(False)
    speech(flow)
    done.assert_called_once_with('failed')


def test_stale_callback_cannot_advance_new_run(case):
    flow, nav, door, done = case
    reach_leg(flow, nav, door, 'door')
    old = door.callback
    flow.request_cancel()
    door.finish(False)
    speech(flow)
    reach_leg(flow, nav, door, 'door')
    old(True)
    assert nav.calls == []
    assert flow.procedure.state == 'waiting_for_door'


def test_missing_door_and_invalid_locations_reject_without_speech(case):
    flow, nav, door, done = case
    assert not flow.start(destination='Entrance')
    flow.door = None
    assert not flow.start()
    flow.say.assert_not_called()
