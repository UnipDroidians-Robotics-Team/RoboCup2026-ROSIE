"""Real action/service transport with synthetic images; no models or motion.

Run with ROS_DOMAIN_ID=218 and ROS_LOCALHOST_ONLY=1.
"""
import copy
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import rclpy
from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rosie_vision_interfaces.action import FindObject
from rosie_vision_interfaces.srv import CountObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from perception_node import RosiePerceptionNode


class Detector:
    model_names = ['synthetic objects']
    tracking = SimpleNamespace(tracker_type='synthetic', with_reid=False)

    def __init__(self, *args, **kwargs):
        self.rows = []

    def detect(self, frame):
        return copy.deepcopy(self.rows)


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '218'
    assert os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    with tempfile.TemporaryDirectory(prefix='rosie_objects_probe_') as directory:
        rclpy.init(args=['--ros-args', '-p', 'enable_face:=false', '-p',
                        f'people_dir:={directory}', '-p', 'max_processing_hz:=1000.0',
                        '-p', 'object_query_max_age:=0.5',
                        # Old parameter overrides must not restore the command channel.
                        '-p', 'command_topic:=/probe/legacy_command',
                        '-p', 'command_result_topic:=/probe/legacy_result'])
        with patch('perception_node.DetectionPipeline', Detector):
            node = RosiePerceptionNode()
        peer = Node('object_queries_probe')
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        executor.add_node(peer)
        action = ActionClient(peer, FindObject, '/rosie/vision/find_object')
        count = peer.create_client(CountObject, '/rosie/vision/count_object')
        feedback = []

        def wait(predicate, seconds=4.):
            deadline = time.monotonic() + seconds
            while not predicate() and time.monotonic() < deadline:
                executor.spin_once(timeout_sec=.01)
            assert predicate(), 'Timed out waiting for ROS response'

        def response(future):
            wait(future.done)
            return future.result()

        def send(**kwargs):
            feedback.clear()
            return response(action.send_goal_async(FindObject.Goal(**dict(
                dict(query='garrafa', timeout_seconds=1.), **kwargs)),
                feedback_callback=lambda msg: feedback.append(msg.feedback)))

        def count_objects(**kwargs):
            return response(count.call_async(CountObject.Request(**dict(dict(query='garrafa'), **kwargs))))

        def frame(rows, old=False):
            node.detector.rows = rows
            msg = node.bridge.cv2_to_imgmsg(np.zeros((100, 200, 3), dtype=np.uint8), 'bgr8')
            msg.header.stamp = node.get_clock().now().to_msg()
            if old:
                msg.header.stamp.sec -= 10
            msg.header.frame_id = 'object_probe_camera'
            previous = node.frame_no
            node.image_cb(msg)
            assert node.frame_no == previous + 1

        bottles = [dict(class_name='bottle', confidence=.9, track_id=None, bbox_tuple=(10, 10, 30, 80)),
                   dict(class_name='bottle', confidence=.6, track_id=None, bbox_tuple=(50, 10, 70, 80))]
        try:
            wait(lambda: action.server_is_ready() and count.service_is_ready())
            subscriptions = dict(peer.get_subscriber_names_and_types_by_node(node.get_name(), node.get_namespace()))
            publications = dict(peer.get_publisher_names_and_types_by_node(node.get_name(), node.get_namespace()))
            assert '/camera/camera/color/image_raw' in subscriptions
            assert '/rosie/vision/objects' in publications
            assert not {'/rosie/vision/command', '/probe/legacy_command'} & subscriptions.keys()
            assert not {'/rosie/vision/command_result', '/probe/legacy_result'} & publications.keys()
            assert not node.has_parameter('command_topic')
            assert not node.has_parameter('command_result_topic')
            assert count_objects().count == -1
            assert not send(query=' ').accepted
            handle = send(timeout_seconds=2.)
            assert handle.accepted
            wait(lambda: any(f.state == 'WAITING_FRAME' for f in feedback))
            assert not send().accepted  # A concurrent goal cannot replace the active one.
            frame([])
            wait(lambda: any(f.state == 'SEARCHING' for f in feedback))
            assert count_objects().count == 0
            frame(bottles)
            result = response(handle.get_result_async())
            assert result.status == GoalStatus.STATUS_SUCCEEDED and result.result.success
            assert result.result.found and result.result.distance_m == -1.
            assert result.result.class_name == 'bottle'
            assert count_objects().count == 2
            assert count_objects(min_confidence=.8).count == 1
            assert not count_objects(min_confidence=-1.).success
            services = dict(peer.get_service_names_and_types())
            assert '/rosie/vision/find_object' not in services  # Only the action remains.

            frame(bottles, old=True)
            assert count_objects().count == -1
            handle = send(timeout_seconds=.2)
            result = response(handle.get_result_async())
            assert result.status == GoalStatus.STATUS_ABORTED and result.result.code == 'TIMEOUT'

            frame([])
            handle = send(timeout_seconds=.2)
            result = response(handle.get_result_async())
            assert result.status == GoalStatus.STATUS_ABORTED and result.result.code == 'NOT_FOUND'

            handle = send()
            assert response(handle.cancel_goal_async()).goals_canceling
            result = response(handle.get_result_async())
            assert result.status == GoalStatus.STATUS_CANCELED and result.result.code == 'CANCELED'

            print('PASS: production image callback, FindObject action goal/feedback/result, '
                  'rejection, timeout, not found, cancellation, CountObject service, '
                  'confidence/aliases, stale images, legacy service and no command topics.')
        finally:
            executor.shutdown()
            node.disk_worker.shutdown(wait=True)
            action.destroy()
            peer.destroy_node()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
