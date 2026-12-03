"""Real generated ApproachPerson messages, with controlled asynchronous transport."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest
from rclpy.serialization import deserialize_message, serialize_message
from rosie_vision_interfaces.action import ApproachPerson

from rosie_interaction.task_control import TaskController
from test_interaction_stage17_spin import Future, GoalHandle


@pytest.fixture
def approach_case():
    client, say, done = Mock(), Mock(), Mock()
    pending = Future()
    client.wait_for_server.return_value = True
    client.send_goal_async.return_value = pending
    path = Path(__file__).parents[1] / 'rosie_interaction' / 'person_approach_request.py'
    spec = importlib.util.spec_from_file_location('rosie_interaction._approach_contract_test', path)
    module = importlib.util.module_from_spec(spec)
    with patch('rclpy.action.ActionClient', return_value=client):
        spec.loader.exec_module(module)
        requester = module.PersonApproachRequester(NS(get_logger=lambda: Mock()), say)
    return requester, client, pending, say, done


def accept(approach_case):
    requester, client, pending, say, done = approach_case
    assert requester.send_request(on_finished=done)
    handle = GoalHandle()
    pending.finish(handle)
    return handle


def result(status=4, success=True, code='SUCCEEDED', selected_id=7):
    return NS(status=status, result=ApproachPerson.Result(
        success=success, code=code, selected_id=selected_id, final_distance=1.0))


def test_real_goal_uses_visible_track_not_registered_identity(approach_case):
    requester, client, pending, _, done = approach_case
    assert requester.send_request(distance=1.2, timeout_seconds=80.0, on_finished=done)
    goal = client.send_goal_async.call_args.args[0]
    restored = deserialize_message(serialize_message(goal), ApproachPerson.Goal)
    assert restored.name == '' and restored.id == -1
    assert restored.distance == 1.2 and restored.timeout_seconds == 80.0
    assert restored.target_loss_timeout == 5.0
    assert requester.is_active()
    done.assert_not_called()


@pytest.mark.parametrize('status,success,code,track,expected', [
    (4, True, 'SUCCEEDED', 7, True),
    (4, True, 'SUCCEEDED', -1, False),
    (4, False, 'SUCCEEDED', 7, False),
    (6, True, 'SUCCEEDED', 7, False),
    (5, False, 'CANCELED', 7, False),
    (6, False, 'NAVIGATION_FAILED', 7, False),
    (6, False, 'TARGET_LOST', 7, False),
])
def test_only_confirmed_arrival_succeeds(approach_case, status, success, code, track, expected):
    handle = accept(approach_case)
    handle.result_future.finish(result(status, success, code, track))
    approach_case[-1].assert_called_once_with(expected)
    assert not approach_case[0].is_active()


def test_loss_feedback_does_not_release_motion_or_repeat_speech(approach_case):
    requester, client, _, say, done = approach_case
    handle = accept(approach_case)
    feedback = client.send_goal_async.call_args.kwargs['feedback_callback']
    msg = NS(feedback=ApproachPerson.Feedback(state='TARGET_LOST'))
    feedback(msg)
    feedback(msg)
    assert requester.is_active()
    say.assert_called_once()
    done.assert_not_called()
    handle.result_future.finish(result(6, False, 'TARGET_LOST'))
    say.assert_called_once()
    done.assert_called_once_with(False)


def test_stop_unconfirmed_retains_task_lock(approach_case):
    handle = accept(approach_case)
    requester = approach_case[0]
    handle.result_future.finish(result(6, False, 'STOP_UNCONFIRMED'))
    assert requester.is_active()
    assert TaskController(person_approach=requester).active_task() == 'person_approach'
    assert not requester.send_request()
    assert not requester.cancel_current()
    approach_case[-1].assert_not_called()


def test_cancel_pending_goal_waits_for_terminal_result(approach_case):
    requester, _, pending, _, done = approach_case
    assert requester.send_request(on_finished=done)
    assert TaskController(person_approach=requester).cancel_current()
    handle = GoalHandle()
    pending.finish(handle)
    assert handle.cancel_count == 1
    handle.cancel_future.finish(NS(goals_canceling=[1]))
    assert requester.is_active()
    done.assert_not_called()
    handle.result_future.finish(result())
    done.assert_called_once_with(False)
    assert not requester.is_active()


def test_rejection_releases_without_claiming_arrival(approach_case):
    requester, _, pending, _, done = approach_case
    assert requester.send_request(on_finished=done)
    pending.finish(GoalHandle(accepted=False))
    done.assert_called_once_with(False)
    assert not requester.is_active()


def test_lost_result_keeps_motion_locked(approach_case):
    handle = accept(approach_case)
    handle.result_future.finish(error=RuntimeError('connection lost'))
    assert approach_case[0].is_active() and handle.cancel_count == 1
    approach_case[-1].assert_not_called()


def test_nonterminal_result_keeps_motion_locked(approach_case):
    handle = accept(approach_case)
    handle.result_future.finish(result(status=2))
    assert approach_case[0].is_active() and handle.cancel_count == 1
    approach_case[-1].assert_not_called()


@pytest.mark.parametrize('distance', [0.0, 6.0, float('nan'), float('inf'), True])
def test_invalid_distance_does_not_send_motion(approach_case, distance):
    assert not approach_case[0].send_request(distance=distance)
    approach_case[1].send_goal_async.assert_not_called()


@pytest.mark.parametrize('selected,expected', [(7, True), (8, False)])
def test_track_target_must_match_confirmed_arrival(approach_case, selected, expected):
    requester, _, pending, _, done = approach_case
    assert requester.send_request(track_id=7, on_finished=done)
    handle = GoalHandle(); pending.finish(handle)
    handle.result_future.finish(result(selected_id=selected))
    done.assert_called_once_with(expected)


@pytest.mark.parametrize('selected', [-1, 8, 999])
def test_named_approach_accepts_vision_success_independent_of_id(approach_case, selected):
    requester, client, pending, _, done = approach_case
    assert requester.send_request(name='Alice', track_id=7, on_finished=done)
    goal = client.send_goal_async.call_args.args[0]
    assert goal.name == 'Alice' and goal.id == -1
    handle = GoalHandle(); pending.finish(handle)
    handle.result_future.finish(result(selected_id=selected))
    done.assert_called_once_with(True)
