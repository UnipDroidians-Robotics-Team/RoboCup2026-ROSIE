"""YOLO: detecção, tracking, pose, câmera e publicação.

Agrupa os antigos módulos: tracking, detection, person_pose, camera, publication.
"""
from __future__ import annotations

import math
import time
import numpy as np
import yaml
import cv2
import json
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from helpers import normalize_object_name, stamp_seconds
from typing import Optional, Tuple
from depth import person_depth_sample
from std_msgs.msg import String


# ---------------------------------------------------------------------------
# tracking
# Classwise BoT-SORT with person ReID; ByteTrack remains an A/B baseline.
# ---------------------------------------------------------------------------

class ClasswiseTracker:
    def __init__(self, class_ids, config, detection_conf, *, device='cpu'):
        from ultralytics.engine.results import Boxes
        from ultralytics.trackers.byte_tracker import BYTETracker
        from ultralytics.trackers.bot_sort import BOTSORT

        self.boxes_type = Boxes
        config = Path(config).expanduser().resolve()
        with config.open() as stream:
            options = yaml.safe_load(stream)
        self.tracker_type = options.get('tracker_type')
        if self.tracker_type not in ('bytetrack', 'botsort'):
            raise ValueError('Use tracker_type: botsort ou bytetrack.')
        low, high, new = (float(options[key]) for key in
                          ('track_low_thresh', 'track_high_thresh', 'new_track_thresh'))
        if not 0 <= detection_conf <= low < high <= new <= 1:
            raise ValueError('Exige tracking_conf <= track_low_thresh < track_high_thresh <= new_track_thresh <= 1.')
        if int(options['track_buffer']) < 1:
            raise ValueError('track_buffer deve ser positivo.')
        self.recovery_frames = int(options.get('lost_recovery_frames', 45))
        self.recovery_seconds = float(options.get('lost_recovery_seconds', 3.0))
        self.recovery_iou = float(options.get('lost_recovery_iou', .6))
        if (not 1 <= self.recovery_frames <= int(options['track_buffer'])
                or not math.isfinite(self.recovery_seconds) or self.recovery_seconds <= 0
                or not .5 <= self.recovery_iou <= 1.):
            raise ValueError('Janela/IoU de recuperação de tracking inválida.')
        self.person_classes = {cid for cid, name in class_ids.items() if name == 'person'}
        self.with_reid = self.tracker_type == 'botsort' and options.get('with_reid', False)
        if self.tracker_type == 'botsort':
            if type(options.get('with_reid')) is not bool:
                raise ValueError('with_reid deve ser booleano.')
            for key in ('proximity_thresh', 'appearance_thresh'):
                if not 0 <= float(options[key]) <= 1:
                    raise ValueError(f'{key} deve estar entre 0 e 1.')
            # This pipeline merges two detectors and does not supply native YOLO
            # features. "auto" would silently run without appearance embeddings.
            if self.with_reid:
                model = str(options.get('model', '')).strip()
                if not model or model == 'auto':
                    raise ValueError('ReID exige um modelo local explícito; model: auto não é suportado.')
                model_path = Path(model).expanduser()
                if not model_path.is_absolute():
                    model_path = config.parent / model_path
                if not model_path.is_file():
                    raise FileNotFoundError(f'Modelo ReID não encontrado: {model_path}')
                options['model'] = str(model_path.resolve())
            # BOTSORT passes this directly to torch.device, unlike YOLO's "0".
            options['device'] = f'cuda:{device}' if str(device).isdigit() else str(device)
        # Instantiate all trackers before updating any: Ultralytics constructors
        # reset a shared internal ID counter. No trackers are created mid-stream.
        self.trackers = {}
        for cid in class_ids:
            class_options = dict(options)
            if self.tracker_type == 'botsort':
                # Body appearance is meaningful for people. Avoid allocating a
                # ReID network or computing optical flow for every object class.
                class_options['with_reid'] = self.with_reid and cid in self.person_classes
                if cid not in self.person_classes:
                    class_options['gmc_method'] = 'none'
                self.trackers[cid] = BOTSORT(SimpleNamespace(**class_options))
            else:
                self.trackers[cid] = BYTETracker(SimpleNamespace(**class_options))
        self.public_ids = {}
        self.next_id = count(1)
        self.last_observed = {}
        # Camera motion between the last two processed frames, as estimated by
        # BoT-SORT's own GMC for people (2x3 affine; None when unavailable).
        self.camera_warp = None
        for cid in self.person_classes:
            gmc = getattr(self.trackers[cid], 'gmc', None)
            if gmc is not None and getattr(gmc, 'method', None) is not None:
                gmc.apply = self._capture_warp(gmc.apply)

    def _capture_warp(self, apply):
        def capture(raw_frame, detections=None):
            warp = apply(raw_frame, detections)
            self.camera_warp = np.array(warp, dtype=np.float64)
            return warp
        return capture

    @staticmethod
    def _overlap(a, b):
        intersection = max(0., min(a[2], b[2]) - max(a[0], b[0])) * max(
            0., min(a[3], b[3]) - max(a[1], b[1]))
        area_a = max(0., a[2]-a[0]) * max(0., a[3]-a[1])
        area_b = max(0., b[2]-b[0]) * max(0., b[3]-b[1])
        return (intersection / max(1e-9, area_a + area_b - intersection),
                intersection / max(1e-9, min(area_a, area_b)))

    def _recover_weak_person(self, cid, tracker, boxes, tracks, now, frame):
        """Reobserve an existing lost track; never invent a box or a new ID.

        ByteTrack's low-score association only considers active tracks. A brief
        miss therefore strands a turned/distant person until a strong detection.
        Reuse its normal Kalman reactivation only for an isolated, tight match.
        """
        if cid not in self.person_classes or not tracker.lost_stracks:
            return tracks, set()
        rows = boxes.data
        used = {int(t[-1]) for t in tracks}
        pool = list(tracker.tracked_stracks) + list(tracker.lost_stracks)
        recovered = []
        recovered_indices = set()
        for track in list(tracker.lost_stracks):
            seen = self.last_observed.get((cid, track.track_id))
            if (seen is None or not 0 <= now - seen <= self.recovery_seconds
                    or tracker.frame_id - track.end_frame > self.recovery_frames):
                continue
            predicted = track.xyxy
            # Reject even partial competition with another person's trajectory
            # or detector box. A nearby detection is not sufficient evidence.
            candidates = [i for i, row in enumerate(rows)
                          if self._overlap(predicted, row[:4])[1] > .15]
            if len(candidates) != 1:
                continue
            index = candidates[0]
            row = rows[index]
            if (index in used or not tracker.args.track_low_thresh < row[4] < tracker.args.track_high_thresh
                    or self._overlap(predicted, row[:4])[0] < self.recovery_iou
                    or any(other is not track and self._overlap(other.xyxy, row[:4])[1] > .15
                           for other in pool)):
                continue
            measurement = tracker.init_track(boxes[[index]], frame)[0]
            if self.with_reid:
                # The extra low-confidence recovery must not bypass ReID. Require
                # valid, matching body embeddings as well as the geometric gate.
                old_feature = getattr(track, 'smooth_feat', None)
                new_feature = getattr(measurement, 'curr_feat', None)
                if old_feature is None or new_feature is None:
                    continue
                similarity = float(np.dot(old_feature, new_feature))
                # Same acceptance rule as BoT-SORT's association, which rejects
                # (1 - cos) / 2 > 1 - appearance_thresh, i.e. cos < 2*thresh - 1.
                if not math.isfinite(similarity) or similarity < 2. * tracker.appearance_thresh - 1.:
                    continue
            measurement.idx = index
            track.re_activate(measurement, tracker.frame_id, new_id=False)
            tracker.lost_stracks.remove(track)
            tracker.tracked_stracks.append(track)
            recovered.append(track.result)
            used.add(index)
            recovered_indices.add(index)
        if recovered:
            recovered = np.asarray(recovered, dtype=np.float32)
            tracks = np.concatenate((tracks, recovered)) if len(tracks) else recovered
        return tracks, recovered_indices

    def update(self, detections, shape, frame=None):
        if self.tracker_type == 'botsort' and (
                not isinstance(frame, np.ndarray) or frame.ndim != 3
                or frame.shape[2] != 3 or frame.shape[:2] != tuple(shape)):
            raise ValueError('BoT-SORT exige o frame BGR correspondente às detecções.')
        rows = np.asarray([(*d['bbox_tuple'], d['confidence'], d['class_id'])
                           for d in detections], dtype=np.float32).reshape(-1, 6)
        alive = set()
        now = time.monotonic()
        self.camera_warp = None
        for cid, tracker in self.trackers.items():
            indices = np.flatnonzero(rows[:, 5] == cid)
            # Empty frames must age active/lost tracks, including occlusions.
            if not len(indices) and not (tracker.tracked_stracks or tracker.lost_stracks):
                continue
            boxes = self.boxes_type(rows[indices], shape)
            tracks = tracker.update(boxes, img=frame)
            tracks, recovered_indices = self._recover_weak_person(cid, tracker, boxes, tracks, now, frame)
            # Body appearance of this frame's observation (people with ReID only).
            features = ({t.track_id: t.curr_feat for t in tracker.tracked_stracks
                         if getattr(t, 'curr_feat', None) is not None}
                        if self.with_reid and cid in self.person_classes else {})
            for track in tracks:
                key = (cid, int(track[4]))
                self.last_observed[key] = now
                if key not in self.public_ids:
                    self.public_ids[key] = next(self.next_id)
                detection = detections[indices[int(track[-1])]]
                detection['track_id'] = self.public_ids[key]
                detection['tracking_recovered_low_confidence'] = int(track[-1]) in recovered_indices
                feature = features.get(int(track[4]))
                if feature is not None:
                    # Internal only; removed before any publication.
                    detection['_appearance'] = np.array(feature, dtype=np.float32)
                # Preserve YOLO.track's original contract: matched observations
                # use the Kalman-filtered box, not the jittering detector box.
                # Faces, depth and continuity must all see this same geometry.
                height, width = shape
                x1, y1, x2, y2 = map(int, track[:4])
                box = (max(0, x1), max(0, y1), min(width, x2), min(height, y2))
                if box[2] > box[0] and box[3] > box[1]:
                    detection['bbox_tuple'] = box
            alive.update((cid, t.track_id) for t in tracker.tracked_stracks + tracker.lost_stracks)
        self.public_ids = {key: value for key, value in self.public_ids.items() if key in alive}
        self.last_observed = {key: value for key, value in self.last_observed.items() if key in alive}
        return detections


# ---------------------------------------------------------------------------
# detection
# Full-frame dual-model inference, shared class vocabulary and tracking.
#
# This module has no ROS dependency. Models run sequentially on the same image so
# there is only one camera buffer and no concurrent GPU inference allocation.
# ---------------------------------------------------------------------------

def resolve_model(path):
    """Prefer bundled weights for bare names; explicit paths remain overrides."""
    candidate = Path(path).expanduser()
    if str(path) == candidate.name:
        module = Path(__file__).resolve()
        # Source tree (including symlink installs), then a regular CMake install.
        directories = (
            module.parents[1] / 'models',
            module.parents[2] / 'share' / 'rosie_perception' / 'models',
        )
        for directory in directories:
            packaged = directory / candidate
            if packaged.is_file():
                return packaged.resolve()
    if not candidate.is_file():
        raise FileNotFoundError(f'Modelo YOLO não encontrado: {path}')
    return candidate.resolve()


def box_iou(a, b):
    area = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - area
    return area / union if union > 0 else 0.0


def merge_detections(detections, iou):
    """Suppress same-class duplicates before association, regardless of model."""
    kept = []
    for det in sorted(detections, key=lambda item: item['confidence'], reverse=True):
        if not any(det['class_id'] == other['class_id']
                   and box_iou(det['bbox_tuple'], other['bbox_tuple']) > iou for other in kept):
            kept.append(det)
    return kept


class DetectionPipeline:
    def __init__(self, model, custom_model, tracker, *, conf=0.5, custom_conf=0.5,
                 tracking_conf=0.1, merge_iou=0.6, iou=0.5, imgsz=640,
                 device='0', half=True):
        from ultralytics import YOLO

        if not all(0 <= value <= 1 for value in (conf, custom_conf, tracking_conf, merge_iou, iou)):
            raise ValueError('Limiares de confiança e IoU devem estar entre 0 e 1.')
        if tracking_conf > min(conf, custom_conf):
            raise ValueError('tracking_conf deve ser menor ou igual aos limiares de publicação.')
        paths = [resolve_model(model)]
        if custom_model:
            custom_path = resolve_model(custom_model)
            if custom_path != paths[0]:
                paths.append(custom_path)
        self.models = [YOLO(str(path)) for path in paths]
        if any(model.task != 'detect' for model in self.models):
            raise ValueError('Use modelos YOLO de detecção de objetos.')
        self.model_names = [path.name for path in paths]
        self.thresholds = [conf, custom_conf]
        self.merge_iou = merge_iou
        self.options = dict(conf=tracking_conf, iou=iou, imgsz=imgsz, device=device,
                            quantize=16 if half else None, verbose=False)
        self.names = {}
        self.class_maps = []
        by_name = {}
        for source, model in enumerate(self.models):
            mapping = {}
            for local_id, label in model.names.items():
                name = normalize_object_name(str(label))
                if name not in by_name:
                    cid = int(local_id) if source == 0 else max(self.names, default=-1) + 1
                    by_name[name] = cid
                    self.names[cid] = name
                mapping[int(local_id)] = by_name[name]
            self.class_maps.append(mapping)
        self.tracking = ClasswiseTracker(self.names, tracker, tracking_conf, device=device)

    def detect(self, frame):
        height, width = frame.shape[:2]
        detections = []
        for index, model in enumerate(self.models):
            # All classes from both models, without crops or class filtering.
            result = model.predict(frame, **self.options)[0]
            if result.boxes is None:
                continue
            rows = result.boxes.data.detach().cpu().numpy()
            for row in rows:
                if not np.isfinite(row).all():
                    continue
                x1, y1, x2, y2 = map(int, row[:4])
                x1, x2 = max(0, x1), min(width, x2)
                y1, y2 = max(0, y1), min(height, y2)
                if x2 <= x1 or y2 <= y1:
                    continue
                local_id = int(row[5])
                class_id = self.class_maps[index][local_id]
                detections.append(dict(
                    track_id=None, class_id=class_id, class_name=self.names[class_id],
                    model_name=self.model_names[index], model_class_id=local_id,
                    confidence=float(row[4]), bbox_tuple=(x1, y1, x2, y2),
                    publish_threshold=self.thresholds[index]))
        detections = merge_detections(detections, self.merge_iou)
        self.tracking.update(detections, (height, width), frame=frame)
        published = []
        for det in detections:
            threshold = det.pop('publish_threshold')
            # A weak person detection can sustain an established trajectory;
            # weak unmatched detections must not create anonymous false people.
            if det['confidence'] >= threshold or (det['class_name'] == 'person' and det['track_id'] is not None):
                det['confidence'] = round(det['confidence'], 4)
                published.append(det)
        return published


class DetectionMixin:
    def _detect(self, frame, depth):
        detections = self.detector.detect(frame)
        for det in detections:
            x1, y1, x2, y2 = det['bbox_tuple']
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            depth_u, depth_v = cx, cy
            if det['class_name'] == 'person':
                sample = self._person_depth_sample(depth, det['bbox_tuple'])
                distance = None
                if sample is not None:
                    depth_u, depth_v, distance = sample
            else:
                distance = self._depth_m(depth, det['bbox_tuple'])
            det.update(
                bbox=dict(x1=x1, y1=y1, x2=x2, y2=y2), center=dict(x=cx, y=cy),
                distance_m=round(distance, 3) if distance is not None else None,
                xyz=self._xyz(depth_u, depth_v, distance),
                depth_pixel=dict(x=depth_u, y=depth_v) if distance is not None else None)
        return detections


# ---------------------------------------------------------------------------
# person_pose
# Optional COCO pose measurements on the same frame as tracked detections.
#
# No identity assignment, tracking or motion commands. Never reuse keypoints from
# an older image: timestamps in the ROS envelope always describe the measurement.
# ---------------------------------------------------------------------------

KEYPOINT_NAMES = (
    'nose', 'left_eye', 'right_eye', 'left_ear', 'right_ear',
    'left_shoulder', 'right_shoulder', 'left_elbow', 'right_elbow',
    'left_wrist', 'right_wrist', 'left_hip', 'right_hip',
    'left_knee', 'right_knee', 'left_ankle', 'right_ankle',
)
SKELETON = ((0, 1), (0, 2), (1, 3), (2, 4), (5, 6), (5, 7),
            (7, 9), (6, 8), (8, 10), (5, 11), (6, 12), (11, 12),
            (11, 13), (13, 15), (12, 14), (14, 16))


def match_poses(persons, boxes, min_iou=0.5, margin=0.1):
    """Mutual best, unambiguous overlap; each pose belongs to at most one ID."""
    if not persons or not len(boxes):
        return []
    scores = np.array([[box_iou(p['bbox_tuple'], b) for b in boxes] for p in persons])
    matches = []
    for i, row in enumerate(scores):
        j = int(np.argmax(row))
        score = row[j]
        column = scores[:, j]
        if score < min_iou or int(np.argmax(column)) != i:
            continue
        other_pose = max(np.delete(row, j), default=0.)
        other_person = max(np.delete(column, i), default=0.)
        if score - max(other_pose, other_person) < margin:
            continue
        matches.append((i, j, float(score)))
    return matches


class PersonPose:
    def __init__(self, model, *, device='0', half=True, imgsz=640,
                 max_hz=5., confidence=0.5, keypoint_confidence=0.5,
                 match_iou=0.5, match_margin=0.1):
        from ultralytics import YOLO

        if not math.isfinite(max_hz) or max_hz <= 0:
            raise ValueError('pose_max_hz deve ser positivo e finito.')
        for value in (confidence, keypoint_confidence, match_iou, match_margin):
            if not math.isfinite(value) or not 0 < value <= 1:
                raise ValueError('Limiares de pose devem estar em (0, 1].')
        path = resolve_model(model)  # Fail locally; never download in a camera callback.
        self.model = YOLO(str(path))
        if self.model.task != 'pose' or self.model.names != {0: 'person'}:
            raise ValueError('Use modelo COCO de pose de pessoas, com 17 pontos.')
        if tuple(self.model.model.kpt_shape) != (17, 3):
            raise ValueError('O modelo deve fornecer 17 pontos com confiança.')
        self.model_name = path.name
        self.options = dict(device=device, quantize=16 if half else None,
                            imgsz=imgsz, conf=confidence, verbose=False)
        self.period = 1. / max_hz
        self.keypoint_confidence = keypoint_confidence
        self.match_iou, self.match_margin = match_iou, match_margin
        self.next_time = 0.
        self.sampled = False
        self.processing_ms = 0.

    def update(self, frame, persons, *, now=None):
        now = time.monotonic() if now is None else now
        self.sampled = False
        self.processing_ms = 0.
        for person in persons:
            person['pose'] = None
            person['pose_status'] = 'skipped'
        if now < self.next_time:
            return
        self.next_time = now + self.period
        self.sampled = True
        # Include untracked detections as competitors, but never assign them pose IDs.
        for person in persons:
            person['pose_status'] = 'unmatched' if person.get('track_id') is not None else 'untracked'
        if not persons:
            return
        start = time.perf_counter()
        try:
            result = self.model.predict(frame, **self.options)[0]
            if result.boxes is None or result.keypoints is None:
                return
            boxes = result.boxes.xyxy.detach().cpu().numpy()
            points = result.keypoints.data.detach().cpu().numpy()
            if points.shape != (len(boxes), 17, 3):
                raise ValueError('Saída de pose incompatível: esperado N x 17 x 3.')
            valid_boxes = np.isfinite(boxes).all(axis=1) & (boxes[:, 2] > boxes[:, 0]) & (boxes[:, 3] > boxes[:, 1])
            boxes, points = boxes[valid_boxes], points[valid_boxes]
            height, width = frame.shape[:2]
            for person_index, pose_index, overlap in match_poses(
                    persons, boxes, self.match_iou, self.match_margin):
                person = persons[person_index]
                if person.get('track_id') is None:
                    continue
                keypoints = []
                for index, (x, y, confidence) in enumerate(points[pose_index]):
                    valid = bool(np.isfinite((x, y, confidence)).all()
                                 and self.keypoint_confidence <= confidence <= 1.
                                 and 0 <= x < width and 0 <= y < height
                                 and (x != 0 or y != 0))
                    keypoints.append(dict(
                        id=index, name=KEYPOINT_NAMES[index], valid=valid,
                        x=round(float(x), 2) if valid else None,
                        y=round(float(y), 2) if valid else None,
                        confidence=round(float(confidence), 4) if np.isfinite(confidence) else 0.))
                person['pose'] = dict(model=self.model_name, coordinate_space='image_pixels',
                                      match_iou=round(overlap, 4), keypoints=keypoints)
                person['pose_status'] = 'matched'
        except Exception:
            # The caller logs the failure and keeps publishing tracking/face results.
            for person in persons:
                person['pose'], person['pose_status'] = None, 'error'
            raise
        finally:
            self.processing_ms = (time.perf_counter() - start) * 1000.


def draw_pose(image, pose):
    if not pose:
        return
    points = {p['id']: (int(p['x']), int(p['y'])) for p in pose['keypoints'] if p['valid']}
    for a, b in SKELETON:
        if a in points and b in points:
            cv2.line(image, points[a], points[b], (0, 220, 0), 2)
    for point in points.values():
        cv2.circle(image, point, 3, (0, 200, 255), -1)


# ---------------------------------------------------------------------------
# camera
# ---------------------------------------------------------------------------

class CameraMixin:
    # ----------------------------------------------------------------- camera
    def info_cb(self, msg: CameraInfo):
        self.info_size = (msg.width, msg.height)
        self.info_frame_id = msg.header.frame_id
        matrix = np.asarray(msg.k, dtype=np.float32).reshape(3, 3)
        self.K = matrix if np.isfinite(matrix).all() else None

    def depth_cb(self, msg: Image):
        try:
            # One latest depth frame only: no color/depth deques.
            self.latest_depth = self.bridge.imgmsg_to_cv2(msg, desired_encoding='passthrough')
            if msg.encoding not in ('16UC1', '32FC1'):
                self.latest_depth = None
            self.latest_depth_stamp = stamp_seconds(msg)
        except Exception:
            self.latest_depth = None
            self.latest_depth_stamp = None

    def _valid_depth(self, color_stamp: float):
        if self.latest_depth is None or self.latest_depth_stamp is None:
            return None
        if abs(color_stamp - self.latest_depth_stamp) > self.depth_max_age:
            return None
        return self.latest_depth

    _person_depth_sample = staticmethod(person_depth_sample)

    @staticmethod
    def _depth_m(depth: Optional[np.ndarray], bbox: Tuple[int, int, int, int], person=False) -> Optional[float]:
        if person:
            sample = person_depth_sample(depth, bbox)
            return sample[2] if sample is not None else None
        if depth is None:
            return None
        h, w = depth.shape[:2]
        x1, y1, x2, y2 = bbox
        x1, x2 = max(0, min(x1, w - 1)), max(0, min(x2, w))
        y1, y2 = max(0, min(y1, h - 1)), max(0, min(y2, h))
        if x2 <= x1 or y2 <= y1:
            return None

        bw, bh = x2 - x1, y2 - y1
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        radius = max(4, min(12, min(bw, bh) // 6))
        xa, xb = cx - radius, cx + radius + 1
        ya, yb = cy - radius, cy + radius + 1

        roi = depth[max(0, ya):min(h, yb), max(0, xa):min(w, xb)]
        if roi.size == 0:
            return None
        values = roi.astype(np.float32)
        if depth.dtype == np.uint16:
            values *= 0.001
        valid = values[np.isfinite(values) & (values > 0.15) & (values < 10.0)]
        if valid.size < 5:
            return None
        return float(np.median(valid))

    def _xyz(self, u: int, v: int, z: Optional[float]):
        if not getattr(self, 'projection_valid', True) or z is None or not math.isfinite(z) or z <= 0 or self.K is None:
            return None
        fx, fy = float(self.K[0, 0]), float(self.K[1, 1])
        cx, cy = float(self.K[0, 2]), float(self.K[1, 2])
        if fx <= 0 or fy <= 0:
            return None
        return {
            'x': (u - cx) * z / fx,
            'y': (v - cy) * z / fy,
            'z': z,
        }


# ---------------------------------------------------------------------------
# publication
# Metadata and optional annotated image publication.
# ---------------------------------------------------------------------------

class PublicationMixin:
    def _publish_metadata(self, image_msg, width, height, detections, persons, objects):
        stamp = {'sec': image_msg.header.stamp.sec, 'nanosec': image_msg.header.stamp.nanosec}
        common = {'frame_id': image_msg.header.frame_id, 'stamp': stamp, 'width': width, 'height': height}

        if self.projection_valid and self.K is not None:
            common['camera_intrinsics'] = dict(fx=float(self.K[0,0]), fy=float(self.K[1,1]),
                                               cx=float(self.K[0,2]), cy=float(self.K[1,2]))

        msg = String()
        msg.data = json.dumps({**common, 'count': len(detections), 'detections': detections}, ensure_ascii=False)
        self.detections_pub.publish(msg)

        msg = String()
        msg.data = json.dumps({**common, 'count': len(persons), 'persons': persons}, ensure_ascii=False)
        self.persons_pub.publish(msg)

        pose = getattr(self, 'pose', None)
        if pose is not None and pose.sampled:
            msg = String()
            msg.data = json.dumps({**common, 'model': pose.model_name,
                'processing_ms': round(pose.processing_ms, 2),
                'persons': [dict(track_id=p.get('track_id'), pose=p.get('pose'),
                                 pose_status=p['pose_status']) for p in persons]}, ensure_ascii=False)
            self.poses_pub.publish(msg)

        msg = String()
        msg.data = json.dumps({**common, 'count': len(objects), 'objects': objects}, ensure_ascii=False)
        self.objects_pub.publish(msg)
        return {**common, 'persons': persons, 'objects': objects}

    def _publish_annotated(self, frame, source_msg, detections):
        annotated = frame.copy()
        for det in detections:
            box = det['bbox']
            x1, y1, x2, y2 = box['x1'], box['y1'], box['x2'], box['y2']
            label = det.get('name') if det.get('identified') else det['class_name']
            if det['class_name'] != 'person':
                label = det.get('name') or label
            if det['class_name'] == 'person' and not det.get('identified') and det.get('track_id') is not None:
                label = f'person #{det["track_id"]}'
            if det.get('candidate_name'):
                label += f' ?{det["candidate_name"]} {det.get("candidate_hits", 0)}/{self.identity_confirmations}'
            text = f'{label} {det["confidence"]:.2f}'
            if det.get('distance_m') is not None:
                text += f' {det["distance_m"]:.2f}m'
            cv2.rectangle(annotated, (x1, y1), (x2, y2), (255, 255, 255), 2)
            draw_pose(annotated, det.get('pose'))
            cv2.putText(
                annotated, text, (x1, max(14, y1 - 6)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2
            )
        out = self.bridge.cv2_to_imgmsg(annotated, encoding='bgr8')
        out.header = source_msg.header
        self.image_pub.publish(out)
