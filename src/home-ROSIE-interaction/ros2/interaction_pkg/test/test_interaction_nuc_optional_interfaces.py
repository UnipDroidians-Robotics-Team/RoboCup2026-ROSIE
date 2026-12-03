"""NUC start-up with ROS 2 interface packages temporarily unavailable.

Only Python stubs are used; no robot Actions, ROS graph, or audio devices.
"""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from rosie_interaction.interaction_dispatcher import executar_guide


PACKAGE = Path(__file__).resolve().parents[1] / 'rosie_interaction'


def load_module(filename, name):
    spec = importlib.util.spec_from_file_location(name, PACKAGE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestOptionalInterfacesOnNUC(unittest.TestCase):
    def setUp(self):
        self.action_factory = Mock()
        action = ModuleType('rclpy.action')
        action.ActionClient = self.action_factory
        status = ModuleType('action_msgs.msg')
        status.GoalStatus = SimpleNamespace(
            STATUS_SUCCEEDED=4, STATUS_CANCELED=5, STATUS_ABORTED=6)
        # Explicit None entries block imports even on a machine with ROS installed.
        self.modules = patch.dict(sys.modules, {
            'rclpy': ModuleType('rclpy'),
            'rclpy.action': action,
            'action_msgs': ModuleType('action_msgs'),
            'action_msgs.msg': status,
            'rosie_map_interfaces': None,
            'rosie_map_interfaces.action': None,
            'rosie_vision_interfaces': None,
            'rosie_vision_interfaces.action': None,
            'rosie_vision_interfaces.srv': None,
            'rosie_manipulation_interfaces': None,
            'rosie_manipulation_interfaces.action': None,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.node = Mock()
        self.say = Mock()

    def test_navigation_without_any_map_interfaces_is_inactive_and_safe(self):
        module = load_module('navigation_request.py', 'nuc_navigation_missing')
        requester = module.NavigationRequester(self.node, self.say)
        self.assertIsNone(requester.client)
        self.assertFalse(requester.send_request('kitchen'))
        self.assertFalse(requester.is_active())
        self.assertFalse(requester.cancel_current())
        self.assertFalse(requester.send_request('invalid location', on_finished=Mock()))
        self.action_factory.assert_not_called()
        self.say.assert_not_called()
        self.assertIn('unavailable', executar_guide(
            {'intent': 'navigate', 'target': 'kitchen'},
            navigation_requester=requester).lower())

    def test_navigation_with_package_but_missing_action_stays_available_for_voice(self):
        # Mirrors NUC: rosie_map_interfaces has msg/srv but no action directory.
        sys.modules['rosie_map_interfaces'] = ModuleType('rosie_map_interfaces')
        sys.modules['rosie_map_interfaces.action'] = None
        module = load_module('navigation_request.py', 'nuc_map_has_no_action')
        requester = module.NavigationRequester(self.node, self.say)
        self.assertIsNone(requester.client)
        self.assertFalse(requester.send_request('bar'))
        self.assertFalse(requester.is_active())
        self.action_factory.assert_not_called()

    def test_navigation_with_action_but_no_server_fails_closed(self):
        interface = ModuleType('rosie_map_interfaces.action')
        interface.NavigateToLocation = SimpleNamespace(Goal=type('Goal', (), {}))
        sys.modules['rosie_map_interfaces'] = ModuleType('rosie_map_interfaces')
        sys.modules['rosie_map_interfaces.action'] = interface
        client = Mock()
        client.wait_for_server.return_value = False
        self.action_factory.return_value = client
        requester = load_module('navigation_request.py', 'nuc_nav_no_server').NavigationRequester(
            self.node, self.say)
        self.assertIs(requester.client, client)
        self.assertFalse(requester.send_request('kitchen'))
        client.send_goal_async.assert_not_called()
        self.assertFalse(requester.is_active())

    def test_navigation_discovery_exception_does_not_crash_interaction(self):
        interface = ModuleType('rosie_map_interfaces.action')
        interface.NavigateToLocation = SimpleNamespace(Goal=type('Goal', (), {}))
        sys.modules['rosie_map_interfaces'] = ModuleType('rosie_map_interfaces')
        sys.modules['rosie_map_interfaces.action'] = interface
        client = Mock()
        client.wait_for_server.side_effect = RuntimeError('graph unavailable')
        self.action_factory.return_value = client
        requester = load_module('navigation_request.py', 'nuc_nav_server_error').NavigationRequester(
            self.node, self.say)
        self.assertFalse(requester.send_request('kitchen'))
        client.send_goal_async.assert_not_called()
        self.assertFalse(requester.is_active())

    def test_navigation_client_creation_exception_does_not_crash(self):
        interface = ModuleType('rosie_map_interfaces.action')
        interface.NavigateToLocation = SimpleNamespace(Goal=type('Goal', (), {}))
        sys.modules['rosie_map_interfaces'] = ModuleType('rosie_map_interfaces')
        sys.modules['rosie_map_interfaces.action'] = interface
        self.action_factory.side_effect = RuntimeError('invalid ROSIDL Action type')
        requester = load_module('navigation_request.py', 'nuc_nav_client_error').NavigationRequester(
            self.node, self.say)
        self.assertIsNone(requester.client)
        self.assertFalse(requester.send_request('kitchen'))
        self.assertFalse(requester.is_active())

    def test_navigation_invalid_goal_fields_cannot_mark_a_goal_active(self):
        interface = ModuleType('rosie_map_interfaces.action')
        interface.NavigateToLocation = SimpleNamespace(Goal=lambda: None)
        sys.modules['rosie_map_interfaces'] = ModuleType('rosie_map_interfaces')
        sys.modules['rosie_map_interfaces.action'] = interface
        client = Mock()
        client.wait_for_server.return_value = True
        self.action_factory.return_value = client
        requester = load_module('navigation_request.py', 'nuc_nav_goal_error').NavigationRequester(
            self.node, self.say)
        self.assertFalse(requester.send_request('kitchen'))
        self.assertFalse(requester.is_active())
        client.send_goal_async.assert_not_called()

    def test_vision_without_interfaces_disables_all_external_clients(self):
        module = load_module('vision_request.py', 'nuc_vision_missing')
        requester = module.VisionRequester(self.node, self.say)
        for field in ('follow_client', 'stop_client', 'register_client', 'find_client',
                      'approach_client', 'count_people_client', 'count_object_client'):
            with self.subTest(field=field):
                self.assertIsNone(getattr(requester, field))
        self.assertFalse(requester.send_follow_request('Alice'))
        self.assertFalse(requester.send_register_request('Alice'))
        self.assertFalse(requester.send_find_object_request('bottle'))
        self.assertFalse(requester.send_approach_request())
        self.assertFalse(requester.send_count_people_request())
        self.assertFalse(requester.send_count_object_request('cups'))
        self.action_factory.assert_not_called()
        self.node.create_client.assert_not_called()

    def test_manipulation_without_interfaces_disables_all_external_clients(self):
        module = load_module('manipulation_request.py', 'nuc_manipulation_missing')
        requester = module.ManipulationRequester(self.node, self.say)
        for field in ('pick_client', 'place_client', 'pick_and_place_client', 'many_client'):
            with self.subTest(field=field):
                self.assertIsNone(getattr(requester, field))
        self.assertFalse(requester.send_pick_request('bottle'))
        self.assertFalse(requester.send_place_request('table'))
        self.assertFalse(requester.send_pick_and_place_request('bottle', 'table'))
        self.assertFalse(requester.send_pick_and_place_many_request('bottle', 'table', 2))
        self.action_factory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
