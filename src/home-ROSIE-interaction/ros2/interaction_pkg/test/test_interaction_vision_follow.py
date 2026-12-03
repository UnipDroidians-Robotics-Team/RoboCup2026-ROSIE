"""Check FollowPerson callbacks without running a ROS 2 server."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class FakeGoal:
    pass


class FakeRequest:
    pass


class TestVisionFollowRequester(unittest.TestCase):

    def setUp(self):
        rclpy = ModuleType("rclpy")
        rclpy_action = ModuleType("rclpy.action")
        action_msgs = ModuleType("action_msgs")
        action_msgs_msg = ModuleType("action_msgs.msg")
        rosie_vision_interfaces = ModuleType("rosie_vision_interfaces")
        rosie_action = ModuleType("rosie_vision_interfaces.action")
        rosie_srv = ModuleType("rosie_vision_interfaces.srv")

        self.action_client = Mock()
        self.action_client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.action_client.send_goal_async.return_value = self.goal_future
        rclpy_action.ActionClient = Mock(return_value=self.action_client)

        action_msgs_msg.GoalStatus = SimpleNamespace(STATUS_CANCELED=5)
        rosie_action.FollowPerson = SimpleNamespace(Goal=FakeGoal)
        rosie_srv.StopFollowing = SimpleNamespace(Request=FakeRequest)

        self.modules = patch.dict(sys.modules, {
            "rclpy": rclpy,
            "rclpy.action": rclpy_action,
            "action_msgs": action_msgs,
            "action_msgs.msg": action_msgs_msg,
            "rosie_vision_interfaces": rosie_vision_interfaces,
            "rosie_vision_interfaces.action": rosie_action,
            "rosie_vision_interfaces.srv": rosie_srv,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)

        file_path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        spec = importlib.util.spec_from_file_location("vision_request_test_local", file_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.request_class = module.VisionRequester

        self.node = Mock()
        self.stop_client = Mock()
        self.stop_client.wait_for_service.return_value = True
        self.node.create_client.return_value = self.stop_client
        self.say = Mock()
        self.vision = self.request_class(self.node, self.say)

    def accept_goal(self, accepted=True):
        goal_handle = Mock()
        goal_handle.accepted = accepted
        self.result_future = Future()
        goal_handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(goal_handle)
        return goal_handle

    def test_procedure_follow_accepted_only_when_goal_accepted(self):
        self.vision.follow_preparation = Mock(active=False)
        started = Mock()
        finished = Mock()
        self.vision.send_follow_request("Alice", on_accepted=started,
                                        on_finished=finished)
        self.vision.follow_preparation.start.assert_not_called()
        started.assert_not_called()
        self.accept_goal()
        started.assert_called_once_with()
        self.say.assert_not_called()  # Procedure announces readiness itself.
        finished.assert_not_called()
        self.result_future.set_result(SimpleNamespace(
            status=4, result=SimpleNamespace(success=True, code="ok", message="done")
        ))
        finished.assert_called_once_with(True)

    def test_procedure_can_follow_unregistered_track_and_observe_selected_id(self):
        tracking = Mock()
        feedback = Mock()
        self.assertTrue(self.vision.send_follow_request(
            '', track_id=45, on_tracking=tracking, on_feedback=feedback))
        goal = self.action_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.name, '')
        self.assertEqual(goal.id, 45)
        self.accept_goal()
        self.vision.handle_follow_feedback(SimpleNamespace(feedback=SimpleNamespace(
            state='FOLLOWING', selected_id=99, distance=1.0)))
        tracking.assert_called_once_with('FOLLOWING', 99)
        feedback.assert_called_once_with('FOLLOWING')
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code='TARGET_LOST', message='lost')))
        self.assertIsNone(self.vision.follow_on_tracking)

    def test_known_name_still_takes_precedence_over_track(self):
        self.assertTrue(self.vision.send_follow_request('Alice', track_id=45))
        goal = self.action_client.send_goal_async.call_args.args[0]
        self.assertEqual((goal.name, goal.id), ('Alice', -1))

    def test_invalid_track_is_rejected_before_sending(self):
        for track in (True, '45', -2, None):
            self.assertFalse(self.vision.send_follow_request('', track_id=track))
        self.action_client.send_goal_async.assert_not_called()

    def test_procedure_follow_rejected_goal_only_reports_failure(self):
        started = Mock()
        finished = Mock()
        self.vision.send_follow_request("Alice", on_accepted=started,
                                        on_finished=finished)
        self.accept_goal(accepted=False)
        started.assert_not_called()
        finished.assert_called_once_with(False)

    def test_procedure_follow_aborted_result_is_failure(self):
        finished = Mock()
        self.vision.send_follow_request("Alice", on_finished=finished)
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code="failed", message="lost")
        ))
        finished.assert_called_once_with(False)

    def test_procedure_follow_cancel_result_does_not_claim_success(self):
        finished = Mock()
        self.vision.send_follow_request("Alice", on_finished=finished)
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=5, result=SimpleNamespace(success=False, code="cancelled", message="stopped")
        ))
        finished.assert_called_once_with(False)

    def test_competition_result_exception_keeps_follow_busy(self):
        finished = Mock()
        self.vision.send_follow_request("Alice", on_finished=finished)
        self.accept_goal()
        self.result_future.set_exception(RuntimeError("unavailable"))
        finished.assert_not_called()
        self.assertTrue(self.vision.is_active())

    def test_stop_service_ack_waits_for_final_action_result_to_speak(self):
        self.vision.send_follow_request("Alice")
        self.accept_goal()
        self.say.reset_mock()
        stop_future = Future()
        self.stop_client.call_async.return_value = stop_future
        self.vision.stop_following()
        stop_future.set_result(SimpleNamespace(success=True, message="stop received"))
        self.say.assert_not_called()
        self.result_future.set_result(SimpleNamespace(
            status=5, result=SimpleNamespace(success=False, code="cancelled", message="stopped")
        ))
        self.say.assert_called_once_with("Okay, I've stopped following you.")

    def test_requested_stop_calls_dedicated_callback_after_final_result(self):
        finished = Mock()
        stopped = Mock()
        self.vision.send_follow_request('Alice', on_finished=finished, on_stopped=stopped)
        self.accept_goal()
        self.say.reset_mock()
        stop_future = Future()
        self.stop_client.call_async.return_value = stop_future
        self.assertTrue(self.vision.stop_following())
        stop_future.set_result(SimpleNamespace(success=True, message='request received'))
        stopped.assert_not_called()
        self.result_future.set_result(SimpleNamespace(
            status=5, result=SimpleNamespace(success=False, code='cancelled', message='stopped')
        ))
        stopped.assert_called_once_with(True)
        finished.assert_not_called()

    def test_requested_stop_aborted_action_is_not_confirmed(self):
        finished = Mock()
        stopped = Mock()
        self.vision.send_follow_request('Alice', on_finished=finished, on_stopped=stopped)
        self.accept_goal()
        stop_future = Future()
        self.stop_client.call_async.return_value = stop_future
        self.vision.stop_following()
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code='failed', message='error')
        ))
        stopped.assert_called_once_with(False)
        finished.assert_not_called()

    def test_service_stop_aborted_with_stopped_code_is_orderly_stop(self):
        finished, stopped = Mock(), Mock()
        self.vision.send_follow_request('Alice', on_finished=finished, on_stopped=stopped)
        self.accept_goal()
        self.say.reset_mock()
        self.vision.stop_following()
        # The Action may arrive before the service acknowledgement.
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code='STOPPED',
                message='Interrompido pelo serviço stop_following.')
        ))
        self.say.assert_not_called()  # Procedure owns the stop/return announcement.
        stopped.assert_called_once_with(True)
        finished.assert_not_called()
        self.assertFalse(self.vision.is_active())

    def test_stop_fault_must_not_be_announced_as_confirmed_stop(self):
        stopped = Mock()
        self.vision.send_follow_request('Alice', on_stopped=stopped)
        self.accept_goal()
        self.say.reset_mock()
        self.vision.stop_following()
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code='STOP_TIMEOUT',
                                            message='Stop not confirmed')
        ))
        stopped.assert_called_once_with(False)
        self.say.assert_called_once_with("Sorry, I couldn't keep following you.")

    def test_stopped_code_without_our_stop_request_is_not_task_success(self):
        finished, stopped = Mock(), Mock()
        self.vision.send_follow_request('Alice', on_finished=finished, on_stopped=stopped)
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code='STOPPED', message='External stop')
        ))
        finished.assert_called_once_with(False)
        stopped.assert_not_called()

    def test_unexpected_follow_end_uses_normal_callback(self):
        finished = Mock()
        stopped = Mock()
        self.vision.send_follow_request('Alice', on_finished=finished, on_stopped=stopped)
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=6, result=SimpleNamespace(success=False, code='lost', message='lost')
        ))
        finished.assert_called_once_with(False)
        stopped.assert_not_called()

    def test_follow_nearest_person(self):
        self.assertTrue(self.vision.send_follow_request(""))
        goal = self.action_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.name, "")
        self.assertEqual(goal.id, -1)
        self.assertEqual(goal.timeout_seconds, 300.0)
        self.assertEqual(goal.target_loss_timeout, 5.0)
        self.say.assert_not_called()
        self.accept_goal()
        self.say.assert_called_once_with("I'll start following you.")

    def test_named_person(self):
        self.vision.send_follow_request(" Alice ")
        goal = self.action_client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.name, "Alice")

    def test_unavailable_server(self):
        self.action_client.wait_for_server.return_value = False
        self.assertFalse(self.vision.send_follow_request("Alice"))
        self.action_client.send_goal_async.assert_not_called()

    def test_rejected_goal(self):
        self.vision.send_follow_request("")
        self.accept_goal(accepted=False)
        self.say.assert_called_once_with("Sorry, I couldn't start following you.")

    def test_goal_result_is_announced_once(self):
        self.vision.send_follow_request("")
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=4,
            result=SimpleNamespace(success=True, code="ok", message="done")
        ))
        self.assertEqual(self.say.call_count, 2)
        self.say.assert_called_with("I've finished following you.")

    def test_follow_result_failure(self):
        self.vision.send_follow_request("")
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=6,
            result=SimpleNamespace(success=False, code="lost", message="lost")
        ))
        self.say.assert_called_with("Sorry, I couldn't keep following you.")

    def send_feedback(self, state):
        self.vision.handle_follow_feedback(SimpleNamespace(
            feedback=SimpleNamespace(state=state, distance=1.2)
        ))

    def test_target_lost_speaks_once(self):
        self.vision.send_follow_request('')
        self.accept_goal()
        self.say.reset_mock()
        self.send_feedback('target_lost')
        self.send_feedback('target_lost')
        self.assertEqual(self.say.call_count, 1)
        self.say.assert_called_once_with(
            "I've lost sight of you. Please come back into view."
        )

    def test_loss_is_rearmed_only_after_target_is_seen_again(self):
        self.vision.send_follow_request('')
        self.accept_goal()
        self.say.reset_mock()
        self.send_feedback('target_lost')
        self.send_feedback('searching')
        self.send_feedback('target_lost')
        self.assertEqual(self.say.call_count, 1)
        self.send_feedback('tracking')
        self.send_feedback('target_lost')
        self.assertEqual(self.say.call_count, 2)

    def test_lost_state_handles_case_and_spaces(self):
        self.vision.send_follow_request('')
        self.accept_goal()
        self.say.reset_mock()
        self.send_feedback(' TARGET_LOST ')
        self.say.assert_called_once()

    def test_no_loss_announcement_while_idle(self):
        self.send_feedback('target_lost')
        self.say.assert_not_called()

    def test_no_loss_announcement_after_stop_requested(self):
        self.vision.send_follow_request('')
        self.accept_goal()
        self.say.reset_mock()
        self.assertTrue(self.vision.stop_following())
        self.send_feedback('target_lost')
        self.say.assert_not_called()

    def test_no_loss_announcement_for_other_feedback(self):
        self.vision.send_follow_request('')
        self.accept_goal()
        self.say.reset_mock()
        self.send_feedback('following')
        self.send_feedback('searching')
        self.say.assert_not_called()

    def test_follow_finished_ignores_late_lost_feedback(self):
        self.vision.send_follow_request('')
        self.accept_goal()
        self.result_future.set_result(SimpleNamespace(
            status=4,
            result=SimpleNamespace(success=True, code='ok', message='done')
        ))
        self.say.reset_mock()
        self.send_feedback('target_lost')
        self.say.assert_not_called()

    def test_stop_service_uses_documented_endpoint(self):
        self.vision.send_follow_request("")
        self.accept_goal()
        self.assertTrue(self.vision.stop_following())
        self.node.create_client.assert_called_once()
        self.assertEqual(self.node.create_client.call_args.args[1], "/rosie/vision/stop_following")
        self.stop_client.call_async.assert_called_once()

    def test_stop_announcement_is_not_repeated(self):
        self.vision.send_follow_request("")
        self.accept_goal()
        stop_future = Future()
        self.stop_client.call_async.return_value = stop_future
        self.vision.stop_following()
        stop_future.set_result(SimpleNamespace(success=True, message="stopped"))
        self.result_future.set_result(SimpleNamespace(
            status=5,
            result=SimpleNamespace(success=False, code="cancelled", message="done")
        ))
        sentences = [call.args[0] for call in self.say.call_args_list]
        self.assertEqual(sentences.count("Okay, I've stopped following you."), 1)

    def test_service_missing_falls_back_to_action_cancel(self):
        self.vision.send_follow_request("")
        goal = self.accept_goal()
        self.stop_client.wait_for_service.return_value = False
        self.assertTrue(self.vision.stop_following())
        goal.cancel_goal_async.assert_called_once()

    def test_stop_before_goal_accepted(self):
        self.vision.send_follow_request("")
        self.assertTrue(self.vision.stop_following())
        self.assertEqual(self.say.call_count, 0)
        self.accept_goal()
        self.stop_client.call_async.assert_called_once()
        self.assertNotIn("I'll start following you.", [c.args[0] for c in self.say.call_args_list])

    def test_cannot_start_second_goal(self):
        self.vision.send_follow_request("")
        self.assertFalse(self.vision.send_follow_request("Alice"))
        self.assertEqual(self.action_client.send_goal_async.call_count, 1)

    def test_missing_vision_interfaces_do_not_break_startup(self):
        file_path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "vision_request.py"
        with patch.dict(sys.modules, {"rosie_vision_interfaces.action": None}):
            spec = importlib.util.spec_from_file_location("vision_without_interfaces", file_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            fallback = module.VisionRequester(self.node, self.say)
            self.assertFalse(fallback.send_follow_request("Alice"))
            self.assertIsNone(fallback.follow_client)


if __name__ == "__main__":
    unittest.main()
