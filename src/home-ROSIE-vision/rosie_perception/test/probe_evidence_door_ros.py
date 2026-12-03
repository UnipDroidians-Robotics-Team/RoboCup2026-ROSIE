"""Real ROS endpoints with synthetic RGB/depth and an Interaction test receiver.

No hardware, navigation or user profiles. Use ROS_DOMAIN_ID=229 and
ROS_LOCALHOST_ONLY=1; every node lives in this process.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
import rclpy
from rclpy.action import ActionClient
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from cv_bridge import CvBridge
from sensor_msgs.msg import Image
from rosie_evidence_interfaces.srv import SubmitEvidence
from rosie_vision_interfaces.action import WaitForDoorOpen
from rosie_vision_interfaces.srv import CountObject, CountPeople

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from perception_node import RosiePerceptionNode
from door_node import DoorNode


class Detector:
    model_names = ['synthetic']
    tracking = SimpleNamespace(tracker_type='synthetic', with_reid=False)

    def __init__(self, *args, **kwargs):
        pass

    def detect(self, frame):
        return [dict(class_name='person', class_id=0, track_id=7, confidence=.95, bbox_tuple=(5,5,45,95)),
                dict(class_name='bottle', class_id=39, track_id=8, confidence=.9, bbox_tuple=(55,5,95,95))]


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '229' and os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    with tempfile.TemporaryDirectory(prefix='rosie_evidence_probe_') as directory:
        catalog = Path(directory)/'catalog.yaml'
        catalog.write_text('classes: [Drinks]\nobjects: {bottle: {name: bottle, class: drinks}}\n')
        rclpy.init(args=['--ros-args', '-p', f'data_dir:={directory}', '-p', 'enable_face:=false',
                        '-p', 'log_interval_seconds:=0.3', '-p', 'evidence_enabled:=true',
                        '-p', f'object_catalog:={catalog}'])
        with patch('perception_node.DetectionPipeline', Detector):
            vision = RosiePerceptionNode()
        door, peer = DoorNode(), Node('interaction_test_receiver')
        executor = SingleThreadedExecutor()
        for node in (vision, door, peer):
            executor.add_node(node)
        bridge, received = CvBridge(), []

        def receive(request, response):
            received.append(request)
            response.success, response.message = True, 'persisted'
            return response

        receiver = peer.create_service(SubmitEvidence, '/rosie/interaction/submit_evidence', receive)
        door_client = ActionClient(peer, WaitForDoorOpen, '/rosie/vision/wait_for_door_open')
        count_object = peer.create_client(CountObject, '/rosie/vision/count_object')
        count_people = peer.create_client(CountPeople, '/rosie/vision/count_people')
        color = peer.create_publisher(Image, '/camera/camera/color/image_raw', qos_profile_sensor_data)
        depth = peer.create_publisher(Image, '/camera/camera/aligned_depth_to_color/image_raw', qos_profile_sensor_data)
        distance = [1.]

        def publish():
            header = peer.get_clock().now().to_msg()
            for pub, image, encoding in (
                    (color, np.full((100,100,3), 80, np.uint8), 'bgr8'),
                    (depth, np.full((100,100), distance[0], np.float32), '32FC1')):
                msg = bridge.cv2_to_imgmsg(image, encoding=encoding)
                msg.header.stamp, msg.header.frame_id = header, 'camera_color_optical_frame'
                pub.publish(msg)

        timer = peer.create_timer(.05, publish)

        def wait(condition, seconds=5.):
            deadline = time.monotonic()+seconds
            while not condition() and time.monotonic() < deadline:
                executor.spin_once(timeout_sec=.01)
            assert condition(), 'ROS response timed out'

        def call(client, request):
            wait(client.service_is_ready)
            future = client.call_async(request)
            wait(future.done)
            return future.result()

        def saved_file(payload):
            # Labels are descriptive now; the sidecar's evidence_id names the file.
            for sidecar in (Path(directory)/'log/log_1').rglob('*.json'):
                if json.loads(sidecar.read_text())['evidence_id'] == payload.evidence_id:
                    return sidecar.with_suffix('.jpg')
            raise AssertionError(f'No saved file for {payload.label}')

        try:
            wait(lambda: len(vision.latest_objects) == 1 and vision.frame_no >= 10)
            assert not received and not list((Path(directory)/'log/log_1').rglob('*.jpg')), \
                'A visible object nobody asked for must not be saved or sent'
            print('PASS visible but unrequested objects and unknown people create no evidence')

            counted = call(count_object, CountObject.Request(query='bottle'))
            assert counted.success and counted.count == 1
            wait(lambda: bool(received))
            payload = received[0]
            saved = Path(directory)/'log/log_1/objects'/f'{payload.label}.jpg'
            data = json.loads(saved.with_suffix('.json').read_text())
            assert payload.evidence_id == data['evidence_id']
            assert payload.kind == 'object' and payload.annotated
            # The official class of the catalog, not the detector class.
            assert list(payload.classes) == ['Drinks'] == data['classes']
            assert list(payload.names) == data['names'] == ['bottle']
            assert list(payload.ids) == [f'{vision.object_catalog.session_id}:39:8']
            assert bytes(payload.image.data) == saved.read_bytes()
            assert payload.image.header.stamp.sec == data['stamp']['sec']
            assert payload.image.header.stamp.nanosec == data['stamp']['nanosec']
            decoded = cv2.imdecode(np.frombuffer(payload.image.data, np.uint8), cv2.IMREAD_COLOR)
            assert np.array_equal(decoded, cv2.imread(str(saved)))
            assert np.std(decoded) > 0, 'Image must include annotations'
            print('PASS CountObject request saves and submits the counted crop with name, class and ID')

            people_log = Path(directory)/'log/log_1/people'
            assert not list(people_log.iterdir()), 'Unknown people must not create evidence files'
            # Exercise the real identity-confirmation -> metadata -> recorder path,
            # supplying only the facial match rather than running a face model.
            vision.people[1] = dict(id=1, name='Ricardo', face=np.ones((1, 512), np.float32))
            confirmation = [False]

            def recognize(frame, persons):
                if confirmation[0] and any(p['track_id'] == 7 for p in persons):
                    confirmation[0] = False
                    assert vision._lock_identity(7, 1, .652, 'face')

            vision._run_reid = recognize
            confirmation[0] = True
            wait(lambda: (people_log/'ricardo-01.json').exists())
            wait(lambda: vision.latest_persons[0]['identity_state'] == 'temporarily_without_face')
            assert len(list(people_log.glob('*.jpg'))) == 1
            confirmation[0] = True
            wait(lambda: (people_log/'ricardo-02.json').exists())
            wait(lambda: sum(p.kind == 'person' for p in received) == 2)
            for payload in (p for p in received if p.kind == 'person'):
                assert bytes(payload.image.data) == saved_file(payload).read_bytes()
                assert payload.label == 'Personal Recognition: Ricardo'
                assert (list(payload.names), list(payload.classes), list(payload.ids)) == (['Ricardo'], ['person'], ['7'])
            print('PASS only named confirmations save and submit people; received crops exactly match disk')

            people = call(count_people, CountPeople.Request())
            assert people.success and people.count == 1
            wait(lambda: any(p.label == 'Personal Recognition: crowd' for p in received))
            crowd = next(p for p in received if p.label == 'Personal Recognition: crowd')
            assert crowd.kind == 'person' and crowd.annotated
            assert len(crowd.names) == len(crowd.classes) == len(crowd.ids) == people.count
            assert (list(crowd.names), list(crowd.classes), list(crowd.ids)) == (['Ricardo'], ['person'], ['7'])
            assert saved_file(crowd).name == 'personal-recognition-crowd-01.jpg'
            assert cv2.imdecode(np.frombuffer(crowd.image.data, np.uint8), cv2.IMREAD_COLOR).shape == (100, 100, 3)
            print('PASS CountPeople submits the whole counted frame with one named entry per person')

            wait(door_client.server_is_ready)
            feedback = []
            future = door_client.send_goal_async(WaitForDoorOpen.Goal(timeout_seconds=6.),
                feedback_callback=lambda msg: feedback.append(msg.feedback.state))
            wait(future.done)
            handle = future.result()
            assert handle.accepted
            result = handle.get_result_async()
            wait(lambda: 'CLOSED' in feedback)
            distance[0] = 0.  # Missing depth must not complete opening.
            wait(lambda: feedback[-1] == 'UNKNOWN')
            assert not result.done()
            distance[0] = 3.
            wait(result.done)
            assert result.result().result.success and result.result().result.code == 'OPEN'
            print('PASS real WaitForDoorOpen: CLOSED -> missing depth -> OPEN')

            future = door_client.send_goal_async(WaitForDoorOpen.Goal())
            wait(future.done)
            handle = future.result()
            wait(handle.cancel_goal_async().done)
            result = handle.get_result_async()
            wait(result.done)
            assert result.result().result.code == 'CANCELED'
            print('PASS real door action cancellation')
            # Drain the saved-image queue with the ROS executor still running.
            timer.cancel()
            vision.evidence_recorder.close()
            wait(lambda: vision.evidence_sender.current is None and vision.evidence_sender.queue.empty(), seconds=10.)
            saved_images = list((Path(directory)/'log/log_1').rglob('*.jpg'))
            assert sum(p.kind == 'object' for p in received) == 1, 'Only the requested object may be submitted'
            assert len(list((Path(directory)/'log/log_1/objects').glob('*.jpg'))) == 1
            assert len(received) == len(saved_images)
            assert len({p.evidence_id for p in received}) == len(received)
            for payload in received:
                assert bytes(payload.image.data) == saved_file(payload).read_bytes()
                assert len(payload.names) == len(payload.classes) == len(payload.ids) >= 1 and all(payload.ids)
            print('PASS every saved image submitted once with a distinct ID and identical bytes')
        finally:
            timer.cancel()
            vision.destroy_node()
            directory = Path(directory)/'log/log_1'
            assert sorted(p.name for p in (directory/'people').glob('*.jpg')) == [
                'personal-recognition-crowd-01.jpg', 'ricardo-01.jpg', 'ricardo-02.jpg']
            assert [p.name for p in (directory/'objects').glob('*.jpg')] == ['bottle-01.jpg']
            print('PASS perception pipeline saved numbered crops in temporary session')
            door.destroy_node()
            peer.destroy_node()
            executor.shutdown()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
