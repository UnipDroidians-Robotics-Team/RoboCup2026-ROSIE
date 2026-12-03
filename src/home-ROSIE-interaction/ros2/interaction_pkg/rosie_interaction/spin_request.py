"""Nav2 Spin Action requester for Personal Recognition's confirmed 180-degree turn.

Only a terminal Action result releases the physical-operation lock. Feedback is
for diagnostics, never proof that the robot finished turning.
"""

import math

from action_msgs.msg import GoalStatus
from nav2_msgs.action import Spin
from rclpy.action import ActionClient

from .action_reporting import report_action_result


class SpinRequester:
    def __init__(self, node, action_name="/spin"):
        self.node = node
        self.client = ActionClient(node, Spin, action_name)
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.on_finished = None
        self._generation = 0

    def is_active(self):
        return self.pending or self.goal_handle is not None

    def send_request(self, angle_radians=math.pi, time_allowance_seconds=30,
                     on_finished=None):
        if self.is_active():
            return False
        if (isinstance(angle_radians, bool)
                or not isinstance(angle_radians, (int, float))
                or not math.isfinite(angle_radians)
                or abs(angle_radians) > 2 * math.pi
                or angle_radians == 0
                or isinstance(time_allowance_seconds, bool)
                or not isinstance(time_allowance_seconds, int)
                or not 1 <= time_allowance_seconds <= 120):
            self.node.get_logger().error("Invalid Spin angle or time allowance")
            return False
        if not self.client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().error("Nav2 /spin Action unavailable")
            return False

        goal = Spin.Goal()
        goal.target_yaw = float(angle_radians)
        goal.time_allowance.sec = time_allowance_seconds
        goal.time_allowance.nanosec = 0
        self._generation += 1
        generation = self._generation
        self.pending = True
        self.cancel_requested = False
        self.on_finished = on_finished
        try:
            future = self.client.send_goal_async(goal, feedback_callback=self._feedback)
            future.add_done_callback(lambda completed: self._goal_response(completed, generation))
        except Exception as exc:
            self.node.get_logger().error(f"Failed to request Spin: {exc}")
            self._clear()
            return False
        return True

    def _goal_response(self, future, generation):
        if generation != self._generation or not self.pending:
            return
        try:
            handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"Spin goal response failed: {exc}")
            self._finish(False)
            return
        self.pending = False
        if not handle.accepted:
            self.node.get_logger().warning("Spin goal was rejected")
            self._finish(False)
            return
        self.goal_handle = handle
        try:
            result_future = handle.get_result_async()
            result_future.add_done_callback(
                lambda completed: self._result_response(completed, generation))
        except Exception as exc:
            # An accepted goal may be executing. Do not release the safety lock.
            self.node.get_logger().error(f"Unable to monitor accepted Spin: {exc}")
            self.cancel_current()
            return
        if self.cancel_requested:
            self._cancel_goal()

    def _feedback(self, message):
        try:
            distance = message.feedback.angular_distance_traveled
            self.node.get_logger().debug(f"Spin progress: {distance:.3f} rad")
        except (AttributeError, TypeError, ValueError):
            pass

    def _result_response(self, future, generation):
        if generation != self._generation or self.goal_handle is None:
            return
        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "Spin", response)
            # ROS 2 Humble has no Spin error_code. Newer variants may have one.
            error_code = getattr(result, "error_code", 0)
            success = (response.status == GoalStatus.STATUS_SUCCEEDED
                       and error_code == 0 and not self.cancel_requested)
            if not success:
                self.node.get_logger().warning(
                    f"Spin did not complete successfully (status={response.status}, "
                    f"error={error_code})")
        except Exception as exc:
            self.node.get_logger().error(f"Spin terminal result failed: {exc}")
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
            self.node.get_logger().error(f"Spin cancel request failed: {exc}")
            # Keep lock until a terminal result; do not claim motion stopped.
            return False
        return True

    def _cancel_response(self, future):
        try:
            if not future.result().goals_canceling:
                self.node.get_logger().warning("Spin cancellation rejected")
        except Exception as exc:
            self.node.get_logger().error(f"Spin cancellation response failed: {exc}")
        # A cancel acknowledgment is not the Action's terminal result.

    def _finish(self, success):
        callback = self.on_finished
        self._clear()
        if callback is not None:
            try:
                callback(success)
            except Exception as exc:
                self.node.get_logger().error(f"Spin completion callback error: {exc}")

    def _clear(self):
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.on_finished = None
