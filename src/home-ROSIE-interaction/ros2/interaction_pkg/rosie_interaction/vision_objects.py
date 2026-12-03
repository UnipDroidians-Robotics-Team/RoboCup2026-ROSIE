"""Read structured object detections from Vision's /rosie/vision/objects topic.

The JSON is observational, not a pick command. ``object_id`` is an opaque
string unique to Vision, not a Manipulation integer or a stable class number.
"""

import json
import math
import time


class VisionObjects:
    def __init__(self, clock=None, max_age_seconds=2.5):
        self.clock = clock or time.monotonic
        self.max_age_seconds = max_age_seconds
        self.objects = []
        self.last_update = None
        self.frame_id = ""
        self.frame_number = 0

    def receive(self, raw):
        if not isinstance(raw, str):
            return False
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            return False
        if not isinstance(payload, dict):
            return False
        objects = payload.get("objects")
        count = payload.get("count")
        frame_id = payload.get("frame_id")
        if (not isinstance(objects, list) or type(count) is not int
                or count != len(objects) or not isinstance(frame_id, str)
                or not frame_id.strip()):
            return False
        width = payload.get("width")
        height = payload.get("height")
        if (type(width) is not int or type(height) is not int
                or width <= 0 or height <= 0):
            return False
        cleaned = []
        seen_ids = set()
        for obj in objects:
            if not isinstance(obj, dict):
                return False
            identifier = obj.get("object_id")
            name = obj.get("name")
            category = obj.get("category")
            track_id = obj.get("track_id")
            confidence = obj.get("confidence")
            bbox = obj.get("bbox")
            if (not isinstance(identifier, str) or not identifier.strip()
                    or identifier in seen_ids or not isinstance(name, str)
                    or not name.strip() or not isinstance(category, str)
                    or not category.strip() or type(track_id) is not int
                    or track_id < 0 or isinstance(confidence, bool)
                    or not isinstance(confidence, (int, float))
                    or not math.isfinite(confidence)
                    or not 0 <= confidence <= 1 or not isinstance(bbox, dict)):
                return False
            coords = tuple(bbox.get(key) for key in ("x1", "y1", "x2", "y2"))
            if (any(type(value) is not int for value in coords)
                    or not (0 <= coords[0] < coords[2] <= width)
                    or not (0 <= coords[1] < coords[3] <= height)):
                return False
            seen_ids.add(identifier)
            cleaned.append({
                "object_id": identifier, "name": name.strip(),
                "category": category.strip(), "track_id": track_id,
                "class_name": obj.get("class_name", ""),
                "confidence": float(confidence), "bbox": dict(bbox),
                "distance_m": obj.get("distance_m"),
            })
        self.objects = cleaned
        self.frame_id = frame_id.strip()
        self.last_update = self.clock()
        self.frame_number += 1
        return True

    def is_recent(self):
        if self.last_update is None:
            return False
        age = self.clock() - self.last_update
        return 0 <= age <= self.max_age_seconds

    def current_objects(self):
        """Return [] for valid empty scene, None when no fresh frame exists."""
        if not self.is_recent():
            return None
        return [dict(item) for item in self.objects]

    def find_by_id(self, object_id):
        """Look up by Vision's opaque ID, never by the temporary track ID."""
        if not isinstance(object_id, str):
            return None
        for item in self.current_objects() or []:
            if item["object_id"] == object_id:
                return item
        return None
