"""Real TF buffer and ROS publication probe; no motion interfaces."""
import json
import math
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
import rclpy
from rclpy.duration import Duration
from geometry_msgs.msg import TransformStamped, PointStamped
from std_msgs.msg import String
from visualization_msgs.msg import Marker
from rosie_vision_interfaces.srv import FollowPerson, StopFollowing
from follow_person_node import FollowPersonNode

rclpy.init()
node = FollowPersonNode()
points, markers = [], []
node.create_subscription(PointStamped, '/rosie/vision/selected_person_position', points.append, 10)
node.create_subscription(Marker, '/rosie/vision/selected_person_marker', markers.append, 10)

def drain():
    until = time.monotonic() + 0.15
    while time.monotonic() < until:
        rclpy.spin_once(node, timeout_sec=0.01)

def frame(stamp, people=True, source='camera'):
    return String(data=json.dumps({'frame_id': source,
        'stamp': {'sec': stamp.sec, 'nanosec': stamp.nanosec},
        'persons': ([{'track_id': 7, 'xyz': {'x': 1, 'y': 0, 'z': 2}}] if people else [])}))

try:
    now = node.get_clock().now()
    transform = TransformStamped()
    transform.header.frame_id = 'map'
    transform.child_frame_id = 'camera'
    transform.header.stamp = now.to_msg()
    transform.transform.translation.x = 10.0
    transform.transform.rotation.z = math.sin(math.pi / 4)
    transform.transform.rotation.w = math.cos(math.pi / 4)
    node.tf_buffer.set_transform(transform, 'test')
    node.follow(FollowPerson.Request(id=7), FollowPerson.Response())
    node.observe(frame(now.to_msg()))
    node.update_position()
    drain()
    assert points and markers
    assert abs(points[-1].point.x - 10.0) < 1e-6
    assert abs(points[-1].point.y - 1.0) < 1e-6
    assert points[-1].point.z == 2.0 and points[-1].header.frame_id == 'map'
    assert markers[-1].color.r == 0 and markers[-1].id == 0
    assert markers[-1].header.stamp.sec == 0 and markers[-1].header.stamp.nanosec == 0
    # New image beyond buffered TF: explicitly approximate/yellow.
    node.observe(frame((now + Duration(seconds=0.2)).to_msg()))
    node.update_position()
    drain()
    assert markers[-1].color.r == 1.0
    assert points[-1].header.stamp == transform.header.stamp
    # Missing selected ID deletes marker without changing locked selection.
    node.observe(frame(now.to_msg(), people=False))
    node.update_position()
    drain()
    assert markers[-1].action == Marker.DELETE and node.selection.selected_id == 7
    # Missing TF must not publish coordinates under a fake map label.
    count = len(points)
    node.observe(frame(now.to_msg(), source='unknown_camera'))
    node.update_position()
    drain()
    assert len(points) == count
    node.observe(frame(now.to_msg()))
    node.update_position()
    drain()
    node.received = time.monotonic() - 2.0
    node.update_position()
    drain()
    assert markers[-1].action == Marker.DELETE
    node.observe(frame(now.to_msg()))
    node.update_position()
    drain()
    node.stop_following(StopFollowing.Request(), StopFollowing.Response())
    drain()
    assert markers[-1].action == Marker.DELETE and node.selection.selected_id == -1
    print('PASS: real TF rotation/translation, exact and approximate markers, missing TF, loss, timeout, stop.')
finally:
    node.destroy_node()
    rclpy.shutdown()
