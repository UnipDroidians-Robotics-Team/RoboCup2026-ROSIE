"""Imported HRI host selection: fresh seats, one unknown track and visible pose."""
import json

import pytest

from rosie_interaction.human_host import host_observation, raised_hand, standing, unknown_track
from test_human_executor import Rig


@pytest.mark.parametrize('field,value', [
    ('identified', True), ('name', 'Oliver'), ('person_id', 5),
    ('candidate_name', 'Oliver'), ('identity_state', 'uncertain'),
    ('identity_state', 'temporarily_without_face'), ('track_id', -1),
])
def test_uncertain_or_registered_identity_is_not_unknown_host(field, value):
    person = dict(identified=False, track_id=45)
    person[field] = value
    assert unknown_track(person) is None


def test_host_requires_fresh_guests_seated_and_same_unknown_track_standing():
    r = Rig()
    guests = [{'name': 'Oliver'}, {'name': 'Leon'}]
    r.host_frame(seated=True)
    host = host_observation(r.people, r.spots, guests, r.now)
    assert host == {'seat': 'S2', 'track_id': 45}
    assert host_observation(r.people, r.spots, guests, r.now + 2) is None
    r.host_frame(track=99)
    assert host_observation(r.people, r.spots, guests, r.now, host) is None
    r.host_frame()
    assert host_observation(r.people, r.spots, guests, r.now, host) == host
    r.host_frame(known=True)
    assert host_observation(r.people, r.spots, guests, r.now, host) is None


def test_multiple_unknown_people_do_not_select_host():
    r = Rig()
    r.host_frame(seated=True)
    r.people.persons.append(dict(r.people.persons[0], track_id=99))
    assert host_observation(r.people, r.spots, [{'name': 'Oliver'}, {'name': 'Leon'}], r.now) is None


def test_hand_and_standing_require_matched_visible_pose():
    r = Rig()
    r.host_frame()
    person = r.people.persons[0]
    assert standing(person)
    assert raised_hand(person) is False
    r.host_frame(hand=True)
    person = r.people.persons[0]
    assert raised_hand(person) is True
    person['pose_status'] = 'skipped'
    assert not standing(person)
    assert raised_hand(person) is None


def test_missing_timestamp_cannot_reuse_old_host_frame():
    r = Rig()
    r.host_frame(seated=True)
    r.people.receive(json.dumps({'persons': r.people.persons}))
    assert r.people.image_stamp is None
    assert host_observation(r.people, r.spots, [{'name': 'Oliver'}, {'name': 'Leon'}], r.now) is None
