import unittest
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide
from rosie_interaction.interaction_pipeline import processar_interacao, processar_texto


class TestFollowDispatcher(unittest.TestCase):

    def setUp(self):
        self.vision = Mock()
        self.vision.send_follow_command.return_value = True
        self.vision.stop_following.return_value = True

    def test_follow_without_name(self):
        response = executar_guide(
            {"intent": "follow_person", "name": ""},
            vision_requester=self.vision
        )
        self.assertIsNone(response)
        self.vision.send_follow_command.assert_called_once_with("")

    def test_follow_named_person(self):
        executar_guide(
            {"intent": "follow_person", "name": "Alice"},
            vision_requester=self.vision
        )
        self.vision.send_follow_command.assert_called_once_with("Alice")

    def test_follow_unavailable(self):
        self.vision.send_follow_command.return_value = False
        response = executar_guide(
            {"intent": "follow_person", "name": ""},
            vision_requester=self.vision
        )
        self.assertIn("unavailable", response)

    def test_stop_following(self):
        self.assertIsNone(executar_guide(
            {"intent": "control_task", "operation": "stop_following"},
            vision_requester=self.vision
        ))
        self.vision.stop_following.assert_called_once()

    def test_stop_when_not_following(self):
        self.vision.stop_following.return_value = False
        response = executar_guide(
            {"intent": "control_task", "operation": "stop_following"},
            vision_requester=self.vision
        )
        self.assertIn("not following", response)

    def test_pipeline_passes_vision(self):
        response = processar_interacao(
            {"intent": "follow_person", "data": {"name": ""}},
            vision_requester=self.vision
        )
        self.assertIsNone(response)
        self.vision.send_follow_command.assert_called_once_with("")

    def test_text_pipeline_passes_vision(self):
        with patch(
            "rosie_interaction.interaction_pipeline.interpret_text",
            return_value={"intent": "follow_person", "data": {"name": "Alice"}}
        ):
            processar_texto("Follow Alice", vision_requester=self.vision)
        self.vision.send_follow_command.assert_called_once_with("Alice")

    def test_navigation_unchanged(self):
        nav = Mock()
        nav.send_request.return_value = True
        response = executar_guide(
            {"intent": "navigate", "target": "kitchen"},
            navigation_requester=nav
        )
        nav.send_request.assert_called_once_with("kitchen")
        self.assertIn("kitchen", response)

    def test_register_is_sent_to_vision_requester(self):
        self.assertIsNone(executar_guide(
            {"intent": "register_person", "name": "Alice"},
            vision_requester=self.vision
        ))
        self.vision.send_register_request.assert_called_once_with("Alice")


if __name__ == "__main__":
    unittest.main()
