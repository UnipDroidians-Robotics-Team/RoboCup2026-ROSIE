"""Validate evidence sent by the Vision computer over ROS 2."""


def receive_evidence(recorder, request, capture_scope=""):
    """Receive the unchanged ROS Service request with local-only run context."""
    if recorder is None:
        return False, "Reporting unavailable."

    image = getattr(request, "image", None)
    image_format = getattr(image, "format", "")
    if not isinstance(image_format, str) or "jpeg" not in image_format.lower():
        return False, "The image must be JPEG compressed."

    names = getattr(request, "names", [])
    classes = getattr(request, "classes", [])
    ids = getattr(request, "ids", [])
    if not (len(names) == len(classes) == len(ids)) or len(names) > 30:
        return False, "Detection metadata arrays must have matching lengths (max 30)."
    if not all(isinstance(value, str) and len(value) <= 100
               for values in (names, classes, ids) for value in values):
        return False, "Invalid detection metadata."

    label = getattr(request, "label", "")
    if not isinstance(label, str) or not label.strip():
        return False, "A descriptive label is required."

    # Store every detection in SQLite separately. Short summaries are retained
    # for backwards-compatible event labels, but 10 real objects must not be
    # rejected just because their combined human-readable label exceeds 300.
    if len(label.strip()) > 300:
        return False, "The evidence label is too long (max 300 characters)."
    detections = tuple(zip(names, classes, ids))

    # Include identifiers in the legacy label only when the summary fits.
    details = []
    for name, class_name, item_id in zip(names, classes, ids):
        parts = [value for value in (name, class_name, f"ID {item_id}" if item_id else "") if value]
        if parts:
            details.append(" / ".join(parts))
    summary = label.strip() + (" | " + "; ".join(details) if details else "")
    if len(summary) <= 300:
        label = summary
    else:
        label = label.strip()

    payload = getattr(image, "data", None)
    if payload is None or len(payload) > 4 * 1024 * 1024:
        return False, "Image missing or larger than 4 MiB."

    try:
        data = bytes(payload)
    except (TypeError, ValueError):
        return False, "Invalid image data."

    saved = recorder.add_evidence_bytes(
        getattr(request, "kind", ""), data, label,
        getattr(request, "evidence_id", ""),
        annotated=getattr(request, "annotated", False),
        capture_scope=capture_scope,
        detections=detections
    )
    if not saved:
        return False, "Invalid JPEG, missing annotations, or reused evidence ID."
    return True, "Evidence saved by Interaction."
