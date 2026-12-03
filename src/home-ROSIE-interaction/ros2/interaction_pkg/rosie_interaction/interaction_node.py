from pathlib import Path
import uuid
import time
import os
import json
import math
import re

import rclpy

from rclpy.node import Node

from std_msgs.msg import String
from std_srvs.srv import Trigger

from .interaction_pipeline import processar_texto
from .question_response import responder_pergunta
from .verbal_session import VerbalSession
from .inference_worker import InferenceWorker, prepare_command
from .inference_limits import RequestExpired

from .navigation_request import NavigationRequester
from .vision_request import VisionRequester
from .manipulation_request import ManipulationRequester
from .task_control import TaskController
from .reporting import ReportRecorder
from .evidence_receiver import receive_evidence
from .procedure_activation import (
    PROCEDURES, ProcedureActivation, parse_procedure_command, is_procedure_control_attempt,
)
from .personal_recognition_executor import PersonalRecognitionExecutor, parse_name_answer, name_was_declined
from .vision_persons import VisionPersons
from .follow_preparation import FollowPreparation
from .vision_objects import VisionObjects
from .object_manipulation_executor import ObjectManipulationExecutor
from .object_recognition_executor import ObjectRecognitionExecutor
from .restaurant_executor import RestaurantExecutor
from .restaurant_tray_points import RestaurantTrayPointTransfer
from .speech_repeat import SpeechRepeat, is_repeat_request
from .security_inspection_executor import SecurityInspectionExecutor
from .human_executor import HumanExecutor
from .gpsr_service_executor import GPSRServiceExecutor
from .laundry_executor import LaundryExecutor
from .pick_and_place_executor import PickAndPlaceExecutor
from .human_spots import HumanSpots
from .restaurant_bar_location import RestaurantBarLocation, UnavailableBarLocation
from .navigation_follow_executor import (
    NavigationFollowExecutor, parse_operator_introduction, parse_operator_stop
)

try:
    from rosie_evidence_interfaces.srv import SubmitEvidence
except ImportError:
    SubmitEvidence = None

# This greeting is not a procedure acknowledgement or an action result.
_WAKE_GREETING = "Yes, how can I help you?"


class InteractionNode(Node):
    COMMAND_VALIDITY_SECONDS = 30.0
    LOAD_NOTICE_INTERVAL_SECONDS = 15.0

    def enable_async_inference(self):
        """Enable before spinning; completions are dispatched on the ROS thread."""
        if getattr(self, '_inference', None) is not None:
            return
        self._inference = InferenceWorker()
        self._load_notice_not_before = 0.0
        self._load_notice_pending = None
        self._inference_timer = self.create_timer(0.05, self._inference.poll)
        self.get_logger().info('Asynchronous Qwen inference ready (one request, no command queue)')

    def _invalidate_inference(self):
        worker = getattr(self, '_inference', None)
        if worker is not None:
            worker.invalidate()

    def _inference_busy(self):
        if self._inference.pending is not None:
            self.get_logger().info('Command discarded: inference busy; no waiting queue')
            return True
        if self._inference.recovering:
            self.get_logger().info('Command discarded: language server recovery interval')
            return True
        return False

    def enable_speech_input_gate(self):
        from std_msgs.msg import Bool
        self._speech_busy = False
        self._speech_cutoff = 0.0
        self._speech_cutoff_ns = 0
        self._speaking_subscription = self.create_subscription(
            Bool, '/rosie/interaction/speaking', self._speaking_received, 10)

    def _speaking_received(self, msg):
        self._speech_busy = bool(msg.data)
        if not self._speech_busy:
            self._speech_cutoff = time.monotonic()
            self._speech_cutoff_ns = time.time_ns()

    def _speech_input_blocked(self, info=None):
        if getattr(self, '_speech_busy', False):
            return True
        context = getattr(self, '_voice_context', None)
        end = context.get('speech_end') if context else None
        if (type(end) in (int, float)
                and end <= getattr(self, '_speech_cutoff', 0.0)):
            return True
        stamp = getattr(info, 'source_timestamp', 0)
        return 0 < stamp <= getattr(self, '_speech_cutoff_ns', 0)

    def _say_load_notice(self, text):
        """Do not fill the TTS buffers with repeated rejection announcements."""
        now = self._inference.clock()
        pending = self._load_notice_pending
        self.get_logger().debug(text)
        if now < self._load_notice_not_before or (pending is not None and now < pending[1]):
            return
        self._load_notice_not_before = now + self.LOAD_NOTICE_INTERVAL_SECONDS
        # Allow recovery if TTS dies and never publishes speech_finished.
        self._load_notice_pending = (text, now + 45.0)
        self.say(text)

    def _apply_with_voice_context(self, context, callback):
        previous = self._voice_context
        self._voice_context = context
        try:
            callback()
        finally:
            self._voice_context = previous

    def _submit_command(self, text):
        if self.task_controller.is_busy():
            self.get_logger().info('Command discarded: physical action active; no waiting queue')
            return
        if self._inference_busy():
            return
        context = self._voice_context
        now = self._inference.clock()
        origin = context.get('speech_end') if context else None
        if type(origin) not in (int, float) or not math.isfinite(origin) or not 0 <= origin <= now:
            origin = now
        deadline = origin + self.COMMAND_VALIDITY_SECONDS
        if now >= deadline:
            self._say_load_notice('That request expired. Please repeat it.')
            return

        def apply(prepared, error):
            if self.procedures.active is not None:
                return
            def dispatch():
                if isinstance(error, RequestExpired):
                    self.get_logger().warning('Expired request discarded before action dispatch')
                    self._say_load_notice('That request expired. Please repeat it.')
                    return
                if self.task_controller.is_busy():
                    self.get_logger().info('Inference result discarded: physical action active')
                    return
                if error is not None:
                    self.get_logger().warning(f'Inference failed: {type(error).__name__}: {error}')
                if prepared is None or prepared[0] is None:
                    self.say('The language server is unavailable. Please wait fifteen seconds and try again.'
                             if self._inference.recovering else
                             "I couldn't process that request. Please try again.")
                    return
                guide, answer = prepared
                self.record_guide(guide)
                if guide['intent'] == 'question':
                    result = answer or (
                        'The language server is unavailable. Please wait fifteen seconds and try again.'
                        if self._inference.recovering else
                        "I couldn't get an answer. Please try again.")
                else:
                    from .interaction_dispatcher import executar_guide
                    result = executar_guide(
                        guide, self.navigation_requester, self.vision_requester,
                        self.manipulation_requester, self.task_controller)
                if isinstance(result, str) and result.strip():
                    self.say(result)
            self._apply_with_voice_context(context, dispatch)

        self._inference.submit(lambda: prepare_command(text), apply, deadline=deadline)

    def _submit_verbal_question(self, text):
        if self._inference_busy():
            return
        context = self._voice_context
        speech_end = context.get('speech_end') if context else None
        ticket = self.verbal_session.begin(text, speech_end)
        if ticket is None:
            if not self.verbal_session.active:
                self._finish_verbal(self.verbal_session.reason or 'time_limit')
            return
        question = ticket['item']['question']
        deadline = ticket['origin'] + self.verbal_session.QUESTION_SECONDS
        session = self.verbal_session

        def compute():
            remaining = min(7.0, deadline - time.monotonic())
            return (responder_pergunta(question, timeout=remaining, competition=True)
                    if remaining > 0 else None)

        def apply(answer, error):
            if error is not None:
                self.get_logger().warning(f'Inference failed: {type(error).__name__}: {error}')
            item = session.complete(ticket, answer)
            if item is None:
                return
            self._apply_with_voice_context(context, lambda: self._publish_verbal_item(item))

        self._inference.submit(compute, apply)

    def _handle_local_cancel(self, text):
        # Exact, explicit controls only. No fuzzy matching of physical actions.
        if parse_operator_stop(text):
            if self.procedures.active in ('human', 'human_assisted'):
                self.stop_procedure()
                return True
            if self.procedures.active == 'navigation_follow':
                if not self.navigation_follow_executor.operator_requested_stop():
                    self.say("I'm not following an operator right now.")
                return True
            if self.procedures.active is None:
                self._invalidate_inference()
                if not self.vision_requester.stop_following():
                    self.say("I'm not following anyone right now.")
                return True
            return False
        normalized = re.sub(r'\s+', ' ', text.lower().strip()).strip('.!?')
        normalized = re.sub(r'^please ', '', normalized)
        if normalized not in ('stop', 'cancel', 'cancel current task',
                              'cancel the current task', 'stop current task',
                              'stop the current task'):
            return False
        had_pending = self._inference.pending is not None
        self._invalidate_inference()
        if self.procedures.active is not None:
            self.stop_procedure()
        elif self.task_controller.is_busy():
            if not self.task_controller.cancel_current():
                self.say("I can't cancel the current task right now.")
        else:
            self.say('Pending request canceled. No task is running.'
                     if had_pending else 'No task is running.')
        return True

    def __init__(self):
        super().__init__("rosie_interaction")
        self._voice_context = None
        self._pending_voice = {}
        self._pending_exports = {}
        self.timed_speech_publisher = self.create_publisher(
            String, "/rosie/interaction/say_timed", 10)
        self.timing_subscription = self.create_subscription(
            String, "/rosie/interaction/speech_timing", self._speech_timing, 10)

        self.speech_publisher = self.create_publisher(
            String,
            "/rosie/interaction/say",
            10
        )
        self.speech_repeat = SpeechRepeat()
        self.verbal_session = VerbalSession()
        self._verbal_persisted_run = ''
        self._verbal_last_speech = None
        self._verbal_end_pending = None
        self.verbal_active_publisher = self.create_publisher(
            String, "/rosie/interaction/verbal_active", 10
        )
        self.contextual_listening_publisher = self.create_publisher(
            String,
            "/rosie/interaction/expect_response",
            10
        )

        timed_voice = os.environ.get("ROSIE_VOICE_TIMING", "0") == "1"
        self.text_subscription = self.create_subscription(
            String,
            "/rosie/interaction/timed_text" if timed_voice else "/rosie/interaction/text",
            self.handle_timed_text if timed_voice else self.handle_text,
            10
        )
        # Dedicated button input: identifiers only, never arbitrary text/answers.
        # Depth 1 with the default volatile durability avoids retained starts.
        self.start_task_subscription = self.create_subscription(
            String, '/rosie/interaction/start_task', self.handle_start_task, 1)
        self.wake_only_subscription = self.create_subscription(
            String, "/rosie/interaction/wake_only", self._wake_only, 10
        )
        self._wake_greeting_pending_until = 0.0

        self._evidence_run_id = ""
        self._evidence_run_procedure = ""
        self.reporting = None
        try:
            self.reporting = ReportRecorder()
        except Exception as exc:
            self.get_logger().warning(f"Reporting unavailable: {exc}")

        self.transcript_subscription = self.create_subscription(
            String,
            "/rosie/interaction/transcript",
            self.handle_transcript,
            10
        )
        self.speech_finished_subscription = self.create_subscription(
            String,
            "/rosie/interaction/speech_finished",
            self._speech_finished,
            10
        )

        self.navigation_requester = NavigationRequester(self, self.say)
        self.vision_requester = VisionRequester(self, self.say)
        self.manipulation_requester = ManipulationRequester(self, self.say)
        self.object_scan_requester = self.object_approach_requester = None
        self.restaurant_scan_requester = None
        self.spin_requester = None
        self.door_requester = None
        self.person_approach_requester = None
        self.wait_for_entrance_door = False
        if hasattr(self, "declare_parameter"):
            self.declare_parameter("navigation_follow.wait_for_door", False)
            self.wait_for_entrance_door = self.get_parameter("navigation_follow.wait_for_door").value is True
        if hasattr(self, "create_client"):
            try:
                from .person_approach_request import PersonApproachRequester
                self.person_approach_requester = PersonApproachRequester(self, self.say)
            except ImportError as exc:
                self.get_logger().error(f"Vision ApproachPerson interface unavailable: {exc}")
            try:
                from .spin_request import SpinRequester
                self.spin_requester = SpinRequester(self)
                from .restaurant_spin_request import RestaurantSpinRequester
                self.restaurant_scan_requester = RestaurantSpinRequester(self)
                self.object_scan_requester = RestaurantSpinRequester(
                    self, '/rosie/interaction/object_scan', action_label='ObjectSearchSpin')
            except ImportError as exc:
                self.get_logger().error(f"Nav2 Spin interface unavailable: {exc}")
            try:
                from .object_approach_request import ObjectApproachRequester
                self.object_approach_requester = ObjectApproachRequester(self)
            except ImportError as exc:
                self.get_logger().error(f'NavigateToObject interface unavailable: {exc}')
            if self.wait_for_entrance_door:
                try:
                    from .door_request import DoorRequester
                    self.door_requester = DoorRequester(self)
                except ImportError as exc:
                    self.get_logger().error(f"Vision door interface unavailable: {exc}")
        self.task_controller = TaskController(
            self.navigation_requester,
            self.vision_requester,
            self.manipulation_requester,
            spin=self.spin_requester, door=self.door_requester,
            person_approach=self.person_approach_requester,
            object_scan=self.object_scan_requester, object_approach=self.object_approach_requester,
            restaurant_scan=self.restaurant_scan_requester
        )

        self.procedures = ProcedureActivation()
        self.vision_persons = VisionPersons()
        self.follow_preparation = FollowPreparation(
            self.vision_requester, self.vision_persons, self.say,
            on_listening_changed=self._set_contextual_listening)
        self.vision_requester.follow_preparation = self.follow_preparation
        self.vision_persons_subscription = self.create_subscription(
            String, "/rosie/vision/persons", self._vision_persons_received, 10
        )
        self.vision_objects = VisionObjects()
        self.vision_objects_subscription = self.create_subscription(
            String, "/rosie/vision/objects", self._vision_objects_received, 10
        )
        if hasattr(self, "declare_parameter"):
            self.declare_parameter("personal_recognition.approach_distance", 1.0)
        self.personal_recognition_executor = PersonalRecognitionExecutor(
            self.vision_requester, self.say, self._personal_recognition_finished,
            on_listening_changed=self._set_contextual_listening,
            persons=self.vision_persons,
            on_perception=lambda message: self._record_event("perception", message),
            turn=self.spin_requester, approach=self.person_approach_requester,
            approach_distance=(self.get_parameter("personal_recognition.approach_distance").value
                               if hasattr(self, "get_parameter") else 1.0)
        )
        auto_transfer = False
        allowed_classes = []
        if hasattr(self, "declare_parameter"):
            self.declare_parameter("object_manipulation.collection_location", "")
            self.declare_parameter("object_manipulation.delivery_target", "table")
            self.declare_parameter("object_manipulation.auto_transfer", False)
            self.declare_parameter("object_manipulation.allowed_classes", [""])
            auto_transfer = self.get_parameter("object_manipulation.auto_transfer").value
            allowed_classes = self.get_parameter("object_manipulation.allowed_classes").value
        self.object_manipulation_executor = ObjectManipulationExecutor(
            self.navigation_requester, self.say, self._object_manipulation_finished,
            on_perception=lambda message: self._record_event("perception", message),
            manipulation=self.manipulation_requester,
            auto_transfer=auto_transfer,
            allowed_classes=allowed_classes,
            vision=self.vision_requester, objects=self.vision_objects
        )
        # Visual-only search never invents a position from a 2D bounding box.
        from .object_catalog import ObjectCatalog
        from .object_search import ObjectSearch, WorldObjects
        object_catalog = object_search = None
        if hasattr(self, 'create_client'):
            from ament_index_python.packages import get_package_share_directory
            catalog_default = str(Path(get_package_share_directory('rosie_interaction')) /
                                  'config' / 'object_recognition_catalog.yaml')
            self.declare_parameter('object_recognition.catalog_path', catalog_default)
            try:
                object_catalog = ObjectCatalog.load(self.get_parameter('object_recognition.catalog_path').value)
            except Exception as exc:
                self.get_logger().error(f'Object recognition catalogue unavailable: {exc}')
            world = WorldObjects(object_catalog, ros_clock=lambda: self.get_clock().now().nanoseconds / 1e9)
            object_search = ObjectSearch(self.object_scan_requester, self.object_approach_requester, world)
            if object_catalog is not None:
                try:
                    from rosie_map_interfaces.msg import ObjectMap
                    self.world_objects_subscription = self.create_subscription(
                        ObjectMap, '/rosie/world/objects', world.receive, 10)
                except ImportError as exc:
                    self.get_logger().error(f'World object observations unavailable: {exc}')
        self.object_recognition_executor = ObjectRecognitionExecutor(
            self.navigation_requester, self.say, self._object_recognition_finished,
            on_perception=lambda message: self._record_event("perception", message),
            vision=self.vision_requester, objects=self.vision_objects,
            search=object_search, catalog=object_catalog)
        if hasattr(self, "declare_parameter"):
            self.declare_parameter("restaurant.bar_location", "bar")
            self.declare_parameter("restaurant.add_location_service", "/rosie/maps/add_location")
            self.declare_parameter("restaurant.map_frame", "map")
            self.declare_parameter("restaurant.base_frame", "base_link")
            self.declare_parameter("restaurant.table_prefix", "restaurant_table")
            self.declare_parameter("restaurant.menu_items", [""])
            self.declare_parameter("restaurant.auto_pick", False)
            self.declare_parameter("restaurant.pick_class_map", [""])
            self.declare_parameter("restaurant.pick_allow_base_motion", False)
            # Explicit opt-in; verbal agreement is not a physical validation.
            self.declare_parameter("restaurant.tray_execution_enabled", False)
            self.declare_parameter("restaurant.tray_object_id_verified", False)
        # Pure unit-test Nodes without ROS Service clients use the legacy
        # executor path. Production Nodes always require AddLocation.
        bar_registrar = UnavailableBarLocation() if hasattr(self, "create_client") else None
        if hasattr(self, "create_client") and hasattr(self, "get_parameter"):
            try:
                bar_registrar = RestaurantBarLocation.from_node(
                    self,
                    self.get_parameter("restaurant.add_location_service").value,
                    self.get_parameter("restaurant.map_frame").value,
                    self.get_parameter("restaurant.base_frame").value
                )
            except Exception as exc:
                self.get_logger().warning(f"Bar location registration unavailable: {exc}")
        # Delivery picks use numeric manipulation IDs returned during loading.
        # The server's last-position lookup still requires hardware validation.
        tray_execution_enabled = False
        tray_adapter = None
        if hasattr(self, "get_parameter") and hasattr(self, "declare_parameter"):
            try:
                enabled = self.get_parameter("restaurant.tray_execution_enabled").value is True
                id_verified = (self.get_parameter(
                    "restaurant.tray_object_id_verified").value is True)
                tray_execution_enabled = enabled and id_verified
                if tray_execution_enabled:
                    tray_adapter = RestaurantTrayPointTransfer(
                        self.manipulation_requester,
                        self.get_parameter("restaurant.pick_class_map").value,
                        id_protocol_verified=True,
                    )
                    if not tray_adapter.class_map:
                        tray_execution_enabled = False
                        tray_adapter = None
            except Exception:
                tray_execution_enabled = False
                tray_adapter = None
        self.restaurant_executor = RestaurantExecutor(
            self.vision_requester, self.say, self._restaurant_finished,
            on_perception=lambda message: self._record_event("perception", message),
            bar_registrar=bar_registrar,
            table_registrar=bar_registrar,
            table_prefix=(self.get_parameter("restaurant.table_prefix").value
                          if hasattr(self, "get_parameter") else "restaurant_table"),
            menu_items=(self.get_parameter("restaurant.menu_items").value
                        if hasattr(self, "get_parameter") else []),
            on_listening_changed=self._set_contextual_listening,
            navigation=self.navigation_requester,
            manipulation=self.manipulation_requester,
            auto_pick=(self.get_parameter("restaurant.auto_pick").value
                       if hasattr(self, "get_parameter") else False),
            pick_class_map=(self.get_parameter("restaurant.pick_class_map").value
                            if hasattr(self, "get_parameter") else []),
            pick_allow_base_motion=(
                self.get_parameter("restaurant.pick_allow_base_motion").value
                if hasattr(self, "get_parameter") else False),
            search_turn=self.restaurant_scan_requester,
            search_approach=self.person_approach_requester,
            search_enabled=hasattr(self, "create_client"),
            register_customers=True,
            return_to_bar=True,
            evidence_clock=lambda: self.get_clock().now().nanoseconds / 1e9,
            tray_mode=True,
            tray_transfer=tray_adapter,
            tray_loading_enabled=tray_execution_enabled,
            tray_delivery_enabled=tray_execution_enabled,
        )
        self.restaurant_assisted_executor = self.restaurant_executor
        self.navigation_follow_executor = NavigationFollowExecutor(
            self.navigation_requester, self.say, self._navigation_follow_finished,
            vision=self.vision_requester, door=self.door_requester,
            wait_for_door=self.wait_for_entrance_door, wait_for_speech=hasattr(self, "create_client")
        )
        self.inspection_door_requester = None
        if hasattr(self, 'create_client'):
            try:
                from .navigation_door_request import NavigationDoorRequester
                self.inspection_door_requester = NavigationDoorRequester(self)
            except ImportError as exc:
                self.get_logger().warning(f'Navigation door interface unavailable: {exc}')
        self.inspection_active_publisher = self.create_publisher(
            String, '/rosie/interaction/inspection_active', 10)
        self.security_inspection_executor = SecurityInspectionExecutor(
            self.navigation_requester, self.say, self._security_inspection_finished,
            door=self.inspection_door_requester, record=self._record_event)
        self.gpsr_active_publisher = self.create_publisher(String, '/rosie/interaction/gpsr_active', 10)
        self.gpsr_session = GPSRServiceExecutor(
            self.navigation_requester, self.inspection_door_requester,
            self.say, self._gpsr_finished, self._record_event)
        self.laundry_active_publisher = self.create_publisher(String, '/rosie/interaction/laundry_active', 10)
        self.laundry_executor = LaundryExecutor(
            self.navigation_requester, self.inspection_door_requester,
            self.say, self._laundry_finished, self._record_event)
        self.pick_and_place_active_publisher = self.create_publisher(
            String, '/rosie/interaction/pick_and_place_active', 10)
        self.pick_and_place_executor = PickAndPlaceExecutor(
            self.navigation_requester, self.inspection_door_requester,
            self.say, self._pick_and_place_finished, self._record_event)
        self.human_executor = None
        from .doorbell_audio import DoorbellWindow
        self.doorbell_window = DoorbellWindow()
        self.doorbell_window_publisher = self.create_publisher(
            String, '/rosie/interaction/doorbell_window', 1)
        self.doorbell_subscription = self.create_subscription(
            String, '/rosie/interaction/doorbell', self._handle_doorbell, 1)
        self.human_active_publisher = self.create_publisher(String, '/rosie/interaction/human_active', 10)
        if hasattr(self, 'create_client') and hasattr(self, 'declare_parameter'):
            for key, value in {'start_location': 'human', 'living_room': 'TvRoom',
                               'reception_location': 'Reception',
                               'assisted_bag': False,
                               'seat_s0': 'cadeira_1', 'seat_s1': 'sofa_1',
                               'seat_s2': 'sofa_2'}.items():
                self.declare_parameter('human.' + key, value)
            try:
                from rosie_vision_interfaces.msg import SpotStatus
                from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
                from .human_bag_request import HumanBagRequester
                from .human_focus_request import HumanFocusRequester
                spots = HumanSpots({seat: self.get_parameter('human.seat_' + seat.lower()).value
                                    for seat in ('S0', 'S1', 'S2')})
                self.human_spots_subscription = self.create_subscription(
                    SpotStatus, '/rosie/vision/spot_status', spots.receive,
                    QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                               durability=DurabilityPolicy.TRANSIENT_LOCAL))
                # Mode is selected by the explicit start command, not the legacy YAML flag.
                bag = HumanBagRequester(self)
                self.human_executor = HumanExecutor(
                    self.navigation_requester, self.vision_requester, self.person_approach_requester,
                    HumanFocusRequester(self), bag, self.vision_persons, spots,
                    self.say, self._human_finished, lambda _: self._set_contextual_listening(False),
                    lambda: self.get_clock().now().nanoseconds / 1e9,
                    record=self._record_event, speech_busy=lambda: getattr(self, '_speech_busy', False),
                    assisted_bag=False, on_started=self._human_started)
                self.task_controller.human = self.human_executor
            except (ImportError, ValueError) as exc:
                self.get_logger().warning(f'Human interfaces/configuration unavailable: {exc}')
        if hasattr(self, "declare_parameter"):
            self.declare_parameter('security_inspection.start_location', 'Start')
            self.declare_parameter('security_inspection.entrance_location', 'Entrance')
            self.declare_parameter('security_inspection.secure_location', 'Secure')
            self.declare_parameter('security_inspection.exit_location', 'Exit')
            self.declare_parameter('gpsr.start_location', 'Start')
            self.declare_parameter('gpsr.entrance_location', 'Entrance')
            self.declare_parameter('gpsr.command_location', 'StartHuman')
            self.declare_parameter('pick_and_place.start_location', 'Start')
            self.declare_parameter('pick_and_place.entrance_location', 'Entrance')
            self.declare_parameter('pick_and_place.destination_location', 'kitchen table')
            self.declare_parameter('laundry.start_location', 'Start')
            self.declare_parameter('laundry.entrance_location', 'Entrance')
            self.declare_parameter('laundry.destination_location', 'laundry')
        # Default map labels only; their real poses must be registered by the team.
        self.navigation_follow_params = (
            "navigation_follow.waypoint_1",
            "navigation_follow.waypoint_2",
            "navigation_follow.exit_location",
            "navigation_follow.entrance_location",
        )
        if hasattr(self, "declare_parameter"):
            for parameter, label in zip(self.navigation_follow_params,
                                        ("waypoint_1", "waypoint_2", "exit", "entrance")):
                self.declare_parameter(parameter, label)
        if hasattr(self, "create_timer"):
            self.create_timer(0.05, self.gpsr_session.update)
            self.create_timer(0.5, self._publish_doorbell_window)
            if self.human_executor is not None:
                self.create_timer(0.1, self.human_executor.update)
            self.create_timer(0.5, self.security_inspection_executor.update)
            self.create_timer(0.5, self.follow_preparation.update)
            self.create_timer(0.5, self.navigation_follow_executor.update)
            self.create_timer(0.5, self.personal_recognition_executor.update)
            self.create_timer(0.5, self.object_manipulation_executor.update)
            self.create_timer(0.5, self.object_recognition_executor.update)
            self.create_timer(0.1, self.restaurant_executor.update)
            self.create_timer(0.5, self._verbal_tick)

        self.procedure_services = {}
        for name in PROCEDURES:
            self.procedure_services[name] = self.create_service(
                Trigger,
                f"/rosie/interaction/start_{name}",
                self._make_start_callback(name)
            )
        # Explicit, gated authorization after Object Recognition evidence.
        # This never overrides the configured approved class list.
        self.object_transfer_service = self.create_service(
            Trigger,
            "/rosie/interaction/authorize_object_transfer",
            self.authorize_object_transfer_service
        )
        self.procedure_stop_service = self.create_service(
            Trigger,
            "/rosie/interaction/stop_procedure",
            self.stop_procedure_service
        )
        self.procedure_status_service = self.create_service(
            Trigger,
            "/rosie/interaction/procedure_status",
            self.procedure_status_service_callback
        )

        # Manual testing only. Restaurant will call the requester directly.
        self.approach_start_service = self.create_service(
            Trigger,
            "/rosie/interaction/approach_raised_hand",
            self.start_approach
        )
        self.approach_cancel_service = self.create_service(
            Trigger,
            "/rosie/interaction/cancel_approach_raised_hand",
            self.cancel_approach
        )

        self.evidence_service = None
        if SubmitEvidence is not None:
            self.evidence_service = self.create_service(
                SubmitEvidence,
                "/rosie/interaction/submit_evidence",
                self.submit_evidence
            )
        else:
            self.get_logger().warning(
                "Evidence interface unavailable; remote image intake disabled"
            )

        # Call after a trial to export PDF evidence collected so far.
        self.report_export_service = self.create_service(
            Trigger,
            "/rosie/interaction/export_reports",
            self.export_reports
        )

    def start_approach(self, request, response):
        response.success = (
            self.procedures.active is None
            and not self.task_controller.is_busy()
            and self.vision_requester.send_approach_request()
        )
        if response.success:
            self._invalidate_inference()
            response.message = "Request sent; waiting for the action server to accept."
        else:
            response.message = "Approach unavailable or another task is already running."
        return response

    def cancel_approach(self, request, response):
        self._invalidate_inference()
        response.success = self.vision_requester.cancel_approach()
        if response.success:
            response.message = "Cancel requested; awaiting the action result."
        else:
            response.message = "No active approach task to cancel."
        return response

    def _make_start_callback(self, name):
        def callback(request, response):
            response.success, response.message = self.start_procedure(name)
            return response
        return callback

    def _navigation_follow_locations(self):
        if not hasattr(self, "get_parameter"):
            return ("",) * len(self.navigation_follow_params)
        locations = []
        for parameter in self.navigation_follow_params:
            value = self.get_parameter(parameter).value
            locations.append(value.strip() if isinstance(value, str) else "")
        return tuple(locations)

    def _procedure_status(self):
        if self.procedures.active == 'gpsr':
            return (f'GPSR planning is active. Answered commands: {self.gpsr_session.answered}. '
                    f'Stage: {self.gpsr_session.state}. Commands are explained, not executed.')
        message = self.procedures.status()
        if self.procedures.active in ('laundry', 'pick_and_place'):
            executor = getattr(self, self.procedures.active + '_executor')
            message += f" Stage: {executor.procedure.state}."
        if self.procedures.active == 'security_inspection':
            message += f" Stage: {self.security_inspection_executor.procedure.state}."
        if self.procedures.active in ('human', 'human_assisted') and self.human_executor is not None:
            message += f" Stage: {self.human_executor.procedure.state}."
        if (self.procedures.active == "navigation_follow"
                and self.navigation_follow_executor.active):
            message += f" Stage: {self.navigation_follow_executor.procedure.state}."
        if (self.procedures.active == "personal_recognition"
                and self.personal_recognition_executor.active):
            message += f" Stage: {self.personal_recognition_executor.procedure.state}."
        if self.procedures.active in ("object_manipulation", "object_recognition"):
            executor = getattr(self, self.procedures.active + "_executor")
            if executor.active:
                message += f" Stage: {executor.procedure.state}."
        if (self.procedures.active in ("restaurant", "restaurant_assisted")
                and self.restaurant_executor.active):
            message += f" Stage: {self.restaurant_executor.procedure.state}."
        if self.procedures.active == "verbal_interaction":
            message += f" Questions received: {len(self.verbal_session.questions)}/6."
        return message

    def _set_verbal_mode(self, enabled):
        message = String()
        message.data = "true" if enabled else "false"
        self.verbal_active_publisher.publish(message)

    def handle_start_task(self, msg, info=None):
        name = msg.data.strip().lower() if isinstance(msg.data, str) else ''
        if name not in PROCEDURES:
            self.get_logger().warning(f'Button task start rejected: unknown task identifier {name!r}')
            return
        if self._speech_input_blocked(info):
            self.get_logger().info('Button task start discarded: robot speaking or stale message')
            return
        if getattr(self, '_inference', None) is not None and self._inference_busy():
            return
        # Button requests have no microphone timestamp and bypass Whisper/Qwen.
        # start_procedure owns availability, active-task and physical-action locks.
        def start():
            accepted, message = self.start_procedure(name)
            self.get_logger().info(
                f'Button task start {name}: {"accepted" if accepted else "rejected"}; {message}')
        self._apply_with_voice_context(None, start)

    def handle_timed_text(self, msg):
        try:
            data = json.loads(msg.data)
            text, identifier, received = data["text"], data["request_id"], data["speech_end"]
            if not isinstance(text, str) or not isinstance(identifier, str) or not identifier:
                raise ValueError("Invalid text/identifier")
            if received is not None and (type(received) not in (float, int)
                    or not math.isfinite(received) or not 0 <= received <= time.monotonic()):
                raise ValueError("Invalid microphone timestamp")
        except (ValueError, TypeError, KeyError):
            self.get_logger().warning("Ignoring invalid timed transcription")
            return
        self._voice_context = {"request_id": identifier, "speech_end": received}
        try:
            self.handle_text(String(data=text))
        finally:
            self._voice_context = None

    def _speech_timing(self, msg):
        try:
            result = json.loads(msg.data)
            identifier = result["request_id"]
            if not isinstance(identifier, str):
                return
        except (ValueError, TypeError, KeyError):
            return
        entry = getattr(self, "_pending_voice", {}).pop(identifier, None)
        if entry is None:
            return  # Duplicate/late results cannot attach to another question.
        start, received = result.get("playback_started_at"), entry["speech_end"]
        valid = (result.get("ok") is True and type(start) in (float, int)
                 and math.isfinite(start) and received is not None
                 and received <= start <= time.monotonic())
        latency = round(start - received, 3) if valid else None
        state = "measured" if valid else "unavailable"
        question = entry.get("question")
        if question is not None:
            status = ("answered" if start - received <= self.verbal_session.QUESTION_SECONDS
                      else "timeout") if valid else "unverified"
            question.update(latency_seconds=latency, timing_status=state, status=status)
            snapshot = entry.get("snapshot")
            if snapshot is not None:
                snapshot["questions"][question["number"] - 1].update(
                    latency_seconds=latency, timing_status=state, status=status)
        if valid:
            self.get_logger().info(
                f"[RESPONSE TIME] {identifier[:8]}: {latency:.3f}s "
                "(VAD speech end -> playback process start; includes queue, Whisper, Qwen and synthesis)")
        else:
            self.get_logger().warning(f"[RESPONSE TIME] {identifier[:8]}: unavailable")
        self._export_ready_voice_reports()

    def _export_ready_voice_reports(self):
        for report_id, snapshot in list(getattr(self, "_pending_exports", {}).items()):
            if any(entry.get("verbal_run") == snapshot["run_id"]
                   for entry in self._pending_voice.values()):
                continue
            try:
                self.reporting.record_verbal_run(snapshot)
                files = self.reporting.export_completed_reports(report_id)
                self.get_logger().info("Procedure PDFs saved: " + ", ".join(map(str, files)))
                del self._pending_exports[report_id]
            except Exception as exc:
                self.get_logger().warning(f"Couldn't export timed report: {exc}")

    def _flush_voice_timeouts(self, force=False):
        for identifier, entry in list(getattr(self, "_pending_voice", {}).items()):
            if force or time.monotonic() >= entry["expires_at"]:
                self._speech_timing(String(data=json.dumps({"request_id": identifier, "ok": False})))
        self._export_ready_voice_reports()

    def _verbal_tick(self):
        self._flush_voice_timeouts()
        if (self.procedures.active == "verbal_interaction"
                and self.verbal_session.expired()):
            self._finish_verbal("time_limit")

    def _finish_verbal(self, reason):
        if self.verbal_session.active:
            self.verbal_session.finish(reason)
        self._set_verbal_mode(False)
        if self.procedures.active == "verbal_interaction":
            self.procedures.complete(robot_busy=self.task_controller.is_busy())
        snapshot = self.verbal_session.snapshot()
        if (snapshot["run_id"] and snapshot["run_id"] != self._verbal_persisted_run):
            self._verbal_persisted_run = snapshot["run_id"]
            # Hold the finalized snapshot until every TTS result is known.
            # Entries refer to this run, even if a new task starts meanwhile.
            for entry in getattr(self, "_pending_voice", {}).values():
                if entry.get("verbal_run") == snapshot["run_id"]:
                    entry["snapshot"] = snapshot
            if self.reporting is not None:
                try:
                    self.reporting.record_verbal_run(snapshot)
                except Exception as exc:
                    self.get_logger().warning(f"Couldn't save Verbal Interaction log: {exc}")
            self._finish_report("verbal_interaction", reason)
            announcements = {
                "six_questions": "Verbal Interaction is complete. All six questions have been processed.",
                "time_limit": "The time limit has been reached. Verbal Interaction is incomplete.",
            }
            announcement = announcements.get(reason)
            if announcement:
                if self._verbal_last_speech:
                    self._verbal_end_pending = (
                        snapshot["run_id"], self._verbal_last_speech, announcement)
                else:
                    self.say(announcement)
            else:
                # Manual stop has its own acknowledgement in stop_procedure.
                self._verbal_end_pending = None

    def _answer_verbal_question(self, text):
        if getattr(self, '_inference', None) is not None:
            self._submit_verbal_question(text)
            return
        context = getattr(self, "_voice_context", None)
        speech_end = context.get("speech_end") if context else None
        def answer(question):
            remaining = 7.0
            if (type(speech_end) in (int, float) and math.isfinite(speech_end)
                    and 0 <= speech_end <= time.monotonic()):
                remaining = min(remaining, self.verbal_session.QUESTION_SECONDS
                                - (time.monotonic() - speech_end))
            if remaining <= 0:
                return None
            return responder_pergunta(question, timeout=remaining, competition=True)
        item = self.verbal_session.receive(
            text, answer, speech_end=speech_end
        )
        self._publish_verbal_item(item)

    def _publish_verbal_item(self, item):
        if item is not None:
            self.get_logger().info(
                f"Verbal Interaction question {item['number']}/6: {item['status']}"
            )
            # 'answered' never means that the referee assessed correctness.
            if item['status'] == 'answered':
                context = getattr(self, "_voice_context", None)
                if context is not None:
                    context["question"] = item
                    context["verbal_run"] = self.verbal_session.run_id
                self._verbal_last_speech = item['answer']
                self.say(item['answer'])
        if not self.verbal_session.active:
            self._finish_verbal(self.verbal_session.reason or "time_limit")

    def _set_contextual_listening(self, enabled):
        message = String()
        message.data = "true" if enabled else "false"
        self.contextual_listening_publisher.publish(message)

    def _vision_persons_received(self, msg):
        search = getattr(self.restaurant_executor, "search", None)
        if search is not None:
            search.receive(msg.data)
        if not self.vision_persons.receive(msg.data):
            self.get_logger().debug("Ignoring malformed Vision persons message")

    def _vision_objects_received(self, msg):
        if not self.vision_objects.receive(msg.data):
            self.get_logger().debug("Ignoring malformed Vision objects message")

    def _wake_only(self, msg):
        # A stray "Rosie" never starts a trial or interrupts robot movement.
        if getattr(self, '_speech_busy', False):
            return
        worker = getattr(self, '_inference', None)
        if worker is not None and worker.pending is not None:
            return
        if self.procedures.active is not None or self.task_controller.is_busy():
            return
        if time.monotonic() < self._wake_greeting_pending_until:
            return
        # TTS may fail; this deadline prevents a permanently stuck greeting.
        self._wake_greeting_pending_until = time.monotonic() + 50.0
        self.say(_WAKE_GREETING)

    def _speech_finished(self, msg):
        notice = getattr(self, '_load_notice_pending', None)
        if notice is not None and msg.data == notice[0]:
            self._load_notice_pending = None
        if msg.data == self._verbal_last_speech:
            self._verbal_last_speech = None
        pending = self._verbal_end_pending
        if pending is not None and msg.data == pending[1]:
            self._verbal_end_pending = None
            if (pending[0] == self.verbal_session.run_id
                    and self.procedures.active is None):
                self.say(pending[2])
        if self.speech_repeat.note_finished(msg.data):
            # A repeated TTS output is NOT another procedure event. Re-arm
            # contextual STT because the repeat request consumed its window.
            if self.follow_preparation.awaiting_name:
                self.follow_preparation.stage_started = self.follow_preparation.clock()
                self._set_contextual_listening(True)
            elif (self.procedures.active in ("restaurant", "restaurant_assisted")
                    and self.restaurant_executor.awaiting_response):
                self.restaurant_executor.response_started_at = (
                    self.restaurant_executor.procedure.clock()
                )
                self._set_contextual_listening(True)
            elif (self.procedures.active == "personal_recognition"
                  and self.personal_recognition_executor.awaiting_name):
                self._set_contextual_listening(True)
            return
        if (msg.data == _WAKE_GREETING
                and self._wake_greeting_pending_until > time.monotonic()):
            self._wake_greeting_pending_until = 0.0
            if self.procedures.active is None and not self.task_controller.is_busy():
                # One short conversational window; STT still enforces speaking
                # and the existing 1.5-second cooldown if configured.
                message = String()
                message.data = "dialogue"
                self.contextual_listening_publisher.publish(message)
            return
        self.navigation_follow_executor.speech_finished(msg.data)
        if getattr(self, 'human_executor', None) is not None:
            self.human_executor.speech_finished(msg.data)
        self.security_inspection_executor.speech_finished(msg.data)
        if getattr(self, 'pick_and_place_executor', None) is not None:
            self.pick_and_place_executor.speech_finished(msg.data)
        if getattr(self, 'laundry_executor', None) is not None:
            self.laundry_executor.speech_finished(msg.data)
        if getattr(self, 'gpsr_session', None) is not None:
            self.gpsr_session.speech_finished(msg.data)
        self.follow_preparation.speech_finished(msg.data)
        self.personal_recognition_executor.speech_finished(msg.data)
        self.object_manipulation_executor.speech_finished(msg.data)
        self.restaurant_executor.speech_finished(msg.data)
        self.object_recognition_executor.speech_finished(msg.data)

    def _close_procedure_selection(self, name):
        if self.procedures.active != name:
            return
        if self.procedures.stop_pending:
            if self.procedures.confirm_stopped(
                    robot_busy=self.task_controller.is_busy(), result_confirmed=True):
                self.say(f"{PROCEDURES[name]} has ended.")
        else:
            self.procedures.complete(robot_busy=self.task_controller.is_busy())

    def _laundry_finished(self, result):
        self._arrival_finished('laundry', result)

    def _pick_and_place_finished(self, result):
        self._arrival_finished('pick_and_place', result)

    def _arrival_finished(self, name, result):
        getattr(self, name + '_active_publisher').publish(String(data='false'))
        self._record_event(name + '_finished', result)
        if self.procedures.active == name:
            if self.procedures.stop_pending:
                self.procedures.confirm_stopped(robot_busy=False, result_confirmed=True)
            else:
                self.procedures.complete(robot_busy=False)
        self._finish_report(name, result)

    def _gpsr_finished(self, result):
        self.gpsr_active_publisher.publish(String(data='false'))
        self._record_event('gpsr_planning_finished', json.dumps({
            'result': result, 'answered': self.gpsr_session.answered,
            'entry': self.gpsr_session.entry, 'commands_executed': False}))
        if self.procedures.active == 'gpsr':
            if self.procedures.stop_pending:
                self.procedures.confirm_stopped(robot_busy=False, result_confirmed=True)
            else:
                self.procedures.complete(robot_busy=False)
        self._finish_report('gpsr', result)

    def _personal_recognition_finished(self, result):
        self._record_event("personal_recognition_finished", result)
        self._close_procedure_selection("personal_recognition")
        self._finish_report("personal_recognition", result)

    def _object_manipulation_finished(self, result):
        self._record_event("object_manipulation_finished", result)
        self._close_procedure_selection("object_manipulation")
        self._finish_report("object_manipulation", result)

    def _object_recognition_finished(self, result):
        self._record_event("object_recognition_finished", result)
        self._close_procedure_selection("object_recognition")
        self._finish_report("object_recognition", result)

    def _restaurant_finished(self, result):
        name = "restaurant_assisted" if self.restaurant_executor.assisted else "restaurant"
        self._record_event("restaurant_finished", result)
        if self.reporting is not None:
            try:
                self.reporting.record_restaurant_run(
                    self.restaurant_executor.procedure, result)
            except Exception as exc:
                self.get_logger().warning(f"Couldn't record Restaurant audit: {exc}")
        self._close_procedure_selection(name)
        self._finish_report(name, result)

    def _navigation_follow_finished(self, result):
        self._record_event("navigation_follow_finished", result)
        self._close_procedure_selection("navigation_follow")
        self._finish_report("navigation_follow", result)

    def _security_inspection_finished(self, result):
        self.inspection_active_publisher.publish(String(data='false'))
        self._record_event('security_inspection_finished', result)
        self._close_procedure_selection('security_inspection')
        self._finish_report('security_inspection', result)

    def _publish_doorbell_window(self):
        executor = self.human_executor
        pending = executor.procedure.pending if executor is not None else None
        key = (pending['id'] if executor is not None and executor.active and pending
               and executor.procedure.state == 'doorbell' else None)
        token = self.doorbell_window.update(key)
        self.doorbell_window_publisher.publish(String(data=token))

    def _handle_doorbell(self, msg):
        # Recheck the current phase, not just the last periodic announcement.
        self._publish_doorbell_window()
        if getattr(self, '_speech_busy', False):
            return
        try:
            event = json.loads(msg.data)
        except (ValueError, TypeError):
            return
        if self.doorbell_window.accept(event):
            self.get_logger().info(
                f"[DOORBELL] {event['label']} detected (score={event['score']:.3f}); Human guest arrival")
            self._record_event('human_doorbell', json.dumps(event))
            # Preserve the installed YAMNet JSON/freshness gate. Translate only
            # accepted events into the imported executor's private operation token.
            self.human_executor.doorbell(self.human_executor.bell_token)
            self._publish_doorbell_window()

    def _human_started(self):
        """Open the official run after preparation and its ten-second delay."""
        name = self.procedures.active
        if name not in ('human', 'human_assisted'):
            return
        if self.reporting is not None:
            try:
                self.reporting.begin_procedure(name, uuid.uuid4().hex)
            except Exception as exc:
                self.get_logger().warning(f"Couldn't open procedure report: {exc}")
        self._record_event('procedure_started', name)

    def _human_finished(self, result):
        self.human_active_publisher.publish(String(data='false'))
        self._record_event('human_finished', result)
        name = self.procedures.active
        if name not in ('human', 'human_assisted'):
            return
        self._close_procedure_selection(name)
        self._finish_report(name, result)

    def _finish_report(self, name, result):
        if self.reporting is None:
            return
        try:
            executor = (self.human_executor if name in ("human", "human_assisted")
                        else getattr(self, name + "_executor", None))
            if name == 'gpsr':
                self.reporting.record_task_summary(name, {
                    'entry': self.gpsr_session.entry, 'answered': self.gpsr_session.answered,
                    'commands_executed': False})
            procedure = getattr(executor, "procedure", None)
            if procedure is not None:
                fields = ("state", "failure_reason", "operator_name", "person_id",
                          "destination_location", "destination_reached",
                          "start_location", "door_open_confirmed", "exit_authorized", "exit_reached",
                          "secure_location", "secure_reached", "permission_granted", "committee_approval", "scope",
                          "crowd_count", "person_evidence", "crowd_evidence",
                          "entrance_location", "entrance_reached", "waypoint_1", "waypoint_2", "exit_location", "collection_location",
                          "delivery_target", "delivered", "objects",
                          "target_count", "delivered_count", "expected_deliveries",
                          "delivered_names", "delivered_ids", "unverified_deliveries",
                          "transfer_error", "stop_location_source", "follow_stopped",
                          "recognition_only", "announced_objects", "catalog_status", "catalog_source")
                summary = {key: getattr(procedure, key) for key in fields
                           if hasattr(procedure, key)}
                if name in ('human', 'human_assisted'):
                    summary = procedure.snapshot()
                    summary['continuous_gaze'] = False
                for key in ("wait_for_door", "auto_transfer", "approach_distance",
                            "auto_pick", "tray_loading_enabled", "tray_delivery_enabled"):
                    if hasattr(executor, key):
                        summary[key] = getattr(executor, key)
                self.reporting.record_task_summary(name, summary)
            run_id = self.reporting.finish_procedure(name, result)
            if run_id is None:
                return
            if name == "verbal_interaction":
                waiting = [entry for entry in getattr(self, "_pending_voice", {}).values()
                           if entry.get("verbal_run") == self.verbal_session.run_id]
                if waiting:
                    self._pending_exports[run_id] = waiting[0]["snapshot"]
                    return
            files = self.reporting.export_completed_reports(run_id)
            if files:
                self.get_logger().info("Procedure PDFs saved: " +
                                       ", ".join(str(path) for path in files))
            else:
                self.get_logger().info(
                    "No PDF generated: no executed activity recorded for this procedure.")
        except Exception as exc:
            self.get_logger().warning(f"Couldn't export procedure reports: {exc}")

    def _finalize_report_on_shutdown(self):
        self._flush_voice_timeouts(force=True)
        # Document an interrupted run, never pretend physical cancellation or
        # completion was confirmed by an Action server during process shutdown.
        name = self.procedures.active
        if self.reporting is None or name is None:
            return
        try:
            if name == "verbal_interaction":
                self.verbal_session.finish('interrupted')
                snapshot = self.verbal_session.snapshot()
                snapshot["finished_reason"] = "interrupted"
                self.reporting.record_verbal_run(snapshot)
            elif name in ("restaurant", "restaurant_assisted"):
                self.reporting.record_restaurant_run(
                    self.restaurant_executor.procedure, "interrupted")
        except Exception as exc:
            self.get_logger().warning(f"Couldn't save interrupted activity: {exc}")
        self._finish_report(name, "interrupted")

    def start_procedure(self, name):
        if self.procedures.active is not None:
            accepted, message = self.procedures.start(name)
            self.say(message)
            return accepted, message
        if name in ('human', 'human_assisted') and (self.human_executor is None
                or not self.human_executor.configure_mode(name == 'human_assisted')
                or not self.human_executor.ready()):
            message = 'Human task is busy or required action servers are unavailable. Please check Vision.'
            self.say(message)
            return False, message
        locations = None
        if name in ('security_inspection', 'gpsr', 'laundry', 'pick_and_place') and hasattr(self, 'get_node_names'):
            # Bringup's optional gate also navigates to the entrance autonomously.
            # Do not race its goal or change its governor mode from Interaction.
            try:
                entry_nodes = {'start_gate', 'go_to_entrance'} & set(self.get_node_names())
            except Exception as exc:
                self.get_logger().warning(f'Could not check entry controllers: {exc}')
                message = 'I could not check the navigation entry controllers. Please try again.'
                self.say(message)
                return False, message
            if entry_nodes:
                message = ('Another controller is handling arena entry. '
                           'Please start Navigation with start_gate disabled before this procedure.')
                self.say(message)
                return False, message
        arrival_locations = ('Start', 'Entrance', 'kitchen table' if name == 'pick_and_place' else 'laundry')
        if name in ('laundry', 'pick_and_place'):
            if hasattr(self, 'get_parameter'):
                arrival_locations = tuple(self.get_parameter(name + '.' + suffix).value
                                          for suffix in ('start_location', 'entrance_location', 'destination_location'))
            if (not all(isinstance(s, str) and s.strip() for s in arrival_locations)
                    or len({s.strip().casefold() for s in arrival_locations}) != 3):
                message = 'Configure Start, Entrance and the destination before starting.'
                self.say(message)
                return False, message
        gpsr_locations = ('Start', 'Entrance', 'StartHuman')
        if name == 'gpsr':
            if hasattr(self, 'get_parameter'):
                gpsr_locations = tuple(self.get_parameter('gpsr.' + suffix).value
                                       for suffix in ('start_location', 'entrance_location', 'command_location'))
            if (not all(isinstance(s, str) and s.strip() for s in gpsr_locations)
                    or len({s.strip().casefold() for s in gpsr_locations}) != 3):
                message = 'Configure Start, Entrance and the GPSR command point before starting.'
                self.say(message)
                return False, message
        inspection_locations = ('Start', 'Entrance', 'Secure', 'Exit')
        if name == 'security_inspection' and hasattr(self, 'get_parameter'):
            inspection_locations = tuple(self.get_parameter('security_inspection.' + suffix).value
                                         for suffix in ('start_location', 'entrance_location',
                                                        'secure_location', 'exit_location'))
        if name == 'security_inspection' and (
                not all(isinstance(s, str) and s.strip() for s in inspection_locations)
                or len({s.strip().casefold() for s in inspection_locations}) != 4):
            message = 'Configure four distinct inspection waypoints before starting.'
            self.say(message)
            return False, message
        if name == "personal_recognition" and hasattr(self, "get_parameter"):
            distance = self.get_parameter("personal_recognition.approach_distance").value
            if type(distance) not in (int, float) or not 0.3 <= distance <= 5.0:
                message = "Configure a person approach distance between 0.3 and 5 meters."
                self.say(message)
                return False, message
            self.personal_recognition_executor.approach_distance = float(distance)
        if name == "navigation_follow":
            locations = self._navigation_follow_locations()
            if any(not location for location in locations):
                message = ("Configure waypoint 1, waypoint 2, the arena entrance and exit "
                           "in ROS parameters before starting this task.")
                self.say(message)
                return False, message

        collection_location = ""
        delivery_target = "table"
        if name == "object_manipulation":
            if hasattr(self, "get_parameter"):
                collection_location = self.get_parameter(
                    "object_manipulation.collection_location").value
                delivery_target = self.get_parameter(
                    "object_manipulation.delivery_target").value
            if (not isinstance(collection_location, str)
                    or not collection_location.strip()
                    or (name == "object_manipulation" and delivery_target not in ("table", "shelf"))):
                message = ("Configure the collection location before starting Object Recognition."
                           if name == "object_recognition" else
                           "Configure the collection location and delivery target "
                           "before starting Object Recognition and Manipulation.")
                self.say(message)
                return False, message

        bar_location = "bar"
        if name in ("restaurant", "restaurant_assisted"):
            if hasattr(self, "get_parameter"):
                bar_location = self.get_parameter("restaurant.bar_location").value
            if not isinstance(bar_location, str) or not bar_location.strip():
                message = "Configure a valid name for the restaurant bar location."
                self.say(message)
                return False, message

        accepted, message = self.procedures.start(
            name,
            robot_busy=self.task_controller.is_busy(),
            execution_connected=(name in ("pick_and_place", "laundry", "gpsr", "human", "human_assisted", "security_inspection", "navigation_follow", "personal_recognition",
                                          "object_manipulation", "object_recognition", "restaurant", "restaurant_assisted",
                                          "verbal_interaction")),
        )
        if accepted:
            self._invalidate_inference()
            report_run_id = uuid.uuid4().hex
            if self.reporting is not None and name not in ('human', 'human_assisted'):
                try:
                    self.reporting.begin_procedure(name, report_run_id)
                except Exception as exc:
                    self.get_logger().warning(f"Couldn't open procedure report: {exc}")
            if name in ("personal_recognition", "object_manipulation", "object_recognition", "restaurant", "restaurant_assisted"):
                self._evidence_run_id = report_run_id
                self._evidence_run_procedure = name
        if accepted and name in ('laundry', 'pick_and_place'):
            executor = getattr(self, name + '_executor')
            if not executor.start(*arrival_locations):
                self.procedures.complete(robot_busy=False)
                self._finish_report(name, 'not_started')
                message = f'{PROCEDURES[name]} could not start. Check the door interface and any pending robot request.'
                self.say(message)
                return False, message
            self._set_contextual_listening(False)
            getattr(self, name + '_active_publisher').publish(String(data='true'))
            self._record_event('procedure_started', name)
            return True, executor.pending_speech
        if accepted and name == 'gpsr':
            if not self.gpsr_session.start(*gpsr_locations):
                self.procedures.complete(robot_busy=False)
                self._finish_report(name, 'not_started')
                message = 'GPSR could not start. Check the door interface and any pending robot or language request.'
                self.say(message)
                return False, message
            self._set_contextual_listening(False)
            self.gpsr_active_publisher.publish(String(data='true'))
            self._record_event('procedure_started', 'gpsr_planning_only')
            return True, self.gpsr_session.pending_speech
        if accepted and name == 'security_inspection':
            # Keep the wake word required; do not open an unaddressed yes/no window.
            self._set_contextual_listening(False)
            self.inspection_active_publisher.publish(String(data='true'))
            self._record_event('procedure_started', name)
            if not self.security_inspection_executor.start(*inspection_locations):
                self.inspection_active_publisher.publish(String(data='false'))
                self._finish_report(name, 'failed')
                self.procedures.complete(robot_busy=self.task_controller.is_busy())
                message = "I couldn't start the safety inspection task."
                self.say(message)
                return False, message
            return True, self.security_inspection_executor.pending_speech
        if accepted and name in ('human', 'human_assisted'):
            self._set_contextual_listening(False)
            self.human_active_publisher.publish(String(data='true'))
            self._record_event('human_preparation_started', name)
            started = self.human_executor.start(self.get_parameter('human.start_location').value,
                                                self.get_parameter('human.living_room').value,
                                                self.get_parameter('human.reception_location').value)
            if not started:
                self._human_finished('failed')
                message = "I couldn't start the Human Robot Interaction task."
                self.say(message)
                return False, message
            return True, self.human_executor.procedure.speech
        if accepted and name == "navigation_follow":
            if not self.navigation_follow_executor.start(*locations):
                message = "I couldn't start Navigation and Follow Me."
                self._finish_report(name, "failed")
                self.procedures.complete(robot_busy=self.task_controller.is_busy())
                return False, message
        if accepted and name in ("object_manipulation", "object_recognition"):
            started = (self.object_recognition_executor.start()
                       if name == "object_recognition" else
                       self.object_manipulation_executor.start(collection_location, delivery_target, start_notice=message))
            if not started:
                message = ("I couldn't start visual object recognition." if name == "object_recognition"
                           else "I couldn't start navigation to the collection area.")
                self._finish_report(name, "failed")
                self.procedures.complete(robot_busy=self.task_controller.is_busy())
                self.say(message)
                return False, message

        if accepted and name in ("restaurant", "restaurant_assisted"):
            started = (self.restaurant_executor.start(bar_location, assisted=True)
                       if name == "restaurant_assisted" else self.restaurant_executor.start(bar_location))
            if not started:
                message = "I couldn't register the bar position and start Restaurant."
                self._finish_report(name, "failed")
                self.procedures.complete(robot_busy=self.task_controller.is_busy())
                return False, message

        if accepted and name == "personal_recognition":
            if not self.personal_recognition_executor.start(start_notice=message):
                message = "I couldn't start Personal Recognition."
                self._finish_report(name, "failed")
                self.procedures.complete(robot_busy=self.task_controller.is_busy())
                self.say(message)
                return False, message

        if accepted and name == "verbal_interaction":
            if not self.verbal_session.start():
                message = "I couldn't start Verbal Interaction."
                self._finish_report(name, "failed")
                self.procedures.complete(robot_busy=self.task_controller.is_busy())
                self.say(message)
                return False, message
            self._verbal_persisted_run = ''
            self._verbal_last_speech = None
            self._verbal_end_pending = None
            self._set_verbal_mode(True)
            message = "Starting Verbal Interaction. Ready for six questions."

        if accepted:
            self._record_event("procedure_started" if name in (
                "navigation_follow", "personal_recognition", "object_manipulation", "object_recognition", "restaurant", "restaurant_assisted"
            ) else "procedure_selected", name)
        if accepted and name in ("restaurant", "restaurant_assisted") and self.restaurant_executor.search is not None:
            message = self.restaurant_executor.start_notice
        if accepted and name == "navigation_follow" and self.navigation_follow_executor.wait_for_speech:
            return accepted, message  # Executor sequences its own start announcement.
        # All task entry points share one announcement after an accepted start.
        # The existing TTS guard suppresses recognition while ROSIE speaks.
        self.say(message)
        return accepted, message

    def stop_procedure(self):
        self._invalidate_inference()
        name = self.procedures.active
        if name in ('laundry', 'pick_and_place'):
            if self.procedures.stop_pending:
                return False, f'{PROCEDURES[name]} is already stopping.'
            self.procedures.stop_pending = True
            getattr(self, name + '_executor').request_cancel()
            return True, f'{PROCEDURES[name]} stop requested.'
        if name == 'gpsr':
            if self.procedures.stop_pending:
                return False, 'GPSR planning is already stopping.'
            self.procedures.stop_pending = True
            self.gpsr_session.cancel()
            return True, 'GPSR planning stop requested.'
        if name in ('human', 'human_assisted'):
            if self.procedures.stop_pending:
                return False, 'I am waiting for the robot to stop.'
            self.procedures.stop_pending = True
            self.human_executor.request_cancel()
            return True, 'Stop requested.'
        if name == 'security_inspection':
            # Set the selection lock before cancellation, which may finish synchronously.
            if self.procedures.stop_pending:
                return False, "I'm waiting for navigation to stop."
            self.procedures.stop_pending = True
            self.security_inspection_executor.request_cancel()
            message = ('Stop requested. I am waiting for navigation to stop.'
                       if self.procedures.active is not None else 'Safety Inspection stopped.')
            if self.procedures.active is not None:
                self.say(message)
            return True, message
        if name is None and self.follow_preparation.active:
            return self.follow_preparation.cancel(), "Follow preparation cancelled."
        if (name == "restaurant" and
                self.restaurant_executor.procedure.state == "ready_to_return_customer"
                and getattr(self.manipulation_requester, "held_object_name", None)):
            self.restaurant_executor._enter_manual_recovery(
                "Cancellation requested with a load in the gripper."
            )
        if name in ("restaurant", "restaurant_assisted"):
            tray = self.restaurant_executor
            if (tray.tray_needs_manual_recovery or tray.tray_pending or
                    (tray.tray_inventory is not None and tray.tray_inventory.stored)):
                if not tray.tray_needs_manual_recovery:
                    tray.request_cancel()
                message = ("Restaurant is locked for safety. Stop the robot and "
                           "inspect the tray and gripper before recovery.")
                self.say(message)
                return False, message
        if (name in ("restaurant", "restaurant_assisted") and
                self.restaurant_executor.pick_result_unknown):
            message = ("Restaurant arm recovery is required; physically secure "
                       "the robot and check the gripper before restarting Interaction.")
            self.say(message)
            return False, message
        busy = self.task_controller.is_busy()
        cancel_accepted = (
            self.task_controller.cancel_current()
            if name is not None and busy else False
        )
        # CountPeople is a Service (not cancellable). A Personal Recognition
        # stop can still be accepted, but the selection remains locked until
        # its in-flight response arrives and the executor confirms stopping.
        if (name == "personal_recognition" and busy and not cancel_accepted
                and (self.personal_recognition_executor.presence_pending
                     or self.personal_recognition_executor.count_pending)
                and getattr(self.vision_requester, "count_pending", False)):
            cancel_accepted = True
        if (name in ("object_manipulation", "object_recognition") and busy and not cancel_accepted
                and getattr(self, name + "_executor").scan_pending
                and getattr(self.vision_requester, "count_pending", False)):
            # CountObject is also a service: accept stop intent and hold the
            # selection until its reply, without requesting another capture.
            cancel_accepted = True
        accepted, message = self.procedures.request_stop(busy, cancel_accepted)
        if accepted and name == "verbal_interaction":
            self._finish_verbal("stopped")
        if accepted and name == "navigation_follow":
            self.navigation_follow_executor.request_cancel()
        if accepted and name == "personal_recognition":
            self.personal_recognition_executor.request_cancel()
        if accepted and name in ("object_manipulation", "object_recognition"):
            getattr(self, name + "_executor").request_cancel()
        if accepted and name in ("restaurant", "restaurant_assisted"):
            self.restaurant_executor.request_cancel()
        self.say(message)
        return accepted, message

    def authorize_object_transfer_service(self, request, response):
        if self.procedures.active != "object_manipulation":
            response.success = False
            response.message = "Object Recognition and Manipulation is not active."
        elif self.object_manipulation_executor.authorize_transfer():
            response.success = True
            response.message = "Approved object transfer requested. Awaiting Action Result."
            self._record_event("object_transfer_authorized", response.message)
        else:
            response.success = False
            response.message = ("Object transfer is not ready, is already active, or "
                                "approved classes are not configured.")
        return response

    def stop_procedure_service(self, request, response):
        response.success, response.message = self.stop_procedure()
        return response

    def procedure_status_service_callback(self, request, response):
        response.success = True
        response.message = self._procedure_status()
        return response

    def record_action_result(self, name, status, result):
        if self.reporting is None:
            return
        try:
            self.reporting.record_action_result(name, status, result)
        except Exception as exc:
            self.get_logger().warning(f"Couldn't record action result: {exc}")

    def record_service_result(self, name, result):
        if self.reporting is None:
            return
        try:
            self.reporting.record_service_result(name, result)
        except Exception as exc:
            self.get_logger().warning(f"Couldn't record perception result: {exc}")

    def handle_transcript(self, msg):
        self._record_event("recognized_speech", msg.data)

    def record_guide(self, guide):
        if self.reporting is None:
            return
        try:
            self.reporting.record_guide(guide)
        except Exception as exc:
            self.get_logger().warning(f"Couldn't record command: {exc}")

    def _record_event(self, kind, description):
        if self.reporting is None:
            return
        try:
            self.reporting.record(kind, description)
        except Exception as exc:
            self.get_logger().warning(f"Couldn't record report event: {exc}")

    def submit_evidence(self, request, response):
        try:
            active = self.procedures.active
            kind = getattr(request, "kind", "")
            relevant = ((active == "personal_recognition" and kind == "person")
                        or (active in ("object_manipulation", "object_recognition") and kind == "object")
                        or (active in ("restaurant", "restaurant_assisted") and kind == "person"))
            run_id = (getattr(self, "_evidence_run_id", "")
                      if relevant and getattr(self, "_evidence_run_procedure", "") == active
                      else "")
            response.success, response.message = receive_evidence(
                self.reporting, request, capture_scope=run_id
            )
            # A successful transport alone is not evidence accepted by a trial.
            # The relevant executor must validate it before linking the PDF.
            if response.success and relevant:
                if active == "personal_recognition":
                    accepted = self.personal_recognition_executor.evidence_received(request)
                elif active in ("restaurant", "restaurant_assisted"):
                    accepted = self.restaurant_executor.evidence_received(request)
                else:
                    accepted = getattr(self, active + "_executor").evidence_received(request)
                if accepted and self.reporting is not None:
                    try:
                        associated = self.reporting.associate_evidence(
                            getattr(request, "evidence_id", ""), kind, active, run_id
                        )
                    except Exception:
                        if active == "object_recognition":
                            self.object_recognition_executor.reject_evidence(getattr(request, "evidence_id", ""))
                        if active in ("restaurant", "restaurant_assisted"):
                            customer = self.restaurant_executor.procedure.customer
                            if customer is not None:
                                customer.pop("evidence_id", None)
                        raise
                    # A final JPEG can finish a trial synchronously INSIDE
                    # evidence_received(), which exports the first PDF before
                    # the association has been written. Refresh that PDF after
                    # persisting the link so the finished report is accurate.
                    executor = (self.personal_recognition_executor
                                if active == "personal_recognition"
                                else self.restaurant_executor if active in ("restaurant", "restaurant_assisted")
                                else getattr(self, active + "_executor"))
                    if not associated:
                        if active == "object_recognition":
                            executor.reject_evidence(getattr(request, "evidence_id", ""))
                        if active in ("restaurant", "restaurant_assisted") and executor.procedure.customer:
                            executor.procedure.customer.pop("evidence_id", None)
                        self.get_logger().warning(
                            "Evidence accepted by FSM but report linkage failed; "
                            "verify evidence_id and trial scope.")
                    if associated and not getattr(executor, "active", True):
                        try:
                            self.reporting.export_completed_reports(run_id)
                        except Exception as export_exc:
                            self.get_logger().warning(
                                f"Couldn't refresh evidence PDF: {export_exc}")
        except Exception as exc:
            self.get_logger().warning(f"Couldn't receive evidence: {exc}")
            response.success = False
            response.message = "Couldn't store the evidence."
        return response

    def export_reports(self, request, response):
        if self.reporting is None:
            response.success = False
            response.message = "Reporting is unavailable."
            return response
        try:
            files = self.reporting.export_completed_reports()
            response.success = bool(files)
            if not files:
                response.message = "No finished procedure with executed activity is available for PDF export."
                return response
            response.message = "Created: " + ", ".join(str(path) for path in files)
        except Exception as exc:
            response.success = False
            response.message = f"Couldn't generate PDF reports: {exc}"
        return response

    def _handle_procedure_control(self, text):
        command = parse_procedure_command(text)
        if command is not None:
            operation, name = command
            if operation == "start":
                self.start_procedure(name)
            elif operation == "stop":
                if name is not None and name != self.procedures.active:
                    self.say(f"{PROCEDURES[name]} is not the selected task.")
                else:
                    self.stop_procedure()
            elif operation == "status":
                if self.procedures.active == "verbal_interaction":
                    self.get_logger().info(self._procedure_status())
                else:
                    self.say(self._procedure_status())
            return True
        # Preserve Follow Me's existing operator-stop and standalone stop paths.
        # During Verbal, those are controls too and must not consume a question.
        if self.procedures.active != "verbal_interaction" and (
                parse_operator_stop(text) or text.strip().lower().rstrip('.!?') == "stop"):
            return False
        if is_procedure_control_attempt(text):
            self.get_logger().info(
                f"Unrecognized task control ignored; no action or question: {text}")
            self.say("I didn't understand the task command. Please say the task name again.")
            return True
        return False

    def handle_text(self, msg, info=None):
        # Controls always precede both Qwen classification and question counting.
        if (getattr(self, '_inference', None) is not None
                and self._handle_local_cancel(msg.data)):
            return
        control = parse_procedure_command(msg.data)
        immediate_control = control is not None and control[0] in ('stop', 'status')
        if not immediate_control and self._speech_input_blocked(info):
            self.get_logger().info('Command discarded: received during robot speech')
            return
        if self._handle_procedure_control(msg.data):
            return
        if self.procedures.active == "verbal_interaction":
            self._answer_verbal_question(msg.data)
            return
        if (self.procedures.active in ("restaurant", "restaurant_assisted")
                and self.restaurant_executor.repeat_order(msg.data)):
            return
        if is_repeat_request(msg.data):
            previous = self.speech_repeat.replay_text()
            if previous is None:
                # Don't overwrite the previous line with an explanatory error.
                if self.speech_repeat.replay_pending:
                    return
                self.say("I haven't said anything yet.")
            else:
                # TTS only: never re-run the intent, Action or Service.
                self._publish_speech(previous, remember=False)
                self._record_event("robot_speech_repeated", previous)
            return
        if self.procedures.active in ('laundry', 'pick_and_place'):
            self.get_logger().info('Command discarded: arrival procedure active; no command queue')
            return
        if self.procedures.active == 'security_inspection':
            self.security_inspection_executor.answer(msg.data)
            return
        if self.procedures.active in ('human', 'human_assisted'):
            self.human_executor.answer(msg.data)
            return
        if self.procedures.active == 'gpsr':
            if not self.gpsr_session.answer(msg.data):
                self.get_logger().info('GPSR command discarded: busy or recovering; no command queue')
            return
        if (self.procedures.active in ("restaurant", "restaurant_assisted")
                and self.restaurant_executor.awaiting_response):
            self.restaurant_executor.answer_received(msg.data)
            return

        if self.follow_preparation.active:
            if parse_operator_stop(msg.data):
                self.follow_preparation.cancel()
            else:
                self.follow_preparation.answer(msg.data)
            return

        if (self.procedures.active == "personal_recognition"
                and self.personal_recognition_executor.awaiting_name):
            if name_was_declined(msg.data):
                self.personal_recognition_executor.decline_name()
            else:
                name = parse_name_answer(msg.data)
                if name is not None:
                    self.personal_recognition_executor.operator_arrived(name)
                else:
                    self.personal_recognition_executor.name_not_understood()
            return

        if (self.procedures.active == "navigation_follow"
                and parse_operator_stop(msg.data)):
            if not self.navigation_follow_executor.operator_requested_stop():
                self.say("I'm not following an operator right now.")
            return

        if (self.procedures.active == "navigation_follow"
                and self.navigation_follow_executor.procedure.state == "waiting_for_operator"):
            name = parse_operator_introduction(msg.data)
            if name is not None:
                self.navigation_follow_executor.operator_arrived(name)
                return

        # Unrelated commands must not move the robot during a competition task.
        if self.procedures.active is not None:
            self.say("A competition task is selected. Please stop it before another command.")
            return

        if getattr(self, '_inference', None) is not None:
            self._submit_command(msg.data)
            return

        result = processar_texto(
            msg.data,
            navigation_requester=self.navigation_requester,
            vision_requester=self.vision_requester,
            manipulation_requester=self.manipulation_requester,
            task_controller=self.task_controller,
            on_guide=self.record_guide
        )

        if not isinstance(result, str) or not result.strip():
            self.get_logger().debug("No immediate speech response.")
            return

        self.say(result)

    def _publish_speech(self, text, remember=True):
        if not isinstance(text, str) or not text.strip():
            return
        if remember:
            self.speech_repeat.note_requested(text)
        speech_message = String()
        speech_message.data = text
        context = getattr(self, "_voice_context", None)
        if context is not None and not context.get("sent"):
            context["sent"] = True
            context["expires_at"] = time.monotonic() + 60.0
            self._pending_voice[context["request_id"]] = context
            if "question" in context:
                context["question"]["timing_status"] = "pending"
            self.timed_speech_publisher.publish(String(data=json.dumps({
                "text": text, "request_id": context["request_id"],
            })))
        else:
            self.speech_publisher.publish(speech_message)
        if remember:
            self._record_event("robot_speech", text)
        self.get_logger().info(f"Speech requested: {text}")

    def say(self, text):
        self._publish_speech(text)


def main():
    from .subscription_executor import InteractionExecutor
    rclpy.init()
    node = InteractionNode()
    node.enable_async_inference()
    node.enable_speech_input_gate()
    executor = InteractionExecutor(metadata_callbacks=(node.handle_text, node.handle_start_task))

    try:
        rclpy.spin(node, executor=executor)
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()
        node._inference.close()
        node.gpsr_session.close()
        if node.reporting is not None:
            node._finalize_report_on_shutdown()
            node.reporting.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
