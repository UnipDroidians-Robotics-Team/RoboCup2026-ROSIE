"""Real Nav2 semantic layer: move/remove snapshots, inflation, retained obstacles."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy
from geometry_msgs.msg import TransformStamped
from lifecycle_msgs.srv import ChangeState
from nav_msgs.msg import OccupancyGrid
from rosie_map_interfaces.msg import ObjectMap, MappedObject
from tf2_ros import StaticTransformBroadcaster
import yaml


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89' and os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    rclpy.init()
    node = Node('semantic_costmap_probe')
    qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    pub = node.create_publisher(ObjectMap, '/probe/objects', qos)
    map_pub = node.create_publisher(OccupancyGrid, '/map', qos)
    maps = []
    node.create_subscription(OccupancyGrid, '/costmap/costmap', lambda msg: maps.append(msg), 1)
    broadcaster = StaticTransformBroadcaster(node)
    transforms = []
    for parent, child in (('map', 'odom'), ('odom', 'base_footprint')):
        tf = TransformStamped()
        tf.header.frame_id, tf.child_frame_id = parent, child
        tf.transform.rotation.w = 1.
        transforms.append(tf)
    broadcaster.sendTransform(transforms)
    static = OccupancyGrid()
    static.header.frame_id = 'map'
    static.info.width = static.info.height = 160
    static.info.resolution = .05
    static.info.origin.position.x = static.info.origin.position.y = -4.
    static.info.origin.orientation.w = 1.
    static.data = [0]*(160*160)
    static.data[100*160+100] = 100  # Independent static obstacle at (1.025, 1.025).
    map_pub.publish(static)
    position = [1., 0.]
    radius = [.15]
    include = [True]
    feed = [True]
    def publish():
        if not feed[0]:
            return
        msg = ObjectMap()
        msg.header.stamp = node.get_clock().now().to_msg()
        msg.header.frame_id, msg.session_id = 'odom', 'probe'
        if include[0]:
            obj = MappedObject()
            obj.id, obj.class_name = 'probe:1', 'chair'
            obj.position.x, obj.position.y, obj.position.z = position[0], position[1], .7
            obj.radius, obj.protection_active = radius[0], True
            msg.objects = [obj]
        pub.publish(msg)
    node.create_timer(.1, publish)
    def wait(check, timeout=8.):
        end = time.monotonic()+timeout
        while not check() and time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.04)
        assert check(), 'Costmap probe timeout'
    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.04)
    def cost(x, y):
        if not maps:
            return -1
        m = maps[-1]
        ix, iy = int((x-m.info.origin.position.x)/m.info.resolution), int((y-m.info.origin.position.y)/m.info.resolution)
        if not 0 <= ix < m.info.width or not 0 <= iy < m.info.height:
            return -1
        return m.data[iy*m.info.width+ix]
    proc = None
    client = None
    try:
        for frame, rolling in (('odom', True), ('map', False)):
            position[:], include[0], feed[0] = [1., 0.], True, True
            radius[0] = .15
            transforms[0].transform.translation.x = 0.
            transforms[1].transform.translation.x = 0.
            broadcaster.sendTransform(transforms)
            params = dict(global_frame=frame, robot_base_frame='base_footprint', rolling_window=rolling,
                          width=8, height=8, resolution=.05, update_frequency=10., publish_frequency=10.,
                          always_send_full_costmap=True, track_unknown_space=False,
                          footprint='[[0.21,0.21],[0.21,-0.21],[-0.21,-0.21],[-0.21,0.21]]',
                          plugins=['static_layer', 'semantic_layer', 'inflation_layer'],
                          static_layer=dict(plugin='nav2_costmap_2d::StaticLayer', map_subscribe_transient_local=True),
                          semantic_layer=dict(plugin='launch_rosie/SemanticObjectLayer', objects_topic='/probe/objects'),
                          inflation_layer=dict(plugin='nav2_costmap_2d::InflationLayer', inflation_radius=.4))
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml') as config:
                yaml.safe_dump({'/**': {'ros__parameters': params}}, config)
                config.flush()
                log_path = Path(f'/tmp/rosie_semantic_costmap_{frame}.log')
                with log_path.open('w') as log:
                    maps.clear()
                    proc = subprocess.Popen(['/opt/ros/humble/lib/nav2_costmap_2d/nav2_costmap_2d',
                                             '--ros-args', '--params-file', config.name], stdout=log, stderr=log)
                    client = node.create_client(ChangeState, '/costmap/costmap/change_state')
                    wait(client.service_is_ready)
                    for transition in (1, 3):
                        request = ChangeState.Request()
                        request.transition.id = transition
                        future = client.call_async(request)
                        wait(future.done)
                        assert future.result().success, log_path.read_text()
                    wait(lambda: cost(1., 0.) == 100)
                    assert 0 < cost(1.3, 0.) < 100, 'Missing inflation'
                    # Even older publishers cannot create semantic radii larger than 1 m.
                    position[0], radius[0] = 2., 1.5
                    wait(lambda: cost(2., 0.) == 100 and cost(2.95, 0.) == 100)
                    assert cost(3.25, 0.) < 100, 'Semantic disk radius exceeded 1 m'
                    position[0], radius[0] = .35, .15
                    wait(lambda: cost(.35, 0.) == 0 and cost(1., 0.) == 0)
                    assert cost(0., 0.) == 0, 'Disk touching footprint traps the base'
                    position[0] = 1.
                    wait(lambda: cost(1., 0.) == 100)
                    # Base moves while the snapshot stays fixed: consumer must recheck overlap.
                    feed[0] = False
                    transforms[1].transform.translation.x = .9
                    broadcaster.sendTransform(transforms)
                    wait(lambda: cost(1., 0.) == 0)
                    assert cost(1.025, 1.025) == 100, 'Overlap suppression erased static data'
                    transforms[1].transform.translation.x = 0.
                    broadcaster.sendTransform(transforms)
                    wait(lambda: cost(1., 0.) == 100)
                    feed[0] = False
                    spin(2.)
                    assert cost(1., 0.) == 100, 'Publisher failure silently erased protection'
                    feed[0] = True
                    position[0] = -1.
                    wait(lambda: cost(-1., 0.) == 100 and cost(1., 0.) == 0)
                    assert cost(1.3, 0.) == 0, 'Old inflation remains'
                    if frame == 'map':
                        transforms[0].transform.translation.x = .5
                        broadcaster.sendTransform(transforms)
                        wait(lambda: cost(-.5, 0.) == 100 and cost(-1., 0.) < 100)
                        # Non-identity map->odom: object AND current base must be in map.
                        position[0] = .35
                        wait(lambda: cost(.85, 0.) == 0 and cost(.5, 0.) == 0)
                        position[0] = -1.
                        wait(lambda: cost(-.5, 0.) == 100)
                    include[0] = False
                    wait(lambda: cost(-.5 if frame == 'map' else -1., 0.) == 0)
                    assert cost(1.025, 1.025) == 100, 'Semantic removal erased independent static obstacle'
                    request = ChangeState.Request()
                    request.transition.id = 4
                    future = client.call_async(request)
                    wait(future.done)
                    assert future.result().success
                    proc.send_signal(signal.SIGINT)
                    proc.wait(timeout=5.)
                    assert proc.returncode == 0, log_path.read_text()
                    proc = None
                    node.destroy_client(client)
                    client = None
                    spin(.2)
                    print(f'PASS {frame}: 1 m cap, footprint overlap, moving base without new snapshot, '
                          'correct map/odom transforms, inflation/removal and independent static obstacles.')
    finally:
        if proc is not None and proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=5.)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
