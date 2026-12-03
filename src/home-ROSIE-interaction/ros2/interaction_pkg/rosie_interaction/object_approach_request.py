"""NavigateToObject client: terminal result AND fresh idle status release motion.

Navigation may return an aborted result while its underlying Nav2 cancellation
is unresolved (blocked=true). Retain the Interaction lock in that case.
"""
import json
from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient
from rosie_map_interfaces.action import NavigateToObject
from std_msgs.msg import String
from .spin_request import SpinRequester
from .action_reporting import report_action_result


class ObjectApproachRequester(SpinRequester):
    def __init__(self, node):
        self.node = node
        self.client = ActionClient(node, NavigateToObject, '/rosie/navigation/navigate_to_object')
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.on_finished = None
        self._generation = 0
        self.terminal = None
        self.status_subscription = None

    def send_request(self, object_id, on_finished=None):
        if self.is_active() or not isinstance(object_id, str) or not object_id.strip():
            return False
        if not self.client.wait_for_server(timeout_sec=2):
            self.node.get_logger().error('NavigateToObject Action unavailable')
            return False
        goal = NavigateToObject.Goal()
        goal.target_type = NavigateToObject.Goal.OBJECT_ID
        goal.object_id = object_id
        goal.clearance = .5
        goal.face_object = True
        goal.timeout_seconds = 90.0
        self._generation += 1
        generation = self._generation
        self.pending, self.cancel_requested = True, False
        self.terminal = None
        self.on_finished = on_finished
        try:
            future = self.client.send_goal_async(goal)
            future.add_done_callback(lambda done: self._goal_response(done, generation))
        except Exception as exc:
            # Sending may have reached the server. Do not enable a second motion.
            self.node.get_logger().error(f'Object approach acceptance unknown; retaining lock: {exc}')
            self.cancel_requested = True
        return True

    def _goal_response(self, future, generation):
        if generation != self._generation or not self.pending:
            return
        try:
            future.result()
        except Exception as exc:
            self.node.get_logger().error(f'Object approach acceptance unknown; retaining lock: {exc}')
            self.cancel_current()
            return
        super()._goal_response(future, generation)

    def _result_response(self, future, generation):
        if generation != self._generation or self.goal_handle is None:
            return
        try:
            response = future.result()
            if response.status not in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                                       GoalStatus.STATUS_ABORTED):
                raise ValueError('Nonterminal approach result')
            report_action_result(self.node, 'NavigateToObject', response)
            success = (response.status == GoalStatus.STATUS_SUCCEEDED
                       and response.result.success is True and not self.cancel_requested)
            self.terminal = (generation, success)
            # This Humble executor does not pass MessageInfo to callbacks.
            # A new VOLATILE reader excludes old/queued idle heartbeats. The
            # integer depth uses rclpy's default RELIABLE, VOLATILE QoS.
            self.status_subscription = self.node.create_subscription(
                String, '/rosie/navigation/object_status',
                lambda message: self._status(message, generation), 1)
        except Exception as exc:
            self.node.get_logger().error(f'Object approach result unavailable; retaining lock: {exc}')
            self.cancel_current()

    def _status(self, message, generation):
        if self.terminal is None or generation != self._generation:
            return
        try:
            status = json.loads(message.data)
            if status.get('busy') is False and status.get('blocked') is False:
                success = self.terminal[1] and not self.cancel_requested
                self._finish(success)
        except (AttributeError, TypeError, ValueError):
            return

    def _clear(self):
        super()._clear()
        self.terminal = None
        subscription, self.status_subscription = self.status_subscription, None
        if subscription is not None:
            self.node.destroy_subscription(subscription)
