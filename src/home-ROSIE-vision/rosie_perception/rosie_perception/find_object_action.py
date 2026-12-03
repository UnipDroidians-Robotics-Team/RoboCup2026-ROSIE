"""Bounded, cancelable object observation on the perception executor."""
import math
import time

from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.task import Future
from rosie_vision_interfaces.action import FindObject

from helpers import normalize_object_name


class FindObjectAction:
    def __init__(self, node):
        self.node = node
        self.busy = False
        self.session = None
        self.group = ReentrantCallbackGroup()
        self.server = ActionServer(node, FindObject, '/rosie/vision/find_object',
            execute_callback=self.execute, goal_callback=self.goal,
            handle_accepted_callback=self.accepted, cancel_callback=self.cancel,
            callback_group=self.group)
        self.timer = node.create_timer(.05, self.tick)

    def goal(self, request):
        valid = (0 < len(request.query.strip()) <= 128
                 and math.isfinite(request.min_confidence) and 0 <= request.min_confidence <= 1
                 and math.isfinite(request.timeout_seconds) and 0 < request.timeout_seconds <= 300)
        if self.busy or not valid:
            return GoalResponse.REJECT
        self.busy = True
        return GoalResponse.ACCEPT

    def accepted(self, handle):
        self.session = dict(handle=handle, done=Future(), started=time.monotonic(),
                            frames=0, last_stamp=None, feedback_at=-math.inf, state=None)
        handle.execute()

    def cancel(self, handle):
        s = self.session
        return (CancelResponse.ACCEPT if s is not None and s['handle'] is handle
                and not s['done'].done() else CancelResponse.REJECT)

    async def execute(self, handle):
        try:
            result = await self.session['done']
            if handle.is_cancel_requested:
                result = FindObject.Result(code='CANCELED', message='Busca cancelada.')
                handle.canceled()
            elif result.success:
                handle.succeed()
            else:
                handle.abort()
            return result
        finally:
            self.session = None
            self.busy = False

    def feedback(self, state, message, now):
        s = self.session
        if state == s['state'] and now - s['feedback_at'] < .25:
            return
        s['handle'].publish_feedback(FindObject.Feedback(
            state=state, query=normalize_object_name(s['handle'].request.query),
            frames_checked=s['frames'], elapsed_seconds=now - s['started'], message=message))
        s['state'], s['feedback_at'] = state, now

    def tick(self):
        s = self.session
        if s is None or s['done'].done():
            return
        handle, now = s['handle'], time.monotonic()
        request = handle.request
        try:
            if handle.is_cancel_requested:
                s['done'].set_result(FindObject.Result(code='CANCELED', message='Busca cancelada.'))
                return
            if now - s['started'] >= request.timeout_seconds:
                code = 'NOT_FOUND' if s['frames'] else 'TIMEOUT'
                message = ('Objeto não encontrado nas imagens válidas dentro do prazo.' if s['frames']
                           else 'Tempo esgotado aguardando uma imagem recente da câmera.')
                s['done'].set_result(FindObject.Result(code=code, message=message,
                                    class_name=normalize_object_name(request.query)))
                return
            fresh, _, stamp_ns = self.node._object_frame_status(now)
            if not fresh:
                self.feedback('WAITING_FRAME', 'Aguardando imagem recente da câmera.', now)
                return
            if stamp_ns != s['last_stamp']:
                s['frames'] += 1
                s['last_stamp'] = stamp_ns
                result = self.node._find_object_result(request, FindObject.Result())
                self.feedback('SEARCHING', 'Consultando os objetos visíveis.', now)
                if result.found:
                    result.success, result.code = True, 'SUCCEEDED'
                    # Object pictures exist only for requests: crop the object found.
                    record = getattr(self.node, '_record_object_evidence', None)
                    if record is not None:
                        item, _ = self.node._find_object(request.query, float(request.min_confidence))
                        record([item] if item is not None else [], stamp_ns)
                    s['done'].set_result(result)
                    return
            self.feedback('SEARCHING', 'Aguardando o objeto aparecer na cena atual.', now)
        except Exception as exc:
            s['done'].set_result(FindObject.Result(code='ERROR', message=str(exc)))

