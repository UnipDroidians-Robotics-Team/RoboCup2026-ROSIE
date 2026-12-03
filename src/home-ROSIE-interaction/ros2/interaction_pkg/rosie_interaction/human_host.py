"""Observations for the three-person HRI setup, using Vision's published fields."""
import math

from .vision_persons import name_key


def unknown_track(person):
    track = person.get('track_id')
    if (person.get('identified') is False and type(track) is int and track > 0
            and not any(person.get(k) for k in ('person_id', 'name', 'candidate_name'))
            and person.get('identity_state') not in ('uncertain', 'temporarily_without_face')):
        return track
    return None


def host_observation(people, spots, guests, now, expected=None):
    stamp = people.image_stamp
    if stamp is None or not 0 <= now - stamp <= 1 or not people.is_recent():
        return None
    seats = spots.snapshot(now)
    names = {name_key(g['name']) for g in guests}
    if not seats or len(names) != 2:
        return None
    occupied = {item['name'] for item in seats.values() if item['state'] == 'occupied'}
    if not names <= occupied:
        return None
    candidates = [p for p in people.persons if not p.get('identified')]
    if len(candidates) != 1 or unknown_track(candidates[0]) is None:
        return None
    track = candidates[0]['track_id']
    if expected:
        if (track == expected['track_id'] and seats[expected['seat']]['state'] == 'free'
                and standing(candidates[0])):
            return expected
    else:
        for seat, item in seats.items():
            if item['state'] == 'occupied' and not item['name']:
                return {'seat': seat, 'track_id': track}
    return None


def pose_points(person):
    pose = person.get('pose')
    if person.get('pose_status') != 'matched' or not isinstance(pose, dict):
        return {}
    points = {}
    for p in pose.get('keypoints') or []:
        if not isinstance(p, dict) or p.get('valid') is not True:
            continue
        y, score = p.get('y'), p.get('confidence')
        if (type(p.get('id')) is int and type(y) in (int, float) and math.isfinite(y)
                and type(score) in (int, float) and 0.6 <= score <= 1):
            x = p.get('x')
            if type(x) in (int, float) and math.isfinite(x):
                points[p['id']] = (x, y)
    return points


def standing(person):
    points = pose_points(person)
    # Require an extended downward thigh and shin on the same visible leg.
    for hip, knee, ankle in ((11, 13, 15), (12, 14, 16)):
        if all(i in points for i in (hip, knee, ankle)):
            if all(points[b][1] - points[a][1] > abs(points[b][0] - points[a][0])
                   for a, b in ((hip, knee), (knee, ankle))):
                return True
    return False


def raised_hand(person):
    """True/False for visible wrists, None when a gesture cannot be judged."""
    points = pose_points(person)
    box = person.get('bbox')
    if not isinstance(box, dict):
        return None
    top, bottom = box.get('y1'), box.get('y2')
    if not all(type(v) in (int, float) and math.isfinite(v) for v in (top, bottom)) or bottom <= top:
        return None
    arms = [points[shoulder][1] - points[wrist][1] > .05 * (bottom - top)
            for shoulder, wrist in ((5, 9), (6, 10)) if shoulder in points and wrist in points]
    if any(arms):
        return True
    return False if len(arms) == 2 else None
