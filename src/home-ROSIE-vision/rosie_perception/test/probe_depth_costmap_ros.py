"""Real Nav2 voxel layers + synthetic depth/TF; no controller, bridge or motors."""
import copy
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

if os.environ.get('ROS_DOMAIN_ID') != '89' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise RuntimeError('Use isolated domain 89 and localhost only.')

import numpy as np
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy
from geometry_msgs.msg import TransformStamped
from lifecycle_msgs.srv import ChangeState
from nav_msgs.msg import OccupancyGrid
from sensor_msgs.msg import CameraInfo, Image, LaserScan, PointCloud2
from std_msgs.msg import String
from tf2_ros import StaticTransformBroadcaster
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from depth_obstacles_node import DepthObstaclesNode, SENSOR_QOS


def main():
    rclpy.init()
    depth_node = DepthObstaclesNode()
    peer = Node('depth_costmap_probe')
    executor = SingleThreadedExecutor()
    for node in (depth_node, peer):
        executor.add_node(node)
    cloud = []
    statuses = []
    maps = []
    peer.create_subscription(PointCloud2, '/rosie/navigation/depth/points', cloud.append, SENSOR_QOS)
    peer.create_subscription(String, '/rosie/navigation/depth/status',
                             lambda msg: statuses.append(json.loads(msg.data)), 10)
    peer.create_subscription(OccupancyGrid, '/costmap/costmap', maps.append, 10)
    depth_pub = peer.create_publisher(Image, '/camera/camera/aligned_depth_to_color/image_raw', SENSOR_QOS)
    info_pub = peer.create_publisher(CameraInfo, '/camera/camera/color/camera_info', SENSOR_QOS)
    scan_pub = peer.create_publisher(LaserScan, '/scan_limpo', SENSOR_QOS)
    map_pub = peer.create_publisher(OccupancyGrid, '/map',
                                   QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    broadcaster = StaticTransformBroadcaster(peer)
    transforms = []
    for parent, child, xyz, quat in (
            ('map', 'odom', (0., 0., 0.), (0., 0., 0., 1.)),
            ('odom', 'base_link', (0., 0., 0.), (0., 0., 0., 1.)),
            ('base_link', 'base_footprint', (0., 0., 0.), (0., 0., 0., 1.)),
            ('base_link', 'camera_optical', (-.04, 0., 1.04), (-.5, .5, -.5, .5)),
            ('base_link', 'laser_frame', (0., 0., .317), (0., 0., 0., 1.))):
        tf = TransformStamped()
        tf.header.frame_id, tf.child_frame_id = parent, child
        tf.transform.translation.x, tf.transform.translation.y, tf.transform.translation.z = xyz
        tf.transform.rotation.x, tf.transform.rotation.y, tf.transform.rotation.z, tf.transform.rotation.w = quat
        transforms.append(tf)
    broadcaster.sendTransform(transforms)
    occupancy = OccupancyGrid()
    occupancy.header.frame_id = 'map'
    occupancy.info.width = occupancy.info.height = 200
    occupancy.info.resolution = .05
    occupancy.info.origin.position.x = occupancy.info.origin.position.y = -5.
    occupancy.info.origin.orientation.w = 1.
    occupancy.data = [0]*40000
    map_pub.publish(occupancy)
    table = [None]
    feed = [True]
    invalid = ['']
    width, height_px, focal = 640, 480, 320.
    v, u = np.indices((height_px, width), dtype=np.float32)
    rx, ry = (u-width/2)/focal, (v-height_px/2)/focal

    def scene():
        result = np.full((height_px, width), 3.54, np.float32)  # Far wall, outside marking range.
        downward = ry > 0
        result[downward] = np.minimum(result[downward], 1.04/ry[downward])
        if table[0] is not None:
            t = np.zeros_like(result)
            np.divide(1.04-table[0], ry, out=t, where=ry != 0)
            on_table = (t-.04 >= 1.1) & (t-.04 <= 1.6) & (np.abs(rx*t) <= .35)
            result[on_table] = np.minimum(result[on_table], t[on_table])
        return (result*1000).astype('<u2')

    def emit():
        now = peer.get_clock().now().to_msg()
        scan = LaserScan()
        scan.header.frame_id, scan.header.stamp = 'laser_frame', now
        scan.angle_min, scan.angle_max, scan.angle_increment = -math.pi/2, math.pi/2, math.pi/180
        scan.range_min, scan.range_max = .1, 10.
        scan.ranges = [2.5]*181  # LiDAR sees free space beneath the table.
        scan_pub.publish(scan)
        if not feed[0]:
            return
        info = CameraInfo()
        info.width, info.height = width, height_px
        info.header.frame_id = 'wrong_frame' if invalid[0] == 'calibration' else 'camera_optical'
        info.k = [focal, 0., width/2, 0., focal, height_px/2, 0., 0., 1.]
        info_pub.publish(info)
        msg = Image()
        msg.header.stamp, msg.header.frame_id = now, 'camera_optical'
        if invalid[0] == 'stale':
            msg.header.stamp.sec -= 3
        msg.width, msg.height, msg.step = width, height_px, width*2
        msg.encoding = '16UC1'
        msg.data = (np.zeros((height_px, width), '<u2') if invalid[0] == 'empty' else scene()).tobytes()
        depth_pub.publish(msg)
    peer.create_timer(.05, emit)

    def wait(predicate, timeout=10.):
        deadline = time.monotonic()+timeout
        while not predicate() and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=.05)
        assert predicate(), (depth_node.state, 'ROS probe timeout')

    def spin_for(seconds):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            executor.spin_once(timeout_sec=.03)

    def table_cost():
        if not maps:
            return -1
        grid = maps[-1]
        yy, xx = np.indices((grid.info.height, grid.info.width))
        xx = grid.info.origin.position.x+(xx+.5)*grid.info.resolution
        yy = grid.info.origin.position.y+(yy+.5)*grid.info.resolution
        mask = (xx >= 1.05) & (xx <= 1.65) & (np.abs(yy) <= .4)
        values = np.asarray(grid.data).reshape(xx.shape)[mask]
        return int(values.max()) if values.size else -1

    params_path = Path(__file__).resolve().parents[2]/'launch_rosie/params/nav2_params.yaml'
    settings = yaml.safe_load(params_path.read_text())
    proc = None
    logs = Path('/tmp/rosie_depth_costmap_probe')
    logs.mkdir(exist_ok=True)
    try:
        wait(lambda: bool(cloud))
        assert cloud[-1].header.frame_id == 'camera_optical'
        assert cloud[-1].point_step == 12 and cloud[-1].is_dense
        for name in ('local_costmap', 'global_costmap'):
            params = copy.deepcopy(settings[name][name]['ros__parameters'])
            params.update(publish_frequency=10., update_frequency=10.)
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml') as config, (logs/f'{name}.log').open('w') as log:
                yaml.safe_dump({'/**': {'ros__parameters': params}}, config)
                config.flush()
                maps.clear()
                proc = subprocess.Popen(['/opt/ros/humble/lib/nav2_costmap_2d/nav2_costmap_2d',
                                         '--ros-args', '--params-file', config.name],
                                        stdout=log, stderr=subprocess.STDOUT)
                client = peer.create_client(ChangeState, '/costmap/costmap/change_state')
                wait(client.service_is_ready)
                for transition in (1, 3):  # configure, activate
                    request = ChangeState.Request()
                    request.transition.id = transition
                    future = client.call_async(request)
                    wait(future.done)
                    assert future.result().success
                wait(lambda: bool(maps))
                spin_for(.5)
                assert table_cost() < 100, ('floor marked as obstacle', table_cost())
                for height in (.75, 1.35):  # Table plus obstacle above the old 0.8 m voxel ceiling.
                    print(f'Testing {name}: obstacle at z={height}', flush=True)
                    table[0] = height
                    wait(lambda: table_cost() == 100)
                    spin_for(.7)
                    assert table_cost() == 100, 'LiDAR cleared the camera obstacle'
                    feed[0] = False
                    spin_for(.25)  # Drain in-flight observations before measuring.
                    count = len(cloud)
                    spin_for(1.)
                    assert len(cloud) == count and not statuses[-1]['valid']
                    assert table_cost() == 100, 'Camera disappearance erased the obstacle'
                    feed[0] = True
                    table[0] = None
                    wait(lambda: table_cost() < 100)
                for bad in ('empty', 'stale', 'calibration'):
                    invalid[0] = bad
                    spin_for(.3)
                    count = len(cloud)
                    spin_for(.7)
                    assert len(cloud) == count and not statuses[-1]['valid'], bad
                    invalid[0] = ''
                    wait(lambda: len(cloud) > count)
                # Stop the map thread before terminating the standalone node.
                for transition in (4,):
                    request = ChangeState.Request()
                    request.transition.id = transition
                    future = client.call_async(request)
                    wait(future.done)
                    assert future.result().success
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=5.)
                assert proc.returncode == 0, (name, proc.returncode)
                proc = None
                peer.destroy_client(client)
                spin_for(.3)
                print(f'PASS {name}: real VoxelLayer sees table/1.35m obstacle, LiDAR cannot erase it, floor clears without marking, invalid/stale depth not republished.')
    finally:
        if proc is not None and proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=5.)
        executor.shutdown()
        depth_node.destroy_node()
        peer.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
