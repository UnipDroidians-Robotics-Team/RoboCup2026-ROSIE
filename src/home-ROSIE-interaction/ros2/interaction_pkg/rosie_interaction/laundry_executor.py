"""Door-gated arrival at the laundry; no washing or manipulation actions."""
from types import SimpleNamespace


ENTRY_START = "The laundry arrival procedure has started. I'm waiting for the entrance door to open."
ENTERED = "I've entered the arena. I'm going to the laundry."
COMPLETE = "I've arrived at the laundry. The laundry arrival procedure is complete."
CANCELED = "I've stopped the laundry arrival procedure."


class LaundryExecutor:
    entry_start, entered, complete, canceled = ENTRY_START, ENTERED, COMPLETE, CANCELED
    event_kind = 'laundry_step'
    scope = 'laundry_arrival_only'
    failure_notice = 'The laundry arrival procedure could not continue.'

    def __init__(self, navigation, door, say, on_finished, record=None):
        self.navigation, self.door = navigation, door
        self.say, self.on_finished = say, on_finished
        self.record = record or (lambda *args: None)
        self.active = False
        self.pending_speech = self.after_speech = None
        self.pending_action = self.stop_reason = None
        self.generation = self.operation = 0
        self.procedure = SimpleNamespace(state='idle')

    def start(self, start='Start', entrance='Entrance', destination='laundry'):
        locations = (start, entrance, destination)
        if (self.active or self.door is None or self.navigation.is_active() or self.door.is_active()
                or not all(isinstance(p, str) and p.strip() for p in locations)
                or len({p.strip().casefold() for p in locations}) != 3):
            return False
        self.generation += 1
        self.active = True
        self.stop_reason = self.pending_action = None
        self.procedure = SimpleNamespace(
            state='starting', scope=self.scope, failure_reason='',
            start_location=start.strip(), entrance_location=entrance.strip(),
            destination_location=destination.strip(), door_open_confirmed=False,
            entrance_reached=False, destination_reached=False)
        self.record(self.event_kind, 'Prepared at ' + start.strip() + '; initial positioning by the team')
        self._speak(self.entry_start, 'wait_door')
        return True

    def _speak(self, text, next_state):
        self.procedure.state = 'speaking'
        self.pending_speech, self.after_speech = text, next_state
        self.say(text)

    def speech_finished(self, text):
        if not self.active or self.pending_speech is None or text != self.pending_speech:
            return
        next_state = self.after_speech
        self.pending_speech = self.after_speech = None
        if self.stop_reason == 'canceled' and next_state != 'canceled':
            self._speak(self.canceled, 'canceled')
            return
        self.procedure.state = next_state
        if next_state == 'wait_door':
            self._dispatch('door')
        elif next_state == 'go_destination':
            self._dispatch('destination')
        elif next_state in ('completed', 'canceled', 'failed'):
            self.active = False
            self.on_finished(next_state)

    def _dispatch(self, leg):
        if not self.active or self.stop_reason or self.pending_action is not None:
            return
        if leg != 'door' and not self.procedure.door_open_confirmed:
            return
        requester = self.door if leg == 'door' else self.navigation
        self.operation += 1
        ticket = (self.generation, self.operation)
        self.pending_action = (ticket, leg, requester)
        self.procedure.state = 'waiting_for_door' if leg == 'door' else 'navigating_' + leg
        callback = lambda success: self._result(ticket, success)
        try:
            accepted = (requester.send_request(timeout_seconds=0.0, on_finished=callback)
                        if leg == 'door' else requester.send_request(
                            getattr(self.procedure, leg + '_location'), announce=False, on_finished=callback))
        except Exception as exc:
            self.record(self.event_kind, 'Request could not be confirmed: ' + str(exc))
            accepted = False
        # Synchronous callbacks may already have dispatched the next operation.
        if not accepted and self.pending_action is not None and self.pending_action[0] == ticket:
            if requester.is_active():
                self._stop_pending('failed')
            else:
                self.pending_action = None
                self._failed(leg)

    def _result(self, ticket, success):
        if not self.active or self.pending_action is None or self.pending_action[0] != ticket:
            return
        _, leg, requester = self.pending_action
        if requester.is_active():
            self._stop_pending('failed')
            return
        self.pending_action = None
        if self.stop_reason == 'canceled':
            self._speak(self.canceled, 'canceled')
            return
        if self.stop_reason or success is not True:
            self._failed(leg)
            return
        if leg == 'door':
            self.procedure.door_open_confirmed = True
            self.record(self.event_kind, 'Door opening confirmed by terminal result')
            self._dispatch('entrance')
        else:
            setattr(self.procedure, leg + '_reached', True)
            self.record(self.event_kind, 'Arrival confirmed at ' + getattr(self.procedure, leg + '_location'))
            self._speak(self.entered, 'go_destination') if leg == 'entrance' else self._speak(self.complete, 'completed')

    def _failed(self, leg):
        self.procedure.failure_reason = 'Failed at ' + leg
        self.record(self.event_kind, self.procedure.failure_reason)
        message = ("I couldn't confirm the entrance door opening." if leg == 'door'
                   else "I couldn't reach " + getattr(self.procedure, leg + '_location') + '.')
        self._speak(message + ' ' + self.failure_notice, 'failed')

    def _stop_pending(self, reason):
        self.stop_reason = self.stop_reason or reason
        self.procedure.state = 'stopping'
        try:
            self.pending_action[2].cancel_current()
        except Exception as exc:
            self.record(self.event_kind, 'Cancellation unconfirmed: ' + str(exc))
        # Hold task selection until the actual terminal result, not the cancel ACK.

    def request_cancel(self):
        if not self.active or self.stop_reason == 'canceled':
            return False
        if self.pending_action is not None:
            self._stop_pending('canceled')
        else:
            self.stop_reason = 'canceled'
            if self.pending_speech is None:
                self._speak(self.canceled, 'canceled')
        return True
