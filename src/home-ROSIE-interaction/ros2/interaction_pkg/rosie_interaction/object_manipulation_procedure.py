"""States for the Object Recognition and Manipulation competition test.

This module is deliberately independent of ROS 2. The coordinator will connect
Vision's object observations/evidence and Manipulation's PickAndPlaceMany Action.
Only a competition procedure explicitly started by the coordinator may transfer
objects. A generic "find object" request must never pick something up.
"""

import time
from collections import Counter


class ObjectManipulationProcedure:

    def __init__(self, clock=None, timeout_seconds=300.0, max_deliveries=5):
        self.clock = clock or time.monotonic
        self.timeout_seconds = timeout_seconds
        self.max_deliveries = max_deliveries
        self.reset()

    def reset(self):
        self.state = "idle"
        self.failure_reason = ""
        self.started_at = None
        self.delivery_target = "table"
        self.objects = {}
        self.expected_deliveries = 0
        self.delivered = 0
        self.delivered_names = []
        self.delivered_ids = []
        self.unverified_deliveries = 0
        self.transfer_error = ""
        self.announced_items = {}
        self.evidence = {}

    def start(self, delivery_target="table"):
        if self.state != "idle" or delivery_target not in ("table", "shelf"):
            return False
        self.reset()
        self.delivery_target = delivery_target
        self.started_at = self.clock()
        self.state = "ready_to_approach"
        return True

    def update(self):
        if self.state in ("idle", "completed", "partial", "failed", "cancelled"):
            return self.state
        if self.started_at is not None and self.clock() - self.started_at >= self.timeout_seconds:
            self._fail("The Object Recognition and Manipulation time limit was reached.")
        return self.state

    def remaining_seconds(self):
        if self.started_at is None:
            return self.timeout_seconds
        return max(0.0, self.timeout_seconds - (self.clock() - self.started_at))

    def approach_started(self):
        return self._advance("ready_to_approach", "approaching")

    def approach_finished(self, success):
        return self._result("approaching", success, "ready_to_scan",
                            "The robot could not approach the collection location.")

    def scan_started(self):
        return self._advance("ready_to_scan", "scanning")

    def scan_finished(self, success, detections):
        if self.update() != "scanning":
            return False
        if success is not True or not isinstance(detections, (list, tuple)):
            self._fail("The object scan failed.")
            return False
        if not 1 <= len(detections) <= 10:
            self._fail("The object scan did not return 1 to 10 valid objects.")
            return False

        seen_tracks = set()
        objects = {}
        for item in detections:
            if not isinstance(item, dict):
                self._fail("Invalid object observation.")
                return False
            evidence_id = item.get("id")
            name = item.get("name")
            object_class = item.get("class")
            track_id = item.get("track_id", 0)
            if (not isinstance(evidence_id, str) or not evidence_id.strip()
                    or not isinstance(name, str) or not isinstance(object_class, str)
                    or (not name.strip() and not object_class.strip())
                    or isinstance(track_id, bool) or not isinstance(track_id, int)
                    or track_id < 0):
                self._fail("Invalid object identification returned by Vision.")
                return False
            evidence_id = evidence_id.strip()
            if evidence_id in objects or (track_id and track_id in seen_tracks):
                self._fail("Vision returned duplicate object identifiers.")
                return False
            if track_id:
                seen_tracks.add(track_id)
            objects[evidence_id] = {
                "id": evidence_id, "name": name.strip(),
                "class": object_class.strip(), "track_id": track_id,
            }

        self.objects = objects
        self.expected_deliveries = min(self.max_deliveries, len(objects))
        self.state = "ready_to_transfer"
        return True

    def transfer_started(self):
        # The external coordinator may now send PickAndPlaceMany(count=expected).
        return self._advance("ready_to_transfer", "transferring")

    def item_announced(self, index, object_name, phase="pick"):
        # Call only on pick/place feedback after scheduling the spoken name.
        # The feedback index is one-based; repeated feedback must not reannounce.
        if self.update() != "transferring":
            return False
        if (isinstance(index, bool) or not isinstance(index, int) or index < 1
                or not isinstance(object_name, str) or not object_name.strip()
                or phase not in ("pick", "place") or index in self.announced_items):
            return False
        label = object_name.strip().casefold()
        if label not in self._known_labels():
            return False
        self.announced_items[index] = label
        return True

    def transfer_finished(self, success, delivered, delivered_names,
                          delivered_ids, holding, error_code=""):
        if self.update() != "transferring":
            return False
        if (success is not True and success is not False) or (
                isinstance(delivered, bool) or not isinstance(delivered, int)
                or not 0 <= delivered <= self.expected_deliveries
                or not isinstance(delivered_names, (list, tuple))
                or not isinstance(delivered_ids, (list, tuple))
                or len(delivered_names) != delivered or len(delivered_ids) != delivered
                or not isinstance(holding, str) or not isinstance(error_code, str)):
            self._fail("Invalid PickAndPlaceMany result.")
            return False
        if holding.strip():
            self._fail("The robot is still holding an object after the transfer.")
            return False
        if success is True and delivered != self.expected_deliveries:
            self._fail("The Action reported success with an incomplete delivery count.")
            return False

        known = self._known_labels()
        tracks = {item["track_id"]: item for item in self.objects.values()
                  if item["track_id"]}
        used_tracks = set()
        normalized = []
        for name, track_id in zip(delivered_names, delivered_ids):
            if (not isinstance(name, str) or not name.strip()
                    or isinstance(track_id, bool) or not isinstance(track_id, int)
                    or track_id < 0):
                self._fail("Invalid delivered object details.")
                return False
            label = name.strip().casefold()
            if label not in known:
                self._fail("Manipulation returned an object not recognized by Vision.")
                return False
            if track_id:
                if track_id not in tracks or track_id in used_tracks:
                    self._fail("Manipulation returned an unknown or repeated object ID.")
                    return False
                source = tracks[track_id]
                if label not in (source["name"].casefold(), source["class"].casefold()):
                    self._fail("Manipulation object ID does not match its class or name.")
                    return False
                used_tracks.add(track_id)
            normalized.append(label)

        announced = Counter(self.announced_items.values())
        if any(announced[name] < count for name, count in Counter(normalized).items()):
            self._fail("An object was delivered without a corresponding spoken announcement.")
            return False

        self.delivered = delivered
        self.delivered_names = list(delivered_names)
        self.delivered_ids = list(delivered_ids)
        self.unverified_deliveries = sum(track_id == 0 for track_id in delivered_ids)
        self.transfer_error = (error_code.strip() or "action_failed") if success is False else ""
        self.state = "awaiting_evidence"
        self._finish_if_ready()
        return True

    def evidence_saved(self, evidence_id, object_ids, annotated=True):
        # The evidence Service stores the JPEG and labels; we only track coverage.
        if self.update() in ("idle", "completed", "partial", "failed", "cancelled", "cancelling"):
            return False
        if (not isinstance(evidence_id, str) or not evidence_id.strip()
                or not isinstance(object_ids, (list, tuple)) or not object_ids
                or annotated is not True or any(not isinstance(item, str) or not item.strip()
                                             for item in object_ids)):
            return False
        evidence_id = evidence_id.strip()
        if evidence_id in self.evidence:
            return False
        self.evidence[evidence_id] = set(item.strip() for item in object_ids)
        self._finish_if_ready()
        return True

    def request_cancel(self):
        if self.update() in ("idle", "completed", "partial", "failed", "cancelled", "cancelling"):
            return False
        if self.state in ("approaching", "scanning", "transferring"):
            self.state = "cancelling"
        else:
            self.state = "cancelled"
        return True

    def cancellation_finished(self, confirmed):
        if self.state != "cancelling":
            return False
        if confirmed is True:
            self.state = "cancelled"
            return True
        self._fail("Cancellation was not confirmed.")
        return False

    def emergency_stop(self, reason="Unsafe condition detected."):
        # Bookkeeping only; the physical emergency stop is another subsystem.
        if self.update() in ("idle", "completed", "partial", "failed", "cancelled"):
            return False
        self._fail(reason if isinstance(reason, str) and reason.strip()
                   else "Unsafe condition detected.")
        return True

    def _known_labels(self):
        return {label.casefold() for item in self.objects.values()
                for label in (item["name"], item["class"]) if label}

    def _finish_if_ready(self):
        covered = set().union(*self.evidence.values()) if self.evidence else set()
        if self.state == "awaiting_evidence" and self.objects.keys() <= covered:
            if self.delivered == 0:
                self._fail("No objects were delivered.")
            elif self.transfer_error or self.delivered < self.max_deliveries:
                self.state = "partial"
            else:
                self.state = "completed"

    def _advance(self, old, new):
        if self.update() != old:
            return False
        self.state = new
        return True

    def _result(self, old, success, new, error):
        if self.update() != old:
            return False
        if success is not True:
            self._fail(error)
            return False
        self.state = new
        return True

    def _fail(self, reason):
        self.failure_reason = reason
        self.state = "failed"
