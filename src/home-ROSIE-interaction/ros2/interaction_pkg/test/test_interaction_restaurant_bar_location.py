"""Restaurant must save the starting bar pose before approaching a guest."""

import math
import unittest
from types import SimpleNamespace as Box
from unittest.mock import Mock

from rosie_interaction.restaurant_bar_location import RestaurantBarLocation
from rosie_interaction.restaurant_executor import RestaurantExecutor


class Future:
    def __init__(self):
        self.callback = None
        self.reply = None

    def add_done_callback(self, callback):
        self.callback = callback

    def result(self):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def finish(self, success=True):
        self.reply = Box(success=success)
        self.callback(self)


class Vision:
    def __init__(self):
        self.requests = 0
        self.feedback = None
        self.finished = None

    def send_approach_request(self, on_feedback=None, on_finished=None):
        self.requests += 1
        self.feedback = on_feedback
        self.finished = on_finished
        return True

    def is_active(self):
        return self.requests != 0

    def cancel_approach(self):
        return True


class Registrar:
    def __init__(self):
        self.callback = None
        self.pending = False
        self.clear_calls = 0
        self.accept = True
        self.names = []

    def register(self, name, callback):
        self.names.append(name)
        if not self.accept:
            return False
        self.callback = callback
        self.pending = True
        return True

    def clear(self):
        self.clear_calls += 1
        self.pending = False
        self.callback = None

    def finish(self, success=True):
        callback = self.callback
        self.pending = False
        if callback:
            callback(success)


class TestRestaurantBarExecutor(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.vision = Vision()
        self.registrar = Registrar()
        self.finished = Mock()
        self.say = Mock()
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.finished,
            clock=lambda: self.now, bar_registrar=self.registrar
        )

    def test_approach_waits_for_bar_service_success(self):
        self.assertTrue(self.executor.start("bar"))
        self.assertEqual(self.registrar.names, ["bar"])
        self.assertEqual(self.executor.procedure.state, "registering_bar")
        self.assertEqual(self.vision.requests, 0)
        self.registrar.finish(True)
        self.assertEqual(self.vision.requests, 1)
        self.assertEqual(self.executor.procedure.state, "waiting_for_customer")
        self.finished.assert_not_called()

    def test_bar_service_failure_prevents_approach(self):
        self.assertTrue(self.executor.start("bar"))
        self.registrar.finish(False)
        self.assertEqual(self.vision.requests, 0)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_bar_service_not_ready_prevents_approach(self):
        self.registrar.accept = False
        self.assertFalse(self.executor.start("bar"))
        self.assertEqual(self.vision.requests, 0)
        self.finished.assert_called_once_with("failed")

    def test_cancel_during_bar_registration_ignores_late_reply(self):
        self.executor.start("bar")
        callback = self.registrar.callback
        self.assertTrue(self.executor.request_cancel())
        self.assertEqual(self.vision.requests, 0)
        self.assertFalse(self.executor.active)
        self.finished.assert_called_once_with("cancelled")
        callback(True)
        self.assertEqual(self.vision.requests, 0)

    def test_timeout_during_bar_registration_does_not_move(self):
        self.executor.start("bar")
        self.now = 1101.
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, "failed")
        self.assertEqual(self.vision.requests, 0)
        self.assertEqual(self.registrar.clear_calls, 1)
        self.finished.assert_called_once_with("failed")

    def test_result_after_bar_saved_can_reach_customer(self):
        self.executor.start("bar")
        self.registrar.finish(True)
        self.vision.finished(True, 5, False)
        self.assertEqual(self.executor.procedure.state, "ready_to_register_table")
        self.assertEqual(self.executor.procedure.bar_location, "bar")

    def test_second_trial_resets_and_registers_again(self):
        self.executor.start("bar")
        self.registrar.finish(False)
        self.assertTrue(self.executor.start("bar"))
        self.assertEqual(self.registrar.names, ["bar", "bar"])


class TestRestaurantBarTF(unittest.TestCase):
    def setUp(self):
        self.future = Future()
        self.client = Mock()
        self.client.service_is_ready.return_value = True
        self.client.call_async.return_value = self.future
        self.tf = Mock()
        self.tf.lookup_transform.return_value = Box(
            header=Box(stamp=Box(sec=100, nanosec=0)),
            transform=Box(
                translation=Box(x=1.2, y=-0.6),
                rotation=Box(x=0., y=0., z=math.sin(math.pi/4),
                             w=math.cos(math.pi/4))
            )
        )
        self.now = 101.
        self.registrar = RestaurantBarLocation(
            self.client, self.tf, Box, lambda: "latest",
            clock=lambda: self.now
        )
        self.callback = Mock()

    def test_registers_actual_current_pose_and_waits_for_reply(self):
        self.assertTrue(self.registrar.register("bar", self.callback))
        self.tf.lookup_transform.assert_called_once_with("map", "base_link", "latest")
        request = self.client.call_async.call_args.args[0]
        self.assertEqual((request.name, request.source), ("bar", "manual"))
        self.assertEqual((request.x, request.y), (1.2, -0.6))
        self.assertAlmostEqual(request.yaw, math.pi/2)
        self.assertEqual(request.aliases, [])
        self.assertTrue(request.overwrite)
        self.callback.assert_not_called()
        self.future.finish(True)
        self.callback.assert_called_once_with(True)

    def test_service_failure_is_reported(self):
        self.registrar.register("bar", self.callback)
        self.future.finish(False)
        self.callback.assert_called_once_with(False)

    def test_service_exception_is_reported(self):
        self.registrar.register("bar", self.callback)
        self.future.reply = RuntimeError("offline")
        self.future.callback(self.future)
        self.callback.assert_called_once_with(False)

    def test_must_have_ready_service(self):
        self.client.service_is_ready.return_value = False
        self.assertFalse(self.registrar.register("bar", self.callback))
        self.client.call_async.assert_not_called()

    def test_refuses_stale_tf(self):
        self.now = 104.
        self.assertFalse(self.registrar.register("bar", self.callback))
        self.client.call_async.assert_not_called()

    def test_refuses_future_tf(self):
        self.now = 99.
        self.assertFalse(self.registrar.register("bar", self.callback))

    def test_refuses_unormalized_quaternion(self):
        self.tf.lookup_transform.return_value.transform.rotation.w = 4.
        self.assertFalse(self.registrar.register("bar", self.callback))

    def test_refuses_invalid_tf_coordinates(self):
        self.tf.lookup_transform.return_value.transform.translation.x = float("nan")
        self.assertFalse(self.registrar.register("bar", self.callback))

    def test_cancelled_reply_is_ignored(self):
        self.registrar.register("bar", self.callback)
        self.registrar.clear()
        self.future.finish(True)
        self.callback.assert_not_called()
        self.assertFalse(self.registrar.pending)

    def test_does_not_register_twice_while_pending(self):
        self.registrar.register("bar", self.callback)
        self.assertFalse(self.registrar.register("bar", self.callback))
        self.assertEqual(self.client.call_async.call_count, 1)

    def test_invalid_name_does_not_register(self):
        for name in ("", " ", None, 2):
            with self.subTest(name=name):
                self.assertFalse(self.registrar.register(name, self.callback))
        self.client.call_async.assert_not_called()


if __name__ == "__main__":
    unittest.main()
