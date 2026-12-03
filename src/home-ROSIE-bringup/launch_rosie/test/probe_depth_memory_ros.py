"""Real memory node + real Nav2 layers, synthetic depth/TF/commands, NO motors.

Run only in ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1. All subprocesses are isolated
from bringup: no controller, driver, bridge, localization or safety_governor.
"""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

import numpy as np
import rclpy
from geometry_msgs.msg import TransformStamped, Twist
from lifecycle_msgs.srv import ChangeState
from nav_msgs.msg import OccupancyGrid
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, PointField, Range
from std_msgs.msg import Header, String, Bool
from std_srvs.srv import Trigger
from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster
import yaml

from launch_rosie.ground_filter_node import cloud_message


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89'
    assert os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    rclpy.init()
    peer = Node('depth_geometry_probe')
    qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    raw_pub = peer.create_publisher(PointCloud2, '/rosie/navigation/depth/points', qos_profile_sensor_data)
    filtered_pub = peer.create_publisher(PointCloud2, '/rosie/navigation/depth/filtered', qos_profile_sensor_data)
    class_pub = peer.create_publisher(PointCloud2, '/rosie/navigation/depth/classified', 2)
    cmd_pub = peer.create_publisher(Twist, '/cmd_vel', 1)
    ir_left = peer.create_publisher(Bool, '/ir_left', 1)
    ir_right = peer.create_publisher(Bool, '/ir_right', 1)
    sonar = peer.create_publisher(Range, '/ultrasonic', 1)
    static_pub = peer.create_publisher(OccupancyGrid, '/map', qos)
    clouds, states, commands, maps, safe_commands = [], [], [], [], []
    peer.create_subscription(PointCloud2, '/rosie/navigation/depth/memory', clouds.append, qos)
    peer.create_subscription(String, '/rosie/navigation/depth/memory_status',
                             lambda m: states.append(json.loads(m.data)), 1)
    peer.create_subscription(Twist, '/cmd_vel_depth_safe', commands.append, 1)
    peer.create_subscription(Twist, '/probe/cmd_vel_safe', safe_commands.append, 1)
    peer.create_subscription(OccupancyGrid, '/costmap/costmap', maps.append, 1)
    static_tf = StaticTransformBroadcaster(peer)
    dynamic_tf = TransformBroadcaster(peer)
    tf_map = TransformStamped()
    tf_map.header.frame_id, tf_map.child_frame_id = 'map', 'odom'
    # Nonidentity translation AND rotation, unlike the base/camera transforms.
    tf_map.transform.translation.x = -8.
    angle = .2
    tf_map.transform.rotation.z, tf_map.transform.rotation.w = math.sin(angle/2), math.cos(angle/2)
    tf_camera = TransformStamped()
    tf_camera.header.frame_id, tf_camera.child_frame_id = 'base_footprint', 'probe_camera'
    tf_camera.transform.translation.x, tf_camera.transform.translation.z = .1, 1.
    tf_camera.transform.rotation.w = 1.
    static_tf.sendTransform([tf_map, tf_camera])
    base_x, mode, tf_feed, command = [10.], ['obstacle'], [True], [.16, 0.]
    # A sparse top (not a filled disk); a gap between two surfaces stays free.
    obstacle = np.array([[11.525, y, .775] for y in (.025, .075, .125, .175, .225)])
    floor = np.array([[12.5, y, 0.] for y in np.linspace(-1., 1., 20)])
    person = np.array([[11.025, .625, 1.225]])

    def emit_tf():
        if tf_feed[0]:
            tf = TransformStamped()
            tf.header.frame_id, tf.child_frame_id = 'odom', 'base_footprint'
            tf.header.stamp = peer.get_clock().now().to_msg()
            tf.transform.translation.x, tf.transform.rotation.w = base_x[0], 1.
            dynamic_tf.sendTransform(tf)
        msg = Twist()
        msg.linear.x, msg.angular.z = command
        cmd_pub.publish(msg)
        ir_left.publish(Bool(data=False))
        ir_right.publish(Bool(data=False))
        distance = Range()
        distance.range = 2.
        sonar.publish(distance)

    def emit_depth():
        if mode[0] == 'stopped':
            return
        camera = np.array([base_x[0]+.1, 0., 1.])
        if mode[0] == 'person':
            clean = np.vstack((obstacle,person))
            raw = np.vstack((clean,floor))
        elif mode[0] == 'obstacle':
            raw = np.vstack((obstacle, floor))
            clean = obstacle
        elif mode[0] == 'free':
            # Actual measured background on the same rays behind ALL remembered cells.
            raw = np.vstack((camera+2*(obstacle-camera), floor))
            clean = np.empty((0, 3))
        else:
            # Ground returns on the OTHER side of the view. Do not synthesize
            # rays through the remembered tabletop while claiming it is occluded.
            raw = np.array([[12.5, y, 0.] for y in np.linspace(-1., -.3, 20)])
            clean = np.empty((0, 3))
        header = Header()
        header.frame_id, header.stamp = 'probe_camera', peer.get_clock().now().to_msg()
        raw_pub.publish(cloud_message(header, raw-camera))
        filtered_pub.publish(cloud_message(header, clean-camera))
        labels = np.ones(len(clean), dtype=np.float32)
        if mode[0] == 'person':
            labels[-1] = 2.
        classified = cloud_message(header, clean-camera)
        classified.fields.append(PointField(name='persistence', offset=12,
                                           datatype=PointField.FLOAT32, count=1))
        classified.point_step, classified.row_step = 16, 16*len(clean)
        classified.data = np.column_stack((clean-camera,labels)).astype('<f4').tobytes()
        class_pub.publish(classified)

    peer.create_timer(.04, emit_tf)
    peer.create_timer(.15, emit_depth)

    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            rclpy.spin_once(peer, timeout_sec=.02)

    def wait(check, timeout=8.):
        end = time.monotonic()+timeout
        while not check() and time.monotonic() < end:
            rclpy.spin_once(peer, timeout_sec=.02)
        assert check(), (states[-1] if states else 'no status', 'probe timeout')

    def move_to(x):
        while abs(base_x[0]-x) > .001:
            base_x[0] += float(np.clip(x-base_x[0], -.02, .02))
            spin(.08)
        spin(.2)

    def world_xy(x, y, frame):
        return ((math.cos(angle)*x-math.sin(angle)*y-8.,
                 math.sin(angle)*x+math.cos(angle)*y) if frame == 'map' else (x, y))

    def cost(x, y, frame):
        if not maps:
            return -1
        x, y = world_xy(x, y, frame)
        m = maps[-1]
        ix = int((x-m.info.origin.position.x)/m.info.resolution)
        iy = int((y-m.info.origin.position.y)/m.info.resolution)
        if not 0 <= ix < m.info.width or not 0 <= iy < m.info.height:
            return -1
        return m.data[iy*m.info.width+ix]

    # Static wall far from the probe path; used to verify other layers survive clearing.
    static = OccupancyGrid()
    static.header.frame_id = 'map'
    static.info.width = static.info.height = 400
    static.info.resolution = .05
    static.info.origin.position.x = static.info.origin.position.y = -5.
    static.info.origin.orientation.w = 1.
    static.data = [0]*(400*400)
    static.data[100*400+100] = 100
    static_pub.publish(static)
    memory_proc = costmap_proc = governor_proc = None
    log_path = Path('/tmp/rosie_depth_memory_probe_node.log')
    try:
        with log_path.open('w') as log:
            from ament_index_python.packages import get_package_prefix
            executable = Path(get_package_prefix('launch_rosie'))/'lib/launch_rosie/depth_memory'
            memory_proc = subprocess.Popen([str(executable)], stdout=log, stderr=log)
        wait(lambda: clouds and clouds[-1].width >= 4)
        wait(lambda: commands and commands[-1].linear.x > .1)
        for frame in ('odom', 'map'):
            params = dict(global_frame=frame, robot_base_frame='base_footprint',
                          rolling_window=True, width=8, height=8, resolution=.05,
                          update_frequency=10., publish_frequency=10., always_send_full_costmap=True,
                          track_unknown_space=False,
                          footprint='[[0.21,0.21],[0.21,-0.21],[-0.21,-0.21],[-0.21,0.21]]',
                          footprint_padding=.02,
                          plugins=['static_layer', 'geometry_layer', 'inflation_layer'],
                          static_layer=dict(plugin='nav2_costmap_2d::StaticLayer', map_subscribe_transient_local=True),
                          geometry_layer=dict(plugin='launch_rosie/DepthMemoryLayer'),
                          inflation_layer=dict(plugin='nav2_costmap_2d::InflationLayer', inflation_radius=.35))
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml') as config:
                yaml.safe_dump({'/**': {'ros__parameters': params}}, config)
                config.flush()
                log_path = Path(f'/tmp/rosie_geometry_costmap_{frame}.log')
                with log_path.open('w') as log:
                    maps.clear()
                    costmap_proc = subprocess.Popen(['/opt/ros/humble/lib/nav2_costmap_2d/nav2_costmap_2d',
                                                     '--ros-args', '--params-file', config.name], stdout=log, stderr=log)
                client = peer.create_client(ChangeState, '/costmap/costmap/change_state')
                wait(client.service_is_ready)
                for transition in (1, 3):
                    request = ChangeState.Request()
                    request.transition.id = transition
                    future = client.call_async(request)
                    wait(future.done)
                    assert future.result().success, log_path.read_text()
                wait(lambda: cost(11.525, .125, frame) == 100)
                wait(lambda: states[-1]['confirmed_cells'] >= 4)
                assert cost(11., .125, frame) == 0, 'Object-size disk closed the approach corridor'
                permanent = states[-1]['confirmed_cells']
                mode[0] = 'person'
                wait(lambda: cost(11.025, .625, frame) == 100)
                spin(3.)  # Even standing > static promotion time is still a person.
                assert states[-1]['confirmed_cells'] == permanent
                mode[0] = 'blind'
                spin(4.2)  # Longer than the old 3 s depth expiry.
                assert clouds[-1].width >= 4 and cost(11.525, .125, frame) == 100
                assert cost(11.025, .625, frame) == 0, 'Person trail or its inflation persisted'
                move_to(11.30)
                wait(lambda: commands[-1].linear.x == 0. and states[-1]['state'] == 'BLOCKED_GEOMETRY')
                assert cost(11.525, .125, frame) == 100, 'Overlap deleted a real obstacle'
                # No invented reverse/spin command can escape an unresolved overlap.
                command[:] = [-.16, .5]
                spin(.3)
                assert commands[-1].linear.x == commands[-1].angular.z == 0.
                command[:] = [0., 0.]
                move_to(10.)
                command[:] = [.16, 0.]
                wait(lambda: commands[-1].linear.x > .1)
                mode[0] = 'stopped'
                wait(lambda: states[-1]['state'] == 'WAITING_FRESH_DEPTH' and commands[-1].linear.x == 0.)
                assert cost(11.525, .125, frame) == 100, 'Sensor outage erased retained geometry'
                mode[0] = 'blind'
                wait(lambda: commands[-1].linear.x > .1)
                mode[0] = 'free'
                wait(lambda: clouds[-1].width == 0 and cost(11.525, .125, frame) == 0)
                assert cost(11.25, .125, frame) == 0, 'Old inflation left a ghost obstacle'
                sx = math.cos(angle)*8.025+math.sin(angle)*.025
                sy = -math.sin(angle)*8.025+math.cos(angle)*.025
                assert cost(sx, sy, frame) == 100, 'Geometry clearing erased independent static wall'
                mode[0] = 'obstacle'
                wait(lambda: clouds[-1].width >= 4 and cost(11.525, .125, frame) == 100)
                request = ChangeState.Request()
                request.transition.id = 4
                future = client.call_async(request)
                wait(future.done)
                assert future.result().success
                costmap_proc.send_signal(signal.SIGINT)
                costmap_proc.wait(timeout=8.)
                assert costmap_proc.returncode == 0, log_path.read_text()
                costmap_proc = None
                peer.destroy_client(client)
                spin(.3)
                print(f'PASS {frame}: measured top retained in blind spot, no broad disks, '
                      'person expires without clearing table, overlap retained, depth failure stops, '
                      'measured background clears inflation.', flush=True)
        tf_feed[0] = False
        wait(lambda: states[-1]['state'] == 'WAITING_BASE_TF' and commands[-1].linear.x == 0.)
        tf_feed[0] = True
        wait(lambda: states[-1]['state'] == 'CLEAR')
        base_x[0] += 1.
        wait(lambda: states[-1]['state'] == 'ODOM_JUMP_RESET_REQUIRED' and commands[-1].linear.x == 0.)
        command[:] = [0., 0.]
        spin(1.1)
        client = peer.create_client(Trigger, '/rosie/navigation/depth/reset_memory')
        wait(client.service_is_ready)
        future = client.call_async(Trigger.Request())
        wait(future.done)
        assert future.result().success
        wait(lambda: states[-1]['state'] in ('CLEAR', 'BLOCKED_GEOMETRY'))
        peer.destroy_client(client)
        print('PASS: stale base TF blocks, odometry jump latches, explicit stationary reset recovers.')
        # Real, unchanged safety_governor executable; output remapped to a probe topic.
        governor = Path(get_package_prefix('safety_governor'))/'lib/safety_governor/safety_governor'
        with Path('/tmp/rosie_geometry_governor_probe.log').open('w') as log:
            governor_proc = subprocess.Popen([str(governor), '--ros-args', '-p',
                'cmd_in_topic:=/cmd_vel_depth_safe', '-p', 'cmd_out_topic:=/probe/cmd_vel_safe'],
                stdout=log, stderr=log)
        command[:] = [.16, 0.]
        wait(lambda: safe_commands and safe_commands[-1].linear.x > .1)
        memory_proc.send_signal(signal.SIGINT)
        memory_proc.wait(timeout=8.)
        assert memory_proc.returncode == 0
        memory_proc = None
        wait(lambda: safe_commands[-1].linear.x == safe_commands[-1].angular.z == 0.)
        print('PASS: actual governor receives gated commands; node death triggers command watchdog stop.')
        print('Processing max/mean ms:', max(s['processing_ms'] for s in states),
              sum(s['processing_ms'] for s in states)/len(states))
    finally:
        for proc in (costmap_proc, memory_proc, governor_proc):
            if proc is not None and proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=10.)
        peer.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
