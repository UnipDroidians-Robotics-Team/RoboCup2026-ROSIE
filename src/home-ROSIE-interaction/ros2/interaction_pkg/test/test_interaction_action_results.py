"""Action and perception results are recorded without ROS 2 or a microphone."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from rosie_interaction.reporting import ReportRecorder
from rosie_interaction.action_reporting import report_action_result, report_service_result


class TestActionResults(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.recorder = ReportRecorder(temp.name, session_id="results_test")
        self.addCleanup(self.recorder.close)

    def test_success_requires_ros_status_and_success_flag(self):
        result = SimpleNamespace(success=True, object_name="bottle", holding="bottle")
        self.assertTrue(self.recorder.record_action_result("PickObject", 4, result))
        description = self.recorder.events("action")[0][2]
        self.assertIn("confirmed_success: True", description)
        self.assertIn("object_name: bottle", description)

    def test_aborted_action_never_claims_success(self):
        result = SimpleNamespace(success=True, error_code="blocked")
        self.assertTrue(self.recorder.record_action_result("PlaceObject", 6, result))
        desc = self.recorder.events("action")[0][2]
        self.assertIn("status: aborted", desc)
        self.assertIn("confirmed_success: False", desc)

    def test_canceled_action_preserves_status(self):
        result = SimpleNamespace(success=False, message="Canceled")
        self.recorder.record_action_result("FollowPerson", 5, result)
        self.assertIn("status: canceled", self.recorder.events("action")[0][2])

    def test_partial_delivery_is_not_fabricated_as_complete(self):
        result = SimpleNamespace(success=False, delivered=3,
                                 delivered_names=["bottle", "cup", "can"],
                                 failed_names=["apple"], holding="")
        self.recorder.record_action_result("PickAndPlaceMany", 6, result)
        desc = self.recorder.events("action")[0][2]
        self.assertIn("delivered: 3", desc)
        self.assertIn("failed_names: apple", desc)
        self.assertIn("confirmed_success: False", desc)

    def test_unknown_action_is_rejected(self):
        self.assertFalse(self.recorder.record_action_result("Unknown", 4, SimpleNamespace(success=True)))
        self.assertEqual(self.recorder.events(), [])

    def test_object_count_zero_is_available(self):
        self.recorder.record_service_result("CountObject", SimpleNamespace(
            success=True, count=0, class_name="bottle"))
        desc = self.recorder.events("perception")[0][2]
        self.assertIn("available: True", desc)
        self.assertIn("count: 0", desc)

    def test_unknown_count_is_unavailable(self):
        self.recorder.record_service_result("CountPeople", SimpleNamespace(
            success=False, count=-1))
        desc = self.recorder.events("perception")[0][2]
        self.assertIn("available: False", desc)
        self.assertIn("count: -1", desc)

    def test_service_rejects_boolean_count(self):
        self.assertFalse(self.recorder.record_service_result("CountPeople", SimpleNamespace(
            success=True, count=True)))

    def test_action_bridge_is_optional(self):
        node = SimpleNamespace()
        report_action_result(node, "PickObject", SimpleNamespace(status=4, result=Mock()))

    def test_action_bridge_forwards_actual_values(self):
        node = SimpleNamespace(record_action_result=Mock())
        result = SimpleNamespace(success=True)
        report_action_result(node, "PickObject", SimpleNamespace(status=4, result=result))
        node.record_action_result.assert_called_once_with("PickObject", 4, result)

    def test_service_bridge_forwards_result(self):
        node = SimpleNamespace(record_service_result=Mock())
        result = SimpleNamespace(success=True, count=2)
        report_service_result(node, "CountPeople", result)
        node.record_service_result.assert_called_once_with("CountPeople", result)

    def test_bridge_does_not_interrupt_action_on_reporting_failure(self):
        callback=Mock(side_effect=RuntimeError("disk full"))
        logger=SimpleNamespace(warning=Mock())
        node=SimpleNamespace(record_action_result=callback, get_logger=lambda: logger)
        report_action_result(node, "PickObject", SimpleNamespace(status=4, result=object()))
        logger.warning.assert_called_once()

    def test_visual_evidence_is_not_generated_from_result_fields(self):
        result=SimpleNamespace(success=True, found=True, class_name="bottle")
        self.recorder.record_action_result("FindObject", 4, result)
        self.assertEqual(self.recorder.evidence("object"), [])

if __name__ == "__main__":
    unittest.main()
