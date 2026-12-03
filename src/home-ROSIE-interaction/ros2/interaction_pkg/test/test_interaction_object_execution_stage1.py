"""Object procedure stage 1: navigation result and persisted Vision scan."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor


class FakeNavigation:
    def __init__(self, accepts=True):
        self.accepts = accepts
        self.requests = []
        self.callback = None
        self.busy = False
        self.cancel_calls = 0

    def send_request(self, location, on_finished=None):
        if not self.accepts:
            return False
        self.requests.append(location)
        self.callback = on_finished
        self.busy = True
        return True

    def finish(self, success):
        self.busy = False
        callback = self.callback
        self.callback = None
        callback(success)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return self.busy


def image(evidence_id="frame_01", label="Object Recognition: overview",
          names=("Coke", "Water"), classes=("beverage", "beverage"),
          ids=("vis1", "vis2"), kind="object", annotated=True):
    return SimpleNamespace(
        evidence_id=evidence_id, label=label,
        names=list(names), classes=list(classes), ids=list(ids),
        kind=kind, annotated=annotated,
    )


class TestObjectExecutor(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.navigation = FakeNavigation()
        self.say = Mock()
        self.finished = Mock()
        self.perception = Mock()
        self.executor = ObjectManipulationExecutor(
            self.navigation, self.say, self.finished,
            on_perception=self.perception, clock=lambda: self.now
        )

    def arriving(self):
        self.assertTrue(self.executor.start("collection_table", "shelf"))
        self.navigation.finish(True)
        self.assertEqual(self.executor.procedure.state, "scanning")

    def test_requires_named_collection(self):
        self.assertFalse(self.executor.start(""))
        self.assertFalse(self.executor.start(None))
        self.assertFalse(self.navigation.requests)

    def test_invalid_delivery_target_does_not_navigate(self):
        self.assertFalse(self.executor.start("collection", "person"))
        self.assertFalse(self.navigation.requests)

    def test_navigates_only_one_configured_collection(self):
        self.assertTrue(self.executor.start("  collection_table  ", "table"))
        self.assertEqual(self.navigation.requests, ["collection_table"])
        self.assertEqual(self.executor.procedure.state, "approaching")
        self.assertTrue(self.executor.active)

    def test_does_not_start_twice_or_switch_procedures(self):
        self.executor.start("collection_table")
        self.assertFalse(self.executor.start("other_table"))
        self.assertEqual(self.navigation.requests, ["collection_table"])

    def test_goal_rejection_releases_session_and_reports_failure(self):
        self.navigation.accepts = False
        self.assertFalse(self.executor.start("collection_table"))
        self.finished.assert_called_once_with("failed")
        self.assertFalse(self.executor.active)

    def test_navigation_failed_does_not_scan(self):
        self.executor.start("collection_table")
        self.navigation.finish(False)
        self.assertEqual(self.executor.procedure.state, "failed")
        self.finished.assert_called_once_with("failed")

    def test_goal_accepted_alone_does_not_scan(self):
        self.executor.start("collection_table")
        self.assertEqual(self.executor.procedure.state, "approaching")
        self.assertFalse(self.executor.evidence_received(image()))

    def test_success_only_starts_scanning_without_arm_motion(self):
        self.arriving()
        self.assertEqual(len(self.navigation.requests), 1)
        self.assertFalse(self.executor.procedure.delivered)
        self.finished.assert_not_called()

    def test_valid_persisted_overview_marks_recognition(self):
        self.arriving()
        self.assertTrue(self.executor.evidence_received(image()))
        self.assertEqual(self.executor.procedure.state, "ready_to_transfer")
        self.assertEqual(self.executor.procedure.expected_deliveries, 2)
        self.assertEqual(self.executor.procedure.evidence["frame_01"], {"vis1", "vis2"})
        self.perception.assert_called_once()
        self.finished.assert_not_called()

    def test_vision_track_ids_are_not_assumed_to_be_manipulation_ids(self):
        self.arriving()
        self.executor.evidence_received(image(ids=("123", "456")))
        self.assertEqual([x["track_id"] for x in self.executor.procedure.objects.values()], [0, 0])

    def test_ordinary_object_image_cannot_finish_scan(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(label="Random camera image")))
        self.assertEqual(self.executor.procedure.state, "scanning")

    def test_unannotated_or_non_object_image_ignored(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(annotated=False)))
        self.assertFalse(self.executor.evidence_received(image(kind="person")))

    def test_empty_name_and_class_rejected(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(names=("", ""), classes=("", ""))))
        self.assertEqual(self.executor.procedure.state, "scanning")

    def test_missing_evidence_id_does_not_complete_scan(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(evidence_id="")))
        self.assertEqual(self.executor.procedure.state, "scanning")

    def test_metadata_mismatch_not_accepted(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(ids=("one",))))
        self.assertEqual(self.executor.procedure.state, "scanning")

    def test_duplicate_image_ids_fail_scan_without_arming_manipulation(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(ids=("dup", "dup"))))
        self.finished.assert_called_once_with("failed")

    def test_more_than_ten_objects_are_rejected(self):
        self.arriving()
        self.assertFalse(self.executor.evidence_received(image(names=("apple",) * 11,
                                                          classes=("food",) * 11,
                                                          ids=tuple(str(x) for x in range(11)))))
        self.assertEqual(self.executor.procedure.state, "scanning")

    def test_retransmitted_frame_not_double_counted(self):
        self.arriving()
        frame = image()
        self.assertTrue(self.executor.evidence_received(frame))
        self.assertFalse(self.executor.evidence_received(frame))
        self.assertEqual(self.executor.procedure.expected_deliveries, 2)

    def test_cancel_during_scan_ends_without_action(self):
        self.arriving()
        self.assertTrue(self.executor.request_cancel())
        self.finished.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.evidence_received(image()))

    def test_cancel_during_navigation_waits_for_terminal_result(self):
        self.executor.start("collection_table")
        self.assertTrue(self.executor.request_cancel())
        self.finished.assert_not_called()
        self.navigation.finish(False)
        self.finished.assert_called_once_with("cancelled")
        self.assertFalse(self.executor.active)

    def test_timeout_during_navigation_requests_cancel_and_keeps_lock(self):
        self.executor.start("collection_table")
        self.now += 301
        self.executor.update()
        self.assertEqual(self.navigation.cancel_calls, 1)
        self.assertTrue(self.executor.active)
        self.executor.update()
        self.assertEqual(self.navigation.cancel_calls, 1)
        self.navigation.finish(False)
        self.finished.assert_called_once_with("failed")

    def test_timeout_during_scan_releases_task(self):
        self.arriving()
        self.now += 301
        self.executor.update()
        self.finished.assert_called_once_with("failed")

    def test_new_run_does_not_keep_old_evidence(self):
        self.arriving()
        self.executor.evidence_received(image())
        self.executor.procedure.emergency_stop("test end")
        self.executor.update()
        self.assertFalse(self.executor.active)
        self.assertTrue(self.executor.start("collection_table"))
        self.assertEqual(self.executor.procedure.evidence, {})


class FakeNode:
    def __init__(self, name):
        self.services = {}
        self.publisher = Mock()

    def create_publisher(self, *args):
        return self.publisher

    def create_subscription(self, *args):
        return Mock()

    def create_service(self, klass, name, callback):
        self.services[name] = callback
        return Mock()

    def get_logger(self):
        return Mock()


class String:
    def __init__(self):
        self.data = ""


class TestObjectNode(unittest.TestCase):
    def setUp(self):
        self.nav = Mock()
        self.vision = Mock()
        self.manip = Mock()
        for requester in (self.nav, self.vision, self.manip):
            requester.is_active.return_value = False
        nav = ModuleType("rosie_interaction.navigation_request")
        nav.NavigationRequester = Mock(return_value=self.nav)
        vision = ModuleType("rosie_interaction.vision_request")
        vision.VisionRequester = Mock(return_value=self.vision)
        manipulation = ModuleType("rosie_interaction.manipulation_request")
        manipulation.ManipulationRequester = Mock(return_value=self.manip)
        pipeline = ModuleType("rosie_interaction.interaction_pipeline")
        pipeline.processar_texto = Mock(return_value=None)
        rclpy = ModuleType("rclpy")
        rclpy_node = ModuleType("rclpy.node")
        rclpy_node.Node = FakeNode
        msgs = ModuleType("std_msgs.msg")
        msgs.String = String
        srv = ModuleType("std_srvs.srv")
        srv.Trigger = SimpleNamespace
        reporting = ModuleType("rosie_interaction.reporting")
        reporting.ReportRecorder = Mock(return_value=Mock())
        self.stub_modules = patch.dict(sys.modules, {
            "rclpy": rclpy, "rclpy.node": rclpy_node,
            "std_msgs": ModuleType("std_msgs"), "std_msgs.msg": msgs,
            "std_srvs": ModuleType("std_srvs"), "std_srvs.srv": srv,
            "rosie_interaction.navigation_request": nav,
            "rosie_interaction.vision_request": vision,
            "rosie_interaction.manipulation_request": manipulation,
            "rosie_interaction.interaction_pipeline": pipeline,
            "rosie_interaction.reporting": reporting,
        })
        self.stub_modules.start()
        self.addCleanup(self.stub_modules.stop)
        path = Path(__file__).resolve().parents[1] / "rosie_interaction" / "interaction_node.py"
        spec = importlib.util.spec_from_file_location("rosie_interaction.test_object_node", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)
        self.node = module.InteractionNode()
        self.node.get_parameter = Mock(side_effect=lambda key: SimpleNamespace(value={
            "object_manipulation.collection_location": "collection_table",
            "object_manipulation.delivery_target": "shelf"
        }.get(key, "")))

    def finish_stage_speech(self):
        text = self.node.object_manipulation_executor.pending_stage_speech
        self.assertTrue(text)
        self.node._speech_finished(SimpleNamespace(data=text))

    def test_service_starts_navigation_not_manipulation(self):
        response = self.node.services["/rosie/interaction/start_object_manipulation"](
            None, SimpleNamespace())
        self.assertTrue(response.success)
        self.nav.send_request.assert_not_called()
        self.finish_stage_speech()
        self.assertEqual(self.node.procedures.active, "object_manipulation")
        self.nav.send_request.assert_called_once()
        self.manip.send_pick_and_place_many_request.assert_not_called()
        self.assertIn("Stage: approaching", self.node._procedure_status())

    def test_empty_collection_blocks_launch_without_claiming_started(self):
        self.node.get_parameter = Mock(side_effect=lambda key: SimpleNamespace(value=""))
        accepted, _ = self.node.start_procedure("object_manipulation")
        self.assertFalse(accepted)
        self.assertIsNone(self.node.procedures.active)
        self.nav.send_request.assert_not_called()

    def test_accepted_goal_does_not_advance_without_action_result(self):
        self.node.start_procedure("object_manipulation")
        self.assertEqual(self.node.object_manipulation_executor.procedure.state, "approaching")
        self.manip.send_pick_and_place_many_request.assert_not_called()

    def test_external_evidence_only_routes_when_procedure_active(self):
        self.node.object_manipulation_executor.evidence_received = Mock()
        req = image()
        self.node.procedures.active = "restaurant"
        with patch.object(sys.modules[self.node.__class__.__module__],
                          "receive_evidence", return_value=(True, "saved")):
            self.node.submit_evidence(req, SimpleNamespace())
        self.node.object_manipulation_executor.evidence_received.assert_not_called()
        self.node.procedures.active = "object_manipulation"
        with patch.object(sys.modules[self.node.__class__.__module__],
                          "receive_evidence", return_value=(True, "saved")):
            self.node.submit_evidence(req, SimpleNamespace())
        self.node.object_manipulation_executor.evidence_received.assert_called_once_with(req)

    def test_invalid_evidence_cannot_advance(self):
        self.node.procedures.active = "object_manipulation"
        self.node.object_manipulation_executor.evidence_received = Mock()
        with patch.object(sys.modules[self.node.__class__.__module__],
                          "receive_evidence", return_value=(False, "bad image")):
            response = self.node.submit_evidence(image(), SimpleNamespace())
        self.assertFalse(response.success)
        self.node.object_manipulation_executor.evidence_received.assert_not_called()

    def test_stop_during_active_navigation_does_not_release_task_early(self):
        self.node.start_procedure("object_manipulation")
        self.finish_stage_speech()
        self.nav.is_active.return_value = True
        self.nav.cancel_current.return_value = True
        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertEqual(self.node.procedures.active, "object_manipulation")
        self.assertFalse(self.node.procedures.start("restaurant")[0])
        self.nav.is_active.return_value = False
        self.node.object_manipulation_executor._approach_finished(False)
        self.assertIsNone(self.node.procedures.active)

    def test_finished_task_requests_pdf_export(self):
        self.node.start_procedure("object_manipulation")
        self.finish_stage_speech()
        self.nav.is_active.return_value = False
        self.node.object_manipulation_executor._approach_finished(False)
        self.node.reporting.export_completed_reports.assert_called_once()
        self.assertIsNone(self.node.procedures.active)

    def _begin_auto_transfer(self):
        self.node.object_manipulation_executor.auto_transfer = True
        self.node.object_manipulation_executor.allowed_classes = {"beverage"}
        self.assertTrue(self.node.start_procedure("object_manipulation")[0])
        self.finish_stage_speech()
        self.nav.send_request.call_args.kwargs["on_finished"](True)
        self.finish_stage_speech()
        self.node.procedures.active = "object_manipulation"
        evidence = image()
        stream = self.node.vision_objects
        stream.objects = [dict(object_id=oid, name=name, class_name=cls)
                          for oid, name, cls in zip(evidence.ids, evidence.names, evidence.classes)]
        stream.frame_number += 1
        stream.last_update = stream.clock()
        self.node.object_manipulation_executor.update()
        self.vision.send_count_object_request.call_args.kwargs['on_finished'](True, 2)
        with patch.object(sys.modules[self.node.__class__.__module__],
                          "receive_evidence", return_value=(True, "stored")):
            self.assertTrue(self.node.submit_evidence(evidence, SimpleNamespace()).success)
        self.node.object_manipulation_executor.update()
        self.assertEqual(self.node.object_manipulation_executor.procedure.state,
                         "transferring")
        return self.manip.send_pick_and_place_many_request.call_args.kwargs

    def test_auto_transfer_configured_starts_many_once_via_service(self):
        kwargs = self._begin_auto_transfer()
        self.assertEqual(kwargs["object_names"], ["beverage"])
        self.assertEqual(kwargs["object_counts"], [2])
        self.assertEqual(kwargs["count"], 2)
        self.assertEqual(kwargs["target"], "shelf")
        self.assertFalse(self.node.start_procedure("restaurant")[0])

    def test_completion_of_many_result_releases_selection_and_exports_pdf(self):
        kwargs = self._begin_auto_transfer()
        for index in (1, 2):
            kwargs["on_feedback"](SimpleNamespace(
                phase="pick", index=index, object_name="beverage"))
        self.manip.is_active.return_value = False
        kwargs["on_finished"]("succeeded", SimpleNamespace(
            success=True, delivered=2, delivered_names=["beverage", "beverage"],
            holding="", error_code=""))
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()

    def test_cancel_selected_transfer_waits_for_result(self):
        kwargs = self._begin_auto_transfer()
        self.manip.is_active.return_value = True
        self.manip.cancel_current.return_value = True
        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertEqual(self.node.procedures.active, "object_manipulation")
        self.assertTrue(self.node.procedures.stop_pending)
        self.assertFalse(self.node.start_procedure("restaurant")[0])
        self.manip.is_active.return_value = False
        kwargs["on_finished"]("cancelled", SimpleNamespace(
            success=False, delivered=0, delivered_names=[],
            holding="", error_code="canceled"))
        self.assertIsNone(self.node.procedures.active)
        self.node.reporting.export_completed_reports.assert_called_once()



if __name__ == "__main__":
    unittest.main()
