"""Offline integration: actual detector + BoT-SORT/ReID + pose + ROS serialization.

No ROS node, subscriptions, camera, motor or navigation commands are created.
Run after sourcing ROS and the workspace, with the workspace Python environment.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import cv2
from cv_bridge import CvBridge
from sensor_msgs.msg import Image
from ultralytics.utils import ASSETS

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / 'rosie_perception'))
from detection import DetectionPipeline, PersonPose, PublicationMixin


class Publisher:
    def publish(self, message): self.message = message


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', default='0')
    args = parser.parse_args()
    frame = cv2.imread(str(ASSETS / 'bus.jpg'))
    assert frame is not None
    pipeline = DetectionPipeline('yolo26l.pt', 'best.pt',
        PACKAGE / 'config/botsort_rosie.yaml', device=args.device, half=args.device != 'cpu')
    pose = PersonPose(str(PACKAGE / 'models/yolo26n-pose.pt'),
                      device=args.device, half=args.device != 'cpu')
    timings = []
    for step in range(4):
        start = time.perf_counter()
        detections = pipeline.detect(frame)
        persons = [p for p in detections if p['class_name'] == 'person']
        ids = [p['track_id'] for p in persons]
        pose.update(frame, persons, now=float(step))
        assert [p['track_id'] for p in persons] == ids
        matched = [p for p in persons if p['pose'] is not None]
        assert matched, 'No pose matched any real tracked person'
        assert all(len(p['pose']['keypoints']) == 17 for p in matched)
        timings.append(dict(total_ms=round((time.perf_counter() - start) * 1000, 2),
                            pose_ms=round(pose.processing_ms, 2)))

    # Exercise the real publisher code, without creating any ROS entities.
    publisher = PublicationMixin()
    publisher.pose = pose
    publisher.projection_valid = False
    publisher.bridge = CvBridge()
    publisher.identity_confirmations = 2
    for name in ('detections', 'persons', 'objects', 'poses', 'image'):
        setattr(publisher, name + '_pub', Publisher())
    source = Image()
    source.header.frame_id = 'offline_camera'
    source.header.stamp.sec = 123
    for det in detections:
        det['bbox'] = dict(zip(('x1', 'y1', 'x2', 'y2'), det.pop('bbox_tuple')))
    objects = [d for d in detections if d['class_name'] != 'person']
    publisher._publish_metadata(source, frame.shape[1], frame.shape[0], detections, persons, objects)
    payload = json.loads(publisher.poses_pub.message.data)
    assert payload['stamp']['sec'] == 123
    assert [p['track_id'] for p in payload['persons']] == ids
    assert any(p['pose'] for p in json.loads(publisher.persons_pub.message.data)['persons'])
    publisher._publish_annotated(frame, source, detections)
    assert publisher.image_pub.message.header == source.header
    preview = publisher.bridge.imgmsg_to_cv2(publisher.image_pub.message, 'bgr8')
    cv2.imwrite('/tmp/rosie_perception_pose_preview.jpg', preview)
    report = dict(device=str(pose.model.predictor.model.device),
                  people=len(persons), matched=len(matched), ids=ids, timings=timings,
                  preview='/tmp/rosie_perception_pose_preview.jpg')
    print(json.dumps(report, indent=2))
    assert args.device == 'cpu' or report['device'].startswith('cuda')


if __name__ == '__main__':
    main()
