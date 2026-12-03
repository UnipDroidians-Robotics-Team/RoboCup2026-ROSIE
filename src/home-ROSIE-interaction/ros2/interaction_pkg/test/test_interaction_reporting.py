"""Competition records and PDF export tested without live ROS 2."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

from rosie_interaction.reporting import ReportRecorder


HAS_REPORTLAB = importlib.util.find_spec('reportlab') is not None
HAS_PIL = importlib.util.find_spec('PIL') is not None


class TestReporting(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        self.report = ReportRecorder(self.path, session_id='session_001')
        self.addCleanup(self.report.close)

    def test_recognized_words_are_logged_without_audio(self):
        self.assertTrue(self.report.record('recognized_speech', "Hi Rosie, I'm Alice"))
        self.assertEqual(self.report.events('recognized_speech')[0][2], "Hi Rosie, I'm Alice")
        self.assertFalse((self.path / 'raw_audio.wav').exists())

    def test_empty_and_unknown_events_are_rejected(self):
        self.assertFalse(self.report.record('unknown', 'some text'))
        self.assertFalse(self.report.record('recognized_speech', '  '))
        self.assertFalse(self.report.record('action', None))
        self.assertEqual(self.report.events(), [])

    def test_guide_records_intent_and_parameters(self):
        guide = {'intent': 'manipulate_object', 'operation': 'pick', 'object_name': 'cup'}
        self.assertTrue(self.report.record_guide(guide))
        self.assertIn('object_name: cup', self.report.events()[0][2])
        self.assertIn('Intent: manipulate_object', self.report.events()[0][2])

    def test_invalid_guide_rejected(self):
        self.assertFalse(self.report.record_guide({}))
        self.assertFalse(self.report.record_guide('not a guide'))

    def test_order_and_categories_are_preserved(self):
        self.report.record('recognized_speech', 'First')
        self.report.record('action', 'Goal accepted')
        self.report.record('robot_speech', 'I am going to the kitchen')
        self.assertEqual([row[1] for row in self.report.events()], [
            'recognized_speech', 'action', 'robot_speech'
        ])
        self.assertEqual(len(self.report.events('recognized_speech')), 1)

    def test_records_are_durable_across_reopening(self):
        self.report.record('recognized_speech', 'Where is the kitchen?')
        another = ReportRecorder(self.path, session_id='session_001')
        try:
            self.assertEqual(another.events()[0][2], 'Where is the kitchen?')
        finally:
            another.close()

    def test_another_session_is_separate(self):
        self.report.record('recognized_speech', 'Session one')
        another = ReportRecorder(self.path, session_id='session_002')
        try:
            self.assertEqual(another.events(), [])
        finally:
            another.close()

    def test_person_evidence_requires_explicit_annotated_image(self):
        image = self.path / 'operator.png'
        image.write_bytes(b'placeholder')
        self.assertFalse(self.report.add_evidence('person', image, 'operator'))

    def test_object_evidence_rejects_missing_image(self):
        self.assertFalse(self.report.add_evidence('object', self.path / 'missing.png', 'cup'))
        self.assertEqual(self.report.evidence('object'), [])

    def test_person_evidence_rejects_invalid_labels(self):
        image = self.path / 'test.png'
        image.write_bytes(b'not a real png')
        self.assertFalse(self.report.add_evidence('person', image, ''))

    @unittest.skipUnless(HAS_REPORTLAB, 'ReportLab is required for PDF export')
    def test_pdf_export_generates_real_general_and_speech_logs(self):
        self.report.record('recognized_speech', "Hi Rosie, what's your name?")
        self.report.record_guide({'intent': 'identity_quest'})
        self.report.record('robot_speech', 'My name is Rosie.')
        files = self.report.export_reports()
        self.assertEqual(len(files), 2)
        self.assertTrue(all(path.is_file() and path.stat().st_size > 500 for path in files))
        self.assertIn('UnipDroidians_ActionsPerceptions_session_001', files[0].name)
        if importlib.util.find_spec('pypdf') is None:
            return
        from pypdf import PdfReader
        general_text = '\n'.join(page.extract_text() for page in PdfReader(files[0]).pages)
        speech_text = '\n'.join(page.extract_text() for page in PdfReader(files[1]).pages)
        self.assertIn('My name is Rosie', general_text)
        self.assertIn('Hi Rosie', speech_text)

    @unittest.skipUnless(HAS_REPORTLAB and HAS_PIL, 'ReportLab and Pillow required')
    def test_evidence_pdf_contains_true_image_and_label(self):
        from PIL import Image as PILImage
        image = self.path / 'annotated_detection.png'
        PILImage.new('RGB', (100, 80), 'white').save(image)
        self.assertTrue(self.report.add_evidence('object', image, 'bottle - confidence 0.93'))
        self.assertTrue(self.report.add_evidence('person', image, 'operator - bounding box', annotated=True))
        files = self.report.export_reports()
        self.assertEqual(len(files), 2)
        if importlib.util.find_spec('pypdf') is None:
            return
        from pypdf import PdfReader
        object_file = next(path for path in files if 'ObjectRecognition_' in path.name)
        reader = PdfReader(object_file)
        self.assertIn('bottle', reader.pages[0].extract_text())
        self.assertTrue(reader.pages[0].images)

    @unittest.skipUnless(HAS_REPORTLAB, 'ReportLab is required for PDF export')
    def test_untrusted_text_does_not_break_pdf_layout(self):
        self.report.record('robot_speech', 'Some <unknown> & "quoted" words')
        files = self.report.export_reports()
        self.assertEqual(len(files), 1)


if __name__ == '__main__':
    unittest.main()
