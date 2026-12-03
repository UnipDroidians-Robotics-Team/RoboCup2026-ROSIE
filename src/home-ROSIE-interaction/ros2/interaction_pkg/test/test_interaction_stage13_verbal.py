"""I18: Verbal Interaction session is a thin mode, not a fifth FSM."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
import sys

from rosie_interaction.verbal_session import VerbalSession
from rosie_interaction.reporting import ReportRecorder


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class TestVerbalSession(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.session = VerbalSession(clock=self.clock)
        self.assertTrue(self.session.start())

    def test_no_question_before_start(self):
        self.session.finish('stopped')
        self.assertIsNone(self.session.receive('Question', lambda _: 'Answer'))

    def test_success_six_questions_no_extra(self):
        for i in range(6):
            item = self.session.receive(f'Question {i}', lambda _: 'Answer')
            self.assertEqual(item['number'], i + 1)
            self.assertEqual(item['status'], 'answered')
        self.assertFalse(self.session.active)
        self.assertEqual(self.session.reason, 'six_questions')
        self.assertIsNone(self.session.receive('Question 7', lambda _: 'More'))
        self.assertEqual(self.session.snapshot()['recognized_questions'], 6)

    def test_slow_answer_is_not_published_as_timely(self):
        def slow(q):
            self.clock.advance(11)
            return 'Too late'
        item = self.session.receive('What?', slow)
        self.assertEqual(item['status'], 'timeout')
        self.assertEqual(item['answer'], '')
        self.assertEqual(len(self.session.questions), 1)

    def test_timeout_exact_boundary_allowed_from_text_receipt(self):
        def slow(q):
            self.clock.advance(10)
            return 'The answer is seven.'
        self.assertEqual(self.session.receive('What?', slow)['status'], 'answered')

    def test_failed_qwen_uses_one_question_without_fake_answer(self):
        item = self.session.receive('What?', lambda _: None)
        self.assertEqual(item['status'], 'unanswered')
        self.assertEqual(item['answer'], '')

    def test_qwen_exception_is_counted_not_crashed(self):
        def raise_error(_):
            raise RuntimeError('offline')
        self.assertEqual(self.session.receive('Question', raise_error)['status'], 'unanswered')

    def test_session_expires_after_five_minutes(self):
        self.clock.advance(301)
        self.assertTrue(self.session.expired())
        self.assertIsNone(self.session.receive('Question', lambda _: 'Answer'))
        self.assertEqual(self.session.reason, 'time_limit')
        self.assertEqual(self.session.snapshot()['unobserved_questions'], 6)

    def test_session_expiration_during_model_answer(self):
        def slow(q):
            self.clock.advance(301)
            return 'Late'
        item = self.session.receive('Question', slow)
        self.assertEqual(item['status'], 'timeout')
        self.assertEqual(self.session.reason, 'time_limit')

    def test_empty_text_is_not_counted(self):
        self.assertIsNone(self.session.receive('   ', lambda _: 'yes'))
        self.assertEqual(self.session.questions, [])

    def test_stopped_session_keeps_partial_questions(self):
        self.session.receive('One?', lambda _: 'Answer')
        self.assertTrue(self.session.finish('stopped'))
        self.assertEqual(self.session.snapshot()['recognized_questions'], 1)
        self.assertFalse(self.session.finish('stopped'))
        self.assertTrue(self.session.start())
        self.assertEqual(self.session.snapshot()['recognized_questions'], 0)


class TestVerbalReporting(unittest.TestCase):
    def test_sqlite_and_pdf_without_fake_referee_score(self):
        with tempfile.TemporaryDirectory() as directory:
            rec = ReportRecorder(directory=directory, session_id='trial')
            snap = {'run_id': 'abc', 'finished_reason': 'six_questions',
                    'recognized_questions': 1, 'elapsed_seconds': 10.2,
                    'questions': [{'number': 1, 'question': 'Where is Brazil?',
                                   'answer': 'Brazil is in South America.',
                                   'status': 'answered', 'latency_seconds': 1.2}]}
            try:
                self.assertTrue(rec.record_verbal_run(snap))
                self.assertTrue(rec.record_verbal_run(snap))
                self.assertEqual(len(rec.verbal_runs()), 1)
                try:
                    import reportlab
                except ImportError:
                    return
                names = rec.export_reports()
                self.assertTrue(any('VerbalInteraction' in str(n) for n in names))
                self.assertTrue(all(Path(n).is_file() for n in names))
            finally:
                rec.close()


class FakeROSNode:
    def __init__(self, name):
        self.services = {}
        self.publishers = {}

    def create_publisher(self, _, name, qos):
        publisher = Mock()
        self.publishers[name] = publisher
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


class TestVerbalNode(unittest.TestCase):
    def setUp(self):
        base = 'rosie_interaction'
        n, v, m = Mock(), Mock(), Mock()
        for requester in (n, v, m):
            requester.is_active.return_value = False
        self.pipeline = ModuleType(base + '.interaction_pipeline')
        self.pipeline.processar_texto = Mock(return_value='Normal')
        self.n = ModuleType(base + '.navigation_request')
        self.n.NavigationRequester = Mock(return_value=n)
        self.v = ModuleType(base + '.vision_request')
        self.v.VisionRequester = Mock(return_value=v)
        self.m = ModuleType(base + '.manipulation_request')
        self.m.ManipulationRequester = Mock(return_value=m)
        rclpy = ModuleType('rclpy')
        node = ModuleType('rclpy.node')
        node.Node = FakeROSNode
        msgs = ModuleType('std_msgs.msg')
        msgs.String = String
        services = ModuleType('std_srvs.srv')
        services.Trigger = SimpleNamespace
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy, 'rclpy.node': node,
            'std_msgs': ModuleType('std_msgs'), 'std_msgs.msg': msgs,
            'std_srvs': ModuleType('std_srvs'), 'std_srvs.srv': services,
            base + '.navigation_request': self.n,
            base + '.vision_request': self.v,
            base + '.manipulation_request': self.m,
            base + '.interaction_pipeline': self.pipeline,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        location = Path(__file__).resolve().parents[1] / base / 'interaction_node.py'
        spec = importlib.util.spec_from_file_location(base + '.test_stage13_node', location)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.node = module.InteractionNode()
        self.node.reporting = Mock()
        self.patch_qwen = patch.object(module, 'responder_pergunta', return_value='Brazil is in South America.')
        self.qwen = self.patch_qwen.start()
        self.addCleanup(self.patch_qwen.stop)

    def test_verbal_start_announces_once_without_consuming_a_question(self):
        accepted, message = self.node.start_procedure('verbal_interaction')
        self.assertTrue(accepted)
        self.assertEqual(message, 'Starting Verbal Interaction. Ready for six questions.')
        self.assertEqual(self.node.publishers['/rosie/interaction/verbal_active'].publish.call_args.args[0].data, 'true')
        speech = self.node.publishers['/rosie/interaction/say'].publish
        speech.assert_called_once()
        self.assertEqual(speech.call_args.args[0].data, message)
        self.assertEqual(self.node.verbal_session.questions, [])
        self.qwen.assert_not_called()

    def test_repeated_voice_start_warns_without_resetting_session(self):
        self.node.start_procedure('verbal_interaction')
        self.node.handle_text(SimpleNamespace(data='Where is Brazil?'))
        run_id = self.node.verbal_session.run_id
        self.node.handle_text(SimpleNamespace(data='start the verbal interaction task'))
        self.assertEqual(self.node.verbal_session.run_id, run_id)
        self.assertEqual(len(self.node.verbal_session.questions), 1)
        self.qwen.assert_called_once()
        speech = self.node.publishers['/rosie/interaction/say'].publish
        self.assertIn('already selected', speech.call_args.args[0].data)

    def test_question_bypasses_classifier_and_goes_direct_to_qwen(self):
        self.node.start_procedure('verbal_interaction')
        self.node.handle_text(SimpleNamespace(data='Where is Brazil?'))
        self.qwen.assert_called_once_with('Where is Brazil?', timeout=7.0, competition=True)
        self.pipeline.processar_texto.assert_not_called()
        self.assertEqual(self.node.publishers['/rosie/interaction/say'].publish.call_args.args[0].data,
                         'Brazil is in South America.')

    def test_six_questions_complete_session_and_export(self):
        self.node.start_procedure('verbal_interaction')
        for i in range(6):
            self.node.handle_text(SimpleNamespace(data=f'Question {i}?'))
        self.assertIsNone(self.node.procedures.active)
        self.assertEqual(self.node.verbal_session.reason, 'six_questions')
        self.node.reporting.record_verbal_run.assert_called_once()
        self.assertEqual(len(self.node.reporting.record_verbal_run.call_args.args[0]['questions']), 6)
        self.node.reporting.export_completed_reports.assert_called_once()
        self.assertEqual(self.node.publishers['/rosie/interaction/verbal_active'].publish.call_args.args[0].data, 'false')

    def test_verbal_stop_preserves_partial_log(self):
        self.node.start_procedure('verbal_interaction')
        self.node.handle_text(SimpleNamespace(data='Question one?'))
        self.node.stop_procedure()
        self.assertIsNone(self.node.procedures.active)
        self.assertEqual(self.node.verbal_session.snapshot()['finished_reason'], 'stopped')
        self.node.reporting.record_verbal_run.assert_called_once()

    def test_no_llm_replay_or_actions_from_competition_question(self):
        self.node.start_procedure('verbal_interaction')
        self.node.handle_text(SimpleNamespace(data='Can you repeat, please?'))
        self.qwen.assert_called_once()
        self.pipeline.processar_texto.assert_not_called()

    def test_other_tasks_still_respond_normally(self):
        self.node.handle_text(SimpleNamespace(data='What is the capital of Brazil?'))
        self.pipeline.processar_texto.assert_called_once()
        self.qwen.assert_not_called()

    def test_verbal_time_limit_ends_session(self):
        self.node.start_procedure('verbal_interaction')
        self.node.verbal_session.started_at -= 301
        self.node._verbal_tick()
        self.assertIsNone(self.node.procedures.active)
        self.assertEqual(self.node.verbal_session.reason, 'time_limit')


class TestVerbalSTT(unittest.TestCase):
    def setUp(self):
        rclpy = ModuleType('rclpy')
        nodemod = ModuleType('rclpy.node')
        nodemod.Node = FakeROSNode
        execmod = ModuleType('rclpy.executors')
        execmod.ExternalShutdownException = RuntimeError
        msgs = ModuleType('std_msgs.msg')
        msgs.String = String
        msgs.Bool = String
        mic = ModuleType('rosie_interaction.speech_to_text_stream')
        mic.listen_to_microphone = Mock()
        self.modules = patch.dict(sys.modules, {
            'rclpy': rclpy, 'rclpy.node': nodemod, 'rclpy.executors': execmod,
            'std_msgs': ModuleType('std_msgs'), 'std_msgs.msg': msgs,
            'rosie_interaction.speech_to_text_stream': mic,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        location = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'stt_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.test_stage13_stt', location)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.stt = module.STTNode()

    def test_verbal_requires_wake_before_every_question(self):
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        self.stt.handle_transcription('What is the capital of Germany?')
        self.stt.publishers['/rosie/interaction/text'].publish.assert_not_called()
        self.assertTrue(self.stt.publishers['/rosie/interaction/transcript'].publish.called)
        self.stt.handle_transcription('Rosie, what is the capital of Germany?')
        self.assertEqual(self.stt.publishers['/rosie/interaction/text'].publish.call_args.args[0].data,
                         'what is the capital of Germany?')
        self.stt.handle_transcription('What is two plus two?')
        self.stt.publishers['/rosie/interaction/text'].publish.assert_called_once()

    def test_wake_only_never_greets_or_opens_next_utterance(self):
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        for text in ('Rosie.', 'Rose!', 'Hey Rosie', 'Good morning Rosie'):
            self.stt.handle_transcription(text)
        self.stt.handle_transcription('What is the capital of Brazil?')
        self.stt.publishers['/rosie/interaction/wake_only'].publish.assert_not_called()
        self.stt.publishers['/rosie/interaction/text'].publish.assert_not_called()
        self.assertTrue(self.stt.publishers['/rosie/interaction/transcript'].publish.called)
        self.assertEqual(self.stt.dialogue_expires_at, 0.0)

    def test_contextual_and_repeat_windows_cannot_bypass_verbal_wake(self):
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        self.stt.handle_expect_response(SimpleNamespace(data='true'))
        self.stt.handle_expect_response(SimpleNamespace(data='dialogue'))
        self.stt.handle_repeat_window(SimpleNamespace(data='previous answer'))
        for text in ('I found you.', 'Can you repeat, please?', '[BLANK_AUDIO]',
                     'Someone said Rosie, what is your name?', 'Rosieville, who are you?'):
            self.stt.handle_transcription(text)
        self.stt.publishers['/rosie/interaction/text'].publish.assert_not_called()
        self.assertTrue(self.stt.publishers['/rosie/interaction/transcript'].publish.called)

    def test_existing_wake_aliases_and_greetings_accept_full_question(self):
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        publish = self.stt.publishers['/rosie/interaction/text'].publish
        for prefix in ('Rosie', 'Rose', 'Rosy', 'Rozy', 'Hey Rosie', 'Good morning Rosie'):
            with self.subTest(prefix=prefix):
                publish.reset_mock()
                self.stt.handle_transcription(f'{prefix}, who are you?')
                publish.assert_called_once()
                self.assertEqual(publish.call_args.args[0].data, 'who are you?')

    def test_only_wake_prefixed_questions_reach_responder_and_session_count(self):
        session = VerbalSession()
        session.start()
        answer = Mock(return_value='The capital of Brazil is Brasília.')
        self.stt.publishers['/rosie/interaction/text'].publish.side_effect = (
            lambda msg: session.receive(msg.data, answer)
        )
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        for text in ('I found you.', 'Rosie.', 'What is the capital of Brazil?',
                     'Rosie, what is the capital of Brazil?', 'Who are you?'):
            self.stt.handle_transcription(text)
        answer.assert_called_once_with('what is the capital of Brazil?')
        self.assertEqual(session.snapshot()['recognized_questions'], 1)

    def test_normal_mode_requires_wake_word_again(self):
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        self.stt.handle_verbal_active(SimpleNamespace(data='false'))
        self.stt.handle_transcription('What is the capital of Germany?')
        self.stt.publishers['/rosie/interaction/text'].publish.assert_not_called()

    def test_verbal_mode_uses_shorter_cooldown(self):
        import time
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        self.stt.handle_speaking_status(SimpleNamespace(data=True))
        self.stt.handle_speaking_status(SimpleNamespace(data=False))
        self.assertLessEqual(self.stt.block_until - time.monotonic(), self.stt.verbal_cooldown)

    def test_speaking_still_blocks_stt_even_in_verbal_mode(self):
        self.stt.handle_verbal_active(SimpleNamespace(data='true'))
        self.stt.handle_speaking_status(SimpleNamespace(data=True))
        self.stt.handle_transcription('Rosie, what is the capital of Germany?')
        self.stt.publishers['/rosie/interaction/text'].publish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
