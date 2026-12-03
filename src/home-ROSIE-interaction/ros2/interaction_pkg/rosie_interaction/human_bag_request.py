"""Receive through ManipulationTask and release through the separate DropObject.

Not a replacement for the existing manipulation requester. Not exposed as a
free-form command. Drop uses an empty goal; no Place fallback is used.
The manipulation server owns its handover speech; this client never duplicates
it. Physical bag sensing is the server's responsibility, not proved by this API.
"""
import time

from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient

from .action_reporting import report_action_result

try:
    from rosie_manipulation_interfaces.action import ManipulationTask
except ImportError:
    ManipulationTask = None

try:
    from rosie_manipulation_interfaces.action import DropObject
except ImportError:
    DropObject = None


class HumanBagRequester:
    def __init__(self, node, *, clock=None):
        self.node = node
        self.clock = clock or time.monotonic
        self.client = (ActionClient(node, ManipulationTask, '/rosie/manipulation')
                       if ManipulationTask is not None else None)
        self.drop_client = (ActionClient(node, DropObject, '/rosie/manipulation/drop_object')
                            if DropObject is not None else None)
        self.pending = False
        self.handle = None
        self.uncertain = False
        self.cancel_requested = False
        self.holding = ''
        self.generation = 0
        self.on_finished = None
        self.on_feedback = None

    def is_active(self):
        return self.pending or self.handle is not None or self.uncertain

    def send_receive(self, on_finished, on_feedback=None):
        if self.is_active() or self.holding or self.client is None:
            return False
        if not self.client.wait_for_server(timeout_sec=2.0):
            return False
        goal = ManipulationTask.Goal()
        goal.command = 'receive_bag'
        goal.object = ''
        goal.object_id = 0
        goal.allow_base_motion = False
        return self._send(self.client, goal, 'receive', on_finished, on_feedback)

    def send_drop(self, on_finished, on_feedback=None):
        if self.is_active() or self.holding != 'bag' or self.drop_client is None:
            return False
        if not self.drop_client.wait_for_server(timeout_sec=2.0):
            return False
        return self._send(self.drop_client, DropObject.Goal(), 'drop', on_finished, on_feedback)

    def _send(self, client, goal, operation, on_finished, on_feedback):
        self.operation = operation
        self.previous_holding = self.holding
        self.generation += 1
        generation = self.generation
        self.pending = True
        self.cancel_requested = False
        self.on_finished, self.on_feedback = on_finished, on_feedback
        self.started = self.clock()
        self.holding = 'uncertain'
        try:
            future = client.send_goal_async(
                goal, feedback_callback=lambda msg: self._feedback(msg, generation))
            future.add_done_callback(lambda done: self._accepted(done, generation))
        except Exception as exc:
            self._uncertain(exc)
            # Cannot prove that the server never received the goal.
        return True

    def _uncertain(self, exc):
        self.uncertain = True
        self.node.get_logger().error(f'Bag action outcome is uncertain: {exc}')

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
            self.holding = self.previous_holding  # Rejection cannot release a carried bag.
            self._finish(False, 'rejected')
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

    def _feedback(self, message, generation):
        if generation != self.generation or not self.is_active() or self.cancel_requested:
            return
        if self.on_feedback is not None:
            self.on_feedback(message.feedback.stage)

    def _result(self, future, generation):
        if generation != self.generation or self.handle is None:
            return
        try:
            response = future.result()
            if response.status not in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_ABORTED,
                                       GoalStatus.STATUS_CANCELED):
                raise ValueError('nonterminal result')
            result = response.result
            report_action_result(self.node, 'ReceiveBag' if self.operation == 'receive' else 'DropObject', response)
            self.holding = result.holding
            expected_load = (result.holding == 'bag' if self.operation == 'receive'
                             else result.holding == '' and result.object_name == 'bag')
            success = (response.status == GoalStatus.STATUS_SUCCEEDED and result.success is True
                       and not result.error_code and expected_load
                       and not self.cancel_requested)
        except Exception as exc:
            self._uncertain(exc)
            self.cancel_current()
            return
        self._finish(success, result.error_code)

    def _finish(self, success, code):
        callback, self.on_finished = self.on_finished, None
        self.pending = self.uncertain = False
        self.handle = None
        self.on_feedback = None
        callback(success, {'holding': self.holding, 'error_code': code})

    def cancel_current(self):
        if not self.is_active():
            return False
        if self.cancel_requested:
            return True
        self.cancel_requested = True
        if self.handle is not None:
            self._cancel_handle()
        return True

    def _cancel_handle(self):
        try:
            self.handle.cancel_goal_async()
        except Exception as exc:
            self._uncertain(exc)
        # Cancel ACK never releases the lock; only a terminal result does.

    def update(self):
        if self.is_active() and not self.cancel_requested and self.clock() - self.started >= 75:
            self.cancel_current()
