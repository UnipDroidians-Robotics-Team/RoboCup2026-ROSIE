"""Read-only, bounded snapshot of Vision's SpotStatus for the Human task.

The ROS adapter must supply the actual topic and an explicit region-to-seat
configuration. This class neither subscribes nor commands navigation. Observation
times use the ROS clock; arrival expiry uses a monotonic clock.
"""
import math
import time

from .vision_persons import name_key


class HumanSpots:
    def __init__(self, regions, *, clock=None, max_age_seconds=3.0, frame_id='map'):
        if (set(regions) != {'S0', 'S1', 'S2'}
                or any(not isinstance(v, str) or not v.strip() for v in regions.values())
                or len(set(regions.values())) != 3):
            raise ValueError('Configure distinct Vision regions for S0, S1 and S2')
        if not math.isfinite(max_age_seconds) or max_age_seconds <= 0:
            raise ValueError('max_age_seconds must be positive and finite')
        self.regions = dict(regions)
        self.clock = clock or time.monotonic
        self.max_age_seconds = max_age_seconds
        self.frame_id = frame_id
        self.frame_number = 0
        self.arrival = None
        self.stamp = 0.0
        self.spots = {}

    @staticmethod
    def _seconds(stamp):
        if stamp.sec < 0 or not 0 <= stamp.nanosec < 1_000_000_000:
            raise ValueError('Invalid ROS timestamp')
        return stamp.sec + stamp.nanosec / 1_000_000_000

    def receive(self, message):
        # An unavailable or malformed new frame invalidates prior free seats.
        self.frame_number += 1
        self.arrival = None
        self.spots = {}
        try:
            if message.map_available is not True or message.header.frame_id != self.frame_id:
                return False
            stamp = self._seconds(message.header.stamp)
            regions = {}
            for spot in message.spots:
                if spot.name not in self.regions.values():
                    continue
                if spot.name in regions or spot.state not in {'free', 'occupied', 'unknown'}:
                    return False
                regions[spot.name] = (spot.state, name_key(spot.person_name),
                                      self._seconds(spot.last_observed))
            self.spots = {seat: regions[region] for seat, region in self.regions.items()
                          if region in regions}
            self.stamp = stamp
            self.arrival = self.clock()
            return True
        except (AttributeError, ValueError, TypeError):
            return False

    def _fresh(self, stamp, now):
        return stamp > 0 and math.isfinite(now) and 0 <= now - stamp <= self.max_age_seconds

    def snapshot(self, ros_now, *, after_frame=None):
        """None means no fresh frame; unseen/stale individual seats are unknown."""
        if (self.arrival is None or (after_frame is not None and self.frame_number <= after_frame)
                or not 0 <= self.clock() - self.arrival <= self.max_age_seconds
                or not self._fresh(self.stamp, ros_now)):
            return None
        snapshot = {}
        for seat in self.regions:
            state, name, observed = self.spots.get(seat, ('unknown', '', 0.0))
            if not self._fresh(observed, ros_now):
                state, name = 'unknown', ''
            # An occupant attached to a free seat is contradictory evidence.
            if state == 'free' and name:
                state, name = 'unknown', ''
            snapshot[seat] = {'state': state, 'name': name if state == 'occupied' else ''}
        return snapshot

    def states(self, ros_now, *, after_frame=None):
        snapshot = self.snapshot(ros_now, after_frame=after_frame)
        return None if snapshot is None else {seat: item['state'] for seat, item in snapshot.items()}

    def guest_seated(self, seat, name, ros_now, *, after_frame=None):
        """Require one fresh seat occupied by the confirmed name, never a track ID."""
        snapshot = self.snapshot(ros_now, after_frame=after_frame)
        key = name_key(name)
        if snapshot is None or not key:
            return False
        matches = [candidate for candidate, item in snapshot.items()
                   if item['state'] == 'occupied' and item['name'] == key]
        return matches == [seat]
