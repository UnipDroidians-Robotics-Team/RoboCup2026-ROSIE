"""Personal Recognition stage one: confirmed registration and timed wait."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import Mock, patch

from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor


class FakeVision:
    def __init__(self):
        self.requested = []
        self.callback = None
        self.busy = False
        self.cancel_calls = 0
        self.allow_register = True
        self.presence_callback = None
        self.presence_requests = 0

    def send_count_people_request(self, on_finished):
        self.presence_requests += 1
        self.busy = True
        self.presence_callback = on_finished
        return True

    def finish_presence(self, count=1, success=True):
        self.busy = False
        callback = self.presence_callback
        self.presence_callback = None
        callback(success, count)

    def send_register_request(self, name, on_finished):
        if not self.allow_register or self.busy:
            return False
        self.busy = True
        self.requested.append(name)
        self.callback = on_finished
        return True

    def finish(self, success=True, person_id=8):
        callback = self.callback
        self.callback = None
        self.busy = False
        callback(success, person_id)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return True


class TestPersonalRecognitionStageOne(unittest.TestCase):
    def setUp(self):
        self.time = 10.0
        self.vision = FakeVision()
        self.say = Mock()
        self.done = Mock()
        self.listen = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done, clock=lambda: self.time,
            on_listening_changed=self.listen
        )

    def greet(self):
        self.assertTrue(self.executor.start())
        self.assertEqual(self.vision.presence_requests, 0)
        self.time += 2.0
        self.executor.update()
        self.assertEqual(self.vision.presence_requests, 1)
        self.vision.finish_presence(1)
        self.assertTrue(self.executor.speech_finished("Hi! I'm Rosie. What's your name?"))
        self.assertTrue(self.executor.awaiting_name)

    def register(self):
        self.greet()
        self.assertTrue(self.executor.operator_arrived('Alice'))
        self.vision.finish(True, 8)

    def test_start_does_not_register_without_operator(self):
        self.assertTrue(self.executor.start())
        self.assertEqual(self.vision.requested, [])
        self.assertEqual(self.executor.procedure.state, 'registering')

    def test_rejects_unknown_operator_or_duplicate(self):
        self.greet()
        for name in ('', '   ', None):
            self.assertFalse(self.executor.operator_arrived(name))
        self.assertTrue(self.executor.operator_arrived(' Alice '))
        self.assertFalse(self.executor.operator_arrived('Bob'))
        self.assertEqual(self.vision.requested, ['Alice'])

    def test_result_does_not_start_wait_before_spoken_confirmation(self):
        self.register()
        self.assertEqual(self.executor.procedure.state, 'announcing_registration')
        self.assertIsNone(self.executor.procedure.wait_started_at)
        self.time += 30
        self.executor.update()
        self.assertIsNone(self.executor.procedure.wait_started_at)
        self.assertFalse(self.executor.speech_finished('I will start now'))
        self.assertIsNone(self.executor.procedure.wait_started_at)

    def test_matching_speech_completion_starts_exact_wait(self):
        self.register()
        self.time = 25
        self.assertTrue(self.executor.speech_finished("I've finished memorizing you, Alice!"))
        self.assertEqual(self.executor.procedure.wait_started_at, 25)
        self.assertEqual(self.executor.procedure.state, 'waiting')
        self.assertFalse(self.executor.speech_finished("I've finished memorizing you, Alice!"))
        self.time = 84.9
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'waiting')
        self.time = 85
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'ready_to_turn')
        self.assertTrue(self.executor.active)  # No unverified turn is started.
        self.done.assert_not_called()

    def test_no_turn_is_invented_and_announces_once(self):
        self.register()
        self.executor.speech_finished("I've finished memorizing you, Alice!")
        self.time = 73
        self.executor.update()
        self.executor.update()
        self.assertEqual(len([call for call in self.say.call_args_list
                              if 'turn interface' in call.args[0]]), 1)
        self.assertEqual(self.executor.procedure.state, 'ready_to_turn')

    def test_failed_registration_retries_and_never_announces_success(self):
        self.greet()
        self.executor.operator_arrived('Alice')
        self.vision.finish(False, -1)
        self.done.assert_not_called()
        self.assertTrue(self.executor.active)
        self.assertIsNone(self.executor.procedure.wait_started_at)

    def test_dispatch_failure_retries(self):
        self.greet()
        self.vision.allow_register = False
        self.assertFalse(self.executor.operator_arrived('Alice'))
        self.done.assert_not_called()
        self.assertTrue(self.executor.active)
        self.vision.allow_register = True
        self.assertTrue(self.executor.speech_finished(self.executor.pending_announcement))
        self.assertEqual(self.vision.requested, ['Alice'])
        self.vision.finish(True, 8)
        self.assertEqual(self.executor.procedure.state, 'announcing_registration')

    def test_cancel_before_operator_is_immediate(self):
        self.executor.start()
        self.assertTrue(self.executor.request_cancel())
        self.assertFalse(self.executor.active)
        self.done.assert_called_once_with('cancelled')

    def test_cancel_during_action_waits_for_result(self):
        self.greet()
        self.executor.operator_arrived('Alice')
        self.assertTrue(self.executor.request_cancel())
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.vision.finish(False, -1)
        self.done.assert_called_once_with('cancelled')

    def test_timeout_holds_lock_until_vision_stops(self):
        self.greet()
        self.executor.operator_arrived('Alice')
        self.time = 311
        self.executor.update()
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.assertEqual(self.vision.cancel_calls, 1)
        self.executor.update()
        self.assertEqual(self.vision.cancel_calls, 1)
        self.vision.finish(False, -1)
        self.assertFalse(self.executor.active)
        self.done.assert_called_once_with('failed')

    def test_timeout_without_action_finishes(self):
        self.executor.start()
        self.time = 311
        self.executor.update()
        self.done.assert_called_once_with('failed')

    def test_cannot_restart_while_active(self):
        self.executor.start()
        self.assertFalse(self.executor.start())
        self.executor.request_cancel()
        self.assertTrue(self.executor.start())


class FakeNode:
    def __init__(self, name):
        self.services = {}
        self.publisher = Mock()

    def create_publisher(self, *args):
        return self.publisher

    def create_subscription(self, *args):
        return Mock()

    def create_service(self, typ, name, callback):
        self.services[name] = callback
        return Mock()

    def get_logger(self):
        return Mock()


class String:
    def __init__(self):
        self.data = ''


class TestPersonalRecognitionNodeStageOne(unittest.TestCase):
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
        manip = ModuleType('rosie_interaction.manipulation_request')
        manip.ManipulationRequester = Mock(return_value=self.manip)
        pipeline = ModuleType('rosie_interaction.interaction_pipeline')
        pipeline.processar_texto = Mock(return_value=None)
        self.pipeline = pipeline
        rclpy = ModuleType('rclpy')
        rclpy_node = ModuleType('rclpy.node')
        rclpy_node.Node = FakeNode
        msgs = ModuleType('std_msgs.msg')
        msgs.String = String
        trigger = ModuleType('std_srvs.srv')
        trigger.Trigger = NS
        reporting = ModuleType('rosie_interaction.reporting')
        reporting.ReportRecorder = Mock(return_value=Mock())
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy, 'rclpy.node': rclpy_node,
            'std_msgs': ModuleType('std_msgs'), 'std_msgs.msg': msgs,
            'std_srvs': ModuleType('std_srvs'), 'std_srvs.srv': trigger,
            'rosie_interaction.navigation_request': nav,
            'rosie_interaction.vision_request': vision,
            'rosie_interaction.manipulation_request': manip,
            'rosie_interaction.interaction_pipeline': pipeline,
            'rosie_interaction.reporting': reporting,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'interaction_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.personal_node_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = module.InteractionNode()
        self.vision.send_register_request.return_value = True
        self.vision.send_count_people_request.return_value = True

    def start(self):
        accepted, notice = self.node.start_procedure('personal_recognition')
        self.assertTrue(accepted)
        self.node._speech_finished(NS(data=notice))

    def greeting_complete(self):
        executor = self.node.personal_recognition_executor
        executor.next_presence_check = executor.procedure.clock() - 1
        executor.update()
        callback = self.vision.send_count_people_request.call_args.kwargs['on_finished']
        callback(True, 1)
        self.node._speech_finished(NS(data="Hi! I'm Rosie. What's your name?"))

    def test_select_starts_without_registering_before_name(self):
        self.start()
        self.assertTrue(self.node.personal_recognition_executor.active)
        self.vision.send_register_request.assert_not_called()
        self.assertIn('registering', self.node._procedure_status())
        self.assertFalse(self.node.start_procedure('restaurant')[0])

    def test_operator_introduction_without_qwen(self):
        self.start()
        self.greeting_complete()
        self.node.handle_text(NS(data="Alice"))
        self.vision.send_register_request.assert_called_once()
        self.assertEqual(self.vision.send_register_request.call_args.args[0], 'Alice')
        self.pipeline.processar_texto.assert_not_called()
        self.assertEqual(self.node.personal_recognition_executor.procedure.state, 'registering')

    def test_speech_finished_event_controls_wait(self):
        self.start()
        self.greeting_complete()
        self.node.handle_text(NS(data="Alice"))
        callback = self.vision.send_register_request.call_args.kwargs['on_finished']
        callback(True, 11)
        self.assertEqual(self.node.personal_recognition_executor.procedure.state,
                         'announcing_registration')
        self.node._speech_finished(NS(data="I've finished memorizing you, Bob!"))
        self.assertIsNone(self.node.personal_recognition_executor.procedure.wait_started_at)
        self.node._speech_finished(NS(data="I've finished memorizing you, Alice!"))
        self.assertEqual(self.node.personal_recognition_executor.procedure.state, 'waiting')

    def test_failed_registration_keeps_selection_and_does_not_export(self):
        self.start()
        self.greeting_complete()
        self.node.handle_text(NS(data="Alice"))
        self.vision.send_register_request.call_args.kwargs['on_finished'](False, -1)
        self.assertEqual(self.node.procedures.active, 'personal_recognition')
        self.node.reporting.export_completed_reports.assert_not_called()

    def test_cancel_during_registration_waits_until_result(self):
        self.start()
        self.greeting_complete()
        self.node.handle_text(NS(data="Alice"))
        self.vision.is_active.return_value = True
        self.vision.cancel_current.return_value = True
        stopped, _ = self.node.stop_procedure()
        self.assertTrue(stopped)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(self.node.procedures.active, 'personal_recognition')
        self.vision.is_active.return_value = False
        self.vision.send_register_request.call_args.kwargs['on_finished'](False, -1)
        self.assertIsNone(self.node.procedures.active)

    def test_cancel_while_person_detection_service_is_pending(self):
        self.start()
        executor = self.node.personal_recognition_executor
        executor.presence_pending = True
        self.vision.count_pending = True
        self.vision.is_active.return_value = True
        self.vision.cancel_current.return_value = False
        stopped, _ = self.node.stop_procedure()
        self.assertTrue(stopped)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(self.node.procedures.active, 'personal_recognition')
        self.vision.is_active.return_value = False
        self.vision.count_pending = False
        executor._presence_checked(True, 1)
        self.assertIsNone(self.node.procedures.active)
        self.assertFalse(executor.active)

    def test_cancel_after_registration_releases_selection(self):
        self.start()
        self.node.stop_procedure()
        self.assertIsNone(self.node.procedures.active)
        self.assertFalse(self.node.personal_recognition_executor.active)

    def test_other_commands_are_blocked_during_procedure(self):
        self.start()
        self.node.handle_text(NS(data='go to the kitchen'))
        self.pipeline.processar_texto.assert_not_called()
        self.nav.send_request.assert_not_called()

    def test_node_receives_vision_persons_topic(self):
        message = NS(data='{"persons":[{"identified":true,"person_id":11,'
                          '"track_id":4,"name":"Alice","identity_score":0.97}]}')
        self.node._vision_persons_received(message)
        match = self.node.vision_persons.find_registered("Alice")
        self.assertEqual(match["track_id"], 4)

    def test_person_topic_can_trigger_greeting_without_count_service(self):
        self.start()
        self.node._vision_persons_received(NS(data='{"persons":[{"track_id":4}]}'))
        executor = self.node.personal_recognition_executor
        executor.next_presence_check = executor.procedure.clock() - 1
        executor.update()
        self.vision.send_count_people_request.assert_not_called()
        self.assertTrue(executor.introduction_issued)


class TestTTSSpeechFinished(unittest.TestCase):
    def setUp(self):
        rclpy = ModuleType('rclpy')
        rclpy_node = ModuleType('rclpy.node')
        rclpy_node.Node = FakeNode
        msgs = ModuleType('std_msgs.msg')
        msgs.String = lambda data='': NS(data=data)
        msgs.Bool = lambda data=False: NS(data=data)
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy, 'rclpy.node': rclpy_node,
            'std_msgs': ModuleType('std_msgs'), 'std_msgs.msg': msgs,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'tts_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.personal_tts_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.module = module
        self.publishers = []
        def publisher(node, typ, name, queue):
            pub = Mock()
            self.publishers.append((name, pub))
            return pub
        self.create_patch = patch.object(FakeNode, 'create_publisher', publisher)
        self.create_patch.start()
        self.addCleanup(self.create_patch.stop)

    def test_success_emits_matching_spoken_text(self):
        tts = self.module.TTSSubscriber()
        with patch.object(self.module.subprocess, 'run'):
            tts.handle_speech_request(NS(data='Hello, Alice!'))
        pubs = dict(self.publishers)
        pubs['/rosie/interaction/speech_finished'].publish.assert_called_once()
        message = pubs['/rosie/interaction/speech_finished'].publish.call_args.args[0]
        self.assertEqual(message.data, 'Hello, Alice!')
        self.assertEqual([c.args[0].data for c in
                          pubs['/rosie/interaction/speaking'].publish.call_args_list],
                         [True, False])

    def test_failure_does_not_emit_successful_speech_completion(self):
        tts = self.module.TTSSubscriber()
        with patch.object(self.module.subprocess, 'run', side_effect=self.module.subprocess.TimeoutExpired('tts', 1)):
            tts.handle_speech_request(NS(data='Hello'))
        pubs = dict(self.publishers)
        pubs['/rosie/interaction/speech_finished'].publish.assert_not_called()
        self.assertFalse(pubs['/rosie/interaction/speaking'].publish.call_args.args[0].data)

    def test_empty_speech_emits_nothing(self):
        tts = self.module.TTSSubscriber()
        tts.handle_speech_request(NS(data='   '))
        pubs = dict(self.publishers)
        pubs['/rosie/interaction/speech_finished'].publish.assert_not_called()
        pubs['/rosie/interaction/speaking'].publish.assert_not_called()
