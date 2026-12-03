"""Restaurant scan and handover tests; no ROS goals, audio or physical motion."""
import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from rosie_interaction.restaurant_search import RestaurantSearch
from rosie_interaction.restaurant_order import is_order_repeat_request
from test_interaction_restaurant_assisted import Run
import test_interaction_stage17_spin as spin_fakes


class Motion:
    def __init__(self):
        self.active = False
        self.calls = []
        self.cancels = 0

    def is_active(self):
        return self.active

    def send_request(self, *args, on_finished, **kwargs):
        assert not self.active
        self.active = True
        self.calls.append((args, kwargs))
        self.done = on_finished
        return True

    def cancel_current(self):
        self.cancels += 1
        return True  # cancellation ACK is not completion

    def finish(self, result):
        self.active = False
        self.done(result)


def person(track=3, **changes):
    p = dict(track_id=track, tracking_state='stable', pose_status='matched',
             bbox={'y1': 0, 'y2': 100}, pose={'keypoints': [
                 dict(id=5, x=50, y=50, confidence=.9, valid=True),
                 dict(id=9, x=50, y=20, confidence=.9, valid=True)]})
    p.update(changes)
    return p


def frame(now, people):
    return json.dumps({'stamp': {'sec': int(now), 'nanosec': round(now % 1 * 1e9)},
                       'persons': people})


class SearchRun:
    def __init__(self, served=()):
        self.now = 1000.
        self.turn, self.approach = Motion(), Motion()
        self.found, self.finished = Mock(), Mock()
        self.s = RestaurantSearch(self.turn, self.approach, self.found, self.finished,
                                  clock=lambda: self.now, ros_clock=lambda: self.now)
        assert self.s.start(served)

    def feed(self, people, delta=0):
        self.now += delta
        self.s.receive(frame(self.now, people))
        self.s.update()

    def gesture(self, people=None):
        people = people if people is not None else [person()]
        for delta in (0, .5, .5):
            self.feed(people, delta)


def test_gesture_cancels_turn_then_approaches_exact_track_after_terminal_result():
    r = SearchRun(); r.gesture()
    assert r.turn.calls == [((2 * math.pi,), {'time_allowance_seconds': 45})]
    assert r.turn.cancels == 1
    assert r.approach.calls == []
    r.turn.finish('cancelled')
    assert r.approach.calls == [((), {'track_id': 3, 'distance': 1.0})]
    r.found.assert_called_once_with(3)
    r.approach.finish(True)
    r.finished.assert_called_once_with(True, 3, False)


@pytest.mark.parametrize('people', [[], [person(tracking_state='tentative')],
    [person(pose_status='skipped')], [person(pose={})], [person(), person(4)],
    [person(), person()], [person(track=True)]])
def test_invalid_or_ambiguous_gestures_never_approach(people):
    r = SearchRun(); r.gesture(people)
    assert r.turn.cancels == 0
    assert not r.approach.calls


def test_stale_replayed_frames_and_intermittent_gestures_do_not_confirm():
    r = SearchRun()
    r.s.receive(frame(r.now - 2, [person()]))
    r.s.update(); assert not r.turn.calls
    r.feed([person()])
    r.now += .5
    r.s.receive(frame(r.now - .5, [person()]))
    assert r.s.hits == 1
    r.feed([person()], .5)  # gap over .6 resets evidence
    assert r.s.hits == 1
    assert not r.approach.calls


def test_camera_loss_stops_scan_and_waits_for_terminal_result():
    r = SearchRun(); r.feed([])
    r.now += 3; r.s.update()
    assert r.turn.cancels == 1 and r.s.active
    r.finished.assert_not_called()
    r.turn.finish('cancelled')
    r.finished.assert_called_once_with(False, -1, False)


def test_full_revolution_repeats_but_search_has_finite_timeout():
    r = SearchRun(); r.feed([])
    r.turn.finish('completed'); r.s.update()
    assert len(r.turn.calls) == 2
    r.now += 120; r.s.update()
    assert r.turn.cancels == 1
    r.turn.finish('cancelled')
    r.finished.assert_called_once_with(False, -1, False)


@pytest.mark.parametrize('people', [[person(3, identified=True, name='Alex', person_id=103)],
    [person(9, identified=True, name=' alex ', person_id=999)]])
def test_already_served_customer_is_not_selected(people):
    r = SearchRun([{'id': 'track:3', 'person_id': 103, 'name': 'Alex'}]); r.gesture(people)
    assert not r.turn.cancels
    assert not r.approach.calls


def test_invalid_person_id_does_not_crash_observer():
    r = SearchRun(); r.gesture([person(identified=True, person_id=[])])
    assert r.turn.cancels == 1


@pytest.mark.parametrize('terminal', ['failed', 'cancelled'])
def test_failed_spin_or_lost_target_never_approaches_another_person(terminal):
    r = SearchRun(); r.gesture()
    r.feed([person(8)], .1)
    r.turn.finish(terminal)
    assert not r.approach.calls
    r.finished.assert_called_once_with(False, 3, False)


@pytest.mark.parametrize('stage', ['waiting', 'turning', 'approaching'])
def test_user_cancel_waits_for_physical_result_and_ignores_old_callbacks(stage):
    r = SearchRun()
    if stage != 'waiting':
        r.gesture()
        old = r.turn.done
    if stage == 'approaching':
        r.turn.finish('cancelled')
    r.s.cancel()
    if stage != 'waiting':
        assert r.s.active
        r.finished.assert_not_called()
        (r.approach if stage == 'approaching' else r.turn).finish(
            False if stage == 'approaching' else 'cancelled')
    assert not r.s.active
    r.finished.assert_called_once()
    assert r.finished.call_args.args[-1] is True
    assert r.s.start()
    if stage != 'waiting':
        old('completed')
    assert not r.approach.active
    assert r.s.stage == 'waiting_frame'


@pytest.mark.parametrize('text', ['Rosie, repeat the order', 'repeat the order', 'Please repeat the order.'])
def test_repeat_order_uses_confirmed_items_and_preserves_handover_wait(text):
    r = Run(); r.register(); r.order(); r.spoken()
    calls = list(r.nav.goals)
    assert r.e.repeat_order(text)
    assert r.say.call_args.args[0] == 'The customer ordered 2 bottles, 1 apple.'
    assert not r.e.awaiting_response
    assert not r.e.answer_received('yes')
    assert r.e.repeat_order(text)  # pending duplicate, no repeated physical goal
    r.spoken()
    assert r.e.awaiting_response
    assert r.nav.goals == calls
    assert not r.tray.pick_requests
    assert r.e.answer_received('Yes Rosie')
    assert r.e.manual_loaded


def test_original_transfer_finishing_during_repeat_waits_before_next_item():
    r = Run(False); r.register(); r.order()
    assert len(r.tray.pick_requests) == 1
    r.e.repeat_order('repeat the order')
    r.tray.load_result()
    assert len(r.tray.pick_requests) == 1
    r.spoken()
    assert len(r.tray.pick_requests) == 2
    assert r.e.procedure.state == 'collecting_order'


def test_repeat_outside_bar_does_not_trigger_collection():
    r = Run(); r.register()
    assert r.e.repeat_order('repeat the order')
    assert not r.tray.pick_requests and not r.nav.goals
    assert r.e.procedure.state == 'listening_order'


@pytest.mark.parametrize('text', ['yes Rosie', 'repeat', 'what is the order?', 'start restaurant'])
def test_order_repeat_is_not_triggered_by_other_intents(text):
    assert not is_order_repeat_request(text)


def test_dedicated_scan_launch_does_not_change_global_spin_or_start_motion(monkeypatch):
    pytest.importorskip('launch_ros')
    path = Path(__file__).resolve().parents[1] / 'launch/restaurant_scan.launch.py'
    spec = importlib.util.spec_from_file_location('_restaurant_launch', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'Node', lambda **kwargs: kwargs)
    monkeypatch.setattr(module, 'LaunchDescription', lambda nodes: nodes)
    server, manager = module.generate_launch_description()
    params = server['parameters'][0]
    assert params['behavior_plugins'] == ['restaurant_scan']
    assert params['max_rotational_vel'] == .5
    assert ('restaurant_scan', '/rosie/interaction/restaurant_scan') in server['remappings']
    assert ('cmd_vel', '/cmd_vel') in server['remappings']
    assert params['costmap_topic'] == '/local_costmap/costmap_raw'
    assert manager['parameters'][0]['node_names'] == ['rosie_restaurant_scan']


@pytest.fixture
def spin():
    h = spin_fakes.TestSpinRequester(); h.setUp()
    try:
        base = NS(SpinRequester=type(h.turn))
        path = Path(__file__).resolve().parents[1] / 'rosie_interaction/restaurant_spin_request.py'
        with patch.dict('sys.modules', {'rosie_interaction.spin_request': base}):
            spec = importlib.util.spec_from_file_location('rosie_interaction._restaurant_spin_test', path)
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        h.turn = module.RestaurantSpinRequester(h.node)
        h.request()
        yield h
    finally:
        h.doCleanups()


def test_spin_cancel_ack_retains_lock_until_terminal_canceled_result(spin):
    handle = spin.accepted()
    spin.turn.cancel_current()
    handle.cancel_future.finish(NS(goals_canceling=[1]))
    assert spin.turn.is_active()
    spin.done.assert_not_called()
    handle.result_future.finish(NS(status=5, result=NS()))
    spin.done.assert_called_once_with('cancelled')
    assert not spin.turn.is_active()


@pytest.mark.parametrize('failure', ['acceptance', 'result', 'nonterminal'])
def test_unconfirmed_motion_keeps_lock(spin, failure):
    if failure == 'acceptance':
        spin.goal_future.finish(error=OSError('disconnected'))
    else:
        handle = spin.accepted()
        if failure == 'result':
            handle.result_future.finish(error=OSError('disconnected'))
        else:
            handle.result_future.finish(NS(status=2, result=NS()))
    assert spin.turn.is_active()
    spin.done.assert_not_called()


@pytest.mark.parametrize('assisted', [True, False])
@pytest.mark.parametrize('known', [True, False])
def test_two_services_scan_only_after_bar_and_announcement(assisted, known):
    turn, approach = Motion(), Motion()
    r = Run(assisted, search_enabled=True, search_turn=turn, search_approach=approach)
    r.e.update()
    assert r.map.names == ['bar']
    assert not turn.calls and not r.e.search.active
    assert r.e.speech_finished(r.e.start_notice)
    for index, (name, track) in enumerate([('Alex', 3), ('Maria', 3 if known else 8)], 1):
        assert r.e.search.active
        for delta in (0, .5, .5):
            r.now += delta
            r.e.search.receive(frame(r.now, [person(track, name=name if known else '', identified=known)]))
            r.e.update()
        assert len(turn.calls) == index
        assert len(approach.calls) == index - 1
        turn.finish('cancelled')
        if known:
            assert approach.calls[-1][1]['name'] == name
        else:
            assert approach.calls[-1][1]['track_id'] == track
        approach.finish(True)
        r.map.finish()
        r.reply('My name is ' + name); r.spoken()
        r.vision.register_result(person_id=100+track)
        assert r.e.evidence_received(r.photo(name, track + 1000, identifier='photo'+name))
        r.e.update()
        r.order()
        if assisted:
            r.reply('Yes Rosie')
        else:
            for _ in range(3):
                r.tray.load_result()
        r.spoken(); r.nav.finish()
        if assisted:
            r.reply('Yes Rosie')
        else:
            for _ in range(3):
                r.tray.table_result()
        r.spoken(); r.nav.finish()
        assert not r.e.search.active
        assert len(turn.calls) == index
        if index == 1:
            assert r.say.call_args.args[0] == "I'm ready for the next customer."
        else:
            assert 'is complete.' in r.say.call_args.args[0]
        r.spoken()
    r.finished.assert_called_once_with('completed')
    assert not r.e.search.active
    assert r.vision.requests == 0  # ApproachRaisedHand never runs concurrently
    assert r.map.names == ['bar', 'restaurant_table_1', 'restaurant_table_2']
    assert len(approach.calls) == 2
    if assisted:
        assert not r.tray.pick_requests and not r.tray.delivery_requests


@pytest.mark.parametrize('notice_first', [True, False])
def test_bar_pose_and_start_notice_both_required(notice_first):
    from rosie_interaction.restaurant_executor import RestaurantExecutor
    from test_interaction_restaurant_table_stage3 import FakeRegistrar
    registrar = FakeRegistrar()
    e = RestaurantExecutor(Mock(), Mock(), Mock(), bar_registrar=registrar,
                           search_enabled=True, search_turn=Motion(), search_approach=Motion())
    e.start('bar', assisted=True)
    if notice_first:
        e.speech_finished(e.start_notice)
        assert not e.search.active
        registrar.finish()
    else:
        registrar.finish()
        assert not e.search.active
        e.speech_finished(e.start_notice)
    assert e.search.active


def test_global_restaurant_deadline_cancels_scan_before_finishing():
    turn, approach = Motion(), Motion()
    r = Run(search_enabled=True, search_turn=turn, search_approach=approach)
    r.e.speech_finished(r.e.start_notice)
    r.e.search.receive(frame(r.now, [])); r.e.update()
    r.now += 901; r.e.update()
    assert turn.cancels == 1
    r.finished.assert_not_called()
    turn.finish('cancelled')
    r.finished.assert_called_once_with('failed')
    assert not approach.calls


def test_missing_start_speech_ack_fails_without_motion():
    turn, approach = Motion(), Motion()
    r = Run(search_enabled=True, search_turn=turn, search_approach=approach)
    r.now += 51; r.e.update()
    r.finished.assert_called_once_with('failed')
    assert not turn.calls and not approach.calls
    r.e.speech_finished(r.e.start_notice)
    assert not r.e.search.active


def test_reused_ids_with_different_name_do_not_exclude_new_customer():
    r = SearchRun([{'id': 'track:3', 'person_id': 103, 'name': 'Alex'}])
    r.gesture([person(3, identified=True, name='Sam', person_id=103)])
    assert r.turn.cancels == 1


def test_registered_customer_gesture_and_approach_survive_id_changes():
    r = SearchRun()
    for track, delta in ((3, 0), (4, .5), (5, .5)):
        r.feed([person(track, identified=True, name='Alex', person_id=track + 100)], delta)
    assert r.turn.cancels == 1
    r.feed([person(6, identified=True, name=' alex ', person_id=999)], .1)
    r.turn.finish('cancelled')
    assert r.approach.calls[0][1] == {'name': 'Alex', 'distance': 1.0}
    r.found.assert_called_once_with(6)


def test_unknown_customer_id_change_restarts_gesture_confirmation():
    r = SearchRun()
    for track, delta in ((3, 0), (4, .5), (5, .5)):
        r.feed([person(track)], delta)
    assert not r.turn.cancels and not r.approach.calls
