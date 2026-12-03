"""Minimal six-question Verbal Interaction session; not a fifth competition FSM.

Only recognized questions can be counted. This class does not infer that a
silenced/missed microphone input was a question or that an answer is correct.
"""

import time
import uuid
import math


class VerbalSession:
    QUESTION_COUNT = 6
    QUESTION_SECONDS = 10.0
    SESSION_SECONDS = 300.0

    def __init__(self, clock=None):
        self.clock = clock or time.monotonic
        self.active = False
        self.run_id = ''
        self.started_at = None
        self.ended_at = None
        self.reason = ''
        self.questions = []
        self.pending = None

    def start(self):
        if self.active:
            return False
        self.active = True
        self.run_id = uuid.uuid4().hex
        self.started_at = self.clock()
        self.ended_at = None
        self.reason = ''
        self.questions = []
        self.pending = None
        return True

    def expired(self):
        return (self.active and self.clock() - self.started_at >= self.SESSION_SECONDS)

    def finish(self, reason):
        if not self.active:
            return False
        if self.pending is not None:
            self.pending['item']['status'] = 'unanswered'
            self.pending = None
        self.active = False
        self.ended_at = self.clock()
        self.reason = reason
        return True

    def begin(self, question, speech_end=None):
        """Reserve one question on the ROS thread before asynchronous inference."""
        if not self.active or self.pending is not None:
            return None
        if self.expired():
            self.finish('time_limit')
            return None
        if not isinstance(question, str) or not question.strip():
            return None
        if len(self.questions) >= self.QUESTION_COUNT:
            return None
        received_at = self.clock()
        origin = (speech_end if type(speech_end) in (int, float)
                  and math.isfinite(speech_end) and 0 <= speech_end <= received_at
                  else received_at)
        item = {
            'number': len(self.questions) + 1,
            'question': question.strip()[:2000], 'answer': '',
            'generation_seconds': 0.0, 'latency_seconds': None,
            'timing_status': 'unavailable', 'status': 'pending',
        }
        self.questions.append(item)
        self.pending = dict(item=item, received_at=received_at, origin=origin)
        return self.pending

    def complete(self, ticket, answer):
        """Apply only the current question; stop/restart invalidates old tickets."""
        if not self.active or ticket is not self.pending:
            return None
        self.pending = None
        received_at, origin = ticket['received_at'], ticket['origin']
        item = ticket['item']
        completed_at = self.clock()
        delay = max(0.0, completed_at - received_at)
        elapsed = max(0.0, completed_at - origin)
        within_session = completed_at - self.started_at < self.SESSION_SECONDS
        valid_answer = isinstance(answer, str) and bool(answer.strip())
        on_time = valid_answer and elapsed <= self.QUESTION_SECONDS and within_session
        item.update({
            'answer': answer.strip()[:2000] if on_time else '',
            'generation_seconds': round(delay, 3),
            'status': 'answered' if on_time else ('timeout' if elapsed > self.QUESTION_SECONDS or not within_session else 'unanswered'),
        })
        if not within_session:
            self.finish('time_limit')
        elif len(self.questions) == self.QUESTION_COUNT:
            self.finish('six_questions')
        return item

    def receive(self, question, answer_fn, speech_end=None):
        """Synchronous adapter for callers without a ROS executor."""
        ticket = self.begin(question, speech_end)
        if ticket is None:
            return None
        try:
            answer = answer_fn(ticket['item']['question'])
        except Exception:
            answer = None
        return self.complete(ticket, answer)

    def snapshot(self):
        return {
            'run_id': self.run_id,
            'finished_reason': self.reason or 'running',
            'limit_questions': self.QUESTION_COUNT,
            'recognized_questions': len(self.questions),
            'unobserved_questions': max(0, self.QUESTION_COUNT - len(self.questions)),
            'elapsed_seconds': round(max(0, (self.ended_at if self.ended_at is not None
                                             else self.clock()) - self.started_at), 3)
                               if self.started_at is not None else 0.0,
            'questions': [dict(item) for item in self.questions],
        }
