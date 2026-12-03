"""Camera/depth-derived world targets; confirmed stop before object approach.

World object IDs and Vision image IDs are different namespaces. Navigation
resolves the former; annotated evidence later uses only the latter.
"""
import math
import time


def seconds(stamp):
    return stamp.sec + stamp.nanosec / 1e9


class WorldObjects:
    def __init__(self, catalog, clock=None, ros_clock=None):
        self.catalog = catalog
        self.clock, self.ros_clock = clock or time.monotonic, ros_clock or time.time
        self.received = None
        self.stamp = None
        self.session = ''
        self.items = []

    def receive(self, message):
        try:
            stamp = seconds(message.header.stamp)
            now = self.ros_clock()
            if (message.observation_valid is not True or not message.header.frame_id
                    or not message.session_id or not -.1 <= now - stamp <= 1.5):
                raise ValueError('Invalid or stale world observation')
            if self.session == message.session_id and self.stamp is not None and stamp <= self.stamp:
                return False
            items, ids = [], set()
            for obj in message.objects:
                if not obj.id or obj.id in ids:
                    raise ValueError('Duplicate world ID')
                ids.add(obj.id)
                if not obj.visible or not self.catalog.lookup(obj.class_name):
                    continue
                seen = seconds(obj.last_seen)
                coords = (obj.position.x, obj.position.y, obj.position.z)
                if (not -.1 <= now - seen <= 1.5 or not .5 <= obj.confidence <= 1
                        or not .05 <= obj.radius <= 1.5
                        or not all(math.isfinite(v) for v in (*coords, obj.confidence, obj.radius))):
                    continue
                items.append({'id': obj.id, 'seen': seen, 'position': coords,
                              'confidence': obj.confidence, 'class': obj.class_name})
            self.items, self.session, self.stamp = items, message.session_id, stamp
            self.received = self.clock()
            return True
        except (AttributeError, TypeError, ValueError):
            self.received, self.items = None, []
            return False

    def current(self):
        if (self.received is None or not 0 <= self.clock() - self.received <= 1.5
                or not -.1 <= self.ros_clock() - self.stamp <= 1.5):
            return None
        return [o for o in self.items if -.1 <= self.ros_clock() - o['seen'] <= 1.5]


class ObjectSearch:
    def __init__(self, turn, approach, world, clock=None):
        self.turn, self.approach, self.world = turn, approach, world
        self.clock = clock or time.monotonic
        self.active = False
        self.generation = 0

    def start(self, on_finished):
        if (self.active or self.turn is None or self.approach is None
                or self.turn.is_active() or self.approach.is_active()):
            return False
        self.active = True
        self.generation += 1
        self.on_finished = on_finished
        self.started = self.clock()
        self.stage = 'waiting_frame'
        self.reason = ''
        self.selected = self.candidate = None
        self.session = self.world.session
        self.hits = 0
        self.first_seen = self.last_seen = None
        return True

    def _callback(self, fn):
        generation = self.generation
        def callback(*args):
            if self.active and generation == self.generation:
                fn(*args)
        return callback

    def update(self):
        if not self.active or self.reason in ('cancelled', 'failed', 'timeout'):
            return
        if self.clock() - self.started >= 120:
            self.cancel('timeout')
            return
        frame = self.world.current()
        if self.stage == 'approaching':
            # The Navigation action continuously validates target/costmap freshness.
            return
        if frame is None:
            if self.stage != 'waiting_frame' or self.clock() - self.started > 3:
                self.cancel('failed')
            return
        if self.session and self.world.session != self.session:
            self.cancel('failed')
            return
        self.session = self.world.session
        if self.stage == 'stopping':
            return
        # Prefer an object surrounded by other permitted objects (collection),
        # never distance from map origin, which is not the robot's position.
        def rank(obj):
            neighbours = sum(math.dist(obj['position'], other['position']) <= 1.0 for other in frame)
            return (-neighbours, -obj['confidence'], obj['id'])
        target = next((o for o in frame if o['id'] == self.candidate), None)
        target = target or (min(frame, key=rank) if frame else None)
        if target:
            if self.candidate != target['id']:
                self.candidate, self.hits = target['id'], 0
                self.first_seen, self.last_seen = target['seen'], None
            if self.last_seen is None or target['seen'] > self.last_seen:
                self.hits += 1
                self.last_seen = target['seen']
            if self.hits >= 3 and self.last_seen - self.first_seen >= 1:
                self.selected, self.reason, self.stage = target['id'], 'found', 'stopping'
                if self.turn.is_active():
                    self.turn.cancel_current()
                else:
                    self._approach()
                return
        else:
            self.candidate, self.hits = None, 0
        if self.stage == 'waiting_frame':
            # Give a visible target time to stabilise before turning away from it.
            if target:
                return
            self.stage = 'scanning'
            if not self.turn.send_request(2 * math.pi, time_allowance_seconds=45,
                                          on_finished=self._callback(self._turned)):
                self._finish(False)

    def _turned(self, outcome):
        if self.reason == 'found' and outcome in ('cancelled', 'completed'):
            self._approach()
        elif self.reason or outcome != 'completed':
            self._finish(False)
        else:
            self.stage = 'waiting_frame'

    def _approach(self):
        if (self.world.session != self.session or not any(
                o['id'] == self.selected for o in self.world.current() or [])):
            self._finish(False)
            return
        self.stage = 'approaching'
        if not self.approach.send_request(self.selected, on_finished=self._callback(self._approached)):
            self._finish(False)

    def _approached(self, success):
        self._finish(success is True and self.reason == 'found')

    def cancel(self, reason='cancelled'):
        if not self.active:
            return False
        self.reason = reason
        if self.turn.is_active():
            self.turn.cancel_current()
        elif self.approach.is_active():
            self.approach.cancel_current()
        else:
            self._finish(False)
        return True

    def _finish(self, success):
        self.active = False
        self.on_finished(success)
