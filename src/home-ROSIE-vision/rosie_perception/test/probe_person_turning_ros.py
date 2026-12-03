"""Synthetic visual turning, exclusively in isolated ROS domain 89."""
import os
if os.environ.get('ROS_DOMAIN_ID') != '89' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise RuntimeError('Run only with ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1')
import sys
import json
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
import rclpy
from rclpy.node import Node
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import QoSProfile, DurabilityPolicy
from geometry_msgs.msg import Twist
from action_msgs.msg import GoalStatusArray, GoalStatus
from std_msgs.msg import String
from rosie_vision_interfaces.srv import FollowPerson, StopFollowing
from follow_person_node import FollowPersonNode

rclpy.init()
node = FollowPersonNode()
peer = Node('turning_probe')
executor = SingleThreadedExecutor()
executor.add_node(node)
executor.add_node(peer)
commands = []
peer.create_subscription(Twist, '/cmd_vel', commands.append, 10)
nav = peer.create_publisher(GoalStatusArray, '/navigate_to_pose/_action/status',
                           QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))

def observe(x):
    stamp = node.get_clock().now().to_msg()
    node.observe(String(data=json.dumps({'width': 640, 'stamp': {'sec':stamp.sec, 'nanosec':stamp.nanosec},
        'persons': [] if x is None else [{'track_id':7, 'center':{'x':x}}]})))

def run(seconds, x=None, feed=True):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if feed:
            observe(x)
        executor.spin_once(timeout_sec=.01)

try:
    run(1.3)
    assert node.turn_publisher_exclusive
    node.follow(FollowPerson.Request(id=7), FollowPerson.Response())
    run(.3, 550)
    assert any(m.angular.z < 0 for m in commands), 'Right target must turn clockwise'
    assert node.turn_last_state == 'TURNING', 'Own Twist must not yield to itself'
    assert all(m.linear.x == 0 and m.linear.y == 0 for m in commands)
    run(.15, 320)
    assert commands[-1].angular.z == 0 and node.turn_last_state == 'CENTERED'
    run(.2, 80)
    assert commands[-1].angular.z > 0
    run(.15, None)
    assert commands[-1].angular.z == 0 and node.selection.selected_id == 7
    run(.2, 80)
    # External controller takes over; following must stop publishing, not inject a zero.
    external = peer.create_publisher(Twist, '/cmd_vel', 10)
    primary = Twist()
    primary.linear.x = .12
    external.publish(primary)
    run(.15, 80)
    assert node.turn_last_state == 'YIELDING_CONTROL'
    count = len(commands)
    run(.2, 80)
    assert len(commands) == count and commands[-1].linear.x == .12
    peer.destroy_publisher(external)
    run(1.3, 80)
    assert node.turn_last_state == 'TURNING'
    # Active Nav2 action blocks turning even without an external velocity stream.
    nav.publish(GoalStatusArray(status_list=[GoalStatus(status=GoalStatus.STATUS_EXECUTING)]))
    run(.15, 80)
    count = len(commands)
    run(.2, 80)
    assert len(commands) == count and node.turn_last_state == 'YIELDING_CONTROL'
    nav.publish(GoalStatusArray(status_list=[GoalStatus(status=GoalStatus.STATUS_SUCCEEDED)]))
    run(.2, 80)
    assert node.turn_last_state == 'TURNING'
    run(.8, feed=False)
    assert commands[-1].angular.z == 0 and node.turn_last_state == 'WAITING_PERSON'
    run(.2, 550)
    node.stop_following(StopFollowing.Request(), StopFollowing.Response())
    run(.15, feed=False)
    assert commands[-1].angular.z == 0 and node.selection.selected_id == -1
    print('PASS: directions, exclusive publisher, centering, loss, watchdog, StopFollowing, external commands and Nav2 priority.')
finally:
    node.stop_turning()
    executor.remove_node(node)
    executor.remove_node(peer)
    node.destroy_node()
    peer.destroy_node()
    executor.shutdown()
    rclpy.shutdown()
