"""Navegação até alvo: geometria de aproximação e metas do Nav2.

Agrupa os antigos módulos: target_approach, target_navigation.
"""
import math
import copy
import json
import time
from rclpy.action import ActionClient
from rclpy.time import Time
from rclpy.duration import Duration
from nav2_msgs.action import NavigateToPose
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseStamped, PointStamped
from visualization_msgs.msg import Marker
from std_msgs.msg import String
from tf2_ros import TransformException


# ---------------------------------------------------------------------------
# target_approach
# Target-independent approach geometry and stable goal updates.
# ---------------------------------------------------------------------------

def approach_pose(target, robot, distance):
    tx, ty = target
    rx, ry = robot
    if not all(math.isfinite(v) for v in (tx, ty, rx, ry, distance)) or distance <= 0:
        raise ValueError('Alvo/base/distância de aproximação inválidos.')
    dx, dy = tx-rx, ty-ry
    length = math.hypot(dx, dy)
    yaw = math.atan2(dy, dx) if length > 1e-6 else 0.0
    travel = max(0.0, length-distance)
    return rx + travel*math.cos(yaw), ry + travel*math.sin(yaw), yaw


class ApproachFilter:
    def __init__(self, distance=1.0, min_distance=.20, min_angle=.15, interval=.5, alpha=.35, near_distance=1.0, resume_distance=1.4, near_min_angle=.03):
        if (not all(math.isfinite(v) for v in (distance,min_distance,min_angle,interval,alpha))
                or distance <= 0 or min_distance <= 0 or min_angle <= 0 or interval <= 0
                or not 0 < alpha <= 1):
            raise ValueError('Parâmetros de aproximação inválidos.')
        if not 0 < near_distance < resume_distance < float('inf'):
            raise ValueError('Limites de alinhamento próximo inválidos.')
        if not math.isfinite(near_min_angle) or near_min_angle <= 0:
            raise ValueError('near_min_angle deve ser positivo.')
        self.near_min_angle = near_min_angle
        self.near_distance, self.resume_distance = near_distance, resume_distance
        self.distance, self.min_distance, self.min_angle = distance, min_distance, min_angle
        self.interval, self.alpha = interval, alpha
        self.reset()

    def reset(self):
        self.near = False
        self.target_distance = None
        self.raw_target = None
        self.target = None
        self.goal = None
        self.last = float('-inf')

    def observe(self, xy):
        if not all(math.isfinite(v) for v in xy):
            raise ValueError('Posição inválida.')
        self.raw_target = xy
        self.target = xy if self.target is None else tuple(
            old + self.alpha*(new-old) for old,new in zip(self.target,xy))

    def update(self, robot, now, heading=None):
        self.target_distance = math.hypot(self.raw_target[0]-robot[0], self.raw_target[1]-robot[1])
        previous_near = self.near
        if self.target_distance <= self.near_distance:
            self.near = True
        elif self.target_distance >= self.resume_distance:
            self.near = False
        candidate = approach_pose(self.target, robot, self.distance)
        if self.near:
            # Same XY as the current base; only orientation follows the target.
            candidate = (robot[0], robot[1], heading if heading is not None and math.isfinite(heading) else candidate[2])
        changed = self.goal is None or (
            math.hypot(candidate[0]-self.goal[0],candidate[1]-self.goal[1]) >= self.min_distance
            or abs(math.atan2(math.sin(candidate[2]-self.goal[2]),math.cos(candidate[2]-self.goal[2]))) >= (self.near_min_angle if self.near else self.min_angle))
        if previous_near != self.near or (changed and now-self.last >= self.interval):
            self.goal, self.last = candidate, now
        return self.goal


# ---------------------------------------------------------------------------
# target_navigation
# Standard Nav2 goal updates for moving targets or finite object approaches.
#
# Only target geometry is accepted here; person IDs and face recognition live upstream.
# ---------------------------------------------------------------------------

class TargetNavigation:
    def __init__(self, node):
        self.node = node
        self.stop_on_target_loss = False
        # Continuous following: one long Nav2 action whose destination is moved
        # through the GoalUpdater topic, instead of a new (preempting) goal.
        self.continuous = False
        self.follow_bt = str(node.declare_parameter('follow_behavior_tree', '').value).strip()
        # A wrong BT path on the Nav2 machine aborts every goal: after two
        # consecutive failures the session falls back to the default BT.
        self.bt_failures = 0
        self.bt_disabled = False
        goal_update_topic = str(node.declare_parameter('follow_goal_update_topic', '/goal_update').value)
        self.on_goal_reached = None
        self.action_error = ''
        self.transport_uncertain = False
        node.declare_parameter('navigation_enabled', False)
        self.retry_interval = float(node.declare_parameter('navigation_retry_interval', 2.0).value)
        if not math.isfinite(self.retry_interval) or self.retry_interval <= 0:
            raise ValueError('navigation_retry_interval deve ser positivo e finito.')
        self.base_frame = node.declare_parameter('navigation_base_frame', 'base_link').value
        self.filter = ApproachFilter(**{k: float(node.declare_parameter('approach_'+k,v).value)
            for k,v in dict(distance=1.0,min_distance=.10,min_angle=.15,interval=.2,alpha=.5,near_distance=1.0,resume_distance=1.4,near_min_angle=.03).items()})
        self.action = ActionClient(node, NavigateToPose, '/navigate_to_pose')
        self.goal_pub = node.create_publisher(PoseStamped, '/rosie/navigation/approach_goal', 1)
        self.goal_update_pub = node.create_publisher(PoseStamped, goal_update_topic, 1)
        self.target_pub = node.create_publisher(PointStamped, '/rosie/navigation/target_position', 1)
        self.marker_pub = node.create_publisher(Marker, '/rosie/navigation/approach_marker', 1)
        self.status_pub = node.create_publisher(String, '/rosie/navigation/approach_status', 1)
        self.handle = self.pending = self.cancel_future = None
        self.handles = {}
        self.serial = 0
        self.last_sent = None
        self.last_sent_pose = None
        self.last_goal_reached = False
        self.loss_reason = ''
        self.epoch = 0
        self.canceling = False
        self.cancel_at = float('-inf')
        self.point = None
        self.image_stamp = None
        self.visual_heading = None
        self.received = float('-inf')
        self.last_publish = float('-inf')
        self.last_status = float('-inf')
        self.state = ''
        self.fault = ''
        self.retry_reason = ''
        self.retry_at = 0.0
        self.retry_count = 0
        self.nav2_status = None
        self.tracking = True
        self.completed = False
        self.closing = False
        self.marker_visible = False
        node.create_timer(.1, self.tick)

    @property
    def enabled(self):
        return not self.closing and bool(self.node.get_parameter('navigation_enabled').value)

    def reset(self, tracking=True, continuous=False):
        self.stop()
        self.last_sent = None
        self.fault = ''
        self.action_error = ''
        self.completed = False
        self.tracking = tracking
        self.continuous = continuous
        self.bt_failures = 0
        self.bt_disabled = False

    def stop(self):
        self.point = None
        self.filter.reset()
        self.last_sent = None
        self.last_sent_pose = None
        self.last_goal_reached = False
        self.loss_reason = ''
        self.clear_retry()
        self.clear_marker()
        if (self.pending is not None or self.handles) and not self.canceling:
            self.epoch += 1
            self.canceling = True
        self.cancel()

    def lose_target(self, reason='Pessoa sem observação válida.'):
        """Cancel on loss for gesture/approach sessions; otherwise freeze the last goal.

        Following keeps driving to the last destination during short gaps:
        stopping the robot on every missing frame makes it fall behind.

        Do not cancel pending/accepted actions or recalculate a destination from
        old person coordinates as the robot moves. A new observation resumes updates.
        """
        if self.stop_on_target_loss:
            self.stop()
        self.point = None
        self.filter.reset()
        self.loss_reason = reason

    def hold_last_goal(self):
        if self.canceling:
            self.report('CANCELING')
            return
        if self.last_sent_pose is not None:
            self.publish_goal(self.last_sent_pose)
        active = self.pending is not None or self.serial in self.handles
        if not active and self.retry_reason and self.last_sent_pose is not None:
            if self.waiting_retry():
                return
            if not self.action.server_is_ready():
                self.report('WAITING_NAV2', self.retry_reason)
                return
            # Retry the exact frozen destination, never derive a new one from
            # an old person position and the robot's current location.
            pose = copy.deepcopy(self.last_sent_pose)
            pose.header.stamp = self.node.get_clock().now().to_msg()
            self.send(pose, self.last_sent)
            if self.retry_reason and self.pending is None and self.serial not in self.handles:
                self.report('RETRYING', self.retry_reason)
                return
            active = self.pending is not None or self.serial in self.handles
        self.report('GOING_TO_LAST_GOAL' if active else
                    ('WAITING_REACQUISITION' if self.last_goal_reached else 'WAITING_TARGET'),
                    self.loss_reason)

    def clear_retry(self):
        self.retry_reason = ''
        self.retry_at = 0.0
        self.retry_count = 0
        self.nav2_status = None

    def failed(self, reason):
        if self.continuous_bt():
            self.bt_failures += 1
            if self.bt_failures >= 2:
                self.bt_disabled = True
                self.node.get_logger().error(
                    f'BT de seguimento falhou duas vezes ({self.follow_bt}); confira o caminho '
                    'no NUC. Seguindo com a BT padrão do Nav2 nesta sessão.')
        self.action_error = reason
        if not self.tracking:
            self.fault = reason
            return
        # An unreachable destination ends this Nav2 action, not the follow
        # session. Keep accepting fresh positions while waiting to retry.
        self.retry_reason = reason
        self.retry_at = time.monotonic() + self.retry_interval
        self.retry_count += 1
        self.last_goal_reached = False
        self.report('RETRYING', reason)

    def waiting_retry(self):
        if self.retry_reason and time.monotonic() < self.retry_at:
            self.report('RETRYING', self.retry_reason)
            return True
        return False

    def cancel(self):
        now = time.monotonic()
        if self.canceling and now-self.cancel_at >= 1.0:
            self.cancel_at = now
            for handle in list(self.handles.values()):
                try:
                    handle.cancel_goal_async()
                except Exception as exc:
                    self.report('CANCEL_ERROR', str(exc))
        if not self.handles and self.pending is None:
            self.canceling = False

    def update(self, point, image_stamp, heading=None):
        if self.closing or self.completed or self.fault:
            return
        self.point = copy.deepcopy(point)
        self.image_stamp = copy.deepcopy(image_stamp)
        self.visual_heading = heading
        self.loss_reason = ''
        self.received = time.monotonic()
        self.filter.observe((point.point.x, point.point.y))

    def clear_marker(self):
        if self.marker_visible:
            marker = Marker()
            marker.header.frame_id = self.node.global_frame
            marker.ns = 'approach_target'
            marker.id = 0
            marker.action = Marker.DELETE
            self.marker_pub.publish(marker)
            self.marker_visible = False

    def report(self, state, reason=''):
        now = time.monotonic()
        if state != self.state or now-self.last_status >= 1.0:
            self.status_pub.publish(String(data=json.dumps({
                'state':state, 'reason':reason, 'tracking':self.tracking,
                'distance':self.filter.distance, 'target_distance':self.filter.target_distance,
                'near_alignment':self.filter.near, 'heading_source': 'image' if self.visual_heading is not None else 'position', 'action_active':self.handle is not None,
                'canceling':self.canceling, 'target_valid':self.point is not None,
                'nav2_status':self.nav2_status, 'retry_count':self.retry_count,
                'retry_in_s': max(0.0, self.retry_at-now) if self.retry_reason else 0.0,
                'last_goal_reached':self.last_goal_reached,
                'last_goal': (dict(x=self.last_sent[0], y=self.last_sent[1], yaw=self.last_sent[2])
                              if self.last_sent is not None else None)})))
            if state in ('FAULT', 'WAITING_CONFIG', 'RETRYING') and state != self.state:
                self.node.get_logger().warning(reason)
            self.state, self.last_status = state, now

    def send(self, pose, xyz):
        if (self.pending is not None or self.canceling or self.closing
                or (xyz == self.last_sent and not self.retry_reason)
                or (self.retry_reason and time.monotonic() < self.retry_at)):
            return
        epoch = self.epoch
        self.serial += 1
        serial = self.serial
        goal = NavigateToPose.Goal()
        goal.pose = pose
        # Empty BT uses the existing Nav2 default. A new goal preempts the old
        # destination; no explicit cancellation occurs during target updates.
        # Continuous following uses its own BT (path on the Nav2 machine).
        goal.behavior_tree = self.follow_bt if self.continuous_bt() else ''
        try:
            self.pending = self.action.send_goal_async(goal)
            self.last_sent = xyz
            self.last_sent_pose = copy.deepcopy(pose)
            self.last_goal_reached = False
            self.pending.add_done_callback(lambda f: self.accepted(f, epoch, serial))
        except Exception as exc:
            self.pending = None
            self.failed(f'Falha ao enviar destino ao Nav2: {exc}')

    def accepted(self, future, epoch, serial):
        self.pending = None
        try:
            handle = future.result()
            if not handle.accepted:
                if epoch == self.epoch and serial == self.serial and not self.canceling:
                    self.failed('Nav2 rejeitou o destino; aguardando para tentar novamente.')
                return
            self.handles[serial] = handle
            self.handle = handle
            if epoch == self.epoch and serial == self.serial and not self.canceling:
                self.retry_reason = ''
                self.retry_at = 0.0
            handle.get_result_async().add_done_callback(
                lambda f: self.finished(f, epoch, serial))
            if epoch != self.epoch or self.canceling:
                self.canceling = True
                self.cancel_at = float('-inf')
                self.cancel()
        except Exception as exc:
            self.transport_uncertain = True
            if epoch == self.epoch and serial == self.serial and not self.canceling:
                self.failed(f'Falha na aceitação do destino pelo Nav2: {exc}')
        finally:
            if not self.handles and self.pending is None:
                self.canceling = False

    def finished(self, future, epoch, serial):
        try:
            result = future.result()
        except Exception as exc:
            # A missing result is not evidence that a physical goal stopped.
            self.transport_uncertain = True
            self.action_error = f'Resultado Nav2 desconhecido: {exc}'
            return
        self.handles.pop(serial, None)
        self.handle = next(reversed(self.handles.values()), None)
        if not self.handles and self.pending is None:
            self.canceling = False
        # Preempted goals may finish after their replacement. They must never
        # clear the replacement handle or fault the current tracking session.
        if epoch != self.epoch or serial != self.serial:
            return
        try:
            status = result.status
            self.nav2_status = status
            if status == GoalStatus.STATUS_SUCCEEDED:
                self.completed = not self.tracking
                self.last_goal_reached = True
                self.clear_retry()
                self.nav2_status = status
                if self.on_goal_reached is not None:
                    self.on_goal_reached()
            elif status != GoalStatus.STATUS_CANCELED:
                self.failed(f'Nav2 terminou sem concluir o destino (status {status}); '
                            'aguardando para tentar novamente.')
            else:
                self.action_error = 'Destino cancelado externamente pelo servidor Nav2.'
                self.clear_retry()
                self.nav2_status = status
                self.lose_target('Destino cancelado pelo servidor Nav2.')
        except Exception as exc:
            self.failed(f'Falha ao receber resultado do Nav2: {exc}')

    def tick(self):
        self.cancel()
        if not self.enabled:
            self.stop()
            self.report('DISABLED')
            return
        if self.fault or self.completed:
            self.stop()
            self.report('FAULT' if self.fault else 'COMPLETED', self.fault)
            return
        now = time.monotonic()
        if self.point is None or now-self.received > .6:
            if self.point is not None:
                self.lose_target('Observações da pessoa expiraram.')
            self.hold_last_goal()
            return
        age = (self.node.get_clock().now().nanoseconds - Time.from_msg(self.image_stamp).nanoseconds)/1e9
        if age < -.1 or age > .8:
            self.lose_target('Imagem fora do limite para navegação.')
            self.hold_last_goal()
            return
        try:
            tf = self.node.tf_buffer.lookup_transform(
                self.node.global_frame, self.base_frame, Time())
            tf_time = Time.from_msg(tf.header.stamp)
            tf_age = (self.node.get_clock().now() - tf_time).nanoseconds / 1e9
            if tf_time.nanoseconds and not -.1 <= tf_age <= self.node.tf_max_age:
                raise ValueError(f'TF da base fora do limite: {tf_age:.2f}s')
            robot = (tf.transform.translation.x, tf.transform.translation.y)
            xyz = self.filter.update(robot, now, heading=self.visual_heading)
        except (TransformException, ValueError) as exc:
            self.lose_target(f'Sem TF para atualizar o destino: {exc}')
            self.hold_last_goal()
            return
        if self.canceling:
            self.report('CANCELING')
            return
        pose = PoseStamped()
        pose.header.frame_id = self.node.global_frame
        pose.header.stamp = self.node.get_clock().now().to_msg()
        pose.pose.position.x, pose.pose.position.y = xyz[:2]
        pose.pose.orientation.z = math.sin(xyz[2]/2)
        pose.pose.orientation.w = math.cos(xyz[2]/2)
        self.publish_goal(pose)
        if self.waiting_retry():
            return
        if not self.action.server_is_ready():
            self.report('WAITING_NAV2')
            return
        if self.continuous_goal_active():
            self.update_goal(pose, xyz)
        else:
            self.send(pose, xyz)
        if self.retry_reason and self.pending is None and self.serial not in self.handles:
            self.report('RETRYING', self.retry_reason)
            return
        self.report(('ALIGNING_NEAR' if self.filter.near else 'TRACKING')
                    if self.serial in self.handles else
                    ('STARTING' if self.pending is not None else 'HOLDING'))

    def continuous_bt(self):
        return self.continuous and bool(self.follow_bt) and not self.bt_disabled

    def continuous_goal_active(self):
        """An accepted follow action that takes destination updates by topic."""
        return (self.continuous_bt() and self.serial in self.handles
                and self.pending is None and not self.canceling)

    def update_goal(self, pose, xyz):
        """Move the running follow action's destination without a new goal."""
        if xyz == self.last_sent:
            return
        update = copy.deepcopy(pose)
        update.header.stamp = self.node.get_clock().now().to_msg()  # GoalUpdater keeps the newest.
        self.goal_update_pub.publish(update)
        self.bt_failures = 0  # The follow BT is running.
        self.last_sent = xyz
        self.last_sent_pose = copy.deepcopy(update)
        self.last_goal_reached = False

    def publish_goal(self, pose):
        """Refresh visualization without submitting another action goal."""
        now = time.monotonic()
        if now-self.last_publish >= .18:
            pose = copy.deepcopy(pose)
            pose.header.stamp = self.node.get_clock().now().to_msg()
            self.goal_pub.publish(pose)
            if self.point is not None:
                self.target_pub.publish(self.point)
            marker = Marker()
            marker.header = pose.header
            marker.ns = 'approach_target'
            marker.id = 0
            marker.type = Marker.ARROW
            marker.action = Marker.ADD
            marker.pose = pose.pose
            marker.scale.x, marker.scale.y, marker.scale.z = .35,.08,.08
            marker.color.b = 1.0
            marker.color.a = 1.0
            marker.lifetime = Duration(seconds=1.0).to_msg()
            self.marker_pub.publish(marker)
            self.marker_visible = True
            self.last_publish = now
