"""Stage 10: procedure evidence provenance, content dedup and safe PDF export."""

import importlib.util
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from rosie_interaction.reporting import ReportRecorder

try:
    from PIL import Image as PILImage
    PIL = True
except ImportError:
    PIL = False


def jpeg(color="red"):
    raw = io.BytesIO()
    PILImage.new("RGB", (90, 54), color).save(raw, format="JPEG")
    return raw.getvalue()


@unittest.skipUnless(PIL, "Pillow is required to verify actual JPEG data")
class TestEvidenceProvenance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rec = ReportRecorder(self.tmp.name, session_id="stage10")
        self.addCleanup(self.rec.close)

    def store(self, identifier="cam1", kind="person", label="Personal Recognition: crowd",
              scope="trial1", image=None):
        if image is None:
            image = jpeg()
        return self.rec.add_evidence_bytes(kind, image, label, identifier,
                                           annotated=True, capture_scope=scope)

    def test_same_id_retry_remains_idempotent(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store())
        self.assertEqual(len(self.rec.evidence("person")), 1)
        self.assertEqual(len(self.rec.evidence_details("person")), 1)

    def test_same_id_changed_jpeg_cannot_replace(self):
        self.assertTrue(self.store())
        self.assertFalse(self.store(image=jpeg("blue")))
        self.assertEqual(len(self.rec.evidence("person")), 1)

    def test_same_id_changed_capture_scope_is_rejected(self):
        self.assertTrue(self.store())
        # Same ID cannot satisfy another run, even with exactly same bytes.
        self.assertFalse(self.store(scope="trial2"))
        self.assertEqual(len(self.rec.evidence("person")), 1)
        self.assertEqual(self.rec.database.execute(
            "SELECT capture_scope FROM evidence_metadata WHERE evidence_id='cam1'"
        ).fetchone()[0], "trial1")

    def test_new_id_identical_jpeg_is_one_evidence_image(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2"))
        self.assertEqual(len(self.rec.evidence("person")), 1)
        self.assertEqual(len(list((Path(self.tmp.name) / "evidence").glob("*.jpg"))), 1)
        self.assertEqual(self.rec.database.execute(
            "SELECT count(*) FROM evidence_receipts").fetchone()[0], 2)

    def test_new_id_modified_image_is_new_capture(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2", image=jpeg("blue")))
        self.assertEqual(len(self.rec.evidence("person")), 2)

    def test_different_capture_scopes_keep_separate_evidence(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2", scope="trial2"))
        self.assertEqual(len(self.rec.evidence("person")), 2)

    def test_identical_frame_and_different_label_is_not_silently_conflated(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2", label="Personal Recognition: operator"))
        self.assertEqual(len(self.rec.evidence("person")), 2)

    def test_different_kind_does_not_share_evidence(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="obj", kind="object", label="Object Recognition: shelf"))
        self.assertEqual(len(self.rec.evidence("person")), 1)
        self.assertEqual(len(self.rec.evidence("object")), 1)

    def test_scope_too_long_rejected(self):
        self.assertFalse(self.store(scope="x" * 129))
        self.assertEqual(len(self.rec.evidence("person")), 0)

    def test_unaccepted_evidence_stays_unassigned(self):
        self.assertTrue(self.store())
        self.assertEqual(self.rec.evidence_details("person")[0][3:], ("", ""))

    def test_only_correct_procedure_can_associate(self):
        self.assertTrue(self.store())
        self.assertFalse(self.rec.associate_evidence("cam1", "person", "object_manipulation", "trial1"))
        self.assertEqual(self.rec.evidence_details("person")[0][3:], ("", ""))

    def test_accepted_evidence_associates_without_mutating_source(self):
        self.assertTrue(self.store())
        before = self.rec.evidence("person")[0][2]
        self.assertTrue(self.rec.associate_evidence("cam1", "person", "personal_recognition", "trial1"))
        self.assertEqual(self.rec.evidence_details("person")[0][3:],
                         ("personal_recognition", "trial1"))
        self.assertEqual(self.rec.evidence("person")[0][2], before)

    def test_association_rejects_cross_run_link_even_if_id_is_known(self):
        self.assertTrue(self.store())
        self.assertFalse(self.rec.associate_evidence(
            "cam1", "person", "personal_recognition", "trial2"))
        self.assertEqual(self.rec.evidence_details("person")[0][3:], ("", ""))

    def test_association_missing_id_rejected(self):
        self.assertFalse(self.rec.associate_evidence("missing", "person", "personal_recognition", "trial1"))

    def test_association_cannot_be_reassigned_to_different_run(self):
        self.assertTrue(self.store())
        self.assertTrue(self.rec.associate_evidence("cam1", "person", "personal_recognition", "trial1"))
        self.assertFalse(self.rec.associate_evidence("cam1", "person", "personal_recognition", "trial2"))
        self.assertEqual(self.rec.evidence_details("person")[0][4], "trial1")

    def test_association_on_second_id_links_single_deduplicated_image(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2"))
        self.assertTrue(self.rec.associate_evidence("cam2", "person", "personal_recognition", "trial1"))
        self.assertEqual(len(self.rec.evidence_details("person")), 1)
        self.assertEqual(self.rec.evidence_details("person")[0][3], "personal_recognition")

    def test_different_trial_associations_do_not_mix(self):
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2", scope="trial2"))
        self.assertTrue(self.rec.associate_evidence("cam1", "person", "personal_recognition", "trial1"))
        self.assertEqual(self.rec.evidence_details("person")[0][4], "trial1")
        self.assertEqual(self.rec.evidence_details("person")[1][3], "")

    def test_object_association(self):
        self.assertTrue(self.store(kind="object", label="Object Recognition: shelf"))
        self.assertTrue(self.rec.associate_evidence("cam1", "object", "object_manipulation", "trial1"))
        self.assertEqual(self.rec.evidence_details("object")[0][3], "object_manipulation")

    def test_restart_preserves_all_metadata(self):
        self.assertTrue(self.store())
        self.rec.associate_evidence("cam1", "person", "personal_recognition", "trial1")
        reopened = ReportRecorder(self.tmp.name, session_id="stage10")
        try:
            self.assertEqual(reopened.evidence_details("person")[0][4], "trial1")
            self.assertTrue(reopened.add_evidence_bytes(
                "person", jpeg(), "Personal Recognition: crowd", "cam2",
                annotated=True, capture_scope="trial1"
            ))
            self.assertEqual(len(reopened.evidence("person")), 1)
        finally:
            reopened.close()

    def test_old_sqlite_evidence_rows_are_still_readable(self):
        with self.rec.lock:
            self.rec.database.execute(
                "INSERT INTO evidence VALUES (?, ?, ?, ?, ?)",
                ("stage10", "2026-11-06T12:00:00+00:00", "person", "Legacy", "/tmp/not-real.jpg")
            )
            self.rec.database.commit()
        self.assertEqual(self.rec.evidence_details("person")[0][3:], ("", ""))

    @unittest.skipUnless(importlib.util.find_spec("reportlab") and
                         importlib.util.find_spec("pypdf"),
                         "ReportLab and pypdf required for text verification")
    def test_pdf_mentions_procedure_only_when_accepted(self):
        from pypdf import PdfReader
        self.assertTrue(self.store())
        self.assertTrue(self.store(identifier="cam2", scope="trial2", image=jpeg("blue")))
        self.assertTrue(self.rec.associate_evidence("cam1", "person", "personal_recognition", "trial1"))
        pdfs = self.rec.export_reports()
        personal = next(path for path in pdfs if "PersonalRecognition" in path.name)
        pages = PdfReader(str(personal)).pages
        text = "\n".join(page.extract_text() for page in pages)
        self.assertIn("Accepted by personal_recognition", text)
        self.assertIn("Unassigned camera evidence", text)
        self.assertIn("trial1", text)
        self.assertIn("this report is not referee validation", text)


if __name__ == "__main__":
    unittest.main()
