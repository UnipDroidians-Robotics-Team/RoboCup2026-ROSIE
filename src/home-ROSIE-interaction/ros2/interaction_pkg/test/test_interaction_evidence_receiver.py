"""Check ROSIE image evidence transport, validation, persistence and reports."""

import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rosie_interaction.evidence_receiver import receive_evidence
from rosie_interaction.reporting import ReportRecorder

try:
    from PIL import Image as PILImage
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def jpeg(color='white'):
    stream = io.BytesIO()
    PILImage.new('RGB', (64, 48), color).save(stream, format='JPEG')
    return stream.getvalue()


def request(**changes):
    defaults = {
        'evidence_id': 'vision_001', 'kind': 'person', 'label': 'Registered people',
        'annotated': True, 'names': ['Ana'], 'classes': ['person'], 'ids': ['19'],
        'image': SimpleNamespace(format='jpeg', data=jpeg()),
    }
    defaults.update(changes)
    return SimpleNamespace(**defaults)


@unittest.skipUnless(HAS_PIL, 'Pillow required for image validation')
class TestEvidenceReceiver(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.report = ReportRecorder(directory=self.tmp.name, session_id='session_evidence')
        self.addCleanup(self.report.close)

    def test_valid_person_image_saved_with_metadata(self):
        ok, message = receive_evidence(self.report, request())
        self.assertTrue(ok, message)
        evidence = self.report.evidence('person')
        self.assertEqual(len(evidence), 1)
        self.assertIn('Ana / person / ID 19', evidence[0][1])
        self.assertEqual(Path(evidence[0][2]).read_bytes(), jpeg())

    def test_object_image_saved_with_class_and_id(self):
        ok, _ = receive_evidence(self.report, request(
            kind='object', evidence_id='obj_001', label='Shelf',
            names=['Bottle'], classes=['Beverage'], ids=['23']))
        self.assertTrue(ok)
        self.assertIn('Bottle / Beverage / ID 23', self.report.evidence('object')[0][1])

    def test_duplicate_delivery_only_stored_once(self):
        first = request()
        self.assertTrue(receive_evidence(self.report, first)[0])
        self.assertTrue(receive_evidence(self.report, first)[0])
        self.assertEqual(len(self.report.evidence('person')), 1)

    def test_same_id_with_changed_image_is_rejected(self):
        self.assertTrue(receive_evidence(self.report, request())[0])
        newer = request(image=SimpleNamespace(format='jpeg', data=jpeg('black')))
        self.assertFalse(receive_evidence(self.report, newer)[0])
        self.assertEqual(len(self.report.evidence('person')), 1)

    def test_same_id_with_changed_label_is_rejected(self):
        self.assertTrue(receive_evidence(self.report, request())[0])
        self.assertFalse(receive_evidence(self.report, request(label='Different evidence'))[0])
        self.assertEqual(len(self.report.evidence('person')), 1)

    def test_duplicate_ids_allowed_in_new_session(self):
        self.assertTrue(receive_evidence(self.report, request())[0])
        second = ReportRecorder(directory=self.tmp.name, session_id='session_two')
        try:
            self.assertTrue(receive_evidence(second, request())[0])
            self.assertEqual(len(second.evidence('person')), 1)
        finally:
            second.close()

    def test_person_must_be_annotated(self):
        self.assertFalse(receive_evidence(self.report, request(annotated=False))[0])

    def test_object_must_be_annotated(self):
        self.assertFalse(receive_evidence(self.report, request(kind='object', annotated=False))[0])

    def test_unsupported_kind_is_rejected(self):
        self.assertFalse(receive_evidence(self.report, request(kind='animal'))[0])

    def test_invalid_image_data_is_rejected(self):
        invalid = request(image=SimpleNamespace(format='jpeg', data=b'not jpeg'))
        self.assertFalse(receive_evidence(self.report, invalid)[0])
        self.assertEqual(self.report.evidence('person'), [])

    def test_wrong_ros_image_format_is_rejected(self):
        wrong = request(image=SimpleNamespace(format='png', data=jpeg()))
        self.assertFalse(receive_evidence(self.report, wrong)[0])

    def test_ros_compressed_jpeg_format_is_accepted(self):
        valid = request(image=SimpleNamespace(format='bgr8; jpeg compressed bgr8', data=jpeg()))
        self.assertTrue(receive_evidence(self.report, valid)[0])

    def test_invalid_evidence_id_is_rejected(self):
        self.assertFalse(receive_evidence(self.report, request(evidence_id='../escape'))[0])

    def test_missing_label_is_rejected(self):
        self.assertFalse(receive_evidence(self.report, request(label=''))[0])

    def test_metadata_arrays_must_match(self):
        self.assertFalse(receive_evidence(self.report, request(ids=[]))[0])

    def test_missing_reporter_is_rejected(self):
        ok, message = receive_evidence(None, request())
        self.assertFalse(ok)
        self.assertIn('unavailable', message)

    def test_maximum_size_is_enforced(self):
        oversized = request(image=SimpleNamespace(format='jpeg', data=b'\0' * (4 * 1024 * 1024 + 1)))
        self.assertFalse(receive_evidence(self.report, oversized)[0])

    @unittest.skipUnless(importlib.util.find_spec('reportlab'), 'ReportLab required')
    def test_evidence_appears_in_correct_pdf(self):
        self.assertTrue(receive_evidence(self.report, request())[0])
        files = self.report.export_reports()
        self.assertEqual(len(files), 1)
        self.assertEqual(sum('PersonalRecognition_' in f.name for f in files), 1)
        self.assertFalse(any('ObjectRecognition_' in f.name for f in files))


if __name__ == '__main__':
    unittest.main()
