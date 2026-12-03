"""Installed preview launch + synthetic depth/TF on isolated localhost domain 89."""
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

import numpy as np
import rclpy
from geometry_msgs.msg import TransformStamped
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2
from std_msgs.msg import Header, String
from tf2_ros import StaticTransformBroadcaster

from launch_rosie.ground_filter_node import cloud_message


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89' and os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    rclpy.init()
    peer = Node('ground_preview_probe')
    pub = peer.create_publisher(PointCloud2, '/rosie/navigation/depth/points', qos_profile_sensor_data)
    ground, kept, statuses = [], [], []
    peer.create_subscription(PointCloud2, '/rosie/diagnostics/ground/points', ground.append, qos_profile_sensor_data)
    peer.create_subscription(PointCloud2, '/rosie/diagnostics/ground/filtered', kept.append, qos_profile_sensor_data)
    peer.create_subscription(String, '/rosie/diagnostics/ground/status',
                             lambda msg: statuses.append(json.loads(msg.data)), 10)
    tf = TransformStamped()
    tf.header.frame_id, tf.child_frame_id = 'base_footprint', 'probe_camera_optical'
    tf.transform.translation.z = 1.04
    q = tf.transform.rotation
    q.x, q.y, q.z, q.w = -.5, .5, -.5, .5
    broadcaster = StaticTransformBroadcaster(peer)
    broadcaster.sendTransform(tf)
    x, y = np.meshgrid(np.linspace(.4, 2.8, 50), np.linspace(-1.2, 1.2, 50))
    floor = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
    legs = np.array([[x, y, z] for x in (1., 1.5) for y in (-.3, .3)
                     for z in np.linspace(.06, .8, 30)])
    mode = ['floor']

    def emit():
        if mode[0] == 'stopped':
            return
        points = np.vstack((floor, legs))
        if mode[0] == 'table':
            points = floor+np.array([0., 0., .7])
        camera = np.column_stack((-points[:, 1], 1.04-points[:, 2], points[:, 0]))
        header = Header()
        header.frame_id = 'missing_frame' if mode[0] == 'missing_tf' else 'probe_camera_optical'
        header.stamp = peer.get_clock().now().to_msg()
        if mode[0] == 'stale':
            header.stamp.sec -= 2
        msg = cloud_message(header, camera)
        if mode[0] == 'invalid':
            msg.row_step += 12
        pub.publish(msg)

    peer.create_timer(.15, emit)

    def wait(check, seconds=8.):
        deadline = time.monotonic()+seconds
        while not check() and time.monotonic() < deadline:
            rclpy.spin_once(peer, timeout_sec=.03)
        assert check(), statuses[-1:] or 'No status'

    def spin(seconds):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            rclpy.spin_once(peer, timeout_sec=.03)

    def state(value):
        return statuses and statuses[-1]['state'] == value

    proc = None
    with tempfile.TemporaryFile(mode='w+') as log:
        try:
            proc = subprocess.Popen(['ros2', 'launch', 'launch_rosie', 'ground_filter.launch.py'],
                                    stdout=log, stderr=log, start_new_session=True)
            wait(lambda: state('FLOOR_FOUND') and ground and kept)
            wait(lambda: ground[-1].header == kept[-1].header)
            assert ground[-1].width == len(floor) and kept[-1].width == len(legs)
            assert kept[-1].header.frame_id == 'probe_camera_optical'
            assert statuses[-1]['diagnostic_only'] and statuses[-1]['plane_valid']
            assert abs(statuses[-1]['floor_height_at_base_m']) < 1e-5
            # The installed launch must publish only diagnostics, never velocity/TF/navigation inputs.
            topics = peer.get_publisher_names_and_types_by_node('ground_filter_preview', '/')
            assert all(name.startswith('/rosie/diagnostics/ground/') or
                       name in ('/rosout', '/parameter_events') for name, _ in topics), topics
            for scenario, expected in (('table', 'INSUFFICIENT_FLOOR_POINTS'),
                                       ('missing_tf', 'WAITING_TF')):
                mode[0] = scenario
                wait(lambda: state(expected))
                wait(lambda: ground[-1].width == 0 and kept[-1].width ==
                     (len(floor) if scenario == 'table' else len(floor)+len(legs)))
                assert not statuses[-1]['plane_valid']
            for scenario, expected in (('stale', 'STALE_CLOUD'), ('invalid', 'INVALID_CLOUD')):
                mode[0] = scenario
                wait(lambda: state(expected))
                count = len(kept)
                spin(.7)
                assert len(kept) == count, 'Invalid/stale input was republished'
            mode[0] = 'floor'
            wait(lambda: state('FLOOR_FOUND'))
            mode[0] = 'stopped'
            wait(lambda: state('STALE_CLOUD') and not statuses[-1]['fresh'])
            assert not statuses[-1]['plane_valid']
            print('PASS: installed launch, optical/base TF, floor/leg separation, no-plane and '
                  'missing-TF passthrough, stale/malformed rejection, stream timeout, diagnostic-only publishers.')
        except Exception:
            log.seek(0)
            print(log.read())
            raise
        finally:
            if proc is not None:
                os.killpg(proc.pid, signal.SIGINT)
                proc.wait(timeout=10)
            peer.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
