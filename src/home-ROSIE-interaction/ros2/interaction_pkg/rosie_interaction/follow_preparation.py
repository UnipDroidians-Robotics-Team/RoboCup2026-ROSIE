"""Prepare a standalone Follow Me command without changing competition stages.

Only fresh, confirmed face identity establishes registration. A track ID or a
spoken name alone does not. No movement is requested during this dialogue.
"""
import time

from .personal_recognition_executor import parse_name_answer, name_was_declined
from .wake_words import WAKE_WORD_PATTERN
from .vision_persons import name_key, recognized_name


class FollowPreparation:
    def __init__(self, vision, persons, say, on_listening_changed=None, clock=None):
        self.vision, self.persons, self.say = vision, persons, say
        self.listen = on_listening_changed or (lambda enabled: None)
        self.clock = clock or time.monotonic
        self.active = False
        self.generation = 0
        self.awaiting_name = False

    def start(self, requested_name=''):
        if self.active or self.vision._vision_is_busy() or not isinstance(requested_name, str):
            return False
        if requested_name.strip() and parse_name_answer(requested_name) is None:
            return False
        self.active = True
        self.generation += 1
        self.register_attempt = 0
        self.requested_name = requested_name.strip()
        self.name, self.person_id, self.track_id = '', None, None
        self.stage = 'selecting'
        self.started = self.stage_started = self.clock()
        self.awaiting_name = self.register_pending = self.cancelled = False
        self.pending_speech = ''
        self.after_frame = None
        self.wait_notice = False
        self.listen(False)
        self.update()
        return True

    @staticmethod
    def _track_usable(person):
        return (person.get('tracking_state') not in ('uncertain', 'tentative', 'lost')
                and person.get('identity_state') != 'uncertain')

    @staticmethod
    def _identity(person):
        name = recognized_name(person)
        if name and parse_name_answer(name) is not None:
            return name
        return None

    def _visible(self):
        if self.persons.visible_count() is None:
            return []
        return self.persons.persons

    def _select(self):
        people = self._visible()
        if self.requested_name:
            matches = [p for p in people if self._identity(p) and
                       name_key(self._identity(p)) == name_key(self.requested_name)]
            if len(matches) == 1 and self._track_usable(matches[0]):
                return matches[0]
            # An unknown person must introduce themselves; don't label them
            # with a requested name just because they are nearest.
            if matches or len(people) != 1 or people[0].get('identified') is not False:
                return None
        if len(people) == 1:
            selected = people[0]
        elif len(people) > 1:
            selected = self.persons.nearest_visible()
        else:
            return None
        return selected if selected and self._track_usable(selected) else None

    def _same_unknown(self):
        matches = [p for p in self._visible() if p.get('track_id') == self.track_id]
        return (len(matches) == 1 and self._track_usable(matches[0])
                and matches[0].get('identified') is False)

    def _registered_visible(self):
        person = self.persons.find_registered(self.name, after_frame=self.after_frame)
        return person is not None and self._track_usable(person)

    def _speak(self, text, next_stage):
        self.awaiting_name = False
        self.listen(False)
        self.pending_speech, self.after_speech = text, next_stage
        self.speech_started = self.clock()
        self.say(text)

    def speech_finished(self, text):
        if not self.active or not self.pending_speech or text != self.pending_speech:
            return False
        self.pending_speech = ''
        self.stage = self.after_speech
        self.stage_started = self.clock()
        if self.stage == 'name':
            self.awaiting_name = True
            self.listen(True)
        return True

    def answer(self, text):
        if not self.active or not self.awaiting_name or self.cancelled:
            return False
        text = WAKE_WORD_PATTERN.sub('', text).strip()
        name = None if name_was_declined(text) else parse_name_answer(text)
        if name is None:
            self._speak('Sorry, could you tell me your name again?', 'name')
            return True
        if self.requested_name and name.casefold() != self.requested_name.casefold():
            self._fail(f"I'm waiting for {self.requested_name}. Please ask them to face my camera.")
            return True
        if not self._same_unknown():
            self._fail("I lost sight of the person I was registering. Please face me and ask me to follow again.")
            return True
        self.name = name
        self._speak(f'Thanks, {name}. Please look at my camera while I register you.', 'register')
        return True

    def _register(self):
        if not self._same_unknown():
            self._fail("I can't confirm who I'm registering. Please face me and ask me to follow again.")
            return
        self.register_pending = True
        self.stage = 'registering'
        generation = self.generation
        self.register_attempt += 1
        attempt = self.register_attempt
        def finished(success, person_id):
            if (not self.active or self.generation != generation or not self.register_pending
                    or attempt != self.register_attempt):
                return
            self.register_pending = False
            if self.cancelled:
                self._finish_cancel()
            elif success is True:
                self.person_id = person_id if type(person_id) is int and person_id >= 0 else None
                self.after_frame = self.persons.frame_number
                self.stage, self.stage_started = 'verify_registration', self.clock()
            else:
                self._speak("I couldn't finish registering you. Let's try again. Please look at me.", 'register')
        if not self.vision.send_register_request(self.name, track_id=self.track_id,
                                                 announce=False, on_finished=finished):
            finished(False, -1)

    def update(self):
        if not self.active or self.cancelled:
            return
        now = self.clock()
        if now - self.started >= 180:
            self.cancel("I couldn't finish preparing to follow. Please try again.")
            return
        if self.pending_speech:
            if now - self.speech_started >= 50:
                self._fail("I couldn't finish preparing to follow. Please try again.")
            return
        if self.stage == 'selecting':
            person = self._select()
            identity = self._identity(person) if person else None
            if identity:
                self.name = identity
                if self._registered_visible():
                    self._speak(f'Hi, {self.name}! Good to see you again.', 'follow')
                    return
            elif (person and person.get('identified') is False
                  and type(person.get('track_id')) is int and person['track_id'] > 0):
                self.track_id = person['track_id']
                self._speak("Before I follow you, what's your name?", 'name')
                return
            if now - self.stage_started >= 30:
                self._fail("I couldn't identify who to follow. Please stand in front of me and try again.")
            elif not self.wait_notice:
                self.wait_notice = True
                self._speak('Please face my camera so I can identify who to follow.', 'selecting')
        elif self.stage == 'name' and now - self.stage_started >= 15:
            self._speak('Sorry, could you tell me your name again?', 'name')
        elif self.stage == 'register':
            self._register()
        elif self.stage == 'verify_registration':
            if self._registered_visible():
                self._speak(f"You're registered, {self.name}. Nice to meet you!", 'follow')
            elif now - self.stage_started >= 15:
                self._fail("Your registration is saved, but I can't see you clearly. Please face me and ask me to follow again.")
        elif self.stage == 'follow':
            if not self._registered_visible():
                self._fail("I can't confirm it's still you. Please face me and ask me to follow again.")
                return
            self.active = False
            self.listen(False)
            if not self.vision.send_follow_request(self.name):
                self.say("Sorry, I couldn't start following you. Please try again.")

    def cancel(self, message="Okay, I won't start following you."):
        if not self.active:
            return False
        if self.cancelled:
            return True
        self.cancelled = True
        self.cancel_message = message
        self.awaiting_name = False
        self.listen(False)
        self.pending_speech = ''
        if self.register_pending:
            self.vision.cancel_register()  # Keep the busy lock until the terminal result.
        else:
            self._finish_cancel()
        return True

    def _finish_cancel(self):
        self.active = False
        self.say(self.cancel_message)

    def _fail(self, message):
        self.active = self.awaiting_name = False
        self.pending_speech = ''
        self.listen(False)
        self.say(message)
