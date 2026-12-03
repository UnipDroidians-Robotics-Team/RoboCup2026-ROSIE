"""No-response Action regression tests (no ROS 2 server or hardware)."""

import importlib.util
import os
import sys
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class FakeGoal:
    pass


class TestManipulationSilenceWatchdog(unittest.TestCase):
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
        self.clients = [Mock() for _ in range(4)]
        for client in self.clients:
            client.wait_for_server.return_value = True
        self._client_by_endpoint = dict(zip((
            "/rosie/manipulation/place_object",
            "/rosie/manipulation/pick_object",
            "/rosie/manipulation/pick_and_place",
            "/rosie/manipulation/pick_and_place_many",
        ), self.clients))
        action_module.ActionClient.side_effect = (
            lambda node, action_type, endpoint: self._client_by_endpoint[endpoint]
        )
        modules = patch.dict(sys.modules, {
            "rclpy": ModuleType("rclpy"),
            "rclpy.action": action_module,
            "action_msgs": ModuleType("action_msgs"),
            "action_msgs.msg": status_module,
            "rosie_manipulation_interfaces": ModuleType("rosie_manipulation_interfaces"),
            "rosie_manipulation_interfaces.action": actions_module,
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.env = patch.dict(os.environ, {"ROSIE_MANIPULATION_SILENCE_TIMEOUT_SECONDS": "180"})
        self.env.start()
        self.addCleanup(self.env.stop)
        path = (Path(__file__).resolve().parents[1] / "rosie_interaction"
                / "manipulation_request.py")
        spec = importlib.util.spec_from_file_location("watchdog_test_local", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.module = module
        self.node = Mock()
        self.say = Mock()
        self.requester = module.ManipulationRequester(self.node, self.say)

    def start(self, index):
        future = Future()
        client_index = (1, 0, 2, 3)[index]
        self.clients[client_index].send_goal_async.return_value = future
        if index == 0:
            ok = self.requester.send_pick_request("bottle")
        elif index == 1:
            ok = self.requester.send_place_request("table")
        elif index == 2:
            ok = self.requester.send_pick_and_place_request("bottle", "table")
        else:
            ok = self.requester.send_pick_and_place_many_request("bottle", "table", 2)
        self.assertTrue(ok)
        return future

    def accept(self, future):
        handle = Mock()
        handle.accepted = True
        result_future = Future()
        handle.get_result_async.return_value = result_future
        future.set_result(handle)
        return handle, result_future

    def test_watchdog_timer_created_once(self):
        self.node.create_timer.assert_called_once()
        self.assertEqual(self.node.create_timer.call_args.args[0], 1.0)

    def test_finite_timeout_validation(self):
        with patch.dict(os.environ, {"ROSIE_MANIPULATION_SILENCE_TIMEOUT_SECONDS": "NaN"}):
            requester = self.module.ManipulationRequester(Mock(), Mock())
        self.assertEqual(requester._silence_timeout, 180.0)

    def test_pending_ack_timeout_defers_cancel_and_stays_busy(self):
        future = self.start(0)
        self.requester._last_progress["PickObject"] -= 181
        self.requester._check_manipulation_silence()
        self.assertTrue(self.requester.is_active())
        self.assertTrue(self.requester.pick_cancel_requested)
        self.assertEqual(self.say.call_count, 1)
        self.assertFalse(self.requester.send_place_request("table"))
        self.requester._check_manipulation_silence()
        self.assertEqual(self.say.call_count, 1)
        handle, _ = self.accept(future)
        handle.cancel_goal_async.assert_called_once()
        self.assertTrue(self.requester.is_active())

    def test_feedback_refreshes_deadline(self):
        future = self.start(0)
        handle, _ = self.accept(future)
        self.requester._last_progress["PickObject"] -= 181
        self.requester.handle_pick_feedback(SimpleNamespace(feedback=SimpleNamespace(
            stage="lifting", object_name="bottle")))
        self.requester._check_manipulation_silence()
        handle.cancel_goal_async.assert_not_called()
        self.assertEqual(self.say.call_count, 1)  # original start announcement only

    def test_four_accepted_goals_stall_and_recover_on_terminal_result(self):
        for index, kind in enumerate(("PickObject", "PlaceObject", "PickAndPlace", "PickAndPlaceMany")):
            with self.subTest(kind=kind):
                # The current requester is deliberately kept busy until its
                # terminal Result; start a fresh one per test subcase.
                self.node = Mock()
                self.say = Mock()
                self.requester = self.module.ManipulationRequester(self.node, self.say)
                future = self.start(index)
                handle, result_future = self.accept(future)
                self.requester._last_progress[kind] -= 181
                self.requester._check_manipulation_silence()
                self.assertTrue(self.requester.is_active())
                self.assertEqual(self.say.call_count >= 1, True)
                self.assertFalse(self.requester.send_pick_request("orange"))
                handle.cancel_goal_async.assert_called_once()
                self.requester._check_manipulation_silence()
                handle.cancel_goal_async.assert_called_once()
                result = SimpleNamespace(
                    success=False, error_code="canceled", message="stopped",
                    holding="", object_name="bottle", object_id=1,
                    failed_phase="pick", delivered=0,
                )
                result_future.set_result(SimpleNamespace(status=5, result=result))
                self.assertFalse(self.requester.is_active())
                self.assertNotIn(kind, self.requester._last_progress)
                self.assertNotIn(kind, self.requester._uncertain_goals)
                # ROS client is ready to receive a fresh Goal after confirmed end.
                fresh = Future()
                self.clients[1].send_goal_async.return_value = fresh
                self.assertTrue(self.requester.send_pick_request("orange"))
                self.assertTrue(self.requester.is_active())

    def test_never_arriving_result_stays_locked_even_after_more_time(self):
        future = self.start(3)
        handle, _ = self.accept(future)
        self.requester._last_progress["PickAndPlaceMany"] -= 1000
        for _ in range(3):
            self.requester._check_manipulation_silence()
        self.assertTrue(self.requester.is_active())
        self.assertFalse(self.requester.send_place_request("table"))
        self.assertEqual(self.say.call_count, 2)  # intent + single alert
        handle.cancel_goal_async.assert_called_once()

    def test_failed_cancel_does_not_erase_uncertain_latch(self):
        future = self.start(0)
        handle, _ = self.accept(future)
        handle.cancel_goal_async.side_effect = RuntimeError("cancel channel lost")
        self.requester._last_progress["PickObject"] -= 181
        self.requester._check_manipulation_silence()
        self.assertTrue(self.requester.is_active())
        self.assertIn("PickObject", self.requester._uncertain_goals)
        self.assertFalse(self.requester.send_place_request("table"))
        self.assertEqual(self.say.call_count, 2)  # original start + warning

    def test_disable_watchdog_explicitly(self):
        self.requester._silence_timeout = 0
        future = self.start(0)
        handle, _ = self.accept(future)
        self.requester._last_progress["PickObject"] -= 1000
        self.requester._check_manipulation_silence()
        handle.cancel_goal_async.assert_not_called()
        self.assertNotIn("PickObject", self.requester._uncertain_goals)

    def test_feedback_after_stall_does_not_unlatch(self):
        future = self.start(3)
        handle, _ = self.accept(future)
        self.requester._last_progress["PickAndPlaceMany"] -= 181
        self.requester._check_manipulation_silence()
        self.requester.handle_many_feedback(SimpleNamespace(
            feedback=SimpleNamespace(phase="pick", index=1, delivered=0)))
        self.assertIn("PickAndPlaceMany", self.requester._uncertain_goals)
        self.assertTrue(self.requester.is_active())
        handle.cancel_goal_async.assert_called_once()


if __name__ == "__main__":
    unittest.main()
