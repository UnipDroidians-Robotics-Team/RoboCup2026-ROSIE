"""Check on-demand competition selection without starting physical actions."""
from rule_flow_fakes import ConfirmedAction

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.procedure_activation import (
    PROCEDURES, ProcedureActivation, parse_procedure_command
)


class TestProcedureActivation(unittest.TestCase):
    def test_all_procedures_are_known(self):
        self.assertEqual(set(PROCEDURES), {
            "personal_recognition", "navigation_follow", "object_manipulation", "object_recognition",
            "restaurant", "restaurant_assisted", "verbal_interaction", "security_inspection", "human", "human_assisted", "gpsr", "laundry", "pick_and_place"
        })

    def test_voice_commands_work_without_asking_qwen(self):
        examples = {
            "Rosie, start the Navigation and Follow Me task": "navigation_follow",
            "Start the Restaurant task!": "restaurant",
            "Rosie start the personal recognition test": "personal_recognition",
            "Begin object recognition and manipulation": "object_manipulation",
            "Hey Rosie, start verbal interaction task": "verbal_interaction",
            "Can you start the Restaurant task?": "restaurant",
            "Rosie, start GPSR": "gpsr",
            "Rosie, start laundry": "laundry",
            "Rosie, start human assisted": "human_assisted",
            "Rosie, start human": "human",
        }
        for phrase, expected in examples.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_procedure_command(phrase), ("start", expected))

    def test_task_stop_and_status_commands(self):
        for phrase in ("Rosie, stop the task", "cancel current task", "Stop the procedure!"):
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_procedure_command(phrase), ("stop", None))
        self.assertEqual(parse_procedure_command("Rosie, what task are you doing?"), ("status", None))

    def test_unrelated_speech_cannot_activate_procedure(self):
        for phrase in ("I'd like two bottles", "Please start cooking", "Do not start restaurant",
                       "Rosie, go to the kitchen", "Restaurant"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(parse_procedure_command(phrase))
        self.assertIsNone(parse_procedure_command(None))

    def test_start_only_selects_procedure(self):
        p = ProcedureActivation()
        accepted, message = p.start("restaurant")
        self.assertTrue(accepted)
        self.assertIn("not connected yet", message)
        self.assertEqual(p.active, "restaurant")

    def test_connected_start_uses_one_consistent_polite_acknowledgement(self):
        for name, title in PROCEDURES.items():
            with self.subTest(name=name):
                activation = ProcedureActivation()
                accepted, message = activation.start(name, execution_connected=True)
                self.assertTrue(accepted)
                self.assertEqual(message, f"Sure, I'm starting the {title} task.")
                self.assertNotIn("completed", message.lower())

    def test_rejected_and_disconnected_start_does_not_claim_execution(self):
        activation = ProcedureActivation()
        accepted, message = activation.start("restaurant", robot_busy=True,
                                              execution_connected=True)
        self.assertFalse(accepted)
        self.assertNotIn("Sure", message)
        accepted, message = activation.start("restaurant", execution_connected=False)
        self.assertTrue(accepted)
        self.assertIn("not connected yet", message)
        self.assertNotIn("Sure", message)

    def test_no_queue_or_double_start(self):
        p = ProcedureActivation()
        p.start("restaurant")
        self.assertFalse(p.start("navigation_follow")[0])
        self.assertFalse(p.start("restaurant")[0])
        self.assertEqual(p.active, "restaurant")

    def test_rejects_unknown_and_busy(self):
        p = ProcedureActivation()
        self.assertFalse(p.start("unknown")[0])
        self.assertFalse(p.start("restaurant", robot_busy=True)[0])
        self.assertIsNone(p.active)

    def test_stop_clears_selection_only_when_idle(self):
        p = ProcedureActivation()
        p.start("restaurant")
        self.assertTrue(p.request_stop()[0])
        self.assertIsNone(p.active)
        self.assertTrue(p.start("personal_recognition")[0])

    def test_busy_cancel_must_be_accepted(self):
        p = ProcedureActivation()
        p.start("restaurant")
        self.assertFalse(p.request_stop(robot_busy=True, cancel_accepted=False)[0])
        self.assertEqual(p.active, "restaurant")
        self.assertFalse(p.stop_pending)

    def test_busy_stop_stays_locked_until_result(self):
        p = ProcedureActivation()
        p.start("restaurant")
        self.assertTrue(p.request_stop(robot_busy=True, cancel_accepted=True)[0])
        self.assertTrue(p.stop_pending)
        self.assertFalse(p.start("personal_recognition")[0])
        self.assertFalse(p.confirm_stopped(robot_busy=True))
        self.assertFalse(p.confirm_stopped(robot_busy=False))
        self.assertTrue(p.confirm_stopped(robot_busy=False, result_confirmed=True))
        self.assertIsNone(p.active)
        self.assertTrue(p.start("personal_recognition")[0])

    def test_cannot_request_stop_twice(self):
        p = ProcedureActivation()
        p.start("restaurant")
        p.request_stop(robot_busy=True, cancel_accepted=True)
        self.assertFalse(p.request_stop(robot_busy=True, cancel_accepted=True)[0])

    def test_complete_requires_idle_robot(self):
        p = ProcedureActivation()
        p.start("restaurant")
        self.assertFalse(p.complete(robot_busy=True))
        self.assertEqual(p.active, "restaurant")
        self.assertTrue(p.complete(robot_busy=False))
        self.assertIsNone(p.active)

    def test_cannot_complete_cancel_pending(self):
        p = ProcedureActivation()
        p.start("restaurant")
        p.request_stop(robot_busy=True, cancel_accepted=True)
        self.assertFalse(p.complete())

    def test_status(self):
        p = ProcedureActivation()
        self.assertIn("No competition task", p.status())
        p.start("restaurant")
        self.assertIn("Restaurant", p.status())
        p.request_stop(robot_busy=True, cancel_accepted=True)
        self.assertIn("stop safely", p.status())

    def test_stop_when_idle(self):
        self.assertFalse(ProcedureActivation().request_stop()[0])


class FakeNode:
    def __init__(self, name):
        self.services = {}
        self.publisher = Mock()

    def create_publisher(self, *args):
        return self.publisher

    def create_subscription(self, *args):
        return Mock()

    def create_service(self, service_type, name, callback):
        self.services[name] = callback
        return Mock()

    def get_logger(self):
        return Mock()


class String:
    def __init__(self, data=""):
        self.data = data


class TestProcedureNode(unittest.TestCase):
    def test_human_no_longer_opens_a_doorbell_window(self):
        import json
        from test_human_executor import Rig
        r = Rig()
        self.node.human_executor = r.executor
        self.node._speech_busy = False
        assert r.executor.start()
        self.node._publish_doorbell_window()
        assert not self.node.doorbell_window.token
        r.finish_preparation()
        self.node._publish_doorbell_window()
        assert not self.node.doorbell_window.token
        event = dict(token='old', captured_at=0, label='Doorbell', score=0.9)
        self.node._handle_doorbell(String(data=json.dumps(event)))
        assert [call[0] for call in r.nav.calls] == [('human',), ('Reception',)]
        assert not r.approach.calls
        self.pipeline.processar_texto.assert_not_called()

    def test_human_assisted_routes_answers_stop_and_finish_under_its_own_name(self):
        node = self.configured_node_for_announcements()
        node.human_executor.answer = Mock()
        node.human_executor.request_cancel = Mock()
        assert node.start_procedure('human_assisted')[0]
        assert node.human_executor.procedure.assisted_bag
        node._speech_finished(String(data=node.human_executor.procedure.speech))
        node.handle_text(SimpleNamespace(data='bag loaded'))
        node.human_executor.answer.assert_called_once_with('bag loaded')
        node.handle_text(SimpleNamespace(data='stop human assisted'))
        node.human_executor.request_cancel.assert_called_once()
        assert node.procedures.stop_pending
        node._finish_report = Mock()
        node._human_finished('cancelled')
        assert node.procedures.active is None
        node._finish_report.assert_called_once_with('human_assisted', 'cancelled')
        self.pipeline.processar_texto.assert_not_called()

    def test_removed_reception_commands_do_not_dispatch_actions_or_qwen(self):
        for task in ('reception', 'guest reception', 'stationary reception', 'your reception'):
            with self.subTest(task=task):
                self.node.handle_text(SimpleNamespace(data='start ' + task))
                self.assertIsNone(self.node.procedures.active)
        for name in ('hri_reception', 'hri_guest_reception', 'hri_stationary_reception'):
            self.assertNotIn(name, PROCEDURES)
            self.assertNotIn('/rosie/interaction/start_' + name, self.node.services)
        self.pipeline.processar_texto.assert_not_called()
        self.nav.send_request.assert_not_called()
        self.vision.send_register_request.assert_not_called()
        self.vision.send_follow_request.assert_not_called()
        self.manip.send_pick_request.assert_not_called()

    def setUp(self):
        self.nav = Mock()
        self.vision = Mock()
        self.manip = Mock()
        for requester in (self.nav, self.vision, self.manip):
            requester.is_active.return_value = False
        nav = ModuleType('rosie_interaction.navigation_request')
        nav.NavigationRequester = Mock(return_value=self.nav)
        vision = ModuleType('rosie_interaction.vision_request')
        vision.VisionRequester = Mock(return_value=self.vision)
        manipulation = ModuleType('rosie_interaction.manipulation_request')
        manipulation.ManipulationRequester = Mock(return_value=self.manip)
        pipeline = ModuleType('rosie_interaction.interaction_pipeline')
        pipeline.processar_texto = Mock(return_value=None)
        self.pipeline = pipeline
        rclpy = ModuleType('rclpy')
        rclpy_node = ModuleType('rclpy.node')
        rclpy_node.Node = FakeNode
        msgs = ModuleType('std_msgs.msg')
        msgs.String = String
        trigger = ModuleType('std_srvs.srv')
        trigger.Trigger = SimpleNamespace
        reporting = ModuleType('rosie_interaction.reporting')
        reporting.ReportRecorder = Mock(return_value=Mock())
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy, 'rclpy.node': rclpy_node,
            'std_msgs': ModuleType('std_msgs'), 'std_msgs.msg': msgs,
            'std_srvs': ModuleType('std_srvs'), 'std_srvs.srv': trigger,
            'rosie_interaction.navigation_request': nav,
            'rosie_interaction.vision_request': vision,
            'rosie_interaction.manipulation_request': manipulation,
            'rosie_interaction.interaction_pipeline': pipeline,
            'rosie_interaction.reporting': reporting,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'interaction_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.procedure_node_test_local', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = module.InteractionNode()
        self.node.navigation_follow_executor.door = ConfirmedAction()
        self.node.security_inspection_executor.door = ConfirmedAction()
        self.node.gpsr_session.door = ConfirmedAction()
        # Restaurant needs a real configured bar destination before it can run.
        self.node.get_parameter = lambda name: SimpleNamespace(value={"restaurant.bar_location": "kitchen_bar", "personal_recognition.approach_distance": 1.0}.get(name, ""))
        self.vision.send_approach_request.return_value = True

    def test_all_start_services_exist(self):
        for name in PROCEDURES:
            self.assertIn(f'/rosie/interaction/start_{name}', self.node.services)
        self.assertIn('/rosie/interaction/stop_procedure', self.node.services)

    def test_button_subscription_uses_its_own_topic_with_depth_one(self):
        with patch.object(FakeNode, 'create_subscription', return_value=Mock()) as subscribe:
            node = self.configured_node_for_announcements()
        calls = [c.args for c in subscribe.call_args_list
                 if c.args[1] == '/rosie/interaction/start_task']
        assert len(calls) == 1
        assert calls[0][2] == node.handle_start_task
        assert calls[0][3] == 1

    def test_button_starts_assisted_once_without_nlu(self):
        node = self.configured_node_for_announcements()
        node.human_executor.start = Mock(wraps=node.human_executor.start)
        node.handle_start_task(String('human_assisted'))
        assert node.procedures.active == 'human_assisted'
        assert node.human_executor.procedure.assisted_bag
        node.handle_start_task(String('human_assisted'))
        node.handle_start_task(String('human'))
        node.human_executor.start.assert_called_once()
        assert node.procedures.active == 'human_assisted'
        self.pipeline.processar_texto.assert_not_called()

    def test_button_rejects_free_text_answers_stop_and_unknown_identifiers(self):
        self.node.start_procedure = Mock()
        self.node.handle_text = Mock()
        for value in ('', '   ', 'stop', 'cancel', 'start human', 'Rosie, start human',
                      'my name is Oliver', 'bag loaded', 'go to kitchen', 'missing', None):
            self.node.handle_start_task(String(value))
        self.node.start_procedure.assert_not_called()
        self.node.handle_text.assert_not_called()
        self.pipeline.processar_texto.assert_not_called()

    def test_button_drops_speaking_stale_and_busy_requests_without_replay(self):
        node = self.node
        node.start_procedure = Mock(return_value=(True, 'started'))
        node._speech_busy = True
        node.handle_start_task(String('human'))
        node._speech_busy = False
        node._speech_cutoff_ns = 100
        node.handle_start_task(String('human'), SimpleNamespace(source_timestamp=99))
        node._inference = SimpleNamespace(pending=object(), recovering=False)
        node.handle_start_task(String('human'))
        node._inference.pending = None
        node.start_procedure.assert_not_called()
        node.handle_start_task(String('human'), SimpleNamespace(source_timestamp=101))
        node.start_procedure.assert_called_once_with('human')

    def test_button_start_checks_physical_busy_lock(self):
        node = self.configured_node_for_announcements()
        node.task_controller.is_busy = Mock(return_value=True)
        node.human_executor.start = Mock()
        node.handle_start_task(String('human_assisted'))
        assert node.procedures.active is None
        node.human_executor.start.assert_not_called()

    def test_laundry_arrival_only_then_releases_task_selection(self):
        node = self.configured_node_for_announcements()
        node.handle_text(SimpleNamespace(data='start laundry'))
        self.assertEqual(node.procedures.active, 'laundry')
        node._speech_finished(String(data=node.laundry_executor.pending_speech))
        self.assertEqual(self.nav.send_request.call_args.args[0], 'Entrance')
        node.handle_text(SimpleNamespace(data='Go to the kitchen'))
        self.pipeline.processar_texto.assert_not_called()
        self.nav.send_request.assert_called_once()
        self.nav.send_request.call_args.kwargs['on_finished'](True)
        node._speech_finished(String(data=node.laundry_executor.pending_speech))
        self.assertEqual(self.nav.send_request.call_args.args[0], 'laundry')
        self.nav.send_request.call_args.kwargs['on_finished'](True)
        self.assertEqual(node.procedures.active, 'laundry')
        node._speech_finished(String(data=node.laundry_executor.pending_speech))
        self.assertIsNone(node.procedures.active)
        self.assertEqual(self.nav.send_request.call_count, 2)

    def test_laundry_stop_during_start_does_not_dispatch_navigation(self):
        node = self.configured_node_for_announcements()
        node.handle_text(SimpleNamespace(data='start laundry'))
        node.handle_text(SimpleNamespace(data='stop laundry'))
        self.assertTrue(node.procedures.stop_pending)
        node._speech_finished(String(data=node.laundry_executor.pending_speech))
        node._speech_finished(String(data=node.laundry_executor.pending_speech))
        self.assertIsNone(node.procedures.active)
        self.nav.send_request.assert_not_called()

    def test_gpsr_routes_only_to_planning_then_restores_normal_interaction(self):
        node = self.configured_node_for_announcements()
        node.handle_text(SimpleNamespace(data='start GPSR'))
        self.assertEqual(node.procedures.active, 'gpsr')
        node._speech_finished(String(data=node.gpsr_session.pending_speech))
        self.assertEqual(self.nav.send_request.call_args.args[0], 'Entrance')
        self.nav.send_request.call_args.kwargs['on_finished'](True)
        node._speech_finished(String(data=node.gpsr_session.pending_speech))
        self.assertEqual(self.nav.send_request.call_args.args[0], 'StartHuman')
        self.nav.send_request.call_args.kwargs['on_finished'](True)
        node._speech_finished(String(data=node.gpsr_session.pending_speech))
        self.nav.send_request.reset_mock()
        node.gpsr_session.answer = Mock(return_value=True)
        node.handle_text(SimpleNamespace(data='Go to the kitchen and count forks'))
        node.gpsr_session.answer.assert_called_once_with('Go to the kitchen and count forks')
        self.pipeline.processar_texto.assert_not_called()
        self.nav.send_request.assert_not_called()
        self.vision.send_count_object_request.assert_not_called()
        self.manip.send_pick_request.assert_not_called()
        accepted, _ = node.stop_procedure()
        self.assertTrue(accepted)
        self.assertEqual(node.procedures.active, 'gpsr')  # Closing announcement still pending.
        node._speech_finished(String(data=node.gpsr_session.pending_speech))
        self.assertIsNone(node.procedures.active)
        self.assertFalse(node.procedures.stop_pending)
        node.handle_text(SimpleNamespace(data='Go to the kitchen'))
        self.pipeline.processar_texto.assert_called_once()

    def test_personal_starts_without_a_named_map_point(self):
        def parameter(name):
            self.assertEqual(name, 'personal_recognition.approach_distance')
            return SimpleNamespace(value=1.25)
        self.node.get_parameter = parameter
        accepted, _ = self.node.start_procedure('personal_recognition')
        self.assertTrue(accepted)
        self.assertEqual(self.node.personal_recognition_executor.approach_distance, 1.25)
        self.nav.send_request.assert_not_called()

    def test_personal_rejects_invalid_approach_distance_before_start(self):
        self.node.get_parameter = lambda name: SimpleNamespace(value=float('nan'))
        accepted, _ = self.node.start_procedure('personal_recognition')
        self.assertFalse(accepted)
        self.assertIsNone(self.node.procedures.active)

    def configured_node_for_announcements(self):
        node = type(self.node)()
        node.navigation_follow_executor.door = ConfirmedAction()
        node.security_inspection_executor.door = ConfirmedAction()
        node.gpsr_session.door = ConfirmedAction()
        node.laundry_executor.door = ConfirmedAction()
        node.pick_and_place_executor.door = ConfirmedAction()
        node.object_recognition_executor.search = SimpleNamespace(active=False)
        node.object_recognition_executor.catalog = SimpleNamespace(status='provisional', source='Test')
        # Separate speech from the other publishers shared by FakeNode.
        node.speech_publisher = Mock()
        values = {
            'human.start_location': 'human', 'human.living_room': 'TvRoom',
            'human.reception_location': 'Reception',
            'gpsr.start_location': 'Start', 'gpsr.entrance_location': 'Entrance',
            'gpsr.command_location': 'StartHuman',
            'laundry.start_location': 'Start', 'laundry.entrance_location': 'Entrance',
            'laundry.destination_location': 'laundry',
            'pick_and_place.start_location': 'Start',
            'pick_and_place.entrance_location': 'Entrance',
            'pick_and_place.destination_location': 'kitchen table',
            'security_inspection.start_location': 'Start',
            'security_inspection.entrance_location': 'Entrance',
            'security_inspection.exit_location': 'Exit',
            'security_inspection.secure_location': 'Secure',
            'navigation_follow.entrance_location': 'entrance',
            'navigation_follow.waypoint_1': 'wp1',
            'navigation_follow.waypoint_2': 'wp2',
            'navigation_follow.exit_location': 'exit',
            'object_manipulation.collection_location': 'kitchen',
            'object_manipulation.delivery_target': 'table',
            'restaurant.bar_location': 'kitchen_bar',
            'personal_recognition.approach_distance': 1.0,
        }
        node.get_parameter = lambda name: SimpleNamespace(value=values.get(name, ''))
        from rosie_interaction.human_procedure import HumanProcedure, CAPABILITIES
        human = HumanProcedure(node.say, Mock(), node._human_finished, Mock(), capabilities=CAPABILITIES,
                               on_started=node._human_started)
        node.human_executor = SimpleNamespace(ready=lambda: True, procedure=human,
                                              configure_mode=lambda mode: setattr(human, "assisted_bag", mode) or True,
                                              start=lambda *args: human.start(),
                                              answer=human.answer,
                                              speech_finished=human.speech_finished)
        self.nav.send_request.return_value = True
        self.vision.send_approach_request.return_value = True
        return node

    @staticmethod
    def start_announcement(name):
        if name == 'pick_and_place':
            from rosie_interaction.pick_and_place_executor import PickAndPlaceExecutor
            return PickAndPlaceExecutor.entry_start
        if name == 'laundry':
            from rosie_interaction.laundry_executor import ENTRY_START
            return ENTRY_START
        if name == 'gpsr':
            from rosie_interaction.gpsr_service_executor import ENTRY_START
            return ENTRY_START
        if name in ('human', 'human_assisted'):
            return "I'll go to human to prepare."
        if name == 'security_inspection':
            return 'The safety inspection procedure has started. I\'m waiting for the entrance door to open.'
        if name == 'verbal_interaction':
            return 'Starting Verbal Interaction. Ready for six questions.'
        return f"Sure, I'm starting the {PROCEDURES[name]} task."

    def test_all_tasks_announce_once_from_service_voice_and_topic(self):
        for route in ('service', 'voice', 'topic'):
            for name, title in PROCEDURES.items():
                with self.subTest(route=route, name=name):
                    node = self.configured_node_for_announcements()
                    expected = self.start_announcement(name)
                    if route == 'service':
                        result = node.services[f'/rosie/interaction/start_{name}'](
                            None, SimpleNamespace())
                        self.assertTrue(result.success)
                        self.assertEqual(result.message, expected)
                    elif route == 'topic':
                        node.handle_start_task(String(name))
                    else:
                        node.handle_text(SimpleNamespace(data=f'start the {title} task'))
                    self.assertEqual(node.procedures.active, name)
                    speech = node.speech_publisher.publish
                    speech.assert_called_once()
                    self.assertEqual(speech.call_args.args[0].data, expected)
        self.pipeline.processar_texto.assert_not_called()

    def test_repeated_service_start_warns_instead_of_reannouncing_success(self):
        for name in PROCEDURES:
            with self.subTest(name=name):
                node = self.configured_node_for_announcements()
                callback = node.services[f'/rosie/interaction/start_{name}']
                self.assertTrue(callback(None, SimpleNamespace()).success)
                result = callback(None, SimpleNamespace())
                self.assertFalse(result.success)
                self.assertIn('already selected', result.message)
                spoken = [call.args[0].data for call in
                          node.speech_publisher.publish.call_args_list]
                self.assertEqual(spoken, [self.start_announcement(name), result.message])
                self.assertEqual(node.procedures.active, name)

    def test_start_failures_are_spoken_without_success_announcement(self):
        for route in ('service', 'voice'):
            for name, title in PROCEDURES.items():
                with self.subTest(route=route, name=name):
                    node = self.configured_node_for_announcements()
                    if name == 'object_recognition':
                        node.object_recognition_executor.catalog = None
                    elif name in ('human', 'human_assisted'):
                        node.human_executor.start = Mock(return_value=False)
                    elif name == 'gpsr':
                        node.gpsr_session.start = Mock(return_value=False)
                    elif name in ('laundry', 'pick_and_place'):
                        getattr(node, name + '_executor').start = Mock(return_value=False)
                    elif name == 'security_inspection':
                        node.security_inspection_executor.start = Mock(return_value=False)
                    elif name == 'object_manipulation':
                        node.object_manipulation_executor.procedure.start = Mock(return_value=False)
                    elif name == 'navigation_follow':
                        self.nav.send_request.return_value = False
                    elif name in ('restaurant', 'restaurant_assisted'):
                        self.vision.send_approach_request.return_value = False
                    elif name == 'personal_recognition':
                        node.personal_recognition_executor.procedure.start = Mock(return_value=False)
                    else:
                        node.verbal_session.start = Mock(return_value=False)
                    if route == 'service':
                        result = node.services[f'/rosie/interaction/start_{name}'](
                            None, SimpleNamespace())
                        self.assertFalse(result.success)
                    else:
                        node.handle_text(SimpleNamespace(data=f'start the {title} task'))
                    spoken = [call.args[0].data for call in
                              node.speech_publisher.publish.call_args_list]
                    self.assertTrue(spoken)
                    self.assertNotIn(self.start_announcement(name), spoken)
                    self.assertIsNone(node.procedures.active)

    def test_both_restaurant_modes_require_customer_registration_and_bar_return(self):
        self.assertTrue(self.node.restaurant_executor.register_customers)
        self.assertTrue(self.node.restaurant_executor.procedure.return_to_bar)
        self.assertIs(self.node.restaurant_assisted_executor, self.node.restaurant_executor)

    def test_assisted_service_starts_distinct_mode_without_manipulation(self):
        answer = self.node.services['/rosie/interaction/start_restaurant_assisted'](None, SimpleNamespace())
        self.assertTrue(answer.success)
        self.assertEqual(self.node.procedures.active, 'restaurant_assisted')
        self.assertTrue(self.node.restaurant_executor.assisted)
        self.manip.send_pick_request.assert_not_called()
        self.manip.send_place_request.assert_not_called()

    def test_assisted_handover_answer_skips_qwen(self):
        self.node.procedures.active = 'restaurant_assisted'
        self.node.restaurant_executor.awaiting_response = True
        self.node.restaurant_executor.answer_received = Mock(return_value=True)
        self.node.handle_text(SimpleNamespace(data='Yes, Rosie'))
        self.node.restaurant_executor.answer_received.assert_called_once_with('Yes, Rosie')
        self.pipeline.processar_texto.assert_not_called()

    def test_restaurant_uses_existing_shared_navigation_requester(self):
        self.assertIs(self.node.restaurant_executor.navigation, self.nav)

    def test_restaurant_uses_existing_shared_manipulation_requester(self):
        self.assertIs(self.node.restaurant_executor.manipulation, self.manip)

    def test_production_restaurant_forces_fixed_tray_and_no_legacy_auto_pick(self):
        self.assertTrue(self.node.restaurant_executor.tray_mode)
        self.assertFalse(self.node.restaurant_executor.auto_pick)
        self.assertFalse(self.node.restaurant_executor.tray_loading_enabled)
        self.assertIsNone(self.node.restaurant_executor.tray_transfer)

    def test_restaurant_auto_pick_disabled_by_default(self):
        self.assertFalse(self.node.restaurant_executor.auto_pick)
        self.assertFalse(self.node.restaurant_executor.pick_allow_base_motion)
        self.assertEqual(self.node.restaurant_executor.pick_class_map, {})

    def test_restaurant_stop_during_pick_waits_for_terminal_action_result(self):
        accepted, _ = self.node.procedures.start(
            'restaurant', execution_connected=True)
        self.assertTrue(accepted)
        executor = self.node.restaurant_executor
        executor.active = True
        executor.procedure.state = 'collecting_order'
        executor.expected_pick_item = 'bottle'
        executor.expected_pick_class = 'bottle'
        self.manip.is_active.return_value = True
        self.manip.cancel_current.return_value = True
        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(executor.procedure.state, 'cancelling')
        self.manip.cancel_current.assert_called()
        self.manip.is_active.return_value = False
        executor._pick_finished('cancelled', SimpleNamespace(
            success=False, holding='', object_name='', error_code='canceled'))
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_restaurant_uncertain_pick_keeps_global_selection_locked(self):
        self.node.procedures.start('restaurant', execution_connected=True)
        executor = self.node.restaurant_executor
        executor.active = True
        executor.pick_result_unknown = True
        executor.procedure.state = 'manual_recovery'
        accepted, message = self.node.stop_procedure()
        self.assertFalse(accepted)
        self.assertIn('recovery', message)
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.node.reporting.export_completed_reports.assert_not_called()

    def test_restaurant_stopping_with_collected_load_requires_manual_safety(self):
        self.node.procedures.start('restaurant', execution_connected=True)
        executor = self.node.restaurant_executor
        executor.active = True
        executor.procedure.state = 'ready_to_return_customer'
        self.manip.held_object_name = 'bottle'
        accepted, _ = self.node.stop_procedure()
        self.assertFalse(accepted)
        self.assertEqual(executor.procedure.state, 'manual_recovery')
        self.assertEqual(self.node.procedures.active, 'restaurant')

    def test_restaurant_cancel_during_bar_return_releases_after_result(self):
        accepted, _ = self.node.procedures.start(
            'restaurant', execution_connected=True)
        self.assertTrue(accepted)
        executor = self.node.restaurant_executor
        executor.active = True
        executor.procedure.state = 'navigating_to_bar'
        self.nav.is_active.return_value = True
        self.nav.cancel_current.return_value = True

        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.node.reporting.export_completed_reports.assert_not_called()

        self.nav.is_active.return_value = False
        executor._bar_navigation_finished(False)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_restaurant_service_dispatches_approach_only(self):
        answer = self.node.services['/rosie/interaction/start_restaurant'](None, SimpleNamespace())
        self.assertTrue(answer.success)
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.vision.send_approach_request.assert_called_once()
        self.nav.send_request.assert_not_called()
        self.vision.send_register_request.assert_not_called()
        self.manip.send_pick_request.assert_not_called()

    def test_voice_selects_without_nlu(self):
        self.node.handle_text(SimpleNamespace(data='start the restaurant task'))
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.pipeline.processar_texto.assert_not_called()

    def test_procedure_blocks_unrelated_command(self):
        self.node.handle_text(SimpleNamespace(data='start the restaurant task'))
        self.node.handle_text(SimpleNamespace(data='go to the kitchen'))
        self.pipeline.processar_texto.assert_not_called()

    def test_restaurant_response_is_routed_without_qwen_when_awaiting_answer(self):
        self.node.procedures.active = "restaurant"
        self.node.restaurant_executor.awaiting_response = True
        self.node.restaurant_executor.answer_received = Mock(return_value=True)
        self.node.handle_text(SimpleNamespace(data="two bottles"))
        self.node.restaurant_executor.answer_received.assert_called_once_with("two bottles")
        self.pipeline.processar_texto.assert_not_called()

    def test_speech_finished_is_forwarded_to_restaurant(self):
        self.node.restaurant_executor.speech_finished = Mock()
        self.node._speech_finished(SimpleNamespace(data="Is that correct?"))
        self.node.restaurant_executor.speech_finished.assert_called_once_with("Is that correct?")

    def test_no_procedure_preserves_normal_interaction(self):
        self.node.handle_text(SimpleNamespace(data='go to the kitchen'))
        self.pipeline.processar_texto.assert_called_once()

    def test_conflicting_procedure_is_rejected(self):
        self.node.handle_text(SimpleNamespace(data='start the restaurant task'))
        answer = self.node.services['/rosie/interaction/start_navigation_follow'](None, SimpleNamespace())
        self.assertFalse(answer.success)
        self.assertEqual(self.node.procedures.active, 'restaurant')

    def test_manual_approach_blocked_during_procedure(self):
        self.node.start_procedure('restaurant')
        answer = self.node.start_approach(None, SimpleNamespace())
        self.assertFalse(answer.success)
        self.vision.send_approach_request.assert_called_once()

    def test_stop_does_not_cancel_unrelated_robot_action(self):
        self.nav.is_active.return_value = True
        self.node.stop_procedure()
        self.nav.cancel_current.assert_not_called()

    def test_stop_safely_when_active_action_exists(self):
        self.node.start_procedure('restaurant')
        self.nav.is_active.return_value = True
        self.nav.cancel_current.return_value = True
        answer = self.node.services['/rosie/interaction/stop_procedure'](None, SimpleNamespace())
        self.assertTrue(answer.success)
        self.assertTrue(self.node.procedures.stop_pending)
        self.nav.is_active.return_value = False
        self.node.procedure_status_service_callback(None, SimpleNamespace())
        self.assertTrue(self.node.procedures.stop_pending)
        # Only a final Action result from the future executor may release it.
        self.assertTrue(self.node.procedures.confirm_stopped(result_confirmed=True))
        self.assertIsNone(self.node.procedures.active)

    def test_accepted_restaurant_start_announces_once_without_result_claim(self):
        accepted, message = self.node.start_procedure("restaurant")
        self.assertTrue(accepted)
        self.assertEqual(message, "Sure, I'm starting the Restaurant task.")
        spoken = [call.args[0].data
                  for call in self.node.speech_publisher.publish.call_args_list]
        # FakeNode shares a publisher across topics; 'false' belongs to
        # /expect_response, not the speech output.
        self.assertEqual(spoken[-1], message)
        self.assertEqual(spoken.count(message), 1)
        self.assertTrue(self.node.restaurant_executor.active)

    def test_personal_start_uses_same_acknowledgement(self):
        accepted, message = self.node.start_procedure("personal_recognition")
        self.assertTrue(accepted)
        self.assertEqual(message, "Sure, I'm starting the Personal Recognition task.")
        spoken = [call.args[0].data
                  for call in self.node.speech_publisher.publish.call_args_list]
        self.assertEqual(spoken[-1], message)
        self.assertEqual(spoken.count(message), 1)
        self.assertTrue(self.node.personal_recognition_executor.active)

    def test_unconfigured_start_has_no_positive_confirmation(self):
        self.node.get_parameter = lambda name: SimpleNamespace(value="")
        accepted, message = self.node.start_procedure("restaurant")
        self.assertFalse(accepted)
        self.assertIn("Configure", message)
        spoken = [call.args[0].data
                  for call in self.node.speech_publisher.publish.call_args_list]
        self.assertEqual(spoken, [message])
        self.assertFalse(any("Sure" in text for text in spoken))

    def test_navigation_start_friendly_confirmation_does_not_report_arrival(self):
        self.configure_navigation_follow()
        accepted, message = self.node.start_procedure("navigation_follow")
        self.assertTrue(accepted)
        self.assertEqual(message,
                         "Sure, I'm starting the Navigation and Follow Me task.")
        self.nav.send_request.assert_called_once()
        self.assertNotIn("reached", message.lower())

    def test_object_start_friendly_confirmation_does_not_report_pickup(self):
        values = {"object_manipulation.collection_location": "kitchen",
                  "object_manipulation.delivery_target": "table"}
        self.node.get_parameter = lambda name: SimpleNamespace(value=values[name])
        self.nav.send_request.return_value = True
        accepted, message = self.node.start_procedure("object_manipulation")
        self.assertTrue(accepted)
        self.assertEqual(message,
                         "Sure, I'm starting the Object Recognition and Manipulation task.")
        self.nav.send_request.assert_not_called()
        self.node._speech_finished(SimpleNamespace(data=message))
        self.nav.send_request.assert_called_once()
        self.manip.send_pick_request.assert_not_called()

    def test_restaurant_requires_configured_bar_before_approach(self):
        self.node.get_parameter = lambda name: SimpleNamespace(value="")
        accepted, message = self.node.start_procedure('restaurant')
        self.assertFalse(accepted)
        self.assertIn('bar location', message)
        self.assertIsNone(self.node.procedures.active)
        self.vision.send_approach_request.assert_not_called()

    def test_restaurant_voice_starts_vision_action_without_qwen(self):
        self.node.handle_text(SimpleNamespace(data='Rosie, start the Restaurant task'))
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.vision.send_approach_request.assert_called_once()
        self.pipeline.processar_texto.assert_not_called()
        self.assertIn('waiting_for_customer', self.node._procedure_status())

    def test_restaurant_result_prepares_table_but_not_an_order(self):
        self.node.start_procedure('restaurant')
        kwargs = self.vision.send_approach_request.call_args.kwargs
        kwargs['on_feedback'](7)
        self.assertEqual(self.node.restaurant_executor.procedure.state,
                         'approaching_customer')
        kwargs['on_finished'](True, 7, False)
        procedure = self.node.restaurant_executor.procedure
        self.assertEqual(procedure.state, 'ready_to_register_table')
        self.assertEqual(procedure.customer['id'], 'track:7')
        self.assertEqual(procedure.customer['table_location'], '')
        self.assertEqual(procedure.customer['order'], [])
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.node.reporting.export_completed_reports.assert_not_called()

    def test_restaurant_failure_releases_selection_and_exports_report(self):
        self.node.start_procedure('restaurant')
        callback = self.vision.send_approach_request.call_args.kwargs['on_finished']
        callback(False, -1, False)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()
        self.assertEqual(self.node.restaurant_executor.procedure.state, 'failed')

    def test_restaurant_stop_waits_for_final_action_result(self):
        self.node.start_procedure('restaurant')
        callback = self.vision.send_approach_request.call_args.kwargs['on_finished']
        self.vision.is_active.return_value = True
        self.vision.cancel_current.return_value = True
        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(self.node.restaurant_executor.procedure.state, 'cancelling')
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.assertTrue(self.vision.cancel_approach.called)
        self.vision.is_active.return_value = False
        callback(False, -1, True)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_restaurant_abort_does_not_fake_success(self):
        self.node.start_procedure('restaurant')
        callback = self.vision.send_approach_request.call_args.kwargs['on_finished']
        callback(False, 4, False)
        self.assertIsNone(self.node.procedures.active)
        self.assertEqual(self.node.restaurant_executor.procedure.state, 'failed')
        self.node.reporting.export_completed_reports.assert_called_once()

    def configure_navigation_follow(self):
        values = {
            "navigation_follow.waypoint_1": "wp1",
            "navigation_follow.entrance_location": "entrance",
            "navigation_follow.waypoint_2": "hallway",
            "navigation_follow.exit_location": "exit",
        }
        self.node.get_parameter = lambda name: SimpleNamespace(value=values[name])
        self.nav.send_request.return_value = True

    def test_navigation_follow_requires_named_waypoints(self):
        accepted, message = self.node.start_procedure('navigation_follow')
        self.assertFalse(accepted)
        self.assertIn('Configure waypoint', message)
        self.assertIsNone(self.node.procedures.active)
        self.nav.send_request.assert_not_called()

    def test_navigation_follow_service_starts_only_entrance(self):
        self.configure_navigation_follow()
        response = self.node.services['/rosie/interaction/start_navigation_follow'](
            None, SimpleNamespace()
        )
        self.assertTrue(response.success)
        self.assertEqual(self.node.procedures.active, 'navigation_follow')
        self.assertEqual(self.nav.send_request.call_args.args[0], 'entrance')
        self.assertEqual(self.nav.send_request.call_count, 1)
        self.assertIn('Stage: entering_arena', self.node._procedure_status())

    def test_navigation_follow_voice_starts_action_not_qwen(self):
        self.configure_navigation_follow()
        self.node.handle_text(SimpleNamespace(
            data='Rosie, start the Navigation and Follow Me task'
        ))
        self.nav.send_request.assert_called_once()
        self.pipeline.processar_texto.assert_not_called()

    def test_navigation_result_moves_to_waypoint_two_only_after_success(self):
        self.configure_navigation_follow()
        self.node.start_procedure('navigation_follow')
        callback = self.nav.send_request.call_args.kwargs['on_finished']
        callback(True)
        self.assertEqual(self.nav.send_request.call_args.args[0], 'wp1')
        self.nav.send_request.call_args.kwargs['on_finished'](True)
        self.assertEqual(self.nav.send_request.call_count, 3)
        self.assertEqual(self.nav.send_request.call_args.args[0], 'hallway')
        second = self.nav.send_request.call_args.kwargs['on_finished']
        second(True)
        self.assertEqual(self.node.navigation_follow_executor.procedure.state,
                         'waiting_for_operator')
        self.assertEqual(self.node.procedures.active, 'navigation_follow')
        self.node.reporting.export_completed_reports.assert_not_called()

    def arrive_at_waypoint_two(self):
        self.configure_navigation_follow()
        self.node.start_procedure('navigation_follow')
        first = self.nav.send_request.call_args.kwargs['on_finished']
        first(True)
        second = self.nav.send_request.call_args.kwargs['on_finished']
        second(True)
        self.nav.send_request.call_args.kwargs['on_finished'](True)

    def test_operator_introduction_is_handled_without_nlu_only_at_waypoint_two(self):
        self.arrive_at_waypoint_two()
        self.vision.send_register_request.return_value = True
        self.node.handle_text(SimpleNamespace(data="I'm Alice"))
        self.vision.send_register_request.assert_called_once()
        self.assertEqual(self.vision.send_register_request.call_args.args[0], "Alice")
        self.assertEqual(self.node.navigation_follow_executor.procedure.state,
                         'registering_operator')
        self.pipeline.processar_texto.assert_not_called()

    def test_registration_result_activates_follow_person(self):
        self.arrive_at_waypoint_two()
        self.vision.send_register_request.return_value = True
        self.vision.send_follow_request.return_value = True
        self.node.handle_text(SimpleNamespace(data="My name is Alice"))
        registration_result = self.vision.send_register_request.call_args.kwargs['on_finished']
        registration_result(True, 9)
        self.vision.send_follow_request.assert_called_once()
        self.assertEqual(self.vision.send_follow_request.call_args.args[0], 'Alice')
        follow_accepted = self.vision.send_follow_request.call_args.kwargs['on_accepted']
        follow_accepted()
        self.assertEqual(self.node.navigation_follow_executor.procedure.state, 'following')
        self.assertEqual(self.node.procedures.active, 'navigation_follow')
        self.node.reporting.export_completed_reports.assert_not_called()

    def test_operator_voice_stop_waits_for_follow_result_without_mapped_wp3(self):
        self.arrive_at_waypoint_two()
        self.vision.send_register_request.return_value = True
        self.vision.send_follow_request.return_value = True
        self.vision.stop_following.return_value = True
        self.node.handle_text(SimpleNamespace(data="I'm Alice"))
        registered = self.vision.send_register_request.call_args.kwargs['on_finished']
        registered(True, 9)
        self.vision.send_follow_request.call_args.kwargs['on_accepted']()
        self.node.handle_text(SimpleNamespace(data="Rosie, stop following me"))
        self.vision.stop_following.assert_called_once()
        self.assertEqual(self.node.navigation_follow_executor.procedure.state, 'stopping_follow')
        self.assertEqual(self.nav.send_request.call_count, 3)
        self.node.reporting.export_completed_reports.assert_not_called()
        stopped = self.vision.send_follow_request.call_args.kwargs['on_stopped']
        stopped(True)
        self.assertEqual(self.node.navigation_follow_executor.procedure.state, 'returning_to_waypoint_2')
        self.assertEqual(self.nav.send_request.call_count, 4)
        self.assertEqual(self.node.procedures.active, 'navigation_follow')
        self.assertEqual(self.nav.send_request.call_args.args[0], 'hallway')
        return_result = self.nav.send_request.call_args.kwargs['on_finished']
        return_result(True)
        self.assertEqual(self.nav.send_request.call_args.args[0], 'exit')
        exit_result = self.nav.send_request.call_args.kwargs['on_finished']
        exit_result(True)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()
        self.pipeline.processar_texto.assert_not_called()

    def test_unconfirmed_follow_stop_exits_with_failure_pdf(self):
        self.arrive_at_waypoint_two()
        self.vision.send_register_request.return_value = True
        self.vision.send_follow_request.return_value = True
        self.vision.stop_following.return_value = True
        self.node.handle_text(SimpleNamespace(data="I'm Alice"))
        self.vision.send_register_request.call_args.kwargs['on_finished'](True, 9)
        self.vision.send_follow_request.call_args.kwargs['on_accepted']()
        self.node.handle_text(SimpleNamespace(data="stop following me"))
        self.vision.send_follow_request.call_args.kwargs['on_stopped'](False)
        self.assertIsNone(self.node.procedures.active)
        self.assertEqual(self.nav.send_request.call_count, 3)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_registration_failure_exports_report_and_releases_selection(self):
        self.arrive_at_waypoint_two()
        self.vision.send_register_request.return_value = True
        self.node.handle_text(SimpleNamespace(data="I'm Alice"))
        registration_result = self.vision.send_register_request.call_args.kwargs['on_finished']
        registration_result(False, -1)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_operator_name_does_not_interrupt_navigation(self):
        self.configure_navigation_follow()
        self.node.start_procedure('navigation_follow')
        self.node.handle_text(SimpleNamespace(data="I'm Alice"))
        self.vision.send_register_request.assert_not_called()
        self.nav.send_request.assert_called_once()

    def test_cancel_registration_remains_locked_until_final_result(self):
        self.arrive_at_waypoint_two()
        self.vision.send_register_request.return_value = True
        self.node.handle_text(SimpleNamespace(data="I'm Alice"))
        registration_result = self.vision.send_register_request.call_args.kwargs['on_finished']
        self.vision.is_active.return_value = True
        self.vision.cancel_current.return_value = True
        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(self.node.procedures.active, 'navigation_follow')
        self.vision.is_active.return_value = False
        registration_result(False, -1)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_navigation_failure_clears_selection_and_exports_pdf(self):
        self.configure_navigation_follow()
        self.node.start_procedure('navigation_follow')
        callback = self.nav.send_request.call_args.kwargs['on_finished']
        callback(False)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()
        self.assertTrue(self.node.procedures.start('restaurant')[0])

    def test_navigation_cancel_keeps_selection_until_action_result(self):
        self.configure_navigation_follow()
        self.node.start_procedure('navigation_follow')
        callback = self.nav.send_request.call_args.kwargs['on_finished']
        self.nav.is_active.return_value = True
        self.nav.cancel_current.return_value = True
        stopped, message = self.node.stop_procedure()
        self.assertTrue(stopped)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertFalse(self.node.procedures.start('restaurant')[0])
        self.nav.is_active.return_value = False
        callback(False)
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_navigation_second_goal_not_sent_after_cancellation(self):
        self.configure_navigation_follow()
        self.node.start_procedure('navigation_follow')
        callback = self.nav.send_request.call_args.kwargs['on_finished']
        self.nav.is_active.return_value = True
        self.nav.cancel_current.return_value = True
        self.node.stop_procedure()
        self.nav.is_active.return_value = False
        callback(True)
        self.assertEqual(self.nav.send_request.call_count, 1)

    def test_status_is_available(self):
        response = self.node.services['/rosie/interaction/procedure_status'](None, SimpleNamespace())
        self.assertIn('No competition task', response.message)


if __name__ == '__main__':
    unittest.main()
