#!/usr/bin/env python3
"""Select a tracker ID, publish its position and visually turn toward it when idle."""
import json
import signal
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, qos_profile_sensor_data
from std_msgs.msg import Int32, String
from geometry_msgs.msg import PointStamped
from visualization_msgs.msg import Marker
from rclpy.time import Time
from rclpy.duration import Duration
from rclpy.signals import SignalHandlerOptions
from tf2_ros import Buffer, TransformListener, TransformException, ExtrapolationException
from tf2_geometry_msgs import do_transform_point
from person import (selected_position, image_heading, PersonSelection, PersonTurningMixin,
                    eyes_target_message, RaisedHandTrigger, image_time)
from navigation import TargetNavigation
from person_actions import PersonActions
from arm_raised_hand_service import ArmRaisedHandServiceMixin
from follow_person_service import FollowPersonServiceMixin
from stop_following_service import StopFollowingServiceMixin


class FollowPersonNode(PersonTurningMixin, ArmRaisedHandServiceMixin, FollowPersonServiceMixin,
                       StopFollowingServiceMixin, Node):
    def __init__(self):
        super().__init__('follow_person')
        topic = self.declare_parameter('persons_topic', '/rosie/vision/persons').value
        self.global_frame = self.declare_parameter('global_frame', 'map').value
        self.allow_latest_tf = self.declare_parameter('allow_latest_tf', True).value
        self.position_timeout = float(self.declare_parameter('position_timeout', 1.0).value)
        self.tf_max_age = float(self.declare_parameter('tf_max_age', 3.0).value)
        self.eyes_timeout = float(self.declare_parameter('eyes_target_timeout', .8).value)
        if self.position_timeout <= 0 or self.tf_max_age <= 0 or self.eyes_timeout <= 0:
            raise ValueError('Timeouts de posição, TF e olhos devem ser positivos.')
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.camera_pub = self.create_publisher(PointStamped, '/rosie/vision/selected_person_position_camera', 10)
        self.position_pub = self.create_publisher(PointStamped, '/rosie/vision/selected_person_position', 10)
        self.marker_pub = self.create_publisher(
            Marker, '/rosie/vision/selected_person_marker',
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.marker_visible = False
        self.position_done = False
        self.camera_done = False
        self.create_timer(0.1, self.update_position)
        self.selection = PersonSelection()
        self.hand_trigger = None
        self.motion_actions = None
        self.hand_status_time = float('-inf')
        follow_hand = self.declare_parameter('follow_raised_hand', False).value
        self.approach_hand = self.declare_parameter('approach_raised_hand', False).value
        pose_available = self.declare_parameter('pose_available', False).value
        if follow_hand and self.approach_hand:
            raise ValueError('Escolha follow_raised_hand OU approach_raised_hand.')
        if follow_hand or self.approach_hand or pose_available:
            self.hand_trigger = RaisedHandTrigger(**{
                key: float(self.declare_parameter('raised_hand_' + key, default).value)
                for key, default in dict(hold_seconds=1., max_gap=.6, confidence=.6,
                                         height_margin=.05, max_image_age=.8).items()})
            self.hand_status_pub = self.create_publisher(String, '/rosie/vision/raised_hand_status', 1)
            self.init_arm_raised_hand_service()
            if not follow_hand:
                self.hand_trigger.disarm()
        self.frame = None
        self.received = float('-inf')
        self.eyes_pub = self.create_publisher(String, '/rosie/vision/eyes_target', 1)
        self.create_timer(.1, self.publish_eyes)
        self.selected_pub = self.create_publisher(
            Int32, '/rosie/vision/selected_person_id',
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.create_subscription(String, topic, self.observe, qos_profile_sensor_data)
        self.init_follow_person_service()
        self.init_stop_following_service()
        self.create_timer(1.0, self.publish_selection)
        self.publish_selection()
        self.navigation = TargetNavigation(self)
        self.init_turning()
        self.motion_actions = PersonActions(self)
        if self.approach_hand:
            self.motion_actions.start_once()
        self.get_logger().info('Seleção e posição prontas. Navegação até alvo: ' + str(self.navigation.enabled))

    def publish_selection(self):
        self.selected_pub.publish(Int32(data=self.selection.selected_id))
        self.publish_hand_status()

    def publish_hand_status(self):
        if self.hand_trigger is None or time.monotonic() - self.hand_status_time < .5:
            return
        state = self.hand_trigger.state
        if self.selection.mode == 'raised_hand':
            state = 'waiting_target' if self.selection.waiting else 'tracking'
        self.hand_status_pub.publish(String(data=json.dumps(dict(
            state=state, armed=self.hand_trigger.armed,
            candidate_id=self.hand_trigger.candidate, selected_id=self.selection.selected_id,
            reason=self.selection.reason))))
        self.hand_status_time = time.monotonic()

    def publish_eyes(self):
        payload = eyes_target_message(
            self.frame, self.selection, self.get_clock().now().nanoseconds/1e9,
            time.monotonic()-self.received, self.eyes_timeout)
        self.eyes_pub.publish(String(data=json.dumps(payload, ensure_ascii=False, allow_nan=False)))

    def observe(self, msg):
        try:
            frame = json.loads(msg.data)
            if not isinstance(frame, dict) or not isinstance(frame.get('persons'), list):
                raise ValueError('Lista de pessoas inválida.')
        except (ValueError, TypeError):
            self.frame = None
            self.selection.observe(None)
            if self.hand_trigger is not None:
                self.hand_trigger.reset('invalid_frame')
            self.navigation.lose_target('Mensagem de pessoas inválida.')
            self.clear_marker()
            self.publish_eyes()
            return
        if time.monotonic() - self.received > self.position_timeout:
            self.selection.observe(None)
        self.frame = frame
        self.position_done = False
        self.camera_done = False
        self.received = time.monotonic()
        previous = self.selection.selected_id
        previous_usable = self.selection.usable_id
        self.selection.observe(frame)
        if self.hand_trigger is not None:
            now = self.get_clock().now().nanoseconds / 1e9
            stamp = image_time(frame)
            fresh = stamp is not None and -.1 <= now-stamp <= self.hand_trigger.max_image_age
            if self.selection.mode == 'raised_hand' and not fresh:
                self.selection.observe(None)
            if self.selection.mode == 'stopped':
                target = self.hand_trigger.observe(frame, self.received, now)
                if target is not None:
                    self.selection.select_raised_hand(target, frame)
                    self.navigation.stop_on_target_loss = True
                    self.stop_turning()
                    self.navigation.reset(tracking=True)
                    self.get_logger().info(f'Mão levantada: seguindo ID {target}, sem exigir rosto.')
        if self.selection.usable_id < 0:
            self.navigation.lose_target(f'Alvo aguardando: {self.selection.reason}.')
        if previous_usable != self.selection.usable_id:
            self.stop_turning()
            self.clear_marker()
        if previous != self.selection.selected_id:
            self.get_logger().info(f'ID selecionado: {self.selection.selected_id} '
                                   f'({self.selection.selection_source})')
            self.publish_selection()
        self.publish_eyes()
        self.publish_hand_status()

    def clear_marker(self):
        if not self.marker_visible:
            return
        marker = Marker()
        marker.header.frame_id = self.global_frame
        marker.ns = 'selected_person'
        marker.id = 0
        marker.action = Marker.DELETE
        self.marker_pub.publish(marker)
        self.marker_visible = False

    def update_position(self):
        if time.monotonic() - self.received > self.position_timeout:
            self.selection.observe(None)
        if self.selection.usable_id < 0 or time.monotonic() - self.received > self.position_timeout:
            self.clear_marker()
            self.navigation.lose_target(f'Alvo aguardando: {self.selection.reason}.')
            return
        if self.position_done:
            return
        try:
            source, sec, nano, xyz = selected_position(self.frame, self.selection.usable_id)
        except ValueError as exc:
            self.navigation.lose_target(str(exc))
            self.clear_marker()
            self.get_logger().warning(
                f'{exc} Aguardando posição válida; seleção preservada.',
                throttle_duration_sec=5.0)
            return
        point = PointStamped()
        point.header.frame_id = source
        point.header.stamp.sec, point.header.stamp.nanosec = sec, nano
        point.point.x, point.point.y, point.point.z = xyz
        if not self.camera_done:
            self.camera_pub.publish(point)
            self.camera_done = True
        approximate = False
        try:
            try:
                transform = self.tf_buffer.lookup_transform(
                    self.global_frame, source, Time.from_msg(point.header.stamp))
            except ExtrapolationException:
                if not self.allow_latest_tf:
                    raise
                transform = self.tf_buffer.lookup_transform(self.global_frame, source, Time())
                tf_stamp = Time.from_msg(transform.header.stamp)
                age = (self.get_clock().now() - tf_stamp).nanoseconds / 1e9
                if tf_stamp.nanoseconds and (age < -0.1 or age > self.tf_max_age):
                    raise ValueError(f'TF mais recente fora do limite: idade={age:.2f}s.')
                approximate = True
                self.get_logger().warning(
                    f'Visualização aproximada: usando último TF disponível (idade={age:.2f}s).',
                    throttle_duration_sec=5.0)
            mapped = do_transform_point(point, transform)
        except (TransformException, ValueError) as exc:
            self.navigation.lose_target(f'Sem posição em {self.global_frame}: {exc}')
            self.clear_marker()
            self.get_logger().warning(
                f'Sem posição em {self.global_frame}: {exc}', throttle_duration_sec=5.0)
            return
        # Preserve image time for exact transforms (including static transforms).
        if not approximate:
            mapped.header.stamp = point.header.stamp
        self.position_pub.publish(mapped)
        marker = Marker()
        marker.header.frame_id = self.global_frame
        # Already in map coordinates: RViz should use the latest display TF.
        marker.header.stamp = Time().to_msg()
        marker.ns = 'selected_person'
        marker.id = 0
        marker.type = Marker.SPHERE
        marker.action = Marker.ADD
        marker.pose.position = mapped.point
        marker.pose.orientation.w = 1.0
        marker.scale.x = marker.scale.y = marker.scale.z = 0.20
        marker.color.r = 1.0 if approximate else 0.0
        marker.color.g = 1.0
        marker.color.a = 1.0
        marker.lifetime = Duration(seconds=self.position_timeout).to_msg()
        self.marker_pub.publish(marker)
        self.marker_visible = True
        self.position_done = True
        heading = None
        if self.navigation.enabled and isinstance(self.frame.get('camera_intrinsics'), dict):
            try:
                camera_base = self.tf_buffer.lookup_transform(
                    self.navigation.base_frame, source, Time())
                heading = image_heading(self.frame, self.selection.usable_id,
                                        transform.transform.rotation, camera_base.transform.rotation)
            except (TransformException, ValueError) as exc:
                self.get_logger().warning(f'Sem direção visual: {exc}', throttle_duration_sec=5.)
        self.navigation.update(mapped, point.header.stamp, heading=heading)


def main(args=None):
    rclpy.init(args=args, signal_handler_options=SignalHandlerOptions.NO)
    node = FollowPersonNode()
    stopping = False
    def request_shutdown(*_):
        nonlocal stopping
        stopping = True
    previous = {sig: signal.signal(sig, request_shutdown) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        while rclpy.ok() and not stopping:
            rclpy.spin_once(node, timeout_sec=.1)
    except KeyboardInterrupt:
        pass
    finally:
        if rclpy.ok():
            node.motion_actions.request_stop()
            node.selection.stop()
            if node.hand_trigger is not None:
                node.hand_trigger.disarm()
            node.stop_turning()
            node.navigation.closing = True
            node.navigation.stop()
            deadline = time.monotonic() + node.motion_actions.cancel_timeout + 1.
            while (node.navigation.handle is not None or node.navigation.pending is not None
                   or node.motion_actions.busy) and time.monotonic() < deadline:
                rclpy.spin_once(node, timeout_sec=.05)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
