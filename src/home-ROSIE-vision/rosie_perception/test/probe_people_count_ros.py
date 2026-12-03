"""Exercise the production image callback, ROS count service and telemetry topic.

Synthetic detector output, no models, camera driver or motion nodes.
Run only in an isolated ROS domain with ROS_LOCALHOST_ONLY=1.
"""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import String
from rosie_vision_interfaces.srv import CountPeople

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from perception_node import RosiePerceptionNode


class Detector:
    model_names = ['synthetic probe']
    tracking = SimpleNamespace(tracker_type='synthetic', with_reid=False)

    def __init__(self, *args, **kwargs):
        self.rows = []

    def detect(self, frame):
        return copy.deepcopy(self.rows)


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89', 'Use ROS_DOMAIN_ID=89'
    assert os.environ.get('ROS_LOCALHOST_ONLY') == '1', 'Use ROS_LOCALHOST_ONLY=1'
    with tempfile.TemporaryDirectory(prefix='rosie_count_probe_') as people_dir:
        rclpy.init(args=['--ros-args', '-p', 'enable_face:=false', '-p',
                        f'people_dir:={people_dir}', '-p', 'max_processing_hz:=1000.0',
                        '-p', 'people_count_max_age:=0.6'])
        with patch('perception_node.DetectionPipeline', Detector):
            node = RosiePerceptionNode()
        client_node = Node('people_count_probe')
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        executor.add_node(client_node)
        topic_results = []
        client_node.create_subscription(String, '/rosie/vision/people_count',
                                        lambda msg: topic_results.append(json.loads(msg.data)), 10)
        client = client_node.create_client(CountPeople, '/rosie/vision/count_people')

        def until(predicate, timeout=3.):
            deadline = time.monotonic() + timeout
            while not predicate() and time.monotonic() < deadline:
                executor.spin_once(timeout_sec=.02)
            assert predicate(), 'ROS result timeout'

        def count():
            future = client.call_async(CountPeople.Request())
            until(future.done)
            return future.result()

        def frame():
            msg = node.bridge.cv2_to_imgmsg(np.zeros((240, 320, 3), dtype=np.uint8), 'bgr8')
            msg.header.stamp = node.get_clock().now().to_msg()
            msg.header.frame_id = 'count_probe_camera'
            before = node.frame_no
            node.image_cb(msg)
            assert node.frame_no == before + 1

        try:
            assert client.wait_for_service(timeout_sec=3.)
            assert count().count == -1  # No image is not an empty scene.
            node.detector.rows = [
                dict(class_name='person', track_id=1, confidence=.9, bbox_tuple=(10, 20, 80, 220)),
                dict(class_name='person', track_id=None, confidence=.9, bbox_tuple=(120, 20, 190, 220)),
                dict(class_name='bottle', track_id=3, confidence=.9, bbox_tuple=(250, 20, 280, 70)),
            ]
            frame()
            result = count()
            assert (result.count, result.identified_count, result.unknown_count) == (2, 0, 2)
            until(lambda: any(p['success'] and p['count'] == 2 for p in topic_results))
            assert len(node.latest_detections) == 3
            assert all(p['distance_m'] is None for p in node.latest_persons)

            node.people[42] = dict(id=42, name='Ricardo', face=np.empty((0,)))
            node._lock_identity(1, 42, .9, 'face')
            frame()
            result = count()
            assert (result.count, result.identified_count, result.unknown_count) == (2, 1, 1)

            node.detector.rows = []
            frame()
            assert 1 in node.tracks  # Retained tracks must not enter the count.
            result = count()
            assert result.success and result.count == 0
            topic_results.clear()
            until(lambda: any(not p['success'] and p['count'] == -1 for p in topic_results))
            assert not count().success
            frame()
            assert count().success
            print('PASS: image pipeline, counts without ID/depth/face, identity, retained tracks, '
                  'ROS service/telemetry topic, stale stream and recovery.')
        finally:
            executor.shutdown()
            node.disk_worker.shutdown(wait=True)
            client_node.destroy_node()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
