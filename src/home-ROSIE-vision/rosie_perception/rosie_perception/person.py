"""Pessoa: seleção, posição, centralização, giro, mão levantada e alvo dos olhos.

Agrupa os antigos módulos: person_selection, person_position, person_centering, person_turning, raised_hand, eyes_target.
"""
import math
import json
import time
from action_msgs.msg import GoalStatusArray
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, DurabilityPolicy
from std_msgs.msg import String


# ---------------------------------------------------------------------------
# person_selection
# Selection by confirmed name, explicit tracker ID, or nearest visible person.
# ---------------------------------------------------------------------------

def persons(frame):
    if not isinstance(frame, dict) or not isinstance(frame.get('persons'), list):
        return []
    return [p for p in frame['persons'] if isinstance(p, dict)
            and type(p.get('track_id')) is int and 0 <= p['track_id'] <= 2147483647]


def nearest_id(frame):
    candidates = []
    for person in persons(frame):
        if ambiguous(person):
            continue
        depth = person.get('distance_m')
        if type(depth) in (int, float) and math.isfinite(depth) and depth > 0:
            candidates.append((depth, person['track_id']))
    return min(candidates)[1] if candidates else None


def ambiguous(person):
    return (person.get('identity_state') == 'uncertain'
            or person.get('tracking_state') == 'uncertain')


def confirmed_name(person):
    name = person.get('name')
    if person.get('identified') is True and isinstance(name, str) and not ambiguous(person):
        return name.strip().casefold()
    return ''


def appearance_target(frame, expected_name=''):
    """The single stable body perception re-identified as the follow target.

    A confirmed face with a different name always wins over body appearance.
    """
    visible = persons(frame)
    found = [p for p in visible if p.get('target_reacquired') is True
             and p.get('tracking_state') == 'stable']
    if len(found) != 1 or sum(p['track_id'] == found[0]['track_id'] for p in visible) != 1:
        return None
    name = confirmed_name(found[0])
    if expected_name and name and name != expected_name:
        return None
    return found[0]


class PersonSelection:
    def __init__(self):
        self.stop()

    @property
    def usable_id(self):
        # Retain the target during a gap, but only observations with verified
        # continuity (or a confirmed name) can make it usable again.
        return -1 if self.waiting else self.selected_id

    def select(self, track_id=-1, frame=None, name=''):
        if type(track_id) is not int or not -1 <= track_id <= 2147483647:
            raise ValueError('Use id >= 0 ou -1 para seleção automática.')
        if not isinstance(name, str):
            raise ValueError('Nome deve ser um texto.')
        self.stop()
        self.selection_source = 'waiting'
        self.name = name.strip()
        self.mode = 'name' if self.name else ('id' if track_id >= 0 else 'nearest')
        self.selected_id = -1 if self.name else track_id
        self.waiting = self.selected_id == -1
        # An explicit new request may select an anonymous, currently stable
        # trajectory whose old identity was invalidated. It does not restore a name.
        initial = [p for p in persons(frame) if p['track_id'] == self.selected_id]
        self.allow_unnamed_uncertain = (not self.name and len(initial) == 1
            and initial[0].get('tracking_state') == 'stable'
            and initial[0].get('identified') is not True)
        self.observe(frame)

    def observe(self, frame):
        if self.mode == 'raised_hand':
            self._observe_body_id(frame)
            return
        if self.name:
            visible = persons(frame)
            matches = [p for p in visible if confirmed_name(p) == self.name.casefold()]
            # A fresh confirmed name can hand off to a new ID. Duplicate IDs or
            # identities must not authorize either track.
            if len(matches) == 1 and sum(
                    p['track_id'] == matches[0]['track_id'] for p in visible) == 1:
                self.selected_id = matches[0]['track_id']
                self.track_continuous = True
                self.waiting = False
                self.selection_source = 'name'
                self.resume_on_continuity = False
                self.require_face = False
                self.reason = 'tracking'
                return
            if self.selected_id >= 0 and self._resume_by_appearance(frame):
                return
            locked = [p for p in visible if p['track_id'] == self.selected_id]
            recovered = (self.resume_on_continuity and len(locked) == 1
                         and locked[0].get('tracking_reacquired') is True
                         and locked[0].get('tracking_state') == 'stable')
            if (not matches and (self.track_continuous or recovered) and len(locked) == 1
                    and not ambiguous(locked[0])
                    and locked[0].get('identified') is not True):
                # Losing the face is not losing the body track.
                self.waiting = False
                self.selection_source = 'track'
                self.track_continuous = True
                self.resume_on_continuity = False
                self.require_face = False
                self.reason = 'tracking'
                return
            # A numeric ID alone cannot resume after loss. Only a verified
            # short gap may recover without a name; ambiguity revokes that path.
            if not locked and not matches:
                reason = 'temporarily_missing'
            elif len(locked) > 1 or len(matches) > 1:
                reason = 'ambiguous_target'
            elif locked and ambiguous(locked[0]):
                reason = locked[0].get('identity_reason') or locked[0].get('tracking_reason') or 'ambiguous_target'
            else:
                reason = 'identity_confirmation_required'
            self._pause_fixed(missing=not locked and not matches, reason=reason)
        elif self.mode != 'stopped':
            self._observe_fixed(frame)

    def select_raised_hand(self, track_id, frame):
        if type(track_id) is not int or not 0 <= track_id <= 2147483647:
            raise ValueError('Gesto exige um ID válido.')
        self.stop()
        self.mode = 'raised_hand'
        self.selected_id = track_id
        self._observe_body_id(frame)

    def _observe_body_id(self, frame):
        # This opt-in mode follows the body ID, independently of facial labels.
        # Never hand off to another ID, even if it has the same recognized name.
        matches = [p for p in persons(frame) if p['track_id'] == self.selected_id]
        usable = len(matches) == 1 and matches[0].get('tracking_state') == 'stable'
        self.waiting = not usable
        self.track_continuous = usable
        self.selection_source = 'raised_hand' if usable else 'waiting'
        self.reason = ('tracking_body_id' if usable else
                       'temporarily_missing' if not matches else 'uncertain_body_track')

    def _pause_fixed(self, require_face=False, missing=False, reason='identity_confirmation_required'):
        if missing and self.track_continuous:
            self.resume_on_continuity = True
        elif not missing:
            self.resume_on_continuity = False
        self.require_face = self.require_face or require_face or self.track_continuous
        self.track_continuous = False
        self.allow_unnamed_uncertain = False
        self.waiting = True
        self.selection_source = 'waiting'
        self.reason = reason

    def _resume_by_appearance(self, frame):
        target = appearance_target(frame, self.target_name or self.name.casefold())
        if target is None:
            return False
        self.selected_id = target['track_id']
        name = confirmed_name(target)
        if name and not self.name:
            self.target_name = name
        self.waiting = False
        self.track_continuous = True
        self.require_face = False
        self.resume_on_continuity = False
        self.allow_unnamed_uncertain = False
        self.selection_source = 'appearance'
        self.reason = 'tracking'
        return True

    def _observe_fixed(self, frame):
        if self.selected_id < 0:
            candidate = nearest_id(frame)
            if candidate is None:
                return
            self.selected_id = candidate
        elif self._resume_by_appearance(frame):
            return
        matches = [p for p in persons(frame) if p['track_id'] == self.selected_id]
        if len(matches) != 1:
            self._pause_fixed(require_face=len(matches) > 1, missing=not matches,
                              reason='temporarily_missing' if not matches else 'ambiguous_target')
            return
        person = matches[0]
        name = confirmed_name(person)
        if (person.get('tracking_state') == 'uncertain'
                or (person.get('identity_state') == 'uncertain' and not self.allow_unnamed_uncertain)
                or (self.target_name and name and name != self.target_name)):
            reason = ('identity_conflict' if self.target_name and name and name != self.target_name
                      else person.get('identity_reason') or person.get('tracking_reason') or 'ambiguous_target')
            self._pause_fixed(require_face=True, reason=reason)
            return
        # A numeric ID is never evidence that the original person returned.
        # A known or anonymous target may resume a short gap explicitly verified
        # by perception. A crossing clears this permission until a face confirms.
        recovered = (self.resume_on_continuity
                     and person.get('tracking_reacquired') is True
                     and person.get('tracking_state') == 'stable' and not ambiguous(person))
        if self.require_face and not recovered and (not self.target_name or name != self.target_name):
            return
        if name:
            self.target_name = name
            self.allow_unnamed_uncertain = False
        self.require_face = False
        self.resume_on_continuity = False
        self.track_continuous = True
        self.waiting = False
        self.selection_source = 'name' if name else 'track'
        self.reason = 'tracking'

    def stop(self):
        self.selected_id = -1
        self.waiting = False
        self.name = ''
        self.mode = 'stopped'
        self.track_continuous = False
        self.selection_source = 'none'
        self.target_name = ''
        self.require_face = False
        self.resume_on_continuity = False
        self.allow_unnamed_uncertain = False
        self.reason = 'no_selection'


# ---------------------------------------------------------------------------
# person_position
# Validate the selected track's camera position without changing selection.
# ---------------------------------------------------------------------------

def selected_position(frame, selected_id):
    if selected_id < 0 or not isinstance(frame, dict):
        raise ValueError('Nenhum alvo ou mensagem inválida.')
    persons = frame.get('persons')
    if not isinstance(persons, list):
        raise ValueError('Lista de pessoas inválida.')
    matches = [p for p in persons if isinstance(p, dict)
               and type(p.get('track_id')) is int and p['track_id'] == selected_id]
    if len(matches) != 1:
        raise ValueError('ID selecionado ausente ou duplicado na imagem.')
    if matches[0].get('depth_status', 'valid') != 'valid':
        raise ValueError('Alvo mantido; profundidade indisponível ou aguardando confirmação '
                         f'({matches[0]["depth_status"]}).')
    xyz = matches[0].get('xyz')
    if not isinstance(xyz, dict):
        raise ValueError('Pessoa selecionada sem profundidade/xyz válido.')
    coords = tuple(xyz.get(axis) for axis in ('x', 'y', 'z'))
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in coords) or coords[2] <= 0:
        raise ValueError('Pessoa selecionada sem profundidade/xyz válido.')
    source = frame.get('frame_id')
    stamp = frame.get('stamp')
    if not isinstance(source, str) or not source.strip() or not isinstance(stamp, dict):
        raise ValueError('Frame ou timestamp da câmera ausente.')
    sec, nano = stamp.get('sec'), stamp.get('nanosec')
    if (type(sec) is not int or type(nano) is not int or sec < 0
            or not 0 <= nano < 1000000000 or sec + nano == 0):
        raise ValueError('Timestamp da câmera inválido.')
    return source, sec, nano, tuple(float(v) for v in coords)


# ---------------------------------------------------------------------------
# person_centering
# Camera centering measurements; independent of any motion publisher.
# ---------------------------------------------------------------------------

def horizontal_error(frame, selected_id):
    """Normalized horizontal image error: negative left, positive right.

    None means no unique, usable observation of the selected track.
    """
    if selected_id < 0 or not isinstance(frame, dict):
        return None
    width = frame.get('width')
    people = frame.get('persons')
    if (type(width) not in (int, float) or not math.isfinite(width)
            or width <= 0 or not isinstance(people, list)):
        return None
    matches = [p for p in people if isinstance(p, dict)
               and type(p.get('track_id')) is int and p['track_id'] == selected_id]
    if len(matches) != 1:
        return None
    center = matches[0].get('center')
    x = center.get('x') if isinstance(center, dict) else None
    if type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= width:
        return None
    return (x - width / 2.0) / (width / 2.0)


class TurnController:
    """Proportional turn with hysteresis and bounded angular acceleration."""
    def __init__(self, gain=.8, max_speed=.35, min_speed=.08,
                 stop_error=.08, start_error=.14, acceleration=.6):
        params = (gain, max_speed, min_speed, stop_error, start_error, acceleration)
        if (not all(math.isfinite(p) for p in params) or gain <= 0 or acceleration <= 0
                or not 0 <= min_speed <= max_speed or max_speed <= 0
                or not 0 <= stop_error < start_error <= 1):
            raise ValueError('Parâmetros de giro inválidos.')
        self.gain, self.max_speed, self.min_speed = gain, max_speed, min_speed
        self.stop_error, self.start_error = stop_error, start_error
        self.acceleration = acceleration
        self.reset()

    def reset(self):
        self.turning = False
        self.speed = 0.0

    def update(self, error, dt):
        if error is None or not math.isfinite(error):
            self.reset()
            return 0.0
        if abs(error) <= self.stop_error:
            self.reset()
            return 0.0
        if abs(error) >= self.start_error:
            self.turning = True
        if not self.turning:
            return 0.0
        # Optical image right -> negative base angular.z (clockwise).
        target = -math.copysign(min(self.max_speed, max(self.min_speed,
                                                     self.gain * abs(error))), error)
        step = self.acceleration * min(.1, max(0.0, dt))
        self.speed += max(-step, min(step, target - self.speed))
        return self.speed


def image_heading(frame, selected_id, map_rotation, base_rotation):
    """Map yaw that aligns the camera's image center with the selected box center.

    Rotations map optical rays into map/base frames. Depth samples and camera
    translation deliberately do not determine visual centering.
    """
    if horizontal_error(frame, selected_id) is None:
        return None
    people = [p for p in frame['persons'] if p.get('track_id') == selected_id]
    intrinsics = frame.get('camera_intrinsics')
    if not isinstance(intrinsics, dict):
        return None
    fx, fy, cx, cy = (intrinsics.get(k) for k in ('fx', 'fy', 'cx', 'cy'))
    if (not all(type(v) in (float, int) and math.isfinite(v) for v in (fx, fy, cx, cy))
            or fx <= 0 or fy <= 0):
        return None
    center = people[0]['center']
    u, v = center['x'], center.get('y')
    h = frame.get('height')
    if not all(type(x) in (float, int) and math.isfinite(x) for x in (v, h)) or h <= 0:
        return None

    def rotate(ray, q):
        x, y, z, w = q.x, q.y, q.z, q.w
        norm = x*x+y*y+z*z+w*w
        if not math.isfinite(norm) or abs(norm-1.) > .01:
            raise ValueError('Quaternion inválido para centralização.')
        # Quaternion-vector multiplication, with unit quaternion.
        a, b, c = ray
        tx, ty, tz = 2*(y*c-z*b), 2*(z*a-x*c), 2*(x*b-y*a)
        return a+w*tx+y*tz-z*ty, b+w*ty+z*tx-x*tz

    world = rotate(((u-cx)/fx, (v-cy)/fy, 1.), map_rotation)
    reference = rotate(((frame['width']/2-cx)/fx, (h/2-cy)/fy, 1.), base_rotation)
    if min(math.hypot(*world), math.hypot(*reference)) < 1e-6:
        return None
    yaw = math.atan2(world[1], world[0]) - math.atan2(reference[1], reference[0])
    return math.atan2(math.sin(yaw), math.cos(yaw))


# ---------------------------------------------------------------------------
# person_turning
# In-node visual turning. Never publishes while an observed Nav2 action is active.
# ---------------------------------------------------------------------------

class PersonTurningMixin:
    def init_turning(self):
        self.declare_parameter('centering_enabled', True)
        self.turn_timeout = float(self.declare_parameter('centering_timeout', .6).value)
        self.turn_max_image_age = float(self.declare_parameter('centering_max_image_age', .8).value)
        self.turn_yield_time = float(self.declare_parameter('centering_yield_time', 1.0).value)
        self.turn_controller = TurnController(**{
            key: float(self.declare_parameter('centering_' + key, value).value)
            for key, value in dict(gain=.8, max_speed=.35, min_speed=.08,
                                   stop_error=.08, start_error=.14, acceleration=.6).items()})
        if not all(math.isfinite(x) and x > 0 for x in
                   (self.turn_timeout, self.turn_max_image_age, self.turn_yield_time)):
            raise ValueError('Timeouts de centralização devem ser positivos.')
        self.turn_pub = self.create_publisher(Twist, '/cmd_vel', 1)
        self.turn_status_pub = self.create_publisher(String, '/rosie/vision/centering_status', 1)
        self.turn_publisher_exclusive = False
        self.turn_other_publishers = []
        self.turn_external_time = time.monotonic()  # Discovery grace at startup.
        self.turn_last_tick = time.monotonic()
        self.turn_last_status = float('-inf')
        self.turn_last_state = ''
        self.turn_owns_command = False
        self.turn_nav_active = {}
        actions = self.declare_parameter('centering_nav_actions', [
            '/navigate_to_pose', '/navigate_through_poses', '/follow_path',
            '/spin', '/backup', '/drive_on_heading', '/assisted_teleop']).value
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        for name in actions:
            self.create_subscription(GoalStatusArray, name + '/_action/status',
                                     lambda msg, key=name: self.observe_nav_action(key, msg), qos)
        self.refresh_turn_publisher()
        self.create_timer(.1, self.refresh_turn_publisher)
        self.create_timer(.05, self.update_turning)

    def refresh_turn_publisher(self):
        publishers = self.get_publishers_info_by_topic(self.turn_pub.topic_name)
        own = [p for p in publishers if p.node_name == self.get_name()
               and p.node_namespace == self.get_namespace()]
        self.turn_other_publishers = [p.node_namespace.rstrip('/') + '/' + p.node_name
                                      for p in publishers if p not in own]
        self.turn_publisher_exclusive = len(own) == 1 and len(publishers) == 1
        if not self.turn_publisher_exclusive:
            self.turn_external_time = time.monotonic()
            self.release_turning()

    def observe_nav_action(self, key, msg):
        self.turn_nav_active[key] = any(s.status in (1, 2, 3) for s in msg.status_list)
        if self.turn_nav_active[key]:
            self.release_turning()

    def release_turning(self):
        # Another controller takes over: do not inject a zero into its command stream.
        self.turn_controller.reset()
        self.turn_owns_command = False

    def stop_turning(self):
        if self.turn_owns_command:
            self.turn_pub.publish(Twist())
        self.release_turning()

    def turn_error(self):
        if time.monotonic() - self.received > self.turn_timeout:
            return None
        error = horizontal_error(self.frame, self.selection.usable_id)
        if error is None:
            return None
        stamp = self.frame.get('stamp')
        if not isinstance(stamp, dict):
            return None
        sec, ns = stamp.get('sec'), stamp.get('nanosec')
        if type(sec) is not int or type(ns) is not int or sec < 0 or not 0 <= ns < 10**9:
            return None
        age = (self.get_clock().now().nanoseconds - (sec * 10**9 + ns)) / 1e9
        return error if -.1 <= age <= self.turn_max_image_age else None

    def update_turning(self):
        now = time.monotonic()
        dt, self.turn_last_tick = now - self.turn_last_tick, now
        error = self.turn_error()
        state = 'CENTERED'
        blocked = (any(self.turn_nav_active.values()) or not self.turn_publisher_exclusive
                   or now - self.turn_external_time < self.turn_yield_time)
        if self.navigation.enabled:
            self.stop_turning()
            state = 'NAVIGATION_MODE'
        elif blocked:
            self.release_turning()
            state = 'YIELDING_CONTROL'
        elif not self.get_parameter('centering_enabled').value:
            self.stop_turning()
            state = 'DISABLED'
        elif self.selection.selected_id < 0:
            self.stop_turning()
            state = 'NO_SELECTION'
        elif error is None:
            self.stop_turning()
            state = 'WAITING_PERSON'
        else:
            speed = self.turn_controller.update(error, dt)
            if speed != 0.0:
                command = Twist()
                command.angular.z = speed
                self.turn_pub.publish(command)
                self.turn_owns_command = True
                state = 'TURNING'
            else:
                self.stop_turning()
        if state != self.turn_last_state or now - self.turn_last_status >= .5:
            self.turn_status_pub.publish(String(data=json.dumps({
                'state': state, 'selected_id': self.selection.selected_id,
                'selection_source': self.selection.selection_source,
                'mode': self.selection.mode, 'name': self.selection.name,
                'waiting_for_identity': self.selection.waiting,
                'selection_reason': self.selection.reason,
                'requires_new_selection': bool(self.selection.require_face
                    and not self.selection.name and not self.selection.target_name),
                'error': error, 'centered': error is not None and abs(error) <= self.turn_controller.stop_error,
                'angular_z': self.turn_controller.speed,
                'other_cmd_vel_publishers': self.turn_other_publishers,
                'nav_actions_active': [k for k, v in self.turn_nav_active.items() if v]})))
            self.turn_last_state, self.turn_last_status = state, now


# ---------------------------------------------------------------------------
# raised_hand
# Debounced hand-raise selection from fresh COCO pose measurements, no ROS/GPU.
# ---------------------------------------------------------------------------

def image_time(frame):
    stamp = frame.get('stamp') if isinstance(frame, dict) else None
    if not isinstance(stamp, dict):
        return None
    sec, ns = stamp.get('sec'), stamp.get('nanosec')
    if (type(sec) is not int or type(ns) is not int or sec < 0
            or not 0 <= ns < 10**9 or sec + ns == 0):
        return None
    return sec + ns / 1e9


def hand_raised(person, confidence=.6, height_margin=.05):
    if person.get('pose_status') != 'matched':
        return False
    pose, box = person.get('pose'), person.get('bbox')
    if not isinstance(pose, dict) or not isinstance(box, dict):
        return False
    y1, y2 = box.get('y1'), box.get('y2')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (y1, y2)) or y2 <= y1:
        return False
    points = pose.get('keypoints')
    if not isinstance(points, list):
        return False
    valid = {}
    for point in points:
        if not isinstance(point, dict) or point.get('valid') is not True:
            continue
        index, x, y, score = (point.get(k) for k in ('id', 'x', 'y', 'confidence'))
        if (type(index) is int and index not in valid
                and all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, score))
                and confidence <= score <= 1):
            valid[index] = y
    return any(shoulder in valid and wrist in valid
               and valid[shoulder] - valid[wrist] > (y2-y1)*height_margin
               for shoulder, wrist in ((5, 9), (6, 10)))


class RaisedHandTrigger:
    def __init__(self, hold_seconds=1., max_gap=.6, confidence=.6, height_margin=.05,
                 max_image_age=.8):
        if not all(math.isfinite(v) and v > 0 for v in
                   (hold_seconds, max_gap, confidence, height_margin, max_image_age)):
            raise ValueError('Limiares de mão levantada devem ser positivos e finitos.')
        if confidence > 1 or height_margin >= 1:
            raise ValueError('Confiança deve ser <= 1 e margem de altura < 1.')
        self.hold_seconds, self.max_gap = hold_seconds, max_gap
        self.confidence, self.height_margin = confidence, height_margin
        self.max_image_age = max_image_age
        self.armed = True
        self.reset()

    def reset(self, state='waiting_raised_hand'):
        self.candidate = None
        self.started = self.first_stamp = self.last_sample = None
        self.last_stamp = None
        self.hits = 0
        self.state = state

    def disarm(self):
        self.armed = False
        self.reset('disarmed')

    def arm(self):
        self.armed = True
        self.reset()

    def observe(self, frame, now, ros_now):
        if not self.armed:
            return None
        stamp = image_time(frame)
        if stamp is None or not -.1 <= ros_now - stamp <= self.max_image_age:
            self.reset('stale_image')
            return None
        visible = persons(frame)
        # A missing person cannot retain a partly completed gesture.
        if self.candidate is not None and not any(p['track_id'] == self.candidate for p in visible):
            self.reset()
        if self.last_sample is not None and not 0 <= now-self.last_sample <= self.max_gap:
            self.reset()
        # Unsampled frames are expected between pose inferences. They add no evidence.
        if visible and all(p.get('pose_status') == 'skipped' for p in visible):
            return None
        if self.last_stamp is not None and stamp <= self.last_stamp:
            if stamp < self.last_stamp:
                self.reset('out_of_order_image')
            return None
        raised = [p for p in visible if hand_raised(p, self.confidence, self.height_margin)]
        if len(raised) != 1:
            self.reset('ambiguous_gesture' if len(raised) > 1 else 'waiting_raised_hand')
            return None
        target = raised[0]
        tid = target['track_id']
        if (sum(p['track_id'] == tid for p in visible) != 1
                or target.get('tracking_state') != 'stable'):
            self.reset('uncertain_track')
            return None
        if self.candidate != tid:
            self.reset('confirming')
            self.candidate, self.started, self.first_stamp = tid, now, stamp
        self.hits += 1
        self.last_stamp, self.last_sample = stamp, now
        self.state = 'confirming'
        if (self.hits >= 3 and now-self.started >= self.hold_seconds
                and stamp-self.first_stamp >= self.hold_seconds):
            self.disarm()  # One gesture selects one session, never a moving auto-selector.
            return tid
        return None


# ---------------------------------------------------------------------------
# eyes_target
# Face measurements and the selected-person gaze contract (no rendering).
# ---------------------------------------------------------------------------

class FaceTargetMixin:
    def _selected_person_cb(self, msg):
        self.selected_person_id = msg.data

    def _attach_face_targets(self, persons, depth, image_msg, width, height):
        for person in persons:
            state = self.tracks.get(person['track_id'])
            person['face'] = None
            if state is None:
                continue
            if state.get('face_detection_frame') == self.frame_no:
                box = state.get('face_box')
                if box is None:
                    state['face_observation'] = None
                else:
                    x1, y1, x2, y2 = box
                    u, v = (x1+x2)/2, (y1+y2)/2
                    z = self._depth_m(depth, box)
                    xyz = self._xyz(u, v, z)
                    state['face_observation'] = dict(
                        frame_id=image_msg.header.frame_id,
                        stamp=dict(sec=image_msg.header.stamp.sec,
                                   nanosec=image_msg.header.stamp.nanosec),
                        width=width, height=height,
                        bbox=dict(x1=x1, y1=y1, x2=x2, y2=y2),
                        pixel=dict(x=u, y=v),
                        normalized=dict(x=2*u/width-1, y=2*v/height-1),
                        depth_m=z, xyz=xyz,
                        distance_m=math.sqrt(sum(c*c for c in xyz.values())) if xyz else None)
            # Cached geometry always retains its original image timestamp/depth.
            # The consumer expires it; missing/ambiguous tracks clear it upstream.
            person['face'] = state.get('face_observation')


def stamp_seconds(stamp):
    if not isinstance(stamp, dict):
        raise ValueError('invalid stamp')
    sec, nano = stamp.get('sec'), stamp.get('nanosec')
    if type(sec) is not int or type(nano) is not int or sec < 0 or not 0 <= nano < 1000000000:
        raise ValueError('invalid stamp')
    return sec + nano/1e9


def eyes_target_message(frame, selection, now, stream_age, timeout=.8):
    """Only the usable selected person is eligible; never choose a bystander."""
    out = dict(valid=False, position_valid=False, reason='no_selection',
               target_type='person' if selection.mode != 'stopped' else None,
               track_id=selection.selected_id, name=selection.name or None,
               source='face', frame_id=None, stamp=None, age_s=None,
               pixel=None, normalized=None, xyz=None, distance_m=None, depth_m=None)
    if selection.mode == 'stopped':
        return out
    out['reason'] = 'stale_stream'
    if stream_age > timeout:
        return out
    out['reason'] = 'waiting_identity_or_target'
    if selection.usable_id < 0:
        return out
    matches = [p for p in persons(frame) if p['track_id'] == selection.usable_id]
    if len(matches) != 1:
        return out
    person = matches[0]
    out['name'] = selection.name or (person.get('name') if person.get('identified') else None)
    face = person.get('face')
    out['reason'] = 'face_not_visible'
    if not isinstance(face, dict):
        return out
    try:
        out['reason'] = 'stale_face'
        age = now - stamp_seconds(face.get('stamp'))
        image_age = now - stamp_seconds(frame.get('stamp'))
        if not -.1 <= age <= timeout or not -.1 <= image_age <= timeout:
            return out
        out['reason'] = 'invalid_face_geometry'
        width, height = face['width'], face['height']
        u, v = face['pixel']['x'], face['pixel']['y']
        if (not all(type(n) in (int, float) and math.isfinite(n) for n in (width, height, u, v))
                or not 0 <= u < width or not 0 <= v < height
                or not face.get('frame_id') or face['frame_id'] != frame.get('frame_id')):
            return out
        out.update(valid=True, reason='tracking', frame_id=face['frame_id'],
                   stamp=face['stamp'], age_s=max(0., age),
                   pixel=dict(x=u, y=v), normalized=dict(x=2*u/width-1, y=2*v/height-1))
        z = face.get('depth_m')
        if type(z) in (float, int) and math.isfinite(z) and z > 0:
            out['depth_m'] = z
        xyz = face.get('xyz')
        if (isinstance(xyz, dict) and all(type(xyz.get(k)) in (float, int)
                and math.isfinite(xyz[k]) for k in ('x', 'y', 'z')) and xyz['z'] > 0):
            out.update(position_valid=True, xyz={k: xyz[k] for k in ('x', 'y', 'z')},
                       distance_m=math.sqrt(sum(xyz[k]**2 for k in ('x', 'y', 'z'))))
    except (ValueError, KeyError, TypeError):
        pass
    return out
