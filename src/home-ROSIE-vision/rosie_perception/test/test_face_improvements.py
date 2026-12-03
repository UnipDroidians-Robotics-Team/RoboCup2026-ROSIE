"""Recognition latency, crowd enrollment and turning regressions."""
import sys
import time
import unittest
from types import SimpleNamespace, ModuleType
from unittest.mock import patch
from concurrent.futures import Future
import numpy as np

from test_perception import harness, Logger
from test_registration import Harness
from test_crossing_identity import person
from identity import LazyFaceEmbedder


def start_registration(node, name, track_id):
    """Same contract the removed RegisterPerson service had: start only, no persisted ID yet."""
    success, message = node._start_registration(name, int(track_id))
    return SimpleNamespace(success=success, message=message, person_id=-1)


class RegisterPersonTests(unittest.TestCase):
    def crowd(self):
        n = Harness()
        n.frame_no = 1
        n.latest_persons = [person(3, 0), person(7, 120), person(9, 240)]
        for p, depth in zip(n.latest_persons, (3., 1., 2.)):
            p['distance_m'] = depth
        n._update_continuity(n.latest_persons)
        return n

    def test_service_name_only_starts_first_profile_on_nearest_person(self):
        n = self.crowd()
        result = start_registration(n, ' Ricardo ', 0)
        self.assertTrue(result.success)
        self.assertEqual(result.person_id, -1)  # Accepted, not yet persisted.
        self.assertEqual(n.registration['track_id'], 7)
        self.assertEqual(n.registration['name'], 'Ricardo')
        self.assertEqual(n.registration['face'], [])
        self.assertEqual(n.events[-1]['stage'], 'collecting')
        # Someone else coming closer must never change the enrollment target.
        n.latest_persons[0]['distance_m'] = .5
        self.assertEqual(n._nearest_person_track(), 3)
        self.assertEqual(n.registration['track_id'], 7)

    def test_service_allows_explicit_id_and_spaces_in_name(self):
        n = self.crowd()
        result = start_registration(n, 'Ricardo Silva', 9)
        self.assertTrue(result.success)
        self.assertEqual(n.registration['track_id'], 9)
        self.assertEqual(n.registration['name'], 'Ricardo Silva')
        self.assertEqual(n.events[-1]['track_id'], 9)

    def test_service_negative_id_selects_nearest(self):
        n = self.crowd()
        result = start_registration(n, 'Ricardo', -1)
        self.assertTrue(result.success)
        self.assertEqual(n.registration['track_id'], 7)

    def test_invalid_request_does_not_start_or_replace_registration(self):
        for name, track_id in (('', 0), ('   ', 7), ('Ricardo', 999)):
            with self.subTest(name=name, track_id=track_id):
                n = self.crowd()
                result = start_registration(n, name, track_id)
                self.assertIsNone(n.registration)
                self.assertFalse(result.success)
                self.assertEqual(result.person_id, -1)
        n = self.crowd()
        n._start_registration('Ricardo')
        result = start_registration(n, 'Outra', 3)
        self.assertFalse(result.success)
        self.assertEqual(n.registration['name'], 'Ricardo')

    def test_no_finite_depth_requires_explicit_id(self):
        n = self.crowd()
        for p, depth in zip(n.latest_persons, (None, float('nan'), -1)):
            p['distance_m'] = depth
        self.assertFalse(n._start_registration('Ricardo')[0])
        self.assertTrue(n._start_registration('Ricardo', 9)[0])

    def test_background_box_sampling_foreground_depth_is_not_selected(self):
        n = self.crowd()
        n.latest_persons = [
            dict(track_id=7, distance_m=.84, depth_pixel=dict(x=550,y=400),
                 bbox=dict(x1=243,y1=153,x2=875,y2=714)),
            dict(track_id=3, distance_m=.76, depth_pixel=dict(x=800,y=340),
                 bbox=dict(x1=763,y1=277,x2=865,y2=426)),
        ]
        self.assertEqual(n._nearest_person_track(), 7)

    def test_stale_camera_rejected_and_timeout_works_without_frames(self):
        n = self.crowd()
        n.last_frame_completed = time.monotonic() - 10
        self.assertFalse(n._start_registration('Ricardo')[0])
        n.last_frame_completed = None
        self.assertTrue(n._start_registration('Ricardo')[0])
        n.registration_timeout_seconds = 60
        n.registration['started_time'] -= 61
        n._expire_registration()
        self.assertIsNone(n.registration)
        self.assertEqual(n.events[-1]['stage'], 'cancelled')

    def test_disk_completion_cannot_name_person_after_track_crossed(self):
        n = self.crowd()
        state = n.tracks[7]
        future = Future()
        profile = dict(id=1, name='Ricardo', face=np.array([[1., 0.]]))
        n.pending_save = (future, profile, 7, state['cycle'].generation)
        n._invalidate_trajectory(7, state)
        state['geometry_safe'] = True  # Other person has since moved away.
        future.set_result(None)
        n._poll_registration_save()
        self.assertIn(1, n.people)
        self.assertIsNone(state['locked_pid'])


class FastRecognitionTests(unittest.TestCase):
    def test_fair_budget_one_face_per_frame_and_confirmation_without_starvation(self):
        n = harness()
        calls = []
        def recognize(crop, reserve, **kwargs):
            calls.append(n.frame_no)
            return np.array([1., 0.]) if reserve() else None
        n.face = SimpleNamespace(enabled=True, detect_best=recognize)
        frame = np.zeros((200, 360, 3), np.uint8)
        people = [person(1, 0), person(2, 120), person(3, 240)]
        for f in range(1, 4):
            n.frame_no = f
            n._update_continuity(people)
            n._run_face_reid(frame, people)
        self.assertEqual(calls, [1, 2, 3])
        self.assertTrue(all(n.tracks[i]['cycle'].attempts == 1 for i in (1, 2, 3)))
        n.frame_no = 4
        n._update_continuity(people)
        n._run_face_reid(frame, people)
        self.assertEqual(n.tracks[1]['locked_pid'], 1)

    def test_turning_and_inconclusive_face_keep_confirmed_name(self):
        n = harness()
        n.people[1]['id'] = 1
        n.people[1]['name'] = 'Ricardo'
        n.face_revalidate_frames = 1
        n.recognition_retry_frames = 2
        def unclear(crop, reserve, **kwargs):
            return np.array([0., 1.]) if reserve() else None
        n.face = SimpleNamespace(enabled=True, detect_best=unclear)
        n._update_continuity([person(1, 0)])
        n._lock_identity(1, 1, .9, 'face')
        # Front -> narrow side -> back, repeated through several revalidation cycles.
        boxes = [(0,0,100,200), (22,0,78,200), (30,0,70,200),
                 (20,0,80,200), (0,0,100,200)] * 3
        for f, box in enumerate(boxes, 1):
            n.frame_no = f
            p = dict(track_id=1, bbox_tuple=box, distance_m=2.)
            n._update_continuity([p])
            n._run_face_reid(np.zeros((200, 100, 3), np.uint8), [p])
            n._attach_identity([p])
            self.assertEqual(p['name'], 'Ricardo')

    def test_positive_conflicting_identity_hides_old_name(self):
        n = harness()
        n.people[1]['id'] = 1
        n.people[2] = dict(id=2, name='Bruno', face=np.array([[0., 1.]]))
        n.face_revalidate_frames = 1
        def other(crop, reserve, **kwargs):
            return np.array([0., 1.]) if reserve() else None
        n.face = SimpleNamespace(enabled=True, detect_best=other)
        n._update_continuity([person(1, 0)])
        n._lock_identity(1, 1, .9, 'face')
        for f in (1, 2):
            n.frame_no = f
            people = [person(1, 0)]
            n._update_continuity(people)
            n._run_face_reid(np.zeros((200, 100, 3), np.uint8), people)
            n._attach_identity(people)
            self.assertEqual(people[0]['name'], None if f == 1 else 'Bruno')


class FacialQualityTests(unittest.TestCase):
    def backend(self, boxes):
        backend = LazyFaceEmbedder(Logger(), True, 'buffalo_s')
        landmarks = np.repeat(np.array([[[35,20],[55,20],[45,30],[38,38],[52,38]]]), len(boxes), axis=0)
        def get(image, face):
            face.normed_embedding = np.array([1., 0.])
        backend.app = SimpleNamespace(det_model=SimpleNamespace(detect=lambda *a, **k: (np.array(boxes), landmarks)),
                                      models={'recognition': SimpleNamespace(get=get)})
        return backend

    def test_small_sharp_face_accepted_but_registration_stays_stricter(self):
        image = np.random.default_rng(2).integers(0, 255, (100, 100, 3), dtype=np.uint8)
        common = ModuleType('insightface.app.common')
        common.Face = lambda **kwargs: SimpleNamespace(**kwargs)
        with patch.dict(sys.modules, {'insightface.app.common': common}):
            backend = self.backend([[30,10,58,42,.85]])
            self.assertIsNotNone(backend.detect_best(image))
            self.assertIsNone(backend.detect_best(image, min_size=40))
            self.assertIsNone(backend.detect_best(image, excluded_regions=[(20,0,70,60)]))
            self.assertIsNone(self.backend([[30,10,58,42,.71]]).detect_best(image))
            self.assertIsNone(self.backend([[30,10,58,42,.85]]).detect_best(np.zeros_like(image)))

    def test_two_eligible_faces_never_choose_one_arbitrarily(self):
        backend = self.backend([[25,5,65,45,.9], [35,40,75,80,.9]])
        image = np.random.default_rng(2).integers(0, 255, (120, 100, 3), dtype=np.uint8)
        self.assertIsNone(backend.detect_best(image))
