"""ROS service/topic integration probe; run in an isolated domain after build."""
import json
import time
import sys
from pathlib import Path

import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy
from std_msgs.msg import String, Int32
from rosie_vision_interfaces.srv import FollowPerson, StopFollowing
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from follow_person_node import FollowPersonNode


def main():
    rclpy.init()
    node = FollowPersonNode()
    peer = Node('selection_probe')
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    executor.add_node(peer)
    observed = []
    peer.create_subscription(Int32, '/rosie/vision/selected_person_id',
                             lambda msg: observed.append(msg.data),
                             QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    publisher = peer.create_publisher(String, '/rosie/vision/persons', 10)
    follow = peer.create_client(FollowPerson, '/rosie/vision/follow_person')
    stop = peer.create_client(StopFollowing, '/rosie/vision/stop_following')

    def until(predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.05)
        assert predicate(), 'ROS timeout'

    def call(client, request):
        future = client.call_async(request)
        until(future.done)
        response = future.result()
        assert response.success, response.message
        return response

    def emit(people):
        before = node.received
        publisher.publish(String(data=json.dumps({'width': 640, 'persons': [
            {'track_id': tid, 'center': {'x': x}, 'distance_m': 1.0 if tid == 7 else 2.0} for tid, x in people]})))
        until(lambda: node.received != before)

    try:
        until(lambda: follow.service_is_ready() and stop.service_is_ready()
              and publisher.get_subscription_count() > 0 and observed)
        assert observed[-1] == -1
        assert FollowPerson.Request().id == -1, 'Empty request must mean automatic'
        response = call(follow, FollowPerson.Request(id=0))
        assert response.selected_id == 0
        emit([(8, 320)])
        assert node.selection.selected_id == 0
        emit([(7, 310), (8, 80)])
        response = call(follow, FollowPerson.Request())
        assert response.selected_id == 7
        until(lambda: observed[-1] == 7)
        emit([])
        emit([(98, 320)])
        assert node.selection.selected_id == 7
        call(stop, StopFollowing.Request())
        until(lambda: observed[-1] == -1)
        emit([])
        assert call(follow, FollowPerson.Request()).selected_id == -1
        assert node.selection.waiting
        emit([(98, 320)])
        until(lambda: observed[-1] == 98)
        emit([])
        call(follow, FollowPerson.Request())
        call(stop, StopFollowing.Request())
        emit([(9, 320)])
        assert node.selection.selected_id == -1 and not node.selection.waiting
        # Old services and motion interfaces must not be exposed by this node.
        assert not any('follow_person_by_id' in name
                       for name, _ in node.get_service_names_and_types())
        publishers = {name for name, _ in node.get_publisher_names_and_types_by_node(
            'follow_person', '/')}
        assert publishers <= {'/rosout', '/parameter_events', '/rosie/vision/selected_person_id',
                                '/rosie/vision/eyes_target',
                                '/rosie/vision/selected_person_position_camera',
                                '/rosie/vision/selected_person_position',
                                '/rosie/vision/selected_person_marker', '/cmd_vel',
                                '/rosie/vision/centering_status', '/rosie/navigation/approach_goal',
                                '/rosie/navigation/target_position', '/rosie/navigation/approach_marker',
                                '/rosie/navigation/approach_status', '/navigate_to_pose/_action/feedback',
                                '/navigate_to_pose/_action/status'}
        # Same ROS service now supports confirmed names and automatic ID handoff.
        response = call(follow, FollowPerson.Request(name=' Ricardo '))
        assert response.selected_id == -1 and node.selection.waiting
        def emit_named(tid, name='Ricardo', identified=True):
            before = node.received
            publisher.publish(String(data=json.dumps({'width': 640, 'persons': [{
                'track_id': tid, 'name': name, 'identified': identified,
                'center': {'x': 320}, 'distance_m': .7}]})))
            until(lambda: node.received != before)
        emit_named(1)
        until(lambda: observed[-1] == 1)
        emit([])
        assert node.selection.selected_id == 1 and node.selection.usable_id == -1
        emit_named(1, 'Ana')
        assert node.selection.usable_id == -1
        emit_named(98, identified=False)
        assert node.selection.usable_id == -1
        emit_named(98, 'ricardo')
        until(lambda: observed[-1] == 98)
        assert node.selection.usable_id == 98
        call(stop, StopFollowing.Request())
        emit_named(99)
        assert node.selection.selected_id == -1 and not node.selection.name
        print('PASS: name selection, disappearance, wrong/recycled ID, recognition on new ID, nearest, explicit ID and stop.')
    finally:
        executor.remove_node(peer)
        executor.remove_node(node)
        peer.destroy_node()
        node.destroy_node()
        executor.shutdown()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
