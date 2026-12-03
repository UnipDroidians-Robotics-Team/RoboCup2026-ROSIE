"""Bounded opening observation, with cancellation and fresh-frame feedback."""
import math
import time

from rclpy.action import ActionServer, GoalResponse, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.task import Future
from rosie_vision_interfaces.action import WaitForDoorOpen

from door import DoorOpening


class WaitForDoorOpenAction:
    def __init__(self, node, settings):
        DoorOpening(**settings)  # Validate even before the first request.
        self.node, self.settings = node, settings
        self.busy, self.session = False, None
        self.server = ActionServer(node, WaitForDoorOpen, '/rosie/vision/wait_for_door_open',
            execute_callback=self.execute, goal_callback=self.goal,
            handle_accepted_callback=self.accepted, cancel_callback=self.cancel,
            callback_group=ReentrantCallbackGroup())
        self.timer = node.create_timer(.1, self.tick)

    def goal(self, request):
        if self.busy or not math.isfinite(request.timeout_seconds) or not 0 < request.timeout_seconds <= 3600:
            return GoalResponse.REJECT
        self.busy = True
        return GoalResponse.ACCEPT

    def accepted(self, handle):
        self.session = dict(handle=handle, started=time.monotonic(), done=Future(),
                            monitor=DoorOpening(**self.settings, require_closed=handle.request.require_closed))
        handle.execute()

    def cancel(self, handle):
        return (CancelResponse.ACCEPT if self.session is not None and self.session['handle'] is handle
                and not self.session['done'].done() else CancelResponse.REJECT)

    async def execute(self, handle):
        try:
            result = await self.session['done']
            if handle.is_cancel_requested:
                result = WaitForDoorOpen.Result(code='CANCELED', message='Observação cancelada.')
                handle.canceled()
            elif result.success:
                handle.succeed()
            else:
                handle.abort()
            return result
        finally:
            self.session, self.busy = None, False

    def tick(self):
        s = self.session
        if s is None or s['done'].done():
            return
        handle, now = s['handle'], time.monotonic()
        elapsed = now-s['started']
        if handle.is_cancel_requested:
            s['done'].set_result(WaitForDoorOpen.Result(code='CANCELED', message='Observação cancelada.'))
        elif elapsed >= handle.request.timeout_seconds:
            s['done'].set_result(WaitForDoorOpen.Result(code='TIMEOUT', message='Abertura não confirmada no prazo.'))
        else:
            result = s['monitor'].snapshot(now=now, ros_now_ns=self.node.get_clock().now().nanoseconds)
            handle.publish_feedback(WaitForDoorOpen.Feedback(
                state=result['state'], distance_m=result['distance_m'], valid_fraction=result['valid_fraction'],
                elapsed_seconds=elapsed, message=result['message']))
            if result['opened']:
                s['done'].set_result(WaitForDoorOpen.Result(success=True, code='OPEN',
                    distance_m=result['distance_m'], message=result['message']))
