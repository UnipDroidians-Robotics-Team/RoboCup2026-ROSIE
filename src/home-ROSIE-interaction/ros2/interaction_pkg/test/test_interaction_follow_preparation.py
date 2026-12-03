"""Standalone registration-before-follow; no ROS graph, audio or movement."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest

from rosie_interaction.follow_preparation import FollowPreparation
from rosie_interaction.vision_persons import VisionPersons
from rosie_interaction.task_control import TaskController
from test_interaction_automatic_reports import node, recorder


def person(track=1, name='', pid=-1, identified=False, distance=1.):
    return dict(track_id=track, name=name, person_id=pid, identified=identified,
                tracking_state='stable', identity_state='confirmed' if identified else 'unknown',
                distance_m=distance, depth_status='valid')


class Run:
    def __init__(self):
        self.now = 100.
        self.persons = VisionPersons(clock=lambda: self.now)
        self.vision = Mock()
        self.vision._vision_is_busy.return_value = False
        self.vision.send_register_request.return_value = True
        self.vision.send_follow_request.return_value = True
        self.say, self.listen = Mock(), Mock()
        self.p = FollowPreparation(self.vision, self.persons, self.say, self.listen, lambda: self.now)

    def feed(self, *people):
        self.persons.receive(json.dumps({'persons': list(people)}))

    def finish_speech(self):
        assert self.p.pending_speech
        line = self.p.pending_speech
        assert self.p.speech_finished(line)
        assert not self.p.speech_finished(line)
        return line

    def unknown(self):
        self.feed(person())
        assert self.p.start()
        self.finish_speech()
        assert self.p.awaiting_name
        self.p.answer('My name is Alex')
        self.finish_speech(); self.p.update()

    def registration_result(self, success=True, pid=42):
        self.vision.send_register_request.call_args.kwargs['on_finished'](success, pid)


def test_known_person_greeted_before_follow_and_never_registered_again():
    r = Run(); r.feed(person(name='Alex', pid=42, identified=True))
    assert r.p.start()
    r.say.assert_called_once_with('Hi, Alex! Good to see you again.')
    r.vision.send_follow_request.assert_not_called()
    r.p.update(); r.vision.send_follow_request.assert_not_called()
    r.finish_speech(); r.p.update()
    r.vision.send_follow_request.assert_called_once_with('Alex')
    r.vision.send_register_request.assert_not_called()
    assert not r.p.active


def test_unknown_requires_name_targeted_registration_and_fresh_identity():
    r = Run(); r.unknown()
    goal = r.vision.send_register_request.call_args
    assert goal.args == ('Alex',) and goal.kwargs['track_id'] == 1
    assert goal.kwargs['announce'] is False
    r.vision.send_follow_request.assert_not_called()
    r.registration_result(); r.p.update()
    assert r.p.stage == 'verify_registration' and not r.p.pending_speech
    r.feed(person(name='Alex', pid=42, identified=True)); r.p.update()
    assert r.finish_speech() == "You're registered, Alex. Nice to meet you!"
    r.p.update()
    r.vision.send_follow_request.assert_called_once_with('Alex')


@pytest.mark.parametrize('answer', ['yes', 'anonymous', 'skip', '123', 'follow me', ''])
def test_invalid_or_missing_name_never_registers(answer):
    r = Run(); r.feed(person()); r.p.start(); r.finish_speech()
    assert r.p.answer(answer)
    assert 'name again' in r.p.pending_speech
    assert not r.p.awaiting_name
    r.vision.send_register_request.assert_not_called()


def test_name_reply_understands_wake_alias_and_rearms_after_speech():
    r = Run(); r.feed(person()); r.p.start(); r.finish_speech()
    assert r.listen.call_args.args == (True,)
    r.p.answer('Ruth, my name is Alex')
    assert r.p.name == 'Alex' and not r.p.awaiting_name
    assert r.listen.call_args.args == (False,)


def test_register_failure_retries_after_speech_without_parallel_goals():
    r = Run(); r.unknown(); r.registration_result(False, -1)
    r.p.update()
    assert r.vision.send_register_request.call_count == 1
    assert "Let's try again" in r.p.pending_speech
    r.finish_speech(); r.p.update(); r.p.update()
    assert r.vision.send_register_request.call_count == 2
    r.vision.send_follow_request.assert_not_called()


def test_missing_name_is_reasked_after_dialogue_window():
    r = Run(); r.feed(person()); r.p.start(); r.finish_speech()
    r.now += 16; r.p.update()
    assert 'name again' in r.p.pending_speech
    assert not r.p.awaiting_name


def test_late_registration_callback_cannot_complete_a_new_attempt():
    r = Run(); r.unknown()
    first_callback = r.vision.send_register_request.call_args.kwargs['on_finished']
    first_callback(False, -1)
    r.finish_speech(); r.p.update()
    first_callback(True, 42)
    assert r.p.register_pending and r.p.stage == 'registering'
    assert r.p.person_id is None
    r.registration_result(True, 43)
    assert r.p.person_id == 43 and r.p.stage == 'verify_registration'


@pytest.mark.parametrize('people', [[], [person(), person(track=2, distance=1.05)],
    [person(), person(track=1)], [person(identified=True, pid=42, name='')]])
def test_ambiguous_or_invalid_identity_never_registers_or_follows(people):
    r = Run(); r.feed(*people); assert r.p.start()
    r.vision.send_register_request.assert_not_called()
    r.vision.send_follow_request.assert_not_called()
    assert 'face my camera' in r.p.pending_speech


def test_multiple_people_select_unambiguous_closest_registered_person():
    r = Run(); r.feed(person(name='Alex', pid=42, identified=True),
                     person(track=2, name='Sam', pid=43, identified=True, distance=2))
    r.p.start(); r.finish_speech(); r.p.update()
    r.vision.send_follow_request.assert_called_once_with('Alex')


def test_duplicate_registered_name_is_ambiguous_for_follow_by_name():
    r = Run(); r.feed(person(name='Alex', pid=42, identified=True),
                     person(track=2, name='Alex', pid=43, identified=True, distance=2))
    r.p.start('Alex')
    r.vision.send_follow_request.assert_not_called()
    assert 'face my camera' in r.p.pending_speech


def test_name_alone_does_not_prove_registration():
    r = Run(); r.feed(person(name='Alex', pid=42, identified=False))
    r.p.start('Alex')
    assert "what's your name" in r.p.pending_speech
    r.vision.send_follow_request.assert_not_called()


def test_requested_named_target_does_not_select_a_different_registered_person():
    r = Run(); r.feed(person(name='Sam', pid=42, identified=True))
    r.p.start('Alex')
    assert 'face my camera' in r.p.pending_speech
    r.vision.send_register_request.assert_not_called()


def test_requested_name_does_not_label_someone_who_introduces_another_name():
    r = Run(); r.feed(person()); r.p.start('Alex'); r.finish_speech()
    r.p.answer('My name is Sam')
    assert not r.p.active
    r.vision.send_register_request.assert_not_called()


@pytest.mark.parametrize('change', ['lost', 'different', 'uncertain', 'stale'])
def test_revalidate_identity_after_greeting_before_motion(change):
    r = Run(); p = person(name='Alex', pid=42, identified=True)
    r.feed(p); r.p.start(); r.finish_speech()
    if change == 'lost':
        r.feed()
    elif change == 'different':
        r.feed(person(name='Sam', pid=42, identified=True))
    elif change == 'uncertain':
        p['identity_state'] = 'uncertain'; r.feed(p)
    else:
        r.now += 3
    r.p.update()
    r.vision.send_follow_request.assert_not_called()
    assert not r.p.active


def test_person_switch_while_answering_does_not_register_replacement():
    r = Run(); r.feed(person()); r.p.start(); r.finish_speech()
    r.feed(person(track=2)); r.p.answer('Alex')
    r.vision.send_register_request.assert_not_called()
    assert not r.p.active


def test_cancel_during_registration_waits_for_terminal_and_never_retries():
    r = Run(); r.unknown()
    assert r.p.cancel()
    r.vision.cancel_register.assert_called_once()
    assert r.p.active
    r.registration_result(True, 42)
    assert not r.p.active
    r.feed(person(name='Alex', pid=42, identified=True)); r.p.update()
    r.vision.send_follow_request.assert_not_called()
    assert r.vision.send_register_request.call_count == 1


def test_cancel_during_greeting_discards_late_speech_completion():
    r = Run(); r.feed(person(name='Alex', pid=42, identified=True)); r.p.start()
    line = r.p.pending_speech
    assert r.p.cancel()
    assert not r.p.speech_finished(line)
    r.p.update(); r.vision.send_follow_request.assert_not_called()


def test_timeout_during_registration_retains_busy_until_result():
    r = Run(); r.unknown(); r.now += 181; r.p.update()
    assert r.p.active and r.p.cancelled
    r.registration_result(False, -1)
    assert not r.p.active
    r.vision.send_follow_request.assert_not_called()


def test_no_new_request_is_queued_during_preparation():
    r = Run(); r.feed(person()); assert r.p.start()
    assert not r.p.start('Sam')
    assert r.p.requested_name == ''


def test_node_routes_name_reply_without_qwen_and_handles_stop_task(node):
    p = node.follow_preparation
    node.vision_requester._vision_is_busy.return_value = False
    node.vision_persons.receive(json.dumps({'persons': [person()]}))
    assert p.start()
    node._speech_finished(NS(data=p.pending_speech))
    assert p.awaiting_name
    node.handle_text(NS(data='My name is Alex'))
    assert p.name == 'Alex'
    node.handle_text(NS(data='stop task'))
    assert not p.active
    node.vision_requester.send_follow_request.assert_not_called()


def test_preparation_occupies_task_controller_via_vision_requester():
    from test_interaction_vision_follow import TestVisionFollowRequester
    h = TestVisionFollowRequester(); h.setUp()
    try:
        prep = Mock(active=True)
        h.vision.follow_preparation = prep
        controller = TaskController(vision=h.vision)
        assert controller.is_busy()
        assert h.vision.stop_following() is prep.cancel.return_value
        prep.cancel.assert_called_once()
        h.vision.cancel_current()
        assert prep.cancel.call_count == 2
    finally:
        h.doCleanups()


@pytest.mark.parametrize('metadata', [{}, {'person_id': -1},
    {'person_id': 99, 'track_id': 300}, {'person_id': 'new', 'track_id': None}])
def test_known_name_survives_changed_or_missing_ids_before_follow(metadata):
    r = Run(); r.feed(person(name='Alex', pid=42, identified=True))
    r.p.start(); r.finish_speech()
    r.feed(dict(metadata, name=' alex ', identified=True))
    r.p.update()
    r.vision.send_follow_request.assert_called_once_with('Alex')
    r.vision.send_register_request.assert_not_called()


def test_registration_is_verified_by_name_even_if_result_id_changes():
    r = Run(); r.unknown(); r.registration_result(True, -1)
    r.feed(person(track=73, pid=99, name='Alex', identified=True)); r.p.update()
    assert r.finish_speech() == "You're registered, Alex. Nice to meet you!"
    r.feed(person(track=74, pid=100, name='Alex', identified=True)); r.p.update()
    r.vision.send_follow_request.assert_called_once_with('Alex')
