from rosie_interaction.action_reporting import report_action_result

from rclpy.action import ActionClient
from action_msgs.msg import GoalStatus

try:
    from rosie_map_interfaces.action import NavigateToLocation
except ImportError:
    # ROS 2 interfaces may be installed after Interaction on a new computer.
    # Missing interfaces must not disable speech or unrelated procedures.
    NavigateToLocation = None


class NavigationRequester:

    def __init__(self, node, say=None):
        self.node = node
        self.say = say
        self.announce = True
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.target = None
        self.on_finished = None
        self.result_unconfirmed = False
        self._mode = "custom"
        self._resolved_name = None
        self._resolving = False
        self._generation = 0
        self._nav2_client = None
        self._resolve_client = None
        self._nav2_type = None
        self._resolve_type = None

        self.client = None
        if NavigateToLocation is None:
            self.node.get_logger().warning(
                "NavigateToLocation interface unavailable; navigation disabled"
            )
        else:
            try:
                self.client = ActionClient(
                    node,
                    NavigateToLocation,
                    "/rosie/navigation/navigate_to_location"
                )
            except Exception as exc:
                self.node.get_logger().warning(
                    f"Navigation client unavailable: {exc}"
                )

    def is_active(self):
        return self.pending or self.goal_handle is not None

    def send_request(self, target, on_finished=None, announce=True):
        if not isinstance(target, str) or not target.strip():
            self.node.get_logger().warning("Invalid navigation target")
            return False

        if self.is_active():
            self.node.get_logger().warning("Navigation is already running")
            return False

        self.announce = announce
        if self.client is None:
            self.node.get_logger().warning("Navigation interface unavailable")
            return False
        try:
            ready = self.client.wait_for_server(timeout_sec=2.0)
        except Exception as exc:
            self.node.get_logger().warning(f"Navigation server check failed: {exc}")
            return False
        if not ready:
            # Navigation currently publishes an old String topic, not the
            # NavigateToLocation Action server. Its topic cannot confirm
            # completion or cancellation. Use the same ResolveLocation service
            # and Nav2 Action employed by SemanticNavigator instead.
            return self._send_direct_nav2(target, on_finished)

        target = target.strip()
        try:
            goal = NavigateToLocation.Goal()
            goal.query = target
            goal.timeout_seconds = 0.0
        except Exception as exc:
            self.node.get_logger().error(f"Navigation goal unavailable: {exc}")
            return False

        self.pending = True
        self.target = target
        self.cancel_requested = False
        self.on_finished = on_finished
        self.result_unconfirmed = False
        self._mode = "custom"

        try:
            future = self.client.send_goal_async(
                goal,
                feedback_callback=self.handle_feedback
            )
            future.add_done_callback(self.handle_goal_response)
        except Exception as exc:
            self.node.get_logger().error(f"Navigation request error: {exc}")
            self._finish_request(False)
            return False

        return True

    def _send_direct_nav2(self, target, on_finished):
        """Preserve terminal-result/cancel guarantees without a custom server.

        Never publish /rosie/navigation/request: that legacy topic supplies
        neither acknowledgement nor a cancellable goal handle.
        """
        try:
            from nav2_msgs.action import NavigateToPose
            from rosie_map_interfaces.srv import ResolveLocation
        except ImportError as exc:
            self.node.get_logger().warning(f"Navigation backend unavailable: {exc}")
            return False

        try:
            if self._resolve_client is None:
                self._resolve_client = self.node.create_client(
                    ResolveLocation, "/rosie/world/resolve_location"
                )
            if self._nav2_client is None:
                self._nav2_client = ActionClient(
                    self.node, NavigateToPose, "/navigate_to_pose"
                )
            if not self._resolve_client.wait_for_service(timeout_sec=2.0):
                self.node.get_logger().warning("ResolveLocation service unavailable")
                return False
            if not self._nav2_client.wait_for_server(timeout_sec=2.0):
                self.node.get_logger().warning("Nav2 NavigateToPose unavailable")
                return False
        except Exception as exc:
            self.node.get_logger().error(f"Direct navigation discovery failed: {exc}")
            return False

        self._nav2_type = NavigateToPose
        self._resolve_type = ResolveLocation
        self._mode = "nav2"
        self._resolving = True
        self.pending = True
        self.cancel_requested = False
        self.result_unconfirmed = False
        self.target = target.strip()
        self._resolved_name = None
        self.on_finished = on_finished
        self._generation += 1
        generation = self._generation
        try:
            request = ResolveLocation.Request()
            request.query = self.target
            future = self._resolve_client.call_async(request)
        except Exception as exc:
            self.node.get_logger().error(f"ResolveLocation request failed: {exc}")
            self._finish_request(False)
            return False
        try:
            future.add_done_callback(
                lambda completed: self._handle_resolved_location(completed, generation)
            )
        except Exception as exc:
            self.node.get_logger().error(f"ResolveLocation response monitoring failed: {exc}")
            # A service request alone cannot drive the robot, but a future may
            # already be in flight. Keep the generation guard for stale replies.
            self._generation += 1
            self._finish_request(False)
            return False
        return True

    def _handle_resolved_location(self, future, generation):
        if generation != self._generation or self._mode != "nav2" or not self._resolving:
            return
        try:
            response = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"ResolveLocation failed: {exc}")
            self._say("Sorry, I couldn't find that destination.")
            self._finish_request(False)
            return
        if not response.success:
            self.node.get_logger().warning(
                f"ResolveLocation rejected destination: {response.message}"
            )
            self._say("Sorry, I couldn't find that destination.")
            self._finish_request(False)
            return
        self._resolved_name = response.canonical_name or self.target
        self._resolving = False
        try:
            goal = self._nav2_type.Goal()
            goal.pose = response.pose
            future = self._nav2_client.send_goal_async(
                goal, feedback_callback=self.handle_feedback
            )
        except Exception as exc:
            self.node.get_logger().error(f"Nav2 goal request failed: {exc}")
            self._finish_request(False)
            return
        try:
            future.add_done_callback(self.handle_goal_response)
        except Exception as exc:
            # Goal transmission may have succeeded, and the handle is unknown:
            # never release the lock or claim that the robot stopped.
            self.node.get_logger().error(f"Nav2 goal response monitoring failed: {exc}")
            self._hold_unconfirmed_goal()

    def handle_goal_response(self, future):
        self.pending = False

        try:
            goal_handle = future.result()
        except Exception as exc:
            self.node.get_logger().error(f"Failed to send navigation goal: {exc}")
            self._say("Sorry, I couldn't start navigating.")
            self._finish_request(False)
            return

        if not goal_handle.accepted:
            self.node.get_logger().warning("Navigation goal rejected")
            self._say("Sorry, I couldn't start navigating.")
            self._finish_request(False)
            return

        self.goal_handle = goal_handle
        self.node.get_logger().info("Navigation goal accepted")

        try:
            result_future = goal_handle.get_result_async()
            result_future.add_done_callback(self.handle_result)
        except Exception as exc:
            self.node.get_logger().error(f"Navigation result request error: {exc}")
            self._say("Sorry, I couldn't monitor navigation. Please verify the robot has stopped.")
            self._hold_unconfirmed_goal()
            return

        if self.cancel_requested:
            self._cancel_goal()
        else:
            self._say(f"I'll go to {self._spoken_target(self.target)}.")

    def handle_feedback(self, feedback_msg):
        feedback = feedback_msg.feedback
        state = getattr(feedback, "state", "Nav2")
        distance = getattr(feedback, "distance_remaining", -1.0)
        self.node.get_logger().debug(
            f"Navigation state: {state}, distance: {distance:.2f} m"
        )

    def handle_result(self, future):
        target = self.target
        try:
            response = future.result()
            result = response.result
            report_action_result(
                self.node,
                "NavigateToPose" if self._mode == "nav2" else "NavigateToLocation",
                response,
            )
        except Exception as exc:
            self.node.get_logger().error(f"Navigation result error: {exc}")
            self._say("Sorry, I couldn't confirm the navigation result. Please verify the robot has stopped.")
            self._hold_unconfirmed_goal()
            return

        if self._mode == "nav2":
            success = (response.status == GoalStatus.STATUS_SUCCEEDED
                       and getattr(result, "error_code", 0) == 0)
        else:
            success = response.status == GoalStatus.STATUS_SUCCEEDED and result.success
        if response.status == GoalStatus.STATUS_CANCELED:
            self._say("I've stopped navigating.")
        elif success:
            location = (getattr(result, "canonical_name", None)
                        or self._resolved_name or target)
            self.node.get_logger().info(f"Navigation completed: {location}")
            self._say(f"I've arrived at {self._spoken_target(location)}.")
        else:
            self.node.get_logger().warning(
                f"Navigation failed: {getattr(result, 'message', getattr(result, 'error_msg', 'no detail'))}"
            )
            self._say("Sorry, I couldn't reach the destination.")

        self._finish_request(bool(success))

    def cancel_current(self):
        if not self.is_active():
            return False

        if self.cancel_requested:
            return True

        if self._mode == "nav2" and self._resolving:
            # Only a lookup is underway. There is no physical goal to cancel.
            # Ignore its eventual reply and allow a new request immediately.
            self._generation += 1
            self._finish_request(False)
            return True

        self.cancel_requested = True

        if self.goal_handle is not None:
            return self._cancel_goal()
        return True

    def _cancel_goal(self):
        if self.goal_handle is None:
            return False

        try:
            future = self.goal_handle.cancel_goal_async()
            future.add_done_callback(self.handle_cancel_response)
        except Exception as exc:
            self.node.get_logger().error(f"Navigation cancel error: {exc}")
            self.cancel_requested = False
            return False
        return True

    def handle_cancel_response(self, future):
        try:
            response = future.result()
            if not response.goals_canceling:
                self.node.get_logger().warning("Navigation cancel rejected")
                self.cancel_requested = False
                self._say("Sorry, I couldn't cancel navigation.")
        except Exception as exc:
            self.node.get_logger().error(f"Navigation cancel response error: {exc}")
            self.cancel_requested = False
            self._say("Sorry, I couldn't cancel navigation.")

    def _hold_unconfirmed_goal(self):
        """Accepted Action may still move: preserve the busy lock until a terminal Result.

        Cancellation is only a request, not proof that navigation stopped. If a
        Result cannot be monitored, a new navigation must remain blocked. A
        human must verify the robot is safe before recovering the ROS session.
        """
        self.result_unconfirmed = True
        if self.goal_handle is not None and not self.cancel_requested:
            self.cancel_requested = True
            if not self._cancel_goal():
                self.cancel_requested = False

    def _spoken_target(self, target):
        target = target or "the destination"
        if target.lower().startswith(("the ", "a ", "an ")):
            return target
        return f"the {target}"

    def _say(self, message):
        if self.say is not None and self.announce:
            self.say(message)

    def _finish_request(self, success):
        callback = self.on_finished
        self._clear_state()
        if callback is not None:
            try:
                callback(success)
            except Exception as exc:
                self.node.get_logger().error(f"Navigation result callback error: {exc}")

    def _clear_state(self):
        self.pending = False
        self.goal_handle = None
        self.cancel_requested = False
        self.target = None
        self.on_finished = None
        self.result_unconfirmed = False
        self._resolved_name = None
        self._resolving = False
        self._mode = "custom"
