"""One active Interaction task across modules, without ROS 2."""
import unittest
from unittest.mock import Mock

from rosie_interaction.task_control import TaskController
from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao


class TestGlobalControl(unittest.TestCase):

    def setUp(self):
        self.navigation = Mock()
        self.vision = Mock()
        self.manipulation = Mock()
        for requester in (self.navigation, self.vision, self.manipulation):
            requester.is_active.return_value = False
            requester.cancel_current.return_value = True
        self.control = TaskController(self.navigation, self.vision, self.manipulation)
        self.navigation.send_request.return_value = True
        self.vision.send_follow_request.return_value = True
        self.vision.send_register_request.return_value = True
        self.vision.send_find_object_request.return_value = True
        self.vision.send_count_people_request.return_value = True
        self.vision.send_count_object_request.return_value = True
        self.manipulation.send_pick_request.return_value = True

    def execute(self, guide):
        return executar_guide(
            guide,
            navigation_requester=self.navigation,
            vision_requester=self.vision,
            manipulation_requester=self.manipulation,
            task_controller=self.control
        )

    def test_idle_allows_new_navigation_without_premature_speech(self):
        self.assertIsNone(self.execute({"intent": "navigate", "target": "kitchen"}))
        self.navigation.send_request.assert_called_once_with("kitchen")

    def test_active_navigation_blocks_pick(self):
        self.navigation.is_active.return_value = True
        response = self.execute({"intent": "manipulate_object", "operation": "pick", "object_name": "cup"})
        self.assertIn("another task", response)
        self.manipulation.send_pick_request.assert_not_called()

    def test_active_manipulation_blocks_navigation(self):
        self.manipulation.is_active.return_value = True
        response = self.execute({"intent": "navigate", "target": "kitchen"})
        self.assertIn("another task", response)
        self.navigation.send_request.assert_not_called()

    def test_active_vision_blocks_manipulation_and_navigation(self):
        self.vision.is_active.return_value = True
        self.assertIn("another task", self.execute({"intent": "navigate", "target": "hall"}))
        self.assertIn("another task", self.execute({"intent": "manipulate_object", "operation": "pick", "object_name": "cup"}))
        self.navigation.send_request.assert_not_called()
        self.manipulation.send_pick_request.assert_not_called()

    def test_active_navigation_blocks_new_vision_task(self):
        self.navigation.is_active.return_value = True
        response = self.execute({"intent": "register_person", "name": "Alice"})
        self.assertIn("another task", response)
        self.vision.send_register_request.assert_not_called()

    def test_active_pick_blocks_find_and_count(self):
        self.manipulation.is_active.return_value = True
        for operation, query in (("find_object", "cup"), ("count_objects", "cup"), ("count_people", None)):
            guide = {"intent": "perceive_scene", "operation": operation}
            if query is not None:
                guide["query"] = query
            self.assertIn("another task", self.execute(guide))
        self.vision.send_find_object_request.assert_not_called()
        self.vision.send_count_people_request.assert_not_called()
        self.vision.send_count_object_request.assert_not_called()

    def test_cancel_routes_navigation(self):
        self.navigation.is_active.return_value = True
        self.assertIsNone(self.execute({"intent": "control_task", "operation": "cancel_current"}))
        self.navigation.cancel_current.assert_called_once()
        self.vision.cancel_current.assert_not_called()

    def test_cancel_routes_vision(self):
        self.vision.is_active.return_value = True
        self.assertIsNone(self.execute({"intent": "control_task", "operation": "cancel_current"}))
        self.vision.cancel_current.assert_called_once()
        self.manipulation.cancel_current.assert_not_called()

    def test_cancel_routes_manipulation(self):
        self.manipulation.is_active.return_value = True
        self.assertIsNone(self.execute({"intent": "control_task", "operation": "cancel_current"}))
        self.manipulation.cancel_current.assert_called_once()

    def test_no_active_task_does_not_claim_cancellation(self):
        response = self.execute({"intent": "control_task", "operation": "cancel_current"})
        self.assertIn("can't cancel", response)
        for requester in (self.navigation, self.vision, self.manipulation):
            requester.cancel_current.assert_not_called()

    def test_non_cancelable_task_reports_failure(self):
        self.vision.is_active.return_value = True
        self.vision.cancel_current.return_value = False
        self.assertIn("can't cancel", self.execute({"intent": "control_task", "operation": "cancel_current"}))

    def test_questions_remain_available_during_task(self):
        self.navigation.is_active.return_value = True
        self.assertEqual(self.execute({"intent": "greeting"}), "Hi! How can I help you?")

    def test_pipeline_passes_task_controller(self):
        self.manipulation.is_active.return_value = True
        result = processar_interacao(
            {"intent": "navigate", "data": {"target": "kitchen"}},
            navigation_requester=self.navigation,
            task_controller=self.control
        )
        self.assertIn("another task", result)

    def test_missing_requesters_are_safe(self):
        controller = TaskController()
        self.assertIsNone(controller.active_task())
        self.assertFalse(controller.cancel_current())

    def test_mock_methods_are_not_treated_as_active(self):
        controller = TaskController(Mock(), Mock(), Mock())
        self.assertIsNone(controller.active_task())


if __name__ == "__main__":
    unittest.main()
