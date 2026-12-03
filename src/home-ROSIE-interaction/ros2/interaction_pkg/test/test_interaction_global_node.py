"""Check Interaction Node routes task ownership and protects manual movement."""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class Node:
    def __init__(self, name):
        self.services = {}
        self.publisher = Mock()
        self.publishers = {}

    def create_publisher(self, msg_type, topic, qos):
        publisher = self.publisher if topic == "/rosie/interaction/say" else Mock()
        self.publishers[topic] = publisher
        return publisher

    def create_subscription(self, *args):
        return Mock()

    def create_service(self, service_type, name, callback):
        self.services[name] = callback
        return Mock()

    def get_logger(self):
        return Mock()


class String:
    def __init__(self):
        self.data = ''


class TestGlobalNode(unittest.TestCase):

    def setUp(self):
        self.navigation_instance = Mock()
        self.vision_instance = Mock()
        self.manipulation_instance = Mock()
        for requester in (self.navigation_instance, self.vision_instance, self.manipulation_instance):
            requester.is_active.return_value = False
        self.vision_instance.send_approach_request.return_value = True
        self.vision_instance.cancel_approach.return_value = True
        navigation = ModuleType('rosie_interaction.navigation_request')
        navigation.NavigationRequester = Mock(return_value=self.navigation_instance)
        vision = ModuleType('rosie_interaction.vision_request')
        vision.VisionRequester = Mock(return_value=self.vision_instance)
        manipulation = ModuleType('rosie_interaction.manipulation_request')
        manipulation.ManipulationRequester = Mock(return_value=self.manipulation_instance)
        pipeline = ModuleType('rosie_interaction.interaction_pipeline')
        pipeline.processar_texto = Mock(return_value=None)
        self.pipeline = pipeline
        rclpy = ModuleType('rclpy')
        node_mod = ModuleType('rclpy.node')
        node_mod.Node = Node
        msgs = ModuleType('std_msgs.msg')
        msgs.String = String
        trigger = ModuleType('std_srvs.srv')
        trigger.Trigger = SimpleNamespace
        reporting = ModuleType('rosie_interaction.reporting')
        reporting.ReportRecorder = Mock(return_value=Mock())
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy,
            'rclpy.node': node_mod,
            'std_msgs': ModuleType('std_msgs'),
            'std_msgs.msg': msgs,
            'std_srvs': ModuleType('std_srvs'),
            'std_srvs.srv': trigger,
            'rosie_interaction.navigation_request': navigation,
            'rosie_interaction.vision_request': vision,
            'rosie_interaction.manipulation_request': manipulation,
            'rosie_interaction.interaction_pipeline': pipeline,
            'rosie_interaction.reporting': reporting,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'interaction_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.test_global_node_local', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = module.InteractionNode()

    def test_object_transfer_authorization_service_is_registered(self):
        self.assertIn('/rosie/interaction/authorize_object_transfer',
                      self.node.services)

    def test_object_transfer_denied_without_active_object_trial(self):
        response = self.node.authorize_object_transfer_service(
            None, SimpleNamespace())
        self.assertFalse(response.success)
        self.node.object_manipulation_executor.authorize_transfer = Mock()
        self.node.object_manipulation_executor.authorize_transfer.assert_not_called()

    def test_object_transfer_authorization_requires_executor_approval(self):
        self.node.procedures.active = 'object_manipulation'
        self.node.object_manipulation_executor.authorize_transfer = Mock(
            return_value=False)
        response = self.node.authorize_object_transfer_service(
            None, SimpleNamespace())
        self.assertFalse(response.success)
        self.node.object_manipulation_executor.authorize_transfer.assert_called_once()
        self.node.reporting.record.assert_not_called()

    def test_object_transfer_authorized_records_event_and_not_result(self):
        self.node.procedures.active = 'object_manipulation'
        self.node.object_manipulation_executor.authorize_transfer = Mock(
            return_value=True)
        response = self.node.authorize_object_transfer_service(
            None, SimpleNamespace())
        self.assertTrue(response.success)
        self.assertIn('Awaiting Action Result', response.message)
        self.node.reporting.record.assert_called_once_with(
            'object_transfer_authorized', response.message)

    def test_node_has_no_active_task_at_start(self):
        self.assertFalse(self.node.task_controller.is_busy())

    def test_manual_approach_blocked_during_navigation(self):
        self.navigation_instance.is_active.return_value = True
        response = self.node.start_approach(None, SimpleNamespace())
        self.assertFalse(response.success)
        self.assertIn('another task', response.message)
        self.vision_instance.send_approach_request.assert_not_called()

    def test_manual_approach_blocked_during_manipulation(self):
        self.manipulation_instance.is_active.return_value = True
        response = self.node.start_approach(None, SimpleNamespace())
        self.assertFalse(response.success)
        self.vision_instance.send_approach_request.assert_not_called()

    def test_manual_approach_works_when_idle(self):
        response = self.node.start_approach(None, SimpleNamespace())
        self.assertTrue(response.success)
        self.vision_instance.send_approach_request.assert_called_once()

    def test_cancel_manual_approach_still_available_when_busy(self):
        self.navigation_instance.is_active.return_value = True
        response = self.node.cancel_approach(None, SimpleNamespace())
        self.assertTrue(response.success)
        self.vision_instance.cancel_approach.assert_called_once()

    def test_wake_only_speaks_when_idle_without_starting_procedure(self):
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.assertIsNone(self.node.procedures.active)
        self.assertEqual(self.node.publisher.publish.call_args.args[0].data,
                         'Yes, how can I help you?')
        self.pipeline.processar_texto.assert_not_called()

    def test_wake_only_during_procedure_does_not_speak(self):
        self.node.procedures.active = 'personal_recognition'
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node.publisher.publish.assert_not_called()

    def test_wake_only_during_navigation_does_not_speak(self):
        self.navigation_instance.is_active.return_value = True
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node.publisher.publish.assert_not_called()

    def test_duplicate_wake_does_not_queue_two_greetings(self):
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node.publisher.publish.assert_called_once()

    def test_completed_greeting_opens_one_context_window(self):
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node._speech_finished(SimpleNamespace(data='Yes, how can I help you?'))
        published = self.node.contextual_listening_publisher.publish
        published.assert_called_once()
        self.assertEqual(published.call_args.args[0].data, 'dialogue')
        self.assertEqual(self.node._wake_greeting_pending_until, 0.0)
        self.node._speech_finished(SimpleNamespace(data='Yes, how can I help you?'))
        published.assert_called_once()

    def test_no_context_after_greeting_if_procedure_started(self):
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node.procedures.active = 'restaurant'
        self.node._speech_finished(SimpleNamespace(data='Yes, how can I help you?'))
        self.node.contextual_listening_publisher.publish.assert_not_called()

    def test_no_context_without_successful_tts_completion(self):
        self.node._wake_only(SimpleNamespace(data='wake'))
        self.node._speech_finished(SimpleNamespace(data='other speech'))
        self.node.contextual_listening_publisher.publish.assert_not_called()

    def test_node_passes_controller_to_pipeline(self):
        self.node.handle_text(SimpleNamespace(data='Hello'))
        self.assertIs(self.pipeline.processar_texto.call_args.kwargs['task_controller'], self.node.task_controller)

    def test_node_passes_existing_requesters_to_pipeline(self):
        self.node.handle_text(SimpleNamespace(data='Hello'))
        kwargs = self.pipeline.processar_texto.call_args.kwargs
        self.assertIs(kwargs['navigation_requester'], self.navigation_instance)
        self.assertIs(kwargs['vision_requester'], self.vision_instance)
        self.assertIs(kwargs['manipulation_requester'], self.manipulation_instance)

    def test_transcript_is_recorded(self):
        self.node.handle_transcript(SimpleNamespace(data='Hi Rosie'))
        self.node.reporting.record.assert_called_with('recognized_speech', 'Hi Rosie')

    def test_robot_speech_is_recorded(self):
        self.node.say('I found the bottle.')
        self.node.reporting.record.assert_called_with('robot_speech', 'I found the bottle.')

    def test_repeat_greeting_replays_same_text_without_qwen(self):
        self.node.say("Hi! How can I help you?")
        self.node._speech_finished(SimpleNamespace(data="Hi! How can I help you?"))
        self.node.publisher.publish.reset_mock()
        self.pipeline.processar_texto.reset_mock()
        self.node.handle_text(SimpleNamespace(data="Can you repeat, please?"))
        self.pipeline.processar_texto.assert_not_called()
        self.assertEqual(self.node.publisher.publish.call_args.args[0].data,
                         "Hi! How can I help you?")
        self.node._speech_finished(SimpleNamespace(data="Hi! How can I help you?"))
        self.assertEqual(self.node.speech_repeat.last_completed,
                         "Hi! How can I help you?")

    def test_repeat_does_not_trigger_new_task(self):
        self.node.say("I'll navigate to the bar")
        self.node._speech_finished(SimpleNamespace(data="I'll navigate to the bar"))
        self.node.procedures.active = "restaurant"
        self.node.restaurant_executor.speech_finished = Mock()
        self.node.publisher.publish.reset_mock()
        self.node.handle_text(SimpleNamespace(data="Could you say that again?"))
        self.node._speech_finished(SimpleNamespace(data="I'll navigate to the bar"))
        self.node.restaurant_executor.speech_finished.assert_not_called()
        self.pipeline.processar_texto.assert_not_called()
        self.assertEqual(self.node.publisher.publish.call_args.args[0].data,
                         "I'll navigate to the bar")

    def test_personal_name_decline_reprompts_without_registration(self):
        self.node.procedures.active = "personal_recognition"
        executor = self.node.personal_recognition_executor
        self.assertTrue(executor.start())
        executor.awaiting_name = True
        self.vision_instance.send_register_request.return_value = True
        self.node.handle_text(SimpleNamespace(data="I'd rather not say"))
        self.vision_instance.send_register_request.assert_not_called()
        self.assertFalse(executor.awaiting_name)
        self.assertEqual(executor.procedure.operator_name, "")
        self.pipeline.processar_texto.assert_not_called()

    def test_repeat_during_contextual_answer_restores_listening(self):
        self.node.say("What is your name?")
        self.node._speech_finished(SimpleNamespace(data="What is your name?"))
        self.node.procedures.active = "personal_recognition"
        self.node.personal_recognition_executor.awaiting_name = True
        self.node.handle_text(SimpleNamespace(data="I didn't catch that"))
        self.node._speech_finished(SimpleNamespace(data="What is your name?"))
        self.node.contextual_listening_publisher.publish.assert_called()
        self.assertEqual(self.node.contextual_listening_publisher.publish.call_args.args[0].data,
                         "true")

    def test_repeat_before_first_tts_does_not_reissue_commands(self):
        self.node.handle_text(SimpleNamespace(data="Can you repeat please"))
        self.pipeline.processar_texto.assert_not_called()
        self.assertEqual(self.node.publisher.publish.call_args.args[0].data,
                         "I haven't said anything yet.")

    def test_second_new_completed_speech_replaces_previous(self):
        self.node.say("Hello")
        self.node._speech_finished(SimpleNamespace(data="Hello"))
        self.node.say("I found a bottle")
        self.node._speech_finished(SimpleNamespace(data="I found a bottle"))
        self.node.handle_text(SimpleNamespace(data="Repeat that"))
        self.assertEqual(self.node.publisher.publish.call_args.args[0].data,
                         "I found a bottle")

    def test_restaurant_terminal_result_is_recorded_before_export(self):
        self.node.reporting.reset_mock()
        self.node.procedures.active = None
        self.node._restaurant_finished('failed')
        self.node.reporting.record_restaurant_run.assert_called_once_with(
            self.node.restaurant_executor.procedure, 'failed')
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_restaurant_audit_write_failure_does_not_block_procedure_completion(self):
        self.node.reporting.record_restaurant_run.side_effect = OSError('disk full')
        self.node.procedures.active = None
        self.node._restaurant_finished('failed')
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_export_service_returns_paths(self):
        self.node.reporting.export_completed_reports.return_value = ['/tmp/ROSIE_test.pdf']
        response = self.node.export_reports(None, SimpleNamespace())
        self.assertTrue(response.success)
        self.assertIn('ROSIE_test.pdf', response.message)

    def test_report_failure_does_not_crash_speech(self):
        self.node.reporting.record.side_effect = RuntimeError('disk full')
        self.node.say('Hello')
        self.node.publisher.publish.assert_called_once()

    def test_navigation_gets_speech_callback(self):
        nav_module = sys.modules['rosie_interaction.navigation_request']
        self.assertEqual(nav_module.NavigationRequester.call_args.args[0], self.node)
        self.assertTrue(callable(nav_module.NavigationRequester.call_args.args[1]))


if __name__ == '__main__':
    unittest.main()
