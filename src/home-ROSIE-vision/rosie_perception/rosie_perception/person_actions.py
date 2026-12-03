"""Coordinator shared by the approach and follow actions: one motion owner.

Kinds: `approach` waits for a raised hand, `approach_person` goes to a person
chosen by name/ID, and `follow` keeps following. The two approaches are finite:
they end when Nav2 reaches the stop distance.

All mutations run on the node's single-threaded executor. Async execute callbacks
await rclpy Futures; timers and cancellation remain runnable during execution.
"""
import math
import time

from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.task import Future
from rclpy.time import Time
from rosie_vision_interfaces.action import ApproachPerson, ApproachRaisedHand, FollowPerson
from person import image_time
from approach_person_action import ApproachPersonAction
from approach_raised_hand_action import ApproachRaisedHandAction
from follow_person_action import FollowPersonAction


ACTIONS = dict(approach=ApproachRaisedHand, approach_person=ApproachPerson, follow=FollowPerson)
FINITE = ('approach', 'approach_person')  # End on arrival instead of following on.


class PersonActions:
    def __init__(self, node):
        self.node = node
        self.busy = False
        self.session = None
        self.stop_fault = False
        self.cancel_timeout = float(node.declare_parameter('action_cancel_timeout', 5.).value)
        if not math.isfinite(self.cancel_timeout) or self.cancel_timeout <= 0:
            raise ValueError('Timeout de cancelamento deve ser positivo.')
        # Follow: after target_loss_timeout the loss is announced (TARGET_LOST
        # feedback) but the robot keeps searching; it only gives up after this.
        self.follow_give_up = float(node.declare_parameter('follow_give_up_seconds', 60.).value)
        if not math.isfinite(self.follow_give_up) or self.follow_give_up <= 0:
            raise ValueError('follow_give_up_seconds deve ser positivo.')
        self.group = ReentrantCallbackGroup()
        # Cada action tem seu arquivo; esta classe continua sendo a única dona do movimento.
        self.servers = [ApproachRaisedHandAction(self).server, ApproachPersonAction(self).server,
                        FollowPersonAction(self).server]
        node.create_timer(.1, self.tick)
        self.auto_client = None

    def goal(self, request, kind):
        nav = self.node.navigation
        valid = (not self.busy and not self.stop_fault and nav.enabled
                 and not nav.transport_uncertain
                 and not nav.canceling and nav.pending is None and not nav.handles
                 and self.node.selection.mode == 'stopped')
        valid = valid and all(math.isfinite(v) and 0 < v <= 3600 for v in
                              (request.timeout_seconds, request.target_loss_timeout))
        if kind in FINITE:
            valid = valid and math.isfinite(request.distance) and .3 <= request.distance <= 5.
        if kind == 'approach':
            valid = valid and self.node.hand_trigger is not None and (
                math.isfinite(request.tolerance) and 0 < request.tolerance <= .5)
        else:
            valid = valid and request.id >= -1
        if not valid:
            self.node.get_logger().warning('Action recusada: ocupada, parâmetros inválidos, '
                'parada não confirmada, navegação desativada ou pose indisponível.')
            return GoalResponse.REJECT
        self.busy = True  # Reserve before accepted callback; reject concurrent requests.
        return GoalResponse.ACCEPT

    def accepted(self, handle, kind):
        node, nav = self.node, self.node.navigation
        self.session = dict(handle=handle, kind=kind, started=time.monotonic(), done=Future(),
                            target_id=-1, distance=-1., missing=None,
                            ending=None, feedback_at=float('-inf'), cancel_requested=False,
                            feedback_state=None, loss_announced=False,
                            old_distances=(nav.filter.distance, nav.filter.near_distance,
                                           nav.filter.resume_distance))
        try:
            if node.hand_trigger is not None:
                node.hand_trigger.disarm()
            # Following never cancels Nav2 on a short gap: it keeps the last
            # destination. Approaches (finite) keep stopping on loss.
            nav.reset(tracking=True, continuous=kind == 'follow')
            nav.on_goal_reached = self.goal_reached if kind in FINITE else None
            nav.stop_on_target_loss = kind != 'follow'
            node.selection.stop()
            node.stop_turning()
            node.clear_marker()
            node.position_done = node.camera_done = False
            if kind in FINITE:
                nav.filter.distance = handle.request.distance
                nav.filter.near_distance = handle.request.distance
                nav.filter.resume_distance = handle.request.distance + .4
            if kind == 'approach':
                node.hand_trigger.arm()
            else:
                # Name (confirmed face), track ID or nearest person; no gesture.
                fresh = time.monotonic()-node.received <= node.position_timeout
                node.selection.select(handle.request.id, node.frame if fresh else None,
                                      name=handle.request.name)
            node.publish_selection()
            node.publish_eyes()
        except Exception as exc:
            self.finish('START_FAILED', str(exc))
        handle.execute()

    async def execute(self, handle):
        session = self.session
        code, message = await session['done']
        result = ACTIONS[session['kind']].Result(success=code == 'SUCCEEDED', code=code, message=message,
                               selected_id=session['target_id'], final_distance=session['distance'])
        if code == 'SUCCEEDED':
            handle.succeed()
        elif code == 'CANCELED' and handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        nav_filter = self.node.navigation.filter
        self.node.navigation.on_goal_reached = None
        self.node.navigation.continuous = False
        nav_filter.distance, nav_filter.near_distance, nav_filter.resume_distance = session['old_distances']
        self.session = None
        self.busy = False
        return result

    def cancel(self, handle):
        if self.session is None or self.session['handle'] is not handle or self.session['done'].done():
            return CancelResponse.REJECT
        self.session['cancel_requested'] = True
        return CancelResponse.ACCEPT

    def request_stop(self):
        # Compatibility stop service also terminates an action; result explains why.
        if self.session is not None and not self.session['done'].done():
            self.finish('STOPPED', 'Interrompido pelo serviço stop_following.')

    def goal_reached(self):
        # Called only for the current Nav2 goal/epoch, never a preempted goal.
        s = self.session
        if s is None or s['kind'] not in FINITE or s['ending'] is not None:
            return
        if self.node.selection.selected_id >= 0:
            s['target_id'] = self.node.selection.selected_id
        d = self.distance(time.monotonic())
        s['distance'] = d if d is not None else -1.
        self.finish('SUCCEEDED', 'Destino alcançado pelo Nav2; aproximação encerrada.')

    def finish(self, code, message):
        s = self.session
        if s is None or s['ending'] is not None:
            return
        s['ending'] = (code, message, time.monotonic())
        node = self.node
        if node.selection.selected_id >= 0:
            s['target_id'] = node.selection.selected_id
        if node.hand_trigger is not None:
            node.hand_trigger.disarm()
        node.selection.stop()
        node.stop_turning()
        node.navigation.stop()
        node.clear_marker()
        node.publish_selection()
        node.publish_eyes()

    def distance(self, now):
        node, nav = self.node, self.node.navigation
        stamp = image_time(node.frame)
        ros_now = node.get_clock().now().nanoseconds / 1e9
        if (node.selection.usable_id < 0 or nav.point is None
                or now-node.received > node.position_timeout or now-nav.received > .6
                or stamp is None or not -.1 <= ros_now-stamp <= .8):
            return None
        try:
            transform = node.tf_buffer.lookup_transform(node.global_frame, nav.base_frame, Time())
            tf_time = Time.from_msg(transform.header.stamp).nanoseconds / 1e9
            if tf_time and not -.1 <= ros_now-tf_time <= node.tf_max_age:
                return None
            base = transform.transform.translation
            value = math.hypot(nav.point.point.x-base.x, nav.point.point.y-base.y)
            return value if math.isfinite(value) else None
        except Exception:
            return None

    def feedback(self, state, message, now):
        s = self.session
        if state == s['feedback_state'] and now-s['feedback_at'] < .25:
            return
        s['handle'].publish_feedback(ACTIONS[s['kind']].Feedback(
            state=state, selected_id=s['target_id'], distance=s['distance'],
            elapsed_seconds=now-s['started'], message=message))
        s['feedback_at'] = now
        s['feedback_state'] = state

    def tick(self):
        s = self.session
        if s is None or s['done'].done():
            return
        nav, now = self.node.navigation, time.monotonic()
        if s['ending'] is not None:
            code, message, started = s['ending']
            nav.cancel()
            stopped = nav.pending is None and not nav.handles and not nav.canceling
            if stopped and not nav.transport_uncertain:
                # A late accepted cancellation must not be reported as success.
                if s['cancel_requested'] or s['handle'].is_cancel_requested:
                    code, message = 'CANCELED', 'Cancelado; destinos do Nav2 encerrados.'
                s['done'].set_result((code, message))
            elif now-started >= self.cancel_timeout:
                self.stop_fault = True
                s['done'].set_result(('STOP_UNCONFIRMED',
                    'Não foi possível confirmar parada do Nav2. Novos movimentos bloqueados; '
                    'verifique o robô antes de reiniciar o nó.'))
            else:
                self.feedback('STOPPING', message, now)
            return
        if s['cancel_requested'] or s['handle'].is_cancel_requested:
            self.finish('CANCELED', 'Cancelando aproximação/seguimento.')
            return
        if now-s['started'] >= s['handle'].request.timeout_seconds:
            self.finish('TIMEOUT', 'Tempo total da tarefa esgotado.')
            return
        if not nav.enabled:
            self.finish('NAVIGATION_DISABLED', 'Navegação desativada durante a tarefa.')
            return
        if nav.action_error and s['kind'] != 'follow':
            self.finish('NAVIGATION_FAILED', nav.action_error)
            return
        # Following: a failed/aborted Nav2 goal is retried by TargetNavigation
        # (navigation_retry_interval); it never ends the session by itself.
        tid = self.node.selection.selected_id
        if tid >= 0:
            changed = tid != s['target_id']
            s['target_id'] = tid
            if changed:
                self.feedback('TARGET_SELECTED', 'Alvo selecionado.', now)
        d = self.distance(now)
        s['distance'] = d if d is not None else -1.
        if tid < 0 and s['kind'] in FINITE:
            # Nobody chosen yet: wait for the trigger (raised hand, or the target
            # being identified) until the task timeout. Loss only counts afterwards.
            if s['kind'] == 'approach':
                self.feedback('WAITING_GESTURE', self.node.hand_trigger.state, now)
            else:
                self.feedback('WAITING_TARGET', self.node.selection.reason, now)
            return
        if (s['kind'] in FINITE and nav.last_goal_reached
                and nav.pending is None and not nav.handles and not nav.canceling):
            self.goal_reached()
            return
        if d is None:
            s['missing'] = now if s['missing'] is None else s['missing']
            lost_for = now-s['missing']
            loss_timeout = s['handle'].request.target_loss_timeout
            if s['kind'] == 'follow':
                if lost_for >= max(loss_timeout, self.follow_give_up):
                    self.finish('TARGET_LOST', 'Alvo não reencontrado; seguimento encerrado.')
                elif lost_for >= loss_timeout and not s['loss_announced']:
                    # One event per loss episode for Interaction's spoken request
                    # to come back. The session keeps searching for the target.
                    s['loss_announced'] = True
                    self.feedback('TARGET_LOST', 'Alvo perdido; procurando e aguardando a pessoa voltar.', now)
                else:
                    self.feedback('WAITING_TARGET', self.node.selection.reason, now)
            elif lost_for >= loss_timeout:
                # One terminal loss event for Interaction's spoken warning.
                # Publish while the goal is active, before awaiting Nav2 stop.
                self.feedback('TARGET_LOST', 'Alvo sem posição válida pelo tempo limite.', now)
                self.finish('TARGET_LOST', 'Alvo sem posição válida pelo tempo limite.')
            else:
                self.feedback('WAITING_TARGET', self.node.selection.reason, now)
            return
        s['missing'] = None
        s['loss_announced'] = False
        self.feedback('APPROACHING' if s['kind'] in FINITE else 'FOLLOWING', nav.state, now)

    def start_once(self):
        """Launch convenience: send exactly one real action goal; never auto-rearm."""
        self.auto_client = ActionClient(self.node, ApproachRaisedHand, '/rosie/vision/approach_raised_hand')
        self.auto_timer = self.node.create_timer(.2, self._autostart)

    def _autostart(self):
        if not self.auto_client.server_is_ready():
            return
        self.auto_timer.cancel()
        future = self.auto_client.send_goal_async(ApproachRaisedHand.Goal())
        future.add_done_callback(self._auto_accepted)

    def _auto_accepted(self, future):
        try:
            handle = future.result()
            if not handle.accepted:
                self.node.get_logger().error('ApproachRaisedHand recusada. Confira navegação/pose e exclusividade.')
                return
            handle.get_result_async().add_done_callback(self._auto_result)
        except Exception as exc:
            self.node.get_logger().error(f'Falha ao iniciar ApproachRaisedHand: {exc}')

    def _auto_result(self, future):
        try:
            result = future.result().result
            self.node.get_logger().info(f'ApproachRaisedHand terminou: {result.code}: {result.message}')
        except Exception as exc:
            self.node.get_logger().error(f'Falha no resultado de ApproachRaisedHand: {exc}')
