"""Coordinate Navigation and Follow Me using confirmed ROS 2 results.

The operator defines the end of the guided leg (§6.3); the terminal
FollowPerson result must still confirm stopping before autonomous navigation.
"""

import re

from .navigation_follow_procedure import NavigationFollowProcedure
from .trial_callbacks import trial_callback


def parse_operator_stop(text):
    """Accept the operator stopping Follow Me without matching general cancel."""
    if not isinstance(text, str):
        return False
    text = text.strip().lower().replace("’", "'")
    text = re.sub(r"^(?:(?:hi|hello|hey)[, ]+)?rosie[, ]*", "", text)
    return bool(re.fullmatch(
        r"(?:please\s+)?(?:stop\s+following(?:\s+me)?|don't\s+follow\s+me)[.!?]*",
        text
    ))


def parse_operator_introduction(text):
    """Receive a short operator name; the STT may already strip 'Rosie'."""
    if not isinstance(text, str):
        return None
    text = text.strip().replace("’", "'")
    text = re.sub(r"^(?:(?:hi|hello|hey)[, ]+)?rosie[, ]+", "", text,
                  flags=re.IGNORECASE)
    match = re.fullmatch(
        r"(?:i'm|i am|my name is)\s+([a-z][a-z'-]*(?:\s+[a-z][a-z'-]*){0,2})[.!?]*",
        text, flags=re.IGNORECASE
    )
    return match.group(1).strip() if match else None


class NavigationFollowExecutor:

    def __init__(self, navigation, say, on_finished, clock=None, vision=None, door=None,
                 wait_for_door=False, wait_for_speech=False):
        self.navigation = navigation
        self.door = door
        self.wait_for_door = wait_for_door is True
        self.vision = vision
        self.say = say
        self.on_finished = on_finished
        self.procedure = NavigationFollowProcedure(clock=clock)
        self.active = False
        self.wait_for_speech = wait_for_speech
        self.pending_speech = ""
        self.after_speech = None
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self._trial_generation = 0

    def start(self, waypoint_1, waypoint_2, exit_location, entrance_location="entrance"):
        if self.active:
            return False
        if self.procedure.state in ("failed", "cancelled", "completed"):
            self.procedure.reset()
        if not self.procedure.start(waypoint_1, waypoint_2, exit_location,
                                    wait_for_door=self.wait_for_door, entrance_location=entrance_location):
            return False

        self.active = True
        self._trial_generation += 1
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        if not self.wait_for_door:
            if self.wait_for_speech:
                self._announce("Starting Navigation and Follow Me. I'm entering the arena.", self._start_entrance)
                return True
            return self._start_entrance()
        if self.wait_for_speech:
            self._announce("Starting Navigation and Follow Me. I'm waiting for the entrance door to open.",
                           self._request_door)
            return True
        return self._request_door()

    def _request_door(self):
        if self.door is None or not self.door.send_request(
                timeout_seconds=60.0,
                on_finished=trial_callback(self, self._door_finished)):
            self.procedure.emergency_stop("Door observation is unavailable. I will not enter.")
            self._finish("failed")
            return False
        return self.active

    def _door_finished(self, success):
        if not self.active or self._check_interrupted():
            return
        if success is not True:
            self.procedure.emergency_stop("The entrance door opening was not confirmed.")
            self._finish("failed")
            return
        if self.procedure.door_opened():
            self._start_entrance()

    def _announce(self, text, after=None):
        # A single stage announcement, not a queue of speech or commands.
        if self.wait_for_speech:
            self.pending_speech, self.after_speech = text, after
            self.speech_started = self.procedure.clock()
        self.say(text)
        if not self.wait_for_speech and after is not None:
            after()

    def speech_finished(self, text):
        if not self.active or not self.pending_speech or text != self.pending_speech:
            return False
        after = self.after_speech
        self.pending_speech, self.after_speech = "", None
        self.procedure.update()
        if self._check_interrupted():
            return False
        if after is not None:
            after()
        return True

    def _start_entrance(self):
        if not self.procedure.entrance_started():
            return False
        if not self.navigation.send_request(
                self.procedure.entrance_location, announce=False,
                on_finished=trial_callback(self, self._entrance_finished)):
            self.procedure.entrance_finished(False)
            self._finish("failed")
            return False
        return True

    def _entrance_finished(self, success):
        if not self.active or self._check_interrupted():
            return
        if not self.procedure.entrance_finished(success is True):
            self._finish("failed")
            return
        self._announce("I've entered the arena. I'm going to waypoint one.", self._start_waypoint_1)

    def _start_waypoint_1(self):
        if not self.procedure.waypoint_1_started():
            return False
        if not self.navigation.send_request(
                self.procedure.waypoint_1, announce=False, on_finished=trial_callback(self, self._waypoint_1_finished)):
            self.procedure.waypoint_1_finished(False)
            self._finish("failed")
            return False
        return True

    def _waypoint_1_finished(self, success):
        if not self.active:
            return
        if self._check_interrupted():
            return
        if not self.procedure.waypoint_1_finished(success is True):
            self._finish("failed")
            return
        self._announce("I've reached waypoint one. I'm going to waypoint two.", self._start_waypoint_2)

    def _start_waypoint_2(self):
        if not self.procedure.waypoint_2_started():
            return False
        if not self.navigation.send_request(
                self.procedure.waypoint_2, announce=False, on_finished=trial_callback(self, self._waypoint_2_finished)):
            self.procedure.waypoint_2_finished(False)
            self._finish("failed")
            return False
        return True

    def _waypoint_2_finished(self, success):
        if not self.active:
            return
        if self._check_interrupted():
            return
        if not self.procedure.waypoint_2_finished(success is True):
            self._finish("failed")
            return
        self._announce("I've reached waypoint two. I'm waiting for the operator. Please say 'Rosie, my name is' and your name.")

    def operator_arrived(self, name):
        if (not self.active or self.pending_speech or self.vision is None
                or not isinstance(name, str) or not name.strip()
                or self.procedure.state != "waiting_for_operator"):
            return False
        if not self.procedure.operator_arrived():
            return False
        self.procedure.operator_name = name.strip()
        if self.wait_for_speech:
            self._announce("Please face my camera while I memorize you.", self._start_registration)
            return True
        self.say("Please face my camera while I memorize you.")
        return self._start_registration()

    def _start_registration(self):
        if not self.procedure.registration_started():
            return False
        if not self.vision.send_register_request(
                self.procedure.operator_name, announce=False, on_finished=trial_callback(self, self._registration_finished)):
            self.procedure.registration_finished(False, -1)
            self._finish("failed")
            return False
        return True

    def _registration_finished(self, success, person_id):
        if not self.active or self._check_interrupted():
            return
        if not self.procedure.registration_finished(success is True, person_id):
            self._finish("failed")
            return
        self._start_follow()

    def _start_follow(self):
        if not self.vision.send_follow_request(
                self.procedure.operator_name,
                on_accepted=trial_callback(self, self._following_accepted),
                on_finished=trial_callback(self, self._following_finished),
                on_stopped=trial_callback(self, self._following_stopped)):
            self.procedure.following_request_failed()
            self._finish("failed")
            return False
        return True

    def _following_accepted(self):
        # Goal acceptance is not its final result. During cancellation the
        # accepted Action may still move the robot; keep the lock until Result.
        if (not self.active or self.cancel_requested
                or self.procedure.state == "failed"):
            return
        if self.procedure.following_started():
            self.say("I'm ready to follow you. At the stopping point, say 'Rosie, stop following me'. Please walk at your normal pace.")

    def _following_finished(self, success):
        if not self.active or self._check_interrupted():
            return
        if self.procedure.state == "ready_to_follow":
            self.procedure.following_request_failed()
        elif self.procedure.state == "following":
            # Action completion is not proof of arrival at waypoint three.
            self.procedure.following_finished(False)
        else:
            return
        self._finish("failed")

    def operator_requested_stop(self):
        if not self.active or not self.procedure.operator_requested_stop():
            return False
        # StopFollowing is only a request. FollowPerson.Result confirms stopping.
        if not self.vision.stop_following():
            self.procedure.following_finished(False)
            self.update()  # Preserve the lock if Vision is still moving.
            return False
        return True

    def _following_stopped(self, confirmed):
        if not self.active or self._check_interrupted():
            return
        if not self.procedure.following_finished(confirmed is True):
            self._finish("failed")
            return
        self._announce("Okay, I've stopped following you. I'm returning to waypoint two.",
                       self._start_return)

    def _start_return(self):
        if not self.procedure.return_started():
            return False
        if not self.navigation.send_request(
                self.procedure.waypoint_2, announce=False, on_finished=trial_callback(self, self._return_finished)):
            self.procedure.return_finished(False)
            self._finish("failed")
            return False
        return True

    def _return_finished(self, success):
        if not self.active or self._check_interrupted():
            return
        if not self.procedure.return_finished(success is True):
            self._finish("failed")
            return
        self._announce("I've reached waypoint two again. I'm heading to the exit.", self._start_exit)

    def _start_exit(self):
        if not self.procedure.exit_started():
            return False
        if not self.navigation.send_request(
                self.procedure.exit_location, announce=False, on_finished=trial_callback(self, self._exit_finished)):
            self.procedure.exit_finished(False)
            self._finish("failed")
            return False
        return True

    def _exit_finished(self, success):
        if not self.active or self._check_interrupted():
            return
        if not self.procedure.exit_finished(success is True):
            self._finish("failed")
            return
        self.say("I've reached the exit and left the arena. The Navigation and Follow Me task is complete.")
        self._finish("completed")

    def request_cancel(self):
        if not self.active or not self.procedure.request_cancel():
            return False
        self.cancel_requested = True
        if self.door is not None and self.door.is_active():
            self.procedure.state = "cancelling"
            self.door.cancel_current()
        if self.procedure.state == "cancelled":
            self._finish("cancelled")
        return True

    def update(self):
        if not self.active:
            return
        if self.pending_speech and self.procedure.clock() - self.speech_started >= 50:
            self.procedure.emergency_stop("The task announcement could not be confirmed.")
        self.procedure.update()
        if self.procedure.state != "failed":
            return
        # Do not release the lock while ANY physical Action is still active.
        for requester in (self.navigation, self.vision, self.door):
            if requester is not None and requester.is_active():
                if not self.timeout_cancel_requested:
                    self.timeout_cancel_requested = requester.cancel_current()
                return
        self._finish("failed")

    def _check_interrupted(self):
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return True
        if self.procedure.state == "failed":
            self._finish("failed")
            return True
        return False

    def _finish(self, result):
        if not self.active:
            return
        self.active = False
        self.pending_speech, self.after_speech = "", None
        if result == "failed":
            self.say(self.procedure.failure_reason or "The task could not continue.")
        self.on_finished(result)
