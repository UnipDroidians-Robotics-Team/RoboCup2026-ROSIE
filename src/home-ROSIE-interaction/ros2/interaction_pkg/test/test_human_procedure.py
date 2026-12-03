"""Offline human flow: no navigation, camera, speech or gripper hardware."""
from copy import deepcopy

import pytest

from rosie_interaction.human_procedure import HumanProcedure, CAPABILITIES


class Rig:
    def __init__(self, capabilities=CAPABILITIES):
        self.now = 0
        self.speech, self.requests, self.results, self.listening = [], [], [], []
        self.flow = HumanProcedure(self.speech.append,
            lambda *a: self.requests.append(a), self.results.append, self.listening.append,
            clock=lambda: self.now, capabilities=capabilities)

    def done(self, kind, **data):
        p = self.flow.pending
        assert p and p['operation'] == kind, self.flow.snapshot()
        assert self.flow.complete(p['id'], True, data)

    def say_done(self):
        assert self.flow.speech
        assert self.flow.speech_finished(self.flow.speech)

    def start_to_reception(self):
        assert self.flow.start()
        self.say_done()
        self.done('navigate')
        self.say_done()
        self.now += 10
        self.flow.update()
        self.say_done()

    def begin(self):
        self.start_to_reception()
        self.done('navigate')

    def meet(self, name, drink, known=False):
        self.done('guest_at_door', identified=known, name=name if known else '', track_id=10)
        self.done('approach')
        self.say_done()
        self.flow.answer('my name is ' + name)
        if not known:
            self.say_done()
            self.done('register')
        self.done('verify_name', identified=True, name=name)
        self.say_done()
        assert self.flow.state == 'awaiting_drink'
        self.flow.answer('my favorite drink is ' + drink)
        self.say_done()
        self.done('navigate')

    def seat(self, name):
        assert self.flow.speech == f'{name}, please choose the best available seat and sit down.'
        self.say_done()
        self.now += 5
        self.flow.update()

    def introductions(self, legacy_bag=False):
        assert self.flow.pending['arguments']['name'] == 'Oliver'
        self.done('focus_once')
        assert self.speech[-1] == 'Oliver, this is Leon. Their favorite drink is coffee.'
        self.say_done()
        assert self.flow.pending['arguments'] == {'name': 'Leon', 'fresh': True}
        self.done('focus_once')
        assert self.speech[-1] == 'Leon, this is Oliver. Their favorite drink is milk.'
        self.say_done()
        if legacy_bag:
            self.say_done()
            self.done('approach')

    def receive_and_follow(self):
        self.done('receive_bag', holding='bag')
        self.done('host_seated', track_id=45, seat='S1')
        self.say_done()
        self.done('host_standing')
        self.say_done()
        assert self.flow.pending['arguments'] == {'track_id': 45}
        self.done('follow_start')
        assert self.flow.state == 'following'


def before_bag():
    # Exercise retained bag safety handlers directly; production ends at introductions.
    r = Rig()
    r.flow._introductions_complete = r.flow._request_bag
    r.begin()
    r.meet('Oliver', 'milk')
    r.seat('Oliver')
    r.say_done()  # Return to human, then wait before receiving guest two.
    assert r.flow.pending['arguments']['location'] == 'human'
    r.done('navigate')
    r.say_done()  # Waiting-for-second-guest announcement at human.
    r.now += 5
    r.flow.update()
    assert r.flow.pending['arguments']['location'] == 'Reception'
    r.done('navigate')
    r.meet('Leon', 'coffee', known=True)
    r.seat('Leon')
    r.introductions(legacy_bag=True)
    return r


@pytest.mark.parametrize('assisted', [False, True])
def test_preparation_waits_ten_seconds_after_arrival_speech(assisted):
    r = Rig()
    started = []
    r.flow.on_started = lambda: started.append(r.now)
    r.flow.assisted_bag = assisted
    assert r.flow.start()
    assert not r.requests and not r.flow.official_started
    r.say_done()
    assert r.flow.pending['arguments'] == {'location': 'human'}
    r.done('navigate')
    r.now += 60
    r.flow.update()
    assert not started  # Announcement duration does not consume the ten seconds.
    r.say_done()
    assert r.flow.state == 'start_delay'
    assert not r.flow.answer('start')
    r.now += 9.9
    r.flow.update()
    assert not started
    r.now += .1
    r.flow.update()
    assert started == [70] and r.flow.official_started
    assert r.flow.speech == ("I'm starting the assisted Human Robot Interaction task." if assisted
                            else "I'm starting the Human Robot Interaction task.")
    assert r.flow.pending is None
    r.say_done()
    assert r.flow.pending['arguments'] == {'location': 'Reception'}
    assert not any(req[1] == 'doorbell' for req in r.requests)


@pytest.mark.parametrize('slot', ['name', 'drink', 'loaded', 'delivered'])
def test_every_response_prompt_requires_rosie_first(slot):
    r = Rig()
    r.flow._ask('Please answer.', slot)
    assert r.flow.speech.endswith('Please start your answer with Rosie.')
    r.say_done()
    assert r.flow.state == 'awaiting_' + slot


def test_favorite_drink_is_acknowledged_before_guiding():
    r = Rig()
    r.begin()
    r.done('guest_at_door', identified=True, name='Oliver', track_id=10)
    r.done('approach')
    r.say_done()
    r.flow.answer('Oliver')
    r.done('verify_name', identified=True, name='Oliver')
    r.say_done()
    assert r.flow.answer('my favorite drink is milk')
    assert r.flow.speech == ('Got it. Welcome, Oliver! Milk is a great choice. '
                             "I've saved your name and favorite drink. Please follow me to the living room.")
    assert r.flow.current['drink'] == 'milk'
    assert r.flow.pending is None


@pytest.mark.parametrize('assisted', [False, True])
def test_both_guests_choose_seats_immediately_on_arrival_then_wait_five_seconds(assisted):
    r = Rig()
    r.flow.assisted_bag = assisted
    r.begin()
    for name, drink in [('Oliver', 'milk'), ('Leon', 'coffee')]:
        r.meet(name, drink)
        assert r.flow.speech == f'{name}, please choose the best available seat and sit down.'
        assert r.flow.pending is None
        r.now += 60
        r.flow.update()
        assert r.flow.state == 'speaking'
        r.say_done()
        r.now += 4.9
        r.flow.update()
        assert r.flow.state == 'seat_grace'
        r.now += .2
        r.flow.update()
        assert r.flow.guests[-1]['name'] == name
        assert r.flow.guests[-1]['seat'] is None
        assert r.flow.guests[-1]['seating_confirmation'] == 'unverified'
        if name == 'Oliver':
            r.say_done()
            assert r.flow.pending['arguments']['location'] == 'human'
            r.done('navigate')
            r.say_done()
            r.now += 5
            r.flow.update()
            assert r.flow.pending['arguments']['location'] == 'Reception'
            r.done('navigate')
    assert r.flow.pending['operation'] == 'focus_once'
    assert r.flow.pending['arguments']['name'] == 'Oliver'
    removed = {'doorbell', 'guest_arrived', 'seat_status', 'guest_seated'}
    assert not any(req[1] in removed for req in r.requests)


@pytest.mark.parametrize('during_speech', [False, True])
def test_cancel_during_seat_fallback_does_not_continue(during_speech):
    r = Rig()
    r.begin()
    r.meet('Oliver', 'milk')
    r.now += 15
    r.flow.update()
    announcement = r.flow.speech
    if not during_speech:
        r.say_done()
    r.flow.abort()
    r.now += 6
    r.flow.update()
    assert not r.flow.speech_finished(announcement)
    r.done('stop_all', stopped=True)
    assert r.flow.guests == []
    assert r.results == ['cancelled']


def test_full_flow_two_guests_bag_stop_drop_complete_in_place():
    r = before_bag()
    r.receive_and_follow()
    assert not r.flow.answer('here')
    r.flow.host_raised_hand()
    assert r.flow.pending['operation'] == 'follow_stop'
    assert not any(a[1] == 'drop_bag' for a in r.requests)
    r.done('follow_stop', stopped=True)
    assert r.flow.state == 'speaking'
    assert r.flow.speech == "I'll put the bag down here."
    r.say_done()
    assert r.flow.pending['arguments'] == {'allow_base_motion': False}
    requests_before_drop_result = len(r.requests)
    r.done('drop_bag', holding='')
    assert r.flow.pending is None
    assert r.speech[-1] == 'The Human Robot Interaction task is complete.'
    assert not r.results
    r.say_done()
    assert len(r.requests) == requests_before_drop_result
    assert r.results == ['completed']
    assert [(g['name'], g['drink']) for g in r.flow.guests] == [('Oliver', 'milk'), ('Leon', 'coffee')]
    assert not any('Is that correct' in s for s in r.speech)
    assert sum(a[1] == 'register' for a in r.requests) == 1


def test_drop_without_confirmed_release_never_completes():
    r = before_bag()
    r.receive_and_follow()
    r.flow.host_raised_hand()
    r.done('follow_stop', stopped=True)
    r.say_done()
    r.done('drop_bag', holding='bag')
    assert r.flow.pending['operation'] == 'stop_all'
    assert r.flow.bag == 'bag'
    assert not r.results


@pytest.mark.parametrize('missing', sorted(CAPABILITIES))
def test_missing_contract_prevents_any_start_or_movement(missing):
    r = Rig(CAPABILITIES - {missing})
    assert not r.flow.start()
    assert not r.requests and not r.speech
    assert missing in r.flow.missing_capabilities()


def test_name_retry_without_confirmation_or_registration_of_unknown():
    r = Rig()
    r.begin()
    r.done('guest_at_door', identified=False, track_id=7)
    r.done('approach')
    r.say_done()
    for _ in range(3):
        r.flow.answer("I don't know")
        if r.flow.state == 'speaking':
            r.say_done()
    assert r.flow.pending['operation'] == 'stop_all'
    assert not any(a[1] == 'register' for a in r.requests)


def test_guest_choice_does_not_claim_vision_seating_confirmation():
    r = Rig()
    r.begin()
    r.meet('Oliver', 'milk')
    r.seat('Oliver')
    assert r.flow.guests[0]['seat'] is None
    assert r.flow.guests[0]['seating_confirmation'] == 'unverified'
    assert r.flow.guests[0]['seat_selection'] == 'guest_choice'


def test_navigation_failure_cannot_announce_seating():
    r = Rig()
    r.begin()
    r.flow.current = {'name': 'Oliver', 'drink': 'milk'}
    r.flow._op('navigate', {'location': 'TvRoom'}, r.flow._living_room)
    assert r.flow.complete(r.flow.pending['id'], False)
    assert r.flow.pending['operation'] == 'stop_all'
    assert not any('choose the best' in text for text in r.speech)


def test_bag_not_held_never_starts_following():
    r = before_bag()
    r.done('receive_bag', holding='')
    assert r.flow.pending['operation'] == 'stop_all'
    assert not any(a[1] == 'follow_start' for a in r.requests)


def test_cancel_waits_for_stop_and_rejects_late_results():
    r = Rig()
    r.begin()
    old = deepcopy(r.flow.pending)
    assert r.flow.abort()
    stop_id = r.flow.pending['id']
    assert not r.flow.complete(old['id'], True, {'identified': False, 'track_id': 4})
    assert not r.flow.complete(stop_id, True, {})
    assert not r.flow.start()
    assert r.flow.complete(stop_id, True, {'stopped': True})
    assert r.results == ['cancelled']
    assert r.flow.start()
    assert not r.flow.complete(old['id'], True, {})


@pytest.mark.parametrize('stage', ['guest_at_door', 'awaiting_name', 'speaking', 'navigate'])
def test_elapsed_time_alone_never_cancels_human(stage):
    r = Rig()
    r.begin()
    if stage == 'awaiting_name':
        r.done('guest_at_door', identified=False, track_id=10)
        r.done('approach')
        r.say_done()
    elif stage == 'speaking':
        r.done('guest_at_door', identified=False, track_id=10)
        r.done('approach')
    elif stage == 'navigate':
        r.flow._op('navigate', {'location': 'TvRoom'}, r.flow._living_room)
    pending = deepcopy(r.flow.pending)
    r.now += 10000
    r.flow.update()
    assert r.flow.state == stage and r.flow.pending == pending
    assert not r.results
    assert r.flow.abort()
    r.done('stop_all', stopped=True)
    assert r.results == ['cancelled']


@pytest.mark.parametrize('assisted', [False, True])
def test_task_can_continue_after_seven_minutes(assisted):
    r = before_bag()
    r.receive_and_follow()
    r.flow.assisted_bag = assisted
    r.now = 500
    r.flow.update()
    assert r.flow.state == 'following'
    assert not r.results
    assert r.flow.host_raised_hand()
    r.done('follow_stop', stopped=True)
    assert r.flow.state == 'speaking'


def test_no_doorbell_or_guest_seating_capability_is_required():
    assert not {'doorbell', 'guest_arrived', 'seat_status', 'guest_seated'} & CAPABILITIES
    r = before_bag()
    assert [req[2]['location'] for req in r.requests if req[1] == 'navigate'] == [
        'human', 'Reception', 'TvRoom', 'human', 'Reception', 'TvRoom']


@pytest.mark.parametrize('assisted', [False, True])
def test_second_guest_wait_starts_only_after_confirmed_return_to_human(assisted):
    r = Rig()
    r.flow.assisted_bag = assisted
    r.begin()
    r.meet('Oliver', 'milk')
    r.seat('Oliver')
    r.say_done()
    assert r.flow.pending['arguments'] == {'location': 'human'}
    ticket = r.flow.pending['id']
    r.now += 100
    r.flow.update()
    assert r.flow.pending['id'] == ticket
    r.done('navigate')
    count = len(r.requests)
    assert r.flow.speech == "I'm waiting for the second guest."
    r.now += 30
    r.flow.update()
    assert r.flow.state == 'speaking' and len(r.requests) == count
    r.say_done()
    r.now += 4.9
    r.flow.update()
    assert r.flow.state == 'next_guest_delay' and len(r.requests) == count
    r.now += .1
    r.flow.update()
    assert r.flow.pending['arguments'] == {'location': 'Reception'}
    assert len(r.requests) == count + 1
    r.flow.update()
    assert len(r.requests) == count + 1


@pytest.mark.parametrize('cancel_at_delay', [False, True])
def test_failed_return_or_cancel_during_wait_never_dispatches_second_reception(cancel_at_delay):
    r = Rig()
    r.begin()
    r.meet('Oliver', 'milk')
    r.seat('Oliver')
    r.say_done()
    if cancel_at_delay:
        r.done('navigate')
        r.say_done()
        r.flow.abort()
    else:
        r.flow.complete(r.flow.pending['id'], False)
    r.done('stop_all', stopped=True)
    r.now += 100
    r.flow.update()
    assert r.results == ['cancelled' if cancel_at_delay else 'failed']
    assert sum(req[1] == 'navigate' and req[2]['location'] == 'Reception'
               for req in r.requests) == 1


def test_cancel_during_start_delay_prevents_automatic_start():
    r = Rig()
    assert r.flow.start()
    r.say_done()
    r.done('navigate')
    r.say_done()
    assert r.flow.state == 'start_delay'
    r.flow.abort()
    r.done('stop_all', stopped=True)
    r.now += 100
    r.flow.update()
    assert not r.flow.official_started
    assert r.results == ['cancelled']
    assert [req[2]['location'] for req in r.requests if req[1] == 'navigate'] == ['human']


def test_following_loss_blocks_drop_and_retains_load():
    r = before_bag()
    r.receive_and_follow()
    r.flow.tracking_lost('Lost host')
    assert not r.flow.host_raised_hand()
    r.done('stop_all', stopped=True)
    assert r.flow.bag == 'bag'
    assert not r.flow.start()
    assert not any(a[1] == 'drop_bag' for a in r.requests)


def test_stop_without_terminal_confirmation_never_drops():
    r = before_bag()
    r.receive_and_follow()
    r.flow.host_raised_hand()
    r.done('follow_stop')
    assert r.flow.pending['operation'] == 'stop_all'
    assert not any(a[1] == 'drop_bag' for a in r.requests)


@pytest.mark.parametrize('assisted', [False, True])
def test_current_flow_completes_after_mutual_introductions(assisted):
    r = Rig()
    r.flow.assisted_bag = assisted
    r.begin()
    r.meet('Oliver', 'milk')
    r.seat('Oliver')
    r.say_done()
    r.done('navigate')
    r.say_done()
    r.now += 5
    r.flow.update()
    r.done('navigate')
    r.meet('Leon', 'coffee')
    r.seat('Leon')
    r.introductions()
    assert r.flow.speech == 'The Human Robot Interaction task is complete.'
    assert not r.results and r.flow.pending is None
    r.say_done()
    assert r.results == ['completed']
    assert r.flow.snapshot()['completion_stage'] == 'guest_introductions'
    assert r.flow.snapshot()['bag_mode'] == 'not executed'
    assert not r.flow.answer('bag loaded')
    assert not r.flow.host_raised_hand()
    assert not any(req[1] in {'receive_bag', 'host_seated', 'host_standing',
                            'follow_start', 'follow_stop', 'drop_bag'} for req in r.requests)
    assert not any('bag' in line.lower() for line in r.speech)
    assert [req[2]['location'] for req in r.requests if req[1] == 'navigate'][-1] == 'TvRoom'
    assert not r.flow.speech_finished(r.speech[-1])
    assert r.results == ['completed']
