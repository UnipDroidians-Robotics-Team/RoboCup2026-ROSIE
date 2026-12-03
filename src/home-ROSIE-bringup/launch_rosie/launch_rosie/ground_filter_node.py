#!/usr/bin/env python3
"""NUC floor filter with optional local-navigation output; raw input is untouched."""
from dataclasses import asdict
import json
import math
import time

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from sensor_msgs.msg import PointCloud2, PointField
from std_msgs.msg import String
from tf2_ros import Buffer, TransformException, TransformListener

from launch_rosie.ground_filter import GroundSettings, segment_ground


def transformed(points, transform):
    q, t = transform.rotation, transform.translation
    quaternion = np.array([q.x, q.y, q.z, q.w], dtype=float)
    translation = np.array([t.x, t.y, t.z], dtype=float)
    length = np.linalg.norm(quaternion)
    if not np.isfinite(quaternion).all() or not np.isfinite(translation).all() or length < 1e-8:
        raise ValueError('Invalid transform')
    x, y, z, w = quaternion/length
    rotation = np.array([
        [1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
        [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
        [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
    return points @ rotation.T + translation


def cloud_message(header, points):
    points = np.ascontiguousarray(points, dtype='<f4')
    msg = PointCloud2()
    msg.header = header
    msg.height, msg.width = 1, len(points)
    msg.fields = [PointField(name=c, offset=i*4, datatype=PointField.FLOAT32, count=1)
                  for i, c in enumerate('xyz')]
    msg.point_step, msg.row_step = 12, 12*len(points)
    msg.is_bigendian, msg.is_dense = False, True
    msg.data = points.tobytes()
    return msg


class GroundFilterNode(Node):
    def __init__(self, **kwargs):
        super().__init__('ground_filter_preview', **kwargs)
        defaults = dict(base_frame='base_footprint', max_rate=8., max_cloud_age=.5,
                        publish_navigation=False,
                        **asdict(GroundSettings()))
        for key, value in defaults.items():
            self.declare_parameter(key, value)
        values = {key: self.get_parameter(key).value for key in defaults}
        self.base_frame = values.pop('base_frame')
        self.publish_navigation = values.pop('publish_navigation')
        if not isinstance(self.publish_navigation, bool):
            raise ValueError('publish_navigation must be boolean')
        self.max_rate, self.max_age = values.pop('max_rate'), values.pop('max_cloud_age')
        if not self.base_frame or not all(math.isfinite(v) and v > 0 for v in (self.max_rate, self.max_age)):
            raise ValueError('Invalid frame/rate/age')
        self.settings = GroundSettings(**values)
        self.tf = Buffer()
        self.listener = TransformListener(self.tf, self)
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.ground_pub = self.create_publisher(PointCloud2, '/rosie/diagnostics/ground/points', qos)
        self.filtered_pub = self.create_publisher(PointCloud2, '/rosie/diagnostics/ground/filtered', qos)
        self.navigation_pub = (self.create_publisher(PointCloud2, '/rosie/navigation/depth/filtered', qos)
                               if self.publish_navigation else None)
        self.status_pub = self.create_publisher(String, '/rosie/diagnostics/ground/status', 1)
        self.create_subscription(PointCloud2, '/rosie/navigation/depth/points', self.on_cloud, qos)
        self.create_timer(.5, self.publish_status)
        self.last_attempt = -math.inf
        self.last_received = -math.inf
        self.last_input_stamp = None
        self.state = dict(state='WAITING_CLOUD', plane_valid=False)

    def on_cloud(self, msg):
        now = time.monotonic()
        if now-self.last_attempt < 1./self.max_rate:
            return
        self.last_attempt = now
        self.last_received = now
        self.state = dict(state='INVALID_CLOUD', plane_valid=False)
        self.last_input_stamp = None
        stamp = msg.header.stamp.sec+msg.header.stamp.nanosec*1e-9
        age = self.get_clock().now().nanoseconds*1e-9-stamp
        if stamp <= 0 or not -.1 <= age <= self.max_age:
            self.state['state'] = 'STALE_CLOUD'
            return
        # Exact compact XYZ contract already produced on Pandora.
        fields = {(f.name, f.offset, f.datatype, f.count) for f in msg.fields}
        if (not msg.header.frame_id or msg.is_bigendian or msg.height != 1 or
                not 0 <= msg.width <= 200000 or msg.point_step != 12 or
                msg.row_step != 12*msg.width or len(msg.data) != msg.row_step or
                not all((c, i*4, 7, 1) in fields for i, c in enumerate('xyz'))):
            return
        self.last_input_stamp = stamp
        points = np.frombuffer(msg.data, dtype='<f4').reshape(-1, 3)
        points = points[np.isfinite(points).all(axis=1)]
        mask = np.zeros(len(points), dtype=bool)
        self.state.update(input_points=len(points), source_frame=msg.header.frame_id,
                          base_frame=self.base_frame)
        try:
            tf = self.tf.lookup_transform(self.base_frame, msg.header.frame_id,
                                          Time.from_msg(msg.header.stamp))
            result = segment_ground(transformed(points, tf.transform), self.settings)
            mask = result.mask
            self.state.update(state=result.state, plane_valid=result.normal is not None,
                              inlier_ratio=result.inlier_ratio, rms_m=result.rms)
            if result.normal is not None:
                self.state.update(normal_base=result.normal.tolist(), offset_m=result.offset,
                                  floor_height_at_base_m=-result.offset/float(result.normal[2]),
                                  tilt_deg=math.degrees(math.acos(float(np.clip(result.normal[2], -1, 1)))))
        except TransformException:
            self.state.update(state='WAITING_TF', plane_valid=False)
        except (ValueError, np.linalg.LinAlgError):
            self.state.update(state='INVALID_GEOMETRY', plane_valid=False)
        self.ground_pub.publish(cloud_message(msg.header, points[mask]))
        filtered = cloud_message(msg.header, points[~mask])
        self.filtered_pub.publish(filtered)
        if self.navigation_pub is not None:
            self.navigation_pub.publish(filtered)
        self.state.update(ground_points=int(mask.sum()), kept_points=int((~mask).sum()),
                          processing_ms=(time.monotonic()-now)*1000.)

    def publish_status(self):
        state = dict(self.state, diagnostic_only=not self.publish_navigation,
                     removal_threshold_m=self.settings.removal_threshold)
        age = (None if self.last_input_stamp is None else
               self.get_clock().now().nanoseconds*1e-9-self.last_input_stamp)
        fresh = (time.monotonic()-self.last_received <= self.max_age and age is not None and
                 -.1 <= age <= self.max_age)
        state.update(fresh=fresh, cloud_age_s=age)
        if not fresh and state['state'] == 'FLOOR_FOUND':
            state.update(state='STALE_CLOUD', plane_valid=False)
        self.status_pub.publish(String(data=json.dumps(state, allow_nan=False)))


def main(args=None):
    rclpy.init(args=args)
    node = GroundFilterNode()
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
