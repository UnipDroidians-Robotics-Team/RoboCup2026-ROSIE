"""Check the depth gate is actually in the command path, without launching hardware."""
import ast
import importlib.util
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault('ROS_LOG_DIR', '/tmp/rosie_geometry_launch_tests')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import yaml
from launch import LaunchContext
from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
from launch_ros.utilities import evaluate_parameters
from launch_rosie.depth_navigation import depth_rewrites, depth_memory_action


def resolve(context, value):
    return perform_substitutions(context, normalize_to_list_of_substitutions(value))


class RoutingTests(unittest.TestCase):
    def test_governor_input_and_geometry_enable_are_consistent(self):
        spec = importlib.util.spec_from_file_location('rosie_launch', ROOT/'launch/rosie.launch.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        actions = module.generate_launch_description().entities
        context = LaunchContext()
        governor = next(a for a in actions if getattr(a, 'node_package', None) == 'safety_governor')
        for enabled in ('true', 'false'):
            context.launch_configurations.update(use_depth_guard=enabled, use_depth=enabled,
                                                  use_ground_filter='true')
            parameters = evaluate_parameters(context, governor._Node__parameters)
            self.assertEqual(parameters[-1]['cmd_in_topic'],
                             '/cmd_vel_depth_safe' if enabled == 'true' else '/cmd_vel')
            rewrites = depth_rewrites()
            for which in ('local_costmap', 'global_costmap'):
                prefix = f'{which}.{which}.ros__parameters.'
                self.assertEqual(resolve(context, rewrites[prefix+'geometry_layer.enabled']), enabled)
                self.assertEqual(resolve(context, rewrites[prefix+'semantic_layer.enabled']), 'false')
            self.assertEqual(depth_memory_action(str(ROOT)).condition.evaluate(context), enabled == 'true')

    def test_both_profiles_match_memory_voxel_footprint_and_speed(self):
        memory = yaml.safe_load((ROOT/'params/depth_memory.yaml').read_text())['depth_memory']['ros__parameters']
        safety = yaml.safe_load((ROOT/'params/safety_params.yaml').read_text())['safety_governor']['ros__parameters']
        self.assertEqual(memory['max_linear'], safety['max_linear'])
        self.assertEqual(memory['max_angular'], safety['max_angular'])
        for name in ('nav2_params.yaml', 'nav2_mapping_params.yaml'):
            profile = yaml.safe_load((ROOT/'params'/name).read_text())
            for which in ('local_costmap', 'global_costmap'):
                params = profile[which][which]['ros__parameters']
                self.assertIn('geometry_layer', params['plugins'])
                self.assertFalse(params['semantic_layer']['enabled'])
                self.assertEqual(params['geometry_layer']['voxel_size'], memory['voxel_size'])
                footprint = ast.literal_eval(params['footprint'])
                padding = params['footprint_padding']
                self.assertAlmostEqual(max(abs(p[0]) for p in footprint)+padding, memory['footprint_half_x'])
                self.assertAlmostEqual(max(abs(p[1]) for p in footprint)+padding, memory['footprint_half_y'])


if __name__ == '__main__':
    unittest.main()
