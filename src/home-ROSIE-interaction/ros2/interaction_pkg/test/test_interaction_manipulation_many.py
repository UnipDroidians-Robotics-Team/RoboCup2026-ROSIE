"""Unit tests for PickAndPlaceMany without a real ROS 2 server."""

import importlib.util
import sys
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao


class FakeGoal:
    pass


class TestManipulationMany(unittest.TestCase):

    def setUp(self):
        action_module = ModuleType("rclpy.action")
        action_module.ActionClient = Mock()
        status_module = ModuleType("action_msgs.msg")
        status_module.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6
        )
        actions_module = ModuleType("rosie_manipulation_interfaces.action")
        for name in ("PickObject", "PlaceObject", "PickAndPlace", "PickAndPlaceMany"):
            setattr(actions_module, name, SimpleNamespace(Goal=FakeGoal))

        self.place_client = Mock()
        self.pick_client = Mock()
        self.pick_place_client = Mock()
        self.client = Mock()
        for client in (self.place_client, self.pick_client, self.pick_place_client, self.client):
            client.wait_for_server.return_value = True
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        action_module.ActionClient.side_effect = [
            self.place_client, self.pick_client, self.pick_place_client, self.client
        ]

        self.module_patch = patch.dict(sys.modules, {
            "rclpy": ModuleType("rclpy"),
            "rclpy.action": action_module,
            "action_msgs": ModuleType("action_msgs"),
            "action_msgs.msg": status_module,
            "rosie_manipulation_interfaces": ModuleType("rosie_manipulation_interfaces"),
            "rosie_manipulation_interfaces.action": actions_module,
        })
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)

        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "manipulation_request.py"
        spec = importlib.util.spec_from_file_location("many_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        self.module = module
        self.node = Mock()
        self.say = Mock()
        self.requester = module.ManipulationRequester(self.node, self.say)

    def send(self, name="bottle", target="shelf", count=5, **kwargs):
        return self.requester.send_pick_and_place_many_request(name, target, count, **kwargs)

    def accept(self, accepted=True):
        handle = Mock()
        handle.accepted = accepted
        self.result_future = Future()
        handle.get_result_async.return_value = self.result_future
        self.goal_future.set_result(handle)
        return handle

    def finish(self, *, delivered=5, status=4, success=True, code="", holding=""):
        self.result_future.set_result(SimpleNamespace(
            status=status,
            result=SimpleNamespace(
                success=success, error_code=code, message="feito",
                delivered=delivered, delivered_names=["bottle"] * delivered,
                delivered_ids=list(range(delivered)), failed_names=[],
                failed_errors=[], holding=holding,
            )
        ))

    def test_documented_endpoint_and_type(self):
        calls = self.module.ActionClient.call_args_list
        self.assertEqual(calls[3].args[2], "/rosie/manipulation/pick_and_place_many")
        self.assertIs(calls[3].args[1], self.module.PickAndPlaceMany)

    def test_goal_fields(self):
        self.assertTrue(self.send(" bottle ", " shelf ", 5))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.object_names, ["bottle"])
        self.assertEqual(goal.object_counts, [])
        self.assertEqual(goal.count, 5)
        self.assertEqual(goal.target, "shelf")
        self.assertEqual(goal.side, "")
        self.assertEqual(goal.level, "")
        self.assertEqual(goal.time_limit, 0.0)
        self.assertIs(goal.allow_base_motion, True)
        self.say.assert_not_called()

    def test_multiple_classes_and_shelf_details(self):
        self.assertTrue(self.send(
            "", "shelf", 5, side="left", level="bottom", time_limit=100,
            object_names=[" bottle ", "orange"], object_counts=[3, 2]
        ))
        goal = self.client.send_goal_async.call_args.args[0]
        self.assertEqual(goal.object_names, ["bottle", "orange"])
        self.assertEqual(goal.object_counts, [3, 2])
        self.assertEqual(goal.side, "left")
        self.assertEqual(goal.level, "bottom")
        self.assertEqual(goal.time_limit, 100.0)

    def test_any_count_for_named_class(self):
        self.assertTrue(self.send("bottle", "table", 0))
        self.assertEqual(self.client.send_goal_async.call_args.args[0].count, 0)

    def test_unspecified_move_everything_is_rejected(self):
        self.assertFalse(self.send("", "table", 0))
        self.client.send_goal_async.assert_not_called()

    def test_count_without_class_is_allowed(self):
        self.assertTrue(self.send("", "table", 5))
        self.assertEqual(self.client.send_goal_async.call_args.args[0].object_names, [])

    def test_invalid_count_rejected(self):
        for count in (-1, True, False, 1.0, "5", None):
            with self.subTest(count=count):
                self.assertFalse(self.send("bottle", "table", count))

    def test_invalid_target_rejected(self):
        for target in (None, 5, "same", "bottom", "nowhere"):
            with self.subTest(target=target):
                self.assertFalse(self.send("bottle", target))

    def test_invalid_side_and_level_rejected(self):
        for kwargs in ({"side": "behind"}, {"level": "high"}, {"side": 8}, {"level": None}):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.send(**kwargs))

    def test_invalid_class_lists_rejected(self):
        for kwargs in (
            {"object_names": "bottle"}, {"object_names": ["bottle", ""]},
            {"object_counts": [True]}, {"object_counts": [0]},
            {"object_names": ["bottle", "orange"], "object_counts": [2]},
            {"object_names": None, "object_counts": [3, 2]},
        ):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.send(**kwargs))

    def test_invalid_timeout_rejected(self):
        for value in (-1, True, "10", None):
            with self.subTest(value=value):
                self.assertFalse(self.send(time_limit=value))

    def test_service_unavailable(self):
        self.client.wait_for_server.return_value = False
        self.assertFalse(self.send())
        self.client.send_goal_async.assert_not_called()

    def test_missing_many_interface_does_not_disable_pick(self):
        self.requester.many_client = None
        self.assertFalse(self.send())
        self.assertTrue(self.requester.send_pick_request("bottle"))

    def test_duplicate_while_goal_pending(self):
        self.assertTrue(self.send())
        self.assertFalse(self.send())
        self.client.send_goal_async.assert_called_once()

    def test_duplicate_while_goal_active(self):
        self.send()
        self.accept()
        self.assertFalse(self.send())

    def test_pick_blocked_while_many_pending(self):
        self.send()
        self.assertFalse(self.requester.send_pick_request("apple"))

    def test_place_blocked_while_many_active(self):
        self.send()
        self.accept()
        self.assertFalse(self.requester.send_place_request("table"))

    def test_pick_and_place_blocked_while_many_pending(self):
        self.send()
        self.assertFalse(self.requester.send_pick_and_place_request("apple"))

    def test_many_blocked_while_pick_pending(self):
        self.requester.send_pick_request("apple")
        self.assertFalse(self.send())

    def test_many_blocked_while_place_pending(self):
        self.requester.send_place_request("table")
        self.assertFalse(self.send())

    def test_many_blocked_while_pick_and_place_pending(self):
        self.requester.send_pick_and_place_request("apple", "table")
        self.assertFalse(self.send())

    def test_goal_rejected_no_success_speech(self):
        self.send()
        self.accept(accepted=False)
        self.say.assert_called_once_with("Sorry, I couldn't start moving the objects.")

    def test_response_exception_clears_state(self):
        self.send()
        self.goal_future.set_exception(RuntimeError("unavailable"))
        self.assertTrue(self.requester.is_active())
        self.assertIn("can't confirm", self.say.call_args.args[0])

    def test_send_exception_clears_state(self):
        self.client.send_goal_async.side_effect = RuntimeError("offline")
        self.assertFalse(self.send())
        self.assertFalse(self.requester.many_pending)

    def test_start_speech_after_goal_accepted(self):
        self.send()
        self.say.assert_not_called()
        self.accept()
        self.say.assert_called_once_with("I'll move 5 objects to the shelf.")

    def test_all_named_class_start_speech(self):
        self.send("bottle", "table", 0)
        self.accept()
        self.say.assert_called_once_with("I'll move the selected objects to the table.")

    def test_feedback_is_not_spoken(self):
        self.send()
        self.accept()
        self.say.reset_mock()
        self.requester.handle_many_feedback(SimpleNamespace(feedback=SimpleNamespace(
            phase="pick", index=2, delivered=1,
        )))
        self.say.assert_not_called()

    def test_success_speech_after_result_only(self):
        self.send()
        self.accept()
        self.finish()
        self.assertEqual([c.args[0] for c in self.say.call_args_list], [
            "I'll move 5 objects to the shelf.",
            "I've moved 5 objects to the shelf.",
        ])

    def test_partial_delivery_not_called_full_success(self):
        self.send()
        self.accept()
        self.finish(delivered=3, success=False, code="incomplete")
        self.say.assert_called_with("I moved 3 of the 5 requested objects.")

    def test_result_success_flag_with_partial_is_not_full_success(self):
        self.send()
        self.accept()
        self.finish(delivered=2, success=True)
        self.say.assert_called_with("I moved 2 of the 5 requested objects.")

    def test_aborted_goal_not_full_success(self):
        self.send()
        self.accept()
        self.finish(status=6, success=True)
        self.say.assert_called_with("I moved 5 objects, but the task reported an error.")

    def test_zero_delivered_is_failure(self):
        self.send()
        self.accept()
        self.finish(delivered=0)
        self.say.assert_called_with("Sorry, I couldn't move the objects.")

    def test_holding_remaining_is_not_success(self):
        self.send()
        self.accept()
        self.finish(holding="bottle")
        self.say.assert_called_with("I couldn't finish. I'm still holding an object.")
        self.assertEqual(self.requester.held_object_name, "bottle")

    def test_cancellation_after_accept(self):
        self.send()
        handle = self.accept()
        self.assertTrue(self.requester.cancel_many())
        handle.cancel_goal_async.assert_called_once()
        self.finish(delivered=2, status=5, success=False, code="canceled")
        self.say.assert_called_with("I've stopped moving objects. I moved 2 objects.")

    def test_cancel_requested_before_goal_accepted(self):
        self.send()
        self.assertTrue(self.requester.cancel_many())
        handle = self.accept()
        handle.cancel_goal_async.assert_called_once()
        self.say.assert_not_called()

    def test_cannot_cancel_when_inactive(self):
        self.assertFalse(self.requester.cancel_many())

    def test_result_error_keeps_unknown_action_locked(self):
        self.send()
        handle = self.accept()
        self.result_future.set_exception(RuntimeError("bad result"))
        self.assertTrue(self.requester.is_active())
        self.say.assert_called_with("I can't confirm the manipulation state. I'm attempting to stop it. Please verify before continuing.")
        handle.cancel_goal_async.assert_called_once()

    def test_dispatcher_routes_operation(self):
        requester = Mock()
        requester.send_pick_and_place_many_request.return_value = True
        guide = {"intent": "manipulate_object", "operation": "pick_and_place_many",
                 "object_name": "bottle", "target": "shelf", "count": 5}
        self.assertIsNone(executar_guide(guide, manipulation_requester=requester))
        requester.send_pick_and_place_many_request.assert_called_once_with("bottle", "shelf", 5)

    def test_dispatcher_unavailable(self):
        guide = {"intent": "manipulate_object", "operation": "pick_and_place_many",
                 "object_name": "bottle", "target": "shelf", "count": 5}
        self.assertIn("unavailable", executar_guide(guide))

    def test_pipeline_routes_operation(self):
        requester = Mock()
        requester.send_pick_and_place_many_request.return_value = True
        message = {"intent": "manipulate_object", "data": {
            "operation": "pick_and_place_many", "object_name": " bottle ",
            "target": "shelf", "count": 5,
        }}
        self.assertIsNone(processar_interacao(message, manipulation_requester=requester))
        requester.send_pick_and_place_many_request.assert_called_once_with("bottle", "shelf", 5)

    def test_cancel_current_routes_to_many(self):
        requester = Mock()
        requester.cancel_pick.return_value = False
        requester.cancel_place.return_value = False
        requester.cancel_pick_and_place.return_value = False
        requester.cancel_many.return_value = True
        guide = {"intent": "control_task", "operation": "cancel_current"}
        self.assertIsNone(executar_guide(guide, manipulation_requester=requester))
        requester.cancel_many.assert_called_once()

    def test_many_completion_callback_runs_after_requester_is_idle(self):
        seen = []
        def done(outcome, result):
            seen.append((outcome, result.delivered, self.requester.is_active()))
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(delivered=2, success=False, code="incomplete")
        self.assertEqual(seen, [("failed", 2, False)])

    def test_terminal_succeeded_with_incomplete_domain_result_is_failed(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=4, delivered=1, success=False, code="incomplete")
        done.assert_called_once()
        self.assertEqual(done.call_args.args[0], "failed")
        self.assertFalse(self.requester.is_active())
        self.say.assert_called_with("I moved 1 of the 5 requested objects.")

    def test_terminal_succeeded_with_partial_count_even_when_flag_true_is_failed(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=4, delivered=2, success=True)
        self.assertEqual(done.call_args.args[0], "failed")
        self.assertFalse(self.requester.is_active())

    def test_terminal_succeeded_with_zero_delivered_is_failed(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=4, delivered=0, success=True)
        self.assertEqual(done.call_args.args[0], "failed")
        self.assertFalse(self.requester.is_active())

    def test_terminal_succeeded_with_object_still_held_is_failed(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=4, delivered=5, success=True, holding="bottle")
        self.assertEqual(done.call_args.args[0], "failed")
        self.assertFalse(self.requester.is_active())
        self.say.assert_called_with("I couldn't finish. I'm still holding an object.")

    def test_terminal_succeeded_with_nonempty_error_code_is_failed(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=4, delivered=5, success=True, code="incomplete")
        self.assertEqual(done.call_args.args[0], "failed")
        self.assertFalse(self.requester.is_active())

    def test_full_terminal_success_reports_succeeded(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=4, delivered=5, success=True, code="")
        self.assertEqual(done.call_args.args[0], "succeeded")
        self.assertFalse(self.requester.is_active())
        self.say.assert_called_with("I've moved 5 objects to the shelf.")

    def test_zero_limit_success_can_deliver_fewer_without_false_failure(self):
        done = Mock()
        self.assertTrue(self.send("bottle", "table", 0, on_finished=done))
        self.accept()
        self.finish(status=4, delivered=2, success=True, code="")
        self.assertEqual(done.call_args.args[0], "succeeded")
        self.assertFalse(self.requester.is_active())

    def test_terminal_cancellation_takes_precedence_over_delivery_count(self):
        done = Mock()
        self.assertTrue(self.send(on_finished=done))
        self.accept()
        self.finish(status=5, delivered=5, success=True, code="canceled")
        self.assertEqual(done.call_args.args[0], "cancelled")
        self.assertFalse(self.requester.is_active())

    def test_many_result_aborted_reports_failure_to_procedure(self):
        done = Mock()
        self.send(on_finished=done)
        self.accept()
        self.finish(delivered=1, status=6, success=False, code="incomplete")
        self.assertEqual(done.call_args.args[0], "failed")
        self.assertEqual(done.call_args.args[1].delivered, 1)

    def test_many_result_cancelled_reports_cancel_to_procedure(self):
        done = Mock()
        self.send(on_finished=done)
        self.accept()
        self.finish(delivered=0, status=5, success=False, code="canceled")
        self.assertEqual(done.call_args.args[0], "cancelled")

    def test_many_callback_goal_rejected_releases_lock(self):
        done = Mock()
        self.send(on_finished=done)
        self.accept(accepted=False)
        done.assert_called_once_with("rejected", None)
        self.assertFalse(self.requester.is_active())

    def test_many_callback_response_exception_keeps_lock(self):
        done = Mock()
        self.send(on_finished=done)
        self.goal_future.set_exception(RuntimeError("rejection"))
        done.assert_not_called()
        self.assertTrue(self.requester.is_active())

    def test_many_callback_result_exception_keeps_unknown_action_locked(self):
        done = Mock()
        self.send(on_finished=done)
        handle = self.accept()
        self.result_future.set_exception(RuntimeError("bad result"))
        done.assert_not_called()
        self.assertTrue(self.requester.is_active())
        handle.cancel_goal_async.assert_called_once()

    def test_many_feedback_callback_is_passed_through_unchanged(self):
        feedback_handler = Mock()
        self.send(on_feedback=feedback_handler)
        self.accept()
        message = SimpleNamespace(phase="pick", stage="grasping", index=1,
                                  delivered=0, object_name="bottle")
        self.requester.handle_many_feedback(SimpleNamespace(feedback=message))
        feedback_handler.assert_called_once_with(message)
        self.say.assert_called_once_with("I'll move 5 objects to the shelf.")

    def test_many_feedback_callback_error_does_not_crash_action(self):
        feedback_handler = Mock(side_effect=RuntimeError("report failed"))
        self.send(on_feedback=feedback_handler)
        self.accept()
        self.requester.handle_many_feedback(SimpleNamespace(feedback=SimpleNamespace(
            phase="pick", index=1, delivered=0)))
        self.assertTrue(self.requester.is_active())

    def test_callback_not_reused_by_subsequent_action(self):
        done = Mock()
        self.send(on_finished=done)
        self.accept()
        self.finish()
        self.assertEqual(done.call_count, 1)
        self.goal_future = Future()
        self.client.send_goal_async.return_value = self.goal_future
        self.send()
        self.accept()
        self.finish()
        self.assertEqual(done.call_count, 1)



if __name__ == "__main__":
    unittest.main()
