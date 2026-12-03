"""Real PDF relocation preserves bytes and never mixes in legacy exports."""

import importlib.util
import json
from pathlib import Path

import pytest

from rosie_interaction.report_paths import official_reports_directory
from rosie_interaction.reporting import ReportRecorder


@pytest.fixture
def organizer():
    script = Path(__file__).resolve().parents[3] / "tools/organize_reports.py"
    spec = importlib.util.spec_from_file_location("organize_reports_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_desktop_follows_xdg_without_running_shell(tmp_path, monkeypatch):
    monkeypatch.delenv("ROSIE_OFFICIAL_REPORT_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Área de Trabalho"\n')
    assert official_reports_directory() == Path.home() / "Área de Trabalho/ROSIE PDFs Oficiais"


def test_explicit_recorder_directory_remains_self_contained(tmp_path, monkeypatch):
    monkeypatch.delenv("ROSIE_OFFICIAL_REPORT_DIR", raising=False)
    recorder = ReportRecorder(tmp_path)
    assert recorder.official_directory == tmp_path / "official"
    recorder.database.close()


def test_official_override_does_not_move_database(tmp_path, monkeypatch):
    visible = tmp_path / "Desktop/ROSIE PDFs Oficiais"
    monkeypatch.setenv("ROSIE_OFFICIAL_REPORT_DIR", str(visible))
    private = tmp_path / "private"
    recorder = ReportRecorder(private)
    assert recorder.official_directory == visible
    assert (private / "events.sqlite3").is_file()
    recorder.begin_procedure("personal_recognition", "test-run")
    recorder.record("perception", "Synthetic test observation, not robot evidence")
    assert recorder.export_completed_reports() == []
    recorder.finish_procedure("personal_recognition", "failed")
    [pdf] = recorder.export_completed_reports()
    assert pdf.is_relative_to(visible)
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert not list(private.rglob("*.pdf"))
    assert recorder.export_completed_reports() == [pdf]
    assert len(list(visible.rglob("*.pdf"))) == 1
    recorder.database.close()


def test_normal_robot_default_uses_desktop(tmp_path, monkeypatch):
    monkeypatch.delenv("ROSIE_REPORT_DIR", raising=False)
    monkeypatch.delenv("ROSIE_OFFICIAL_REPORT_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    recorder = ReportRecorder()
    assert recorder.official_directory == tmp_path / "Desktop/ROSIE PDFs Oficiais"
    recorder.database.close()


def reports(tmp_path):
    source, target = tmp_path / "private", tmp_path / "Desktop/ROSIE PDFs Oficiais"
    run = source / "official/2026-11-16/personal_recognition/run1"
    run.mkdir(parents=True)
    (run / "task.pdf").write_bytes(b"%PDF-official")
    (run / "manifest.json").write_text(json.dumps({"pdf": "task.pdf"}))
    (source / "old.pdf").write_bytes(b"%PDF-legacy")
    (source / "events.sqlite3").write_bytes(b"keep database")
    (source / "evidence").mkdir()
    (source / "evidence/camera.jpg").write_bytes(b"keep photo")
    return source, target


def test_preview_and_move_real_files_then_rerun(organizer, tmp_path):
    source, target = reports(tmp_path)
    before = {p.relative_to(source): p.read_bytes() for p in source.rglob('*') if p.is_file()}
    plan = organizer.migration_plan(source, target)
    assert len(plan) == 3
    assert not target.exists()
    assert (source / "old.pdf").exists()
    organizer.apply_plan(plan)
    for original, destination in plan:
        assert not original.exists()
        assert destination.read_bytes() == before[original.relative_to(source)]
        assert not destination.is_symlink()
    assert (source / "events.sqlite3").read_bytes() == b"keep database"
    assert (source / "evidence/camera.jpg").read_bytes() == b"keep photo"
    assert (source / "archive/non_official/old.pdf").read_bytes() == b"%PDF-legacy"
    assert len(list(target.rglob('*.pdf'))) == 1
    assert organizer.migration_plan(source, target) == []


def test_collision_aborts_before_any_move(organizer, tmp_path):
    source, target = reports(tmp_path)
    conflicting = target / "2026-11-16/personal_recognition/run1/task.pdf"
    conflicting.parent.mkdir(parents=True)
    conflicting.write_bytes(b"different report")
    with pytest.raises(FileExistsError):
        organizer.migration_plan(source, target)
    assert (source / "old.pdf").exists()
    assert not (source / "archive").exists()
    assert conflicting.read_bytes() == b"different report"


def test_identical_existing_copy_is_safe_to_finish(organizer, tmp_path):
    source, target = reports(tmp_path)
    plan = organizer.migration_plan(source, target)
    original, destination = plan[0]
    destination.parent.mkdir(parents=True)
    destination.write_bytes(original.read_bytes())
    organizer.apply_plan(organizer.migration_plan(source, target))
    assert not original.exists()
    assert destination.is_file()


def test_modified_destination_between_preview_and_move_is_preserved(organizer, tmp_path):
    source, target = reports(tmp_path)
    plan = organizer.migration_plan(source, target)
    original, destination = plan[0]
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"new data")
    with pytest.raises(OSError):
        organizer.apply_plan(plan)
    assert original.exists()
    assert destination.read_bytes() == b"new data"
