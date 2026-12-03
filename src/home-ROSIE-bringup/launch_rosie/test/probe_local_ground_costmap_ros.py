"""Real floor-filter launch and STVL: local depth only, no controller or motors."""
import copy
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import numpy as np
import rclpy
from geometry_msgs.msg import TransformStamped
from lifecycle_msgs.srv import ChangeState
from nav_msgs.msg import OccupancyGrid
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2
from std_msgs.msg import Header
from tf2_ros import StaticTransformBroadcaster
import yaml

from launch_rosie.ground_filter_node import cloud_message


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89' and os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    routing_only = '--routing-only' in sys.argv
    if not routing_only:
        from ament_index_python.packages import get_package_share_directory, PackageNotFoundError
        try:
            get_package_share_directory('spatio_temporal_voxel_layer')
        except PackageNotFoundError as exc:
            raise RuntimeError('STVL absent: run full probe on NUC, or --routing-only for filter outputs only.') from exc
    rclpy.init()
    peer = Node('local_ground_costmap_probe')
    pub = peer.create_publisher(PointCloud2, '/rosie/navigation/depth/points', qos_profile_sensor_data)
    clouds, maps = [], []
    peer.create_subscription(PointCloud2, '/rosie/navigation/depth/filtered', clouds.append, qos_profile_sensor_data)
    peer.create_subscription(OccupancyGrid, '/costmap/costmap', maps.append, 10)
    broadcaster = StaticTransformBroadcaster(peer)
    transforms = []
    for parent, child in (('map', 'odom'), ('odom', 'base_footprint'), ('base_footprint', 'test_depth_frame')):
        tf = TransformStamped()
        tf.header.frame_id, tf.child_frame_id = parent, child
        tf.transform.rotation.w = 1.
        transforms.append(tf)
    broadcaster.sendTransform(transforms)
    x, y = np.meshgrid(np.linspace(.4, 2.8, 50), np.linspace(-1.2, 1.2, 50))
    floor = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
    # A 10 cm tall obstacle, above the existing 8 cm costmap cutoff.
    obstacle = np.array([[x, y, .10] for x in np.linspace(1.2, 1.3, 8)
                         for y in np.linspace(.4, .5, 8)])
    mode = ['raised_floor']

    def emit():
        if mode[0] == 'stopped':
            return
        if mode[0] == 'raised_floor':
            points = floor+np.array([0., 0., .10])
        elif mode[0] == 'obstacle':
            points = np.vstack((floor, obstacle))
        else:
            points = obstacle  # No reliable plane: preserve the obstacle.
        header = Header()
        header.stamp = peer.get_clock().now().to_msg()
        header.frame_id = 'test_depth_frame'
        pub.publish(cloud_message(header, points))
    peer.create_timer(.15, emit)

    def wait(check, timeout=10.):
        end = time.monotonic()+timeout
        while not check() and time.monotonic() < end:
            rclpy.spin_once(peer, timeout_sec=.03)
        assert check(), 'Local ground costmap probe timed out'

    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            rclpy.spin_once(peer, timeout_sec=.03)

    def maximum():
        return max(maps[-1].data) if maps else -1

    root = Path(__file__).resolve().parents[1]
    settings = yaml.safe_load((root/'params/nav2_params.yaml').read_text())
    mapping = yaml.safe_load((root/'params/nav2_mapping_params.yaml').read_text())
    for name in ('local_costmap', 'global_costmap'):
        assert settings[name][name]['ros__parameters']['depth_layer'] == mapping[name][name]['ros__parameters']['depth_layer']
    filter_proc, costmap_proc, client = None, None, None
    with tempfile.TemporaryFile(mode='w+') as filter_log:
        try:
            filter_proc = subprocess.Popen(['ros2', 'launch', 'launch_rosie', 'ground_filter.launch.py',
                                            'publish_navigation:=true'], stdout=filter_log,
                                           stderr=filter_log, start_new_session=True)
            wait(lambda: clouds and clouds[-1].width == 0)
            if routing_only:
                for scenario in ('obstacle', 'no_floor'):
                    mode[0] = scenario
                    wait(lambda: clouds[-1].width == len(obstacle))
                    spin(.4)
                    actual = np.frombuffer(clouds[-1].data, dtype='<f4').reshape(-1, 3)
                    assert np.allclose(actual, obstacle)
                mode[0] = 'stopped'
                spin(.3)
                count = len(clouds)
                spin(.7)
                assert len(clouds) == count, 'Stopped input generated navigation clouds'
                print('PASS routing only: optional navigation output, raised floor removed, '
                      '10 cm obstacle preserved, no-plane passthrough, stopped input. '
                      'STVL costmap occupancy/expiration NOT tested.')
                return
            for name in ('local_costmap', 'global_costmap'):
                mode[0] = 'raised_floor'
                params = copy.deepcopy(settings[name][name]['ros__parameters'])
                # Isolate depth contribution using the actual profile's STVL settings.
                params.update(plugins=['depth_layer'], width=8, height=8, rolling_window=True,
                              track_unknown_space=False, update_frequency=10., publish_frequency=10.)
                with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml') as config, tempfile.TemporaryFile(mode='w+') as log:
                    yaml.safe_dump({'/**': {'ros__parameters': params}}, config)
                    config.flush()
                    maps.clear()
                    costmap_proc = subprocess.Popen(['/opt/ros/humble/lib/nav2_costmap_2d/nav2_costmap_2d',
                                                     '--ros-args', '--params-file', config.name],
                                                    stdout=log, stderr=log)
                    client = peer.create_client(ChangeState, '/costmap/costmap/change_state')
                    try:
                        wait(client.service_is_ready)
                        for transition in (1, 3):
                            request = ChangeState.Request()
                            request.transition.id = transition
                            future = client.call_async(request)
                            wait(future.done)
                            assert future.result().success
                        wait(lambda: maps)
                        spin(.8)
                        assert maximum() == 0, (name, 'raised floor was marked', maximum())
                        mode[0] = 'obstacle'
                        wait(lambda: clouds[-1].width == len(obstacle))
                        if name == 'local_costmap':
                            wait(lambda: maximum() == 100)
                            mode[0] = 'no_floor'
                            spin(1.)
                            assert maximum() == 100, 'No-plane fallback lost obstacle'
                            mode[0] = 'stopped'
                            spin(.3)
                            wait(lambda: maximum() == 0, timeout=6.)
                        else:
                            spin(1.5)
                            assert maximum() == 0, 'Global depth was enabled'
                        print(f'PASS {name}: floor excluded; depth marking enabled={params["depth_layer"]["enabled"]}.', flush=True)
                    except Exception:
                        log.seek(0)
                        print(log.read())
                        raise
                    finally:
                        if costmap_proc is not None and costmap_proc.poll() is None:
                            request = ChangeState.Request()
                            request.transition.id = 4
                            future = client.call_async(request)
                            wait(future.done)
                            costmap_proc.send_signal(signal.SIGINT)
                            costmap_proc.wait(timeout=8.)
                        costmap_proc = None
                        peer.destroy_client(client)
                        client = None
                        spin(.3)
            print('PASS: actual STVL local-only routing, empty filtered floor, 10 cm obstacle, '
                  'no-plane passthrough and 3 s expiration. Both profiles share these depth settings.')
        except Exception:
            filter_log.seek(0)
            print(filter_log.read())
            raise
        finally:
            if costmap_proc is not None and costmap_proc.poll() is None:
                costmap_proc.send_signal(signal.SIGINT)
                costmap_proc.wait(timeout=8.)
            if filter_proc is not None and filter_proc.poll() is None:
                os.killpg(filter_proc.pid, signal.SIGINT)
                filter_proc.wait(timeout=10.)
            peer.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
