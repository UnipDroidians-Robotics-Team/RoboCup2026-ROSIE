"""Latest people detections published by Vision over ROS 2.

The /rosie/vision/persons topic is std_msgs/String with a JSON ``persons`` list.
The stream is observational: it does not command registration, turning or motion.
"""

import json
import math
import time


def name_key(name):
    """Compare Vision-assigned names without case or whitespace differences."""
    return " ".join(name.split()).casefold() if isinstance(name, str) else ""


def recognized_name(person):
    """Identity comes from Vision's confirmed name, never a numeric ID."""
    name = person.get("name")
    if person.get("identified") is True and name_key(name):
        return " ".join(name.split())
    return ""


class VisionPersons:

    def __init__(self, clock=None, max_age_seconds=2.5):
        self.clock = clock or time.monotonic
        self.max_age_seconds = max_age_seconds
        self.persons = []
        self.last_update = None
        self.frame_number = 0
        self.image_stamp = None

    def receive(self, raw):
        """Store a valid frame; ignore malformed messages without using old IDs."""
        if not isinstance(raw, str):
            return False
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            return False

        if isinstance(payload, dict):
            persons = payload.get("persons")
        elif isinstance(payload, list):
            persons = payload
        else:
            return False

        if not isinstance(persons, list) or any(not isinstance(p, dict) for p in persons):
            return False

        stamp = payload.get('stamp') if isinstance(payload, dict) else None
        self.image_stamp = None
        if isinstance(stamp, dict):
            sec, ns = stamp.get('sec'), stamp.get('nanosec')
            if type(sec) is int and type(ns) is int and sec >= 0 and 0 <= ns < 10**9:
                self.image_stamp = sec + ns / 1e9
        self.persons = [dict(person) for person in persons]
        self.last_update = self.clock()
        self.frame_number += 1
        return True

    def is_recent(self):
        if self.last_update is None:
            return False
        age = self.clock() - self.last_update
        return 0 <= age <= self.max_age_seconds

    def visible_count(self):
        """None means no fresh frame, unlike a valid observation of zero people."""
        if not self.is_recent():
            return None
        return len(self.persons)

    def nearest_visible(self, minimum_gap_m=0.15):
        """Select the nearest tracked person only with reliable depth readings.

        The newest Vision frame must contain an unambiguous closest person.
        An invalid depth on ANY visible candidate makes the choice unsafe.
        Single-person greeting does not require depth and is handled by caller.
        """
        if self.visible_count() is None or not self.persons:
            return None
        distances = []
        seen_tracks = set()
        for person in self.persons:
            track_id = person.get("track_id")
            distance = person.get("distance_m")
            if (not recognized_name(person) and (type(track_id) is not int
                    or track_id <= 0 or track_id in seen_tracks)):
                return None
            if (isinstance(distance, bool)
                    or not isinstance(distance, (int, float))
                    or not math.isfinite(distance) or distance <= 0
                    or person.get("depth_status", "valid") != "valid"):
                return None
            if not recognized_name(person):
                seen_tracks.add(track_id)
            distances.append((float(distance), person))
        distances.sort(key=lambda item: item[0])
        if len(distances) > 1 and distances[1][0] - distances[0][0] < minimum_gap_m:
            return None
        return dict(distances[0][1])

    def find_registered(self, expected_name, after_frame=None):
        """Find one fresh, confirmed name; IDs are only Vision metadata."""
        if after_frame is not None and self.frame_number <= after_frame:
            return None
        key = name_key(expected_name)
        if self.visible_count() is None or not key:
            return None
        matches = [person for person in self.persons
                   if name_key(recognized_name(person)) == key]
        return dict(matches[0]) if len(matches) == 1 else None
