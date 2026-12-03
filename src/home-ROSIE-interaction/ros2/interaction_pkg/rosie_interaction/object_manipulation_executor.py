"""Start Object Recognition and Manipulation without guessing Vision results.

Reach the collection location, request annotated pictures for a fresh scene,
then transfer approved classes after the saved pictures cover the scene.
"""

from .object_manipulation_procedure import ObjectManipulationProcedure
from .trial_callbacks import trial_callback
from collections import Counter


class ObjectManipulationExecutor:

    def __init__(self, navigation, say, on_finished, on_perception=None,
                 clock=None, manipulation=None, auto_transfer=False,
                 allowed_classes=None, vision=None, objects=None):
        self.navigation = navigation
        self.vision = vision
        self.objects = objects
        self.scan_objects = {}
        self.scan_classes = []
        self.scan_evidence = {}
        self.scan_pending = False
        self.scan_requested_classes = set()
        self.say = say
        self.on_finished = on_finished
        self.on_perception = on_perception
        self.manipulation = manipulation
        self.auto_transfer = auto_transfer is True
        self.allowed_classes = {
            value.strip().casefold() for value in (allowed_classes or [])
            if isinstance(value, str) and value.strip()
        }
        self.selected_classes = []
        self.procedure = ObjectManipulationProcedure(clock=clock)
        self.active = False
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self._trial_generation = 0
        self.wait_for_speech = False
        self.pending_stage_speech = ""
        self.pending_stage_after = None
        self.stage_speech_since = None

    def start(self, collection_location, delivery_target="table", *, start_notice=""):
        if (self.active or not isinstance(collection_location, str)
                or not collection_location.strip()):
            return False
        if self.procedure.state in ("completed", "partial", "failed", "cancelled"):
            self.procedure.reset()
        if not self.procedure.start(delivery_target):
            return False
        if not self.procedure.approach_started():
            return False
        self.active = True
        self._trial_generation += 1
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self.selected_classes = []
        self.wait_for_speech = bool(start_notice)
        self.pending_stage_speech = start_notice
        self.stage_speech_since = self.procedure.clock() if start_notice else None
        self.pending_stage_after = None
        if start_notice:
            self.pending_stage_after = lambda: self._send_collection_navigation(collection_location.strip())
            return True  # InteractionNode emits the opening acknowledgement.
        return self._send_collection_navigation(collection_location.strip())

    def _send_collection_navigation(self, location):
        options = {"announce": False} if self.wait_for_speech else {}
        if not self.navigation.send_request(
                location, on_finished=trial_callback(self, self._approach_finished), **options):
            self.procedure.approach_finished(False)
            self._finish("failed")
            return False
        return True

    def speech_finished(self, text):
        if (not self.active or self.cancel_requested or not self.pending_stage_speech
                or text != self.pending_stage_speech):
            return False
        after = self.pending_stage_after
        self.pending_stage_speech = ""
        self.pending_stage_after = None
        self.stage_speech_since = None
        if self.procedure.update() == "failed":
            self.update()
            return False
        if after is not None:
            after()
        return True

    def _approach_finished(self, success):
        if not self.active:
            return
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state == "failed":
            self._finish("failed")
            return
        if not self.procedure.approach_finished(success is True):
            self._finish("failed")
            return
        if not self.procedure.scan_started():
            self.procedure.emergency_stop("Object scanning could not start.")
            self._finish("failed")
            return
        arrival = "I've reached the collection area. I'm checking the objects."
        if self.wait_for_speech:
            self.pending_stage_speech = arrival
            self.stage_speech_since = self.procedure.clock()
        self.say(arrival)
        self.scan_objects = {}
        self.scan_classes = []
        self.scan_evidence = {}
        self.scan_pending = False
        self.scan_requested_classes = set()
        self.scan_frame = self.objects.frame_number if self.objects is not None else None

    def _update_scan(self):
        if self.objects is None or self.vision is None:
            return  # Legacy integration can still provide an annotated overview.
        if not self.scan_objects:
            if self.objects.frame_number <= self.scan_frame:
                return
            frame = self.objects.current_objects()
            if not frame or len(frame) > 10:
                return
            frame = [obj for obj in frame if obj.get("confidence", 1.0) >= 0.5]
            if not frame:
                return
            if any(not isinstance(obj.get("class_name"), str)
                   or not obj["class_name"].strip() for obj in frame):
                return
            self.scan_objects = {
                obj["object_id"]: {"id": obj["object_id"], "name": obj["name"],
                                   "class": obj["class_name"], "track_id": 0}
                for obj in frame
            }
            self.scan_classes = list(dict.fromkeys(obj["class"] for obj in self.scan_objects.values()))
        if self.scan_pending:
            return
        if self.scan_classes:
            query = self.scan_classes.pop(0)
            self.scan_pending = True
            self.scan_expected_count = sum(obj["class"] == query for obj in self.scan_objects.values())
            self.scan_requested_classes.add(query)
            if not self.vision.send_count_object_request(
                    query, on_finished=trial_callback(self, self._scan_count_finished)):
                self.scan_pending = False
                self.procedure.emergency_stop("Object picture capture service is unavailable.")
            return
        covered = set().union(*(ids for ids in self.scan_evidence.values()))
        if not set(self.scan_objects).issubset(covered):
            return  # Evidence is sent asynchronously after CountObject returns.
        if not self.procedure.scan_finished(True, list(self.scan_objects.values())):
            self._finish("failed")
            return
        for identifier, ids in self.scan_evidence.items():
            self.procedure.evidence_saved(identifier, list(ids), annotated=True)
        self._scan_ready(len(self.scan_objects))

    def _scan_count_finished(self, success, count):
        self.scan_pending = False
        if self.cancel_requested:
            self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state == "failed":
            self._finish("failed")
            return
        if self.procedure.state != "scanning":
            return
        if success is not True or type(count) is not int or count != self.scan_expected_count:
            self.procedure.emergency_stop("Object capture failed or the objects left the camera view.")

    def _scan_ready(self, count):
        if self.on_perception is not None:
            self.on_perception(f"Object Recognition: {count} identified objects with saved evidence.")
        if self.auto_transfer:
            self._start_transfer()
        else:
            self.say(f"I've identified {count} objects. I'm waiting for transfer authorization.")

    def evidence_received(self, request):
        """Call only after SubmitEvidence confirmed the JPEG was saved.

        An annotated overview is the explicit end-of-scan signal for this stage.
        Image IDs are opaque strings, not Manipulation's integer object IDs.
        """
        if not self.active or self.procedure.state != "scanning":
            return False
        if (getattr(request, "kind", "") != "object"
                or getattr(request, "annotated", None) is not True):
            return False
        label = getattr(request, "label", "")
        collecting = self.objects is not None and self.vision is not None
        if not collecting and (not isinstance(label, str) or not label.lower().startswith("object recognition")):
            return False
        evidence_id = getattr(request, "evidence_id", "")
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            return False
        names = getattr(request, "names", None)
        classes = getattr(request, "classes", None)
        ids = getattr(request, "ids", None)
        if (not isinstance(names, (list, tuple))
                or not isinstance(classes, (list, tuple))
                or not isinstance(ids, (list, tuple))
                or not 1 <= len(ids) <= 10
                or len(names) != len(classes) or len(names) != len(ids)):
            return False
        detections = []
        for name, class_name, image_id in zip(names, classes, ids):
            if (not isinstance(name, str) or not isinstance(class_name, str)
                    or not isinstance(image_id, str) or not image_id.strip()
                    or (not name.strip() and not class_name.strip())):
                return False
            detections.append({
                "id": image_id.strip(), "name": name.strip(),
                "class": class_name.strip(), "track_id": 0,
            })
        if collecting:
            if evidence_id in self.scan_evidence:
                return False
            for item in detections:
                expected = self.scan_objects.get(item["id"])
                if (expected is None or expected["class"] not in self.scan_requested_classes
                        or item["class"] != expected["class"] or item["name"] != expected["name"]):
                    return False
            self.scan_evidence[evidence_id] = set(ids)
            return True
        # Only a successfully saved frame with consistent labels may close scan.
        if not self.procedure.scan_finished(True, detections):
            self._finish("failed")
            return False
        if not self.procedure.evidence_saved(evidence_id, list(ids), annotated=True):
            self.procedure.emergency_stop("Object evidence could not be linked.")
            self._finish("failed")
            return False
        self._scan_ready(len(detections))
        return True

    def authorize_transfer(self):
        """Authorize a verified scan exactly once, without bypassing class safeguards.

        This is the explicit controlled path when auto_transfer is disabled.
        It never sends a goal before annotated evidence has been accepted.
        """
        if (not self.active or self.cancel_requested or self.auto_transfer
                or self.procedure.state != "ready_to_transfer"
                or not self.allowed_classes or self.manipulation is None
                or self.navigation.is_active() or self.manipulation.is_active()):
            return False
        return self._start_transfer()

    def _start_transfer(self):
        # The Action accepts YOLO class labels, not Vision track IDs or
        # competition-facing product names. Explicitly approve the class list.
        if (self.procedure.state != "ready_to_transfer"
                or self.manipulation is None or not self.allowed_classes):
            self.procedure.emergency_stop("Manipulation classes are not configured.")
            self._finish("failed")
            return False
        selected = []
        for item in self.procedure.objects.values():
            class_name = item["class"].strip().casefold()
            if class_name in self.allowed_classes:
                selected.append(class_name)
            if len(selected) == self.procedure.max_deliveries:
                break
        if not selected:
            self.procedure.emergency_stop("No recognized object has an approved class.")
            self._finish("failed")
            return False
        counts = Counter(selected)
        # Only count distinct recognized objects, not all objects in view.
        # The executor must use the same expected count as the Action goal.
        self.procedure.expected_deliveries = len(selected)
        if not self.procedure.transfer_started():
            self._finish("failed")
            return False
        self.selected_classes = selected
        accepted = self.manipulation.send_pick_and_place_many_request(
            target=self.procedure.delivery_target,
            count=len(selected),
            object_names=list(counts.keys()),
            object_counts=list(counts.values()),
            time_limit=self.procedure.remaining_seconds(),
            on_feedback=trial_callback(self, self._transfer_feedback),
            on_finished=trial_callback(self, self._transfer_finished)
        )
        if not accepted:
            self.procedure.emergency_stop("Could not request object transfer.")
            self._finish("failed")
            return False
        return True

    def _transfer_feedback(self, feedback):
        if not self.active or self.procedure.state != "transferring":
            return
        if getattr(feedback, "phase", "") != "pick":
            return
        index = getattr(feedback, "index", 0)
        object_name = getattr(feedback, "object_name", "")
        if (not isinstance(object_name, str)
                or object_name.strip().casefold() not in self.selected_classes):
            return
        if self.procedure.item_announced(index, object_name, phase="pick"):
            self.say(f"I've found the {object_name}.")

    def _transfer_finished(self, outcome, result):
        if not self.active:
            return
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state == "failed":
            self._finish("failed")
            return
        if result is None:
            self.procedure.emergency_stop("No final manipulation result was returned.")
            self._finish("failed")
            return
        # A Manipulation track ID and Vision track ID are not interchangeable.
        # Preserve the real result in action_reporting; use unknown IDs (0)
        # for this procedure until Vision confirms the mapping.
        delivered = getattr(result, "delivered", None)
        names = getattr(result, "delivered_names", None)
        holding = getattr(result, "holding", None)
        if type(delivered) is not int or not isinstance(names, (list, tuple)):
            self.procedure.emergency_stop("Invalid object transfer result.")
            self._finish("failed")
            return
        # A result for another class is not confirmation that one of our
        # selected objects was delivered, even if it appeared in the overview.
        delivered_counts = Counter(
            name.strip().casefold() for name in names if isinstance(name, str)
        )
        if any(delivered_counts[name] > Counter(self.selected_classes)[name]
               for name in delivered_counts):
            self.procedure.emergency_stop("Manipulation delivered an unselected object class.")
            self._finish("failed")
            return
        success = outcome == "succeeded" and getattr(result, "success", None) is True
        valid = self.procedure.transfer_finished(
            success, delivered, names, [0] * len(names), holding,
            error_code=getattr(result, "error_code", "")
        )
        if not valid:
            self._finish("failed")
            return
        self._finish(self.procedure.state if self.procedure.state in (
            "completed", "partial") else "failed")

    def request_cancel(self):
        if not self.active:
            return False
        no_physical_action = bool(self.pending_stage_after) or self.procedure.state not in (
            "approaching", "transferring")
        if not self.procedure.request_cancel():
            return False
        self.cancel_requested = True
        # Scanning has no motion Action, but an outstanding capture service
        # must finish before releasing the procedure's lock.
        if no_physical_action and not self.scan_pending and self.procedure.state == "cancelling":
            self.procedure.cancellation_finished(True)
        if self.procedure.state == "cancelled":
            self._finish("cancelled")
        return True

    def update(self):
        if not self.active:
            return
        self.procedure.update()
        if self.pending_stage_speech and not self.cancel_requested and self.procedure.state != "failed":
            if self.procedure.clock() - self.stage_speech_since < 50.0:
                return
            self.pending_stage_speech = ""
            self.pending_stage_after = None
            self.procedure.emergency_stop("The task announcement was not confirmed. Please restart the task.")
        if self.procedure.state == "scanning" and not self.cancel_requested:
            self._update_scan()
        if self.procedure.state != "failed":
            return
        if self.scan_pending:
            return  # ROS services cannot be cancelled; wait for the outstanding reply.
        if self.navigation.is_active():
            if not self.timeout_cancel_requested:
                self.timeout_cancel_requested = self.navigation.cancel_current()
            return  # Wait for the final Navigation Result.
        if self.manipulation is not None and self.manipulation.is_active():
            if not self.timeout_cancel_requested:
                self.timeout_cancel_requested = self.manipulation.cancel_current()
            return  # Wait for the final Manipulation Result.
        self._finish("failed")

    def _finish(self, status):
        if not self.active:
            return
        self.active = False
        self.pending_stage_speech = ""
        self.pending_stage_after = None
        self.stage_speech_since = None
        if status == "failed":
            self.say(self.procedure.failure_reason or "The object task could not continue.")
        elif status in ("completed", "partial"):
            outcome = "is complete" if status == "completed" else "is incomplete"
            self.say(f"Object Recognition and Manipulation {outcome}. I delivered {self.procedure.delivered} of five objects.")
        self.on_finished(status)
