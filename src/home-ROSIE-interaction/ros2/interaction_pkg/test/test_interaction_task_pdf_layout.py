"""Closed-run PDFs: real files/layout, synthetic data; no robot actions."""
import io
import json
import shutil
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from rosie_interaction.reporting import ReportRecorder
from rosie_interaction.task_report_pdf import TITLES
from rosie_interaction.task_report_pdf import display_recognized_speech
from rosie_interaction.wake_words import WAKE_WORD_ALIASES


@pytest.mark.parametrize('alias', WAKE_WORD_ALIASES + ('Rose\u0301', 'BRUCE'))
def test_pdf_wake_alias_preserves_greeting_punctuation_and_question(alias):
    assert display_recognized_speech(f'Hello, {alias}, who is Bruce?') == 'Hello, Rosie, who is Bruce?'


@pytest.mark.parametrize('phrase', ['My name is Bruce.', 'Who is Ruth?',
                                   'What are the rules?', 'Bruceville, follow me.',
                                   'Someone said Bruce, follow me.'])
def test_pdf_does_not_replace_names_or_unaddressed_mentions(phrase):
    assert display_recognized_speech(phrase) == phrase


def test_pdf_recovers_only_explicit_task_start_after_preceding_speech():
    assert display_recognized_speech('Ready? Bruce, start verbal.') == 'Ready? Rosie, start verbal.'


def test_real_official_pdf_normalizes_wake_word_without_mutating_source(tmp_path):
    rec = ReportRecorder(tmp_path, session_id='alias_review')
    try:
        rec.begin_procedure('personal_recognition', 'run')
        rec.record('action', 'Synthetic registration result for PDF validation.')
        rec.record_task_summary('personal_recognition', {'operator_name': 'Bruce'})
        originals = [f'{alias}, follow me.' for alias in WAKE_WORD_ALIASES]
        for phrase in originals:
            rec.record('recognized_speech', phrase)
        rec.record('robot_speech', 'Hi, Bruce! Good to see you again.')
        rec.finish_procedure('personal_recognition', 'cancelled')
        [pdf] = rec.export_completed_reports()
        contents = text(pdf)
        assert contents.count('Rosie, follow me.') == len(originals)
        assert 'bruce, follow me.' not in contents
        assert 'Hi, Bruce! Good to see you again.' in contents
        assert 'Original ASR text is preserved' in contents
        assert [row[2] for row in rec.events('recognized_speech')] == originals
    finally:
        rec.close()


def text(path):
    return subprocess.check_output(["pdftotext", str(path), "-"], text=True)


def add_photo(rec, task, run, eid="photo", count=10):
    kind = "person" if task == "personal_recognition" else "object"
    canvas = Image.new("RGB", (1100, 500), "#f4f7fa")
    draw = ImageDraw.Draw(canvas)
    draw.text((20, 15), "SYNTHETIC LAYOUT TEST - NOT ROBOT EVIDENCE", fill="black")
    names = ["Alex" if kind == "person" and i == 0 else f"Item {i+1}" for i in range(count)]
    detections = []
    for i, name in enumerate(names):
        x, y = 20 + (i % 5)*215, 60 + (i // 5)*210
        draw.rectangle((x, y, x+190, y+175), outline="#157a54", width=3)
        draw.text((x+6, y+8), f"ID {i+1}: {name}", fill="black")
        detections.append((name, "person" if kind == "person" else "drink", str(i+1)))
    buffer = io.BytesIO()
    canvas.save(buffer, format="JPEG")
    assert rec.add_evidence_bytes(kind, buffer.getvalue(), "Synthetic annotated scene",
                                  eid, annotated=True, capture_scope=run, detections=detections)
    return kind


def populate(rec, task, run="run1", long_log=False):
    rec.begin_procedure(task, run)
    rec.record_task_summary(task, {"validation": "SYNTHETIC REVIEW — NOT A REAL ROBOT RUN",
                                   "state": "completed", "operator_name": "Alex"})
    rec.record("recognized_speech", "Rosie, what is the capital of Brazil?")
    rec.record("perception", "SYNTHETIC observation for layout validation only.")
    rec.record("robot_speech", "Synthetic response: Brasília.")
    if long_log:
        for i in range(80):
            rec.record("action", f"Test event {i}: " + "Long description Brasília & <label>. " * 55)
    if task in ("personal_recognition", "object_manipulation"):
        kind = add_photo(rec, task, run, eid=run + "_photo", count=5 if task == "personal_recognition" else 10)
        assert rec.associate_evidence(run + "_photo", kind, task, run)
    if task == "verbal_interaction":
        rec.record_verbal_run(dict(
            run_id=run, finished_reason="six_questions", recognized_questions=6, elapsed_seconds=80,
            questions=[dict(number=i, question="What is the capital of Brazil?",
                            answer="The capital of Brazil is Brasília.", status="answered",
                            timing_status="measured", latency_seconds=1.234) for i in range(1, 7)]))
    if task == "restaurant":
        from types import SimpleNamespace as NS
        rec.record_restaurant_run(NS(
            state="completed", bar_location="bar", failure_reason="", delivered_count=1,
            customers=[dict(id="customer_1", reached=True, table_location="table_1",
                            status="delivered", order=["water"], collected=["water"], delivered=["water"])]
        ), "completed")
    return rec.finish_procedure(task, "completed")


@pytest.mark.parametrize("task", TITLES)
def test_one_scoped_pdf_with_required_log_and_inventory(tmp_path, task):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        populate(rec, task)
        [pdf] = rec.export_completed_reports()
        assert pdf.is_relative_to(tmp_path / "official")
        assert task in pdf.parts
        assert len(list(tmp_path.rglob("*.pdf"))) == 1
        contents = text(pdf)
        for required in ("UnipDroidians", "Executor result", "SYNTHETIC REVIEW",
                         "Actions, perceptions and speech", "Heard / ASR", "Brasília", "Page 1"):
            assert required in contents
        if task == "verbal_interaction":
            assert contents.count("Response time: 1.234 s") == 6
        if task in ("personal_recognition", "object_manipulation"):
            assert "Accepted by " + task in contents
            assert "Image SHA-256" in contents and "Vision ID" in contents
            assert "Item 10" in contents if task == "object_manipulation" else "Alex" in contents
        if task == "restaurant":
            assert "Delivered on table (FSM)" in contents and "water" in contents
        assert json.loads((pdf.parent / "manifest.json").read_text())["outcome"] == "completed"
    finally:
        rec.close()


def test_no_pdf_on_start_or_individual_action_and_reexport_is_idempotent(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        rec.record("action", "Outside a task")
        assert rec.export_completed_reports() == []
        rec.begin_procedure("navigation_follow", "run")
        for i in range(5):
            rec.record("action", f"Observed action {i}")
            assert rec.export_completed_reports() == []
            assert not list(tmp_path.rglob("*.pdf"))
        rec.finish_procedure("navigation_follow", "cancelled")
        [pdf] = rec.export_completed_reports()
        initial = (pdf.stat().st_mtime_ns, pdf.read_bytes())
        assert "Outside a task" not in text(pdf)
        assert "Partial" in text(pdf)
        with patch("reportlab.platypus.SimpleDocTemplate.build", side_effect=AssertionError("Redundant render")):
            assert rec.export_completed_reports() == [pdf]
        assert initial == (pdf.stat().st_mtime_ns, pdf.read_bytes())
    finally:
        rec.close()


def test_missing_photo_refreshes_same_pdf_and_marks_missing_evidence(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        populate(rec, "object_manipulation")
        [pdf] = rec.export_completed_reports()
        old = pdf.read_bytes()
        Path(rec.evidence("object")[0][2]).unlink()
        assert rec.export_completed_reports() == [pdf]
        assert pdf.read_bytes() != old
        assert "REQUIRED VISUAL EVIDENCE MISSING" in text(pdf)
        assert "Missing or unreadable source image" in text(pdf)
        assert len(list(tmp_path.rglob("*.pdf"))) == 1
    finally:
        rec.close()


def test_failed_refresh_preserves_existing_pdf_and_can_retry(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        rec.begin_procedure("personal_recognition", "run")
        kind = add_photo(rec, "personal_recognition", "run")
        rec.finish_procedure("personal_recognition", "completed")
        [pdf] = rec.export_completed_reports()
        old = pdf.read_bytes()
        assert "Unassigned" in text(pdf)
        assert rec.associate_evidence("photo", kind, "personal_recognition", "run")
        with patch("reportlab.platypus.SimpleDocTemplate.build", side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                rec.export_completed_reports()
        assert pdf.read_bytes() == old
        assert not list(pdf.parent.glob(".report-*"))
        rec.export_completed_reports()
        assert "Accepted by personal_recognition" in text(pdf)
    finally:
        rec.close()


def test_long_tables_unicode_and_page_bounds(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        populate(rec, "object_manipulation", long_log=True)
        [pdf] = rec.export_completed_reports()
        bbox = subprocess.check_output(["pdftotext", "-bbox", str(pdf), "-"])
        root = ET.fromstring(bbox)
        ns = {"p": "http://www.w3.org/1999/xhtml"}
        pages = root.findall(".//p:page", ns)
        assert len(pages) > 3
        for page in pages:
            for word in page.findall(".//p:word", ns):
                assert float(word.attrib["xMin"]) >= 42
                assert float(word.attrib["xMax"]) <= float(page.attrib["width"])-42
                assert float(word.attrib["yMin"]) >= 12
                assert float(word.attrib["yMax"]) < float(page.attrib["height"])-12
        contents = text(pdf)
        assert "Test event 79" in contents and "Brasília" in contents
        assert contents.count("Timestamp") > 2  # Repeated headers.
    finally:
        rec.close()


def test_old_database_schema_is_migrated_without_erasing_records(tmp_path):
    db = sqlite3.connect(str(tmp_path / "events.sqlite3"))
    db.execute("CREATE TABLE procedure_reports (session TEXT, run_id TEXT, procedure TEXT, "
               "status TEXT, start_json TEXT, end_json TEXT, PRIMARY KEY(session, run_id))")
    db.commit()
    db.close()
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        populate(rec, "navigation_follow")
        assert rec.export_completed_reports()
        assert rec.database.execute("SELECT started_at, finished_at, summary_json FROM procedure_reports").fetchone()[0]
    finally:
        rec.close()


def test_explicit_diagnostics_are_separate_from_official_reports(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        rec.record("action", "Synthetic debug event")
        paths = rec.export_reports()
        assert paths and all(p.is_relative_to(tmp_path / "diagnostics") for p in paths)
        assert not (tmp_path / "official").exists()
        assert rec.export_completed_reports() == []
    finally:
        rec.close()


def test_low_level_task_export_rejects_running_scope(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        with pytest.raises(ValueError, match="closed procedure"):
            rec.export_reports(task="restaurant", data={"status": "running"})
        assert not list(tmp_path.rglob("*.pdf"))
    finally:
        rec.close()


def test_unreachable_restaurant_customer_requires_visual_proof(tmp_path):
    from types import SimpleNamespace as NS
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        rec.begin_procedure("restaurant", "unreachable")
        rec.record("perception", "Calling customer track:4 detected; arrival failed.")
        rec.record_restaurant_run(NS(
            state="failed", bar_location="bar", failure_reason="Approach failed",
            delivered_count=0, customers=[dict(id="track:4", reached=False,
            status="unreachable", table_location="", order=[], collected=[], delivered=[])]), "failed")
        rec.finish_procedure("restaurant", "failed")
        [pdf] = rec.export_completed_reports()
        contents = " ".join(text(pdf).split())
        assert "VISUAL EVIDENCE UNAVAILABLE" in contents
        assert "track:4" in contents and "Approach failed" in contents
        assert "Partial" in contents
    finally:
        rec.close()


def test_recognized_object_list_survives_missing_photograph(tmp_path):
    rec = ReportRecorder(tmp_path, session_id="synthetic_review")
    try:
        rec.begin_procedure("object_manipulation", "no_photo")
        rec.record("perception", "Object scan returned one object")
        rec.record_task_summary("object_manipulation", {
            "state": "failed", "delivered": 0,
            "objects": {"detection_1": {"name": "red cup", "class": "container", "track_id": 42}}})
        rec.finish_procedure("object_manipulation", "failed")
        [pdf] = rec.export_completed_reports()
        contents = text(pdf)
        for expected in ("red cup", "container", "42", "detection_1", "REQUIRED VISUAL EVIDENCE MISSING"):
            assert expected in contents
    finally:
        rec.close()
