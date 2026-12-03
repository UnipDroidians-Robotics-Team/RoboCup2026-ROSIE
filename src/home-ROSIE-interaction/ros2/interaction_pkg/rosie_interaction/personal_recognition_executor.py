"""Run Personal Recognition with confirmed actions and spoken stage boundaries.

The Vision persons stream provides depth and track IDs to select the closest
operator during the initial greeting, without confusing tracking and identity IDs.
"""

import re
import math

from .personal_recognition_procedure import PersonalRecognitionProcedure
from .trial_callbacks import trial_callback


INTRODUCTION = "Hi! I'm Rosie. What's your name?"
NAME_RETRY = "Sorry, could you tell me your name again?"
TURN_ANNOUNCEMENT = "The waiting period is over. I'll turn around now."
COUNT_ANNOUNCEMENT = "I'll start counting the people in the crowd now."
IDENTIFY_ANNOUNCEMENT = "I'll start identifying the registered operator now."
REGISTER_RETRY = "I couldn't finish registering you. I'll try again. Please look at me."


def parse_name_answer(text):
    """Accept short natural name replies after ROSIE asks for a name."""
    if not isinstance(text, str):
        return None
    text = text.strip().replace("’", "'")
    text = re.sub(r"^(?:(?:hi|hello|hey)[, ]+)?rosie[, ]*", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"^(?:i'm|i am|my name is|it's|it is)\s+", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"[.!?]+$", "", text).strip()
    letter = r"[^\W\d_]"
    word = rf"{letter}(?:{letter}|['-])*"
    if not re.fullmatch(rf"{word}(?:\s+{word}){{0,2}}", text):
        return None
    if any(word.lower() in {"yes", "no", "stop", "cancel", "follow", "task",
                            "please", "thanks", "thank", "how", "what", "why",
                            "who", "help", "start", "rosie", "hello", "hi", "good", "my",
                            "name", "is", "can", "you", "me", "the", "to", "in",
                            "operator", "anonymous", "unknown", "skip"}
           for word in text.split()):
        return None
    return text


def name_was_declined(text):
    """Explicit opt-outs must not be parsed as a person's name."""
    if not isinstance(text, str):
        return False
    answer = text.strip().casefold().replace("’", "'").rstrip(".!? ")
    return answer in {
        "skip", "skip name", "skip my name", "no name", "anonymous",
        "i'd rather not say", "i would rather not say",
        "i prefer not to say", "prefer not to say",
        "i don't want to say my name", "i don't want to share my name",
    }


class PersonalRecognitionExecutor:

    def __init__(self, vision, say, on_finished, clock=None,
                 on_listening_changed=None, intro_delay_seconds=2.0, persons=None,
                 on_perception=None, turn=None, approach=None, approach_distance=1.0):
        self.turn = turn
        self.approach = approach
        self.approach_distance = approach_distance
        self.vision = vision
        self.persons = persons
        self.on_perception = on_perception
        self.say = say
        self.on_finished = on_finished
        self.procedure = PersonalRecognitionProcedure(clock=clock)
        self.on_listening_changed = on_listening_changed
        self.intro_delay_seconds = intro_delay_seconds
        self.active = False
        self.registration_requested = False
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self.wait_announced = False
        self.presence_pending = False
        self.next_presence_check = None
        self.introduction_issued = False
        self.awaiting_name = False
        self.name_listening_since = None
        self.name_retries = 0
        self.registration_label = ""
        self.recognition_announcement = ""
        self.pending_announcement = ""
        self.registration_attempt = 0
        self.post_turn_frame = None
        self.count_pending = False
        self.selected_track_id = None
        self.pending_evidence = {}
        self._trial_generation = 0
        self.start_notice = ""
        self.start_notice_requested_at = None

    def _listen(self, enabled):
        if self.on_listening_changed is not None:
            self.on_listening_changed(enabled)

    def start(self, *, start_notice=""):
        if self.active:
            return False
        if self.procedure.state in ("completed", "failed", "cancelled"):
            self.procedure.reset()
        if not self.procedure.start(""):
            return False
        self.active = True
        self._trial_generation += 1
        self.registration_requested = False
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self.wait_announced = False
        self.presence_pending = False
        self.start_notice = start_notice
        self.start_notice_requested_at = self.procedure.clock() if start_notice else None
        self.next_presence_check = (None if start_notice else
                                    self.procedure.clock() + self.intro_delay_seconds)
        self.introduction_issued = False
        self.awaiting_name = False
        self.name_listening_since = None
        self.name_retries = 0
        self.registration_label = ""
        self.recognition_announcement = ""
        self.pending_announcement = ""
        self.registration_attempt = 0
        self.post_turn_frame = None
        self.count_pending = False
        self.selected_track_id = None
        self.pending_evidence = {}
        self._listen(False)
        return True

    def _presence_checked(self, success, count):
        self.presence_pending = False
        if not self.active:
            return
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state != "registering":
            return
        # CountPeople cannot tell which of multiple people is nearest.
        if success is True and isinstance(count, int) and not isinstance(count, bool) and count == 1:
            self.introduction_issued = True
            self.say(INTRODUCTION)
        else:
            # Nothing visible yet. Do not claim the nearest person was selected.
            self.next_presence_check = self.procedure.clock() + 2.0

    def operator_arrived(self, name):
        parsed = parse_name_answer(name)
        if parsed is None or name_was_declined(name):
            return False
        return self._begin_registration(parsed)

    def decline_name(self):
        """A real name is required before visual registration can begin."""
        return self.name_not_understood()

    def name_not_understood(self):
        if not self.active or not self.awaiting_name or self.cancel_requested:
            return False
        self.name_retries += 1
        self.name_listening_since = None
        self.awaiting_name = False
        self._listen(False)
        self.say(NAME_RETRY)
        return True

    def _begin_registration(self, name):
        if (not self.active or self.cancel_requested or self.registration_requested
                or not self.awaiting_name or self.procedure.state != "registering"):
            return False
        self.awaiting_name = False
        self.name_listening_since = None
        self._listen(False)
        self.procedure.operator_name = name
        self.registration_label = name
        return self._send_registration()

    def _send_registration(self):
        if (not self.active or self.cancel_requested or self.registration_requested
                or self.procedure.update() != "registering" or not self.registration_label):
            return False
        self.registration_requested = True
        self.registration_attempt += 1
        attempt = self.registration_attempt

        def finished(success, person_id):
            # Terminal callbacks from an older attempt cannot confirm this one.
            if attempt == self.registration_attempt and self.registration_requested:
                self._registration_finished(success, person_id)

        register_options = {"on_finished": trial_callback(self, finished)}
        if self.selected_track_id is not None:
            register_options["track_id"] = self.selected_track_id
        if not self.vision.send_register_request(self.registration_label, **register_options):
            finished(False, -1)
            return False
        return True

    def _registration_finished(self, success, person_id):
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
        self.registration_requested = False
        if self.procedure.update() != "registering":
            self.update()
            return
        if success is not True:
            self.pending_announcement = REGISTER_RETRY
            self.say(REGISTER_RETRY)
            return
        if not self.procedure.registration_finished(True, person_id):
            return
        # VisionRequester says "I've finished memorizing you, <name>!" on Action Result.

    def speech_finished(self, text):
        if not self.active or self.cancel_requested:
            return False
        if self.procedure.update() == "failed":
            self.update()
            return False
        if self.start_notice:
            if text != self.start_notice:
                return False
            self.start_notice = ""
            self.start_notice_requested_at = None
            self.next_presence_check = self.procedure.clock()
            return True
        if self.pending_announcement and text == self.pending_announcement:
            self.pending_announcement = ""
            if self.procedure.state == "registering" and text == REGISTER_RETRY:
                return self._send_registration()
            if self.procedure.state == "ready_to_turn" and text == TURN_ANNOUNCEMENT:
                if self.turn is not None and self.procedure.turn_started():
                    if self.turn.send_request(
                            angle_radians=math.pi, time_allowance_seconds=30,
                            on_finished=trial_callback(self, self.turn_finished)):
                        return True
                    self.procedure.turn_finished(False)
                    self._finish("failed")
                return False
            if self.procedure.state == "ready_to_count" and text == COUNT_ANNOUNCEMENT:
                if self.procedure.count_started():
                    self.count_pending = True
                    if self.vision.send_count_people_request(
                            on_finished=trial_callback(self, self._count_finished)):
                        return True
                    self.count_pending = False
                    self.procedure._fail("CountPeople service was unavailable.")
                    self._finish("failed")
                return False
            if self.procedure.state == "ready_to_identify":
                # Ignore observations captured before the identification announcement.
                self.post_turn_frame = self.persons.frame_number
                return self.procedure.identification_started()
        if (self.procedure.state == "announcing_recognition"
                and self.recognition_announcement and text == self.recognition_announcement):
            self.recognition_announcement = ""
            if not self.procedure.recognition_announcement_finished():
                self.update()
                return False
            return self._start_operator_approach()
        if (self.procedure.state == "registering" and self.introduction_issued
                and not self.registration_label and not self.awaiting_name
                and text in (INTRODUCTION, NAME_RETRY)):
            self.awaiting_name = True
            self.name_listening_since = self.procedure.clock()
            self._listen(True)
            return True
        if (self.procedure.state != "announcing_registration"
                or text != f"I've finished memorizing you, {self.registration_label or self.procedure.operator_name}!"):
            return False
        if not self.procedure.registration_announcement_finished():
            return False
        self.say("Please join the crowd. I'll wait for one minute.")
        return True

    def turn_started(self):
        """Called only when the confirmed Navigation turn Action begins."""
        if not self.active or self.cancel_requested:
            return False
        return self.procedure.turn_started()

    def turn_finished(self, success):
        """Use the terminal Nav2 Spin result; feedback never confirms turning."""
        if not self.active:
            return False
        if self.cancel_requested and self.procedure.state == "cancelling":
            self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return False
        if self.procedure.state == "failed":
            self._finish("failed")
            return False
        if self.cancel_requested or self.procedure.state != "turning":
            return False
        if not self.procedure.turn_finished(success is True):
            self._finish("failed")
            return False
        if self.persons is None:
            self.procedure._fail("Vision person stream is unavailable for reidentification.")
            self._finish("failed")
            return False
        self.pending_announcement = COUNT_ANNOUNCEMENT
        self.say(COUNT_ANNOUNCEMENT)
        return True

    def _start_operator_approach(self):
        if not self.procedure.approach_started():
            self.update()
            return False
        # The registered face label selects the operator, never a nearby bystander.
        # RegisterPerson's person_id is not an ApproachPerson track_id.
        name = self.registration_label or self.procedure.operator_name
        remaining = self.procedure.timeout_seconds - (
            self.procedure.clock() - self.procedure.started_at)
        if (not name or self.approach is None
                or not self.approach.send_request(
                    name=name, track_id=-1, distance=self.approach_distance,
                    timeout_seconds=min(120.0, remaining),
                    on_finished=trial_callback(self, self._operator_approach_finished))):
            self.procedure.approach_finished(False)
            self._finish("failed")
            return False
        return True

    def _operator_approach_finished(self, success):
        if not self.active:
            return
        if self.cancel_requested:
            self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state == "failed":
            self._finish("failed")
            return
        if not self.procedure.approach_finished(success is True):
            self._finish("failed")
            return
        if self.procedure.state == "completed":
            self._finish("completed")
        else:
            self._check_pending_evidence()

    def _count_finished(self, success, count):
        self.count_pending = False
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
        if not self.procedure.count_finished(success is True, count):
            self._finish("failed")
            return
        if self.on_perception is not None:
            self.on_perception(f"Personal Recognition crowd count: {count}")
        count_text = ("I can see one person in the crowd." if count == 1
                      else f"I can see {count} people in the crowd.")
        self.pending_announcement = f"{count_text} {IDENTIFY_ANNOUNCEMENT}"
        self.say(self.pending_announcement)
        # The procedure waits for real annotated images; already received
        # evidence may now be checked against the confirmed crowd count.
        self._check_pending_evidence()

    def evidence_received(self, request):
        """Account for an annotated JPEG only after it was persisted by ROS 2.

        Vision can send one crowd picture containing every person (including the
        operator), or separate pictures. A descriptive evidence label starting
        with ``Personal Recognition`` distinguishes this trial from unrelated
        background camera observations. No image is invented or inferred from
        the JSON persons topic.
        """
        if (not self.active or self.cancel_requested
                or self.procedure.state not in (
                    "ready_to_count", "counting", "ready_to_identify", "identifying",
                    "announcing_recognition",
                    "ready_to_approach", "approaching_operator", "awaiting_evidence")
                or getattr(request, "kind", None) != "person"
                or getattr(request, "annotated", None) is not True):
            return False
        label = getattr(request, "label", None)
        evidence_id = getattr(request, "evidence_id", None)
        names = getattr(request, "names", None)
        classes = getattr(request, "classes", None)
        ids = getattr(request, "ids", None)
        if (not isinstance(label, str)
                or not label.strip().casefold().startswith("personal recognition")
                or not isinstance(evidence_id, str) or not evidence_id
                or not all(isinstance(items, (list, tuple)) for items in
                           (names, classes, ids))
                or not len(names) == len(classes) == len(ids)
                or len(names) > 30
                or not all(isinstance(item, str) for items in
                           (names, classes, ids) for item in items)):
            return False
        # Crowd scoring requires one independently labelled bounding box per
        # person. Repeated or blank IDs cannot prove a distinct head count.
        clean_ids = tuple(identifier.strip() for identifier in ids)
        if any(not identifier for identifier in clean_ids) or len(set(clean_ids)) != len(clean_ids):
            return False
        if evidence_id in self.pending_evidence:
            return False
        if len(self.pending_evidence) >= 30:
            return False
        self.pending_evidence[evidence_id] = (tuple(names), tuple(classes), clean_ids)
        self._check_pending_evidence()
        return True

    def _check_pending_evidence(self):
        """Mark only evidence demonstrably covering the required detections."""
        if not self.active or self.procedure.state not in (
                "ready_to_count", "counting", "ready_to_identify", "identifying",
                "announcing_recognition",
                "ready_to_approach", "approaching_operator", "awaiting_evidence"):
            return
        expected_name = (self.procedure.operator_name or self.registration_label).strip().casefold()
        crowd_count = self.procedure.crowd_count
        for names, classes, identifiers in self.pending_evidence.values():
            is_person = [category.strip().casefold() == "person"
                         for category in classes]
            has_operator = bool(expected_name) and any(
                person_class and name.strip().casefold() == expected_name
                for name, person_class in zip(names, is_person)
            )
            if has_operator and not self.procedure.person_evidence:
                self.procedure.evidence_saved("operator")
                if self.on_perception is not None:
                    self.on_perception("Personal Recognition: annotated operator image saved")
            has_crowd = (type(crowd_count) is int and crowd_count > 0
                         and len(names) == crowd_count
                         and len(set(identifiers)) == crowd_count
                         and all(is_person))
            if has_crowd and not self.procedure.crowd_evidence:
                self.procedure.evidence_saved("crowd")
                if self.on_perception is not None:
                    self.on_perception("Personal Recognition: annotated crowd image saved")
            if self.procedure.state == "completed":
                self._finish("completed")
                return

    def update(self):
        if not self.active:
            return
        state = self.procedure.update()
        if self.start_notice and state == "registering" and not self.cancel_requested:
            if self.procedure.clock() - self.start_notice_requested_at < 50.0:
                return
            self.start_notice = ""
            self.start_notice_requested_at = None
            self.procedure._fail("The starting announcement was not confirmed. Please restart the task.")
            state = self.procedure.state
        if (state == "registering" and not self.cancel_requested):
            now = self.procedure.clock()
            if (not self.introduction_issued and not self.presence_pending
                    and self.next_presence_check is not None
                    and now >= self.next_presence_check):
                # Prefer the fresh Vision stream and an unambiguous closest
                # person; never select a track from missing/invalid depth data.
                visible = self.persons.visible_count() if self.persons is not None else None
                if visible is not None:
                    if visible == 1:
                        person = self.persons.persons[0]
                        track_id = person.get("track_id")
                        self.selected_track_id = (track_id if isinstance(track_id, int)
                                                  and not isinstance(track_id, bool)
                                                  and track_id > 0 else None)
                        self.introduction_issued = True
                        self.say(INTRODUCTION)
                    elif visible > 1:
                        closest = self.persons.nearest_visible()
                        if closest is not None:
                            self.selected_track_id = (closest.get("track_id")
                                                      if type(closest.get("track_id")) is int
                                                      and closest["track_id"] > 0 else None)
                            self.introduction_issued = True
                            self.say(INTRODUCTION)
                        else:
                            self.next_presence_check = now + 2.0
                    else:
                        self.next_presence_check = now + 2.0
                else:
                    # Backward-compatible fallback while Vision has no stream.
                    self.presence_pending = True
                    if not self.vision.send_count_people_request(on_finished=trial_callback(self, self._presence_checked)):
                        self.presence_pending = False
                        self.next_presence_check = now + 2.0
            if (self.awaiting_name and self.name_listening_since is not None
                    and now - self.name_listening_since >= 15.0):
                # Keep asking; never invent a name or register an anonymous operator.
                self.decline_name()
        elif state == "identifying":
            matched = (self.persons.find_registered(
                self.procedure.operator_name,
                after_frame=self.post_turn_frame
            ) if self.persons is not None else None)
            if matched is not None and self.procedure.identification_finished(
                    True, matched["name"]):
                if self.on_perception is not None:
                    self.on_perception(
                        f"Personal Recognition confirmed operator: {self.procedure.operator_name}"
                    )
                self.recognition_announcement = (
                    f"I found {self.procedure.operator_name} in the crowd. "
                    "I'll approach the registered operator now.")
                self.say(self.recognition_announcement)
        elif state == "ready_to_turn" and not self.wait_announced:
            self.wait_announced = True
            if self.turn is None:
                self.say("The waiting period is over. I'm awaiting the turn interface.")
            else:
                self.pending_announcement = TURN_ANNOUNCEMENT
                self.say(TURN_ANNOUNCEMENT)
        elif state == "failed":
            if self.approach is not None and self.approach.is_active():
                if not self.timeout_cancel_requested:
                    self.timeout_cancel_requested = self.approach.cancel_current()
                return
            if self.turn is not None and self.turn.is_active():
                if not self.timeout_cancel_requested:
                    self.timeout_cancel_requested = self.turn.cancel_current()
                return
            if self.vision.is_active():
                if not self.timeout_cancel_requested:
                    self.timeout_cancel_requested = self.vision.cancel_current()
                return
            self._finish("failed")

    def request_cancel(self):
        if not self.active or not self.procedure.request_cancel():
            return False
        self.cancel_requested = True
        self.start_notice = ""
        self.start_notice_requested_at = None
        self._listen(False)
        if self.turn is not None and self.turn.is_active():
            self.turn.cancel_current()
        if self.approach is not None and self.approach.is_active():
            self.approach.cancel_current()
        if self.vision.is_active():
            self.vision.cancel_current()
        if not self.vision.is_active() and not (
                self.turn is not None and self.turn.is_active()) and not (
                self.approach is not None and self.approach.is_active()):
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
        return True

    def _finish(self, result):
        if not self.active:
            return
        self.active = False
        self.start_notice = ""
        self.start_notice_requested_at = None
        self.awaiting_name = False
        self.count_pending = False
        self._listen(False)
        if result == "failed":
            self.say(self.procedure.failure_reason or "Personal Recognition could not continue.")
        elif result == "completed":
            self.say("Personal Recognition is complete.")
        self.on_finished(result)
