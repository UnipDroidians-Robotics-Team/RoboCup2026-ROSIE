"""HRI 5.1 flow; transport independent, connected through HumanExecutor.

Operation names below are internal boundaries, NOT proposed ROS interfaces.
FocusPerson aligns once for introductions; no continuous gaze.
An adapter must report fresh observations, confirmed motion stops and speech
completion. Guest arrival is direct; seating is chosen by the guest.
No procedure deadline cancels a pending step; explicit Action failures still fail.
"""
import copy
import re
import time

from .personal_recognition_executor import parse_name_answer, name_was_declined
from .vision_persons import name_key


PREPARATION_WAIT_SECONDS = 10.0
SEAT_GRACE_SECONDS = 5.0
NEXT_GUEST_WAIT_SECONDS = 5.0
CAPABILITIES = frozenset({
    'navigate', 'guest_at_door', 'approach', 'focus_once',
    'register', 'verify_name',
    'stop_all',
})


def drink_answer(text):
    if not isinstance(text, str):
        return None
    value = text.strip(' .!?').replace('’', "'")
    value = re.sub(r"^(?:(?:my )?favou?rite drink is|i prefer|i like|it is|it's)\s+",
                   '', value, flags=re.I)
    if (not value or len(value) > 80 or len(value.split()) > 8
            or not re.fullmatch(r"[^\W\d_][\w '\-]*", value)
            or re.search(r"\b(?:no|yes|stop|cancel|unknown|nothing|maybe|"
                         r"don't|not|inaudible|name|what|who|where|help)\b", value, re.I)):
        return None
    return value


class HumanProcedure:
    """Two guests through mutual introductions; no ROS side effects.

    request(id, operation, arguments) submits one operation. complete() must be
    called with the SAME id only when its documented condition holds.
    focus_once means terminal alignment success. follow_start means tracking
    established, not goal acceptance; follow_stop MUST await a terminal result.
    stop_all includes any Action still alive. Perception adapters must enforce freshness.
    """
    def __init__(self, say, request, on_finished, listen, *, clock=None,
                 capabilities=(), assisted_bag=False, start_location='human', living_room='TvRoom',
                 on_started=None):
        self.say, self.request, self.on_finished, self.listen = say, request, on_finished, listen
        self.clock = clock or time.monotonic
        self.capabilities = frozenset(capabilities)
        self.start_location, self.living_room = start_location, living_room
        self.assisted_bag = assisted_bag
        self.on_started = on_started or (lambda: None)
        self.official_started = False
        self.reception = 'Reception'
        self.state = 'idle'
        self.serial = 0
        self.pending = None
        self.speech = None
        self.guests = []
        self.bag = 'empty'
        self.failure = ''

    @property
    def active(self):
        return self.state not in ('idle', 'completed', 'failed', 'cancelled', 'timeout')

    def missing_capabilities(self):
        return sorted(CAPABILITIES - self.capabilities)

    def start(self):
        if self.active or self.bag != 'empty' or self.missing_capabilities():
            return False
        if not all(isinstance(s, str) and s.strip() for s in (self.start_location, self.reception, self.living_room)):
            return False
        self.official_started = False
        self.guests = []
        self.failure = ''
        self.current = None
        self.host = None
        self.focused = self.following = False
        self._speak(f"I'll go to {self.start_location} to prepare.",
                    lambda: self._op('navigate', {'location': self.start_location}, self._prepared))
        return True

    def _prepared(self, _):
        self._speak(f"I've reached {self.start_location}. I'm getting ready to begin.",
                    self._wait_start)

    def _wait_start(self):
        self.state = 'start_delay'
        self.since = self.clock()
        self.listen('off')

    def _start_official(self):
        self.started = self.clock()
        self.official_started = True
        self.on_started()
        self._speak("I'm starting the assisted Human Robot Interaction task." if self.assisted_bag
                    else "I'm starting the Human Robot Interaction task.",
                    self._go_reception)

    def snapshot(self):
        return {'state': self.state, 'official_started': self.official_started,
                'start_location': self.start_location, 'guests': copy.deepcopy(self.guests),
                'host': copy.deepcopy(getattr(self, 'host', None)),
                'bag_mode': 'not executed',
                'completion_stage': 'guest_introductions',
                'arrival_trigger': 'direct', 'seating_mode': 'guest_choice',
                'preparation_wait_seconds': PREPARATION_WAIT_SECONDS,
                'bag': self.bag, 'failure': self.failure,
                'pending': copy.deepcopy(self.pending),
                'scope': 'human_robot_interaction'}

    def _speak(self, text, after):
        self.listen('off')
        self.state = 'speaking'
        self.speech = text
        self.speech_after = after
        self.since = self.clock()
        self.say(text)

    def speech_finished(self, text):
        if self.state != 'speaking' or text != self.speech:
            return False
        self.speech = None
        self.speech_after()
        return True

    def _op(self, kind, arguments, after):
        self.listen('off')
        self.serial += 1
        self.state = kind
        self.since = self.clock()
        self.pending = {'id': self.serial, 'operation': kind, 'arguments': copy.deepcopy(arguments)}
        self.after = after
        if kind == 'receive_bag':
            self.bag = 'uncertain'  # Even cancellation may leave a physical load.
        try:
            self.request(self.serial, kind, copy.deepcopy(arguments))
        except Exception:
            if kind == 'stop_all':
                self.state = 'stopping'  # Never infer physical stop from a transport error.
                self.failure = 'Stop could not be confirmed.'
            else:
                self.abort('failed', 'The requested operation could not be confirmed.')

    def complete(self, operation_id, success, data=None):
        if not self.active or self.pending is None or self.pending['id'] != operation_id:
            return False
        kind = self.pending['operation']
        data = data if isinstance(data, dict) else {}
        if kind == 'stop_all':
            if success is not True or data.get('stopped') is not True:
                return False  # Keep selection locked until confirmed.
            self.pending = None
            self.focused = self.following = False
            self.state = self.stop_reason
            self.on_finished(self.state)
            return True
        self.pending = None
        if success is not True:
            self.abort('failed', f'{kind} failed.')
            return True
        if kind == 'follow_start':
            self.following = True
        elif kind == 'follow_stop':
            if data.get('stopped') is not True:
                self.abort('failed', 'Following stop was not confirmed.')
                return True
            self.following = False
        self.after(data)
        return True

    def _go_reception(self):
        self._op('navigate', {'location': self.reception}, self._wait_guest)

    def _wait_guest(self, _=None):
        self._op('guest_at_door', {'exclude_names': [g['name'] for g in self.guests]}, self._guest_found)

    @staticmethod
    def _target(data):
        if data.get('identified') is True and name_key(data.get('name')):
            return {'name': ' '.join(data['name'].split())}
        track = data.get('track_id')
        if data.get('identified') is False and type(track) is int and track > 0:
            return {'track_id': track}
        return None

    def _guest_found(self, data):
        target = self._target(data)
        if target is None:
            self.abort('failed', 'No unambiguous guest at the entrance.')
            return
        self.current = {'number': len(self.guests) + 1, 'target': target, 'name': '', 'drink': ''}
        self._op('approach', {**target, 'distance': 1.0},
                 lambda _: self._ask_name())

    def _ask_name(self):
        self.retries = 0
        self._ask("Welcome! I'm Rosie. What's your name?", 'name')

    def _ask(self, text, slot):
        def ready():
            self.state = 'awaiting_' + slot
            self.since = self.clock()
            self.listen(slot)
        self._speak(text + ' Please start your answer with Rosie.', ready)

    def _retry(self, slot):
        self.retries += 1
        if self.retries > 2:
            self.abort('failed', 'I could not understand the requested information.')
        else:
            if slot in ('loaded', 'delivered'):
                self._ask(f"When you are done, please say Rosie, bag {slot}.", slot)
                return
            detail = {'name': 'name', 'drink': 'favorite drink'}[slot]
            self._ask(f"Sorry, I didn't catch your {detail}. Could you repeat it?", slot)

    def answer(self, text):
        if self.state in ('awaiting_loaded', 'awaiting_delivered'):
            if not isinstance(text, str):
                return False
            phrase = text.strip(' .!?').casefold()
            if self.state == 'awaiting_loaded' and phrase == 'bag loaded':
                self.bag = 'on robot (human confirmed)'
                self._op('host_seated', {}, self._invite_host)
                return True
            if self.state == 'awaiting_delivered' and phrase == 'bag delivered':
                self.bag = 'empty'
                self._speak('The Human Robot Interaction task is complete.', self._finish)
                return True
            return False
        if self.state not in ('awaiting_name', 'awaiting_drink'):
            return False
        slot = self.state.removeprefix('awaiting_')
        if slot == 'name':
            name = None if name_was_declined(text) else parse_name_answer(text)
            if isinstance(text, str) and re.search(
                    r"\b(?:don't know|do not know|not sure|no idea|maybe|inaudible|non.english)\b",
                    text.replace('’', "'"), re.I):
                name = None
            record = self.current
            known = record['target'].get('name')
            if (name is None or (known and name_key(known) != name_key(name))
                    or any(name_key(g['name']) == name_key(name) for g in self.guests)):
                self._retry('name')
            else:
                record['name'] = known or name
                if known:
                    self._verify_identity(record)
                else:
                    self._speak(f"Thank you, {name}. Please look at me while I remember you.",
                                lambda: self._op('register', {'name': name, **record['target']},
                                                 lambda _: self._verify_identity(record)))
        elif slot == 'drink':
            drink = drink_answer(text)
            if drink is None:
                self._retry('drink')
            else:
                self.current['drink'] = drink
                self._speak(f"Got it. Welcome, {self.current['name']}! {drink[0].upper() + drink[1:]} is a great choice. "
                            "I've saved your name and favorite drink. Please follow me to the living room.",
                            lambda: self._op('navigate', {'location': self.living_room}, self._living_room))

        return True

    def _verify_identity(self, record):
        self._op('verify_name', {'name': record['name'], 'fresh': True},
                 lambda data: self._identity_ready(record, data))

    def _identity_ready(self, record, data):
        if data.get('identified') is not True or name_key(data.get('name')) != name_key(record['name']):
            self.abort('failed', 'Vision did not confirm the registered name.')
            return
        record['name'] = data['name']
        record['target'] = {'name': data['name']}
        self._drink_question()

    def _drink_question(self):
        self.retries = 0
        self._ask(f"Nice to meet you, {self.current['name']}. What's your favorite drink?", 'drink')

    def _living_room(self, _):
        # Navigation's terminal success includes the saved TvRoom orientation.
        # Do not wait for reacquisition, free-seat search or seating confirmation.
        self.current['seat'] = None
        self.current['seat_selection'] = 'guest_choice'
        self.current['seating_confirmation'] = 'unverified'
        self._speak(f"{self.current['name']}, please choose the best available seat and sit down.",
                    self._seat_grace)

    def _seat_grace(self):
        self.state = 'seat_grace'
        self.since = self.clock()

    def _guest_ready(self):
        self.guests.append(copy.deepcopy(self.current))
        if len(self.guests) == 1:
            self._speak(f"I'll return to {self.start_location} to wait for the second guest.",
                        lambda: self._op('navigate', {'location': self.start_location},
                                         self._wait_next_guest))
        else:
            self._introduce(0)

    def _wait_next_guest(self, _):
        self._speak("I'm waiting for the second guest.",
                    self._next_guest_delay)

    def _next_guest_delay(self):
        # Count only after arrival AND the announcement have finished.
        self.state = 'next_guest_delay'
        self.since = self.clock()

    def _introduce(self, index):
        listener, other = self.guests[index], self.guests[1 - index]
        # Fresh named focus, not the saved seat: guests may have changed seats.
        self._op('focus_once', {'name': listener['name'], 'fresh': True}, lambda _: self._speak(
            f"{listener['name']}, this is {other['name']}. Their favorite drink is {other['drink']}.",
            lambda: self._introduce(1) if index == 0 else self._introductions_complete()))

    def _introductions_complete(self):
        self._speak('The Human Robot Interaction task is complete.', self._finish)

    def _request_bag(self):
        # Focus alignment is terminal before approaching and moving the arm.
        self._speak(f"{self.guests[1]['name']}, may I take the bag for our host?",
                    lambda: self._op('approach', {'name': self.guests[1]['name'], 'distance': 1.0},
                        self._receive_bag))

    def _receive_bag(self, _):
        if self.assisted_bag:
            self.retries = 0
            self.bag = 'loading (unconfirmed)'
            self._ask("Please place the bag securely on my tray. When it is secure, say Rosie, bag loaded.", 'loaded')
        else:
            self._op('receive_bag', {'allow_base_motion': False}, self._bag_received)

    def _bag_received(self, data):
        if data.get('holding') != 'bag':
            self.abort('failed', 'The manipulation result did not report a held bag.')
            return
        self.bag = 'bag'
        # Transport adapter must also await the manipulation-owned TTS drain.
        self._op('host_seated', {}, self._invite_host)

    def _invite_host(self, data):
        self.host = {'track_id': data['track_id'], 'seat': data['seat']}
        self._speak("I have the bag. Could the host please stand up and show me the way?",
                    lambda: self._op('host_standing', self.host, self._host_stood))

    def _host_stood(self, _):
        self._speak("I'm ready to follow you. Raise your hand when we arrive.",
                    lambda: self._op('follow_start', {'track_id': self.host['track_id']}, self._following))

    def _following(self, _):
        self.state = 'following'
        self.since = self.clock()

    def host_raised_hand(self):
        if self.state != 'following':
            return False
        self._op('follow_stop', {}, self._after_follow_stop)
        return True

    def _after_follow_stop(self, _):
        if self.assisted_bag:
            self.retries = 0
            self._ask("We have arrived. Please take the bag from my tray and put it on the floor here. "
                      "When you are done, say Rosie, bag delivered.", 'delivered')
        else:
            self._speak("I'll put the bag down here.", self._drop)

    def _drop(self):
        if self.bag != 'bag' or self.following or self.focused:
            self.abort('failed', 'The bag or the stopped base could not be confirmed.')
            return
        self._op('drop_bag', {'allow_base_motion': False}, self._dropped)

    def _dropped(self, data):
        if data.get('holding') != '':
            self.abort('failed', 'The manipulation result did not confirm release of the bag.')
            return
        self.bag = 'empty'
        self._speak('The Human Robot Interaction task is complete.', self._finish)

    def _finish(self):
        self.state = 'completed'
        self.listen('off')
        self.on_finished('completed')

    def abort(self, reason='cancelled', detail=''):
        if not self.active or self.state in ('stop_all', 'stopping'):
            return False
        self.failure, self.stop_reason = detail, reason
        self.speech = None
        self._op('stop_all', {}, lambda _: None)
        return True

    def tracking_lost(self, detail):
        """Focus/follow adapters must report loss even without a pending request."""
        if self.active and (getattr(self, 'focused', False) or getattr(self, 'following', False)):
            self.abort('failed', detail)

    def update(self):
        if not self.active or self.state in ('stop_all', 'stopping'):
            return
        elapsed = self.clock() - self.since
        if self.state == 'start_delay' and elapsed >= PREPARATION_WAIT_SECONDS:
            self._start_official()
        elif self.state == 'seat_grace' and elapsed >= SEAT_GRACE_SECONDS:
            self._guest_ready()
        elif self.state == 'next_guest_delay' and elapsed >= NEXT_GUEST_WAIT_SECONDS:
            self._go_reception()
