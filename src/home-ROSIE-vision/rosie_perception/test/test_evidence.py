import json
import queue
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from evidence import (EvidenceRecorder, EvidenceBuffer, RequestedEvidenceMixin, detection_fields,
                      object_text, safe_label, package_data_dir)


def metadata():
    box = dict(x1=2, y1=3, x2=28, y2=26)
    return dict(frame_id='camera', stamp=dict(sec=10, nanosec=0), width=40, height=30,
        persons=[dict(class_name='person', name='Caio', identified=True, identity_state='confirmed',
                      person_id=4, track_id=8, bbox=box)],
        objects=[dict(class_name='bottle', name='bottle', object_id='run:39:2', track_id=2, bbox=box)])


class EvidenceTests(unittest.TestCase):
    def test_sessions_numbered_images_and_metadata_preserve_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            first = EvidenceRecorder(directory, interval=0)
            self.addCleanup(first.close)
            frame = np.full((30, 40, 3), 90, np.uint8)
            rows = metadata()
            first.observe(frame, rows, now=1.)
            rows['persons'][0]['name'] = 'ALTERADO'
            frame[:] = 0
            second_frame = metadata()
            second_frame['stamp']['sec'] = 11
            second_frame['objects'][0].update(track_id=3, object_id='run:39:3')
            first.observe(np.full_like(frame, 150), second_frame, now=2.)
            first.close()
            person_dir = first.directory / 'people'
            self.assertEqual([p.name for p in sorted(person_dir.glob('*.jpg'))], ['caio-01.jpg', 'caio-02.jpg'])
            # Visible objects are never recorded without a request.
            self.assertFalse(list((first.directory/'objects').iterdir()))
            saved = json.loads((person_dir/'caio-01.json').read_text())
            self.assertEqual(saved['detection']['name'], 'Caio')
            self.assertEqual((saved['kind'], saved['label']), ('person', 'Personal Recognition: Caio'))
            self.assertEqual((saved['names'], saved['classes'], saved['ids']), (['Caio'], ['person'], ['8']))
            self.assertEqual(saved['stamp'], dict(sec=10, nanosec=0))
            image = cv2.imread(str(person_dir/'caio-01.jpg'))
            self.assertEqual(image.shape[0], 47)
            self.assertGreaterEqual(image.shape[1], 26)
            self.assertGreater(float(image[30:40, 8:18].mean()), 50)
            second = EvidenceRecorder(directory)
            second.close()
            self.assertEqual(second.directory.name, 'log_2')
            self.assertTrue((person_dir/'caio-01.jpg').exists())

    def test_objects_are_recorded_only_on_request_one_crop_per_requested_object(self):
        with tempfile.TemporaryDirectory() as directory:
            saved = []
            recorder = EvidenceRecorder(directory, interval=0, on_saved=lambda path, record: saved.append(record))
            self.addCleanup(recorder.close)
            frame, rows = np.zeros((30, 40, 3), np.uint8), metadata()
            rows['persons'] = []
            rows['objects'].append(dict(rows['objects'][0], track_id=3, object_id='run:39:3'))
            for frame_no in range(200):  # Seen for a long time, never asked for.
                rows['stamp']['sec'] = frame_no+10
                recorder.observe(frame, rows, now=float(frame_no))
            recorder.queue.join()
            self.assertFalse(saved)
            self.assertEqual(recorder.record_objects(frame, rows, rows['objects'][1:]), 1)
            self.assertEqual(recorder.record_objects(frame, rows, rows['objects']), 2)  # Asked again.
            self.assertEqual(recorder.record_objects(frame, rows, []), 0)
            recorder.close()
            folder = recorder.directory/'objects'
            self.assertEqual(sorted(p.name for p in folder.glob('*.jpg')),
                             ['bottle-01.jpg', 'bottle-02.jpg', 'bottle-03.jpg'])
            self.assertEqual([r['ids'] for r in saved], [['run:39:3'], ['run:39:2'], ['run:39:3']])
            # Not in the catalog: no competition class is claimed for it.
            self.assertEqual([(r['kind'], r['label'], r['names'], r['classes']) for r in saved][0],
                             ('object', 'bottle-01', ['bottle'], ['']))
            self.assertEqual(json.loads((folder/'bottle-01.json').read_text())['label'], 'bottle-01')
            self.assertFalse(list((recorder.directory/'people').glob('*.jpg')))
            self.assertEqual(recorder.record_objects(frame, rows, rows['objects']), 0)  # Closed.

    def test_every_detection_gets_a_name_class_and_non_blank_id(self):
        box = dict(x1=0, y1=0, x2=5, y2=5)
        known = dict(class_name='person', name='Caio', identified=True, track_id=8, bbox=box)
        self.assertEqual(detection_fields(known), ('Caio', 'person', '8'))
        # A candidate name is not an identity; unknown people keep a blank name.
        self.assertEqual(detection_fields(dict(known, identified=False)), ('', 'person', '8'))
        self.assertEqual(detection_fields(dict(known, name=None, track_id=None), 2), ('', 'person', 'untracked-3'))
        item = dict(class_name='bottle', name='garrafa', object_id='run:39:2', track_id=2, bbox=box)
        # Objects send their official class from the catalog, never the detector class.
        self.assertEqual(detection_fields(dict(item, category='Drinks')), ('garrafa', 'Drinks', 'run:39:2'))
        for category in (None, '', ' ', 'unknown'):
            self.assertEqual(detection_fields(dict(item, category=category)), ('garrafa', '', 'run:39:2'))
        self.assertEqual(detection_fields(item), ('garrafa', '', 'run:39:2'))
        self.assertEqual(detection_fields(dict(item, object_id=None, name=None)), ('bottle', '', '2'))
        for tid in (None, -1):
            self.assertEqual(detection_fields(dict(item, object_id=None, track_id=tid)),
                             ('garrafa', '', 'untracked-1'))
        self.assertEqual(len(detection_fields(dict(item, name='n'*500))[0]), 100)

    def test_catalogued_object_sends_and_shows_its_official_class(self):
        self.assertEqual(object_text(dict(class_name='coke', name='Coke', category='Drinks')), 'Coke (Drinks)')
        self.assertEqual(object_text(dict(class_name='coke', name='Coke', category='unknown')), 'Coke')
        self.assertEqual(object_text(dict(class_name='coke')), 'coke')
        # The drawing font has no accents.
        self.assertEqual(object_text(dict(class_name='x', name='Sabão', category='Limpeza é')), 'Sabao (Limpeza e)')
        with tempfile.TemporaryDirectory() as directory:
            recorder = EvidenceRecorder(directory)
            self.addCleanup(recorder.close)
            frame, rows = np.zeros((30, 40, 3), np.uint8), metadata()
            item = dict(rows['objects'][0], class_name='soap', name='Soap', category='Cleaning supplies')
            self.assertEqual(recorder.record_objects(frame, rows, [item, rows['objects'][0]]), 2)
            recorder.close()
            folder = recorder.directory/'objects'
            saved = json.loads((folder/'soap-01.json').read_text())
            self.assertEqual((saved['schema_version'], saved['names'], saved['classes']),
                             (3, ['Soap'], ['Cleaning supplies']))
            # The detector class stays available in the local file only.
            self.assertEqual((saved['detection']['class_name'], saved['label']), ('soap', 'soap-01'))
            self.assertEqual(json.loads((folder/'bottle-01.json').read_text())['classes'], [''])
            # "Soap (Cleaning supplies)" is wider than the 26 px crop; "bottle" is not.
            self.assertGreater(cv2.imread(str(folder/'soap-01.jpg')).shape[1], 150)
            self.assertLess(cv2.imread(str(folder/'bottle-01.jpg')).shape[1], 80)

    def test_requested_untracked_object_is_recorded_and_full_queue_reports_without_blocking(self):
        with tempfile.TemporaryDirectory() as directory:
            errors = []
            recorder = EvidenceRecorder(directory, on_error=errors.append)
            self.addCleanup(recorder.close)
            frame, rows = np.zeros((30, 40, 3), np.uint8), metadata()
            item = rows['objects'][0]
            item.pop('object_id')
            item['track_id'] = None
            with patch.object(recorder.queue, 'put_nowait', side_effect=queue.Full):
                self.assertEqual(recorder.record_objects(frame, rows, [item]), 0)
                self.assertFalse(recorder.record_crowd(frame, rows))
            self.assertEqual(len(errors), 2)
            self.assertEqual(recorder.record_objects(frame, rows, [item]), 1)
            recorder.close()
            saved = json.loads((recorder.directory/'objects/bottle-01.json').read_text())
            self.assertEqual(saved['ids'], ['untracked-1'])

    def test_crowd_frame_has_one_labelled_box_and_distinct_id_per_person(self):
        with tempfile.TemporaryDirectory() as directory:
            saved = []
            recorder = EvidenceRecorder(directory, on_saved=lambda path, record: saved.append((path, record)))
            self.addCleanup(recorder.close)
            frame, rows = np.full((120, 160, 3), 60, np.uint8), metadata()
            operator = rows['persons'][0]
            operator.update(identity_state='temporarily_without_face', bbox=dict(x1=5, y1=30, x2=45, y2=110))
            unknown = dict(class_name='person', name=None, identified=False, candidate_name='Caio',
                           person_id=None, track_id=9, bbox=dict(x1=60, y1=30, x2=100, y2=110))
            rows['persons'] += [unknown, dict(unknown, track_id=None, bbox=dict(x1=110, y1=30, x2=150, y2=110)),
                                dict(unknown, bbox=dict(x1=112, y1=32, x2=152, y2=112))]
            self.assertTrue(recorder.record_crowd(frame, rows))
            rows['persons'][1]['track_id'] = 77  # The queued record owns its data.
            self.assertFalse(recorder.record_crowd(frame, dict(rows, persons=[])))
            self.assertFalse(recorder.record_crowd(frame, dict(rows, persons=[unknown]*31)))
            recorder.close()
            (path, record), = saved
            self.assertEqual(path.name, 'personal-recognition-crowd-01.jpg')
            self.assertEqual((record['kind'], record['label']), ('person', 'Personal Recognition: crowd'))
            self.assertEqual(record['names'], ['Caio', '', '', ''])
            self.assertEqual(record['classes'], ['person']*4)
            self.assertEqual(record['ids'], ['8', '9', 'untracked-3', '9-4'])  # Never blank or repeated.
            self.assertEqual(len(record['detections']), 4)
            image = cv2.imread(str(path))
            self.assertEqual(image.shape, frame.shape)  # Whole frame, not a crop.
            for x in (5, 60, 110):  # A box drawn for each person.
                self.assertGreater(int(image[70, x, 2]), 200)
            self.assertLess(int(image[70, 52, 2]), 100)
            self.assertFalse(list((recorder.directory/'objects').iterdir()))

    def test_request_evidence_uses_only_the_frame_that_answered(self):
        class Node(RequestedEvidenceMixin):
            evidence_max_age = 2.
            def __init__(self, recorder):
                self.evidence_recorder, self.evidence_buffer, self.warnings = recorder, EvidenceBuffer(), []
            def get_clock(self):
                return SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=10_100_000_000))
            def get_logger(self):
                return SimpleNamespace(warning=lambda message, **_: self.warnings.append(message))
        with tempfile.TemporaryDirectory() as directory:
            recorder = EvidenceRecorder(directory)
            self.addCleanup(recorder.close)
            node, rows = Node(recorder), metadata()
            header = SimpleNamespace(stamp=SimpleNamespace(sec=10, nanosec=0), frame_id='camera')
            count = dict(success=True, count=1, stamp=dict(sec=10, nanosec=0))
            self.assertFalse(node._record_crowd_evidence(count))  # No frame buffered yet.
            with patch('evidence.time.monotonic', return_value=1.1):
                node.evidence_buffer.observe(np.zeros((30, 40, 3), np.uint8), header, rows, now=1.)
                self.assertFalse(node._record_crowd_evidence(dict(count, success=False, count=-1)))
                self.assertFalse(node._record_crowd_evidence(dict(count, count=0)))
                self.assertFalse(node._record_crowd_evidence(dict(count, count=2)))  # Picture would disagree.
                self.assertFalse(node._record_crowd_evidence(dict(count, stamp=dict(sec=9, nanosec=0))))
                self.assertEqual(node._record_object_evidence(rows['objects'], 9_000_000_000), 0)
                self.assertEqual(node._record_object_evidence([], 10_000_000_000), 0)
                self.assertTrue(node._record_crowd_evidence(count))
                self.assertEqual(node._record_object_evidence(rows['objects'], 10_000_000_000), 1)
            recorder.close()
            self.assertEqual(sorted(p.name for p in recorder.directory.rglob('*.jpg')),
                             ['bottle-01.jpg', 'personal-recognition-crowd-01.jpg'])
            self.assertEqual(len(node.warnings), 4)  # Each skipped picture is reported.
            node.evidence_recorder = None  # Logging disabled: requests still answer.
            self.assertFalse(node._record_crowd_evidence(count))
            self.assertEqual(node._record_object_evidence(rows['objects'], 10_000_000_000), 0)

    def test_people_save_only_once_per_named_confirmation_not_per_visible_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            # The deprecated interval must never suppress a facial confirmation.
            recorder = EvidenceRecorder(directory, interval=60.)
            self.addCleanup(recorder.close)
            frame = np.full((30, 40, 3), 100, np.uint8)
            rows = metadata()
            rows['objects'] = []
            person = rows['persons'][0]
            for index, changes in enumerate((
                    dict(identified=False, name=None, identity_state='detected'),
                    dict(identified=False, name='Caio', identity_state='confirmed'),
                    dict(identified=True, name=None, identity_state='confirmed'),
                    dict(identified=True, name='Caio', identity_state='temporarily_without_face'))):
                person.update(changes)
                rows['stamp']['nanosec'] = index
                recorder.observe(frame, rows, now=float(index))
            recorder.queue.join()
            self.assertFalse(list((recorder.directory/'people').iterdir()))

            person['identity_state'] = 'confirmed'
            rows['stamp']['nanosec'] = 4
            recorder.observe(frame, rows, now=4.)
            recorder.observe(frame, rows, now=100.)  # Same confirmation, even after the cooldown.
            person['identity_state'] = 'temporarily_without_face'
            rows['stamp']['nanosec'] = 5
            recorder.observe(frame, rows, now=101.)  # Name retained without new face evidence.
            person['identity_state'] = 'confirmed'
            rows['stamp']['nanosec'] = 6
            recorder.observe(frame, rows, now=101.1)  # Another genuine confirmation.
            recorder.close()
            folder = recorder.directory/'people'
            self.assertEqual(sorted(p.name for p in folder.glob('*.jpg')), ['caio-01.jpg', 'caio-02.jpg'])
            stamps = [json.loads(p.read_text())['stamp']['nanosec'] for p in sorted(folder.glob('*.json'))]
            self.assertEqual(stamps, [4, 6])

    def test_bad_box_and_disk_failure_do_not_kill_recording_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            errors = []
            recorder = EvidenceRecorder(directory, on_error=errors.append)
            self.addCleanup(recorder.close)
            rows = metadata()
            rows['persons'][0]['bbox'] = dict(x1=200, y1=2, x2=220, y2=10)
            frame = np.zeros((30, 40, 3), np.uint8)
            with patch('evidence.cv2.imencode', side_effect=OSError('disk/codec')):
                recorder.observe(frame, rows, now=1.)  # Box outside the frame: nothing queued.
                self.assertEqual(recorder.record_objects(frame, rows, rows['persons'] + rows['objects']), 1)
                recorder.queue.join()
            recorder.observe(frame, metadata(), now=3.)
            self.assertEqual(recorder.record_objects(frame, rows, rows['objects']), 1)
            recorder.close()
            self.assertEqual(len(errors), 1)
            self.assertTrue((recorder.directory/'people/caio-01.jpg').exists())
            self.assertTrue((recorder.directory/'objects/bottle-01.jpg').exists())
            self.assertEqual(safe_label('../../Cáiô / nome'), 'caio-nome')

    def test_default_data_is_inside_source_package(self):
        self.assertEqual(package_data_dir(), Path(__file__).resolve().parents[1]/'data')

    def test_buffer_rejects_old_future_and_frozen_frames_and_copies_metadata(self):
        buffer = EvidenceBuffer()
        frame, rows = np.zeros((30, 40, 3), np.uint8), metadata()
        header = SimpleNamespace(stamp=SimpleNamespace(sec=10, nanosec=0), frame_id='camera')
        buffer.observe(frame, header, rows, now=1.)
        rows['persons'][0]['name'] = 'changed'
        snapshot = buffer.snapshot(now=1.2, ros_now_ns=10_200_000_000, max_age=2.)
        self.assertEqual(snapshot[2]['persons'][0]['name'], 'Caio')
        self.assertIsNone(buffer.snapshot(now=1.2, ros_now_ns=9_000_000_000, max_age=2.))
        self.assertIsNone(buffer.snapshot(now=1.2, ros_now_ns=13_000_000_000, max_age=2.))
        self.assertIsNone(buffer.snapshot(now=4., ros_now_ns=10_000_000_000, max_age=2.))
