"""Real ByteTrack regressions with deterministic two-model predictions."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from detection import DetectionPipeline, resolve_model
from objects import ObjectsMixin

PACKAGE = Path(__file__).resolve().parents[1]


class Array:
    def __init__(self, rows):
        self.rows = np.asarray(rows, dtype=np.float32).reshape(-1, 6)

    def detach(self): return self
    def cpu(self): return self
    def numpy(self): return self.rows


class Model:
    task = 'detect'

    def __init__(self, names, rows):
        self.names, self.rows, self.calls = names, rows, []

    def predict(self, frame, **kwargs):
        self.calls.append((frame, kwargs))
        return [SimpleNamespace(boxes=SimpleNamespace(data=Array(self.rows)))]


@unittest.skipUnless(importlib.util.find_spec('ultralytics'), 'Ultralytics necessário para ByteTrack real')
class DetectionTests(unittest.TestCase):
    def pipeline(self, primary, custom=None):
        models = [primary] + ([custom] if custom is not None else [])
        with patch('ultralytics.YOLO', side_effect=models), patch(
                'detection.resolve_model', side_effect=lambda name: Path(name)):
            return DetectionPipeline('yolo26l.pt', 'best.pt' if custom else '',
                                     PACKAGE / 'config/bytetrack_rosie.yaml', device='cpu', half=False)

    def test_models_share_frame_and_class_ids_do_not_collide(self):
        primary = Model({0: 'person', 39: 'bottle'}, [[0, 0, 50, 100, .9, 0]])
        custom = Model({0: 'monster'}, [[100, 0, 150, 100, .85, 0]])
        pipeline = self.pipeline(primary, custom)
        frame = np.zeros((200, 200, 3), np.uint8)
        detections = pipeline.detect(frame)
        self.assertEqual([d['class_name'] for d in detections], ['person', 'monster'])
        self.assertEqual([d['class_id'] for d in detections], [0, 40])
        self.assertEqual([d['model_class_id'] for d in detections], [0, 0])
        self.assertEqual(len({d['track_id'] for d in detections}), 2)
        for model in (primary, custom):
            self.assertEqual(len(model.calls), 1)
            self.assertIs(model.calls[0][0], frame)
            self.assertNotIn('classes', model.calls[0][1])
            self.assertEqual(model.calls[0][1]['conf'], .1)
        lookup = ObjectsMixin()
        lookup.conf = .5
        lookup.latest_objects = [detections[1]]
        self.assertEqual(lookup._find_object('monster')[0]['model_name'], 'best.pt')

    def test_same_class_fuses_before_tracking_and_survives_model_switch(self):
        primary = Model({0: 'person'}, [[0, 0, 50, 100, .9, 0]])
        custom = Model({0: 'pessoa'}, [[1, 0, 51, 100, .8, 0]])
        pipeline = self.pipeline(primary, custom)
        frame = np.zeros((200, 200, 3), np.uint8)
        first = pipeline.detect(frame)
        self.assertEqual(len(first), 1)
        primary.rows = []
        second = pipeline.detect(frame)
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]['track_id'], first[0]['track_id'])
        self.assertEqual(second[0]['class_name'], 'person')

    def test_low_score_keeps_person_but_never_starts_weak_person(self):
        primary = Model({0: 'person'}, [[0, 0, 50, 100, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((200, 200, 3), np.uint8)
        first = pipeline.detect(frame)[0]
        primary.rows = [[0, 0, 50, 100, .15, 0], [130, 0, 180, 100, .15, 0]]
        for _ in range(5):
            observed = pipeline.detect(frame)
            self.assertEqual(len(observed), 1)
            self.assertEqual(observed[0]['track_id'], first['track_id'])
        primary.rows = []
        self.assertEqual(pipeline.detect(frame), [])
        primary.rows = [[0, 0, 50, 100, .9, 0]]
        self.assertEqual(pipeline.detect(frame)[0]['track_id'], first['track_id'])

    def test_class_change_cannot_steal_person_id(self):
        primary = Model({0: 'person', 1: 'bottle'}, [[0, 0, 50, 100, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((200, 200, 3), np.uint8)
        first = pipeline.detect(frame)[0]
        primary.rows = [[0, 0, 50, 100, .9, 1]]
        self.assertNotEqual(pipeline.detect(frame)[0]['track_id'], first['track_id'])

    def test_low_score_after_missing_frame_recovers_same_person_id(self):
        primary = Model({0: 'person'}, [[0, 0, 100, 200, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((300, 300, 3), np.uint8)
        first = pipeline.detect(frame)[0]
        primary.rows = []
        self.assertEqual(pipeline.detect(frame), [])
        primary.rows = [[5, 0, 95, 200, .15, 0]]
        recovered = pipeline.detect(frame)[0]
        self.assertEqual(recovered['track_id'], first['track_id'])
        self.assertEqual(recovered['confidence'], .15)
        self.assertTrue(recovered['tracking_recovered_low_confidence'])
        self.assertEqual(pipeline.detect(frame)[0]['track_id'], first['track_id'])

    def test_weak_recovery_rejects_competition_from_tracks_and_detections(self):
        for second_track in (False, True):
            with self.subTest(second_track=second_track):
                rows = [[0, 0, 100, 200, .9, 0]]
                if second_track:
                    rows.append([40, 0, 140, 200, .9, 0])
                primary = Model({0: 'person'}, rows)
                pipeline = self.pipeline(primary)
                frame = np.zeros((300, 300, 3), np.uint8)
                pipeline.detect(frame)
                primary.rows = []
                pipeline.detect(frame)
                primary.rows = [[0, 0, 100, 200, .15, 0]]
                if not second_track:
                    primary.rows.append([40, 0, 140, 200, .15, 0])
                self.assertEqual(pipeline.detect(frame), [])

    def test_weak_recovery_expires_by_time_and_processed_frames(self):
        for frames, elapsed in ((1, 3.1), (46, .5)):
            with self.subTest(frames=frames, elapsed=elapsed), patch('detection.time.monotonic', return_value=10.) as clock:
                primary = Model({0: 'person'}, [[0, 0, 100, 200, .9, 0]])
                pipeline = self.pipeline(primary)
                frame = np.zeros((300, 300, 3), np.uint8)
                pipeline.detect(frame)
                primary.rows = []
                for _ in range(frames):
                    pipeline.detect(frame)
                clock.return_value += elapsed
                primary.rows = [[0, 0, 100, 200, .15, 0]]
                self.assertEqual(pipeline.detect(frame), [])

    def test_weak_recovery_does_not_apply_to_objects(self):
        primary = Model({39: 'bottle'}, [[0, 0, 100, 200, .9, 39]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((300, 300, 3), np.uint8)
        pipeline.detect(frame)
        primary.rows = []
        pipeline.detect(frame)
        primary.rows = [[0, 0, 100, 200, .15, 39]]
        self.assertEqual(pipeline.detect(frame), [])

    def test_matched_person_uses_tracker_smoothed_box(self):
        primary = Model({0: 'person'}, [[0, 0, 50, 100, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((200, 200, 3), np.uint8)
        for _ in range(3):
            previous = pipeline.detect(frame)[0]
        primary.rows = [[10, 0, 60, 100, .9, 0]]
        current = pipeline.detect(frame)[0]
        self.assertEqual(current['track_id'], previous['track_id'])
        # A detector fluctuation is filtered as in the original YOLO.track path.
        self.assertGreater(current['bbox_tuple'][0], previous['bbox_tuple'][0])
        self.assertLess(current['bbox_tuple'][0], 10)

    def test_empty_frames_expire_ids_and_public_mapping_is_bounded(self):
        primary = Model({0: 'person'}, [[0, 0, 50, 100, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((200, 200, 3), np.uint8)
        first = pipeline.detect(frame)[0]
        primary.rows = []
        for _ in range(94):
            self.assertEqual(pipeline.detect(frame), [])
        self.assertFalse(pipeline.tracking.public_ids)
        primary.rows = [[0, 0, 50, 100, .9, 0]]
        pipeline.detect(frame)
        self.assertNotEqual(pipeline.detect(frame)[0]['track_id'], first['track_id'])

    def test_turn_with_narrow_box_weak_detection_and_brief_gap_keeps_name(self):
        from test_perception import harness
        from person import PersonSelection
        identity = harness()
        selection = PersonSelection()
        identity.people[1].update(id=1, name='Ricardo')
        primary = Model({0: 'person'}, [[0, 0, 100, 200, .9, 0]])
        pipeline = self.pipeline(primary)
        frame = np.zeros((200, 200, 3), np.uint8)
        first_id = None
        # Deterministic detector evidence of a turn, using the actual ByteTrack.
        rows = ([[0,0,100,200,.9,0]], [[10,0,90,200,.8,0]],
                [[20,0,80,200,.3,0]], [[25,0,75,200,.15,0]], [],
                [[20,0,80,200,.15,0]], [[10,0,90,200,.9,0]], [[0,0,100,200,.9,0]])
        with patch('identity.time.monotonic', return_value=10.):
            for f, detections in enumerate(rows):
                identity.frame_no = f
                primary.rows = detections
                people = pipeline.detect(frame)
                for p in people:
                    p['distance_m'] = 2.
                identity._update_continuity(people)
                if first_id is None:
                    first_id = people[0]['track_id']
                    identity._lock_identity(first_id, 1, .9, 'face')
                identity._attach_identity(people)
                if f == 0:
                    selection.select(name='Ricardo', frame={'persons': people})
                else:
                    selection.observe({'persons': people})
                self.assertEqual(selection.usable_id, first_id if people else -1)
                for p in people:
                    self.assertEqual(p['track_id'], first_id)
                    self.assertEqual(p['name'], 'Ricardo')
                self.assertEqual(identity.tracks[first_id]['last_identity_frame'], 0)


class ModelPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)

    def test_packaged_models_take_precedence_over_working_directory(self):
        module = self.root / 'src/rosie_perception/rosie_perception/detection.py'
        models = module.parent.parent / 'models'
        models.mkdir(parents=True)
        packaged = models / 'best.pt'
        packaged.touch()
        Path('best.pt').touch()
        with patch('detection.__file__', str(module)):
            self.assertEqual(resolve_model('best.pt'), packaged)
            self.assertEqual(resolve_model('./best.pt'), self.root / 'best.pt')
            self.assertEqual(resolve_model(self.root / 'best.pt'), self.root / 'best.pt')

    def test_regular_install_resolves_share_models(self):
        module = self.root / 'install/lib/rosie_perception/detection.py'
        models = self.root / 'install/share/rosie_perception/models'
        models.mkdir(parents=True)
        packaged = models / 'yolo26l.pt'
        packaged.touch()
        with patch('detection.__file__', str(module)):
            self.assertEqual(resolve_model('yolo26l.pt'), packaged)

    def test_symlink_install_resolves_source_models(self):
        source = self.root / 'src/rosie_perception/rosie_perception/detection.py'
        source.parent.mkdir(parents=True)
        source.touch()
        models = source.parent.parent / 'models'
        models.mkdir()
        packaged = models / 'yolo26s.pt'
        packaged.touch()
        installed = self.root / 'install/lib/rosie_perception/detection.py'
        installed.parent.mkdir(parents=True)
        installed.symlink_to(source)
        with patch('detection.__file__', str(installed)):
            self.assertEqual(resolve_model('yolo26s.pt'), packaged)

    def test_external_custom_model_remains_supported(self):
        custom = self.root / 'custom.pt'
        custom.touch()
        self.assertEqual(resolve_model('custom.pt'), custom)

    def test_missing_model_fails_without_download(self):
        with self.assertRaises(FileNotFoundError):
            resolve_model('/tmp/rosie_no_such_model_791034.pt')
