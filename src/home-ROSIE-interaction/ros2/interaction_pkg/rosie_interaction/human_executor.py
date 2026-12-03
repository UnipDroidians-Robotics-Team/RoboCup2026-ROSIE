"""ROS requester adapter for HumanProcedure; no action is sent at construction."""
import time

from .human_host import host_observation, raised_hand, unknown_track

from .human_procedure import HumanProcedure, CAPABILITIES
from .vision_persons import name_key, recognized_name


class HumanExecutor:
    def __init__(self, navigation, vision, approach, focus, bag, persons, spots,
                 say, on_finished, listen, ros_now, *, clock=None, record=None,
                 speech_busy=None, bell_window=None, assisted_bag=False, on_started=None):
        self.navigation, self.vision, self.approach = navigation, vision, approach
        self.focus, self.bag = focus, bag
        self.persons, self.spots = persons, spots
        self.say, self.on_finished, self.listen = say, on_finished, listen
        self.ros_now = ros_now
        self.clock = clock or time.monotonic
        self.record = record or (lambda *args: None)
        self.speech_busy = speech_busy or (lambda: False)
        self.procedure = HumanProcedure(say, self._request, self._finished, listen,
                                        clock=self.clock, capabilities=CAPABILITIES, assisted_bag=assisted_bag,
                                        on_started=on_started)
        self.inflight = set()
        self.bell_window = bell_window or (lambda token: None)
        self.bell_token = None
        self.motion_fault = False
        self.observation = None
        self.drain = None
        self.follow_stop_id = None
        self.stop_id = None

    @property
    def active(self):
        return self.procedure.active

    def is_active(self):
        return (self.active or bool(self.inflight) or self.motion_fault
                or self.procedure.bag != 'empty' or bool(self.bag and self.bag.holding))

    def configure_mode(self, assisted):
        # Never change modes while carrying a bag or waiting for a terminal action.
        if self.is_active() or any(r.is_active() for r in self._requesters()):
            return False
        self.procedure.assisted_bag = bool(assisted)
        return True

    def ready(self):
        if any(item is None for item in (self.approach, self.focus)):
            return False
        # Fail before the first movement if any required Action is unavailable.
        clients = [self.approach.client, self.focus.client,
                   self.vision.register_client]
        return all(client is not None and client.server_is_ready() for client in clients)

    def start(self, start_location='human', living_room='TvRoom', reception='Reception'):
        if self.is_active() or not self.ready():
            return False
        if any(r.is_active() for r in self._requesters()):
            return False
        self.observation = self.drain = self.follow_stop_id = self.stop_id = None
        self.procedure.start_location, self.procedure.living_room = start_location, living_room
        self.procedure.reception = reception
        return self.procedure.start()

    def _requesters(self):
        return [r for r in (self.navigation, self.vision, self.approach, self.focus, self.bag) if r is not None]

    def _complete(self, ticket, success, data=None):
        pending = self.procedure.pending
        if pending and pending['id'] == ticket:
            self.record('human_step', f"{pending['operation']}: {'confirmed' if success else 'failed'}; {data or {}}")
        return self.procedure.complete(ticket, success, data)

    def _terminal(self, ticket, kind, success, data=None):
        self.inflight.discard((ticket, kind))
        if kind in ('receive_bag', 'drop_bag') and success:
            # Wait until the TTS FIFO is drained after manipulation-owned speech.
            self.drain = (ticket, success, data, self.clock())
        else:
            self._complete(ticket, success, data)

    def _send(self, ticket, kind, send):
        self.inflight.add((ticket, kind))
        try:
            sent = send()
        except Exception:
            # A transport exception cannot prove that a motion goal was not sent.
            self.motion_fault = True
            self.procedure.abort('failed', 'An action could not be confirmed.')
            return
        if not sent:
            self.inflight.discard((ticket, kind))
            self._complete(ticket, False)

    def _request(self, ticket, kind, args):
        self.observation = None
        self.record('human_step', f'Requested {kind}: {args}')
        if self.bell_token is not None:
            self.bell_token = None
            self.bell_window('')
        if kind == 'stop_all':
            self.drain = None
            self.stop_id = ticket
            for requester in self._requesters():
                if requester.is_active():
                    requester.cancel_current()
            self._check_stop()
        elif kind == 'navigate':
            self._send(ticket, kind, lambda: self.navigation.send_request(
                args['location'], announce=False,
                on_finished=lambda ok: self._terminal(ticket, kind, ok)))
        elif kind == 'approach':
            self._send(ticket, kind, lambda: self.approach.send_request(
                name=args.get('name', ''), track_id=args.get('track_id', -1), distance=args['distance'],
                on_finished=lambda ok: self._terminal(ticket, kind, ok)))
        elif kind == 'focus_once':
            self._send(ticket, kind, lambda: self.focus.send_request(name=args['name'],
                on_finished=lambda ok, data: self._terminal(ticket, kind, ok, data)))
        elif kind == 'register':
            self._send(ticket, kind, lambda: self.vision.send_register_request(
                args['name'], track_id=args.get('track_id', -1), announce=False,
                on_finished=lambda ok, person_id: self._terminal(ticket, kind, ok)))
        elif kind in ('receive_bag', 'drop_bag'):
            method = self.bag.send_receive if kind == 'receive_bag' else self.bag.send_drop
            self._send(ticket, kind, lambda: method(
                lambda ok, data: self._terminal(ticket, kind, ok, data)))
        elif kind == 'follow_start':
            people = self.persons
            if (people.image_stamp is None or not 0 <= self.ros_now() - people.image_stamp <= 1
                    or not self._host_person()):
                self._complete(ticket, False)
                return
            self._send(ticket, kind, lambda: self.vision.send_follow_request('', track_id=args['track_id'],
                on_accepted=lambda: None,
                on_feedback=lambda state: self._follow_feedback(ticket, state),
                on_finished=lambda ok: self._follow_terminal(ticket, False),
                on_stopped=lambda ok: self._follow_terminal(ticket, ok)))
        elif kind == 'follow_stop':
            self.follow_stop_id = ticket
            if not self.vision.stop_following():
                self.motion_fault = True
                self._complete(ticket, False)
        else:
            self.observation = (ticket, kind, args, self.persons.frame_number, self.spots.frame_number)

    def doorbell(self, token):
        # Kept as an inert boundary for the shared Interaction event handler.
        return False

    def _host_person(self):
        matches = [p for p in self.persons.persons if p.get('track_id') == self.procedure.host['track_id']]
        if len(matches) == 1 and unknown_track(matches[0]) is not None:
            return matches[0]
        return None

    def _observe_hand(self):
        if self.procedure.state != 'following':
            return
        stamp = self.persons.image_stamp
        if stamp is None or not 0 <= self.ros_now() - stamp <= 1 or stamp < self.last_pose_stamp:
            self.hand_lowered = False
            self.raised_since = None
            return
        if stamp == self.last_pose_stamp:
            return
        if stamp - self.last_pose_stamp > 1:
            self.hand_lowered = False
            self.raised_since = None
        host = self._host_person()
        if host and host.get('pose_status') == 'skipped':
            return
        self.last_pose_stamp = stamp
        state = raised_hand(host) if host else None
        if state is not True:
            self.raised_since = None
            if state is False:
                self.hand_lowered = True
            elif not host:
                self.hand_lowered = False
        elif self.hand_lowered:
            if self.raised_since is None:
                self.raised_since = stamp
            elif stamp - self.raised_since >= 0.5:
                self.procedure.host_raised_hand()

    def _follow_feedback(self, ticket, state):
        if (ticket, 'follow_start') not in self.inflight:
            return
        if state.upper() == 'FOLLOWING' and self.procedure.state == 'follow_start':
            self.last_pose_stamp = self.persons.image_stamp or 0
            self.hand_lowered = False
            self.raised_since = None
            self._complete(ticket, True)
        elif state.upper() == 'TARGET_LOST':
            self.procedure.abort('failed', 'I lost sight of the host.')

    def _follow_terminal(self, ticket, stopped):
        self.inflight.discard((ticket, 'follow_start'))
        if self.follow_stop_id is not None:
            stop_id, self.follow_stop_id = self.follow_stop_id, None
            if not stopped:
                self.motion_fault = True
            self._complete(stop_id, stopped, {'stopped': stopped})
        elif self.stop_id is not None:
            if not stopped:
                self.motion_fault = True
        else:
            self.procedure.abort('failed', 'Following ended before a delivery instruction.')

    def _check_stop(self):
        if (self.stop_id is not None and not self.inflight and not self.motion_fault
                and not any(r.is_active() for r in self._requesters())):
            ticket, self.stop_id = self.stop_id, None
            self._complete(ticket, True, {'stopped': True})

    def _observe(self):
        if self.observation is None:
            return
        ticket, kind, args, people_frame, spots_frame = self.observation
        pending = self.procedure.pending
        if pending is None or pending['id'] != ticket:
            self.observation = None
            return
        data = None
        if kind == 'verify_name':
            person = self.persons.find_registered(args['name'], after_frame=people_frame)
            if person:
                data = {'identified': True, 'name': recognized_name(person)}
        elif self.persons.frame_number > people_frame and self.persons.is_recent():
            if kind in ('host_seated', 'host_standing'):
                data = host_observation(self.persons, self.spots, self.procedure.guests,
                                        self.ros_now(), args if kind == 'host_standing' else None)
                if data is not None and self.spots.frame_number > spots_frame:
                    self._complete(ticket, True, data)
                return
            people = list(self.persons.persons)
            excluded = {name_key(n) for n in args.get('exclude_names', [])}
            people = [p for p in people if name_key(recognized_name(p)) not in excluded]
            if len(people) == 1:
                person = people[0]
                name = recognized_name(person)
                data = {'identified': bool(name), 'name': name, 'track_id': person.get('track_id')}
        if data is not None:
            self.observation = None
            self._complete(ticket, True, data)

    def update(self):
        for client in (self.focus, self.bag):
            if client is not None:
                client.update()
        if not self.active:
            return
        self.procedure.update()
        self._check_stop()
        if self.drain is not None:
            ticket, ok, data, finished = self.drain
            if not self.speech_busy() and self.clock() - finished >= 0.5:
                self.drain = None
                self._complete(ticket, ok, data)
        self._observe()
        self._observe_hand()

    def answer(self, text):
        return self.procedure.answer(text)

    def speech_finished(self, text):
        return self.procedure.speech_finished(text)

    def request_cancel(self):
        return self.procedure.abort()

    cancel_current = request_cancel

    def _finished(self, result):
        self.observation = self.drain = None
        self.listen('off')
        if result != 'completed':
            self.say('The Human Robot Interaction task has stopped. ' + self.procedure.failure)
        self.on_finished(result)
