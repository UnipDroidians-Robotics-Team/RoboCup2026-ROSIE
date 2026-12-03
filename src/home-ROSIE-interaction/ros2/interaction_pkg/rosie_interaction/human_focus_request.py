"""Finite FocusPerson alignment. No autonomous repetition or continuous tracking."""
import math
import time

from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient

from .action_reporting import report_action_result

try:
    from rosie_vision_interfaces.action import FocusPerson
except ImportError:
    FocusPerson = None


class HumanFocusRequester:
    def __init__(self, node, *, clock=None):
        self.node = node
        self.clock = clock or time.monotonic
        self.client = (ActionClient(node, FocusPerson, '/rosie/vision/focus_person')
                       if FocusPerson is not None else None)
        self.pending = False
        self.handle = None
        self.uncertain = False
        self.cancel_requested = False
        self.generation = 0
        self.on_finished = None

    def is_active(self):
        return self.pending or self.handle is not None or self.uncertain

    def send_request(self, name='', track_id=-1, *, timeout_seconds=60.0,
                     tolerance=0.10, on_finished=None):
        if self.is_active() or self.client is None:
            return False
        if (not isinstance(name, str) or type(track_id) is not int or track_id < -1
                or type(timeout_seconds) not in (float, int)
                or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 120
                or type(tolerance) not in (float, int) or not math.isfinite(tolerance)
                or not 0.02 <= tolerance <= 0.5):
            return False
        if not self.client.wait_for_server(timeout_sec=2.0):
            return False
        goal = FocusPerson.Goal(name=name.strip(), id=-1 if name.strip() else track_id,
                                timeout_seconds=float(timeout_seconds), tolerance=float(tolerance))
        self.generation += 1
        generation = self.generation
        self.pending = True
        self.cancel_requested = False
        self.on_finished = on_finished
        self.goal = goal
        self.deadline = self.clock() + timeout_seconds + 5.0
        try:
            future = self.client.send_goal_async(goal)
            future.add_done_callback(lambda done: self._accepted(done, generation))
        except Exception as exc:
            self._uncertain(exc)
        return True

    def _uncertain(self, exc):
        self.uncertain = True
        self.node.get_logger().error(f'FocusPerson stop is unconfirmed: {exc}')

    def _accepted(self, future, generation):
        if generation != self.generation or not self.pending:
            return
        try:
            handle = future.result()
        except Exception as exc:
            self._uncertain(exc)
            return
        self.pending = False
        if not handle.accepted:
            self._finish(False, {'code': 'REJECTED'})
            return
        self.handle = handle
        try:
            handle.get_result_async().add_done_callback(lambda done: self._result(done, generation))
        except Exception as exc:
            self._uncertain(exc)
            self.cancel_current()
            return
        if self.cancel_requested:
            self._cancel_handle()

    def _result(self, future, generation):
        if generation != self.generation or self.handle is None:
            return
        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, 'FocusPerson', response)
            if result.code == 'STOP_UNCONFIRMED' or response.status not in (
                    GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_ABORTED, GoalStatus.STATUS_CANCELED):
                raise ValueError('No confirmed terminal stop')
            success = (response.status == GoalStatus.STATUS_SUCCEEDED and result.success is True
                       and result.code == 'SUCCEEDED' and not self.cancel_requested
                       and math.isfinite(result.final_error)
                       and abs(result.final_error) <= self.goal.tolerance
                       and (bool(self.goal.name) or (result.selected_id >= 0
                            and (self.goal.id == -1 or self.goal.id == result.selected_id))))
            data = {'code': result.code, 'selected_id': result.selected_id,
                    'final_error': result.final_error, 'name': self.goal.name}
        except Exception as exc:
            self._uncertain(exc)
            self.cancel_current()
            return
        self._finish(success, data)

    def _finish(self, success, data):
        callback, self.on_finished = self.on_finished, None
        self.pending = self.uncertain = False
        self.handle = None
        if callback is not None:
            callback(success, data)

    def cancel_current(self):
        if not self.is_active():
            return False
        if not self.cancel_requested:
            self.cancel_requested = True
            if self.handle is not None:
                self._cancel_handle()
        return True

    def _cancel_handle(self):
        try:
            self.handle.cancel_goal_async()
        except Exception as exc:
            self._uncertain(exc)

    def update(self):
        if self.is_active() and not self.cancel_requested and self.clock() >= self.deadline:
            self.cancel_current()
