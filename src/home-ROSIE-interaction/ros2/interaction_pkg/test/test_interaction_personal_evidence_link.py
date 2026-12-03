"""Bind persisted, annotated Vision images to Personal Recognition states."""
from rule_flow_fakes import ConfirmedAction

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.vision_persons import VisionPersons


class FakeVision:
    def __init__(self):
        self.pending_count = None

    def send_count_people_request(self, on_finished=None):
        self.pending_count = on_finished
        return True

    def is_active(self):
        return False

    def cancel_current(self):
        return False

    def count(self, n, success=True):
        callback = self.pending_count
        self.pending_count = None
        callback(success, n)


def evidence(evidence_id="personal_01", names=("Alice", "", ""),
             classes=("person", "person", "person"), label="Personal Recognition: crowd",
             kind="person", annotated=True, ids=("7", "8", "9")):
    return SimpleNamespace(evidence_id=evidence_id, names=list(names),
                           classes=list(classes), ids=list(ids), label=label,
                           kind=kind, annotated=annotated)


class TestPersonalEvidenceLink(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.vision = FakeVision()
        self.persons = VisionPersons(clock=lambda: self.now)
        self.say = Mock()
        self.done = Mock()
        self.perception = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done, clock=lambda: self.now,
            persons=self.persons, on_perception=self.perception,
            approach=ConfirmedAction())
        self.assertTrue(self.executor.start())
        procedure = self.executor.procedure
        procedure.operator_name = "Alice"
        self.assertTrue(procedure.registration_finished(True, 7))
        self.assertTrue(procedure.registration_announcement_finished())
        self.now += 60
        self.executor.update()
        self.assertTrue(self.executor.turn_started())

    def identify(self):
        self.executor.speech_finished(self.executor.pending_announcement)
        self.persons.receive(json.dumps({"persons": [
            {"identified": True, "person_id": 7, "name": "Alice", "track_id": 11},
            {"identified": False, "track_id": 12},
            {"identified": False, "track_id": 13},
        ]}))
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, "announcing_recognition")

    def counting(self):
        self.assertTrue(self.executor.turn_finished(True))
        self.executor.speech_finished(self.executor.pending_announcement)
        self.assertEqual(self.executor.procedure.state, "counting")

    def waiting_evidence(self, count=3):
        self.counting()
        self.vision.count(count)
        self.identify()
        self.assertTrue(self.executor.speech_finished(self.executor.recognition_announcement))
        self.assertEqual(self.executor.procedure.state, "awaiting_evidence")

    def test_before_turn_finishes_evidence_not_accepted(self):
        self.assertFalse(self.executor.evidence_received(evidence()))
        self.assertFalse(self.executor.procedure.person_evidence)
        self.assertFalse(self.executor.procedure.crowd_evidence)

    def test_after_turn_crowd_evidence_can_be_buffered(self):
        self.executor.turn_finished(True)
        self.assertTrue(self.executor.evidence_received(evidence()))

    def test_valid_combined_photo_finishes_procedure(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.evidence_received(evidence()))
        self.assertTrue(self.executor.procedure.person_evidence)
        self.assertTrue(self.executor.procedure.crowd_evidence)
        self.done.assert_called_once_with("completed")
        self.assertFalse(self.executor.active)

    def test_separate_photos_can_finish(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.evidence_received(evidence(
            "personal_operator", names=("Alice",), classes=("person",), ids=("7",),
            label="Personal Recognition: operator")))
        self.assertTrue(self.executor.procedure.person_evidence)
        self.assertFalse(self.executor.procedure.crowd_evidence)
        self.done.assert_not_called()
        self.assertTrue(self.executor.evidence_received(evidence(
            "personal_crowd", names=("", "", ""),
            label="Personal Recognition: crowd")))
        self.done.assert_called_once_with("completed")

    def test_wrong_operator_name_not_count_as_operator_evidence(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.evidence_received(evidence(names=("Bob", "", ""))))
        self.assertTrue(self.executor.procedure.crowd_evidence)
        self.assertFalse(self.executor.procedure.person_evidence)
        self.done.assert_not_called()

    def test_missing_crowd_person_blocks_completion(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.evidence_received(evidence(names=("Alice", ""),
                                                                 classes=("person", "person"), ids=("7", "8"))))
        self.assertTrue(self.executor.procedure.person_evidence)
        self.assertFalse(self.executor.procedure.crowd_evidence)

    def test_person_class_required_for_all_crowd_members(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.evidence_received(evidence(
            classes=("person", "person", "bottle"))))
        self.assertFalse(self.executor.procedure.crowd_evidence)

    def test_person_class_required_for_operator(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.evidence_received(evidence(
            names=("Alice", "", ""), classes=("object", "person", "person"))))
        self.assertFalse(self.executor.procedure.person_evidence)

    def test_missing_personal_recognition_label_not_counted(self):
        self.waiting_evidence()
        self.assertFalse(self.executor.evidence_received(evidence(label="Kitchen camera")))
        self.done.assert_not_called()

    def test_unannotated_photo_not_counted(self):
        self.waiting_evidence()
        self.assertFalse(self.executor.evidence_received(evidence(annotated=False)))
        self.done.assert_not_called()

    def test_object_image_not_counted(self):
        self.waiting_evidence()
        self.assertFalse(self.executor.evidence_received(evidence(kind="object")))
        self.done.assert_not_called()

    def test_idempotent_receipt(self):
        self.waiting_evidence()
        record = evidence("same_img", names=("Alice",), classes=("person",), ids=("7",))
        self.assertTrue(self.executor.evidence_received(record))
        self.assertFalse(self.executor.evidence_received(record))
        self.done.assert_not_called()

    def test_prior_evidence_is_buffered_until_count_confirmation(self):
        self.counting()
        self.assertTrue(self.executor.evidence_received(evidence()))
        self.assertTrue(self.executor.procedure.person_evidence)
        self.assertFalse(self.executor.procedure.crowd_evidence)
        self.vision.count(3)
        self.identify()
        self.done.assert_not_called()
        self.assertTrue(self.executor.speech_finished(self.executor.recognition_announcement))
        self.done.assert_called_once_with("completed")

    def test_count_zero_cannot_generate_valid_crowd_evidence(self):
        self.waiting_evidence(count=0)
        self.assertTrue(self.executor.evidence_received(evidence()))
        self.assertFalse(self.executor.procedure.crowd_evidence)
        self.done.assert_not_called()

    def test_invalid_metadata_lengths_blocked(self):
        self.waiting_evidence()
        self.assertFalse(self.executor.evidence_received(evidence(ids=("7",))))
        self.done.assert_not_called()

    def test_completed_procedure_ignores_other_photos(self):
        self.waiting_evidence()
        self.executor.evidence_received(evidence())
        self.assertFalse(self.executor.evidence_received(evidence("new_one")))
        self.done.assert_called_once_with("completed")

    def test_cancelled_procedure_ignores_photos(self):
        self.waiting_evidence()
        self.assertTrue(self.executor.request_cancel())
        self.assertFalse(self.executor.evidence_received(evidence()))
        self.done.assert_called_once_with("cancelled")

    def test_new_run_starts_with_no_old_evidence(self):
        self.waiting_evidence()
        self.executor.evidence_received(evidence())
        self.assertTrue(self.executor.start())
        self.assertEqual(self.executor.pending_evidence, {})
        self.assertFalse(self.executor.procedure.person_evidence)


if __name__ == '__main__':
    unittest.main()
