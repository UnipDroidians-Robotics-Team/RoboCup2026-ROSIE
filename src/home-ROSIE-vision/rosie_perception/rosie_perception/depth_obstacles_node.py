#!/usr/bin/env python3
"""Publish a compact, timestamped depth cloud independently of YOLO/face inference."""
import json
import math
import time
from collections import deque

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CameraInfo, Image, PointCloud2, PointField
from std_msgs.msg import String

from depth import image_depth_array, project_depth, classify_points, matching_frame


SENSOR_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)


class DepthObstaclesNode(Node):
    def __init__(self, **kwargs):
        super().__init__('depth_obstacles', **kwargs)
        defaults = dict(
            depth_topic='/camera/camera/aligned_depth_to_color/image_raw',
            info_topic='/camera/camera/color/camera_info',
            cloud_topic='/rosie/navigation/depth/points',
            persons_topic='/rosie/vision/persons',
            max_rate=8., max_image_age=.5, pixel_stride=4,
            min_depth=.2, max_depth=6., voxel_size=.04)
        for name, value in defaults.items():
            self.declare_parameter(name, value)
        g = lambda name: self.get_parameter(name).value
        self.max_rate = float(g('max_rate'))
        self.max_age = float(g('max_image_age'))
        if not all(math.isfinite(x) and x > 0 for x in (self.max_rate, self.max_age)):
            raise ValueError('max_rate and max_image_age must be finite and positive.')
        self.settings = {k: g(k) for k in ('pixel_stride', 'min_depth', 'max_depth', 'voxel_size')}
        project_depth(np.empty((0, 0), np.uint16), np.eye(3), **self.settings)
        self.info = None
        self.last_attempt = float('-inf')
        self.last_publish = None
        self.last_stamp = None
        self.frame_id = None
        self.point_count = 0
        self.state = 'WAITING_DEPTH'
        self.history = deque(maxlen=16)
        self.classification_stamp = None
        self.classification_state = 'WAITING_PERSON_METADATA'
        self.cloud_pub = self.create_publisher(PointCloud2, g('cloud_topic'), SENSOR_QOS)
        self.class_pub = self.create_publisher(
            PointCloud2, '/rosie/navigation/depth/classified', 2)
        self.create_subscription(String, g('persons_topic'), self.persons_cb, 2)
        self.status_pub = self.create_publisher(String, '/rosie/navigation/depth/status', 1)
        self.create_subscription(CameraInfo, g('info_topic'), self.info_cb, SENSOR_QOS)
        self.create_subscription(Image, g('depth_topic'), self.depth_cb, SENSOR_QOS)
        self.create_timer(.5, self.publish_status)

    def info_cb(self, msg):
        self.info = msg

    def depth_cb(self, msg):
        now = time.monotonic()
        if now-self.last_attempt < 1./self.max_rate:
            return
        self.last_attempt = now
        stamp = msg.header.stamp.sec + msg.header.stamp.nanosec/1e9
        age = self.get_clock().now().nanoseconds/1e9-stamp
        if stamp <= 0 or not -.1 <= age <= self.max_age:
            self.state = 'STALE_IMAGE'
            return
        info = self.info
        if (info is None or not msg.header.frame_id
                or info.header.frame_id != msg.header.frame_id
                or (info.width, info.height) != (msg.width, msg.height)):
            self.state = 'WAITING_MATCHING_CALIBRATION'
            return
        try:
            depth = image_depth_array(msg.data, msg.width, msg.height, msg.step,
                                      msg.encoding, msg.is_bigendian)
            points = project_depth(depth, info.k, **self.settings)
            # No-return pixels are unknown space, never synthetic free-space rays.
            if len(points) < 5:
                self.state = 'NO_VALID_DEPTH'
                return
            cloud = PointCloud2()
            cloud.header = msg.header
            cloud.height, cloud.width = 1, len(points)
            cloud.fields = [PointField(name=k, offset=4*i, datatype=PointField.FLOAT32, count=1)
                            for i, k in enumerate(('x', 'y', 'z'))]
            cloud.is_bigendian = False
            cloud.point_step, cloud.row_step = 12, 12*len(points)
            cloud.is_dense = True
            cloud.data = points.tobytes()
            self.cloud_pub.publish(cloud)
            if self.history and stamp <= self.history[-1]['stamp']:
                self.history.clear()
            self.history.append(dict(stamp=stamp, header=msg.header, points=points,
                                     depth=depth.copy(), k=list(info.k), used=False))
            while self.history and stamp-self.history[0]['stamp'] > 1.2:
                self.history.popleft()
            self.last_publish, self.last_stamp = now, stamp
            self.frame_id = msg.header.frame_id
            self.point_count, self.state = len(points), 'STREAMING'
        except (ValueError, TypeError) as exc:
            self.state = 'INVALID_DEPTH'
            self.get_logger().warning(str(exc), throttle_duration_sec=5.)

    def persons_cb(self, msg):
        try:
            metadata = json.loads(msg.data)
            entry = matching_frame(self.history, metadata, self.get_clock().now().nanoseconds/1e9)
            if entry is None:
                self.classification_state = 'NO_MATCHING_DEPTH'
                return
            labels = classify_points(entry['points'], entry['depth'], entry['k'], metadata,
                                     entry['header'].frame_id)
            cloud = PointCloud2()
            cloud.header = entry['header']
            cloud.height, cloud.width = 1, len(labels)
            cloud.fields = [PointField(name=k, offset=4*i, datatype=PointField.FLOAT32, count=1)
                            for i, k in enumerate(('x', 'y', 'z', 'persistence'))]
            cloud.point_step, cloud.row_step = 16, 16*len(labels)
            cloud.is_dense = True
            cloud.data = np.column_stack((entry['points'], labels)).astype('<f4').tobytes()
            self.class_pub.publish(cloud)
            entry['used'] = True
            self.classification_stamp = entry['stamp']
            self.classification_state = 'CLASSIFIED'
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            self.classification_state = 'INVALID_PERSON_METADATA'
            self.get_logger().warning('Depth memory classification: '+str(exc), throttle_duration_sec=5.)

    def publish_status(self):
        age = time.monotonic()-self.last_publish if self.last_publish is not None else None
        image_age = (self.get_clock().now().nanoseconds/1e9-self.last_stamp
                     if self.last_stamp is not None else None)
        fresh = (age is not None and age <= self.max_age
                 and -.1 <= image_age <= self.max_age and self.state == 'STREAMING')
        state = 'STALE_STREAM' if self.state == 'STREAMING' and not fresh else self.state
        classification_age = (self.get_clock().now().nanoseconds/1e9-self.classification_stamp
                              if self.classification_stamp is not None else None)
        self.status_pub.publish(String(data=json.dumps(dict(
            state=state, valid=fresh, age_s=age, points=self.point_count,
            classification_state=self.classification_state, classification_age_s=classification_age,
            frame_id=self.frame_id, image_age_s=image_age, max_rate=self.max_rate))))


def main(args=None):
    rclpy.init(args=args)
    node = DepthObstaclesNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
