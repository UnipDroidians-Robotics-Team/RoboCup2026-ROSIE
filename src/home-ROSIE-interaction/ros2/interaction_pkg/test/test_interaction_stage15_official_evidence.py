"""Official Personal/Object evidence requirements: ten labeled objects, unique crowd IDs."""
from rule_flow_fakes import ConfirmedAction
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.evidence_receiver import receive_evidence
from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.reporting import ReportRecorder
from rosie_interaction.vision_persons import VisionPersons

try:
    from PIL import Image as PILImage
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def jpeg():
    data = io.BytesIO()
    PILImage.new('RGB', (400, 250), 'white').save(data, format='JPEG')
    return data.getvalue()


def captured(names, categories, identifiers, evidence_id='shelf_overview'):
    return SimpleNamespace(
        evidence_id=evidence_id, kind='object',
        label='Object Recognition: collection shelf', annotated=True,
        names=list(names), classes=list(categories), ids=list(identifiers),
        image=SimpleNamespace(format='jpeg', data=jpeg())
    )


@unittest.skipUnless(HAS_PIL, 'Pillow required')
class TestObjectEvidenceReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.report = ReportRecorder(self.tmp.name, 'official_stage15')
        self.addCleanup(self.report.close)
        self.names = [f'Visible grocery product number {i:02d}' for i in range(10)]
        self.categories = ['Tableware', 'Cutlery', 'Heavy Object', 'Tiny Object',
                           'Fragile Object', 'Pourable', 'Bags', 'Trays',
                           'Deformable Object', 'Trash Bags']
        self.ids = [f'box_{i}' for i in range(10)]

    def test_ten_annotated_objects_not_rejected_by_caption_limit(self):
        good, explanation = receive_evidence(
            self.report, captured(self.names, self.categories, self.ids),
            capture_scope='trial1'
        )
        self.assertTrue(good, explanation)
        self.assertEqual(len(self.report.evidence('object')), 1)
        image_path = self.report.evidence('object')[0][2]
        self.assertEqual(len(self.report.evidence_detections_for(image_path)), 10)
        self.assertLessEqual(len(self.report.evidence('object')[0][1]), 300)

    def test_all_names_classes_and_ids_survive_database_restart(self):
        self.assertTrue(receive_evidence(
            self.report, captured(self.names, self.categories, self.ids),
            capture_scope='trial1')[0])
        reopened = ReportRecorder(self.tmp.name, 'official_stage15')
        try:
            image_path = reopened.evidence('object')[0][2]
            self.assertEqual(reopened.evidence_detections_for(image_path),
                             list(zip(self.names, self.categories, self.ids)))
        finally:
            reopened.close()

    def test_duplicate_receipt_does_not_duplicate_detections(self):
        first = captured(self.names, self.categories, self.ids)
        self.assertTrue(receive_evidence(self.report, first, capture_scope='trial1')[0])
        self.assertTrue(receive_evidence(self.report, first, capture_scope='trial1')[0])
        second = captured(self.names, self.categories, self.ids, evidence_id='second_id')
        self.assertTrue(receive_evidence(self.report, second, capture_scope='trial1')[0])
        self.assertEqual(len(self.report.evidence('object')), 1)
        self.assertEqual(len(self.report.evidence_detections_for(
            self.report.evidence('object')[0][2])), 10)

    def test_same_jpeg_and_id_cannot_relabel_object_category(self):
        first = captured(self.names, self.categories, self.ids)
        self.assertTrue(receive_evidence(self.report, first, capture_scope='trial1')[0])
        changed = list(self.categories)
        changed[3] = 'Invented Class'
        self.assertFalse(receive_evidence(
            self.report, captured(self.names, changed, self.ids),
            capture_scope='trial1')[0])

    def test_same_jpeg_new_id_cannot_relabel_category(self):
        self.assertTrue(receive_evidence(
            self.report, captured(self.names, self.categories, self.ids),
            capture_scope='trial1')[0])
        changed = list(self.categories)
        changed[3] = 'Invented Class'
        self.assertFalse(receive_evidence(
            self.report, captured(self.names, changed, self.ids, 'other'),
            capture_scope='trial1')[0])
        self.assertEqual(len(self.report.evidence('object')), 1)

    def test_old_evidence_without_structured_detections_remains_readable(self):
        self.assertTrue(self.report.add_evidence_bytes(
            'object', jpeg(), 'Legacy shelf image', 'legacy',
            annotated=True, capture_scope='old_trial'))
        path = self.report.evidence('object')[0][2]
        self.assertEqual(self.report.evidence_detections_for(path), [])

    def test_source_label_over_300_remains_rejected(self):
        good, _ = receive_evidence(
            self.report, captured(self.names, self.categories, self.ids),
            capture_scope='trial1'
        )
        self.assertTrue(good)
        invalid = captured(self.names, self.categories, self.ids, 'huge_label')
        invalid.label = 'X' * 301
        self.assertFalse(receive_evidence(self.report, invalid, capture_scope='trial1')[0])

    def test_official_report_lists_all_ten_individual_objects(self):
        import importlib.util
        if not importlib.util.find_spec('reportlab'):
            self.skipTest('PDF rendering needs ReportLab')
        if not (importlib.util.find_spec('fitz') or importlib.util.find_spec('pypdf')):
            self.skipTest('PDF text inspection needs optional PyMuPDF or pypdf')
        self.assertTrue(receive_evidence(
            self.report, captured(self.names, self.categories, self.ids),
            capture_scope='trial1')[0])
        path = next(item for item in self.report.export_reports()
                    if 'ObjectRecognition' in item.name)
        if importlib.util.find_spec('fitz'):
            import fitz
            with fitz.open(path) as pdf:
                content = '\n'.join(page.get_text() for page in pdf)
        else:
            from pypdf import PdfReader
            content = '\n'.join(page.extract_text() for page in PdfReader(str(path)).pages)
        for i, name in enumerate(self.names):
            self.assertIn(name, content)
            self.assertIn(self.ids[i], content)
            self.assertIn(self.categories[i], content)
        self.assertIn('Bounding box 10', content)
        self.assertIn('not verified against', content)


class FakeVision:
    def __init__(self):
        self.callback = None

    def send_count_people_request(self, on_finished=None):
        self.callback = on_finished
        return True

    def is_active(self):
        return False

    def cancel_current(self):
        return False


class TestCrowdEvidenceIdentity(unittest.TestCase):
    def setUp(self):
        self.now = 200.
        self.vision = FakeVision()
        self.persons = VisionPersons(clock=lambda: self.now)
        self.executor = PersonalRecognitionExecutor(
            self.vision, Mock(), Mock(),
            clock=lambda: self.now, persons=self.persons, approach=ConfirmedAction())
        self.assertTrue(self.executor.start())
        p = self.executor.procedure
        p.operator_name = 'Alice'
        self.assertTrue(p.registration_finished(True, 7))
        self.assertTrue(p.registration_announcement_finished())
        self.now += 60
        self.executor.update()
        self.assertTrue(self.executor.turn_started())
        self.assertTrue(self.executor.turn_finished(True))
        self.executor.speech_finished(self.executor.pending_announcement)
        self.assertEqual(self.executor.procedure.state, 'counting')
        self.vision.callback(True, 3)
        self.executor.speech_finished(self.executor.pending_announcement)
        self.persons.receive(json.dumps({'persons': [
            {'identified': True, 'person_id': 7, 'name': 'Alice'},
            {'identified': False, 'track_id': 8},
            {'identified': False, 'track_id': 9}]}))
        self.executor.update()
        self.executor.update()
        self.assertTrue(self.executor.speech_finished(self.executor.recognition_announcement))
        self.assertEqual(self.executor.procedure.state, 'awaiting_evidence')

    def frame(self, ids, eid='crowd'):
        return SimpleNamespace(
            evidence_id=eid, kind='person', annotated=True,
            label='Personal Recognition: crowd',
            names=['Alice', '', ''], classes=['person'] * 3, ids=list(ids))

    def test_unique_crowd_box_ids_allow_count_confirmation(self):
        self.assertTrue(self.executor.evidence_received(self.frame(['7', '8', '9'])))
        self.assertTrue(self.executor.procedure.crowd_evidence)

    def test_duplicate_box_ids_cannot_prove_three_people(self):
        self.assertFalse(self.executor.evidence_received(self.frame(['7', '7', '8'])))
        self.assertFalse(self.executor.procedure.crowd_evidence)

    def test_empty_box_ids_cannot_prove_three_people(self):
        self.assertFalse(self.executor.evidence_received(self.frame(['7', '', '9'])))
        self.assertFalse(self.executor.procedure.crowd_evidence)

    def test_whitespace_duplicate_box_ids_are_invalid(self):
        self.assertFalse(self.executor.evidence_received(self.frame(['7', ' 7 ', '9'])))
        self.assertFalse(self.executor.procedure.crowd_evidence)


if __name__ == '__main__':
    unittest.main()
