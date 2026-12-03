"""Door-gated inspection entry and referee-authorized exit; no safety certification."""
import re
import time
from types import SimpleNamespace

from .wake_words import WAKE_WORD_FRAGMENT


def exit_authorized(text):
    """Exact agreed command; the STT gate requires the wake word before stripping it."""
    if not isinstance(text, str):
        return False
    value = re.sub(r'[.,!?;:]+', ' ', text.lower())
    value = ' '.join(value.split())
    value = re.sub(r'^' + WAKE_WORD_FRAGMENT + r'\s+', '', value)
    return value == 'exit the arena'


class SecurityInspectionExecutor:
    def __init__(self, navigation, say, on_finished, *, door=None, clock=None, record=None):
        self.navigation, self.say, self.on_finished = navigation, say, on_finished
        self.door = door
        self.clock = clock or time.monotonic
        self.record = record or (lambda *args: None)
        self.active = False
        self.pending_speech = ''
        self.pending_navigation = self.pending_door = False
        self.generation = self.operation = 0
        self.procedure = SimpleNamespace(state='idle')

    @property
    def awaiting_exit(self):
        return self.active and self.procedure.state == 'awaiting_exit'

    def start(self, start='Start', entrance='Entrance', secure='Secure', exit='Exit'):
        if self.active or self.navigation.is_active() or self.door is None or self.door.is_active():
            return False
        locations = (start, entrance, secure, exit)
        if (not all(isinstance(s, str) and s.strip() for s in locations)
                or len({s.strip().casefold() for s in locations}) != 4):
            return False
        self.active = True
        self.generation += 1
        self.pending_navigation = self.pending_door = False
        self.stop_reason = None
        # The referee's door opening starts the timed test, not preparation outside.
        self.started = None
        self.procedure = SimpleNamespace(
            state='starting', failure_reason='', start_location=start.strip(),
            entrance_location=entrance.strip(), secure_location=secure.strip(),
            exit_location=exit.strip(), entrance_reached=False, secure_reached=False,
            exit_reached=False, door_open_confirmed=False, exit_authorized=False,
            committee_approval='not_assessed', scope='door_gated_inspection_and_exit')
        self.record('inspection_step', 'Prepared at Start; initial positioning is by the team')
        self._announce("The safety inspection procedure has started. I'm waiting for the entrance door to open.",
                       self._wait_door)
        return True

    def _announce(self, text, after):
        self.procedure.state = 'speaking'
        self.pending_speech, self.after_speech = text, after
        self.speech_started = self.clock()
        self.say(text)

    def speech_finished(self, text):
        if not self.active or not self.pending_speech or text != self.pending_speech:
            return False
        self.update()
        if not self.active or self.stop_reason:
            return False
        after = self.after_speech
        self.pending_speech, self.after_speech = '', None
        after()
        return True

    def _wait_door(self):
        self.procedure.state = 'waiting_for_door'
        self.pending_door = True
        self.operation += 1
        ticket = (self.generation, self.operation)
        try:
            accepted = self.door.send_request(
                timeout_seconds=0.0, on_finished=lambda ok: self._door_finished(ticket, ok))
        except Exception:
            accepted = False
        if not accepted and self.active and self.pending_door:
            if not self.door.is_active():
                self.pending_door = False
            self._stop('failed', 'The entrance door observation could not be started or confirmed.')

    def _door_finished(self, ticket, success):
        if not self.active or ticket != (self.generation, self.operation) or not self.pending_door:
            return
        if self.door.is_active():
            self._stop('failed', 'The door observation has not finished.')
            return
        self.pending_door = False
        if self.stop_reason:
            self._finish(self.stop_reason)
        elif success is not True:
            self._stop('failed', 'The entrance door opening could not be confirmed.')
        else:
            self.started = self.clock()
            self.procedure.door_open_confirmed = True
            self.record('inspection_step', 'Entrance door CLOSED -> OPEN confirmed; timed test started')
            self._navigate('entrance')

    def _await_exit(self):
        self.procedure.state = 'awaiting_exit'

    def answer(self, text):
        if not self.awaiting_exit:
            return False
        self.update()
        if not self.awaiting_exit or not exit_authorized(text):
            return False
        self.procedure.exit_authorized = True
        self.record('inspection_permission', 'Exit authorized by agreed voice command')
        self._announce("Thank you. I'm leaving the arena now.", lambda: self._navigate('exit'))
        return True

    def _navigate(self, leg):
        if not self.active or self.stop_reason or not self.procedure.door_open_confirmed:
            return
        if leg == 'exit' and not self.procedure.exit_authorized:
            return
        self.procedure.state = 'navigating_' + leg
        self.pending_navigation = True
        self.operation += 1
        ticket = (self.generation, self.operation)
        target = getattr(self.procedure, leg + '_location')
        try:
            accepted = self.navigation.send_request(
                target, announce=False,
                on_finished=lambda success: self._arrived(ticket, leg, success))
        except Exception:
            accepted = False
        if not accepted and self.active and self.pending_navigation:
            if not self.navigation.is_active():
                self.pending_navigation = False
            self._stop('failed', 'Navigation could not be started or confirmed.')

    def _arrived(self, ticket, leg, success):
        if not self.active or ticket != (self.generation, self.operation) or not self.pending_navigation:
            return
        if self.navigation.is_active():
            self._stop('failed', 'Navigation stop could not be confirmed.')
            return
        self.pending_navigation = False
        if self.stop_reason:
            self._finish(self.stop_reason)
            return
        self.update()
        if not self.active:
            return
        if success is not True:
            self._stop('failed', 'I could not reach the ' + leg + ' point.')
            return
        setattr(self.procedure, leg + '_reached', True)
        self.record('inspection_step', leg + ' arrival confirmed')
        if leg == 'entrance':
            self._announce("I've entered the arena. I'm going to the safety inspection point.",
                           lambda: self._navigate('secure'))
        elif leg == 'secure':
            self._announce("I'm ready for inspection. When you're finished, please say 'Rosie, exit the arena.'",
                           self._await_exit)
        else:
            self._announce("I've left the arena. The safety inspection route is complete.",
                           lambda: self._finish('completed'))

    def request_cancel(self):
        if not self.active:
            return False
        self._stop('cancelled', '')
        return True

    def _stop(self, reason, detail):
        self.stop_reason = self.stop_reason or reason
        if detail:
            self.procedure.failure_reason = detail
        self.pending_speech, self.after_speech = '', None
        self.procedure.state = 'stopping'
        if (self.pending_navigation or self.pending_door or self.navigation.is_active()
                or (self.door and self.door.is_active())):
            self.last_cancel = self.clock()
            self._cancel_operations()
            # Cancellation ACK or an idle flag alone is not a terminal result.
        else:
            self._finish(self.stop_reason)

    def update(self):
        if not self.active:
            return
        if self.stop_reason:
            if self.clock() - self.last_cancel >= 2:
                self.last_cancel = self.clock()
                self._cancel_operations()
            return
        if self.started is not None and self.clock() - self.started >= 180:
            self._stop('timeout', 'The three-minute inspection time limit was reached.')
        elif self.pending_speech and self.clock() - self.speech_started >= 50:
            self._stop('failed', 'The task announcement could not be confirmed.')

    def _cancel_operations(self):
        for requester in (self.navigation, self.door):
            if requester is not None and requester.is_active():
                try:
                    requester.cancel_current()
                except Exception:
                    # Retain the selection until a terminal result confirms the stop.
                    self.procedure.failure_reason = 'Operation stop could not be confirmed.'

    def _finish(self, result):
        if not self.active:
            return
        self.active = False
        self.pending_speech, self.after_speech = '', None
        self.procedure.state = result
        if result in ('failed', 'timeout'):
            self.say(self.procedure.failure_reason)
        self.on_finished(result)
