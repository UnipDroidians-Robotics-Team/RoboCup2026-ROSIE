import sys
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, Future
from types import SimpleNamespace
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from identity import RegistrationMixin, IdentityMixin, RegistryMixin

class Harness(RegistrationMixin, IdentityMixin, RegistryMixin):
    def __init__(self):
        self.frame_no = 0
        self.track_grace_frames = 15
        self.track_grace_seconds = 1.0
        self.tracks = {}
        self.people = {}
        self.registration = self.pending_save = None
        self.face = SimpleNamespace(enabled=True, ensure=lambda: True, model_name='test')
        self.face_threshold = .5
        self.registration_samples = 4
        self.events = []
        self.registration_action = SimpleNamespace(busy=False, on_event=self.events.append)
    def get_logger(self):
        return SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
    def frame(self, distance):
        self.frame_no += 1
        self.latest_persons = [dict(track_id=7, bbox_tuple=(0,0,100,200), distance_m=distance, confidence=.9)]
        self._update_continuity(self.latest_persons)

class RegistrationTests(unittest.TestCase):
    def test_new_person_recovers_after_depth_jump_and_is_persisted(self):
        n = Harness()
        n.frame(1.)
        n.frame(3.)
        self.assertFalse(n._start_registration('Ana')[0])
        # The depth change is confirmed after 3 consistent samples (frame 4),
        # then enrollment needs 3 stable frames on the new trajectory.
        for _ in range(5): n.frame(3.)
        self.assertTrue(n.tracks[7]['uncertain'])
        self.assertTrue(n._start_registration('Ana')[0])
        # Enrollment recovery must not restore an old identity automatically.
        self.assertTrue(n.tracks[7]['uncertain'])
        with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor(1) as worker:
            n.people_dir = Path(directory)
            n.disk_worker = worker
            for _ in range(4): n._collect_registration_face(np.array([1.,0.]))
            n.pending_save[0].result(timeout=2)
            n._poll_registration_save()
            self.assertTrue((Path(directory)/'Ana'/'embeddings.npz').exists())
            n._load_people()
            self.assertEqual(n.people[1]['name'], 'Ana')
            self.assertEqual(n.events[-1]['stage'], 'saved')

    def test_active_registration_cancels_on_ambiguity_and_reports(self):
        n = Harness(); n.frame(1.)
        self.assertTrue(n._start_registration('Ana')[0])
        n.frame(3.)
        self.assertIsNone(n.registration)
        self.assertFalse(n.events[-1]['success'])

    def test_disk_error_reported_without_registering_person(self):
        n = Harness(); f = Future(); f.set_exception(OSError('disk failure'))
        n.pending_save = (f, {'id':1, 'name':'Ana'}, 7, 0)
        n._poll_registration_save()
        self.assertFalse(n.events[-1]['success'])
        self.assertIn('disk failure', n.events[-1]['message'])
        self.assertEqual(n.people, {})
