"""Simulated Nav2 Humble /spin integration; no physical movement occurs."""
from rule_flow_fakes import ConfirmedAction

import importlib.util
import math
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import Mock, patch

from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.task_control import TaskController


class Future:
    def __init__(self):
        self.callback = None
        self.value = None
        self.error = None

    def add_done_callback(self, callback):
        self.callback = callback

    def result(self):
        if self.error:
            raise self.error
        return self.value

    def finish(self, value=None, error=None):
        self.value = value
        self.error = error
        if self.callback:
            self.callback(self)


class GoalHandle:
    def __init__(self, accepted=True):
        self.accepted = accepted
        self.result_future = Future()
        self.cancel_future = Future()
        self.cancel_count = 0

    def get_result_async(self):
        return self.result_future

    def cancel_goal_async(self):
        self.cancel_count += 1
        return self.cancel_future


class TestSpinRequester(unittest.TestCase):
    def setUp(self):
        rclpy = ModuleType('rclpy')
        rclpy_action = ModuleType('rclpy.action')
        action_msgs = ModuleType('action_msgs')
        status_mod = ModuleType('action_msgs.msg')
        status_mod.GoalStatus = NS(STATUS_SUCCEEDED=4, STATUS_CANCELED=5,
                                  STATUS_ABORTED=6)
        nav2 = ModuleType('nav2_msgs')
        nav2_action = ModuleType('nav2_msgs.action')

        class Spin:
            class Goal:
                def __init__(self):
                    self.target_yaw = 0.0
                    self.time_allowance = NS(sec=0, nanosec=42)

        nav2_action.Spin = Spin
        self.client = Mock()
        self.client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        rclpy_action.ActionClient = Mock(return_value=self.client)
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy, 'rclpy.action': rclpy_action,
            'action_msgs': action_msgs, 'action_msgs.msg': status_mod,
            'nav2_msgs': nav2, 'nav2_msgs.action': nav2_action,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'spin_request.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction._test_spin', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.logger = Mock()
        self.node = NS(get_logger=lambda: self.logger)
        self.turn = module.SpinRequester(self.node)
        self.done = Mock()

    def request(self):
        self.assertTrue(self.turn.send_request(on_finished=self.done))

    def accepted(self):
        handle = GoalHandle()
        self.goal_future.finish(handle)
        return handle

    def test_180_degrees_and_30_seconds_humble_fields(self):
        self.request()
        self.client.wait_for_server.assert_called_once_with(timeout_sec=2.0)
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertAlmostEqual(goal.target_yaw, math.pi, places=6)
        self.assertEqual((goal.time_allowance.sec, goal.time_allowance.nanosec), (30, 0))
        self.assertTrue(self.turn.is_active())
        self.done.assert_not_called()

    def test_result_only_completes_after_success(self):
        self.request()
        handle = self.accepted()
        self.assertTrue(self.turn.is_active())
        handle.result_future.finish(NS(status=4, result=NS(total_elapsed_time=NS(sec=10))))
        self.done.assert_called_once_with(True)
        self.assertFalse(self.turn.is_active())

    def test_feedback_never_completes(self):
        self.request()
        feedback_callback = self.client.send_goal_async.call_args.kwargs['feedback_callback']
        feedback_callback(NS(feedback=NS(angular_distance_traveled=math.pi)))
        self.done.assert_not_called()
        self.assertTrue(self.turn.is_active())

    def test_aborted_status_fails(self):
        self.request()
        self.accepted().result_future.finish(NS(status=6, result=NS()))
        self.done.assert_called_once_with(False)

    def test_newer_nav2_nonzero_result_code_fails(self):
        self.request()
        self.accepted().result_future.finish(NS(status=4, result=NS(error_code=703)))
        self.done.assert_called_once_with(False)

    def test_rejected_goal_fails_and_unlocks(self):
        self.request()
        self.goal_future.finish(GoalHandle(accepted=False))
        self.done.assert_called_once_with(False)
        self.assertFalse(self.turn.is_active())

    def test_goal_response_exception_fails(self):
        self.request()
        self.goal_future.finish(error=OSError('server lost'))
        self.done.assert_called_once_with(False)

    def test_unavailable_server_fails_without_pending(self):
        self.client.wait_for_server.return_value = False
        self.assertFalse(self.turn.send_request(on_finished=self.done))
        self.assertFalse(self.turn.is_active())
        self.done.assert_not_called()

    def test_invalid_requests_do_not_send_goals(self):
        for angle in (0, float('nan'), float('inf'), True, 8.0):
            self.assertFalse(self.turn.send_request(angle_radians=angle))
        for allowance in (0, 150, True, 10.5):
            self.assertFalse(self.turn.send_request(time_allowance_seconds=allowance))
        self.client.send_goal_async.assert_not_called()

    def test_duplicate_spin_request_is_blocked(self):
        self.request()
        self.assertFalse(self.turn.send_request())
        self.assertEqual(self.client.send_goal_async.call_count, 1)

    def test_cancel_before_acceptance_waits_for_terminal_result(self):
        self.request()
        self.assertTrue(self.turn.cancel_current())
        self.done.assert_not_called()
        handle = self.accepted()
        self.assertEqual(handle.cancel_count, 1)
        handle.cancel_future.finish(NS(goals_canceling=[1]))
        self.done.assert_not_called()
        self.assertTrue(self.turn.is_active())
        handle.result_future.finish(NS(status=5, result=NS()))
        self.done.assert_called_once_with(False)
        self.assertFalse(self.turn.is_active())

    def test_cancel_requested_then_success_race_is_not_claimed_success(self):
        self.request()
        handle = self.accepted()
        self.assertTrue(self.turn.cancel_current())
        handle.result_future.finish(NS(status=4, result=NS()))
        self.done.assert_called_once_with(False)

    def test_rejected_cancel_does_not_unlock_early(self):
        self.request()
        handle = self.accepted()
        self.assertTrue(self.turn.cancel_current())
        handle.cancel_future.finish(NS(goals_canceling=[]))
        self.done.assert_not_called()
        self.assertTrue(self.turn.is_active())
        handle.result_future.finish(NS(status=6, result=NS()))
        self.done.assert_called_once_with(False)

    def test_task_controller_tracks_and_cancels_spin(self):
        self.request()
        controller = TaskController(spin=self.turn)
        self.assertEqual(controller.active_task(), 'spin')
        self.assertTrue(controller.cancel_current())
        self.assertTrue(controller.is_busy())


class FakeTurn:
    def __init__(self):
        self.active = False
        self.calls = []
        self.callback = None
        self.cancel_calls = 0
        self.allowed = True

    def send_request(self, **kwargs):
        if not self.allowed:
            return False
        self.active = True
        self.calls.append(kwargs)
        self.callback = kwargs['on_finished']
        return True

    def is_active(self):
        return self.active

    def cancel_current(self):
        self.cancel_calls += 1
        return True

    def complete(self, success):
        self.active = False
        self.callback(success)


class TestPersonalSpinFlow(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.turn = FakeTurn()
        self.vision = NS(is_active=lambda: False)
        self.say = Mock()
        self.done = Mock()
        self.persons = NS(frame_number=9)
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done, clock=lambda: self.now,
            persons=self.persons, turn=self.turn, approach=ConfirmedAction())
        self.assertTrue(self.executor.start())
        procedure = self.executor.procedure
        procedure.operator_name = 'Alice'
        self.assertTrue(procedure.registration_finished(True, 4))
        self.assertTrue(procedure.registration_announcement_finished())
        self.now += 60

    def begin_turn(self):
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'ready_to_turn')
        self.assertEqual(self.turn.calls, [])
        announcement = self.executor.pending_announcement
        self.assertFalse(self.executor.speech_finished('Unrelated announcement'))
        self.assertEqual(self.turn.calls, [])
        self.assertTrue(self.executor.speech_finished(announcement))
        self.assertFalse(self.executor.speech_finished(announcement))
        self.assertEqual(self.executor.procedure.state, 'turning')

    def test_wait_completes_then_one_180_degree_action_is_requested(self):
        self.begin_turn()
        self.assertEqual(len(self.turn.calls), 1)
        self.assertAlmostEqual(self.turn.calls[0]['angle_radians'], math.pi)
        self.assertEqual(self.turn.calls[0]['time_allowance_seconds'], 30)
        self.executor.update()
        self.assertEqual(len(self.turn.calls), 1)
        self.done.assert_not_called()

    def test_terminal_success_proceeds_to_fresh_vision_frame(self):
        self.begin_turn()
        self.turn.complete(True)
        self.assertEqual(self.executor.procedure.state, 'ready_to_count')
        self.assertIsNone(self.executor.post_turn_frame)
        self.done.assert_not_called()

    def test_terminal_failure_stops_procedure(self):
        self.begin_turn()
        self.turn.complete(False)
        self.done.assert_called_once_with('failed')
        self.assertFalse(self.executor.active)

    def test_dispatch_failure_does_not_claim_turn(self):
        self.turn.allowed = False
        self.executor.update()
        self.executor.speech_finished(self.executor.pending_announcement)
        self.done.assert_called_once_with('failed')
        self.assertEqual(self.executor.procedure.state, 'failed')

    def test_cancel_before_turn_announcement_finishes_never_moves(self):
        self.executor.update()
        announcement = self.executor.pending_announcement
        self.executor.request_cancel()
        self.assertFalse(self.executor.speech_finished(announcement))
        self.assertEqual(self.turn.calls, [])
        self.done.assert_called_once_with('cancelled')

    def test_deadline_before_turn_announcement_finishes_never_moves(self):
        self.executor.update()
        self.now = 311
        self.executor.speech_finished(self.executor.pending_announcement)
        self.assertEqual(self.turn.calls, [])
        self.done.assert_called_once_with('failed')

    def test_cancel_during_spin_does_not_release_until_result(self):
        self.begin_turn()
        self.assertTrue(self.executor.request_cancel())
        self.assertEqual(self.executor.procedure.state, 'cancelling')
        self.assertGreater(self.turn.cancel_calls, 0)
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.turn.complete(False)
        self.done.assert_called_once_with('cancelled')

    def test_timeout_requests_spin_cancel_and_waits_for_terminal_result(self):
        self.begin_turn()
        self.now = 311.0
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'failed')
        self.assertTrue(self.executor.active)
        self.assertEqual(self.turn.cancel_calls, 1)
        self.done.assert_not_called()
        self.turn.complete(False)
        self.done.assert_called_once_with('failed')

    def test_old_spin_callback_does_not_modify_new_trial(self):
        self.begin_turn()
        old_callback = self.turn.callback
        self.turn.complete(False)
        self.assertTrue(self.executor.start())
        old_callback(True)
        self.assertEqual(self.executor.procedure.state, 'registering')
        self.done.assert_called_once_with('failed')


if __name__ == '__main__':
    unittest.main()
