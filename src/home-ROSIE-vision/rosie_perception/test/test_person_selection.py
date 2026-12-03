import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from person import PersonSelection, nearest_id


def frame(*people):
    return {'width': 640, 'persons': [
        {'track_id': tid, 'center': {'x': x}, 'distance_m': x / 100} for tid, x in people]}


class SelectionTests(unittest.TestCase):
    def test_nearest_uses_depth_not_horizontal_center(self):
        self.assertEqual(nearest_id(frame((8, 100), (7, 310))), 8)

    def test_auto_lock_survives_loss_and_other_people(self):
        s = PersonSelection()
        s.select(-1, frame((7, 310)))
        s.observe(frame())
        s.observe(frame((98, 320)))
        self.assertEqual(s.selected_id, 7)

    def test_explicit_zero_and_unseen_id(self):
        s = PersonSelection()
        s.select(0)
        s.observe(frame((7, 320)))
        self.assertEqual(s.selected_id, 0)
        s.select(98)
        self.assertEqual(s.selected_id, 98)

    def test_wait_and_stop_cancel_pending_selection(self):
        s = PersonSelection()
        s.select(-1, frame())
        self.assertTrue(s.waiting)
        s.stop()
        s.observe(frame((7, 320)))
        self.assertEqual(s.selected_id, -1)
        self.assertFalse(s.waiting)
        s.select(-1)
        s.observe(frame((8, 320)))
        self.assertEqual(s.selected_id, 8)

    def test_new_request_replaces_and_invalid_preserves(self):
        s = PersonSelection()
        s.select(7)
        with self.assertRaises(ValueError):
            s.select(-2)
        self.assertEqual(s.selected_id, 7)
        s.select(-1, frame((9, 320)))
        self.assertEqual(s.selected_id, 9)
        s.stop()
        self.assertEqual(s.selected_id, -1)

    def test_invalid_payloads_and_deterministic_tie(self):
        for payload in (None, [], {}, {'width': 640, 'persons': [None, {}]},
                        frame((None, 320), (True, 320), (7, float('nan')))):
            self.assertIsNone(nearest_id(payload))
        self.assertEqual(nearest_id(frame((9, 300), (7, 300))), 7)


class NamedSelectionTests(unittest.TestCase):
    def named(self, tid, name='Ricardo', identified=True):
        return {'track_id': tid, 'name': name, 'identified': identified, 'distance_m': 1.0}

    def test_name_reacquires_new_id_and_never_follows_old_reused_id(self):
        s = PersonSelection()
        s.select(name=' Ricardo ', frame={'persons': [self.named(1)]})
        self.assertEqual(s.usable_id, 1)
        s.observe({'persons': []})
        self.assertEqual(s.selected_id, 1)
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(1, 'Ana'), self.named(98, identified=False)]})
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(1, 'Ana'), self.named(98, 'ricardo')]})
        self.assertEqual(s.selected_id, 98)
        self.assertEqual(s.usable_id, 98)

    def test_face_loss_keeps_visible_id_but_track_loss_requires_name(self):
        s = PersonSelection()
        s.select(name='Ricardo', frame={'persons': [self.named(1)]})
        for _ in range(20):
            s.observe({'persons': [self.named(1, name=None, identified=False)]})
            self.assertEqual(s.usable_id, 1)
            self.assertEqual(s.selection_source, 'track')
        s.observe({'persons': []})
        s.observe({'persons': [self.named(1, name=None, identified=False)]})
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(98)]})
        self.assertEqual(s.usable_id, 98)

    def test_confirmed_other_person_invalidates_continuity(self):
        s = PersonSelection()
        s.select(name='Ricardo', frame={'persons': [self.named(1)]})
        s.observe({'persons': [self.named(1, name='Ana')]})
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(1, name=None, identified=False)]})
        self.assertEqual(s.usable_id, -1)

    def test_ambiguous_and_candidate_names_do_not_select(self):
        s = PersonSelection()
        s.select(name='Ricardo')
        s.observe({'persons': [self.named(7, identified=False)]})
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(7), self.named(98)]})
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(98)]})
        self.assertEqual(s.usable_id, 98)

    def test_name_precedence_stop_and_explicit_id_do_not_reacquire(self):
        s = PersonSelection()
        s.select(7, {'persons': [self.named(98)]}, name='Ricardo')
        self.assertEqual(s.selected_id, 98)
        s.stop()
        s.observe({'persons': [self.named(55)]})
        self.assertEqual(s.selected_id, -1)
        s.select(7)
        s.observe({'persons': [self.named(98)]})
        self.assertEqual(s.selected_id, 7)

    def test_nearest_requires_depth_and_locks_initial_choice(self):
        s = PersonSelection()
        s.select(frame={'persons': [{'track_id': 7, 'distance_m': None}]})
        self.assertTrue(s.waiting)
        s.observe({'persons': [{'track_id': 7, 'distance_m': 2.0}, self.named(98)]})
        self.assertEqual(s.selected_id, 98)
        s.observe({'persons': [{'track_id': 7, 'distance_m': .5}, self.named(98)]})
        self.assertEqual(s.selected_id, 98)

    def test_uncertain_track_cannot_keep_following_or_reacquire_by_old_name(self):
        s = PersonSelection()
        s.select(name='Ricardo', frame={'persons': [self.named(7)]})
        for identified in (False, True):
            person = self.named(7, identified=identified)
            person['identity_state'] = 'uncertain'
            s.observe({'persons': [person]})
            self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(7, name=None, identified=False)]})
        self.assertEqual(s.usable_id, -1)
        s.observe({'persons': [self.named(7, name='Ana'), self.named(98)]})
        self.assertEqual(s.usable_id, 98)

    def test_id_and_nearest_pause_on_uncertainty_until_same_identity_returns(self):
        for request in (7, -1):
            with self.subTest(request=request):
                s = PersonSelection()
                s.select(request, {'persons': [self.named(7)]})
                person = self.named(7, name=None, identified=False)
                person['identity_state'] = 'uncertain'
                s.observe({'persons': [person]})
                self.assertEqual(s.usable_id, -1)
                s.observe({'persons': [self.named(7, name='Ana'), self.named(98)]})
                self.assertEqual(s.usable_id, -1)
                self.assertEqual(s.selected_id, 7)
                s.observe({'persons': [self.named(7)]})
                self.assertEqual(s.usable_id, 7)

    def test_anonymous_track_requires_new_request_after_ambiguity_or_loss(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                s = PersonSelection()
                person = self.named(7, name=None, identified=False)
                person['tracking_state'] = 'stable'
                s.select(7, {'persons': [person]})
                self.assertEqual(s.usable_id, 7)
                ambiguous = dict(person, identity_state='uncertain', tracking_state='uncertain')
                s.observe({'persons': [] if missing else [ambiguous]})
                self.assertEqual(s.usable_id, -1)
                recovered = dict(person, identity_state='uncertain')
                s.observe({'persons': [recovered]})
                self.assertEqual(s.usable_id, -1)
                s.select(7, {'persons': [recovered]})
                self.assertEqual(s.usable_id, 7)


if __name__ == '__main__':
    unittest.main()
