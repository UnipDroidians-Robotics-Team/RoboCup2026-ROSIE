"""Slow inference cannot own ROS state or dispatch obsolete physical commands."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from rosie_interaction.inference_worker import InferenceWorker, prepare_command
from rosie_interaction.verbal_session import VerbalSession
from rosie_interaction.inference_limits import RequestExpired, inference_scope, transport_timeout
from rosie_interaction.llm_client import request_completion
from rosie_interaction.question_response import responder_pergunta
import test_interaction_global_node as fixture_module


class TestWorker(unittest.TestCase):
    def test_one_request_and_apply_only_on_polling_thread(self):
        worker, entered, release = InferenceWorker(), threading.Event(), threading.Event()
        applied, threads = [], []
        def compute():
            threads.append(threading.get_ident())
            entered.set()
            release.wait(2)
            return 'answer'
        try:
            self.assertTrue(worker.submit(compute, lambda v, e: applied.append((threading.get_ident(), v, e))))
            self.assertTrue(entered.wait(1))
            self.assertFalse(worker.submit(lambda: 'queued', Mock()))
            worker.poll()
            self.assertEqual(applied, [])
            release.set()
            worker.pending[1].result(timeout=2)
            self.assertEqual(applied, [])
            worker.poll()
            self.assertEqual(applied, [(threading.get_ident(), 'answer', None)])
            self.assertNotEqual(threads[0], threading.get_ident())
        finally:
            release.set()
            worker.close()

    def test_exception_then_recovery(self):
        clock = [100.0]
        worker, apply = InferenceWorker(clock=lambda: clock[0]), Mock()
        def fail():
            raise TimeoutError('slow server')
        worker.submit(fail, apply)
        with self.assertRaises(TimeoutError):
            worker.pending[1].result(timeout=2)
        worker.poll()
        self.assertIsInstance(apply.call_args.args[1], TimeoutError)
        self.assertFalse(worker.submit(lambda: 42, apply))
        clock[0] += 15.0
        self.assertTrue(worker.submit(lambda: 42, apply))
        worker.pending[1].result(timeout=2)
        worker.poll()
        apply.assert_called_with(42, None)

    def test_close_discards_result(self):
        worker, apply = InferenceWorker(), Mock()
        worker.submit(lambda: 'move', apply)
        worker.pending[1].result(timeout=2)
        worker.close()
        worker.poll()
        apply.assert_not_called()
        self.assertFalse(worker.submit(lambda: None, apply))

    def test_prepare_does_not_dispatch(self):
        with patch('rosie_interaction.interaction_nlu.interpret_text', return_value={
                'intent': 'manipulate_object', 'data': {'operation': 'pick', 'object_name': 'bottle'}}), patch('rosie_interaction.interaction_dispatcher.executar_guide') as dispatch:
            guide, answer = prepare_command('pick up the bottle')
        self.assertEqual(guide['operation'], 'pick')
        self.assertIsNone(answer)
        dispatch.assert_not_called()

    def test_swallowed_http_timeouts_gate_both_clients(self):
        for client, argument in ((request_completion, []),
                                 (responder_pergunta, 'What is the capital of Brazil?')):
            with self.subTest(client=client.__name__):
                clock = [100.0]
                worker, apply = InferenceWorker(clock=lambda: clock[0]), Mock()
                with patch('urllib.request.urlopen', side_effect=TimeoutError('slow')) as http:
                    worker.submit(lambda: client(argument), apply)
                    self.assertIsNone(worker.pending[1].result(timeout=2))
                    worker.poll()
                    self.assertTrue(worker.recovering)
                    for _ in range(10):
                        self.assertFalse(worker.submit(lambda: client(argument), apply))
                    self.assertEqual(http.call_count, 1)
                    clock[0] += 14.99
                    self.assertTrue(worker.recovering)
                    clock[0] += 0.02
                    self.assertFalse(worker.recovering)
                    self.assertIsNone(worker.pending)  # No automatic retry.

    def test_canceled_timeout_still_requires_recovery(self):
        worker, apply = InferenceWorker(), Mock()
        with patch('urllib.request.urlopen', side_effect=TimeoutError('slow')):
            worker.submit(lambda: request_completion([]), apply)
            worker.pending[1].result(timeout=2)
        worker.invalidate()
        worker.poll()
        self.assertTrue(worker.recovering)
        apply.assert_not_called()

    def test_late_result_rejected_even_after_future_finished(self):
        clock = [100.0]
        worker, apply = InferenceWorker(clock=lambda: clock[0]), Mock()
        worker.submit(lambda: 'pick', apply, deadline=130.0)
        worker.pending[1].result(timeout=2)
        clock[0] = 130.0  # Delay applying the response, not computing it.
        worker.poll()
        value, error = apply.call_args.args
        self.assertIsNone(value)
        self.assertIsInstance(error, RequestExpired)
        self.assertFalse(worker.recovering)

    def test_total_budget_prevents_second_http_after_expiry(self):
        clock = [100.0]
        with inference_scope(130.0, lambda: clock[0]):
            self.assertEqual(transport_timeout(20), 20)
            clock[0] = 125.0
            self.assertEqual(transport_timeout(20), 5.0)
            clock[0] = 130.0
            with patch('urllib.request.urlopen') as http:
                self.assertIsNone(responder_pergunta('What is the capital of Brazil?'))
                http.assert_not_called()

    def test_cancel_between_classification_and_answer_prevents_second_http(self):
        from test_interaction_llm_http_malformed import _Response
        worker, apply = InferenceWorker(), Mock()
        entered, release = threading.Event(), threading.Event()
        def compute():
            request_completion([])
            entered.set()
            release.wait(2)
            return responder_pergunta('What is the capital of Brazil?')
        body = _Response(b'{"choices":[{"message":{"content":"classified"}}]}')
        try:
            with patch('urllib.request.urlopen', return_value=body) as http:
                worker.submit(compute, apply)
                self.assertTrue(entered.wait(1))
                worker.invalidate()
                release.set()
                worker.pending[1].result(timeout=2)
                worker.poll()
                self.assertEqual(http.call_count, 1)
            apply.assert_not_called()
        finally:
            release.set()
            worker.close()


class TestAsyncNode(unittest.TestCase):
    def setUp(self):
        fixture = fixture_module.TestGlobalNode()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.node = fixture.node
        self.node.create_timer = Mock()
        self.node.enable_async_inference()
        self.addCleanup(self.node._inference.close)
        self.globals = self.node.handle_text.__func__.__globals__
        self.node.say = Mock()
        self.node.record_guide = Mock()

    def send(self, text):
        self.node.handle_text(SimpleNamespace(data=text))

    def drain(self):
        self.node._inference.pending[1].result(timeout=2)
        self.node._inference.poll()

    def hold(self, result):
        entered, release = threading.Event(), threading.Event()
        def compute(text):
            entered.set()
            release.wait(2)
            return result
        self.addCleanup(release.set)
        patcher = patch.dict(self.globals, {'prepare_command': compute})
        patcher.start()
        self.addCleanup(patcher.stop)
        return entered, release

    def test_stop_while_waiting_prevents_late_pick(self):
        entered, release = self.hold(({'intent': 'manipulate_object', 'operation': 'pick', 'object_name': 'bottle'}, None))
        self.send('pick up the bottle')
        self.assertTrue(entered.wait(1))
        self.send('stop')
        self.node.say.assert_called_with('Pending request canceled. No task is running.')
        self.assertIsInstance(self.node._procedure_status(), str)
        release.set()
        self.drain()
        self.node.manipulation_requester.send_pick_request.assert_not_called()
        self.node.record_guide.assert_not_called()

    def test_task_start_invalidates_pick(self):
        entered, release = self.hold(({'intent': 'manipulate_object', 'operation': 'pick', 'object_name': 'bottle'}, None))
        self.send('pick up the bottle')
        self.assertTrue(entered.wait(1))
        self.assertTrue(self.node.start_procedure('verbal_interaction')[0])
        release.set()
        self.drain()
        self.node.manipulation_requester.send_pick_request.assert_not_called()

    def test_failure_feedback_and_recovery(self):
        with patch.dict(self.globals, {'prepare_command': lambda text: (None, None)}):
            self.send('pick up the bottle')
            self.drain()
        self.node.say.assert_called_with("I couldn't process that request. Please try again.")
        with patch.dict(self.globals, {'prepare_command': lambda text: ({'intent': 'manipulate_object', 'operation': 'pick', 'object_name': 'bottle'}, None)}):
            self.send('pick up the bottle')
            self.drain()
        self.node.manipulation_requester.send_pick_request.assert_called_once_with('bottle')

    def test_repeated_command_not_queued(self):
        entered, release = self.hold(({'intent': 'question', 'text': 'What?'}, 'Answer.'))
        self.send('What?')
        self.assertTrue(entered.wait(1))
        self.send('pick up the bottle')
        self.node.say.assert_not_called()
        release.set()
        self.drain()
        self.node.manipulation_requester.send_pick_request.assert_not_called()

    def test_timing_context_survives_worker(self):
        entered, release = self.hold(({'intent': 'question', 'text': 'What?'}, 'Answer.'))
        first = {'request_id': 'first', 'speech_end': time.monotonic() - 1}
        self.node._voice_context = first
        self.send('What?')
        self.assertTrue(entered.wait(1))
        second = {'request_id': 'second', 'speech_end': time.monotonic()}
        self.node._voice_context = second
        contexts = []
        self.node.say.side_effect = lambda text: contexts.append(self.node._voice_context)
        release.set()
        self.drain()
        self.assertEqual(contexts, [first])
        self.assertIs(self.node._voice_context, second)

    def test_verbal_stop_drops_late_answer(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def answer(*args, **kwargs):
            entered.set()
            release.wait(2)
            return 'Late answer.'
        self.node.start_procedure('verbal_interaction')
        with patch.dict(self.globals, {'responder_pergunta': answer}):
            self.send('What is the capital?')
            self.assertTrue(entered.wait(1))
            self.node.stop_procedure()
            self.node.say.reset_mock()
            release.set()
            self.drain()
        self.node.say.assert_not_called()
        self.assertEqual(self.node.verbal_session.questions[0]['status'], 'unanswered')

    def test_repeated_start_preserves_answer(self):
        self.node.start_procedure('verbal_interaction')
        with patch.dict(self.globals, {'responder_pergunta': lambda *a, **k: 'Answer.'}):
            self.send('What is it?')
            self.node.start_procedure('verbal_interaction')
            self.drain()
        self.node.say.assert_called_with('Answer.')
        self.assertEqual(self.node.verbal_session.questions[0]['status'], 'answered')

    def test_stop_following_does_not_cancel_unrelated_manipulation(self):
        self.node.task_controller.cancel_current = Mock()
        self.send('stop following me')
        self.node.vision_requester.stop_following.assert_called_once()
        self.node.task_controller.cancel_current.assert_not_called()
        self.assertIsNone(self.node._inference.pending)

    def test_six_async_questions_finish_the_session(self):
        self.node.start_procedure('verbal_interaction')
        with patch.dict(self.globals, {'responder_pergunta': lambda *a, **k: 'Answer.'}):
            for index in range(6):
                self.send(f'Question {index}?')
                self.drain()
        self.assertFalse(self.node.verbal_session.active)
        self.assertEqual(self.node.verbal_session.reason, 'six_questions')
        self.assertIsNone(self.node.procedures.active)
        self.assertIn('All six questions', self.node._verbal_end_pending[2])

    def test_active_action_rejects_before_model_and_never_runs_later(self):
        self.node.task_controller.is_busy = Mock(return_value=True)
        with patch.dict(self.globals, {'prepare_command': Mock()}) as patched:
            for _ in range(10):
                self.send('pick up the bottle')
            patched['prepare_command'].assert_not_called()
            self.node.say.assert_not_called()
            self.node.task_controller.is_busy.return_value = False
            self.node._inference.poll()
            patched['prepare_command'].assert_not_called()
        self.assertIsNone(self.node._inference.pending)
        self.node.manipulation_requester.send_pick_request.assert_not_called()

    def test_busy_action_preserves_cancel(self):
        self.node.task_controller.is_busy = Mock(return_value=True)
        self.node.task_controller.cancel_current = Mock(return_value=True)
        self.send('cancel')
        self.node.task_controller.cancel_current.assert_called_once()
        self.assertIsNone(self.node._inference.pending)

    def test_action_begun_while_model_runs_blocks_dispatch(self):
        entered, release = self.hold(({'intent': 'manipulate_object', 'operation': 'pick', 'object_name': 'bottle'}, None))
        self.send('pick up the bottle')
        self.assertTrue(entered.wait(1))
        self.node.task_controller.is_busy = Mock(return_value=True)
        release.set()
        self.drain()
        self.node.manipulation_requester.send_pick_request.assert_not_called()
        self.node.record_guide.assert_not_called()

    def test_expired_input_never_calls_model(self):
        self.node._inference.clock = lambda: 100.0
        self.node._voice_context = {'request_id': 'old', 'speech_end': 69.0}
        with patch.dict(self.globals, {'prepare_command': Mock()}) as patched:
            self.send('pick up the bottle')
            patched['prepare_command'].assert_not_called()
        self.node.say.assert_called_with('That request expired. Please repeat it.')

    def test_expired_pick_result_does_not_dispatch(self):
        clock = [100.0]
        self.node._inference.clock = lambda: clock[0]
        entered, release = self.hold(({'intent': 'manipulate_object', 'operation': 'pick', 'object_name': 'bottle'}, None))
        self.send('pick up the bottle')
        self.assertTrue(entered.wait(1))
        clock[0] = 131.0
        release.set()
        self.drain()
        self.node.manipulation_requester.send_pick_request.assert_not_called()
        self.node.record_guide.assert_not_called()
        self.node.say.assert_called_with('That request expired. Please repeat it.')

    def test_expiry_notice_waits_for_playback_and_interval(self):
        clock = [100.0]
        self.node._inference.clock = lambda: clock[0]
        notice = 'That request expired. Please repeat it.'
        for _ in range(10):
            self.node._say_load_notice(notice)
        self.node.say.assert_called_once()
        clock[0] = 116.0
        self.node._say_load_notice(notice)
        self.node.say.assert_called_once()
        self.node.speech_repeat.note_finished = Mock(return_value=False)
        self.node._speech_finished(SimpleNamespace(data=notice))
        self.node._say_load_notice(notice)
        self.assertEqual(self.node.say.call_count, 2)

    def test_recovery_refuses_without_queue_and_cancel_stays_available(self):
        clock = [100.0]
        self.node._inference.clock = lambda: clock[0]
        self.node._inference.retry_not_before = 115.0
        with patch.dict(self.globals, {'prepare_command': Mock()}) as patched:
            for _ in range(10):
                self.send('pick up the bottle')
            self.send('cancel')
            patched['prepare_command'].assert_not_called()
        self.assertIsNone(self.node._inference.pending)
        self.assertTrue(self.node._inference.recovering)

    def test_commands_during_speech_drop_silently_but_cancel_works(self):
        self.node._speaking_received(SimpleNamespace(data=True))
        with patch.dict(self.globals, {'prepare_command': Mock()}) as patched:
            for _ in range(10):
                self.send('pick up the bottle')
            patched['prepare_command'].assert_not_called()
        self.node.say.assert_not_called()
        self.node.task_controller.is_busy = Mock(return_value=True)
        self.node.task_controller.cancel_current = Mock(return_value=True)
        self.send('cancel')
        self.node.task_controller.cancel_current.assert_called_once()

    def test_old_transcription_after_speech_does_not_become_a_fresh_command(self):
        self.node._speech_busy = False
        self.node._speech_cutoff = 100.0
        self.node._inference.clock = lambda: 102.0
        self.node._voice_context = {'request_id': 'old', 'speech_end': 99.0}
        with patch.dict(self.globals, {'prepare_command': Mock()}) as patched:
            self.send('pick up the bottle')
            patched['prepare_command'].assert_not_called()
        self.node.say.assert_not_called()

    def test_fresh_input_after_speech_is_accepted(self):
        self.node._speech_busy = False
        self.node._speech_cutoff = 100.0
        self.node._inference.clock = lambda: 102.0
        self.node._voice_context = {'request_id': 'fresh', 'speech_end': 101.0}
        with patch.dict(self.globals, {'prepare_command': lambda text: (
                {'intent': 'question', 'text': text}, 'Answer.')}):
            self.send('What is it?')
            self.drain()
        self.node.say.assert_called_with('Answer.')


class TestVerbalTickets(unittest.TestCase):
    def test_stop_restart_drops_old_ticket(self):
        session = VerbalSession()
        session.start()
        old = session.begin('Old?')
        session.finish('stopped')
        session.start()
        new = session.begin('New?')
        self.assertIsNone(session.complete(old, 'Old answer'))
        self.assertEqual(session.complete(new, 'New answer')['answer'], 'New answer')
        self.assertEqual(len(session.questions), 1)

    def test_elapsed_includes_wait_before_applying(self):
        clock = [0.0]
        session = VerbalSession(clock=lambda: clock[0])
        session.start()
        ticket = session.begin('What?')
        clock[0] = 11.0
        self.assertEqual(session.complete(ticket, 'Late')['status'], 'timeout')
