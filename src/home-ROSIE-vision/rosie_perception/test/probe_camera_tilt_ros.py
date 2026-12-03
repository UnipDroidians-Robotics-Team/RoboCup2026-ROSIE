"""Synthetic ROS images and internal TF only; no camera or motion nodes."""
import copy
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import rclpy
from geometry_msgs.msg import TransformStamped
from sensor_msgs.msg import CameraInfo, Image
from rclpy.qos import qos_profile_sensor_data
from tf2_ros import StaticTransformBroadcaster

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from calibrate_camera_tilt import CameraSamples, collect


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89'
    assert os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    options = SimpleNamespace(color_topic='/tilt_probe/color', depth_topic='/tilt_probe/depth',
                              info_topic='/tilt_probe/info', camera_frame='tilt_probe_link',
                              roi=(80, 390, 480, 88), no_display=True, frames=20, timeout=20.)
    rclpy.init(args=[])
    node = CameraSamples(options)
    try:
        optical_frame = 'tilt_probe_optical_frame'
        broadcaster = StaticTransformBroadcaster(node)
        optical = TransformStamped()
        optical.header.frame_id = options.camera_frame
        optical.child_frame_id = optical_frame
        optical.transform.rotation.x = -.5
        optical.transform.rotation.y = .5
        optical.transform.rotation.z = -.5
        optical.transform.rotation.w = .5
        # Deliberately wrong mounting TF; the diagnostic must never use it.
        mount = TransformStamped()
        mount.header.frame_id = 'tilt_probe_base'
        mount.child_frame_id = options.camera_frame
        mount.transform.translation.z = 99.
        mount.transform.rotation.y = float(np.sin(np.radians(30)/2))
        mount.transform.rotation.w = float(np.cos(np.radians(30)/2))
        broadcaster.sendTransform([mount, optical])
        rgb_pub = node.create_publisher(Image, options.color_topic, qos_profile_sensor_data)
        depth_pub = node.create_publisher(Image, options.depth_topic, qos_profile_sensor_data)
        info_pub = node.create_publisher(CameraInfo, options.info_topic, qos_profile_sensor_data)
        k = [400., 0., 320., 0., 400., 240., 0., 0., 1.]
        v, u = np.mgrid[:480, :640]
        pitch = np.radians(-8.)
        normal = np.array([0., -np.cos(pitch), -np.sin(pitch)])
        denominator = normal[1]*(v-240)/400 + normal[2]
        metres = np.divide(-1.09, denominator, out=np.zeros_like(denominator), where=np.abs(denominator)>1e-8)
        depth = np.where((metres >= .3) & (metres <= 5.), metres*1000, 0).astype(np.uint16)
        color = np.zeros((480, 640, 3), dtype=np.uint8)

        def publish():
            stamp = node.get_clock().now().to_msg()
            rgb = node.bridge.cv2_to_imgmsg(color, 'bgr8')
            dep = node.bridge.cv2_to_imgmsg(depth, '16UC1')
            info = CameraInfo()
            info.width, info.height = 640, 480
            info.k, info.d, info.distortion_model = k, [0.]*5, 'plumb_bob'
            for msg in (rgb, dep, info):
                msg.header.stamp, msg.header.frame_id = stamp, optical_frame
            info_pub.publish(info)
            rgb_pub.publish(rgb)
            depth_pub.publish(dep)

        timer = node.create_timer(.1, publish)
        result = collect(node, options, None)
        assert abs(result['pitch_deg']+8.) < .1, result
        assert abs(result['roll_deg']) < .1, result
        assert not result['urdf_changed'] and not result['height_changed']
        timer.cancel()
        assert node.next_frame() is None, 'Repeated depth frame must not count twice.'
        node.last_stamp = -1
        saved = copy.deepcopy(node.depth)
        node.depth.header.stamp.sec -= 10
        assert node.next_frame() is None and 'antiga' in node.status
        node.depth = saved
        node.color.header.stamp.sec -= 1
        assert node.next_frame() is None and '0,1 s' in node.status
        print('PASS: measured -8 degrees from aligned depth, ignored wrong mounting height/angle, '
              'used internal TF, rejected replayed/stale/unsynchronized frames.')
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
