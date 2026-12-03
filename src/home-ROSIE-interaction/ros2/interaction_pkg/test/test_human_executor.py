"""Complete Human flow through simulated requester and perception boundaries."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from rosie_interaction.human_executor import HumanExecutor
from rosie_interaction.human_spots import HumanSpots
from rosie_interaction.vision_persons import VisionPersons


class Requester:
    def __init__(self):
        self.busy = False
        self.client = self.drop_client = self.register_client = self.follow_client = NS(server_is_ready=lambda: True)
        self.calls = []
        self.holding = ''
        self.callback = None
        self.cancels = 0

    def is_active(self):
        return self.busy

    def send_request(self, *args, on_finished=None, **kwargs):
        assert not self.busy
        self.calls.append((args, kwargs))
        self.busy, self.callback = True, on_finished
        return True

    def finish(self, *args):
        self.busy = False
        callback, self.callback = self.callback, None
        callback(*args)

    def send_register_request(self, *args, **kwargs):
        return self.send_request(*args, **kwargs)

    def send_receive(self, callback):
        return self.send_request('receive', on_finished=callback)

    def send_drop(self, callback):
        return self.send_request('drop', on_finished=callback)

    def send_follow_request(self, *args, on_feedback=None, on_stopped=None, **kwargs):
        self.feedback, self.stopped = on_feedback, on_stopped
        return self.send_request(*args, **kwargs)

    def stop_following(self):
        return self.cancel_current()

    def cancel_current(self):
        self.cancels += 1
        return True

    def update(self):
        pass


class Rig:
    def __init__(self, assisted=False):
        self.now = 100.0
        self.clock = lambda: self.now
        self.nav, self.vision, self.approach, self.focus, self.bag = [Requester() for _ in range(5)]
        self.people = VisionPersons(clock=self.clock)
        self.spots = HumanSpots({'S0': 'cadeira_1', 'S1': 'sofa_1', 'S2': 'sofa_2'}, clock=self.clock)
        self.speech, self.results = [], []
        self.speaking = False
        self.executor = HumanExecutor(self.nav, self.vision, self.approach, self.focus,
            None if assisted else self.bag, self.people, self.spots, self.speech.append, self.results.append,
            Mock(), self.clock, clock=self.clock, speech_busy=lambda: self.speaking, assisted_bag=assisted)
        self.flow = self.executor.procedure

    def people_frame(self, name='', track=10):
        self.people.receive(json.dumps({'persons': [{'name': name, 'identified': bool(name),
                                                    'track_id': track}]}))

    def seat_frame(self, seated=False):
        guest = self.flow.current
        index = len(self.flow.guests)
        entries = []
        for i, region in enumerate(('cadeira_1', 'sofa_1', 'sofa_2')):
            name = self.flow.guests[i]['name'] if i < index else guest['name'] if seated and i == index else ''
            entries.append(NS(name=region, person_name=name, state='occupied' if name else 'free',
                              last_observed=NS(sec=int(self.now), nanosec=0)))
        self.spots.receive(NS(map_available=True,
            header=NS(frame_id='map', stamp=NS(sec=int(self.now), nanosec=0)), spots=entries))

    def host_frame(self, *, seated=False, hand=False, track=45, known=False):
        self.now += .25
        stamp = {'sec': int(self.now), 'nanosec': int(self.now % 1 * 1e9)}
        coords = {5: 35, 6: 35, 9: 10 if hand else 50, 10: 50, 11: 55, 13: 72, 15: 92}
        person = dict(name='Oliver' if known else '', identified=known, track_id=track,
                      pose_status='matched', bbox={'y1': 0, 'y2': 100},
                      pose={'keypoints': [dict(id=i, valid=True, x=15, y=y, confidence=.9)
                                          for i, y in coords.items()]})
        self.people.receive(json.dumps({'stamp': stamp, 'persons': [person]}))
        msg_stamp = NS(**stamp)
        entries = [NS(name=region, person_name=name, state=state, last_observed=msg_stamp)
                   for region, name, state in [('cadeira_1', 'Oliver', 'occupied'),
                   ('sofa_1', 'Leon', 'occupied'), ('sofa_2', '', 'occupied' if seated else 'free')]]
        self.spots.receive(NS(map_available=True, header=NS(frame_id='map', stamp=msg_stamp), spots=entries))

    def raise_hand(self):
        self.host_frame()
        self.executor.update()
        for _ in range(3):
            self.host_frame(hand=True)
            self.executor.update()

    def finish_preparation(self):
        self.executor.speech_finished(self.flow.speech)
        assert self.nav.calls[-1][0] == ('human',)
        self.nav.finish(True)
        self.executor.speech_finished(self.flow.speech)
        self.now += 10
        self.executor.update()
        self.executor.speech_finished(self.flow.speech)

    def run_to_follow(self):
        # Legacy bag handlers remain tested, but no production transition calls them.
        self.flow._introductions_complete = self.flow._request_bag
        assert self.executor.start()
        for _ in range(120):
            state = self.flow.state
            if state == 'speaking':
                self.executor.speech_finished(self.flow.speech)
            elif state == 'start_delay':
                self.now += 10
            elif state in ('seat_grace', 'next_guest_delay'):
                self.now += 5
            elif state == 'navigate':
                self.nav.finish(True)
            elif state == 'guest_at_door':
                self.people_frame(track=10 + len(self.flow.guests))
            elif state == 'approach':
                self.approach.finish(True)
            elif state == 'awaiting_name':
                self.executor.answer('Oliver' if not self.flow.guests else 'Leon')
            elif state == 'register':
                self.vision.finish(True, 123)
            elif state == 'verify_name':
                self.people_frame(self.flow.pending['arguments']['name'], track=999)
            elif state == 'awaiting_drink':
                self.executor.answer('milk' if not self.flow.guests else 'coffee')
            elif state == 'focus_once':
                self.focus.finish(True, {'selected_id': 999})
            elif state == 'awaiting_loaded':
                assert not self.executor.answer('yes')
                assert self.executor.answer('bag loaded')
            elif state == 'receive_bag':
                if self.bag.busy:
                    self.bag.holding = 'bag'
                    self.bag.finish(True, {'holding': 'bag'})
                self.now += 1
            elif state in ('host_seated', 'host_standing'):
                self.host_frame(seated=state == 'host_seated')
            elif state == 'follow_start':
                # Goal acceptance alone has not advanced the procedure.
                assert self.flow.state == 'follow_start'
                self.vision.feedback('FOLLOWING')
            elif state == 'following':
                return
            else:
                pytest.fail(str(self.flow.snapshot()))
            self.executor.update()
        pytest.fail('Flow did not reach following')


def test_full_adapter_waits_for_stop_and_drop_then_completes_in_place():
    r = Rig()
    r.run_to_follow()
    assert [kwargs['name'] for args, kwargs in r.focus.calls] == ['Oliver', 'Leon']
    assert r.vision.calls[-1][0] == ('',)
    assert r.vision.calls[-1][1]['track_id'] == 45
    assert not r.executor.answer('here')
    r.raise_hand()
    assert r.flow.state == 'follow_stop'
    assert len(r.bag.calls) == 1
    r.vision.busy = False
    r.vision.stopped(True)
    assert r.flow.speech == "I'll put the bag down here."
    assert len(r.bag.calls) == 1
    r.executor.speech_finished(r.flow.speech)
    assert r.bag.calls[-1][0] == ('drop',)
    r.bag.holding = ''
    r.bag.finish(True, {'holding': ''})
    r.speaking = True
    r.now += 2
    r.executor.update()
    assert r.flow.state == 'drop_bag'
    r.speaking = False
    r.executor.update()
    count = len(r.nav.calls)
    r.executor.speech_finished(r.flow.speech)
    assert r.results == ['completed']
    assert len(r.nav.calls) == count


def test_missing_server_rejects_before_any_motion():
    r = Rig()
    r.focus.client = None
    assert not r.executor.start()
    assert not r.speech and not r.nav.calls


def test_preparation_navigation_failure_never_starts_task():
    r = Rig()
    started = Mock()
    r.flow.on_started = started
    assert r.executor.start()
    r.executor.speech_finished(r.flow.speech)
    r.nav.finish(False)
    r.executor.update()
    assert r.results == ['failed']
    assert r.executor.bell_token is None
    assert not r.executor.answer('start')
    assert not any('May I start' in text for text in r.speech)
    started.assert_not_called()


def test_cancel_during_start_delay_cannot_restart_with_late_start():
    r = Rig()
    assert r.executor.start()
    r.executor.speech_finished(r.flow.speech)
    r.nav.finish(True)
    r.executor.speech_finished(r.flow.speech)
    assert r.flow.state == 'start_delay'
    assert r.executor.request_cancel()
    r.executor.update()
    assert r.results == ['cancelled']
    assert not r.executor.answer('start')
    assert not r.flow.official_started


def test_cancel_keeps_lock_until_navigation_terminal_result():
    r = Rig()
    assert r.executor.start()
    r.executor.speech_finished(r.flow.speech)
    r.executor.doorbell(r.executor.bell_token)
    assert r.nav.busy
    r.executor.request_cancel()
    r.executor.update()
    assert r.executor.is_active() and not r.results
    r.nav.finish(False)
    r.executor.update()
    assert r.results == ['cancelled'] and not r.executor.is_active()


def test_follow_stop_fault_blocks_drop_and_restart():
    r = Rig()
    r.run_to_follow()
    r.raise_hand()
    r.vision.busy = False
    r.vision.stopped(False)
    r.executor.update()
    assert r.executor.is_active() and not r.results
    assert len(r.bag.calls) == 1
    assert not r.executor.start()


def test_two_visible_guests_do_not_select_arbitrary_track():
    r = Rig()
    assert r.executor.start()
    r.finish_preparation()
    r.executor.doorbell(r.executor.bell_token)
    r.nav.finish(True)
    r.people.receive(json.dumps({'persons': [{'track_id': 1}, {'track_id': 2}]}))
    r.executor.update()
    assert r.flow.state == 'guest_at_door' and not r.approach.calls


def test_follow_loss_requests_stop_without_dropping_load():
    r = Rig()
    r.run_to_follow()
    r.vision.feedback('TARGET_LOST')
    assert r.vision.cancels == 1 and len(r.bag.calls) == 1
    assert r.executor.active
    r.vision.busy = False
    r.vision.stopped(True)
    r.executor.update()
    assert r.results == ['failed']
    assert not r.executor.start()  # Physical bag remains held.

def test_other_track_and_recognized_guest_gestures_do_not_end_follow():
    r = Rig()
    r.run_to_follow()
    for track, known in [(99, False), (45, True)]:
        for hand in (False, True, True, True):
            r.host_frame(track=track, known=known, hand=hand)
            r.executor.update()
        assert r.flow.state == 'following'


def test_doorbell_events_never_start_or_duplicate_navigation():
    r = Rig()
    assert r.executor.start()
    r.executor.doorbell('old')
    assert not r.nav.calls
    r.finish_preparation()
    assert r.executor.bell_token is None
    assert [call[0] for call in r.nav.calls] == [('human',), ('Reception',)]
    r.executor.doorbell('anything')
    assert len(r.nav.calls) == 2


def test_host_requires_seat_transition_same_unknown_track_and_extended_leg():
    from rosie_interaction.human_host import host_observation
    r = Rig()
    guests = [{'name': 'Oliver'}, {'name': 'Leon'}]
    r.host_frame(seated=True)
    target = host_observation(r.people, r.spots, guests, r.now)
    assert target == {'seat': 'S2', 'track_id': 45}
    assert host_observation(r.people, r.spots, guests, r.now, target) is None
    r.host_frame(track=46)
    assert host_observation(r.people, r.spots, guests, r.now, target) is None
    r.host_frame(known=True)
    assert host_observation(r.people, r.spots, guests, r.now, target) is None
    r.host_frame()
    assert host_observation(r.people, r.spots, guests, r.now, target) == target
    r.people.persons[0]['pose_status'] = 'unmatched'
    assert host_observation(r.people, r.spots, guests, r.now, target) is None

def test_arrival_announces_seat_without_vision_reacquisition_or_spots():
    r = Rig()
    r.flow.current = {'name': 'Parker', 'drink': 'milk'}
    r.flow._op('navigate', {'location': 'TvRoom'}, r.flow._living_room)
    r.nav.finish(True)
    assert r.flow.speech == 'Parker, please choose the best available seat and sit down.'
    assert r.executor.observation is None
    assert r.flow.current['seating_confirmation'] == 'unverified'


def test_start_delay_continues_without_voice_or_doorbell():
    r = Rig()
    assert r.executor.start()
    r.executor.speech_finished(r.flow.speech)
    r.nav.finish(True)
    r.executor.speech_finished(r.flow.speech)
    r.now += 9
    r.executor.update()
    assert not r.flow.official_started and len(r.nav.calls) == 1
    r.now += 1
    r.executor.update()
    assert r.flow.official_started and len(r.nav.calls) == 1
    r.executor.speech_finished(r.flow.speech)
    assert r.nav.calls[-1][0] == ('Reception',)


def test_mode_switch_requires_idle_empty_robot_and_checks_selected_servers():
    r = Rig()
    r.bag.client = r.bag.drop_client = None
    assert r.executor.configure_mode(True)
    assert r.executor.ready()
    assert r.executor.configure_mode(False)
    assert r.executor.ready()
    assert r.executor.configure_mode(True)
    assert r.executor.start()
    assert not r.executor.configure_mode(False)
    assert r.flow.assisted_bag


def test_carried_bag_prevents_switching_to_assisted_to_bypass_lock():
    r = Rig()
    r.bag.holding = 'bag'
    assert not r.executor.configure_mode(True)
    assert not r.flow.assisted_bag


def test_assisted_run_without_arm_client_confirms_delivery_after_stop():
    r = Rig(assisted=True)
    assert r.executor.bag is None
    r.run_to_follow()
    r.raise_hand()
    assert not r.executor.answer('bag delivered')
    r.vision.busy = False
    r.vision.stopped(True)
    r.executor.speech_finished(r.flow.speech)
    assert r.flow.state == 'awaiting_delivered'
    assert not r.executor.answer('bag loaded')
    assert not r.results
    assert r.executor.answer('bag delivered')
    r.executor.speech_finished(r.flow.speech)
    assert r.results == ['completed'] and not r.bag.calls
    assert r.flow.assisted_bag


@pytest.mark.parametrize('assisted', [False, True])
def test_introductions_only_does_not_require_bag_follow_or_spots(assisted):
    r = Rig(assisted=assisted)
    r.executor.bag = None
    r.executor.spots = None
    r.vision.follow_client = None
    assert r.executor.ready()
    assert r.executor.start()
