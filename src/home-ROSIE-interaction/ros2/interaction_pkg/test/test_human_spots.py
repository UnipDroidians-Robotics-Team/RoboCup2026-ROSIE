"""Seat evidence tests; no ROS node or hardware is started."""
from types import SimpleNamespace as NS

import pytest

from rosie_interaction.human_spots import HumanSpots


def stamp(seconds=100):
    return NS(sec=seconds, nanosec=0)


def spot(region, state='free', name='', observed=100, track_id=-1):
    return NS(name=region, state=state, person_name=name,
              last_observed=stamp(observed), track_id=track_id)


def message(*spots, available=True, frame='map', seconds=100):
    return NS(map_available=available, header=NS(frame_id=frame, stamp=stamp(seconds)), spots=spots)


@pytest.fixture
def cache():
    now = [0.0]
    cache = HumanSpots({'S0': 'chair_region', 'S1': 'sofa_left', 'S2': 'sofa_right'},
                       clock=lambda: now[0])
    return cache, now


def test_requires_explicit_unique_region_mapping():
    for regions in ({}, {'S0': 'x', 'S1': 'x', 'S2': 'y'},
                    {'S0': '', 'S1': 'x', 'S2': 'y'}):
        with pytest.raises(ValueError):
            HumanSpots(regions)


def test_only_fresh_known_free_seats_are_offered(cache):
    seats, _ = cache
    seats.receive(message(spot('chair_region'), spot('sofa_left', observed=90),
                          spot('sofa_right', 'unknown'), spot('unrelated')))
    assert seats.states(101) == {'S0': 'free', 'S1': 'unknown', 'S2': 'unknown'}
    assert len(seats.spots) == 3
    assert seats.states(101, after_frame=seats.frame_number) is None


@pytest.mark.parametrize('observed', [0, 90, 105])
def test_invalid_or_stale_observation_is_not_free(cache, observed):
    seats, _ = cache
    seats.receive(message(spot('chair_region', observed=observed)))
    assert seats.states(101)['S0'] == 'unknown'


def test_monotonic_expiry_and_ros_time_expiry(cache):
    seats, now = cache
    seats.receive(message(spot('chair_region')))
    assert seats.states(104) is None
    assert seats.states(99) is None
    now[0] = 4
    assert seats.states(101) is None


@pytest.mark.parametrize('bad_message', [
    message(spot('chair_region'), available=False),
    message(spot('chair_region'), frame='camera'),
    message(spot('chair_region'), spot('chair_region')),
    message(spot('chair_region', 'invalid')),
    NS(),
])
def test_bad_new_frame_invalidates_previously_free_seat(cache, bad_message):
    seats, _ = cache
    seats.receive(message(spot('chair_region')))
    assert not seats.receive(bad_message)
    assert seats.states(101) is None


def test_known_name_survives_track_changes_but_not_wrong_person(cache):
    seats, _ = cache
    for track in (7, 89, -1):
        seats.receive(message(spot('sofa_left', 'occupied', '  Oliver ', track_id=track)))
        assert seats.guest_seated('S1', 'oliver', 101)
        assert not seats.guest_seated('S1', 'Leon', 101)
        assert not seats.guest_seated('S0', 'Oliver', 101)
    seats.receive(message(spot('sofa_left', 'occupied', '', track_id=7)))
    assert not seats.guest_seated('S1', 'Oliver', 101)


def test_ambiguous_name_and_contradictory_free_seat(cache):
    seats, _ = cache
    seats.receive(message(spot('chair_region', 'occupied', 'Oliver'),
                          spot('sofa_left', 'occupied', 'Oliver'),
                          spot('sofa_right', 'free', 'Leon')))
    assert not seats.guest_seated('S0', 'Oliver', 101)
    assert seats.states(101)['S2'] == 'unknown'


def test_real_spot_status_wire_contract(cache):
    types = pytest.importorskip('rosie_vision_interfaces.msg')
    from rclpy.serialization import serialize_message, deserialize_message
    seats, _ = cache
    payload = types.SpotStatus(map_available=True)
    payload.header.frame_id = 'map'
    payload.header.stamp.sec = 100
    item = types.Spot(name='sofa_left', state='occupied', person_name='Oliver', track_id=42)
    item.last_observed.sec = 100
    payload.spots = [item]
    assert seats.receive(deserialize_message(serialize_message(payload), types.SpotStatus))
    assert seats.guest_seated('S1', 'Oliver', 101)
