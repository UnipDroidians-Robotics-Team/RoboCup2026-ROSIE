"""Result-driven states for the Navigation and Follow Me competition test.

This module does not move the robot. The ROS 2 coordinator will translate
confirmed Action results and navigation observations into state transitions.
No waypoint is assumed reached because a request was accepted.
"""

import time


class NavigationFollowProcedure:

    def __init__(self, clock=None, timeout_seconds=300.0):
        self.clock = clock or time.monotonic
        self.timeout_seconds = timeout_seconds
        self.reset()

    def reset(self):
        self.state = "idle"
        self.failure_reason = ""
        self.started_at = None
        self.waypoint_1 = ""
        self.waypoint_2 = ""
        self.exit_location = ""
        self.operator_name = ""
        self.person_id = None
        self.entrance_location = ""
        self.entrance_reached = False
        self.stop_location_source = "operator_command"
        self.follow_stopped = False

    def start(self, waypoint_1, waypoint_2, exit_location, operator_name="", wait_for_door=True, entrance_location="entrance"):
        if self.state != "idle":
            return False

        destinations = (waypoint_1, waypoint_2, exit_location, entrance_location)
        if any(not isinstance(name, str) or not name.strip() for name in destinations):
            return False
        if not isinstance(operator_name, str):
            return False

        self.reset()
        self.entrance_location = entrance_location.strip()
        self.waypoint_1 = waypoint_1.strip()
        self.waypoint_2 = waypoint_2.strip()
        self.exit_location = exit_location.strip()
        self.operator_name = operator_name.strip()
        self.started_at = self.clock()
        self.state = "waiting_for_door" if wait_for_door else "ready_for_entrance"
        return True

    def update(self):
        if self.state in ("idle", "completed", "failed", "cancelled"):
            return self.state

        if self.started_at is not None:
            if self.clock() - self.started_at >= self.timeout_seconds:
                self._fail("The Navigation and Follow Me time limit was reached.")

        return self.state

    def door_opened(self):
        return self._advance("waiting_for_door", "ready_for_entrance")

    def entrance_started(self):
        return self._advance("ready_for_entrance", "entering_arena")

    def entrance_finished(self, success):
        accepted = self._action_finished(
            "entering_arena", success, "ready_for_waypoint_1",
            "Navigation to the arena entrance failed.")
        if accepted:
            self.entrance_reached = True
        return accepted

    def waypoint_1_started(self):
        return self._advance("ready_for_waypoint_1", "navigating_waypoint_1")

    def waypoint_1_finished(self, success):
        return self._action_finished(
            "navigating_waypoint_1", success, "ready_for_waypoint_2",
            "Navigation to waypoint 1 failed."
        )

    def waypoint_2_started(self):
        return self._advance("ready_for_waypoint_2", "navigating_waypoint_2")

    def waypoint_2_finished(self, success):
        return self._action_finished(
            "navigating_waypoint_2", success, "waiting_for_operator",
            "Navigation to waypoint 2 failed."
        )

    def operator_arrived(self):
        return self._advance("waiting_for_operator", "ready_to_register")

    def registration_started(self):
        return self._advance("ready_to_register", "registering_operator")

    def registration_finished(self, success, person_id):
        if self.update() != "registering_operator":
            return False

        if success is not True or not self.operator_name.strip():
            self._fail("The operator could not be registered.")
            return False

        self.person_id = person_id if type(person_id) is int and person_id >= 0 else None
        self.state = "ready_to_follow"
        return True

    def following_started(self):
        return self._advance("ready_to_follow", "following")

    def following_request_failed(self):
        if self.update() != "ready_to_follow":
            return False
        self._fail("The robot could not start following the operator.")
        return True

    def operator_requested_stop(self):
        # A spoken stop is not proof that the FollowPerson Action finished.
        return self._advance("following", "stopping_follow")

    def following_finished(self, stopped):
        if self.update() == "following":
            self._fail("Following ended before the operator requested a stop.")
            return False
        if self.state != "stopping_follow":
            return False
        if stopped is not True:
            self._fail("Stopping the following Action was not confirmed.")
            return False

        self.follow_stopped = True
        self.state = "ready_to_return"
        return True

    def return_started(self):
        return self._advance("ready_to_return", "returning_to_waypoint_2")

    def return_finished(self, success):
        return self._action_finished(
            "returning_to_waypoint_2", success, "ready_to_exit",
            "The robot could not return to waypoint 2."
        )

    def exit_started(self):
        return self._advance("ready_to_exit", "leaving_arena")

    def exit_finished(self, success):
        return self._action_finished(
            "leaving_arena", success, "completed",
            "The robot did not confirm leaving the arena."
        )

    def emergency_stop(self, reason="Unsafe condition detected."):
        # State bookkeeping only: physical emergency stopping is external.
        if self.update() in ("idle", "completed", "cancelled", "failed"):
            return False
        self._fail(reason if isinstance(reason, str) and reason.strip()
                   else "Unsafe condition detected.")
        return True

    def request_cancel(self):
        if self.update() in ("idle", "completed", "failed", "cancelled", "cancelling"):
            return False

        active_actions = (
            "entering_arena", "navigating_waypoint_1", "navigating_waypoint_2",
            "registering_operator", "ready_to_follow", "following", "stopping_follow",
            "returning_to_waypoint_2", "leaving_arena"
        )
        self.state = "cancelling" if self.state in active_actions else "cancelled"
        return True

    def cancellation_finished(self, confirmed):
        if self.state != "cancelling":
            return False
        if confirmed is True:
            self.state = "cancelled"
            return True
        self._fail("Cancellation was not confirmed.")
        return False

    def _advance(self, current_state, next_state):
        if self.update() != current_state:
            return False
        self.state = next_state
        return True

    def _action_finished(self, current_state, success, next_state, failure_message):
        if self.update() != current_state:
            return False
        if success is not True:
            self._fail(failure_message)
            return False
        self.state = next_state
        return True

    def _fail(self, reason):
        self.failure_reason = reason
        self.state = "failed"
