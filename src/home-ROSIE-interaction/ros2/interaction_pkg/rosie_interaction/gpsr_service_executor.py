"""Door-gated GPSR positioning, followed by spoken planning at the command point."""
from .gpsr_explanation_session import GPSRExplanationSession, CANCELED


ENTRY_START = "The GPSR procedure has started. I'm waiting for the entrance door to open."
ENTERED = "I've entered the arena. I'm going to the command reception point."
READY = ("I've arrived at the command reception point. I will take three commands, one at a time, "
         'and describe the proposed steps without executing them. '
         'Please say Rosie followed by your command.')


class GPSRServiceExecutor(GPSRExplanationSession):
    def __init__(self, navigation, door, say, on_finished, record=None, **kwargs):
        super().__init__(say, on_finished, record, **kwargs)
        self.navigation, self.door = navigation, door
        self.generation = self.operation = 0
        self.pending_action = None
        self.stop_reason = None
        self.entry = {}

    def start(self, start='Start', entrance='Entrance', command_point='StartHuman'):
        locations = (start, entrance, command_point)
        if (self.active or self.worker.pending is not None or self.worker.recovering
                or self.door is None or self.navigation.is_active() or self.door.is_active()
                or not all(isinstance(p, str) and p.strip() for p in locations)
                or len({p.strip().casefold() for p in locations}) != 3):
            return False
        self.generation += 1
        self.pending_action = None
        self.stop_reason = None
        self.answered = 0
        self.entry = dict(start=start.strip(), entrance=entrance.strip(),
                          command_point=command_point.strip(), door_open=False,
                          entrance_reached=False, command_point_reached=False)
        self.record('gpsr_entry_step', 'Prepared at ' + start.strip() + '; initial positioning by the team')
        self._speak(ENTRY_START, 'wait_door')
        return True

    def speech_finished(self, text):
        super().speech_finished(text)
        if self.state == 'wait_door' and self.pending_action is None:
            self._dispatch('door')
        elif self.state == 'go_command_point' and self.pending_action is None:
            self._dispatch('command_point')

    def _dispatch(self, leg):
        if not self.active or self.stop_reason or self.pending_action is not None:
            return
        if leg != 'door' and not self.entry['door_open']:
            return
        requester = self.door if leg == 'door' else self.navigation
        self.operation += 1
        ticket = (self.generation, self.operation)
        self.pending_action = (ticket, leg, requester)
        self.state = 'waiting_for_door' if leg == 'door' else 'navigating_' + leg
        callback = lambda success: self._result(ticket, success)
        try:
            accepted = (requester.send_request(timeout_seconds=0.0, on_finished=callback)
                        if leg == 'door' else requester.send_request(
                            self.entry[leg], announce=False, on_finished=callback))
        except Exception as exc:
            self.record('gpsr_entry_step', 'Request could not be confirmed: ' + str(exc))
            accepted = False
        # A requester may complete synchronously; never apply this to its next operation.
        if not accepted and self.pending_action is not None and self.pending_action[0] == ticket:
            if requester.is_active():
                self._stop_pending('failed')
            else:
                self.pending_action = None
                self._entry_failed(leg)

    def _result(self, ticket, success):
        if not self.active or self.pending_action is None or self.pending_action[0] != ticket:
            return
        _, leg, requester = self.pending_action
        if requester.is_active():
            # Unknown goal outcome: hold selection and request cancellation.
            self._stop_pending('failed')
            return
        self.pending_action = None
        if self.stop_reason:
            if self.stop_reason == 'canceled':
                self._speak(CANCELED, 'canceled')
            else:
                self._entry_failed(leg)
            return
        if success is not True:
            self._entry_failed(leg)
            return
        if leg == 'door':
            self.entry['door_open'] = True
            self.record('gpsr_entry_step', 'Entrance door CLOSED -> OPEN confirmed by terminal result')
            self._dispatch('entrance')
        else:
            self.entry[leg + '_reached'] = True
            self.record('gpsr_entry_step', 'Arrival confirmed at ' + self.entry[leg])
            if leg == 'entrance':
                self._speak(ENTERED, 'go_command_point')
            else:
                self._speak(READY, 'command')

    def _entry_failed(self, leg):
        self.record('gpsr_entry_step', 'Entry failed at ' + leg)
        message = ("I couldn't confirm the entrance door opening." if leg == 'door'
                   else "I couldn't reach " + self.entry[leg] + '.')
        self._speak(message + ' The GPSR procedure could not continue.', 'failed')

    def _stop_pending(self, reason):
        self.stop_reason = self.stop_reason or reason
        self.state = 'stopping'
        if self.pending_action is not None:
            requester = self.pending_action[2]
            try:
                requester.cancel_current()
            except Exception as exc:
                self.record('gpsr_entry_step', 'Cancellation unconfirmed: ' + str(exc))
        # Cancellation acceptance does not release selection. Wait for terminal callback.

    def cancel(self):
        if self.pending_action is not None:
            self.worker.invalidate()
            self._stop_pending('canceled')
            return True
        return super().cancel()
