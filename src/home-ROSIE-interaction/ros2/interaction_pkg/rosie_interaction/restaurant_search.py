"""Observe fresh raised-hand poses, stop a dedicated Spin, then approach its track.

No velocity publishing or simultaneous Spin/person-navigation goals. Pose input
uses Vision's published COCO keypoint contract, never imports Vision's code.
"""
import json
import math
import time

from .vision_persons import name_key, recognized_name


def raised_hand(person):
    if person.get('pose_status') != 'matched':
        return False
    pose, box = person.get('pose'), person.get('bbox')
    if not isinstance(pose, dict) or not isinstance(box, dict):
        return False
    top, bottom = box.get('y1'), box.get('y2')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (top, bottom)) or bottom <= top:
        return False
    points = pose.get('keypoints')
    if not isinstance(points, list):
        return False
    valid = {}
    for p in points:
        if not isinstance(p, dict) or p.get('valid') is not True:
            continue
        index, x, y, confidence = (p.get(k) for k in ('id', 'x', 'y', 'confidence'))
        if (type(index) is int and index not in valid
                and all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, confidence))
                and .6 <= confidence <= 1):
            valid[index] = y
    return any(s in valid and w in valid and valid[s] - valid[w] > .05 * (bottom - top)
               for s, w in ((5, 9), (6, 10)))


class RestaurantSearch:
    def __init__(self, turn, approach, on_detected, on_finished, clock=None, ros_clock=None):
        self.turn, self.approach = turn, approach
        self.on_detected, self.on_finished = on_detected, on_finished
        self.clock, self.ros_clock = clock or time.monotonic, ros_clock or time.time
        self.active = False
        self.generation = 0

    def start(self, served=()):
        if (self.active or self.turn is None or self.approach is None
                or self.turn.is_active() or self.approach.is_active()):
            return False
        self.generation += 1
        self.active, self.stage = True, 'waiting_frame'
        self.started = self.clock()
        self.last_frame = self.last_stamp = self.last_pose = None
        self.persons = []
        self.candidate = self.first_stamp = self.first_seen = None
        self.hits = 0
        self.selected = -1
        self.selected_name = ""
        self.stop_reason = None
        self.excluded_tracks = {c['id'] for c in served if not name_key(c.get('name'))}
        self.excluded_names = {name_key(c.get('name')) for c in served if name_key(c.get('name'))}
        return True

    def _callback(self, callback):
        generation = self.generation
        def guarded(*args):
            if self.active and self.generation == generation:
                callback(*args)
        return guarded

    @staticmethod
    def _person_key(person):
        name = recognized_name(person)
        return ('name', name_key(name)) if name else ('track', person.get('track_id'))

    def _eligible(self, p):
        tid = p.get('track_id')
        return (type(tid) is int and tid > 0 and p.get('tracking_state') == 'stable'
                and name_key(recognized_name(p)) not in self.excluded_names
                and (bool(recognized_name(p)) or f'track:{tid}' not in self.excluded_tracks))

    def receive(self, raw):
        if not self.active or self.stage not in ('waiting_frame', 'scanning', 'stopping'):
            return
        try:
            frame = json.loads(raw)
            people, stamp = frame['persons'], frame['stamp']
            sec, nano = stamp['sec'], stamp['nanosec']
            if (type(sec) is not int or type(nano) is not int or sec < 0
                    or not 0 <= nano < 10**9 or not isinstance(people, list)
                    or any(not isinstance(p, dict) for p in people)):
                return
            captured = sec + nano / 1e9
            if not -.1 <= self.ros_clock() - captured <= .8:
                return
            if self.last_stamp is not None and captured <= self.last_stamp:
                return
        except (KeyError, TypeError, ValueError):
            return
        now = self.clock()
        self.last_frame, self.last_stamp, self.persons = now, captured, people
        if self.stop_reason:
            return
        if self.last_pose is not None and now - self.last_pose > .6:
            self._reset_gesture()
        # Unsampled frames carry no new pose evidence.
        if people and all(p.get('pose_status') == 'skipped' for p in people):
            if not any(self._person_key(p) == self.candidate for p in people):
                self._reset_gesture()
            return
        self.last_pose = now
        raised = [p for p in people if self._eligible(p) and raised_hand(p)]
        if len(raised) != 1:
            self._reset_gesture()
            return
        target = raised[0]
        tid = target['track_id']
        key = self._person_key(target)
        if sum(self._person_key(p) == key for p in people) != 1:
            self._reset_gesture()
            return
        if self.candidate != key:
            self.candidate, self.first_stamp, self.first_seen, self.hits = key, captured, now, 0
        self.hits += 1
        if self.hits >= 3 and captured - self.first_stamp >= 1.0 and now - self.first_seen >= 1.0:
            self.selected = tid
            self.selected_name = recognized_name(target)
            self.stop_reason = 'found'
            self.stage = 'stopping'
            if self.turn.is_active():
                self.turn.cancel_current()
            else:
                self._begin_approach()

    def _reset_gesture(self):
        self.candidate = self.first_stamp = self.first_seen = None
        self.hits = 0

    def update(self):
        if not self.active:
            return
        now = self.clock()
        if self.stage == 'approaching':
            return  # ApproachPerson owns its timeout; the Restaurant owns the total limit.
        if self.stop_reason:
            return  # Await a terminal physical result, never release on a cancel ACK.
        if now - self.started >= 120:
            self.cancel('timeout')
            return
        if self.last_frame is None or now - self.last_frame > 2.5:
            if self.stage == 'scanning' or now - self.started > 3:
                self.cancel('camera_unavailable')
            return
        if self.stage == 'waiting_frame':
            self.stage = 'scanning'
            if not self.turn.send_request(2 * math.pi, time_allowance_seconds=45,
                                          on_finished=self._callback(self._turned)):
                self._finish(False, False)

    def _turned(self, outcome):
        if self.stop_reason == 'found' and outcome in ('completed', 'cancelled'):
            self._begin_approach()
        elif self.stop_reason:
            self._finish(False, self.stop_reason == 'cancelled')
        elif outcome == 'completed':
            self.stage = 'waiting_frame'  # Repeat while there is fresh perception and time left.
        else:
            self._finish(False, False)

    def _begin_approach(self):
        key = (('name', name_key(self.selected_name)) if self.selected_name
               else ('track', self.selected))
        matches = [p for p in self.persons if self._person_key(p) == key]
        if (self.last_frame is None or self.clock() - self.last_frame > 2.5
                or len(matches) != 1 or not self._eligible(matches[0])):
            self._finish(False, False)
            return
        self.selected = matches[0]['track_id']  # Current transport metadata, not identity.
        self.stage = 'approaching'
        self.on_detected(self.selected)
        if not self.active:
            return
        target = ({'name': self.selected_name} if self.selected_name
                  else {'track_id': self.selected})
        if not self.approach.send_request(**target, distance=1.0,
                                         on_finished=self._callback(self._approached)):
            self._finish(False, False)

    def _approached(self, success):
        self._finish(success is True and self.stop_reason == 'found', self.stop_reason == 'cancelled')

    def cancel(self, reason='cancelled'):
        if not self.active:
            return False
        self.stop_reason = reason
        if self.turn.is_active():
            self.turn.cancel_current()
        elif self.approach.is_active():
            self.approach.cancel_current()
        else:
            self._finish(False, reason == 'cancelled')
        return True

    def _finish(self, success, stopped):
        if not self.active:
            return
        self.active = False
        self.on_finished(success, self.selected, stopped)
