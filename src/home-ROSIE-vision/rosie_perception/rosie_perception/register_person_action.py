"""Registration action completes only after the existing atomic disk save finishes."""
import math
import time

from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.task import Future
from rosie_vision_interfaces.action import RegisterPerson


class RegistrationAction:
    def __init__(self, node):
        self.node = node
        self.busy = False
        self.session = None
        self.server = ActionServer(node, RegisterPerson, '/rosie/person/register',
            execute_callback=self.execute, goal_callback=self.goal,
            handle_accepted_callback=self.accepted, cancel_callback=self.cancel,
            callback_group=ReentrantCallbackGroup())
        node.create_timer(.1, self.tick)

    def goal(self, request):
        if (self.busy or self.node.registration is not None or self.node.pending_save is not None
                or not request.name.strip() or request.track_id < -1
                or not math.isfinite(request.timeout_seconds) or not 0 < request.timeout_seconds <= 600):
            return GoalResponse.REJECT
        self.busy = True
        return GoalResponse.ACCEPT

    def accepted(self, handle):
        self.session = dict(handle=handle, done=Future(), started=time.monotonic(),
                            track_id=-1, samples=0, state='STARTING', message='',
                            terminal=None, feedback_at=float('-inf'))
        try:
            ok, message = self.node._start_registration(
                handle.request.name, handle.request.track_id, _action_owned=True)
            if not ok:
                self.complete(False, 'START_FAILED', message)
        except Exception as exc:
            self.complete(False, 'START_FAILED', str(exc))
        handle.execute()

    def on_event(self, event):
        s = self.session
        # Legacy rejected commands cannot complete somebody else's action.
        if s is None or s['terminal'] is not None or event.get('stage') == 'rejected':
            return
        if event.get('name') is not None and event['name'] != s['handle'].request.name.strip():
            return
        if event.get('track_id') is not None:
            s['track_id'] = event['track_id']
        s['message'] = event.get('message', '')
        s['samples'] = event.get('samples', s['samples'])
        if event.get('stage') == 'saved' and event.get('success'):
            self.complete(True, 'SUCCEEDED', s['message'], event['person_id'])
        elif not event.get('success'):
            self.complete(False, 'REGISTRATION_FAILED', s['message'])
        else:
            s['state'] = 'COLLECTING'

    def complete(self, success, code, message, person_id=-1):
        if self.session is not None:
            self.session['terminal'] = (success, code, message, person_id)

    def cancel(self, handle):
        s = self.session
        if (s is None or s['handle'] is not handle or s['terminal'] is not None
                or self.node.pending_save is not None):
            # Once an atomic save has begun, do not promise to undo a persisted face.
            return CancelResponse.REJECT
        self.complete(False, 'CANCELED', 'Cadastro cancelado antes de persistir.')
        if self.node.registration is not None:
            self.node._cancel_registration('Cadastro cancelado pelo cliente da action.')
        return CancelResponse.ACCEPT

    async def execute(self, handle):
        s = self.session
        success, code, message, person_id = await s['done']
        result = RegisterPerson.Result(success=success, code=code, message=message,
                                       person_id=person_id, track_id=s['track_id'])
        if success:
            handle.succeed()
        elif code == 'CANCELED' and handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        self.session = None
        self.busy = False
        return result

    def tick(self):
        s = self.session
        if s is None or s['done'].done():
            return
        now = time.monotonic()
        if s['terminal'] is None and now-s['started'] >= s['handle'].request.timeout_seconds:
            if self.node.pending_save is not None:
                self.complete(False, 'SAVE_TIMEOUT_UNKNOWN',
                    'Tempo esgotado durante persistência. A gravação pode concluir depois; '
                    'consulte os perfis antes de repetir o cadastro.')
            else:
                self.complete(False, 'TIMEOUT', 'Tempo de cadastro esgotado.')
                if self.node.registration is not None:
                    self.node._cancel_registration('Tempo da action de cadastro esgotado.')
        if s['terminal'] is not None:
            s['done'].set_result(s['terminal'])
            return
        if self.node.pending_save is not None:
            s['state'] = 'SAVING'
        if now-s['feedback_at'] >= .25:
            s['handle'].publish_feedback(RegisterPerson.Feedback(
                state=s['state'], track_id=s['track_id'], samples=s['samples'],
                required_samples=self.node.registration_samples,
                elapsed_seconds=now-s['started'], message=s['message']))
            s['feedback_at'] = now
