"""Start the Rosie base, online SLAM and Nav2 on the NUC."""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch.conditions import IfCondition
from nav2_common.launch import RewrittenYaml
from launch_rosie.depth_navigation import depth_rewrites, ground_filter_action, depth_memory_action


def generate_launch_description():
    rosie_share = get_package_share_directory('launch_rosie')
    nav2_share = get_package_share_directory('nav2_bringup')

    rewrites = depth_rewrites()
    rewrites.update({
        'bt_navigator.ros__parameters.default_nav_to_pose_bt_xml': os.path.join(
            rosie_share, 'behaviors', 'navigate_to_pose_no_backup.xml'),
        'bt_navigator.ros__parameters.default_nav_through_poses_bt_xml': os.path.join(
            rosie_share, 'behaviors', 'navigate_through_poses_no_backup.xml'),
    })
    nav_params = RewrittenYaml(
        source_file=LaunchConfiguration('nav_params_file'),
        param_rewrites=rewrites,
        convert_types=True,
    )
    slam_params = RewrittenYaml(
        source_file=LaunchConfiguration('slam_params_file'),
        param_rewrites={
            'slam_toolbox.ros__parameters.map_update_interval':
                LaunchConfiguration('map_update_interval'),
        },
        convert_types=True,
    )

    mapping = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(rosie_share, 'launch', 'mapping.launch.py')
        ),
        launch_arguments={
            'params_file': slam_params,
            'maps_root': LaunchConfiguration('maps_root'),
            'use_depth_guard': LaunchConfiguration('use_depth'),
        }.items(),
    )
    navigation = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(nav2_share, 'launch', 'navigation_launch.py')
        ),
        launch_arguments={
            'params_file': nav_params,
            'use_sim_time': 'false',
            'autostart': 'true',
            'use_composition': 'False',
        }.items(),
    )

    return LaunchDescription([
        DeclareLaunchArgument('use_ground_filter', default_value='true',
                              description='Filter floor from local depth; false uses raw local depth.'),
        DeclareLaunchArgument('use_semantic_objects', default_value='true',
                              description='Semantic object registry and finite navigation action; no collision disks.'),
        DeclareLaunchArgument(
            'use_depth', default_value='true',
            description='Live local depth, confirmed geometry in both costmaps and depth velocity gate.'),
        DeclareLaunchArgument(
            'nav_params_file',
            default_value=os.path.join(rosie_share, 'params', 'nav2_mapping_params.yaml'),
            description='Nav2 rolling costmaps with expiring LiDAR and depth obstacles.'),
        DeclareLaunchArgument(
            'slam_params_file',
            default_value=os.path.join(rosie_share, 'params', 'map_params.yaml'),
            description='SLAM Toolbox parameters for online LiDAR mapping.'),
        DeclareLaunchArgument(
            'map_update_interval', default_value='1.0',
            description='Seconds between SLAM map publications for RViz/map saving.'),
        DeclareLaunchArgument(
            'maps_root', default_value=os.path.expanduser('~/rosie_maps_data'),
            description='Map storage directory used by the Rosie map manager.'),
        # Both includes declare params_file. Keep their launch arguments separate.
        GroupAction(actions=[mapping], scoped=True),
        GroupAction(actions=[navigation], scoped=True),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(rosie_share, 'launch', 'semantic_objects.launch.py')),
            condition=IfCondition(LaunchConfiguration('use_semantic_objects'))),
        ground_filter_action(rosie_share),
        depth_memory_action(rosie_share),
    ])
