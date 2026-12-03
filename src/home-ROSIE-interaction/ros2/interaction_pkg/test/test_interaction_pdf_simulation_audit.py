"""Offline PDF audit: entirely synthetic data, never a physical robot result."""

import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rosie_interaction.reporting import ReportRecorder

HAS_PDF_DEPS = all(importlib.util.find_spec(name) is not None
                   for name in ("reportlab", "pypdf", "PIL"))


@unittest.skipUnless(HAS_PDF_DEPS, "PDF audit requires reportlab, pypdf and Pillow")
class TestPDFSimulationAudit(unittest.TestCase):
    def setUp(self):
        from pypdf import PdfReader
        from PIL import Image as PILImage
        self.reader = PdfReader
        self.image = PILImage
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        self.report = ReportRecorder(self.path, session_id="synthetic_audit")
        self.addCleanup(self.report.close)

    def pdf_text(self, path):
        return "\n".join(page.extract_text() or "" for page in self.reader(path).pages)

    def jpeg(self):
        buffer = io.BytesIO()
        self.image.new("RGB", (560, 380), "white").save(buffer, format="JPEG")
        return buffer.getvalue()

    def test_empty_session_never_creates_person_or_object_evidence(self):
        names = {p.name for p in self.report.export_reports()}
        self.assertEqual(len(names), 0)
        self.assertFalse(any("PersonalRecognition_" in name or "ObjectRecognition_" in name for name in names))
        self.assertEqual(list(self.path.rglob("*.pdf")), [])

    def test_aborted_action_unavailable_count_and_failed_restaurant_are_not_success(self):
        self.assertTrue(self.report.record_action_result(
            "NavigateToLocation", 6, SimpleNamespace(success=False, message="Navigation aborted")))
        self.assertTrue(self.report.record_service_result(
            "CountPeople", SimpleNamespace(success=False, count=-1)))
        procedure = SimpleNamespace(
            state="failed", bar_location="bar", failure_reason="Navigation aborted",
            delivered_count=0, customers=[dict(
                id="track:1", reached=False, table_location="restaurant_table_1",
                status="waiting", order=["bottle", "apple"],
                collected=[], delivered=[])]
        )
        self.assertTrue(self.report.record_restaurant_run(procedure, "failed"))
        self.report.export_reports()
        actions = self.pdf_text(next(self.path.rglob("*ActionsPerceptions*.pdf")))
        restaurant = self.pdf_text(next(self.path.rglob("*Restaurant_synthetic_audit.pdf")))
        self.assertIn("confirmed_success: False", actions)
        self.assertIn("status: aborted", actions)
        self.assertIn("available: False", actions)
        self.assertIn("count: -1", actions)
        self.assertIn("Executor result: failed", restaurant)
        self.assertIn("FSM registered deliveries: 0", restaurant)
        self.assertIn("Delivered on table (FSM): none confirmed", restaurant)
        self.assertNotIn("Delivered on table (FSM): bottle", restaurant)

    def test_unanswered_verbal_question_keeps_empty_answer_and_no_score(self):
        self.assertTrue(self.report.record_verbal_run({
            "run_id": "verbal_01", "finished_reason": "stopped",
            "recognized_questions": 2, "elapsed_seconds": 8.0,
            "questions": [
                dict(number=1, status="answered", latency_seconds=1.2,
                     question="Where is Brazil?", answer="South America."),
                dict(number=2, status="unanswered", latency_seconds=2.0,
                     question="What number am I thinking?", answer=""),
            ],
        }))
        self.report.export_reports()
        content = self.pdf_text(next(self.path.rglob("*VerbalInteraction*.pdf")))
        self.assertIn("recognized: 2/6", content)
        self.assertIn("unanswered", content)
        self.assertIn("answer attempted: none", content)
        self.assertIn("does not certify correct answers", content)

    def test_real_jpeg_and_ten_vision_identifiers_without_invented_association(self):
        jpg = self.jpeg()
        detections = [(f"Object {i}", f"Class {i}", f"box_{i}") for i in range(10)]
        self.assertTrue(self.report.add_evidence_bytes(
            "object", jpg, "Shelf", "object_01", annotated=True,
            capture_scope="run_01", detections=detections))
        self.assertTrue(self.report.associate_evidence(
            "object_01", "object", "object_manipulation", "run_01"))
        self.assertTrue(self.report.add_evidence_bytes(
            "person", jpg, "Crowd", "person_01", annotated=True,
            capture_scope="run_02"))
        outputs = self.report.export_reports()
        self.assertEqual(len(outputs), 2)
        obj = next(p for p in outputs if "ObjectRecognition" in p.name)
        person = next(p for p in outputs if "PersonalRecognition" in p.name)
        self.assertTrue(any(page.images for page in self.reader(obj).pages))
        self.assertTrue(any(page.images for page in self.reader(person).pages))
        object_text = self.pdf_text(obj)
        person_text = self.pdf_text(person)
        self.assertIn("Accepted by object_manipulation", object_text)
        self.assertIn("Bounding box 10", object_text)
        for i in range(10):
            self.assertIn(f"box_{i}", object_text)
            self.assertIn(f"Class {i}", object_text)
        self.assertIn("Unassigned camera evidence", person_text)
        self.assertNotIn("Accepted by personal_recognition", person_text)

    def test_missing_source_jpeg_moves_outdated_pdf_out_of_current_reports(self):
        self.assertTrue(self.report.add_evidence_bytes(
            "object", self.jpeg(), "Shelf", "object_01", annotated=True))
        exported = self.report.export_reports()
        old = next(p for p in exported if "ObjectRecognition" in p.name)
        self.assertTrue(old.is_file())
        Path(self.report.evidence("object")[0][2]).unlink()
        latest = self.report.export_reports()
        self.assertFalse(any("ObjectRecognition" in p.name for p in latest))
        self.assertFalse(old.exists(), "Stale PDF cannot remain current")
        archived = list((self.path / "diagnostics" / "synthetic_audit" / "stale_reports").glob("*ObjectRecognition*.pdf"))
        self.assertEqual(len(archived), 1, "Keep the old bytes for recovery")
        self.assertIn("Shelf", self.pdf_text(archived[0]))

    def test_repeated_export_with_valid_image_does_not_archive_it(self):
        self.assertTrue(self.report.add_evidence_bytes(
            "object", self.jpeg(), "Shelf", "object_01", annotated=True))
        first = next(p for p in self.report.export_reports() if "ObjectRecognition" in p.name)
        second = next(p for p in self.report.export_reports() if "ObjectRecognition" in p.name)
        self.assertEqual(first, second)
        self.assertTrue(second.is_file())
        self.assertFalse((self.path / "diagnostics" / "synthetic_audit" / "stale_reports").exists())

    def test_long_recognition_log_keeps_final_entry_in_pdf(self):
        for i in range(130):
            self.assertTrue(self.report.record("recognized_speech", f"Transcript {i:03d}"))
        self.report.export_reports()
        target = next(self.path.rglob("*SpeechRecognition*.pdf"))
        reader = self.reader(target)
        self.assertGreater(len(reader.pages), 1)
        text = self.pdf_text(target)
        self.assertIn("Transcript 000", text)
        self.assertIn("Transcript 129", text)


if __name__ == "__main__":
    unittest.main()
