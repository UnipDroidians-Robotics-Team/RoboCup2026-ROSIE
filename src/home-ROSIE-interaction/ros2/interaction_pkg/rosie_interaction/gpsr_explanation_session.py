"""On-demand spoken GPSR planning. No robot tools, command queue or session timer."""
import json

from .gpsr_explanation import explain_command, spoken_proposal
from .inference_worker import InferenceWorker


START = ('Starting the GPSR planning procedure. I will describe the steps without '
         'executing them. I will take three commands, one at a time. '
         'Please say Rosie followed by your command.')
COMPLETE = 'The GPSR planning procedure is complete.'
CANCELED = 'The GPSR planning procedure has been canceled.'


class GPSRExplanationSession:
    def __init__(self, say, on_finished, record=None, worker=None, explain=None):
        self.say, self.on_finished = say, on_finished
        self.record = record or (lambda *args: None)
        self.worker = worker or InferenceWorker()
        self.explain = explain or explain_command
        self.state = 'idle'
        self.pending_speech = None
        self.after_speech = None
        self.answered = 0

    @property
    def active(self):
        return self.state != 'idle'

    def start(self):
        # A canceled HTTP call may still occupy its single slot. Never spawn
        # another worker to bypass it, and never block ordinary Interaction NLU.
        if self.active or self.worker.pending is not None or self.worker.recovering:
            return False
        self.answered = 0
        self._speak(START, 'command')
        return True

    def _speak(self, text, next_state):
        self.state = 'speaking'
        self.pending_speech, self.after_speech = text, next_state
        self.say(text)

    def speech_finished(self, text):
        if text != self.pending_speech or self.pending_speech is None:
            return
        self.pending_speech = None
        self.state, self.after_speech = self.after_speech, None
        if self.state == 'cancel_after_speech':
            self._speak(CANCELED, 'canceled')
        elif self.state in ('completed', 'canceled', 'failed'):
            result = self.state
            self.state = 'idle'
            self.on_finished(result)

    def answer(self, text):
        if not isinstance(text, str) or not text.strip():
            return False
        if self.state != 'command' or self.worker.pending is not None or self.worker.recovering:
            return False
        self.state = 'processing'

        def apply(proposal, error):
            if self.state != 'processing':
                return
            try:
                if error is not None:
                    raise error
                speech = spoken_proposal(proposal)
            except Exception as exc:
                self.record('gpsr_explanation_error', type(exc).__name__ + ': ' + str(exc))
                self._speak("I couldn't prepare a complete plan. Please repeat your command.", 'command')
                return
            if proposal['status'] == 'clarify':
                self._speak(speech, 'command')
                return
            self.answered += 1
            self.record('gpsr_proposal_not_executed', json.dumps({
                'command': text, 'proposal': proposal, 'answered': self.answered}))
            if self.answered == 3:
                self._speak(speech + ' ' + COMPLETE, 'completed')
            else:
                self._speak(speech + ' Please say Rosie followed by your next command.', 'command')

        # No client HTTP timeout or command expiry in this requested procedure.
        # Its dedicated single slot leaves normal Interaction available after stop.
        if not self.worker.submit(lambda: self.explain(text, timeout=None), apply):
            self.state = 'command'
            return False
        return True

    def cancel(self):
        if not self.active:
            return False
        self.worker.invalidate()
        if self.pending_speech is not None:
            self.after_speech = 'cancel_after_speech'
        else:
            self._speak(CANCELED, 'canceled')
        return True

    def update(self):
        self.worker.poll()

    def close(self):
        self.worker.close()
