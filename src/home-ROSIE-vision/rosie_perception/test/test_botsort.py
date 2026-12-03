"""Real BoT-SORT association with controlled embeddings, plus the local ONNX encoder."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
import test_detection as baseline
from detection import DetectionPipeline, ClasswiseTracker

PACKAGE = Path(__file__).resolve().parents[1]
CONFIG = PACKAGE / 'config/botsort_rosie.yaml'


class Encoder:
    def __init__(self):
        self.calls = []
        self.features = None

    def __call__(self, image, boxes):
        self.calls.append((image, boxes.copy()))
        if self.features is not None:
            return [np.array(f, dtype=np.float32) for f in self.features[:len(boxes)]]
        return [np.array([1., 0.], dtype=np.float32) for _ in boxes]


@unittest.skipUnless(importlib.util.find_spec('ultralytics'), 'Ultralytics necessário')
class BotsortDetectionTests(baseline.DetectionTests):
    """Run the same two-detector, weak-recovery and continuity cases on BoT-SORT."""

    def pipeline(self, primary, custom=None):
        models = [primary] + ([custom] if custom is not None else [])
        self.encoder = Encoder()
        with patch('ultralytics.YOLO', side_effect=models), patch(
                'detection.resolve_model', side_effect=lambda name: Path(name)), patch(
                'ultralytics.trackers.bot_sort.build_encoder',
                side_effect=lambda enabled, *args: self.encoder if enabled else None):
            return DetectionPipeline('yolo26l.pt', 'best.pt' if custom else '',
                                     CONFIG, device='cpu', half=False)

    def test_frame_reaches_encoder_and_only_people_use_reid(self):
        primary = baseline.Model({0: 'person', 39: 'bottle'},
                                 [[0, 0, 50, 100, .9, 0], [130, 0, 180, 100, .9, 39]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((200, 200, 3), np.uint8)
        pipeline.detect(frame)
        self.assertTrue(self.encoder.calls)
        self.assertIs(self.encoder.calls[0][0], frame)
        self.assertIsNone(pipeline.tracking.trackers[39].encoder)
        self.assertEqual(type(pipeline.tracking.trackers[0]).__name__, 'BOTSORT')

    def test_weak_recovery_rejects_different_body_appearance(self):
        primary = baseline.Model({0: 'person'}, [[0, 0, 100, 200, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((240, 240, 3), np.uint8)
        pipeline.detect(frame)
        primary.rows = []
        pipeline.detect(frame)
        self.encoder.features = [[0., 1.]]
        primary.rows = [[0, 0, 100, 200, .15, 0]]
        self.assertEqual(pipeline.detect(frame), [])

    def weak_recovery(self, feature):
        primary = baseline.Model({0: 'person'}, [[0, 0, 100, 200, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((240, 240, 3), np.uint8)
        first = pipeline.detect(frame)
        primary.rows = []
        pipeline.detect(frame)
        self.encoder.features = [feature]
        primary.rows = [[0, 0, 100, 200, .15, 0]]
        return first, pipeline.detect(frame)

    def test_weak_recovery_uses_the_same_appearance_rule_as_botsort(self):
        # appearance_thresh 0.80 -> BoT-SORT accepts cos >= 0.60.
        first, recovered = self.weak_recovery([.7, (1 - .7 ** 2) ** .5])
        self.assertEqual([d['track_id'] for d in recovered], [first[0]['track_id']])
        self.assertTrue(recovered[0]['tracking_recovered_low_confidence'])
        self.assertEqual(self.weak_recovery([.5, .75 ** .5])[1], [])

    def test_people_carry_their_reid_feature_for_target_memory(self):
        primary = baseline.Model({0: 'person', 39: 'bottle'},
                                 [[0, 0, 50, 100, .9, 0], [130, 0, 180, 100, .9, 39]])
        pipeline = self.pipeline(primary)
        detections = pipeline.detect(np.zeros((200, 200, 3), np.uint8))
        person, bottle = sorted(detections, key=lambda d: d['class_id'])
        np.testing.assert_allclose(person['_appearance'], [1., 0.])
        self.assertNotIn('_appearance', bottle)


@unittest.skipUnless(importlib.util.find_spec('ultralytics'), 'Ultralytics necessário')
class BotsortIntegrationTests(unittest.TestCase):
    def tracker(self, encoder):
        with patch('ultralytics.trackers.bot_sort.build_encoder', return_value=encoder):
            return ClasswiseTracker({0: 'person'}, CONFIG, .1, device='cpu')

    @staticmethod
    def observations(offsets):
        return [dict(bbox_tuple=(x, 0, x+100, 200), confidence=.9, class_id=0)
                for x in offsets]

    def test_appearance_changes_association_when_geometry_is_ambiguous(self):
        encoder = Encoder()
        encoder.features = [[1., 0.], [0., 1.]]
        tracker = self.tracker(encoder)
        frame = np.zeros((240, 240, 3), np.uint8)
        first = tracker.update(self.observations([0, 20]), frame.shape[:2], frame)
        encoder.features = [[0., 1.], [1., 0.]]
        second = tracker.update(self.observations([5, 15]), frame.shape[:2], frame)
        self.assertEqual([d['track_id'] for d in second],
                         [first[1]['track_id'], first[0]['track_id']])

    def test_camera_motion_from_gmc_is_exposed_per_update(self):
        tracker = self.tracker(Encoder())
        rng = np.random.default_rng(3)
        for _ in range(2):
            frame = rng.integers(0, 256, (240, 240, 3), dtype=np.uint8)
            tracker.update(self.observations([0]), frame.shape[:2], frame)
            self.assertEqual(tracker.camera_warp.shape, (2, 3))
            self.assertTrue(np.isfinite(tracker.camera_warp).all())

    def test_no_frame_fails_instead_of_silently_disabling_reid(self):
        with self.assertRaisesRegex(ValueError, 'frame BGR'):
            self.tracker(Encoder()).update(self.observations([0]), (240, 240))

    def test_auto_and_missing_model_fail_before_encoder_loading(self):
        for model in ('auto', '/tmp/rosie_perception_missing_reid_8492.onnx'):
            with self.subTest(model=model), tempfile.TemporaryDirectory() as directory:
                options = yaml.safe_load(CONFIG.read_text())
                options['model'] = model
                config = Path(directory) / 'tracker.yaml'
                config.write_text(yaml.safe_dump(options))
                with patch('ultralytics.trackers.bot_sort.build_encoder') as build:
                    with self.assertRaises((ValueError, FileNotFoundError)):
                        ClasswiseTracker({0: 'person'}, config, .1)
                    build.assert_not_called()

    def test_real_local_reid_model_produces_features_and_keeps_id(self):
        # A TensorRT engine only runs on the GPU; ONNX keeps the CPU test.
        engine = str(yaml.safe_load(CONFIG.read_text())['model']).endswith('.engine')
        if engine:
            import torch
            if not torch.cuda.is_available():
                self.skipTest('Engine TensorRT exige CUDA')
        tracker = ClasswiseTracker({0: 'person'}, CONFIG, .1, device='0' if engine else 'cpu')
        frame = np.random.default_rng(42).integers(0, 256, (240, 240, 3), dtype=np.uint8)
        first = tracker.update(self.observations([0]), frame.shape[:2], frame)
        track = tracker.trackers[0].tracked_stracks[0]
        self.assertIsNotNone(track.curr_feat)
        self.assertGreater(track.curr_feat.size, 1)
        self.assertTrue(np.isfinite(track.curr_feat).all())
        self.assertAlmostEqual(float(np.linalg.norm(track.curr_feat)), 1., places=5)
        second = tracker.update(self.observations([1]), frame.shape[:2], frame)
        self.assertEqual(first[0]['track_id'], second[0]['track_id'])
