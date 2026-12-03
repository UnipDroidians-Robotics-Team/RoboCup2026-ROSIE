"""Vision door Action requester: wait for observed CLOSED -> OPEN before navigation.

Only a terminal Action result releases the physical-operation lock. Feedback is
for diagnostics, never authorization to enter the arena.
"""

import math

from action_msgs.msg import GoalStatus
from rosie_vision_interfaces.action import WaitForDoorOpen
from rclpy.action import ActionClient


class DoorRequester:
    minimum_timeout = 0.0
    maximum_timeout = 300.0
    allow_unlimited = False

    def __init__(self, node, action_name="/rosie/vision/wait_for_door_open", *, action_type=None):
        self.node = node
        self.action_type = action_type or WaitForDoorOpen
        self.client = ActionClient(node, self.action_type, action_name)
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.on_finished = None
        self._generation = 0

    def is_active(self):
        return self.pending or self.goal_handle is not None

    def send_request(self, timeout_seconds=60.0, on_finished=None):
        if self.is_active():
            return False
        if (isinstance(timeout_seconds, bool)
                or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds)
                or timeout_seconds < self.minimum_timeout
                or (timeout_seconds == 0 and not self.allow_unlimited)
                or timeout_seconds > self.maximum_timeout):
            return False
        if not self.client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().error("Door observation Action unavailable")
            return False
        goal = self.action_type.Goal()
        goal.timeout_seconds = float(timeout_seconds)
        goal.require_closed = True
        self._generation += 1
        generation = self._generation
        self.pending = True
        self.cancel_requested = False
        self.on_finished = on_finished
        try:
            future = self.client.send_goal_async(goal, feedback_callback=self._feedback)
            future.add_done_callback(lambda completed: self._goal_response(completed, generation))
        except Exception as exc:
            self.node.get_logger().error(f"Failed to request Door observation: {exc}")
            self._clear()
            return False
        return True

    def _goal_response(self, future, generation):
        if generation != self._generation or not self.pending:
            return
        try:
            handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"Door observation goal response failed: {exc}")
            self._finish(False)
            return
        self.pending = False
        if not handle.accepted:
            self.node.get_logger().warning("Door observation goal was rejected")
            self._finish(False)
            return
        self.goal_handle = handle
        try:
            result_future = handle.get_result_async()
            result_future.add_done_callback(
                lambda completed: self._result_response(completed, generation))
        except Exception as exc:
            # An accepted goal may be executing. Do not release the safety lock.
            self.node.get_logger().error(f"Unable to monitor accepted Door observation: {exc}")
            self.cancel_current()
            return
        if self.cancel_requested:
            self._cancel_goal()

    def _feedback(self, message):
        # Feedback never authorizes passage through the door.
        pass

    def _result_response(self, future, generation):
        if generation != self._generation or self.goal_handle is None:
            return
        try:
            response = future.result()
            result = response.result
            success = (response.status == GoalStatus.STATUS_SUCCEEDED
                       and result.success is True and result.code == "OPEN"
                       and not self.cancel_requested)
        except Exception as exc:
            self.node.get_logger().error(f"Door observation terminal result failed: {exc}")
            success = False
        self._finish(success)

    def cancel_current(self):
        if not self.is_active():
            return False
        if self.cancel_requested:
            return True
        self.cancel_requested = True
        if self.goal_handle is not None:
            return self._cancel_goal()
        # Goal still pending acceptance; cancel immediately after acceptance.
        return True

    def _cancel_goal(self):
        if self.goal_handle is None:
            return False
        try:
            future = self.goal_handle.cancel_goal_async()
            future.add_done_callback(self._cancel_response)
        except Exception as exc:
            self.node.get_logger().error(f"Door observation cancel request failed: {exc}")
            # Keep lock until a terminal result; do not claim motion stopped.
            return False
        return True

    def _cancel_response(self, future):
        try:
            if not future.result().goals_canceling:
                self.node.get_logger().warning("Door observation cancellation rejected")
        except Exception as exc:
            self.node.get_logger().error(f"Door observation cancellation response failed: {exc}")
        # A cancel acknowledgment is not the Action's terminal result.

    def _finish(self, success):
        callback = self.on_finished
        self._clear()
        if callback is not None:
            try:
                callback(success)
            except Exception as exc:
                self.node.get_logger().error(f"Door observation completion callback error: {exc}")

    def _clear(self):
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.on_finished = None
