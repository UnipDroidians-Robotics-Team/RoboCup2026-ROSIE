"""Finite person approach using Vision's real ApproachPerson contract.

No map waypoint is invented. Name and track ID have the server's documented
meaning; the empty-name/-1 default approaches the nearest visible person.
"""

import math

from action_msgs.msg import GoalStatus
from rosie_vision_interfaces.action import ApproachPerson
from rclpy.action import ActionClient

from .action_reporting import report_action_result


class PersonApproachRequester:
    def __init__(self, node, say=None, action_name="/rosie/vision/approach_person"):
        self.node = node
        self.say = say or (lambda text: None)
        self.stop_fault = False
        self.loss_announced = False
        self.client = ActionClient(node, ApproachPerson, action_name)
        self.pending = False
        self.goal_handle = None
        self.requested_track = -1
        self.requested_name = ""
        self.cancel_requested = False
        self.on_finished = None
        self._generation = 0

    def is_active(self):
        return self.stop_fault or self.pending or self.goal_handle is not None

    def send_request(self, name="", track_id=-1, distance=1.0,
                     timeout_seconds=120.0, on_finished=None):
        if self.is_active():
            return False
        if (not isinstance(name, str) or type(track_id) is not int or track_id < -1
                or type(distance) not in (int, float) or not math.isfinite(distance)
                or not .3 <= distance <= 5.0
                or type(timeout_seconds) not in (int, float)
                or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 300):
            return False
        if not self.client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().error("Vision ApproachPerson Action unavailable")
            return False
        goal = ApproachPerson.Goal()
        goal.name = name.strip()
        goal.id = -1 if goal.name else track_id
        self.requested_name = goal.name
        self.requested_track = track_id if not name.strip() else -1
        goal.distance = float(distance)
        goal.timeout_seconds = float(timeout_seconds)
        goal.target_loss_timeout = 5.0
        self.loss_announced = False
        self._generation += 1
        generation = self._generation
        self.pending = True
        self.cancel_requested = False
        self.on_finished = on_finished
        try:
            future = self.client.send_goal_async(goal, feedback_callback=lambda msg: self._feedback(msg, generation))
            future.add_done_callback(lambda completed: self._goal_response(completed, generation))
        except Exception as exc:
            self.node.get_logger().error(f"Failed to request Person approach: {exc}")
            self._clear()
            return False
        return True

    def _goal_response(self, future, generation):
        if generation != self._generation or not self.pending:
            return
        try:
            handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"Person approach goal response failed: {exc}")
            self._finish(False)
            return
        self.pending = False
        if not handle.accepted:
            self.node.get_logger().warning("Person approach goal was rejected")
            self._finish(False)
            return
        self.goal_handle = handle
        try:
            result_future = handle.get_result_async()
            result_future.add_done_callback(
                lambda completed: self._result_response(completed, generation))
        except Exception as exc:
            # An accepted goal may be executing. Do not release the safety lock.
            self.node.get_logger().error(f"Unable to monitor accepted Person approach: {exc}")
            self.cancel_current()
            return
        if self.cancel_requested:
            self._cancel_goal()

    def _feedback(self, message, generation):
        if generation != self._generation or not self.is_active() or self.cancel_requested:
            return
        if message.feedback.state == "TARGET_LOST" and not self.loss_announced:
            self.loss_announced = True
            self.say("I've lost sight of the person. I'm stopping the approach.")

    def _result_response(self, future, generation):
        if generation != self._generation or self.goal_handle is None:
            return
        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "ApproachPerson", response)
        except Exception as exc:
            self.node.get_logger().error(f"Person approach result unavailable: {exc}")
            self.cancel_current()  # No terminal result; the base may still move.
            return
        if result.code == "STOP_UNCONFIRMED":
            self.stop_fault = True
            self.say("I couldn't confirm that the robot stopped. Please stop the robot and check it.")
            self.node.get_logger().error("ApproachPerson STOP_UNCONFIRMED; motion remains locked")
            return
        if response.status not in (GoalStatus.STATUS_SUCCEEDED,
                                    GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED):
            self.node.get_logger().error("ApproachPerson returned a nonterminal status; retaining motion lock")
            self.cancel_current()
            return
        success = (response.status == GoalStatus.STATUS_SUCCEEDED
                   and result.success is True and result.code == "SUCCEEDED"
                   and (bool(self.requested_name) or (
                       type(result.selected_id) is int and result.selected_id >= 0
                       and (self.requested_track < 0 or result.selected_id == self.requested_track)))
                   and not self.cancel_requested)
        if result.code == "TARGET_LOST" and not self.loss_announced:
            self.loss_announced = True
            self.say("I've lost sight of the person. The approach has stopped.")
        self._finish(success)

    def cancel_current(self):
        if self.stop_fault:
            return False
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
            self.node.get_logger().error(f"Person approach cancel request failed: {exc}")
            # Keep lock until a terminal result; do not claim motion stopped.
            return False
        return True

    def _cancel_response(self, future):
        try:
            if not future.result().goals_canceling:
                self.node.get_logger().warning("Person approach cancellation rejected")
        except Exception as exc:
            self.node.get_logger().error(f"Person approach cancellation response failed: {exc}")
        # A cancel acknowledgment is not the Action's terminal result.

    def _finish(self, success):
        callback = self.on_finished
        self._clear()
        if callback is not None:
            try:
                callback(success)
            except Exception as exc:
                self.node.get_logger().error(f"Person approach completion callback error: {exc}")

    def _clear(self):
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.on_finished = None
