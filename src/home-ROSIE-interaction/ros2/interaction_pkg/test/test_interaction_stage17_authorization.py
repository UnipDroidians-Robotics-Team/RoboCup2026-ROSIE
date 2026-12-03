"""Stage 17: controlled Object transfer authorization, with no physical goals."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor


class Navigation:
    def __init__(self):
        self.finished = None
        self.busy = False

    def send_request(self, location, on_finished):
        self.busy = True
        self.finished = on_finished
        return True

    def is_active(self):
        return self.busy

    def arrive(self):
        self.busy = False
        self.finished(True)


class Manipulation:
    def __init__(self):
        self.requests = []
        self.busy = False

    def is_active(self):
        return self.busy

    def send_pick_and_place_many_request(self, **kwargs):
        self.requests.append(kwargs)
        self.busy = True
        return True


def evidence():
    return SimpleNamespace(
        kind='object', annotated=True, evidence_id='real_frame',
        label='Object Recognition: objects', names=['Water', 'Juice'],
        classes=['bottle', 'bottle'], ids=['vision_01', 'vision_02'])


class TestStage17ObjectAuthorization(unittest.TestCase):
    def setUp(self):
        self.navigation = Navigation()
        self.manipulation = Manipulation()
        self.speech = Mock()
        self.finished = Mock()

    def make_executor(self, allowed=('bottle',), auto=False):
        return ObjectManipulationExecutor(
            self.navigation, self.speech, self.finished,
            manipulation=self.manipulation, allowed_classes=allowed,
            auto_transfer=auto, clock=lambda: 100.0)

    def test_never_authorizes_before_annotated_scan(self):
        executor = self.make_executor()
        self.assertFalse(executor.authorize_transfer())
        self.assertTrue(executor.start('collection', 'table'))
        self.assertFalse(executor.authorize_transfer())
        self.navigation.arrive()
        self.assertFalse(executor.authorize_transfer())
        self.assertEqual(self.manipulation.requests, [])

    def test_authorizes_only_after_valid_evidence(self):
        executor = self.make_executor()
        executor.start('collection', 'table')
        self.navigation.arrive()
        self.assertFalse(executor.evidence_received(SimpleNamespace(
            kind='object', annotated=False)))
        self.assertFalse(executor.authorize_transfer())
        self.assertTrue(executor.evidence_received(evidence()))
        self.assertEqual(executor.procedure.state, 'ready_to_transfer')
        self.assertEqual(self.manipulation.requests, [])
        self.assertTrue(executor.authorize_transfer())
        self.assertEqual(executor.procedure.state, 'transferring')
        self.assertEqual(len(self.manipulation.requests), 1)
        self.assertEqual(self.manipulation.requests[0]['object_names'], ['bottle'])
        self.assertEqual(self.manipulation.requests[0]['object_counts'], [2])

    def test_duplicate_authorization_does_not_send_second_goal(self):
        executor = self.make_executor()
        executor.start('collection', 'table')
        self.navigation.arrive()
        executor.evidence_received(evidence())
        self.assertTrue(executor.authorize_transfer())
        self.assertFalse(executor.authorize_transfer())
        self.assertEqual(len(self.manipulation.requests), 1)

    def test_missing_whitelist_does_not_move_or_fail_trial(self):
        executor = self.make_executor(allowed=())
        executor.start('collection', 'table')
        self.navigation.arrive()
        executor.evidence_received(evidence())
        self.assertFalse(executor.authorize_transfer())
        self.assertEqual(executor.procedure.state, 'ready_to_transfer')
        self.assertEqual(self.manipulation.requests, [])
        self.finished.assert_not_called()

    def test_automatic_mode_cannot_be_reauthorized(self):
        executor = self.make_executor(auto=True)
        executor.start('collection', 'table')
        self.navigation.arrive()
        executor.evidence_received(evidence())
        self.assertEqual(len(self.manipulation.requests), 1)
        self.assertFalse(executor.authorize_transfer())

    def test_pending_manipulation_and_cancel_do_not_authorize(self):
        executor = self.make_executor()
        executor.start('collection', 'table')
        self.navigation.arrive()
        executor.evidence_received(evidence())
        self.manipulation.busy = True
        self.assertFalse(executor.authorize_transfer())
        self.manipulation.busy = False
        executor.cancel_requested = True
        self.assertFalse(executor.authorize_transfer())
        self.assertEqual(self.manipulation.requests, [])


if __name__ == '__main__':
    unittest.main()
