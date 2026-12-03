"""Dedicated Restaurant Spin: distinguish a confirmed cancel from transport loss."""
from action_msgs.msg import GoalStatus
from .action_reporting import report_action_result
from .spin_request import SpinRequester


class RestaurantSpinRequester(SpinRequester):
    def __init__(self, node, action_name='/rosie/interaction/restaurant_scan', action_label='RestaurantSpin'):
        super().__init__(node, action_name)
        self.action_label = action_label

    def _goal_response(self, future, generation):
        if generation != self._generation or not self.pending:
            return
        try:
            future.result()
        except Exception as exc:
            self.node.get_logger().error(
                f'{self.action_label} acceptance unknown; retaining lock: {exc}')
            self.cancel_current()
            return
        super()._goal_response(future, generation)

    def _result_response(self, future, generation):
        if generation != self._generation or self.goal_handle is None:
            return
        try:
            response = future.result()
            report_action_result(self.node, self.action_label, response)
            status = response.status
            if status not in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                              GoalStatus.STATUS_ABORTED):
                raise ValueError('Nonterminal Spin status')
            error = getattr(response.result, 'error_code', 0)
        except Exception as exc:
            self.node.get_logger().error(f'{self.action_label} result unavailable; retaining lock: {exc}')
            self.cancel_current()
            return
        outcome = ('completed' if status == GoalStatus.STATUS_SUCCEEDED and error == 0
                   else 'cancelled' if status == GoalStatus.STATUS_CANCELED else 'failed')
        self._finish(outcome)
