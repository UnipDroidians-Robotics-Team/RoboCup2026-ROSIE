"""Restaurant table locations must be persisted before order collection."""

import math
import unittest
from types import SimpleNamespace as Box
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_bar_location import RestaurantBarLocation


class FakeRegistrar:
    def __init__(self):
        self.names = []
        self.callbacks = []
        self.pending = False
        self.accept = True
        self.clears = 0

    def register(self, name, callback):
        self.names.append(name)
        if self.pending or not self.accept:
            return False
        self.pending = True
        self.callbacks.append(callback)
        return True

    def clear(self):
        self.pending = False
        self.clears += 1

    def finish(self, success=True):
        callback = self.callbacks[-1]
        self.pending = False
        callback(success)


class FakeVision:
    def __init__(self):
        self.active = False
        self.requests = 0
        self.feedback = None
        self.finished = None
        self.cancels = 0

    def send_approach_request(self, on_feedback, on_finished):
        self.active = True
        self.requests += 1
        self.feedback = on_feedback
        self.finished = on_finished
        return True

    def is_active(self):
        return self.active

    def cancel_approach(self):
        self.cancels += 1
        return True

    def arrive(self, selected_id=3, success=True):
        self.active = False
        self.finished(success, selected_id, False)


class TestRestaurantTableStage3(unittest.TestCase):
    def setUp(self):
        self.vision = FakeVision()
        self.registrar = FakeRegistrar()
        self.say = Mock()
        self.finished = Mock()
        self.perceptions = []
        self.now = 10.0
        self.executor = RestaurantExecutor(
            self.vision, self.say, self.finished,
            on_perception=self.perceptions.append,
            clock=lambda: self.now,
            bar_registrar=self.registrar,
            table_registrar=self.registrar,
            table_prefix="restaurant_table",
        )

    def get_to_customer(self, selected_id=3):
        self.assertTrue(self.executor.start("bar"))
        self.assertEqual(self.registrar.names, ["bar"])
        self.registrar.finish(True)
        self.assertEqual(self.vision.requests, 1)
        self.vision.arrive(selected_id)

    def test_approach_result_requests_table_and_waits(self):
        self.get_to_customer()
        self.assertEqual(self.registrar.names, ["bar", "restaurant_table_1"])
        self.assertEqual(self.executor.procedure.state, "registering_table")
        self.assertEqual(self.executor.procedure.customer["table_location"], "")
        self.assertTrue(self.executor.active)
        self.finished.assert_not_called()
        self.assertNotIn("I'm ready to take your order.",
                         " ".join(str(c.args[0]) for c in self.say.call_args_list))

    def test_table_result_confirms_destination_and_unlocks_next_step(self):
        self.get_to_customer(8)
        self.registrar.finish(True)
        self.assertEqual(self.executor.procedure.state, "ready_to_listen")
        self.assertEqual(self.executor.procedure.customer["id"], "track:8")
        self.assertEqual(self.executor.procedure.customer["table_location"],
                         "restaurant_table_1")
        self.say.assert_any_call(
            "I've saved your table, but the Restaurant menu is not configured yet."
        )
        self.assertTrue(any("track:8" in msg and "restaurant_table_1" in msg
                            for msg in self.perceptions))
        self.finished.assert_not_called()
        self.assertTrue(self.executor.active)

    def test_table_service_failure_is_terminal_and_does_not_ask_order(self):
        self.get_to_customer()
        self.registrar.finish(False)
        self.assertFalse(self.executor.active)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.assertEqual(self.executor.procedure.customer["table_location"], "")
        self.finished.assert_called_once_with("failed")
        self.assertNotIn("I've saved your table", " ".join(
            str(c.args[0]) for c in self.say.call_args_list))

    def test_table_service_unavailable_fails_closed(self):
        self.assertTrue(self.executor.start("bar"))
        self.registrar.finish(True)
        self.registrar.accept = False
        self.vision.arrive(8)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_cancel_while_saving_table_clears_pending_without_robot_action(self):
        self.get_to_customer()
        callback = self.registrar.callbacks[-1]
        self.assertTrue(self.executor.request_cancel())
        self.assertFalse(self.executor.active)
        self.assertEqual(self.executor.procedure.state, "cancelled")
        self.assertGreater(self.registrar.clears, 0)
        self.assertEqual(self.vision.cancels, 0)
        self.finished.assert_called_once_with("cancelled")
        callback(True)
        self.finished.assert_called_once_with("cancelled")

    def test_timeout_during_table_save_ignores_late_response(self):
        self.get_to_customer()
        callback = self.registrar.callbacks[-1]
        self.now = 911.0
        self.executor.update()
        self.assertFalse(self.executor.active)
        self.assertEqual(self.executor.procedure.state, "failed")
        callback(True)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_bad_table_prefix_does_not_call_service(self):
        self.executor.table_prefix = "bad prefix"
        self.assertTrue(self.executor.start("bar"))
        self.registrar.finish(True)
        self.vision.arrive(2)
        self.assertEqual(self.registrar.names, ["bar"])
        self.assertEqual(self.executor.procedure.state, "failed")

    def test_table_name_is_unique_for_each_customer(self):
        self.get_to_customer()
        self.registrar.finish(True)
        first = self.executor.procedure.customer
        # Simulate completed first delivery through the state machine.
        first["status"] = "served"
        self.executor.procedure.orders.append(first)
        self.executor.procedure.customer = None
        self.executor.procedure.state = "waiting_for_customer"
        self.vision.send_approach_request(
            on_feedback=self.executor._customer_detected,
            on_finished=self.executor._approach_finished,
        )
        self.vision.arrive(4)
        self.assertEqual(self.registrar.names[-1], "restaurant_table_2")

    def test_second_attempt_after_failed_table_has_clean_state(self):
        self.get_to_customer()
        self.registrar.finish(False)
        self.assertTrue(self.executor.start("bar"))
        self.assertEqual(self.executor.procedure.state, "registering_bar")
        self.assertEqual(self.executor.pending_table_name, "")

    def test_service_is_sequential_bar_then_table_not_concurrent(self):
        self.assertTrue(self.executor.start("bar"))
        self.assertTrue(self.registrar.pending)
        self.assertEqual(self.registrar.names, ["bar"])
        self.registrar.finish(True)
        self.assertFalse(self.registrar.pending)
        self.vision.arrive(10)
        self.assertTrue(self.registrar.pending)
        self.assertEqual(self.registrar.names, ["bar", "restaurant_table_1"])
        self.registrar.finish(True)
        self.assertFalse(self.registrar.pending)

    def test_no_second_trial_while_table_is_pending(self):
        self.get_to_customer()
        self.assertFalse(self.executor.start("bar"))
        self.assertEqual(self.vision.requests, 1)

    def test_cancel_after_successful_table_save(self):
        self.get_to_customer()
        self.registrar.finish(True)
        self.assertTrue(self.executor.request_cancel())
        self.assertEqual(self.executor.procedure.state, "cancelled")
        self.finished.assert_called_once_with("cancelled")

    def test_no_table_registrar_keeps_legacy_guard_and_does_not_fake_success(self):
        legacy = RestaurantExecutor(self.vision, self.say, self.finished,
                                    bar_registrar=self.registrar)
        self.assertTrue(legacy.start("bar"))
        self.registrar.finish(True)
        self.vision.arrive(1)
        self.assertEqual(legacy.procedure.state, "ready_to_register_table")
        self.assertEqual(legacy.procedure.customer["table_location"], "")


class TestRestaurantTableUsesFreshMapPose(unittest.TestCase):
    def test_each_saved_location_uses_a_new_pose_lookup(self):
        client = Mock()
        client.service_is_ready.return_value = True
        pending = []

        class Future:
            callback = None

            def add_done_callback(self, fn):
                self.callback = fn

            def result(self):
                return Box(success=True)

            def finish(self):
                self.callback(self)

        def send(request):
            future = Future()
            pending.append((request, future))
            return future

        client.call_async.side_effect = send
        translation = Box(x=1., y=2.)
        transform = Box(
            header=Box(stamp=Box(sec=10, nanosec=0)),
            transform=Box(translation=translation,
                          rotation=Box(x=0., y=0., z=0., w=1.))
        )
        tf = Mock()
        tf.lookup_transform.return_value = transform
        now = 11.
        registrar = RestaurantBarLocation(
            client, tf, Box, lambda: "latest", clock=lambda: now
        )
        responses = []
        self.assertTrue(registrar.register("bar", responses.append))
        self.assertEqual(pending[0][0].name, "bar")
        self.assertEqual((pending[0][0].x, pending[0][0].y), (1., 2.))
        pending[0][1].finish()
        self.assertEqual(responses, [True])
        translation.x, translation.y = 3., 4.
        self.assertTrue(registrar.register("restaurant_table_1", responses.append))
        self.assertEqual(pending[1][0].name, "restaurant_table_1")
        self.assertEqual((pending[1][0].x, pending[1][0].y), (3., 4.))
        self.assertEqual(pending[1][0].source, "manual")
        self.assertEqual(tf.lookup_transform.call_count, 2)
        self.assertEqual(responses, [True])  # must await the second result
        pending[1][1].finish()
        self.assertEqual(responses, [True, True])


if __name__ == "__main__":
    unittest.main()
