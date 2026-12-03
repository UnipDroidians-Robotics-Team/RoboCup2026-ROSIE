from rosie_interaction.action_reporting import report_action_result, report_service_result

from rclpy.action import ActionClient

from action_msgs.msg import GoalStatus

try:
    from rosie_vision_interfaces.action import FollowPerson
    from rosie_vision_interfaces.srv import StopFollowing
except ImportError:
    FollowPerson = None
    StopFollowing = None

try:
    from rosie_vision_interfaces.action import RegisterPerson
except ImportError:
    RegisterPerson = None

try:
    from rosie_vision_interfaces.action import FindObject
except ImportError:
    FindObject = None

try:
    from rosie_vision_interfaces.action import ApproachRaisedHand
except ImportError:
    ApproachRaisedHand = None

try:
    from rosie_vision_interfaces.srv import CountPeople
except ImportError:
    CountPeople = None

try:
    from rosie_vision_interfaces.srv import CountObject
except ImportError:
    CountObject = None


class VisionRequester:

    def __init__(self, node, say):
        self.node = node
        self.say = say

        self.follow_client = None
        self.stop_client = None
        self.register_client = None
        self.find_client = None
        self.approach_client = None
        self.count_people_client = None
        self.count_object_client = None

        if FollowPerson is not None and StopFollowing is not None:
            self.follow_client = ActionClient(
                node,
                FollowPerson,
                "/rosie/vision/follow_person"
            )
            self.stop_client = node.create_client(
                StopFollowing,
                "/rosie/vision/stop_following"
            )
        else:
            node.get_logger().warning(
                "Following interfaces unavailable; following disabled"
            )

        if RegisterPerson is not None:
            self.register_client = ActionClient(
                node,
                RegisterPerson,
                "/rosie/person/register"
            )
        else:
            node.get_logger().warning(
                "RegisterPerson interface unavailable; registration disabled"
            )

        if FindObject is not None:
            self.find_client = ActionClient(
                node,
                FindObject,
                "/rosie/vision/find_object"
            )
        else:
            node.get_logger().warning(
                "FindObject interface unavailable; visual search disabled"
            )

        if ApproachRaisedHand is not None:
            self.approach_client = ActionClient(
                node,
                ApproachRaisedHand,
                "/rosie/vision/approach_raised_hand"
            )
        else:
            node.get_logger().warning("ApproachRaisedHand interface unavailable")

        if CountPeople is not None:
            self.count_people_client = node.create_client(
                CountPeople,
                "/rosie/vision/count_people"
            )
        else:
            node.get_logger().warning("CountPeople interface unavailable")

        if CountObject is not None:
            self.count_object_client = node.create_client(
                CountObject,
                "/rosie/vision/count_object"
            )
        else:
            node.get_logger().warning("CountObject interface unavailable")

        self.count_pending = False
        self.count_operation = None
        self.count_query = None

        self.approach_pending = False
        self.approach_goal_handle = None
        self.approach_cancel_requested = False
        self.approach_person_announced = False
        self.approach_on_feedback = None
        self.approach_on_finished = None

        self.find_pending = False
        self.find_goal_handle = None
        self.find_query = None
        self.find_cancel_requested = False

        self.register_pending = False
        self.register_goal_handle = None
        self.register_name = None
        self.register_cancel_requested = False

        self.goal_handle = None
        self.goal_pending = False
        self.stop_requested = False
        self.stop_announced = False
        self.follow_target_lost_announced = False
        self.follow_on_accepted = None
        self.follow_on_finished = None
        self.follow_on_stopped = None
        self.follow_on_tracking = None
        self.register_on_finished = None
        self.count_people_on_finished = None
        self.follow_preparation = None

    def send_follow_command(self, name):
        """Standalone command: identify/register first. Procedures use their own stages."""
        if self.follow_preparation is None:
            return False
        return self.follow_preparation.start(name)

    def send_follow_request(self, name, on_accepted=None, on_finished=None,
                            on_stopped=None, on_feedback=None, *, track_id=-1,
                            on_tracking=None):
        if self.follow_client is None or not isinstance(name, str):
            return False
        if type(track_id) is not int or track_id < -1:
            return False

        if (self.goal_pending or self.goal_handle is not None
                or self.register_pending or self.register_goal_handle is not None
                or self.find_pending or self.find_goal_handle is not None
                or self.count_pending or self._approach_is_active()):
            self.node.get_logger().warning("A person action is already running")
            return False

        if not self.follow_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().error("FollowPerson server unavailable")
            return False

        goal = FollowPerson.Goal()
        goal.name = name.strip()
        goal.id = track_id if not goal.name else -1
        goal.timeout_seconds = 300.0
        goal.target_loss_timeout = 5.0

        self.goal_pending = True
        self.stop_requested = False
        self.stop_announced = False
        self.follow_target_lost_announced = False
        self.follow_on_accepted = on_accepted
        self.follow_on_finished = on_finished
        self.follow_on_stopped = on_stopped
        self.follow_on_feedback = on_feedback
        self.follow_on_tracking = on_tracking

        try:
            future = self.follow_client.send_goal_async(
                goal,
                feedback_callback=self.handle_follow_feedback
            )
            future.add_done_callback(self.handle_follow_response)
        except Exception as exc:
            self.goal_pending = False
            self.follow_on_accepted = None
            self.follow_on_finished = None
            self.follow_on_stopped = None
            self.follow_on_feedback = None
            self.follow_on_tracking = None
            self.node.get_logger().error(f"FollowPerson request error: {exc}")
            return False

        return True

    def handle_follow_response(self, future):
        self.goal_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"FollowPerson response error: {exc}")
            self.say("Sorry, I couldn't start following you.")
            self._notify_follow_finished(False)
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("FollowPerson goal rejected")
            self.say("Sorry, I couldn't start following you.")
            self._notify_follow_finished(False)
            return

        self.goal_handle = goal_handle
        self.node.get_logger().info("FollowPerson goal accepted")

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_follow_result)
        except Exception as exc:
            self.node.get_logger().error(f"FollowPerson result setup error: {exc}")
            # The goal was accepted; it may still be running. Request a stop,
            # but preserve busy state until a result is actually confirmed.
            self.stop_following()
            return

        callback = self.follow_on_accepted
        if callback is not None:
            try:
                callback()
            except Exception as exc:
                self.node.get_logger().error(f"FollowPerson accepted callback error: {exc}")

        if self.stop_requested:
            self._request_stop()
        elif callback is None:
            self.say("I'll start following you.")

    def handle_follow_feedback(self, feedback_msg):
        feedback = feedback_msg.feedback
        state = str(feedback.state).strip().lower()
        self.node.get_logger().debug(
            f"FollowPerson: {feedback.state}, "
            f"distance: {feedback.distance:.2f} m"
        )

        if self.stop_requested or (self.goal_handle is None and not self.goal_pending):
            return

        tracking_callback = getattr(self, 'follow_on_tracking', None)
        if tracking_callback is not None:
            tracking_callback(str(feedback.state), getattr(feedback, 'selected_id', -1))
        callback = getattr(self, 'follow_on_feedback', None)
        if callback is not None:
            callback(str(feedback.state))

        if state == "target_lost":
            if not self.follow_target_lost_announced:
                self.say("I've lost sight of you. Please come back into view.")
                self.follow_target_lost_announced = True
        elif state in ("following", "tracking", "target_visible", "target_reacquired", "reacquired"):
            # Only an explicit visible/tracked state starts a new loss episode.
            self.follow_target_lost_announced = False

    def handle_follow_result(self, future):
        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "FollowPerson", response)
        except Exception as exc:
            self.node.get_logger().error(f"FollowPerson result error: {exc}")
            self.say("Sorry, I couldn't confirm the following result.")
            if self.follow_on_finished is None:
                self.goal_handle = None  # Preserve legacy standalone behavior.
                self.stop_requested = False
            # For competition: leave the goal marked active until manually
            # verified. An exception is NOT a confirmed cancellation result.
            return

        self.goal_handle = None
        self.follow_target_lost_announced = False
        self.node.get_logger().info(
            f"FollowPerson finished: {result.code} - {result.message}"
        )

        was_stop_requested = self.stop_requested
        status = response.status
        # An Action Result is a terminal result. The stop Service alone is not.
        # Vision's stop service returns ABORTED + STOPPED after Nav2 has
        # stopped. Other aborted results (including stop faults) remain failures.
        succeeded_status = getattr(GoalStatus, "STATUS_SUCCEEDED", 4)
        stop_confirmed = (
            was_stop_requested and (
                status in (GoalStatus.STATUS_CANCELED, succeeded_status)
                or (status == getattr(GoalStatus, "STATUS_ABORTED", 6)
                    and result.code == "STOPPED")
            )
        )

        if stop_confirmed:
            if self.follow_on_stopped is None:
                self._announce_stopped()
        elif status == succeeded_status and result.success:
            self.say("I've finished following you.")
        else:
            self.say("Sorry, I couldn't keep following you.")

        self.stop_requested = False
        self._notify_follow_finished(
            status == succeeded_status and result.success is True,
            stop_requested=was_stop_requested, stop_confirmed=stop_confirmed
        )

    def _notify_follow_finished(self, success, stop_requested=False,
                                stop_confirmed=False):
        finished_callback = self.follow_on_finished
        stopped_callback = self.follow_on_stopped
        self.follow_on_finished = None
        self.follow_on_accepted = None
        self.follow_on_stopped = None
        self.follow_on_feedback = None
        self.follow_on_tracking = None
        callback = (stopped_callback if stop_requested and stopped_callback is not None
                    else finished_callback)
        if callback is not None:
            try:
                callback(stop_confirmed if callback is stopped_callback else success)
            except Exception as exc:
                self.node.get_logger().error(f"FollowPerson final callback error: {exc}")

    def stop_following(self):
        if self.follow_preparation is not None and self.follow_preparation.active:
            return self.follow_preparation.cancel()
        if self.goal_handle is None and not self.goal_pending:
            return False

        if self.stop_requested:
            return True

        self.stop_requested = True

        if self.goal_pending:
            return True

        self._request_stop()
        return True

    def _request_stop(self):
        if self.stop_client is not None and self.stop_client.wait_for_service(timeout_sec=1.0):
            try:
                future = self.stop_client.call_async(StopFollowing.Request())
                future.add_done_callback(self.handle_stop_response)
                return
            except Exception as exc:
                self.node.get_logger().warning(f"StopFollowing service error: {exc}")

        self._cancel_follow_goal()

    def handle_stop_response(self, future):
        try:
            response = future.result()
        except Exception as exc:
            self.node.get_logger().warning(f"StopFollowing response error: {exc}")
            self._cancel_follow_goal()
            return

        if not response.success:
            self._cancel_follow_goal()
        # Service acknowledgement is not an Action Result: do not announce
        # successful stopping until the FollowPerson Action actually ends.

    def _cancel_follow_goal(self):
        if self.goal_handle is None:
            return
        try:
            self.goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"FollowPerson cancel error: {exc}")
            self.stop_requested = False
            self.say("Sorry, I couldn't stop following you.")

    def _announce_stopped(self):
        if not self.stop_announced:
            self.say("Okay, I've stopped following you.")
            self.stop_announced = True

    def send_register_request(self, name, on_finished=None, track_id=-1, announce=True):
        if self.register_client is None or not isinstance(name, str):
            return False

        name = name.strip()
        if not name:
            return False

        # Nonpositive IDs ask Vision to select its nearest eligible person.
        # Positive IDs target the track observed during ROSIE's introduction.
        if isinstance(track_id, bool) or not isinstance(track_id, int):
            return False

        if (self.register_pending or self.register_goal_handle is not None
                or self.goal_pending or self.goal_handle is not None
                or self.find_pending or self.find_goal_handle is not None
                or self.count_pending or self._approach_is_active()):
            self.node.get_logger().warning("A person action is already running")
            return False

        if not self.register_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().error("RegisterPerson server unavailable")
            return False

        goal = RegisterPerson.Goal()
        goal.name = name
        goal.track_id = track_id
        goal.timeout_seconds = 60.0

        self.register_pending = True
        self.register_name = name
        self.register_announce = announce
        self.register_cancel_requested = False
        self.register_on_finished = on_finished

        try:
            future = self.register_client.send_goal_async(
                goal,
                feedback_callback=self.handle_register_feedback
            )
            future.add_done_callback(self.handle_register_response)
        except Exception as exc:
            self.node.get_logger().error(f"RegisterPerson request error: {exc}")
            self._clear_register_state()
            return False

        return True

    def _say_registration(self, text):
        if getattr(self, "register_announce", True):
            self.say(text)

    def handle_register_response(self, future):
        self.register_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"RegisterPerson response error: {exc}")
            self._say_registration("Sorry, I couldn't start your registration.")
            self._notify_register_finished(False, -1)
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("RegisterPerson goal rejected")
            self._say_registration("Sorry, I couldn't start your registration.")
            self._notify_register_finished(False, -1)
            return

        self.register_goal_handle = goal_handle
        self.node.get_logger().info("RegisterPerson goal accepted")
        if not self.register_cancel_requested:
            self._say_registration(f"Nice to meet you, {self.register_name}. I'll register you now.")

        try:
            future = goal_handle.get_result_async()
            future.add_done_callback(self.handle_register_result)
            if self.register_cancel_requested:
                self._cancel_register_goal()
        except Exception as exc:
            self.node.get_logger().error(f"RegisterPerson result request error: {exc}")
            self._say_registration("Sorry, I couldn't complete your registration.")
            # An accepted goal may still be active. Keep the handle until
            # its cancellation/result is confirmed by the server.
            self.cancel_register()

    def handle_register_feedback(self, feedback_msg):
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(
            f"RegisterPerson: {feedback.state}, "
            f"samples: {feedback.samples}/{feedback.required_samples}"
        )

    def handle_register_result(self, future):
        name = self.register_name
        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "RegisterPerson", response)
        except Exception as exc:
            self.node.get_logger().error(f"RegisterPerson result error: {exc}")
            self._say_registration("Sorry, I couldn't confirm your registration.")
            if self.register_on_finished is None:
                self._clear_register_state()  # Preserve standalone behavior.
            # With a procedure callback, hold the lock: no final result known.
            return

        self.node.get_logger().info(
            f"RegisterPerson finished: {result.code} - {result.message}"
        )

        person_id = getattr(result, "person_id", -1)
        success = (response.status == GoalStatus.STATUS_SUCCEEDED
                   and result.success is True)
        if response.status == GoalStatus.STATUS_CANCELED:
            self._say_registration("Registration was cancelled.")
        elif success:
            self._say_registration(f"I've finished memorizing you, {name}!")
        else:
            self._say_registration("Sorry, I couldn't register you.")
        self._notify_register_finished(success, person_id if success else -1)

    def _notify_register_finished(self, success, person_id):
        callback = self.register_on_finished
        self._clear_register_state()
        if callback is not None:
            try:
                callback(success, person_id)
            except Exception as exc:
                self.node.get_logger().error(f"RegisterPerson final callback error: {exc}")

    def _clear_register_state(self):
        self.register_pending = False
        self.register_goal_handle = None
        self.register_name = None
        self.register_cancel_requested = False
        self.register_on_finished = None

    def send_find_object_request(self, query):
        if self.find_client is None or not isinstance(query, str):
            return False

        query = query.strip()
        if not query:
            return False

        if (self.find_pending or self.find_goal_handle is not None
                or self._approach_is_active()
                or self.goal_pending or self.goal_handle is not None
                or self.register_pending or self.register_goal_handle is not None
                or self.count_pending):
            self.node.get_logger().warning("A vision action is already running")
            return False

        if not self.find_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().error("FindObject server unavailable")
            return False

        goal = FindObject.Goal()
        goal.query = query
        goal.min_confidence = 0.5
        goal.timeout_seconds = 5.0

        self.find_pending = True
        self.find_query = query
        self.find_cancel_requested = False

        try:
            future = self.find_client.send_goal_async(
                goal,
                feedback_callback=self.handle_find_feedback
            )
            future.add_done_callback(self.handle_find_response)
        except Exception as exc:
            self.node.get_logger().error(f"FindObject request error: {exc}")
            self._clear_find_state()
            return False

        return True

    def handle_find_response(self, future):
        self.find_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"FindObject response error: {exc}")
            self.say("Sorry, I couldn't start looking for the object.")
            self._clear_find_state()
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("FindObject goal rejected")
            self.say("Sorry, I couldn't start looking for the object.")
            self._clear_find_state()
            return

        self.find_goal_handle = goal_handle
        self.node.get_logger().info("FindObject goal accepted")

        try:
            future = goal_handle.get_result_async()
            future.add_done_callback(self.handle_find_result)
            if self.find_cancel_requested:
                self._cancel_find_goal()
        except Exception as exc:
            self.node.get_logger().error(f"FindObject result request error: {exc}")
            self.say("Sorry, I couldn't finish checking the camera.")
            self._clear_find_state()
            return

        if not self.find_cancel_requested:
            self.say("I'll check the camera for that object.")

    def handle_find_feedback(self, feedback_msg):
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(
            f"FindObject: {feedback.state}, frames: {feedback.frames_checked}"
        )

    def handle_find_result(self, future):
        query = self.find_query
        self._clear_find_state()

        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "FindObject", response)
        except Exception as exc:
            self.node.get_logger().error(f"FindObject result error: {exc}")
            self.say("Sorry, I couldn't confirm the camera result.")
            return

        self.node.get_logger().info(
            f"FindObject finished: {result.code} - {result.message}"
        )

        spoken_object = query
        if not query.lower().startswith(("the ", "a ", "an ")):
            spoken_object = f"the {query}"

        if response.status == GoalStatus.STATUS_CANCELED:
            self.say("The object search was cancelled.")
        elif response.status == GoalStatus.STATUS_SUCCEEDED and result.success and result.found:
            self.say(f"I found {spoken_object}.")
        elif response.status == GoalStatus.STATUS_SUCCEEDED and result.success:
            self.say(f"I couldn't find {spoken_object} in the camera view.")
        else:
            self.say("Sorry, I couldn't complete the object search.")

    def _clear_find_state(self):
        self.find_pending = False
        self.find_goal_handle = None
        self.find_query = None
        self.find_cancel_requested = False

    def _approach_is_active(self):
        return self.approach_pending or self.approach_goal_handle is not None

    def send_approach_request(self, on_feedback=None, on_finished=None):
        # Only started on request; Restaurant may observe the final result.
        if self.approach_client is None or self._vision_is_busy():
            return False

        if not self.approach_client.wait_for_server(timeout_sec=2.0):
            self.node.get_logger().warning("ApproachRaisedHand server unavailable")
            return False

        goal = ApproachRaisedHand.Goal()
        goal.timeout_seconds = 120.0
        goal.target_loss_timeout = 5.0
        goal.distance = 1.0
        goal.tolerance = 0.2

        self.approach_pending = True
        self.approach_cancel_requested = False
        self.approach_person_announced = False
        self.approach_on_feedback = on_feedback
        self.approach_on_finished = on_finished

        try:
            future = self.approach_client.send_goal_async(
                goal,
                feedback_callback=self.handle_approach_feedback
            )
            future.add_done_callback(self.handle_approach_response)
        except Exception as exc:
            self.node.get_logger().error(f"ApproachRaisedHand request error: {exc}")
            self._clear_approach_state()
            return False

        return True

    def handle_approach_response(self, future):
        self.approach_pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"ApproachRaisedHand response error: {exc}")
            if self.approach_on_finished is None:
                self.say("Sorry, I couldn't start looking for someone calling me.")
            self._notify_approach_finished(False, -1)
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("ApproachRaisedHand goal rejected")
            if self.approach_on_finished is None:
                self.say("Sorry, I couldn't start looking for someone calling me.")
            self._notify_approach_finished(False, -1)
            return

        self.approach_goal_handle = goal_handle

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_approach_result)
        except Exception as exc:
            self.node.get_logger().error(f"ApproachRaisedHand result request error: {exc}")
            self.say("Sorry, I couldn't check the approach result.")
            if self.approach_on_finished is not None:
                # Accepted goal may still move the base: do not unlock it.
                self.cancel_approach()
            else:
                self._clear_approach_state()
            return

        if self.approach_cancel_requested:
            self._cancel_approach_goal()
        elif self.approach_on_finished is None:
            self.say("I'll look for someone calling me.")

    def handle_approach_feedback(self, feedback_msg):
        feedback = feedback_msg.feedback
        self.node.get_logger().debug(
            f"ApproachRaisedHand: {feedback.state}, "
            f"person: {feedback.selected_id}, distance: {feedback.distance:.2f} m"
        )

        if (self.approach_on_feedback is not None
                and not self.approach_cancel_requested
                and isinstance(feedback.selected_id, int)
                and feedback.selected_id >= 0):
            self.approach_on_feedback(feedback.selected_id)

        if (self.approach_goal_handle is not None
                and not self.approach_cancel_requested
                and not self.approach_person_announced
                and feedback.selected_id >= 0):
            self.approach_person_announced = True
            self.say("I see someone waving. I'll approach them.")

    def handle_approach_result(self, future):
        try:
            response = future.result()
            result = response.result
            report_action_result(self.node, "ApproachRaisedHand", response)
        except Exception as exc:
            self.node.get_logger().error(f"ApproachRaisedHand result error: {exc}")
            if self.approach_on_finished is not None:
                # No terminal result: keep the operation marked active.
                self.cancel_approach()
            else:
                self._clear_approach_state()
            self.say("Sorry, I couldn't confirm the approach result.")
            return

        self.node.get_logger().info(
            f"ApproachRaisedHand finished: {result.code} - {result.message}"
        )
        succeeded = (response.status == GoalStatus.STATUS_SUCCEEDED
                     and result.success is True and result.selected_id >= 0)
        stopped = (response.status == GoalStatus.STATUS_CANCELED)
        procedure_callback = self.approach_on_finished is not None
        self._notify_approach_finished(succeeded, result.selected_id, stopped)

        if not procedure_callback:
            if stopped:
                self.say("I stopped looking for someone calling me.")
            elif succeeded:
                self.say("Hello! How can I help you?")
            elif result.selected_id < 0:
                self.say("I couldn't find anyone calling me.")
            else:
                self.say("Sorry, I couldn't reach the person calling me.")

    def cancel_approach(self):
        if not self._approach_is_active():
            return False

        if self.approach_cancel_requested:
            return True

        self.approach_cancel_requested = True
        if self.approach_goal_handle is not None:
            self._cancel_approach_goal()
        return True

    def _cancel_approach_goal(self):
        if self.approach_goal_handle is None:
            return
        try:
            future = self.approach_goal_handle.cancel_goal_async()
            future.add_done_callback(self.handle_approach_cancel_response)
        except Exception as exc:
            self.node.get_logger().error(f"ApproachRaisedHand cancel error: {exc}")
            self.approach_cancel_requested = False
            self.say("Sorry, I couldn't cancel the approach.")

    def handle_approach_cancel_response(self, future):
        try:
            response = future.result()
            if not response.goals_canceling:
                self.node.get_logger().warning("ApproachRaisedHand cancel rejected")
                self.approach_cancel_requested = False
                self.say("Sorry, I couldn't cancel the approach.")
        except Exception as exc:
            self.node.get_logger().error(f"ApproachRaisedHand cancel response error: {exc}")
            self.approach_cancel_requested = False
            self.say("Sorry, I couldn't cancel the approach.")

    def _notify_approach_finished(self, success, selected_id, stopped=False):
        callback = self.approach_on_finished
        # A terminal result has arrived. The procedure callback may check
        # TaskController.is_busy() and must see this Action already released.
        self._clear_approach_state()
        if callback is not None:
            try:
                callback(success, selected_id, stopped)
            except Exception as exc:
                self.node.get_logger().error(f"Approach result callback error: {exc}")

    def _clear_approach_state(self):
        self.approach_on_feedback = None
        self.approach_on_finished = None
        self.approach_pending = False
        self.approach_goal_handle = None
        self.approach_cancel_requested = False
        self.approach_person_announced = False

    def send_count_people_request(self, on_finished=None):
        if self.count_people_client is None or self._vision_is_busy():
            return False

        if not self.count_people_client.wait_for_service(timeout_sec=1.0):
            self.node.get_logger().warning("CountPeople service unavailable")
            return False

        self.count_pending = True
        self.count_operation = "count_people"
        self.count_people_on_finished = on_finished

        try:
            future = self.count_people_client.call_async(CountPeople.Request())
            future.add_done_callback(self.handle_count_people_result)
        except Exception as exc:
            self.node.get_logger().error(f"CountPeople request error: {exc}")
            self._clear_count_state()
            return False

        return True

    def handle_count_people_result(self, future):
        callback = self.count_people_on_finished
        self._clear_count_state()

        try:
            result = future.result()
            report_service_result(self.node, "CountPeople", result)
        except Exception as exc:
            self.node.get_logger().error(f"CountPeople response error: {exc}")
            if callback is not None:
                callback(False, -1)
            else:
                self.say("Sorry, I couldn't count the people right now.")
            return

        valid = (result.success is True and isinstance(result.count, int)
                 and not isinstance(result.count, bool) and result.count >= 0)
        if callback is not None:
            callback(valid, result.count if valid else -1)
        elif not valid:
            self.say("Sorry, I couldn't count the people right now.")
        elif result.count == 0:
            self.say("I can't see anyone in the camera view.")
        elif result.count == 1:
            self.say("I can see one person.")
        else:
            self.say(f"I can see {result.count} people.")

    def send_count_object_request(self, query, on_finished=None):
        if self.count_object_client is None or not isinstance(query, str):
            return False

        query = query.strip()
        if not query or self._vision_is_busy():
            return False

        if not self.count_object_client.wait_for_service(timeout_sec=1.0):
            self.node.get_logger().warning("CountObject service unavailable")
            return False

        request = CountObject.Request()
        request.query = query
        request.min_confidence = 0.5

        self.count_pending = True
        self.count_operation = "count_objects"
        self.count_query = query
        self.count_object_on_finished = on_finished

        try:
            future = self.count_object_client.call_async(request)
            future.add_done_callback(self.handle_count_object_result)
        except Exception as exc:
            self.node.get_logger().error(f"CountObject request error: {exc}")
            self._clear_count_state()
            return False

        return True

    def handle_count_object_result(self, future):
        query = self.count_query
        callback = getattr(self, "count_object_on_finished", None)
        self._clear_count_state()

        try:
            result = future.result()
            report_service_result(self.node, "CountObject", result)
        except Exception as exc:
            self.node.get_logger().error(f"CountObject response error: {exc}")
            if callback is not None:
                callback(False, -1)
            else:
                self.say("Sorry, I couldn't count the objects right now.")
            return

        valid = result.success is True and type(result.count) is int and result.count >= 0
        if callback is not None:
            callback(valid, result.count if valid else -1)
        elif not valid:
            self.say("Sorry, I couldn't count the objects right now.")
        elif result.count == 0:
            self.say(f"I can't see any objects matching {query} in the camera view.")
        elif result.count == 1:
            self.say(f"I can see one object matching {query}.")
        else:
            self.say(f"I can see {result.count} objects matching {query}.")

    def _vision_is_busy(self):
        return (
            self.count_pending
            or self._approach_is_active()
            or self.find_pending or self.find_goal_handle is not None
            or self.goal_pending or self.goal_handle is not None
            or self.register_pending or self.register_goal_handle is not None
        )

    def is_active(self):
        return (self._vision_is_busy() or
                (self.follow_preparation is not None and self.follow_preparation.active))

    def cancel_current(self):
        if self.follow_preparation is not None and self.follow_preparation.active:
            return self.follow_preparation.cancel()
        if self._approach_is_active():
            return self.cancel_approach()
        if self.goal_pending or self.goal_handle is not None:
            return self.stop_following()
        if self.register_pending or self.register_goal_handle is not None:
            return self.cancel_register()
        if self.find_pending or self.find_goal_handle is not None:
            return self.cancel_find()
        # A dispatched Service cannot be reliably canceled at the server.
        return False

    def cancel_register(self):
        if not self.register_pending and self.register_goal_handle is None:
            return False
        if self.register_cancel_requested:
            return True
        self.register_cancel_requested = True
        if self.register_goal_handle is not None:
            return self._cancel_register_goal()
        return True

    def _cancel_register_goal(self):
        try:
            self.register_goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"RegisterPerson cancel error: {exc}")
            self.register_cancel_requested = False
            return False
        return True

    def cancel_find(self):
        if not self.find_pending and self.find_goal_handle is None:
            return False
        if self.find_cancel_requested:
            return True
        self.find_cancel_requested = True
        if self.find_goal_handle is not None:
            return self._cancel_find_goal()
        return True

    def _cancel_find_goal(self):
        try:
            self.find_goal_handle.cancel_goal_async()
        except Exception as exc:
            self.node.get_logger().error(f"FindObject cancel error: {exc}")
            self.find_cancel_requested = False
            return False
        return True

    def _clear_count_state(self):
        self.count_people_on_finished = None
        self.count_object_on_finished = None
        self.count_pending = False
        self.count_operation = None
        self.count_query = None
