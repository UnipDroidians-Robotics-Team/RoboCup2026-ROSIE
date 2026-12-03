"""One auditable, paginated PDF per closed task execution.

This renderer does not assign referee scores or fabricate missing evidence.
Atomic replacement and an input manifest make repeated exports idempotent.
"""
import hashlib
import io
import json
import math
import os
import re
import tempfile
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from .procedure_activation import addressed_procedure_start
from .wake_words import WAKE_WORD_PATTERN

TITLES = {
    "pick_and_place": ("PickAndPlaceArrival", "Pick and Place Challenge - Arrival Only", "40–44 (§5.2)"),
    "gpsr": ("GPSRPlanning", "General Purpose Service Robot - Planning", "45–47 (§5.3)"),
    "human_assisted": ("HumanRobotInteractionAssisted", "Human Robot Interaction Assisted", "35–39 (§5.1)"),
    "laundry": ("LaundryArrival", "Doing Laundry Challenge - Arrival Only", "48–50 (§5.4)"),
    "human": ("HumanRobotInteraction", "Human Robot Interaction", "35–39 (§5.1)"),
    "security_inspection": ("SafetyInspection", "Safety Inspection Route", "31–32 (§4.4)"),
    "verbal_interaction": ("VerbalInteraction", "Verbal Interaction", "32–34"),
    "personal_recognition": ("PersonalRecognition", "Personal Recognition", "35–37"),
    "navigation_follow": ("NavigationFollow", "Navigation and Follow Me", "38–40"),
    "object_manipulation": ("ObjectRecognition", "Object Recognition and Manipulation", "41–43"),
    "object_recognition": ("ObjectRecognitionOnly", "Object Recognition Only (no manipulation)", "41–43"),
    "restaurant": ("Restaurant", "Restaurant", "45–48"),
    "restaurant_assisted": ("RestaurantAssisted", "Restaurant Assisted", "45–48"),
}
VERSION = 13


def display_recognized_speech(text):
    """Canonicalize only the addressed wake word, never stored ASR evidence."""
    match = WAKE_WORD_PATTERN.match(text)
    offset = 0
    if match is None:
        # STT also accepts an explicit task start after preceding speech.
        recovered = addressed_procedure_start(text)
        if recovered is None:
            return text
        offset = text.rfind(recovered)
        match = WAKE_WORD_PATTERN.match(recovered)
    if match is None:
        return text
    start, end = match.span('wake_word')
    return text[:offset + start] + 'Rosie' + text[offset + end:]


def safe_component(value):
    clean = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(value))[:100].strip(".")
    return clean or "unknown"


def stamp(raw, zone):
    if not raw:
        return "Not recorded"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return str(raw) + " (timezone unavailable)"
        return dt.astimezone(zone).strftime("%d/%m/%Y %H:%M:%S %z")
    except (ValueError, TypeError):
        return str(raw)


def value_text(value):
    if value is None:
        return "Not recorded"
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def export_task_pdf(recorder, data, report_id, outcome):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Image, KeepTogether,
        LongTable, TableStyle, PageBreak,
    )
    from PIL import Image as PILImage

    task, run_id = data["task"], data["run_id"]
    suffix, title, pages = TITLES[task]
    zone_name = os.environ.get("ROSIE_REPORT_TIMEZONE", "America/Sao_Paulo")
    zone = ZoneInfo(zone_name)
    raw_date = data.get("started_at") or data.get("finished_at")
    day = (datetime.fromisoformat(raw_date).astimezone(zone).strftime("%Y-%m-%d")
           if raw_date else "legacy")
    # Session and full run ID preserve uniqueness, including rapid restarts.
    directory = (recorder.official_directory / day / task /
                 safe_component(report_id))
    directory.mkdir(parents=True, exist_ok=True)
    file_time = (datetime.fromisoformat(raw_date).astimezone(zone).strftime("%Y%m%d_%H%M%S")
                 if raw_date else "time_unavailable")
    filename = directory / f"UnipDroidians_{suffix}_{file_time}_{safe_component(report_id)}.pdf"
    manifest_file = directory / "manifest.json"

    images = []
    for kind, records in data["images"].items():
        for when, label, path, procedure, evidence_run in records:
            item = dict(kind=kind, when=when, label=label, path=path,
                        procedure=procedure, run_id=evidence_run,
                        detections=recorder.evidence_detections_for(path),
                        accepted=procedure == task and evidence_run == run_id)
            try:
                content = Path(path).read_bytes()
                item["sha256"] = hashlib.sha256(content).hexdigest()
                with PILImage.open(io.BytesIO(content)) as check:
                    check.verify()
                item["content"] = content
            except (OSError, ValueError, SyntaxError):
                item["error"] = "Missing or unreadable source image"
            images.append(item)

    # Include metadata and bytes' hash so a late association or lost JPEG
    # refreshes this execution only, rather than producing another PDF.
    signature_data = dict(version=VERSION, timezone=zone_name, data=data,
                          images=[{k: v for k, v in item.items() if k != "content"}
                                  for item in images])
    digest = hashlib.sha256(json.dumps(signature_data, sort_keys=True,
                                      ensure_ascii=False).encode()).hexdigest()
    try:
        previous = json.loads(manifest_file.read_text())
        if (previous["input_sha256"] == digest and filename.is_file()
                and hashlib.sha256(filename.read_bytes()).hexdigest() == previous["pdf_sha256"]):
            return filename
    except (OSError, ValueError, KeyError):
        pass

    font, bold = "Helvetica", "Helvetica-Bold"
    font_dir = Path("/usr/share/fonts/truetype/dejavu")
    if (font_dir / "DejaVuSans.ttf").is_file() and (font_dir / "DejaVuSans-Bold.ttf").is_file():
        font, bold = "RosieSans", "RosieSansBold"
        if font not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font, str(font_dir / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont(bold, str(font_dir / "DejaVuSans-Bold.ttf")))
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("ReportBody", fontName=font, fontSize=9, leading=13,
                              spaceAfter=7, wordWrap="LTR"))
    styles.add(ParagraphStyle("ReportCell", fontName=font, fontSize=8, leading=11,
                              wordWrap="LTR", splitLongWords=True))
    styles.add(ParagraphStyle("ReportHeadCell", fontName=bold, fontSize=8,
                              leading=11, textColor=colors.white))
    styles.add(ParagraphStyle("ReportTitle", fontName=bold, fontSize=22, leading=28,
                              textColor=colors.HexColor("#16324f"), spaceAfter=12))
    styles.add(ParagraphStyle("ReportHeading", fontName=bold, fontSize=12, leading=17,
                              spaceBefore=12, spaceAfter=7, keepWithNext=True))
    body, cell = styles["ReportBody"], styles["ReportCell"]
    width = A4[0] - 88

    def para(value, style=body):
        return Paragraph(escape(value_text(value)).replace("\n", "<br/>"), style)

    def table(headers, rows, widths):
        result = [[para(label, styles["ReportHeadCell"]) for label in headers]]
        for row in rows:
            # ReportLab in ROS Humble cannot split an individual table row.
            # Bound every cell and carry long text into continuation rows.
            chunks = [[str(value_text(v))[i:i+400] for i in range(0, len(value_text(v)), 400)] or [""]
                      for v in row]
            for index in range(max(map(len, chunks))):
                result.append([para(parts[index] if index < len(parts) else "", cell)
                               for parts in chunks])
        if len(result) == 1:
            result.append([para("None recorded", cell)] + [para("", cell)] * (len(headers)-1))
        grid = LongTable(result, colWidths=[width * w for w in widths],
                         repeatRows=1, hAlign="LEFT", splitByRow=1)
        grid.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#16324f")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LINEBELOW", (0, 0), (-1, 0), .6, colors.HexColor("#16324f")),
            ("LINEBELOW", (0, 1), (-1, -1), .25, colors.HexColor("#d9e2ec")),
        ]))
        return grid

    story = [para("ROSIE / UnipDroidians", styles["ReportHeading"]),
             para(title, styles["ReportTitle"]), para("Task execution report"),
             para(outcome), Spacer(1, 6)]
    meta = [
        ("Procedure", task), ("Run", run_id), ("Session", recorder.session_id),
        ("Started", stamp(data.get("started_at"), zone)),
        ("Finished", stamp(data.get("finished_at"), zone)),
        ("Timezone", zone_name + " (UTC offset printed on timestamps)"),
        ("Executor result", data["status"]),
        ("Rulebook reference", (f"RoboCup@Home 2026 / revision 2026-05-11; pp. {pages}"
                                if task in ('security_inspection', 'human', 'human_assisted', 'laundry', 'gpsr', 'pick_and_place') else
                                f"LARC 2026 / general actions-perceptions log p. 17; task pp. {pages}")),
    ]
    story.append(table(["Field", "Recorded value"], meta, [.27, .73]))
    story.append(para("This report documents recorded execution and evidence. Completed is an "
                      "executor outcome, not a referee score or a certification of correctness. "
                      "Missing information is explicitly identified."))
    summary = data.get("summary", {})
    if task == 'gpsr':
        story.append(para('Planning only: command plans are proposed and announced, not executed. '
                          'Completed means the planning procedure finished; it does not certify '
                          'the correctness of a plan or completion of the physical GPSR task. '
                          'Any arena-entry navigation is documented separately in the action log.'))
        rows, pending = [], None
        for _, kind, message in data['events']:
            if kind == 'gpsr_proposal_not_executed':
                pending = None
                try:
                    proposal = json.loads(message)
                except (ValueError, TypeError):
                    continue  # The original event remains in the audit appendix.
                if isinstance(proposal, dict):
                    pending = [proposal.get('command', 'Not recorded'), 'Not recorded']
                    rows.append(pending)
            elif kind == 'robot_speech' and pending is not None:
                # Preserve the actual announcement, not a newly generated plan.
                pending[1] = message
                pending = None
        story.append(para('Commands and proposed announcements', styles['ReportHeading']))
        story.append(table(['Command', 'Recorded announcement (not executed)'], rows, [.35, .65]))
    if summary:
        story.append(para("Execution summary", styles["ReportHeading"]))
        labels = {
            "state": "Final procedure state", "failure_reason": "Failure reason",
            "operator_name": "Operator name", "person_id": "Registered person ID",
            "crowd_count": "Crowd count", "person_evidence": "Operator evidence accepted",
            "entrance_location": "Arena entrance map location",
            "entrance_reached": "Arena entrance arrival confirmed",
            "secure_location": "Safety inspection waypoint",
            "secure_reached": "Inspection point arrival confirmed",
            "start_location": "Initial position (placed by team)",
            "door_open_confirmed": "Entrance door opening confirmed by Action",
            "exit_authorized": "Referee exit command received",
            "exit_reached": "Arena exit arrival confirmed",
            "permission_granted": "Permission to move granted",
            "committee_approval": "Technical committee approval",
            "stop_location_source": "Guided-leg stopping point source",
            "follow_stopped": "Following stop confirmed by Action result",
            "crowd_evidence": "Crowd evidence accepted", "delivered": "Confirmed delivered units",
            "wait_for_door": "Wait for entrance door", "auto_transfer": "Automatic transfer",
            "expected_deliveries": "Requested delivery units", "delivered_names": "Delivered object names",
            "delivered_ids": "Delivered object IDs", "unverified_deliveries": "Unverified deliveries",
            "transfer_error": "Transfer error", "approach_distance": "Approach stop distance (m)",
        }
        story.append(table(["Observation / configuration", "Recorded value"],
                           [(labels.get(k, k.replace("_", " ")), v if v != "" else "Not recorded")
                            for k, v in summary.items() if k not in ("objects", "guests", "host", "pending")], [.38, .62]))
    if task in ('human', 'human_assisted'):
        story.append(para('Guests recorded', styles['ReportHeading']))
        story.append(table(['Guest', 'Name', 'Favorite drink', 'Seat confirmed'],
                           [(g.get('number'), g.get('name'), g.get('drink'),
                             'Guest directed to choose seat; seating unverified'
                             if g.get('seating_confirmation') == 'unverified' else g.get('seat'))
                            for g in summary.get('guests', [])], [.12, .3, .33, .25]))
        host = summary.get('host') or {}
        introductions_only = summary.get('completion_stage') == 'guest_introductions'
        if introductions_only:
            story.append(para('Procedure ends after mutual guest introductions at TvRoom. '
                              'Bag receiving, host following and bag delivery are not executed. '
                              'Completed refers to this shortened procedure, not the full challenge.'))
        story.append(para('Bag handling mode: ' + str(summary.get('bag_mode', 'Not recorded'))))
        host_label = host.get('name') or (
            f"Unregistered host (track {host['track_id']})" if 'track_id' in host else 'Not recorded')
        story.append(table(['Host', 'Final bag state'], [(host_label,
                                                        summary.get('bag', 'Not recorded'))], [.5, .5]))
        if host.get('selection') == 'nearest_sitting_to_standing':
            signal = host.get('stop_signal') or {}
            story.append(table(['Host selection', 'Delivery signal observed'], [(
                'Nearest person observed sitting, then standing; no host registration',
                f"Raised hand of followed track {signal['track_id']}"
                if signal.get('gesture') == 'raised_hand' else 'Not recorded')], [.5, .5]))
        story.append(para('FocusPerson performs finite alignment for guest introductions. ' +
                          ('' if introductions_only else 'Host gestures use Vision posture observations. ') +
                          'Continuous gaze tracking, door opening and visual '
                          'guest description are not implemented in this version. '
                          'Completion records the executed procedure; referee scores are not assigned here.'))
        if summary.get('arrival_trigger') == 'direct':
            story.append(para('Direct reception: no doorbell detection was requested. '
                              'Guests choose their own seat after arrival at TvRoom; no free-seat '
                              'search or guest seating confirmation is claimed. ' +
                              ('Host selection is outside this procedure.' if introductions_only else
                               'SpotStatus remains in use for host selection and the standing transition.')))
        elif summary.get('doorbell_waits'):
            story.append(para('This recorded run used YAMNet doorbell windows; '
                              'the summary distinguishes detection from timeout.'))
    if task in ('laundry', 'pick_and_place'):
        scope_text = ('Arrival only: waits for the arena door, navigates to Entrance and then '
                          'to the configured laundry destination. No clothing manipulation or folding '
                          'is executed.' if task == 'laundry' else
                      'Arrival only: waits for the arena door, navigates to Entrance and then '
                      'to the kitchen table. No picking or placing objects is executed.')
        story.append(para(scope_text + ' Completed means arrival, not completion of the full challenge.'))
        story.append(table(['Route evidence', 'Recorded value'], [
            (key, str(summary.get(key, 'Not recorded'))) for key in
            ('start_location', 'door_open_confirmed', 'entrance_location', 'entrance_reached',
             'destination_location', 'destination_reached', 'failure_reason')], [.4, .6]))
    if task == 'security_inspection':
        story.append(para('Inspection route: Start (positioned by the team), Entrance, Secure, Exit. '
                          'Navigation IR door observation authorizes entry only. The agreed referee '
                          'voice command authorizes exit after the inspection-point arrival. '
                          'Route completion does not certify technical committee approval or validate '
                          'collision avoidance. Committee checks remain external. '
                          'Reference: RoboCup@Home 2026, revision 2026-05-11, §4.4 and §3.6.8.'))
    if task == "navigation_follow" and summary.get("stop_location_source") == "operator_command":
        story.append(para("The operator's stop command defines the end of the guided leg. "
                          "Return navigation requires a confirmed FollowPerson stop result. "
                          "No independent waypoint-three map-pose verification is claimed."))
    if task == "object_recognition":
        story.append(para("RECOGNITION ONLY: this procedure requests a camera-based approach and records "
                          "visual recognition. No grasping, transport, placement or human handover "
                          "was requested. Completed means the recognition procedure finished, "
                          "not completion of the full Object Recognition and Manipulation test. "
                          "Scores are assigned by the referees."))
    if task in ("object_manipulation", "object_recognition") and summary.get("objects"):
        story.append(para("Recognized objects recorded by the procedure", styles["ReportHeading"]))
        story.append(table(["Evidence key", "Name", "Category / class", "Track ID"],
                           [(key, item.get("name") or "unknown", item.get("class") or "unreported",
                             item.get("track_id", "unreported"))
                            for key, item in summary["objects"].items()], [.25, .3, .3, .15]))
        story.append(para("The list records recognition results. Visual proof and confirmed transfers "
                          "are reported separately; recognition alone does not establish delivery."))

    if task == "object_recognition" and summary.get("objects"):
        story.append(table(["Evidence key", "Catalog name / category", "Spoken announcement finished"],
                           [(key, f"{item.get('catalog_name', item.get('name', 'unknown'))} / {item.get('category', 'unknown')}",
                             "Yes" if key in summary.get("announced_objects", []) else "No")
                            for key, item in summary["objects"].items()], [.4, .35, .25]))

    # The execution appendix is required for every task, including Verbal.
    events = data["events"]
    valid_images = [item for item in images if item["accepted"] and "content" in item]
    story.append(para("Evidence and record inventory", styles["ReportHeading"]))
    inventory = [
        ("Actions / perceptions", str(sum(k in ("action", "perception") for _, k, _ in events))),
        ("Speech transcriptions", str(sum(k == "recognized_speech" for _, k, _ in events))),
        ("Associated usable images", str(len(valid_images))),
        ("Unassigned images", str(sum(not item["accepted"] for item in images))),
        ("Missing / unreadable images", str(sum("error" in item for item in images))),
    ]
    story.append(table(["Record", "Count"], inventory, [.76, .24]))
    if task in ("personal_recognition", "object_manipulation", "object_recognition") and not valid_images:
        story.append(para("REQUIRED VISUAL EVIDENCE MISSING: no usable image associated with this task. "
                          "The reported outcome does not establish compliance with the image requirement."))

    if data["verbal"]:
        story.append(PageBreak())
        story.append(para("Questions and response timing", styles["ReportHeading"]))
        story.append(para("Response time is measured from the last speech frame detected by VAD to "
                          "the start of the playback process, including endpoint detection, queue, "
                          "Whisper, Qwen and voice preparation. It is not the answer playback duration. "
                          "Hardware audio buffering is not measured. The team's 10 s criterion uses "
                          "response onset; unavailable timing is never recorded as zero."))
        for _, snapshot in data["verbal"]:
            story.append(para(f"Recognized: {snapshot['recognized_questions']}/6 | "
                              f"Reason: {snapshot['finished_reason']} | "
                              f"Run duration: {snapshot['elapsed_seconds']} s"))
            for item in snapshot["questions"]:
                latency = item.get("latency_seconds")
                measured = (item.get("timing_status") == "measured"
                            and type(latency) in (int, float)
                            and math.isfinite(latency) and latency >= 0)
                timing = f"{latency:.3f} s" if measured else "unavailable"
                question_block = [para(f"Question {item['number']} — {item['status']}", styles["ReportHeading"]),
                                  para(f"Response time: {timing}"),
                                  table(["Field", "Recorded text"], [
                    ("Question", item["question"]),
                    ("Answer attempted", item["answer"] or "none"),
                    ("Timing status", item.get("timing_status", "unverified")),
                    ("10 s onset criterion", ("Within limit" if latency <= 10 else "Exceeded")
                     if measured else "Unverified"),
                ], [.26, .74])]
                story.append(KeepTogether(question_block))

    if data["restaurant"]:
        story.append(PageBreak())
        story.append(para("Orders and deliveries", styles["ReportHeading"]))
        for _, snapshot in data["restaurant"]:
            story.append(para(f"FSM registered deliveries: {snapshot['confirmed_delivered_units']} | "
                              f"Snapshot consistent: {snapshot['snapshot_consistent']}"))
            story.append(para("Bar: " + (snapshot["bar_location"] or "Not recorded")))
            if snapshot["failure_reason"]:
                story.append(para("Failure reason: " + snapshot["failure_reason"]))
            story.append(para("Handling mode: " + ("Human-assisted loading and delivery. Human confirmation is not a manipulation Action result. Assistance penalties may apply; referee scoring is not calculated here." if snapshot.get("assisted") else "Robot manipulation.")))
            for n, customer in enumerate(snapshot["customers"], 1):
                story.append(para(f"Customer {n} / {customer['customer_id']}", styles["ReportHeading"]))
                story.append(table(["Field", "Recorded value"], [
                    ("Name", customer.get("name") or "Not recorded"),
                    ("Registered person ID", customer.get("person_id")),
                    ("Photo evidence ID", customer.get("evidence_id") or "Not recorded"),
                    ("Table", customer["table_location"] or "Not recorded"),
                    ("Collection method", customer.get("collection_method") or "See action records"),
                    ("Delivery method", customer.get("delivery_method") or "See action records"),
                    ("Loading confirmation", customer.get("loading_confirmation") or "Not recorded"),
                    ("Delivery confirmation", customer.get("delivery_confirmation") or "Not recorded"),
                    ("Returned to bar", customer.get("returned_to_bar", False)),
                    ("Reached", customer["reached"]), ("State", customer["status"]),
                    ("Requested", ", ".join(customer["ordered"]) or "none"),
                    ("Collected (FSM)", ", ".join(customer["collected"]) or "none confirmed"),
                    ("Delivered on table (FSM)", ", ".join(customer["delivered"]) or "none confirmed"),
                ], [.34, .66]))
                if not customer["reached"] and not customer.get("evidence_id"):
                    story.append(para("VISUAL EVIDENCE UNAVAILABLE: this customer was detected but arrival "
                                      "was not confirmed. The rulebook requires a picture identifying the "
                                      "detected person for detection credit in this case. This report has no "
                                      "validated customer photograph; the detection log alone does not satisfy "
                                      "that requirement."))
            if not snapshot["customers"]:
                story.append(para("No customers registered."))

    if images:
        story.append(PageBreak())
        story.append(para("Visual evidence", styles["ReportHeading"]))
        story.append(para("Only associated images are presented as task evidence. Labels, classes and IDs "
                          "are supplied by Vision and correspond to the annotations in each photograph. "
                          "No missing bounding box or identification is added by this report."))
        for number, item in enumerate(images, 1):
            story.append(para(f"Image {number} / {item['label']}", styles["ReportHeading"]))
            association = (f"Accepted by {task}, run {run_id}" if item["accepted"]
                           else "Unassigned camera evidence — not accepted by this task")
            story.append(para(stamp(item["when"], zone) + " | " + association))
            if not item["accepted"] or "content" not in item:
                story.append(para(item.get("error", "Image excluded from official task evidence.")))
                continue
            content = item["content"]
            with PILImage.open(io.BytesIO(content)) as photo:
                w, h = photo.size
            scale = min(width / w, 290 / h, 1.0)
            story.append(KeepTogether([Image(io.BytesIO(content), width=w*scale, height=h*scale),
                                      Spacer(1, 8)]))
            detections = item["detections"]
            story.append(table(["Entry", "Name / label", "Category / class", "Vision ID"],
                               [(index, name or "unknown", category or "unreported", identifier or "unreported")
                                for index, (name, category, identifier) in enumerate(detections, 1)],
                               [.1, .37, .3, .23]))
            if not detections:
                story.append(para("Structured detection labels are missing; inspect the original image annotations."))
            story.append(para("Image SHA-256: " + item["sha256"], cell))

    story.append(PageBreak())
    story.append(para("Actions, perceptions and speech — chronological log", styles["ReportHeading"]))
    story.append(para("Only events inside this execution are included. Actions retain their terminal "
                      "status and reported results; speech is an announcement, not proof of physical success."))
    story.append(para("Wake-word aliases are displayed as Rosie in speech transcriptions. "
                      "Original ASR text is preserved in the source records."))
    event_labels = dict(action="Action result", perception="Perception",
                        inspection_permission="Permission", inspection_step="Inspection step",
                        security_inspection_finished="Inspection result",
                        recognized_speech="Heard / ASR", robot_speech="Robot speech",
                        interpreted_command="Interpreted command")
    rows = [(stamp(when, zone), event_labels.get(kind, kind),
             display_recognized_speech(description) if kind == 'recognized_speech' else description)
            for when, kind, description in events]
    story.append(table(["Timestamp", "Record type", "Description / result"], rows, [.24, .2, .56]))

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#d9e2ec"))
        canvas.line(44, A4[1]-33, A4[0]-44, A4[1]-33)
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor("#425466"))
        canvas.drawString(44, A4[1]-25, "UnipDroidians  /  " + title)
        canvas.drawString(44, 25, f"Run {run_id[:16]}  |  {data['status']}")
        canvas.drawRightString(A4[0]-44, 25, f"Page {doc.page}")
        canvas.restoreState()

    pdf_fd, temporary = tempfile.mkstemp(prefix=".report-", suffix=".pdf", dir=directory)
    os.close(pdf_fd)
    manifest_temp = None
    try:
        document = SimpleDocTemplate(temporary, pagesize=A4, leftMargin=44, rightMargin=44,
                                     topMargin=49, bottomMargin=44, title=title + " — ROSIE",
                                     author="UnipDroidians", subject="Task execution evidence")
        document.build(story, onFirstPage=decorate, onLaterPages=decorate)
        pdf_digest = hashlib.sha256(Path(temporary).read_bytes()).hexdigest()
        manifest = dict(schema_version=VERSION, task=task, run_id=run_id,
                        session=recorder.session_id, outcome=data["status"],
                        started_at=data.get("started_at"), finished_at=data.get("finished_at"),
                        input_sha256=digest, pdf_sha256=pdf_digest, pdf=filename.name,
                        associated_images=len(valid_images),
                        missing_images=sum("error" in item for item in images))
        fd, manifest_temp = tempfile.mkstemp(prefix=".manifest-", suffix=".json", dir=directory)
        with os.fdopen(fd, "w") as output:
            json.dump(manifest, output, ensure_ascii=False, indent=2)
        os.replace(temporary, filename)
        os.replace(manifest_temp, manifest_file)
    finally:
        for candidate in (temporary, manifest_temp):
            if candidate and Path(candidate).exists():
                Path(candidate).unlink()
    return filename
