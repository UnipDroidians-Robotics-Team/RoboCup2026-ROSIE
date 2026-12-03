"""Real FocusPerson wire contract with simulated transport only."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest
from rclpy.serialization import serialize_message, deserialize_message
from test_interaction_stage17_spin import Future, GoalHandle


@pytest.fixture
def case():
    import rosie_vision_interfaces.action as actions
    if not hasattr(actions, 'FocusPerson'):
        pytest.skip('Revised Vision interface overlay required')
    client, done = Mock(), Mock()
    future = Future()
    client.wait_for_server.return_value = True
    client.send_goal_async.return_value = future
    spec = importlib.util.spec_from_file_location('rosie_interaction._human_focus_test',
        Path(__file__).parents[1] / 'rosie_interaction' / 'human_focus_request.py')
    module = importlib.util.module_from_spec(spec)
    now = [0.0]
    with patch('rclpy.action.ActionClient', return_value=client):
        spec.loader.exec_module(module)
        focus = module.HumanFocusRequester(NS(get_logger=lambda: Mock()), clock=lambda: now[0])
    return NS(focus=focus, client=client, future=future, done=done, now=now, action=actions.FocusPerson)


def accepted(case, **kwargs):
    assert case.focus.send_request(on_finished=case.done, **kwargs)
    handle = GoalHandle()
    case.future.finish(handle)
    return handle


def outcome(case, status=4, code='SUCCEEDED', selected_id=10, error=.02):
    return NS(status=status, result=case.action.Result(success=code == 'SUCCEEDED',
               code=code, selected_id=selected_id, final_error=error))


def test_default_waits_for_raised_hand_and_stops_after_alignment(case):
    handle = accepted(case)
    goal = case.client.send_goal_async.call_args.args[0]
    goal = deserialize_message(serialize_message(goal), case.action.Goal)
    assert goal.name == '' and goal.id == -1
    handle.result_future.finish(outcome(case))
    assert case.done.call_args.args[0] is True
    case.focus.update()
    assert not case.focus.is_active() and case.client.send_goal_async.call_count == 1


def test_named_person_does_not_require_matching_transient_id(case):
    handle = accepted(case, name='Oliver', track_id=9)
    assert case.client.send_goal_async.call_args.args[0].id == -1
    handle.result_future.finish(outcome(case, selected_id=88))
    assert case.done.call_args.args[0] is True


def test_centering_error_is_signed_in_vision_server(case):
    handle = accepted(case)
    handle.result_future.finish(outcome(case, error=-.02))
    assert case.done.call_args.args[0] is True


def test_unknown_person_requires_selected_track(case):
    handle = accepted(case, track_id=9)
    handle.result_future.finish(outcome(case, selected_id=88))
    assert case.done.call_args.args[0] is False


@pytest.mark.parametrize('code,status,error', [('TARGET_LOST', 6, -.1),
    ('SUCCEEDED', 4, .8), ('SUCCEEDED', 4, float('nan')), ('CANCELED', 5, .02)])
def test_failed_or_unaligned_result_never_starts_registration(case, code, status, error):
    handle = accepted(case)
    handle.result_future.finish(outcome(case, status=status, code=code, error=error))
    assert case.done.call_args.args[0] is False


def test_unconfirmed_stop_retains_lock(case):
    handle = accepted(case)
    handle.result_future.finish(outcome(case, status=6, code='STOP_UNCONFIRMED'))
    assert case.focus.is_active()
    case.done.assert_not_called()
    assert not case.focus.send_request(on_finished=Mock())


def test_cancel_during_acceptance_needs_terminal_result(case):
    assert case.focus.send_request(on_finished=case.done)
    case.focus.cancel_current()
    handle = GoalHandle()
    case.future.finish(handle)
    assert handle.cancel_count == 1
    handle.cancel_future.finish(NS())
    assert case.focus.is_active()
    handle.result_future.finish(outcome(case, status=5, code='CANCELED'))
    assert not case.focus.is_active()
    assert case.done.call_args.args[0] is False


def test_lost_transport_never_claims_stop(case):
    handle = accepted(case)
    handle.result_future.finish(error=TimeoutError())
    assert case.focus.is_active()
    case.done.assert_not_called()
