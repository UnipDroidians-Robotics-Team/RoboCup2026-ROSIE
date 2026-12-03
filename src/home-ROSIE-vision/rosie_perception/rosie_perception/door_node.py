#!/usr/bin/env python3
"""Optional RealSense depth observer; does not command navigation."""
import time

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image

from depth import image_depth_array
from wait_for_door_open_action import WaitForDoorOpenAction


class DoorNode(Node):
    def __init__(self):
        super().__init__('door_observer')
        topic = self.declare_parameter('depth_topic', '/camera/camera/aligned_depth_to_color/image_raw').value
        defaults = dict(roi=[.4, .3, .6, .7], closed_distance=1.2, open_distance=1.8,
                        min_depth=.2, max_depth=6., min_valid_fraction=.8, min_clear_fraction=.9,
                        confirmation_seconds=.5, confirmation_frames=3, max_age=.5)
        settings = {key: self.declare_parameter(key, value).value for key, value in defaults.items()}
        self.action = WaitForDoorOpenAction(self, settings)
        self.create_subscription(Image, topic, self.image_cb, qos_profile_sensor_data)

    def image_cb(self, msg):
        s = self.action.session
        if s is None or s['done'].done():
            return
        try:
            depth = image_depth_array(msg.data, msg.width, msg.height, msg.step, msg.encoding,
                                      msg.is_bigendian).astype(np.float32)
            if msg.encoding == '16UC1':
                depth *= .001
            s['monitor'].observe(depth, stamp_ns=msg.header.stamp.sec*1_000_000_000+msg.header.stamp.nanosec,
                                 now=time.monotonic(), ros_now_ns=self.get_clock().now().nanoseconds)
        except (ValueError, TypeError) as exc:
            s['monitor'].invalidate()
            self.get_logger().warning(f'Profundidade inválida: {exc}', throttle_duration_sec=5.)


def main(args=None):
    rclpy.init(args=args)
    node = DoorNode()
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
