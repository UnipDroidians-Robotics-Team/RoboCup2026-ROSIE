from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    IncludeLaunchDescription,
    OpaqueFunction,
)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch.conditions import IfCondition
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
from nav2_common.launch import RewrittenYaml
import os
from launch_rosie.depth_navigation import depth_rewrites, ground_filter_action, depth_memory_action


def launch_setup(context):
    rosie_launch_dir = get_package_share_directory('launch_rosie')
    nav2_bringup_dir = get_package_share_directory('nav2_bringup')

    rewrites = depth_rewrites()
    rewrites.update({
        'bt_navigator.ros__parameters.default_nav_to_pose_bt_xml': os.path.join(
            rosie_launch_dir, 'behaviors', 'navigate_to_pose_no_backup.xml'),
        'bt_navigator.ros__parameters.default_nav_through_poses_bt_xml': os.path.join(
            rosie_launch_dir, 'behaviors', 'navigate_through_poses_no_backup.xml'),
    })
    params_file = RewrittenYaml(
        source_file=LaunchConfiguration('params_file'),
        param_rewrites=rewrites,
        convert_types=True)
    map_name = LaunchConfiguration('map_name').perform(context)
    maps_root = os.path.expanduser(
        LaunchConfiguration('maps_root').perform(context)
    )

    map_yaml = os.path.join(
        maps_root,
        map_name,
        'map.yaml'
    )

    if not os.path.isfile(map_yaml):
        raise RuntimeError(
            f"Map '{map_name}' not found: {map_yaml}. "
            "Import/save it into the semantic map store first."
        )

    rosie_launch = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                rosie_launch_dir,
                'launch',
                'rosie.launch.py'
            )
        ),
        launch_arguments={'use_depth_guard': LaunchConfiguration('use_depth')}.items(),
    )

    map_server_node = Node(
        package='nav2_map_server',
        executable='map_server',
        name='map_server',
        output='screen',
        parameters=[
            params_file,
            {
                'yaml_filename': map_yaml,
                'use_sim_time': False,
            }
        ]
    )

    amcl_node = Node(
        package='nav2_amcl',
        executable='amcl',
        name='amcl',
        output='screen',
        parameters=[
            params_file,
            {'use_sim_time': False}
        ]
    )

    lifecycle_manager_localization = Node(
        package='nav2_lifecycle_manager',
        executable='lifecycle_manager',
        name='lifecycle_manager_localization',
        output='screen',
        parameters=[{
            'use_sim_time': False,
            'autostart': True,
            'bond_timeout': 4.0,
            'node_names': [
                'map_server',
                'amcl'
            ]
        }]
    )

    nav2 = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                nav2_bringup_dir,
                'launch',
                'navigation_launch.py'
            )
        ),
        launch_arguments={
            'params_file': params_file,
            'autostart': 'true',
            'use_sim_time': 'false',
        }.items()
    )

    map_manager = Node(
        package='rosie_map_manager',
        executable='map_manager',
        name='rosie_map_manager',
        output='screen',
        parameters=[{
            'maps_root': maps_root,
            'active_map': map_name,
            'map_topic': '/map',
            'map_frame': 'map',
            'base_frame': 'base_footprint',
        }]
    )

    auto_localization_node = Node(
        package='launch_rosie',
        executable='auto_localization',
        name='auto_localization',
        condition=IfCondition(LaunchConfiguration('auto_localization')),
        output='screen',
        parameters=[{
            'reinitialize_service': '/reinitialize_global_localization',
            'spin_action': '/spin',
            'spin_angle': 6.283185307179586,
            'time_allowance': 60.0,
            'startup_delay': 3.0,
            'delay_after_reinitialize': 1.0,
        }]
    )
    
    semantic_navigator = Node(
        package='rosie_map_manager',
        executable='semantic_navigator',
        name='rosie_semantic_navigator',
        output='screen',
    )

    return [
        rosie_launch,
        map_server_node,
        amcl_node,
        lifecycle_manager_localization,
        nav2,
        map_manager,
        semantic_navigator,
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(rosie_launch_dir, 'launch', 'semantic_objects.launch.py')),
            condition=IfCondition(LaunchConfiguration('use_semantic_objects', default='true'))),
        ground_filter_action(rosie_launch_dir),
        depth_memory_action(rosie_launch_dir),
        auto_localization_node,
    ]


def generate_launch_description():
    rosie_launch_dir = get_package_share_directory('launch_rosie')

    return LaunchDescription([
        DeclareLaunchArgument('use_ground_filter', default_value='true',
                              description='Filter floor from local depth; false uses raw local depth.'),
        DeclareLaunchArgument('use_semantic_objects', default_value='true',
                              description='Semantic object registry and finite navigation action; no collision disks.'),
        DeclareLaunchArgument(
            'use_depth', default_value='false',
            description='Live local depth, confirmed geometry in both costmaps and depth velocity gate.'),
        DeclareLaunchArgument(
            'auto_localization', default_value='true',
            description='Run the existing automatic localization spin on startup.'),
        DeclareLaunchArgument(
            'params_file',
            default_value=os.path.join(
                rosie_launch_dir,
                'params',
                'nav2_params.yaml'
            )
        ),
        DeclareLaunchArgument(
            'map_name',
            default_value='PrimeiroTeste',
            description='Semantic map folder name'
        ),
        DeclareLaunchArgument(
            'maps_root',
            default_value=os.path.expanduser('~/rosie_maps_data'),
            description='Root directory containing semantic map folders'
        ),
        OpaqueFunction(function=launch_setup),
    ])
