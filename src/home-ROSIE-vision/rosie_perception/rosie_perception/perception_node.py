#!/usr/bin/env python3
"""ROS orchestration for dual-model perception and face-only identity."""

from __future__ import annotations

import os
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

import rclpy
from cv_bridge import CvBridge
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy

from sensor_msgs.msg import CameraInfo, Image
from std_msgs.msg import String, Int32
from ament_index_python.packages import get_package_share_directory



from helpers import stamp_seconds
from identity import LazyFaceEmbedder, RegistryMixin, RecognitionCycle, IdentityMixin, RegistrationMixin
from detection import CameraMixin, DetectionPipeline, DetectionMixin, PublicationMixin, PersonPose
from objects import ObjectCatalog, ObjectsMixin, PeopleCount, PeopleCountMixin
from evidence import EvidenceBuffer, EvidenceRecorder, RequestedEvidenceMixin, package_data_dir
from send_evidence_service import SavedEvidenceSender
from find_object_action import FindObjectAction
from register_person_action import RegistrationAction
from count_object_service import CountObjectServiceMixin
from count_people_service import CountPeopleServiceMixin


CAMERA_QOS = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1,
                        reliability=ReliabilityPolicy.BEST_EFFORT)


class RosiePerceptionNode(PeopleCountMixin, IdentityMixin, RegistrationMixin, RegistryMixin, CameraMixin,
                          ObjectsMixin, DetectionMixin, PublicationMixin,
                          CountObjectServiceMixin, CountPeopleServiceMixin, RequestedEvidenceMixin, Node):
    def __init__(self):
        super().__init__('rosie_perception')
        p = self.declare_parameter

        # YOLO: intentionally no `classes` parameter. Full frame, all model classes.
        models_dir = Path(get_package_share_directory('rosie_perception')) / 'models'
        p('model', str(models_dir / 'yolo26l.pt'))
        p('custom_model', str(models_dir / 'best.pt'))
        p('custom_conf', 0.50)
        p('tracking_conf', 0.10)
        p('merge_iou', 0.60)
        p('conf', 0.50)
        p('iou', 0.50)
        p('imgsz', 640)
        p('device', '0')
        p('half', True)
        p('enable_pose', False)
        p('pose_model', str(models_dir / 'yolo26n-pose.pt'))
        p('pose_max_hz', 5.0)
        p('pose_conf', 0.5)
        p('pose_keypoint_conf', 0.5)
        p('pose_match_iou', 0.5)
        p('pose_match_margin', 0.1)
        p('tracker', str(Path(get_package_share_directory('rosie_perception')) / 'config' / 'botsort_rosie.yaml'))

        p('color_topic', '/camera/camera/color/image_raw')
        p('depth_topic', '/camera/camera/aligned_depth_to_color/image_raw')
        p('info_topic', '/camera/camera/color/camera_info')
        p('depth_max_age', 0.25)

        p('publish_image', False)
        p('image_topic', '/rosie/vision/image')
        p('detections_topic', '/rosie/vision/detections')
        p('persons_topic', '/rosie/vision/persons')
        p('poses_topic', '/rosie/vision/poses')
        p('people_count_topic', '/rosie/vision/people_count')
        p('people_count_max_age', 2.0)
        p('objects_topic', '/rosie/vision/objects')
        p('object_query_max_age', 2.0)
        p('object_catalog', str(Path(get_package_share_directory('rosie_perception')) / 'config' / 'object_catalog.yaml'))
        p('data_dir', '')
        p('log_enabled', True)
        p('log_interval_seconds', 1.0)  # Legacy option; objects are recorded only on request.
        p('log_queue_size', 64)
        p('evidence_enabled', True)
        p('evidence_receiver', '/rosie/interaction/submit_evidence')
        p('evidence_timeout', 5.0)
        p('evidence_max_age', 2.0)
        p('evidence_retry_seconds', 2.0)
        p('evidence_max_attempts', 3)
        p('evidence_queue_size', 256)

        # Names still require face recognition. Body ReID only associates tracks.
        p('identity_margin', 0.08)
        p('identity_confirmations', 2)
        p('recognition_retry_frames', 15)
        p('recognition_idle_timeout', 3.0)
        p('face_revalidate_frames', 150)
        p('max_processing_hz', 15.0)
        p('identity_misses_to_reset_candidate', 3)
        p('track_forget_frames', 240)
        p('track_grace_frames', 45)
        p('track_grace_seconds', 3.0)
        p('identity_handoff_frames', 5)

        # Body re-identification of the selected follow target (BoT-SORT ReID features).
        p('target_reid_enabled', True)
        p('target_reid_threshold', 0.75)
        p('target_reid_margin', 0.10)
        p('target_reid_frames', 3)
        p('target_reid_gallery', 30)
        p('target_reid_sample_frames', 3)

        p('enable_face', True)
        p('face_model', 'buffalo_s')
        p('face_interval', 2)
        p('face_max_per_frame', 1)
        p('face_cpu_threads', 2)
        p('face_min_person_height', 140)
        p('face_threshold', 0.60)
        p('face_min_size', 24)
        p('face_detection_threshold', 0.70)
        p('face_min_sharpness', 30.0)

        p('registration_samples', 20)
        p('registration_min_face_size', 40)
        p('registration_timeout_seconds', 60.0)
        p('people_dir', '')

        g = lambda name: self.get_parameter(name).value

        self.bridge = CvBridge()
        self.conf = float(g('conf'))
        self.iou = float(g('iou'))
        self.imgsz = int(g('imgsz'))
        self.device = str(g('device'))
        self.half = bool(g('half'))
        self.tracker = os.path.expanduser(str(g('tracker')))
        self.publish_image = bool(g('publish_image'))
        self.depth_max_age = float(g('depth_max_age'))
        self.people_counter = PeopleCount(float(g('people_count_max_age')))
        self.object_query_max_age = float(g('object_query_max_age'))
        if not math.isfinite(self.object_query_max_age) or self.object_query_max_age <= 0:
            raise ValueError('object_query_max_age deve ser positivo e finito.')

        self.identity_margin = float(g('identity_margin'))
        self.identity_confirmations = min(RecognitionCycle.LIMIT, max(1, int(g('identity_confirmations'))))
        self.recognition_idle_timeout = max(0.1, float(g('recognition_idle_timeout')))
        self.recognition_retry_frames = max(1, int(g('recognition_retry_frames')))
        self.face_revalidate_frames = max(1, int(g('face_revalidate_frames')))
        self.max_processing_hz = max(0.1, float(g('max_processing_hz')))
        self.last_processing_time = 0.0
        self.last_frame_completed = None
        self.frame_idle_seconds = 0.0
        self.identity_misses_to_reset = max(1, int(g('identity_misses_to_reset_candidate')))
        self.track_forget_frames = max(30, int(g('track_forget_frames')))
        self.track_grace_frames = max(0, int(g('track_grace_frames')))
        self.track_grace_seconds = max(0.0, float(g('track_grace_seconds')))
        self.identity_handoff_frames = max(0, int(g('identity_handoff_frames')))
        self.target_reid_enabled = bool(g('target_reid_enabled'))
        self.target_reid_threshold = float(g('target_reid_threshold'))
        self.target_reid_margin = float(g('target_reid_margin'))
        if not (-1 <= self.target_reid_threshold <= 1 and 0 <= self.target_reid_margin <= 2):
            raise ValueError('target_reid_threshold deve estar em [-1, 1] e target_reid_margin em [0, 2].')
        self.target_reid_frames = max(1, int(g('target_reid_frames')))
        self.target_reid_gallery = max(self.target_reid_min_samples, int(g('target_reid_gallery')))
        self.target_reid_sample_frames = max(1, int(g('target_reid_sample_frames')))

        self.face_interval = max(1, int(g('face_interval')))
        self.face_max_per_frame = max(1, int(g('face_max_per_frame')))
        self.face_min_h = max(32, int(g('face_min_person_height')))
        self.face_threshold = float(g('face_threshold'))
        self.registration_samples = max(4, int(g('registration_samples')))
        self.registration_min_face_size = max(1, int(g('registration_min_face_size')))
        self.registration_timeout_seconds = max(5.0, float(g('registration_timeout_seconds')))
        self.data_dir = Path(str(g('data_dir'))).expanduser() if g('data_dir') else package_data_dir()
        self.people_dir = Path(str(g('people_dir'))).expanduser() if g('people_dir') else self.data_dir / 'people'
        self.people_dir.mkdir(parents=True, exist_ok=True)
        self.object_catalog = ObjectCatalog(g('object_catalog'))
        self.evidence_max_age = float(g('evidence_max_age'))
        if not math.isfinite(self.evidence_max_age) or self.evidence_max_age <= 0:
            raise ValueError('evidence_max_age deve ser positivo e finito.')
        self.last_evidence_stamp = None
        # Frame behind the latest answers, for evidence generated on request.
        self.evidence_buffer = EvidenceBuffer()

        self.detector = DetectionPipeline(
            str(g('model')), str(g('custom_model')), self.tracker,
            conf=self.conf, custom_conf=float(g('custom_conf')),
            tracking_conf=float(g('tracking_conf')), merge_iou=float(g('merge_iou')),
            iou=self.iou, imgsz=self.imgsz, device=self.device, half=self.half)
        self.face = LazyFaceEmbedder(
            self.get_logger(), bool(g('enable_face')), str(g('face_model')),
            min_size=max(1, int(g('face_min_size'))),
            detection_threshold=float(g('face_detection_threshold')),
            min_sharpness=float(g('face_min_sharpness')),
            cpu_threads=int(g('face_cpu_threads')),
        )
        self.pose = PersonPose(
            str(g('pose_model')), device=self.device, half=self.half, imgsz=self.imgsz,
            max_hz=float(g('pose_max_hz')), confidence=float(g('pose_conf')),
            keypoint_confidence=float(g('pose_keypoint_conf')),
            match_iou=float(g('pose_match_iou')), match_margin=float(g('pose_match_margin')),
        ) if bool(g('enable_pose')) else None

        self.frame_no = 0
        self.selected_person_id = -1
        self.K = None
        self.info_size = None
        self.info_frame_id = None
        self.latest_depth = None
        self.latest_depth_stamp = None
        self.tracks: Dict[int, dict] = {}
        self._target_reset()
        self.people: Dict[int, dict] = {}
        self.registration = None
        self.disk_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="face-registry")
        self.pending_save = None
        self.create_timer(0.1, self._poll_registration_save)
        self.create_timer(0.1, self._expire_recognition_cycles)
        self.create_timer(0.1, self._expire_registration)
        self.latest_detections: List[dict] = []
        self.latest_persons: List[dict] = []
        self.latest_objects: List[dict] = []

        self._load_people()

        self.create_subscription(
            Image, str(g('depth_topic')), self.depth_cb, CAMERA_QOS
        )
        self.create_subscription(
            CameraInfo, str(g('info_topic')), self.info_cb, qos_profile_sensor_data
        )
        self.create_subscription(
            Image, str(g('color_topic')), self.image_cb, CAMERA_QOS
        )
        self.create_subscription(
            Int32, '/rosie/vision/selected_person_id', self._selected_person_cb,
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))

        self.detections_pub = self.create_publisher(String, str(g('detections_topic')), 10)
        self.persons_pub = self.create_publisher(String, str(g('persons_topic')), 10)
        self.poses_pub = self.create_publisher(String, str(g('poses_topic')), 1) if self.pose else None
        self.people_count_pub = self.create_publisher(String, str(g('people_count_topic')), 1)
        self.objects_pub = self.create_publisher(String, str(g('objects_topic')), 10)
        self.image_pub = self.create_publisher(Image, str(g('image_topic')), 1)

        self.find_object_action = FindObjectAction(self)
        self.init_count_object_service()
        self.init_count_people_service()
        self.create_timer(0.5, self._publish_people_count)
        self.registration_action = RegistrationAction(self)
        self.evidence_sender = SavedEvidenceSender(self,
            receiver=str(g('evidence_receiver')), timeout=float(g('evidence_timeout')),
            retry_seconds=float(g('evidence_retry_seconds')), max_attempts=int(g('evidence_max_attempts')),
            queue_size=int(g('evidence_queue_size')),
        ) if g('evidence_enabled') and g('log_enabled') else None
        self.evidence_recorder = EvidenceRecorder(self.data_dir / 'log',
            interval=float(g('log_interval_seconds')), queue_size=int(g('log_queue_size')),
            on_error=lambda message: self.get_logger().warning(message, throttle_duration_sec=5.),
            on_saved=self.evidence_sender.enqueue if self.evidence_sender is not None else None,
        ) if g('log_enabled') else None
        if self.evidence_recorder is not None:
            self.get_logger().info(f'Evidências locais: {self.evidence_recorder.directory}')

        self.get_logger().info(
            f'rosie_perception pronto | YOLO={self.detector.model_names} | '
            f'tracker={self.detector.tracking.tracker_type} | ReID pessoas={self.detector.tracking.with_reid} | '
            f'pose={self.pose.model_name if self.pose else "desativada"} | '
            f'identidade=ROSTO APENAS | confirmações={self.identity_confirmations} | '
            f'imagem anotada={self.publish_image}'
        )
        if self.people:
            ready = [p['name'] for p in self.people.values() if p['face'].size]
            missing = [p['name'] for p in self.people.values() if not p['face'].size]
            if ready:
                self.get_logger().info('Pessoas com rosto carregado: ' + ', '.join(ready))
            if missing:
                self.get_logger().warning(
                    'Perfis antigos SEM rosto (não serão identificados): ' + ', '.join(missing)
                    + '. Recadastre pela action RegisterPerson em /rosie/person/register.'
                )

    # --------------------------------------------------------------- callback
    def image_cb(self, msg: Image):
        now = time.monotonic()
        if now - self.last_processing_time < 1.0 / self.max_processing_hz:
            return
        self.last_processing_time = now
        # Only time without processing an image indicates a stopped stream.
        # YOLO/InsightFace latency must not look like a missing person.
        self.frame_idle_seconds = (max(0.0, now - self.last_frame_completed)
                                   if self.last_frame_completed is not None else 0.0)
        try:
            frame = self.bridge.imgmsg_to_cv2(msg, desired_encoding='bgr8')
            if frame is None or frame.size == 0:
                return
            self.frame_no += 1
            h, w = frame.shape[:2]
            self.projection_valid = (self.K is not None and self.info_size == (w, h) and
                (not msg.header.frame_id or not self.info_frame_id or msg.header.frame_id == self.info_frame_id))
            color_stamp = stamp_seconds(msg)
            depth = self._valid_depth(color_stamp)
            if depth is not None and depth.shape[:2] != frame.shape[:2]:
                depth = None

            detections = self._detect(frame, depth)

            persons = [det for det in detections if det['class_name'] == 'person']
            if self.pose is not None:
                try:
                    self.pose.update(frame, persons)
                except Exception as exc:
                    self.get_logger().error(f'Erro na pose (rastreamento continua): {exc}',
                                            throttle_duration_sec=5.0)
            tracking = getattr(self.detector, 'tracking', None)
            self._update_continuity(persons, camera_warp=getattr(tracking, 'camera_warp', None))
            self._run_reid(frame, persons)

            self._attach_identity(persons)
            self._update_target_appearance(persons)
            self._attach_face_targets(persons, depth, msg, w, h)

            objects = [det for det in detections if det['class_name'] != 'person']
            self.object_catalog.attach(objects)
            # Remove internal tuple before publishing/storing public structures.
            for det in detections:
                det.pop('bbox_tuple', None)
                det.pop('_appearance', None)

            self.latest_detections = detections
            self.latest_persons = persons
            self.latest_objects = objects
            self._observe_objects(msg.header.stamp, now)

            self.people_counter.observe(
                persons, stamp_ns=msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec,
                frame_id=msg.header.frame_id, received_at=now)
            self._publish_people_count()

            metadata = self._publish_metadata(msg, w, h, detections, persons, objects)
            # Never save a frozen/replayed old stamp as a new current observation.
            source_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
            age = (self.get_clock().now().nanoseconds-source_ns) / 1e9
            if source_ns > 0 and -.1 <= age <= self.evidence_max_age and source_ns != self.last_evidence_stamp:
                self.last_evidence_stamp = source_ns
                if self.evidence_recorder is not None:
                    self.evidence_recorder.observe(frame, metadata, now=now)
                    self.evidence_buffer.observe(frame, msg.header, metadata, now=now)
            # With pose enabled, show only sampled frames, never stale skeletons.
            if self.publish_image and (self.pose is None or self.pose.sampled):
                self._publish_annotated(frame, msg, detections)
            self._cleanup_tracks()

        except Exception as exc:
            self.get_logger().error(f'Erro no perception node: {exc}', throttle_duration_sec=5.0)
        finally:
            self.last_frame_completed = time.monotonic()

    def _cleanup_tracks(self):
        stale = [
            tid for tid, state in self.tracks.items()
            if self.frame_no - int(state['last_seen']) > self.track_forget_frames
        ]
        for tid in stale:
            self.tracks.pop(tid, None)

    def destroy_node(self):
        recorder = getattr(self, 'evidence_recorder', None)
        if recorder is not None:
            recorder.close()
        sender = getattr(self, 'evidence_sender', None)
        if sender is not None:
            sender.close()
        self.disk_worker.shutdown(wait=True)
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = RosiePerceptionNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
