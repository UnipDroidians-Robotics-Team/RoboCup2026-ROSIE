"""Result-driven states for the Personal Recognition competition procedure.

This is the state machine only. ROS 2 requesters will be connected after
Navigation and Vision confirm their turn/reidentification interfaces.
"""

import time

from .vision_persons import name_key


class PersonalRecognitionProcedure:

    def __init__(self, clock=None, wait_seconds=60.0, timeout_seconds=300.0):
        self.clock = clock or time.monotonic
        self.wait_seconds = wait_seconds
        self.timeout_seconds = timeout_seconds
        self.reset()

    def reset(self):
        self.state = "idle"
        self.failure_reason = ""
        self.started_at = None
        self.wait_started_at = None
        self.operator_name = ""
        self.person_id = None
        self.crowd_count = None
        self.person_evidence = False
        self.crowd_evidence = False

    def start(self, operator_name=""):
        if self.state != "idle" or not isinstance(operator_name, str):
            return False

        self.reset()
        self.operator_name = operator_name.strip()
        self.started_at = self.clock()
        self.state = "registering"
        return True

    def registration_finished(self, success, person_id):
        if self.state != "registering":
            return False

        if success is not True or not name_key(self.operator_name):
            self._fail("Registration failed or the operator name is missing.")
            return False

        self.person_id = person_id if type(person_id) is int and person_id >= 0 else None
        # The rulebook starts the 60-second wait after ROSIE says it is done.
        self.state = "announcing_registration"
        return True

    def registration_announcement_finished(self):
        if self.state != "announcing_registration":
            return False

        self.wait_started_at = self.clock()
        self.state = "waiting"
        return True

    def update(self):
        if self.state in ("idle", "completed", "failed", "cancelled"):
            return self.state

        if self.started_at is not None:
            if self.clock() - self.started_at >= self.timeout_seconds:
                self._fail("The Personal Recognition time limit was reached.")
                return self.state

        if self.state == "waiting":
            if self.clock() - self.wait_started_at >= self.wait_seconds:
                self.state = "ready_to_turn"

        return self.state

    def turn_started(self):
        if self.update() != "ready_to_turn":
            return False
        self.state = "turning"
        return True

    def turn_finished(self, success):
        if self.state != "turning":
            return False
        if not success:
            self._fail("The robot could not complete the turn.")
            return False
        self.state = "ready_to_count"
        return True

    def recognition_announcement_finished(self):
        if self.update() != "announcing_recognition":
            return False
        self.state = "ready_to_approach"
        return True

    def approach_started(self):
        if self.update() != "ready_to_approach":
            return False
        self.state = "approaching_operator"
        return True

    def approach_finished(self, success):
        if self.update() != "approaching_operator":
            return False
        if success is not True:
            self._fail("The robot could not approach the registered operator.")
            return False
        self.state = "awaiting_evidence"
        self._finish_if_ready()
        return True

    def identification_started(self):
        if self.update() != "ready_to_identify":
            return False
        self.state = "identifying"
        return True

    def identification_finished(self, success, matched_name):
        if self.state != "identifying":
            return False
        if (success is not True or not name_key(self.operator_name)
                or name_key(matched_name) != name_key(self.operator_name)):
            self._fail("Vision did not confirm the registered operator.")
            return False
        self.state = "announcing_recognition"
        return True

    def count_started(self):
        if self.update() != "ready_to_count":
            return False
        self.state = "counting"
        return True

    def count_finished(self, success, count):
        if self.state != "counting":
            return False
        # CountPeople: 0 is valid, -1 means no usable observation.
        if not success or isinstance(count, bool) or not isinstance(count, int) or count < 0:
            self._fail("No valid crowd count was returned.")
            return False
        self.crowd_count = count
        self.state = "ready_to_identify"
        return True

    def evidence_saved(self, kind):
        if self.state in ("idle", "failed", "cancelled", "completed"):
            return False

        if kind == "operator":
            self.person_evidence = True
        elif kind == "crowd":
            self.crowd_evidence = True
        else:
            return False

        self._finish_if_ready()
        return True

    def request_cancel(self):
        if self.state in ("idle", "completed", "failed", "cancelled", "cancelling"):
            return False
        if self.state in ("registering", "turning", "approaching_operator", "identifying", "counting"):
            self.state = "cancelling"
        else:
            self.state = "cancelled"
        return True

    def cancellation_finished(self, confirmed):
        if self.state != "cancelling":
            return False
        if confirmed:
            self.state = "cancelled"
        else:
            self._fail("Cancellation was not confirmed.")
        return confirmed is True

    def _finish_if_ready(self):
        if (self.state == "awaiting_evidence" and self.person_evidence
                and self.crowd_evidence):
            self.state = "completed"

    def _fail(self, message):
        self.failure_reason = message
        self.state = "failed"
