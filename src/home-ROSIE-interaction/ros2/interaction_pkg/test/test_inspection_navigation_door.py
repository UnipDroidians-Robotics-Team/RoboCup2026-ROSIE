"""Real Navigation door schema over fake transport, without sending ROS goals."""
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from rosie_map_interfaces.action import WaitForDoorOpen
from rclpy.serialization import serialize_message, deserialize_message
from rosie_interaction.navigation_door_request import NavigationDoorRequester
import test_interaction_stage17_spin as transport


@pytest.fixture
def case():
    client = Mock()
    future = transport.Future()
    client.send_goal_async.return_value = future
    with patch('rosie_interaction.door_request.ActionClient', return_value=client) as constructor:
        door = NavigationDoorRequester(NS(get_logger=lambda: Mock()))
    assert constructor.call_args.args[1] is WaitForDoorOpen
    assert constructor.call_args.args[2] == '/rosie/navigation/wait_for_door_open'
    return NS(door=door, client=client, future=future, done=Mock())


@pytest.mark.parametrize('status,success,code,expected', [
    (4, True, 'OPEN', True), (4, True, 'TIMEOUT', False),
    (4, False, 'OPEN', False), (6, True, 'OPEN', False), (5, True, 'OPEN', False)])
def test_generated_goal_and_terminal_result_contract(case, status, success, code, expected):
    assert case.door.send_request(timeout_seconds=0.0, on_finished=case.done)
    goal = case.client.send_goal_async.call_args.args[0]
    restored = deserialize_message(serialize_message(goal), WaitForDoorOpen.Goal)
    assert restored.require_closed is True
    assert restored.timeout_seconds == 0.0
    case.door._feedback(NS(feedback=NS(state='OPEN')))
    case.done.assert_not_called()
    handle = transport.GoalHandle()
    case.future.finish(handle)
    handle.result_future.finish(NS(status=status, result=WaitForDoorOpen.Result(success=success, code=code)))
    case.done.assert_called_once_with(expected)
    assert not case.door.is_active()


def test_cancel_before_acceptance_cannot_authorize_entry(case):
    case.door.send_request(timeout_seconds=0.0, on_finished=case.done)
    case.door.cancel_current()
    handle = transport.GoalHandle()
    case.future.finish(handle)
    assert handle.cancel_count == 1
    handle.cancel_future.finish(NS(goals_canceling=[1]))
    assert case.door.is_active()
    case.done.assert_not_called()
    handle.result_future.finish(NS(status=4, result=WaitForDoorOpen.Result(success=True, code='OPEN')))
    case.done.assert_called_once_with(False)


def test_missing_server_cannot_authorize_entry(case):
    case.client.wait_for_server.return_value = False
    assert not case.door.send_request(on_finished=case.done)
    case.client.send_goal_async.assert_not_called()


def test_rejected_goal_cannot_authorize_entry(case):
    case.door.send_request(on_finished=case.done)
    case.future.finish(transport.GoalHandle(accepted=False))
    case.done.assert_called_once_with(False)
