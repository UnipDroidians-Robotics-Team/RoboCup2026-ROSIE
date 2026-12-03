"""Generated ROS messages with simulated transport; never commands hardware."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest
from rclpy.serialization import deserialize_message, serialize_message
from rosie_manipulation_interfaces.action import ManipulationTask

from test_interaction_stage17_spin import Future, GoalHandle


@pytest.fixture
def case():
    client, drop_client, done = Mock(), Mock(), Mock()
    pending, drop_pending = Future(), Future()
    client.wait_for_server.return_value = True
    client.send_goal_async.return_value = pending
    drop_client.wait_for_server.return_value = True
    drop_client.send_goal_async.return_value = drop_pending
    spec = importlib.util.spec_from_file_location(
        'rosie_interaction._human_bag_test',
        Path(__file__).parents[1] / 'rosie_interaction' / 'human_bag_request.py')
    module = importlib.util.module_from_spec(spec)
    now = [0.0]
    with patch('rclpy.action.ActionClient', side_effect=[client, drop_client]):
        spec.loader.exec_module(module)
        bag = module.HumanBagRequester(NS(get_logger=lambda: Mock()), clock=lambda: now[0])
    return NS(bag=bag, client=client, pending=pending, done=done, now=now,
              drop_client=drop_client, drop_pending=drop_pending, module=module)


def accepted(case):
    assert case.bag.send_receive(case.done)
    handle = GoalHandle()
    case.pending.finish(handle)
    return handle


def result(status=4, success=True, holding='bag', error_code=''):
    return NS(status=status, result=ManipulationTask.Result(
        success=success, holding=holding, error_code=error_code))


def test_wire_goal_uses_revised_receive_command_without_base_motion(case):
    accepted(case)
    goal = case.client.send_goal_async.call_args.args[0]
    decoded = deserialize_message(serialize_message(goal), ManipulationTask.Goal)
    assert decoded.command == 'receive_bag'
    assert decoded.object == '' and decoded.object_id == 0
    assert decoded.allow_base_motion is False
    assert not case.bag.send_receive(Mock())
    case.done.assert_not_called()


@pytest.mark.parametrize('status,success,holding,code,expected', [
    (4, True, 'bag', '', True), (4, True, '', '', False),
    (4, True, 'unknown', '', False), (4, False, 'bag', '', False),
    (6, False, '', 'bag_not_grasped', False),
    (5, False, 'bag', 'canceled', False),
    (4, True, 'bag', 'internal_error', False),
])
def test_success_requires_terminal_success_and_reported_bag(case, status, success, holding, code, expected):
    handle = accepted(case)
    handle.result_future.finish(result(status, success, holding, code))
    case.done.assert_called_once_with(expected, {'holding': holding, 'error_code': code})
    assert not case.bag.is_active()
    if holding:
        assert not case.bag.send_receive(Mock())


def test_cancel_during_acceptance_waits_for_terminal_result(case):
    assert case.bag.send_receive(case.done)
    assert case.bag.cancel_current()
    handle = GoalHandle()
    case.pending.finish(handle)
    assert handle.cancel_count == 1
    handle.cancel_future.finish(NS())
    assert case.bag.is_active()
    case.done.assert_not_called()
    handle.result_future.finish(result(5, False, 'bag', 'canceled'))
    assert case.bag.holding == 'bag'
    case.done.assert_called_once_with(False, {'holding': 'bag', 'error_code': 'canceled'})


def test_timeout_requests_cancel_but_never_implies_empty_gripper(case):
    handle = accepted(case)
    case.now[0] = 75
    case.bag.update()
    assert handle.cancel_count == 1 and case.bag.is_active()
    assert case.bag.holding == 'uncertain'
    case.done.assert_not_called()


def test_unavailable_server_sends_nothing(case):
    case.client.wait_for_server.return_value = False
    assert not case.bag.send_receive(case.done)
    case.client.send_goal_async.assert_not_called()
    assert not case.bag.is_active()


def test_rejection_releases_without_claiming_received_bag(case):
    assert case.bag.send_receive(case.done)
    case.pending.finish(GoalHandle(accepted=False))
    case.done.assert_called_once_with(False, {'holding': '', 'error_code': 'rejected'})
    assert not case.bag.is_active()


def test_transport_error_retains_lock_and_unknown_load(case):
    handle = accepted(case)
    handle.result_future.finish(error=RuntimeError('connection lost'))
    assert case.bag.is_active() and case.bag.holding == 'uncertain'
    assert handle.cancel_count == 1
    assert not case.bag.send_receive(Mock())
    case.done.assert_not_called()


def test_duplicate_terminal_result_cannot_call_completion_twice(case):
    handle = accepted(case)
    handle.result_future.finish(result())
    handle.result_future.finish(result())
    assert case.done.call_count == 1


def prepare_drop(case):
    if case.module.DropObject is None:
        pytest.skip('DropObject is not installed; run with the revised interface overlay')
    handle = accepted(case)
    handle.result_future.finish(result())
    case.done.reset_mock()
    assert case.bag.send_drop(case.done)
    handle = GoalHandle()
    case.drop_pending.finish(handle)
    return handle


def test_drop_empty_wire_goal_requires_received_bag(case):
    assert not case.bag.send_drop(case.done)
    prepare_drop(case)
    goal = case.drop_client.send_goal_async.call_args.args[0]
    decoded = deserialize_message(serialize_message(goal), case.module.DropObject.Goal)
    # ROS generates an implementation-only byte for empty goals.
    assert not {key for key in decoded.get_fields_and_field_types()
                if key != 'structure_needs_at_least_one_member'}
    assert not case.bag.send_drop(Mock())
    assert not case.bag.send_receive(Mock())
    assert case.client.send_goal_async.call_count == 1


@pytest.mark.parametrize('status,success,holding,object_name,code,expected', [
    (4, True, '', 'bag', '', True),
    (4, True, 'bag', 'bag', '', False),
    (4, True, '', 'bottle', '', False),
    (4, True, '', '', '', False),
    (4, False, '', 'bag', '', False),
    (4, True, '', 'bag', 'internal_error', False),
    (6, False, 'bag', '', 'planning_failed', False),
    (5, False, 'bag', '', 'canceled', False),
])
def test_drop_success_requires_released_bag(case, status, success, holding, object_name, code, expected):
    handle = prepare_drop(case)
    payload = case.module.DropObject.Result(success=success, holding=holding,
                                          object_name=object_name, error_code=code)
    handle.result_future.finish(NS(status=status, result=payload))
    case.done.assert_called_once_with(expected, {'holding': holding, 'error_code': code})
    assert not case.bag.is_active()


def test_rejected_drop_preserves_carried_bag(case):
    if case.module.DropObject is None:
        pytest.skip('DropObject interface overlay required')
    handle = accepted(case)
    handle.result_future.finish(result())
    case.done.reset_mock()
    assert case.bag.send_drop(case.done)
    case.drop_pending.finish(GoalHandle(accepted=False))
    case.done.assert_called_once_with(False, {'holding': 'bag', 'error_code': 'rejected'})
    assert not case.bag.send_receive(Mock())


def test_drop_cancel_ack_does_not_release_lock_or_repeat_action(case):
    handle = prepare_drop(case)
    case.bag.cancel_current()
    handle.cancel_future.finish(NS())
    assert case.bag.is_active() and case.bag.holding == 'uncertain'
    assert not case.bag.send_drop(Mock())
    case.done.assert_not_called()
    payload = case.module.DropObject.Result(success=False, holding='bag', error_code='canceled')
    handle.result_future.finish(NS(status=5, result=payload))
    assert not case.bag.is_active() and case.bag.holding == 'bag'


def test_missing_drop_never_falls_back_to_manipulation_task(case):
    handle = accepted(case)
    handle.result_future.finish(result())
    case.bag.drop_client = None
    assert not case.bag.send_drop(case.done)
    assert case.client.send_goal_async.call_count == 1
