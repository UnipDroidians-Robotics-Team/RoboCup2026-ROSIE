"""Choose screen gaze from Rosie metadata. No camera, identity or motion control."""
from dataclasses import dataclass
import math


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def stamp_seconds(stamp):
    if not isinstance(stamp, dict):
        return None
    sec, nano = stamp.get('sec'), stamp.get('nanosec')
    if type(sec) is int and type(nano) is int and sec >= 0 and 0 <= nano < 1000000000:
        return sec + nano / 1e9
    return None


def fresh_stamp(stamp, now, timeout):
    seconds = stamp_seconds(stamp)
    return seconds is not None and number(now) and -.1 <= now-seconds <= timeout


class StreamClock:
    """Follow source timestamp progress using the receiver's monotonic clock.

    The first sample establishes a baseline, not a measurement of network delay.
    Keeping the smallest offset makes frozen/replayed samples expire even when
    they keep arriving. No synchronized wall clocks are needed for this display.
    """
    def __init__(self):
        self.offset = None

    def observe(self, stamp, received, age=0.):
        seconds = stamp_seconds(stamp)
        if seconds is not None and number(age) and age >= 0:
            offset = received - (seconds + age)
            self.offset = offset if self.offset is None else min(self.offset, offset)

    def now(self, received_now):
        return received_now - self.offset if self.offset is not None else None


@dataclass(frozen=True)
class GazeTarget:
    x: float
    y: float
    track_id: int
    source: str


class GazeSelector:
    def __init__(self, timeout=.8, invert_x=True, invert_y=True,
                 require_synchronized_clock=False):
        if not number(timeout) or timeout <= 0:
            raise ValueError('Invalid observation timeout')
        self.timeout, self.invert_x, self.invert_y = timeout, invert_x, invert_y
        self.require_synchronized_clock = require_synchronized_clock
        self.eyes_clock, self.frame_clock = StreamClock(), StreamClock()
        self.selected_id = -1
        self.selection_active = False
        self.eyes = self.frame = None
        self.eyes_received = self.frame_received = -math.inf

    def set_selected(self, track_id):
        if type(track_id) is int and -1 <= track_id <= 2147483647:
            self.selected_id = track_id

    def set_eyes(self, payload, received):
        self.eyes = payload if isinstance(payload, dict) else None
        self.eyes_received = received
        if self.eyes is not None:
            if self.eyes.get('valid') is True:
                self.eyes_clock.observe(self.eyes.get('stamp'), received,
                                        self.eyes.get('age_s', 0.))
            # Waiting for a selected name (ID=-1) is still an active selection.
            if self.eyes.get('target_type') == 'person':
                self.selection_active = True
            elif self.eyes.get('reason') == 'no_selection' and self.eyes.get('target_type') is None:
                self.selection_active = False

    def set_frame(self, payload, received):
        self.frame = payload if isinstance(payload, dict) else None
        self.frame_received = received
        if self.frame is not None:
            self.frame_clock.observe(self.frame.get('stamp'), received)

    def _target(self, x, y, track_id, source):
        if not (number(x) and number(y) and -1 <= x <= 1 and -1 <= y <= 1):
            return None
        return GazeTarget(-x if self.invert_x else x, -y if self.invert_y else y, track_id, source)

    def _people(self, now, received_now):
        frame = self.frame
        if (not frame or received_now-self.frame_received > self.timeout or
                not fresh_stamp(frame.get('stamp'), now, self.timeout) or
                not isinstance(frame.get('persons'), list)):
            return []
        people = [p for p in frame['persons'] if isinstance(p, dict) and
                  type(p.get('track_id')) is int and 0 <= p['track_id'] <= 2147483647]
        counts = {}
        for p in people:
            counts[p['track_id']] = counts.get(p['track_id'], 0)+1
        return [p for p in people if counts[p['track_id']] == 1 and
                p.get('tracking_state') != 'uncertain' and p.get('identity_state') != 'uncertain']

    def _person_target(self, person, now):
        frame, face = self.frame, person.get('face')
        if isinstance(face, dict) and fresh_stamp(face.get('stamp'), now, self.timeout):
            if face.get('frame_id') and face['frame_id'] == frame.get('frame_id'):
                pixel = face.get('pixel', {})
                width, height = face.get('width'), face.get('height')
                x, y = (pixel.get('x'), pixel.get('y')) if isinstance(pixel, dict) else (None, None)
                if (all(number(v) for v in (width, height, x, y)) and
                        width > 0 and height > 0 and 0 <= x < width and 0 <= y < height):
                    return self._target(2*x/width-1, 2*y/height-1, person['track_id'], 'face')
        # No face measurement: approximate head from the existing body box only.
        # This does not detect or recognize anything on the display computer.
        box = person.get('bbox')
        width, height = frame.get('width'), frame.get('height')
        if not isinstance(box, dict) or not all(number(v) and v > 0 for v in (width, height)):
            return None
        x1, y1, x2, y2 = (box.get(k) for k in ('x1', 'y1', 'x2', 'y2'))
        if not (all(number(v) for v in (x1, y1, x2, y2)) and
                0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            return None
        return self._target((x1+x2)/width-1, 2*(y1+.2*(y2-y1))/height-1,
                            person['track_id'], 'body_head_estimate')

    def target(self, now, received_now):
        eyes = self.eyes
        active = self.selected_id >= 0 or self.selection_active
        frame_now = now if self.require_synchronized_clock else self.frame_clock.now(received_now)
        eyes_now = now if self.require_synchronized_clock else self.eyes_clock.now(received_now)
        people = self._people(frame_now, received_now)
        if active:
            if (not eyes or received_now-self.eyes_received > self.timeout or
                    eyes.get('target_type') != 'person'):
                return None
            track_id = eyes.get('track_id')
            if type(track_id) is not int or track_id < 0 or (self.selected_id >= 0 and track_id != self.selected_id):
                return None
            age = eyes.get('age_s', 0.)
            if (eyes.get('valid') is True and number(age) and 0 <= age <= self.timeout
                    and fresh_stamp(eyes.get('stamp'), eyes_now, self.timeout)):
                norm = eyes.get('normalized')
                if isinstance(norm, dict):
                    return self._target(norm.get('x'), norm.get('y'), track_id, 'selected_face')
            # Only explicit face absence/expiration allows using the selected body.
            # Waiting for identity or ambiguous continuity must never select a bystander.
            if eyes.get('reason') in ('face_not_visible', 'stale_face'):
                match = next((p for p in people if p['track_id'] == track_id), None)
                if match is not None:
                    return self._person_target(match, frame_now)
            return None
        nearest = [p for p in people if number(p.get('distance_m')) and p['distance_m'] > 0]
        if not nearest:
            return None
        person = min(nearest, key=lambda p: (p['distance_m'], p['track_id']))
        return self._person_target(person, frame_now)
