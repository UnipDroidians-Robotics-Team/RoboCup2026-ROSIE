from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
import os


def generate_launch_description():
    rosie_launch_dir = get_package_share_directory('launch_rosie')

    params_file_arg = DeclareLaunchArgument(
        'params_file',
        default_value=os.path.join(
            rosie_launch_dir,
            'params',
            'map_params.yaml'
        )
    )

    maps_root_arg = DeclareLaunchArgument(
        'maps_root',
        default_value=os.path.expanduser('~/rosie_maps_data')
    )

    params_file = LaunchConfiguration('params_file')
    maps_root = LaunchConfiguration('maps_root')

    slam_node = Node(
        package='slam_toolbox',
        executable='async_slam_toolbox_node',
        name='slam_toolbox',
        output='screen',
        parameters=[
            params_file,
            {'use_sim_time': False}
        ]
    )

    map_manager = Node(
        package='rosie_map_manager',
        executable='map_manager',
        name='rosie_map_manager',
        output='screen',
        parameters=[{
            'maps_root': maps_root,
            'active_map': '',
            'map_topic': '/map',
            'map_frame': 'map',
            'base_frame': 'base_footprint',
        }]
    )

    rosie_launch = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                rosie_launch_dir,
                'launch',
                'rosie.launch.py'
            )
        ),
        launch_arguments={'use_depth_guard': LaunchConfiguration('use_depth_guard')}.items(),
    )

    return LaunchDescription([
        DeclareLaunchArgument('use_depth_guard', default_value='false'),
        params_file_arg,
        maps_root_arg,
        rosie_launch,
        slam_node,
        map_manager,
    ])
