"""Persistent competition records and on-demand PDF evidence reports."""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from .restaurant_reporting import restaurant_snapshot
from .report_paths import official_reports_directory


class ReportRecorder:

    def __init__(self, directory=None, session_id=None):
        self.official_directory = official_reports_directory(
            directory if directory is not None else os.environ.get("ROSIE_REPORT_DIR"))
        if directory is None:
            directory = os.environ.get(
                "ROSIE_REPORT_DIR",
                str(Path.home() / ".local" / "share" / "rosie_interaction" / "reports")
            )

        self.directory = Path(directory).expanduser()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.session_id = session_id or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        self.lock = threading.Lock()
        self.export_lock = threading.RLock()
        self.database = sqlite3.connect(
            str(self.directory / "events.sqlite3"),
            check_same_thread=False
        )
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "session TEXT NOT NULL, recorded_at TEXT NOT NULL, "
            "kind TEXT NOT NULL, description TEXT NOT NULL)"
        )
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS evidence ("
            "session TEXT NOT NULL, recorded_at TEXT NOT NULL, "
            "kind TEXT NOT NULL, label TEXT NOT NULL, image_path TEXT NOT NULL)"
        )
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS evidence_receipts ("
            "session TEXT NOT NULL, evidence_id TEXT NOT NULL, "
            "sha256 TEXT NOT NULL, "
            "PRIMARY KEY (session, evidence_id))"
        )
        # Auxiliary metadata leaves the original evidence table and ROS Service
        # unchanged, including pre-existing SQLite files from field tests.
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS evidence_metadata ("
            "session TEXT NOT NULL, evidence_id TEXT NOT NULL, "
            "kind TEXT NOT NULL, label TEXT NOT NULL, image_path TEXT NOT NULL, "
            "sha256 TEXT NOT NULL, capture_scope TEXT NOT NULL, "
            "procedure TEXT NOT NULL DEFAULT '', run_id TEXT NOT NULL DEFAULT '', "
            "PRIMARY KEY (session, evidence_id))"
        )
        self.database.execute(
            "CREATE INDEX IF NOT EXISTS evidence_content_lookup "
            "ON evidence_metadata(session, kind, label, sha256, capture_scope)"
        )
        # Each visible box keeps its own full name/class/ID, independently of
        # the 300-character legacy caption. Key on the deduplicated JPEG path
        # so a retried image cannot produce repeated object listings.
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS evidence_detections ("
            "session TEXT NOT NULL, image_path TEXT NOT NULL, "
            "ordinal INTEGER NOT NULL, name TEXT NOT NULL, "
            "category TEXT NOT NULL, object_id TEXT NOT NULL, "
            "PRIMARY KEY (session, image_path, ordinal))"
        )
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS restaurant_runs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, "
            "recorded_at TEXT NOT NULL, snapshot_json TEXT NOT NULL)"
        )
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS verbal_runs ("
            "session TEXT NOT NULL, run_id TEXT NOT NULL, "
            "recorded_at TEXT NOT NULL, snapshot_json TEXT NOT NULL, "
            "PRIMARY KEY (session, run_id))"
        )
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS procedure_reports ("
            "session TEXT NOT NULL, run_id TEXT NOT NULL, procedure TEXT NOT NULL, "
            "status TEXT NOT NULL, start_json TEXT NOT NULL, end_json TEXT, "
            "PRIMARY KEY (session, run_id))"
        )
        columns = {row[1] for row in self.database.execute("PRAGMA table_info(procedure_reports)")}
        for column in ("started_at", "finished_at", "summary_json"):
            if column not in columns:
                self.database.execute(f"ALTER TABLE procedure_reports ADD COLUMN {column} TEXT")
        self.database.commit()

    def record_task_summary(self, procedure, summary):
        """Persist observed final FSM fields, separately from actions and speech."""
        with self.lock:
            self.database.execute(
                "UPDATE procedure_reports SET summary_json=? "
                "WHERE session=? AND procedure=? AND status='running'",
                (json.dumps(summary, ensure_ascii=False), self.session_id, procedure))
            self.database.commit()

    def _report_offsets(self):
        # Called under self.lock; row IDs delimit immutable execution records.
        return {table: self.database.execute(
            f"SELECT COALESCE(MAX(rowid), 0) FROM {table} WHERE session=?",
            (self.session_id,)).fetchone()[0]
            for table in ("events", "evidence", "verbal_runs", "restaurant_runs")}

    def begin_procedure(self, procedure, run_id):
        """Open a report scope before an executor can emit synchronous results."""
        with self.lock:
            if self.database.execute(
                    "SELECT 1 FROM procedure_reports WHERE session=? AND status='running'",
                    (self.session_id,)).fetchone():
                raise RuntimeError("A procedure report is already active")
            self.database.execute(
                "INSERT INTO procedure_reports "
                "(session, run_id, procedure, status, start_json, started_at) "
                "VALUES (?, ?, ?, 'running', ?, ?)",
                (self.session_id, run_id, procedure, json.dumps(self._report_offsets()),
                 datetime.now(timezone.utc).isoformat(timespec="milliseconds")))
            self.database.commit()

    def finish_procedure(self, procedure, status):
        """Close the scope once. A terminal status alone is not execution evidence."""
        if status == "running":
            raise ValueError("A terminal result is required")
        with self.lock:
            row = self.database.execute(
                "SELECT run_id FROM procedure_reports WHERE session=? AND procedure=? "
                "AND status='running'", (self.session_id, procedure)).fetchone()
            if row is None:
                return None
            self.database.execute(
                "UPDATE procedure_reports SET status=?, end_json=?, finished_at=? "
                "WHERE session=? AND run_id=?",
                (status, json.dumps(self._report_offsets()),
                 datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 self.session_id, row[0]))
            self.database.commit()
            return row[0]

    def export_completed_reports(self, run_id=None):
        """Public procedure export: only closed runs with observed activity.

        Opening/closing Interaction, task selection and introductory speech do
        not qualify. An aborted action result still documents an actual attempt.
        No records from a subsequent active run can leak into an earlier PDF.
        """
        with self.lock:
            rows = self.database.execute(
                "SELECT run_id, procedure, status, start_json, end_json, "
                "started_at, finished_at, summary_json FROM procedure_reports WHERE session=? AND status!='running' "
                "AND (? IS NULL OR run_id=?) ORDER BY rowid",
                (self.session_id, run_id, run_id)).fetchall()
        created = []
        for identifier, procedure, status, start_json, end_json, started_at, finished_at, summary_json in rows:
            start, end = json.loads(start_json), json.loads(end_json)
            def between(table, columns):
                with self.lock:
                    return self.database.execute(
                        f"SELECT {columns} FROM {table} WHERE session=? "
                        "AND rowid>? AND rowid<=? ORDER BY rowid",
                        (self.session_id, start[table], end[table])).fetchall()
            events = between("events", "recorded_at, kind, description")
            verbal = [(when, json.loads(payload)) for when, payload in
                      between("verbal_runs", "recorded_at, snapshot_json")
                      if json.loads(payload).get("questions")]
            if any(item.get("timing_status") == "pending"
                   for _, snapshot in verbal for item in snapshot["questions"]):
                continue  # TTS has not returned the measured playback boundary.
            restaurant = [(when, json.loads(payload)) for when, payload in
                          between("restaurant_runs", "recorded_at, snapshot_json")]
            paths = {row[0] for row in between("evidence", "image_path")}
            images = {kind: [row for row in self.evidence_details(kind)
                             if row[2] in paths]
                      for kind in ("person", "object")}
            if procedure not in ("personal_recognition", "restaurant", "restaurant_assisted"):
                images["person"] = []
            if procedure not in ("object_manipulation", "object_recognition"):
                images["object"] = []
            # GPSR currently declares plans rather than executing their tools.
            # A recorded proposal is reportable activity, not a physical action.
            planning = procedure == 'gpsr' and any(
                kind == 'gpsr_proposal_not_executed' for _, kind, _ in events)
            if not (verbal or planning or any(kind in ("action", "perception")
                                  for _, kind, _ in events)
                    or any(images.values())):
                continue
            label = "Completed" if status in ("completed", "six_questions") else "Partial"
            created.extend(self.export_reports(
                report_id=f"{self.session_id}_{identifier}",
                data={"events": events, "verbal": verbal, "restaurant": restaurant,
                      "images": images, "run_id": identifier, "task": procedure,
                      "status": status, "started_at": started_at, "finished_at": finished_at,
                      "summary": json.loads(summary_json) if summary_json else {}},
                outcome=f"{procedure} | {label} | result: {status}", task=procedure))
        return created

    def record_verbal_run(self, snapshot):
        """Keep observed questions and answers; do not infer correctness or missing audio."""
        if not isinstance(snapshot, dict) or not snapshot.get("run_id"):
            return False
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock:
            self.database.execute(
                "INSERT INTO verbal_runs VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session, run_id) DO UPDATE SET snapshot_json=excluded.snapshot_json",
                (self.session_id, snapshot["run_id"], now,
                 json.dumps(snapshot, ensure_ascii=False))
            )
            self.database.commit()
        return True

    def verbal_runs(self):
        with self.lock:
            rows = self.database.execute(
                "SELECT recorded_at, snapshot_json FROM verbal_runs "
                "WHERE session=? ORDER BY rowid", (self.session_id,)
            ).fetchall()
        return [(when, json.loads(payload)) for when, payload in rows]

    def record_restaurant_run(self, procedure, terminal_result):
        """Persist one finished Restaurant run; never fabricate a delivery."""
        snapshot = restaurant_snapshot(procedure, terminal_result)
        if snapshot is None:
            return False
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock:
            self.database.execute(
                "INSERT INTO restaurant_runs (session, recorded_at, snapshot_json) "
                "VALUES (?, ?, ?)",
                (self.session_id, now, json.dumps(snapshot, ensure_ascii=False))
            )
            self.database.commit()
        return True

    def restaurant_runs(self):
        """Return stored (timestamp, immutable snapshot) for this session."""
        with self.lock:
            rows = self.database.execute(
                "SELECT recorded_at, snapshot_json FROM restaurant_runs "
                "WHERE session = ? ORDER BY id", (self.session_id,)
            ).fetchall()
        return [(when, json.loads(payload)) for when, payload in rows]

    def record(self, kind, description):
        if kind not in ("recognized_speech", "interpreted_command", "robot_speech", "action", "perception",
                        "procedure_started", "object_transfer_authorized", "robot_speech_repeated",
                        "personal_recognition_finished", "navigation_follow_finished",
                        "security_inspection_finished", "inspection_permission", "inspection_step",
                        "human_step", "human_finished",
                        "gpsr_proposal_not_executed", "gpsr_explanation_error", "gpsr_planning_finished",
                        "gpsr_entry_step", "laundry_step", "laundry_finished",
                        "object_manipulation_finished", "object_recognition_finished", "restaurant_finished"):
            return False
        if not isinstance(description, str) or not description.strip():
            return False

        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock:
            self.database.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?)",
                (self.session_id, now, kind, description.strip()[:2000])
            )
            self.database.commit()
        return True

    def record_guide(self, guide):
        if not isinstance(guide, dict):
            return False
        intent = guide.get("intent")
        if not isinstance(intent, str) or not intent.strip():
            return False
        operation = guide.get("operation")
        description = f"Intent: {intent}"
        if isinstance(operation, str) and operation:
            description += f"; operation: {operation}"
        for key in ("target", "query", "name", "object_name", "count"):
            value = guide.get(key)
            if isinstance(value, (str, int)) and value != "":
                description += f"; {key}: {value}"
        return self.record("interpreted_command", description)

    def record_action_result(self, name, status, result):
        """Record the real terminal response, not an assumed task outcome."""
        allowed = (
            "NavigateToLocation", "NavigateToPose", "Spin", "FollowPerson", "RegisterPerson",
            "FindObject", "ApproachRaisedHand", "ApproachPerson", "PickObject",
            "PlaceObject", "PickAndPlace", "PickAndPlaceMany"
        )
        if name not in allowed or result is None:
            return False

        status_names = {4: "succeeded", 5: "canceled", 6: "aborted"}
        status_label = status_names.get(status, "unknown")
        success = getattr(result, "success", None)
        confirmed = status == 4 and success is True
        if name in ("NavigateToPose", "Spin"):
            # Humble Nav2 has no success field; mirror its actual result contract.
            confirmed = status == 4 and getattr(result, "error_code", 0) == 0

        fields = [
            f"action: {name}", f"status: {status_label}",
            f"confirmed_success: {confirmed}"
        ]
        for key in (
                "code", "error_code", "message", "canonical_name", "object_name",
                "class_name", "person_id", "track_id", "selected_id", "found",
                "confidence", "distance_m", "distance_final", "final_distance", "holding",
                "delivered", "delivered_names", "failed_names", "failed_errors"):
            value = getattr(result, key, None)
            if isinstance(value, bool):
                fields.append(f"{key}: {value}")
            elif isinstance(value, (str, int, float)) and value != "":
                fields.append(f"{key}: {str(value)[:200]}")
            elif isinstance(value, (tuple, list)):
                # Lists may contain object identifiers; keep only brief scalar details.
                safe = [str(item)[:70] for item in value[:12]
                        if isinstance(item, (str, int, float)) and not isinstance(item, bool)]
                fields.append(f"{key}: {', '.join(safe)[:350]}")

        return self.record("action", "; ".join(fields))

    def record_service_result(self, name, result):
        """Record camera counts, distinguishing zero from unavailable (-1)."""
        if name not in ("CountPeople", "CountObject") or result is None:
            return False
        count = getattr(result, "count", None)
        if type(count) is not int:
            return False
        success = getattr(result, "success", None) is True
        available = success and count >= 0
        fields = [
            f"service: {name}", f"success: {success}",
            f"available: {available}", f"count: {count}"
        ]
        for key in ("class_name", "identified_count", "unknown_count", "age_seconds"):
            value = getattr(result, key, None)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                fields.append(f"{key}: {str(value)[:120]}")
        return self.record("perception", "; ".join(fields))

    def add_evidence(self, kind, image_path, label, annotated=False):
        # The image must come from Vision; we never invent detections or labels.
        if kind not in ("person", "object"):
            return False
        if kind == "person" and not annotated:
            # The referee needs an annotated image with bounding boxes.
            return False
        if not isinstance(label, str) or not label.strip():
            return False
        if not isinstance(image_path, (str, Path)):
            return False
        image = Path(image_path).expanduser()
        if not image.is_file() or image.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            return False

        evidence_dir = self.directory / "evidence"
        evidence_dir.mkdir(exist_ok=True)
        stored = evidence_dir / f"{self.session_id}_{uuid.uuid4().hex}{image.suffix.lower()}"
        try:
            shutil.copyfile(image, stored)
        except OSError:
            return False

        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock:
            self.database.execute(
                "INSERT INTO evidence VALUES (?, ?, ?, ?, ?)",
                (self.session_id, now, kind, label.strip()[:300], str(stored))
            )
            self.database.commit()
        return True

    def add_evidence_bytes(self, kind, image_bytes, label, evidence_id,
                           annotated=False, capture_scope="", detections=None):
        """Save idempotent evidence, deduplicated within its capture scope.

        Same bytes/label in a different procedure run are distinct evidence.
        A new ID for an identical frame is acknowledged but adds no second
        report image. Conflicting retries for one ID are always rejected.
        """
        """Persist real, annotated JPEG evidence received from a remote ROS 2 node."""
        if kind not in ("person", "object") or annotated is not True:
            return False
        if not isinstance(label, str) or not label.strip() or len(label) > 300:
            return False
        if not isinstance(evidence_id, str) or not 1 <= len(evidence_id) <= 128:
            return False
        if not all(char.isalnum() or char in "_-" for char in evidence_id):
            return False
        if not isinstance(capture_scope, str) or len(capture_scope) > 128:
            return False
        if detections is not None:
            if (not isinstance(detections, (tuple, list)) or len(detections) > 30
                    or any(not isinstance(row, (tuple, list)) or len(row) != 3
                           or any(not isinstance(value, str) or len(value) > 100
                                  for value in row)
                           for row in detections)):
                return False
            detections = tuple(tuple(row) for row in detections)
        if not isinstance(image_bytes, (bytes, bytearray)):
            return False
        if not 0 < len(image_bytes) <= 4 * 1024 * 1024:
            return False

        # Check the actual image, not just the file extension or ROS format field.
        try:
            from PIL import Image as PILImage
            with PILImage.open(io.BytesIO(image_bytes)) as image:
                if image.format != "JPEG" or image.width * image.height > 12000000:
                    return False
                image.verify()
        except (ImportError, OSError, ValueError, SyntaxError):
            return False

        digest = hashlib.sha256(
            f"{kind}\0{label.strip()}\0".encode("utf-8") + image_bytes
        ).hexdigest()
        with self.lock:
            previous = self.database.execute(
                "SELECT sha256 FROM evidence_receipts WHERE session = ? AND evidence_id = ?",
                (self.session_id, evidence_id)
            ).fetchone()
            if previous is not None:
                # A retry can be idempotent only in the ORIGINAL trial scope.
                # Reusing an evidence ID in a new run must never satisfy a
                # different trial with a stale JPEG from the previous one.
                metadata = self.database.execute(
                    "SELECT capture_scope FROM evidence_metadata WHERE "
                    "session=? AND evidence_id=?",
                    (self.session_id, evidence_id)
                ).fetchone()
                if not (previous[0] == digest and metadata is not None
                        and metadata[0] == capture_scope):
                    return False
                if detections is not None:
                    image_row = self.database.execute(
                        "SELECT image_path FROM evidence_metadata WHERE "
                        "session=? AND evidence_id=?",
                        (self.session_id, evidence_id)
                    ).fetchone()
                    if image_row is None:
                        return False
                    rows = self.database.execute(
                        "SELECT name, category, object_id FROM evidence_detections "
                        "WHERE session=? AND image_path=? ORDER BY ordinal",
                        (self.session_id, image_row[0])
                    ).fetchall()
                    if rows and tuple(rows) != detections:
                        return False
                return True

            stored = None
            try:
                existing = self.database.execute(
                    "SELECT image_path FROM evidence_metadata WHERE "
                    "session=? AND kind=? AND label=? AND sha256=? "
                    "AND capture_scope=? LIMIT 1",
                    (self.session_id, kind, label.strip(), digest, capture_scope)
                ).fetchone()
                if existing is not None and not Path(existing[0]).is_file():
                    # Missing original JPEG is not proof that it was saved.
                    return False
                if existing is not None and detections is not None:
                    previous_detections = self.database.execute(
                        "SELECT name, category, object_id FROM evidence_detections "
                        "WHERE session=? AND image_path=? ORDER BY ordinal",
                        (self.session_id, existing[0])
                    ).fetchall()
                    if previous_detections and tuple(previous_detections) != detections:
                        return False
                if existing is None:
                    evidence_dir = self.directory / "evidence"
                    evidence_dir.mkdir(parents=True, exist_ok=True)
                    stored = evidence_dir / f"{self.session_id}_{uuid.uuid4().hex}.jpg"
                    stored.write_bytes(image_bytes)
                    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    self.database.execute(
                        "INSERT INTO evidence VALUES (?, ?, ?, ?, ?)",
                        (self.session_id, now, kind, label.strip(), str(stored))
                    )
                    path = str(stored)
                else:
                    path = existing[0]
                if detections is not None:
                    self.database.executemany(
                        "INSERT OR IGNORE INTO evidence_detections "
                        "(session, image_path, ordinal, name, category, object_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        ((self.session_id, path, index, name, category, obj_id)
                         for index, (name, category, obj_id) in enumerate(detections))
                    )
                self.database.execute(
                    "INSERT INTO evidence_receipts VALUES (?, ?, ?)",
                    (self.session_id, evidence_id, digest)
                )
                self.database.execute(
                    "INSERT INTO evidence_metadata "
                    "(session, evidence_id, kind, label, image_path, sha256, capture_scope) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (self.session_id, evidence_id, kind, label.strip(),
                     path, digest, capture_scope)
                )
                self.database.commit()
            except (OSError, sqlite3.Error):
                self.database.rollback()
                if stored is not None:
                    stored.unlink(missing_ok=True)
                return False
        return True

    def associate_evidence(self, evidence_id, kind, procedure, run_id):
        """Link ONLY an image accepted by its procedure executor.

        A procedure can accept evidence after it is safely persisted, never
        just because an unrelated camera image arrived while it was running.
        Duplicate IDs for one JPEG share its same accepted association.
        """
        expected = {"personal_recognition": "person",
                    "restaurant": "person", "restaurant_assisted": "person",
                    "object_manipulation": "object", "object_recognition": "object"}
        if (expected.get(procedure) != kind or not isinstance(evidence_id, str)
                or not isinstance(run_id, str) or len(run_id) > 128):
            return False
        with self.lock:
            row = self.database.execute(
                "SELECT image_path, capture_scope, procedure, run_id "
                "FROM evidence_metadata WHERE session=? AND evidence_id=? AND kind=?",
                (self.session_id, evidence_id, kind)
            ).fetchone()
            if row is None:
                return False
            path, scope, previous_procedure, previous_run = row
            if scope and run_id != scope:
                return False
            if previous_procedure and (previous_procedure, previous_run) != (procedure, run_id):
                return False
            conflict = self.database.execute(
                "SELECT 1 FROM evidence_metadata WHERE session=? AND kind=? "
                "AND image_path=? AND capture_scope=? AND procedure!='' "
                "AND (procedure!=? OR run_id!=?) LIMIT 1",
                (self.session_id, kind, path, scope, procedure, run_id)
            ).fetchone()
            if conflict is not None:
                return False
            self.database.execute(
                "UPDATE evidence_metadata SET procedure=?, run_id=? WHERE "
                "session=? AND kind=? AND image_path=? AND capture_scope=? "
                "AND (procedure='' OR (procedure=? AND run_id=?))",
                (procedure, run_id, self.session_id, kind, path, scope,
                 procedure, run_id)
            )
            self.database.commit()
        return True

    def evidence_details(self, kind):
        """Return unique saved JPEGs with optional verified procedure linkage."""
        with self.lock:
            return self.database.execute(
                "SELECT e.recorded_at, e.label, e.image_path, "
                "COALESCE((SELECT m.procedure FROM evidence_metadata m "
                " WHERE m.session=e.session AND m.image_path=e.image_path "
                " AND m.procedure!='' LIMIT 1), ''), "
                "COALESCE((SELECT m.run_id FROM evidence_metadata m "
                " WHERE m.session=e.session AND m.image_path=e.image_path "
                " AND m.procedure!='' LIMIT 1), '') "
                "FROM evidence e WHERE e.session=? AND e.kind=? ORDER BY e.rowid",
                (self.session_id, kind)
            ).fetchall()

    def evidence_detections_for(self, image_path):
        """Return actual Vision annotations; never derive categories from names."""
        with self.lock:
            return self.database.execute(
                "SELECT name, category, object_id FROM evidence_detections "
                "WHERE session=? AND image_path=? ORDER BY ordinal",
                (self.session_id, str(image_path))
            ).fetchall()

    def events(self, kind=None):
        sql = "SELECT recorded_at, kind, description FROM events WHERE session = ?"
        args = [self.session_id]
        if kind is not None:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY rowid"
        with self.lock:
            return self.database.execute(sql, args).fetchall()

    def evidence(self, kind):
        with self.lock:
            return self.database.execute(
                "SELECT recorded_at, label, image_path FROM evidence "
                "WHERE session = ? AND kind = ? ORDER BY rowid",
                (self.session_id, kind)
            ).fetchall()

    def export_reports(self, *, report_id=None, data=None, outcome="", task=None):
        """Export available evidence only; never fabricate missing recognition images."""
        # Low-level renderer also supports standalone evidence tools. ROS task
        # callbacks and the export service use export_completed_reports instead.
        report_id = report_id or self.session_id
        if task is not None:
            if data is None or data.get("status") in (None, "", "running"):
                raise ValueError("Task PDFs require a closed procedure scope")
            from .task_report_pdf import export_task_pdf
            with self.export_lock:
                return [export_task_pdf(self, data, report_id, outcome)]
        # Explicit low-level exports are diagnostics, never official task reports.
        output_directory = self.directory / "diagnostics" / self.session_id
        events = self.events() if data is None else data["events"]
        speech = [row for row in events if row[1] == "recognized_speech"]
        verbal_runs = self.verbal_runs() if data is None else data["verbal"]
        restaurant_runs = self.restaurant_runs() if data is None else data["restaurant"]
        images_by_kind = ({kind: self.evidence_details(kind) for kind in ("person", "object")}
                          if data is None else data["images"])
        if not (events or verbal_runs or restaurant_runs or any(images_by_kind.values())):
            return []
        try:
            from reportlab.lib import colors
            from reportlab.lib.enums import TA_LEFT
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, KeepTogether
            from reportlab.lib.utils import ImageReader
        except ImportError as exc:
            raise RuntimeError("ReportLab is required to export PDF reports") from exc

        styles = getSampleStyleSheet()
        item_style = ParagraphStyle(
            "RosieEntry", parent=styles["BodyText"], leading=15,
            spaceAfter=8, alignment=TA_LEFT
        )
        created = []

        def new_document(kind, heading):
            filename = f"UnipDroidians_{kind}_{report_id}.pdf"
            output_directory.mkdir(parents=True, exist_ok=True)
            filename_path = output_directory / filename
            document = SimpleDocTemplate(
                str(filename_path), pagesize=A4,
                leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40
            )
            content = [
                Paragraph(heading, styles["Title"]),
                Paragraph(f"UnipDroidians | {escape(self.session_id)} | UTC", item_style),
                Spacer(1, 12)
            ]
            if outcome:
                content.append(Paragraph(escape(outcome), item_style))
            return filename_path, document, content

        def append_events(content):
            for when, kind, description in events:
                content.append(Paragraph(
                    f"<b>{escape(when)} | {escape(kind)}</b> - {escape(description)}", item_style))

        if events and task is None:
            name, pdf, content = new_document("ActionsPerceptions", "ROSIE - Actions and Perceptions")
            for when, kind, description in events:
                content.append(Paragraph(
                    f"<b>{escape(when)} | {escape(kind)}</b> - {escape(description)}",
                    item_style
                ))
            pdf.build(content)
            created.append(name)

        if speech and task is None:
            name, pdf, content = new_document("SpeechRecognition", "ROSIE - Speech Recognition Log")
            for when, kind, description in speech:
                content.append(Paragraph(
                    f"<b>{escape(when)}</b> - {escape(description)}", item_style
                ))
            pdf.build(content)
            created.append(name)

        if events and (task == "navigation_follow" or (task == "restaurant" and not restaurant_runs)):
            suffix = "NavigationFollow" if task == "navigation_follow" else "Restaurant"
            name, pdf, content = new_document(suffix, "ROSIE - " + suffix)
            append_events(content)
            pdf.build(content)
            created.append(name)

        if verbal_runs and task in (None, "verbal_interaction"):
            name, pdf, content = new_document("VerbalInteraction", "ROSIE - Verbal Interaction Log")
            content.append(Paragraph(
                "Recognized questions and attempts only. This report does not "
                "certify correct answers, microphone recognition of unheard questions "
                "or referee scores. Response time: last speech frame detected by VAD "
                "to playback process start after synthesis, including endpoint detection, "
                "queue, Whisper and Qwen. Software measurement on the robot; microphone/driver "
                "and speaker hardware buffering are not measured. Unavailable is not zero.", item_style
            ))
            for when, snapshot in verbal_runs:
                content.append(Paragraph(
                    f"<b>Run {escape(snapshot['run_id'][:12])}</b> | {escape(when)} "
                    f"| reason: {escape(snapshot['finished_reason'])} "
                    f"| recognized: {snapshot['recognized_questions']}/6 "
                    f"| duration: {snapshot['elapsed_seconds']} s", item_style
                ))
                for item in snapshot["questions"]:
                    measured = item.get("timing_status") == "measured"
                    response_time = (f"{item['latency_seconds']:.3f} s" if measured else "unavailable")
                    content.append(Paragraph(
                        f"<b>Question {item['number']}</b> | "
                        f"{escape(item['status'])} | Response time: {response_time} "
                        f"| heard: {escape(item['question'])} "
                        f"| answer attempted: {escape(item['answer'] or 'none')}",
                        item_style
                    ))
            pdf.build(content)
            created.append(name)

        if restaurant_runs and task in (None, "restaurant"):
            name, pdf, content = new_document("Restaurant", "ROSIE - Restaurant Audit")
            content.append(Paragraph(
                "FSM event record only; no referee points or unverified physical "
                "deliveries are inferred.", item_style
            ))
            if task:
                append_events(content)
            for index, (when, snapshot) in enumerate(restaurant_runs, 1):
                content.append(Paragraph(f"Run {index} | {escape(when)}", styles["Heading2"]))
                content.append(Paragraph(
                    f"Executor result: <b>{escape(snapshot['terminal_result'])}</b>; "
                    f"FSM state: {escape(snapshot['fsm_state'])}; "
                    f"FSM registered deliveries: "
                    f"{snapshot['confirmed_delivered_units']}; "
                    f"snapshot consistent: {snapshot['snapshot_consistent']}", item_style
                ))
                content.append(Paragraph(
                    "Bar: " + escape(snapshot["bar_location"] or "not registered") +
                    "; failure reason: " +
                    escape(snapshot["failure_reason"] or "none recorded"), item_style
                ))
                if not snapshot["customers"]:
                    content.append(Paragraph("No customers registered.", item_style))
                for customer in snapshot["customers"]:
                    content.append(Paragraph(
                        f"<b>Customer {escape(customer['customer_id'] or 'unknown')}</b> "
                        f"| table: {escape(customer['table_location'] or 'not registered')} "
                        f"| reached: {customer['reached']} "
                        f"| status: {escape(customer['status'] or 'unspecified')}",
                        item_style
                    ))
                    for label, field in (("Requested", "ordered"),
                                         ("Collected (FSM)", "collected"),
                                         ("Delivered on table (FSM)", "delivered")):
                        value = ", ".join(customer[field]) if customer[field] else "none confirmed"
                        content.append(Paragraph(
                            f"{label}: {escape(value)}", item_style
                        ))
                content.append(Spacer(1, 12))
            pdf.build(content)
            created.append(name)

        def archive_stale_evidence_pdf(suffix):
            """Retain an outdated PDF, but never leave it as current evidence.

            The archived PDF may be the only remaining copy if its source JPEG
            was lost. Move it aside rather than deleting the last artifact.
            """
            old = output_directory / f"UnipDroidians_{suffix}_{report_id}.pdf"
            if old.is_file():
                archive = output_directory / "stale_reports"
                archive.mkdir(exist_ok=True)
                old.rename(archive / f"{old.stem}_{uuid.uuid4().hex}.pdf")

        for kind, suffix, title in (
                ("person", "PersonalRecognition", "ROSIE - Personal Recognition Evidence"),
                ("object", "ObjectRecognition", "ROSIE - Object Recognition Evidence")):
            associated_task = "personal_recognition" if kind == "person" else "object_manipulation"
            if task is not None and task != associated_task:
                continue
            task_events = task == associated_task and bool(events)
            images = images_by_kind[kind]
            if not images and not task_events:
                # An older export must not remain selectable as current evidence.
                archive_stale_evidence_pdf(suffix)
                continue
            name, pdf, content = new_document(suffix, title)
            if task_events:
                append_events(content)
            content.append(Paragraph(
                "Only images accepted by the corresponding procedure are "
                "marked as associated. Other saved camera frames are unassigned; "
                "this report is not referee validation. Names and categories "
                "are reported exactly as supplied by Vision, not verified against "
                "the competition's official object list.", item_style
            ))
            included_images = 0
            for when, label, path, procedure, run_id in images:
                image_file = Path(path)
                if not image_file.is_file():
                    continue
                try:
                    # Keep the JPEG in memory so ReportLab cannot leave its source file open.
                    image_bytes = image_file.read_bytes()
                    width, height = ImageReader(io.BytesIO(image_bytes)).getSize()
                    scale = min(470 / width, 340 / height, 1)
                    image = Image(io.BytesIO(image_bytes), width=width * scale, height=height * scale)
                except Exception:
                    continue
                association = (f"Accepted by {procedure}, run {run_id[:16]}"
                               if procedure else "Unassigned camera evidence")
                included_images += 1
                content.append(KeepTogether([
                    Paragraph(f"<b>{escape(label)}</b> | {escape(when)} "
                              f"| {escape(association)}", item_style),
                    image,
                    Spacer(1, 8)
                ]))
                # Preserve one unambiguous label/class/ID row per annotated
                # bounding box, including all ten objects in the official test.
                # Old JPEG records without structured metadata still render.
                for index, (detected_name, category, identifier) in enumerate(
                        self.evidence_detections_for(path), 1):
                    content.append(Paragraph(
                        f"<b>Bounding box {index}</b> | "
                        f"Name: {escape(detected_name or 'unknown')} | "
                        f"Category/class: {escape(category or 'unreported')} | "
                        f"ID: {escape(identifier or 'unreported')}", item_style
                    ))
                content.append(Spacer(1, 10))
            if not included_images and not task_events:
                # All source images are unavailable or unreadable. Preserve the
                # previous PDF separately, never advertise it as current.
                archive_stale_evidence_pdf(suffix)
                continue
            if not included_images:
                content.append(Paragraph("No usable recognition images recorded for this task.", item_style))
            pdf.build(content)
            created.append(name)

        return created

    def close(self):
        with self.lock:
            self.database.close()
