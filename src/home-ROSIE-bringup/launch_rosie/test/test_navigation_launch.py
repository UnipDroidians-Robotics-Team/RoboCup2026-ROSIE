"""Verify actual launch parameter rewriting without starting hardware nodes."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import yaml
from launch import LaunchContext
from launch.actions import GroupAction, IncludeLaunchDescription
from launch_rosie.depth_navigation import depth_rewrites, ground_filter_action
from nav2_common.launch import RewrittenYaml

os.environ.setdefault('ROS_LOG_DIR', '/tmp/rosie_navigation_launch_tests')
ROOT = Path(__file__).resolve().parents[1]


def load_launch(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/'launch'/name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NavigationLaunchTests(unittest.TestCase):
    def test_depth_override_and_startup_spin_switch(self):
        module = load_launch('navigation.launch.py')
        original = yaml.safe_load((ROOT/'params/nav2_params.yaml').read_text())
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'test').mkdir()
            (Path(folder)/'test/map.yaml').write_text('image: test.pgm\n')
            for value in ('true', 'false'):
                context = LaunchContext()
                context.launch_configurations.update(
                    params_file=str(ROOT/'params/nav2_params.yaml'), maps_root=folder,
                    map_name='test', use_depth=value, use_semantic_objects=value, auto_localization='false')
                actions = module.launch_setup(context)
                path = Path(dict(actions[4].launch_arguments)['params_file'].perform(context))
                try:
                    config = yaml.safe_load(path.read_text())
                    for key in ('local_costmap', 'global_costmap'):
                        self.assertIs(config[key][key]['ros__parameters']['depth_layer']['enabled'],
                                      value == 'true' and key == 'local_costmap')
                        self.assertFalse(config[key][key]['ros__parameters']['semantic_layer']['enabled'])
                    self.assertEqual(config['controller_server'], original['controller_server'])
                    self.assertFalse(actions[-1].condition.evaluate(context))
                finally:
                    path.unlink()

    def test_both_profiles_local_filter_and_switches(self):
        for profile in ('nav2_params.yaml', 'nav2_mapping_params.yaml'):
            original = yaml.safe_load((ROOT/'params'/profile).read_text())
            self.assertFalse(original['global_costmap']['global_costmap']['ros__parameters']['depth_layer']['enabled'])
            for use_depth in ('true', 'false'):
                for use_filter in ('true', 'false'):
                    context = LaunchContext()
                    context.launch_configurations.update(use_depth=use_depth, use_ground_filter=use_filter)
                    rewritten = RewrittenYaml(source_file=str(ROOT/'params'/profile),
                                               param_rewrites=depth_rewrites(), convert_types=True)
                    path = Path(rewritten.perform(context))
                    try:
                        config = yaml.safe_load(path.read_text())
                        local = config['local_costmap']['local_costmap']['ros__parameters']
                        global_ = config['global_costmap']['global_costmap']['ros__parameters']
                        self.assertIs(local['depth_layer']['enabled'], use_depth == 'true')
                        self.assertFalse(global_['depth_layer']['enabled'])
                        topic = '/rosie/navigation/depth/'+('filtered' if use_filter == 'true' else 'points')
                        self.assertEqual(local['depth_layer']['depth_mark']['topic'], topic)
                        self.assertFalse(local['semantic_layer']['enabled'])
                        self.assertFalse(global_['semantic_layer']['enabled'])
                        self.assertEqual(config['controller_server'], original['controller_server'])
                        action = ground_filter_action(str(ROOT))
                        self.assertIs(action.condition.evaluate(context),
                                      use_depth == 'true' and use_filter == 'true')
                    finally:
                        path.unlink()

    def test_both_launches_load_recoveries_without_reverse(self):
        def includes(actions):
            for action in actions:
                if isinstance(action, IncludeLaunchDescription):
                    yield action
                elif isinstance(action, GroupAction):
                    yield from includes(action.get_sub_entities())

        for launch_name, profile in (
            ('navigation.launch.py', 'nav2_params.yaml'),
            ('mapping_navigation.launch.py', 'nav2_mapping_params.yaml'),
        ):
            module = load_launch(launch_name)
            get_share = module.get_package_share_directory
            # Resolve the package under test from this checkout, not an older install.
            def share(name):
                return str(ROOT) if name == 'launch_rosie' else get_share(name)

            with tempfile.TemporaryDirectory() as folder, patch.object(
                    module, 'get_package_share_directory', side_effect=share):
                (Path(folder)/'test').mkdir()
                (Path(folder)/'test/map.yaml').write_text('image: test.pgm\n')
                for depth in ('true', 'false'):
                    with self.subTest(launch=launch_name, depth=depth):
                        context = LaunchContext()
                        context.launch_configurations.update(
                            params_file=str(ROOT/'params'/profile),
                            nav_params_file=str(ROOT/'params'/profile), maps_root=folder,
                            map_name='test', use_depth=depth, auto_localization='false')
                        actions = (module.launch_setup(context) if launch_name == 'navigation.launch.py'
                                   else module.generate_launch_description().entities)
                        nav = next(action for action in includes(actions)
                                   if 'autostart' in dict(action.launch_arguments))
                        path = Path(dict(nav.launch_arguments)['params_file'].perform(context))
                        try:
                            config = yaml.safe_load(path.read_text())
                        finally:
                            path.unlink()
                        self.assertGreaterEqual(
                            config['controller_server']['ros__parameters']['FollowPath']['min_vel_x'], 0.)
                        behavior = config['behavior_server']['ros__parameters']
                        self.assertEqual(set(behavior['behavior_plugins']), {'spin', 'wait'})
                        bt = config['bt_navigator']['ros__parameters']
                        for param, planner in (
                            ('default_nav_to_pose_bt_xml', 'ComputePathToPose'),
                            ('default_nav_through_poses_bt_xml', 'ComputePathThroughPoses'),
                        ):
                            tree_path = Path(bt[param])
                            self.assertEqual(tree_path.parent, ROOT/'behaviors')
                            tree = ET.parse(tree_path)
                            self.assertIsNotNone(tree.find('.//'+planner))
                            self.assertIsNotNone(tree.find('.//FollowPath'))
                            self.assertIsNone(tree.find('.//BackUp'))
                            self.assertIsNone(tree.find('.//DriveOnHeading'))
                            recovery = tree.find('.//RoundRobin[@name="RecoveryActions"]')
                            self.assertIsNotNone(recovery.find('Spin'))
                            self.assertIsNotNone(recovery.find('Wait'))
                            self.assertEqual(len(recovery.findall('.//ClearEntireCostmap')), 2)

if __name__ == '__main__':
    unittest.main()
