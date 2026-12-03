"""Object transfer remains explicitly gated and follows terminal ROS results."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor


class FakeNavigation:
    def __init__(self):
        self.callback = None
        self.busy = False
        self.cancel_calls = 0

    def send_request(self, location, on_finished=None):
        self.callback = on_finished
        self.busy = True
        return True

    def finish(self, success):
        self.busy = False
        self.callback(success)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return True


class FakeManipulation:
    def __init__(self):
        self.accepts = True
        self.busy = False
        self.requests = []
        self.on_feedback = None
        self.on_finished = None
        self.cancel_calls = 0

    def send_pick_and_place_many_request(self, **kwargs):
        if not self.accepts:
            return False
        self.requests.append(kwargs)
        self.on_feedback = kwargs['on_feedback']
        self.on_finished = kwargs['on_finished']
        self.busy = True
        return True

    def feedback(self, index, name, phase="pick"):
        self.on_feedback(SimpleNamespace(index=index, object_name=name, phase=phase))

    def finish(self, outcome="succeeded", delivered=2, names=None,
               holding="", error_code="", success=True):
        self.busy = False
        if names is None:
            names = ["bottle"] * delivered
        self.on_finished(outcome, SimpleNamespace(
            delivered=delivered, delivered_names=names, delivered_ids=[10] * delivered,
            holding=holding, success=success, error_code=error_code))

    def cancel_current(self):
        self.cancel_calls += 1
        return self.busy

    def is_active(self):
        return self.busy


def overview(names=("Water", "Coke"), classes=("bottle", "bottle"), ids=("v1", "v2")):
    return SimpleNamespace(kind="object", annotated=True,
        evidence_id="frame1", label="Object Recognition: objects",
        names=list(names), classes=list(classes), ids=list(ids))


class TestObjectTransfer(unittest.TestCase):
    def setUp(self):
        self.now = 500.0
        self.navigation = FakeNavigation()
        self.manip = FakeManipulation()
        self.speech = Mock()
        self.finished = Mock()

    def executor(self, enabled=True, classes=("bottle",), **kwargs):
        exe = ObjectManipulationExecutor(
            self.navigation, self.speech, self.finished,
            manipulation=self.manip, auto_transfer=enabled,
            allowed_classes=classes, clock=lambda: self.now, **kwargs)
        self.assertTrue(exe.start("collection", "shelf"))
        self.navigation.finish(True)
        return exe

    def prepared(self, **kwargs):
        exe = self.executor(**kwargs)
        self.assertTrue(exe.evidence_received(overview()))
        return exe

    def test_disabled_does_not_move_arm(self):
        exe = self.prepared(enabled=False)
        self.assertEqual(exe.procedure.state, "ready_to_transfer")
        self.assertEqual(self.manip.requests, [])

    def test_goal_selects_classes_not_camera_ids(self):
        exe = self.prepared()
        goal = self.manip.requests[0]
        self.assertEqual(goal['object_names'], ['bottle'])
        self.assertEqual(goal['object_counts'], [2])
        self.assertEqual(goal['count'], 2)
        self.assertEqual(goal['target'], 'shelf')
        self.assertGreater(goal['time_limit'], 0)
        self.assertEqual(exe.procedure.state, 'transferring')
        self.finished.assert_not_called()

    def test_no_second_goal_on_retransmission(self):
        exe = self.prepared()
        self.assertFalse(exe.evidence_received(overview()))
        self.assertEqual(len(self.manip.requests), 1)

    def test_pending_goal_not_considered_success(self):
        exe = self.prepared()
        self.manip.feedback(1, 'bottle')
        self.finished.assert_not_called()
        self.assertEqual(exe.procedure.state, 'transferring')

    def test_announces_once_per_item(self):
        exe = self.prepared()
        self.speech.reset_mock()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(1, 'bottle', phase='place')
        self.assertEqual(self.speech.call_count, 1)
        self.assertEqual(exe.procedure.announced_items, {1: 'bottle'})

    def test_unsupported_feedback_does_not_announce(self):
        exe = self.prepared()
        self.speech.reset_mock()
        self.manip.feedback(1, 'keyboard')
        self.speech.assert_not_called()
        self.assertEqual(exe.procedure.announced_items, {})

    def test_two_deliveries_are_partial_even_with_success_result_and_speech(self):
        exe = self.prepared()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(2, 'bottle')
        self.manip.finish()
        self.finished.assert_called_once_with('partial')
        self.assertEqual(exe.procedure.delivered, 2)
        self.assertEqual(exe.procedure.delivered_ids, [0, 0])
        self.assertEqual(exe.procedure.unverified_deliveries, 2)

    def test_partial_result_is_not_success(self):
        exe = self.prepared()
        self.manip.feedback(1, 'bottle')
        self.manip.finish(outcome='failed', delivered=1, names=['bottle'],
                          success=False, error_code='incomplete')
        self.finished.assert_called_once_with('partial')
        self.assertEqual(exe.procedure.delivered, 1)

    def test_failure_flag_never_claims_full_success_even_when_count_matches(self):
        self.prepared()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(2, 'bottle')
        self.manip.finish(outcome='failed', delivered=2,
                          success=False, error_code='')
        self.finished.assert_called_once_with('partial')

    def test_no_pick_announcements_cannot_claim_completion(self):
        self.prepared()
        self.manip.finish()
        self.finished.assert_called_once_with('failed')

    def test_goal_rejection_does_not_leave_procedure_selected(self):
        self.manip.accepts = False
        exe = self.prepared()
        self.finished.assert_called_once_with('failed')
        self.assertFalse(exe.active)

    def test_unconfigured_class_mapping_blocks_motion(self):
        exe = self.prepared(classes=())
        self.assertFalse(exe.active)
        self.assertEqual(self.manip.requests, [])
        self.finished.assert_called_once_with('failed')

    def test_unknown_class_blocks_motion(self):
        exe = self.prepared(classes=('orange',))
        self.assertFalse(exe.active)
        self.assertEqual(self.manip.requests, [])
        self.finished.assert_called_once_with('failed')

    def test_mixed_allowed_classes_selects_only_matching_objects(self):
        exe = self.executor(classes=('bottle',))
        self.assertTrue(exe.evidence_received(overview(
            names=('Coke', 'Apple'), classes=('bottle', 'fruit'), ids=('a', 'b'))))
        self.assertEqual(self.manip.requests[0]['count'], 1)
        self.manip.feedback(1, 'bottle')
        self.manip.finish(delivered=1, names=['bottle'])
        self.finished.assert_called_once_with('partial')

    def test_class_limits_to_five_distinct_objects(self):
        exe = self.executor()
        self.assertTrue(exe.evidence_received(overview(
            names=tuple('Coke'+str(i) for i in range(10)),
            classes=('bottle',)*10, ids=tuple('obj'+str(i) for i in range(10)))))
        self.assertEqual(self.manip.requests[0]['count'], 5)
        self.assertEqual(self.manip.requests[0]['object_counts'], [5])
        self.assertEqual(exe.procedure.expected_deliveries, 5)

    def test_known_but_unselected_class_is_not_delivered(self):
        exe = self.executor(classes=('bottle',))
        self.assertTrue(exe.evidence_received(overview(
            names=('Coke', 'Apple'), classes=('bottle', 'fruit'), ids=('v1','v2'))))
        self.manip.feedback(1, 'fruit')
        self.manip.finish(delivered=1, names=['fruit'])
        self.finished.assert_called_once_with('failed')
        self.assertEqual(exe.procedure.delivered, 0)

    def test_unselected_class_feedback_is_not_announced(self):
        exe = self.executor(classes=('bottle',))
        self.assertTrue(exe.evidence_received(overview(
            names=('Coke', 'Apple'), classes=('bottle','fruit'), ids=('v1','v2'))))
        self.speech.reset_mock()
        self.manip.feedback(1, 'fruit')
        self.speech.assert_not_called()
        self.assertEqual(exe.procedure.announced_items, {})

    def test_cancel_waits_for_final_result(self):
        exe = self.prepared()
        self.assertTrue(exe.request_cancel())
        self.assertTrue(exe.active)
        self.assertEqual(exe.procedure.state, 'cancelling')
        self.finished.assert_not_called()
        self.manip.finish(outcome='cancelled', delivered=0, names=[],
                          success=False, error_code='canceled')
        self.finished.assert_called_once_with('cancelled')

    def test_timeout_requests_cancel_while_action_active(self):
        exe = self.prepared()
        self.now += 301
        exe.update()
        self.assertEqual(self.manip.cancel_calls, 1)
        self.finished.assert_not_called()
        exe.update()
        self.assertEqual(self.manip.cancel_calls, 1)
        self.manip.finish(outcome='cancelled', delivered=0, names=[],
                          success=False, error_code='canceled')
        self.finished.assert_called_once_with('failed')

    def test_holding_remaining_never_completes(self):
        exe = self.prepared()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(2, 'bottle')
        self.manip.finish(holding='bottle')
        self.finished.assert_called_once_with('failed')

    def test_error_result_cannot_claim_success(self):
        exe = self.prepared()
        self.manip.finish(outcome='error', delivered=0, names=[], success=False)
        self.finished.assert_called_once_with('failed')

    def test_wrong_delivered_class_cannot_claim_success(self):
        exe = self.prepared()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(2, 'bottle')
        self.manip.finish(delivered=2, names=['bottle','orange'])
        self.finished.assert_called_once_with('failed')

    def test_restart_resets_state(self):
        exe = self.prepared()
        self.manip.feedback(1, 'bottle')
        self.manip.feedback(2, 'bottle')
        self.manip.finish()
        self.assertTrue(exe.start('collection', 'shelf'))
        self.assertEqual(exe.procedure.announced_items, {})
