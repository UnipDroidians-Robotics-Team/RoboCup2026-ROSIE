"""One inference at a time; no ROS objects, action dispatch or queued commands."""
from concurrent.futures import Future
from threading import Thread, Event
from http.client import HTTPException
import time

from .inference_limits import inference_scope, note_transport_failure, RequestExpired


class InferenceWorker:
    def __init__(self, clock=None):
        self.pending = None
        self.generation = 0
        self.closed = False
        self.clock = clock or time.monotonic
        self.retry_not_before = 0.0
        self.retry_delay = 15.0

    @property
    def recovering(self):
        return self.clock() < self.retry_not_before

    def invalidate(self):
        # A running HTTP call cannot be killed safely. Keep its slot occupied
        # until it ends, but never apply its obsolete result.
        self.generation += 1
        if self.pending is not None:
            self.pending[1].cancel_event.set()

    def submit(self, compute, apply, deadline=None):
        if self.closed or self.pending is not None or self.recovering:
            return False
        future = Future()
        future.deadline = deadline
        future.transport_failed = False
        future.cancel_event = Event()
        self.pending = (self.generation, future, apply)

        def run():
            result, failure = None, None
            with inference_scope(deadline, self.clock, future.cancel_event) as attempt:
                try:
                    if future.cancel_event.is_set() or (deadline is not None and self.clock() >= deadline):
                        raise RequestExpired('Request expired before computation')
                    result = compute()
                except Exception as exc:
                    if isinstance(exc, (OSError, HTTPException)):
                        note_transport_failure(exc)
                    failure = exc
                future.transport_failed = attempt['transport_failed']
            # Publish failure metadata before marking the future complete.
            if failure is None:
                future.set_result(result)
            else:
                future.set_exception(failure)

        Thread(target=run, name="rosie-inference", daemon=True).start()
        return True

    def poll(self):
        if self.pending is None or not self.pending[1].done():
            return
        generation, future, apply = self.pending
        self.pending = None
        # Even a canceled request can leave inference running at the server.
        # This delay reduces retry pressure; it is not proof of server idleness.
        if future.transport_failed:
            self.retry_not_before = self.clock() + self.retry_delay
        if self.closed or generation != self.generation:
            return
        try:
            result, error = future.result(), None
        except Exception as exc:
            result, error = None, exc
        if future.deadline is not None and self.clock() >= future.deadline:
            result, error = None, RequestExpired('Request expired before dispatch')
        # Called exclusively by the ROS executor, never the worker thread.
        apply(result, error)

    def close(self):
        self.closed = True
        self.invalidate()


def prepare_command(text):
    """Compute the existing interpretation/answer without touching the robot."""
    from .interaction_nlu import interpret_text
    from .interaction_core import processar_mensagem
    from .question_response import responder_pergunta

    message = interpret_text(text)
    guide = processar_mensagem(message) if message is not None else None
    answer = (responder_pergunta(guide['text'])
              if guide is not None and guide['intent'] == 'question' else None)
    return guide, answer
