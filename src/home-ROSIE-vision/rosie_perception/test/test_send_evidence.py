from concurrent.futures import Future
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from rosie_evidence_interfaces.srv import SubmitEvidence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from evidence import EvidenceRecorder
from send_evidence_service import SavedEvidenceSender, MAX_JPEG_BYTES
from test_evidence import metadata


class SendEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.node = Mock()
        self.sender = SavedEvidenceSender(self.node, receiver='/rosie/interaction/submit_evidence',
                                          timeout=2., retry_seconds=1., max_attempts=2)
        self.addCleanup(self.sender.close)
        self.remote = Future()
        self.sender.client.call_async.return_value = self.remote
        self.sender.client.service_is_ready.return_value = True
        self.clock = patch('send_evidence_service.time.monotonic', return_value=1.)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)

    def save(self, *, people=True):
        recorder = EvidenceRecorder(self.root, on_saved=self.sender.enqueue)
        self.addCleanup(recorder.close)
        rows, frame = metadata(), np.full((30, 40, 3), 80, np.uint8)
        if people:
            recorder.observe(frame, rows, now=1.)
        else:
            # As attached by the object catalog for an official competition object.
            rows['objects'][0]['category'] = 'Drinks'
            recorder.record_objects(frame, rows, rows['objects'])
        recorder.close()
        path = next(recorder.directory.rglob('*.jpg'))
        return path, json.loads(path.with_suffix('.json').read_text())

    def test_sends_saved_jpeg_byte_for_byte_with_its_detection(self):
        path, record = self.save()
        self.sender.client.call_async.assert_not_called()  # Disk worker never calls ROS.
        self.sender.tick()
        payload = self.sender.client.call_async.call_args.args[0]
        self.assertEqual(bytes(payload.image.data), path.read_bytes())
        self.assertEqual(payload.evidence_id, record['evidence_id'])
        self.assertEqual((payload.kind, payload.label, payload.annotated),
                         ('person', 'Personal Recognition: Caio', True))
        self.assertEqual((list(payload.names), list(payload.classes), list(payload.ids)),
                         (['Caio'], ['person'], ['8']))
        self.assertEqual(payload.image.header.stamp.sec, record['stamp']['sec'])
        self.assertEqual(payload.image.header.frame_id, record['frame_id'])
        self.assertEqual(payload.image.format, 'jpeg')
        self.assertIsNotNone(cv2.imdecode(np.frombuffer(payload.image.data, np.uint8), cv2.IMREAD_COLOR))
        self.remote.set_result(SubmitEvidence.Response(success=True, message='persisted'))
        self.sender.tick()
        self.assertIsNone(self.sender.current)
        self.sender.tick()
        self.sender.client.call_async.assert_called_once()

    def test_object_crop_uses_same_file_and_object_kind(self):
        path, _ = self.save(people=False)
        self.sender.tick()
        payload = self.sender.client.call_async.call_args.args[0]
        self.assertEqual((payload.kind, payload.label), ('object', 'bottle-01'))
        self.assertEqual((list(payload.names), list(payload.classes), list(payload.ids)),
                         (['bottle'], ['Drinks'], ['run:39:2']))
        self.assertEqual(bytes(payload.image.data), path.read_bytes())

    def test_crowd_frame_is_sent_with_one_entry_per_person(self):
        recorder = EvidenceRecorder(self.root, on_saved=self.sender.enqueue)
        self.addCleanup(recorder.close)
        rows = metadata()
        box = dict(x1=30, y1=3, x2=39, y2=26)
        rows['persons'] += [dict(class_name='person', name=None, identified=False, track_id=tid, bbox=box)
                            for tid in (9, None)]
        self.assertTrue(recorder.record_crowd(np.full((30, 40, 3), 80, np.uint8), rows))
        recorder.close()
        path = next(recorder.directory.rglob('*.jpg'))
        self.sender.tick()
        payload = self.sender.client.call_async.call_args.args[0]
        self.assertEqual((payload.kind, payload.label, payload.annotated),
                         ('person', 'Personal Recognition: crowd', True))
        self.assertEqual(list(payload.names), ['Caio', '', ''])
        self.assertEqual(list(payload.classes), ['person']*3)
        self.assertEqual(list(payload.ids), ['8', '9', 'untracked-3'])
        self.assertEqual(bytes(payload.image.data), path.read_bytes())
        self.assertEqual(cv2.imdecode(np.frombuffer(payload.image.data, np.uint8), cv2.IMREAD_COLOR).shape,
                         (30, 40, 3))

    def test_record_without_detection_arrays_is_kept_on_disk_but_not_sent(self):
        path, record = self.save()
        self.sender.tick()
        self.sender.current = None
        self.sender.client.call_async.reset_mock()
        for broken in (dict(record, ids=['']), dict(record, names=[]), {k: v for k, v in record.items() if k != 'ids'}):
            with self.assertRaises((ValueError, KeyError)):
                self.sender.enqueue(path, broken)
        self.sender.tick()
        self.sender.client.call_async.assert_not_called()
        self.assertTrue(path.exists())

    def test_visible_objects_are_submitted_only_when_requested(self):
        recorder = EvidenceRecorder(self.root, interval=0, on_saved=self.sender.enqueue)
        self.addCleanup(recorder.close)
        rows = metadata()
        rows['persons'] = []
        frame = np.full((30, 40, 3), 80, np.uint8)
        for frame_no in range(100):
            rows['stamp']['sec'] = 10+frame_no
            recorder.observe(frame, rows, now=float(frame_no))
        recorder.queue.join()
        self.sender.tick()
        self.sender.client.call_async.assert_not_called()
        recorder.record_objects(frame, rows, rows['objects'])
        recorder.close()
        self.sender.tick()
        self.remote.set_result(SubmitEvidence.Response(success=True))
        self.sender.tick()
        self.sender.tick()
        self.sender.client.call_async.assert_called_once()
        self.assertEqual(len(list(recorder.directory.rglob('*.jpg'))), 1)

    def test_unavailable_receiver_keeps_queue_without_network_call(self):
        path, _ = self.save()
        self.sender.client.service_is_ready.return_value = False
        for _ in range(3):
            self.sender.tick()
        self.sender.client.call_async.assert_not_called()
        self.assertTrue(path.exists())
        self.assertEqual(self.sender.current['attempts'], 0)
        self.sender.client.service_is_ready.return_value = True
        self.sender.tick()
        self.sender.client.call_async.assert_called_once()

    def test_timeout_retries_same_id_and_identical_payload_then_stops_on_success(self):
        self.save()
        self.sender.tick()
        first = self.sender.client.call_async.call_args.args[0]
        self.now.return_value = 3.1
        self.sender.tick()
        self.assertTrue(self.remote.cancelled())
        self.sender.client.remove_pending_request.assert_called_once_with(self.remote)
        self.sender.tick()
        self.sender.client.call_async.assert_called_once()
        self.remote = Future()
        self.sender.client.call_async.return_value = self.remote
        self.now.return_value = 4.2
        self.sender.tick()
        second = self.sender.client.call_async.call_args.args[0]
        self.assertEqual(second.evidence_id, first.evidence_id)
        self.assertEqual(bytes(second.image.data), bytes(first.image.data))
        self.remote.set_result(SubmitEvidence.Response(success=True))
        self.sender.tick()
        self.assertIsNone(self.sender.current)

    def test_failure_has_bounded_retries_and_preserves_local_image(self):
        path, _ = self.save()
        self.sender.tick()
        self.remote.set_result(SubmitEvidence.Response(success=False, message='not stored'))
        self.sender.tick()
        self.now.return_value = 2.1
        self.sender.client.call_async.side_effect = RuntimeError('transport unavailable')
        self.sender.tick()
        self.assertIsNone(self.sender.current)
        self.assertEqual(self.sender.client.call_async.call_count, 2)
        self.assertTrue(path.exists())
        self.node.get_logger.return_value.warning.assert_called()

    def test_failed_disk_write_never_triggers_submission(self):
        recorder = EvidenceRecorder(self.root, on_saved=self.sender.enqueue)
        self.addCleanup(recorder.close)
        with patch('evidence.cv2.imencode', side_effect=OSError('write failure')):
            recorder.observe(np.zeros((30, 40, 3), np.uint8), metadata(), now=1.)
            recorder.queue.join()
        self.sender.tick()
        self.sender.client.call_async.assert_not_called()

    def test_oversized_file_is_preserved_but_not_recompressed_or_sent(self):
        path, _ = self.save()
        with path.open('wb') as stream:
            stream.truncate(MAX_JPEG_BYTES + 1)
        self.sender.tick()
        self.assertIsNone(self.sender.current)
        self.sender.client.call_async.assert_not_called()
        self.assertEqual(path.stat().st_size, MAX_JPEG_BYTES + 1)

    def test_queue_limit_does_not_delete_the_saved_files(self):
        self.sender.queue = __import__('queue').Queue(maxsize=1)
        one, _ = self.save()
        two, _ = self.save(people=False)
        self.assertEqual(self.sender.queue.qsize(), 1)
        self.assertTrue(one.exists() and two.exists())
        self.node.get_logger.return_value.warning.assert_called()
