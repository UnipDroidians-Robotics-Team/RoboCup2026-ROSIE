"""Resolve dedicated restaurant launch without starting any process."""
import importlib.util
from pathlib import Path
import unittest
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, RegisterEventHandler
from launch.utilities import perform_substitutions, normalize_to_list_of_substitutions
from launch_ros.actions import Node


class RestaurantLaunchTests(unittest.TestCase):
    def test_launch_enables_perception_and_one_unlimited_runner(self):
        path = Path(__file__).resolve().parents[1]/'launch/restaurant.launch.py'
        spec = importlib.util.spec_from_file_location('restaurant_launch', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        entities = module.generate_launch_description().entities
        context = LaunchContext()
        for action in entities:
            if isinstance(action, DeclareLaunchArgument):
                action.execute(context)
        self.assertEqual(context.launch_configurations['order_seconds'], '5.0')
        includes = [a for a in entities if isinstance(a, IncludeLaunchDescription)]
        self.assertEqual(len(includes), 1)
        values = {name: perform_substitutions(context, normalize_to_list_of_substitutions(value))
                  for name, value in includes[0].launch_arguments}
        self.assertEqual(values['enable_pose'], 'true')
        self.assertEqual(values['navigation'], 'true')
        self.assertEqual(values['follow_raised_hand'], 'false')
        self.assertEqual(values['approach_raised_hand'], 'false')
        self.assertEqual(values['log_enabled'], 'true')
        self.assertEqual(values['evidence_enabled'], 'true')
        self.assertEqual(values['door'], 'false')
        runners = [a for a in entities if isinstance(a, Node)]
        self.assertEqual(len(runners), 1)
        command = []
        for item in runners[0].cmd:
            value = perform_substitutions(context, item)
            if value == '--ros-args':
                break  # ROS name remaps are resolved by launch when the process actually starts.
            command.append(value)
        self.assertEqual(command[command.index('--clients')+1], '0')
        self.assertEqual(command[command.index('--order-seconds')+1], '5.0')
        self.assertTrue(any(isinstance(a, RegisterEventHandler) for a in entities))


if __name__ == '__main__':
    unittest.main()
