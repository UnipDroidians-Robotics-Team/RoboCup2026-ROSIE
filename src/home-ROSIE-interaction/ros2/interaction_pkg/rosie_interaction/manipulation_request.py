import math
import os
import time

from rosie_interaction.action_reporting import report_action_result

from rclpy.action import ActionClient
from action_msgs.msg import GoalStatus

try:
    from rosie_manipulation_interfaces.action import PickObject
except ImportError:
    PickObject = None

try:
    from rosie_manipulation_interfaces.action import PlaceObject
except ImportError:
    PlaceObject = None

try:
    from rosie_manipulation_interfaces.action import PickAndPlace
except ImportError:
    PickAndPlace = None

try:
    from rosie_manipulation_interfaces.action import PickAndPlaceMany
except ImportError:
    PickAndPlaceMany = None


class ManipulationRequester:

    def __init__(self, node, say):
        self.node = node
        self.say = say
        self.pick_client = None
        self.pick_pending = False
        self.pick_goal_handle = None
        self.pick_name = None
        self.pick_cancel_requested = False
        self.pick_on_finished = None
        self.pick_on_feedback = None
        self.pick_on_finished = None
        self.pick_on_feedback = None
        self.held_object_name = None

        self.place_client = None
        self.place_pending = False
        self.place_goal_handle = None
        self.place_target = None
        self.place_cancel_requested = False
        self.place_on_finished = None
        self.place_allow_base_motion = True

        self.pick_and_place_client = None
        self.pick_and_place_pending = False
        self.pick_and_place_goal_handle = None
        self.pick_and_place_name = None
        self.pick_and_place_target = None
        self.pick_and_place_cancel_requested = False

        self.many_client = None
        self.many_pending = False
        self.many_goal_handle = None
        self.many_count = 0
        self.many_target = None
        self.many_cancel_requested = False
        self.many_on_finished = None
        self.many_on_feedback = None

        # Detect silence, not total task duration: feedback refreshes the clock.
        # An uncertain ROS 2 Goal MUST remain busy until a terminal Result.
        raw_timeout = os.environ.get("ROSIE_MANIPULATION_SILENCE_TIMEOUT_SECONDS", "180")
        try:
            timeout = float(raw_timeout)
            if not math.isfinite(timeout) or timeout < 0:
                raise ValueError("timeout must be finite and non-negative")
        except ValueError:
            node.get_logger().warning(
                "Invalid ROSIE_MANIPULATION_SILENCE_TIMEOUT_SECONDS; using 180s"
            )
            timeout = 180.0
        self._silence_timeout = timeout
        self._last_progress = {}
        self._uncertain_goals = set()
        # Mocked ROS nodes may not expose timers; production rclpy nodes do.
        create_timer = getattr(node, "create_timer", None)
        self._watchdog_timer = (
            create_timer(1.0, self._check_manipulation_silence)
            if callable(create_timer) and timeout > 0 else None
        )

        if PlaceObject is not None:
            self.place_client = ActionClient(
                node,
                PlaceObject,
                "/rosie/manipulation/place_object"
            )
        else:
            node.get_logger().warning("PlaceObject interface unavailable")

        if PickObject is not None:
            self.pick_client = ActionClient(
                node,
                PickObject,
                "/rosie/manipulation/pick_object"
            )
        else:
            node.get_logger().warning(
                "PickObject interface unavailable; manipulation disabled"
            )

        if PickAndPlace is not None:
            self.pick_and_place_client = ActionClient(
                node,
                PickAndPlace,
                "/rosie/manipulation/pick_and_place"
            )
        else:
            node.get_logger().warning("PickAndPlace interface unavailable")

        if PickAndPlaceMany is not None:
            self.many_client = ActionClient(
                node,
                PickAndPlaceMany,
                "/rosie/manipulation/pick_and_place_many"
            )
        else:
            node.get_logger().warning("PickAndPlaceMany interface unavailable")

    def _note_progress(self, kind):
        # Once a Goal becomes uncertain, later feedback does not release or
        # silently reset its safety latch. Only a terminal Result can do that.
        if kind not in self._uncertain_goals:
            self._last_progress[kind] = time.monotonic()

    def _finish_watch(self, kind):
        self._last_progress.pop(kind, None)
        self._uncertain_goals.discard(kind)

    def _mark_unconfirmed(self, kind, reason):
        if kind in self._uncertain_goals:
            return
        self._uncertain_goals.add(kind)
        self.node.get_logger().error(
            f"{kind}: {reason}; outcome UNKNOWN; manipulation stays locked"
        )
        try:
            self.say(
                "I can't confirm the manipulation state. "
                "I'm attempting to stop it. Please verify before continuing."
            )
        except Exception as exc:
            self.node.get_logger().error(f"Manipulation uncertainty notice error: {exc}")
        # Best effort: cancel request alone is NOT a terminal acknowledgment.
        # Never clear Goal handles or run workflow terminal callbacks here.
        cancel = {
            "PickObject": self.cancel_pick,
            "PlaceObject": self.cancel_place,
            "PickAndPlace": self.cancel_pick_and_place,
            "PickAndPlaceMany": self.cancel_many,
        }[kind]
        if not cancel():
            self.node.get_logger().error(
                f"{kind}: cancel could not be requested; manual verification needed"
            )

    def _check_manipulation_silence(self):
        if self._silence_timeout <= 0:
            return
        now = time.monotonic()
        for kind, last in tuple(self._last_progress.items()):
            if (kind not in self._uncertain_goals
                    and now - last >= self._silence_timeout):
                self._mark_unconfirmed(
                    kind, f"no Goal response, Feedback or Result for "
                          f"{self._silence_timeout:g}s"
                )

    def send_pick_request(self, object_name, on_feedback=None, on_finished=None,
                          allow_base_motion=True, object_id=0):
        # The ROS PickObject Goal uses a numeric ID (0 means select by class).
        # Vision's opaque string object_id is NOT interchangeable with this ID.
        if (self.pick_client is None or not isinstance(object_name, str)
                or type(allow_base_motion) is not bool
                or type(object_id) is not int or not 0 <= object_id <= 2147483647):
            return False
        # Addressed picks are reserved for guarded workflows with a terminal
        # callback and stationary base; not generic user-facing manipulation.
        if object_id and (not callable(on_finished) or allow_base_motion):
            return False

        object_name = object_name.strip()
        if (not object_name or self.pick_pending or self.pick_goal_handle is not None
                or self.place_pending or self.place_goal_handle is not None
                or self.pick_and_place_pending or self.pick_and_place_goal_handle is not None
                or self.many_pending or self.many_goal_handle is not None):
            return False

        if not self.pick_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().warning("PickObject server unavailable")
            return False

        goal = PickObject.Goal()
        goal.object_name = object_name
        goal.object_id = object_id
        goal.allow_base_motion = allow_base_motion

        self.pick_pending = True
        self.pick_cancel_requested = False
        self.pick_name = object_name
        self.pick_on_finished = on_finished
        self.pick_on_feedback = on_feedback

        try:
            self._note_progress("PickObject")
            future = self.pick_client.send_goal_async(
                goal,
                feedback_callback=self.handle_pick_feedback
            )
            future.add_done_callback(self.handle_pick_response)
        except Exception as exc:
            self.node.get_logger().error(f"PickObject request error: {exc}")
            self._clear_pick_state()
            return False

        return True

    def handle_pick_response(self, future):
        self.pick_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"PickObject response error: {exc}")
            # Lost acknowledgment: the server may already have accepted it.
            self.pick_pending = True
            self._mark_unconfirmed("PickObject", "Goal acknowledgment could not be read")
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("PickObject goal rejected")
            if self.pick_on_finished is None:
                self.say("Sorry, I couldn't start picking up the object.")
            self._complete_pick("rejected", None)
            return

        self.pick_goal_handle = goal_handle
        self._note_progress("PickObject")

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_pick_result)
        except Exception as exc:
            self.node.get_logger().error(f"PickObject result setup error: {exc}")
            self._mark_unconfirmed("PickObject", "Result subscription failed")
            return

        if self.pick_cancel_requested:
            self._cancel_pick_goal()
        elif self.pick_on_finished is None:
            self.say(f"I'll pick up the {self.pick_name}.")

    def handle_pick_feedback(self, feedback_msg):
        self._note_progress("PickObject")
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(
            f"PickObject stage: {feedback.stage}, object: {feedback.object_name}"
        )
        if self.pick_on_feedback is not None:
            try:
                self.pick_on_feedback(feedback)
            except Exception as exc:
                self.node.get_logger().error(f"PickObject feedback callback error: {exc}")

    def handle_pick_result(self, future):
        name = self.pick_name

        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "PickObject", response)
        except Exception as exc:
            self.node.get_logger().error(f"PickObject result error: {exc}")
            self._mark_unconfirmed("PickObject", "Result could not be read")
            return

        self.node.get_logger().info(
            f"PickObject finished: {result.error_code} - {result.message}"
        )

        if isinstance(result.holding, str):
            self.held_object_name = result.holding.strip() or None

        if self.pick_on_finished is not None:
            if (response.status == GoalStatus.STATUS_CANCELED
                    or result.error_code == "canceled"):
                outcome = "cancelled"
            elif response.status == GoalStatus.STATUS_SUCCEEDED and result.success is True:
                outcome = "succeeded"
            else:
                outcome = "failed"
            self._complete_pick(outcome, result)
            return

        if response.status == GoalStatus.STATUS_CANCELED or result.error_code == "canceled":
            self.say("I've stopped the pick operation.")
        elif (response.status == GoalStatus.STATUS_SUCCEEDED
                and result.success and isinstance(result.holding, str)
                and result.holding.strip()):
            object_name = result.object_name or name
            self.say(f"I've picked up the {object_name}.")
        elif result.error_code == "already_holding":
            self.say("I'm already holding an object.")
        elif result.error_code == "object_not_found":
            self.say(f"I couldn't find the {name} to pick it up.")
        else:
            self.say(f"Sorry, I couldn't pick up the {name}.")

        self._clear_pick_state()

    def cancel_pick(self):
        if not self.pick_pending and self.pick_goal_handle is None:
            return False

        if self.pick_cancel_requested:
            return True

        self.pick_cancel_requested = True

        if self.pick_goal_handle is not None:
            return self._cancel_pick_goal()

        return True

    def _cancel_pick_goal(self):
        if self.pick_goal_handle is None:
            return False

        try:
            self.pick_goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"PickObject cancel error: {exc}")
            self.pick_cancel_requested = False
            return False

        return True

    def _complete_pick(self, outcome, result):
        callback = self.pick_on_finished
        # Release Action busy flags before running the terminal callback. The
        # callback may immediately check TaskController.is_busy().
        self._clear_pick_state()
        if callback is not None:
            try:
                callback(outcome, result)
            except Exception as exc:
                self.node.get_logger().error(f"PickObject result callback error: {exc}")

    def _clear_pick_state(self):
        self._finish_watch("PickObject")
        self.pick_pending = False
        self.pick_goal_handle = None
        self.pick_name = None
        self.pick_cancel_requested = False

    def send_place_request(self, target="table", on_finished=None,
                           allow_base_motion=True):
        if (self.place_client is None or not isinstance(target, str)
                or type(allow_base_motion) is not bool):
            return False

        target = target.strip() or "table"
        tray_point = target in ("tray_point_1", "tray_point_2", "tray_point_3")
        # A tray target cannot be used through generic voice/intent handlers.
        # Only a guarded procedure with terminal-result handling may send it.
        if target not in ("table", "person") and not tray_point:
            return False
        if tray_point and (not callable(on_finished) or allow_base_motion):
            return False

        if (self.pick_pending or self.pick_goal_handle is not None
                or self.place_pending or self.place_goal_handle is not None
                or self.pick_and_place_pending or self.pick_and_place_goal_handle is not None
                or self.many_pending or self.many_goal_handle is not None):
            return False

        if not self.place_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().warning("PlaceObject server unavailable")
            return False

        goal = PlaceObject.Goal()
        goal.target = target
        goal.allow_base_motion = allow_base_motion

        self.place_pending = True
        self.place_cancel_requested = False
        self.place_target = target
        self.place_on_finished = on_finished
        self.place_allow_base_motion = allow_base_motion

        try:
            self._note_progress("PlaceObject")
            future = self.place_client.send_goal_async(
                goal,
                feedback_callback=self.handle_place_feedback
            )
            future.add_done_callback(self.handle_place_response)
        except Exception as exc:
            self.node.get_logger().error(f"PlaceObject request error: {exc}")
            self._clear_place_state()
            return False

        return True

    def handle_place_response(self, future):
        self.place_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"PlaceObject response error: {exc}")
            self.place_pending = True
            self._mark_unconfirmed("PlaceObject", "Goal acknowledgment could not be read")
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("PlaceObject goal rejected")
            if self.place_on_finished is None:
                self.say("Sorry, I couldn't start placing the object.")
            self._complete_place("rejected", None)
            return

        self.place_goal_handle = goal_handle
        self._note_progress("PlaceObject")

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_place_result)
        except Exception as exc:
            self.node.get_logger().error(f"PlaceObject result setup error: {exc}")
            self._mark_unconfirmed("PlaceObject", "Result subscription failed")
            return

        if self.place_cancel_requested:
            self._cancel_place_goal()
        elif self.place_on_finished is None:
            name = self.held_object_name
            if not isinstance(name, str) or not name or name == "unknown":
                name = "object"

            if self.place_target == "person":
                self.say(f"I'll offer the {name} to you.")
            else:
                self.say(f"I'll place the {name} on the table.")

    def handle_place_feedback(self, feedback_msg):
        self._note_progress("PlaceObject")
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(f"PlaceObject stage: {feedback.stage}")

    def handle_place_result(self, future):
        target = self.place_target

        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "PlaceObject", response)
        except Exception as exc:
            self.node.get_logger().error(f"PlaceObject result error: {exc}")
            self._mark_unconfirmed("PlaceObject", "Result could not be read")
            return

        self.node.get_logger().info(
            f"PlaceObject finished: {result.error_code} - {result.message}"
        )

        if isinstance(result.holding, str):
            self.held_object_name = result.holding.strip() or None

        if self.place_on_finished is not None:
            if (response.status == GoalStatus.STATUS_CANCELED
                    or result.error_code == "canceled"):
                outcome = "cancelled"
            elif response.status == GoalStatus.STATUS_SUCCEEDED and result.success is True:
                outcome = "succeeded"
            else:
                outcome = "failed"
            self._complete_place(outcome, result)
            return

        if (response.status == GoalStatus.STATUS_CANCELED
                or result.error_code == "canceled"):
            self.say("I've stopped the place operation.")
        elif (response.status == GoalStatus.STATUS_SUCCEEDED
                and result.success
                and isinstance(result.holding, str)
                and not result.holding.strip()
                and isinstance(result.object_name, str)
                and result.object_name.strip()):
            name = result.object_name.strip()
            if target == "person":
                self.say(f"I've released the {name} for you.")
            else:
                self.say(f"I've placed the {name} on the table.")
        elif result.error_code == "not_holding":
            self.say("I'm not holding an object.")
        else:
            self.say("Sorry, I couldn't place the object.")

        self._clear_place_state()

    def cancel_place(self):
        if not self.place_pending and self.place_goal_handle is None:
            return False

        if self.place_cancel_requested:
            return True

        self.place_cancel_requested = True

        if self.place_goal_handle is not None:
            return self._cancel_place_goal()

        return True

    def _cancel_place_goal(self):
        if self.place_goal_handle is None:
            return False

        try:
            self.place_goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"PlaceObject cancel error: {exc}")
            self.place_cancel_requested = False
            return False

        return True

    def _complete_place(self, outcome, result):
        callback = self.place_on_finished
        self._clear_place_state()
        if callback is not None:
            try:
                callback(outcome, result)
            except Exception as exc:
                self.node.get_logger().error(f"PlaceObject result callback error: {exc}")

    def _clear_place_state(self):
        self._finish_watch("PlaceObject")
        self.place_on_finished = None
        self.place_allow_base_motion = True
        self.place_pending = False
        self.place_goal_handle = None
        self.place_target = None
        self.place_cancel_requested = False

    def send_pick_and_place_request(self, object_name, target="table"):
        if (self.pick_and_place_client is None
                or not isinstance(object_name, str)
                or not isinstance(target, str)):
            return False

        object_name = object_name.strip()
        target = target.strip() or "table"

        if not object_name or target not in ("table", "person", "same"):
            return False

        if (self.pick_pending or self.pick_goal_handle is not None
                or self.place_pending or self.place_goal_handle is not None
                or self.pick_and_place_pending or self.pick_and_place_goal_handle is not None
                or self.many_pending or self.many_goal_handle is not None):
            return False

        if not self.pick_and_place_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().warning("PickAndPlace server unavailable")
            return False

        goal = PickAndPlace.Goal()
        goal.object_name = object_name
        goal.object_id = 0
        goal.target = target
        goal.allow_base_motion = True

        self.pick_and_place_pending = True
        self.pick_and_place_name = object_name
        self.pick_and_place_target = target
        self.pick_and_place_cancel_requested = False

        try:
            self._note_progress("PickAndPlace")
            future = self.pick_and_place_client.send_goal_async(
                goal,
                feedback_callback=self.handle_pick_and_place_feedback
            )
            future.add_done_callback(self.handle_pick_and_place_response)
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlace request error: {exc}")
            self._clear_pick_and_place_state()
            return False

        return True

    def handle_pick_and_place_response(self, future):
        self.pick_and_place_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlace response error: {exc}")
            self.pick_and_place_pending = True
            self._mark_unconfirmed("PickAndPlace", "Goal acknowledgment could not be read")
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("PickAndPlace goal rejected")
            self.say("Sorry, I couldn't start the pick and place operation.")
            self._clear_pick_and_place_state()
            return

        self.pick_and_place_goal_handle = goal_handle
        self._note_progress("PickAndPlace")

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_pick_and_place_result)
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlace result setup error: {exc}")
            self._mark_unconfirmed("PickAndPlace", "Result subscription failed")
            return

        if self.pick_and_place_cancel_requested:
            self._cancel_pick_and_place_goal()
        else:
            name = self.pick_and_place_name
            target = self.pick_and_place_target
            if target == "person":
                self.say(f"I'll pick up the {name} and offer it to you.")
            elif target == "same":
                self.say(f"I'll lift the {name} and put it back.")
            else:
                self.say(f"I'll pick up the {name} and place it on the table.")

    def handle_pick_and_place_feedback(self, feedback_msg):
        self._note_progress("PickAndPlace")
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(
            f"PickAndPlace phase: {feedback.phase}, stage: {feedback.stage}"
        )

    def handle_pick_and_place_result(self, future):
        name = self.pick_and_place_name
        target = self.pick_and_place_target

        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "PickAndPlace", response)
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlace result error: {exc}")
            self._mark_unconfirmed("PickAndPlace", "Result could not be read")
            return

        self.node.get_logger().info(
            f"PickAndPlace finished: {result.error_code} - {result.message}"
        )

        if isinstance(result.holding, str):
            self.held_object_name = result.holding.strip() or None

        if (response.status == GoalStatus.STATUS_CANCELED
                or result.error_code == "canceled"):
            self.say("I've stopped the pick and place operation.")
        elif (response.status == GoalStatus.STATUS_SUCCEEDED
                and result.success
                and isinstance(result.holding, str)
                and not result.holding.strip()
                and isinstance(result.object_name, str)
                and result.object_name.strip()):
            name = result.object_name.strip()
            if target == "person":
                self.say(f"I've released the {name} for you.")
            elif target == "same":
                self.say(f"I've put the {name} back in its place.")
            else:
                self.say(f"I've placed the {name} on the table.")
        elif result.error_code == "already_holding":
            self.say("I'm already holding an object.")
        elif result.error_code == "object_not_found":
            self.say(f"I couldn't find the {name} to pick it up.")
        elif result.failed_phase == "place":
            self.say("I picked up the object, but couldn't place it.")
        else:
            self.say(f"Sorry, I couldn't pick up and place the {name}.")

        self._clear_pick_and_place_state()

    def cancel_pick_and_place(self):
        if not self.pick_and_place_pending and self.pick_and_place_goal_handle is None:
            return False

        if self.pick_and_place_cancel_requested:
            return True

        self.pick_and_place_cancel_requested = True

        if self.pick_and_place_goal_handle is not None:
            return self._cancel_pick_and_place_goal()

        return True

    def _cancel_pick_and_place_goal(self):
        if self.pick_and_place_goal_handle is None:
            return False

        try:
            self.pick_and_place_goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlace cancel error: {exc}")
            self.pick_and_place_cancel_requested = False
            return False

        return True

    def _clear_pick_and_place_state(self):
        self._finish_watch("PickAndPlace")
        self.pick_and_place_pending = False
        self.pick_and_place_goal_handle = None
        self.pick_and_place_name = None
        self.pick_and_place_target = None
        self.pick_and_place_cancel_requested = False

    def send_pick_and_place_many_request(
            self, object_name="", target="table", count=0,
            side="", level="", time_limit=0.0,
            object_names=None, object_counts=None,
            on_finished=None, on_feedback=None):

        if self.many_client is None:
            return False

        if not isinstance(object_name, str) or not isinstance(target, str):
            return False

        if not isinstance(side, str) or not isinstance(level, str):
            return False

        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            return False

        if (isinstance(time_limit, bool)
                or not isinstance(time_limit, (int, float)) or time_limit < 0):
            return False

        object_name = object_name.strip()
        target = target.strip() or "table"
        side = side.strip()
        level = level.strip()

        if target not in ("table", "shelf", "person"):
            return False

        if side not in ("", "left", "right"):
            return False

        if level not in ("", "bottom", "middle", "top"):
            return False

        if object_names is None:
            names = [object_name] if object_name else []
        else:
            if not isinstance(object_names, (list, tuple)):
                return False
            if not all(isinstance(name, str) and name.strip() for name in object_names):
                return False
            names = [name.strip() for name in object_names]

        if object_counts is None:
            counts = []
        else:
            if not isinstance(object_counts, (list, tuple)):
                return False
            if not all(type(number) is int and number > 0 for number in object_counts):
                return False
            counts = list(object_counts)

        if counts and len(counts) != len(names):
            return False

        # Never launch an unspecified "move everything" request by accident.
        if count == 0 and not names:
            return False

        if (self.pick_pending or self.pick_goal_handle is not None
                or self.place_pending or self.place_goal_handle is not None
                or self.pick_and_place_pending or self.pick_and_place_goal_handle is not None
                or self.many_pending or self.many_goal_handle is not None):
            return False

        if not self.many_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().warning("PickAndPlaceMany server unavailable")
            return False

        goal = PickAndPlaceMany.Goal()
        goal.object_names = names
        goal.object_counts = counts
        goal.count = count
        goal.target = target
        goal.side = side
        goal.level = level
        goal.time_limit = float(time_limit)
        goal.allow_base_motion = True

        self.many_pending = True
        self.many_count = count
        self.many_target = target
        self.many_cancel_requested = False
        self.many_on_finished = on_finished
        self.many_on_feedback = on_feedback

        try:
            self._note_progress("PickAndPlaceMany")
            future = self.many_client.send_goal_async(
                goal,
                feedback_callback=self.handle_many_feedback
            )
            future.add_done_callback(self.handle_many_response)
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlaceMany request error: {exc}")
            self._clear_many_state()
            return False

        return True

    def handle_many_response(self, future):
        self.many_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlaceMany response error: {exc}")
            self.many_pending = True
            self._mark_unconfirmed("PickAndPlaceMany", "Goal acknowledgment could not be read")
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("PickAndPlaceMany goal rejected")
            self.say("Sorry, I couldn't start moving the objects.")
            self._finish_many_callback("rejected", None)
            return

        self.many_goal_handle = goal_handle
        self._note_progress("PickAndPlaceMany")

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_many_result)
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlaceMany result setup error: {exc}")
            self._mark_unconfirmed("PickAndPlaceMany", "Result subscription failed")
            return

        if self.many_cancel_requested:
            self._cancel_many_goal()
        elif self.many_count:
            self.say(f"I'll move {self.many_count} objects to the {self.many_target}.")
        else:
            self.say(f"I'll move the selected objects to the {self.many_target}.")

    def handle_many_feedback(self, feedback_msg):
        self._note_progress("PickAndPlaceMany")
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(
            f"PickAndPlaceMany: {feedback.phase}, item {feedback.index}, "
            f"delivered {feedback.delivered}"
        )
        if self.many_on_feedback is not None:
            try:
                self.many_on_feedback(feedback)
            except Exception as exc:
                self.node.get_logger().warning(f"Many feedback callback error: {exc}")

    def handle_many_result(self, future):
        count = self.many_count
        target = self.many_target

        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "PickAndPlaceMany", response)
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlaceMany result error: {exc}")
            self._mark_unconfirmed("PickAndPlaceMany", "Result could not be read")
            return

        delivered = result.delivered if type(result.delivered) is int else 0
        delivered = max(delivered, 0)
        item_word = "object" if delivered == 1 else "objects"

        self.node.get_logger().info(
            f"PickAndPlaceMany finished: {result.error_code}; "
            f"delivered={delivered}; {result.message}"
        )

        if isinstance(result.holding, str):
            self.held_object_name = result.holding.strip() or None

        # ROS 2 SUCCEEDED means the Action returned; the domain result must
        # also confirm that all requested objects were delivered.
        completed = (
            response.status == GoalStatus.STATUS_SUCCEEDED
            and result.success is True
            and result.error_code == ""
            and isinstance(result.holding, str)
            and not result.holding.strip()
            and delivered > 0
            and (count == 0 or delivered >= count)
        )

        if (response.status == GoalStatus.STATUS_CANCELED
                or result.error_code == "canceled"):
            if delivered:
                self.say(f"I've stopped moving objects. I moved {delivered} {item_word}.")
            else:
                self.say("I've stopped moving the objects.")
        elif isinstance(result.holding, str) and result.holding.strip():
            self.say("I couldn't finish. I'm still holding an object.")
        elif completed:
            self.say(f"I've moved {delivered} {item_word} to the {target}.")
        elif delivered and count and delivered < count:
            self.say(f"I moved {delivered} of the {count} requested objects.")
        elif delivered:
            self.say(f"I moved {delivered} {item_word}, but the task reported an error.")
        else:
            self.say("Sorry, I couldn't move the objects.")

        if (response.status == GoalStatus.STATUS_CANCELED
                or result.error_code == "canceled"):
            outcome = "cancelled"
        else:
            outcome = "succeeded" if completed else "failed"
        self._finish_many_callback(outcome, result)

    def cancel_many(self):
        if not self.many_pending and self.many_goal_handle is None:
            return False

        if self.many_cancel_requested:
            return True

        self.many_cancel_requested = True

        if self.many_goal_handle is not None:
            return self._cancel_many_goal()

        return True

    def _cancel_many_goal(self):
        if self.many_goal_handle is None:
            return False

        try:
            self.many_goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"PickAndPlaceMany cancel error: {exc}")
            self.many_cancel_requested = False
            return False

        return True

    def _finish_many_callback(self, outcome, result):
        callback = self.many_on_finished
        self._clear_many_state()
        if callback is not None:
            try:
                callback(outcome, result)
            except Exception as exc:
                self.node.get_logger().error(f"Many completion callback error: {exc}")

    def _clear_many_state(self):
        self._finish_watch("PickAndPlaceMany")
        self.many_on_finished = None
        self.many_on_feedback = None
        self.many_pending = False
        self.many_goal_handle = None
        self.many_count = 0
        self.many_target = None
        self.many_cancel_requested = False

    def is_active(self):
        return bool(
            self.pick_pending or self.pick_goal_handle is not None
            or self.place_pending or self.place_goal_handle is not None
            or self.pick_and_place_pending or self.pick_and_place_goal_handle is not None
            or self.many_pending or self.many_goal_handle is not None
        )

    def cancel_current(self):
        if self.pick_pending or self.pick_goal_handle is not None:
            return self.cancel_pick()
        if self.place_pending or self.place_goal_handle is not None:
            return self.cancel_place()
        if self.pick_and_place_pending or self.pick_and_place_goal_handle is not None:
            return self.cancel_pick_and_place()
        if self.many_pending or self.many_goal_handle is not None:
            return self.cancel_many()
        return False
